"""
The various load forecasters in forecastLoad take in some combination of forecasted
temperature, date, and historical demand data to predict future demand data. Its Peak
Likelihood mode, which replaces the forecastTool model, forecasts the next three days'
hourly load with neural networks and gives the statistical likelihood that tomorrow will
be the monthly peak.
"""
import json
from os.path import join as pJoin
from datetime import datetime as dt
import numpy as np
import pandas as pd
from scipy.stats import norm
from omf import forecast as loadForecast
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = "Forecasts hourly load day-ahead using multiple methods, or the next three days' load and the likelihood that tomorrow sets the monthly peak"
hidden = False

# The Peak Likelihood load chart's band around the 72 forecast hours, in percent of the forecast. It is fixed, not estimated.
_UNCERTAINTY = [2.02, 2.41, 2.78, 2.91, 3.48, 4.02, 4.2, 3.96, 3.63, 3.68, 4.19, 4.45, 4.77, 4.94, 4.79, 5.22, 5.58, 5.32, 5.44, 4.85, 5.05, 5.51, 5.71, 5.96, 7.84, 8.44, 8.96, 9.06, 8.81, 8.53, 8.4, 8.06, 7.33, 6.5, 6.15, 6.23, 6.43, 6.34, 6.84, 6.76, 7.17, 7.2, 6.93, 6.83, 6.71, 7.39, 8.49, 9.24, 9.36, 10.64, 9.95, 9.4, 9.6, 9.28, 8.52, 8.78, 8.71, 8.59, 8.34, 8.81, 9.12, 9.53, 10.3, 10.67, 10.89, 10.47, 9.67, 8.95, 8.79, 9.18, 9.92, 10.25]


def work(modelDir, inputDict):
	""" Run the model in its directory. The peakLikelihood mode runs _peakLikelihood instead."""
	# Saved forecastTool models, an alias of this model, have no mode and run the peak likelihood forecast.
	if inputDict.get('mode', 'peakLikelihood' if inputDict['modelType'] == 'forecastTool' else 'backtest') == 'peakLikelihood':
		return _peakLikelihood(modelDir, inputDict)
	outData = {}
	rawData = []
	actual = []

	# neural net time
	df = _history(modelDir, inputDict, 'nnDataFileName', "Neural Net CSV file is incorrect format.")
	all_X, all_y = loadForecast.makeUsefulDf(df)
	nn_pred, nn_accuracy = loadForecast.neural_net_predictions(all_X, all_y)
	outData["actual_nn"] = df['load'][-8760:].tolist()

	# read it in as a list of lists
	try:
		df = pd.read_csv(pJoin(modelDir, inputDict["demandTempDataFileName"]), header=None)
		df.columns = ["load", "tempc"]
		df["dates"] = pd.date_range(
			start=inputDict["simStartDate"], freq="h", periods=df.shape[0]
		)
		print(df.shape[0])
	except ZeroDivisionError:
		errorMessage = "CSV file is incorrect format. Please see valid format definition at <a target='_blank' href = 'https://github.com/dpinney/omf/wiki/Models-~-storagePeakShave#demand-file-csv-format'>\nOMF Wiki storagePeakShave - Demand File CSV Format</a>"
		raise Exception(errorMessage)


	rawData = df[["load", "tempc"]].fillna(0).values.tolist()
	del df

	# populate actual list
	for x in range(len(rawData)):
		actual.append(float(rawData[x][0]))

	(forecasted, MAPE) = loadForecast.rollingDylanForecast(
		rawData, float(inputDict["upBound"]), float(inputDict["lowBound"])
	)

	(exp, exp_MAPE) = loadForecast.exponentiallySmoothedForecast(
		rawData, float(inputDict["alpha"]), float(inputDict["beta"])
	)

	# parse json params for nextDayPeakKatrina
	try:
		params = json.loads(inputText(modelDir, inputDict, "katSpecDataFileName") or "{}")
	except ValueError:
		params = {}

	pred_demand = loadForecast.nextDayPeakKatrinaForecast(
		rawData, inputDict["simStartDate"], modelDir, params
	)
	pred_demand = np.transpose(np.array(pred_demand)).tolist()

	# zucc it up
	prophet_partitions = int(inputDict.get("prophet", 0))
	if prophet_partitions > 1:
		prophet, prophet_low, prophet_high = loadForecast.prophetForecast(
			rawData, inputDict["simStartDate"], modelDir, inputDict["prophet"]
		)

		# write our outData
	outData["startDate"] = inputDict["simStartDate"]
	outData["actual"] = actual
	outData["forecasted"] = forecasted
	outData["doubleExp"] = exp
	outData["neuralNet"] = nn_pred
	outData["MAPE"] = "%0.2f%%" % (MAPE*100)
	outData["MAPE_exp"] = "%0.2f%%" % (exp_MAPE*100)
	outData["MAPE_nn"] = "%0.2f%%" % nn_accuracy["test"]
	outData["peakDemand"] = pred_demand
	if prophet_partitions > 1:
		outData["prophet"] = prophet
		outData["prophetLow"] = prophet_low
		outData["prophetHigh"] = prophet_high
	return outData


def _history(modelDir, inputDict, key, error):
	''' Read the stored multi-year hourly history that inputDict[key] names, with load, tempc, year, month, day and hour columns, and date its rows. '''
	try:
		df = pd.read_csv(pJoin(modelDir, inputDict[key]))
		assert df.shape[0] >= 26280 # must be longer than 3 years
		if 'dates' not in df.columns:
			df['dates'] = df.apply(lambda x: dt(int(x['year']), int(x['month']), int(x['day']), int(x['hour'])), axis=1)
	except:
		raise Exception(error)
	return df


def _highestPeak(df, day):
	''' The highest load in day's month, other than on day itself, or 0 when there is none. '''
	peak = df[(df['year'] == day.year) & (df['month'] == day.month) & (df['day'] != day.day)]['load'].max()
	return 0 if np.isnan(peak) else peak


def _peakLikelihood(modelDir, inputDict):
	''' Forecast the next three days' hourly load with a neural network for each day ahead, and the likelihood that tomorrow sets the monthly peak. '''
	import tensorflow as tf
	epochs = int(inputDict['epochs'])
	newModel = inputDict['newModel'] == 'True'
	df = _history(modelDir, inputDict, 'histCurveDataFileName', 'Load CSV file is incorrect format.')
	weatherText = inputText(modelDir, inputDict, 'tempCurveDataFileName')
	try:
		weather = [float(i) for i in weatherText.split('\n') if i != '']
		assert len(weather) == 72
	except:
		raise Exception('The Weather Forecast file needs 72 hourly temperatures, one number per line.')
	# Keep only the days with all 24 hours.
	df = df.sort_values(by='dates')
	d = dict(df.groupby(df.dates.dt.date)['dates'].count())
	df = df[df['dates'].dt.date.apply(lambda x: d[x] == 24)]
	# Append each forecast day's temperatures, then forecast its load with that day's network: a new one trained on the
	# history and saved over the stored one, or the stored one. Days in the next month are not forecast.
	loads, accuracies = [], []
	for day, (network, noise) in enumerate([('one_day_model', 2.5), ('two_day_model', 5), ('three_day_model', 15)]):
		df, forecastDay = loadForecast.add_day(df, weather[24*day:24*day + 24])
		if day == 0:
			tomorrow = forecastDay
		elif forecastDay.month != tomorrow.month:
			break
		all_X, all_y = loadForecast.makeUsefulDf(df, hours_prior=24*(day + 1), noise=noise, structure='3D')
		path = pJoin(modelDir, inputDict[network + 'DataFileName'])
		load, _, accuracy = loadForecast.neural_net_next_day(all_X, all_y, epochs=epochs, hours_prior=24*(day + 1),
			save_file=path if newModel else None, model=None if newModel else tf.keras.models.load_model(path), structure='3D')
		loads.append(load)
		accuracies.append(accuracy)
	peaks = [max(load) for load in loads]
	# Daily peaks of this month in earlier years. Known bug, kept from forecastTool: add_day drops the dates column, so when
	# day 2 or 3 falls in the next month the run fails here.
	hourly = df[(df['month'] == tomorrow.month) & (df['year'] != tomorrow.year)]
	daily = hourly.groupby(hourly.dates.dt.date)['load'].max()
	outData = {
		'tomorrow_load': loads[0],
		'month_start': dt(tomorrow.year, tomorrow.month, 1).strftime("%A, %B %-d, %Y"),
		'forecast_start': tomorrow.strftime("%A, %B %-d, %Y"),
		'quantile': round(daily[daily < peaks[0]].shape[0]/float(daily.shape[0])*100, 2),
		'predicted_peak': [daily.median(), _highestPeak(df, tomorrow)] + peaks,
		'predicted_peak_limits': [[daily.min(), daily.max()], [0, 0]] + [[peak*(1 + accuracy['test']*.01), peak*(1 - accuracy['test']*.01)] for peak, accuracy in zip(peaks, accuracies)]}
	# The load chart: this month in earlier years in grey, this year's load before the forecast in black, the forecast in
	# blue, and the fixed band around it, stacked on a transparent series below it.
	forecast = sum(loads, [])
	thisMonth = df[(df['month'] == tomorrow.month) & (df['year'] == tomorrow.year)]['load'].tolist()
	before = [None]*(len(thisMonth) - 72)
	outData['previous_months'] = [{'name': year.item(), 'color': 'lightgrey', 'data': hourly[hourly['year'] == year]['load'].tolist(), 'type': 'line', 'opacity': .05, 'enableMouseTracking': False} for year in hourly.year.unique()] + [
		{'name': tomorrow.year, 'color': 'black', 'data': thisMonth[:-72], 'type': 'line'},
		{'name': 'forecast', 'color': 'blue', 'data': before + forecast, 'type': 'line', 'zIndex': 5},
		{'name': 'uncertainty', 'color': '#b3b3ff', 'data': before + [x*u*.01*2 for u, x in zip(_UNCERTAINTY, forecast)]},
		{'id': 'transparent', 'color': 'rgba(255,255,255,0)', 'data': before + [x*(1 - u*.01) for u, x in zip(_UNCERTAINTY, forecast)]}]
	# Each network's train and test MAPE. The page's Load and Peak columns both show tomorrow's.
	for name, accuracy in zip(['tomorrow', 'two_day_peak', 'three_day_peak'], accuracies):
		outData[name + '_train_accuracy'], outData[name + '_test_accuracy'] = round(accuracy['train'], 2), round(accuracy['test'], 2)
	outData['load_train_accuracy'], outData['load_test_accuracy'] = outData['tomorrow_train_accuracy'], outData['tomorrow_test_accuracy']
	# Each peak is normal, with its test MAPE as a percent standard deviation. Tomorrow sets the monthly peak if its peak
	# beats the highest load so far this month and the day-2 and day-3 peaks.
	std = [peak*accuracy['test']*.01 for peak, accuracy in zip(peaks, accuracies)]
	beatsMonth = 1 - norm(peaks[0], std[0]).cdf(_highestPeak(df[:-48], tomorrow))
	beatsDay2, beatsDay3 = [1 - norm(0, 1).cdf(-(peaks[0] - peak) / ((std[0]**2 + s**2)**.5)) for peak, s in zip(peaks[1:], std[1:])]
	outData['peak_percent_chance'] = round(beatsMonth*beatsDay2*beatsDay3*100, 2)
	# Known bug, kept from forecastTool: New Model? is saved as a list, so the page then shows True and the next run trains new networks.
	inputDict['newModel'] = ['False']
	return outData


def new(modelDir, **inputs):
	""" Create a new instance of this model. Returns true on success, false on failure. Keyword arguments replace default inputs. """
	defaultInputs = {
		"user": "admin",
		"mode": "backtest",
		"demandTempDataFileName": "input_demandTemp.csv",
		"fileName": "ERCOT_south_shortened.csv",
		"nnDataFileName": "input_nn.csv",
		"nnFileName": "d_Texas_17yr_TempAndLoad.csv",
		"katSpecDataFileName": "input_katSpec.json",
		"lowBound": 0.95,
		"upBound": 1.05,
		"rollingWindow": 4,
		"alpha": 0.95,
		"beta": 0.05,
		"simStartDate": "2002-01-01",
		"modelType": modelName,
		"prophet": 0,
		# Peak likelihood inputs.
		"histCurveDataFileName": "input_histCurve.csv",
		"histFileName": "Texas_1pm.csv",
		"tempCurveDataFileName": "input_tempCurve.csv",
		"tempFileName": "72hr_TexasTemp.csv",
		"epochs": "20",
		"newModel": "False",
		"one_day_modelDataFileName": "input_one_day_model.h5",
		"one_day_model_filename": "one_day_model.h5",
		"two_day_modelDataFileName": "input_two_day_model.h5",
		"two_day_model_filename": "two_day_model.h5",
		"three_day_modelDataFileName": "input_three_day_model.h5",
		"three_day_model_filename": "three_day_model.h5",
		**inputs}
	return __neoMetaModel__.new(modelDir, defaultInputs, files={
		"demandTempDataFileName": "ERCOT_south_shortened.csv",
		"nnDataFileName": "d_Texas_17yr_TempAndLoad.csv",
		"histCurveDataFileName": "Texas_1pm.csv",
		"tempCurveDataFileName": "72hr_TexasTemp.csv",
		"one_day_modelDataFileName": "one_day_model.h5",
		"two_day_modelDataFileName": "two_day_model.h5",
		"three_day_modelDataFileName": "three_day_model.h5"})


@neoMetaModel_test_setup
def _tests():
	""" Run the default backtest, then the peak likelihood forecast that the retired forecastTool model ran by default. Both need TensorFlow. """
	for suffix, inputs in [("", {}), (" Peak Likelihood", {"mode": "peakLikelihood"})]:
		modelLoc = pJoin(__neoMetaModel__._omfDir, "data", "Model", "admin", "Automated Testing of " + modelName + suffix)
		# Blow away old test results if necessary.
		shutil.rmtree(modelLoc, ignore_errors=True)
		new(modelLoc, **inputs)
		# Show the inputs, run, and show the outputs.
		__neoMetaModel__.renderAndShow(modelLoc)
		__neoMetaModel__.runForeground(modelLoc)
		__neoMetaModel__.renderAndShow(modelLoc)
		with open(pJoin(modelLoc, "allOutputData.json")) as f:
			outData = json.load(f)
		assert ("peak_percent_chance" if inputs else "MAPE_nn") in outData, "Each mode has its own results."


if __name__ == "__main__":
	_tests()
