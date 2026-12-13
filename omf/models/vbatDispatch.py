"""
This model returns the expected savings of using thermostatically controlled loads in
demand response programs. The underlying device model is PNNL's VBAT, which calculates
the energy potential for thermal loads, an energy demand, and temperature settings. The
results are outputted in three parts: the VBAT Energy Available & Demand Impact, shows a
range of how much power could be saved over a year long period, the state of charge of
the virtual battery, the unadulterated demand, demand after vbat reductions to achieve
monthly peak shaving, and power actually dispatched; the second, Monthly Cost
Comparison, shows a breakdown of demand, energy, energy cost, demand charge, total cost,
and savings on a monthly basis to compare cost and performance of the system without and
with VBAT; the third, Cash Flow Projection shows the yearly cashflows as well as the
overall balance. The Stacked Services mode, which replaces the vbatStacked model, is a
linear program developed with the Pacific Northwest National Laboratory (PNNL) that
stacks the fleet's value across wholesale power cost reduction, frequency regulation and
upgrade deferral.
"""

import json, shutil, csv, pulp, os
from datetime import datetime as dt, timedelta
from os.path import join as pJoin
import numpy as np
import pandas as pd
from numpy_financial import npv

from omf.solvers import VB
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = "Calculate the energy storage capacity for a collection of thermostatically controlled loads, and its value in monthly peak shaving or stacked across wholesale cost reduction, frequency regulation and upgrade deferral."

def pyVbat(ambient, modelDir, i):
	"""
	Return the fleet's hourly power and energy limits for the hourly ambient temperatures, and for water heaters the
	random numbers that set the water draw.
	"""
	vbType = i['load_type']
	variables = [i['capacitance'], i['resistance'], i['power'], i['cop'], 
		i['deadband'], float(i['setpoint']), i['number_devices']]
	variables = [float(v) for v in variables]
	variables.insert(0, np.array(ambient))

	if vbType == '1':
		return VB.AC(*variables).generate() # air conditioning
	elif vbType == '2':
		return VB.HP(*variables).generate() # heat pump
	elif vbType == '3':
		return VB.RG(*variables).generate() # refrigerator
	elif vbType == '4':
		ambient = np.array([[i]*60 for i in list(variables[0])]).reshape(365*24*60, 1)
		variables[0] = ambient
		variables.append(ambient)
		file = pJoin(__neoMetaModel__._omfDir,'static','examples',"loads/bpa-water-heater-draw-one-minute.csv") ## 19 columns, 525600 rows
		water = np.genfromtxt(file, delimiter=',')
		variables.append(water)

		## Input the water heater random number settings
		if i.get('set_random_numbers') == 'Yes': 
			## Use the user-provided .csv file to set the water heater random numbers in the VB solver
			rows = inputText(modelDir, i, 'randomNumbersDataFileName').strip().split('\n') ## Separate the string input data into rows first (there are 3 random numbers per row)
			random_numbers = [[float(num) for num in row.split(',')] for row in rows] ## Convert each string row to a list of floats
		else: 
			## If none provided by the user, allow the VB solver to generate and return the water heater random numbers
			random_numbers = None
		variables.append(random_numbers)
		
		return VB.WH(*variables, year=int(i.get('year', 2001))).generate() # water heater

def pulpFunc(inputDict, demand, P_lower, P_upper, E_UL, monthHours):
	"""Minimize monthly peaks, breaking ties by the amount of thermal load shifted."""
	# Use the same positive hourly thermal retention as stacked dispatch.
	timeConstant = float(inputDict["capacitance"]) * float(inputDict["resistance"])
	alpha = np.exp(-1 / timeConstant)

	## Set the random seed in PuLP optimizer. See https://github.com/coin-or/pulp/issues/545#issuecomment-1355737609
	if inputDict['set_random_numbers'] == 'Yes':
		## Use the user-provided random seed
		PuLP_random_seed = inputDict['random_seed_PuLP']
	else: 
		## Generate the random seed value
		PuLP_random_seed = str(np.random.randint(0,2147483647))

	cbc_solver = pulp.PULP_CBC_CMD(keepFiles=False,
				msg=True,
				threads=8,
				options= [f"RandomS " + PuLP_random_seed]
				)

	# LP Variables
	model = pulp.LpProblem("Demand charge minimization problem", pulp.LpMinimize)
	VBpower = pulp.LpVariable.dicts("ChargingPower", range(8760)) # decision variable of VB charging power; dim: 8760 by 1
	VBenergy = pulp.LpVariable.dicts("EnergyState", range(8760)) # decision variable of VB energy state; dim: 8760 by 1

	for i in range(8760):
		VBpower[i].lowBound = -min(P_lower[i], max(0, demand[i]))
		VBpower[i].upBound = P_upper[i]
		VBenergy[i].lowBound = -1*E_UL[i]
		VBenergy[i].upBound = E_UL[i]
	pDemand = pulp.LpVariable.dicts("MonthlyDemand", range(12), lowBound=0)
	
	# Objective function: Minimize sum of peak demands
	peakSum = pulp.lpSum(pDemand)
	model += peakSum

	# VB energy state as a function of VB power
	model += VBenergy[0] == VBpower[0]
	for i in range(1, 8760):
		model += VBenergy[i] == alpha * VBenergy[i-1] + VBpower[i]

	# DER studies separate the load available to shed from the billed load,
	# which also includes battery and higher-priority thermal charging.
	meterDemand = inputDict.get('meterDemand', demand)
	for month, (s, f) in zip(range(12), monthHours):
		for i in range(s, f):
			model += pDemand[month] >= meterDemand[i] + VBpower[i]

	status = model.solve(cbc_solver)
	if status != pulp.LpStatusOptimal:
		raise RuntimeError(f"Monthly VBAT dispatch failed: {pulp.LpStatus[status]}")

	# A tied schedule can change the bill and unnecessarily block charging
	# by lower-priority fleets. Minimize activity at the same peak sum.
	VB.minimize_activity(model, VBpower, peakSum, meterDemand, [range(s, f) for s, f in monthHours], solver=cbc_solver)

	return [VBpower[i].varValue for i in range(8760)], [VBenergy[i].varValue for i in range(8760)], PuLP_random_seed

def _curve(modelDir, inputs, key, label, count):
	"""Read one finite value per period before computing limits or dispatch."""
	lines = [line.strip() for line in inputText(modelDir, inputs, key).splitlines() if line.strip()]
	if key == 'demandCurveDataFileName':
		# Preserve the existing first-column convention for demand.
		lines = [row[0] for row in csv.reader(lines)]
	values = [float(value) for value in lines]
	if len(values) != count or not np.isfinite(values).all():
		raise ValueError(f"{label} must contain {count} finite values.")
	return values

def work(modelDir, inputDict, *, parentInputs=None):
	''' Run the model in its directory. The stacked mode values the fleet across stacked services instead of monthly peak shaving. '''

	out = {}
	# Saved vbatStacked models, an alias of this model, have no mode and ran the stacked services. derUtilityCost and
	# derConsumer pass neither key and run the dispatch.
	stacked = inputDict.get('mode', 'stacked' if inputDict.get('modelType') == 'vbatStacked' else 'dispatch') == 'stacked'
	
	# Older models may use these generated filenames for active inputs.
	inputPaths = {os.path.realpath(pJoin(modelDir, name)) for key, name in inputDict.items()
		if key.endswith('DataFileName') and name}
	randomPath = pJoin(modelDir, 'water_heater_random_numbers.csv')
	# derUtilityCost cleans the shared model directory once for all fleets.
	# A later fleet must not discard the water heaters' random numbers.
	if parentInputs is None:
		for name in ['water_heater_random_numbers.csv', 'demand.csv', 'temperature.csv', 'inputCsv.csv']:
			path = pJoin(modelDir, name)
			if os.path.realpath(path) not in inputPaths and os.path.isfile(path):
				os.remove(path)
	else:
		inputPaths.update(map(str, parentInputs))

	if stacked:
		## Get the hourly load and regulation prices and, for the G&T Peak Charge, the G&T system's hourly load
		input_df = pd.read_csv(pJoin(modelDir, inputDict['inputCsvDataFileName']), index_col=['Hour'])
		if not input_df.index.equals(pd.RangeIndex(1, 8761)):
			raise ValueError("Input CSV must contain hours 1 through 8760 in order.")
		gt_demand = []
		if inputDict["payment_structure"] == "gt":
			gt_demand = _curve(modelDir, inputDict, 'gt_demandCurveDataFileName', 'G&T Curve', 8760)
	else:
		demand = _curve(modelDir, inputDict, 'demandCurveDataFileName', 'Demand Curve', 8760)
		out['energyRateCurve'] = _curve(modelDir, inputDict, 'energyRateCurveDataFileName', 'Energy Rate Curve', 8760)
		energy_rate_array = np.asarray(out['energyRateCurve'])
		monthly_demand_charges = _curve(modelDir, inputDict, 'monthlyDemandChargesDataFileName', 'Monthly Demand Charges', 12)
		out['monthlyDemandCharges'] = monthly_demand_charges

	# Preserve the documented 999.0 missing-temperature marker.
	tempKey = 'tempCurveDataFileName' if stacked else 'temperatureCurveDataFileName'
	lines = inputText(modelDir, inputDict, tempKey).splitlines()
	temperatures = [float(inputDict['setpoint']) if t == '999.0' else float(t) for t in lines if t.strip()]
	if len(temperatures) != 8760 or not np.isfinite(temperatures).all():
		raise ValueError('Temperature Curve must contain 8760 finite values.')

	if inputDict['load_type'] == '4': ## Water Heater
		## The water heater code in the VB solver will additionally return an array of random numbers used to describe the water draw rate
		P_lower, P_upper, E_UL, wh_random_numbers = pyVbat(temperatures, modelDir, inputDict)
		
		## Save the random numbers to the model directory. This allows the user to reuse the same random numbers to reproduce the water heater results, if desired.
		if os.path.realpath(randomPath) not in inputPaths:
			pd.DataFrame(wh_random_numbers).to_csv(randomPath, index=False, header=False)
	else:
		P_lower, P_upper, E_UL = pyVbat(temperatures, modelDir, inputDict)

	P_lower, P_upper, E_UL = list(P_lower), list(P_upper), list(E_UL)

	for hour in inputDict.get('reservedChargeHours', []):
		P_upper[hour] = 0

	# The stacked LP reports grid power, while monthly dispatch reports shed load.
	out["minPowerSeries"] = [-x for x in (P_lower if stacked else P_upper)]
	out["maxPowerSeries"] = P_upper if stacked else P_lower
	out["minEnergySeries"] = [-1*x for x in E_UL]
	out["maxEnergySeries"] = E_UL
	rms = all([x == 0 for x in P_lower]) and all([x == 0 for x in P_upper])
	out["dataCheck"] = 'VBAT returns no values for your inputs' if rms else ''
	upkeepCost = float(inputDict["unitUpkeepCost"])*float(inputDict["number_devices"])

	if stacked:
		annualEarnings = _stacked(inputDict, out, input_df, gt_demand, upkeepCost)
	else:
		out["temperatureData"] = temperatures
		boundaries = VB.month_boundaries(int(inputDict.get('year', 2001)))
		monthHours = [(a * 24, b * 24) for a, b in zip(boundaries, boundaries[1:])]
		VBpower, out["VBenergy"], out['random_seed_PuLP'] = pulpFunc(inputDict, demand, P_lower, P_upper, E_UL, monthHours)
		
		## Flip sign of VBpower values (positive value = discharging, negative value = charging)
		VBpower = [i * -1. for i in VBpower]

		out["VBpower"] = VBpower
		out["dispatch_number"] = [len([p for p in VBpower[s:f] if p != 0]) for (s, f) in monthHours]

		demand = inputDict.get('meterDemand', demand)
		peakDemand = [max(demand[s:f]) for s, f in monthHours] 
		energyMonthly = [sum(demand[s:f]) for s, f in monthHours]
		demandAdj = [d-p for d, p in zip(demand, out["VBpower"])]
		peakAdjustedDemand = [max(demandAdj[s:f]) for s, f in monthHours]
		energyAdjustedMonthly = [sum(demandAdj[s:f]) for s, f in monthHours]

		out["demand"] = demand
		out["peakDemand"] = peakDemand
		out["energyMonthly"] = energyMonthly
		out["demandAdjusted"] = demandAdj
		out["peakAdjustedDemand"] = peakAdjustedDemand
		out["energyAdjustedMonthly"] = energyAdjustedMonthly
		out["VBdispatch"] = [dal-d for dal, d in zip(demandAdj, demand)]
		out["number_devices"] = inputDict["number_devices"]

		## Calculate the hourly and monthly energy consumption costs using the hourly $/kWh rates in the input Energy Rate Curve
		energy_cost_hourly = demand * energy_rate_array
		energy_cost_monthly = [sum(energy_cost_hourly[s:f]) for s, f in monthHours]
		adjusted_energy_cost_hourly = demandAdj * energy_rate_array
		adjusted_energy_cost_monthly = [sum(adjusted_energy_cost_hourly[s:f]) for s, f in monthHours]
		out["energyCost"] = energy_cost_monthly
		out["energyCostAdjusted"] = adjusted_energy_cost_monthly
		out["demandCharge"] = (np.maximum(peakDemand, 0)*monthly_demand_charges).tolist()
		out["demandChargeAdjusted"] = (np.maximum(peakAdjustedDemand, 0)*monthly_demand_charges).tolist()

		out["totalCost"] = [ec+dcm for ec, dcm in zip(out["energyCost"], out["demandCharge"])]
		out["totalCostAdjusted"] = [eca+dca for eca, dca in zip(out["energyCostAdjusted"], out["demandChargeAdjusted"])]
		out["savings"] = [tot-tota for tot, tota in zip(out["totalCost"], out["totalCostAdjusted"])]
		annualEarnings = sum(out["savings"]) - upkeepCost

	# Installation is paid at year zero. Transformer carrying costs are avoided only
	# during the delay, with a partial final year for fractional replacement times.
	cellCost = float(inputDict["unitDeviceCost"]) * float(inputDict["number_devices"])
	years = int(inputDict["projectionLength"])
	if years < 1:
		raise ValueError("Financial Projection Length must be at least one year.")
	deferral = out.get("annualDeferralSavings", 0)
	delay = out.get("deferralYears", 0)
	recurring = annualEarnings - deferral * min(delay, 1)
	cashFlowList = [-cellCost] + [recurring + deferral * min(1, max(0, delay - i)) for i in range(years)]
	out["NPV"] = npv(float(inputDict["discountRate"])/100, cashFlowList)
	# Interpolate the simple payback before or after the finite deferral period.
	withDeferral = recurring + deferral
	if withDeferral > 0 and cellCost <= withDeferral * delay:
		out["SPP"] = cellCost / withDeferral
	elif recurring > 0:
		out["SPP"] = delay + (cellCost - withDeferral * delay) / recurring
	else:
		out["SPP"] = None
	out["netCashflow"] = cashFlowList
	out["cumulativeCashflow"] = np.cumsum(cashFlowList).tolist()

	out["stdout"] = "Success"
	return out

def _stacked(ind, out, input_df, gt_demand, upkeepCost):
	'''
	Schedule the fleet across the stacked services with PNNL's linear program, add the schedule, the dispatch days and the
	first-year savings table to out, and return first-year savings less upkeep.
	'''
	input_df['VB Power upper (kW)'] = out["maxPowerSeries"]
	input_df['VB Power lower (kW)'] = out["minPowerSeries"]
	input_df['VB Energy upper (kWh)'] = out["maxEnergySeries"]
	input_df['VB Energy lower (kWh)'] = out["minEnergySeries"]
	
	if ind["payment_structure"] == "gt":
		output_df = VB.run_fhec(ind, gt_demand, input_df)
	else:
		output_df = VB.run_okec(ind, input_df)
		
	out["show_gt"] = "none" if len(gt_demand) == 0 else ""

	load = output_df["Load (kW)"]
	net = output_df["Net load (kW)"]
	if ind["payment_structure"] == "gt":
		rates = VB.gt_hourly_rates(ind, gt_demand)
		price_structure_before = float(np.dot(load, rates))
		price_structure_after = float(np.dot(net, rates))
	else:
		def annual_cost(kw):
			return (max(0, kw.max()) * float(ind["annual_peak_charge"])
				+ kw.mean() * float(ind["avg_demand_charge"])
				+ kw.sum() * float(ind["fuel_charge"]))
		price_structure_before = annual_cost(load)
		price_structure_after = annual_cost(net)

	# Both LPs reserve equal up/down capacity. Match by hour, not by the
	# solver's zero-based DataFrame index versus the CSV's 1-based Hour.
	regulation_after = 0
	if ind["use_regulation"] == "on":
		prices = input_df["Reg-up Price ($/MW)"] + input_df["Reg-dn Price ($/MW)"]
		regulation_after = float(np.dot(output_df["Regulation (kW)"], prices) / 1000)
	out["regulationRevenue"] = regulation_after

	# Only a binding baseline overload that dispatch eliminates earns the credit.
	deferral_before = deferral_after = 0
	out["deferralYears"] = out["annualDeferralSavings"] = 0
	if ind["use_deferral"] == "on" and load.max() > float(ind["transformerThreshold"]):
		delay = max(0.0, float(ind["yearsToReplace"]))
		carrying = float(ind["carryingCost"]) / 100 * float(ind["avoidedCost"])
		deferral_before = carrying * min(delay, 1)
		# Down regulation increases scheduled load. Check the full reserve
		# against the transformer limit in the hour it was offered.
		reserve = output_df["Regulation (kW)"] if ind["use_regulation"] == "on" else 0
		# CBC returns power and reserve rounded to eight significant digits.
		# Bound the rounding error by the two solved quantities, not site load.
		tolerance = 1e-7 + 5e-8 * (output_df["VB power (kW)"].abs() + reserve)
		if (net + reserve <= float(ind["transformerThreshold"]) + tolerance).all():
			out["deferralYears"] = delay
			out["annualDeferralSavings"] = carrying if delay else 0
		else:
			deferral_after = deferral_before

	gross_savings = price_structure_before - price_structure_after + regulation_after + deferral_before - deferral_after
	money_saved = gross_savings - upkeepCost

	n = "${:,.2f}".format
	styling = "style='border-bottom: 3px solid black;'"

	out['cost_table'] = (
			"<tr><td style='font-weight: bold;'>Price Structure</td><td>{0}</td><td>{1}</td><td>{2}</td></tr>"
			"<tr><td style='font-weight: bold;'>Deferral</td><td>{3}</td><td>{4}</td><td>{5}</td></tr>"
			"<tr><td style='font-weight: bold; border-bottom: 3px solid black;'>Regulation</td><td {9}>{6}</td><td {9}>{7}</td><td {9}>{8}</td></tr>"
		).format(n(price_structure_before), n(price_structure_after), n(price_structure_before - price_structure_after),
				n(deferral_before), n(deferral_after), n(deferral_before - deferral_after),
				n(0), n(regulation_after), n(regulation_after), 
				styling) + (
				"<tr><td colspan='2'>&nbsp;</td><td style='font-weight: bold;'>Gross Savings</td><td>{0}</td></tr>"
			"<tr><td colspan='2'>&nbsp;</td><td style='font-weight: bold;'>Upkeep Cost</td><td>-{1}</td></tr>"
			"<tr><td colspan='2'>&nbsp;</td><td style='font-weight: bold;'>Total Savings</td><td>{2}</td></tr>"
		).format(n(gross_savings), n(upkeepCost), n(money_saved))

	out["gt_demand"] = gt_demand
	out["demand"] = output_df['Load (kW)'].tolist()
	out["VBpower"] = output_df['VB power (kW)'].tolist()
	out["VBenergy"] = output_df['VB energy (kWh)'].tolist()
	out["demandAdjusted"] = output_df['Net load (kW)'].tolist()
	out["regulation"] = output_df['Regulation (kW)'].tolist() if 'Regulation (kW)' in output_df else [0] * len(output_df)

	out['startDate'] = str(dt(2001, 1, 1))
	days_dispatched_arbitrage = [not all([x == 0 for x in out["VBpower"][i:i+24]]) for i in range(0, len(out["VBpower"]), 24)]
	days_dispatched_regulation = ([not all([x == 0 for x in out["regulation"][i:i+24]]) for i in range(0, len(out["regulation"]), 24)] 
		if 'Regulation (kW)' in output_df else [False]*len(days_dispatched_arbitrage))
	
	days_dispatched = [a or b for a, b in zip(days_dispatched_regulation, days_dispatched_arbitrage)]

	out['dispatchDates'] = [[str(dt(2001, 1, 1, 12, 0, 0) + timedelta(days=i)), 0] for i, used in enumerate(days_dispatched) if used]
	out['totalDispatches'] = len(out['dispatchDates'])

	out['transformerThreshold'] = float(ind['transformerThreshold']) if ind['use_deferral'] == 'on' else None
	return money_saved

def new(modelDir, **inputs):
	''' Create a new instance of this model. Returns true on success, false on failure. Keyword arguments replace default inputs. '''
	defaultInputs = {
		"user": "admin",
		"mode": "dispatch",
		"load_type": "4",
		"number_devices": "1000",
		"power": "4.5",
		"capacitance": "0.4",
		"resistance": "230",
		"cop": "1",
		"setpoint": "48.5",
		"deadband": "3",
		"projectionLength":"15",
		"discountRate":"2",
		"unitDeviceCost":"150",
		"unitUpkeepCost":"5",
		"demandCurveDataFileName": "input_demandCurve.csv",
		"temperatureCurveDataFileName": "input_temperatureCurve.csv",
		"fileName": "texas-hourly-load-kw.csv",
		"temperatureFileName": "texas-hourly-temperature-celsius.csv",
		"modelType": modelName,
		'energyRateFileName': 'hourly-time-of-use-prices.csv',
		'energyRateCurveDataFileName': 'input_energyRateCurve.csv',
		'monthlyDemandChargesFileName': 'monthly-demand-charges-25-usd-per-kw.csv',
		'monthlyDemandChargesDataFileName': 'input_monthlyDemandCharges.csv',
		'set_random_numbers': 'No',
		'random_seed_PuLP': '2147483647',
		'randomNumbersFileName': 'water-heater-random-samples.csv',
		'randomNumbersDataFileName': 'input_randomNumbers.csv',
		# Stacked services inputs
		"use_deferral": "on",
		"use_arbitrage": "on",
		"use_regulation": "on",
		"userHourLimit": "2400",
		"inputCsvFileName": "fhec-knievel-load-regulation-prices-2017.csv",
		"inputCsvDataFileName": "input_inputCsv.csv",
		"tempCurveFileName": "texas-hourly-temperature.csv",
		"tempCurveDataFileName": "input_tempCurve.csv",
		"payment_structure": "ppm",
		# gt
		"gt_demandCurveFileName": "fhec-gt-load-2017.csv",
		"gt_demandCurveDataFileName": "input_gt_demandCurve.csv",
		"peakMultiplier": "5",
		"peakPercentile": "0.99",
		"electricityCost":"0.041",
		# ppm
		"annual_peak_charge": "100",
		"avg_demand_charge": "120",
		"fuel_charge": "0.002",
		# Deferral
		"transformerThreshold": "3500",
		"avoidedCost": "2000000",
		"yearsToReplace": "2",
		"carryingCost": "7",
		**inputs}
	return __neoMetaModel__.new(modelDir, defaultInputs, files={
		'demandCurveDataFileName': 'loads/texas-hourly-demand.csv',
		'temperatureCurveDataFileName': 'weather/texas-hourly-temperature.csv',
		'energyRateCurveDataFileName': 'virtual-battery-dispatch/hourly-time-of-use-prices.csv',
		'monthlyDemandChargesDataFileName': 'virtual-battery-dispatch/monthly-demand-charges-25-usd-per-kw.csv',
		'randomNumbersDataFileName': 'shared/water-heater-random-samples.csv',
		'inputCsvDataFileName': 'storage/fhec-knievel-load-regulation-prices-2017.csv',
		'tempCurveDataFileName': 'weather/texas-hourly-temperature.csv',
		'gt_demandCurveDataFileName': 'loads/fhec-gt-load-2017.csv'})

@neoMetaModel_test_setup
def _tests():
	''' Run the default peak shaving, then the stacked services example of 2,000 air conditioners that the retired vbatStacked model ran by default. '''
	airConditioners = {'mode': 'stacked', 'load_type': '1', 'number_devices': '2000', 'power': '5.6', 'capacitance': '2', 'resistance': '2',
		'cop': '2.5', 'setpoint': '22.5', 'deadband': '0.625', 'unitDeviceCost': '20', 'unitUpkeepCost': '2'}
	for suffix, inputs in [('', {}), (' Stacked Services', airConditioners)]:
		modelLoc = pJoin(__neoMetaModel__._omfDir,"data","Model","admin","Automated Testing of " + modelName + suffix)
		shutil.rmtree(modelLoc, ignore_errors=True)
		new(modelLoc, **inputs) # Create New.
		__neoMetaModel__.renderAndShow(modelLoc) # Pre-run.
		__neoMetaModel__.runForeground(modelLoc) # Run the model.
		__neoMetaModel__.renderAndShow(modelLoc) # Show the output.
		with open(pJoin(modelLoc, "allOutputData.json")) as f:
			outData = json.load(f)
		assert ('cost_table' if inputs else 'savings') in outData, 'Each mode has its own results.'

if __name__ == '__main__':
	_tests()
