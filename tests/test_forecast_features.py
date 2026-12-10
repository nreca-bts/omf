"""Forecast feature and holdout checks without TensorFlow."""
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from omf import forecast


class ForecastFeatureTests(unittest.TestCase):
    def test_train_and_test_targets_never_overlap(self):
        windows = np.lib.stride_tricks.sliding_window_view(np.arange(9000), 24)
        with patch.object(forecast, 'train_neural_net') as train:
            network = train.return_value
            network.predict.return_value = windows[-1:]
            forecast.neural_net_next_day(windows[..., None], windows, structure='3D')
        training = train.call_args.args[1]
        test = network.evaluate.call_args_list[0].args[1]
        self.assertEqual(len(test), 8760)
        self.assertEqual(training.max() + 1, test.min())
        self.assertEqual(test.max() + 1, windows[-1, 0])

    def test_constant_features_do_not_poison_the_network(self):
        dates = pd.date_range('2024-02-28', periods=72, freq='h')
        history = pd.DataFrame({'dates': dates, 'load': 5., 'tempc': 10.})
        features, actual = forecast.makeUsefulDf(history, noise=0)
        self.assertTrue((features[['load_prev_n', 'l23', 'years_n', 'temp_n', 'temp_n^2']] == 0).all().all())
        self.assertTrue((actual == 5).all())

    def test_sliced_history_retains_its_index(self):
        dates = pd.date_range('2023-12-31', periods=72, freq='h')
        history = pd.DataFrame({'dates': dates, 'load': np.arange(72), 'tempc': dates.hour},
                               index=dates)
        features, actual = forecast.makeUsefulDf(history, noise=0)
        self.assertTrue(features.index.equals(actual.index))
        self.assertTrue(features.loc[dates[27], 'hour_3'])
        self.assertAlmostEqual(features.loc[dates[27], 'load_prev_n'],
                               (3 - actual.mean()) / actual.std(ddof=0))
        windows, targets = forecast.makeUsefulDf(history, noise=0, structure='3D')
        self.assertEqual(len(windows), len(targets))
        self.assertTrue(np.isfinite(windows).all())
