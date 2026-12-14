"""The OpenDSS time-series engine's climate, player and solar readings, checked against GridLAB-D 4.0."""
import datetime
import json
from pathlib import Path
import unittest

from omf.models import solarEngineering
from omf.solvers.opendss import gldTimeSeries, gldToDss

FEEDERS = Path(solarEngineering.__file__).parents[1] / 'static' / 'publicFeeders'
DEFAULT_FEEDER = 'Olin Barre GH EOL Solar AVolts CapReg'


class ClimateAndPlayerTests(unittest.TestCase):
    """The OpenDSS engine's readings, checked against what GridLAB-D 4.0 recorded for the same climate file and times."""

    @classmethod
    def setUpClass(cls):
        tmy = Path(solarEngineering.__file__).parents[1] / 'data' / 'Climate' / 'MT-BILLINGS.tmy2'
        cls.records = gldTimeSeries.readTmy2(tmy.read_text())

    def test_clock_daylight_time(self):
        clock = gldTimeSeries.Clock('PST+8PDT')
        self.assertEqual(clock.toLocal(datetime.datetime(2012, 4, 2, 7)), (datetime.datetime(2012, 4, 2, 0), 'PDT'))
        self.assertEqual(clock.toLocal(datetime.datetime(2012, 1, 2, 8)), (datetime.datetime(2012, 1, 2, 0), 'PST'))
        # 2012's daylight time starts 11 March at 2:00 PST and ends 4 November at 2:00 PDT.
        self.assertEqual(clock.toLocal(datetime.datetime(2012, 3, 11, 9, 59))[1], 'PST')
        self.assertEqual(clock.toLocal(datetime.datetime(2012, 3, 11, 10))[1], 'PDT')
        self.assertEqual(clock.toLocal(datetime.datetime(2012, 11, 4, 8, 59))[1], 'PDT')
        self.assertEqual(clock.toLocal(datetime.datetime(2012, 11, 4, 9))[1], 'PST')
        # Before 2007: the first Sunday in April.
        self.assertEqual(clock.toLocal(datetime.datetime(2005, 4, 3, 10))[1], 'PDT')
        self.assertEqual(clock.toUtc(datetime.datetime(2012, 4, 2)), datetime.datetime(2012, 4, 2, 7))
        self.assertEqual(gldTimeSeries.Clock('GMT0').toLocal(datetime.datetime(2012, 7, 1)), (datetime.datetime(2012, 7, 1), 'GMT'))
        with self.assertRaises(ValueError):
            gldTimeSeries.Clock('Pacific/Honolulu')

    def test_tmy2_readings_match_gridlabd(self):
        # GridLAB-D 4.0 climate recorder values for MT-BILLINGS.tmy2, clock PST+8PDT.
        hourly = gldTimeSeries.weatherAt(self.records, datetime.datetime(2012, 4, 2, 9), 'NONE')
        self.assertAlmostEqual(hourly['direct'], 51.8399, places=3)
        quadratic = gldTimeSeries.weatherAt(self.records, datetime.datetime(2012, 4, 2, 8, 10), 'QUADRATIC')
        self.assertAlmostEqual(quadratic['direct'], 24.7045, places=3)
        self.assertAlmostEqual(quadratic['temperature'], 40.5695, delta=0.003)
        # Before sunrise the quadratic dips below zero; GridLAB-D recorded 0 direct and 74.289 W/m2 global at 06:28.
        dawn = gldTimeSeries.weatherAt(self.records, datetime.datetime(2012, 4, 2, 6, 28), 'QUADRATIC')
        self.assertEqual(dawn['direct'], 0)
        self.assertAlmostEqual(dawn['global'] * 10.7639, 74.289, places=2)
        linear = gldTimeSeries.weatherAt(self.records, datetime.datetime(2012, 4, 2, 8, 30), 'LINEAR')
        before, after = (gldTimeSeries.weatherAt(self.records, datetime.datetime(2012, 4, 2, h), 'NONE') for h in (8, 9))
        self.assertAlmostEqual(linear['global'], (before['global'] + after['global']) / 2)
        # 29 February reads 1 March's records, whatever the year.
        self.assertEqual(gldTimeSeries.weatherAt(self.records, datetime.datetime(2012, 2, 29, 12)),
            gldTimeSeries.weatherAt(self.records, datetime.datetime(2013, 3, 1, 12)))
        with self.assertRaises(ValueError):
            gldTimeSeries.weatherAt(self.records, datetime.datetime(2012, 4, 2), 'CUBIC')
        with self.assertRaises(ValueError):
            gldTimeSeries.readTmy2('header\nnot a record\n')

    def test_solar_follows_the_climate(self):
        tree = json.loads((FEEDERS / (DEFAULT_FEEDER + '.omd')).read_text())['tree']
        solar = next(ob for ob in tree.values() if ob.get('object') == 'solar')
        inverter = next(ob for ob in tree.values() if ob.get('object') == 'inverter')
        weather = dict(gldTimeSeries.weatherAt(self.records, datetime.datetime(2012, 4, 2, 9)), reflectivity=0.3)
        # GridLAB-D 4.0 recorded this solar object's VA_Out as 6.45921e6 W then, and the PWM inverter's output as 0.9 of that.
        power = gldToDss.solarPower(solar, inverter, weather)
        self.assertAlmostEqual(abs(power) / 0.9, 6.45921e6, delta=50)
        self.assertAlmostEqual(power.real / abs(power), float(inverter['power_factor']), places=6)
        # Without a reading, the static case is unchanged.
        self.assertEqual(gldToDss.solarPower(solar, inverter), gldToDss.solarPower(dict(solar), dict(inverter), None))

    def test_player_times(self):
        clock = gldTimeSeries.Clock('PST+8PDT')
        times, values = gldTimeSeries.readPlayer('2012-04-02 00:00:00,1.5\n+30m,2\n2012-04-02 04:00:00 EST,3+1j\n# note\n', clock)
        self.assertEqual(times, [datetime.datetime(2012, 4, 2, 7), datetime.datetime(2012, 4, 2, 7, 30), datetime.datetime(2012, 4, 2, 9)])
        self.assertEqual(values, [1.5, 2, 3+1j])
        self.assertEqual(gldTimeSeries._playerAt((times, values), datetime.datetime(2012, 4, 2, 7, 59)), 2)
        self.assertIsNone(gldTimeSeries._playerAt((times, values), datetime.datetime(2012, 4, 2, 6)))
        with self.assertRaisesRegex(ValueError, 'back in time'):
            gldTimeSeries.readPlayer('2012-04-02 01:00:00,1\n2012-04-02 00:00:00,2\n', clock)
        with self.assertRaisesRegex(ValueError, 'no timestamp'):
            gldTimeSeries.readPlayer('yesterday,1\n', clock)


if __name__ == '__main__':
    unittest.main()
