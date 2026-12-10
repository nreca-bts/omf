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

    def test_iteration_limit_is_applied(self):
        for algorithm, code in [('NR', 1), ('FDXB', 2), ('FDBX', 3), ('GS', 4)]:
            options, _ = transmission._solverOptions(dict(algorithm=algorithm, tolerance='0.00001', iteration='4'))
            self.assertEqual(options['PF_ALG'], code)
            self.assertEqual(options['PF_TOL'], 1e-5)
            for key in ['PF_MAX_IT', 'PF_MAX_IT_FD', 'PF_MAX_IT_GS']:
                self.assertEqual(options[key], 4)
        with self.assertRaisesRegex(ValueError, 'converge'):
            transmission.work(self.model, {'iteration': '1'})
