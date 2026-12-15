import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pyproj import Geod
from shapely.geometry import Point, shape

from omf.models import evRange


class EVRangeTests(unittest.TestCase):
    def test_ground_distance_at_multiple_latitudes(self):
        geod = Geod(ellps='WGS84')
        for state, lat, lon in [('AK', 61.2, -149.9), ('HI', 21.3, -157.8),
                                ('PR', 18.5, -66.1), ('MA', 42.3, -71)]:
            station = dict(state=state, latitude=lat, longitude=lon)
            result = evRange.compute_union_polygon_by_region([station], 100)
            ring = shape(result['features'][0]['geometry'])
            for x, y in ring.exterior.coords:
                self.assertAlmostEqual(geod.inv(lon, lat, x, y)[2], 160934.4, places=4)

    def test_antimeridian_and_zero_range(self):
        stations = [dict(state='AK', latitude=52, longitude=179.8)]
        result = evRange.compute_union_polygon_by_region(stations, 100)
        coverage = shape(result['features'][0]['geometry'])
        self.assertTrue(coverage.contains(Point(-179.7, 52)))
        self.assertTrue(coverage.contains(Point(179.7, 52)))
        self.assertFalse(coverage.contains(Point(0, 52)))
        self.assertEqual(evRange.compute_union_polygon_by_region(stations, 0)['features'], [])

    def test_partial_download_cannot_replace_the_national_station_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / 'stations.json'
            stations = [dict(state='AK', latitude=61, longitude=-150),
                        dict(state='HI', latitude=21, longitude=-158)]
            cache.write_text(json.dumps(stations))
            with patch.object(evRange, 'get_cache_filepath', return_value=cache), \
                    patch.object(evRange.requests, 'get') as request:
                response = request.return_value
                response.ok = True
                response.json.return_value = dict(total_results=2, fuel_stations=stations[:1])
                result = evRange.work(folder, {'refreshCachedResults': 'true'})
                self.assertEqual(result['fuel_stations'], stations)
                self.assertEqual(json.loads(cache.read_text()), stations)
                self.assertIn('Refresh failed', result['cache_message'])
                self.assertEqual(len(result['coverage_polygon']['features']), 2)

                # A complete, smaller dataset is a legitimate refresh.
                response.json.return_value = dict(total_results=1, fuel_stations=stations[:1])
                result = evRange.work(folder, {'refreshCachedResults': 'true'})
                self.assertEqual([s['state'] for s in result['fuel_stations']], ['AK'])
                self.assertEqual(json.loads(cache.read_text()), result['fuel_stations'])

    def test_refresh_preserves_good_cache_on_empty_response(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / 'stations.json'
            stations = [dict(state='AK', latitude=61, longitude=-150)]
            cache.write_text(json.dumps(stations))
            with patch.object(evRange, 'get_cache_filepath', return_value=cache), \
                    patch.object(evRange, 'call_api', return_value=[]) as request:
                evRange.work(folder, {'refreshCachedResults': 'False'})
                request.assert_not_called()
                result = evRange.work(folder, {'refreshCachedResults': 'true'})
                self.assertEqual(result['fuel_stations'], stations)
                self.assertEqual(json.loads(cache.read_text()), stations)

    def test_invalid_station_fields_cannot_replace_the_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / 'stations.json'
            stations = [dict(state='AK', latitude=61, longitude=-150)]
            cache.write_text(json.dumps(stations))
            with patch.object(evRange, 'get_cache_filepath', return_value=cache), \
                    patch.object(evRange, 'call_api') as request:
                for bad in [dict(latitude=False, longitude=False), dict(latitude=10**400, longitude=0),
                            dict(state=['HI'], latitude=21, longitude=-158)]:
                    with self.subTest(station=bad):
                        request.return_value = [bad]
                        result = evRange.work(folder, {'refreshCachedResults': 'true'})
                        self.assertEqual(result['fuel_stations'], stations)
                        self.assertEqual(json.loads(cache.read_text()), stations)
                        self.assertIn('Refresh failed', result['cache_message'])
