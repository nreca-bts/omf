"""
Disaggregate behind-the-meter solar production from net-load and weather data using
contextual source-separation methods.
"""

import json, shutil, datetime, csv, requests
from io import StringIO
from collections import OrderedDict
from os.path import join as pJoin
import numpy as np

# OMF imports
from omf.solvers.CSSS import SolarDisagg
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
hidden = True

def work(modelDir, inputDict):
	"""
	Run the solar disagg model analysis and return the output data used by the OMF
	interface.
	"""
	import pandas as pd

	#plotly imports
	import plotly
	from plotly import __version__
	from plotly.offline import download_plotlyjs, plot
	from plotly import tools
	import plotly.graph_objs as go
	''' Run the model in its directory. '''
	# Delete output file every run if it exists
	outData = {}		
	# Model operations goes here.

	# Each proxy and meter row represents the same quarter-hour.
	days = 90
	intervals = days * 24 * 4
	def readSignal(field, label, header=False):
		rows = csv.reader(StringIO(inputText(modelDir, inputDict, field)))
		names = next(rows, []) if header else None
		width = len(names) if header else 1
		try:
			values = np.asarray(list(rows), dtype=float)
		except ValueError as exc:
			raise ValueError(f"{label} needs a consistent number of numeric columns.") from exc
		if not width or values.shape != (intervals, width) or not np.isfinite(values).all():
			columns = "one column per meter" if header else "one column"
			raise ValueError(f"{label} needs {intervals:,} finite 15-minute readings in {columns}.")
		return names, values

	meterNames, netload = readSignal('meterDataFileName', 'Aggregate Net Loads', header=True)
	_, solarproxy = readSignal('solarDataFileName', 'Solar Load')

	#Gather weather data from asos and interpolate for 15 minute intervals
	timeTemp = OrderedDict()

	#Pulling data from ASOS
	startDate = datetime.datetime.strptime(inputDict.get("year"), "%Y-%m-%d")
	#Use 90 day interval for now
	endDate = datetime.datetime.strftime(startDate + datetime.timedelta(days=days), "%Y-%m-%d")
	flike = StringIO(pullAsosRevised(inputDict.get("year"),inputDict.get("asosStation"), 'tmpf', end=endDate))
	with open(pJoin(modelDir, 'weather.csv'),'w', newline='') as loadTempFile:
		csvwriter = csv.writer(loadTempFile, delimiter=',')
		next(csv.reader(flike))
		for row in csv.reader(flike):
			csvwriter.writerow(row)
	try:
		with open(pJoin(modelDir, 'weather.csv'), newline='') as csvfile:
			#next(csv.reader(flike))
			for row in csv.reader(csvfile):
				if row[2] != 'M':
					timeTemp[datetime.datetime.strptime(row[1], "%Y-%m-%d %H:%M")] = float(row[2])
	except:
		errorMessage = "CSV file is incorrect format."
		raise Exception(errorMessage)

	#Dataframe of temperature data
	realTemps = pd.DataFrame(timeTemp.items(), columns=['date', 'temperature'])
	realTemps['date'] = pd.to_datetime(realTemps['date'], utc=True)
	realTemps.set_index('date', inplace=True)

	# ASOS samples are often off the quarter-hour. Preserve exact observations and
	# use elapsed time, including through gaps, to interpolate the other intervals.
	quarters = pd.date_range(start=startDate, end=endDate, inclusive='left', freq='15min', tz='UTC', name='date')
	combined = realTemps.reindex(realTemps.index.union(quarters))
	pdTemps = combined.interpolate(method='time', limit_direction='both').reindex(quarters)

	#create load regressor from weather data in correct format as nparray
	loadregressors = pdTemps[['temperature']].values
	def createTempInput(temp, size, minTemp=None, maxTemp=None, intercept = False):
		if (minTemp is None):
			minTemp=min(temp)
		if maxTemp is None:
			maxTemp=max(temp)
		minBound=int(np.floor(minTemp / size)) * size
		maxBound=int(np.floor(maxTemp / size)) * size + size

		rangeCount = int((maxBound-minBound) / size)
		result = np.zeros((len(temp), rangeCount+intercept))
		t = 0
		for elem in temp:
			fullRanges = min( int(np.floor((elem-minBound) / size)), rangeCount-1)
			fullRanges = max(0, fullRanges)
			bound      = (minBound+fullRanges*size)
			lastRange  = elem-bound
			res        = [size for elem in range(fullRanges)]
			res.append(lastRange)
			for var in range(rangeCount-fullRanges-1):
				res.append(0)
			if intercept:
				res.append(1)  ## Include an intercept

			result[t,:] = np.array(res)
			t +=1
		return minTemp, maxTemp,result

	#hod = pd.Series([t for t in pdTemps['date']])
	#hod = pd.get_dummies(hod)
	#print(hod)

	#Waiting on algo update for tempregress 
	# Homes consume power even at the lower edge of the first temperature bin.
	Tmin, Tmax, tempregress = createTempInput(pdTemps['temperature'], 20, intercept=True)
	loadregressors = tempregress
	#print(pdTemps['date'].values)
	#print(tempregress)

	#CSSS run CSSS algo for individual home scenario
	print('netload', netload)
	print('solarproxy', solarproxy)
	print('loadregressors', loadregressors)
	print('meterNames', meterNames)
	sdmod0 = SolarDisagg.SolarDisagg_IndvHome(netloads=netload, solarregressors=solarproxy, loadregressors=loadregressors, names=meterNames)
	#
	sdmod0.constructSolve()
	#sdmod0.fitTuneModels()

	#Create subplots in plotly
	#del fig = tools.make_subplots(rows=5, cols=1)

	weatherPlotData = []


	#plot weather and solar canary

	interpWeatherPlotly = go.Scatter(y=pdTemps['temperature'], x=pdTemps.index, name=('Interpolated weather '), marker=dict(color='red'), legendgroup='weather')
	realWeatherPlotly = go.Scatter(y=realTemps['temperature'], x=realTemps.index, name=('Real weather data '), mode = 'markers', marker=dict(color='orange'))
	weatherPlotData = [interpWeatherPlotly, realWeatherPlotly]
	weatherPlotLayout = go.Layout(title='Temperature', legend=dict(x=0, y=1.2, orientation="h"), height=400, width=980)
	weatherPlotLayout['yaxis'].update(title='Fahrenheit')
	solarPlotData = [go.Scatter(y=solarproxy[:, 0], x=pdTemps.index, name=('Solar Proxy'), marker=dict(color='gold'))]
	solarPlotLayout = go.Layout(title='Solar Proxy', showlegend=True, legend=dict(x=0, y=1.2, orientation="h"), height=400, width=980)
	solarPlotLayout['yaxis'].update(title='Watts')

	#plot household loads and solar
	meterPlot = []
	for i, model in enumerate(sdmod0.models):
		if model != 'AggregateLoad':
			solarArray = np.array([item for sublist in sdmod0.models[model]['source'].value.tolist() for item in sublist])
			disaggLoad = (sdmod0.netloads[model] - solarArray)
			measuredLoad = go.Scatter(y=sdmod0.netloads[model], x=pdTemps.index, name=(str(model) + ': Measured Net Load'), marker=dict(color='green'))
			disaggregatedLoad = go.Scatter(y=disaggLoad, x=pdTemps.index, name=(str(model) + ': Estimated Consumption'), marker=dict(color='blue'))
			estimatedSolar = go.Scatter(y=solarArray, x=pdTemps.index, name=(str(model) + ': Estimated Solar (negative)'), marker=dict(color='goldenrod'))
			meterPlotLayout = go.Layout(title=str(model), legend=dict(x=0, y=1.2, orientation="h"), height=400, width=980)
			meterPlotLayout['yaxis'].update(title='Watts')
			meterPlot.append({'data': json.dumps([measuredLoad, disaggregatedLoad, estimatedSolar], cls=plotly.utils.PlotlyJSONEncoder), 'layout': json.dumps(meterPlotLayout, cls=plotly.utils.PlotlyJSONEncoder)})

	graphWeatherJSON = json.dumps(weatherPlotData, cls=plotly.utils.PlotlyJSONEncoder)
	layoutWeatherJSON = json.dumps(weatherPlotLayout, cls=plotly.utils.PlotlyJSONEncoder)
	graphSolarJSON = json.dumps(solarPlotData, cls=plotly.utils.PlotlyJSONEncoder)
	layoutSolarJSON = json.dumps(solarPlotLayout, cls=plotly.utils.PlotlyJSONEncoder)

	#Read latlons of loads for map 
	loadLocations=[]
	with StringIO(inputText(modelDir, inputDict, 'latLonDataFileName')) as csvfile:
		csvreader = csv.DictReader(csvfile, fieldnames=('netLoadName', 'netLoadLat', 'netLoadLon') , delimiter=',')
		for row in csvreader:
			loadLocations.append({'netLoadName': row['netLoadName'], 'netLoadLat': row['netLoadLat'], 'netLoadLon': row['netLoadLon']})

	outData['loadLocations'] = loadLocations
	outData['graphWeatherJSON'] = graphWeatherJSON
	outData['layoutWeatherJSON'] = layoutWeatherJSON
	outData['graphSolarJSON'] = graphSolarJSON
	outData['layoutSolarJSON'] = layoutSolarJSON
	outData['meterJSON'] = meterPlot
	outData['year'] = inputDict.get('year')
	outData['meterNames'] = meterNames

	# Model operations typically ends here.
	# Stdout/stderr.
	outData['stdout'] = 'Success'
	outData['stderr'] = ""
	return outData

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	meterDataFile = "meter-loads-90-days.csv"
	solarDataFile = "solar-proxy-90-days.csv"
	latLonDataFile = "house-solar-weather-coordinates.csv"
	defaultInputs = {
		"user" : "admin",
		"modelType": modelName,
		"meterDataFileName": "input_meter.csv",
		"meterFileName": meterDataFile,
		"solarDataFileName": "input_solar.csv",
		"solarFileName": solarDataFile,
		"latLonDataFileName": "input_latLon.csv",
		"latLonFileName": latLonDataFile,
		"asosStation": "CHO",
		"year": "2017-01-01",
		"created":str(datetime.datetime.now())
	}
	return __neoMetaModel__.new(modelDir, defaultInputs, files={"meterDataFileName": 'solar-disaggregation/meter-loads-90-days.csv', "solarDataFileName": 'solar-disaggregation/solar-proxy-90-days.csv', "latLonDataFileName": 'solar-disaggregation/house-solar-weather-coordinates.csv'})

#Revised asos pulling function to allow entering specific dates
def pullAsosRevised(start, station, datatype, end=None):
	'''This model pulls the hourly temperature for the specified year and ASOS station
	ASOS is the Automated Surface Observing System, a network of about 900 weater stations, they collect data at hourly intervals, they're run by NWS + FAA + DOD, and there is data going back to 1901 for at least some sites.
	This data is also known as METAR data, which is the name of the format its stored in.
	The year cannot be the current year.
	For ASOS station code: https://www.faa.gov/air_traffic/weather/asos/
	Note for USA stations (beginning with a K) you must NOT include the 'K'
	This model will output a folder path, open that path and you will find a csv file containing your data
	For years before 1998 there may or may not be any data, as such the datapull can fail for some years'''
	startDate = datetime.datetime.strptime(start, "%Y-%m-%d")
	startYear = datetime.datetime.strftime(startDate, "%Y")
	startMonth = datetime.datetime.strftime(startDate, "%m")
	startDay = datetime.datetime.strftime(startDate, "%d")
	if end is None:
		endYear = str(int(datetime.datetime.strftime(startDate, "%Y"))+1)
		endMonth = datetime.datetime.strftime(startDate, "%m")
		endDay = datetime.datetime.strftime(startDate, "%d")
	else:
		endDate = datetime.datetime.strptime(end, "%Y-%m-%d")
		endYear = datetime.datetime.strftime(endDate, "%Y")
		endMonth = datetime.datetime.strftime(endDate, "%m")
		endDay = datetime.datetime.strftime(endDate, "%d")
	r = requests.get('https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py', params={'station': station,
		'data': datatype, 'year1': startYear, 'month1': startMonth, 'day1': startDay, 'year2': endYear, 'month2': endMonth,
		'day2': endDay, 'tz': 'Etc/UTC', 'format': 'onlycomma', 'latlon': 'no', 'direct': 'no', 'report_type': [1, 2]})
	data = r.text
	return data

def _storedAsos(start, station, datatype, end=None):
	""" Answer pullAsosRevised from a stored Iowa Environmental Mesonet download of station CHO's 2017 air temperatures. """
	if (station, datatype) != ('CHO', 'tmpf') or not start.startswith('2017-') or not (end or '').startswith('2017-'):
		raise ValueError('The stored ASOS download has only CHO air temperatures (tmpf) for 2017.')
	with open(pJoin(__neoMetaModel__._omfDir, 'static', 'examples', 'weather', 'asos-cho-2017-temperature.csv'), newline='') as f:
		# Like the live service, include readings from the start day up to, but not including, the end day.
		rows = [row for row in csv.reader(f) if start <= row[1] < end]
	return 'station,valid,tmpf\n' + ''.join(','.join(row) + '\n' for row in rows)

@neoMetaModel_test_setup
def _tests():
	""" Run the example with a stored ASOS download in place of the live one, so the test runs offline. The live download is not tested.
	The CSSS solver needs the optional cvxpy package. Without it the test prints that it was skipped. """
	try:
		import cvxpy
	except ImportError:
		print('SKIPPED solarDisagg test: the CSSS solver needs the optional cvxpy package, which is not installed.')
		return
	from unittest.mock import patch
	from omf.models import solarDisagg as model
	modelLoc = pJoin(__neoMetaModel__._omfDir,"data","Model","admin","Automated Testing of " + modelName)
	# Blow away old test results if necessary.
	shutil.rmtree(modelLoc, ignore_errors=True)
	# Create New.
	new(modelLoc)
	# Pre-run.
	__neoMetaModel__.renderAndShow(modelLoc)
	# Run the model.
	with patch.object(model, 'pullAsosRevised', side_effect=_storedAsos):
		__neoMetaModel__.runForeground(modelLoc)
	# Show the output.
	__neoMetaModel__.renderAndShow(modelLoc)
	with open(pJoin(modelLoc, 'allOutputData.json')) as f:
		outData = json.load(f)
	assert outData['meterNames'] == ['House 1', 'House 2', 'House 3'] and len(outData['meterJSON']) == 3, 'Each home has its own chart.'
	assert len(json.loads(outData['graphWeatherJSON'])[0]['y']) == 90 * 24 * 4, 'The weather covers every 15-minute interval.'
	for chart in outData['meterJSON']:
		net, consumption, solar = [np.array(trace['y'], dtype=float) for trace in json.loads(chart['data'])]
		# The solver's constraints: solar is generation (at most 0) and at most the home's net load.
		assert len(solar) == 90 * 24 * 4 and np.isfinite(solar).all() and solar.max() <= 1e-6 and (solar - net).max() <= 1e-6
		# work() draws consumption as net load minus solar, so this only checks the chart, not the solver.
		np.testing.assert_allclose(consumption + solar, net, atol=1e-9)

if __name__ == '__main__':
	_tests()
