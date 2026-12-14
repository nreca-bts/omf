"""MATPOWER and CIM conversion checks."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from omf.solvers import transmission


CASE = """function mpc = sample
% mpc.baseMVA = 10;
mpc.version='2'; mpc.baseMVA=5e1;
mpc.bus=[1,3,0,0,0,0,1,1,0,115,1,1.05,.95;  % slack
 7.0 1 0 0 0 0 ...
 1 1 0 115 1 1.05 0.95];
mpc.gen = [1e0 0 0 Inf -Inf 1 100 1 100 0];
mpc.branch = [1 7 .01 .03 0 1 1 1 0 0 1 -360 360];
"""


class MatpowerTests(unittest.TestCase):
    def test_round_trip(self):
        network = transmission.parse(CASE, filePath=False)
        self.assertEqual(float(network['baseMVA']), 50)
        self.assertEqual(network['gen']['1']['bus'], '1')
        self.assertEqual(network['gen']['1']['apf'], '0')
        self.assertEqual(network['bus']['2']['bus_i'], '7')
        self.assertEqual(transmission.parse(transmission.write(network), filePath=False), network)

    def test_generator_cost_curves_stay_with_their_units(self):
        case = CASE.replace('1e0 0 0 Inf -Inf 1 100 1 100 0',
                            '1 0 0 10 -10 1 100 1 100 0; 7 0 0 20 -20 1 100 1 80 0')
        case += """mpc.gencost = [
2 0 0 3 .02 10 0 0;
1 0 0 2 0 0 80 500;
2 0 0 2 1 0 0 0;
2 0 0 2 2 0 0 0];
"""
        network = transmission.parse(case, filePath=False)
        self.assertEqual(network['gen']['2']['gencost'], '1 0 0 2 0 0 80 500')
        self.assertEqual(network['gen']['2']['gencostQ'], '2 0 0 2 2 0 0 0')
        network['gen'].pop('1')
        restored = transmission.parse(transmission.write(network), filePath=False)
        self.assertEqual(restored['gen']['1'], network['gen']['2'])

    def test_reject_partial_or_inconsistent_tables(self):
        for text in ['% mpc.bus = [', 'mpc.bus = [1 3];', CASE.replace('1 7 .01', '1 8 .01'),
                     CASE.replace('7.0 1', '1 1'), CASE.replace("='2'", "='1'")]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                transmission.parse(text, filePath=False)

    def test_edited_network_has_the_same_bus_identity_checks_as_import(self):
        # A saved OMT can bypass the .m parser. PYPOWER converts fractional
        # bus references to integers when it builds its internal lookup.
        for field, key, value in [('bus', 'bus_i', '7.5'), ('bus', 'bus_i', '1.0'),
                                  ('gen', 'bus', '1.5'), ('branch', 'tbus', '18')]:
            with self.subTest(field=field, key=key, value=value):
                net = transmission.parse(CASE, filePath=False)
                net[field]['2' if field == 'bus' else '1'][key] = value
                with self.assertRaisesRegex(ValueError, 'bus'):
                    transmission.netToPpc(net)

    def test_branch_status_cannot_change_the_series_impedance(self):
        # PYPOWER multiplies the branch admittance by the status value.
        for field, column, value in [('branch', 'status', '2'), ('bus', 'type', '0')]:
            with self.subTest(field=field):
                net = transmission.parse(CASE, filePath=False)
                net[field]['1'][column] = value
                with self.assertRaisesRegex(ValueError, column):
                    transmission.netToPpc(net)
        with self.assertRaisesRegex(ValueError, 'status'):
            transmission.parse(CASE.replace('1 -360', '2 -360'), filePath=False)

    def test_pandapower_coordinates_follow_the_exported_bus_numbers(self):
        import pandapower as pp

        grid = pp.create_empty_network()
        pp.create_bus(grid, vn_kv=13.8, index=14, geodata=(1, 2))
        pp.create_bus(grid, vn_kv=13.8, index=21, geodata=(3, 4))
        pp.create_ext_grid(grid, bus=14)
        pp.create_line_from_parameters(grid, 14, 21, 1, .1, .2, 0, .5)
        buses = transmission._pandapower_net_to_omt(grid)['bus'].values()
        self.assertEqual({bus['bus_i']: (bus['longitude'], bus['latitude']) for bus in buses},
                         {'1': (1, 2), '2': (3, 4)})

    def test_cim_transformer_no_load_loss_and_partial_diagram(self):
        import pandapower as pp
        from omf.models import transmission as model
        from pypower.api import ppoption, runpf

        grid = pp.create_empty_network(sn_mva=100)
        high = pp.create_bus(grid, vn_kv=110, index=14, geodata=(1, 2))
        low = pp.create_bus(grid, vn_kv=10, index=21)
        pp.create_ext_grid(grid, high, vm_pu=1.02)
        pp.create_transformer_from_parameters(
            grid, high, low, sn_mva=40, vn_hv_kv=110, vn_lv_kv=10, vkr_percent=.5,
            vk_percent=12, pfe_kw=80, i0_percent=.3, tap_side='hv', tap_neutral=0,
            tap_min=-5, tap_max=5, tap_pos=2, tap_step_percent=2.5, tap_changer_type='Ratio')
        network = transmission._pandapower_net_to_omt(grid)
        locations = [(bus['longitude'], bus['latitude']) for bus in network['bus'].values()]
        self.assertEqual(locations[0], (1, 2))
        self.assertNotEqual(locations[1], locations[0])
        with TemporaryDirectory() as folder:
            transmission.save(network, Path(folder, 'transformer.omt'))
            table = model.work(folder, {})['tableData']
        # On the 40 MVA transformer base, open circuit leaves half the
        # series impedance in front of the magnetizing admittance.
        z = complex(.005, (.12**2 - .005**2)**.5)
        y = complex(.002, -(.003**2 - .002**2)**.5)
        source = 40 * (1.02 / 1.05)**2 / (z / 2 + 1 / y).conjugate()
        self.assertAlmostEqual(-table['powerReal'][1][0], source.real)
        self.assertAlmostEqual(-table['powerReact'][1][0], source.imag)
        self.assertEqual(table['powerReal'][1][1], 0)
        exported = transmission.parse(transmission.write(network), filePath=False)
        solved, ok = runpf(transmission.netToPpc(exported), ppoption(VERBOSE=0, OUT_ALL=0))
        self.assertTrue(ok)
        self.assertAlmostEqual(solved['gen'][0, 1], source.real)
        self.assertAlmostEqual(solved['bus'][1, 7], table['volts'][1][1])

    def test_branch_shunts_follow_in_service_ends_and_do_not_accumulate(self):
        from pypower.idx_bus import GS, BS

        network = transmission.parse(CASE, filePath=False)
        network['bus']['1']['Gs'] = '1'
        branch = network['branch']['1']
        branch.update(branch_g=.04, branch_g_asym=.02, branch_b_asym=-.08)
        for _ in range(2):
            buses = transmission.netToPpc(network)['bus']
            self.assertEqual(buses[:, GS].tolist(), [2, 1.5])
            self.assertEqual(buses[:, BS].tolist(), [0, -2])
        branch['status'] = '0'
        self.assertEqual(transmission.netToPpc(network)['bus'][:, GS].tolist(), [1, 0])
        branch['status'] = '1'
        network['bus']['2']['type'] = '4'
        self.assertEqual(transmission.netToPpc(network)['bus'][:, GS].tolist(), [1, 0])

    def test_external_grid_limits_apply_to_the_imported_slack(self):
        import pandapower as pp
        from omf.models import transmission as model

        grid = pp.create_empty_network(sn_mva=100)
        source = pp.create_bus(grid, 110, geodata=(1, 2))
        load = pp.create_bus(grid, 110, geodata=(3, 4))
        pp.create_ext_grid(grid, source, index=3, in_service=False, max_q_mvar=1)
        pp.create_ext_grid(grid, source, index=20, min_q_mvar=-40, max_q_mvar=40,
                           min_p_mw=-75, max_p_mw=100)
        pp.create_line_from_parameters(grid, source, load, 1, .1, .2, 0, .5)
        pp.create_load(grid, load, p_mw=10, q_mvar=3)
        for bound, expected in [(40, 40), (float('nan'), 1e9), (0, 0)]:
            with self.subTest(bound=bound), TemporaryDirectory() as folder:
                grid.ext_grid.loc[20, 'max_q_mvar'] = bound
                network = transmission._pandapower_net_to_omt(grid)
                slack = network['gen']['1']
                self.assertEqual([float(slack[k]) for k in ('Pmin', 'Pmax', 'Qmin', 'Qmax')],
                                 [-75, 100, -40, expected])
                transmission.save(network, Path(folder, 'grid.omt'))
                if bound == 0:
                    with self.assertRaisesRegex(ValueError, 'Reactive limits'):
                        model.work(folder, {'genLimits': 1})
                else:
                    result = model.work(folder, {'genLimits': 1})
                    self.assertEqual(result['limitedBuses'], [])
                    self.assertAlmostEqual(result['tableData']['powerReact'][1][0], -3, places=2)

    def test_hvdc_terminal_power_losses_and_voltage_survive_import(self):
        import pandapower as pp
        from pypower.api import ppoption, runpf

        grid = pp.create_empty_network(sn_mva=100)
        source, sending, receiving = pp.create_buses(grid, 3, 110)
        pp.create_ext_grid(grid, source)
        for bus in (sending, receiving):
            pp.create_line_from_parameters(grid, source, bus, 10, .1, .2, 0, .5)
        pp.create_dcline(grid, sending, receiving, p_mw=20, loss_percent=2, loss_mw=.1,
                         vm_from_pu=1.01, vm_to_pu=1.02, max_p_mw=25)
        pp.create_dcline(grid, receiving, sending, p_mw=10, loss_percent=0, loss_mw=0,
                         vm_from_pu=1, vm_to_pu=1, in_service=False)
        for _ in range(2):
            network = transmission._pandapower_net_to_omt(grid)
            self.assertEqual(len(grid.gen), 0)
            self.assertEqual(len(network['gen']), 3)
        case = transmission.parse(transmission.write(network), filePath=False)
        solved, ok = runpf(transmission.netToPpc(case), ppoption(VERBOSE=0, OUT_ALL=0))
        self.assertTrue(ok)
        self.assertAlmostEqual(solved['bus'][sending, 7], 1.01)
        self.assertAlmostEqual(solved['bus'][receiving, 7], 1.02)
        self.assertEqual({int(g[0]): g[1] for g in solved['gen'] if g[0] != 1},
                         {sending + 1: -20, receiving + 1: 19.5})
