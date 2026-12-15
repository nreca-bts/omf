"""Utility sales and bills from hourly member-owned PV output."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from omf.models import solarCashflow as solar


class UtilitySolarTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.model = Path(tmp.name) / "model"
        self.assertTrue(solar.new(str(self.model)))
        self.inputs = json.loads((self.model / "allInputData.json").read_text())

    def simulate(self, percent):
        frame = pd.DataFrame({"ac": 1234.5, "tamb": -20, "tcell": 20, "gh": 102}, index=range(8760))
        with patch.object(solar.weather, "nlr_get_nsrdb_data", **{"return_value.status_code": 200}), \
                patch.object(solar.pysam, "run_pvwatts", return_value=(None, frame)):
            return solar.work(str(self.model), dict(self.inputs, resPenetration=percent))

    def test_precision_and_monthly_customer_counts(self):
        out = self.simulate("5")
        self.assertEqual(out["monthlyGeneration"][1], ["Feb", 28 * 24 * 1234.5])
        self.assertEqual(sum(wh for _, wh in out["monthlyGeneration"]), 8760 * 1234.5)
        expected = float(self.inputs["janSale"]) * .05 * 31 * 24 * 1.2345
        self.assertAlmostEqual(out["monthlySolarkWhGenerated"][0][1], expected)
        self.assertEqual(out["climate"]["Ambient Temperature (F)"][0], -4)
        self.assertEqual(out["climate"]["Cell Temperature (F)"][0], 68)
        self.assertEqual(out["climate"]["Global Horizontal Radiation (W/m^2)"][0], 102)

    def test_zero_annual_net_sales_have_no_per_kwh_cost(self):
        # 20 systems averaging 1.2345 kW offset exactly 216,284.4 kWh.
        for month in "jan feb mar apr may jun jul aug sep oct nov dec".split():
            self.inputs[month + 'Sale'] = '40'
            self.inputs[month + 'KWh'] = self.inputs[month + 'KWhT'] = '18023.7'
        self.inputs['totalKWhPurchased'] = '220000'
        result = self.simulate(50)['Solar']
        self.assertIsNone(result['costofService'])
        self.assertEqual(result['totalKWhSales'], 0)
        # Do not round away an actual small residual.
        self.inputs['janKWhT'] = '18023.71'
        result = self.simulate(50)['Solar']
        self.assertAlmostEqual(result['totalKWhSales'], .01)
        self.assertGreater(result['costofService'], 0)

    def test_a_month_cannot_have_more_residential_than_total_energy_sales(self):
        self.inputs['janKWhT'] = str(int(self.inputs['janKWh']) - 1)
        with self.assertRaisesRegex(ValueError, 'Jan.*residential'):
            self.simulate(5)

    def test_negative_month_cannot_offset_customers_or_generation(self):
        self.inputs['febSale'] = '-1'
        with self.assertRaisesRegex(ValueError, 'Feb.*customer'):
            self.simulate(5)

    def test_empty_customer_classes(self):
        out = self.simulate(0)
        self.assertEqual(out["Solar"]["avgMonthlyBillNonSolarCus"], out["BAU"]["avgMonthlyBillNonSolarCus"])
        self.assertIsNone(out["Solar"]["avgMonthlyBillSolarCus"])
        full = self.simulate(100)["Solar"]
        self.assertEqual(full["resNonSolarKWhSold"], 0)
        self.assertEqual(full["resNonSolarRev"], 0)
        self.assertIsNone(full["avgMonthlyBillNonSolarCus"])

    def test_reject_invalid_shares_before_downloading_weather(self):
        with patch.object(solar.weather, "nlr_get_nsrdb_data") as download:
            for percent in (-1, 100.1, "nan"):
                with self.assertRaisesRegex(ValueError, "penetration"):
                    solar.work(str(self.model), dict(self.inputs, resPenetration=percent))
            download.assert_not_called()

    def test_cash_reconciliation_reports_residential_revenue_gap(self):
        # Nonzero production expense is a cost in addition to power purchases.
        self.inputs['powerProExpense'] = '45000'
        result = self.simulate(5)
        for name in ('BAU', 'Solar'):
            self.assertAlmostEqual(result[name]['dollarAllBal'], -9384659.4)
        self.inputs['janRev'] = str(float(self.inputs['janRev']) - 9384659.4)
        aligned = self.simulate(5)
        for name in ('BAU', 'Solar'):
            self.assertAlmostEqual(aligned[name]['dollarAllBal'], 0)
            self.assertEqual(aligned[name]['patCapital'], result[name]['patCapital'])

    def test_other_electric_revenue_is_separate_from_customer_sales(self):
        out = self.simulate(5)
        sales = sum(value for _, value in out['monthlyTotalRevenue'])
        residential = sum(value for _, value in out['monthlyResidentialRevenue'])
        for case in ('BAU', 'Solar'):
            self.assertEqual(out[case]['nonResRev'], sales - residential)
            self.assertEqual(out[case]['otherElecRevenue'], 1544165)
        self.assertEqual(out['BAU']['operRevPatroCap'], sales + 1544165)
