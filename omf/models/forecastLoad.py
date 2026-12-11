"""
The various load forecasters in forecastLoad take in some combination of forecasted
temperature, date, and historical demand data to predict future demand data. Its Peak
Likelihood mode, which replaces the forecastTool model, forecasts the next three days'
hourly load with neural networks and gives the likelihood that tomorrow beats the month's
recorded peak and the other forecast days in that month.
"""
import json
from os.path import join as pJoin
import numpy as np
import pandas as pd
from scipy.integrate import quad
from scipy.stats import norm
from omf import forecast as loadForecast
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = "Forecasts hourly load day-ahead using multiple methods, or the next three days' load and the likelihood that tomorrow sets a new peak within that month's forecast window"
hidden = False

# The Peak Likelihood load chart's band around the 72 forecast hours, in percent of the forecast. It is fixed, not estimated.
_UNCERTAINTY = [2.02, 2.41, 2.78, 2.91, 3.48, 4.02, 4.2, 3.96, 3.63, 3.68, 4.19, 4.45, 4.77, 4.94, 4.79, 5.22, 5.58, 5.32, 5.44, 4.85, 5.05, 5.51, 5.71, 5.96, 7.84, 8.44, 8.96, 9.06, 8.81, 8.53, 8.4, 8.06, 7.33, 6.5, 6.15, 6.23, 6.43, 6.34, 6.84, 6.76, 7.17, 7.2, 6.93, 6.83, 6.71, 7.39, 8.49, 9.24, 9.36, 10.64, 9.95, 9.4, 9.6, 9.28, 8.52, 8.78, 8.71, 8.59, 8.34, 8.81, 9.12, 9.53, 10.3, 10.67, 10.89, 10.47, 9.67, 8.95, 8.79, 9.18, 9.92, 10.25]


def work(modelDir, inputDict):
	""" Run the model in its directory. The peakLikelihood mode runs _peakLikelihood instead."""
	# Saved forecastTool models, an alias of this model, have no mode and run the peak likelihood forecast.
	if inputDict.get('mode', 'peakLikelihood' if inputDict.get('modelType') == 'forecastTool' else 'backtest') == 'peakLikelihood':
		return _peakLikelihood(modelDir, inputDict)
	outData = {}
	# A regression needs two weekly observations and at least one hour to predict.
	try:
		weeks = int(str(inputDict.get("rollingWindow", 4)))
	except ValueError as exc:
		raise ValueError("Rolling Window must be a whole number of weeks.") from exc
	demand = pd.read_csv(pJoin(modelDir, inputDict["demandTempDataFileName"]), header=None, skip_blank_lines=False)
	if demand.shape[1] != 2:
		raise ValueError("The demand and temperature CSV needs two columns.")
	if demand.isna().all(axis=1).any():
		raise ValueError("The demand and temperature CSV has an empty hourly row. Fill the missing hour before running the forecast.")
	if weeks < 2 or len(demand) <= 168 * weeks:
		raise ValueError("Use at least two weeks for Rolling Window and provide more hourly rows than the window covers.")
	rawData = demand.fillna(0).to_numpy(dtype=float).tolist()
	actual = [row[0] for row in rawData]

	# Validate the selected window before training the separate neural network.
	df = _history(modelDir, inputDict, 'nnDataFileName', "Neural Net CSV file is incorrect format.")
	df = df.sort_values('dates').reset_index(drop=True)
	if df['dates'].duplicated().any():
		raise ValueError("The neural network history must contain one load per timestamp.")
	all_X, all_y = loadForecast.makeUsefulDf(df)
	nn_pred, nn_accuracy = loadForecast.neural_net_predictions(all_X, all_y)
	outData["actual_nn"] = df['load'][-8760:].tolist()
	test_dates = df['dates'].iloc[-8760:]
	outData["startDate_nn"] = test_dates.iloc[0].strftime('%Y-%m-%dT%H:%M:%SZ')
	# Some histories omit whole days in leap years. An hourly pointInterval
	# would date every later observation and prediction one day too early.
	if test_dates.diff().iloc[1:].ne(pd.Timedelta(hours=1)).any():
		outData["timestamps_nn"] = ((test_dates - pd.Timestamp('1970-01-01')) // pd.Timedelta(milliseconds=1)).tolist()

	(forecasted, MAPE) = loadForecast.rollingDylanForecast(
		rawData, float(inputDict["upBound"]), float(inputDict["lowBound"]), rolling_window=weeks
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
	for key, percent in [("MAPE", MAPE*100), ("MAPE_exp", exp_MAPE*100), ("MAPE_nn", nn_accuracy["test"])]:
		outData[key] = f"{percent:.2f}%" if np.isfinite(percent) else "N/A"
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
		if len(df) < 26280 or not np.isfinite(df[['load', 'tempc']].to_numpy()).all():
			raise ValueError(error)
		# The year/month/day/hour fields are authoritative, even if a CSV also has a dates column.
		calendar = df[['year', 'month', 'day', 'hour']]
		if not (calendar % 1 == 0).all().all() or not df['hour'].between(0, 23).all():
			raise ValueError(error)
		df['dates'] = pd.to_datetime(calendar)
	except (OSError, KeyError, TypeError, ValueError) as exc:
		raise ValueError(error) from exc
	return df


def _peakProbability(previous, peaks, std):
	"""Probability that the first peak strictly exceeds the record and every later peak."""
	# Conditional on tomorrow's value, the comparisons are independent. Marginally they
	# share the same random peak, so multiplying pairwise probabilities would undercount.
	floor = previous if previous is not None else -np.inf
	others = []
	for peak, sigma in zip(peaks[1:], std[1:]):
		if sigma == 0:
			floor = max(floor, peak)
		else:
			others.append(norm(peak, sigma))

	def beatsOthers(value):
		return np.prod([other.cdf(value) for other in others])

	if std[0] == 0:
		return float(beatsOthers(peaks[0])) if peaks[0] > floor else 0.
	tomorrow = norm(peaks[0], std[0])
	if not others:
		return tomorrow.sf(floor)
	# Integrate over tomorrow's percentiles above the record, including a possible zero floor.
	return quad(lambda q: beatsOthers(tomorrow.ppf(q)), tomorrow.cdf(floor), 1)[0]


def _loadPeakNetwork(path):
	"""Load either a user-supplied model or the original Keras 2 networks on newer Keras."""
	from tensorflow import keras

	try:
		model = keras.models.load_model(path, compile=False)
	except ValueError as exc:
		# Keras 3 can lose the first Dense layer's legacy batch_input_shape. The layer
		# after Flatten then has an undefined input size. Restore the fixed architecture.
		if 'fully-defined' not in str(exc) or 'shape' not in str(exc).lower():
			raise
		model = loadForecast.peak_network(24, 53)
		model.load_weights(path)
	# Report MAPE even when a user-supplied network was trained with a different loss.
	model.compile(loss='mape')
	return model


def _peakLikelihood(modelDir, inputDict):
	"""Forecast three complete days and compare the peaks in tomorrow's calendar month."""
	newModel = inputDict['newModel'] == 'True'
	epochs = int(inputDict['epochs']) if newModel else 0
	history = _history(modelDir, inputDict, 'histCurveDataFileName', 'Load CSV file is incorrect format.')
	weatherText = inputText(modelDir, inputDict, 'tempCurveDataFileName')
	try:
		weather = [float(i) for i in weatherText.splitlines() if i.strip()]
		if len(weather) != 72 or not np.isfinite(weather).all():
			raise ValueError
	except ValueError as exc:
		raise ValueError('The Weather Forecast file needs 72 hourly temperatures, one number per line.') from exc

	# The networks need complete days. Keep all readings for the measured peak and chart.
	history = history.sort_values('dates')
	days = history.groupby(history.dates.dt.normalize())['dates']
	completeDays = history[(days.transform('size') == 24) & (days.transform('nunique') == 24)]
	if completeDays.empty:
		raise ValueError('The history needs complete days with one load for each hour.')
	df = completeDays
	loads, accuracies, forecastDays = [], [], []
	for day, (network, noise) in enumerate([('one_day_model', 2.5), ('two_day_model', 5), ('three_day_model', 15)]):
		df, forecastDay = loadForecast.add_day(df, weather[24*day:24*day + 24])
		forecastDays.append(forecastDay)
		all_X, all_y = loadForecast.makeUsefulDf(df, hours_prior=24*(day + 1), noise=noise, structure='3D')
		path = pJoin(modelDir, inputDict[network + 'DataFileName'])
		load, _, accuracy = loadForecast.neural_net_next_day(all_X, all_y, epochs=epochs, hours_prior=24*(day + 1),
			save_file=path if newModel else None, model=None if newModel else _loadPeakNetwork(path), structure='3D')
		loads.append(load)
		accuracies.append(accuracy)

	tomorrow = forecastDays[0]
	peaks = [max(load) for load in loads]
	std = [abs(peak)*accuracy['test']*.01 for peak, accuracy in zip(peaks, accuracies)]
	# Compare only actuals from the original history, never the network's placeholder rows.
	month = history[history['month'] == tomorrow.month]
	earlier = month[month['year'] < tomorrow.year]
	current = month[(month['year'] == tomorrow.year) & (month.dates < tomorrow)]
	previous = float(current['load'].max()) if not current.empty else None
	priorDays = completeDays[(completeDays['month'] == tomorrow.month) & (completeDays['year'] < tomorrow.year)]
	daily = priorDays.groupby(priorDays.dates.dt.date)['load'].max()
	if daily.empty:
		raise ValueError("The history needs complete days in tomorrow's month in an earlier year.")
	horizon = sum(day.month == tomorrow.month for day in forecastDays)
	probability = _peakProbability(previous, peaks[:horizon], std[:horizon])
	outData = {
		'tomorrow_load': loads[0],
		'month_start': tomorrow.replace(day=1).strftime('%Y-%m-%d'),
		'forecast_start': tomorrow.strftime(f"%A, %B {tomorrow.day}, %Y"),
		'peak_comparison_end': forecastDays[horizon-1].strftime(f'%B {tomorrow.day + horizon - 1}, %Y'),
		'peak_percent_chance': round(100 * probability, 2),
		'quantile': round(100 * (daily < peaks[0]).mean(), 2),
		'predicted_peak': [float(daily.median()), previous] + peaks,
		'predicted_peak_limits': [[float(daily.min()), float(daily.max())], [None, None]] +
			[[peak - sigma, peak + sigma] for peak, sigma in zip(peaks, std)]}

	# Plot each measurement in its own day/hour slot. Missing days must not shift the
	# forecast, and last year's February 29 must not appear on this year's March 1.
	def monthSeries(year, rows, length, color):
		values = [None] * length
		for date, load in zip(rows.dates, rows.load):
			index = (date.day - 1) * 24 + date.hour
			if index < length:
				values[index] = float(load)
		return {'name': int(year), 'color': color, 'data': values, 'type': 'line'}

	forecast = sum(loads, [])
	before = [None] * ((tomorrow.day - 1) * 24)
	outData['previous_months'] = [
		dict(monthSeries(year, rows, tomorrow.days_in_month * 24, 'lightgrey'), opacity=.05, enableMouseTracking=False)
		for year, rows in earlier.groupby('year')] + [
		monthSeries(tomorrow.year, current, len(before), 'black'),
		{'name': 'forecast', 'color': 'blue', 'data': before + forecast, 'type': 'line', 'zIndex': 5},
		{'name': 'uncertainty', 'color': '#b3b3ff', 'type': 'arearange',
		 'data': before + [[x - abs(x)*u*.01, x + abs(x)*u*.01] for u, x in zip(_UNCERTAINTY, forecast)]}]
	# Keep the legacy load accuracy fields for readers of saved model results.
	for name, accuracy in zip(['tomorrow', 'two_day_peak', 'three_day_peak'], accuracies):
		outData[name + '_train_accuracy'], outData[name + '_test_accuracy'] = round(accuracy['train'], 2), round(accuracy['test'], 2)
	outData['load_train_accuracy'], outData['load_test_accuracy'] = outData['tomorrow_train_accuracy'], outData['tomorrow_test_accuracy']
	inputDict['newModel'] = 'False'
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
