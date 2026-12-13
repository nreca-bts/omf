import math
import unittest

import numpy as np

from omf.solvers.mohca_cl.ISU_PINNbasedHCA import PINN_HC, _last_safe_kw, _max_voltage_deviation


class VoltageThresholdTests(unittest.TestCase):
    def test_invalid_prediction_in_any_bus_aborts_threshold_check(self):
        for invalid in (float('nan'), float('inf'), float('-inf'), -0.01):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'invalid squared voltage'):
                _max_voltage_deviation([1.06 ** 2, invalid])

    def test_finite_predictions_keep_original_threshold(self):
        for highest in (1.04, 1.06):
            with self.subTest(highest=highest):
                self.assertAlmostEqual(_max_voltage_deviation([0.99 ** 2, highest ** 2]), highest - 1)


class IowaCapacitySearchTests(unittest.TestCase):
    def test_baseline_at_or_above_limit_is_unknown(self):
        for peak in (1.05, 1.06):
            with self.subTest(peak=peak):
                def predict(kw):
                    self.assertEqual(kw, 0)
                    return [[1.0, peak ** 2]]
                self.assertTrue(math.isnan(_last_safe_kw(predict)))

    def test_safe_baseline_but_first_step_fails(self):
        def predict(kw):
            return [1.04 ** 2 if kw == 0 else 1.06 ** 2]
        self.assertEqual(_last_safe_kw(predict), 0)

    def test_first_crossing_in_any_bus_or_timestamp_stops_the_search(self):
        trials = []

        def predict(kw):
            trials.append(kw)
            # Equality is the Iowa stopping condition. No voltage rounding.
            peak = 1.05 if kw == 1.5 else 1.049999
            return [[1.02 ** 2, 1.03 ** 2], [peak ** 2, 1.01 ** 2]]

        self.assertEqual(_last_safe_kw(predict), 1.0)
        self.assertEqual(trials, [0, 0.5, 1.0, 1.5])

    def test_adjacent_predictions_use_their_own_precision(self):
        for dtype in (np.float32, np.float64):
            threshold = dtype(1.05 ** 2)
            below = np.nextafter(threshold, dtype(0))
            above = np.nextafter(threshold, dtype(2))
            for stop in (threshold, above):
                with self.subTest(dtype=dtype, stop=stop):
                    def predict(kw):
                        return np.array([below if kw == 0 else stop])
                    self.assertEqual(_last_safe_kw(predict, max_steps=1), 0)

    def test_final_trial_crosses_or_search_is_unresolved(self):
        self.assertEqual(_last_safe_kw(lambda kw: [(1 + kw / 10) ** 2], max_steps=1), 0)
        trials = []

        def flat(kw):
            trials.append(kw)
            return [1.0]

        with self.assertWarnsRegex(RuntimeWarning, 'no voltage crossing through 1 kW'):
            self.assertTrue(math.isnan(_last_safe_kw(flat, max_steps=2)))
        self.assertEqual(trials, [0, 0.5, 1.0])

    def test_crossing_beyond_one_megawatt_cannot_be_skipped(self):
        # Both a sustained crossing and a single violating step must stop
        # the search, even if a subsequent trial would pass again.
        for crosses in (lambda kw: kw >= 1000.5, lambda kw: kw == 1000.5):
            def predict(kw):
                return [1.06 ** 2 if crosses(kw) else 1.0]
            self.assertEqual(_last_safe_kw(predict), 1000.0)

    def test_final_default_trial_is_checked_and_is_not_a_capacity(self):
        def predict(kw):
            return [1.05 ** 2 if kw >= 50_000 else 1.0]

        self.assertEqual(_last_safe_kw(predict), 49_999.5)
        with self.assertWarnsRegex(RuntimeWarning, 'no voltage crossing through 50000 kW'):
            self.assertTrue(math.isnan(_last_safe_kw(lambda kw: [1.0])))

    def test_crossing_just_beyond_budget_requires_an_extra_trial(self):
        def predict(kw):
            return [1.05 ** 2 if kw >= 2.5 else 1.0]
        with self.assertWarnsRegex(RuntimeWarning, 'unknown'):
            self.assertTrue(math.isnan(_last_safe_kw(predict, max_steps=4)))
        self.assertEqual(_last_safe_kw(predict, max_steps=5), 2.0)

    def test_bad_trial_count_rejected_before_loading_or_training(self):
        for value in (True, 0, -1, 1.5, '100', None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'max_steps'):
                PINN_HC('unused.csv', 'unused-output.csv', max_steps=value)

    def test_invalid_prediction_cannot_become_a_limit(self):
        with self.assertRaisesRegex(ValueError, 'invalid squared voltage'):
            _last_safe_kw(lambda kw: [])
        for bad in (float('nan'), float('inf'), -0.01):
            for step in (0, 0.5):
                with self.subTest(bad=bad, step=step):
                    def predict(kw):
                        return [1.06 ** 2, bad] if kw == step else [1.0, 1.0]
                    with self.assertRaisesRegex(ValueError, 'invalid squared voltage'):
                        _last_safe_kw(predict)
