"""Forecast feature and holdout checks without TensorFlow."""
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd

from omf.solvers import forecast
from omf.models import forecastLoad


class HistoryTests(unittest.TestCase):
    def setUp(self):
        dates = pd.date_range('2020-01-01', periods=26280, freq='h')
        self.history = pd.DataFrame({'year': dates.year, 'month': dates.month, 'day': dates.day,
                                     'hour': dates.hour, 'load': np.arange(len(dates)), 'tempc': 1.})

    def test_bad_values_stop_before_scaling_or_date_conversion(self):
        for key, value in [('tempc', np.inf), ('load', np.nan), ('month', 1.01),
                           ('day', np.nan), ('hour', 0.5)]:
            with self.subTest(key=key), patch.object(pd, 'read_csv', return_value=self.history.astype(float)) as read:
                read.return_value.loc[0, key] = value
                with self.assertRaisesRegex(ValueError, 'bad history'):
                    forecastLoad._history('.', {'file': 'history.csv'}, 'file', 'bad history')

    def test_backtest_chart_respects_a_missing_day_and_upload_order(self):
        history = self.history.copy()
        history['dates'] = pd.to_datetime(history[['year', 'month', 'day', 'hour']])
        history.loc[20000:, 'dates'] += pd.Timedelta(days=1)
        inputs = dict(demandTempDataFileName='demand.csv', simStartDate='2020-01-01',
                      rollingWindow=2, upBound=1.05, lowBound=0.95, alpha=.95, beta=.05)
        with TemporaryDirectory() as folder, patch.object(pd, 'read_csv', return_value=pd.DataFrame([[5, 2]] * 337)), \
                patch.object(forecastLoad, '_history', return_value=history.iloc[::-1]), \
                patch.object(forecast, 'neural_net_predictions', return_value=([5.] * 8760, {'test': 1})):
            result = forecastLoad.work(folder, inputs)
        self.assertEqual(result['actual_nn'], history.load.iloc[-8760:].tolist())
        chart = pd.to_datetime(result['timestamps_nn'], unit='ms')
        self.assertEqual(list(chart), history.dates.iloc[-8760:].tolist())


class ForecastFeatureTests(unittest.TestCase):
    def test_train_and_test_targets_never_overlap(self):
        windows = np.lib.stride_tricks.sliding_window_view(np.arange(9000), 24)
        with patch.object(forecast, 'train_neural_net') as train:
            network = train.return_value
            network.predict.side_effect = lambda x, verbose: x[..., 0]
            forecast.neural_net_next_day(windows[..., None], windows, structure='3D')
        training = train.call_args.args[1]
        test = network.predict.call_args_list[0].args[0][..., 0]
        self.assertEqual(len(test), 8760)
        self.assertEqual(training.max() + 1, test.min())
        self.assertEqual(test.max() + 1, windows[-1, 0])

    def test_constant_features_do_not_poison_the_network(self):
        dates = pd.date_range('2024-02-28', periods=72, freq='h')
        history = pd.DataFrame({'dates': dates, 'load': 5., 'tempc': 10.})
        features, actual = forecast.makeUsefulDf(history, noise=0)
        self.assertTrue((features[['load_prev_n', 'l23', 'years_n', 'temp_n', 'temp_n^2']] == 0).all().all())
        self.assertTrue((actual == 5).all())

    def test_missing_hour_does_not_shift_later_daily_load_profiles(self):
        dates = pd.date_range('2024-03-01', periods=96, freq='h')
        history = pd.DataFrame({'dates': dates, 'load': np.arange(96), 'tempc': 10.}, index=dates)
        history = history.drop(dates[4])
        features, load = forecast.makeUsefulDf(history, noise=0)
        profile = features.loc['2024-03-04 12:00', [f'l{i}' for i in range(24)]].to_numpy(dtype=float)
        np.testing.assert_allclose(profile * load.std(ddof=0) + load.mean(), history.loc['2024-03-03', 'load'])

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


class NeuralBacktestTests(unittest.TestCase):
    def test_a_future_load_spike_cannot_change_earlier_training_features(self):
        dates = pd.date_range("2021-01-01", periods=3 * 8760, freq="h")
        history = pd.DataFrame({"dates": dates, "load": 10. + dates.hour, "tempc": dates.hour})
        inputs = dict(demandTempDataFileName="demand.csv", simStartDate="2020-01-01",
                      rollingWindow=2, upBound=1.05, lowBound=0.95, alpha=.95, beta=.05)
        with TemporaryDirectory() as folder, patch.object(pd, "read_csv", return_value=pd.DataFrame([[5, 2]] * 337)), \
                patch.object(forecastLoad, "_history", return_value=history), \
                patch.object(np.random, "normal", return_value=np.zeros(len(history))), \
                patch.object(forecast, "neural_net_predictions", return_value=([5.] * 8760, {"test": 1})) as predict:
            forecastLoad.work(folder, inputs)
            original = predict.call_args.args[0]
            history.loc[len(history) - 1, ["load", "tempc"]] = [1e6, 50]
            forecastLoad.work(folder, inputs)
        revised = predict.call_args.args[0]
        pd.testing.assert_frame_equal(original.iloc[:-1], revised.iloc[:-1])
        self.assertNotEqual(original["temp_n"].iloc[-1], revised["temp_n"].iloc[-1])

    def test_plotted_loads_are_the_predictions_that_were_scored(self):
        class Network:
            calls = 0

            def predict(self, x, verbose):
                self.calls += 1
                return np.full((len(x), 1), self.calls, dtype=float)

        loads = pd.Series(np.ones(8760 + 24))
        predictions, scores = forecast.neural_net_predictions(loads.to_frame(), loads, model=Network())
        self.assertEqual(scores["test"], forecast.MAPE(predictions, loads.iloc[-8760:]))
