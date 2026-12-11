import unittest

from omf.solvers.mohca_cl.ISU_PINNbasedHCA import _max_voltage_deviation


class VoltageThresholdTests(unittest.TestCase):
    def test_invalid_prediction_in_any_bus_aborts_threshold_check(self):
        for invalid in (float('nan'), float('inf'), float('-inf'), -0.01):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'invalid squared voltage'):
                _max_voltage_deviation([1.06 ** 2, invalid])

    def test_finite_predictions_keep_original_threshold(self):
        for highest in (1.04, 1.06):
            with self.subTest(highest=highest):
                self.assertAlmostEqual(_max_voltage_deviation([0.99 ** 2, highest ** 2]), highest - 1)
