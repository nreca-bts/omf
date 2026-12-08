"""
The Solar Financial model gives users the expected financial output of a PV system based
on its costs and the amount energy it will likely produce. The model uses pvWatts, an
NLR model, to calculate how much energy the solar system will produce and the user’s
assumptions about the price of installing and maintaining the array. Its Utility-Scale
Financing mode, which replaces the solarSunda model, is a port of NRECA's SUNDA Solar
Costing and Financing Screening Tool: it estimates what a utility-scale plant costs to
build and compares its levelized cost of energy under a direct loan, NCREBs financing, a
lease buyback, a tax equity flip and a PPA.
"""

import json, shutil, math, datetime as dt
from os.path import join as pJoin
from numpy_financial import irr, npv, pmt, ipmt
from openpyxl import Workbook
from pathlib import Path
import numpy as np
from math import prod

# OMF imports
from omf import weather
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers import pysam

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = "The solarFinancial model gives users the expected financial output of a PV system based on its costs and the amount energy it will likely produce, or a utility-scale plant's cost and levelized cost of energy under several financing structures."
hidden = False

def work(modelDir, inputDict):
	''' Run the model in its directory. The sunda mode runs _sunda instead. '''
	# Saved solarSunda models, an alias of this model, have no mode and run the utility-scale financing analysis.
	if inputDict.get('mode', 'sunda' if inputDict['modelType'] == 'solarSunda' else 'cashFlow') == 'sunda':
		return _sunda(modelDir, inputDict)
	derates = [
    float(inputDict.get("pvModuleDerate", 100)) / 100,
    float(inputDict.get("mismatch", 98)) / 100,
    float(inputDict.get("diodes", 99.5)) / 100,
    float(inputDict.get("dcWiring", 98)) / 100,
    float(inputDict.get("acWiring", 99)) / 100,
    float(inputDict.get("soiling", 95)) / 100,
    float(inputDict.get("shading", 100)) / 100,
    float(inputDict.get("sysAvail", 100)) / 100,
    float(inputDict.get("age", 100)) / 100
	]
	total_efficiency = prod(derates)
	total_loss_percent = (1 - total_efficiency) * 100
	inputDict["losses"] = total_loss_percent
	simStartDate = inputDict["simStartDate"]
	start = pd.to_datetime(inputDict["simStartDate"])
	outData, results_df = _pvwatts(modelDir, inputDict, year=simStartDate[0:4])
	thirty_minute_start = pd.to_timedelta( 30, unit="minute") # The NSRDB data starts at 00:30 so everything is off by 30 minutes - that's what this is for.
	start = start + thirty_minute_start
	time_passed = pd.to_timedelta( int(inputDict['simLength']), unit=inputDict['simLengthUnits'])
	end = start + time_passed
	sim_df = results_df.loc[start:end]
	simLengthUnits = inputDict['simLengthUnits']
	if simLengthUnits == "minutes":
			freq = "min"
	elif simLengthUnits == "hours":
			freq = "h"
	elif simLengthUnits == "days":
			freq = "d"
	else:
			raise Exception()
	agg_df = sim_df.resample(freq).sum(numeric_only=True)
	outData["timeStamps"] = _timeStamps(simStartDate, inputDict["simLength"], simLengthUnits)

	# Weather output.
	outData["climate"] = {}
	outData["climate"]["Plane of Array Irradiance (W/m^2)"] = agg_df["poa"].tolist() if "poa" in agg_df else []
	outData["climate"]["Global Horizonal Irradiance (W/m^2)"] = agg_df["gh"].tolist() if "gh" in agg_df else []
	outData["climate"]["Beam Normal Irradiance (W/m^2)"] = agg_df["dn"].tolist() if "dn" in agg_df else []
	outData["climate"]["Diffuse Irradiance (W/m^2)"] = agg_df["df"].tolist() if "df" in agg_df else []
	outData["climate"]["Ambient Temperature (F)"] = agg_df["tamb"].tolist() if "tamb" in agg_df else []
	outData["climate"]["Cell Temperature (F)"] = agg_df["tcell"].tolist() if "tcell" in agg_df else []
	outData["climate"]["Wind Speed (m/s)"] = agg_df["wspd"].tolist() if "wspd" in agg_df else []
	outData['powerOutputAc'] = agg_df["ac"].tolist() if "ac" in agg_df else []
	outData['InvClipped'], outData['percentClipped'] = _clip(outData['powerOutputAc'], inputDict)
	# Cashflow outputs.
	lifeSpan = int(inputDict.get("lifeSpan",30))
	lifeYears = list(range(1, 1 + lifeSpan))
	retailCost = float(inputDict.get("retailCost",0.0))
	degradation = float(inputDict.get("degradation",0.5))/100
	installCost = float(inputDict.get("installCost",0.0))
	discountRate = float(inputDict.get("discountRate", 7))/100
	outData["oneYearGenerationWh"] = sum(outData["powerOutputAc"])
	outData["lifeGenerationDollars"] = [retailCost*(1.0/1000)*outData["oneYearGenerationWh"]*(1.0-(x*degradation)) for x in lifeYears]
	outData["lifeOmCosts"] = [-1.0*float(inputDict["omCost"]) for x in lifeYears]
	outData["lifePurchaseCosts"] = [-1.0 * installCost] + [0 for x in lifeYears[1:]]
	srec = inputDict.get("srecCashFlow", "").split(",")
	outData["srecCashFlow"] = list(map(float,srec)) + [0 for x in lifeYears[len(srec):]]
	outData["netCashFlow"] = [x+y+z+a for (x,y,z,a) in zip(outData["lifeGenerationDollars"], outData["lifeOmCosts"], outData["lifePurchaseCosts"], outData["srecCashFlow"])]
	outData["cumCashFlow"] = [x for x in _runningSum(outData["netCashFlow"])]
	outData["ROI"] = __neoMetaModel__.roundSig(sum(outData["netCashFlow"]), 3) / (-1*__neoMetaModel__.roundSig(sum(outData["lifeOmCosts"]), 3) + -1*__neoMetaModel__.roundSig(sum(outData["lifePurchaseCosts"], 3)))
	outData["NPV"] = __neoMetaModel__.roundSig(npv(discountRate, outData["netCashFlow"]), 3)
	outData["lifeGenerationWh"] = sum(outData["powerOutputAc"])*lifeSpan	
	outData["lifeEnergySales"] = sum(outData["lifeGenerationDollars"])
	try:
		# The IRR function is very bad.
		outData["IRR"] = __neoMetaModel__.roundSig(irr(outData["netCashFlow"]), 3)
	except:
		outData["IRR"] = "Undefined"
	# Monthly aggregation outputs.
	months = {"Jan":0,"Feb":1,"Mar":2,"Apr":3,"May":4,"Jun":5,"Jul":6,"Aug":7,"Sep":8,"Oct":9,"Nov":10,"Dec":11}
	totMonNum = lambda x:sum([z for (y,z) in zip(outData["timeStamps"], outData["powerOutputAc"]) if y.startswith(simStartDate[0:4] + "-{0:02d}".format(x+1))])
	outData["monthlyGeneration"] = [[a, totMonNum(b)] for (a,b) in sorted(months.items(), key=lambda x:x[1])]
	# Heatmaped hour+month outputs.
	hours = list(range(24))
	from calendar import monthrange
	totHourMon = lambda h,m:sum([z for (y,z) in zip(outData["timeStamps"], outData["powerOutputAc"]) if y[5:7]=="{0:02d}".format(m+1) and y[11:13]=="{0:02d}".format(h+1)])
	outData["seasonalPerformance"] = [[x,y,totHourMon(x,y) / monthrange(int(simStartDate[:4]), y+1)[1]] for x in hours for y in months.values()]
	# Stdout/stderr.
	outData["stdout"] = "Success"
	outData["stderr"] = ""
	return outData

def _pvwatts(modelDir, inputDict, year=None):
	''' Run PVWatts on the typical-year weather at the site, with the year's label if given. Return the site outputs and the hourly results. '''
	# lat/long get checked in nlr_get_nsrdb_data
	lat = float( inputDict['latitude'] )
	long = float( inputDict['longitude'] )
	# parameter validation
	sys_design = pysam._pysam_sysDesignSetup(inputDict, lat, long)
	# We need DNI, DHI, GHI, windspeed, and temp
	attributes = ['dni,dhi,ghi,wind_speed,air_temperature']
	weather.nlr_get_nsrdb_data(data_set="goes_tmy", longitude=long, latitude=lat, year="tmy", api_key="rnvNJxNENljf60SBKGxkGVwkXls4IAKs1M8uZl56", attributes=attributes, filename=Path(modelDir,"output_tmy_data.csv"))
	pvwatts_model, results_df = pysam.run_pvwatts(modelDir, sys_design=sys_design, dataFile="output_tmy_data.csv", setYear=year is not None, year=year)
	return {'latitude': pvwatts_model.Outputs.lat, 'longitude': pvwatts_model.Outputs.lon, 'elev': pvwatts_model.Outputs.elev}, results_df

def _timeStamps(startDate, length, units):
	''' Label each time step, starting at midnight UTC on the start date. '''
	startDateTime = startDate + " 00:00:00 UTC"
	return [ datetime.datetime.strftime(
	datetime.datetime.strptime(startDateTime[0:19],"%Y-%m-%d %H:%M:%S") +
	datetime.timedelta(**{units:x}),"%Y-%m-%d %H:%M:%S") + " UTC" for x in range(int(length))]

def _clip(powerOutputAc, inputDict):
	''' Cap each power output (W) at the inverter size. Return the capped outputs and the percentage of the energy clipped. '''
	invSizeWatts = float(inputDict.get('inverterSize', 0)) * 1000
	clipped = [x if x < invSizeWatts else invSizeWatts for x in powerOutputAc]
	try:
		return clipped, 100 * (1.0 - sum(clipped) / sum(powerOutputAc))
	except ZeroDivisionError:
		return clipped, 0.0

def _sunda(modelDir, inputDict):
	''' Estimate a utility-scale plant's installed cost, and its levelized cost of energy over 25 years under a direct loan, NCREBs financing,
	a lease buyback, a tax equity flip and a PPA, as NRECA's SUNDA Solar Costing and Financing Screening Tool does. '''
	inverterSizeAC = float(inputDict.get("inverterSize",0))
	if inverterSizeAC <= 0:
		raise ValueError("Utility-Scale Financing needs an Inverter Size above 0 kW-AC.")
	# Known bugs, kept from solarSunda: 750 kW-DC replaces the System Size input, and PVWatts runs a single-axis tracker with 15.53% losses.
	arraySizeDC = 750
	outData, results_df = _pvwatts(modelDir, dict(inputDict, systemSize=arraySizeDC, trackingMode=2, rotlim=45, losses=15.53))
	loanYears, panelSize = 25, 305
	outData["timeStamps"] = _timeStamps("2024-01-01", 8760, "hours")
	outData["climate"] = {name: results_df[key].tolist() for key, name in [("gh", "Global Horizontal Radiation (W/m^2)"), ("poa", "Plane of Array Irradiance (W/m^2)"),
		("tamb", "Ambient Temperature (F)"), ("tcell", "Cell Temperature (F)"), ("wspd", "Wind Speed (m/s)")]}
	outData["powerOutputAc"] = results_df["ac"].tolist()
	outData["powerOutputAcInvClipped"], outData["percentClipped"] = _clip(outData["powerOutputAc"], inputDict)
	outData["oneYearGenerationWh"] = sum(outData["powerOutputAcInvClipped"])
	# Each year's generation is the year before's, less the degradation.
	outData["allYearGenerationMWh"] = {1: outData["oneYearGenerationWh"]/1000000}
	for i in range (2, loanYears+1):
		outData["allYearGenerationMWh"][i] = outData["allYearGenerationMWh"][i-1] * (1 - float(inputDict.get("degradation", 0.8))/100)
	yearlyMWh = list(outData["allYearGenerationMWh"].values())
	numberPanels = (arraySizeDC * 1000/panelSize)
	numberInverters = math.ceil(inverterSizeAC/1000/0.5)
	landAmount = float(inputDict.get("landAmount", 6.0))
	landOwnership = str(inputDict.get("landOwnership",0))
	mechLabor = float(inputDict.get("mechLabor",0))
	outData["minLandSize"] = round((arraySizeDC/1390.8*5 + 1)*math.cos(math.radians(22.5))/math.cos(math.radians(30.0)),0)
	######
	### Total Costs (sum of): Hardware Costs, Design/Engineering/PM/EPC/Labor Costs, Siteprep Costs, Construction Costs, Installation Costs, Land Costs
	######
	### Hardware Costs
	pvModules = arraySizeDC * float(inputDict.get("moduleCost",0))*1000
	racking = arraySizeDC * float(inputDict.get("rackCost",0))*1000
	inverters = numberInverters * float(inputDict.get("inverterCost",0))
	if (inverterSizeAC <= 250):
		gear = 15000
	elif (inverterSizeAC <= 600):
		gear = 18000
	else:
		gear = inverterSizeAC/1000 * 22000
	balance = inverterSizeAC * 1.3908 * 134
	combiners = math.ceil(numberPanels/19/24) * float(1800)
	wireManagement = arraySizeDC * 1.5
	transformer = 28000
	weatherStation = 12500
	shipping = 1.02
	hardwareCosts = (pvModules + racking + inverters + gear + balance + combiners + wireManagement  + transformer + weatherStation) * shipping
	### Design/Engineering/PM/EPC/Labor Costs
	EPCmarkup = float(inputDict.get("EPCRate",0))/100 * hardwareCosts
	designLabor = 65*(160*math.sqrt(arraySizeDC/1390))
	electricalLabor = 75*(80*math.sqrt(arraySizeDC/1391))
	designCosts = designLabor + electricalLabor + float(inputDict.get("pmCost",0)) + EPCmarkup
	### Siteprep Costs
	surveying = 2.25 * 4 * math.sqrt(landAmount*43560)
	concrete = 8000 * math.ceil(numberInverters/2)
	fencing = 6.75 * 4 * math.sqrt(landAmount*43560)
	grading = 2.5 * 4 * math.sqrt(landAmount*43560)
	landscaping = 750 * landAmount
	siteMaterial = 8000 + 600 + 5500 + 5000 + surveying + concrete + fencing + grading + landscaping + 5600
	# Blueprints, mobilization and mobilization material.
	siteLabor = mechLabor*12 + mechLabor*208 + mechLabor*19.98
	sitePrep = siteMaterial + siteLabor
	### Construction Costs (Office Trailer, Skid Steer, Storage Containers, etc)
	constrEquip = 6000 + math.sqrt(landAmount)*16200
	### Installation Costs: modules and racking, pier driving, balance of system, and electrical labor.
	installCosts = numberPanels * (15.00 + 12.50 + 1.50) + arraySizeDC*20 + arraySizeDC*100 + float(inputDict.get("elecLabor",0)) * (72 + 60 + 70 + 10 + 5 + 30 + 70)
	### Land Costs
	landCosts = 0 if landOwnership in ("Owned", "Leased") else float(inputDict.get("costAcre",0))*landAmount
	totalCosts = hardwareCosts + designCosts + sitePrep + constrEquip + installCosts + landCosts
	totalFees = float(inputDict.get("devCost",0))/100 * totalCosts
	totalCost = outData["totalCost"] = totalCosts + totalFees + float(inputDict.get("interCost",0))
	outData["costsPieChart"] = [["Land", landCosts],
		["Design/Engineering/PM/EPC", designCosts],
		["PV Modules", pvModules*shipping],
		["Racking", racking*shipping],
		["Inverters & Switchgear", (inverters+gear)*shipping],
		["BOS", hardwareCosts - pvModules*shipping - racking*shipping - (inverters+gear)*shipping],
		["Site Prep, Constr. Eq. and Installation", (siteMaterial + constrEquip) + (siteLabor + installCosts)]]
	outData["costWdc"] = totalCost / (arraySizeDC * 1000)
	outData["capFactor"] = outData["oneYearGenerationWh"]/(inverterSizeAC*1000*365.25*24) * 100
	######
	### The co-op's yearly costs under each financing structure.
	######
	# O&M, insurance and any land lease, which escalate each year, and the distribution adder on each year's energy.
	firstYearOPMainCosts = (1.25 * arraySizeDC * 12)
	firstYearInsuranceCosts = (0.37 * totalCost/100)
	firstYearLandLeaseCosts = float(inputDict.get("costAcre",0))*landAmount if landOwnership == "Leased" else 0
	OMTE = [-firstYearOPMainCosts*math.pow((1 + .01),(i-1)) for i in range(1, loanYears+1)]
	insuranceTE = [- firstYearInsuranceCosts*math.pow((1 + .025),(i-1)) for i in range(1, loanYears+1)]
	landLeaseTE = [firstYearLandLeaseCosts*math.pow((1 + .01),(i-1)) for i in range(1, loanYears+1)]
	OMInsuranceETC = [om + insurance - landLease for om, insurance, landLease in zip(OMTE, insuranceTE, landLeaseTE)]
	distAdder = [float(inputDict.get("distAdder",0))*mwh for mwh in yearlyMWh]
	### Full Ownership, Direct Loan: level payments over 25 years.
	payment = pmt(float(inputDict.get("loanRate",0))/100, loanYears, totalCost)
	interestDirectPI = totalCost * float(inputDict.get("loanRate",0))/100
	principleDirectPI = (-payment - interestDirectPI)
	netFinancingCostsDirect = -(principleDirectPI + interestDirectPI)
	direct = [om + netFinancingCostsDirect - adder for om, adder in zip(OMInsuranceETC, distAdder)]
	### NCREBs Financing: semiannual payments over 22 years at 1.1 times the NCREB rate, less a credit of 70% of the interest at that rate.
	ncrebsRate = float(inputDict.get("NCREBRate",4.060))/100
	ncreb = []
	for i, (om, adder) in enumerate(zip(OMInsuranceETC, distAdder), 1):
		financingCost = 0
		if i <= 22:
			ncrebsCredit = -0.7 * (ipmt(ncrebsRate / 2, 2 * i - 1, 44, totalCost) + ipmt(ncrebsRate / 2, 2 * i, 44, totalCost))
			financingCost = ncrebsCredit + 2 * pmt(1.1 * ncrebsRate/2.0, 44, totalCost)
		# Known bug, kept from solarSunda: this structure adds the distribution adder, where the others subtract it.
		ncreb.append(financingCost + om + adder)
	### Lease Buyback: 12 yearly payments, at a rate 2.61 points lower in years 10 to 12, and a buyout of 20% of the cost in year 12.
	leasePayments = []
	for i in range (0, 12):
		leaseRate = float(inputDict.get("taxLeaseRate",0))/100.0
		if i>8:
			leaseRate = leaseRate - 0.0261
		leasePayments.append(-1*totalCost/((1.0-(1.0/(1.0+leaseRate)**12))/(leaseRate)))
	leasePayments[11] += -0.2*totalCost
	lease = [om + leasePayment - adder for om, leasePayment, adder in zip(OMInsuranceETC, leasePayments + [0] * 13, distAdder)]
	### Tax Equity Flip: a special-purpose entity (SPE) owns the plant for six years, with a tax equity investor (TEI).
	# The values that do not depend on the PPA rate.
	coopInvestmentTaxEquity = -totalCost*(1-0.53)
	financeCostCashTaxEquity = pmt(2.7/100, loanYears, -coopInvestmentTaxEquity)
	# Known bug, kept from solarSunda: a land lease counts as a credit to the co-op.
	OMInsuranceETCTE = [landLease if i < 7 else om + insurance + landLease for i, (om, insurance, landLease) in enumerate(zip(OMTE, insuranceTE, landLeaseTE), 1)]
	SPEMgmtFeeTE = [-10000*math.pow((1 + .01),(i-1)) for i in range(1, loanYears+1)]
	MACRDepreciation = [-0.99*rate*(totalCost-totalCost*0.5*0.9822*0.3) for rate in [0.2, 0.32, 0.192, 0.1152, 0.1152, 0.0576]]
	ITC = totalCost*0.9822*0.3*0.99
	def taxEquityFlip(PPARateSixYearsTE):
		''' Return the investor's after-tax IRR and the co-op's yearly costs when the co-op buys the output at this PPA rate ($/MWh) in years 1 to 6. '''
		SPERevenueTE = [PPARateSixYearsTE * mwh for mwh in yearlyMWh]
		cashToSPEOForPPATE = [-revenue if i <= 6 else 0 for i, revenue in enumerate(SPERevenueTE, 1)]
		EBITDATE = [revenue + om + insurance + fee for revenue, om, insurance, fee in zip(SPERevenueTE, OMTE, insuranceTE, SPEMgmtFeeTE)]
		cashFromSPEToBlockerTE = [ebitda * .01 if i <= 6 else 0 for i, ebitda in enumerate(EBITDATE, 1)]
		EBITDATEREDUCED = EBITDATE[6:]
		# The co-op buys the investor out in year 6.
		buyoutAmountTE = 0
		for i in range (1, len(EBITDATEREDUCED) + 1):
			buyoutAmountTE = buyoutAmountTE + EBITDATEREDUCED[i-1]/(math.pow(1+0.12,i))
		buyoutAmountTE = buyoutAmountTE * 0.05
		cashFromBlockerTE = - (buyoutAmountTE) + 0.0725 * coopInvestmentTaxEquity
		costToCustomerTaxEquity = []
		for i in range (1, loanYears+1):
			if (i==6):
				netCoopPayments = financeCostCashTaxEquity + cashToSPEOForPPATE[i-1] + cashFromSPEToBlockerTE[i-1] + OMInsuranceETCTE[i-1] + cashFromBlockerTE
			else:
				netCoopPayments = financeCostCashTaxEquity + cashFromSPEToBlockerTE[i-1] + cashToSPEOForPPATE[i-1] + OMInsuranceETCTE[i-1]
			costToCustomerTaxEquity.append(netCoopPayments - distAdder[i-1])
		# The investor's return: 99% of EBITDA, the investment tax credit, 5-year MACRS depreciation and the buyout, after tax.
		cashRevenueTEI = [-totalCost*0.53] + [ebitda*0.99 for ebitda in EBITDATE[:6]]
		totalDistributions = [-revenue for revenue in cashRevenueTEI[1:]]
		taxableIncLoss = [0, cashRevenueTEI[1]+MACRDepreciation[0]]
		capitalAcct = [totalCost*0.53]
		condition = capitalAcct[0] - 0.5*ITC + taxableIncLoss[1] + totalDistributions[0]
		capitalAcct.append(condition if condition > 0 else 0)
		for i in range (0, 5):
			reallocatedIncLoss = capitalAcct[i+1] + totalDistributions[i+1] + MACRDepreciation[i+1] + cashRevenueTEI[i+2]
			ratioTE = reallocatedIncLoss/(cashRevenueTEI[i+2] + MACRDepreciation[i+1])
			taxableIncLoss.append(cashRevenueTEI[i+2]+MACRDepreciation[i+1]-ratioTE*(MACRDepreciation[i+1]-totalDistributions[i+1]))
			condition = capitalAcct[i+1] + taxableIncLoss[i+2] + totalDistributions[i+1]
			capitalAcct.append(condition if condition > 0 else 0)
		taxesBenefitLiab = [0] + [-loss*0.35 for loss in taxableIncLoss[1:7]]
		buyoutAmount = 0
		for i in range (0, len(EBITDATEREDUCED)):
			buyoutAmount = buyoutAmount + .05*EBITDATEREDUCED[i]/(math.pow(1.12,(i+1)))
		taxFromBuyout = -buyoutAmount*0.35
		totalCashTax, cumulativeCashTax = [], 0
		for i, (revenue, taxes) in enumerate(zip(cashRevenueTEI, taxesBenefitLiab)):
			if i == 1:
				totalCashTax.append(revenue + ITC + taxes)
			elif i == 6:
				totalCashTax.append(revenue + taxes + buyoutAmount + taxFromBuyout)
			else:
				totalCashTax.append(revenue + taxes)
			cumulativeCashTax = cumulativeCashTax + totalCashTax[i]
		cumulativeCashTax = cumulativeCashTax + buyoutAmount + taxFromBuyout
		return (round(irr(totalCashTax), 4) if cumulativeCashTax > 0 else 0), costToCustomerTaxEquity
	# Raise the PPA rate in steps of $0.01/MWh, up to $500/MWh, until the investor's return reaches the target.
	nGoal = float(inputDict.get("taxEquityReturn",0))/100
	z, achievedReturnTE = 0, 0
	while z < 50000 and achievedReturnTE < nGoal:
		achievedReturnTE, taxEquity = taxEquityFlip(z/100.0)
		z += 1
	### PPA Comparison: the co-op buys the energy at a price that escalates each year.
	ppa = [-mwh*float(inputDict.get("firstYearEnergyCostPPA",0))*math.pow((1 + float(inputDict.get("annualEscRatePPA", 0))/100),(i-1)) - adder for i, (mwh, adder) in enumerate(zip(yearlyMWh, distAdder), 1)]
	outData["firstYearCostKWhPPA"] = float(inputDict.get("firstYearEnergyCostPPA",0))
	outData["yearlyEscalationPPA"] = float(inputDict.get("annualEscRatePPA", 0))
	# Levelized cost: the NPV of the yearly costs over the NPV of the yearly energy, with an extra year at the zero point to get the discounting right.
	# For the co-op's own plant, the NPV of the costs per 305 W panel is what a community solar panel would cost.
	discRate = float(inputDict.get("discRate", 0))/100
	NPVallYearGenerationMWh = npv(discRate, [0,0] + yearlyMWh)
	outData["LevelizedCosts"] = []
	for key, name, costToCustomer in [("Direct", "Direct Loan", direct), ("NCREB", "NCREBs Financing", ncreb), ("TaxLease", "Lease Buyback", lease), ("TaxEquity", "Tax Equity Flip", taxEquity), ("PPA", "PPA Comparison", ppa)]:
		NPVLoan = npv(discRate, [0,0] + costToCustomer)
		outData["levelCost" + key] = -NPVLoan/NPVallYearGenerationMWh
		if key != "PPA":
			outData["costPanel" + key] = abs(NPVLoan/numberPanels)
			outData["cost10WPanel" + key] = (outData["costPanel" + key]/panelSize)*10
			outData["LevelizedCosts"].append([name, outData["levelCost" + key]])
	outData["LevelizedCosts"].append({"name":"PPA Comparison", "y":outData["levelCostPPA"], "color":"gold"})
	# Stdout/stderr.
	outData["stdout"] = "Success"
	outData["stderr"] = ""
	return outData

def _dumpDataToExcel(modelDir):
	""" Dump data into .xlsx file in model workspace """
	# TODO: Think about a universal function
	wb = Workbook()
	sh1 = wb.active
	sh1.title = "All Input Data"
	with open(pJoin(modelDir, "allInputData.json")) as f:
		inJson = json.load(f)
	size = len(inJson.keys())
	keys = list(inJson.keys())
	for i in range(size):
		sh1.cell(row=i + 1, column=1, value=keys[i])
	values = list(inJson.values())
	for i in range(size):
		sh1.cell(row=i + 1, column=2, value=values[i])
	with open(pJoin(modelDir, "allOutputData.json")) as f:
		outJson = json.load(f)
	sh1.cell(row=1, column=6, value="Lat")
	sh1.cell(row=1, column=7, value="Lon")
	sh1.cell(row=1, column=8, value="Elev")
	sh1.cell(row=2, column=6, value=outJson["lat"])
	sh1.cell(row=2, column=7, value=outJson["lon"])
	sh1.cell(row=2, column=8, value=outJson["elev"])

	sh2 = wb.create_sheet("Hourly Data")
	headers = [
		"TimeStamp",
		"Power(kW-AC)",
		"Power due to Inverter clipping(kW-AC)",
		"Plane of Array Irradiance (W/m^2)",
		"Global Horizontal Radiation(W/m^2)",
		"Wind Speed (m/s)",
		"Ambient Temperature (F)",
		"Cell Temperature (F)"
	]
	sh2.append(headers)

	for i in range(len(outJson["timeStamps"])):
		sh2.append([
			outJson["timeStamps"][i],
			outJson["powerOutputAc"][i],
			outJson["InvClipped"][i],
			outJson["climate"]["Plane of Array Irradiance (W/m^2)"][i],
			outJson["climate"]["Global Horizontal Radiation (W/m^2)"][i],
			outJson["climate"]["Wind Speed (m/s)"][i],
			outJson["climate"]["Ambient Temperature (F)"][i],
			outJson["climate"]["Cell Temperature (F)"][i]
		])

	sh2.freeze_panes = "B1"

	sh3 = wb.create_sheet("Monthly Data")
	sh3.cell(row=1, column=2, value="Monthly Generation")
	for i in range(24):
		sh3.cell(row=1, column=4 + i, value=i + 1)
	for i in range(12):
		sh3.cell(row=i + 2, column=1, value=outJson["monthlyGeneration"][i][0])
		sh3.cell(row=i + 2, column=2, value=outJson["monthlyGeneration"][i][1])
	for i in range(len(outJson["seasonalPerformance"])):
		sh3.cell(
			row=outJson["seasonalPerformance"][i][1] + 2,
			column=outJson["seasonalPerformance"][i][0] + 4,
			value=outJson["seasonalPerformance"][i][2]
		)
	sh3.freeze_panes = "D2"

	sh4 = wb.create_sheet("Annual Data")
	sh4.cell(row=1, column=1, value="Year No.")
	for i in range(len(outJson["netCashFlow"])):
		sh4.cell(row=i + 2, column=1, value=i)
	sh4.cell(row=1, column=2, value="Net Cash Flow ($)")
	sh4.cell(row=1, column=3, value="Life O&M Costs ($)")
	sh4.cell(row=1, column=4, value="Life Purchase Costs ($)")
	sh4.cell(row=1, column=5, value="Cumulative Cash Flow ($)")
	for i in range(len(outJson["netCashFlow"])):
		sh4.cell(row=i + 2, column=2, value=outJson["netCashFlow"][i])
		sh4.cell(row=i + 2, column=3, value=outJson["lifeOmCosts"][i])
		sh4.cell(row=i + 2, column=4, value=outJson["lifePurchaseCosts"][i])
		sh4.cell(row=i + 2, column=5, value=outJson["cumCashFlow"][i])
	sh4.cell(row=1, column=11, value="ROI")
	sh4.cell(row=2, column=11, value=outJson["ROI"])
	sh4.cell(row=1, column=12, value="NPV")
	sh4.cell(row=2, column=12, value=outJson["NPV"])
	sh4.cell(row=1, column=13, value="IRR")
	sh4.cell(row=2, column=13, value=outJson["IRR"])
	# sh4.cell(row=3, column=12, value="=NPV('All Input Data'!B15/100,'Annual Data'!B2:B31)")
	sh4.cell(row=3, column=13, value="=IRR(B2:B31)")
	filename = "omf.solarFinancial.xlsx"
	wb.save(pJoin(modelDir, filename))
	outJson["excel"] = filename
	with open(pJoin(modelDir,"allOutputData.json"),"w") as outFile:
		json.dump(outJson, outFile, indent=4)

def _runningSum(inList):
	''' Give a list of running sums of inList. '''
	return [sum(inList[:i+1]) for (i,val) in enumerate(inList)]

def new(modelDir, **inputs):
	''' Create a new instance of this model. Returns true on success, false on failure. Keyword arguments replace default inputs. '''
	defaultInputs = {
		"mode": "cashFlow",
		"simStartDate": "2013-01-01",
		"simLengthUnits": "hours",
		"modelType": modelName,
		"longitude": "-97.1292",
		"latitude": "33.2164",
		"simLength": "8760",
		"systemSize":"100",
		"installCost":"100000",
		"lifeSpan": "30",
		"degradation": "0.5",
		"retailCost": "0.10",
		"discountRate": "7",
		"pvModuleDerate": "100",
		"mismatch": "98",
		"diodes": "99.5",		
		"dcWiring": "98",
		"acWiring": "99",
		"soiling": "95",
		"shading": "100",
		"sysAvail": "100",
		"age": "100",		
		"inverterEfficiency": "92",
		"inverterSize": "75",
		"tilt": "45",
		"srecCashFlow": "5,5,3,3,2",
		"trackingMode":"0",
		"azimuth":"180",
		"runTime": "",
		"rotlim":"45.0",
		"gamma":"-0.45",
		"omCost": "1000",
		# Utility-scale financing inputs. The SUNDA tool's 1 MW-AC template plant also has 1000 kW-AC inverters at 96% efficiency, tilt 0 and 0.8% degradation.
		"nonInverterEfficiency": "87",
		"landOwnership": "Owned", #Leased, Purchased, or Owned
		"landAmount": "6",
		"costAcre": "10000",
		"moduleCost": "0.70",
		"rackCost": "0.137",
		"inverterCost": "107000",
		"pmCost": "15000",
		"EPCRate": "3",
		"mechLabor": "35",
		"elecLabor": "50",
		"devCost": "2",
		"interCost": "25000",
		"distAdder": "0",
		"discRate": "2.32",
		"loanRate": "2.00",
		"NCREBRate": "4.06",
		"taxLeaseRate": "-4.63",
		"taxEquityReturn": "8.50",
		"firstYearEnergyCostPPA": "57.5",
		"annualEscRatePPA": "3",
		**inputs}
	return __neoMetaModel__.new(modelDir, defaultInputs)

@neoMetaModel_test_setup
def _tests():
	''' Run the default owner cash flow, then the utility-scale financing of the SUNDA template plant, which the retired solarSunda model ran by default. '''
	sundaPlant = {"mode": "sunda", "inverterSize": "1000", "inverterEfficiency": "96", "tilt": "0", "degradation": "0.8"}
	for suffix, inputs in [("", {}), (" Utility-Scale Financing", sundaPlant)]:
		modelLoc = pJoin(__neoMetaModel__._omfDir,"data","Model","admin","Automated Testing of " + modelName + suffix)
		# Blow away old test results if necessary.
		shutil.rmtree(modelLoc, ignore_errors=True)
		new(modelLoc, **inputs)
		# Show the inputs, run, and show the outputs.
		__neoMetaModel__.renderAndShow(modelLoc)
		__neoMetaModel__.runForeground(modelLoc)
		__neoMetaModel__.renderAndShow(modelLoc)
		with open(pJoin(modelLoc, "allOutputData.json")) as f:
			outData = json.load(f)
		assert ("LevelizedCosts" if inputs else "netCashFlow") in outData, "Each mode has its own results."

if __name__ == '__main__':
	_tests()
