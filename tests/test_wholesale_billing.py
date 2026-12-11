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
