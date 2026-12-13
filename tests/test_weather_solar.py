import os
import tempfile
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from omf.solvers import weather
from omf.models import weatherPull


class SolarWeatherTests(unittest.TestCase):
    def estimate(self, station, latitude, longitude, first_hour, hourly_weather):
        rows, pirate = [], []
        for offset, pair in enumerate(hourly_weather):
            hour = first_hour + offset
            rows.append(f'12345 20200621 {hour + 1:02}00 20200621 1200 2.2 {longitude} {latitude} 1 2 3 4 5 500 0')
            if pair:
                timestamp = datetime(2020, 6, 21, hour, tzinfo=timezone.utc).timestamp()
                pirate.append({'time': timestamp, 'cloudCover': pair[0], 'pressure': pair[1]})
        response = SimpleNamespace(status_code=200, text='\n'.join(rows))
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict(os.environ, PIRATE_WEATHER_API_KEY='test'), \
                patch.object(weather.requests, 'get', return_value=response), \
                patch.object(weather, '_pirateHours', return_value=pirate) as fetch, \
                patch.object(weather, 'predictNeuralNet', side_effect=lambda samples, _: [100] * len(samples)):
            result = weatherPull.work(folder, dict(source='easySolarDhi', year='2020',
                easySolarStation=station, pullCDSCoperData='off'))
        first = 172 * 24 + first_hour  # June 21 in a leap year
        return result['rawData'][first:first + len(rows)], fetch.call_args.args[1]

    def test_utqiagvik_uses_coordinates_from_the_station_file(self):
        values, coords = self.estimate('AK_Utqiagvik_formerly_Barrow_4_ENE', 71.3, -156.6, 20, [(0, 1000)])
        self.assertEqual(coords, '71.30,-156.60')
        self.assertEqual(values, [100])

    def test_missing_weather_is_not_a_clear_sky_measurement(self):
        values, _ = self.estimate('TX_Austin_33_NW', 30.62, -98.08, 16,
                                  [(0, 1000), None, (None, 1000), (.5, 0), (.5, 1000)])
        self.assertEqual(values, [100, -9999, -9999, -9999, 100])
