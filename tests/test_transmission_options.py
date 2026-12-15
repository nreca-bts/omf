"""Small case9 checks for the transmission model's simulation controls."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from omf.models import transmission


class TransmissionSettingsTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.model = str(Path(temp.name) / 'case')
        self.assertTrue(transmission.new(self.model))

    def test_dc_balances_without_losses_or_reactive_results(self):
        result = transmission.work(self.model, {'model': 'DC'})
        table = result['tableData']
        self.assertAlmostEqual(table['powerReal'][1][0], -67)
        self.assertEqual(table['powerReact'][1], [None] * 9)
        self.assertEqual(table['volts'][1], [1] * 9)
        self.assertEqual(len(table['angles'][1]), 9)

    def test_fast_decoupled_without_pq_buses_solves_generator_angles(self):
        path = Path(self.model) / 'case9.omt'
        case = json.loads(path.read_text())
        case['bus'] = {'1': case['bus']['1'], '2': dict(case['bus']['2'], bus_i='7', Pd='75')}
        case['gen'] = {'1': case['gen']['1'], '2': dict(case['gen']['2'], bus='7')}
        case['branch'] = {'1': dict(case['branch']['1'], tbus='7')}
        path.write_text(json.dumps(case))
        reference = transmission.work(self.model, {'algorithm': 'NR'})['tableData']
        for algorithm in ['FDXB', 'FDBX']:
            with self.subTest(algorithm=algorithm):
                table = transmission.work(self.model, {'algorithm': algorithm})['tableData']
                self.assertEqual(table['angles'][0], ['bus0', 'bus6'])
                self.assertAlmostEqual(table['angles'][1][1], 2.905454, places=5)
                self.assertAlmostEqual(table['powerReal'][1][0], 88, places=5)
                for key in table:
                    for actual, expected in zip(table[key][1], reference[key][1]):
                        self.assertAlmostEqual(actual, expected, places=5)
                with self.assertRaisesRegex(ValueError, 'converge'):
                    transmission.work(self.model, {'algorithm': algorithm, 'iteration': '1'})

    def test_enforce_reactive_limit_and_select_network(self):
        folder = Path(self.model)
        case = json.loads((folder / 'case9.omt').read_text())
        case['gen']['2']['Qmax'] = '0'
        case['bus']['10'] = dict(case['bus']['5'], bus_i='10')
        (folder / 'limited.omt').write_text(json.dumps(case))
        for mode in ['1', '2']:
            result = transmission.work(self.model, {'networkName1': 'limited', 'genLimits': mode})
            self.assertEqual(result['limitedBuses'], [2])
            names, power = result['tableData']['powerReact']
            self.assertAlmostEqual(power[names.index('bus1')], 0, places=5)
            self.assertIsNone(result['tableData']['volts'][1][names.index('bus9')])

    def test_near_zero_voltage_root_does_not_win_on_a_stale_start(self):
        path = Path(self.model, 'case9.omt')
        case = json.loads(path.read_text())
        case['bus'] = {'1': case['bus']['1'], '2': dict(case['bus']['2'], type='1', Pd='10', Qd='5')}
        case['gen'] = {'1': case['gen']['1']}
        case['branch'] = {'1': dict(case['branch']['1'], tbus='2', r='.01', x='.03', b='0')}
        # For a constant PQ load on one impedance, the two voltage roots
        # have the same imaginary component and real parts summing to 1.
        import cmath
        drop = complex(.01, .03) * complex(.1, -.05)
        voltage = .5 + (.25 - drop.real - drop.imag**2)**.5 - 1j * drop.imag
        source = 100 * ((1 - voltage) / complex(.01, .03)).conjugate()
        for angle, magnitude in [(180, 1), (70, 1), (0, .2)]:
            with self.subTest(angle=angle, magnitude=magnitude):
                case['bus']['2'].update(Va=angle, Vm=magnitude)
                path.write_text(json.dumps(case))
                table = transmission.work(self.model, {'iteration': 25})['tableData']
                self.assertAlmostEqual(table['volts'][1][1], abs(voltage), places=6)
                self.assertAlmostEqual(table['angles'][1][1], cmath.phase(voltage) * 180 / cmath.pi, places=5)
                self.assertAlmostEqual(-table['powerReal'][1][0], source.real, places=5)
                self.assertAlmostEqual(-table['powerReact'][1][0], source.imag, places=5)

    def test_shunt_compensated_network_preserves_valid_initial_values(self):
        from pypower.api import case118
        import numpy as np

        case = case118()
        original = case118()
        transmission._startVoltages(case)
        # The no-load circuit is for initialization only. Retain line
        # charging and shunts in the solve and preserve credible guesses.
        np.testing.assert_array_equal(case['bus'], original['bus'])
        np.testing.assert_array_equal(case['branch'], original['branch'])

    def test_fixed_source_voltages_do_not_hide_invalid_power(self):
        path = Path(self.model, 'case9.omt')
        case = json.loads(path.read_text())
        case['bus'] = {'1': case['bus']['1'], '2': dict(case['bus']['2'], type='3')}
        case['gen'] = {'1': case['gen']['1'], '2': case['gen']['2']}
        case['branch'] = {'1': dict(case['branch']['1'], tbus='2', r='0', x='0')}
        for mode in ['AC', 'DC']:
            with self.subTest(mode=mode):
                path.write_text(json.dumps(case))
                with self.assertRaisesRegex(ValueError, 'impedance|reactance'):
                    transmission.work(self.model, {'model': mode})
                case['branch']['1']['status'] = '0'
                path.write_text(json.dumps(case))
                table = transmission.work(self.model, {'model': mode})['tableData']
                self.assertEqual(table['powerReal'][1], [0, 0])
                case['branch']['1']['status'] = '1'

    def test_iteration_limit_is_applied(self):
        for algorithm, code in [('NR', 1), ('FDXB', 2), ('FDBX', 3), ('GS', 4)]:
            options, _ = transmission._solverOptions(dict(algorithm=algorithm, tolerance='0.00001', iteration='4'))
            self.assertEqual(options['PF_ALG'], code)
            self.assertEqual(options['PF_TOL'], 1e-5)
            for key in ['PF_MAX_IT', 'PF_MAX_IT_FD', 'PF_MAX_IT_GS']:
                self.assertEqual(options[key], 4)
        with self.assertRaisesRegex(ValueError, 'converge'):
            transmission.work(self.model, {'iteration': '1'})

    def test_large_transformer_shift_rotates_voltage_without_changing_power(self):
        import pandapower as pp
        from omf.solvers import transmission as network

        grid = pp.create_empty_network(sn_mva=100)
        high = pp.create_bus(grid, 110, geodata=(1, 1))
        low = pp.create_bus(grid, 10, geodata=(2, 1))
        pp.create_ext_grid(grid, high, vm_pu=1.02, va_degree=7)
        pp.create_load(grid, low, p_mw=10, q_mvar=3)
        pp.create_transformer_from_parameters(
            grid, high, low, sn_mva=40, vn_hv_kv=110, vn_lv_kv=10, vkr_percent=.5,
            vk_percent=12, pfe_kw=80, i0_percent=.3)
        case = network._pandapower_net_to_omt(grid)
        case['bus'] = {'3': dict(case['bus']['2'], bus_i='13', type='4'), **case['bus']}
        path = Path(self.model, 'case9.omt')
        network.save(case, path)
        reference = transmission.work(self.model, {})['tableData']
        self.assertAlmostEqual(reference['volts'][1][2], 1.009288, places=5)
        self.assertAlmostEqual(reference['powerReal'][1][1], -10.095843, places=5)
        for shift, start in [(120, 0), (150, -2), (-150, 0)]:
            with self.subTest(shift=shift):
                case['branch']['1']['angle'] = str(shift)
                case['bus']['2']['Va'] = str(start)
                network.save(case, path)
                result = transmission.work(self.model, {})['tableData']
                self.assertIsNone(result['angles'][1][0])
                self.assertAlmostEqual(result['angles'][1][1], 7)
                self.assertAlmostEqual(result['angles'][1][2], reference['angles'][1][2] - shift, places=5)
                for key in ('volts', 'powerReal', 'powerReact'):
                    for actual, expected in zip(result[key][1][1:], reference[key][1][1:]):
                        self.assertAlmostEqual(actual, expected, places=5)
