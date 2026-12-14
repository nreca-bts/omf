"""Calendar and probability checks for forecastLoad without TensorFlow."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd

from omf.solvers import forecast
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
                inputs = {'newModel': 'False', 'tempCurveDataFileName': 'temps.csv'}
                for day in ('one', 'two', 'three'):
                    inputs[day + '_day_modelDataFileName'] = day + '.h5'
                prediction = ([100] * 24, None, {'train': 1, 'test': 1})
                with patch.object(forecastLoad, '_history', return_value=frame), \
                        patch.object(forecastLoad, 'inputText', return_value='3\n' * 72), \
                        patch.object(forecast, 'makeUsefulDf', return_value=(None, None)), \
                        patch.object(forecastLoad, '_loadPeakNetwork'), \
                        patch.object(forecast, 'neural_net_next_day', return_value=prediction):
                    result = forecastLoad._peakLikelihood('.', inputs)
                self.assertEqual(result['peak_percent_chance'], expected)
                self.assertEqual(result['predicted_peak'][1], previous)
                self.assertEqual(inputs['newModel'], 'False')
                chart = next(s for s in result['previous_months'] if s['name'] == 'forecast')
                self.assertEqual(chart['data'], [None] * (tomorrow.day - 1) * 24 + [100] * 72)

    def test_partial_day_retains_measured_peak_and_export_forecast_band(self):
        dates = pd.date_range('2023-07-01', '2024-07-03 23:00', freq='h')
        dates = dates[dates != pd.Timestamp('2024-07-02 19:00')]
        loads = np.where(dates == pd.Timestamp('2024-07-02 07:00'), 200., 50.)
        frame = pd.DataFrame(dict(dates=dates, load=loads, tempc=15., year=dates.year,
                                  month=dates.month, day=dates.day, hour=dates.hour))
        inputs = dict(newModel='False', tempCurveDataFileName='weather.csv')
        inputs.update({f'{day}_day_modelDataFileName': f'{day}.h5' for day in ('one', 'two', 'three')})
        prediction = ([-10.] * 23 + [100.], None, {'train': 0., 'test': 0.})
        with patch.object(forecastLoad, '_history', return_value=frame), \
                patch.object(forecastLoad, 'inputText', return_value='15\n' * 72), \
                patch.object(forecast, 'makeUsefulDf', return_value=(None, None)), \
                patch.object(forecastLoad, '_loadPeakNetwork'), \
                patch.object(forecast, 'neural_net_next_day', return_value=prediction):
            result = forecastLoad._peakLikelihood('.', inputs)
        self.assertEqual(result['predicted_peak'][1], 200.)
        plots = {s['name']: s['data'] for s in result['previous_months']}
        self.assertEqual(plots[2024][31], 200.)
        self.assertIsNone(plots[2024][43])
        np.testing.assert_allclose(plots['uncertainty'][3 * 24], [-10.202, -9.798])


class PeakNetworkTests(unittest.TestCase):
    class Network:
        def predict(self, features, verbose):
            return np.full((len(features), 24), 90.)

        def evaluate(self, features, targets, verbose):
            # Keras MAPE substitutes epsilon for zero, making one outage dominate.
            return 100 * np.mean(np.abs(targets - 90.) / np.maximum(np.abs(targets), 1e-7))

    def test_zero_readings_do_not_inflate_peak_uncertainty(self):
        targets = np.full((9000, 24), 100.)
        targets[0, 0] = targets[-100, 1] = 0
        predictions, _, accuracy = forecast.neural_net_next_day(
            targets[..., None], targets, model=self.Network(), structure='3D')
        self.assertEqual(predictions, [90.] * 24)
        for score in accuracy.values():
            self.assertAlmostEqual(score, 10.)

    def test_unusable_peak_forecasts_stop_before_saving(self):
        targets = np.ones((9000, 24))
        for width, value in [(1, 5.), (24, np.nan)]:
            with self.subTest(width=width), TemporaryDirectory() as folder, \
                    patch.object(forecast, 'train_neural_net') as train:
                network = train.return_value
                network.predict.side_effect = lambda x, verbose: np.full((len(x), width), value)
                with self.assertRaisesRegex(ValueError, '24 finite'):
                    forecast.neural_net_next_day(targets[..., None], targets, structure='3D', save_file=Path(folder) / 'new.h5')
                network.save.assert_not_called()

    def test_no_score_without_nonzero_observations_in_each_split(self):
        targets = np.ones((9000, 24))
        targets[-8784:-24] = 0
        with self.assertRaisesRegex(ValueError, 'nonzero'):
            forecast.neural_net_next_day(targets[..., None], targets, model=self.Network(), structure='3D')

    def test_failed_export_does_not_mix_old_and_new_networks(self):
        dates = pd.date_range('2023-07-01', '2024-07-03 23:00', freq='h')
        frame = pd.DataFrame(dict(dates=dates, load=90., tempc=15., year=dates.year,
                                  month=dates.month, day=dates.day, hour=dates.hour))
        targets = np.full((9000, 24), 100.)
        inputs = dict(mode='peakLikelihood', newModel='True', epochs='1', tempCurveDataFileName='temps.csv')
        inputs.update({f'{day}_day_modelDataFileName': f'{day}.h5' for day in ('one', 'two', 'three')})
        with TemporaryDirectory() as folder, patch.object(forecastLoad, '_history', return_value=frame), \
                patch.object(forecastLoad, 'inputText', return_value='3\n' * 72), \
                patch.object(forecast, 'makeUsefulDf', return_value=(targets[..., None], targets)), \
                patch.object(forecast, 'train_neural_net', return_value=self.Network()) as train:
            files = [Path(folder, f'{day}.h5') for day in ('one', 'two', 'three')]
            for path in files:
                path.write_text('old')

            saves = []
            def save(path):
                Path(path).write_text('new')
                saves.append(path)
                if len(saves) == 3:
                    raise OSError('export failed')

            train.return_value.save = save
            with self.assertRaisesRegex(OSError, 'export failed'):
                forecastLoad.work(folder, inputs)
            self.assertEqual([path.read_text() for path in files], ['old'] * 3)
            self.assertEqual(inputs['newModel'], 'True')
            forecastLoad.work(folder, inputs)
            self.assertEqual([path.read_text() for path in files], ['new'] * 3)
            self.assertEqual(inputs['newModel'], 'False')

    def test_do_not_overwrite_networks_with_untrained_weights(self):
        inputs = dict(mode='peakLikelihood', newModel='True', epochs='0')
        with self.assertRaisesRegex(ValueError, 'epoch'):
            forecastLoad.work('.', inputs)

    def test_do_not_shift_weather_after_a_missing_hour(self):
        inputs = dict(mode='peakLikelihood', newModel='False')
        with patch.object(forecastLoad, '_history'), \
                patch.object(forecastLoad, 'inputText', return_value='3\n' * 24 + '\n' + '4\n' * 48), \
                self.assertRaisesRegex(ValueError, '72 hourly'):
            forecastLoad.work('.', inputs)
