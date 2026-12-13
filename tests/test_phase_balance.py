"""Compare the phase balance report with the power drawn by a small feeder."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest

from omf.models import phaseBalance as model
from omf.solvers import SteinmetzController as controller


class PhaseBalanceTests(unittest.TestCase):
    def test_first_snapshot_uses_last_solver_iteration_at_that_time(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'phasors.csv')
            path.write_text('# metadata\n' * 8 + '# timestamp,meter\n'
                            '2000-01-01 00:00:00 EST,240+0j\n'
                            '2000-01-01 00:00:00 EST,235-9j\n'
                            '2000-01-01 00:00:10 EST,232-8j\n')
            volts = model._readCSV(path)
            self.assertEqual(complex(volts.loc['meter', 'real'], volts.loc['meter', 'imag']), 235-9j)

    def test_customer_group_name_containing_pv_is_not_an_inverter(self):
        customer = dict(object='load', groupid='PVCustomers', constant_power_A='4000+200j')
        solar = dict(object='load', groupid='deltaPVAB', constant_power_A='-5000+0j')
        tree = {1: customer.copy(), 2: solar}
        model._setPVLoads(tree, 'constant', '.8')
        self.assertEqual(tree[1], customer)
        self.assertAlmostEqual(complex(solar['constant_power_A']), -4000+3000j)

    def test_offline_inverter_cannot_accept_reactive_power(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'fleet.glm')
            path.write_text("""
object inverter { name pv; parent meter; phases AN; rated_power 5000; P_Out 3000; }
object inverter { name off; parent meter; phases AN; rated_power 5000; P_Out 3000; generator_status OFFLINE; }
""")
            units, indexes = controller.GetWyePVdata(path)
            applied = controller._dispatchReactivePower(units, ['meter'], {'A': 3000})
            self.assertEqual(applied, {'A': 3000})
            self.assertEqual(units[indexes['pv']].Q_Out, -3000)
            self.assertNotIn('off', indexes)
            controller.ChangeGlmFileWye(path, Path(folder, 'result.glm'), units, indexes)

    @unittest.skipUnless(shutil.which('gridlabd'), 'Requires GridLAB-D')
    def test_reversed_supply_with_voltage_dependent_motor(self):
        motor = dict(object='load', name='motor', parent='site', phases='ABCN', nominal_voltage='7200')
        for phase in 'ABC':
            for name, value in [('base_power', 100000), ('power_pf', 1), ('impedance_pf', 1),
                                ('current_pf', 1), ('power_fraction', .3), ('current_fraction', .2),
                                ('impedance_fraction', .5)]:
                motor[name + '_' + phase] = str(value)
        tree = {
            1: dict(clock='clock', timezone='PST+8PDT'), 2: dict(module='tape'),
            3: dict(module='powerflow', solver_method='NR'),
            4: dict(object='node:4', name='source', phases='ABCN', nominal_voltage='7200', bustype='SWING'),
            5: dict(object='node', name='site', phases='ABCN', nominal_voltage='7200'),
            6: dict(object='overhead_line:6', name='supply', phases='ABC', length='5280',
                    configuration='cfg', **{'from': 'site', 'to': 'node:4'}),
            7: dict(object='line_configuration', name='cfg', z11='1+0j', z22='1+0j', z33='1+0j'),
            8: motor,
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'study')
            self.assertTrue(model.new(str(path)))
            inputs = json.loads((path / 'allInputData.json').read_text())
            inputs.update(rezSqIn='12', pvConnection='Wye', criticalNode='site', layoutAlgorithm='forceDirected')
            (path / 'phase_balance_test.omd').write_text(json.dumps({'tree': tree}))
            out = model.work(str(path), inputs)
            report = out['service_cost']
            for case in ('base', 'solar', 'controlled'):
                with self.subTest(case=case):
                    # Three equal ZIP loads. The drop over each one-ohm line is I volts.
                    voltage = 7200.
                    for _ in range(10):
                        ratio = voltage / 7200
                        watts = 100000 * (.3 + .2 * ratio + .5 * ratio**2)
                        voltage = 7200 - watts / voltage
                    self.assertAlmostEqual(model.floats(report['load'][case]), 3 * watts, delta=1)
                    self.assertAlmostEqual(model.floats(report['substation_watts'][case]),
                                           3 * 7200 * (7200 - voltage), delta=1)
                    self.assertEqual(report['power_factor'][case], '1.0000')
                    self.assertIn(report['load'][case], out['motor_table_' + case])
                    self.assertEqual(out['cost_table']['energy_cost'][case], '-$8.98')

    @unittest.skipUnless(shutil.which('gridlabd'), 'Requires GridLAB-D')
    def test_delta_snapshot_with_split_phase_service(self):
        inverter = dict(object='inverter', phases='AN', parent='house', generator_mode='SUPPLY_DRIVEN',
                        four_quadrant_control_mode='CONSTANT_PQ', inverter_type='FOUR_QUADRANT',
                        rated_power='10000', Q_Out='0.0')
        tree = {
            1: dict(clock='clock', timezone='EST+5EDT', starttime="'2000-01-01 00:00:00'",
                    stoptime="'2000-01-01 00:00:01'"),
            2: dict(module='tape'), 3: dict(module='generators'), 4: dict(module='powerflow', solver_method='NR'),
            5: dict(object='node', name='source', bustype='SWING', phases='ABCN', nominal_voltage='7200'),
            6: dict(object='node', name='junction', phases='ABCN', nominal_voltage='7200'),
            7: dict(object='switch', name='sw', phases='ABCN', **{'from': 'source', 'to': 'junction'}),
            8: dict(object='load', name='motor', parent='junction', phases='ABCN', nominal_voltage='7200',
                    constant_power_A='12000+5000j', constant_power_B='12000+5000j', constant_power_C='12000+5000j'),
            9: dict(object='meter', name='house', parent='junction', phases='AN', nominal_voltage='7200'),
            10: dict(inverter, name='pv', generator_status='ONLINE', P_Out='5000'),
            11: dict(inverter, name='off', generator_status='OFFLINE', P_Out='4000'),
            12: dict(object='transformer_configuration', name='config', connect_type='SINGLE_PHASE_CENTER_TAPPED',
                     install_type='POLETOP', power_rating='35', primary_voltage='7200', secondary_voltage='120',
                     resistance='0.01', reactance='0.025'),
            13: dict(object='transformer', name='service_xfmr', phases='AS', configuration='config',
                     **{'from': 'junction', 'to': 'tn'}),
            14: dict(object='triplex_node', name='tn', phases='AS', nominal_voltage='120',
                     power_1='1000+100j', power_2='2000+100j', power_12='3000+100j'),
            15: dict(object='triplex_load', name='tl', parent='tn', phases='AS', nominal_voltage='120',
                     constant_power_1='1100+100j', constant_power_2='2100+100j', constant_power_12='3100+100j'),
            16: dict(object='capacitor', name='cap', parent='junction', control='MANUAL', nominal_voltage='7200',
                     phases='ABCN', phases_connected='ABC', switchA='CLOSED', switchB='CLOSED', switchC='CLOSED',
                     capacitor_A='1000', capacitor_B='1000', capacitor_C='1000'),
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'study')
            self.assertTrue(model.new(str(path)))
            inputs = json.loads((path / 'allInputData.json').read_text())
            inputs.update(rezSqIn='12', pvConnection='Delta', criticalNode='junction', layoutAlgorithm='forceDirected')
            (path / 'phase_balance_test.omd').write_text(json.dumps({'tree': tree}))
            out = model.work(str(path), inputs)
            for case, generation in [('base', 0), ('solar', 5000), ('controlled', 4500)]:
                with self.subTest(case=case):
                    report = out['service_cost']
                    # 36 kW motor plus 6 kW on the triplex node and 6.3 kW on its child.
                    self.assertEqual(model.floats(report['load'][case]), 48300)
                    self.assertEqual(model.floats(report['distributed_gen'][case]), generation)
                    sub = model._readCSV(path / f'substation_power_{case}.csv')
                    self.assertAlmostEqual(sub.real.sum(), 48300 + model.floats(report['losses'][case]) - generation, delta=1)
                    self.assertAlmostEqual(sub.real.sum(), model.floats(report['substation_watts'][case]), places=2)
                    self.assertAlmostEqual(sub.imag.sum(), model.floats(report['VARs'][case]), places=2)
                    # At zero unbalance, the fitted derating is 0.0179% of 0.036 MW.
                    self.assertEqual(out['cost_table']['motor_inefficiency'][case], '-$0.43')

            # A constant-current leg, a resistive leg, and a 240 V ZIP load.
            # The upstream meter also sees the voltage-dependent components.
            tree[14].update(current_1='4+0j', impedance_2='12+0j')
            tree[15] = dict(object='triplex_load', name='tl', parent='tn', phases='AS', nominal_voltage='120',
                            base_power_12='10000', power_pf_12='1', current_pf_12='1', impedance_pf_12='1',
                            power_fraction_12='.2', current_fraction_12='.4', impedance_fraction_12='.4')
            (path / 'phase_balance_test.omd').write_text(json.dumps({'tree': tree}))
            out = model.work(str(path), inputs)
            for case in ('base', 'solar', 'controlled'):
                with self.subTest(case=case):
                    report = out['service_cost']
                    load = model.floats(report['load'][case])
                    net = model.floats(report['substation_watts'][case]) - model.floats(report['losses'][case])
                    self.assertAlmostEqual(load, net + model.floats(report['distributed_gen'][case]), delta=1)
                    self.assertEqual(out['cost_table']['energy_cost'][case], '-$1.60')

            # No active PV or motor. A rerun must ignore earlier Delta CSVs.
            for key in (8, 12, 13, 14, 15, 16):
                del tree[key]
            tree[10]['generator_status'] = 'OFFLINE'
            (path / 'phase_balance_test.omd').write_text(json.dumps({'tree': tree}))
            out = model.work(str(path), inputs)
            self.assertEqual(out['service_cost']['distributed_gen']['controlled'], '0.00')
            self.assertEqual(out['service_cost']['motor_derating']['solar'], 'N/A')
            self.assertEqual(out['cost_table']['motor_inefficiency']['base'], '-$0.00')
            self.assertEqual(out['service_cost']['power_factor']['base'], 'N/A')
            self.assertEqual(out['cost_table']['pf_penalty']['base'], '-$0.00')

    @unittest.skipUnless(shutil.which('gridlabd'), 'Requires GridLAB-D')
    def test_wye_controller_follows_energized_path_in_either_direction(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'feeder.glm')
            fleet = ''.join(f"""
object meter {{ name m{phase}; phases {phase}N; parent site; nominal_voltage 7200; }}
object inverter {{
    name pv{phase}; phases {phase}N; parent m{phase}; generator_status ONLINE;
    generator_mode SUPPLY_DRIVEN; inverter_type FOUR_QUADRANT; four_quadrant_control_mode CONSTANT_PQ;
    P_Out 5000; Q_Out 0; rated_power 20000;
}}
""" for phase in 'ABC')
            for ends, tie in [('from source; to critical;', ''),
                              ('from critical; to source;', ''),
                              ('from source; to critical;', 'object switch { name tie; from source; to site; phases ABCN; status OPEN; }')]:
                with self.subTest(ends=ends, tie=tie):
                    path.write_text("""
clock { timezone EST+5EDT; starttime '2000-01-01 0:00:00'; stoptime '2000-01-01 0:00:01'; }
module powerflow { solver_method NR; }
module generators;
module tape;
object node { name source; phases ABCN; bustype SWING; nominal_voltage 7200; }
object node { name critical; phases ABCN; nominal_voltage 7200; }
object node { name site; phases ABCN; nominal_voltage 7200; }
object switch { name supply; phases ABCN; """ + ends + """ }
object switch { name branch; phases ABCN; from critical; to site; }
object load {
    name load1; phases ABCN; parent critical; nominal_voltage 7200;
    constant_power_A 22000+9000j; constant_power_B 14000+11000j; constant_power_C 16000+13000j;
}
""" + tie + fleet)
                    controller.SteinmetzController(path, 'Wye', 'critical', 1, 'I0', folder, recordStartingPower=False)
                    currents = controller.ReadCurrent(Path(folder, 'Node_current.csv'))
                    # Uncontrolled |I0| is 0.46 A. All three PV units can meet their requests.
                    self.assertLess(abs(sum(currents.values()) / 3), 1e-4)
