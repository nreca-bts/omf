"""outageCost ICE / LBNL customer interruption cost estimates, checked by hand."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from omf.models import outageCost as model
from omf.solvers import geo


def outages(rows):
    return pd.DataFrame([(str(pd.Timestamp(start)), str(pd.Timestamp(start) + pd.Timedelta(seconds=seconds)), meters)
        for start, seconds, meters in rows], columns=['Start', 'Finish', 'Meters Affected'])


def perCustomer(inputs, seconds, sustained=True):
    ice = model._iceSettings(dict(costMethod='ice', **inputs))
    return float(model._icePerCustomer(ice, pd.Series([seconds]), pd.Series([sustained]))[0])


# Table ES-1 of LBNL-6941E, 2013 dollars: momentary, 30 minutes, 1, 4, 8 and 16 hours.
RESIDENTIAL = (3.9, 4.5, 5.1, 9.5, 17.2, 32.4)
SMALL = (412, 520, 647, 1880, 4690, 9055)
LARGE = (12952, 15241, 17804, 39458, 84083, 165482)
MIX = dict(iceShareResidential='80', iceShareSmallCI='20', iceShareLargeCI='0', iceDollarMultiplier='1.25')
# Two customers out for 2 hours, three for a 2-minute momentary interruption and one for 20 hours.
EVENTS = [('2024-03-01 08:00', 7200, 'a b'), ('2024-03-02 08:00', 120, 'a b c'), ('2024-07-01 00:00', 72000, 'c')]
TWO_HOURS = (0.8 * (5.1 + (9.5 - 5.1) / 3) + 0.2 * (647 + (1880 - 647) / 3)) * 1.25
MOMENTARY = (0.8 * 3.9 + 0.2 * 412) * 1.25
OVER_16_HOURS = (0.8 * 32.4 + 0.2 * 9055) * 1.25


class IceCostTests(unittest.TestCase):
    def test_lbnl_table(self):
        tables = {key: table for key, (_, table) in model._ICE_CLASSES.items()}
        self.assertEqual(tables, dict(Residential=RESIDENTIAL, SmallCI=SMALL, LargeCI=LARGE))
        self.assertEqual(model._ICE_HOURS, (5 / 60, 0.5, 1, 4, 8, 16))

    def test_interpolation_by_duration(self):
        residential = dict(iceShareResidential='100')
        minutes = {3: 3.9, 5: 3.9, 15: 3.9 + 0.6 * 10 / 25, 30: 4.5, 45: 4.8, 120: 5.1 + 4.4 / 3,
            360: (9.5 + 17.2) / 2, 720: (17.2 + 32.4) / 2, 960: 32.4, 1200: 32.4}
        for duration, cost in minutes.items():
            with self.subTest(minutes=duration):
                self.assertAlmostEqual(perCustomer(residential, duration * 60), cost)
        # Momentary interruptions take the momentary cost at any duration.
        self.assertAlmostEqual(perCustomer(residential, 600, sustained=False), 3.9)
        self.assertAlmostEqual(perCustomer(dict(iceShareLargeCI='100', iceShareResidential='0'), 3600), 17804)
        self.assertAlmostEqual(perCustomer(dict(residential, iceDollarMultiplier='2'), 3600), 10.2)
        self.assertAlmostEqual(perCustomer(dict(iceShareResidential='50', iceShareSmallCI='50'), 3600), (5.1 + 647) / 2)
        # Rounded thirds are accepted and weighted by their own total.
        thirds = dict(iceShareResidential='33.33', iceShareSmallCI='33.33', iceShareLargeCI='33.33')
        self.assertAlmostEqual(perCustomer(thirds, 3600), (5.1 + 647 + 17804) / 3)
        self.assertAlmostEqual(perCustomer(dict(residential, iceCostsResidential='1, 2,3 4,5,6'), 7200), 3 + 1 / 3)

    def test_hand_computed_costs_for_a_tiny_outage_set(self):
        inputs = dict(costMethod='ice', **MIX)
        ice = model._iceSettings(inputs)
        recorded = model._dailyOutages(outages(EVENTS), 300, ice)
        # FLISR restores customer b in the 2-hour outage.
        switched = model._dailyOutages(outages(EVENTS).assign(**{'Meters Affected': ['a', 'a b c', 'c']}), 300, ice)
        report = model._annualReport(recorded, switched, 3, inputs)
        allDays = report['allDays']
        self.assertAlmostEqual(allDays['recorded']['cost'], 2 * TWO_HOURS + 3 * MOMENTARY + OVER_16_HOURS)
        self.assertAlmostEqual(allDays['flisr']['cost'], TWO_HOURS + 3 * MOMENTARY + OVER_16_HOURS)
        self.assertAlmostEqual(allDays['avoidedCost'], TWO_HOURS)
        self.assertEqual(allDays['recorded']['longEvents'], 1)
        self.assertEqual((report['costMethod'], report['priced']), ('ice', True))
        self.assertEqual(report['ice']['shares'], dict(Residential=80, SmallCI=20, LargeCI=0))
        json.dumps(report, allow_nan=False)
        # The same costs through the model's run, where no fault can be isolated.
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp, 'model')
            model.new(str(folder))
            saved = json.loads((folder / 'allInputData.json').read_text())
            saved.update(inputs, numberOfCustomers='3', sustainedOutageThreshold='300',
                iceCostsLargeCI='1 2 3 4 5 6')
            outages(EVENTS).to_csv(folder / saved['outageDataFileName'], index=False)
            with patch.object(geo, 'omdGeoJson', return_value={'features': []}):
                out = model.work(str(folder), saved)
        annual = out['reliability']['annual']
        self.assertAlmostEqual(annual['allDays']['recorded']['cost'], allDays['recorded']['cost'])
        self.assertEqual(annual['allDays']['avoidedCost'], 0)
        page = model.template.render(allInputDataDict=saved, allOutputDataDict=out, modelStatus='finished')
        self.assertIn('Estimated costs (ICE / LBNL VoS).', page)
        self.assertIn('LBNL-6941E', page)
        self.assertIn('80% residential, 20% small C&amp;I and 0% medium and large C&amp;I', page)
        self.assertIn('your tables for Medium and large C&amp;I (over 50,000 kWh/year) and', page)
        self.assertIn('1 recorded interruption lasted over 16 hours', page)
        self.assertIn('<option value="ice" selected>', page)
        self.assertIn('${:,.2f}'.format(allDays['recorded']['cost']), page)

    def test_flat_rate_default_is_unchanged(self):
        day = outages([('2024-04-01 00:00', 3600, '001 002')])
        flat = dict(sustainedCost='5', hourlyCost='8')
        self.assertIsNone(model._iceSettings({}))
        self.assertIsNone(model._iceSettings(dict(MIX, costMethod='flat')))
        plain = model._dailyOutages(day, 300)
        self.assertEqual(list(plain.columns), ['interruptions', 'momentary', 'minutes'])
        for inputs in (flat, dict(flat, costMethod='flat', **MIX)):
            with self.subTest(inputs=inputs):
                report = model._annualReport(plain, plain, 2, inputs)
                self.assertEqual(report['allDays']['recorded']['cost'], 26)
                self.assertEqual(report['costMethod'], 'flat')
                self.assertNotIn('ice', report)
        self.assertFalse(model._annualReport(plain, plain, 2, {})['priced'])
        with tempfile.TemporaryDirectory() as tmp:
            model.new(str(Path(tmp, 'model')))
            defaults = json.loads(Path(tmp, 'model', 'allInputData.json').read_text())
        self.assertEqual(defaults['costMethod'], 'flat')
        self.assertIsNone(model._iceSettings(defaults))

    def test_invalid_settings(self):
        self.assertEqual(model._iceSettings(dict(costMethod='ice'))['shares'], dict(Residential=100, SmallCI=0, LargeCI=0))
        for inputs in [dict(costMethod='survey'), dict(costMethod='ice', iceShareResidential='90'),
                dict(costMethod='ice', iceShareResidential='99.85'), dict(costMethod='ice', iceShareResidential='100.15'),
                dict(costMethod='ice', iceShareResidential='-10', iceShareSmallCI='110'),
                dict(costMethod='ice', iceDollarMultiplier='0'), dict(costMethod='ice', iceDollarMultiplier='nan'),
                dict(costMethod='ice', iceCostsSmallCI='1,2,3,4,5'), dict(costMethod='ice', iceCostsSmallCI='1,2,3,4,5,x'),
                dict(costMethod='ice', iceCostsSmallCI='1,2,3,4,5,-6'), dict(costMethod='ice', iceCostsSmallCI='1,2,3,4,5,inf')]:
            with self.subTest(inputs=inputs), self.assertRaises(ValueError):
                model._iceSettings(inputs)
        plain = model._dailyOutages(outages(EVENTS), 300)
        with self.assertRaisesRegex(ValueError, 'ICE settings'):
            model._annualReport(plain, plain, 3, dict(costMethod='ice'))


if __name__ == '__main__':
    unittest.main()
