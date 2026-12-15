import json
from pathlib import Path
import shutil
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
    def test_failed_solve_reports_gridlabd_diagnostic(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(cvrDynamic.gridlabd, 'runInFilesystem',
                return_value={'stderr': 'ERROR: Invalid voltage measurement node.'}):
            tree = {'1': dict(object='node', name='source', bustype='SWING'),
                    '2': dict(object='regulator', name='reg', **{'from': 'source', 'to': 'site'})}
            Path(folder, 'test.omd').write_text(json.dumps({'tree': tree}))
            inputs = dict(modelType='cvrDynamic', feederName1='test', simLengthHours='1', simStart='2011-01-01')
            with self.assertRaisesRegex(RuntimeError, 'Invalid voltage measurement node'):
                cvrDynamic.work(folder, inputs)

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

    @unittest.skipUnless(shutil.which('gridlabd'), 'Requires GridLAB-D')
    def test_resistive_demand_reduction_uses_settled_voltages_and_selected_taps(self):
        tree = {
            1: dict(clock='clock', timezone='PST+8PDT'), 2: dict(module='tape'),
            3: dict(module='powerflow', solver_method='FBS'),
            4: dict(object='node', name='source', bustype='SWING', phases='ABCN', nominal_voltage='7200'),
            5: dict(object='node', name='site', phases='ABCN', nominal_voltage='7200'),
            6: dict(object='regulator_configuration', name='cfg', connect_type='WYE_WYE', raise_taps='10',
                    lower_taps='10', regulation='0.10', Control='MANUAL', control_level='INDIVIDUAL',
                    CT_phase='ABC', PT_phase='ABC', Type='A', tap_pos_A='0', tap_pos_B='0', tap_pos_C='0'),
            7: dict(object='regulator', name='reg', phases='ABC', configuration='cfg',
                    **{'from': 'source', 'to': 'site'}),
            8: dict(object='transformer_configuration', name='xf', connect_type='SINGLE_PHASE_CENTER_TAPPED',
                    install_type='POLETOP', power_rating='50', primary_voltage='7200', secondary_voltage='120',
                    resistance='0.01', reactance='0.025'),
            9: dict(object='transformer', name='tx', phases='AS', configuration='xf',
                    **{'from': 'site', 'to': 'meter'}),
            10: dict(object='triplex_meter', name='meter', phases='AS', nominal_voltage='120'),
            11: dict(object='triplex_node', name='home', parent='meter', phases='AS',
                     nominal_voltage='120', power_12='5000'),
            12: {'#set': 'minimum_timestep=60'},
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'study')
            self.assertTrue(cvrDynamic.new(str(path), mode='quickEstimate', z_percent=1, p_percent=0, power_factor=1))
            inputs = json.loads((path / 'allInputData.json').read_text())
            for month in cvrDynamic.MONTH_NAMES:
                for suffix in ('Avg', 'Peak'):
                    inputs[month[:3].lower() + suffix] = 5000
            for solver in ('FBS', 'NR'):
                with self.subTest(solver=solver):
                    tree[3]['solver_method'] = solver
                    if solver == 'NR':
                        # The second regulator must stay at tap 0 even though it shares the original configuration.
                        tree[13] = dict(tree[5], name='next')
                        tree[14] = dict(tree[7], name='second', **{'from': 'site', 'to': 'next'})
                        tree[9]['from'] = 'next'
                        tree[7].update(tap_A='5', tap_B='5', tap_C='5')
                    (path / (inputs['feederName1'] + '.omd')).write_text(json.dumps({'tree': tree}))
                    result = cvrDynamic.work(str(path), inputs)
                    cvrDynamic.plt.close('all')
                    row = dict(zip(*result['monthDataMat'][:2]))
                    # A 5 kW resistor draws P = 5000 * (V / 240)^2. The ideal regulator
                    # steps from +3 to -4 so the two operating voltages scale by 103 / 96.
                    data = cvrDynamic.gridlabd.anaDataTree(path, lambda name: name.startswith('Z'))
                    self.assertEqual(data['Zregulator.csv']['tap_A'][-1], -4)
                    v = data['ZvoltageJiggle.csv']['min(voltage_12.mag)'][-1]
                    reduction = 5000 * (v / 240)**2 * ((103 / 96)**2 - 1)
                    self.assertAlmostEqual(row['energyReduction'], reduction, delta=.1)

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
