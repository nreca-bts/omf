import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from omf.models import storagePeakShave as storage

from omf.models.storagePeakShave import pulp24hrBattery


class PredictionDispatchTests(unittest.TestCase):
    def test_small_battery_shaves_the_same_amount_at_different_load_scales(self):
        # Sharing 0.2 kWh evenly over a flat day should reduce every hour's
        # peak, including the final hour, independent of the load baseline.
        for load in (1, 10000.1, 100000.1):
            with self.subTest(load=load):
                power, energy = pulp24hrBattery([load] * 24, .2, .2, 1)
                np.testing.assert_allclose(power, -.2 / 24, atol=1e-8)
                self.assertAlmostEqual(energy[-1], 0)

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


class PredictionHistoryTests(unittest.TestCase):
    def setUp(self):
        case = tempfile.TemporaryDirectory()
        self.addCleanup(case.cleanup)
        self.folder = Path(case.name)
        self.inputs = dict(modelType='storagePeakShave', mode='peakShave', dispatchStrategy='prediction',
                           cellCapacity=1, cellQuantity=1, cellCost=10, dischargeRate=1, chargeRate=1,
                           batteryCycleLife=5000, dodFactor=100, retailCost=.1, demandCharge=10,
                           discountRate=0, projYears=1, newModel='True', epochs='1',
                           histCurveDataFileName='history.csv')

    def test_january_peaks_a_year_apart_are_billed_separately(self):
        dates = pd.date_range('2022-01-15', periods=8760, freq='h')
        loads = [10.] * 8760
        loads[0], loads[-1] = 20., 15.

        def serve_peaks(day, *args):
            return [-1 if kw > 10 else 0 for kw in day], [1] * 24

        with patch.object(storage, '_prediction', return_value=(loads, loads, dates)), \
                patch.object(storage, 'pulp24hrBattery', side_effect=serve_peaks):
            report = storage.work(self.folder, self.inputs)
        self.assertEqual(report['monthlyDemand'], [20] + [10] * 11 + [15])
        self.assertEqual(report['netCashflow'], [-10, 20])
        self.assertEqual(report['billingMonths'][0], 'Jan 2022')
        self.assertEqual(report['billingMonths'][-1], 'Jan 2023')

    def history(self):
        dates = pd.date_range('2018-01-01', '2020-12-31 23:00', freq='h')
        dates = dates[~((dates.month == 2) & (dates.day == 29))]
        pd.DataFrame({'dates': dates, 'tempc': 10, 'load': np.r_[np.tile([10, 20], 8760),
                     np.full(8760, 10000)]}).to_csv(self.folder / 'history.csv', index=False)

    def test_new_network_does_not_scale_by_future_load_and_chart_skips_leap_day(self):
        self.history()
        report = {}
        stub = ([0.] * 8760, {'train': 2., 'test': 3.})
        with patch.object(storage.fc, 'neural_net_predictions', return_value=stub) as predict, \
                patch.object(storage, '_publishNetwork', create=True):
            storage._prediction(self.folder, self.inputs, report)
        features = predict.call_args.args[0]
        # 10 kW is one standard deviation below the 15 kW training mean.
        self.assertAlmostEqual(features['load_prev_n'].iloc[24], -1)
        march = 59 * 24
        self.assertEqual(report['timestamps'][march] - report['timestamps'][march - 1], 25 * 3600000)

    def test_new_network_requires_at_least_one_epoch(self):
        self.history()
        with patch.object(storage.fc, 'neural_net_predictions') as predict:
            with self.assertRaisesRegex(ValueError, 'epoch'):
                storage._prediction(self.folder, dict(self.inputs, epochs='0'), {})
            predict.assert_not_called()

    def test_invalid_forecast_does_not_replace_an_existing_export(self):
        self.history()
        file = self.folder / 'neural_net_model.h5'
        file.write_bytes(b'previous')
        for bad, error in [([0.] * 8759, 0.), ([0.] * 8760, np.nan)]:
            stub = (bad, {'test': error, 'train': 1.})
            with self.subTest(hours=len(bad)), \
                    patch.object(storage.fc, 'neural_net_predictions', return_value=stub), \
                    patch.object(storage, '_publishNetwork', create=True) as publish:
                with self.assertRaisesRegex(ValueError, 'Prediction'):
                    storage._prediction(self.folder, self.inputs, {})
                publish.assert_not_called()
                self.assertEqual(file.read_bytes(), b'previous')
