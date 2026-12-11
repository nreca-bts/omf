"""Exercise feeder calibration and player generation without a GridLAB-D executable."""
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf.solvers.gridlabd import loadModelingScada as scada


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        (self.path / 'gridlabD').mkdir()
        self.feeder = self.path / 'model.omd'
        self.tree = {'1': {'clock': 'clock'},
                     '2': {'object': 'node', 'name': 'source', 'bustype': 'SWING'}}
        self.start = {'Date': dt.datetime(2020, 1, 1), 'timeZone': 'PST'}
        self.csv = self.path / 'scada.csv'
        self.csv.write_text('timestamp,power\n01/01/2020 00:00:00,1\n01/01/2020 01:00:00,1\n')
        runner = patch.object(scada.gridlabd, 'runInFilesystem',
                              return_value={'caliSub.csv': {'measured_real_power': [1000, 1000]}})
        self.run_gridlabd = runner.start()
        self.addCleanup(runner.stop)

    def calibrate(self, feeder):
        self.feeder.write_text(json.dumps(feeder))
        with patch.object(scada, 'plotLine'):
            scada.omfCalibrate(self.path, self.feeder, self.csv, self.start, 2, 'hours', trim=0)
        return json.loads((self.path / 'calibratedFeeder.omd').read_text())

    def test_convert_individual_triplex_legs_and_keep_other_phases(self):
        self.tree['3'] = dict(object='triplex_load', name='tr', phases='AS', power_1='30+40j',
                              constant_power_2='9+12j', power_12='60+80j')
        self.tree['4'] = dict(object='load', name='ld', phases='ABCN',
                              constant_power_A='3+4j', constant_current_B='4+3j', constant_power_C='-3+4j')
        tree = self.calibrate({'tree': self.tree, 'attachments': {}})['tree']
        for leg, va in [('1', 50), ('2', 15), ('12', 100)]:
            self.assertEqual(tree['3']['base_power_' + leg], f'scadaLoads.value*{va}.0')
        self.assertNotIn('constant_power_2', tree['3'])
        self.assertEqual(tree['4']['constant_current_B'], '4+3j')
        self.assertNotIn('constant_power_A', tree['4'])
        self.assertEqual(tree['4']['base_power_C'], 'scadaLoads.value*-5.0')

    def test_each_power_flow_has_feeder_files_and_the_new_load_player(self):
        self.run_gridlabd.side_effect = [
            {'caliSub.csv': {'measured_real_power': [500, 500]}},
            {'caliSubCheck.csv': {'measured_real_power': [1000, 1000]}},
        ]
        files = {'climate.tmy2': 'weather', 'schedules.glm': 'schedule'}
        saved = self.calibrate({'tree': self.tree, 'attachments': {**files, 'subScada.player': 'old'}})
        self.assertEqual([call.kwargs['attachments'] for call in self.run_gridlabd.call_args_list], [files, files])
        self.assertIn('PST,2.0', saved['attachments']['subScadaCalibrated.player'])
        self.assertEqual(saved['attachments']['schedules.glm'], 'schedule')

    def test_plain_feeder_gets_a_player_attachment(self):
        saved = self.calibrate({'tree': self.tree})
        self.assertIn('PST,1.0', saved['attachments']['subScada.player'])

    def test_unconverged_calibration_does_not_publish_a_feeder(self):
        self.run_gridlabd.return_value = {name: {'measured_real_power': [500, 500]}
                                          for name in ('caliSub.csv', 'caliSubCheck.csv')}
        with self.assertRaisesRegex(ValueError, 'did not converge.*50.0%'):
            self.calibrate({'tree': self.tree})
        self.assertFalse((self.path / 'calibratedFeeder.omd').exists())

    def test_voltage_players_and_clock_share_the_requested_start_and_step(self):
        self.feeder.write_text(json.dumps({'tree': self.tree, 'attachments': {}}))
        output, success = scada.attachVolts(self.path, self.feeder, [7200, 7190], [-3600] * 2,
                                            [-3600] * 2, self.start, 2, 'minutes')
        self.assertTrue(success)
        saved = json.loads(Path(output).read_text())
        self.assertEqual(saved['tree']['1']['starttime'], "'2020-01-01 00:00:00'")
        self.assertEqual(saved['tree']['1']['stoptime'], "'2020-01-01 00:02:00'")
        self.assertEqual(saved['attachments']['phaseAVoltage.player'].splitlines(),
                         ['2020-01-01 00:00:00 PST,7200.00+0j', '2020-01-01 00:01:00 PST,7190.00+0j'])

        for phase, expected in [('B', -6235.38), ('C', 6235.38)]:
            sample = saved['attachments'][f'phase{phase}Voltage.player'].splitlines()[0]
            self.assertAlmostEqual(complex(sample.split(',')[1]).imag, expected, places=2)

    def test_updated_voltages_reach_both_simulation_and_saved_feeder(self):
        self.tree['3'] = dict(object='player', property='voltage_A', file='phaseAVoltage.player', parent='source')
        files = {'phaseAVoltage.player': 'old', 'schedules.glm': 'keep'}
        self.feeder.write_text(json.dumps({'tree': self.tree, 'attachments': files}))
        output, success = scada.attachVolts(self.path, self.feeder, [7200], [-3600], [-3600], self.start, 1, 'hours')
        self.assertTrue(success)
        saved = json.loads(Path(output).read_text())
        self.assertEqual(saved['attachments'], self.run_gridlabd.call_args.kwargs['attachments'])
        self.assertIn('7200.00+0j', saved['attachments']['phaseAVoltage.player'])
        self.assertEqual(saved['attachments']['schedules.glm'], 'keep')
        self.assertEqual(sum(o.get('object') == 'player' for o in saved['tree'].values()), 3)

    def test_recalibration_keeps_one_player_and_recorder(self):
        self.tree['3'] = dict(object='load', name='ld', phases='AN', constant_power_A='3+4j')
        self.tree['4'] = dict(object='player', name='another', property='value', file='a.csv')
        first = self.calibrate({'tree': self.tree, 'attachments': {'a.csv': 'data'}})
        saved = self.calibrate(first)
        objects = list(saved['tree'].values())
        self.assertEqual([o.get('name') for o in objects if o.get('object') == 'player'], ['another', 'scadaLoads'])
        self.assertEqual(sum(o.get('object') == 'recorder' for o in objects), 1)
        self.assertEqual(sum(o.get('omftype') == 'class player' for o in objects), 1)
        self.assertEqual(saved['tree']['3']['base_power_A'], 'scadaLoads.value*5.0')
