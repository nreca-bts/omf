"""
This model calculates the expected costs for a consumer who buys solar in one of 3
different ways: through a PPA with a 3rd party, through a community solar project, or by
buying a rooftop system.
"""

# Python Imports
from pathlib import Path
import math
import shutil, datetime
from os.path import join as pJoin

# OMF Imports
from omf.solvers import weather
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers import pysam

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = "The solarConsumer model calculates the expected costs for a consumer who buys solar in one of 3 different ways: through a PPA with a 3rd party, a community solar project, or buying a rooftop system."
hidden = False

def work(modelDir, inputDict):
	''' Run the model in its directory. '''

	# Older runs saved the parsed demand list in place of the editable CSV field.
	demand = inputDict["monthlyDemand"]
	if isinstance(demand, list):
		demand = inputDict["monthlyDemand"] = ",".join(map(str, demand))
	monthly = [float(x) for x in demand.split(",")]
	if len(monthly) != 12 or not all(math.isfinite(x) and x >= 0 for x in monthly) or not sum(monthly):
		raise ValueError("Enter twelve nonnegative monthly demands with positive annual consumption.")
	years = float(inputDict["years"])
	if not years.is_integer() or not 1 <= years <= 100:
		raise ValueError("Projected system life must be 1 to 100 whole years.")
	if not 0 <= float(inputDict["greenFuelMix"]) <= 100:
		raise ValueError("Renewables in the G&T fuel mix must be between 0 and 100 percent.")
	lat, long = float(inputDict["latitude"]), float(inputDict["longitude"])
	design = dict(inputDict, systemSize=inputDict["SystemSize"], tilt=45, azimuth=180,
		trackingMode=0, losses=15.53)
	sys_design = pysam._pysam_sysDesignSetup(design, lat, long)
	response = weather.nlr_get_nsrdb_data(data_set="goes_tmy", longitude=long, latitude=lat,
		year="tmy", api_key=pysam.NLR_KEY, attributes=['dni,dhi,ghi,wind_speed,air_temperature'],
		filename=Path(modelDir, "output_tmy_data.csv"))
	if response.status_code != 200:
		raise RuntimeError("solarConsumer.py: API request failed")
	_, results_df = pysam.run_pvwatts(modelDir, sys_design=sys_design, dataFile="output_tmy_data.csv", hourly_tmy=True)
	if len(results_df) != 8760:
		raise ValueError("PVWatts must return a full typical year of hourly AC output.")

	# The 8,760-hour TMY uses a non-leap calendar for both reporting and billing.
	stamps = [datetime.datetime(2013, 1, 1) + datetime.timedelta(hours=i) for i in range(8760)]
	outData = {
		'lat': lat, 'lon': long, 'climate': pysam.pvwatts_climate(results_df),
		'timeStamps': [t.strftime('%Y-%m-%d %H:%M:%S UTC') for t in stamps],
		'pythonTimeStamps': stamps, 'powerOutputAc': results_df['ac'].tolist(),
	}
	tjCode(dict(inputDict, monthlyDemand=monthly), outData)
	del outData["pythonTimeStamps"]
	# Stdout/stderr.
	outData["stdout"] = "Success"
	outData["stderr"] = ""
	return outData

def tjCode(inputs, outData):
	# Make inputs the right types.
	"""
	Perform tj code processing for the solar consumer model.
	"""
	for k in inputs.keys():
		try:
			inputs[k] = float(inputs[k])
		except (ValueError, TypeError):
			pass
	inputs['years'] = int(inputs['years'])
	if isinstance(inputs['monthlyDemand'], str):
		inputs['monthlyDemand'] = [float(x) for x in inputs['monthlyDemand'].split(',')]
	# Associate solar output with time
	monthlySolarOutput = list(zip(outData["powerOutputAc"],outData["pythonTimeStamps"]))
	outData["monthlySolarGen"] = []
	for y in range(1,13):
		monthSum = sum([x[0] for x in monthlySolarOutput if x[1].month == y])
		#convert to kWh
		monthSum = monthSum / 1000
		outData["monthlySolarGen"].append(monthSum)
	# Keep first-year output for the report. Apply degradation only to later bills.
	solarServingDemand = 0.0
	monthlyBillsBaseCase, monthlyBillsComS, monthlyBillsRoof, monthlyBills3rdParty = [], [], [], []

	def gridBill(rate, demand, generation):
		if inputs['meteringType'] == 'netEnergyMetering':
			return rate * (demand - generation)
		if inputs['meteringType'] == 'production':
			return rate * demand - inputs['valueOfSolarRate'] * generation
		if inputs['meteringType'] == 'excessEnergyMetering':
			net = demand - generation
			return rate * max(0, net) - inputs['valueOfSolarRate'] * max(0, -net)
		raise ValueError("Select a supported metering type.")

	for year in range(inputs['years']):
		retail = inputs['retailCost'] * (1 + inputs['rateIncrease'] / 100) ** year
		community = inputs['comRate'] * (1 + inputs['comRateIncrease'] / 100) ** year
		ppa = inputs['ThirdPartyRate'] * (1 + inputs['ThirdPartyRateIncrease'] / 100) ** year
		for demand, initial in zip(inputs['monthlyDemand'], outData['monthlySolarGen']):
			pv = initial * 0.995 ** year
			solarServingDemand += min(demand, pv)
			monthlyBillsBaseCase.append(retail * demand)
			utilityBill = gridBill(retail, demand, pv)
			monthlyBillsComS.append(utilityBill + community * pv + inputs["comMonthlyCharge"])
			roof = utilityBill + inputs["utilitySolarMonthlyCharge"]
			monthlyBillsRoof.append(roof)
			monthlyBills3rdParty.append(roof + ppa * pv)

	# Interpolate only the remaining upfront balance in the recovery month.
	def payback(bills, upfront):
		balance = upfront
		for i, (base, bill) in enumerate(zip(monthlyBillsBaseCase, bills)):
			# Equal rates can give slightly different totals when grid and solar
			# purchases are billed separately. Ignore only floating-point noise.
			if math.isclose(base, bill, rel_tol=1e-12, abs_tol=1e-9):
				continue
			savings = base - bill
			if savings > 0 and math.isclose(savings, balance, rel_tol=1e-12, abs_tol=1e-9):
				return (i + 1) / 12
			if savings > 0 and savings >= balance:
				return (i + balance / savings) / 12
			balance -= savings
		return None

	outData["sppComS"] = payback(monthlyBillsComS, inputs["comUpfrontCosts"])
	outData["spp3rdParty"] = payback(monthlyBills3rdParty, 0)
	outData["sppRoof"] = payback(monthlyBillsRoof, inputs["roofUpfrontCosts"])
	# Add upfront costs to the first month.
	monthlyBillsComS[0]+= inputs["comUpfrontCosts"]
	monthlyBillsRoof[0]+= inputs["roofUpfrontCosts"]
	# Average monthly bill calculation:
	outData["avgMonthlyBillBaseCase"] = sum(monthlyBillsBaseCase)/len(monthlyBillsBaseCase)
	outData["avgMonthlyBillComS"] = sum(monthlyBillsComS)/len(monthlyBillsComS)
	outData["avgMonthlyBillRoof"] = sum(monthlyBillsRoof)/len(monthlyBillsRoof)
	outData["avgMonthlyBill3rdParty"] = sum(monthlyBills3rdParty)/len(monthlyBills3rdParty)
	# Total energy cost calculation:
	outData["totalCostBaseCase"] = sum(monthlyBillsBaseCase)
	outData["totalCostComS"] = sum(monthlyBillsComS)
	outData["totalCostRoof"] = sum(monthlyBillsRoof)
	outData["totalCost3rdParty"] = sum(monthlyBills3rdParty)
	#Cost per kWh
	outData["kWhCostBaseCase"]=outData["totalCostBaseCase"]/sum(inputs["monthlyDemand"]*inputs["years"])
	outData["kWhCostComS"]=outData["totalCostComS"]/sum(inputs["monthlyDemand"]*inputs["years"])
	outData["kWhCost3rdParty"]=outData["totalCost3rdParty"]/sum(inputs["monthlyDemand"]*inputs["years"])
	outData["kWhCostRoof"]=outData["totalCostRoof"]/sum(inputs["monthlyDemand"]*inputs["years"])
	# Total Savings Money saved compared to base case:
	outData["totalSavedByComS"] = outData["totalCostBaseCase"] - outData["totalCostComS"]
	outData["totalSavedBy3rdParty"] = outData["totalCostBaseCase"] - outData["totalCost3rdParty"]
	outData["totalSavedByRoof"] = outData["totalCostBaseCase"] - outData["totalCostRoof"]
	#Lists of cumulative Costs
	outData['cumulativeBaseCase'] = cumulativeBaseCase = [sum(monthlyBillsBaseCase[0:i+1]) for i,d in enumerate(monthlyBillsBaseCase)]
	outData['cumulativeComS'] = cumulativeComS = [sum(monthlyBillsComS[0:i+1]) for i,d in enumerate(monthlyBillsComS)]
	outData['cumulative3rdParty'] = cumulative3rdParty = [sum(monthlyBills3rdParty[0:i+1]) for i,d in enumerate(monthlyBills3rdParty)]
	outData['cumulativeRoof'] = cumulativeRoof = [sum(monthlyBillsRoof[0:i+1]) for i,d in enumerate(monthlyBillsRoof)]
	# A monthly surplus earns a bill credit but cannot serve another month's demand.
	sumDemand = sum(inputs["monthlyDemand"])*inputs['years']
	solarShare = solarServingDemand / sumDemand
	outData["greenElectrons"] = 100 * solarShare + inputs["greenFuelMix"] * (1 - solarShare)

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultInputs = {
		'modelType':modelName,
		"latitude": "33.2164",
		"longitude": "-97.1292",
		'SystemSize': 9,
		'meteringType': 'netEnergyMetering',
		'years':25,
		'retailCost':0.11,
		'valueOfSolarRate':.07,
		'monthlyDemand':'3000,3000,3000,3000,3000,3000,3000,3000,3000,3000,3000,3000',
		'rateIncrease':2.5,
		'roofUpfrontCosts':17500,
		'utilitySolarMonthlyCharge':0,
		'ThirdPartyRate':0.09,
		'ThirdPartyRateIncrease':3.5,
		'comUpfrontCosts':10000,
		'comMonthlyCharge':10,
		'comRate':0,
		'comRateIncrease':0,
		'greenFuelMix':12
	}
	return __neoMetaModel__.new(modelDir, defaultInputs)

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
	from unittest.mock import patch
	with patch.object(weather, 'nlr_get_nsrdb_data', side_effect=weather._write_nsrdb_test_response):
		__neoMetaModel__.runForeground(modelLoc)
	# Show the output.
	__neoMetaModel__.renderAndShow(modelLoc)

if __name__ == '__main__':
	_tests()
