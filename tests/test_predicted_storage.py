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

    def test_no_free_energy_across_days(self):
        day = [100] * 24
        power, energy = pulp24hrBattery(day, 6, 24, 1, 6, 24)
        self.assertEqual(sum(power), -24)
        tomorrow, _ = pulp24hrBattery(day, 6, 24, 1, 6, energy[-1])
        self.assertEqual(sum(tomorrow), 0)

    def test_grid_charge_includes_losses(self):
        power, energy = pulp24hrBattery([0] * 12 + [10] * 12, 2, 24, 0.8, 1, 0)
        self.assertAlmostEqual(energy[11], 9.6)
        self.assertAlmostEqual(sum(power[:12]), 12)
        self.assertAlmostEqual(sum(power[12:]), -9.6)
