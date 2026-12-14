"""
The storagePeakShave model calculates the value of a distribution utility deploying
energy storage. Its default Peak Shaving mode uses four possible battery dispatch
strategies. While energy storage systems may have multiple streams of value, this mode
only calculates direct savings from demand charges. Users can model energy storage
behavior using a perfect dispatch scheme, a daily dispatch scheme, a custom dispatch
scheme, or a forecast-based schedule. The optimal dispatch scheme calculates the maximum possible peak reduction. The
daily dispatch scheme simulates daily dispatch between user selected peak hours. The
custom dispatch scheme allows the user to select precisely when they would like the
batteries to dispatch. Its Arbitrage mode, which replaces the storageArbitrage model,
calculates the costs and benefits of using energy storage to buy energy in times of low
prices and sell that energy at times of high prices. Its Upgrade Deferral mode, which
replaces the storageDeferral model, calculates the amount of energy storage capacity
needed to keep the load on a substation transformer or line under a user-defined limit.
"""

import json, os, shutil, tempfile
from math import ceil, fsum, inf, isfinite
from datetime import datetime as dt, timedelta
import pulp
from os.path import join as pJoin
from numpy_financial import npv
import pandas as pd
import numpy as np
from scipy import sparse
from scipy.optimize import linprog

from omf.solvers import forecast as fc
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = ("The storagePeakShave model calculates the value of a distribution utility "
	"deploying energy storage based on four possible battery dispatch strategies, or on "
	"buying energy at low prices and selling it at high prices, or the storage needed to "
	"keep a transformer or line under its limit.")

def heat(l, alpha=.10):
	"""
	Perform heat processing for the storage peak shave model.
	"""
	r = []
	for i, x in enumerate(l):
		if i == 0:
			diff = (0 - l[i]) - (l[i] - l[i+1])
			r.append(l[i] + alpha*diff)
		elif i == len(l) - 1:
			diff = (l[i-1] - l[i]) - (l[i] - 0)
			r.append(l[i] + alpha*diff)
		else:
			diff = (l[i-1] - l[i]) - (l[i] - l[i+1])
			r.append(l[i] + alpha*diff)
	
	sum_r = sum(r)
	sum_l = sum(l)
	if sum_l != sum_r:
		p = []
		prop = sum_l / sum_r
		return [round(prop*x, 4) for x in r]
	else:
		return r

def pulp24hrBattery(day_load, RATING, CAPACITY, battEff, chargeRate=0, initial=None):
	"""Limit forecast peaks using the energy carried in and actual grid recharge."""
	initial = CAPACITY if initial is None else initial
	# CBC writes eight significant digits. Reporting an absolute peak can
	# round away a small reduction or exhaust the battery before the last hour.
	baseline = max(0, max(day_load))
	model = pulp.LpProblem("Daily_peak", pulp.LpMaximize)
	reduction = pulp.LpVariable("Reduction", lowBound=0, upBound=baseline)
	model += reduction
	stored = initial
	for i, load in enumerate(day_load):
		charge = pulp.LpVariable(f"Charge_{i}", 0, chargeRate)
		discharge = pulp.LpVariable(f"Discharge_{i}", 0, RATING)
		end = pulp.LpVariable(f"Energy_{i}", 0, CAPACITY)
		model += end == stored + battEff * charge - discharge
		model += reduction <= (baseline - load) - charge + discharge
		stored = end
	if model.solve(pulp.PULP_CBC_CMD(msg=False)) != pulp.LpStatusOptimal:
		raise ValueError('Could not solve the daily storage dispatch.')

	# Among tied schedules keep as much energy as possible for the next peak.
	# A single signed flow prevents simultaneous charge and discharge.
	power, energy = [], []
	stored = initial
	for load in day_load:
		headroom = (baseline - load) - reduction.varValue
		change = min(headroom, chargeRate, (CAPACITY - stored) / battEff) if headroom > 0 else max(headroom, -RATING, -stored)
		stored += change * battEff if change > 0 else change
		power.append(change)
		energy.append(stored)
	return power, energy

def _hourlyCurve(path, label):
	"""Read aligned values without dropping an hour or coercing every command to text."""
	message = f'{label} requires 8760 rows with one finite number per row.'
	try:
		data = pd.read_csv(path, header=None, skip_blank_lines=False, dtype=float).to_numpy()
	except ValueError as exc:
		raise ValueError(message) from exc
	if data.shape != (8760, 1) or not np.isfinite(data).all():
		raise ValueError(message)
	return data[:, 0].tolist()


def work(modelDir, inputDict):
	''' Model processing done here. '''
	# Saved storageArbitrage and storageDeferral models, aliases of this model, have no mode and ran their own analysis.
	mode = inputDict.get('mode', {'storageArbitrage': 'arbitrage', 'storageDeferral': 'deferral'}.get(inputDict['modelType'], 'peakShave'))
	# Peak Shaving dispatches the battery by its strategy, the other modes by their own rule.
	dispatch = str(inputDict.get('dispatchStrategy')) if mode == 'peakShave' else mode

	out = {}  # See bottom of file for out's structure
	cellCapacity, dischargeRate, chargeRate, cellCost = \
		[float(inputDict[x]) for x in ('cellCapacity', 'dischargeRate', 'chargeRate', 'cellCost')]
	batteryCycleLife = int(inputDict['batteryCycleLife'])
	dodFactor = float(inputDict.get('dodFactor')) / 100.0

	# Prediction applies AC round-trip losses on charge. Saved storageDeferral models that lack them used 92%.
	inverterEfficiency = float(inputDict.get('inverterEfficiency', 92)) / 100.0
	# Note: inverterEfficiency is squared to get round trip efficiency.
	batteryEfficiency = float(inputDict.get('batteryEfficiency', 92)) / 100.0
	if not (0 < batteryEfficiency <= 1 and 0 < inverterEfficiency <= 1):
		raise ValueError('Both battery and inverter efficiencies must be above 0% and at most 100%.')
	battEff = batteryEfficiency * (inverterEfficiency ** 2)
	if batteryCycleLife <= 0 or not 0 < dodFactor <= 1 or not 0 < cellCapacity < inf:
		raise ValueError('Use positive unit capacity and cycle life, and a depth of discharge above 0% and at most 100%.')
	if not (0 <= chargeRate < inf and 0 <= dischargeRate < inf):
		raise ValueError('Charge and discharge ratings must be finite and nonnegative.')
	if not 0 < battEff <= 1:
		raise ValueError('AC round-trip efficiency must be above 0% and at most 100%.')

	if dispatch == 'prediction':
		demand, predictions, dates = _prediction(modelDir, inputDict, out)
	else:
		dates = [dt(2011, 1, 1) + timedelta(hours=x) for x in range(8760)]
		demand = _hourlyCurve(pJoin(modelDir, inputDict['demandCurveDataFileName']), 'Demand Curve')
	if mode == 'arbitrage':
		prices = _hourlyCurve(pJoin(modelDir, inputDict['priceCurveDataFileName']), 'Price Curve')

	# A rolling forecast can include parts of the same calendar month a year apart.
	periods = list(dict.fromkeys((d.year, d.month) for d in dates))
	if dispatch == 'prediction':
		out['billingMonths'] = [dt(year, month, 1).strftime('%b %Y') for year, month in periods]
	monthIndex = {period: i for i, period in enumerate(periods)}
	dc = [{'power': load, 'month': monthIndex[date.year, date.month], 'hour': date.hour}
		for load, date in zip(demand, dates)]

	demandByMonth = [[t['power'] for t in dc if t['month']==x] for x in range(len(periods))]
	monthlyPeakDemand = [max(0, max(loads)) for loads in demandByMonth]
	if mode == 'deferral':
		# Assume unity power factor when converting the MVA limit to kW.
		threshold = float(inputDict['transformerThreshold']) * 1000
		avoidedCost, yearsToReplace = float(inputDict['avoidedCost']), float(inputDict['yearsToReplace'])
		# This also dispatches the battery.
		cellQuantity = _deferralUnits(dc, threshold, cellCapacity, dodFactor, chargeRate, dischargeRate, battEff)
	else:
		cellQuantity = float(inputDict['cellQuantity'])
		if not 0 < cellQuantity < inf:
			raise ValueError('Unit Quantity must be positive.')
	battCapacity = cellQuantity * cellCapacity * dodFactor
	battDischarge = cellQuantity * dischargeRate
	battCharge = cellQuantity * chargeRate

	if dispatch == 'prediction':
		stored = battCapacity
		for start in range(0, len(dc), 24):
			power, energy = pulp24hrBattery(predictions[start:start+24], battDischarge, battCapacity, battEff, battCharge, stored)
			stored = energy[-1]
			for row, change, stored in zip(dc[start:start+24], power, energy):
				row['netpower'] = row['power'] + change
				row['battSoC'] = stored
	elif dispatch == 'arbitrage':
		chargePriceThreshold = float(inputDict.get('chargePriceThreshold'))
		dischargePriceThreshold = float(inputDict.get('dischargePriceThreshold'))
		# Discharge if the price is at or above the discharge threshold, otherwise charge if it is at or below the charge threshold.
		requests = [-battDischarge if p >= dischargePriceThreshold else battCharge if p <= chargePriceThreshold else 0 for p in prices]
		# The cash flow repeats this price year. Find an opening inventory the year's dispatch restores.
		# With net charging opportunity the repeating schedule touches full; with net discharge it touches empty.
		changes = [p * battEff if p > 0 else p for p in requests]
		opening = battCapacity if fsum(changes) >= 0 else 0
		for change in changes:
			opening = min(battCapacity, max(0, opening + change))
		_dispatch(dc, requests, battCapacity, battCharge, battDischarge, battEff, opening)
		# Arbitrage shows the stored energy at the start of each hour.
		for r, before in zip(dc, [opening] + [r['battSoC'] for r in dc]):
			r['battSoC'] = before
	elif dispatch == 'optimal':
		targets = _optimalTargets(demandByMonth, battCapacity, battCharge, battDischarge, battEff)
		# Fill available headroom to carry as much energy as possible to the next peak.
		requests = [targets[r['month']] - r['power'] for r in dc]
		_dispatch(dc, requests, battCapacity, battCharge, battDischarge, battEff)
	elif dispatch == 'daily':
		start = int(inputDict.get('startPeakHour'))
		end = int(inputDict.get('endPeakHour'))
		if not (0 <= start < 24 and 0 <= end < 24):
			raise ValueError('Daily peak hours must be between 0 and 23.')
		# Measure elapsed hours from the start so the window can cross midnight.
		window = (end - start) % 24
		_dispatch(dc, [-inf if (r['hour'] - start) % 24 <= window else inf for r in dc], battCapacity, battCharge, battDischarge, battEff)
	elif dispatch == 'customDispatch':
		customDispatch = _hourlyCurve(pJoin(modelDir, inputDict['customDispatchStrategyDataFileName']), 'Custom Dispatch')
		if any(c not in (0, 1) for c in customDispatch):
			raise ValueError('Custom Dispatch must have a 0 or 1 for each hour.')
		# Discharge if there is a 1 in the dispatch strategy csv, otherwise charge the battery.
		_dispatch(dc, [-inf if c == 1 else inf for c in customDispatch], battCapacity, battCharge, battDischarge, battEff)

	# ------------------------- CALCULATIONS ------------------------- #
	discharged = _batteryResults(modelDir, out, dc, battCapacity, dodFactor, batteryCycleLife)
	# Cycle life is in equivalent full cycles of nameplate energy.
	capitalPerKwh = cellCost / (batteryCycleLife * cellCapacity)
	if mode == 'deferral':
		out['transformerThreshold'] = threshold * 1000.0 # kW -> W
		# Repeat the study year's recharge requirement over the same period as the carrying cost.
		rechargePerKwh = float(inputDict['retailCost']) / battEff
		out['numOfBatteries'] = cellQuantity
		out['batteryCost'] = cellQuantity * cellCost + discharged * rechargePerKwh * yearsToReplace
		out['avoidedCost'] = float(inputDict['carryingCost']) / 100.0 * avoidedCost * yearsToReplace
		out['netAvoidedCost'] = out['avoidedCost'] - out['batteryCost']
		out['LCOE'] = rechargePerKwh + capitalPerKwh if discharged else None
		return out
	if mode == 'arbitrage':
		# The metered imports already include charging losses.
		months = [[(r['netpower'] - r['power'], price) for r, price in zip(dc, prices) if r['month'] == x] for x in range(12)]
		out['energyOffset'] = [sum(-diff for diff, price in month if diff < 0) for month in months]
		out['dischargeSavings'] = [sum(-diff*price for diff, price in month if diff < 0) for month in months]
		out['kWhtoRecharge'] = [sum(diff for diff, price in month if diff > 0) for month in months]
		out['costToRecharge'] = [sum(diff*price for diff, price in month if diff > 0) for month in months]
		out['benefitNet'] = [ds-cc for cc, ds in zip(out['costToRecharge'], out['dischargeSavings'])]
		out['price'] = prices
		yearlyBenefit = sum(out['dischargeSavings']) - sum(out['costToRecharge'])
		out['LCOE'] = sum(out['costToRecharge']) / discharged + capitalPerKwh if discharged else None
	else:
		demandCharge, retailCost = [float(inputDict[x]) for x in ('demandCharge', 'retailCost')]
		netByMonth = [[t['netpower'] for t in dc if t['month']==x] for x in range(len(periods))]
		monthlyPeakNet = [max(0, max(net)) for net in netByMonth]
		ps = [h-s for h, s in zip(monthlyPeakDemand, monthlyPeakNet)]

		# Monthly Cost Comparison Table
		out['monthlyDemand'] = monthlyPeakDemand
		out['monthlyDemandRed'] = monthlyPeakNet
		out['ps'] = ps
		out['benefitMonthly'] = [x*demandCharge for x in ps]
		yearlyBenefit = sum(ps)*demandCharge
		out['LCOE'] = retailCost / battEff + capitalPerKwh if discharged else None
	_cashFlow(out, yearlyBenefit, cellCost*cellQuantity, int(inputDict['projYears']), float(inputDict.get('discountRate')) / 100.0)
	return out

def _optimalTargets(months, capacity, charge, discharge, efficiency):
	"""Minimize the sum of monthly import peaks with one shared year of stored energy."""
	load = np.concatenate(months)
	n = len(load)
	# Variables are end-of-hour usable energy followed by each month's target.
	# The first hour starts full. All other hours inherit the previous hour's energy.
	change = sparse.diags([1., -1.], [0, -1], shape=(n, n))
	initial = np.zeros(n)
	initial[0] = capacity
	month = np.repeat(np.arange(len(months)), [len(m) for m in months])
	target = sparse.csr_matrix((np.ones(n), (np.arange(n), month)), shape=(n, len(months)))

	# Grid power is max(delta, delta / efficiency) for a stored-energy change delta.
	# Bound both expressions by the hourly headroom, avoiding simultaneous flows.
	constraints = sparse.bmat([
		[change, None], [-change, None],
		[change, -target], [change, -efficiency * target]
	], format='csr')
	limits = np.concatenate([initial + charge * efficiency, discharge - initial,
		initial - load, initial - efficiency * load])
	# Preserve the monthly floor (no draining on flat loads) and never raise a peak.
	bounds = [(0, capacity)] * n + [(max(0, min(m), max(m) - discharge), max(0, max(m))) for m in months]
	result = linprog(np.r_[np.zeros(n), np.ones(len(months))], A_ub=constraints, b_ub=limits,
		bounds=bounds, method='highs')
	if not result.success:
		raise ValueError('Could not solve the annual storage dispatch: ' + result.message)
	return result.x[n:]

def _dispatch(dc, wants, battCapacity, battCharge, battDischarge, efficiency=1, initial=None):
	''' Run the battery through the hours of dc, starting full unless initial energy is given. Each hour's want is the energy (kWh) the strategy asks the
	battery to take in, or to give out when negative; the charge and discharge ratings and the stored energy limit it.
	Add the load with the battery (netpower) and the energy stored at the end of the hour (battSoC) to each hour's row. '''
	SoC = battCapacity if initial is None else initial
	for r, want in zip(dc, wants):
		charge = min(want, battCharge, (battCapacity - SoC) / efficiency) if want > 0 else -min(-want, battDischarge, SoC)
		r['netpower'] = r['power'] + charge
		SoC += charge * efficiency if charge > 0 else charge
		r['battSoC'] = SoC

def _deferralUnits(dc, threshold, cellCapacity, dodFactor, chargeRate, dischargeRate, efficiency=1):
	''' Find and dispatch the smallest fleet that holds signed hourly loading within ±threshold (kW). '''
	usable = cellCapacity * dodFactor
	if any(not isfinite(x) or x <= 0 for x in (usable, chargeRate, dischargeRate)):
		raise ValueError('Usable capacity and both power ratings must be positive.')
	loads = [float(r['power']) for r in dc]
	if not isfinite(threshold) or threshold < 0 or not all(map(isfinite, loads)):
		raise ValueError('Use a nonnegative capacity threshold and finite hourly loads.')
	overload = [max(0, abs(p) - threshold) for p in loads]
	if not any(overload):
		raise ValueError('Demand Curve does not exceed Threshold Capacity. Lower Threshold Capacity and run again.')

	def feasible(units, save=False):
		# At the end of the year any stored energy is acceptable. Work backwards to find the
		# interval of starting energies from which each remaining hour can be served.
		capacity = units * usable
		charge, discharge = units * chargeRate, units * dischargeRate
		# Summing fractional kWh over a full year can round an exactly full fleet above capacity.
		energyTolerance = max(1e-9, capacity * 1e-11)
		low, high = 0, capacity
		ceilings = []
		for power in reversed(loads):
			# A positive change charges the battery. Backfeed below -threshold requires charging.
			minChange = max(-discharge, -threshold - power)
			maxChange = min(charge, threshold - power)
			if save:
				ceilings.append(high)
			if minChange > maxChange + 1e-9:
				return False
			# Convert each endpoint of the allowed meter power range to an hourly change in stored energy.
			low = max(0, low - (maxChange * efficiency if maxChange > 0 else maxChange))
			high = min(capacity, high - (minChange * efficiency if minChange > 0 else minChange))
			if low > high + energyTolerance:
				return False
		if save:
			# Start as full as possible and recharge up to the headroom needed for later backfeed.
			energy = max(0, high)
			for row, power, ceiling in zip(dc, loads, reversed(ceilings)):
				space = ceiling - energy
				change = min(charge, threshold - power, space / efficiency if space > 0 else space)
				row['netpower'] = power + change
				energy = row['battSoC'] = max(0, energy + (change * efficiency if change > 0 else change))
		return True

	# With enough energy for every overload combined and power for either peak, no
	# recovery between events is needed. Adding units cannot make a feasible year infeasible.
	lower = 0
	upper = ceil(max(fsum(overload) / usable, (max(loads) - threshold) / dischargeRate,
		(-min(loads) - threshold) / chargeRate))
	while upper - lower > 1:
		middle = (lower + upper) // 2
		if feasible(middle):
			upper = middle
		else:
			lower = middle
	if not feasible(upper, save=True):
		raise ValueError('Could not dispatch storage within the capacity threshold.')
	return upper

def _batteryResults(modelDir, out, dc, battCapacity, dodFactor, batteryCycleLife):
	''' Add the results that every mode shows from the hours of dc: the demand before and after storage and the battery
	output (W, positive when discharging, also saved in batteryDispatch.txt), and the state of charge (%), cycle
	equivalents and life of the battery. Return annual discharged energy in kWh. '''
	# Demand Before and After Storage Graph
	out['demand'] = [t['power']*1000.0 for t in dc] # kW -> W
	out['demandAfterBattery'] = [t['netpower']*1000.0 for t in dc] # kW -> W
	out['batteryDischargekW'] = [d-b for d, b in zip(out['demand'], out['demandAfterBattery'])]
	out['batteryDischargekWMax'] = max(0, max(out['batteryDischargekW']))

	with open(pJoin(modelDir, 'batteryDispatch.txt'), 'w') as f:
		f.write('\n'.join([str(x) for x in out['batteryDischargekW']]) + '\n')

	# Battery State of Charge Graph
	out['batterySoc'] = [t['battSoC']/battCapacity*100*dodFactor + (100-100*dodFactor) for t in dc]
	# Count every hourly discharge, including the first and last, regardless of when SoC is plotted.
	discharged = fsum(max(0, r['power'] - r['netpower']) for r in dc)
	out['cycleEquivalents'] = discharged / (battCapacity / dodFactor)
	out['batteryLife'] = batteryCycleLife / out['cycleEquivalents'] if discharged else None

	# Other
	out.setdefault('startDate', '2011-01-01')
	out['stderr'] = ''
	# Seemingly unimportant. Ask permission to delete.
	out['stdout'] = 'Success'
	return discharged

def _cashFlow(out, yearlyBenefit, capitalCost, projYears, discountRate):
	''' Add the cash flow: the capital cost in year 0 and the same benefit in each year of the projection, with its NPV and
	simple payback period. '''
	cashFlowCurve = [-capitalCost] + [yearlyBenefit] * projYears
	out['netCashflow'] = cashFlowCurve
	out['cumulativeCashflow'] = [sum(cashFlowCurve[:i+1]) for i, d in enumerate(cashFlowCurve)]
	out['NPV'] = npv(discountRate, cashFlowCurve)
	out['SPP'] = capitalCost/yearlyBenefit if yearlyBenefit > 0 else None

def _publishNetwork(path, target):
	"""Record the input scaling used for training before replacing an earlier export."""
	import h5py
	with h5py.File(path, 'r+') as archive:
		archive.attrs['omf_training_only_scaling'] = True
	os.replace(path, target)


def _prediction(modelDir, ind, out):
	"""Forecast the last 365 days and keep actual loads for billing and reporting."""
	df = pd.read_csv(pJoin(modelDir, ind['histCurveDataFileName']), skipinitialspace=True)
	if len(df) < 26280 or len(df) % 24:
		raise ValueError('Prediction needs at least 26,280 hours of history in complete days.')
	if 'dates' not in df and {'year', 'month', 'day', 'hour'} <= set(df):
		df['dates'] = pd.to_datetime(df[['year', 'month', 'day', 'hour']])
	if not {'dates', 'load', 'tempc'} <= set(df):
		raise ValueError('Include dates (or year, month, day, hour), load and tempc in the history header.')
	dates = df['dates'] = pd.to_datetime(df['dates'])
	# Some 365-day histories omit Feb 29. The bundled Texas data omits Dec 31 in leap years.
	steps = dates.diff()
	gap = dates - pd.Timedelta(days=1)
	skippedDay = (steps == pd.Timedelta(hours=25)) & gap.dt.is_leap_year & (gap.dt.hour == 0) & (
		((gap.dt.month == 2) & (gap.dt.day == 29)) | ((gap.dt.month == 12) & (gap.dt.day == 31)))
	if dates.iloc[0] != dates.iloc[0].normalize() or not ((steps == pd.Timedelta(hours=1)) | skippedDay).iloc[1:].all():
		raise ValueError('Prediction history must start at midnight and contain consecutive hourly rows.')
	for key in ('load', 'tempc'):
		df[key] = pd.to_numeric(df[key])
		if not all(map(isfinite, df[key])):
			raise ValueError('Use finite loads and temperatures for Prediction.')

	def validate(predictions, error):
		if len(predictions) != 8760 or not all(map(isfinite, predictions)):
			raise ValueError('Prediction must produce 8,760 finite hourly loads.')
		if not all(isfinite(error[part]) for part in ('train', 'test')):
			raise ValueError('Prediction needs nonzero readings in both training and test data to measure accuracy.')

	if ind['newModel'] == 'True':
		epochs = int(str(ind['epochs']))
		if epochs < 1:
			raise ValueError('Use at least one epoch to train the storage forecast.')
		features, load = fc.backtest_features(df)
		with tempfile.TemporaryDirectory(dir=modelDir) as folder:
			path = pJoin(folder, 'neural_net_model.h5')
			predictions, error = fc.neural_net_predictions(features, load, epochs=epochs, save_file=path)
			validate(predictions, error)
			_publishNetwork(path, pJoin(modelDir, 'neural_net_model.h5'))
	else:
		import h5py
		from tensorflow import keras
		from filecmp import cmp
		path = pJoin(modelDir, ind['modelDataFileName'])
		# Unmarked networks (including NCENT) expect their legacy full-history scaling.
		with h5py.File(path, 'r') as archive:
			training_only = archive.attrs.get('omf_training_only_scaling', False)
		features, load = fc.backtest_features(df) if training_only else fc.makeUsefulDf(df)
		# Modern Keras cannot deserialize the legacy initializers in the packaged network.
		if cmp(path, pJoin(__neoMetaModel__._omfDir, 'static', 'examples', 'forecasting/north-central-load-model.h5'), shallow=False):
			model = keras.Sequential([
				keras.Input(shape=(77,)),
				*[keras.layers.Dense(77, activation='relu') for _ in range(5)],
				keras.layers.Dense(1)
			])
			model.load_weights(path)
		else:
			model = keras.models.load_model(path, compile=False)
		predictions, error = fc.neural_net_predictions(features, load, model=model)
		validate(predictions, error)
	out['predictedLoad'] = [p * 1000.0 for p in predictions]
	out['trainAccuracy'] = round(100 - error['train'], 1)
	out['testAccuracy'] = round(100 - error['test'], 1)
	study = dates.iloc[-8760:]
	out['startDate'] = study.iloc[0].date().isoformat()
	if study.diff().iloc[1:].ne(pd.Timedelta(hours=1)).any():
		out['timestamps'] = ((study - pd.Timestamp('1970-01-01', tz=study.dt.tz)) // pd.Timedelta(milliseconds=1)).tolist()
	return load.iloc[-8760:].tolist(), predictions, study

def new(modelDir, demandExample='loads/texas-hourly-demand.csv', **inputs):
	''' Create a new instance of this model. Returns true on success, false on failure. Keyword arguments replace default inputs. '''
	defaultInputs = {
		'mode': 'peakShave',
		'batteryEfficiency': '100',
		'inverterEfficiency': '100',
		'cellCapacity': '7',
		'discountRate': '2.5',
		'created': '2015-06-12 17:20:39.308239',
		'dischargeRate': '5',
		'modelType': modelName,
		'chargeRate': '5',
		'demandCurveDataFileName': 'input_demandCurve.csv',
		'fileName': os.path.basename(demandExample),
		# 'dispatchStrategy': 'prediction', 
		'dispatchStrategy': 'optimal', 
		'cellCost': '7140',
		'cellQuantity': '100',
		'runTime': '0:00:03',
		'projYears': '15',
		'demandCharge': '20',
		'dodFactor':'100',
		'retailCost': '0.06',
		'startPeakHour': '18',
		'endPeakHour': '22',
		'batteryCycleLife': '5000',
		# required if dispatch strategy is custom
		'customDispatchStrategyDataFileName': 'input_customDispatchStrategy.csv',
		'fileNameOther': 'hourly-dispatch-schedule.csv',
		# forecast
		'epochs': '1',
		'newModel': "False",
		'modelDataFileName': 'input_model.h5',
		'modelFileName': 'north-central-load-model.h5',
		'histFileName': 'texas-hourly-load-temperature-2002-2018.csv',
		'histCurveDataFileName': 'input_histCurve.csv',
		# arbitrage
		'priceCurveDataFileName': 'input_priceCurve.csv',
		'priceFileName': 'hourly-prices.csv',
		'chargePriceThreshold': '0.07',
		'dischargePriceThreshold': '0.15',
		# deferral
		'deferralType': 'line',
		'transformerThreshold': '26',
		'avoidedCost': '2000000',
		'carryingCost': '7',
		'yearsToReplace': '2',
		**inputs}
	return __neoMetaModel__.new(modelDir, defaultInputs, files={
		'demandCurveDataFileName': demandExample,
		'customDispatchStrategyDataFileName': 'storage/hourly-dispatch-schedule.csv',
		'modelDataFileName': 'forecasting/north-central-load-model.h5',
		'histCurveDataFileName': 'forecasting/texas-hourly-load-temperature-2002-2018.csv',
		'priceCurveDataFileName': 'storage/hourly-prices.csv'})

@neoMetaModel_test_setup
def _tests():
	''' Run the default peak shaving, then the examples that the retired storageArbitrage and storageDeferral models ran by default. '''
	examples = [('', {}, 'benefitMonthly'),
		(' Arbitrage', {'mode': 'arbitrage', 'cellQuantity': '10', 'batteryEfficiency': '92', 'inverterEfficiency': '97.5', 'demandExample': 'scada/frank-demand-2011-hourly.csv'}, 'benefitNet'),
		(' Deferral', {'mode': 'deferral', 'batteryEfficiency': '92', 'inverterEfficiency': '97.5', 'demandExample': 'storage/negative-demand-deferral.csv', 'transformerThreshold': '6.3'}, 'numOfBatteries')]
	for suffix, inputs, result in examples:
		modelLoc = pJoin(__neoMetaModel__._omfDir,'data','Model','admin','Automated Testing of ' + modelName + suffix)
		# Blow away old test results if necessary.
		shutil.rmtree(modelLoc, ignore_errors=True)
		new(modelLoc, **inputs)
		# Show the inputs, run, and show the outputs.
		__neoMetaModel__.renderAndShow(modelLoc)
		__neoMetaModel__.runForeground(modelLoc)
		__neoMetaModel__.renderAndShow(modelLoc)
		with open(pJoin(modelLoc, 'allOutputData.json')) as f:
			outData = json.load(f)
		assert result in outData, 'Each mode has its own results.'

if __name__ == '__main__':
	_tests()
