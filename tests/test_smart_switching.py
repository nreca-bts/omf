import unittest

import pandas as pd

from omf.models import smartSwitching as model


class SmartSwitchingTests(unittest.TestCase):
    def setUp(self):
        self.outages = pd.DataFrame([
            ['01', '2024-02-29 00:00:00', '2024-02-29 02:00:00', 5],
            ['02', '2024-12-31 00:00:00', '2024-12-31 00:01:00', 3],
        ], columns=['Object Name', 'Start', 'Finish', 'Number customers affected'])

    def test_sustained_and_momentary(self):
        self.assertEqual(model.manualOutageStatsOutage(10, self.outages, '60.5'), (1, 0.5, 0.3))
        self.assertEqual(model.manualOutageStatsSmart(10, self.outages, '60', '01'), (0, 0, 0.3))
        self.assertEqual(model.manualOutageStatsOutage(10, self.outages.iloc[1:], 60), (0, 0, 0.3))
        self.assertEqual(model.manualOutageStatsOutage(10, self.outages.iloc[:0], 60), (0, 0, 0))
        self.assertNotIn('seconds', self.outages)

    def test_costs_use_customer_load_and_each_runs_events(self):
        before = model._events(self.outages)
        after = model._events(self.outages, '01')
        priced = model._outageCosts(before, 10, 0.25, 1.5, 0.01, 12.25)
        for actual, expected in zip(priced, (3.75, 72.60, 24.50, 100.85)):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual(model._outageCosts(after, 0, 0.25, None, 0.01, 12.25), (0, 0.60, 12.25, 12.85))
        unpriced = model._outageCosts(before, 10, 0.25, None, 0.01, 12.25)
        self.assertIsNone(unpriced[0])
        self.assertEqual(unpriced[1:3], priced[1:3])
        self.assertIsNone(unpriced[3])

    def test_first_fault_on_replaced_line(self):
        tree = {}
        self.assertEqual(model._addManualEvents(tree, 10, 2, self.outages, '01', 'TLG'), 3)
        self.assertEqual(tree['102']['name'], 'ManualEventGen_1')
        self.assertTrue(tree['102']['manual_outages'].startswith('"02, '))

    def test_invalid_report(self):
        with self.assertRaises(ValueError):
            model.manualOutageStatsOutage(0, self.outages, 60)
        with self.assertRaises(ValueError):
            model.manualOutageStatsOutage(10, self.outages.assign(Finish='2024-01-01'), 60)
