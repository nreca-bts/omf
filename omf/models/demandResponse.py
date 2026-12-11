"""
Estimate residential load response to critical peak pricing, peak time rebates or
hourly time-of-use rates with PRISM, and compare the utility's costs and revenues.
"""

import shutil, csv, calendar, math, copy
from itertools import accumulate
from pathlib import Path
from os.path import join as pJoin
from numpy_financial import npv
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = "The demandResponse model takes in historical demand data (hourly for a year) and calculates what demand changes in residential customers could be expected due to demand response programs. "

def work(modelDir, inputDict):
	"""Estimate program load, bills and the utility's incremental cash flow."""
	demand = _readDemand(Path(modelDir, inputDict['demandCurveDataFileName']))
	share = float(inputDict['LoadunderManagement']) / 100
	if not 0 <= share <= 1:
		raise ValueError("Load Managed by the Program must be between 0 and 100 percent.")
	flat = float(inputDict['retailCost'])
	wholesale = float(inputDict['WholesaleEnergyCost'])
	charge = float(inputDict['demandCharge'])
	program = inputDict['rateStruct']
	substitution = float(inputDict['SubstitutionPriceElasticity'])
	daily = float(inputDict['DailyPriceElasticity'])
	params = {
		'origLoad': demand, 'rateStructure': program, 'rateFlat': flat,
		'startMonth': int(inputDict['startMonth']), 'stopMonth': int(inputDict['stopMonth']),
		'elasticitySubWOCPP': substitution, 'elasticityDailyWOCPP': daily,
		'elasticitySubWCPP': substitution, 'elasticityDailyWCPP': daily,
	}
	if program == '24hourly':
		params['rate24hourly'] = [float(x) for x in inputDict['rate24hourly'].split(',')]
	else:
		params.update(startHour=int(inputDict['startHour']), stopHour=int(inputDict['stopHour']),
			rateOnPeak=float(inputDict['PeakRate']), rateOffPeak=float(inputDict['OffPeakRate']),
			numCPPDays=int(inputDict['numCPPDays']))
		if program == 'PTR':
			params['ratePTR'] = float(inputDict['ratePTR'])
		elif program == '2tierCPP':
			params['rateCPP'] = float(inputDict['rateCPP'])
	response = prism(params)

	# Only participating load responds to the new prices or gets a rebate.
	participants = response['modLoad']
	modified = [old + share * (new - old) for old, new in zip(demand, participants)]
	difference = [old - new for old, new in zip(demand, modified)]
	rebates = 0
	if program == 'PTR':
		rebates = params['ratePTR'] * math.fsum(max(difference[i], 0) for start, end in response['cppHours']
			for i in range(start, end + 1))
	salesChange = share * math.fsum(new * rate - old * flat for old, new, rate in
		zip(demand, participants, response['billingRates'])) - rebates
	before, after = math.fsum(demand), math.fsum(modified)
	peakCost = charge * sum(max(demand[a:b]) for a, b in MONTHS)
	newPeakCost = charge * sum(max(modified[a:b]) for a, b in MONTHS)
	startup = float(inputDict['DrPurchInstallCost'])
	upkeep = float(inputDict['AnnualDROperationCost'])
	outData = {
		'startDate': '2011-01-01', 'demandLoad': demand, 'modifiedLoad': modified,
		'difference': difference, 'differenceMax': max(difference), 'differenceMin': min(difference),
		'eventHours': response['cppHours'], 'rebateCost': rebates,
		'BaseCase': [before, before * flat, before * wholesale, peakCost, 0],
		'DRCase': [after, before * flat + salesChange, after * wholesale, newPeakCost, startup]
	}

	# Purchase at time zero. Annual margins and fixed O&M arrive at each year end.
	years = int(inputDict.get('lifeSpan', 25))
	if years < 1:
		raise ValueError("Program life must be at least one year.")
	growth = float(inputDict['ScalingAnnual']) / 100
	benefits = {
		'EnergySaleChangeBenefit': salesChange,
		'WholesaleEnergySavings': (before - after) * wholesale,
		'PeakDemandReduction': peakCost - newPeakCost,
	}
	for key, value in benefits.items():
		outData[key] = [0] + [value * growth**year for year in range(years)]
	annual = [sum(items) for items in zip(*(outData[key] for key in benefits))]
	net = [-startup] + [value - upkeep for value in annual[1:]]
	totalCost = startup + years * upkeep
	outData['AnnualOpCost'] = [0] + [-upkeep] * years
	outData['LifetimeOperationCost'] = years * upkeep
	outData['lifePurchaseCosts'] = [-startup] + [0] * years
	outData['TotalCost'] = totalCost
	outData['TotalBenefit'] = sum(annual)
	outData['BenefittoCostRatio'] = outData['TotalBenefit'] / totalCost if totalCost > 0 else None
	outData['npv'] = npv(float(inputDict['DiscountRate']) / 100, net)
	outData['cumulativeNetBenefit'] = list(accumulate(net))
	outData['SimplePaybackPeriod'] = startup / net[1] if net[1] > 0 else None
	outData['stdout'] = 'Success'
	outData['stderr'] = ''
	return outData


# Demand curves contain exactly one non-leap year. Each pair is [start, stop).
_MONTH_STARTS = list(accumulate((calendar.monthrange(2011, m)[1] * 24 for m in range(1, 13)), initial=0))
MONTHS = list(zip(_MONTH_STARTS, _MONTH_STARTS[1:]))


def _readDemand(path):
	"""Read the first column of a headerless hourly demand file."""
	with path.open(encoding='utf-8-sig', newline='') as source:
		try:
			demand = [float(row[0]) for row in csv.reader(source)]
		except (ValueError, IndexError, csv.Error) as exc:
			raise ValueError("Demand Curve must contain a numeric kW value in column one of each row.") from exc
	if len(demand) != 8760 or not all(math.isfinite(x) and x >= 0 for x in demand):
		raise ValueError("Demand Curve must contain 8760 finite, nonnegative hourly kW values.")
	return demand


def _multipliers(on, off, peakRate, offRate, flat, substitution, daily):
	"""PRISM's peak and off-peak usage ratios, expressed using group energy totals."""
	total = on + off
	if not total or peakRate == offRate == flat:
		return 1, 1
	# The substitution elasticity scales the ratio of peak to off-peak usage.
	# Normalize that split to the daily response without dividing by an empty group.
	ratio = (peakRate / offRate) ** substitution
	averageRate = (on * peakRate + off * offRate) / total
	newTotal = total * (averageRate / flat) ** daily
	offFactor = newTotal / (on * ratio + off)
	return ratio * offFactor, offFactor


def prism(prismDRDict):
	"""Compute full-participation load and customer billing rates on the same calendar."""
	p = prismDRDict
	load = p['origLoad']
	program = p['rateStructure']
	flat = p['rateFlat']
	first, last = p['startMonth'], p['stopMonth']
	if not (1 <= first <= 12 and 1 <= last <= 12):
		raise ValueError("Starting and ending months must be between 1 and 12.")
	if len(load) != 8760:
		raise ValueError("PRISM requires 8760 hourly loads.")
	if program not in ('2tierCPP', 'PTR', '24hourly', '2tier'):
		raise ValueError("Unknown demand response program.")
	p['startIndex'], p['stopIndex'] = MONTHS[first - 1][0], MONTHS[last - 1][1] - 1
	p['numMonths'] = (last - first) % 12 + 1
	# Keep chronological order within the input file, including winter seasons.
	season = sorted((first - 1 + i) % 12 for i in range(p['numMonths']))
	days = [day for m in season for day in range(*MONTHS[m], 24)]
	p['dayCount'] = len(days)
	p['modLoad'] = list(load)
	p['billingRates'] = [flat] * len(load)
	p['cppHours'], p['cppDayIdx'] = [], []
	p['totalEnergy'] = math.fsum(sum(load[d:d + 24]) for d in days)
	p['totalMonAvgkWh'] = p['totalEnergy'] / p['numMonths']
	if not 0 < flat < math.inf:
		raise ValueError("Retail Energy Cost must be positive.")

	if program == '24hourly':
		rates = p['rate24hourly']
		if len(rates) != 24 or not all(0 < r < math.inf for r in rates):
			raise ValueError("TOU requires 24 positive hourly rates.")
		# Allocate one daily energy response among all 24 prices. For two prices this
		# reduces to the on/off ratios used by the two-tier model.
		p['numHoursOn'], p['numHoursOff'] = 1, 23
		p['hrsOn'], p['hrsOff'] = len(days), len(days) * 23
		energy = [math.fsum(load[day + hour] for day in days) for hour in range(24)]
		p['hourlyMonAvgkWh'] = [e / p['numMonths'] for e in energy]
		total = math.fsum(energy)
		factors = [1.0] * 24
		if total and any(rate != flat for rate in rates):
			average = math.fsum(e * rate for e, rate in zip(energy, rates)) / total
			target = total * (average / flat) ** p['elasticityDailyWOCPP']
			weights = [(rate / flat) ** p['elasticitySubWOCPP'] for rate in rates]
			scale = target / math.fsum(e * weight for e, weight in zip(energy, weights))
			factors = [weight * scale for weight in weights]
		p['impactFactor24hourly'] = [factor - 1 for factor in factors]
		for hour, (rate, factor) in enumerate(zip(rates, factors)):
			for day in days:
				i = day + hour
				p['modLoad'][i] = load[i] * factor
				p['billingRates'][i] = rate
		return p

	start, stop = p['startHour'], p['stopHour']
	if not 0 <= start <= stop <= 23:
		raise ValueError("Peak hours must be in order from 0 through 23, inclusive.")
	p['numHoursOn'] = stop - start + 1
	p['numHoursOff'] = 24 - p['numHoursOn']
	events = []
	if program in ('2tierCPP', 'PTR'):
		count = p['numCPPDays']
		if not 1 <= count <= len(days):
			raise ValueError(f"Event Days must be between 1 and {len(days)} for this season.")
		# Rank each eligible day once. Ties go to the earliest day in the load file.
		events = sorted(days, key=lambda d: max(load[d:d + 24]), reverse=True)[:count]
		p['cppHours'] = [[d + start, d + stop] for d in events]
		p['cppDayIdx'] = [i for d in events for i in range(d, d + 24)]
	if program == 'PTR':
		if not 0 <= p['ratePTR'] < math.inf:
			raise ValueError("PTR Rebate must be nonnegative.")
		# Forgoing a rebate changes the marginal price, not the rate billed on usage.
		p['rateCPP'] = flat + p['ratePTR']
	eventSet = set(events)
	ordinary = [d for d in days if d not in eventSet]
	for suffix, group in [('WOCPP', ordinary), ('WCPP', events)]:
		peakRate = p['rateCPP'] if group and suffix == 'WCPP' else p['rateOnPeak']
		offRate = p['rateOffPeak']
		if not (0 < peakRate < math.inf and 0 < offRate < math.inf):
			raise ValueError("Peak and off-peak energy rates must be positive.")
		on = math.fsum(sum(load[d + start:d + stop + 1]) for d in group)
		off = math.fsum(sum(load[d:d + start]) + sum(load[d + stop + 1:d + 24]) for d in group)
		for label, hours, energy in [('On', p['numHoursOn'], on), ('Off', p['numHoursOff'], off)]:
			p[f'hrs{label}Peak{suffix}'] = hours * len(group)
			p[f'hrs{label}PeakPerMonth{suffix}'] = hours * len(group) / p['numMonths']
			key = label.lower() + 'Peak' + suffix
			p[key + 'Energy'] = energy
			p[key + 'MonAvgkWh'] = energy / p['numMonths']
		if not group:
			continue
		onFactor, offFactor = _multipliers(on, off, peakRate, offRate, flat,
			p['elasticitySub' + suffix], p['elasticityDaily' + suffix])
		p['impactFactorOnPeak' + suffix] = onFactor - 1
		p['impactFactorOffPeak' + suffix] = offFactor - 1
		billedPeak = flat if program == 'PTR' and suffix == 'WCPP' else peakRate
		for day in group:
			for hour in range(24):
				i = day + hour
				isPeak = start <= hour <= stop
				p['modLoad'][i] = load[i] * (onFactor if isPeak else offFactor)
				p['billingRates'][i] = billedPeak if isPeak else offRate
	return p


def DLC(DLCDict):
	# Estimate load reduction from direct load control.
	"""
	Perform dlc processing for the demand response model.
	"""
	DLCDict['modLoad'] = list(DLCDict['origLoad'])
	DLCDict['whTotalPower'] = DLCDict['residenceCount'] * DLCDict['whPercentage'] * DLCDict['whRatingkW'] * DLCDict['whDutyCycle']
	DLCDict['hvacTotalPower'] = DLCDict['residenceCount'] * DLCDict['hvacPercentage'] * DLCDict['hvacRatingkW'] * DLCDict['hvacDutyCycle']
	whHours = set(DLCDict['whControlHours'])
	hvacHours = set(DLCDict['hvacControlHours'])
	for idx, load in enumerate(DLCDict['origLoad']):
		shed = DLCDict['whTotalPower'] if idx in whHours else 0
		if idx in hvacHours:
			shed += DLCDict['hvacTotalPower']
		DLCDict['modLoad'][idx] = load - min(shed, max(load, 0))
	return DLCDict

def _prismTests():
	# Run Direct Load Control sim.
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	with open('./test_load.csv') as f:
		orig_load = [float(x) for x in f.readlines()]
	orig_load_copy = copy.deepcopy(orig_load)
	outputs = DLC({
		'residenceCount': 2000,
		'whPercentage': 0.30,
		'hvacPercentage': 0.20,
		'whRatingkW': 9,
		'hvacRatingkW': 4,
		'whDutyCycle': 0.1,
		'hvacDutyCycle': 0.3,
		'whControlHours': [0, 1, 2, 3, 4],
		'hvacControlHours': [6, 7, 8, 9,10],
		'origLoad': orig_load}) # 8760 load values
	# Run PRISM.
	outputs2 = prism({
		'rateStructure': '2tierCPP', # options: 2tierCPP, PTR, 24hourly
		'elasticitySubWOCPP': -0.09522, # Substitution elasticty during non-CPP days.
		'elasticityDailyWOCPP': -0.02302, # Daily elasticity during non-CPP days.
		'elasticitySubWCPP': -0.09698, # Substitution elasticty during CPP days. Only required for 2tierCPP
		'elasticityDailyWCPP': -0.01607, # Daily elasticity during non-CPP days. Only reuquired for 2tierCPP
		'startMonth': 9, # 1-12. Beginning month of the cooling season when the DR program will run.
		'stopMonth': 3, # 1-12. Ending month of the cooling season when the DR program will run.
		'startHour': 14, # 0-23. Beginning hour for on-peak and CPP rates.
		'stopHour': 18, # 0-23. Ending hour for on-peak and CPP rates.
		'rateFlat': 0.10, # pre-DR Time-independent rate paid by residential consumers.
		'rateOnPeak': 0.60, # Peak hour rate on non-CPP days.
		'rateOffPeak':0.01,
		'rateCPP': 1.80, # Peak hour rate on CPP days. Only required for 2tierCPP
		'rate24hourly': [0.074, 0.041, 0.020, 0.035, 0.100, 0.230, 0.391, 0.550, 0.688, 0.788, 0.859, 0.904, 0.941, 0.962, 0.980, 1.000, 0.999, 0.948, 0.904, 0.880, 0.772, 0.552, 0.341, 0.169], #Hourly energy price, only needed for 24hourly
		#'rate24hourly': [0.12, 0.054, 0.01, 0.04, 0.172, 0.436, 0.764, 1.086, 1.367, 1.569, 1.714, 1.805, 1.880, 1.923, 1.960, 2, 1.998, 1.895, 1.806, 1.757, 1.538, 1.089, 0.662, 0.313],
		'ratePTR': 2.65, # Only required for PTR. $/kWh payment to customers for demand reduction on PTR days. Value is entered as a positive value, just like the other rate values, even though it is a rebate.
		'numCPPDays': 10, # Number of CPP days in a cooling season. Only required for 2tierCPP
		'origLoad': orig_load_copy}) # 8760 load values

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	demandCurveFileName = "FrankScadaValidCSV_Copy.csv"
	defaultInputs = {
		"modelType": modelName,
		"retailCost": "0.1",
		"WholesaleEnergyCost": "0.07",
		"demandCurveUserDisplayName": demandCurveFileName,
		"demandCurveDataFileName": demandCurveFileName,
		"DrPurchInstallCost": "100000",
		"runTime": "0:00:03",
		"SubstitutionPriceElasticity": "-0.09522",
		"DailyPriceElasticity": "-0.02302",
		"demandCharge": "10",
		"DiscountRate":"3",
		"ScalingAnnual":"102",
		"LoadunderManagement":"100",
		"AnnualDROperationCost":"1000",
		"rateStruct": "2tierCPP",
		"PeakRate": "0.20",
		"OffPeakRate": "0.083",
		"startMonth": "2",
		"stopMonth": "4",
		"startHour": "6",
		"stopHour": "9",
		"rateCPP":"1.80",
		"numCPPDays":"10",
		"ratePTR":"2.65",
		"rate24hourly": "0.074, 0.041, 0.020, 0.035, 0.100, 0.230, 0.391, 0.550, 0.688, 0.788, 0.859, 0.904, 0.941, 0.962, 0.980, 1.000, 0.999, 0.948, 0.904, 0.880, 0.772, 0.552, 0.341, 0.169"
	}
	return __neoMetaModel__.new(modelDir, defaultInputs, files={"demandCurveDataFileName": demandCurveFileName})

@neoMetaModel_test_setup
def _tests():
	# Location
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	modelLoc = pJoin(__neoMetaModel__._omfDir,"data","Model","admin","Automated Testing of " + modelName)
	# Blow away old test results if necessary.
	try:
		shutil.rmtree(modelLoc)
	except:
		# No previous test results.
		pass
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
