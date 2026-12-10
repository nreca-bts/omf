"""Small offline examples for the wildfire model's area and forecast handling."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from shapely.geometry import Polygon

from omf import weather
from omf.models import wildfireAnticipation as model


def parse(data):
    xml = f'<dwml xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><data>{data}</data></dwml>'
    return weather._generalParseXml(SimpleNamespace(content=xml.encode()))


class WildfireForecastTests(unittest.TestCase):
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
