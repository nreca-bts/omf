"""Small offline examples for the wildfire model's area and forecast handling."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from shapely.geometry import Polygon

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
                patch.object(model, 'get_kmz_base64', side_effect=model.requests.Timeout):
            result = model.work('.', inputs)
        saved = json.loads(inputs['geojsonInput'])['features']
        ids = [str(feature['properties']['shape_id']) for feature in saved]
        self.assertEqual(ids, ['shape-2', 'shape-1', '0', 'shape-3'])
        self.assertEqual(result['fire_risk_from_map'], dict.fromkeys(ids, 'Unknown'))
        self.assertTrue(result['overlay_warning'])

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
