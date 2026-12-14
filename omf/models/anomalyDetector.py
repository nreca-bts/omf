"""
The various anomaly detectors in anomalyDetector take in some combination of forecasted
temperature, date, and historical demand data to flag demand data-points as anomalously
high or low.
"""
import shutil, csv, hashlib, json, importlib.util
from pathlib import Path
from os.path import isdir, join as pJoin
from io import StringIO
import numpy as np
import pandas as pd
from sklearn.neighbors import LocalOutlierFactor
from sklearn.ensemble import IsolationForest
import plotly.graph_objs as go
from omf.solvers import anomalyDetection
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = ('Detect anomalies in meter data.')
hidden = False

def _readData(modelDir, inputDict):
	"""Read hourly numeric observations once, without losing a headerless first hour."""
	rows = list(csv.reader(StringIO(inputText(modelDir, inputDict, 'fileDataFileName'))))
	if not rows or not rows[0]:
		raise ValueError('The meter CSV must contain numeric observations.')
	first = [cell.strip() for cell in rows[0]]
	numeric = []
	for cell in first:
		try:
			float(cell)
			numeric.append(True)
		except ValueError:
			numeric.append(False)
	header = None
	if not any(numeric) and all(first):
		header = first
		if len(set(header)) != len(header):
			raise ValueError('Meter CSV column names must be unique.')
		rows = rows[1:]
	if len(rows) < 2:
		raise ValueError('Provide at least two hourly observations.')
	try:
		values = np.asarray(rows, dtype=float)
	except ValueError as exc:
		raise ValueError('Each hourly row must have the same number of numeric readings. Check for missing data.') from exc
	if values.shape[1] != len(first) or not np.isfinite(values).all():
		raise ValueError('Every hour must have a finite reading for each column.')
	return pd.DataFrame(values, columns=header)


def _normalized(df):
	"""Scale features by magnitude while preserving signs and all-zero columns."""
	values = df.to_numpy(dtype=float)
	scale = np.max(np.abs(values), axis=0)
	return values / np.where(scale == 0, 1, scale)


def _prophetForecast(modelDir, series, confidence):
	"""Reuse a saved forecast only for the same dates, readings and interval width."""
	fingerprint = hashlib.sha256(pd.util.hash_pandas_object(series, index=False).values.tobytes()).hexdigest()
	key = Path(modelDir) / f'input_data_{confidence}.csv'
	cached = None
	if key.is_file() and key.read_text() == fingerprint:
		cached = f'forecasted_{confidence}.csv'
	# A failed fit must never mark an older forecast as current.
	if not cached:
		key.unlink(missing_ok=True)
	result = anomalyDetection.prophet(series, modelDir, confidence=confidence, cached=cached)
	if not cached:
		key.write_text(fingerprint)
	return result


def workProphet(modelDir, inputDict, df=None):
	"""Report Prophet bounds, daily peak outliers and the elliptic envelope."""
	if df is None:
		df = _readData(modelDir, inputDict)
	confidence = float(inputDict.get('confidence') or 0.99)
	if not 0.5 <= confidence < 1:
		raise ValueError('Confidence must be at least 0.5 and less than 1.')
	normal = float(inputDict['norm_confidence'])
	if not 0 < normal <= 1:
		raise ValueError('Gaussian level must be greater than zero and at most 1.')
	start = inputDict['startDate']
	label = inputDict.get('yLabel', '').strip()
	if label and label not in df.columns:
		raise ValueError(f'No meter column named {label!r}. Leave the dependent variable blank to use the first column.')
	target = df[label] if label else df.iloc[:, 0]
	out = {'startDate': start, 'y': target.tolist()}

	if str(inputDict.get('demandTempBool', '')).lower() in ('on', 'true', '1'):
		if df.shape[1] != 2 or len(df) < 96:
			raise ValueError('The peak test needs at least four days of hourly load and temperature in two columns. Uncheck it to run the other methods.')
		flags, actual, times = anomalyDetection.t_test(df, modelDir, start, confidence, model='nextDayPeakKatrina')
		out['katrina_outlier'] = [(time, demand) for time, flag, demand in zip(times, flags, actual) if flag]
		if target.name != df.columns[0]:
			out['peakLoad'] = df.iloc[:, 0].tolist()

	if importlib.util.find_spec('prophet'):
		series = pd.DataFrame({'ds': pd.date_range(start=start, freq='h', periods=len(df)), 'y': target})
		forecast = _prophetForecast(modelDir, series, confidence)
		for field in ('yhat', 'yhat_upper', 'yhat_lower'):
			out[field] = forecast[field].tolist()
		out['prophet_outlier'] = forecast['outlier'].tolist()

	# The normality test needs at least eight observations and nonconstant features.
	features = df.loc[:, df.nunique() > 1]
	if len(df) >= 8 and not features.empty:
		# Keep input names such as "ds" separate from reserved forecast column names.
		try:
			elliptic = anomalyDetection.elliptic_envelope(pd.DataFrame(features.to_numpy()), modelDir, normal)
		except (ValueError, np.linalg.LinAlgError) as error:
			# The robust support may consist entirely of repeated readings, even in
			# a nonconstant column. Other detectors can still use these readings.
			if not isinstance(error, np.linalg.LinAlgError) and "covariance matrix" not in str(error).lower():
				raise
			out['ellipticWarning'] = 'Elliptic Envelope could not estimate covariance from these readings. The other detectors ran independently.'
			return out
		if elliptic is not None:
			out['elliptic_outlier'] = elliptic.outlier.tolist()
	return out


def _outlierPlot(df, classifier):
	labels = classifier.fit_predict(_normalized(df))
	x = np.arange(len(df))
	y = df.iloc[:, 0].to_numpy()
	flagged = labels == -1
	return [go.Scatter(x=x, y=y, name='data', mode='lines+markers'),
		go.Scatter(x=x[flagged], y=y[flagged], name='outliers', mode='markers')]


def _contamination(value):
	fraction = float(value)
	if not 0 <= fraction <= 0.5:
		raise ValueError('Contamination must be between 0 and 0.5.')
	return fraction or 'auto'


def workLof(modelDir, inputDict, df=None):
	"""Fit Local Outlier Factor to all columns and plot the first column."""
	if df is None:
		df = _readData(modelDir, inputDict)
	neighbors = int(inputDict['neighbors'])
	if neighbors < 1:
		raise ValueError('Local Outlier Factor needs at least one neighbor.')
	return _outlierPlot(df, LocalOutlierFactor(n_neighbors=min(neighbors, len(df) - 1),
		contamination=_contamination(inputDict['contaminationLof'])))


def workIso(modelDir, inputDict, df=None):
	"""Fit Isolation Forest to all columns and plot the first column."""
	if df is None:
		df = _readData(modelDir, inputDict)
	samples = float(inputDict['samples'])
	estimators = int(inputDict['estimators'])
	if not 0 < samples <= 1 or estimators < 1:
		raise ValueError('Isolation Forest needs at least one tree and a sample fraction greater than zero and at most 1.')
	return _outlierPlot(df, IsolationForest(max_samples=max(1, int(samples * len(df))), n_estimators=estimators,
		contamination=_contamination(inputDict['contaminationIso']), random_state=42))


def workSAX(modelDir, inputDict, df=None):
	"""Plot the first reading of every complete SAX window, colored by pattern frequency."""
	from scipy.special import ndtri

	if df is None:
		df = _readData(modelDir, inputDict)
	windowSize = int(inputDict['windowSize'])
	alphabetSize = int(inputDict['alphabetSize'])
	if not 1 <= windowSize <= len(df):
		raise ValueError(f'SAX window size must be between 1 and the number of readings ({len(df)}).')
	if not 3 <= alphabetSize <= 20:
		raise ValueError('SAX alphabet size must be between 3 and 20.')

	# Equal-probability bins of the standard normal distribution. Each symbol fits in a byte.
	cuts = ndtri(np.arange(1, alphabetSize) / alphabetSize)
	series = _normalized(df)[:, 0]
	words = []
	for window in np.lib.stride_tricks.sliding_window_view(series, windowSize):
		sd = window.std()
		# Keep the original SAX threshold to avoid amplifying noise in near-flat windows.
		if sd >= 0.01:
			window = (window - window.mean()) / sd
		words.append(np.searchsorted(cuts, window).astype(np.uint8).tobytes())

	return [go.Bar(x=np.arange(len(words)), y=df.iloc[:len(words), 0].to_numpy(),
		marker={'color': _saxRepeatCounts(words), 'colorbar': {'title': 'repeats'},
			'colorscale': 'thermal', 'showscale': True})]


def _saxRepeatCounts(words):
	"""Sum the frequencies of each word and repeated grammar pattern at its start."""
	from collections import defaultdict

	# Tuple keys keep complete words separate and identify a pattern regardless of
	# how the grammar grouped its words. Locations are offsets in the original series.
	sequence = [(word,) for word in words]
	locations = defaultdict(set)
	for i, word in enumerate(sequence):
		locations[word].add(i)

	while len(sequence) > 1:
		pairs = defaultdict(list)
		for i, pair in enumerate(zip(sequence, sequence[1:])):
			pairs[pair].append(i)

		# Merge repeated adjacent pairs in first-seen order. Each symbol can
		# participate in at most one replacement per pass.
		merged = sequence.copy()
		for (left, right), starts in pairs.items():
			if len(starts) < 2:
				continue
			matches = []
			for i in starts:
				if merged[i] == left and merged[i+1] == right and (not matches or i > matches[-1] + 1):
					matches.append(i)
			if len(matches) < 2:
				continue
			pattern = left + right
			for i in matches:
				merged[i], merged[i+1] = pattern, None
			# Score every occurrence, including matches that overlap in the input.
			locations[pattern] = {i for i in locations[left] if i + len(left) in locations[right]}
		if None not in merged:
			break
		sequence = [symbol for symbol in merged if symbol is not None]

	counts = np.zeros(len(words), dtype=int)
	for starts in locations.values():
		counts[list(starts)] += len(starts)
	return counts


def work(modelDir, inputDict):
	"""Use the same hourly rows for all detectors."""
	df = _readData(modelDir, inputDict)
	outData = workProphet(modelDir, inputDict, df)
	for key, detector in [('plotLof', workLof), ('plotIso', workIso), ('plotSax', workSAX)]:
		outData[key] = plotlyJson(detector(modelDir, inputDict, df))
	return outData


def runtimeEstimate(modelDir):
	''' Estimated runtime of model in minutes. '''
	return 8.5

def new(modelDir, **inputs):
	""" Create a new instance of this model. Returns true on success, false on failure. Keyword arguments replace default inputs. """
	fName = "ercot-south-load-temperature-three-years.csv"
	defaultInputs = {
		"created": "2015-06-12 17:20:39.308239",
		"modelType": modelName,
		"fileDataFileName": "input_file.csv",
		"fileName": fName,
		"confidence": "0.99",
		"norm_confidence": "0.90",
		"startDate": "2002-01-01",
		"contaminationLof": "0",
		"contaminationIso": "0",
		"neighbors": "20",
		"estimators": "100",
		"samples":"0.1",
		"alphabetSize":"9",
		"windowSize":"12",
		"demandTempBool":"True",
		**inputs
	}
	return __neoMetaModel__.new(modelDir, defaultInputs, files={"fileDataFileName": 'forecasting/ercot-south-load-temperature-three-years.csv'})


@neoMetaModel_test_setup
def _tests():
	"""
	Run the default inputs on the first year of hourly observations.
	No column of the data passes the elliptic envelope's normality test, so run again with Elliptic - Gaussian Level 1, which
	passes every column. Then check what each method found.
	"""
	for suffix, inputs in [("", {}), (" Elliptic", {"norm_confidence": "1"})]:
		modelLoc = pJoin(__neoMetaModel__._omfDir, "data", "Model", "admin", "Automated Testing of " + modelName + suffix)
		# Blow away old test results if necessary.
		if isdir(modelLoc):
			shutil.rmtree(modelLoc)
		new(modelLoc, **inputs)  # Create New.
		dataPath = pJoin(modelLoc, "input_file.csv")
		with open(dataPath) as f:
			rows = f.readlines()[:8760]
		with open(dataPath, "w") as f:
			f.writelines(rows)
		__neoMetaModel__.renderAndShow(modelLoc)  # Show the inputs.
		__neoMetaModel__.runForeground(modelLoc)  # Run the model.
		__neoMetaModel__.renderAndShow(modelLoc)  # Show the output.
		with open(pJoin(modelLoc, "allOutputData.json")) as f:
			outData = json.load(f)
		demand = [float(row.split(",")[0]) for row in rows]
		assert len(outData["y"]) == len(demand) and np.allclose(outData["y"], demand), "The demand is the first column of every row."
		assert 0 < len(outData["katrina_outlier"]) < 0.1 * len(rows) / 24, "The T-test flags some days, but under a tenth of them."
		flagged = sum(outData.get("elliptic_outlier", [])) / len(rows)
		assert abs(flagged - (0.1 if inputs else 0)) < 0.01, "The elliptic envelope runs only when a column passes, and flags its default 10% of rows."
		for plot in ["plotLof", "plotIso"]:
			data, outliers = json.loads(outData[plot])
			assert 0 < len(outliers["x"]) < len(data["x"]), "LOF and Isolation Forest flag some rows but not all."
		sax = json.loads(outData["plotSax"])[0]
		assert len(sax["x"]) == len(rows) - 11, "SAX-Sequitur scores every complete 12-hour window."
		assert 0 < min(sax["marker"]["color"]) < max(sax["marker"]["color"]), "Every SAX window gets a repeat count, and the counts vary."
		assert outData["startDate"] == "2002-01-01", "The output keeps the start date the charts use."


if __name__ == "__main__":
	_tests()
