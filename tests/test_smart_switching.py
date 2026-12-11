import unittest

import numpy as np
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

    def test_distribution_charts_follow_gridlabd_event_parameters(self):
        # Analytical medians for symmetric laws, the exponential rate, and known shape/scale pairs.
        cases = [('UNIFORM', 3, 7, 5), ('NORMAL', 10, 2, 10), ('LOGNORMAL', 1, 2, np.e),
                 ('BETA', 2, 2, .5), ('TRIANGLE', 3, 7, 5), ('GAMMA', 1, 5, 5*np.log(2)),
                 ('WEIBULL', 5, 2, 5*np.sqrt(np.log(2))), ('EXPONENTIAL', 3.858e-7, 0, np.log(2)/3.858e-7)]
        for dist, first, second, median in cases:
            with self.subTest(dist=dist):
                trace = model.distributiongraph(dist, str(first), str(second), 'Failure')
                self.assertEqual(len(trace.x), len(trace.y))
                self.assertTrue(np.isfinite(trace.y).all())
                self.assertAlmostEqual(np.median(trace.x), median)
        pareto = model.distributiongraph('PARETO', 3, 2, 'Restoration')
        self.assertGreater(min(pareto.x), 3)
        np.testing.assert_allclose(pareto.y, 18 / np.asarray(pareto.x)**3)
        bernoulli = model.distributiongraph('BERNOULLI', .25, 0, 'Failure')
        self.assertEqual(list(bernoulli.x), [0, 1])
        self.assertEqual(list(bernoulli.y), [.75, .25])
