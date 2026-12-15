"""Download an hourly weather history or forecast and export it as a one-column CSV."""
import csv, json, math, os, shutil
from os.path import isdir, join as pJoin
from omf.solvers import weather
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from datetime import timedelta, datetime, timezone


# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = "Download historical weather data for a given location for use in other models."
hidden = False

def _hourlyForecast(response):
	"""Expand one numeric DWML parameter on its UTC timeline, including explicit missing intervals."""
	def items(value):
		return value if isinstance(value, list) else [value]

	def text(value):
		return value.get('#text') if isinstance(value, dict) else value

	def timestamp(value):
		parsed = datetime.fromisoformat(text(value).replace('Z', '+00:00'))
		return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)

	data = response['dwml']['data']
	# DWML can include more than one time layout. Use the one named by the requested variable.
	series = [entry for group in data['parameters'].values() for entry in items(group)
		if isinstance(entry, dict) and 'value' in entry]
	if len(series) != 1:
		raise ValueError("NDFD did not return a single numeric forecast series.")
	parameter = series[0]
	layouts = items(data['time-layout'])
	key = parameter.get('@time-layout')
	layout = next((item for item in layouts if item.get('layout-key') == key), None)
	if layout is None and key is None and len(layouts) == 1:
		layout = layouts[0]
	if not layout or not layout.get('start-valid-time'):
		raise ValueError("NDFD response is missing the forecast time layout.")
	starts = [timestamp(raw) for raw in items(layout['start-valid-time'])]
	hour = timedelta(hours=1)
	ends = ([timestamp(raw) for raw in items(layout['end-valid-time'])]
		if 'end-valid-time' in layout else starts[1:] + [starts[-1] + hour])
	values = items(parameter['value'])
	if not len(starts) == len(ends) == len(values):
		raise ValueError("NDFD time periods and forecast readings have different lengths.")
	if any(b <= a for a, b in zip(starts, starts[1:])) or any(b <= a for a, b in zip(starts, ends)):
		raise ValueError("NDFD returned invalid forecast periods.")

	# A valid zero is a measurement. Only nil values and gaps are missing.
	result = []
	for i, (start, end, raw) in enumerate(zip(starts, ends, values)):
		value = text(raw)
		number = float(value) if value not in (None, '') else -9999.0
		if i + 1 < len(starts):
			end = min(end, starts[i + 1])
		while starts[0] + len(result) * hour < start:
			result.append(-9999.0)
		while starts[0] + len(result) * hour < end:
			result.append(number)
	return starts[0], result


def _nsrdb(year, latitude, longitude, parameter):
	"""Read the requested NSRDB column after the metadata rows, keyed by its UTC calendar fields."""
	from omf.solvers.pysam import NLR_KEY
	if parameter == 'Surface Albedo Pressure':  # Saved models used this label.
		parameter = 'Surface Albedo'
	frame = weather.nlr_get_nsrdb_data('goes_aggregated', float(longitude), float(latitude),
		year, NLR_KEY, interval=60, leap_day='true')
	if parameter not in frame:
		raise ValueError(f"NSRDB did not return the requested {parameter} column.")
	rows = frame.iloc[3:][['Year', 'Month', 'Day', 'Hour', parameter]]
	return weather.hourlyWeatherYear(year, (
		(datetime(int(y), int(m), int(d), int(h)), value)
		for y, m, d, h, value in rows.itertuples(index=False, name=None)))


# Columns of the NSRDB GOES typical meteorological year (TMY) v4 and the API attribute that
# returns each. Column names follow the NSRDB CSV header, as mapped in pvlib.iotools.psm4.VARIABLE_MAP;
# attributes are those listed at https://developer.nlr.gov/docs/solar/nsrdb/nsrdb-GOES-tmy-v4-0-0-download/
_TMY_ATTRIBUTES = {
	'GHI': 'ghi', 'DNI': 'dni', 'DHI': 'dhi',
	'Clearsky GHI': 'clearsky_ghi', 'Clearsky DNI': 'clearsky_dni', 'Clearsky DHI': 'clearsky_dhi',
	'Temperature': 'air_temperature', 'Dew Point': 'dew_point', 'Relative Humidity': 'relative_humidity',
	'Pressure': 'surface_pressure', 'Wind Speed': 'wind_speed', 'Wind Direction': 'wind_direction',
	'Surface Albedo': 'surface_albedo', 'Precipitable Water': 'total_precipitable_water',
	'Solar Zenith Angle': 'solar_zenith_angle'}
# Saved studies name columns of the retired 1991-2005 TMY3 station files. These have an NSRDB
# column with the same quantity and unit. The other TMY3 columns have none.
_TMY3_COLUMNS = {
	'GHI (W/m^2)': 'GHI', 'DNI (W/m^2)': 'DNI', 'DHI (W/m^2)': 'DHI',
	'Dry-bulb (C)': 'Temperature', 'Dew-point (C)': 'Dew Point', 'RHum (%)': 'Relative Humidity',
	'Presssure (mbar)': 'Pressure', 'Wspd (m/s)': 'Wind Speed', 'Wdir (degrees)': 'Wind Direction',
	'Alb (unitless)': 'Surface Albedo', 'Pwat (cm)': 'Precipitable Water'}


def _nsrdbKey():
	"""Read the key at run time, so it never sits in the source or the model inputs."""
	key = os.environ.get('NSRDB_API_KEY', '').strip()
	if not key:
		raise RuntimeError('Set NSRDB_API_KEY in the OMF server environment to download the NSRDB typical year.')
	return key


def _typicalYear(year, latitude, longitude, parameter):
	"""Place one column of the NSRDB GOES typical year on the UTC hours of the selected year."""
	# 'TBD' was the default before a parameter was chosen.
	parameter = _TMY3_COLUMNS.get(parameter, 'GHI' if parameter in (None, '', 'TBD') else parameter)
	if parameter not in _TMY_ATTRIBUTES:
		raise ValueError(f"The NSRDB typical year has no {parameter} column. Choose one of: {', '.join(_TMY_ATTRIBUTES)}.")
	key = _nsrdbKey()
	try:
		frame = weather.nlr_get_nsrdb_data('goes_tmy', float(longitude), float(latitude), 'tmy', key,
			attributes=[_TMY_ATTRIBUTES[parameter]], interval=60)
	except weather.requests.RequestException:
		# The request URL carries the key, so do not repeat the connection error.
		raise RuntimeError('Unable to connect to the NSRDB service.') from None
	except Exception as error:
		raise RuntimeError(str(error).replace(key, '[NSRDB_API_KEY]')) from None
	if parameter not in frame:
		raise ValueError(f"NSRDB did not return the requested {parameter} column.")
	# A typical year joins months from different years, so its Year column is not a calendar.
	# NSRDB omits February 29 from typical years. In a leap year those hours stay missing.
	rows = frame.iloc[3:][['Month', 'Day', 'Hour', parameter]]
	return weather.hourlyWeatherYear(year, (
		(datetime(int(year), int(m), int(d), int(h)), value)
		for m, d, h, value in rows.itertuples(index=False, name=None)))


def work(modelDir, inputDict):
	"""Download one numeric weather series and write its hourly values to weather.csv."""
	source = inputDict['source']
	if source != 'ndfd':
		start = datetime(int(inputDict['year']), 1, 1, tzinfo=timezone.utc)
	if source =='ASOS':
		station = inputDict['stationASOS']
		parameter = inputDict['weatherParameterASOS']
		data = weather.pullAsos(inputDict['year'], station, parameter)
	elif source == 'USCRN':
		station = inputDict['stationUSCRN']
		parameter = inputDict['weatherParameterUSCRN']
		data = weather.pullUscrn(inputDict['year'], station, parameter)
	elif source == 'PirateWeather':
		parameter = inputDict['weatherParameterPirateWeather']
		lat = inputDict['LatInput']
		long = inputDict['LonInput']
		data = weather.pullPirateWeather(inputDict['year'], lat, long, parameter, units='si')
	elif source == 'NSRDB':
		data = _nsrdb(inputDict['year'], inputDict['LatInput'], inputDict['LonInput'], inputDict['weatherParameterNSRDB'])
	elif source == 'easySolarGhi':
		# GHI is the station measurement used as input to the DHI/DNI estimates.
		data = weather.pullUscrn(inputDict['year'], inputDict['easySolarStation'], 'SOLARAD')
	elif source in ('easySolarDhi', 'easySolarDni'):
		estimates = weather.get_synth_dhi_dni(inputDict['easySolarStation'], inputDict['year'])
		column = 0 if source == 'easySolarDhi' else 2
		data = [row[column] for row in estimates]
	elif source == 'tmy3':
		# The TMY3 station files at rredc.nrel.gov are gone. Saved studies keep the 'tmy3' value and get the NSRDB typical year.
		data = _typicalYear(inputDict['year'], inputDict['LatInput'], inputDict['LonInput'], inputDict.get('weatherParameterTmy3'))
	elif source == 'ndfd':
		parameter = inputDict['ndfdParam']
		if parameter in ('wx', 'icons', 'wwa', 'critfireo', 'dryfireo', 'conhazo'):
			raise ValueError("Choose a numeric NDFD element for hourly output.")
		response = weather.get_ndfd_data(inputDict['LatInput'], inputDict['LonInput'], [parameter])
		start, data = _hourlyForecast(response)
	else:
		raise ValueError(f"Unknown weather source: {source}")

	if inputDict["pullCDSCoperData"] == 'on':
		year = int( inputDict['year'] )
		lat = inputDict['LatInput']
		long = inputDict['LonInput']
		successful = weather.get_cds_coper_data( latitude=float(lat), longitude=float(long), year=year, modelDir=modelDir)
		if (successful == False):
			raise Exception("CDS Copernicus Weather Pulling Code Failed")

	# Keep missing readings in the one-column export while letting the chart display gaps.
	missing = [-9999, -99999, -999, -99] if source in ('USCRN', 'easySolarGhi') else [-9999]
	data = [float(x) if x is not None and math.isfinite(float(x)) else -9999.0 for x in data]
	with open(pJoin(modelDir, 'weather.csv'), 'w', newline='') as f:
		csv.writer(f).writerows([x] for x in data)
	return {
		'rawData': data,
		'startDate': start.isoformat().replace('+00:00', 'Z'),
		'missingCodes': missing,
		'errorCount': sum(x in missing for x in data),
		'stdout': 'Success' }


def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	source = [
        'ASOS',
        'USCRN',
        'pirateWeather',
        'nsrdb',
        'easySolarGhi',
        'easySolarDhi',
        'easySolarDni',
        #'tmy3',
        #'surfrad',
        #'ndfd'
        ][0]
	defaultInputs = {
		"user": "admin",
		'source': source,
		"year": "2013",
		"stationASOS": "LWD",
		"stationUSCRN": "KY_Versailles_3_NNW",
		"weatherParameterUSCRN": "SOLARAD",
		"weatherParameterASOS": "tmpc",
		'LatInput': '39.828362',
		'LonInput': '-98.579490',
		'weatherParameterPirateWeather': '',
		'weatherParameterNSRDB': 'Pressure',
		'easySolarStation': 'TX_Austin_33_NW',
		'weatherParameterTmy3': 'GHI',
		'ndfdParam': '',
		'pullCDSCoperData': 'off',
		"modelType": modelName}
	return __neoMetaModel__.new(modelDir, defaultInputs)

@neoMetaModel_test_setup
def _tests():
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	modelLoc = pJoin(__neoMetaModel__._omfDir, "data", "Model", "admin", "Automated Testing of " + modelName)
	if isdir(modelLoc):
		shutil.rmtree(modelLoc)
	new(modelLoc) # Create New.
	__neoMetaModel__.renderAndShow(modelLoc) # Pre-run.
	from unittest.mock import patch
	from types import SimpleNamespace
	sample = SimpleNamespace(status_code=200, text='station,valid,tmpc\nLWD,2013-01-01 00:55,0.5\n')
	with patch.object(weather.requests, 'get', return_value=sample):
		__neoMetaModel__.runForeground(modelLoc)
	with open(pJoin(modelLoc, 'allOutputData.json')) as output:
		results = json.load(output)
	assert results['rawData'][0] == 0.5 and results['errorCount'] == 8759
	__neoMetaModel__.renderAndShow(modelLoc) # Show the output.

if __name__ == '__main__':
	_tests()
