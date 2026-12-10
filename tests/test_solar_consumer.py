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

    def test_grid_fuel_mix_is_a_percentage(self):
        with patch.object(solar.weather, 'nlr_get_nsrdb_data') as weather:
            for percent in (-1, 120, 'NaN'):
                with self.assertRaisesRegex(ValueError, 'fuel mix'):
                    solar.work(None, dict(self.inputs, greenFuelMix=percent))
            weather.assert_not_called()
        for share, expected in [(0, 50), (17.5, 58.75), (100, 100)]:
            self.assertEqual(self.bills([1500] * 12, greenFuelMix=share)['greenElectrons'], expected)
