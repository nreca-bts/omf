## Introduction

The solarFinancial model estimates how much energy a PV system will produce in a year and what that energy is worth to the owner over the system's life. It values the energy at a retail rate, subtracts installation and operations and maintenance (O&M) costs, adds any solar renewable energy credit (SREC) income, and reports return on investment (ROI), net present value (NPV) and internal rate of return (IRR). It is meant for quick screening of a solar project's economics by utilities, co-ops and other owners.

Energy production comes from NLR's PVWatts version 8, run through the PySAM library (`PySAM.Pvwattsv8`, wrapped in `omf/solvers/pysam`), on NSRDB GOES typical meteorological year (TMY) v4.0.0 weather downloaded from the NLR developer API for the entered location. An internet connection is required. The financial calculations use `numpy_financial` for NPV and IRR.

## Walkthrough

### Running the example

Choose **solarFinancial** from the New Model menu on the OMF home page and give the model a name. The default inputs describe a 100 kW-DC fixed, south-facing array tilted at 45 degrees at latitude 33.2164, longitude -97.1292 (near Denton, Texas), with a 75 kW-AC inverter, a $100,000 installation cost, $1,000 per year O&M, a $0.10/kWh retail rate and a 30-year life. The simulation covers a full year (8,760 hours from January 1). No input files are needed. Click **Run Model**.

Enter percentages as whole numbers (5, not 0.05). After a run you can use **Share**, **Duplicate** and **Run Model** again to compare scenarios.

### Inputs

**Solar System Parameters**

| Input | Default | Units | Description |
|---|---|---|---|
| Latitude (`latitude`) | 33.2164 | decimal degrees | Site latitude; positive is north. |
| Longitude (`longitude`) | -97.1292 | decimal degrees | Site longitude; negative is west. |
| System Size (kWp-DC) (`systemSize`) | 100 | kW-DC | DC nameplate rating of the array. Must be a whole number (see Limitations). |
| Inverter Size (kW-AC) (`inverterSize`) | 75 | kW-AC | Used only to show inverter clipping on the hourly chart and the Percentage Clipping value. It does not change the energy or dollar results (see Limitations). |
| Inverter & Transformer Efficiency (%) (`inverterEfficiency`) | 92 | % | Combined DC-to-AC conversion efficiency passed to PVWatts. The run fails unless the value is greater than 90 and at most 99.5. |
| Projected Life of System (Years) (`lifeSpan`) | 30 | years | Number of years in the cash flow. |

**Financial Variables**

| Input | Default | Units | Description |
|---|---|---|---|
| Retail Energy Cost ($/kWh) (`retailCost`) | 0.10 | $/kWh | Value of each kWh produced. Held constant for the whole life. |
| Discount Rate (%) (`discountRate`) | 7 | % per year | Rate used for NPV. |
| SREC Cashflow (`srecCashFlow`) | 5,5,3,3,2 | $ per year | Comma-separated SREC income for years 1, 2, 3, and so on. Years not listed get 0. The form currently accepts only single-digit values (see Limitations). |
| Installation Cost ($) (`installCost`) | 100000 | $ | Full purchase cost, paid in year 1. |
| Op. and Maint. Cost ($) (`omCost`) | 1000 | $ per year | O&M cost charged in every year of the life. |

**Advanced Options**

| Input | Default | Units | Description |
|---|---|---|---|
| Max Power Temperature Coefficient (%/°C) (`gamma`) | -0.45 | %/°C | Not used by the calculation (see Limitations). |
| Tracker Rotation Limit (degrees) (`rotlim`) | 45 | degrees | Maximum tracker rotation from horizontal. Only affects tracking arrays. |
| Tracking Mode (`trackingMode`) | Fixed (value 0) | - | Options: Fixed, 1 Axis, 2 Axis, Azimuth Axis. Only "Fixed" runs what its label says (see Limitations). |
| Tilt (degrees) (`tilt`) | 45 | degrees | Panel tilt from horizontal, whole numbers 0 to 90. For a 1-axis tracker this is the axis tilt. |
| Azimuth (degrees) (`azimuth`) | 180 | degrees | Direction the array faces, 0 to 360. 180 is due south. |
| PV Module Derate (%) (`pvModuleDerate`) | 100 | % | Loss factor; see the derate note below. |
| Annual Array Degradation (%) (`degradation`) | 0.5 | % per year | Linear decline in output used in the cash flow. |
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

### Outputs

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
- **Simulation Location.** A map of the United States. The location marker is not drawn (see Limitations).
- **Raw Input and Output Files.** Links to the files in the model folder, including `allInputData.json`, `allOutputData.json`, `output_tmy_data.csv` (the downloaded NSRDB weather) and `solar_resource.json` (weather as passed to PySAM).

## Methodology

**Energy production**

1. Total loss % = (1 - product of the nine derates) x 100.
2. The model downloads the NSRDB GOES TMY v4.0.0 file (DNI, DHI, GHI, wind speed, air temperature; UTC; no leap day) for the entered location and relabels every row with the start-date year.
3. PySAM Pvwattsv8 runs for 8,760 hours with the form's array type, azimuth, tilt, rotation limit, inverter efficiency, system size and the total loss. Fixed settings not on the form: module type 2 (thin film), PySAM's default DC-to-AC ratio of 1.1 (AC output limited to about System Size / 1.1) and ground coverage ratio 0.3. Elevation and time zone come from the NSRDB file.
4. Results from the start date at 00:30 through the start plus the simulation length are summed into minute, hour or day bins. Hourly AC power in W equals energy in Wh for that hour.
5. Clipped series: each step's AC value is capped at Inverter Size x 1000. Percentage Clipping = 100 x (1 - clipped total / unclipped total).

**Cash flow** (years y = 1 to life)

- Annual energy E (kWh) = sum of AC output over the window / 1000. This is treated as one year of production.
- Energy Sales in year y = retail rate x E x (1 - y x degradation). Degradation is linear and already applied in year 1.
- O&M = -O&M cost in every year. Purchase = -installation cost in year 1, 0 after.
- SREC = the listed values for the first years, 0 after.
- Net = Energy Sales + O&M + Purchase + SREC; Cumulative is the running sum of Net.
- ROI = sum of Net / (total O&M cost + installation cost). All three totals are rounded to 3 significant figures first. The code also subtracts $3 from the purchase total before rounding, which has a negligible effect.
- NPV = `numpy_financial.npv(discount rate, Net)`, rounded to 3 significant figures. This function treats year 1 as time 0, so the first year is not discounted.
- IRR = `numpy_financial.irr(Net)`, rounded to 3 significant figures.

## Assumptions and Limitations

- **Typical-year weather.** Production uses TMY weather relabeled to the start year. It is not the weather of any actual year, and changing the year does not change the energy results.
- **Internet required.** Each run downloads weather from the NLR developer API; the run fails if the API cannot be reached.
- **One-year window assumed.** Financial results treat the total energy in the window as one year. Any Simulation Length other than a full year (8,760 hours or 365 days from January 1) gives misleading financial results. A window that runs past December 31 is cut off. In Minutes mode, the hourly results are spread into minute bins, most of which are zero.
- **Simple economics.** Retail rate and O&M are constant (no escalation). There are no taxes, tax credits, depreciation, loans or financing costs. SREC values are entered in whole dollars per year.
- **Inverter size does not affect energy or dollars.** Energy and cash flow use the unclipped PVWatts output. PVWatts itself limits AC output with a DC-to-AC ratio of 1.1, not the entered inverter size. In Days mode the clipping compares daily Wh totals with the inverter rating in W, so the clipped series and Percentage Clipping are not meaningful. An Inverter Size of 0 shows 100% clipping.
- **Tracking Mode labels.** The option values follow an older PVWatts numbering. "1 Axis" runs a fixed roof-mounted array, "2 Axis" runs a 1-axis tracker, and "Azimuth Axis" runs a 1-axis tracker with backtracking. True 2-axis tracking cannot be selected.
- **Unused input.** Max Power Temperature Coefficient is not used. Temperature effects come from PVWatts' built-in thin-film module type.
- **SREC format.** The form only accepts single-digit values separated by commas (for example 5,5,3,3,2), so the tooltip's own example "100,100,100,50" is rejected.
- **Whole-number system size and tilt.** A decimal System Size makes the run fail. Tilt must be a whole number 0 to 90; the tooltip says "-" uses the latitude of the zip code, but there is no zip code input and "-" makes the run fail.
- **Seasonal heat map offset.** Each hour column shows the value of the following hour, so the pattern is shifted one hour earlier and column 23 is always empty. In Days mode the heat map is empty.
- **Page display issues.** Climate Source shows "undefined", the Simulation Location map does not draw a marker, and the Global Horizontal Radiation series on the Irradiance chart is empty. Temperatures are labeled (F) but are in degrees Celsius, and the Other Climate Variables axis hides values below 0.
- **IRR display.** When the cash flow has no IRR (for example, Net is never positive), the result shows 0 rather than a message.
- **Leap years.** The TMY has no February 29. In a leap start year, February 29 shows zero output and an 8,760-hour window ends after the first hour of December 31, so the annual energy and all dollar results are about two days of production short.
- **No spreadsheet export.** Earlier versions offered an Excel download; the current page only offers the raw input and output files.

## Related Models

- [pvWatts](Models-~-pvWatts.md): the same PVWatts production estimate without the cash flow, with Days mode and short windows for a closer look at output and weather.
- [solarSunda](Models-~-solarSunda.md): utility-scale PV screening with a bottom-up cost build and levelized cost of energy under several financing structures.
- [solarConsumer](Models-~-solarConsumer.md): a household's view, comparing buying a rooftop system with a PPA/lease or community solar.
- [solarCashflow](Models-~-solarCashflow.md): a distribution co-op's view of how member-owned solar changes its revenue and member bills.
- [microgridDesign](Models-~-microgridDesign.md): optimizes PV size together with storage and other generation and reports life-cycle cost and NPV with incentives.
