"""Small offline examples for the wildfire model's area and forecast handling."""
import json
import math
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from shapely.geometry import Polygon, box, mapping, shape

from omf.solvers import weather
from omf.models import wildfireAnticipation as model


def parse(data):
    xml = f'<dwml xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><data>{data}</data></dwml>'
    return weather._generalParseXml(SimpleNamespace(content=xml.encode()))


class WildfireForecastTests(unittest.TestCase):
    def test_overlay_only_run_requires_a_successful_archive_response(self):
        for error in (model.requests.HTTPError('403 Forbidden'), None):
            with self.subTest(error=error), patch.object(model.requests, 'get') as download:
                download.return_value.raise_for_status.side_effect = error
                download.return_value.content = b'<html>Unavailable</html>'
                with self.assertRaisesRegex(RuntimeError, 'SPC fire outlook'):
                    model.work('.', {})
                download.return_value.raise_for_status.assert_called_once_with()

    def test_single_grid_point_and_incomplete_series(self):
        data = parse("""
            <parameters><fire-weather type="dry thunderstorms">
                <value>Isolated</value><value xsi:nil="true"/>
            </fire-weather></parameters>
        """)
        self.assertEqual(model.process_risk(data, 0), ('Unknown', 'Isolated'))
        for day in (1, 6):
            self.assertEqual(model.process_risk(data, day), ('Unknown', 'Unknown'))

    def test_forecasts_follow_location_keys_and_polygon_boundaries(self):
        area = Polygon([(0, 0), (4, 0), (0, 4)])
        data = parse("""
            <location><location-key>A</location-key><point latitude="2" longitude="2"/></location>
            <location><location-key>B</location-key><point latitude="3" longitude="3"/></location>
            <parameters applicable-location="B">
                <fire-weather type="dry thunderstorms"><value>Scattered</value></fire-weather>
            </parameters>
            <parameters applicable-location="A">
                <fire-weather type="dry thunderstorms"><value>Isolated</value></fire-weather>
            </parameters>
        """)
        self.assertEqual(model.process_risk(data, 0, area), ('Unknown', 'Isolated'))

    def test_distinct_shape_results_survive_an_overlay_timeout(self):
        triangle = {'type': 'Polygon', 'coordinates': [[[0, 0], [4, 0], [0, 4], [0, 0]]]}
        features = [
            {'type': 'Feature', 'properties': props, 'geometry': triangle}
            for props in (None, {'shape_id': 'shape-1'}, {'shape_id': 0}, {'shape_id': '0'})
        ]
        inputs = {'geojsonInput': json.dumps({'type': 'FeatureCollection', 'features': features})}
        with patch.object(model, 'getSubGridData', return_value=parse('')), \
                patch.object(model, 'get_kmz_base64', side_effect=model.requests.Timeout), \
                patch.object(model.requests, 'get', side_effect=model.requests.Timeout):
            result = model.work('.', inputs)
        saved = json.loads(inputs['geojsonInput'])['features']
        ids = [str(feature['properties']['shape_id']) for feature in saved]
        self.assertEqual(ids, ['shape-2', 'shape-1', '0', 'shape-3'])
        self.assertEqual(result['fire_risk_from_map'], dict.fromkeys(ids, 'Unknown'))
        self.assertTrue(result['overlay_warning'])
        # The SPC outlook timed out too, so each hazard reports that instead of results.
        self.assertEqual(list(result['spc_outlook']['areas']), ids)
        for info in result['spc_outlook']['hazards'].values():
            self.assertIn('unavailable (Timeout)', info['error'])

    def test_day_follows_the_named_utc_layout_across_different_hazard_series(self):
        data = parse("""
            <time-layout><layout-key>unrelated</layout-key>
                <start-valid-time>2024-01-01T00:00:00Z</start-valid-time>
            </time-layout>
            <time-layout><layout-key>wind</layout-key>
                <start-valid-time>2024-02-28T12:00:00Z</start-valid-time>
                <start-valid-time>2024-03-01T12:00:00Z</start-valid-time>
            </time-layout>
            <time-layout><layout-key>dry</layout-key>
                <start-valid-time period-name="Thursday">2024-02-29T05:00:00-07:00</start-valid-time>
            </time-layout>
            <parameters>
                <fire-weather type="temperature, wind, and relative humidity" time-layout="wind">
                    <value>No Areas</value><value>Critical Areas</value>
                </fire-weather>
                <fire-weather type="dry thunderstorms" time-layout="dry">
                    <value>Scattered</value>
                </fire-weather>
            </parameters>
        """)
        self.assertEqual(model.process_risk(data, 1), ('Unknown', 'Scattered'))
        self.assertEqual(model.process_risk(data, 0), ('No Areas', 'Unknown'))
        self.assertEqual(model.process_risk(data, 2), ('Critical Areas', 'Unknown'))

    def test_rank_repeated_intervals_on_the_same_day_without_shifting_tomorrow(self):
        data = parse("""
            <time-layout><layout-key>periods</layout-key>
                <start-valid-time>2025-12-31T23:00:00-05:00</start-valid-time>
                <start-valid-time>2026-01-01T12:00:00Z</start-valid-time>
                <start-valid-time>2026-01-02T12:00:00Z</start-valid-time>
            </time-layout>
            <parameters>
                <fire-weather type="dry thunderstorms" time-layout="periods">
                    <value>Isolated</value><value>Scattered</value><value>No Areas</value>
                </fire-weather>
                <fire-weather type="temperature, wind, and relative humidity" time-layout="periods">
                    <value>Critical Areas</value>
                </fire-weather>
            </parameters>
        """)
        self.assertEqual(model.process_risk(data, 0), ('Unknown', 'Scattered'))
        self.assertEqual(model.process_risk(data, 1), ('Unknown', 'No Areas'))


FIXTURES = Path(__file__).parent / 'fixtures' / 'spc_fire_outlook'


def saved_outlook():
    """SPC's Day 1 outlook issued 2026-03-20 15:46 UTC, converted from SPC's archived KMZ to the
    layout of its live GeoJSON files, with the forecaster's name removed. The wind and relative
    humidity outlook has an Elevated area around a Critical area; there are no dry thunderstorm areas."""
    return {hazard: json.loads((FIXTURES / f'day1fw_{hazard}.nolyr.geojson').read_text())
        for hazard in model.OUTLOOK_HAZARDS}


def outlook(*areas):
    """A synthetic outlook with SPC's properties: (DN, LABEL, LABEL2, polygon) per area."""
    return {'type': 'FeatureCollection', 'features': [
        {'type': 'Feature', 'geometry': mapping(polygon),
         'properties': {'DN': rank, 'LABEL': code, 'LABEL2': label, 'ISSUE_ISO': '2026-03-20T15:46:00+00:00'}}
        for rank, code, label, polygon in areas]}


def areas(*polygons):
    return [{'type': 'Feature', 'properties': {'shape_id': name}, 'geometry': mapping(polygon)}
        for name, polygon in polygons]


class SpcOutlookTests(unittest.TestCase):
    def test_outlook_files_for_each_day(self):
        self.assertEqual(model.outlook_urls(0)['windrh'], 'https://www.spc.noaa.gov/products/fire_wx/day1fw_windrh.nolyr.geojson')
        self.assertEqual(model.outlook_urls(1)['dryt'], 'https://www.spc.noaa.gov/products/fire_wx/day2fw_dryt.nolyr.geojson')
        self.assertEqual(model.outlook_urls(2)['windrh'], 'https://www.spc.noaa.gov/products/exper/fire_wx/day3fw_windrhcat.nolyr.geojson')
        self.assertEqual(model.outlook_urls(6)['dryt'], 'https://www.spc.noaa.gov/products/exper/fire_wx/day7fw_drytcat.nolyr.geojson')

    def test_saved_outlook_crossing_two_categories_and_outside_all(self):
        crossing, outside, edge = box(-104.5, 42.0, -103.0, 43.0), box(-82, 27, -81, 28), box(-110, 44, -109, 45)
        result = model.spc_outlook(areas(('crossing', crossing), ('florida', outside), ('edge', edge)), 0, saved_outlook())
        wind = {name: risks['windrh'] for name, risks in result['areas'].items()}
        self.assertEqual((wind['crossing']['category'], wind['crossing']['code'], wind['crossing']['rank']),
            ('Critical Fire Risk', 'CRIT', 8))
        # Across one degree of latitude the plain degree-area fraction is a close independent check.
        critical = shape(saved_outlook()['windrh']['features'][1]['geometry'])
        self.assertAlmostEqual(wind['crossing']['fraction'], critical.intersection(crossing).area / crossing.area, delta=0.005)
        self.assertTrue(0.1 < wind['crossing']['fraction'] < 0.3)
        self.assertAlmostEqual(wind['crossing']['anyFraction'], 1)
        self.assertEqual(wind['florida'], dict(category='None', code='', rank=0, fraction=0, anyFraction=0))
        self.assertEqual(wind['edge']['category'], 'Elevated Fire Risk')
        self.assertAlmostEqual(wind['edge']['fraction'], wind['edge']['anyFraction'])
        self.assertTrue(0 < wind['edge']['fraction'] < 0.2)
        for name in ('crossing', 'florida', 'edge'):
            self.assertEqual(result['areas'][name]['dryt']['category'], 'None')
        self.assertEqual(result['hazards']['dryt']['notes'], ['No Areas'])
        self.assertEqual(result['hazards']['windrh']['times']['ISSUE_ISO'], '2026-03-20T15:46:00+00:00')

    def test_area_fractions_are_exact_and_equal_area(self):
        # Rectangles in one latitude band split by longitude alone.
        spc = {'windrh': outlook((5, 'ELEV', 'Elevated Fire Risk', box(1, 10, 3, 11)),
                (8, 'CRIT', 'Critical Fire Risk', box(0, 10, 1, 11))),
            'dryt': outlook((5, 'IDRT', 'Isolated Dry Thunderstorm Risk', box(-10, 60, 10, 70)))}
        result = model.spc_outlook(areas(('band', box(0, 10, 4, 11)), ('tall', box(0, 0, 1, 70)),
            ('touching', box(4, 10, 5, 11))), 0, spc)['areas']
        self.assertEqual(result['band']['windrh']['category'], 'Critical Fire Risk')
        self.assertAlmostEqual(result['band']['windrh']['fraction'], 0.25)
        self.assertAlmostEqual(result['band']['windrh']['anyFraction'], 0.75)
        # Latitudes 60 to 70 hold this share of the area of a strip from the equator to 70 degrees.
        share = (math.sin(math.radians(70)) - math.sin(math.radians(60))) / math.sin(math.radians(70))
        self.assertAlmostEqual(result['tall']['dryt']['fraction'], share)
        self.assertEqual(result['tall']['dryt']['category'], 'Isolated Dry Thunderstorm Risk')
        # Sharing only a boundary is not an overlap.
        self.assertEqual(result['touching']['windrh']['category'], 'None')

    def test_network_failures_and_bad_outlooks(self):
        polygon = areas(('a', box(0, 0, 1, 1)))
        for failure in (model.requests.ConnectionError('offline'), model.requests.HTTPError('404'), ValueError('not JSON')):
            with self.subTest(failure=failure), patch.object(model.requests, 'get') as download:
                if isinstance(failure, model.requests.ConnectionError):
                    download.side_effect = failure
                elif isinstance(failure, model.requests.HTTPError):
                    download.return_value.raise_for_status.side_effect = failure
                else:
                    download.return_value.json.side_effect = failure
                result = model.spc_outlook(polygon, 3)
                self.assertEqual(result['areas'], {'a': {}})
                self.assertEqual(set(result['hazards']), {'windrh', 'dryt'})
                self.assertTrue(all('unavailable' in info['error'] for info in result['hazards'].values()))
                download.assert_any_call('https://www.spc.noaa.gov/products/exper/fire_wx/day4fw_windrhcat.nolyr.geojson', timeout=30)
        for bad in ([], {'type': 'FeatureCollection'}, {'features': [{'properties': {'DN': 'x'}}]},
                {'features': [{'properties': {'DN': 5}, 'geometry': None}]}):
            with self.subTest(bad=bad):
                result = model.spc_outlook(polygon, 0, {'windrh': bad, 'dryt': outlook()})
                self.assertIn('error', result['hazards']['windrh'])
                self.assertEqual(result['areas']['a'], {'dryt': dict(category='None', code='', rank=0, fraction=0, anyFraction=0)})

    def test_run_and_page_escape_outlook_and_shape_text(self):
        name = '<img src=x onerror=alert(1)>'
        spc = saved_outlook()
        spc['windrh']['features'][1]['properties']['LABEL2'] = '<b>Critical</b>'
        inputs = {'forecastTimeSelect': '0', 'geojsonInput': json.dumps({'type': 'FeatureCollection',
            'features': areas((name, box(-104.5, 42.0, -103.0, 43.0)))})}

        def download(url, **kwargs):
            response = SimpleNamespace(raise_for_status=lambda: None)
            response.json = lambda: spc['windrh' if 'windrh' in url else 'dryt']
            return response
        with patch.object(model, 'getSubGridData', return_value=parse('')), \
                patch.object(model, 'get_kmz_base64', return_value=None), \
                patch.object(model.requests, 'get', side_effect=download):
            result = model.work('.', inputs)
        self.assertEqual(result['spc_outlook']['areas'][name]['windrh']['category'], '<b>Critical</b>')
        page = model.template.render(allInputDataDict=inputs, allOutputDataDict=result, modelStatus='finished')
        self.assertIn('<td>&lt;img src=x onerror=alert(1)&gt;</td>', page)
        self.assertIn('<td>&lt;b&gt;Critical&lt;/b&gt;</td><td>17.9%</td><td>100.0%</td>', page)
        self.assertIn('SPC: No Areas.', page)
        self.assertNotIn('<b>Critical</b>', page)
        # Outputs saved before this table existed still render.
        del result['spc_outlook']
        self.assertNotIn('id="spcOutlook"', model.template.render(allInputDataDict=inputs, allOutputDataDict=result, modelStatus='finished'))
