import csv
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from omf.models import derInterconnection as model


class InterconnectionTests(unittest.TestCase):
    def setUp(self):
        self.tree = {
            '1': dict(object='node', name='grid', phases='ABC', bustype='SWING', nominal_voltage='7200'),
            '2': dict(object='node', name='bus', phases='ABC', nominal_voltage='7200'),
            '3': dict(object='node', name='poi', phases='ABC', nominal_voltage='7200'),
            '4': dict(object='meter', name='m', phases='ABC', nominal_voltage='7200', latitude=1, longitude=1),
            '5': {'object': 'regulator', 'name': 'reg', 'from': 'grid', 'to': 'bus', 'phases': 'ABC', 'configuration': 'cfg'},
            '6': dict(object='regulator_configuration', name='cfg', connect_type='WYE_WYE', Control='OUTPUT_VOLTAGE',
                      band_center='7200', band_width='10', regulation='0.1', raise_taps='16', lower_taps='16', time_delay='30'),
            '7': {'object': 'switch', 'name': 'breaker', 'from': 'bus', 'to': 'poi', 'phases': 'ABC'},
            '8': {'object': 'switch', 'name': 'step', 'from': 'poi', 'to': 'm', 'phases': 'ABC'},
            '9': dict(object='inverter', name='inv', parent='m', phases='ABC'),
            '10': dict(object='solar', name='pv', parent='inv', area='20000 sf')
        }
        self.inputs = dict(newGeneration='pv', newGenerationStepUp='step', newGenerationBreaker='breaker',
                           newGenerationInsolation=30, thermalThreshold=100, tapThreshold=2, flickerThreshold=2,
                           faultCurrentThreshold=10, faultVoltsThreshold=110, sourceR1=1, sourceX1=1, sourceR0=2, sourceX0=2)

    def study(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(model, '_draw_plot') as plot:
            Path(folder, 'example.omd').write_text(json.dumps(dict(tree=self.tree)))
            plot.return_value.savefig.side_effect = lambda file: Path(file).touch()
            return model.work(folder, self.inputs)

    def test_trip_holds_taps_for_load_flow_and_faults(self):
        result = self.study()
        # The source resistance lets PV raise the voltage above the band, requiring tap -1.
        # A fresh solve with no PV or loads would sit at tap 0, the target shown in the table.
        self.assertEqual([row[2:4] for row in result['tapViolations']], [[-1, 0]] * 6)
        ratio = 1 / (1 + 0.1 / 16)
        for node, _, voltage, _, state, _ in result['voltageViolations']:
            if node == 'poi' and state.endswith('Off'):
                self.assertAlmostEqual(voltage, 7200 * ratio, places=2)
        # At the secondary, Z is scaled by ratio squared. SLG sees (2 Z1 + Z0) / 3,
        # whereas TLG sees Z1. Allow 0.05% for the switch, regulator and fault impedances.
        for _, fault, _, off, _ in result['faultBreaker']:
            z = (1 + 1j) * (1 if fault == 'TLG' else 4 / 3)
            expected = 7200 / (abs(z) * ratio)
            self.assertAlmostEqual(off, expected, delta=expected * 0.0005)
        for row in result['faultPOIVolts']:
            self.assertEqual(row[6], row[2].startswith('SLG'))

    def test_faults_start_at_the_operating_voltage_for_equal_sequence_impedances(self):
        self.inputs.update(sourceR1=.1, sourceX1=1, sourceR0=.1, sourceX0=1)
        result = self.study()
        # Z0 == Z1, so both ground and three-phase faults see the same impedance.
        expected = 7200 / abs(.1 + 1j)
        self.assertEqual(len(result['faultBreaker']), 8)
        for _, _, on, off, _ in result['faultBreaker']:
            self.assertAlmostEqual(on, expected, delta=expected * .0005)
            self.assertAlmostEqual(off, expected, delta=expected * .0005)

    def test_ideal_source_warning_does_not_disturb_the_fault_solve(self):
        self.inputs.update(sourceR1='', sourceX1='', sourceR0='', sourceX0='')
        result = self.study()
        self.assertTrue(any('ideal source' in note for note in result['notes']))
        self.assertEqual(len(result['faultBreaker']), 8)
        for _, _, on, off, _ in result['faultBreaker']:
            self.assertGreater(min(on, off), 7200)

    def test_single_phase_has_no_unfaulted_voltage_to_screen(self):
        for key in ('3', '4', '7', '8', '9'):
            self.tree[key]['phases'] = 'C'
        result = self.study()
        self.assertTrue(result['faultPOIVolts'])
        for row in result['faultPOIVolts']:
            self.assertEqual(row[5:], [None, False])
        self.assertGreater(result['faultBreaker'][0][3], 0)

    def test_isolated_breaker_or_inverter_stops_before_faults(self):
        for key in ('7', '8'):
            with self.subTest(link=key), patch.dict(self.tree[key], status='OPEN'):
                with self.assertRaisesRegex(ValueError, 'no closed path'):
                    self.study()

    def test_source_parameters_are_optional_but_must_be_valid_as_a_set(self):
        self.assertIsNone(model._sourceImpedance({}))
        self.assertIsNone(model._sourceImpedance({'sourceR1': ' '}))
        for change in [dict(sourceR1=''), dict(sourceR1='nan'), dict(sourceX1=-1), dict(sourceR0=0, sourceX0=0)]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                model._sourceImpedance({**self.inputs, **change})
        self.tree['1']['voltage_A'] = '7190'
        with self.assertRaisesRegex(ValueError, 'balanced three-phase'):
            self.study()

    def test_impact_overlays_follow_the_flicker_and_fault_tables(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(model, '_draw_plot') as plot:
            Path(folder, 'example.omd').write_text(json.dumps(dict(tree=self.tree)))
            plot.return_value.savefig.side_effect = lambda file: Path(file).touch()
            result = model.work(folder, self.inputs)
            read = lambda name: list(csv.DictReader(io.StringIO(Path(folder, name).read_text())))
            nodes, links = read('derVoltageImpact.csv'), read('derFaultCurrentImpact.csv')
            Path(folder, 'allInputData.json').write_text(json.dumps(dict(self.inputs, modelType=model.modelName)))
            Path(folder, 'allOutputData.json').write_text(json.dumps(result))
            page = model.__neoMetaModel__.renderTemplate(folder)
        self.assertIn('Impact Map', page)
        self.assertIn('allOutputData.impactMap', page)
        names = {ob['name'] for ob in self.tree.values()}
        self.assertLessEqual({'grid', 'bus', 'poi', 'm'}, {row['name'] for row in nodes})
        self.assertLessEqual({row['name'] for row in nodes}, names)
        self.assertEqual({row['name'] for row in links}, {'reg', 'breaker', 'step'})
        # The flicker columns hold each node's largest phase change in the flicker table.
        for row in nodes:
            for load in ('Peak', 'Min'):
                changes = [v[1] for v in result['flickerViolations'] if v[0].split(' ')[0] == row['name'] and v[2] == load + ' Load']
                largest = max(changes, key=abs)
                self.assertAlmostEqual(float(row[f'{load.lower()} load flicker when DER trips (%)']), largest, places=4)
                for der in ('on', 'off'):
                    self.assertTrue(0.9 < float(row[f'{load.lower()} load DER {der} pu']) < 1.1)
        poi = next(row for row in nodes if row['name'] == 'poi')
        self.assertNotEqual(float(poi['peak load DER on pu']), float(poi['peak load DER off pu']))
        # The fault current columns hold each link's largest change in the fault current table, with that case's currents.
        for row in links:
            cases = [v for v in result['faultCurrentViolations'] if v[3] == row['name']]
            worst = max(cases, key=lambda v: v[6])
            self.assertAlmostEqual(float(row['fault current change (%)']), worst[6], places=4)
            self.assertAlmostEqual(float(row['DER off fault current (A)']), worst[4], places=4)
            self.assertAlmostEqual(float(row['DER on fault current (A)']), worst[5], places=4)
        self.assertGreater(max(float(row['fault current change (%)']) for row in links), 0)
        for name in ('derVoltageImpact.csv', 'derFaultCurrentImpact.csv', 'peak load flicker when DER trips (%)'):
            self.assertIn(name, result['impactMap'])
