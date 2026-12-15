"""Offline OpenDSS control, dispatch, billing and lifecycle checks."""
import csv
import json
from pathlib import Path
import tempfile
import unittest

from omf.models import __neoMetaModel__ as lifecycle, feederFlexibility as model
from omf.solvers.opendss import flexibility


def service():
    """A 100 kW service on a stiff source for closed-form checks."""
    return {'syntax': 'DSS', 'tree': {
        '1': dict(object='circuit', name='demo', basekv='12.47', pu='1', mvasc3='1e6', mvasc1='1e6'),
        '2': dict(object='load', name='site', parent='sourcebus', phases='3', conn='wye',
                  model='1', kv='12.47', kw='100', kvar='20')}}


def study(**values):
    settings = model._settings(dict(profile=','.join(['1'] * 24), **values))
    return model._study(model._circuit(service(), settings), settings)


class FlexibilityTests(unittest.TestCase):
    def test_native_power_current_impedance_and_exponent_curves(self):
        solver = model._circuit(service(), model._settings({}))
        self.assertEqual(solver.control, 'source')
        for option, exponent in [('native', 0), ('power', 0), ('current', 1), ('impedance', 2), ('exponential', .8)]:
            with self.subTest(model=option):
                result = solver.solve(adjustment=-2, model=option)
                self.assertAlmostEqual(result['meanPU'], .98, places=5)
                self.assertAlmostEqual(result['loadKW'], 100 * .98 ** exponent, delta=.0001)
        self.assertAlmostEqual(solver.solve()['gridKW'], 100, places=4)

    def test_cvr_respects_service_band_and_reports_unconstrained_test(self):
        result = study(minPU='.986', maxCvrPct='4', voltagePct='6', loadModel='impedance')
        totals = {row['name']: row for row in result['summary']}
        self.assertEqual(result['peakAdjustment'], -1)
        self.assertEqual(totals['CVR']['violationHours'], 0)
        self.assertEqual(totals['Voltage control']['violationHours'], 30 * 24)
        self.assertAlmostEqual(totals['CVR']['savedKW'], 1.99, delta=.001)
        self.assertAlmostEqual(totals['CVR']['savings'], 1.99 * (24 * 30 * .08 + 15), delta=.01)
        self.assertAlmostEqual(result['sensitivity'][3]['factor'], 1.99, delta=.001)

    def test_event_days_operating_cost_and_uncredited_reverse_power(self):
        result = study(days=2, eventDays=1, eventStart=10, eventEnd=11, derKW=150,
                       derKvar=-20, efficiencyPct=5, responsePct=10, maxCvrPct=0)
        totals = {row['name']: row for row in result['summary']}
        for hour, row in enumerate(result['hourly']['DER dispatch']):
            self.assertAlmostEqual(row['derKW'], 150 if hour == 10 else 0, places=4)
            self.assertAlmostEqual(row['derKvar'], -20 if hour == 10 else 0, places=4)
        self.assertAlmostEqual(totals['DER dispatch']['savedKW'], 0)
        self.assertAlmostEqual(totals['DER dispatch']['exportKWh'], 50, places=4)
        self.assertAlmostEqual(totals['DER dispatch']['savings'], 100 * .08 - 150 * .03, places=4)
        self.assertAlmostEqual(totals['Demand response']['savedKWh'], 10, places=4)
        self.assertAlmostEqual(totals['Efficiency']['savedKWh'], .05 * 100 * 48, places=4)
        self.assertAlmostEqual(result['hourly']['Combined'][10]['loadKW'], 100 * .95 * .90, places=4)
        self.assertAlmostEqual(totals['Combined']['importKWh'], 95 * 47, places=4)
        self.assertAlmostEqual(result['ordinaryCombined'][10]['gridKW'], 95, places=4)
        self.assertIsNone(result['sensitivity'][0]['factor'])

    def test_unserved_day_preserves_billing_peak(self):
        settings = model._settings(dict(days=7, eventDays=6, eventStart=14, eventEnd=15,
                                       profile=','.join('1' if i == 14 else '.5' for i in range(24))))
        result = model._study(model._circuit(service(), settings), settings)
        totals = {row['name']: row for row in result['summary']}
        self.assertAlmostEqual(totals['Demand response']['savedKW'], 0)
        self.assertAlmostEqual(totals['Demand response']['savedKWh'], 60, places=4)
        self.assertAlmostEqual(totals['DER dispatch']['savedKW'], 0)

    def test_invalid_inputs_and_unsupported_commands(self):
        for inputs in [dict(days=1, eventDays=2), dict(profile='1,2'), dict(profile='nan,' * 23 + '1'),
                       dict(eventStart=7.5), dict(eventEnd=16), dict(minPU=1, maxPU=1),
                       dict(derKW=-1), dict(loadModel='bad'), dict(demandRate='inf')]:
            with self.subTest(inputs=inputs), self.assertRaises(ValueError):
                model._settings(inputs)
        with self.assertRaisesRegex(ValueError, 'RegControl'):
            model._circuit(service(), model._settings(dict(control='regulator')))
        with self.assertRaisesRegex(ValueError, 'load name'):
            model._circuit(service(), model._settings(dict(derSite='missing')))
        for item in [dict(object='!CMD', name='redirect', file='other.dss'),
                     dict(object='loadshape', name='data', mult='(file=unsupported.csv)'),
                     dict(object='loadshape', name='shape\nclear')]:
            tree = service()['tree']
            tree['3'] = item
            with self.subTest(item=item), self.assertRaises(ValueError):
                flexibility.circuit_commands(tree)

    def test_real_ieee37_regulators_csv_and_report(self):
        with tempfile.TemporaryDirectory() as folder:
            study_path = Path(folder) / 'test'
            self.assertTrue(model.new(study_path))
            feeder = study_path / 'ieee37.dss.omd'
            original = feeder.read_bytes()
            lifecycle.heavyProcessing(study_path, test_mode=True)
            self.assertEqual(feeder.read_bytes(), original)
            output = json.loads((study_path / 'allOutputData.json').read_text())
            self.assertEqual(output['control'], 'regulator')
            self.assertEqual(len(output['regulators']), 2)
            self.assertEqual(len(output['summary']), 7)
            base, control, cvr = [output['hourly'][k] for k in ('Baseline', 'Voltage control', 'CVR')]
            self.assertEqual(len(base), 24)
            self.assertTrue(any(a['taps'] != b['taps'] for a, b in zip(base, control)))
            self.assertTrue(all(.95 <= x['minPU'] <= x['maxPU'] <= 1.05 for x in cvr))
            self.assertTrue(any(r['adjustmentPct'] > -3 for r in cvr))
            self.assertAlmostEqual(base[18]['gridKW'], 2564.7, delta=1)
            self.assertAlmostEqual(base[18]['gridKW'], base[18]['loadKW'] + base[18]['lossKW'], delta=.02)
            for total in output['summary'][2:]:
                self.assertGreater(total['savings'], 0)
            with (study_path / 'flexibilityHourly.csv').open() as f:
                self.assertEqual(len(list(csv.DictReader(f))), 24 * 7)
            with (study_path / 'flexibilitySummary.csv').open() as f:
                self.assertEqual(len(list(csv.DictReader(f))), 7)
            page = model.renderTemplate(str(study_path))
            self.assertIn('Load response at the baseline peak', page)
            self.assertIn('flexibilityHourly.csv', page)
