"""Hour-aligned planning scenarios run without the optional neural networks."""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from omf.models import __neoMetaModel__ as meta, forecastLoad


class NetLoadScenarios(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.profile = self.root / 'profiles.csv'
        self.inputs = dict(mode='netLoad', scenarioProfilesDataFileName=self.profile.name,
                           scenarioYears='2', annualGrowthPct='10', annualPvKW='80', annualChangeKW='5')
        self.rows = ['hour,load_kW,pv_pu,change_pu'] + [f'{n},20,0,0' for n in range(1, 8761)]
        self.rows[13] = '13,100,1,0'  # noon
        self.rows[19] = '19,80,0,1'   # 18:00
        self.profile.write_text('\n'.join(self.rows) + '\n')

    def test_solar_shifts_peak_and_exports_surplus(self):
        result = forecastLoad.work(self.root, self.inputs)
        base, first, second = result['netLoadScenarios']
        self.assertEqual(base['netPeakHour'], 13)
        self.assertAlmostEqual(first['grossPeakKW'], 110)
        self.assertAlmostEqual(first['netPeakKW'], 93)
        self.assertEqual(first['netPeakHour'], 19)
        self.assertEqual(first['pvAtPeakKW'], 0)
        self.assertEqual(first['changeAtPeakKW'], 5)
        self.assertAlmostEqual(first['peakReductionKW'], 17)
        self.assertAlmostEqual(second['netPeakKW'], 80 * 1.1**2 + 10)
        self.assertAlmostEqual(second['pvMWh'], 0.16)
        self.assertAlmostEqual(second['changeMWh'], 0.01)
        self.assertAlmostEqual(second['exportMWh'], 0.039)
        self.assertEqual(len(result['finalYearNetKW']), 8760)
        self.assertAlmostEqual(result['finalYearNetKW'][12], -39)
        self.assertAlmostEqual(second['netMWh'], sum(result['finalYearNetKW']) / 1000)
        json.dumps(result, allow_nan=False)

    def test_efficiency_is_signed_but_cannot_exceed_load(self):
        self.inputs.update(annualChangeKW=-10, annualPvKW=0, annualGrowthPct=0)
        last = forecastLoad.work(self.root, self.inputs)['netLoadScenarios'][-1]
        self.assertAlmostEqual(last['changeMWh'], -0.02)
        self.assertAlmostEqual(last['netMWh'], last['referenceMWh'] - 0.02)
        self.inputs['annualChangeKW'] = -50
        with self.assertRaisesRegex(ValueError, 'year 2, hour 19'):
            forecastLoad.work(self.root, self.inputs)

    def test_reject_invalid_assumptions_and_missing_profiles(self):
        for key, values in [('scenarioYears', [0, 51, '1.5']), ('annualGrowthPct', [-101, 'inf', '1e307']),
                            ('annualPvKW', [-1, 'nan']), ('annualChangeKW', ['', 'inf']),
                            ('scenarioProfilesDataFileName', ['absent.csv', '../profiles.csv'])]:
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    forecastLoad.work(self.root, {**self.inputs, key: value})

    def test_require_aligned_profiles_without_blank_or_extra_fields(self):
        for row in ['', '2,20,0,0', '1,20,0,0,0', '1,20,1.1,0', '1,20,1,-0.1', '1,nan,1,0', '1,-5,1,0']:
            self.rows[1] = row
            self.profile.write_text('\n'.join(self.rows))
            with self.subTest(row=row), self.assertRaises(ValueError):
                forecastLoad.work(self.root, self.inputs)
        self.profile.write_text('\n'.join(self.rows[:-1]))
        with self.assertRaisesRegex(ValueError, '8,760'):
            forecastLoad.work(self.root, self.inputs)

    def test_default_mode_unchanged_and_example_runs_and_renders(self):
        model = self.root / 'example'
        self.assertTrue(forecastLoad.new(model))
        inputs = json.loads((model / 'allInputData.json').read_text())
        self.assertEqual(inputs['mode'], 'backtest')
        inputs['mode'] = 'netLoad'
        (model / 'allInputData.json').write_text(json.dumps(inputs))
        with patch.object(forecastLoad, '_history', side_effect=AssertionError('unexpected neural input')):
            meta.heavyProcessing(model, test_mode=True)
        page = meta.renderTemplate(str(model))
        self.assertIn('value="netLoad" selected', page)
        self.assertIn('id="scenarioPeaks"', page)
        self.assertIn('netLoadYear10.csv', page)
        self.assertNotIn('id="kevinChart"', page)
        self.assertNotIn('id="peakPredictions"', page)

    def test_legacy_forecast_tool_still_selects_peak_likelihood(self):
        inputs = {'modelType': 'forecastTool'}
        with patch.object(forecastLoad, '_peakLikelihood', return_value={'peak': 10}) as peak:
            self.assertEqual(forecastLoad.work(self.root, inputs), {'peak': 10})
            peak.assert_called_once_with(self.root, inputs)
