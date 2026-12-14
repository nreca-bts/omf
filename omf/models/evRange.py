"""
Map public electric-vehicle charging stations and compute reachable service areas from
configurable range assumptions.
"""
import math, random, requests, tempfile
from pathlib import Path

from shapely.geometry import Polygon, mapping, box
from shapely.ops import unary_union
from shapely.affinity import translate
from pyproj import Geod

from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
tooltip = 'Map public EV charging stations and the straight-line area within a chosen radius.'
modelName, template = __neoMetaModel__.metadata(__file__)
hidden = True

class NRELAltFuelStationsAPIError(Exception):
	'''Raised when the API call to NREL fails.'''
	pass

class FuelStationCacheError(Exception):
	'''Raised when there is a problem reading or writing the cache file.'''
	pass

def get_randomized_api_key():
	'''returns a random API key'''
	REOPT_API_KEYS = [
		'WhEzm6QQQrks1hcsdN0Vrd56ZJmUyXJxTJFg6pn9',
		'Y8GMAFsqcPtxhjIa1qfNj5ILxN5DH5cjV3i6BeNE',
		'etg8hytwTYRf4CD0c4Vl9U7ACEQnQg6HV2Jf4E5W',
		'BNFaSCCwz5WkauwJe89Bn8FZldkcyda7bNwDK1ic',
		'L2e5lfH2VDvEm2WOh0dJmzQaehORDT8CfCotaOcf',
		'08USmh2H2cOeAuQ3sCCLgzd30giHjfkhvsicUPPf'
	]
	return random.choice(REOPT_API_KEYS)

def filter_fuel_stations(full_results):
	"""
	Perform filter fuel stations processing for the ev range model.
	"""
	keys_to_keep = ['station_name', 'latitude', 'longitude', 'street_address', 'city', 'state']
	# keys_to_keep = ['id', 'station_name', 'latitude', 'longitude', 'street_address', 'city', 'state', 'zip']
	# keys_to_keep = ['id', 'station_name', 'latitude', 'longitude', 'street_address', 'city', 'state', 'zip', 'ev_network', 'ev_connector_types', 'ev_pricing', 'maximum_vehicle_class', 'ev_level1_evse_num', 'ev_level2_evse_num', 'ev_dc_fast_num', 'access_days_time', 'station_phone', 'date_last_confirmed']
	filtered = []
	for station in full_results:
		filtered_station = { key: station.get(key) for key in keys_to_keep }
		filtered.append(filtered_station)
	return filtered

def call_api():
	"""
	Perform call api processing for the ev range model.
	"""
	api_key = get_randomized_api_key()
	url = 'https://developer.nlr.gov/api/alt-fuel-stations/v1.json'
	params = {
		'limit': 'all',
		'api_key': api_key,
		'access':'public',
		'fuel_type':'ELEC',
		'ev_network': 'all',
		'ev_charging_level': 'all',
		'ev_connector_type': 'all'
	}
	response = requests.get(url, params=params, timeout=30)
	if response.ok:
		data = response.json()
		fuel_stations = data.get('fuel_stations', [])
		# A successful HTTP response can still contain only a page of results.
		if 'total_results' in data and int(data['total_results']) != len(fuel_stations):
			raise NRELAltFuelStationsAPIError('The station list is incomplete.')
		return filter_fuel_stations(fuel_stations)
	else:
		raise NRELAltFuelStationsAPIError(f'Station request failed with HTTP {response.status_code}.')
	
def get_cache_filepath():
    """
    Return the cache filepath needed by this workflow.
    """
    app_root = Path(__neoMetaModel__._omfDir).resolve()
    return app_root / 'static' / 'data/transportation/ev-charging-stations.json'

def _coordinates(station):
	"""Accept only locations usable by both the map and the regional union."""
	if not isinstance(station, dict) or not isinstance(station.get('state'), (str, type(None))):
		return None
	try:
		lon, lat = station['longitude'], station['latitude']
		# JSON true/false are numbers to Python but invalid Leaflet coordinates.
		if isinstance(lon, bool) or isinstance(lat, bool):
			return None
		lon, lat = float(lon), float(lat)
	except (KeyError, TypeError, ValueError, OverflowError):
		return None
	if -180 <= lon <= 180 and -90 <= lat <= 90:
		return lon, lat
	return None


def _validStations(results):
	if not isinstance(results, list):
		raise FuelStationCacheError('Expected a list of stations.')
	stations = [s for s in results if _coordinates(s) is not None]
	if not stations:
		raise FuelStationCacheError('No stations with valid coordinates were returned.')
	return stations


def get_cached_results():
	try:
		return _validStations(json.loads(get_cache_filepath().read_text(encoding='utf-8')))
	except (OSError, ValueError) as exc:
		raise FuelStationCacheError('Unable to read the station cache.') from exc


def cache_new_results(results):
	"""Replace the shared cache only after a complete write."""
	path = get_cache_filepath()
	temp_path = None
	try:
		path.parent.mkdir(parents=True, exist_ok=True)
		with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False, encoding='utf-8') as tmp:
			temp_path = Path(tmp.name)
			json.dump(results, tmp, allow_nan=False)
		temp_path.replace(path)
	except (OSError, ValueError, TypeError) as exc:
		raise FuelStationCacheError('Unable to save station data.') from exc
	finally:
		if temp_path is not None:
			temp_path.unlink(missing_ok=True)


_EARTH = Geod(ellps='WGS84')
_BEARINGS = [i * 360 / 64 for i in range(64)]


def _rangePolygons(lon, lat, meters):
	"""Build a WGS84 range ring and split crossings of the antimeridian for GeoJSON."""
	if meters >= _EARTH.inv(lon, lat, lon, 90 if lat >= 0 else -90)[2]:
		raise ValueError('Choose a smaller EV range. A coverage circle would include a geographic pole.')
	n = len(_BEARINGS)
	x, y, _ = _EARTH.fwd([lon] * n, [lat] * n, _BEARINGS, [meters] * n)
	if max(x) - min(x) <= 180:
		return [Polygon(zip(x, y))]
	# Use 0..360 degrees to cut the circle at 180, then wrap the eastern half.
	ring = Polygon(zip([value % 360 for value in x], y))
	return [ring.intersection(box(0, -90, 180, 90)),
		translate(ring.intersection(box(180, -90, 360, 90)), xoff=-360)]


def compute_union_polygon_by_region(stations, ev_range_miles):
	"""Merge the geodesic range rings within each map region."""
	if not math.isfinite(ev_range_miles) or ev_range_miles < 0:
		raise ValueError('EV range must be a finite nonnegative number of miles.')
	result = {'type': 'FeatureCollection', 'features': []}
	if ev_range_miles == 0:
		return result
	regions = {'AK': 'alaska', 'HI': 'hawaii', 'PR': 'puerto_rico'}
	groups = {name: set() for name in ['contiguous', *regions.values()]}
	for station in stations:
		coords = _coordinates(station)
		if coords is not None:
			groups[regions.get(station.get('state'), 'contiguous')].add(coords)
	for region, points in groups.items():
		if not points:
			continue
		buffers = [piece for lon, lat in points for piece in _rangePolygons(lon, lat, ev_range_miles * 1609.344)]
		result['features'].append({'type': 'Feature', 'properties': {'region': region},
			'geometry': mapping(unary_union(buffers))})
	return result


def work(modelDir, inputDict):
	"""Use the station list for both the markers and coverage areas."""
	radius = float(inputDict.get('initialRangeMiles', 100))
	if not math.isfinite(radius) or radius < 0:
		raise ValueError('EV range must be a finite nonnegative number of miles.')
	refresh = str(inputDict.get('refreshCachedResults', '')).lower() in ('true', 'on', '1')
	results = None
	if refresh:
		try:
			results = _validStations(call_api())
		except (requests.RequestException, NRELAltFuelStationsAPIError, FuelStationCacheError, ValueError, AttributeError, TypeError):
			# Exceptions from requests can contain the private API key in the URL.
			message = 'Refresh failed. Using cached stations.'
		else:
			try:
				cache_new_results(results)
				message = 'Downloaded stations and updated the cache.'
			except FuelStationCacheError:
				message = 'Using downloaded stations. The cache could not be updated.'
	else:
		message = 'Using cached stations.'
	if results is None:
		try:
			results = get_cached_results()
		except FuelStationCacheError as exc:
			raise FuelStationCacheError('No usable station data. Select Refresh Cached Results and try again.') from exc
	return {'initial_range_miles': radius, 'fuel_stations': results, 'cache_message': message,
		'coverage_polygon': compute_union_polygon_by_region(results, radius)}


def new(modelDir):
	"""
	Create a new ev range model instance with default inputs for the OMF interface.
	"""
	defaultInputs = {
		'modelType': modelName,
		'initialRangeMiles': 100
    }
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs)
	return creationCode

def _tests():
    # Location
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	modelLoc = Path(__neoMetaModel__._omfDir,'data','Model','admin','Automated Testing of ' + modelName)
	# Blow away old test results if necessary.
	try:
		shutil.rmtree(modelLoc)
	except:
		pass # No previous test results.
	# Create New.
	new(modelLoc)
	# Pre-run.
	__neoMetaModel__.renderAndShow(modelLoc)
	# Run the model.
	__neoMetaModel__.runForeground(modelLoc)
	# Show the output.
	__neoMetaModel__.renderAndShow(modelLoc)
	
if __name__ == '__main__':
	_tests()