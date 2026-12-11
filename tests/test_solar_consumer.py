import datetime
import unittest
from unittest.mock import patch

from omf.models import solarConsumer as solar


class ConsumerBillingTests(unittest.TestCase):
    def setUp(self):
        with patch.object(solar.__neoMetaModel__, 'new', side_effect=lambda path, settings: settings):
            self.inputs = solar.new(None)

    def bills(self, monthlyKWh, **options):
        # One hourly sample in each month supplies all that month's energy.
        report = {'powerOutputAc': [kwh * 1000 for kwh in monthlyKWh],
                  'pythonTimeStamps': [datetime.datetime(2013, m, 1) for m in range(1, 13)]}
        solar.tjCode(dict(self.inputs, years=1, **options), report)
        return report

    def test_ppa_needs_actual_savings_for_payback(self):
        profile = [0] + [100] * 11
        worse = self.bills(profile, ThirdPartyRate=.12)
        self.assertEqual(worse['totalSavedBy3rdParty'], -11)
        self.assertIsNone(worse['spp3rdParty'])
        self.assertIsNone(self.bills(profile, ThirdPartyRate=.11)['spp3rdParty'])
        better = self.bills(profile, ThirdPartyRate=.10, roofUpfrontCosts=5.50)
        self.assertEqual(better['spp3rdParty'], 1 / 12)
        self.assertEqual(better['sppRoof'], 1.5 / 12)
        self.assertEqual(self.bills([100] * 12, ThirdPartyRate=.10)['spp3rdParty'], 0)

    def test_equal_rates_do_not_pay_back_on_roundoff(self):
        # 2499 kWh from the grid plus 501 kWh at the same rate costs exactly $450.
        result = self.bills([501] * 12, retailCost=.15, ThirdPartyRate=.15,
                            comRate=.15, comMonthlyCharge=0, comUpfrontCosts=0)
        for name in ('3rdParty', 'ComS'):
            self.assertAlmostEqual(result['totalSavedBy' + name], 0)
            self.assertIsNone(result['spp' + name])

    def test_exact_final_month_payback(self):
        # Twelve months of 502 kWh at $0.11/kWh cover a $662.64 purchase.
        result = self.bills([502] * 12, roofUpfrontCosts=662.64)
        self.assertEqual(result['sppRoof'], 1)

    def test_grid_fuel_mix_is_a_percentage(self):
        with patch.object(solar.weather, 'nlr_get_nsrdb_data') as weather:
            for percent in (-1, 120, 'NaN'):
                with self.assertRaisesRegex(ValueError, 'fuel mix'):
                    solar.work(None, dict(self.inputs, greenFuelMix=percent))
            weather.assert_not_called()
        for share, expected in [(0, 50), (17.5, 58.75), (100, 100)]:
            self.assertEqual(self.bills([1500] * 12, greenFuelMix=share)['greenElectrons'], expected)
