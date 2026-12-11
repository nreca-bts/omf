"""MATPOWER import and export examples using a nonconsecutive bus number."""
import unittest

from omf import transmission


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
