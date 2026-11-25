## Introduction

The solarCashflow model shows a distribution cooperative how member-owned rooftop solar would change one year of its finances. It compares a business-as-usual (BAU) year, built from the co-op's RUS Form 7 data, with the same year in which a chosen share of residential members have rooftop PV. For both cases it reports energy purchased from the G&T, revenue, the Form 7 Part A statement of operations, the cost of service in $/kWh, and the average monthly bills of solar and non-solar residential members.

The model is meant for co-op finance and rates staff. Solar output for one average residential system comes from PySAM PVWatts v8 (through the OMF wrapper in `omf/solvers/pysam`), run on a typical meteorological year (TMY) of hourly weather from the NSRDB GOES TMY v4 data set, downloaded from the National Laboratory of the Rockies (NLR) developer API. All financial calculations are plain arithmetic on the Form 7 inputs.

## Walkthrough

### Running the example

On the OMF home page, choose **solarCashflow** from the New Model menu and give the model a name. The default inputs are one year of Form 7 data for a distribution co-op of about 47,000 residential members that sold about 940 GWh in total and purchased about 999 GWh. The site is near Denton, Texas (latitude 33.2164, longitude -97.1292), the average rooftop system is 10 kW DC, and 5% of residential members have solar. There are no file uploads; every value is typed into the form. Click **Run Model**. The run needs an internet connection to download the weather data.

Before using your own data, have the co-op's Form 7 (Financial and Operating Report, Electric Distribution) on hand. Part A column b supplies the statement-of-operations fields, and the monthly sales table supplies the 12-month grid. Enter percentages as whole numbers (5, not 0.05).

### Inputs

**Solar System Parameters**

| Input | Default | Units | Description |
|---|---|---|---|
| Latitude (`latitude`) | 33.2164 | decimal degrees | Site latitude for the weather download and PVWatts run. |
| Longitude (`longitude`) | -97.1292 | decimal degrees | Site longitude. Negative for the western hemisphere. |
| System Size (kWp-DC) (`systemSize`) | 10 | kW DC | Average residential PV system size in the service territory. Must be a whole number in the current code (see Assumptions and Limitations). |
| Residential Customers With Solar (%) (`resPenetration`) | 5 | % | Share of residential members who own a PV system, 0 to 100. |

**Financial Variables**

| Input | Default | Units | Description |
|---|---|---|---|
| Retail Energy Cost ($/kWh) (`retailCost`) | 0.10 | $/kWh | Residential energy rate. It is also the rate at which solar generation offsets the solar members' purchases (net metering at retail). |
| Average Cost of Purchased Power ($/kWh) (`costofPower`) | blank until the first run | $/kWh | Read-only. After a run it shows A.3.b Cost of Purchased Power divided by L.5.c TOTAL kWh Purchased, rounded to three decimals (0.081 for the defaults). The model always recalculates it; anything shown here is not used as an input. The field's tooltip gives the formula as Form 7 R.17.m/R.15.m, but the code uses A.3.b / L.5.c. |
| Solar Service Charge ($/month) (`solarServiceCharge`) | 0 | $/month | Extra monthly charge for each residential member with solar. |
| Solar Levelized Cost of Energy ($/kWh) (`solarLCoE`) | 0.09 | $/kWh | Solar members' own cost of the energy from their PV. It is added to the solar members' average bill and shown as the dollar flow to the Solar node; it does not change the co-op's costs or cost of service. |
| Customer Service Charge ($) (`customServiceCharge`) | 20 | $/month | Fixed monthly charge per residential member. |

**Form 7 Financial Variables** (annual dollars from Form 7 Part A, column b; negative values are allowed)

| Input | Field | Default ($) |
|---|---|---|
| A.2.b Power Production Expense | `powerProExpense` | 0 |
| A.3.b Cost of Purchased Power | `costPurchasedPower` | 80,466,749 |
| A.4.b Transmission Expense | `transExpense` | 15,027 |
| A.5.b Distribution Expense - Operation | `distriExpenseO` | 5,294,026 |
| A.6.b Distribution Expense - Maintenance | `distriExpenseM` | 5,535,844 |
| A.7.b Customer Accounts Expense | `customerAccountExpense` | 4,426,441 |
| A.8.b Customer Service and Informational Expense | `customerServiceExpense` | 643,418 |
| A.9.b Sales Expense | `salesExpense` | 127,084 |
| A.10.b Administrative and General Expense | `adminGeneralExpense` | 8,264,362 |
| A.12.b Depreciation and Amortization Expense | `depreAmortiExpense` | 8,975,862 |
| A.13.b Tax Expense - Property & Gross Receipts | `taxExpensePG` | 0 |
| A.14.b Tax Expense - Other | `taxExpense` | 197,924 |
| A.15.b Interest on Long-Term Debt | `interestLongTerm` | 10,195,988 |
| A.16.b Interest Charged to Construction - Credit | `interestConstruction` | 0 |
| A.17.b Interest Expense - Other | `interestExpense` | 209,969 |
| A.18.b Other Deductions | `otherDeductions` | 126,640 |
| A.21.b Non Operating Margins - Interest | `nonOpMarginInterest` | 123,401 |
| A.22.b Allowance for Funds Used During Construction | `fundsUsedConstruc` | 0 |
| A.23.b Income (Loss) from Equity Investments | `incomeEquityInvest` | 0 |
| A.24.b Non Operating Margins - Other | `nonOpMarginOther` | 811,043 |
| A.25.b Generation and Transmission Capital Credits | `genTransCapCredits` | 1,015,764 |
| A.26.b Other Capital Credits and Patronage Dividends | `otherCapCreditsPatroDivident` | 1,135,379 |
| A.27.b Extraordinary Items | `extraItems` | 0 |

**Form 7 Table O (a.k.a. R) Variables**

A grid with one column per month (Jan to Dec) and five rows. Each cell's field name is the three-letter month in lower case followed by a suffix, for example `janSale`, `febKWh`, `decRevT`.

| Row label | Field suffix | Units | January default | Annual total of defaults |
|---|---|---|---|---|
| Residential Consumers Served | `Sale` | members | 46,668 | 563,631 member-months |
| Residential KWh Sold | `KWh` | kWh | 64,467,874 | 652,303,256 |
| Residential Revenue | `Rev` | $ | 8,093,137 | - |
| Total KWh Sold | `KWhT` | kWh | 85,628,959 | 940,097,923 |
| Total Revenue | `RevT` | $ | 10,464,278 | - |

Below the grid:

| Input | Default | Units | Description |
|---|---|---|---|
| Form 7.R.13.TOTAL Other Electric Revenue. (`otherElecRevenue`) | 1,544,165 | $ | Other electric revenue for the year. |
| Form 7.L.5.c TOTAL kWh Purchased (`totalKWhPurchased`) | 999,330,657 | kWh | Total energy purchased for the year. With the default sales this gives a loss rate of about 5.9%. |

### Outputs

**Hourly Solar Generation Per Generator.** Hourly AC output in watts of one average residential system for a year, with a dashed Nameplate line at the System Size. The time axis is labeled with 2013 dates.

**Monthly Utility Energy Consumption.** Stacked monthly columns in kWh (the axis is labeled Wh, but the values are kWh):

- From Solar: residential PV generation, equal to one system's monthly output x that month's residential consumers x the solar percentage.
- From G&T: energy the co-op must buy, equal to (total kWh sold - From Solar) / (1 - loss rate).

**Annual Cash and Power Flows.** A diagram of the solar case. Orange arrows are energy (MWh) and green arrows are money ($):

- G&T or Other Power Suppliers: energy purchased and its cost.
- Technical Losses: energy lost between purchase and sale.
- Non-Power Costs: Form 7 lines A.4 to A.10 and A.12 to A.18 (every expense line except A.2 Power Production Expense and A.3 Cost of Purchased Power), less lines A.21 to A.27 (non-operating margins, capital credits and extraordinary items). The BAU value is shown; it is the same in both cases.
- Patronage Capital: A.28 Patronage Capital or Margins in the solar case.
- Solar: residential PV generation (MWh) and its cost to members at the Solar Levelized Cost of Energy ($).
- Solar Res. Consumers, Non-Solar Res. Consumers and C&I Consumers: energy sold to each group and the revenue from it. The two residential boxes also show each group's average monthly bill in $/month. For solar members the energy sold is their consumption minus their generation; a negative value means net export.
- Distribution Utility: "BAU Costs" and "Solar Costs" give the cost of service in $/kWh (total cost of electric service divided by kWh sold) for each case.

**Form 7.A Statement of Operations - Business as Usual Versus Residential Solar.** Lines 7.A.1.b to 7.A.28.b for both cases, in dollars. Underlined BAU cells come directly from the inputs; the rest are calculated. In the solar case only line 1 (operating revenue), line 3 (cost of purchased power) and the totals that depend on them change.

**Monthly Data Table.** A Month header row, then one row each for: No. Consumer Served, Single Residential PV System Generation (kWh), Total Residential PV Generation (kWh), KWh Sold (residential), Revenue (residential, $), Total KWh Sold, and Total Revenue from Sales of Electric Energy ($). The two generation rows are calculated; the consumers row and the last four rows repeat the Table O inputs. Values are rounded to whole numbers.

**Irradiance.** Hourly plane-of-array irradiance in W/m^2. A Global Horizontal Irradiance series is listed in the legend but is always empty (see Assumptions and Limitations).

**Other Climate Variables.** Hourly ambient temperature, cell temperature and wind speed (m/s). The temperature series are labeled (F) but the values are degrees Celsius as reported by PVWatts.

**Raw Input and Output Files.** Links to the model's input and output files, including the downloaded weather file `output_tmy_data.csv`.

## Methodology

1. **PV output.** The model downloads hourly NSRDB GOES TMY v4 data (DNI, DHI, GHI, wind speed and air temperature) for the entered location and runs PySAM PVWatts v8 for one system of the entered size. The form does not set the array design, so the wrapper defaults apply: 1-axis tracking (array type 2), tilt 45 degrees, azimuth 180 degrees, rotation limit 45 degrees, DC losses 15.53%, inverter efficiency 96%, thin-film module type. Hourly AC output is summed by month and rounded to two significant figures.
2. **Residential solar.** Monthly solar kWh = one system's monthly kWh x residential consumers served that month x (penetration / 100). Annual solar S is the sum of the 12 months.
3. **Energy balance.**
   - Loss rate L = (L.5.c kWh purchased - total kWh sold) / kWh purchased.
   - Solar case: total kWh sold falls by S, and kWh purchased = solar-case kWh sold / (1 - L).
   - Non-solar residential kWh = (1 - penetration) x residential kWh sold. Solar members' consumption = penetration x residential kWh sold, and their net purchases = that consumption - S.
   - C&I (non-residential) kWh = total kWh sold - residential kWh sold, the same in both cases.
4. **Power cost.** Average cost of power = A.3.b / L.5.c. Solar-case cost of purchased power = solar-case kWh purchased x average cost of power. All other expense lines are the same in both cases.
5. **Revenue.**
   - BAU operating revenue (7.A.1.b) = sum of monthly Total Revenue + Other Electric Revenue.
   - Solar-case operating revenue = BAU revenue - retail rate x S + residential member-months x penetration x solar service charge.
   - Residential revenue used for the diagram and bills is calculated from the rate, not taken from the Residential Revenue row: retail rate x residential kWh + member-months x customer service charge. In the solar case non-solar members get (1 - penetration) of this. Solar members pay retail rate x net purchases + member-months x penetration x (customer service charge + solar service charge).
   - C&I revenue = sum of Total Revenue - sum of Residential Revenue + Other Electric Revenue.
6. **Average monthly bills.** Non-solar members: non-solar residential revenue / (member-months x (1 - penetration)). Solar members: retail rate x net purchases / (member-months x penetration) + customer service charge + solar service charge + solar LCOE x S / (member-months x penetration). If penetration is 0, the solar-case bills are shown as 0.
7. **Form 7 Part A.** 7.A.11 = sum of lines 2 to 10; 7.A.19 = line 11 + lines 12 to 18; 7.A.20 = line 1 - line 19; 7.A.28 = line 20 + lines 21 to 27.
8. **Cost of service.** Total cost of electric service (7.A.19) / total kWh sold, for each case.

## Assumptions and Limitations

- **One year only.** There is no projection of adoption growth, rate changes or degradation.
- **Identical members.** Every solar member has a system of the same size and the same consumption share.
- **Net metering at retail.** Solar generation offsets members' purchases at the full retail rate, netted over the year. There is no export rate, value-of-solar rate or hourly netting option.
- **Power cost at average energy cost.** Avoided purchases are valued at A.3.b / L.5.c. Demand, capacity and transmission charges, and the time of day of solar output, are not modeled.
- **Non-power costs fixed.** Distribution, administrative, depreciation, interest and tax lines do not change with solar.
- **PV design.** The array is simulated with 1-axis tracking, which is not typical of rooftop systems and gives more output than a fixed roof-mounted array. Tilt, azimuth and losses cannot be changed from the form.
- **Whole-number system size.** The form accepts a decimal such as 7.5, but the PV wrapper converts the size with an integer conversion of the text, so a decimal entry makes the run fail.
- **Rounding.** Each month's single-system generation is rounded to two significant figures before it is used in every revenue and cost result, which can change each month's generation by up to about 5 percent.
- **Residential Revenue row.** The monthly Residential Revenue inputs affect only the C&I revenue (total minus residential) and the Monthly Data Table. Residential revenue in the diagram and the bills is recalculated from the retail rate and customer service charge.
- **Irradiance chart.** The Global Horizontal Irradiance series is always empty because the page looks for a data key that the model does not write.
- **Labels.** The Monthly Utility Energy Consumption axis says Wh but the values are kWh; climate temperatures are labeled (F) but are degrees Celsius.
- **Weather.** Results use a single typical meteorological year. Each run downloads weather from the NLR developer API, so an internet connection is required; if the request fails the run stops with an error that begins "nlr_get_nsrdb_data() :: API Request Failed" and gives the HTTP status code.

## Related Models

- [solarConsumer](Models-~-solarConsumer.md): the member-side view, comparing a member's lifetime cost of rooftop, third-party and community solar against no solar.
- [solarFinancial](Models-~-solarFinancial.md): cash flow and payback for a solar system from the owner's point of view.
- [pvWatts](Models-~-pvWatts.md): runs the same PVWatts and NSRDB weather step with adjustable array settings.
- [derUtilityCost](Models-~-derUtilityCost.md): the utility-side cost and benefit of DER programs such as batteries and generators (hidden model).
