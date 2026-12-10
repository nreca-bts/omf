import unittest

from omf.models.storagePeakShave import pulp24hrBattery


class PredictionDispatchTests(unittest.TestCase):
    def test_midnight_and_1am_share_the_budget(self):
        power, stored = pulp24hrBattery([10, 10] + [0] * 22, 5, 5, 1)
        self.assertEqual(power, [-2.5, -2.5] + [0] * 22)
        self.assertEqual(stored, [2.5] + [0] * 23)

    def test_power_limit_leaves_unused_energy(self):
        power, stored = pulp24hrBattery([1] * 23 + [10], 2, 5, 1)
        self.assertEqual(power, [0] * 23 + [-2])
        self.assertEqual(stored, [5] * 23 + [3])
