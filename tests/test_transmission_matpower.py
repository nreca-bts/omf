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

    def test_reject_partial_or_inconsistent_tables(self):
        for text in ['% mpc.bus = [', 'mpc.bus = [1 3];', CASE.replace('1 7 .01', '1 8 .01'),
                     CASE.replace('7.0 1', '1 1'), CASE.replace("='2'", "='1'")]:
            with self.subTest(text=text), self.assertRaises(ValueError):
                transmission.parse(text, filePath=False)
