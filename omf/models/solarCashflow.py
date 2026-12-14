"""
The solarCashflow model allows a utility to calculate what impact consumer-owned solar
systems will have on their costs. The model takes financial data from the utility as
well as information about their consumers’ typical solar system size to determine the
average monthly bill for solar and non-solar customers as well as the total cost of
power for all consumers. The model uses pvWatts, software from NREL, to calculate how
much energy the solar system will produce. The economic inputs can all be collected from
the RUS Form 7.
"""

import calendar, datetime, math, shutil
from os.path import join as pJoin

# OMF imports
from omf.solvers import weather
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers import pysam

# Python imports
from pathlib import Path

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = "The solarCashflow model allows a utility to calculate what impact member owned solar systems will have on their costs."
hidden = False

def work(modelDir, inputDict):
	''' Run the model in its directory. '''
	lat = float(inputDict['latitude'])
	long = float(inputDict['longitude'])
	# Residential rooftops stay fixed. Preserve explicit designs from API callers.
	sys_design = pysam._pysam_sysDesignSetup({"trackingMode": 1, **inputDict}, lat, long)
	solarFraction = float(inputDict.get("resPenetration", 5)) / 100
	if not 0 <= solarFraction <= 1:
		raise ValueError("Residential solar penetration must be between 0 and 100 percent.")
	nonSolarFraction = 1 - solarFraction
	months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

	def monthly(suffix):
		return [[month, float(inputDict[month.lower() + suffix])] for month in months]

	outData = {"lat": lat, "lon": long}
	monthlyConsumers = outData["monthlyConsumers"] = monthly("Sale")
	monthlyResidentialkWhLoad = outData["monthlyResidentialkWhLoad"] = monthly("KWh")
	monthlyResidentialRevenue = outData["monthlyResidentialRevenue"] = monthly("Rev")
	monthlyTotalkWhLoad = outData["monthlyTotalkWhLoad"] = monthly("KWhT")
	monthlyTotalRevenue = outData["monthlyTotalRevenue"] = monthly("RevT")
	for (month, count), (_, residential), (_, total) in zip(
			monthlyConsumers, monthlyResidentialkWhLoad, monthlyTotalkWhLoad):
		if not math.isfinite(count) or count < 0:
			raise ValueError(f"{month} residential customer count must be finite and nonnegative.")
		if not 0 <= residential <= total < math.inf:
			raise ValueError(f"{month} residential kWh must be between zero and total kWh sold.")
	customerMonths = math.fsum(count for _, count in monthlyConsumers)
	totalkWhLoad = math.fsum(load for _, load in monthlyTotalkWhLoad)
	purchased = float(inputDict["totalKWhPurchased"])
	for label, value in [("Residential customer-months", customerMonths),
			("Annual kWh sold", totalkWhLoad), ("Annual kWh purchased", purchased)]:
		if not math.isfinite(value) or value <= 0:
			raise ValueError(f"{label} must be positive.")

	response = weather.nlr_get_nsrdb_data(data_set="goes_tmy", longitude=long, latitude=lat,
		year="tmy", api_key=pysam.NLR_KEY, attributes=['dni,dhi,ghi,wind_speed,air_temperature'],
		filename=Path(modelDir, "output_tmy_data.csv"))
	if response.status_code != 200:
		raise ValueError("solarCashflow.py: API request failed")
	_, results_df = pysam.run_pvwatts(modelDir, sys_design=sys_design, dataFile="output_tmy_data.csv", hourly_tmy=True)
	power = results_df["ac"].tolist()
	if len(power) != 8760 or not all(map(math.isfinite, power)):
		raise ValueError("Expected one typical year of 8,760 hourly PVWatts AC power samples.")
	outData["powerOutputAc"] = power
	outData["climate"] = pysam.pvwatts_climate(results_df)

	# A TMY can span multiple source years. Use a single non-leap calendar for the report.
	start = datetime.datetime(2013, 1, 1)
	outData["timeStamps"] = [(start + datetime.timedelta(hours=i)).strftime("%Y-%m-%d %H:%M:%S UTC")
		for i in range(len(power))]
	outData["monthlyGeneration"] = []
	outData["monthlySolarkWhGenerated"] = []
	outData["monthlyTotalNetLoadAfterSolar"] = []
	offset = 0
	for i, (month, count) in enumerate(monthlyConsumers):
		end = offset + 24 * calendar.monthrange(start.year, i + 1)[1]
		# Each sample represents one hour. Keep Wh at full precision through billing.
		systemWh = math.fsum(power[offset:end])
		fleetKWh = systemWh / 1000 * count * solarFraction
		outData["monthlyGeneration"].append([month, systemWh])
		outData["monthlySolarkWhGenerated"].append([month, fleetKWh])
		outData["monthlyTotalNetLoadAfterSolar"].append([month, monthlyTotalkWhLoad[i][1] - fleetKWh])
		offset = end

	## Flow Diagram Calculations, and order of calculation matters
	retailCost 				= float(inputDict.get("retailCost"))
	solarLCoE  				= float(inputDict.get('solarLCoE'))
	customerServiceCharge	= float(inputDict.get("customServiceCharge", 0))
	solarServiceCharge		= float(inputDict.get("solarServiceCharge", 0))
	# BAU case
	outData["BAU"] = {}
	# E23 = E11
	outData["BAU"]["totalKWhPurchased"] = purchased
	# E24 = SUM(E19:P19)
	outData["BAU"]["totalKWhSales"] = totalkWhLoad
	# E25 = E23-E24
	outData["BAU"]["losses"] = purchased - totalkWhLoad
	# E26 = E25/E23
	outData["BAU"]["effectiveLossRate"] = outData["BAU"]["losses"] / outData["BAU"]["totalKWhPurchased"]
	# E27 = 0
	outData["BAU"]["annualSolarGen"] = 0
	# E28 = SUM(E17:P17)
	outData["BAU"]["resNonSolarKWhSold"] = sum([monthlyResidentialkWhLoad[i][1] for i in range(12)])
	# E29 = 0
	outData["BAU"]["solarResDemand"] = 0
	# E30 = 0
	outData["BAU"]["solarResSold"] = 0
	# E31 = E24-E28
	outData["BAU"]["nonResKWhSold"] = outData["BAU"]["totalKWhSales"] - outData["BAU"]["resNonSolarKWhSold"]
	# E32 = 0
	outData["BAU"]["costSolarGen"] = 0
	# Form 7 line R.13 is separate from revenue from sales to customers.
	salesRevenue = sum(value for _, value in monthlyTotalRevenue)
	outData["BAU"]["nonResRev"] = salesRevenue - sum(value for _, value in monthlyResidentialRevenue)
	outData["BAU"]["otherElecRevenue"] = float(inputDict.get("otherElecRevenue", 0))
	# E34 = (SUM(E18:P18)-SUM(E16:P16)*E6)/SUM(E17:P17):Buggy and complicated line calculating effectiveResRate replaced with retailCost. Was somehow messing up solar fixed charges.
	# outData["BAU"]["effectiveResRate"] = (sum ([monthlyResidentialRevenue[i][1] for i in range(12)]) - sum([monthlyConsumers[i][1] for i in range(12)])*customerServiceCharge)/sum([monthlyResidentialkWhLoad[i][1] for i in range(12)])
	# E35 = E34*E28+SUM(E16:P16)*E6
	outData["BAU"]["resNonSolarRev"] = retailCost * outData["BAU"]["resNonSolarKWhSold"] + customerMonths*customerServiceCharge
	# E36 = E30*E34
	outData["BAU"]["solarResRev"] = 0
	# E37 = SUM(E48:E54)+SUM(E56:E62)-SUM(E65:E71), update after Form 7 model
	outData["BAU"]["nonPowerCosts"] = 0
	# E38 = E23-E25-E28-E30-E31
	outData["BAU"]["energyAllBal"] = 0
	# E40 = 0
	outData["BAU"]["avgMonthlyBillSolarCus"] = 0
	# E41 = E35/SUM(E16:P16)
	outData["BAU"]["avgMonthlyBillNonSolarCus"] = outData["BAU"]["resNonSolarRev"] / customerMonths
	# E42 = E63/E24, update after Form 7 model
	outData["BAU"]["costofService"] = 0
	# Solar case
	outData["Solar"] = {}
	# F27 = SUM(E15:P15)
	annualSolar = outData["Solar"]["annualSolarGen"] = math.fsum(kwh for _, kwh in outData["monthlySolarkWhGenerated"])
	# F24 = E24-F27. Roundoff in equal annual totals must not create
	# a tiny positive divisor for the cost of service.
	outData["Solar"]["totalKWhSales"] = (0 if math.isclose(totalkWhLoad, annualSolar, rel_tol=1e-15)
		else totalkWhLoad - annualSolar)
	# Line losses occur in the direction of flow. Import enough to meet demand,
	# or deliver only the surplus that reaches the bulk supplier after losses.
	deliveryFraction = totalkWhLoad / purchased
	outData["totalsolarmonthly"] = [[month, net / deliveryFraction if net >= 0 else net * deliveryFraction]
		for month, net in outData["monthlyTotalNetLoadAfterSolar"]]
	outData["Solar"]["totalKWhPurchased"] = math.fsum(net for _, net in outData["totalsolarmonthly"])
	# F25 = F23-F24
	outData["Solar"]["losses"] = (outData["Solar"]["totalKWhPurchased"] - outData["Solar"]["totalKWhSales"])
	# F26 = E26
	outData["Solar"]["effectiveLossRate"] = outData["BAU"]["effectiveLossRate"]
	# F28 = (1-E5)*E28
	outData["Solar"]["resNonSolarKWhSold"] = nonSolarFraction * outData["BAU"]["resNonSolarKWhSold"]
	# F29 = E5*E28
	outData["Solar"]["solarResDemand"] = solarFraction * outData["BAU"]["resNonSolarKWhSold"]
	# F30 = F29-F27
	outData["Solar"]["solarResSold"] = outData["Solar"]["solarResDemand"] - outData["Solar"]["annualSolarGen"]
	# F31 = E31
	outData["Solar"]["nonResKWhSold"] = outData["BAU"]["nonResKWhSold"]
	# F32 = E9*F27
	outData["Solar"]["costSolarGen"] = solarLCoE*outData["Solar"]["annualSolarGen"]
	# F33 = E33
	outData["Solar"]["nonResRev"] = outData["BAU"]["nonResRev"]
	outData["Solar"]["otherElecRevenue"] = outData["BAU"]["otherElecRevenue"]
	# F34 = E34
	outData["Solar"]["effectiveResRate"] = retailCost
	# F35 = E35*(1-E5)
	outData["Solar"]["resNonSolarRev"] = outData["BAU"]["resNonSolarRev"] * nonSolarFraction
	# F30*E34 = Solar revenue from selling at residential rate
	solarSoldRateRev = outData["Solar"]["solarResSold"] * outData["Solar"]["effectiveResRate"]
	# (E6+E7)*SUM(E16:P16)*E5 = Solar revenue from charges
	solarChargesRev = (customerServiceCharge+solarServiceCharge)*customerMonths*solarFraction
	# F36 = F30*E34+(E6+E7)*SUM(E16:P16)*E5 = solarSoldRate + solarChargesRev
	outData["Solar"]["solarResRev"] = solarSoldRateRev + solarChargesRev
	# F37 = SUM(E48:E54)+SUM(E56:E62)-SUM(E65:E71) = E37, update after Form 7 model
	outData["Solar"]["nonPowerCosts"] = 0
	# F38 = F23-F25-F28-F30-E31
	outData["Solar"]["energyAllBal"] = 0
	# F41-F43. An average bill is undefined for an empty customer class.
	outData["Solar"]["avgMonthlyBillNonSolarCus"] = (
		outData["BAU"]["avgMonthlyBillNonSolarCus"] if nonSolarFraction else None)
	solarMonths = customerMonths * solarFraction
	outData["Solar"]["avgMonthlyBillSolarSolarCus"] = (
		outData["Solar"]["costSolarGen"] / solarMonths if solarMonths else None)
	outData["Solar"]["avgMonthlyBillSolarCus"] = (
		(outData["Solar"]["solarResRev"] + outData["Solar"]["costSolarGen"]) / solarMonths
		if solarMonths else None)
	# F45 = F63/F24, update after Form 7 model
	outData["Solar"]["costofService"] = 0
	## Form 7 Model
	# E46
	outData["Solar"]["powerProExpense"] = outData["BAU"]["powerProExpense"] = float(inputDict.get("powerProExpense", 0))
	# E47 != F47
	outData["BAU"]["costPurchasedPower"] = float(inputDict.get("costPurchasedPower", 0))
	# E48
	outData["Solar"]["transExpense"] = outData["BAU"]["transExpense"] = float(inputDict.get("transExpense", 0))
	# E49
	outData["Solar"]["distriExpenseO"] = outData["BAU"]["distriExpenseO"] = float(inputDict.get("distriExpenseO", 0))
	# E50
	outData["Solar"]["distriExpenseM"] = outData["BAU"]["distriExpenseM"] = float(inputDict.get("distriExpenseM", 0))
	# E51
	outData["Solar"]["customerAccountExpense"] = outData["BAU"]["customerAccountExpense"] = float(inputDict.get("customerAccountExpense", 0))
	# E52
	outData["Solar"]["customerServiceExpense"] = outData["BAU"]["customerServiceExpense"] = float(inputDict.get("customerServiceExpense", 0))
	# E53
	outData["Solar"]["salesExpense"] = outData["BAU"]["salesExpense"] = float(inputDict.get("salesExpense", 0))
	# E54
	outData["Solar"]["adminGeneralExpense"] = outData["BAU"]["adminGeneralExpense"] = float(inputDict.get("adminGeneralExpense", 0))
	# E56
	outData["Solar"]["depreAmortiExpense"] = outData["BAU"]["depreAmortiExpense"] = float(inputDict.get("depreAmortiExpense", 0))
	# E57
	outData["Solar"]["taxExpensePG"] = outData["BAU"]["taxExpensePG"] = float(inputDict.get("taxExpensePG", 0))
	# E58
	outData["Solar"]["taxExpense"] = outData["BAU"]["taxExpense"] = float(inputDict.get("taxExpense", 0))
	# E59
	outData["Solar"]["interestLongTerm"] = outData["BAU"]["interestLongTerm"] = float(inputDict.get("interestLongTerm", 0))
	# E60
	outData["Solar"]["interestConstruction"] = outData["BAU"]["interestConstruction"] = float(inputDict.get("interestConstruction", 0))
	# E61
	outData["Solar"]["interestExpense"] = outData["BAU"]["interestExpense"] = float(inputDict.get("interestExpense", 0))
	# E62
	outData["Solar"]["otherDeductions"] = outData["BAU"]["otherDeductions"] = float(inputDict.get("otherDeductions", 0))
	# E65
	outData["Solar"]["nonOpMarginInterest"] = outData["BAU"]["nonOpMarginInterest"] = float(inputDict.get("nonOpMarginInterest", 0))
	# E66
	outData["Solar"]["fundsUsedConstruc"] = outData["BAU"]["fundsUsedConstruc"] = float(inputDict.get("fundsUsedConstruc", 0))
	# E67
	outData["Solar"]["incomeEquityInvest"] = outData["BAU"]["incomeEquityInvest"] = float(inputDict.get("incomeEquityInvest", 0))
	# E68
	outData["Solar"]["nonOpMarginOther"] = outData["BAU"]["nonOpMarginOther"] = float(inputDict.get("nonOpMarginOther", 0))
	# E69
	outData["Solar"]["genTransCapCredits"] = outData["BAU"]["genTransCapCredits"] = float(inputDict.get("genTransCapCredits", 0))
	# E70
	outData["Solar"]["otherCapCreditsPatroDivident"] = outData["BAU"]["otherCapCreditsPatroDivident"] = float(inputDict.get("otherCapCreditsPatroDivident", 0))
	# E71
	outData["Solar"]["extraItems"] = outData["BAU"]["extraItems"] = float(inputDict.get("extraItems", 0))
	# Calculation
	# E45 = SUM(E20:P20)+E10
	outData["BAU"]["operRevPatroCap"] = salesRevenue + outData["BAU"]["otherElecRevenue"]
	# E55 = SUM(E46:E54)
	outData["BAU"]["totalOMExpense"] = float(inputDict.get("powerProExpense")) \
		+ float(inputDict.get("costPurchasedPower")) \
		+ float(inputDict.get("transExpense")) \
		+ float(inputDict.get("distriExpenseO")) \
		+ float(inputDict.get("distriExpenseM")) \
		+ float(inputDict.get("customerAccountExpense")) \
		+ float(inputDict.get("customerServiceExpense")) \
		+ float(inputDict.get("salesExpense"))  \
		+ float(inputDict.get("adminGeneralExpense"))
	# E63 = SUM(E55:E62)
	outData["BAU"]["totalCostElecService"] = outData["BAU"]["totalOMExpense"] \
		+ float(inputDict.get("depreAmortiExpense"))\
		+ float(inputDict.get("taxExpensePG"))\
		+ float(inputDict.get("taxExpense"))\
		+ float(inputDict.get("interestLongTerm"))\
		+ float(inputDict.get("interestExpense"))\
		+ float(inputDict.get("interestConstruction"))\
		+ outData["BAU"]["otherDeductions"]
	# E64 = E45-E63
	outData["BAU"]["patCapOperMargins"] = outData["BAU"]["operRevPatroCap"] - outData["BAU"]["totalCostElecService"]
	# E72 = SUM(E64:E71)
	outData["BAU"]["patCapital"] = outData["BAU"]["patCapOperMargins"]\
		+ float(inputDict.get("nonOpMarginInterest"))\
		+ float(inputDict.get("fundsUsedConstruc"))\
		+ float(inputDict.get("incomeEquityInvest"))\
		+ float(inputDict.get("nonOpMarginOther"))\
		+ float(inputDict.get("genTransCapCredits"))\
		+ float(inputDict.get("otherCapCreditsPatroDivident"))\
		+ float(inputDict.get("extraItems"))
	# F48 = E48-F27*E34+SUM(E16:P16)*E5*E7
	outData["Solar"]["operRevPatroCap"] = outData["BAU"]["operRevPatroCap"] - retailCost * outData["Solar"]["annualSolarGen"] + customerMonths*solarFraction*solarServiceCharge
	# F47 = (F23)*E8
	inputDict["costofPower"] = float(inputDict.get("costPurchasedPower", 0)) / purchased
	outData["Solar"]["costPurchasedPower"] = outData["Solar"]["totalKWhPurchased"] * float(inputDict.get("costofPower", 0))
	inputDict["costofPower"] = round(inputDict["costofPower"],3)
	# F55 = SUM(F46:F54)
	outData["Solar"]["totalOMExpense"] = outData["Solar"]["powerProExpense"]\
		+ outData["Solar"]["costPurchasedPower"]\
		+ outData["Solar"]["transExpense"]\
		+ outData["Solar"]["distriExpenseO"]\
		+ outData["Solar"]["distriExpenseM"]\
		+ outData["Solar"]["customerAccountExpense"]\
		+ outData["Solar"]["customerServiceExpense"]\
		+ outData["Solar"]["salesExpense"]\
		+ outData["Solar"]["adminGeneralExpense"]
	# F63 = E63
	outData["Solar"]["totalCostElecService"] = outData["Solar"]["totalOMExpense"]\
		+ outData["Solar"]["depreAmortiExpense"]\
		+ outData["Solar"]["taxExpensePG"]\
		+ outData["Solar"]["taxExpense"]\
		+ outData["Solar"]["interestLongTerm"]\
		+ outData["Solar"]["interestConstruction"]\
		+ outData["Solar"]["interestExpense"]\
		+ outData["Solar"]["otherDeductions"]
	# F64 = F45 - F63
	outData["Solar"]["patCapOperMargins"] = outData["Solar"]["operRevPatroCap"] - outData["Solar"]["totalCostElecService"]
	# F72 = SUM(F64:F71)
	outData["Solar"]["patCapital"] = outData["Solar"]["patCapOperMargins"]\
		+ outData["Solar"]["nonOpMarginInterest"]\
		+ outData["Solar"]["fundsUsedConstruc"]\
		+ outData["Solar"]["incomeEquityInvest"]\
		+ outData["Solar"]["nonOpMarginOther"]\
		+ outData["Solar"]["genTransCapCredits"]\
		+ outData["Solar"]["otherCapCreditsPatroDivident"]\
		+ outData["Solar"]["extraItems"]
	# E37 = SUM(E48:E54)+SUM(E56:E62)-SUM(E65:E71), update after Form 7 model
	outData["BAU"]["nonPowerCosts"] = outData["BAU"]["transExpense"] \
		+ outData["BAU"]["distriExpenseO"] \
		+ outData["BAU"]["distriExpenseM"] \
		+ outData["BAU"]["customerAccountExpense"] \
		+ outData["BAU"]["customerServiceExpense"] \
		+ outData["BAU"]["salesExpense"] \
		+ outData["BAU"]["adminGeneralExpense"] \
		+ outData["BAU"]["depreAmortiExpense"] \
		+ outData["BAU"]["taxExpensePG"] \
		+ outData["BAU"]["taxExpense"] \
		+ outData["BAU"]["interestLongTerm"] \
		+ outData["BAU"]["interestConstruction"] \
		+ outData["BAU"]["interestExpense"] \
		+ outData["BAU"]["otherDeductions"] \
		- (outData["BAU"]["nonOpMarginInterest"] \
		+ outData["BAU"]["fundsUsedConstruc"] \
		+ outData["BAU"]["incomeEquityInvest"] \
		+ outData["BAU"]["nonOpMarginOther"] \
		+ outData["BAU"]["genTransCapCredits"] \
		+ outData["BAU"]["otherCapCreditsPatroDivident"] \
		+ outData["BAU"]["extraItems"])
	# E42 = E63/E24, update after Form 7 model
	outData["BAU"]["costofService"] = outData["BAU"]["totalCostElecService"] / outData["BAU"]["totalKWhSales"]
	# F37 = SUM(E48:E54)+SUM(E56:E62)-SUM(E65:E71) = E37, update after Form 7 model
	outData["Solar"]["nonPowerCosts"] = outData["BAU"]["nonPowerCosts"]
	# F42 = F63/F24, update after Form 7 model
	outData["Solar"]["costofService"] = (
		outData["Solar"]["totalCostElecService"] / outData["Solar"]["totalKWhSales"]
		if outData["Solar"]["totalKWhSales"] > 0 else None)
	# Reconcile tariff-based customer receipts to the costs and margins in Form 7.
	for case in (outData["BAU"], outData["Solar"]):
		receipts = case["solarResRev"] + case["nonResRev"] + case["resNonSolarRev"] + case["otherElecRevenue"]
		case["dollarAllBal"] = receipts - (case["costPurchasedPower"] + case["powerProExpense"]
			+ case["patCapital"] + case["nonPowerCosts"])
	# Stdout/stderr.
	outData["stdout"] = "Success"
	outData["stderr"] = ""
	return outData

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	monthlyData = {
	"janSale": "46668", "janKWh": "64467874", "janRev": "8093137", "janKWhT": "85628959", "janRevT": "10464278",
	"febSale": "46724", "febKWh": "66646882", "febRev": "8812203", "febKWhT": "89818661", "febRevT": "11508047",
	"marSale": "46876", "marKWh": "62467031", "marRev": "8277498", "marKWhT": "84780954", "marRevT": "10874720",
	"aprSale": "46858", "aprKWh": "49781827", "aprRev": "6664021", "aprKWhT": "70552865", "aprRevT": "9122130",
	"maySale": "46919", "mayKWh": "41078029", "mayRev": "5567683", "mayKWhT": "63397699", "mayRevT": "8214078",
	"junSale": "46977", "junKWh": "40835343", "junRev": "5528717", "junKWhT": "64781785", "junRevT": "8332117",
	"julSale": "47013", "julKWh": "58018686", "julRev": "7585330", "julKWhT": "86140915", "julRevT": "10793395",
	"augSale": "47114", "augKWh": "67825037", "augRev": "8836269", "augKWhT": "98032727", "augRevT": "12219454",
	"sepSale": "47140", "sepKWh": "59707578", "sepRev": "7809767", "sepKWhT": "88193645", "sepRevT": "11052318",
	"octSale": "47088", "octKWh": "46451858", "octRev": "6146975", "octKWhT": "70425336", "octRevT": "8936767",
	"novSale": "47173", "novKWh": "41668828", "novRev": "5551288", "novKWhT": "65008851", "novRevT": "8228072",
	"decSale": "47081", "decKWh": "53354283", "decRev": "7014717", "decKWhT": "73335526", "decRevT": "9385203" }
	defaultInputs = {
		"modelType": modelName,
		"latitude": "33.2164",
		"longitude": "-97.1292",
		"runTime": "",
		# Single data point
		"systemSize": "10",
		"resPenetration": "5",
		"customServiceCharge": "20",
		"solarServiceCharge": "0",
		"solarLCoE": "0.09",
		"otherElecRevenue": "1544165",
		"totalKWhPurchased": "999330657",
		"retailCost": "0.10",
		# Form 7 data
		"powerProExpense": "0",
		"costPurchasedPower": "80466749",
		"transExpense": "15027",
		"distriExpenseO": "5294026",
		"distriExpenseM": "5535844",
		"customerAccountExpense": "4426441",
		"customerServiceExpense": "643418",
		"salesExpense": "127084",
		"adminGeneralExpense": "8264362",
		"depreAmortiExpense": "8975862",
		"taxExpensePG": "0",
		"taxExpense": "197924",
		"interestLongTerm": "10195988",
		"interestConstruction": "0",
		"interestExpense": "209969",
		"otherDeductions": "126640",
		"nonOpMarginInterest": "123401",
		"fundsUsedConstruc":"0",
		"incomeEquityInvest":"0",
		"nonOpMarginOther": "811043",
		"genTransCapCredits": "1015764",
		"otherCapCreditsPatroDivident": "1135379",
		"extraItems":"0" }
	for key in monthlyData:
		defaultInputs[key] = monthlyData[key]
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
