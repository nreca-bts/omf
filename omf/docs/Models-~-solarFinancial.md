## Introduction

solarFinancial estimates annual AC energy and its value or cost over the life of a PV system.

- **Owner Cash Flow** (default) values energy at a retail rate and includes installation, operations and maintenance (O&M), and solar renewable energy credit (SREC) income. It reports return on investment (ROI), net present value (NPV) and internal rate of return (IRR).
- **Utility-Scale Financing** estimates installed cost, levelized cost per MWh and community solar prices per panel. It compares a direct loan, NCREBs financing, a lease buyback and a tax equity flip with a third-party power purchase agreement (PPA) over 25 years. It implements NRECA's SUNDA (Solar Utility Network Deployment Acceleration) screening workbook. Review the [2015 cost and financing assumptions](#assumptions-and-limitations) before using the results.

Saved solarSunda models open in Utility-Scale Financing mode. Both modes run PVWatts version 8 through PySAM on NSRDB GOES typical meteorological year (TMY) weather. Each run requires internet access to the NLR developer API.

## Walkthrough

### Running the example

Choose **solarFinancial** from the New Model menu on the OMF home page and give the model a name. The model opens in Owner Cash Flow mode. The default inputs describe a 100 kW-DC fixed, south-facing array tilted at 45 degrees at latitude 33.2164, longitude -97.1292 (near Denton, Texas), with a 75 kW-AC inverter, a $100,000 installation cost, $1,000 per year O&M, a $0.10/kWh retail rate and a 30-year life. The simulation covers a full year (8,760 hours from January 1). No input files are needed. Click **Run Model**.

Enter `5` for 5%. After a run, use **Duplicate** to compare scenarios or **Share** to share the results.

### Running a utility-scale financing analysis

1. Set **Mode** to Utility-Scale Financing. The construction and financing defaults include 6 acres of co-op-owned land, 2015 equipment and labor costs, a 2.32% discount rate and a 2% loan.
2. Check both nameplate ratings. Switching modes keeps the site and system inputs, including the initial 100 kW-DC array and 75 kW-AC inverter. For a 1 MW-AC plant, enter 1000 for **Inverter Size** and the project's DC capacity for **System Size**. The SUNDA example uses 96% inverter efficiency, 0° tilt and 0.8% annual degradation.
3. Click **Run Model** to simulate a full year and compare financing options.

### Inputs

**Mode**

| Input | Default | Options | Description |
|---|---|---|---|
| Mode (`mode`) | Owner Cash Flow (`cashFlow`) | Owner Cash Flow (`cashFlow`), Utility-Scale Financing (`sunda`) | The form retains inputs when you switch modes. |

**Solar System Parameters**

| Input | Default | Units | Description |
|---|---|---|---|
| Latitude (`latitude`) | 33.2164 | decimal degrees | Positive north. |
| Longitude (`longitude`) | -97.1292 | decimal degrees | Negative west. |
| System Size (kWp-DC) (`systemSize`) | 100 | kW-DC | Positive DC nameplate capacity. Decimal values are allowed. Also scales DC-based construction costs. |
| Inverter Size (kW-AC) (`inverterSize`) | 75 | kW-AC | Positive total AC capacity. Determines the inverter limit in PVWatts. Also sets inverter count, switchgear tier, balance-of-system cost and the capacity factor denominator in Utility-Scale Financing. |
| Inverter & Transformer Efficiency (%) (`inverterEfficiency`) | 92 | % | Rated DC-to-AC conversion efficiency from 90% through 99.5%, inclusive. |
| Non-Inverter Efficiency (%) (`nonInverterEfficiency`) | 87 | % | Utility-Scale Financing only. Enter 1% to 100% of output retained after soiling, shading, wiring and similar losses. |
| Projected Life of System (Years) (`lifeSpan`) | 30 | years | Owner Cash Flow only. Number of operating years, at least one. Utility-Scale Financing always analyzes 25 years. |

**Financial Variables** (Owner Cash Flow)

| Input | Default | Units | Description |
|---|---|---|---|
| Retail Energy Cost ($/kWh) (`retailCost`) | 0.10 | $/kWh | Value of each kWh produced. Held constant for the whole life. |
| Discount Rate (%) (`discountRate`) | 7 | % per year | Rate used for NPV. |
| SREC Cashflow (`srecCashFlow`) | 5,5,3,3,2 | $ per year | Optional annual income starting in year 1, e.g. `100,100,50.25`. Missing years pay $0. Entries after the system life are ignored. |
| Installation Cost ($) (`installCost`) | 100000 | $ | Full purchase cost paid at installation (year 0). |
| Op. and Maint. Cost ($) (`omCost`) | 1000 | $ per year | O&M cost charged in every year of the life. |

**Construction Costs** (Utility-Scale Financing)

| Input | Default | Units | Description |
|---|---|---|---|
| Land (acres) (`landAmount`) | 6 | acres | Site area. Drives surveying, fencing, grading, landscaping and construction-equipment costs, and land cost or lease. |
| Land Acquisition (`landOwnership`) | Owned | choice | Owned land adds no cost. Purchased land adds the price per acre times acres up front. Leased land costs the annual rate per acre times acres, escalating 1% per year. |
| Land Cost ($/acre) (`costAcre`) | 10,000 | $/acre | Purchase price per acre, or annual lease per acre when Leased. |
| Module Cost ($/Wp) (`moduleCost`) | 0.70 | $/W-DC | PV module price. |
| Racking Cost ($/Wp) (`rackCost`) | 0.137 | $/W-DC | Racking price. |
| Inverter Unit Cost ($) (`inverterCost`) | 107,000 | $ per inverter | Price per 500 kW-AC unit. The model rounds the unit count up. |
| Mechanical Labor ($/hr) (`mechLabor`) | 35 | $/hour | Applied to 239.98 fixed hours of blueprints, mobilization and mobilization material in site preparation. |
| Electrical Labor ($/hr) (`elecLabor`) | 50 | $/hour | Applied to 317 fixed hours of electrical installation. |
| Project Management Cost ($) (`pmCost`) | 15,000 | $ | Co-op time and expense included in design costs. |
| Interconnect Costs ($) (`interCost`) | 25,000 | $ | Connection from the plant's medium-voltage transformer to the substation. Added to the installed cost after development fees. |
| Development Costs (%) (`devCost`) | 2 | % of construction cost | Consulting, legal and banking fees. |
| EPC Markup (%) (`EPCRate`) | 3 | % of hardware cost | Engineering, procurement and construction contractor markup. |

**Financing Information** (Utility-Scale Financing)

| Input | Default | Units | Description |
|---|---|---|---|
| Discount Rate (%) (`discRate`) | 2.32 | %/year | Co-op cost of capital. Used to discount both costs and energy in every levelized cost. |
| Loan Interest Rate (%) (`loanRate`) | 2.00 | %/year | Rate on the 25-year level-payment loan in the Direct Loan case. |
| NCREB Tax Credit Rate (%) (`NCREBRate`) | 4.06 | %/year | Treasury rate used for the NCREB 70% interest credit. The borrowing rate is 1.1 times this value. |
| Lease Buyback Rate (%) (`taxLeaseRate`) | -4.63 | %/year | Rates above -97.39%, including zero. The rate falls by 2.61 percentage points in years 10–12. |
| Targeted Tax Equity Return (%) (`taxEquityReturn`) | 8.50 | % | Investor's required after-tax return. Zero is allowed. |
| Distribution Adder ($/MWh) (`distAdder`) | 0 | $/MWh | Cost of delivering energy to members. Added to all five levelized costs. |

**PPA Information** (Utility-Scale Financing)

| Input | Default | Units | Description |
|---|---|---|---|
| First year energy cost ($/MWh) (`firstYearEnergyCostPPA`) | 57.5 | $/MWh | Price of a third-party PPA in year 1. Enter zero if there is no PPA offer. The comparison then displays N/A. |
| Annual Escalation Rate (%) (`annualEscRatePPA`) | 3 | %/year | Yearly escalation of the PPA price. |

**Advanced Options**

Both modes use Tilt, Azimuth and Annual Array Degradation. The remaining advanced options apply to Owner Cash Flow.

| Input | Default | Units | Description |
|---|---|---|---|
| Max Power Temperature Coefficient (%/°C) (`gamma`) | -0.45 | %/°C | Not used by the calculation (see Limitations). |
| Tracker Rotation Limit (degrees) (`rotlim`) | 45 | degrees | Maximum tracker rotation from horizontal, 0 to 90 degrees. |
| Tracking Mode (`trackingMode`) | Fixed open rack (0) | - | PVWatts array types are fixed open rack (0), fixed roof mount (1), single-axis (2), single-axis with backtracking (3) and two-axis (4). |
| Tilt (degrees) (`tilt`) | 45 | degrees | Tilt from horizontal, 0° to 90°. Use `-` for the absolute site latitude. For single-axis tracking this sets the axis tilt. |
| Azimuth (degrees) (`azimuth`) | 180 | degrees | Direction the array faces, 0 to 360. 180 is due south. |
| PV Module Derate (%) (`pvModuleDerate`) | 100 | % | Fraction of module output retained. |
| Annual Array Degradation (%) (`degradation`) | 0.5 | % per year | Compounded decline in output starting in year 2 in both modes. Enter 0–100%. |
| Mismatch Derate (%) (`mismatch`) | 98 | % | Losses from small differences between modules. |
| Diodes/Connection Derate (%) (`diodes`) | 99.5 | % | Losses in diodes and electrical connections. |
| DC Wiring Derate (%) (`dcWiring`) | 98 | % | Resistive losses in DC wiring. |
| AC Wiring Derate (%) (`acWiring`) | 99 | % | Resistive losses between the inverter and the service connection. |
| Soiling Derate (%) (`soiling`) | 95 | % | Losses from dirt, snow and other material on the modules. |
| Shading Derate (%) (`shading`) | 100 | % | Losses from shading by nearby objects or other rows. |
| System Availibility Derate (`sysAvail`) | 100 | % | Losses from downtime for maintenance and outages. |
| Age Derate (`age`) | 100 | % | Losses from module aging. Annual degradation is entered separately above. |
| Simulation Start Date (YYYY-MM-DD) (`simStartDate`) | 2013-01-01 | date | First day of the power and weather charts, starting at midnight UTC. |
| Simulation Length (`simLength`) | 8760 | steps | Number of points on the power and weather charts. Annual results always use the full TMY. |
| Length Units (`simLengthUnits`) | Hours | - | Minutes, Hours or Days. |

Enter each derate as a percentage of output kept, from 0 to 100 (100 means no loss). PVWatts requires the seven DC derates to retain at least 1% of output. The default DC retention is 0.98 × 0.995 × 0.98 × 0.95, or about 90.8%. The model applies AC wiring and system availability to the inverter output. For example, a 20 kW inverter at its limit with 90% AC wiring efficiency and 100% availability delivers 18 kW at the service connection.

Before switching modes on a saved model, check the defaults for any previously missing inputs.

### Outputs

Both reports end with the Simulation Location map and links to the raw files.

#### Owner Cash Flow

- **Summary of Analysis** reports nameplate capacities, estimated clipping, purchase cost and cost per kWp. It shows first-year and lifetime energy, sales and O&M, plus ROI, NPV and IRR.
- **Solar generation** compares estimated AC power before clipping with delivered AC power in watts over the selected window.
- **Monthly Energy Output** shows AC energy for all 12 months of the TMY in Wh. The monthly data table reports kWh.

![Monthly energy output chart](images/solarFinancial_SystemPerformance.png)

*An earlier version of the generation and monthly energy charts.*

- **Seasonal System Performance** shows mean hourly AC energy in Wh by month and UTC hour (0–23). Each cell averages that hour across all days in the TMY month. The chart makes no daylight saving time adjustment.

![Seasonal performance heat map](images/solarFinancial_SeasonalPerformance.png)

*An earlier version of the heat map. The current chart uses UTC.*

- **Cash Flow** and the annual data table show the purchase in year 0, then energy sales, SREC income and O&M separately for each operating year. Net and cumulative cash flow include all four items.
- **Irradiance** shows plane-of-array and global horizontal irradiance in W/m².
- **Other Climate Variables** shows ambient and cell temperatures in °F and wind speed in m/s.

#### Utility-Scale Financing

**Levelized Cost Comparison** shows each option's cost in $/MWh over 25 years. For the four co-op projects the table also reports the present value of costs per 305 W panel and per 10 W of panel capacity. A lower levelized cost means lower cost to the co-op.

If the investor's target return requires more than $500/MWh, the page reports **N/A** for Tax Equity Flip and explains why. The other four estimates remain available. The screenshots below show an earlier version.

![Levelized cost comparison](images/solarFinancial_LevelizedCost.jpg)

**Cost Breakdown** shows the installed cost by component in dollars and as a percentage of the total. The pie chart and table include development fees and interconnection.

![Cost breakdown](images/solarFinancial_CostBreakdown.jpg)

**Additional Output** includes the installed cost, cost per DC watt, first-year AC energy in MWh, capacity factor, estimated clipping, analysis length and weather source. Capacity factor (%) equals `100 × first-year AC kWh / (inverter kW × hours)`. A full TMY has 8,760 hours.

**Download Full Model** links to the [SUNDA Solar Costing & Financing Screening Tool (.xlsm)](https://www.dropbox.com/s/piyh2qc806c7ab2/SUNDA%20Solar%20Costing%20%20Financing%20Screening%20Tool%20-%20released.xlsm?dl=1).

The model warns when the inverter rating is below half the array rating or site acreage is below the SUNDA estimate. The minimum in acres is `round((DC kW / 1390.8 × 5 + 1) × cos(22.5°) / cos(30°))`. This estimate uses fixed angles and is independent of site latitude.

#### Both modes

- **Simulation Location** marks the site on a map. The climate source is NSRDB GOES TMY.
- **Raw Input and Output Files.** Links to the files in the model folder, including `allInputData.json`, `allOutputData.json`, `output_tmy_data.csv` (the downloaded NSRDB weather) and `solar_resource.json` (weather as passed to PySAM).

## Methodology

### Energy production

Each run downloads NSRDB GOES TMY v4.0.0 irradiance, wind and air temperature data in UTC. PVWatts simulates all 8,760 hours using thin-film modules, the site orientation and inverter efficiency. Weather samples must be complete and equally spaced. For subhourly data, the model averages AC power after inverter clipping within each hour before calculating energy and revenue. The DC-to-AC ratio equals System Size divided by Inverter Size.

- Owner Cash Flow uses the selected tracking mode and rotation limit. PVWatts applies DC losses before clipping. The model then applies AC wiring efficiency and average availability uniformly to each hour of delivered and estimated unclipped AC power.
- Utility-Scale Financing uses single-axis tracking with a 45° rotation limit. System losses equal 100% minus Non-Inverter Efficiency, or 13% at the default setting.

Both modes use the AC power PVWatts delivers after inverter clipping for all energy and financial calculations. Year 1 uses the full TMY. In year `y`, energy equals year 1 energy times `(1 − degradation)^(y − 1)`, with degradation expressed as a fraction.

**Estimated clipping** compares annual delivered AC energy with estimated available AC energy. At the inverter limit, the model estimates available AC power as DC power times rated inverter efficiency, bounded below by delivered AC power. Other hours use delivered AC power. Percentage Clipping is 100 times the energy difference divided by available energy. This estimate is for display only.

### Owner Cash Flow

The start date, length and units control only the power and weather charts. Days show daily means. Minutes repeat each hourly value for 60 minutes. The charts wrap from December to January and use February 28 values for February 29. Monthly totals, the heat map, clipping and financial results always use the full 365-day TMY.

The purchase is a cash outflow at year 0. At the end of each operating year, net cash flow equals annual AC kWh times the retail rate, plus SREC income, less O&M. Cumulative cash flow includes the purchase.

- ROI divides total undiscounted net cash flow by installation plus lifetime O&M costs. Zero total cost gives **N/A**.
- NPV discounts each operating year's net cash flow to year 0 and subtracts the purchase cost.
- IRR is the discount rate that makes NPV zero. An undefined IRR displays as **N/A**. If cash flow changes sign more than once, several rates may give zero NPV. The report shows all of them. Use NPV at your discount rate to evaluate such projects. The raw output lists the rates as fractions in `irrRates` and retains the one closest to zero in `IRR` for compatibility.

The model uses unrounded cash flows for all three metrics.

### Utility-Scale Financing

**1. Energy.** The 25-year comparison requires positive first-year AC energy.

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

**3. Annual operating costs**

- O&M is $15 per kW-DC in year 1, escalating 1% a year.
- Insurance is 0.37% of the Installed System Cost, escalating 2.5% a year.
- On leased land, the co-op pays Land Cost times acres, escalating 1% a year, for all 25 years including the first six years of the tax equity flip.

**4. Financing structures.** Each option adds the Distribution Adder times annual MWh to the co-op's costs.

- Direct Loan: a 25-year level annual payment on the Installed System Cost at the Loan Interest Rate.
- NCREBs Financing: semiannual level payments over 22 years (44 periods) at 1.1 x the NCREB rate. Each half-year, the credit equals 70% of the opening principal times half the annual NCREB rate. The outstanding principal follows the actual borrowing rate and payments. No financing cost is charged in years 23 to 25.
- Lease Buyback: 12 annual lease payments, each equal to the Installed System Cost divided by the 12-year annuity factor at the Lease Buyback Rate. The rate is reduced by 2.61 percentage points in years 10 to 12. A buyout of 20% of the Installed System Cost is paid in year 12. There are no lease payments in years 13 to 25.
- Tax Equity Flip: a special-purpose entity owns the plant for six years.
  - The tax-equity investor contributes 53% of the Installed System Cost. The co-op contributes 47%, financed over 25 years at a fixed 2.7%.
  - In years 1 to 6 the co-op buys all output from the entity at a flat PPA price and receives 1% of the entity's EBITDA. The entity pays O&M, insurance and a $10,000 per year management fee (escalating 1%).
  - In year 6 the co-op buys the investor out. The buyout is 5% of the present value, at 12%, of the post-flip EBITDA, plus 7.25% of the co-op's investment.
  - From year 7 on, the co-op pays O&M and insurance directly.
  - The model allocates the investor 99% of EBITDA, investment tax credits and depreciation. It assumes a 30% credit on 98.22% of installed cost, 5-year MACRS depreciation on a basis reduced by half the credit, and a 35% tax rate.
  - The model finds the lowest flat six-year PPA price from $0 to $500/MWh, in $0.01/MWh increments, that gives the investor a nonnegative after-tax NPV at the target return. The raw output records this price as `taxEquityPpaRate` or `null` if no price meets the target.
- PPA Comparison: annual MWh x First year energy cost x (1 + escalation)^(year - 1).

**5. Levelized cost.** Divide the present value of co-op costs by the present value of annual MWh. Both use the co-op discount rate and end-of-year timing for years 1 through 25. The first year's costs and production are discounted once.

## Assumptions and Limitations

### Both modes

- **Typical-year weather.** The TMY represents typical conditions. Changing the calendar year does not select historical weather. A run fails if the NLR developer API is unreachable.
- **Saved models.** Opening an older model preserves its saved results. Rerunning it applies the current calculations and may change the results. A legacy solarSunda model without a System Size uses 750 kW-DC.

### Owner Cash Flow

- The retail rate and O&M stay constant. The model excludes taxes, tax credits, depreciation and financing costs.
- PVWatts uses its built-in thin-film temperature response. The Max Power Temperature Coefficient input has no effect.
- The page offers raw input and output files only. Earlier versions included an Excel export.

### Utility-Scale Financing

- The analysis is fixed at 25 years, with no salvage value.
- Update the 2015 SUNDA cost inputs before using the results. The model also fixes panel and inverter sizes at 305 W and 500 kW, respectively, and hard-codes labor hours, a $134/kW BOS cost factor and $15/kW-year O&M.
- The financing structures reflect historical rules.
  - New NCREBs (New Clean Renewable Energy Bonds) cannot be issued after 2017.
  - The tax-equity case uses a 35% corporate tax rate and a 30% investment tax credit.
  - Direct-pay (elective pay) tax credits for co-ops are not modeled.
- Utility-Scale Financing always uses single-axis tracking with a 45° rotation limit. Switching from Owner Cash Flow can therefore change the production estimate for the same site and system size.
- The Excel tool allows more of the assumptions to be edited. The [solarSunda walkthrough](https://www.youtube.com/watch?v=aGwr7qyieZs&index=2&list=PLpJntTwNLWwqCAJnAsUl4_JNHqLFTh_GY) and [SUNDA Excel tool walkthrough](https://www.youtube.com/watch?v=idhf-NytEVM&index=1&list=PLpJntTwNLWwqCAJnAsUl4_JNHqLFTh_GY) show earlier versions that used a ZIP code to locate the site.

## Related Models

- [pvWatts](Models-~-pvWatts.md): the same PVWatts production estimate without the cash flow, with Days mode and short windows for a closer look at output and weather.
- [solarConsumer](Models-~-solarConsumer.md): a household's view, comparing buying a rooftop system with a PPA/lease or community solar.
- [solarCashflow](Models-~-solarCashflow.md): a distribution co-op's view of how member-owned solar changes its revenue and member bills.
- [microgridDesign](Models-~-microgridDesign.md): optimizes PV size together with storage and other generation and reports life-cycle cost and NPV with incentives.
- [solarEngineering](Models-~-solarEngineering.md): the technical impacts of solar on a distribution feeder.
