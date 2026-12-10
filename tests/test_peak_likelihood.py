"""Calendar and probability checks for forecastLoad without TensorFlow."""

import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from omf import forecast
from omf.models import forecastLoad


class PeakLikelihoodTests(unittest.TestCase):
    def test_three_equal_peaks_and_strict_ties(self):
        probability = forecastLoad._peakProbability
        self.assertAlmostEqual(probability(None, [1, 1, 1], [1, 1, 1]), 1 / 3)
        self.assertAlmostEqual(probability(1, [1, 1, 1], [1, 1, 1]), 7 / 24)
        self.assertEqual(probability(None, [1, 1], [0, 0]), 0)
        self.assertEqual(probability(1, [2], [0]), 1)

    def test_last_window_covers_midnight_through_hour_23(self):
        dates = pd.date_range('2023-12-31', periods=48, freq='h')
        frame = pd.DataFrame({'dates': dates, 'load': np.arange(48), 'tempc': dates.hour})
        features, targets = forecast.makeUsefulDf(frame, noise=0, structure='3D')
        self.assertEqual(len(features), 25)
        np.testing.assert_array_equal(targets[-1], np.arange(24, 48))

    def test_keep_72_hours_but_compare_only_this_month(self):
        for start, expected, previous in [
            ('2024-12-30', 50.0, 90), ('2024-12-31', 100.0, 90),
            ('2025-01-01', 33.33, None), ('2024-02-29', 100.0, 90)
        ]:
            with self.subTest(start=start):
                tomorrow = pd.Timestamp(start)
                dates = pd.date_range(end=tomorrow - pd.Timedelta(hours=1), periods=366 * 24, freq='h')
                frame = pd.DataFrame({
                    'dates': dates, 'load': 90, 'tempc': 3, 'year': dates.year,
                    'month': dates.month, 'day': dates.day, 'hour': dates.hour,
                })
                inputs = {'newModel': 'True', 'epochs': '1', 'tempCurveDataFileName': 'temps.csv'}
                for day in ('one', 'two', 'three'):
                    inputs[day + '_day_modelDataFileName'] = day + '.h5'
                prediction = ([100] * 24, None, {'train': 1, 'test': 1})
                with patch.object(forecastLoad, '_history', return_value=frame), \
                        patch.object(forecastLoad, 'inputText', return_value='3\n' * 72), \
                        patch.object(forecast, 'makeUsefulDf', return_value=(None, None)), \
                        patch.object(forecast, 'neural_net_next_day', return_value=prediction):
                    result = forecastLoad._peakLikelihood('.', inputs)
                self.assertEqual(result['peak_percent_chance'], expected)
                self.assertEqual(result['predicted_peak'][1], previous)
                self.assertEqual(inputs['newModel'], 'False')
                chart = next(s for s in result['previous_months'] if s['name'] == 'forecast')
                self.assertEqual(chart['data'], [None] * (tomorrow.day - 1) * 24 + [100] * 72)
