import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from omf.models import cvrDynamic


class CvrScadaTests(unittest.TestCase):
    def setUp(self):
        self.tree = {'1': dict(object='node', name='service'),
                     '2': dict(object='player', name='scadaLoads', file='"subScadaCalibrated2.player"')}
        self.attachments = {
            'subScadaCalibrated1.player': '2010-01-01 00:00:00 PST,1\n',
            'subScadaCalibrated2.player': '2011-12-31 22:00:00 CST,1\n2011-12-31 23:00:00 CST,0.9\n',
        }
        self.hours = ['2011-12-31 22:00:00', '2011-12-31 23:00:00']

    def test_last_scada_sample_covers_the_last_recorded_hour(self):
        self.assertEqual(cvrDynamic._scadaWarnings(self.tree, self.attachments, self.hours, 'service'), [])
        for missing in (['2011-12-31 21:00:00'] + self.hours, self.hours + ['2012-01-01 00:00:00']):
            warnings = cvrDynamic._scadaWarnings(self.tree, self.attachments, missing, 'service')
            self.assertEqual(len(warnings), 1)
            self.assertIn('SCADA', warnings[0])

    def test_only_active_calibration_reports_warnings(self):
        warnings = cvrDynamic._scadaWarnings(self.tree, self.attachments, self.hours, '<missing>')
        self.assertIn('&lt;missing&gt;', warnings[0])
        del self.tree['2']
        self.assertEqual(cvrDynamic._scadaWarnings(self.tree, self.attachments, self.hours, '<missing>'), [])


class CvrFeederTests(unittest.TestCase):
    def test_numbered_objects_use_the_same_substation_and_loss_recorders(self):
        tree = {
            '1': dict(object='node:1', name='source', bustype='SWING', nominal_voltage='7200'),
            '2': dict(object='node:2', name='bus', nominal_voltage='7200'),
            '3': dict(object='regulator:3', configuration='regulator_configuration:4',
                      **{'from': 'node:1', 'to': 'node:2'}),
            '4': dict(object='regulator_configuration:4', name='config'),
            '5': dict(object='transformer:5'),
            '6': dict(object='overhead_line:6'),
            '7': dict(object='triplex_line:7'),
            '8': dict(object='underground_line:8'),
            '9': {'class': 'player', 'variable_names': ['value'], 'variable_types': ['double']},
        }
        inputs = dict(modelType='cvrDynamic', mode='hourly', feederName1='test', simLengthHours='12',
                      simStart='2011-01-01')
        with tempfile.TemporaryDirectory() as folder, patch.object(cvrDynamic.gridlabd, 'runInFilesystem',
                side_effect=RuntimeError('stop before solve')) as run:
            Path(folder, 'test.omd').write_text(json.dumps({'tree': tree}))
            with self.assertRaisesRegex(RuntimeError, 'stop before solve'):
                cvrDynamic.work(folder, inputs)
            objects = run.call_args.args[0]
            self.assertEqual(objects['3']['configuration'], 'config')
            self.assertEqual(objects['3']['from'], 'source')
            self.assertEqual(objects['3']['to'], 'bus')
            self.assertEqual({obj['group'] for obj in objects.values() if obj.get('file', '').startswith('Zlosses')},
                             {'class=transformer', 'class=overhead_line', 'class=triplex_line', 'class=underground_line'})


class QuickEstimateTests(unittest.TestCase):
    def setUp(self):
        self.inputs = dict(p_percent=.3, i_percent=.2, z_percent=.5, power_factor=.8)

    def test_nominal_watts_are_preserved_at_nonunity_pf(self):
        tree = {
            '1': dict(object='triplex_node', power_12='1000+30j', power_12_real='2 kW'),
            '2': dict(object='triplex_node', power_12='2+60d kVA'),
            '3': dict(object='triplex_load', base_power_12='2000', power_fraction_12='1', power_pf_12='.5'),
        }
        loads = cvrDynamic._quickLoads(tree, self.inputs)
        # Weights of 2,000 W, 1,000 W and 1,000 W. The original triplex_load keeps its own PF.
        watts = [4000 * va * abs(float(load['power_pf_12'])) for load, va in loads]
        for value, expected in zip(watts, [2000, 1000, 1000]):
            self.assertAlmostEqual(value, expected)
        self.assertAlmostEqual(sum(watts), 4000)

    def test_bad_load_mix_and_missing_demand_stop_before_solving(self):
        for key, value in [('power_factor', '0'), ('power_factor', '1.01'), ('z_percent', '.8'),
                           ('i_percent', '-.1'), ('p_percent', 'nan')]:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                cvrDynamic._quickLoads({1: dict(object='triplex_node', power_12='500')},
                                       dict(self.inputs, **{key: value}))
        with self.assertRaisesRegex(ValueError, 'triplex'):
            cvrDynamic._quickLoads({1: dict(object='node')}, self.inputs)
