"""
Estimate wildfire risk for user-specified US geographic regions and package map overlays
for OMF resilience workflows.
"""
import base64, json, requests, shutil
import datetime as dt
from io import BytesIO
from zipfile import is_zipfile
from pathlib import Path
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers.weather import getSubGridData
from shapely.geometry import shape, Point

# Model metadata:
tooltip = 'Return wildfire risk for custom geographic regions in the US.'
modelName, template = __neoMetaModel__.metadata(__file__)
hidden = True

def _items(value):
	"""The DWML parser emits a scalar for one element and a list for multiple elements."""
	if value is None:
		return []
	return value if isinstance(value, list) else [value]


def _locations(data):
	"""Index forecast coordinates by DWML location key, independently of element order."""
	points = {}
	for location in _items(data.get('location')):
		if not isinstance(location, dict):
			continue
		point = location.get('point')
		if not isinstance(point, dict):
			continue
		try:
			x, y = float(point['@longitude']), float(point['@latitude'])
		except (KeyError, ValueError, TypeError):
			continue
		if -180 <= x <= 180 and -90 <= y <= 90:
			points[location.get('location-key')] = Point(x, y)
	return points


def _forecast_dates(data):
	"""Keep a slot for every DWML start, even if one timestamp is missing."""
	dates = {}
	for layout in _items(data.get('time-layout')):
		if not isinstance(layout, dict) or not layout.get('layout-key'):
			continue
		days = []
		for value in _items(layout.get('start-valid-time')):
			stamp = value.get('#text') if isinstance(value, dict) else value
			try:
				start = dt.datetime.fromisoformat(str(stamp).replace('Z', '+00:00'))
				if start.tzinfo:
					start = start.astimezone(dt.timezone.utc)
				days.append(start.date())
			except ValueError:
				days.append(None)
		dates[layout['layout-key']] = days
	return dates


def process_risk(api_results, forecast_time, area=None):
	"""Find each hazard's maximum known daily risk at points covered by the selected area."""
	if not 0 <= forecast_time <= 6:
		raise ValueError('Choose a forecast day from 1 through 7.')
	scales = {
		'temperature, wind, and relative humidity': ['No Areas', 'Elevated Areas', 'Critical Areas', 'Extremely Critical Areas'],
		'dry thunderstorms': ['No Areas', 'Isolated', 'Scattered'],
	}
	ranks = dict.fromkeys(scales, -1)
	dwml = api_results.get('dwml')
	if not isinstance(dwml, dict):
		return 'Unknown', 'Unknown'
	forecasts = []
	for data in _items(dwml.get('data')):
		if not isinstance(data, dict):
			continue
		locations = _locations(data)
		dates = _forecast_dates(data)
		for point in _items(data.get('parameters')):
			if not isinstance(point, dict):
				continue
			if area is not None:
				key = point.get('@applicable-location')
				location = locations.get(key)
				if key is None and len(locations) == 1:
					location = next(iter(locations.values()))
				if location is None or not area.covers(location):
					continue
			for series in _items(point.get('fire-weather')):
				if not isinstance(series, dict):
					continue
				key = series.get('@time-layout')
				forecasts.append((series, dates.get(key, []) if key else None))

	# A later start or missing day in one series must not shift its hazards
	# onto another series' day. Old responses without a layout use ordinal days.
	first = min((day for _, days in forecasts for day in (days or []) if day), default=None)
	selected = first + dt.timedelta(days=forecast_time) if first else None
	for series, days in forecasts:
		values = _items(series.get('value'))
		if days is None:
			values = values[forecast_time:forecast_time + 1]
		elif len(days) != len(values):
			# A truncated series cannot be matched to its dates reliably.
			continue
		else:
			values = [v for day, v in zip(days, values) if day and day == selected]
		for value in values:
			if isinstance(value, dict):
				value = value.get('#text')
			for hazard, scale in scales.items():
				if hazard in series.get('@type', '').lower() and value in scale:
					ranks[hazard] = max(ranks[hazard], scale.index(value))
	return tuple(scales[key][rank] if rank >= 0 else 'Unknown' for key, rank in ranks.items())


def _areas(geojson):
	"""Assign stable, unique keys to imported polygons, preserving supplied IDs when possible."""
	if geojson.get('type') == 'FeatureCollection':
		features = geojson['features']
	elif geojson.get('type') == 'Feature':
		features = [geojson]
	else:
		features = [{'type': 'Feature', 'geometry': geojson}]

	reserved = {str((feature.get('properties') or {}).get('shape_id')) for feature in features}
	used = set()
	counter = 1
	for feature in features:
		props = feature.get('properties') or {}
		feature['properties'] = props
		key = props.get('shape_id')
		if not isinstance(key, (str, int)) or isinstance(key, bool) or not str(key).strip() or str(key) in used:
			while f'shape-{counter}' in reserved:
				counter += 1
			key = props['shape_id'] = f'shape-{counter}'
			counter += 1
		used.add(str(key))
	return features


def get_kmz_base64(forecast_time):
	''' Map forecast_time to the correct URL and Base64-encode the binary content. '''
	if forecast_time == 0:
		url = 'https://www.spc.noaa.gov/products/fire_wx/day1fireotlk.kmz'
	elif forecast_time == 1:
		url = 'https://www.spc.noaa.gov/products/fire_wx/day2fireotlk.kmz'
	else:
		url = 'https://www.spc.noaa.gov/products/fire_wx/day38fireotlk.kmz'
	r = requests.get(url, allow_redirects=True, timeout=30)
	r.raise_for_status()
	if not is_zipfile(BytesIO(r.content)):
		raise ValueError('Invalid outlook archive.')
	encoded = base64.b64encode(r.content).decode('ascii')
	return encoded

def work(modelDir, inputDict):
	"""Compute shape results even when the separate outlook overlay is unavailable."""
	forecast_time = int(inputDict.get('forecastTimeSelect', '0'))
	if not 0 <= forecast_time <= 6:
		raise ValueError('Choose a forecast day from 1 through 7.')
	geojson_input = inputDict.get('geojsonInput', '')
	features = _areas(json.loads(geojson_input)) if geojson_input else []
	fire, thunder = {}, {}
	for feature in features:
		key = str(feature['properties']['shape_id'])
		geometry = shape(feature['geometry'])
		if geometry.geom_type not in ('Polygon', 'MultiPolygon') or geometry.is_empty or not geometry.is_valid:
			raise ValueError(f'Area {key} needs a nonempty, valid polygon or multipolygon.')
		west, south, east, north = geometry.bounds
		if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
			raise ValueError(f'Area {key} contains invalid geographic coordinates.')
		forecast = getSubGridData((south + north) / 2, (west + east) / 2,
			(north - south) / 2, (east - west) / 2, 0.1)
		fire[key], thunder[key] = process_risk(forecast, forecast_time, geometry)
	if geojson_input:
		inputDict['geojsonInput'] = json.dumps({'type': 'FeatureCollection', 'features': features})

	out = {'fire_risk_from_map': fire, 'thunderstorm_risk_from_map': thunder}
	try:
		out['kmz_base64'] = get_kmz_base64(forecast_time)
	except (requests.RequestException, ValueError):
		if not features:
			raise RuntimeError('Could not download the SPC fire outlook overlay. Try again later.')
		out['kmz_base64'] = None
		out['overlay_warning'] = 'The SPC outlook overlay is unavailable. The table uses the separate NDFD forecast.'
	return out


def new(modelDir):
	"""
	Create a new wildfire anticipation model instance with default inputs for the OMF
	interface.
	"""
	defaultInputs = {
		'modelType': modelName
    }
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs)
	return creationCode

@neoMetaModel_test_setup
def _tests():
	"""Exercise the default overlay-only model without contacting the live SPC service."""
	from unittest.mock import patch
	from zipfile import ZipFile, ZipInfo

	modelLoc = Path(__neoMetaModel__._omfDir,"data","Model","admin","Automated Testing of " + modelName)
	if modelLoc.is_dir():
		shutil.rmtree(modelLoc)
	new(modelLoc)
	__neoMetaModel__.renderAndShow(modelLoc)
	sample = BytesIO()
	with ZipFile(sample, 'w') as archive:
		archive.writestr(ZipInfo('doc.kml'), '<kml xmlns="http://www.opengis.net/kml/2.2"><Document/></kml>')
	with patch.object(requests, 'get') as download:
		download.return_value.content = sample.getvalue()
		__neoMetaModel__.runForeground(modelLoc)
		download.return_value.raise_for_status.assert_called_once_with()
	results = json.loads((modelLoc / 'allOutputData.json').read_text())
	assert base64.b64decode(results['kmz_base64'], validate=True) == sample.getvalue()
	__neoMetaModel__.renderAndShow(modelLoc)
	
if __name__ == '__main__':
	_tests()
