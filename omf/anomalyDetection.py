"""
Provide reusable anomaly-detection algorithms for demand, meter, and other time-series
data used by OMF models.
"""
import os
from os.path import join as pJoin
import numpy as np
import pandas as pd
from omf.solvers import forecast
from omf.solvers.forecast import suppress_stdout_stderr

def train_prophet(df, modelDir, confidence=0.99):
	# train and cache into modelDir
	"""
	Perform train prophet processing for OMF helper-library workflows.
	"""
	from prophet import Prophet
	m = Prophet(
		yearly_seasonality=True, daily_seasonality=True, interval_width=confidence
	)
	with suppress_stdout_stderr():
		m.fit(df)
		# Predict the future.
	print("PREDICTING!")
	future = m.make_future_dataframe(periods=0)
	forecast = m.predict(future)
	# Prophet returns sorted, distinct timestamps. Match readings by time
	# even when the caller filtered, reordered or repeated observations.
	observations = pd.DataFrame({"ds": pd.to_datetime(df["ds"]), "y": df.y.astype(float)})
	forecast = forecast.merge(observations, on="ds", how="left", validate="one_to_many")
	# Backup the model.
	forecast.to_csv(
		pJoin(modelDir, "forecasted_{}.csv".format(confidence)), index=False
	)
	return forecast

def prophet(df, modelDir, confidence=0.99, cached=""):
	# load cached df if exists, or call train_prophet
	"""
	Perform prophet processing for OMF helper-library workflows.
	"""
	if cached and os.path.isfile(pJoin(modelDir, cached)):
		forecast = pd.read_csv(pJoin(modelDir, cached))
	else:
		forecast = train_prophet(df, modelDir, confidence)
		# detect outliers
	cols = ["y", "yhat", "yhat_lower", "yhat_upper"]
	forecast[cols] = forecast[cols].astype(float)
	forecast["outlier"] = (forecast.y > forecast.yhat_upper) | (
		forecast.y < forecast.yhat_lower
	)
	return forecast

def elliptic_envelope(df, modelDir, norm_confidence=0.95):
	"""
	Perform elliptic envelope processing for OMF helper-library workflows.
	"""
	from sklearn.covariance import EllipticEnvelope
	from scipy.stats import normaltest
	if "ds" in df.columns:
		del df["ds"]
	model = EllipticEnvelope()
	test_stats, p_vals = normaltest(df.values, axis=0)
	normal_cols = p_vals >= (1 - norm_confidence)
	df = df.loc[:, normal_cols].copy()
	if df.shape[1] == 0:
		return None
	df["outlier"] = model.fit_predict(df.values) < 0  # fit_predict gives 1 for inliers and -1 for outliers
	return df

def _forecast_errors(df, modelDir, start_date, model):
	"""Pair each prediction with its corresponding held-out load or daily peak."""
	if model == "neuralNet":
		history = df.copy()
		history["dates"] = pd.date_range(start_date, freq="h", periods=len(history))
		history.columns = ["load", "tempc", "dates"]
		features, load = forecast.backtest_features(history)
		predictions, _ = forecast.neural_net_predictions(features, load)
		actual = load.iloc[-len(predictions):].to_numpy(dtype=float)
		times = None
	elif model == "nextDayPeakKatrina":
		_, predictions, times, actual = forecast.nextDayPeakKatrinaForecast(
			df.values, start_date, modelDir, {}, returnActuals=True
		)
	else:
		raise ValueError(f"Unknown anomaly forecast model: {model}")
	predicted = np.asarray(predictions, dtype=float)
	if not len(predicted) or predicted.shape != np.shape(actual):
		raise ValueError("Expected one load observation per forecast.")
	return predicted, actual, times


def t_test(df, modelDir, start_date, confidence=0.99, model="neuralNet"):
	"""Flag observations outside the forecast's t-based residual band."""
	from scipy.stats import t
	pred, actual, times = _forecast_errors(df, modelDir, start_date, model)
	diff = pred - actual
	width = -t.ppf((1 - confidence) / 2, len(diff)) * np.std(diff)
	flags = np.abs(diff) > width
	if model == "neuralNet":
		return flags, actual, pred.tolist(), pred - width, pred + width
	return flags, actual, times


def percent_error(df, modelDir, start_date, p_error=0.05, model="neuralNet"):
	"""Flag demand differences larger than a fraction of the observed magnitude."""
	if not 0 <= p_error < 1:
		raise ValueError("The error fraction must be at least zero and less than one.")
	pred, actual, times = _forecast_errors(df, modelDir, start_date, model)
	# A zero reading agrees only with a zero forecast. Avoid dividing by zero.
	flags = np.abs(pred - actual) > p_error * np.abs(actual)
	if model == "neuralNet":
		a, b = pred / (1 + p_error), pred / (1 - p_error)
		return flags, actual, pred.tolist(), np.minimum(a, b).tolist(), np.maximum(a, b).tolist()
	return flags, actual, times
