"""
Estimate the avoided energy use of one metered site with CalTRACK 2.0 methods: the daily
degree-day model and, for hourly meter data, the time-of-week and temperature (TOWT) model.
This is a screening M&V estimate. It makes no non-routine adjustments and treats the meter
as a single site.

Section numbers in comments refer to CalTRACK Methods, version 2.0
(https://docs.caltrack.org/en/latest/methods.html) and its technical appendix.
"""

import csv, datetime as dt, json, math, re, shutil, tempfile
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers import weather

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = 'Estimate avoided energy use at one site from meter and temperature data with CalTRACK 2.0 methods.'
hidden = False

METHODS = {'caltrackDaily': 'CalTRACK daily', 'caltrackHourly': 'CalTRACK hourly (TOWT)'}
TIME_ZONES = {
	'America/New_York': 'Eastern', 'America/Chicago': 'Central', 'America/Denver': 'Mountain',
	'America/Phoenix': 'Arizona', 'America/Los_Angeles': 'Pacific', 'America/Anchorage': 'Alaska',
	'Pacific/Honolulu': 'Hawaii', 'UTC': 'UTC'}
template.globals = dict(template.globals, timeZones=TIME_ZONES)
MAX_ROWS = 200000
# Readings outside the world record range (-128.6 F and 134 F) are taken as missing-value codes such as -9999.
TEMPERATURE_RANGE_F = (-130.0, 140.0)

# CalTRACK daily method.
BALANCE_POINTS_F = tuple(range(30, 91, 3))  # 3.2.1.1-3.2.1.2: search 30-90 F; 3.2.3: at most 3 F apart.
MIN_NONZERO_DEGREE_DAYS = 10  # 3.2.2.2.1: days with non-zero degree days per year.
MIN_TOTAL_DEGREE_DAYS = 20  # 3.2.2.2.2: degree days per year.
BASELINE_DAYS = 365  # 2.2.1.1 and 3.1.3: fit to the 365 days before the intervention.
MAX_MISSING_DAYS = 37  # 2.2.1.2: no more than 37 days (10%) missing for daily methods.
MIN_HOURS_PER_DAY = 12  # 2.2.2.1 and 2.2.2.3: no more than 50% of a day's hourly values missing.
# CalTRACK hourly (TOWT) method.
MAX_INTERPOLATED_HOURS = 6  # 2.2.4.1: interpolate temperature gaps of up to six hours.
MIN_HOURLY_COVERAGE = 0.9  # 2.2.1.2: over 90% of hours in the month and the months either side.
OCCUPIED_SHARE = 0.65  # 3.8.4: share of underpredicted hours that marks a time of week occupied.
TOWT_BIN_ENDPOINTS_F = (30, 45, 55, 65, 75, 90)  # 3.9.1.1
MIN_BIN_HOURS = 20  # 3.9.1.2
# Savings uncertainty. CalTRACK 4.3.2.4.6 gives coefficients a, b and d for daily data, which replace the 1.26
# factor of ASHRAE Guideline 14-2014, Section 4.2.11.4, Equation 4-7.
FSU_DAILY = (-0.00024, 0.03535, 1.00286)
FSU_G14_FACTOR = 1.26
# Baseline model criteria. The Guideline is not freely available, so these values are as reported in published
# summaries, not read from ASHRAE Guideline 14-2014 itself:
# - CV(RMSE) below 25% when savings uncertainty is not computed and 12 months of post-retrofit data are used:
#   Lawrence Berkeley National Laboratory report LBNL-187225 (2015), p. 20; also ACEEE Summer Study 2016, paper 4-821,
#   p. 4-4. The limits for other reporting lengths were not checked, so the 25% limit is applied to every period.
# - NMBE within 0.5%: ACEEE Summer Study 2016, paper 4-821, p. 4-4.
# - Savings stated within 50% at 68% confidence: ACEEE paper 4-821, p. 4-5, and ASHRAE Journal, Sept. 2017, p. 19.
# CalTRACK 4.3.2.1 recommends CV(RMSE) of at most 100% for portfolio use.
G14_CVRMSE = 0.25
G14_NMBE = 0.005
G14_FSU = 0.5
G14_FSU_CONFIDENCE = 0.68
CALTRACK_CVRMSE = 1.0

LIMITS = ('This is a screening M&V estimate for one site. It makes no non-routine adjustments, so changes in use, '
	'occupancy or equipment other than the project are counted as savings or losses. It handles electricity only, '
	'reports savings for the reporting period as metered (CalTRACK 4.1.2 does not annualize), and does not aggregate '
	'sites into a portfolio.')


def _plainCsvName(inputs, key, label):
	''' Return a file name the form stored in the model folder, or raise. '''
	name = inputs.get(key)
	if not isinstance(name, str) or not re.fullmatch(r'[\w.\- ]+\.csv', name, re.IGNORECASE) or name.startswith('output_'):
		raise ValueError(f'Choose a {label} CSV file.')
	return name


def _csvPath(modelDir, inputs, key, label):
	name = _plainCsvName(inputs, key, label)
	path = Path(modelDir, name)
	if path.is_symlink() or not path.is_file():
		raise ValueError(f'Upload the {label} CSV file.')
	return path


def _readSeries(path, label, zone):
	''' Read a CSV of timestamps (first column) and numbers (second column) into a float Series on naive local time.
	Blank, NaN, NULL and M values are missing (CalTRACK 2.2.1.3). Timestamps with a UTC offset are converted to zone. '''
	try:
		with open(path, encoding='utf-8-sig', errors='replace', newline='') as stream:
			rows = [(number, row) for number, row in enumerate(csv.reader(stream), 1) if any(cell.strip() for cell in row)]
	except csv.Error as error:
		raise ValueError(f'The {label} file is not a readable CSV file: {error}.') from None
	if rows and _isHeader(rows[0][1]):
		rows = rows[1:]
	if len(rows) < 2:
		raise ValueError(f'The {label} file needs a row for each timestamp: a timestamp column, then a value column.')
	if len(rows) > MAX_ROWS:
		raise ValueError(f'The {label} file has more than {MAX_ROWS} rows.')
	stamps, values = [], []
	for number, row in rows:
		if len(row) < 2:
			raise ValueError(f'{label} file, line {number}: expected a timestamp and a value.')
		text = row[1].strip()
		if text.lower() in MISSING_TOKENS:
			values.append(math.nan)
		elif _isNumber(text):
			value = float(text)
			values.append(value if math.isfinite(value) else math.nan)
		else:
			raise ValueError(f'{label} file, line {number}: "{text[:20]}" is not a number.')
		stamps.append(row[0].strip())
	index = _parseTimes(stamps, None)
	if index.isna().any():
		# For example, spreadsheets write midnight as a date alone. Parse each timestamp separately.
		index = _parseTimes(stamps, 'mixed')
	if getattr(index.dt, 'tz', None) is not None:
		index = index.dt.tz_convert(zone).dt.tz_localize(None)
	bad = index.isna().to_numpy()
	if bad.any():
		number = rows[int(np.argmax(bad))][0]
		raise ValueError(f'{label} file, line {number}: "{stamps[int(np.argmax(bad))][:30]}" is not a date and time. Use YYYY-MM-DD HH:MM.')
	return pd.Series(values, index=pd.DatetimeIndex(index), dtype=float).sort_index(kind='stable')


MISSING_TOKENS = ('', 'nan', 'null', 'na', 'n/a', 'none', 'm')


def _parseTimes(stamps, format):
	try:
		return pd.to_datetime(pd.Series(stamps), errors='coerce', format=format)
	except (ValueError, TypeError):
		# Offsets that change, for example at daylight saving time, need a common zone.
		return pd.to_datetime(pd.Series(stamps), errors='coerce', format=format, utc=True)


def _isNumber(text):
	try:
		float(text)
		return True
	except ValueError:
		return False


def _isHeader(row):
	''' A first row whose first cell is not a date, or whose second cell is text, is a header. '''
	try:
		pd.Timestamp(row[0].strip())
	except (ValueError, TypeError):
		return True
	return len(row) > 1 and row[1].strip().lower() not in MISSING_TOKENS and not _isNumber(row[1])


def _dedupe(series, label, how, warnings):
	''' Combine repeated timestamps: average them, or keep the first and flag conflicts (CalTRACK 2.3.2.1). '''
	if not series.index.has_duplicates:
		return series
	if how == 'mean':
		return series.groupby(level=0).mean()
	grouped = series.groupby(level=0)
	conflicts = int((grouped.nunique(dropna=False) > 1).sum())
	if conflicts:
		warnings.append(f'{conflicts} {label} timestamps appear more than once with different values. The first value was kept '
			'(CalTRACK 2.3.2.1). Check for a second meter or a daylight saving time repeat.')
	return grouped.first()


def _resolution(series, label):
	''' Return 'daily' or 'hourly' for the median spacing of the timestamps. '''
	steps = np.diff(series.index.values).astype('timedelta64[s]').astype(float)
	steps = steps[steps > 0]
	if not len(steps):
		raise ValueError(f'The {label} file needs at least two different timestamps.')
	step = float(np.median(steps))
	if step == 86400:
		return 'daily'
	if step == 3600:
		return 'hourly'
	if step < 3600:
		return 'subhourly'
	raise ValueError(f'The {label} readings are {step / 3600:g} hours apart. Use daily or hourly readings.')


def _readMeter(path, zone, warnings):
	''' Daily or hourly kWh. Zero readings are missing for electricity (CalTRACK 2.2.1.4). '''
	series = _readSeries(path, 'meter', zone)
	resolution = _resolution(series, 'meter')
	if resolution == 'subhourly':
		raise ValueError('The meter readings are less than an hour apart. Sum them to hourly or daily kWh first.')
	series.index = series.index.normalize() if resolution == 'daily' else series.index.floor('h')
	series = _dedupe(series, 'meter', 'first', warnings)
	negative = int((series < 0).sum())
	if negative:
		warnings.append(f'{negative} meter readings are negative, which can mean unreported net metering (CalTRACK 2.3.5). '
			'They were used as given. Review them before relying on the result.')
	series = series.mask(series == 0)
	return series, resolution


def _readTemperature(path, units, zone, warnings):
	''' Daily or hourly temperature in F. Readings closer together than an hour are averaged within each hour. '''
	series = _readSeries(path, 'temperature', zone)
	if units == 'C':
		series = series * 9 / 5 + 32
	resolution = _resolution(series, 'temperature')
	if resolution == 'daily':
		series.index = series.index.normalize()
	else:
		series.index = series.index.floor('h')
		resolution = 'hourly'
	series = _dedupe(series, 'temperature', 'mean', warnings)
	return _plausible(series, warnings), resolution


def _plausible(series, warnings):
	low, high = TEMPERATURE_RANGE_F
	implausible = int(((series < low) | (series > high)).sum())
	if implausible:
		warnings.append(f'{implausible} temperature readings below {low:g} F or above {high:g} F were treated as missing.')
	return series.mask((series < low) | (series > high))


def _asosTemperature(station, start, end, zone, warnings):
	''' Hourly local temperatures in F from the ASOS archive. omf.solvers.weather.pullAsos returns one calendar year
	of UTC hours per request; years that overlap the study by less than a day are skipped. '''
	first = pd.Timestamp(start).tz_localize(zone, ambiguous=True, nonexistent='shift_forward').tz_convert('UTC')
	last = (pd.Timestamp(end) + pd.Timedelta(days=1)).tz_localize(zone, ambiguous=True, nonexistent='shift_forward').tz_convert('UTC')
	pieces = []
	for year in range(first.year, last.year + 1):
		yearStart = pd.Timestamp(year=year, month=1, day=1, tz='UTC')
		overlap = min(last, yearStart.replace(year=year + 1)) - max(first, yearStart)
		if overlap < pd.Timedelta(days=1):
			continue
		try:
			values = np.asarray(weather.pullAsos(year, station, 'tmpf'), dtype=float)
		except RuntimeError as error:
			# A timeout, a failed connection or an error status from the archive.
			raise RuntimeError(f'{error} To run without the download, choose Temperature file as the temperature source and upload temperatures.') from None
		pieces.append(pd.Series(values, index=pd.date_range(yearStart, periods=len(values), freq='h')))
	series = pd.concat(pieces)
	series = series.mask(series == -9999)
	series.index = series.index.tz_convert(zone).tz_localize(None)
	# The hour repeated when daylight saving time ends is averaged.
	series = series.groupby(level=0).mean()
	return _plausible(series, warnings)


def _dailyFromHourly(series, total):
	''' Days with at least 12 valid hours. Missing hours are filled with the day's mean (CalTRACK 2.2.2.1, 2.2.2.3). '''
	valid = series.dropna()
	grouped = valid.groupby(valid.index.normalize())
	mean = grouped.mean()
	daily = mean * 24 if total else mean
	return daily.mask(grouped.count() < MIN_HOURS_PER_DAY)


def _inputs(modelDir, inputs):
	''' Check and convert the form's inputs. Saved studies without the optional inputs get the defaults. '''
	p = {}
	p['method'] = inputs.get('method', 'caltrackDaily')
	if p['method'] not in METHODS:
		raise ValueError('Choose the CalTRACK daily or hourly method.')
	p['zone'] = inputs.get('timeZone', 'America/Chicago')
	if p['zone'] not in TIME_ZONES:
		raise ValueError('Choose a time zone from the list.')
	try:
		p['confidence'] = float(inputs.get('confidenceLevel', 90)) / 100
	except (TypeError, ValueError):
		p['confidence'] = math.nan
	if not 0.5 <= p['confidence'] <= 0.99:
		raise ValueError('Confidence level must be from 50 to 99 percent.')
	dates = {}
	for key, label in [('baselineStart', 'Baseline start'), ('baselineEnd', 'Baseline end'),
			('reportingStart', 'Reporting start'), ('reportingEnd', 'Reporting end')]:
		try:
			dates[key] = pd.Timestamp(dt.date.fromisoformat(str(inputs.get(key, '')).strip()))
		except ValueError:
			raise ValueError(f'{label} must be a date written YYYY-MM-DD.') from None
	if not dates['baselineStart'] <= dates['baselineEnd'] < dates['reportingStart'] <= dates['reportingEnd']:
		raise ValueError('Dates must run in order: baseline start, baseline end, then reporting start and end after the baseline.')
	p.update(dates)
	p['source'] = inputs.get('temperatureSource', 'csv')
	if p['source'] not in ('csv', 'asos'):
		raise ValueError('Choose a temperature file or an ASOS station.')
	p['units'] = inputs.get('temperatureUnits', 'F')
	if p['units'] not in ('F', 'C'):
		raise ValueError('Choose Fahrenheit or Celsius temperatures.')
	p['meterPath'] = _csvPath(modelDir, inputs, 'meterDataFileName', 'meter')
	if p['source'] == 'csv':
		p['temperaturePath'] = _csvPath(modelDir, inputs, 'temperatureDataFileName', 'temperature')
	else:
		p['station'] = str(inputs.get('asosStation', '')).strip().upper()
		if not re.fullmatch(r'[A-Z0-9]{3,4}', p['station']):
			raise ValueError('Enter the three- or four-character ASOS station identifier, such as DSM.')
	return p


def _ols(X, y, w=None):
	''' Least squares fit, weighted when w is given. Returns coefficients, fitted values and the matrix rank. '''
	if w is None:
		beta, _, rank, _ = np.linalg.lstsq(X, y, rcond=None)
	else:
		root = np.sqrt(w)
		beta, _, rank, _ = np.linalg.lstsq(X * root[:, None], y * root, rcond=None)
	return beta, X @ beta, int(rank)


def fitDaily(temperature, usage, maxPValue=1.0):
	''' Fit and select a CalTRACK daily model (3.2-3.4) to days with valid usage per day and mean temperature (F).
	CalTRACK 2.0 removed the p-value screen (appendix 3.4.3.2), so maxPValue defaults to 1, which keeps every candidate
	with non-negative coefficients. '''
	T = np.asarray(temperature, dtype=float)
	y = np.asarray(usage, dtype=float)
	n = len(y)
	ssTot = float(((y - y.mean()) ** 2).sum())
	counts = {'qualified': 0, 'disqualified': 0, 'notAttempted': 0}
	best = None

	def candidate(kind, columns, names, balance):
		nonlocal best
		X = np.column_stack([np.ones(n)] + columns)
		c = X.shape[1] - 1
		if n - c - 1 < 1:
			counts['notAttempted'] += 1
			return
		beta, fitted, rank = _ols(X, y)
		if rank < X.shape[1]:
			counts['notAttempted'] += 1
			return
		residual = y - fitted
		ssRes = float(residual @ residual)
		dfe = n - c - 1
		# 3.4.3.3: adjusted R-squared; 3.4.3.1.4: zero for the intercept-only model.
		r2adj = 0.0 if c == 0 or ssTot == 0 else 1 - (ssRes / dfe) / (ssTot / (n - 1))
		cov = ssRes / dfe * np.linalg.inv(X.T @ X)
		se = np.sqrt(np.maximum(np.diag(cov), 0))
		with np.errstate(divide='ignore', invalid='ignore'):
			p = 2 * stats.t.sf(np.abs(beta / se), dfe)
		p = np.where(se > 0, p, 0.0)
		# 3.4.3.2: every estimate must be non-negative.
		if (beta < 0).any() or (p[1:] > maxPValue).any():
			counts['disqualified'] += 1
			return
		counts['qualified'] += 1
		# 3.4.3.3: keep the highest adjusted R-squared.
		if best is None or r2adj > best['r2adj']:
			best = {'type': kind, 'r2adj': r2adj, 'beta': beta, 'se': se, 'p': p, 'names': ['intercept'] + names,
				'heatingBalancePointF': balance[0], 'coolingBalancePointF': balance[1], 'c': c}

	def sufficient(degreeDays):
		# 3.2.2.2: enough days with heating or cooling and enough degree days in total.
		return (degreeDays > 0).sum() >= MIN_NONZERO_DEGREE_DAYS and degreeDays.sum() >= MIN_TOTAL_DEGREE_DAYS

	hdd = {b: np.maximum(b - T, 0) for b in BALANCE_POINTS_F}  # 3.3.5
	cdd = {b: np.maximum(T - b, 0) for b in BALANCE_POINTS_F}  # 3.3.4
	# 3.4.3.1: intercept-only, HDD-only, CDD-only, then HDD and CDD models.
	candidate('intercept_only', [], [], (None, None))
	for b in BALANCE_POINTS_F:
		if sufficient(hdd[b]):
			candidate('hdd_only', [hdd[b]], ['beta_hdd'], (b, None))
		else:
			counts['notAttempted'] += 1
	for b in BALANCE_POINTS_F:
		if sufficient(cdd[b]):
			candidate('cdd_only', [cdd[b]], ['beta_cdd'], (None, b))
		else:
			counts['notAttempted'] += 1
	for cool in BALANCE_POINTS_F:
		for heat in BALANCE_POINTS_F:
			# 3.2.2.1: cooling balance point at or above the heating balance point.
			if heat > cool:
				continue
			if sufficient(hdd[heat]) and sufficient(cdd[cool]):
				candidate('hdd_cdd', [hdd[heat], cdd[cool]], ['beta_hdd', 'beta_cdd'], (heat, cool))
			else:
				counts['notAttempted'] += 1
	if best is None:
		raise ValueError('No CalTRACK daily model qualified: every candidate had a negative coefficient. Check the meter data.')
	best['candidates'] = counts
	return best


def predictDaily(model, temperature):
	''' Usage per day from a fitted daily model (3.3.2). '''
	T = np.asarray(temperature, dtype=float)
	params = dict(zip(model['names'], model['beta']))
	result = params['intercept'] + np.zeros_like(T)
	if 'beta_hdd' in params:
		result = result + params['beta_hdd'] * np.maximum(model['heatingBalancePointF'] - T, 0)
	if 'beta_cdd' in params:
		result = result + params['beta_cdd'] * np.maximum(T - model['coolingBalancePointF'], 0)
	return result


def _lag1(residuals):
	''' Lag-1 autocorrelation of residuals on a regular index, using only consecutive pairs that are both present. '''
	values = np.asarray(residuals, dtype=float)
	pairs = ~np.isnan(values[1:]) & ~np.isnan(values[:-1])
	if pairs.sum() < 3:
		return 0.0
	a, b = values[:-1][pairs], values[1:][pairs]
	if a.std() == 0 or b.std() == 0:
		return 0.0
	return float(np.corrcoef(a, b)[0, 1])


def fitStatistics(observed, fitted, parameters, residualSeries):
	''' R-squared, CV(RMSE) and NMBE with n - parameters degrees of freedom, and the lag-1 autocorrelation. For the daily
	model parameters is CalTRACK's c, the explanatory variables without the intercept (4.3.2.2). '''
	y, f = np.asarray(observed, dtype=float), np.asarray(fitted, dtype=float)
	n, mean = len(y), float(np.mean(y))
	residual = y - f
	ssRes, ssTot = float(residual @ residual), float(((y - mean) ** 2).sum())
	df = n - parameters
	rho = _lag1(residualSeries)
	# ASHRAE Guideline 14 effective sample size. Negative autocorrelation is not credited.
	nPrime = n * (1 - max(rho, 0)) / (1 + max(rho, 0))
	return {'n': n, 'parameters': parameters, 'df': df, 'mean': mean, 'r2': 1 - ssRes / ssTot if ssTot else 0.0,
		'cvrmse': math.sqrt(ssRes / df) / mean, 'nmbe': float(residual.sum()) / (df * mean), 'rho': rho, 'nPrime': nPrime}


def savingsUncertainty(fit, df, counterfactual, avoided, intervals, months, confidence, method):
	''' Absolute uncertainty of avoided energy use and the fractional savings uncertainty (FSU).
	Daily: CalTRACK 4.3.2.4, FSU = t (a M^2 + b M + d) CV(RMSE) sqrt((P/P')(1 + 2/P')(1/Q)) / F.
	Hourly: ASHRAE Guideline 14-2014 Eq. 4-7, which has 1.26 in place of (a M^2 + b M + d).
	t is two-sided at the confidence level, P' = P (1 - rho)/(1 + rho), Q the reporting intervals and F the savings
	fraction. The absolute band is FSU times the savings, that is the same terms times the counterfactual use. '''
	if intervals < 1 or fit['nPrime'] <= 0 or df < 1:
		return None, None
	factor = FSU_G14_FACTOR if method == 'caltrackHourly' else FSU_DAILY[0] * months ** 2 + FSU_DAILY[1] * months + FSU_DAILY[2]
	t = stats.t.ppf(1 - (1 - confidence) / 2, df)
	nPrime = fit['nPrime']
	band = t * factor * fit['cvrmse'] * math.sqrt(fit['n'] / nPrime * (1 + 2 / nPrime) / intervals) * counterfactual
	return float(band), (float(band / abs(avoided)) if avoided else None)


def _towtBins(T):
	''' CalTRACK 3.9.1.2: merge temperature bins with fewer than 20 hours, from the outside in. '''
	endpoints = list(TOWT_BIN_ENDPOINTS_F)
	while endpoints:
		edges = [-np.inf] + endpoints + [np.inf]
		counts = [int(((T > lo) & (T <= hi)).sum()) for lo, hi in zip(edges, edges[1:])]
		drop = set()
		if counts[0] < MIN_BIN_HOURS:
			drop.add(endpoints[0])
		if counts[-1] < MIN_BIN_HOURS:
			drop.add(endpoints[-1])
		if not drop:
			drop = {edges[i + 1] for i in range(1, len(counts) - 1) if counts[i] < MIN_BIN_HOURS}
		if not drop:
			break
		endpoints = [e for e in endpoints if e not in drop]
	return endpoints


def _towtFeatures(T, endpoints):
	''' CalTRACK 3.9.1.3-3.9.1.5: binned temperature features that sum to the temperature. '''
	edges = [-np.inf] + list(endpoints) + [np.inf]
	columns = [np.minimum(T, edges[1])]
	columns += [np.clip(T - lo, 0, hi - lo) for lo, hi in zip(edges[1:-1], edges[2:])]
	return np.column_stack(columns)


def _towtDesign(timeOfWeek, T, occupied, endpoints, interact):
	''' CalTRACK 3.10: 168 time-of-week indicators and temperature features, separate for occupied and unoccupied
	hours. Indicators repeated for occupied hours would duplicate columns, so as in OpenEEmeter only the temperature
	features are split by occupancy. '''
	indicators = np.zeros((len(T), 168))
	indicators[np.arange(len(T)), timeOfWeek] = 1
	features = _towtFeatures(T, endpoints)
	if not interact:
		return np.hstack([indicators, features])
	mode = occupied[timeOfWeek][:, None]
	return np.hstack([indicators, features * mode, features * (1 - mode)])


def fitTowt(index, temperature, usage, weights):
	''' Fit one CalTRACK TOWT model (3.8-3.11) by weighted least squares. index holds the hour starts. '''
	T, y, w = (np.asarray(a, dtype=float) for a in (temperature, usage, weights))
	timeOfWeek = np.asarray(index.dayofweek * 24 + index.hour)
	# 3.8.3: fixed-balance-point degree-hour model; 3.8.4: occupied if over 65% of its hours are underpredicted.
	_, fitted, _ = _ols(np.column_stack([np.ones(len(y)), np.maximum(50 - T, 0), np.maximum(T - 65, 0)]), y, w)
	hours = np.bincount(timeOfWeek, minlength=168)
	under = np.bincount(timeOfWeek, weights=(y > fitted).astype(float), minlength=168)
	occupied = np.where(hours > 0, under / np.maximum(hours, 1) > OCCUPIED_SHARE, False).astype(float)
	endpoints = _towtBins(T)
	interact = 0 < occupied[timeOfWeek].sum() < len(y)
	X = _towtDesign(timeOfWeek, T, occupied, endpoints, interact)
	beta, fitted, rank = _ols(X, y, w)
	return {'beta': beta, 'occupied': occupied, 'endpoints': endpoints, 'interact': bool(interact), 'parameters': rank}


def predictTowt(model, index, temperature):
	timeOfWeek = np.asarray(index.dayofweek * 24 + index.hour)
	X = _towtDesign(timeOfWeek, np.asarray(temperature, dtype=float), model['occupied'], model['endpoints'], model['interact'])
	return X @ model['beta']


def _flagExtremes(usage, unit, warnings):
	''' CalTRACK 2.3.6: flag baseline use more than three interquartile ranges above the median for review. '''
	q1, median, q3 = np.percentile(usage, [25, 50, 75])
	extreme = int((usage > median + 3 * (q3 - q1)).sum())
	if extreme:
		warnings.append(f'{extreme} baseline {unit} use more than the median plus three interquartile ranges. Review them (CalTRACK 2.3.6).')


def _baselineWindow(p):
	''' CalTRACK 3.1.3: the 365 days immediately before the intervention, within the entered baseline. '''
	start = max(p['baselineStart'], p['baselineEnd'] - pd.Timedelta(days=BASELINE_DAYS - 1))
	return start, p['baselineEnd']


def _runDaily(p, meter, meterResolution, temperature, temperatureResolution, warnings):
	usage = meter if meterResolution == 'daily' else _dailyFromHourly(meter, True)
	temps = temperature if temperatureResolution == 'daily' else _dailyFromHourly(temperature, False)
	days = int((p['baselineEnd'] - p['baselineStart']).days) + 1
	if days < BASELINE_DAYS:
		raise ValueError(f'The baseline has {days} days. The CalTRACK daily method needs 365 days of baseline data (CalTRACK 2.2.1.1).')
	start, end = _baselineWindow(p)
	if days > BASELINE_DAYS:
		warnings.append(f'The baseline has {days} days. The model uses the last 365, {start:%Y-%m-%d} to {end:%Y-%m-%d} (CalTRACK 3.1.3).')
	calendar = pd.date_range(start, p['reportingEnd'], freq='D')
	frame = pd.DataFrame({'usage': usage.reindex(calendar), 'temperature': temps.reindex(calendar)})
	base = frame.loc[start:end]
	valid = base.notna().all(axis=1)
	missing = int((~valid).sum())
	sufficiency = {'start': f'{start:%Y-%m-%d}', 'end': f'{end:%Y-%m-%d}', 'intervals': len(base), 'unit': 'days',
		'valid': int(valid.sum()), 'missing': missing, 'missingMeter': int(base['usage'].isna().sum()),
		'missingTemperature': int(base['temperature'].isna().sum()), 'allowed': MAX_MISSING_DAYS}
	if missing > MAX_MISSING_DAYS:
		raise ValueError(f'The baseline is missing {missing} of 365 days ({sufficiency["missingMeter"]} without meter data, '
			f'{sufficiency["missingTemperature"]} without temperature). CalTRACK 2.2.1.2 allows no more than {MAX_MISSING_DAYS}.')
	model = fitDaily(base['temperature'][valid], base['usage'][valid])
	frame['fitted'] = np.where(frame['temperature'].notna(), predictDaily(model, frame['temperature'].fillna(0)), np.nan)
	used = base[valid]
	residualSeries = (base['usage'] - frame.loc[start:end, 'fitted']).to_numpy()
	fit = fitStatistics(used['usage'], frame.loc[used.index, 'fitted'], model['c'], residualSeries)
	_flagExtremes(used['usage'], 'days', warnings)
	description = {'intercept_only': 'Intercept only', 'hdd_only': 'Heating degree days (HDD) only',
		'cdd_only': 'Cooling degree days (CDD) only', 'hdd_cdd': 'Heating and cooling degree days (HDD + CDD)'}[model['type']]
	labels = {'intercept': 'Base load (kWh/day)', 'beta_hdd': 'Heating slope (kWh per HDD)', 'beta_cdd': 'Cooling slope (kWh per CDD)'}
	summary = {'type': model['type'], 'label': description, 'heatingBalancePointF': model['heatingBalancePointF'],
		'coolingBalancePointF': model['coolingBalancePointF'], 'candidates': model['candidates'],
		'coefficients': [{'name': labels[name], 'value': float(b), 'se': float(s), 'p': float(q)}
			for name, b, s, q in zip(model['names'], model['beta'], model['se'], model['p'])]}
	return frame, fit, fit['df'], summary, sufficiency


def _runHourly(p, meter, meterResolution, temperature, temperatureResolution, warnings):
	if meterResolution != 'hourly' or temperatureResolution != 'hourly':
		raise ValueError('The CalTRACK hourly method needs hourly meter and temperature data.')
	start, end = _baselineWindow(p)
	windowStart = p['baselineEnd'] - pd.Timedelta(days=BASELINE_DAYS - 1)
	hours = pd.date_range(windowStart, p['reportingEnd'] + pd.Timedelta(hours=23), freq='h')
	# 2.2.4.1: interpolate temperature gaps of up to six hours; longer gaps stay missing.
	temps = temperature.reindex(hours)
	gap = temps.isna()
	run = gap.groupby((~gap).cumsum()).transform('sum')
	temps = temps.interpolate(limit_area='inside').mask(gap & (run > MAX_INTERPOLATED_HOURS))
	frame = pd.DataFrame({'usage': meter.reindex(hours), 'temperature': temps})
	inBaseline = (frame.index >= start) & (frame.index < end + pd.Timedelta(days=1))
	valid = frame.notna().all(axis=1).to_numpy() & inBaseline
	window = (frame.index >= windowStart) & (frame.index < end + pd.Timedelta(days=1))
	months = sorted(set(frame.index[frame.index >= p['reportingStart']].month))
	# 2.2.1.2: over 90% of hours in the calendar month and the months on either side.
	coverage = {}
	for month in range(1, 13):
		expected = int((window & (frame.index.month == month)).sum())
		coverage[month] = valid[frame.index.month == month].sum() / expected if expected else 0.0
	short = sorted({m for month in months for m in _neighbors(month) if coverage[m] <= MIN_HOURLY_COVERAGE})
	sufficiency = {'start': f'{start:%Y-%m-%d}', 'end': f'{end:%Y-%m-%d}', 'intervals': int(window.sum()), 'unit': 'hours',
		'valid': int(valid.sum()), 'missing': int(window.sum() - valid.sum()),
		'missingMeter': int(frame['usage'][window].isna().sum()), 'missingTemperature': int(frame['temperature'][window].isna().sum()),
		'coverage': [{'month': dt.date(2000, m, 1).strftime('%b'), 'share': float(coverage[m])} for m in range(1, 13)]}
	if short:
		names = ', '.join(dt.date(2000, m, 1).strftime('%B') for m in short)
		raise ValueError(f'The baseline has data for 90% or fewer of the hours in {names}. The CalTRACK hourly method needs more '
			'than 90% of the hours in each reporting month and the months on either side, within the 365 days before the '
			'reporting period (CalTRACK 2.2.1.2).')
	_flagExtremes(frame.loc[inBaseline, 'usage'].dropna(), 'hours', warnings)
	_flagTemperatureCoverage(frame.loc[valid, 'temperature'], frame.loc[frame.index >= p['reportingStart'], 'temperature'].dropna(), warnings)
	frame['fitted'] = np.nan
	ssRes = dfTotal = 0.0
	monthly = []
	for month in months:
		# 3.7.5: data from the same calendar month at full weight, the months on either side at half weight.
		weight = np.select([frame.index.month == month, np.isin(frame.index.month, _neighbors(month))], [1.0, 0.5], 0.0)
		train = valid & (weight > 0)
		data = frame[train]
		model = fitTowt(data.index, data['temperature'], data['usage'], weight[train])
		predict = (frame.index.month == month) & frame['temperature'].notna().to_numpy() & ((frame.index >= p['reportingStart']) | valid)
		frame.loc[predict, 'fitted'] = predictTowt(model, frame.index[predict], frame['temperature'][predict])
		own = valid & (frame.index.month == month)
		residual = frame['usage'][own] - frame['fitted'][own]
		ssRes += float(residual @ residual)
		dfTotal += int(own.sum()) - model['parameters']
		monthly.append({'month': dt.date(2000, month, 1).strftime('%b'), 'occupiedHours': int(model['occupied'].sum()),
			'binEndpointsF': model['endpoints'], 'parameters': model['parameters'], 'trainingHours': int(train.sum())})
	# The month models predict their own baseline month; their residuals pool into the baseline statistics.
	own = valid & frame['fitted'].notna().to_numpy()
	used = frame[own]
	base = frame[window]
	residualSeries = (base['usage'] - base['fitted']).to_numpy()
	fit = fitStatistics(used['usage'], used['fitted'], 0, residualSeries)
	fit.update(parameters=int(round(fit['n'] - dfTotal)), df=dfTotal, cvrmse=math.sqrt(ssRes / dfTotal) / fit['mean'],
		nmbe=float((used['usage'] - used['fitted']).sum()) / (dfTotal * fit['mean']))
	if len(months) < 12:
		warnings.append(f'Baseline statistics cover the {len(months)} calendar months of the reporting period, each predicted by its own month model.')
	summary = {'type': 'towt', 'label': 'Time-of-week and temperature, one model per calendar month', 'months': monthly}
	return frame, fit, dfTotal, summary, sufficiency


def _flagTemperatureCoverage(baseline, reporting, warnings):
	''' CalTRACK 3.7.5.2: reporting temperatures more than 10% of the baseline range beyond the baseline minimum or
	maximum. CalTRACK then allows a single 365-day model; this model keeps the month-by-month models and says so. '''
	if not len(baseline) or not len(reporting):
		return
	low, high = float(baseline.min()), float(baseline.max())
	margin = 0.1 * (high - low)
	if reporting.min() < low - margin or reporting.max() > high + margin:
		warnings.append(f'Reporting temperatures run from {reporting.min():.0f} to {reporting.max():.0f} °F and baseline temperatures from '
			f'{low:.0f} to {high:.0f} °F. The reporting ones go more than 10% of the baseline range beyond it, so the month models '
			'extrapolate. CalTRACK 3.7.5.2 allows a single 365-day model in this case; this model does not fit one.')


def _neighbors(month):
	return [(month - 2) % 12 + 1, month, month % 12 + 1]


def _clean(values):
	return [None if value is None or not math.isfinite(value) else round(float(value), 4) for value in values]


def _clipReporting(p, meter, warnings):
	''' End the reporting period at the last meter reading. Days after it have no metered use, so they cannot add
	avoided energy (CalTRACK 3.5.4.1), and a far-off end date would otherwise size every series and download. '''
	readings = meter.dropna().index
	if not len(readings) or readings.max() < p['reportingStart']:
		raise ValueError(f'The meter data have no readings on or after the reporting start, {p["reportingStart"]:%Y-%m-%d}.')
	last = readings.max().normalize()
	if last < p['reportingEnd']:
		warnings.append(f'The meter data end on {last:%Y-%m-%d}, so the reporting period ends there instead of on {p["reportingEnd"]:%Y-%m-%d}.')
		p['reportingEnd'] = last


def work(modelDir, inputDict):
	''' Estimate avoided energy use for the reporting period. '''
	p = _inputs(modelDir, inputDict)
	warnings = []
	meter, meterResolution = _readMeter(p['meterPath'], p['zone'], warnings)
	_clipReporting(p, meter, warnings)
	if p['source'] == 'csv':
		temperature, temperatureResolution = _readTemperature(p['temperaturePath'], p['units'], p['zone'], warnings)
	else:
		temperature = _asosTemperature(p['station'], p['baselineEnd'] - pd.Timedelta(days=BASELINE_DAYS - 1),
			p['reportingEnd'], p['zone'], warnings)
		temperatureResolution = 'hourly'
	run = _runHourly if p['method'] == 'caltrackHourly' else _runDaily
	frame, fit, df, model, sufficiency = run(p, meter, meterResolution, temperature, temperatureResolution, warnings)
	hourly = p['method'] == 'caltrackHourly'
	# 3.5 and 3.6.1: avoided energy use where the reporting interval has both temperature and usage.
	reporting = frame.loc[p['reportingStart']:p['reportingEnd'] + pd.Timedelta(hours=23)].copy()
	reporting['avoided'] = reporting['fitted'] - reporting['usage']
	both = reporting['avoided'].notna()
	if not both.any():
		raise ValueError('No reporting-period interval has both meter and temperature data.')
	confidence = p['confidence']
	periodDays = int((p['reportingEnd'] - p['reportingStart']).days) + 1
	unit = 'hours' if hourly else 'days'

	def totals(rows, days):
		matched = rows[rows['avoided'].notna()]
		counterfactual, metered = float(matched['fitted'].sum()), float(matched['usage'].sum())
		avoided = counterfactual - metered
		months = days / (365.25 / 12)
		band, fsu = savingsUncertainty(fit, df, counterfactual, avoided, len(matched), months, confidence, p['method'])
		band68, fsu68 = savingsUncertainty(fit, df, counterfactual, avoided, len(matched), months, G14_FSU_CONFIDENCE, p['method'])
		return {'intervals': int(len(matched)), 'missing': int(len(rows) - len(matched)), 'counterfactual': counterfactual,
			'metered': metered, 'avoided': avoided, 'fraction': avoided / counterfactual if counterfactual else None,
			'band': band, 'fsu': fsu, 'band68': band68, 'fsu68': fsu68}

	summary = totals(reporting, periodDays)
	summary.update(start=f'{p["reportingStart"]:%Y-%m-%d}', end=f'{p["reportingEnd"]:%Y-%m-%d}', days=periodDays, unit=unit)
	monthly = []
	for (year, month), rows in reporting.groupby([reporting.index.year, reporting.index.month]):
		days = len(set(rows.index.normalize()))
		row = totals(rows, days)
		row['month'] = f'{year}-{month:02d}'
		monthly.append(row)
	thresholds = [
		{'metric': 'CV(RMSE)', 'value': fit['cvrmse'], 'limit': f'below {G14_CVRMSE:.0%}', 'pass': fit['cvrmse'] < G14_CVRMSE,
			'source': 'ASHRAE Guideline 14, without uncertainty analysis, for 12 months of reporting data'},
		{'metric': 'CV(RMSE)', 'value': fit['cvrmse'], 'limit': f'{CALTRACK_CVRMSE:.0%} or less', 'pass': fit['cvrmse'] <= CALTRACK_CVRMSE,
			'source': 'CalTRACK 4.3.2.1 (portfolio use)'},
		{'metric': 'NMBE', 'value': fit['nmbe'], 'limit': f'within ±{G14_NMBE:.1%}', 'pass': abs(fit['nmbe']) <= G14_NMBE,
			'source': 'ASHRAE Guideline 14'},
		{'metric': 'Fractional savings uncertainty at 68% confidence', 'value': summary['fsu68'], 'limit': f'below {G14_FSU:.0%}',
			'pass': summary['fsu68'] is not None and summary['fsu68'] < G14_FSU, 'source': 'ASHRAE Guideline 14'}]
	# Daily series for the chart: daily totals of the matched intervals for the hourly method.
	if hourly:
		matched = frame[frame['usage'].notna() & frame['fitted'].notna()]
		grouped = matched.groupby(matched.index.normalize())[['usage', 'fitted']]
		chart = grouped.sum().where(grouped.count() >= MIN_HOURS_PER_DAY)
	else:
		chart = frame[['usage', 'fitted']]
	frame.index.name = 'hour' if hourly else 'date'
	frame.loc[:p['baselineEnd'] + pd.Timedelta(hours=23)].drop(columns=[c for c in ['avoided'] if c in frame]).to_csv(
		Path(modelDir, 'output_baseline.csv'), float_format='%.4f', header=['metered_kWh', 'temperature_F', 'model_kWh'])
	reporting.index.name = frame.index.name
	reporting[['usage', 'temperature', 'fitted', 'avoided']].to_csv(Path(modelDir, 'output_reporting.csv'), float_format='%.4f',
		header=['metered_kWh', 'temperature_F', 'counterfactual_kWh', 'avoided_kWh'])
	return {
		'method': p['method'],
		'methodLabel': METHODS[p['method']],
		'temperatureSource': f'ASOS station {p["station"]}' if p['source'] == 'asos' else 'uploaded temperature file',
		'model': model,
		'fit': fit,
		'sufficiency': sufficiency,
		'reporting': summary,
		'monthly': monthly,
		'thresholds': thresholds,
		'confidenceLevel': confidence,
		'warnings': warnings,
		'limits': LIMITS,
		'chart': {'dates': [f'{d:%Y-%m-%d}' for d in chart.index], 'metered': _clean(chart['usage']), 'model': _clean(chart['fitted']),
			'baselineEnd': f'{p["baselineEnd"]:%Y-%m-%d}', 'reportingStart': f'{p["reportingStart"]:%Y-%m-%d}'},
		'stdout': 'Success',
		'stderr': '',
	}


def runtimeEstimate(modelDir):
	''' Estimated runtime of model in minutes. '''
	return 0.5


def new(modelDir):
	''' Create a new instance of this model with a synthetic hourly meter and measured Des Moines temperatures. '''
	defaultInputs = {
		'user': 'admin',
		'modelType': modelName,
		'method': 'caltrackDaily',
		'meterFileName': 'retrofit-hourly-kwh.csv',
		'meterDataFileName': 'input_meter.csv',
		'temperatureSource': 'csv',
		'temperatureFileName': 'des-moines-hourly-temperature-f.csv',
		'temperatureDataFileName': 'input_temperature.csv',
		'temperatureUnits': 'F',
		'asosStation': 'DSM',
		'timeZone': 'America/Chicago',
		'baselineStart': '2022-01-01',
		'baselineEnd': '2022-12-31',
		'reportingStart': '2023-01-15',
		'reportingEnd': '2023-12-31',
		'confidenceLevel': '90',
	}
	return __neoMetaModel__.new(modelDir, defaultInputs, files={
		'meterDataFileName': 'measurement-verification/retrofit-hourly-kwh.csv',
		'temperatureDataFileName': 'measurement-verification/des-moines-hourly-temperature-f.csv'})


@neoMetaModel_test_setup
def _tests():
	''' Run the example with both methods, offline, and check the savings against the example's known savings. '''
	with tempfile.TemporaryDirectory() as directory:
		modelLoc = Path(directory, 'Automated Testing of ' + modelName)
		new(modelLoc)
		for method in METHODS:
			inputs = json.loads((modelLoc / 'allInputData.json').read_text())
			inputs['method'] = method
			(modelLoc / 'allInputData.json').write_text(json.dumps(inputs))
			__neoMetaModel__.runForeground(modelLoc)
			output = json.loads((modelLoc / 'allOutputData.json').read_text())
			reporting = output['reporting']
			print(method, output['model']['label'], f'avoided {reporting["avoided"]:,.0f} kWh ({reporting["fraction"]:.1%}),',
				f'CV(RMSE) {output["fit"]["cvrmse"]:.1%}, FSU {reporting["fsu"]:.1%} at 90%')
			# The example's meter data were made with 12% less use after the retrofit.
			assert 0.09 < reporting['fraction'] < 0.15, reporting
			assert output['fit']['cvrmse'] < G14_CVRMSE
			assert 'Avoided energy use' in __neoMetaModel__.renderTemplate(str(modelLoc))


if __name__ == '__main__':
	_tests()
