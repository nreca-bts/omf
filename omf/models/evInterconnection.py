"""
Electric Vehicle Interconnection Analysis
"""

# Python Imports
import json
import os
import shutil
import csv
import calendar
import re
import base64
from os.path import join as pJoin
from pathlib import Path
from random import randint, uniform
import numpy as np

# Matplotlib Imports
from matplotlib import pyplot as plt

# OMF imports
import omf
from omf.models import voltageDrop
from omf.solvers import reopt_jl
from omf.solvers.opendss import gldToDss, phaseSnapshot
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
# Simulation engine whose feeder format this model needs; checked before each run and shown in the feeder map.
feederEngine = 'GridLAB-D'
tooltip = "The evInterconnection model simulates EV fleet charging at a site, adds it to the site's load, and shows the effects on feeder voltages, protective devices, and energy costs."
hidden = False
# work() saves the feeder with the EV load added under this name, beside the input feeder.
EV_LOAD_FEEDER = 'Olin Barre Fault - evInterconnection.omd'


# A mixed load can have several independent contributions at the same terminal.
_TERMINAL = r'(?:[ABC]N?|AB|BC|CA|1|2|12|N)'
_POWER = re.compile(r'((?:constant_)?power_' + _TERMINAL + r')(?:_real)?')
_OTHER_DEMAND = re.compile(
	r'(?:base_power|(?:constant_)?(?:current|impedance)|shunt)_' + _TERMINAL
	+ r'(?:_real|_reac)?|(?:Pp|Im|Ia|Zp|Zq)(?:_[THSWR])?')


def _setPeakLoad(load, watts):
	"""Replace the site's previous real demand with the combined building and EV peak."""
	kind = load.get('object', '').partition(':')[0]
	if kind in ('triplex_node', 'triplex_load'):
		# GridLAB-D recomputes a triplex_load's inherited node power each step.
		targets = ['power_12' if kind == 'triplex_node' else 'constant_power_12']
	elif kind in ('load', 'pqload'):
		phases = str(load.get('phases', 'ABC')).upper()
		terminals = 'ABC'
		if kind == 'pqload':
			# GridLAB-D writes Pp to every phase energized at the parent meter.
			# Explicit wye/delta terms remain independent of that weather model.
			terminals = ('AB', 'BC', 'CA') if 'D' in phases else ('AN', 'BN', 'CN')
		targets = ['constant_power_' + terminal for terminal in terminals if terminal[0] in phases]
		if not targets:
			raise ValueError('The selected load must have at least one A, B or C phase.')
	else:
		raise ValueError('Select a load, pqload, triplex_node or triplex_load for EV charging.')

	# ZIP and weather-dependent demand would add to or overwrite the site peak.
	# Write real components after complex values to retain fixed reactive power.
	for key in list(load):
		if isinstance(load[key], dict):
			continue  # Embedded objects have their own properties.
		if _OTHER_DEMAND.fullmatch(key):
			del load[key]
		elif match := _POWER.fullmatch(key):
			real = match[1] + '_real'
			load.pop(real, None)
			load[real] = 0
	perPhase = watts / len(targets)
	for prop in targets:
		load[prop + '_real'] = perPhase


def _runReopt(modelDir, scenario):
	"""Accept only a new optimal result for the current site and charging profile."""
	with open(pJoin(modelDir, "Scenario_test_POST.json"), "w") as jsonFile:
		json.dump(scenario, jsonFile)
	# The Julia wrapper can return a solver error as text without updating results.
	for filename in ('results.json', 'REoptInputs.json'):
		Path(modelDir, filename).unlink(missing_ok=True)
	reopt_jl.run_reopt_jl(modelDir, "Scenario_test_POST.json", run_with_sysimage=False)
	try:
		with open(pJoin(modelDir, "results.json")) as resultFile:
			result = json.load(resultFile)
	except (FileNotFoundError, json.JSONDecodeError) as exc:
		raise RuntimeError("REopt did not return a new results.json for this EV scenario.") from exc
	if result.get("status") != "optimal":
		raise RuntimeError("Error: REopt results generated are invalid")
	return result


def _applySitePeak(tree, loadName, watts):
	"""Set the load in a snapshot and stop metered profiles from overriding it."""
	if not loadName:
		raise ValueError('Load Name must be specified.')
	name = loadName.strip("'\"")
	load = next((obj for obj in tree.values() if obj.get('name', '').strip("'\"") == name), None)
	if load is None:
		raise ValueError(f'No load named {loadName!r} in the selected feeder.')
	_setPeakLoad(load, watts)
	# GridLAB-D players write their first reading after the GLM is initialized.
	# Leave unrelated players (including voltage and fixed reactive power) in place.
	def writesDemand(obj):
		if obj.get('object', '').partition(':')[0] != 'player':
			return False
		prop = obj.get('property', '').strip("'\"")
		return _POWER.fullmatch(prop) or _OTHER_DEMAND.fullmatch(prop)

	siteRefs = {name}
	if ':' in load['object']:
		siteRefs.add(load['object'])
	for key, obj in list(tree.items()):
		if obj.get('parent', '').strip("'\"") in siteRefs and writesDemand(obj):
			del tree[key]
	for key, obj in list(load.items()):
		if isinstance(obj, dict) and writesDemand(obj):
			del load[key]
	return load['name']


def _openDssFlow(omd, directory):
	"""Solve a fixed-control snapshot, clearing fuse phases above their ampere limit.

	Each pass either opens at least one additional phase or returns the final solution.
	The input feeder and its initial protection states stay intact for other cases.
	"""
	tree = voltageDrop._gridlabNames(omd['tree'])
	phaseSnapshot.checkStatic(tree)
	while True:
		result, notes = voltageDrop.solveOpenDss({'tree': tree}, directory)
		if notes:
			raise ValueError(' '.join(notes) + ' Choose GridLAB-D for this feeder.')
		_, _, currents, _, states = result
		changed = False
		for key, obj in tree.items():
			if obj.get('object') != 'fuse':
				continue
			name = obj.get('name', f'fuse_{key}')
			limit = gldToDss._num(obj, 'current_limit', 'A')
			if limit <= 0:
				continue
			for phase, amps in zip('ABC', currents[name]):
				if amps > limit and states[name][phase] == 'GOOD':
					obj['phase_' + phase + '_status'] = 'BLOWN'
					changed = True
		if not changed:
			return result


def _feederPlot(path, directory, neato, useDss, site=None):
	"""Draw the map and report protective states from the same solved case."""
	display = dict(neatoLayout=neato, edgeCol='PercentOfRating', nodeCol='perUnitVoltage',
	               nodeLabs='Load' if site else None, loadLoc=site, customColormap=bool(site),
	               scaleMin=.9, scaleMax=1.1, rezSqIn=225)
	if not useDss:
		return voltageDrop.drawPlot(path, returnDeviceStates=True, workDir=directory, **display)
	with open(path) as source:
		omd = json.load(source)
	result = _openDssFlow(omd, directory)
	if site:
		display['loadLoc'] = site.strip('"\'')
	return voltageDrop.drawMap(voltageDrop._mapTree(omd), *result, **display), result[-1]


def work(modelDir, inputDict):
	''' Run the model in its directory. '''
	useDss = phaseSnapshot.useOpenDss(inputDict)
	outData = {'powerFlowEngine': inputDict.get('powerFlowEngine', 'GridLAB-D')}
	# Skip the copy with the EV load added that earlier runs saved in this folder.
	feeders = [x[:-4] for x in os.listdir(modelDir) if x.endswith('.omd') and x != EV_LOAD_FEEDER]
	feederName = inputDict.get('feederName1')
	if feederName not in feeders:
		if len(feeders) != 1:
			raise ValueError('Select a single input feeder for EV charging.')
		inputDict['feederName1'] = feederName = feeders[0]
	if inputDict.get("layoutAlgorithm", "geospatial") == "geospatial":
		neato = False
	else:
		neato = True
	# None check for batterySize
	if inputDict.get("batterySize", "None") == "None":
		batterySizeValue = None
	else:
		batterySizeValue = float(inputDict["batterySize"])
	# None check for chargeRate
	if inputDict.get("chargeRate", "None") == "None":
		chargeRateValue = None
	else:
		chargeRateValue = float(inputDict["chargeRate"])
	# None check for efficiency
	if inputDict.get("efficiency", "None") == "None":
		efficiencyValue = None
	else:
		efficiencyValue = float(inputDict["efficiency"])
	# None check for gasEfficiency
	if inputDict.get("gasEfficiency", "None") == "None":
		gasEfficiencyValue = None
	else:
		gasEfficiencyValue = float(inputDict["gasEfficiency"])
	# None check for numVehicles
	if inputDict.get("numVehicles", "None") == "None":
		numVehiclesValue = None
	else:
		numVehiclesValue = int(inputDict["numVehicles"])
	# None check for energyCost
	if inputDict.get("energyCost", "None") == "None":
		energyCostValue = None
	else:
		energyCostValue = float(inputDict["energyCost"])
	# None check for demandCost
	if inputDict.get("demandCost", "None") == "None":
		demandCostValue = None
	else:
		demandCostValue = float(inputDict["demandCost"])
	# None check for startHour
	if inputDict.get("startHour", "None") == "None":
		startHourValue = None
	else:
		startHourValue = int(inputDict["startHour"])
	# None check for endHour
	if inputDict.get("endHour", "None") == "None":
		endHourValue = None
	else:
		endHourValue = int(inputDict["endHour"])
	# None check for chargeLimit
	if inputDict.get("chargeLimit", "None") == "None":
		chargeLimitValue = None
	else:
		chargeLimitValue = float(inputDict["chargeLimit"])
	# None check for minCharge
	if inputDict.get("minCharge", "None") == "None":
		minChargeValue = None
	else:
		minChargeValue = float(inputDict["minCharge"])/100
	# None check for maxCharge
	if inputDict.get("maxCharge", "None") == "None":
		maxChargeValue = None
	else:
		maxChargeValue = float(inputDict["maxCharge"])/100
	# None check for gasCost
	if inputDict.get("gasCost", "None") == "None":
		gasCostValue = None
	else:
		gasCostValue = float(inputDict["gasCost"])
	# None check for workload
	if inputDict.get("workload", "None") == "None":
		workloadValue = None
	else:
		workloadValue = float(inputDict["workload"])
	# None check for loadName
	if inputDict.get("loadName", "None") == "None":
		loadNameValue = None
	else:
		loadNameValue = inputDict["loadName"]
	# None check for latitude
	if inputDict.get("latitude", "None") == "None":
		latitudeValue = None
	else:
		latitudeValue = float(inputDict["latitude"])
	# None check for longitude
	if inputDict.get("longitude", "None") == "None":
		longitudeValue = None
	else:
		longitudeValue = float(inputDict["longitude"])
	# None check for year
	if inputDict.get("year", "None") == "None":
		yearValue = None
	else:
		yearValue = int(inputDict["year"])

	loadShapeValue = _buildingLoad(inputText(modelDir, inputDict, 'loadShapeDataFileName'))
	if not efficiencyValue or not gasEfficiencyValue or min(efficiencyValue, gasEfficiencyValue) <= 0:
		raise ValueError('EV and gasoline vehicle efficiencies must be positive.')

	# calculate and display EV Charging Demand image
	# carpet plot image of 8760 load shapes
	uncontrolled, controlled = _chargingProfiles(numVehiclesValue, chargeRateValue, batterySizeValue,
		startHourValue, endHourValue, chargeLimitValue, minChargeValue, maxChargeValue)
	_, demandImg, carpetPlotImg, hourlyConValue, combinedLoadShapeValue = _plotCharging(
		modelDir, loadShapeValue, uncontrolled, controlled)
	# Hold the building demand constant within each input hour. Keep coincident minute peaks for the feeder
	# snapshots and hourly averages for energy and the REopt tariff.
	chargingPeaks = controlled.sum(axis=0).reshape(24, 60).max(axis=1)
	peakAboveHourly = chargingPeaks - hourlyConValue
	def feederPeak(gridHourly):
		return float(max(load + peakAboveHourly[i % 24] for i, load in enumerate(gridHourly)))
	maxLoadValue = feederPeak(combinedLoadShapeValue)
	outData['feederPeakKW'] = maxLoadValue
	outData['hourlyChargingPeakKW'] = chargingPeaks.tolist()
	outData['hourlyChargingKW'] = hourlyConValue
	outData['dailyChargingKWh'] = sum(hourlyConValue)
	demandImg.savefig(pJoin(modelDir, "evChargingDemand.png"))
	with open(pJoin(modelDir, "evChargingDemand.png"),"rb") as evFile:
		outData["evChargingDemand"] = base64.standard_b64encode(evFile.read()).decode('ascii')
	carpetPlotImg.savefig(pJoin(modelDir, "carpetPlot.png"))
	with open(pJoin(modelDir, "carpetPlot.png"),"rb") as cpFile:
		outData["carpetPlot"] = base64.standard_b64encode(cpFile.read()).decode('ascii')
	# run and display fuel cost calculation
	fuelCostHtml = fuelCostCalc(
		numVehicles=numVehiclesValue,
		batterySize=batterySizeValue,
		efficiency=efficiencyValue,
		energyCost=energyCostValue,
		gasEfficiency=gasEfficiencyValue,
		gasCost=gasCostValue,
		workload=workloadValue)
	with open(pJoin(modelDir, "fuelCostCalc.html"), "w") as fuelFile:
		fuelFile.write(fuelCostHtml)
	outData["fuelCostCalcHtml"] = fuelCostHtml

	# run and display voltage drop image and protective device status table
	voltPlotChart, baseStates = _feederPlot(pJoin(modelDir, feederName + ".omd"), modelDir, neato, useDss)
	voltPlotChart.savefig(pJoin(modelDir, "output.png"))
	plt.close(voltPlotChart)
	with open(pJoin(modelDir, "output.png"), "rb") as inFile:
		outData["voltageDrop"] = base64.standard_b64encode(inFile.read()).decode('ascii')
	protDevTable = voltageDrop.drawTable(pJoin(modelDir, feederName + ".omd"), baseStates)
	with open(pJoin(modelDir, "statusTable.html"), "w") as tabFile:
		tabFile.write(protDevTable)
	outData['protDevTableHtml'] = protDevTable

	def voltplot_protdev(max_value, load_name):
		with open(pJoin(modelDir, feederName + ".omd")) as source:
			snapshot = json.load(source)
		site = _applySitePeak(snapshot['tree'], load_name, max_value * 1000)
		path = pJoin(modelDir, EV_LOAD_FEEDER)
		with open(path, "w") as dest:
			json.dump(snapshot, dest)
		chart, final = _feederPlot(path, modelDir, neato, useDss, site)
		return chart, voltageDrop.drawTable(path, final)

	# run and display voltage drop image and protective device status table with updated glm where the node with the specified load name is changed to the max value
	loadVoltPlotChart, loadProtDevTable = voltplot_protdev(max_value=maxLoadValue, load_name=loadNameValue)
	loadVoltPlotChart.savefig(pJoin(modelDir, "loadVoltPlot.png"))
	plt.close(loadVoltPlotChart)
	with open(pJoin(modelDir, "loadStatusTable.html"), "w") as tabFile:
		tabFile.write(loadProtDevTable)
	outData['loadProtDevTableHtml'] = loadProtDevTable
	with open(pJoin(modelDir, "loadVoltPlot.png"), "rb") as inFile:
		outData["loadVoltageDrop"] = base64.standard_b64encode(inFile.read()).decode('ascii')
	# Create the input JSON file for REopt
	scenario = {
		"Site": {
			"latitude": latitudeValue,
			"longitude": longitudeValue,
		},
		"ElectricLoad": {
			"loads_kw": combinedLoadShapeValue,		# 8760 value list
			"year": yearValue 										# MUST BE THE CORRECT YEAR CORRELATING TO loads_kw!!
		},
		"ElectricTariff": {
			"urdb_rate_name": "custom",
			"blended_annual_energy_rate": energyCostValue,  # "blended_annual_rates_us_dollars_per_kwh" $/kWh.
			"blended_annual_demand_rate": demandCostValue  # "blended_annual_demand_charges_us_dollars_per_kw" $/kW/month
		}
	}
	REopt_output = _runReopt(modelDir, scenario)

	# find the values for energy cost with and without microgrid
	# REopt_ev_energy_cost = REopt_output["outputs"]["Scenario"]["Site"]["ElectricTariff"]["year_one_bill_bau_us_dollars"] # 2026-03 commented
	# REopt_opt_energy_cost =	REopt_output["outputs"]["Scenario"]["Site"]["ElectricTariff"]["year_one_bill_us_dollars"]
	REopt_ev_energy_cost = REopt_output["ElectricTariff"]["year_one_bill_before_tax_bau"]
	REopt_opt_energy_cost = REopt_output["ElectricTariff"]["year_one_bill_before_tax"]
	# REopt_ev_energy_cost = 100000
	# REopt_opt_energy_cost =	90000

	# Apply the same monthly peak tariff on both sides of the EV comparison.
	peaks = _monthlyPeaks(loadShapeValue, yearValue)
	baselineCost = sum(peaks) * demandCostValue + sum(loadShapeValue) * energyCostValue
	outData['monthlyBasePeaksKW'] = peaks
	outData['annualCosts'] = {'baseline': baselineCost, 'withEVs': REopt_ev_energy_cost,
		'optimized': REopt_opt_energy_cost, 'evIncrement': REopt_ev_energy_cost - baselineCost}
	energyCostHtml = energyCostCalc(outData['annualCosts'])
	with open(pJoin(modelDir, "energyCostCalc.html"), "w") as energyFile:
		energyFile.write(energyCostHtml)
	outData["energyCostCalcHtml"] = energyCostHtml

	# get REopt's optimized load shape value list
	# REoptLoadShape = REopt_output["outputs"]["Scenario"]["Site"]["LoadProfile"]["year_one_electric_load_series_kw"]
	# REoptLoadShape = REopt_output["outputs"]["Scenario"]["Site"]["ElectricTariff"]["year_one_to_load_series_kw"] - 2026-03 commented
	REoptLoadShape = REopt_output["ElectricUtility"]["electric_to_load_series_kw"]
	
	# Create the maxLoadShape image and REopt carpet plot
	maxLoadShapeImg, REoptCarpetPlotImg = plotMaxLoadShape(
		loadShape=loadShapeValue,
		combined_load=combinedLoadShapeValue,
		hourly_con=hourlyConValue,
		REopt_load=REoptLoadShape)
	maxLoadShapeImg.savefig(pJoin(modelDir, "maxLoadShape.png"))
	with open(pJoin(modelDir, "maxLoadShape.png"), "rb") as evFile:
		outData["maxLoadShape"] = base64.standard_b64encode(evFile.read()).decode('ascii')
	REoptCarpetPlotImg.savefig(pJoin(modelDir, "REoptCarpetPlot.png"))
	with open(pJoin(modelDir, "REoptCarpetPlot.png"), "rb") as cpFile:
		outData["REoptCarpetPlot"] = base64.standard_b64encode(cpFile.read()).decode('ascii')
	# Create 3rd powerflow run with maximum load from new ReOpt output load shape
	REoptVoltPlotChart, REoptProtDevTable = voltplot_protdev(max_value=feederPeak(REoptLoadShape), load_name=loadNameValue)
	REoptVoltPlotChart.savefig(pJoin(modelDir, "REoptVoltPlot.png"))
	plt.close(REoptVoltPlotChart)
	with open(pJoin(modelDir, "REoptStatusTable.html"), "w") as tabFile:
		tabFile.write(REoptProtDevTable)
	outData['REoptProtDevTableHtml'] = REoptProtDevTable
	with open(pJoin(modelDir, "REoptVoltPlot.png"), "rb") as inFile:
		outData["REoptVoltageDrop"] = base64.standard_b64encode(inFile.read()).decode('ascii')
	return outData


def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	fName = "springfield-il-200-employee-office-2001.csv"
	defaultInputs = {
		"feederName1": "Olin Barre Fault",
		"powerFlowEngine": "GridLAB-D",
		"modelType": modelName,
		"runTime": "",
		"layoutAlgorithm": "geospatial",
		"batterySize": "50",
		"chargeRate": "40",
		"efficiency": "0.5",
		"gasEfficiency": "8",
		"numVehicles": "50",
		"energyCost": "0.12",
		"startHour": "8",
		"endHour": "10",
		"chargeLimit": "150",
		"minCharge": "10",
		"maxCharge": "50",
		"gasCost": "2.70",
		"workload": "40",
		"loadShapeDataFileName": "input_loadShape.csv",
		"fileName": fName,
		"loadName": "62474211556",
		"rezSqIn": "400",
		"simTime": '2000-01-01 0:00:00',
		"latitude": '39.7817',
		"longitude": '-89.6501',
		"year": '2001',
		"demandCost": '0.1'
	}
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs, files={"loadShapeDataFileName": 'loads/springfield-il-200-employee-office-2001.csv'})
	try:
		shutil.copyfile(pJoin(__neoMetaModel__._omfDir, "static", "publicFeeders", defaultInputs["feederName1"]+'.omd'), pJoin(modelDir, defaultInputs["feederName1"]+'.omd'))
	except:
		return False
	return creationCode


def _testingPlot():
	"""
	Internal helper for ev interconnection testing plot processing.
	"""
	PREFIX = omf.omfDir + '/scratch/CIGAR/'
	# FNAME = 'test_base_R4-25.00-1.glm_CLEAN.glm'
	# FNAME = 'test_Exercise_4_2_1.glm'
	# FNAME = 'test_ieee37node.glm'
	FNAME = 'test_ieee37nodeFaultTester.glm'
	# FNAME = 'test_ieee123nodeBetter.glm'
	# FNAME = 'test_large-R5-35.00-1.glm_CLEAN.glm'
	# FNAME = 'test_medium-R4-12.47-1.glm_CLEAN.glm'
	# FNAME = 'test_smsSingle.glm'
	# Hack: Agg backend doesn't work for interactivity. Switch to something we can use:
	# plt.switch_backend('MacOSX')
	chart = drawPlotFault(PREFIX + FNAME, neatoLayout=True, edgeCol="Current", nodeCol=None, nodeLabs="Name", edgeLabs=None, faultLoc="node713-704", faultType="TLG", customColormap=False, scaleMin=None, scaleMax=None, rezSqIn=225, simTime='2000-01-01 0:00:00')
	chart.savefig(PREFIX + "YO_WHATS_GOING_ON.png")
	# plt.show()


def _buildingLoad(csvText):
	"""Read site consumption. This scenario has no generating assets or export tariff."""
	load = []
	for number, row in enumerate(csv.reader(csvText.splitlines()), 1):
		try:
			kw = float(row[0])
		except (IndexError, ValueError) as exc:
			raise ValueError(f'Hourly Load Shape row {number} needs a number in the first column, with no header.') from exc
		if not np.isfinite(kw) or kw < 0:
			raise ValueError(f'Hourly Load Shape row {number} needs finite, nonnegative building demand in kW. This model does not price exports.')
		load.append(kw)
	if len(load) != 8760:
		raise ValueError('Hourly Load Shape needs 8,760 hourly kW values. Omit December 31 in leap years.')
	return load


def _monthlyPeaks(load, year):
	"""Use the first 8,760 hours of the selected year, as in the REopt input."""
	peaks = []
	start = 0
	for month in range(1, 13):
		end = start + calendar.monthrange(year, month)[1] * 24
		peaks.append(max(load[start:end]))
		start = end
	return peaks


def _carpetPlot(base, hourly, peak):
	"""Plot day one through day 365. Matplotlib subplot numbers start at one."""
	fig = plt.figure()
	for day in range(365):
		ax = fig.add_subplot(31, 12, day + 1)
		ax.set_axis_off()
		ax.set_ylim(0, max(peak, 1))
		ax.stackplot(range(24), base[day * 24:(day + 1) * 24], hourly)
		if day < 12:
			ax.set_title(day + 1)
		if day % 12 == 0:
			ax.text(-5, 0.1, str(1 + day // 12), horizontalalignment='left', verticalalignment='center')
	plt.close(fig)
	return fig


def plotMaxLoadShape(loadShape=None, combined_load=None, hourly_con=None, REopt_load=None):
	"""Compare both profiles on the day of the combined peak."""
	peak = max(combined_load)
	day = combined_load.index(peak) // 24
	window = slice(day * 24, (day + 1) * 24)
	fig, ax = plt.subplots()
	ax.stackplot(range(24), loadShape[window], hourly_con, labels=['Building', 'EV charging'])
	ax.plot(REopt_load[window], color='black', linestyle='dotted', label='Grid supply (REopt)')
	ax.set(title=f'Maximum Daily Load Shape (day {day + 1})', ylabel='Demand (kW)', xlabel='Hour of day')
	ax.legend()
	plt.close(fig)
	base = [load - hourly_con[i % 24] for i, load in enumerate(REopt_load)]
	return fig, _carpetPlot(base, hourly_con, max(peak, max(REopt_load)))


def _chargingProfiles(numVehicles, chargeRate, batterySize, startHour, endHour, chargeLimit, minCharge, maxCharge):
	"""Return uncontrolled and controlled kW by clock minute for a repeating day."""
	if numVehicles is None or numVehicles < 1:
		raise ValueError('Enter at least one vehicle.')
	if any(v is None or not np.isfinite(v) or v <= 0 for v in (chargeRate, batterySize, chargeLimit)):
		raise ValueError('Charge rate, battery size and charge limit must be positive and finite.')
	if not 0 <= minCharge <= maxCharge <= 1:
		raise ValueError('Arrival charge percentages must be ordered and between 0 and 100.')
	if not (0 <= startHour <= 23 and 0 <= endHour <= 23):
		raise ValueError('Arrival hours must be between 0 and 23.')

	minutes = 24 * 60
	if endHour < startHour:
		endHour += 24
	arrivals = np.array([randint(startHour * 60, endHour * 60) for _ in range(numVehicles)])
	# Store energy in kW-minutes to deliver the exact fractional last minute.
	remaining = np.array([(1 - uniform(minCharge, maxCharge)) * batterySize * 60 for _ in arrivals])
	if remaining.sum() > chargeLimit * minutes + 1e-8 or remaining.max() > chargeRate * minutes + 1e-8:
		raise ValueError('The daily charge exceeds 24 hours of site or vehicle charging capacity.')

	uncontrolled = np.zeros(minutes)
	for arrival, energy in zip(arrivals, remaining):
		elapsed = (np.arange(minutes) - arrival) % minutes
		uncontrolled += np.clip(energy - elapsed * chargeRate, 0, chargeRate)

	controlled = np.zeros((numVehicles, minutes))
	# Proportionally share the available site power. If a session crosses midnight,
	# reserve any power already assigned to that clock minute in the repeating profile.
	for minute in range(min(arrivals), max(arrivals) + minutes):
		if remaining.max() < 1e-8:
			break
		if np.any((minute - arrivals >= minutes) & (remaining > 1e-8)):
			break
		slot = minute % minutes
		available = max(0, chargeLimit - controlled[:, slot].sum())
		request = np.where(arrivals <= minute, np.minimum(remaining, chargeRate), 0)
		total = request.sum()
		if total > available:
			request *= available / total
		controlled[:, slot] += request
		remaining -= request
	if remaining.max() > 1e-8:
		raise ValueError('Charging cannot finish before the next daily arrival under proportional sharing. Increase the charge limit or charge rate.')
	return uncontrolled, controlled


def plotEVShape(modelDir, numVehicles=None, chargeRate=None, batterySize=None, startHour=None, endHour=None, chargeLimit=None, minCharge=None, maxCharge=None, loadShape=None, rezSqIn=None):
	"""Plot one repeated day and export building plus EV demand in hourly kW."""
	uncontrolled, controlled = _chargingProfiles(numVehicles, chargeRate, batterySize,
		startHour, endHour, chargeLimit, minCharge, maxCharge)
	return _plotCharging(modelDir, loadShape, uncontrolled, controlled)


def _plotCharging(modelDir, loadShape, uncontrolled, controlled):
	total = controlled.sum(axis=0)
	hours = np.arange(len(total)) / 60
	fig, ax = plt.subplots()
	ax.stackplot(hours, controlled)
	ax.plot(hours, uncontrolled, color='black', label='Total (uncontrolled)')
	ax.plot(hours, total, color='black', linestyle='dotted', label='Total (controlled)')
	ax.set(title='EV Charging Demand', ylabel='Demand (kW)', xlabel='Hour of day', xlim=(0, 24), xticks=range(0, 25, 2))
	ax.legend()
	plt.close(fig)

	hourly = total.reshape(24, 60).mean(axis=1).tolist()
	combined = [load + hourly[i % 24] for i, load in enumerate(loadShape)]
	with open(pJoin(modelDir, 'output - evInterconnection combined load shapes.csv'), 'w') as outFile:
		for row in combined:
			outFile.write(str(row) + '\n')
	peak = max(combined)
	return peak, fig, _carpetPlot(loadShape, hourly, peak), hourly, combined


def fuelCostCalc(numVehicles=None, batterySize=None, efficiency=None, energyCost=None, gasEfficiency=None, gasCost=None, workload=None):
	"""Compare the cost of equal daily mileage for both fleets."""
	gallons = workload / gasEfficiency
	kWh = workload / efficiency
	gas = gallons * gasCost
	electric = kWh * energyCost
	return f"""
		<p>Daily driving estimate for {numVehicles} vehicles at {workload:g} miles each. The electricity bill below uses the simulated charging schedule.</p>
		<table>
			<tr><th>Daily comparison</th><th>Per vehicle</th><th>Fleet total</th></tr>
			<tr><td>Gasoline (gal)</td><td>{gallons:,.2f}</td><td>{numVehicles * gallons:,.2f}</td></tr>
			<tr><td>Electricity (kWh)</td><td>{kWh:,.2f}</td><td>{numVehicles * kWh:,.2f}</td></tr>
			<tr><td>Gasoline cost</td><td>${gas:,.2f}</td><td>${numVehicles * gas:,.2f}</td></tr>
			<tr><td>Electricity cost</td><td>${electric:,.2f}</td><td>${numVehicles * electric:,.2f}</td></tr>
			<tr><td>Fuel savings</td><td>${gas - electric:,.2f}</td><td>${numVehicles * (gas - electric):,.2f}</td></tr>
		</table>"""


def energyCostCalc(costs):
	"""Show comparable annual bills for the uploaded site and the simulated fleet."""
	return f"""
		<table>
			<tr><th>Annual electricity bill</th><th>Before tax</th></tr>
			<tr><td>Building only</td><td>${costs['baseline']:,.2f}</td></tr>
			<tr><td>Building with EVs</td><td>${costs['withEVs']:,.2f}</td></tr>
			<tr><td>Incremental EV cost</td><td>${costs['evIncrement']:,.2f}</td></tr>
			<tr><td>Building with EVs (REopt optimized)</td><td>${costs['optimized']:,.2f}</td></tr>
		</table>"""


@neoMetaModel_test_setup
def _tests():
	''' Run the default inputs with REopt replaced by the result it gives this scenario, which has no technologies: the grid serves
	the whole load. REopt needs Julia and calls NLR's Cambium API, and the suite already runs one long REopt test, microgridDesign's.
	Then check that every day of the combined load adds the same charging profile, which gives the fleet the charge its vehicles
	need and is held under the Charge Limit, and that both power flows with EVs put the site's peak on the Load Name object. '''
	modelLoc = pJoin(__neoMetaModel__._omfDir,"data","Model","admin","Automated Testing of " + modelName)
	# Blow away old test results if necessary.
	shutil.rmtree(modelLoc, ignore_errors=True)
	# Create New.
	new(modelLoc)
	with open(pJoin(modelLoc, "allInputData.json")) as f:
		inputs = json.load(f)
	def reoptWithoutTechnologies(path, inputFile, **kwargs):
		import pandas as pd
		with open(pJoin(path, inputFile)) as f:
			scenario = json.load(f)
		loads, tariff = scenario["ElectricLoad"]["loads_kw"], scenario["ElectricTariff"]
		monthlyPeaks = pd.Series(loads, pd.date_range(str(scenario["ElectricLoad"]["year"]), periods=len(loads), freq="h")).resample("MS").max()
		bill = sum(loads) * tariff["blended_annual_energy_rate"] + monthlyPeaks.sum() * tariff["blended_annual_demand_rate"]
		with open(pJoin(path, "results.json"), "w") as f:
			json.dump({"status": "optimal", "ElectricTariff": {"year_one_bill_before_tax_bau": bill, "year_one_bill_before_tax": bill},
				"ElectricUtility": {"electric_to_load_series_kw": loads}}, f)
	# Record the Load Name object's power in the feeder of each power flow, since the last one overwrites the feeder with EVs.
	loadPowers, drawPlot = [], voltageDrop.drawPlot
	def recordLoadPower(path, **kwargs):
		with open(path) as f:
			loadPowers.append(next(ob for ob in json.load(f)["tree"].values() if ob.get("name") == inputs["loadName"]).get("power_12_real"))
		return drawPlot(path, **kwargs)
	# Show the inputs, run, and show the outputs.
	__neoMetaModel__.renderAndShow(modelLoc)
	from unittest.mock import patch
	with patch.object(reopt_jl, "run_reopt_jl", side_effect=reoptWithoutTechnologies), patch.object(voltageDrop, "drawPlot", side_effect=recordLoadPower):
		__neoMetaModel__.runForeground(modelLoc)
	__neoMetaModel__.renderAndShow(modelLoc)
	base = [float(x) for x in inputText(modelLoc, inputs, "loadShapeDataFileName").split()]
	with open(pJoin(modelLoc, "output - evInterconnection combined load shapes.csv")) as f:
		combined = [float(x) for x in f]
	charging = [c - b for c, b in zip(combined, base)]
	assert len(combined) == 8760 and all(abs(x - charging[i % 24]) < 1e-6 for i, x in enumerate(charging)), "Every day adds the same charging profile."
	# Each vehicle arrives with between the Minimum and Maximum Necessary Charge and charges to full, including any partial last minute.
	vehicles, battery = int(inputs["numVehicles"]), float(inputs["batterySize"])
	least = vehicles * battery * (1 - float(inputs["maxCharge"]) / 100)
	most = vehicles * battery * (1 - float(inputs["minCharge"]) / 100)
	assert least <= sum(charging[:24]) <= most, "The fleet gets the charge its vehicles need."
	assert 0 < max(charging) < float(inputs["chargeLimit"]) + 1e-6, "Charging is held under the Charge Limit."
	# The flow without EVs comes first. REopt's grid series is the combined load here, so the second and third flows match.
	with open(pJoin(modelLoc, "allOutputData.json")) as f:
		outData = json.load(f)
	peak = max(load + outData['hourlyChargingPeakKW'][i % 24] for i, load in enumerate(base))
	assert len(loadPowers) == 3 and np.allclose(loadPowers[1:], peak * 1000), "Both power flows with EVs put the site's minute peak on the Load Name object."

if __name__ == '__main__':
	_tests()
	# _testingPlot()
