## Introduction

The solarFinancial model estimates how much energy a PV system will produce in a year and what it is worth or costs over the system's life. It has two modes:

- **Owner Cash Flow** (the default) values the energy at a retail rate, subtracts installation and operations and maintenance (O&M) costs, adds any solar renewable energy credit (SREC) income, and reports return on investment (ROI), net present value (NPV) and internal rate of return (IRR). It is meant for quick screening of a solar project's economics by utilities, co-ops and other owners.
- **Utility-Scale Financing** is a screening tool for a cooperative that is considering a utility-scale solar plant. It answers two questions: roughly what would the plant cost to build, and what would its energy cost per MWh over a 25-year analysis under five ways of paying for it (Direct Loan, NCREBs Financing, Lease Buyback, Tax Equity Flip, and a third-party PPA for comparison)? It also reports what community-solar subscribers would have to pay per panel to cover the plant's cost. Its cost and financing calculations are a Python port of the SUNDA Solar Costing and Financing Screening Tool, an Excel workbook from NRECA's SUNDA (Solar Utility Network Deployment Acceleration) project. Its cost defaults and financing structures date from the 2015 SUNDA tool and have not been updated since; see [Assumptions and Limitations](#assumptions-and-limitations) before relying on the results.

Utility-Scale Financing replaces the former solarSunda model: saved solarSunda models open as solarFinancial models in Utility-Scale Financing mode, with their inputs and results.

In both modes, energy production comes from NLR's PVWatts version 8, run through the PySAM library (`PySAM.Pvwattsv8`, wrapped in `omf/solvers/pysam`), on NSRDB GOES typical meteorological year (TMY) v4.0.0 weather downloaded from the NLR developer API for the entered location. An internet connection is required. The financial calculations use `numpy_financial` for NPV, loan payments and IRR.

## Walkthrough

### Running the example

Choose **solarFinancial** from the New Model menu on the OMF home page and give the model a name. The model opens in Owner Cash Flow mode. The default inputs describe a 100 kW-DC fixed, south-facing array tilted at 45 degrees at latitude 33.2164, longitude -97.1292 (near Denton, Texas), with a 75 kW-AC inverter, a $100,000 installation cost, $1,000 per year O&M, a $0.10/kWh retail rate and a 30-year life. The simulation covers a full year (8,760 hours from January 1). No input files are needed. Click **Run Model**.

Enter percentages as whole numbers (5, not 0.05). After a run you can use **Share**, **Duplicate** and **Run Model** again to compare scenarios.

### Running a utility-scale financing analysis

1. Set **Mode** to Utility-Scale Financing. The form then shows the construction cost, financing and PPA inputs in place of the owner cash flow ones. Their defaults are those of the SUNDA 1 MW-AC template plant: 6 acres of co-op-owned land, 2015-era equipment and labor costs, a 2.32% discount rate and a 2% loan.
2. The site and system inputs that both modes share keep their values when you switch. The former solarSunda example, the template plant, also has an Inverter Size of 1000 kW-AC, an Inverter & Transformer Efficiency of 96%, a Tilt of 0 and an Annual Array Degradation of 0.8%. Enter these to reproduce it. With the owner defaults left in place, the plant would have a 75 kW-AC inverter, which clips most of its output.
3. Click **Run Model**. The run downloads TMY weather, runs PVWatts for one year at hourly resolution, and then runs the cost and financing calculations.

The System Size input is currently overridden in this mode: every run uses 750 kW-DC (see [Assumptions and Limitations](#assumptions-and-limitations)).

### Inputs

**Mode**

| Input | Default | Options | Description |
|---|---|---|---|
| Mode (`mode`) | Owner Cash Flow (`cashFlow`) | Owner Cash Flow (`cashFlow`), Utility-Scale Financing (`sunda`) | The analysis to run. The form shows only the chosen mode's inputs; the other mode's inputs keep their values. |

**Solar System Parameters**

| Input | Default | Units | Description |
|---|---|---|---|
| Latitude (`latitude`) | 33.2164 | decimal degrees | Site latitude; positive is north. |
| Longitude (`longitude`) | -97.1292 | decimal degrees | Site longitude; negative is west. |
| System Size (kWp-DC) (`systemSize`) | 100 | kW-DC | DC nameplate rating of the array. Must be a whole number (see Limitations). Utility-Scale Financing ignores it and uses 750 kW-DC instead. |
| Inverter Size (kW-AC) (`inverterSize`) | 75 | kW-AC | In Owner Cash Flow, used only to show inverter clipping on the hourly chart and the Percentage Clipping value; it does not change the energy or dollar results (see Limitations). In Utility-Scale Financing it is the plant's total inverter capacity: it sets the number of 500 kW inverters, the switchgear tier, the balance-of-system cost, the clipping limit and the capacity factor denominator. There it must be greater than 0: the form accepts 0, but the run then stops with an error. |
| Inverter & Transformer Efficiency (%) (`inverterEfficiency`) | 92 | % | Combined DC-to-AC conversion efficiency passed to PVWatts. The run fails unless the value is greater than 90 and at most 99.5. |
| Non-Inverter Efficiency (%) (`nonInverterEfficiency`) | 87 | % | Utility-Scale Financing only. Intended to cover soiling, shading, wiring and similar losses. Currently has no effect; PVWatts uses a fixed 15.53% system loss. |
| Projected Life of System (Years) (`lifeSpan`) | 30 | years | Owner Cash Flow only. Number of years in the cash flow. Utility-Scale Financing always analyzes 25 years. |

**Financial Variables** (Owner Cash Flow)

| Input | Default | Units | Description |
|---|---|---|---|
| Retail Energy Cost ($/kWh) (`retailCost`) | 0.10 | $/kWh | Value of each kWh produced. Held constant for the whole life. |
| Discount Rate (%) (`discountRate`) | 7 | % per year | Rate used for NPV. |
| SREC Cashflow (`srecCashFlow`) | 5,5,3,3,2 | $ per year | Comma-separated SREC income for years 1, 2, 3, and so on. Years not listed get 0. The form currently accepts only single-digit values (see Limitations). |
| Installation Cost ($) (`installCost`) | 100000 | $ | Full purchase cost, paid in year 1. |
| Op. and Maint. Cost ($) (`omCost`) | 1000 | $ per year | O&M cost charged in every year of the life. |

**Construction Costs** (Utility-Scale Financing)

| Input | Default | Units | Description |
|---|---|---|---|
| Land (acres) (`landAmount`) | 6 | acres | Site area. Drives surveying, fencing, grading, landscaping and construction-equipment costs, and land cost or lease. |
| Land Acquisition (`landOwnership`) | Owned | choice | Owned: no land cost. Purchased: Land Cost x acres is added to the up-front cost. Leased: Land Cost x acres is charged every year as a lease, escalating 1% per year. |
| Land Cost ($/acre) (`costAcre`) | 10,000 | $/acre | Purchase price per acre, or annual lease per acre when Leased. |
| Module Cost ($/Wp) (`moduleCost`) | 0.70 | $/W-DC | PV module price. |
| Racking Cost ($/Wp) (`rackCost`) | 0.137 | $/W-DC | Racking price. |
| Inverter Unit Cost ($) (`inverterCost`) | 107,000 | $ per inverter | Price of each inverter. The model always assumes 500 kW-AC units: count = ceiling(AC kW / 500). |
| Mechanical Labor ($/hr) (`mechLabor`) | 35 | $/hour | Applied to 239.98 fixed hours of blueprints, mobilization and mobilization material in site preparation. |
| Electrical Labor ($/hr) (`elecLabor`) | 50 | $/hour | Applied to 317 fixed hours of electrical installation. |
| Project Management Cost ($) (`pmCost`) | 15,000 | $ | Co-op time and expense; added to design costs. |
| Interconnect Costs ($) (`interCost`) | 25,000 | $ | Connection from the plant's medium-voltage transformer to the substation. Added to the installed cost after development fees. |
| Development Costs (%) (`devCost`) | 2 | % of construction cost | Consulting, legal and banking fees. |
| EPC Markup (%) (`EPCRate`) | 3 | % of hardware cost | Engineering, procurement and construction contractor markup. |

**Financing Information** (Utility-Scale Financing)

| Input | Default | Units | Description |
|---|---|---|---|
| Discount Rate (%) (`discRate`) | 2.32 | %/year | Co-op cost of capital. Used to discount both costs and energy in every levelized cost. |
| Loan Interest Rate (%) (`loanRate`) | 2.00 | %/year | Rate on the 25-year level-payment loan in the Direct Loan case. |
| NCREB Tax Credit Rate (%) (`NCREBRate`) | 4.06 | %/year | Treasury rate used for the NCREB 70% interest credit. The borrowing rate is 1.1 times this value. |
| Lease Buyback Rate (%) (`taxLeaseRate`) | -4.63 | %/year | Effective lease rate in the Lease Buyback case. Negative values are allowed. |
| Targeted Tax Equity Return (%) (`taxEquityReturn`) | 8.50 | % | After-tax IRR the tax-equity investor must reach in the Tax Equity Flip case. It must be greater than 0, or the run fails. |
| Distribution Adder ($/kWH) (`distAdder`) | 0 | $/MWh (see note) | Cost of delivering the plant's energy to members, so the result can be compared with a retail rate. The label says $/kWh, but the value is multiplied by annual MWh, so enter it in $/MWh. |

**PPA Information** (Utility-Scale Financing)

| Input | Default | Units | Description |
|---|---|---|---|
| First year energy cost ($/MWh) (`firstYearEnergyCostPPA`) | 57.5 | $/MWh | Price of a third-party PPA in year 1. Set to 0 if no comparison is needed. |
| Annual Escalation Rate (%) (`annualEscRatePPA`) | 3 | %/year | Yearly escalation of the PPA price. |

**Advanced Options**

Tilt, Azimuth and Annual Array Degradation apply in both modes; the other advanced options apply to Owner Cash Flow only.

| Input | Default | Units | Description |
|---|---|---|---|
| Max Power Temperature Coefficient (%/°C) (`gamma`) | -0.45 | %/°C | Not used by the calculation (see Limitations). |
| Tracker Rotation Limit (degrees) (`rotlim`) | 45 | degrees | Maximum tracker rotation from horizontal. Only affects tracking arrays. |
| Tracking Mode (`trackingMode`) | Fixed (value 0) | - | Options: Fixed, 1 Axis, 2 Axis, Azimuth Axis. Only "Fixed" runs what its label says (see Limitations). |
| Tilt (degrees) (`tilt`) | 45 | degrees | Panel tilt from horizontal, whole numbers 0 to 90. For a 1-axis tracker, which Utility-Scale Financing always runs, this is the axis tilt. |
| Azimuth (degrees) (`azimuth`) | 180 | degrees | Direction the array faces, 0 to 360. 180 is due south. |
| PV Module Derate (%) (`pvModuleDerate`) | 100 | % | Loss factor; see the derate note below. |
| Annual Array Degradation (%) (`degradation`) | 0.5 | % per year | Decline in output each year. Owner Cash Flow applies it linearly; Utility-Scale Financing compounds it: year *n* output = year 1 output x (1 - degradation)^(n-1). |
| Mismatch Derate (%) (`mismatch`) | 98 | % | Losses from small differences between modules. |
| Diodes/Connection Derate (%) (`diodes`) | 99.5 | % | Losses in diodes and electrical connections. |
| DC Wiring Derate (%) (`dcWiring`) | 98 | % | Resistive losses in DC wiring. |
| AC Wiring Derate (%) (`acWiring`) | 99 | % | Resistive losses between the inverter and the service connection. |
| Soiling Derate (%) (`soiling`) | 95 | % | Losses from dirt, snow and other material on the modules. |
| Shading Derate (%) (`shading`) | 100 | % | Losses from shading by nearby objects or other rows. |
| System Availibility Derate (`sysAvail`) | 100 | % | Losses from downtime for maintenance and outages. |
| Age Derate (`age`) | 100 | % | Losses from module aging. Annual degradation is entered separately above. |
| Simulation Start Date (YYYY-MM-DD) (`simStartDate`) | 2013-01-01 | date | Start of the simulated window. The year only labels the timestamps. |
| Simulation Length (`simLength`) | 8760 | steps | Number of time steps. Leave at 8760 hours (or 365 days) so the financial results represent one year. |
| Length Units (`simLengthUnits`) | Hours | - | Minutes, Hours or Days. |

Derates are entered as the percentage of output kept (100 means no loss). The model multiplies all nine derates together and passes the remainder to PVWatts as its total system loss. With the defaults, 0.98 x 0.995 x 0.98 x 0.99 x 0.95 = 0.899, a total loss of about 10.13%.

Models saved before the two modes were merged have no inputs for the other mode. When such a model opens, the other mode's inputs show the defaults above; check them before switching the model to the other mode.

### Outputs

Each mode shows its own results, in the order below. Both end with the Simulation Location map and the raw files.

#### Owner Cash Flow

- **Summary of Analysis.** Project Name, Climate Source (see Limitations), System Size (kWp-DC), Inverter Size (kW-AC), Percentage Clipping (share of AC energy above the inverter size), Purchase Cost, Cost Per kWp ($/kWp), 1st Year kWh (total energy in the simulated window), 1st Year Energy Sales (year-1 income, already reduced by one year of degradation), 1st Year O&M, Life kWh Production (1st Year kWh x life, with no degradation), Life Energy Sales (sum of yearly income with degradation), Life O&M Costs (O&M x life), ROI (a ratio shown to three decimals; 0.5 means 50%), NPV (in $) and IRR (a fraction; 0.05 means 5% per year).
- **Hourly Solar Generation.** Two power series in W: "Generated in DC" (pink) and "After DC-AC Conversion" (red), with dashed "DC Nameplate" (System Size) and "AC Nameplate" (Inverter Size) lines. Despite its name, the pink series is the AC output from PVWatts; the red series is the same output capped at the Inverter Size.
- **Monthly Energy Output.** Column chart of energy produced in each month of the start year, in Wh-AC. Months outside the window show 0.

![Monthly energy output chart](images/solarFinancial_SystemPerformance.png)

*An older screenshot. The lower chart is similar to today's Monthly Energy Output (now titled differently and without a legend); the upper chart is an earlier version of the hourly chart, which now shows two series and two nameplate lines.*

- **Seasonal System Performance.** Heat map of average energy (Wh-AC) by hour of the day (columns 0-23) and month (rows), computed as the total energy at that hour in that month divided by the number of days in the month. Hours are in UTC; the chart notes that it does not adjust for daylight saving time. See Limitations for a one-hour offset.

![Seasonal performance heat map](images/solarFinancial_SeasonalPerformance.png)

*An older screenshot of the heat map, when the section was titled "Average Seasonal System Performance". The current chart lists January at the top and December at the bottom, adds the daylight saving time note, and uses UTC hours, so for US sites the bright band sits several columns later than in this image.*

- **Cash Flow.** Stacked columns for Energy Sales, Op. and Maint. Costs and Purchase Costs in each year, with Net and Cumulative lines. The chart title repeats ROI, NPV and IRR. SREC income is not drawn as its own column but is included in Net and Cumulative. The first year is plotted at 0 on the "Year After Installation" axis.
- **Monthly Data Table.** Energy per month in kWh ("Single Residential PV System Generation (kWh)").
- **Annual Data Table.** Year (numbered from 0), Generation Income, Purchase Costs, Op. and Maint. Costs, Net Income and Cumulative Income. As in the chart, SREC income is included in Net and Cumulative only.
- **Irradiance.** Plane of array irradiance in W/m^2. A "Global Horizontal Radiation" series is listed in the legend but is always empty (see Limitations).
- **Other Climate Variables.** Ambient temperature, cell temperature and wind speed (m/s). The temperatures are labeled (F) but are in degrees Celsius. The vertical axis starts at 0, so temperatures below 0 °C are not shown.

#### Utility-Scale Financing

**Levelized Cost Comparison (based on a 25yr system life).** A column chart of the levelized cost of energy ($/MWh) for Direct Loan, NCREBs Financing, Lease Buyback, Tax Equity Flip and PPA Comparison (the PPA column is gold). Beside it a table repeats each levelized cost and, for the four co-op-owned structures, two community-solar prices:

- Cost per Panel, Community Solar: the absolute net present value of the co-op's 25 years of costs divided by the number of 305 W panels.
- Cost per 10W of Panel, Community Solar: the per-panel cost divided by 305 and multiplied by 10.

A lower levelized cost means a cheaper option for the co-op over the analysis period. The screenshot below is from an earlier version of the model, so its values differ from a current run.

![Levelized cost comparison](images/solarFinancial_LevelizedCost.jpg)

**Cost Breakdown.** A pie chart and table of the construction cost by component class: Land; Design/Engineering/PM/EPC; PV Modules; Racking; Inverters & Switchgear; BOS; and Site Prep, Constr. Eq. and Installation. The table gives each class in dollars and as a percentage of the Installed System Cost. Development fees and interconnect costs are part of the Installed System Cost but are not a slice of the pie, so the table percentages add up to less than 100. The screenshot is from an earlier version.

![Cost breakdown](images/solarFinancial_CostBreakdown.jpg)

**Additional Output.**

- Installed System Cost ($): construction cost plus development fees plus interconnect cost.
- $/Wp-DC Installed: Installed System Cost divided by the DC size in watts (750,000 W in current runs).
- Calculated Capacity Factor (%): first-year AC energy divided by (Inverter Size x 8,766 hours).
- Percentage Clipping (%): share of the PVWatts AC output removed by limiting each hour to the Inverter Size.
- First Year System Output (MWh-AC).
- Length of Analysis: always 25 years.
- Climate TMY Data Selected: see Limitations (shows "undefined").

**Download Full Model.** A link to the Excel version of the SUNDA tool, which exposes more of the underlying assumptions: [SUNDA Solar Costing & Financing Screening Tool (.xlsm)](https://www.dropbox.com/s/piyh2qc806c7ab2/SUNDA%20Solar%20Costing%20%20Financing%20Screening%20Tool%20-%20released.xlsm?dl=1).

**Pop-up warnings.** When the results load, the page may show browser alerts:

- If Land (acres) is below a minimum computed as round((DC kW / 1390.8 x 5 + 1) x cos 22.5 deg / cos 30 deg). With the forced 750 kW-DC this is 4 acres. The message says the minimum is "based on its latitude", but the formula does not use latitude.
- If Inverter Size is below 375 kW, half the 750 kW-DC array size.

#### Both modes

- **Simulation Location.** A map of the United States. The location marker is not drawn (see Limitations).
- **Raw Input and Output Files.** Links to the files in the model folder, including `allInputData.json`, `allOutputData.json`, `output_tmy_data.csv` (the downloaded NSRDB weather) and `solar_resource.json` (weather as passed to PySAM).

## Methodology

### Energy production

1. The model downloads the NSRDB GOES TMY v4.0.0 file (DNI, DHI, GHI, wind speed, air temperature; UTC; no leap day) for the entered location.
2. PySAM Pvwattsv8 runs for 8,760 hours with the form's azimuth, tilt and inverter efficiency, module type 2 (thin film), PySAM's default DC-to-AC ratio of 1.1 (AC output limited to about the DC size / 1.1) and ground coverage ratio 0.3. Elevation and time zone come from the NSRDB file. The other settings depend on the mode:
    - Owner Cash Flow uses the form's array type, rotation limit and system size, and a total loss % = (1 - product of the nine derates) x 100.
    - Utility-Scale Financing uses a 750 kW-DC system (fixed in code), single-axis tracking (PVWatts array type 2), a 45 degree rotation limit and 15.53% DC system losses.
3. Owner Cash Flow relabels every weather row with the start-date year. Results from the start date at 00:30 through the start plus the simulation length are summed into minute, hour or day bins. Hourly AC power in W equals energy in Wh for that hour. Utility-Scale Financing uses the whole year.
4. Clipped series: each step's AC value is capped at Inverter Size x 1000. Percentage Clipping = 100 x (1 - clipped total / unclipped total).

### Owner Cash Flow

Cash flow, for years y = 1 to life:

- Annual energy E (kWh) = sum of the unclipped AC output over the window / 1000. This is treated as one year of production.
- Energy Sales in year y = retail rate x E x (1 - y x degradation). Degradation is linear and already applied in year 1.
- O&M = -O&M cost in every year. Purchase = -installation cost in year 1, 0 after.
- SREC = the listed values for the first years, 0 after.
- Net = Energy Sales + O&M + Purchase + SREC; Cumulative is the running sum of Net.
- ROI = sum of Net / (total O&M cost + installation cost). All three totals are rounded to 3 significant figures first. The code also subtracts $3 from the purchase total before rounding, which has a negligible effect.
- NPV = `numpy_financial.npv(discount rate, Net)`, rounded to 3 significant figures. This function treats year 1 as time 0, so the first year is not discounted.
- IRR = `numpy_financial.irr(Net)`, rounded to 3 significant figures.

### Utility-Scale Financing

**1. Energy.** The sum of the clipped hourly AC output is the first-year energy. Later years are reduced by the degradation rate, compounding, for 25 years.

**2. Construction cost.** The number of panels is DC W / 305. The number of inverters is ceiling(AC kW / 500).

- Hardware, all multiplied by 1.02 for shipping:
  - modules = DC kW x 1000 x module $/Wp;
  - racking = DC kW x 1000 x racking $/Wp;
  - inverters = count x Inverter Unit Cost;
  - switchgear = $15,000 if AC is 250 kW or less, $18,000 if 600 kW or less, otherwise $22,000 per MW-AC;
  - balance of system = AC kW x 1.3908 x $134;
  - combiners = $1,800 per 456 panels (rounded up);
  - wire management = $1.50 per kW-DC;
  - transformer $28,000 and weather station $12,500.
- Design, engineering, PM and EPC:
  - design labor = 160 x sqrt(DC/1390) hours at $65/hour;
  - electrical engineering = 80 x sqrt(DC/1391) hours at $75/hour;
  - plus Project Management Cost and EPC Markup x hardware.
- Site preparation:
  - The perimeter is 4 x sqrt(acres x 43,560) feet. Surveying costs $2.25 per foot, fencing $6.75 per foot and grading $2.50 per foot.
  - Inverter pads cost $8,000 per pair of inverters.
  - Landscaping costs $750 per acre.
  - Other site materials are a fixed $24,700.
  - Labor is Mechanical Labor x 239.98 hours.
- Construction equipment = $6,000 + $16,200 x sqrt(acres).
- Installation = $29 per panel + $20 per kW-DC (pier driving) + $100 per kW-DC (BOS installation) + Electrical Labor x 317 hours.
- Land = Land Cost x acres when Purchased, otherwise 0.
- Installed System Cost = (sum of the above) x (1 + Development Costs %) + Interconnect Costs.

**3. Annual operating costs**, used by every co-op-owned case:

- O&M is $15 per kW-DC in year 1, escalating 1% a year.
- Insurance is 0.37% of the Installed System Cost, escalating 2.5% a year.
- Land lease, when Leased, is Land Cost x acres, escalating 1% a year.

**4. Financing structures.** For each year, the co-op's net cost is financing plus operating costs. The Distribution Adder x annual MWh is added on top.

- Direct Loan: a 25-year level annual payment on the Installed System Cost at the Loan Interest Rate.
- NCREBs Financing: semiannual level payments over 22 years (44 periods) at 1.1 x the NCREB rate. They are offset by a credit equal to 70% of the interest computed at the NCREB rate. No financing cost is charged in years 23 to 25.
- Lease Buyback: 12 annual lease payments, each equal to the Installed System Cost divided by the 12-year annuity factor at the Lease Buyback Rate. The rate is reduced by 2.61 percentage points in years 10 to 12. A buyout of 20% of the Installed System Cost is paid in year 12. There are no lease payments in years 13 to 25.
- Tax Equity Flip: a special-purpose entity owns the plant for six years.
  - The tax-equity investor contributes 53% of the Installed System Cost. The co-op contributes 47%, financed over 25 years at a fixed 2.7%.
  - In years 1 to 6 the co-op buys all output from the entity at a flat PPA price and receives 1% of the entity's EBITDA. The entity pays O&M, insurance and a $10,000 per year management fee (escalating 1%).
  - In year 6 the co-op buys the investor out. The buyout is 5% of the present value, at 12%, of the post-flip EBITDA, plus 7.25% of the co-op's investment.
  - From year 7 on, the co-op pays O&M and insurance directly.
  - The investor's return includes 99% of EBITDA and a 30% investment tax credit on 98.22% of the cost. It also includes 5-year MACRS depreciation on a basis reduced by half the credit, at a 35% tax rate.
  - The model raises the years 1 to 6 PPA price from $0 in steps of $0.01/MWh, up to $500/MWh, until the investor's after-tax IRR reaches the Targeted Tax Equity Return. If the target is not reached by $500/MWh, the result for the last price tried is reported without a warning.
- PPA Comparison: annual MWh x First year energy cost x (1 + escalation)^(year - 1).

**5. Levelized cost.** For each structure, LCOE ($/MWh) = -NPV(annual net costs) / NPV(annual MWh). Both are discounted at the Discount Rate over the same 25 years.

## Assumptions and Limitations

### Both modes

- **Typical-year weather.** Production uses TMY weather. It is not the weather of any actual year, and changing the year does not change the energy results.
- **Internet required.** Each run downloads weather from the NLR developer API; the run fails if the API cannot be reached.
- **Whole-degree tilt.** Tilt must be a whole number 0 to 90; the tooltip says "-" uses the latitude of the zip code, but there is no zip code input and "-" makes the run fail.
- **Page display issues.** Climate Source (Climate TMY Data Selected in Utility-Scale Financing) shows "undefined", and the Simulation Location map does not draw a marker.
- **Saved solarSunda models.** A saved solarSunda model keeps its inputs and results. Running it again from its page saves it as a solarFinancial model in Utility-Scale Financing mode, with the same results.

### Owner Cash Flow

- **One-year window assumed.** Financial results treat the total energy in the window as one year. Any Simulation Length other than a full year (8,760 hours or 365 days from January 1) gives misleading financial results. A window that runs past December 31 is cut off. In Minutes mode, the hourly results are spread into minute bins, most of which are zero.
- **Simple economics.** Retail rate and O&M are constant (no escalation). There are no taxes, tax credits, depreciation, loans or financing costs. SREC values are entered in whole dollars per year.
- **Inverter size does not affect energy or dollars.** Energy and cash flow use the unclipped PVWatts output. PVWatts itself limits AC output with a DC-to-AC ratio of 1.1, not the entered inverter size. In Days mode the clipping compares daily Wh totals with the inverter rating in W, so the clipped series and Percentage Clipping are not meaningful. An Inverter Size of 0 shows 100% clipping.
- **Tracking Mode labels.** The option values follow an older PVWatts numbering. "1 Axis" runs a fixed roof-mounted array, "2 Axis" runs a 1-axis tracker, and "Azimuth Axis" runs a 1-axis tracker with backtracking. True 2-axis tracking cannot be selected.
- **Unused input.** Max Power Temperature Coefficient is not used. Temperature effects come from PVWatts' built-in thin-film module type.
- **SREC format.** The form only accepts single-digit values separated by commas (for example 5,5,3,3,2), so the tooltip's own example "100,100,100,50" is rejected.
- **Whole-number system size.** A decimal System Size makes the run fail.
- **Seasonal heat map offset.** Each hour column shows the value of the following hour, so the pattern is shifted one hour earlier and column 23 is always empty. In Days mode the heat map is empty.
- **Chart display issues.** The Global Horizontal Radiation series on the Irradiance chart is empty. Temperatures are labeled (F) but are in degrees Celsius, and the Other Climate Variables axis hides values below 0.
- **IRR display.** When the cash flow has no IRR (for example, Net is never positive), the result shows 0 rather than a message.
- **Leap years.** The TMY has no February 29. In a leap start year, February 29 shows zero output and an 8,760-hour window ends after the first hour of December 31, so the annual energy and all dollar results are about two days of production short.
- **No spreadsheet export.** Earlier versions offered an Excel download; the current page only offers the raw input and output files.

### Utility-Scale Financing

- The analysis is fixed at 25 years, with no salvage value.
- The cost defaults and many hard-coded unit costs are from the 2015 SUNDA tool. Examples: 305 W panels, 500 kW inverters, $134/kW BOS, $15/kW-year O&M and labor hours. Update the inputs to current prices before using the results.
- The financing structures reflect rules in force when the SUNDA tool was built:
  - New NCREBs (New Clean Renewable Energy Bonds) cannot be issued after 2017.
  - The tax-equity case uses a 35% corporate tax rate and a 30% investment tax credit.
  - Direct-pay (elective pay) tax credits for co-ops are not modeled.
- Known issues a user will notice:
  - System Size (kWp-DC) is ignored. Every run uses 750 kW-DC for energy and for every DC-based cost (modules, racking, labor, $/Wp).
  - Non-Inverter Efficiency (%) has no effect, and neither do the Owner Cash Flow derates. PVWatts uses a fixed 15.53% loss.
  - PVWatts is always run with single-axis tracking and a 45 degree rotation limit, whatever the Tracking Mode and Tracker Rotation Limit inputs say.
  - Because the DC size is fixed at 750 kW, the PVWatts AC output stays below 750 kW. The model's clip at Inverter Size therefore has no effect unless Inverter Size is set below that, and with the template plant's 1,000 kW-AC Percentage Clipping is 0%. The model also does not set PVWatts' DC-to-AC ratio, so PVWatts applies its own default inverter limit.
  - The Distribution Adder is labeled $/kWh but is applied per MWh. It is also subtracted from the NCREBs case instead of added, so a nonzero adder lowers that case's levelized cost while raising the others.
  - In the Tax Equity Flip case, a land lease (Land Acquisition = Leased) is counted as a credit to the co-op rather than a cost, in all 25 years.
  - A Targeted Tax Equity Return of 0, which the form accepts, makes the run fail.
  - A Lease Buyback Rate that makes some year's rate 0% or -100% makes the run fail. The form accepts such rates: 00 (it rejects 0 but not 00), 2.61 (the rate in years 10 to 12 is then 0), -100 and -97.39.
  - The Tax Equity Flip search can take noticeable time when the target return requires a high PPA price.
- The SUNDA Excel tool linked from the results page allows more of the assumptions to be edited. Walkthrough videos recorded with an earlier version of the solarSunda model and of the Excel tool are on YouTube: [solarSunda walkthrough](https://www.youtube.com/watch?v=aGwr7qyieZs&index=2&list=PLpJntTwNLWwqCAJnAsUl4_JNHqLFTh_GY) and [SUNDA Excel tool walkthrough](https://www.youtube.com/watch?v=idhf-NytEVM&index=1&list=PLpJntTwNLWwqCAJnAsUl4_JNHqLFTh_GY). The input form shown in those videos differs from the current one, for example it has a Zip Code input instead of Latitude and Longitude.

## Related Models

- [pvWatts](Models-~-pvWatts.md): the same PVWatts production estimate without the cash flow, with Days mode and short windows for a closer look at output and weather.
- [solarConsumer](Models-~-solarConsumer.md): a household's view, comparing buying a rooftop system with a PPA/lease or community solar.
- [solarCashflow](Models-~-solarCashflow.md): a distribution co-op's view of how member-owned solar changes its revenue and member bills.
- [microgridDesign](Models-~-microgridDesign.md): optimizes PV size together with storage and other generation and reports life-cycle cost and NPV with incentives.
- [solarEngineering](Models-~-solarEngineering.md): the technical impacts of solar on a distribution feeder.
