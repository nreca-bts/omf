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

import json, shutil, math
from itertools import accumulate, groupby
import pandas as pd
from os.path import join as pJoin
from numpy_financial import npv, pmt
from scipy.optimize import brentq
from openpyxl import Workbook
from pathlib import Path
from math import prod

# OMF imports
from omf.solvers import weather
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers import pysam

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = "The solarFinancial model gives users the expected financial output of a PV system based on its costs and the amount energy it will likely produce, or a utility-scale plant's cost and levelized cost of energy under several financing structures."
hidden = False

def _fraction(inputs, key, default):
	"""Convert a PV output retention or degradation percentage to a fraction."""
	value = float(inputs.get(key, default))
	if not 0 <= value <= 100:
		raise ValueError(f"{key} must be between 0% and 100%.")
	return value / 100

def _discount_roots(coeffs):
	"""Find distinct real roots of a cash flow polynomial in (0, 1]."""
	changes = sum(1 for _ in groupby(c > 0 for c in coeffs if c)) - 1
	if changes < 1:
		return []
	# Ignore zero roots. One sign change guarantees a single positive root.
	coeffs = coeffs[next(i for i, c in enumerate(coeffs) if c):]
	points = []
	if changes > 1:
		# Turning points separate monotone intervals and let us find repeated
		# roots, where NPV touches zero without changing sign.
		derivative = [i * c for i, c in enumerate(coeffs[1:], 1)]
		scale = max(map(abs, derivative))
		points = [x for x in _discount_roots([c / scale for c in derivative]) if x < 1]

	def value(x):
		return math.fsum(c * x**i for i, c in enumerate(coeffs))

	roots = []
	left, low = 0, coeffs[0]
	for right in points + [1.0]:
		high = value(right)
		magnitude = math.fsum(abs(c) * right**i for i, c in enumerate(coeffs))
		if abs(high) <= 1e-15 * magnitude:
			roots.append(right)
			high = 0
		elif low and (low > 0) != (high > 0):
			# A fixed absolute tolerance can turn a tiny positive factor into zero.
			roots.append(brentq(value, left, right, xtol=math.ulp(0.0)))
		left, low = right, high
	return roots

def _irr_rates(flows):
	"""Return distinct real discount rates above -100% that give zero NPV."""
	# Use x = 1/(1+r) for nonnegative rates. Reverse the polynomial to
	# solve in 1+r for negative rates, keeping both searches bounded.
	rates = [1 / x - 1 for x in _discount_roots(flows)]
	rates.extend(x - 1 for x in _discount_roots(flows[::-1]) if x < 1)
	return sorted(rate for rate in rates if -1 < rate < math.inf)

def work(modelDir, inputDict):
	''' Run the model in its directory. The sunda mode runs _sunda instead. '''
	# Saved solarSunda models, an alias of this model, have no mode and run the utility-scale financing analysis.
	if inputDict.get('mode', 'sunda' if inputDict['modelType'] == 'solarSunda' else 'cashFlow') == 'sunda':
		return _sunda(modelDir, inputDict)
	inverter = float(inputDict.get("inverterSize", 0))
	if not 0 < inverter < math.inf:
		raise ValueError("Owner Cash Flow needs an Inverter Size above 0 kW-AC.")
	dcDerates = {"pvModuleDerate": 100, "mismatch": 98, "diodes": 99.5, "dcWiring": 98,
		"soiling": 95, "shading": 100, "age": 100}
	degradation = _fraction(inputDict, "degradation", 0.5)
	dcEfficiency = prod(_fraction(inputDict, key, default) for key, default in dcDerates.items())
	if dcEfficiency < 0.01:
		raise ValueError("The combined DC derates must retain at least 1% of output for PVWatts.")
	acRetention = _fraction(inputDict, "acWiring", 99) * _fraction(inputDict, "sysAvail", 100)
	outData, hourly = _pvwatts(modelDir, dict(inputDict, losses=(1 - dcEfficiency) * 100))
	# Clip before aggregating. A daily average below the rating can hide midday clipping.
	hourly = _generation(hourly, inverter, outData, acRetention)
	window = pysam.pvwatts_window(hourly, inputDict)
	outData["timeStamps"] = window.index.strftime("%Y-%m-%d %H:%M:%S UTC").tolist()
	outData["climate"] = pysam.pvwatts_climate(window)
	outData["powerOutputAc"] = window["ac_unclipped"].tolist()
	outData["InvClipped"] = window["ac"].tolist()

	# Changing a chart's resolution or date range must not change the project's economics.
	ac = hourly["ac"]
	monthly = ac.groupby(ac.index.month).sum()
	byHour = ac.groupby([ac.index.month, ac.index.hour]).mean()
	months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
	outData["monthlyGeneration"] = [[month, monthly.get(i, 0)] for i, month in enumerate(months, 1)]
	outData["seasonalPerformance"] = [[h, m, byHour.get((m + 1, h), 0)] for h in range(24) for m in range(12)]
	lifeSpan = int(inputDict.get("lifeSpan", 30))
	if lifeSpan < 1:
		raise ValueError("Projected Life must be at least one year.")
	retailCost = float(inputDict.get("retailCost", 0))
	installCost = float(inputDict.get("installCost", 0))
	omCost = float(inputDict.get("omCost", 0))
	discountRate = float(inputDict.get("discountRate", 7)) / 100
	# Year zero is installation. Annual revenue and expenses start one year later.
	energy = [outData["oneYearGenerationWh"] * (1 - degradation)**year for year in range(lifeSpan)]
	outData["lifeGenerationWh"] = sum(energy)
	outData["lifeGenerationDollars"] = [0] + [retailCost * wh / 1000 for wh in energy]
	outData["lifeEnergySales"] = sum(outData["lifeGenerationDollars"])
	outData["lifeOmCosts"] = [0] + [-omCost] * lifeSpan
	outData["lifePurchaseCosts"] = [-installCost] + [0] * lifeSpan
	credits = inputDict.get("srecCashFlow", "").split(",")[:lifeSpan]
	outData["srecCashFlow"] = [0] + [float(value.strip() or 0) for value in credits] + [0] * (lifeSpan - len(credits))
	flows = list(map(sum, zip(outData["lifeGenerationDollars"], outData["lifeOmCosts"],
		outData["lifePurchaseCosts"], outData["srecCashFlow"])))
	outData["netCashFlow"] = flows
	outData["cumCashFlow"] = list(accumulate(flows))
	costs = installCost + lifeSpan * omCost
	outData["ROI"] = sum(flows) / costs if costs else None
	outData["NPV"] = npv(discountRate, flows)
	outData["irrRates"] = _irr_rates(flows)
	# Preserve numpy-financial's nearest-to-zero scalar for saved-model consumers.
	outData["IRR"] = min(outData["irrRates"], key=abs, default=None)
	# Stdout/stderr.
	outData["stdout"] = "Success"
	outData["stderr"] = ""
	return outData

def _pvwatts(modelDir, inputDict):
	''' Run PVWatts on the typical-year weather at the site. Return the site outputs and the hourly results. '''
	# lat/long get checked in nlr_get_nsrdb_data
	lat = float( inputDict['latitude'] )
	long = float( inputDict['longitude'] )
	# parameter validation
	sys_design = pysam._pysam_sysDesignSetup(inputDict, lat, long)
	# We need DNI, DHI, GHI, windspeed, and temp
	attributes = ['dni,dhi,ghi,wind_speed,air_temperature']
	response = weather.nlr_get_nsrdb_data(data_set="goes_tmy", longitude=long, latitude=lat, year="tmy",
		api_key=pysam.NLR_KEY, attributes=attributes, filename=Path(modelDir, "output_tmy_data.csv"))
	if response.status_code != 200:
		raise RuntimeError("Could not retrieve typical-year solar weather data.")
	pvwatts_model, results_df = pysam.run_pvwatts(modelDir, sys_design=sys_design, dataFile="output_tmy_data.csv", hourly_tmy=True)
	return {'latitude': pvwatts_model.Outputs.lat, 'longitude': pvwatts_model.Outputs.lon, 'elev': pvwatts_model.Outputs.elev}, results_df

def _generation(hourly, inverterSize, outData, acRetention=1):
	"""Use delivered hourly AC for energy, and estimated pre-clip AC only for reporting."""
	# AC wiring losses and downtime reduce energy even when the inverter is
	# saturated. Apply both to the comparison series to isolate clipping losses.
	available = hourly.get("ac_unclipped", hourly["ac"]) * acRetention
	delivered = hourly["ac"].clip(upper=inverterSize * 1000) * acRetention
	outData["oneYearGenerationWh"] = float(delivered.sum())
	potential = available.sum()
	outData["percentClipped"] = 100 * (1 - outData["oneYearGenerationWh"] / potential) if potential else 0
	return hourly.assign(ac=delivered, ac_unclipped=available)

def _sunda(modelDir, inputDict):
	''' Estimate a utility-scale plant's installed cost, and its levelized cost of energy over 25 years under a direct loan, NCREBs financing,
	a lease buyback, a tax equity flip and a PPA, as NRECA's SUNDA Solar Costing and Financing Screening Tool does. '''
	inverterSizeAC = float(inputDict.get("inverterSize",0))
	if not 0 < inverterSizeAC < math.inf:
		raise ValueError("Utility-Scale Financing needs an Inverter Size above 0 kW-AC.")
	# Retain the historic array size only for saved SUNDA plants without a System Size.
	arraySizeDC = float(inputDict.get("systemSize", 750))
	if not 0 < arraySizeDC < math.inf:
		raise ValueError("Utility-Scale Financing needs a System Size above 0 kW-DC.")
	degradation = _fraction(inputDict, "degradation", 0.8)
	efficiency = float(inputDict.get("nonInverterEfficiency", 87))
	if not 1 <= efficiency <= 100:
		raise ValueError("Non-Inverter Efficiency must be between 1% and 100%.")
	outData, results_df = _pvwatts(modelDir, dict(inputDict, systemSize=arraySizeDC, trackingMode=2, rotlim=45, losses=100-efficiency))
	outData["arraySizeDC"] = arraySizeDC
	loanYears, panelSize = 25, 305
	results_df = _generation(results_df, inverterSizeAC, outData)
	# Label the 8,760 typical-year observations on a non-leap calendar.
	outData["timeStamps"] = pd.date_range("2023-01-01", periods=len(results_df), freq="h").strftime("%Y-%m-%d %H:%M:%S UTC").tolist()
	outData["climate"] = pysam.pvwatts_climate(results_df)
	outData["powerOutputAc"] = results_df["ac_unclipped"].tolist()
	outData["powerOutputAcInvClipped"] = results_df["ac"].tolist()
	if not 0 < outData["oneYearGenerationWh"] < math.inf:
		raise ValueError("Utility-Scale Financing needs positive annual generation to calculate levelized costs.")
	# Each year's generation is the year before's, less the degradation.
	outData["allYearGenerationMWh"] = {1: outData["oneYearGenerationWh"]/1000000}
	for i in range (2, loanYears+1):
		outData["allYearGenerationMWh"][i] = outData["allYearGenerationMWh"][i-1] * (1 - degradation)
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
	interconnect = float(inputDict.get("interCost",0))
	totalCost = outData["totalCost"] = totalCosts + totalFees + interconnect
	outData["costsPieChart"] = [["Land", landCosts],
		["Design/Engineering/PM/EPC", designCosts],
		["PV Modules", pvModules*shipping],
		["Racking", racking*shipping],
		["Inverters & Switchgear", (inverters+gear)*shipping],
		["BOS", hardwareCosts - pvModules*shipping - racking*shipping - (inverters+gear)*shipping],
		["Site Prep, Constr. Eq. and Installation", sitePrep + constrEquip + installCosts],
		["Development Fees", totalFees],
		["Interconnection", interconnect]]
	outData["costWdc"] = totalCost / (arraySizeDC * 1000)
	outData["capFactor"] = outData["oneYearGenerationWh"]/(inverterSizeAC * 1000 * len(results_df)) * 100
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
	netFinancingCostsDirect = pmt(float(inputDict.get("loanRate",0))/100, loanYears, totalCost)
	direct = [om + netFinancingCostsDirect - adder for om, adder in zip(OMInsuranceETC, distAdder)]
	### NCREBs Financing: apply the Treasury credit to the actual outstanding
	# principal. Only the borrowing rate determines how quickly the bond amortizes.
	creditRate = float(inputDict.get("NCREBRate", 4.06)) / 100 / 2
	borrowRate = 1.1 * creditRate
	payment = float(pmt(borrowRate, 44, totalCost))
	principal = totalCost
	ncreb = [om - adder for om, adder in zip(OMInsuranceETC, distAdder)]
	for period in range(44):
		ncreb[period // 2] += payment + 0.7 * creditRate * principal
		principal += principal * borrowRate + payment
	### Lease Buyback: 12 yearly payments, at a rate 2.61 points lower in years 10 to 12, and a buyout of 20% of the cost in year 12.
	leaseRate = float(inputDict.get("taxLeaseRate", 0))
	if leaseRate <= -97.39:
		raise ValueError("The adjusted Lease Buyback Rate in years 10–12 must be above -100%.")
	leasePayments = [float(pmt(leaseRate / 100, 12, totalCost))] * 9 + [float(pmt((leaseRate - 2.61) / 100, 12, totalCost))] * 3
	leasePayments[11] += -0.2*totalCost
	lease = [om + leasePayment - adder for om, leasePayment, adder in zip(OMInsuranceETC, leasePayments + [0] * 13, distAdder)]
	### Tax Equity Flip: a special-purpose entity (SPE) owns the plant for six years, with a tax equity investor (TEI).
	# The values that do not depend on the PPA rate.
	coopInvestmentTaxEquity = -totalCost*(1-0.53)
	financeCostCashTaxEquity = pmt(2.7/100, loanYears, -coopInvestmentTaxEquity)
	# The co-op pays any land lease throughout. The SPE covers O&M and insurance for the first six years.
	OMInsuranceETCTE = [-cost for cost in landLeaseTE[:6]] + OMInsuranceETC[6:]
	SPEMgmtFeeTE = [-10000*math.pow((1 + .01),(i-1)) for i in range(1, loanYears+1)]
	MACRDepreciation = [-0.99*rate*(totalCost-totalCost*0.5*0.9822*0.3) for rate in [0.2, 0.32, 0.192, 0.1152, 0.1152, 0.0576]]
	ITC = totalCost*0.9822*0.3*0.99
	targetReturn = float(inputDict.get("taxEquityReturn", 0)) / 100
	if not 0 <= targetReturn < math.inf:
		raise ValueError("Targeted Tax Equity Return must be nonnegative.")
	def taxEquityFlip(PPARateSixYearsTE):
		''' Return the investor's after-tax NPV at the target return and the co-op's yearly costs at this PPA rate ($/MWh). '''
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
			taxableIncLoss.append(cashRevenueTEI[i+2] + MACRDepreciation[i+1] - reallocatedIncLoss)
			condition = capitalAcct[i+1] + taxableIncLoss[i+2] + totalDistributions[i+1]
			capitalAcct.append(condition if condition > 0 else 0)
		taxesBenefitLiab = [0] + [-loss*0.35 for loss in taxableIncLoss[1:7]]
		totalCashTax = [revenue + taxes for revenue, taxes in zip(cashRevenueTEI, taxesBenefitLiab)]
		totalCashTax[1] += ITC
		totalCashTax[6] += buyoutAmountTE * (1 - 0.35)
		return npv(targetReturn, totalCashTax), costToCustomerTaxEquity
	# Investor NPV increases with the PPA rate. Find the lowest cent per MWh that
	# meets the return target, leaving the flip unavailable if even $500/MWh falls short.
	low, high = 0, 50000
	taxEquity = outData["taxEquityPpaRate"] = None
	while low <= high:
		cents = (low + high) // 2
		investorNpv, payments = taxEquityFlip(cents / 100)
		if investorNpv >= 0:
			taxEquity = payments
			outData["taxEquityPpaRate"] = cents / 100
			high = cents - 1
		else:
			low = cents + 1
	outData["firstYearCostKWhPPA"] = float(inputDict.get("firstYearEnergyCostPPA",0))
	outData["yearlyEscalationPPA"] = float(inputDict.get("annualEscRatePPA", 0))
	# Discount year-one energy and payments by one period.
	# For the co-op's own plant, the NPV of the costs per 305 W panel is what a community solar panel would cost.
	discRate = float(inputDict.get("discRate", 0))/100
	NPVallYearGenerationMWh = npv(discRate, [0] + yearlyMWh)
	outData["LevelizedCosts"] = []
	for key, name, costToCustomer in [("Direct", "Direct Loan", direct), ("NCREB", "NCREBs Financing", ncreb), ("TaxLease", "Lease Buyback", lease), ("TaxEquity", "Tax Equity Flip", taxEquity)]:
		if costToCustomer is None:
			outData["levelCost" + key] = outData["costPanel" + key] = outData["cost10WPanel" + key] = None
			outData["LevelizedCosts"].append([name, None])
			continue
		NPVLoan = npv(discRate, [0] + costToCustomer)
		outData["levelCost" + key] = -NPVLoan/NPVallYearGenerationMWh
		outData["costPanel" + key] = abs(NPVLoan/numberPanels)
		outData["cost10WPanel" + key] = (outData["costPanel" + key]/panelSize)*10
		outData["LevelizedCosts"].append([name, outData["levelCost" + key]])
	# The form reserves a zero quote for projects without a competing PPA.
	outData["levelCostPPA"] = None
	price = outData["firstYearCostKWhPPA"]
	if price:
		escalation = 1 + outData["yearlyEscalationPPA"] / 100
		ppaCosts = [mwh * price * escalation**year + adder for year, (mwh, adder) in enumerate(zip(yearlyMWh, distAdder))]
		outData["levelCostPPA"] = npv(discRate, [0] + ppaCosts) / NPVallYearGenerationMWh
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
	sh1.cell(row=2, column=6, value=outJson["latitude"])
	sh1.cell(row=2, column=7, value=outJson["longitude"])
	sh1.cell(row=2, column=8, value=outJson["elev"])

	sh2 = wb.create_sheet("Generation and Weather")
	headers = [
		"TimeStamp",
		"Available Power (W-AC, estimated)",
		"Delivered Power (W-AC)",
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
	sh3.cell(row=1, column=2, value="Monthly Generation (Wh)")
	for i in range(24):
		sh3.cell(row=1, column=4 + i, value=i)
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
	sh4.cell(row=1, column=6, value="Energy Sales ($)")
	sh4.cell(row=1, column=7, value="SREC Income ($)")
	for i in range(len(outJson["netCashFlow"])):
		sh4.cell(row=i + 2, column=2, value=outJson["netCashFlow"][i])
		sh4.cell(row=i + 2, column=3, value=outJson["lifeOmCosts"][i])
		sh4.cell(row=i + 2, column=4, value=outJson["lifePurchaseCosts"][i])
		sh4.cell(row=i + 2, column=5, value=outJson["cumCashFlow"][i])
		sh4.cell(row=i + 2, column=6, value=outJson["lifeGenerationDollars"][i])
		sh4.cell(row=i + 2, column=7, value=outJson["srecCashFlow"][i])
	sh4.cell(row=1, column=11, value="ROI")
	sh4.cell(row=2, column=11, value=outJson["ROI"])
	sh4.cell(row=1, column=12, value="NPV")
	sh4.cell(row=2, column=12, value=outJson["NPV"])
	sh4.cell(row=1, column=13, value="IRR")
	sh4.cell(row=2, column=13, value=outJson["IRR"])
	filename = "omf.solarFinancial.xlsx"
	wb.save(pJoin(modelDir, filename))
	outJson["excel"] = filename
	with open(pJoin(modelDir,"allOutputData.json"),"w") as outFile:
		json.dump(outJson, outFile, indent=4)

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
	sundaPlant = {"mode": "sunda", "systemSize": "1390.8", "inverterSize": "1000", "inverterEfficiency": "96", "tilt": "0", "degradation": "0.8"}
	for suffix, inputs in [("", {}), (" Utility-Scale Financing", sundaPlant)]:
		modelLoc = pJoin(__neoMetaModel__._omfDir,"data","Model","admin","Automated Testing of " + modelName + suffix)
		# Blow away old test results if necessary.
		shutil.rmtree(modelLoc, ignore_errors=True)
		new(modelLoc, **inputs)
		# Show the inputs, run, and show the outputs.
		__neoMetaModel__.renderAndShow(modelLoc)
		from unittest.mock import patch
		with patch.object(weather, "nlr_get_nsrdb_data", side_effect=weather._write_nsrdb_test_response):
			__neoMetaModel__.runForeground(modelLoc)
		__neoMetaModel__.renderAndShow(modelLoc)
		with open(pJoin(modelLoc, "allOutputData.json")) as f:
			outData = json.load(f)
		assert ("LevelizedCosts" if inputs else "netCashFlow") in outData, "Each mode has its own results."

if __name__ == '__main__':
	_tests()
