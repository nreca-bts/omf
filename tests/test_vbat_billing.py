import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from omf.models import vbatDispatch as vbat


class StackedBillingTests(unittest.TestCase):
    def test_gt_peak_ties_and_last_percentile(self):
        tariff = dict(electricityCost='0.10', peakMultiplier='5', peakPercentile='0.5')
        demand = [10, 30, 10, 20, 20]
        rates = vbat.VB.gt_hourly_rates(tariff, demand)
        self.assertEqual(list(rates), [0.1, 0.5, 0.1, 0.5, 0.5])
        tariff['peakPercentile'] = '1'
        self.assertEqual(list(vbat.VB.gt_hourly_rates(tariff, demand)), [0.1, 0.5, 0.1, 0.1, 0.1])

    def bill(self, before=110, after=100, regulation=(1000, 500), **options):
        inputs = dict(mode='stacked', payment_structure='ppm', load_type='1',
                      inputCsvDataFileName='prices.csv', tempCurveDataFileName='temp.csv',
                      number_devices='1', unitDeviceCost='150', unitUpkeepCost='0',
                      projectionLength='4', discountRate='0', annual_peak_charge='0',
                      avg_demand_charge='0', fuel_charge='0', use_regulation='off',
                      use_deferral='on', transformerThreshold='100', carryingCost='10',
                      avoidedCost='1000', yearsToReplace='2')
        inputs.update(options)
        # CSV hours are one-based. The solver returns a zero-based DataFrame.
        hours = range(1, 8761)
        prices = pd.DataFrame({'Hour': hours, 'Load (kW)': [before] + [80] * 8759,
                               'Reg-up Price ($/MW)': 0, 'Reg-dn Price ($/MW)': 0})
        prices.loc[[0, 8759], ['Reg-up Price ($/MW)', 'Reg-dn Price ($/MW)']] = [[1, 2], [3, 5]]
        schedule = prices[['Hour', 'Load (kW)']].copy()
        schedule['Net load (kW)'] = [after] + [80] * 8759
        schedule['VB power (kW)'] = schedule['Net load (kW)'] - schedule['Load (kW)']
        schedule['VB energy (kWh)'] = 0
        if inputs['use_regulation'] == 'on':
            schedule['Regulation (kW)'] = [regulation[0]] + [0] * 8758 + [regulation[1]]
        with tempfile.TemporaryDirectory() as folder:
            prices.to_csv(Path(folder, 'prices.csv'), index=False)
            Path(folder, 'temp.csv').write_text('25\n' * 8760)
            with patch.object(vbat, 'pyVbat', return_value=([1000] * 8760,) * 3), \
                    patch.object(vbat.VB, 'run_okec', return_value=schedule):
                return vbat.work(folder, inputs)

    def test_fuel_and_both_regulation_prices_use_the_same_hours(self):
        out = self.bill(use_regulation='on', use_deferral='off', fuel_charge='0.10')
        # 1 MW at $3 plus 0.5 MW at $8, and 10 kWh of fuel savings at $0.10.
        self.assertAlmostEqual(out['regulationRevenue'], 7)
        self.assertAlmostEqual(out['netCashflow'][1], 8)

    def test_deferral_credit_expires_after_replacement(self):
        out = self.bill()
        self.assertEqual(out['netCashflow'], [-150, 100, 100, 0, 0])
        self.assertEqual(out['NPV'], 50)
        self.assertAlmostEqual(out['SPP'], 1.5)
        self.assertIsNone(self.bill(unitDeviceCost='250')['SPP'])

    def test_deferral_requires_headroom_for_each_regulation_call(self):
        # Scheduled loads in the bid hours are 95 and 80 kW. Only a bid
        # within each hour's headroom keeps the transformer at or below 100.
        for bid, credit in [((5, 20), 100), ((6, 20), 0), ((5, 21), 0)]:
            with self.subTest(bid=bid):
                out = self.bill(after=95, use_regulation='on', regulation=bid)
                self.assertEqual(out['annualDeferralSavings'], credit)
                self.assertAlmostEqual(out['netCashflow'][1], credit + out['regulationRevenue'])

    def test_partial_final_year_leaves_recurring_bill_savings(self):
        out = self.bill(yearsToReplace='1.5', fuel_charge='1', unitDeviceCost='180')
        self.assertEqual(out['netCashflow'], [-180, 110, 60, 10, 10])
        self.assertAlmostEqual(out['SPP'], 3)

    def test_rounded_cbc_setpoints_preserve_a_binding_limit(self):
        for excess, credit in [(0.000005, 100), (0.001, 0)]:
            with self.subTest(excess=excess):
                out = self.bill(before=3559, after=3300 + excess, use_regulation='on',
                                transformerThreshold='3500', regulation=(200, 0))
                self.assertEqual(out['annualDeferralSavings'], credit)

    def test_no_deferral_without_an_avoided_overload(self):
        for before, after, upkeep in [(100, 90, 0), (110, 101, 5)]:
            with self.subTest(before=before, after=after):
                out = self.bill(before, after, unitUpkeepCost=str(upkeep))
                self.assertEqual(out['netCashflow'][1:], [-upkeep] * 4)
                self.assertIsNone(out['SPP'])
