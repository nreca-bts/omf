import unittest

import numpy as np
import pandas as pd

from omf.models import derUtilityCost as der, wteFeasibility as wte


class DemandTariffTests(unittest.TestCase):
    def setUp(self):
        self.times = pd.date_range('2018-01-01', periods=8760, freq='h')
        self.months = [(0, 744), (744, 1416)]
        self.load = np.full(8760, 10.)
        self.load[[23, 744]] = [15, 20]

    def test_repeated_period_and_additional_facility_charge(self):
        weekdays = [[0] * 12 + [1] * 12] * 12
        tariff = dict(demandratestructure=[[{'rate': 2}], [{'rate': 4}]],
                      demandweekdayschedule=weekdays, demandweekendschedule=[[0] * 24] * 12,
                      flatdemandmonths=[1, 0] * 6, flatdemandstructure=[[{'rate': 1}], [{'rate': 3}]])
        costs, peaks, _ = wte.construct_monthly_demand_charge_array(tariff, self.times, self.load, self.months)
        self.assertEqual(list(costs[:2]), [10 * 2 + 15 * 4 + 15 * 3, 20 * 2 + 10 * 4 + 20])
        self.assertEqual(list(peaks[:2]), [15, 20])

    def test_energy_only_tariff_still_has_monthly_load_peaks(self):
        costs, peaks, billed = der.construct_monthly_demand_charge_array({}, self.times, self.load, self.months)
        self.assertEqual(list(peaks[:2]), [15, 20])
        self.assertEqual(costs.sum(), 0)
        self.assertFalse(billed)

    def test_rolling_lookback_does_not_send_reopt_a_second_selector(self):
        tariff = dict(lookbackrange=6, lookbackpercent=.75, lookbackmonths=[0] * 12)
        self.assertEqual(der._dispatch_tariff(tariff, {}), dict(lookbackrange=6, lookbackpercent=.75))
        self.assertEqual(tariff['lookbackmonths'], [0] * 12)
        with self.assertRaisesRegex(ValueError, 'lookbackrange'):
            der._dispatch_tariff(dict(tariff, lookbackmonths=[1] * 12), {})

    def test_facility_ratchets_match_reopt_lookback_cases(self):
        # REopt 0.59.2 demand lookback cases with January, April, June and December peaks.
        load = np.full(8760, 100.)
        load[[21, 2402, 4087, 8332]] = [200, 400, 500, 300]
        starts = [0, 744, 1416, 2160, 2880, 3624, 4344, 5088, 5832, 6552, 7296, 8016, 8760]
        months = list(zip(starts, starts[1:]))
        rates = [10, 10, 20, 50, 20, 10, 20, 20, 20, 20, 20, 5]
        tariff = dict(flatdemandmonths=list(range(12)), lookbackpercent=.75,
                      flatdemandstructure=[[{'rate': r}] for r in rates])
        for settings, billed in [
                (dict(lookbackmonths=[1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1]),
                 [300, 300, 300, 400, 300, 500, 300, 300, 300, 300, 300, 300]),
                (dict(lookbackrange=6),
                 [225, 225, 225, 400, 300, 500, 375, 375, 375, 375, 375, 375])]:
            with self.subTest(settings=settings):
                costs, peaks, _ = der.construct_monthly_demand_charge_array(
                    dict(tariff, **settings), self.times, load, months)
                np.testing.assert_equal(peaks, [200, 100, 100, 400, 100, 500, 100, 100, 100, 100, 100, 300])
                np.testing.assert_equal(costs, np.multiply(billed, rates))

    def test_negative_demand_period_never_selects_last_rate(self):
        schedule = [[-1] * 24] * 12
        for rates in [dict(flatdemandstructure=[[{'rate': 2}], [{'rate': 50}]], flatdemandmonths=[-1] * 12),
                      dict(demandratestructure=[[{'rate': 2}], [{'rate': 50}]],
                           demandweekdayschedule=schedule, demandweekendschedule=schedule)]:
            with self.subTest(rates=list(rates)), self.assertRaisesRegex(ValueError, 'period'):
                der.construct_monthly_demand_charge_array(rates, self.times, self.load, self.months)

    def test_incomplete_tariff_cannot_silently_waive_facility_charges(self):
        rates = dict(flatdemandstructure=[[{'rate': 10}]])
        with self.assertRaisesRegex(ValueError, 'flatdemandmonths'):
            der.construct_monthly_demand_charge_array(rates, self.times, self.load, self.months)
