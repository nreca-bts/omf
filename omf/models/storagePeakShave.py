"""
The storagePeakShave model calculates the value of a distribution utility deploying
energy storage. Its default Peak Shaving mode uses three possible battery dispatch
strategies. While energy storage systems may have multiple streams of value, this mode
only calculates direct savings from demand charges. Users can model energy storage
behavior using a perfect dispatch scheme, a daily dispatch scheme, or a custom dispatch
scheme. The optimal dispatch scheme calculates the maximum possible peak reduction. The
daily dispatch scheme simulates daily dispatch between user selected peak hours. The
custom dispatch scheme allows the user to select precisely when they would like the
batteries to dispatch. Its Arbitrage mode, which replaces the storageArbitrage model,
calculates the costs and benefits of using energy storage to buy energy in times of low
prices and sell that energy at times of high prices. Its Upgrade Deferral mode, which
replaces the storageDeferral model, calculates the amount of energy storage capacity
needed to keep the load on a substation transformer or line under a user-defined limit.
"""

import json, shutil
from math import ceil, fsum, inf, isfinite
from datetime import datetime as dt, timedelta
import pulp
from os.path import join as pJoin
from numpy_financial import npv
import pandas as pd

from omf import forecast as fc
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = ("The storagePeakShave model calculates the value of a distribution utility "
	"deploying energy storage based on three possible battery dispatch strategies, or on "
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

def pulp24hrBattery(day_load, RATING, CAPACITY, battEff):
	"""
	Perform pulp24hr battery processing for the storage peak shave model.
	"""
	model = pulp.LpProblem("Daily demand charge minimization problem", pulp.LpMinimize)
	power = pulp.LpVariable.dicts("ChargingPower", range(24))
	energy = pulp.LpVariable.dicts("EnergyState", range(24))

	for i in range(24):
		power[i].lowBound = -RATING
		power[i].upBound = 0
		energy[i].lowBound = 0
		energy[i].upBound = CAPACITY
	pDemand = pulp.LpVariable("Peak Demand", lowBound=0)

	# Objective function: Minimize peak demand
	model += pDemand

	# VB energy state as a function of VB power
	model += energy[0] == CAPACITY
	for i in range(1, 24):
		model += energy[i] == energy[i - 1] + power[i]
	for i in range(24):
		model += pDemand >= day_load[i] + power[i]
	model.solve()

	return ([power[i].varValue for i in range(24)], [energy[i].varValue for i in range(24)])

def work(modelDir, inputDict):
	''' Model processing done here. '''
	# Saved storageArbitrage and storageDeferral models, aliases of this model, have no mode and ran their own analysis.
	mode = inputDict.get('mode', {'storageArbitrage': 'arbitrage', 'storageDeferral': 'deferral'}.get(inputDict['modelType'], 'peakShave'))
	# Peak Shaving dispatches the battery by its strategy, the other modes by their own rule.
	dispatch = str(inputDict.get('dispatchStrategy')) if mode == 'peakShave' else mode
	if dispatch == 'prediction':
		return forecastWork(modelDir, inputDict)

	out = {}  # See bottom of file for out's structure
	cellCapacity, dischargeRate, chargeRate, cellCost = \
		[float(inputDict[x]) for x in ('cellCapacity', 'dischargeRate', 'chargeRate', 'cellCost')]
	batteryCycleLife = int(inputDict['batteryCycleLife'])
	dodFactor = float(inputDict.get('dodFactor')) / 100.0

	# Peak Shaving does not use the efficiencies. Saved storageDeferral models that lack them used 92%.
	inverterEfficiency = float(inputDict.get('inverterEfficiency', 92)) / 100.0
	# Note: inverterEfficiency is squared to get round trip efficiency.
	battEff = float(inputDict.get('batteryEfficiency', 92)) / 100.0 * (inverterEfficiency ** 2)
	if batteryCycleLife <= 0 or not 0 < dodFactor <= 1 or not 0 < cellCapacity < inf:
		raise ValueError('Use positive unit capacity and cycle life, and a depth of discharge above 0% and at most 100%.')
	if not (0 <= chargeRate < inf and 0 <= dischargeRate < inf):
		raise ValueError('Charge and discharge ratings must be finite and nonnegative.')
	if mode in ('arbitrage', 'deferral') and not 0 < battEff <= 1:
		raise ValueError('AC round-trip efficiency must be above 0% and at most 100%.')

	demand = csvValidateAndLoad(pJoin(modelDir, inputDict['demandCurveDataFileName']), header=None, ignore_nans=False)[0]
	if mode == 'arbitrage':
		prices = csvValidateAndLoad(pJoin(modelDir, inputDict['priceCurveDataFileName']), header=None, ignore_nans=False)[0]

	dates = [(dt(2011, 1, 1) + timedelta(hours=1)*x) for x in range(8760)]
	dc = [{'power': load, 'month': date.month -1, 'hour': date.hour} for load, date in zip(demand, dates)]

	# list of 12 lists of monthly demands
	demandByMonth = [[t['power'] for t in dc if t['month']==x] for x in range(12)]
	monthlyPeakDemand = [max(lDemands) for lDemands in demandByMonth]
	if mode == 'deferral':
		# Assume unity power factor when converting the MVA limit to kW.
		threshold = float(inputDict['transformerThreshold']) * 1000
		avoidedCost, yearsToReplace = float(inputDict['avoidedCost']), float(inputDict['yearsToReplace'])
		# This also dispatches the battery.
		cellQuantity = _deferralUnits(dc, threshold, cellCapacity, dodFactor, chargeRate, dischargeRate)
	else:
		cellQuantity = float(inputDict['cellQuantity'])
		if not 0 < cellQuantity < inf:
			raise ValueError('Unit Quantity must be positive.')
	battCapacity = cellQuantity * cellCapacity * dodFactor
	battDischarge = cellQuantity * dischargeRate
	battCharge = cellQuantity * chargeRate

	if dispatch == 'arbitrage':
		chargePriceThreshold = float(inputDict.get('chargePriceThreshold'))
		dischargePriceThreshold = float(inputDict.get('dischargePriceThreshold'))
		# Discharge if the price is at or above the discharge threshold, otherwise charge if it is at or below the charge threshold.
		_dispatch(dc, [-inf if p >= dischargePriceThreshold else inf if p <= chargePriceThreshold else 0 for p in prices],
			battCapacity, battCharge, battDischarge)
		# Arbitrage shows the stored energy at the start of each hour.
		for r, before in zip(dc, [battCapacity] + [r['battSoC'] for r in dc]):
			r['battSoC'] = before
	elif dispatch == 'optimal':
		ps = [battDischarge] * 12
		# Reduce targets only when the battery cannot supply all the requested energy.
		while True:
			SoC = battCapacity
			incorrect_shave = [False] * 12
			for row in dc:
				month = row['month']
				if not incorrect_shave[month]:
					powerUnderPeak = monthlyPeakDemand[month] - row['power'] - ps[month]
					charge = (min(powerUnderPeak, battCharge, battCapacity - SoC) if powerUnderPeak > 0
						else -1 * min(abs(powerUnderPeak), battDischarge, SoC))
					if powerUnderPeak < -SoC:
						incorrect_shave[month] = True
					SoC += charge
					row['netpower'] = row['power'] + charge
					row['battSoC'] = SoC
			ps = [max(0, s-1) if incorrect else s for s, incorrect in zip(ps, incorrect_shave)]
			if not any(incorrect_shave):
				break
	elif dispatch == 'daily':
		start = int(inputDict.get('startPeakHour'))
		end = int(inputDict.get('endPeakHour'))
		# Discharge if hour is within peak hours otherwise charge
		_dispatch(dc, [-inf if start <= r['hour'] <= end else inf for r in dc], battCapacity, battCharge, battDischarge)
	elif dispatch == 'customDispatch':
		customDispatch = csvValidateAndLoad(pJoin(modelDir, inputDict['customDispatchStrategyDataFileName']), header=None, ignore_nans=False)[0]
		# Discharge if there is a 1 in the dispatch strategy csv, otherwise charge the battery.
		_dispatch(dc, [-inf if c == 1 else inf for c in customDispatch], battCapacity, battCharge, battDischarge)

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
		# Each month's energy discharged (kWh) and its value at the hourly price, and the energy charged and its cost, divided by the round trip efficiency.
		months = [[(r['netpower'] - r['power'], price) for r, price in zip(dc, prices) if r['month'] == x] for x in range(12)]
		out['energyOffset'] = [sum(-diff for diff, price in month if diff < 0) for month in months]
		out['dischargeSavings'] = [sum(-diff*price for diff, price in month if diff < 0) for month in months]
		out['kWhtoRecharge'] = [sum(diff for diff, price in month if diff > 0)/battEff for month in months]
		out['costToRecharge'] = [sum(diff*price for diff, price in month if diff > 0)/battEff for month in months]
		out['benefitNet'] = [ds-cc for cc, ds in zip(out['costToRecharge'], out['dischargeSavings'])]
		out['price'] = prices
		yearlyBenefit = sum(out['dischargeSavings']) - sum(out['costToRecharge'])
		out['LCOE'] = chargePriceThreshold + capitalPerKwh if discharged else None
	else:
		demandCharge, retailCost = [float(inputDict[x]) for x in ('demandCharge', 'retailCost')]
		netByMonth = [[t['netpower'] for t in dc if t['month']==x] for x in range(12)]
		monthlyPeakNet = [max(net) for net in netByMonth]
		ps = [h-s for h, s in zip(monthlyPeakDemand, monthlyPeakNet)]

		# Monthly Cost Comparison Table
		out['monthlyDemand'] = monthlyPeakDemand
		out['monthlyDemandRed'] = monthlyPeakNet
		out['ps'] = ps
		out['benefitMonthly'] = [x*demandCharge for x in ps]
		yearlyBenefit = sum(ps)*demandCharge
		out['LCOE'] = retailCost + capitalPerKwh if discharged else None
	_cashFlow(out, yearlyBenefit, cellCost*cellQuantity, int(inputDict['projYears']), float(inputDict.get('discountRate')) / 100.0)
	return out

def _dispatch(dc, wants, battCapacity, battCharge, battDischarge):
	''' Run the battery through the hours of dc, starting full. Each hour's want is the energy (kWh) the strategy asks the
	battery to take in, or to give out when negative; the charge and discharge ratings and the stored energy limit it.
	Add the load with the battery (netpower) and the energy stored at the end of the hour (battSoC) to each hour's row. '''
	SoC = battCapacity
	for r, want in zip(dc, wants):
		charge = min(want, battCharge, battCapacity - SoC) if want > 0 else -min(-want, battDischarge, SoC)
		r['netpower'] = r['power'] + charge
		SoC += charge
		r['battSoC'] = SoC

def _deferralUnits(dc, threshold, cellCapacity, dodFactor, chargeRate, dischargeRate):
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
			low = max(0, low - maxChange)
			high = min(capacity, high - minChange)
			if minChange > maxChange + 1e-9 or low > high + energyTolerance:
				return False
		if save:
			# Start as full as possible and recharge up to the headroom needed for later backfeed.
			energy = max(0, high)
			for row, power, ceiling in zip(dc, loads, reversed(ceilings)):
				change = min(charge, threshold - power, ceiling - energy)
				row['netpower'] = power + change
				energy = row['battSoC'] = max(0, energy + change)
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
	out['startDate'] = '2011-01-01'  # dc[0]['datetime'].isoformat()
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

def forecastWork(modelDir, ind):
	"""
	Perform forecast work processing for the storage peak shave model.
	"""
	import tensorflow as tf

	''' Run the model in its directory.'''
	(cellCapacity, dischargeRate, chargeRate, cellQuantity, cellCost) = \
		[float(ind[x]) for x in ('cellCapacity', 'dischargeRate', 'chargeRate', 'cellQuantity', 'cellCost')]
	demandCharge = float(ind['demandCharge'])
	retailCost = float(ind['retailCost'])

	battEff	= float(ind.get("batteryEfficiency")) / 100.0
	dodFactor = float(ind.get('dodFactor')) / 100.0
	projYears = int(ind.get('projYears'))
	batteryCycleLife = int(ind.get('batteryCycleLife'))
	battCapacity = cellQuantity * float(ind['cellCapacity']) * dodFactor

	o = {}

	histPath = pJoin(modelDir, ind['histCurveDataFileName'])
	df = csvValidateAndLoad(histPath, header=None, nrows=None, ncols=None, return_type='df')
	assert df.shape[0] >= 26280 # must be longer than 3 years
	if df.shape[1] == 6:
		df['dates'] = df.apply(lambda x: dt(int(x['year']), int(x['month']), int(x['day']), int(x['hour'])), axis=1)
	else:
		df = pd.read_csv(histPath, parse_dates=['dates'])
		df['month'] = df.dates.dt.month
	df['dayOfYear'] = df['dates'].dt.dayofyear

	# ---------------------- MAKE PREDICTIONS ------------------------------- #
	# train model on previous data
	all_X = fc.makeUsefulDf(df)
	all_y = df['load']
	if ind['newModel'] == 'True':
		model = None 
	else:
		model = tf.keras.models.load_model(pJoin(modelDir, ind['modelDataFileName']))
	predictions, accuracy = fc.neural_net_predictions(all_X, all_y, epochs=int(ind['epochs']), model=model, 
		save_file=pJoin(modelDir, 'neural_net_model.h5'))

	dailyLoadPredictions = [predictions[i:i+24] for i in range(0, len(predictions), 24)]	
	weather = df['tempc'][-8760:]
	dailyWeatherPredictions = [weather[i:i+24] for i in range(0, len(weather), 24)]

	# decide to implement VBAT every day for a year
	VB_power, VB_energy = [], []
	for i, (load24, temp24) in enumerate(zip(dailyLoadPredictions, dailyWeatherPredictions)):
		vbp, vbe = pulp24hrBattery(load24, dischargeRate*cellQuantity, 
			cellCapacity*cellQuantity, battEff)
		VB_power.extend(vbp)
		VB_energy.extend(vbe)
	
	# -------------------- MODEL ACCURACY ANALYSIS -------------------------- #
	o['predictedLoad'] = predictions
	o['trainAccuracy'] = 100 - round(accuracy['train'], 1)
	o['testAccuracy'] = 100 - round(accuracy['test'], 1)
	# ---------------------- FINANCIAL ANALYSIS ----------------------------- #

	# Calculate monthHours
	year = df[-8760:].copy()
	year.reset_index(inplace=True)
	year['hour'] = list(year.index)
	start = list(year.groupby('month').first()['hour'])
	finish = list(year.groupby('month').last()['hour'])
	monthHours = [(s, f+1) for (s, f) in zip(start, finish)]

	demand = list(df['load'][-8760:])
	peakDemand = [max(demand[s:f]) for s, f in monthHours] 
	demandAdj = [d+p for d, p in zip(demand, VB_power)]
	peakDemandAdj = [max(demandAdj[s:f]) for s, f in monthHours]

	# Monthly Cost Comparison Table
	o['monthlyDemand'] = peakDemand
	o['monthlyDemandRed'] = peakDemandAdj
	o['ps'] = [p-s for p, s in zip(peakDemand, peakDemandAdj)]
	o['benefitMonthly'] = [x*demandCharge for x in o['ps']]
	
	# Demand Before and After Storage Graph
	o['demand'] = demand
	o['demandAfterBattery'] = demandAdj
	o['batteryDischargekW'] = VB_power
	o['batteryDischargekWMax'] = max(VB_power)

	with open(pJoin(modelDir, 'batteryDispatch.txt'), 'w') as f:
		f.write('\n'.join([str(x) for x in o['batteryDischargekW']]) + '\n')

	batteryCycleLife = float(ind['batteryCycleLife'])
	o['batterySoc'] = SoC = [100 - (e / battCapacity * 100) for e in VB_energy]
	cycleEquivalents = sum([SoC[i]-SoC[i+1] for i, x in enumerate(SoC[:-1]) if SoC[i+1] < SoC[i]]) / 100.0
	o['cycleEquivalents'] = cycleEquivalents
	o['batteryLife'] = batteryCycleLife / (cycleEquivalents+10)

	# Cash Flow Graph. Known bug: the Discount Rate is not divided by 100.
	_cashFlow(o, sum(o['ps'])*demandCharge, cellCost*cellQuantity, projYears, float(ind['discountRate']))

	battCostPerCycle = cellQuantity * cellCost / batteryCycleLife
	lcoeTotCost = cycleEquivalents*retailCost + battCostPerCycle*cycleEquivalents
	o['LCOE'] = lcoeTotCost / (cycleEquivalents*battCapacity+10)

	# Other
	o['startDate'] = '2011-01-01'
	o['stderr'] = ''
	o['stdout'] = 'Success' 
	
	return o

def new(modelDir, **inputs):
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
		'fileName': 'Texas_1yr_Load.csv',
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
		'fileNameOther': 'dispatchStrategy.csv',
		# forecast
		'epochs': '1',
		'newModel': "False",
		'modelDataFileName': 'input_model.h5',
		'modelFileName': 'NCENT.h5',
		'histFileName': 'Texas_17yr_TempAndLoad.csv',
		'histCurveDataFileName': 'input_histCurve.csv',
		# arbitrage
		'priceCurveDataFileName': 'input_priceCurve.csv',
		'priceFileName': 'priceCurve_Copy.csv',
		'chargePriceThreshold': '0.07',
		'dischargePriceThreshold': '0.15',
		# deferral
		'deferralType': 'line',
		'transformerThreshold': '26',
		'avoidedCost': '2000000',
		'carryingCost': '7',
		'yearsToReplace': '2',
		**inputs}
	# The demand curve is the test file that fileName names, so a test can choose another.
	return __neoMetaModel__.new(modelDir, defaultInputs, files={
		'demandCurveDataFileName': defaultInputs['fileName'],
		'customDispatchStrategyDataFileName': 'dispatchStrategy.csv',
		'modelDataFileName': 'NCENT.h5',
		'histCurveDataFileName': 'Texas_17yr_TempAndLoad.csv',
		'priceCurveDataFileName': 'priceCurve_Copy.csv'})

@neoMetaModel_test_setup
def _tests():
	''' Run the default peak shaving, then the examples that the retired storageArbitrage and storageDeferral models ran by default. '''
	examples = [('', {}, 'benefitMonthly'),
		(' Arbitrage', {'mode': 'arbitrage', 'cellQuantity': '10', 'batteryEfficiency': '92', 'inverterEfficiency': '97.5', 'fileName': 'FrankScadaValidCSV_Copy.csv'}, 'benefitNet'),
		(' Deferral', {'mode': 'deferral', 'batteryEfficiency': '92', 'inverterEfficiency': '97.5', 'fileName': 'negativeDemand.csv', 'transformerThreshold': '6.3'}, 'numOfBatteries')]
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
