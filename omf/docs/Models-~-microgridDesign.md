## Introduction

The microgridDesign model answers the question: for a site with a known hourly load, what mix and size of solar PV, wind, battery storage and fossil (diesel or natural gas) generation gives the lowest life-cycle cost, and how well would that system carry the site's critical load through a grid outage? It is intended for utility planners, engineers and member services staff screening microgrid or behind-the-meter DER projects at one or more sites.

The model runs NREL's REopt optimization locally through REopt.jl (version 0.59.2, in Julia 1.9.4) with the HiGHS mixed-integer solver. For each site it solves a business-as-usual case (grid only, plus any existing PV or generator) and an optimal case. If an outage is specified, it also runs REopt's outage simulation to estimate how long the designed system can serve the critical load. REopt downloads solar resource (PVWatts) and wind resource (Wind Toolkit) data from NREL web services and, if selected, a utility tariff from the OpenEI Utility Rate Database (URDB), so the server needs internet access. More information on REopt.jl is at [https://github.com/NREL/REopt.jl](https://github.com/NREL/REopt.jl).

## Walkthrough

### Running the example

Choose **microgridDesign** from the New Model menu and give the model a name. The default inputs describe a single site:

- Hourly load: `omf/static/testFiles/input - 200 Employee Office, Springfield Illinois, 2001.csv`, one column of 8760 hourly values for a 200-employee office (mean about 97 kW, peak about 197 kW).
- Critical load: `omf/static/testFiles/critical_load_test.csv`, one column of 8760 hourly values (mean about 45 kW, peak about 76 kW).
- Location: latitude 39.7817, longitude -89.6501 (Springfield, Illinois), load year 2017.
- Blended rates of $0.10/kWh and $20/kW, a 25-year analysis period, and a 24-hour outage starting at hour 500.

Click **Run Model**. A run takes at least several minutes. The first REopt run on a server also installs Julia and builds the REopt system image, which can take much longer.

To study several sites at once, upload a load file with one column per site (for example `omf/static/testFiles/input - col 1 commercial 120 kW per day, col 2 residential  30 kWh per day.csv`, which has two columns) together with a critical load file that has the same number of columns. The repository does not include a two-column critical load example, so you need to supply one.

### Inputs

Inputs are grouped as on the page. Fields marked Yes/No are drop-down selects.

#### Grid Parameters

| Input | Default | Units | Description |
|---|---|---|---|
| Hourly Load Shape (.csv file) (stored as `input_loadShape.csv`, named in `loadShapeDataFileName`; name shown in `fileName`) | `input - 200 Employee Office, Springfield Illinois, 2001.csv` | kW | Hourly site load, one column per site. See Input file formats. |
| Latitude (`latitude`) | 39.7817 | decimal degrees | Site latitude, used to fetch solar and wind resource data. |
| Longitude (`longitude`) | -89.6501 | decimal degrees | Site longitude. |
| Year (`year`) | 2017 | year | Calendar year of the load data. Sets the dates on the hourly charts. |
| Analysis Period (years) (`analysisYears`) | 25 | years (2-75) | Length of the financial analysis. |
| Cost of Energy ($/kWh) (`energyCost`) | 0.1 | $/kWh | Blended energy rate. Not used when a URDB rate is used. |
| Cost of Demand ($/kW) (`demandCost`) | 20 | $/kW per month | Blended monthly demand charge. Not used when a URDB rate is used. |
| Wholesale Price ($/kWh) (`wholesaleCost`) | 0.034 | $/kWh | Price paid for energy exported to the grid. Set to 0 internally when Solar is Yes and "Solar power can be exported?" is No. |
| Value of Lost Load ($/kWh) (`value_of_lost_load`) | 100 | $/kWh | Cost REopt assigns to critical load not served during the specified outage. |
| Use URDB Rate? (`urdbLabelSwitch`) | No | Yes/No | Yes uses the OpenEI Utility Rate Database tariff named in URDB Label instead of the blended rates. |
| URDB Label (`urdbLabel`) | 5b75cfe95457a3454faf0aea | text | The rate ID at the end of a URDB rate URL, for example https://openei.org/apps/IURDB/rate/view/5b75cfe95457a3454faf0aea. |
| O+M Escalation (% per year) (`omCostEscalator`) | 0.025 | fraction per year | Annual escalation of O&M costs. Entered as a fraction (0.025 = 2.5%). |
| Discount Rate (% per year) (`discountRate`) | 0.083 | fraction per year | Nominal discount rate of the owner (offtaker). Entered as a fraction. |
| Solver Tolerance (`solverTolerance`) | 0.05 | fraction (0.0001-0.05) | Relative optimality gap at which HiGHS stops. Larger values solve faster; smaller values give results closer to optimal. |
| Maximum Solver Runtime (seconds) (`maxRuntimeSeconds`) | 240 | seconds | Time limit for each REopt solve. If reached, REopt returns the best solution found so far. |

#### Generation Technologies

| Input | Default | Units | Description |
|---|---|---|---|
| Solar (`solar`) | Yes | Yes/No | No sets the maximum new PV size to 0. |
| Wind (`wind`) | No | Yes/No | Whether REopt may add new wind. No allows only existing wind (`windExisting`, set by MicrogridUP). |
| Battery (`battery`) | Yes | Yes/No | Whether REopt may add new storage. No allows only existing storage (`batteryKwExisting`, `batteryKwhExisting`, set by MicrogridUP). |
| Solar Cost ($/kW) (`solarCost`) | 1600 | $/kW | Installed cost of new PV. |
| Solar Minimum Power (kW) (`solarMin`) | 0 | kW | Smallest PV size REopt may choose. |
| Solar Maximum Power (kW) (`solarMax`) | 10000000 | kW | Largest PV size REopt may choose. |
| Pre-existing Solar Size (kW) (`solarExisting`) | 0 | kW | Existing PV. It is included in the business-as-usual case, and the reported Total Solar includes it. |
| Solar power can be curtailed? (`solarCanCurtail`) | Yes | Yes/No | Allows excess PV output to be curtailed. Also applied to wind. |
| Solar power can be exported? (`solarCanExport`) | Yes | Yes/No | Allows export beyond the net-metering limit. Also applied to wind. When No, the wholesale price is set to 0. |
| Solar MACRS Years (`solarMacrsOptionYears`) | 5 | 0, 5 or 7 years | Federal MACRS depreciation schedule; 0 disables accelerated depreciation. |
| Solar ITC (%) (`solarItcPercent`) | 0.26 | fraction (0-1) | Federal investment tax credit for PV. |
| Wind Cost ($/kW) (`windCost`) | 4898 | $/kW | Installed cost of new wind. |
| Wind Minimum Power (kW) (`windMin`) | 0 | kW | Smallest wind size. |
| Wind Maximum Power (kW) (`windMax`) | 10000000 | kW | Largest wind size. |
| Wind MACRS Years (`windMacrsOptionYears`) | 5 | 0, 5 or 7 years | Depreciation schedule for wind. |
| Wind ITC (%) (`windItcPercent`) | 0.26 | fraction (0-1) | Federal investment tax credit for wind. |
| Battery Power Cost ($/kW) (`batteryPowerCost`) | 840 | $/kW | Installed cost of battery power (inverter) capacity. |
| Battery Minimum Power (kW) (`batteryPowerMin`) | 0 | kW | Smallest battery power rating. |
| Battery Maximum Power (kW) (`batteryPowerMax`) | 1000000 | kW | Largest battery power rating. |
| Battery Capacity Cost ($/kWh) (`batteryCapacityCost`) | 420 | $/kWh | Installed cost of battery energy capacity. |
| Battery Minimum Capacity (kWh) (`batteryCapacityMin`) | 0 | kWh | Smallest battery energy capacity. |
| Battery Maximum Capacity (kWh) (`batteryCapacityMax`) | 1000000 | kWh | Largest battery energy capacity. |
| Battery Min State of Charge (0–1) (`batterySocMinFraction`) | 0.2 | fraction | Minimum state of charge REopt keeps in the battery. |
| Battery MACRS Years (`batteryMacrsOptionYears`) | 7 | 0, 5 or 7 years | Depreciation schedule for storage. |
| Battery ITC (%) (`batteryItcPercent`) | 0 | fraction (0-1) | Investment tax credit for storage. |
| Battery Replacement Power Cost ($/kW) (`batteryPowerCostReplace`) | 410 | $/kW | Cost to replace the inverter in the replacement year. |
| Battery Replacement Capacity Cost ($/kWh) (`batteryCapacityCostReplace`) | 200 | $/kWh | Cost to replace the battery cells in the replacement year. |
| Battery Inverter Replacement (years) (`batteryPowerReplaceYear`) | 10 | year of analysis | Year the inverter is replaced (once). |
| Battery Replacement (years) (`batteryCapacityReplaceYear`) | 10 | year of analysis | Year the cells are replaced (once). |

#### Resilience

The section header reads "To optimize for resilience, specify an Outage Start Hour greater than 0".

| Input | Default | Units | Description |
|---|---|---|---|
| Outage Start Hour (`outage_start_hour`) | 500 | hour of year (0-8760) | A value above 0 adds one grid outage starting at this hour to the optimization and turns on the outage simulation and resilience outputs. 0 means no outage. |
| Outage Duration (hours) (`outageDuration`) | 24 | hours (1-8760) | Length of the outage. The outage ends at start + duration - 1, capped at hour 8759. |
| User-supplied Critical Load Shape (.csv)? (`userCriticalLoadShape`) | not set in new(); the select shows Yes | Yes/No | Not read by the model; see Limitations. |
| Optional Critical Load Shape (.csv) (stored as `input_criticalLoadShape.csv`, named in `criticalLoadShapeDataFileName`; name shown in `criticalFileName`) | `critical_load_test.csv` | kW | Hourly load that must be served during the outage. Despite the label, it is always used and must be valid. See Input file formats. |
| Critical Load Factor (`criticalLoadFactor`) | 0.5 | fraction | Not read by the model; see Limitations. |
| Pre-existing Fossil Generator Size (kW) (`genExisting`) | 0 | kW | Existing generator capacity, included in the business-as-usual case. |
| Available Generator Fuel (gallons) (`fuelAvailable`) | 20000 | gallons | Fuel available to all new and existing generators. |
| Minimum Generator Loading (`minGenLoading`) | 0.3 | fraction of rated capacity | Minimum turn-down: when running, the generator must produce at least this fraction of its capacity. 0 is easiest to solve. |
| Fossil Generator Cost ($/kW) (`dieselGenCost`) | 500 | $/kW | Installed cost of new generator capacity. |
| Fossil Generator Min (kW) (`dieselMin`) | 0 | kW | Smallest new generator size. |
| Fossil Generator Max (kW) (`dieselMax`) | 100000 | kW | Largest new generator size. |
| Fossil Fuel Cost (diesel gal equiv) (`dieselFuelCostGal`) | 3 | $/gallon | Fuel price. For natural gas, divide the $/MMBtu price by 4.85 to get a diesel-gallon-equivalent price. |
| Fossil Emissions Factor (lb CO2/gal) (`dieselCO2Factor`) | 22.4 | lb CO2/gallon | 22.4 is for diesel; 24.1 can be used for natural gas. |
| Fossil O+M Cost ($/kW/year) (`dieselOMCostKw`) | 10 | $/kW-year | Fixed O&M. |
| Fossil O+M Cost ($/kWh/year) (`dieselOMCostKwh`) | 0 | $/kWh | Variable O&M per kWh generated. |
| Fossil gen only runs during outage? (`dieselOnlyRunsDuringOutage`) | Yes | Yes/No | No allows the generator to run at any hour of the year. |
| Fossil MACRS Years (`dieselMacrsOptionYears`) | 0 | 0, 5 or 7 years | Depreciation schedule for the generator. |

### Input file formats

Both files are CSV with no header row and exactly 8760 rows (one per hour of the year, starting January 1). Values are average kW for each hour (equal to kWh in that hour). Each column is one site. The model stops with an error if either file does not have 8760 rows.

Hourly Load Shape, first rows of `omf/static/testFiles/input - 200 Employee Office, Springfield Illinois, 2001.csv`:

```
76.6992804
79.62543428
81.65211788
```

Two-site example, first rows of `omf/static/testFiles/input - col 1 commercial 120 kW per day, col 2 residential  30 kWh per day.csv`:

```
3.065168954,0.851511454
2.990870128,0.84503453
3.028126538,0.823626712
```

Critical Load Shape, first rows of `omf/static/testFiles/critical_load_test.csv`:

```
20.70056064
21.78232256
22.11192607
```

The critical load file must have at least as many columns as the load file, in the same site order. Column N of the critical file is the critical load for column N of the load file.

### Outputs

When the load file has more than one column, the page shows one row and one tab per site ("Building 1", "Building 2", ...) plus a "Single-site scenario" that treats the summed load (and summed critical load) as one microgrid. With a single column there is one scenario; its overview row is labeled "Single-site scenario" and its tab "Building 1".

![tabs](images/multiSiteMicrogridDesign_tabs.png)

**Recommended Microgrid Design Overview.** One row per scenario:

- Total Savings ($ over analysis period): REopt's net present value, the business-as-usual life-cycle cost minus the optimal life-cycle cost.
- Average Load (kWh): mean hourly load. The value is in kW (average demand).
- Total Solar (kW), Total Wind (kW), Total Battery Power (kW), Total Battery Capacity (kWh), Total Fossil Generation (kW): optimal sizes, including existing PV and generator capacity.
- Average length of survived Outage (hours): average, over all start hours, of how long the system serves the critical load (from the outage simulation).
- Fossil Fuel consumed during specified Outage (diesel gal equiv): REopt's annual generator fuel use. It equals fuel used during the outage only when the generator runs only during outages.

The rest of the page is repeated in each tab.

**Microgrid Lifetime Financial Performance.** Demand Cost, Energy Cost and Total Cost for Business as Usual, Microgrid and Difference. Demand and energy costs are REopt's after-tax life-cycle utility costs; Total Cost is the life-cycle cost over the analysis period. All values are in dollars.

**Load Overview.** A stacked area chart of hourly load (kW) by source: Load met by Grid, Solar, Battery, Wind and Fossil Gen (the fossil series appears only when a generator is sized). The total height is the site load.

**Solar Generation.** Stacked hourly PV output (kW): Solar used to meet Load, Solar exported to Grid, Solar power curtailed, and Solar used to charge Battery.

**Wind Generation.** Stacked hourly wind output (kW) to load and to the battery. Wind is offered to REopt when Wind is Yes and Wind Maximum Power is above 0; if REopt then sizes no wind, the series are drawn at zero.

**Fossil Generation.** Stacked hourly generator output (kW) to load and to the battery. Empty when no generator is sized.

**Battery Charge Source.** Stacked hourly battery charging power (kW) from Grid, Solar, Wind and Fossil Gen.

**Battery Charge Percentage.** Hourly battery state of charge. The values are fractions from 0 to 1, although the axis is labeled "Charge (%)".

![battery](images/multiSiteMicrogridDesign_battery.png)

**Resilience Overview.** For each start hour of the year (x axis), the longest outage in hours that the designed system can carry the critical load (y axis).

**Outage Survival Probability.** For each outage length in hours (x axis), the fraction of start hours from which the system serves the critical load for at least that long (y axis).

![resilience](images/multiSiteMicrogridDesign_resilience.png)

These screenshots are from an earlier release; the current hourly charts use calendar dates on the x axis and different series colors.

**ProForma Analysis.** Tables that follow REopt's ProForma layout:

- RESULTS: Business as usual LCC, Optimal LCC, NPV, IRR and Simple Payback Period.
- OPTIMAL SYSTEM DESIGN (with existing): purchased and existing PV, PV degradation rate, PV LCOE, purchased wind and wind LCOE, purchased and existing generator capacity, battery kW and kWh.
- ANNUAL RESULTS: year-one utility bills and export credits (business as usual and optimal), PV energy (existing, year one and annual average), wind and generator annual energy, total energy produced, percent renewable, percent bill reduction, and year-one CO2 emissions in metric tons for the site, for utility purchases and for on-site fuel burn, each with its business-as-usual value.
- SYSTEM COSTS and O&M: installed cost in total and by technology, fixed PV, wind and generator O&M, variable generator O&M, fuel cost (optimal and business as usual) and battery replacement costs and years.
- ANALYSIS PARAMETERS: analysis period, O&M escalation, electricity cost escalation (REopt default) and discount rate, in % per year.
- TAX AND INSURANCE PARAMETERS: federal income tax rate (REopt default).

**Raw Input and Output Files.** Links to the files in the model folder, including `ProForma.xlsx` (the ProForma tables plus tax credits, incentives, depreciation, MACRS schedules, annual energy and annual and cumulative free cash flow), `Scenario_test_POST.json` (the REopt input), `REoptInputs.json`, `results.json`, `resultsResilience.json`, `input_loadShape.csv` and `input_criticalLoadShape.csv`.

## Methodology

1. The load and critical load CSVs are read and checked for 8760 rows.
2. For each load column, and then for the summed load when there is more than one column, the model builds a REopt scenario with these sections:
   - Site: latitude and longitude.
   - ElectricLoad: the hourly load, the year and the hourly critical load.
   - ElectricTariff: either the blended annual energy and demand rates or the URDB label, plus the wholesale rate.
   - Financial: analysis period, O&M escalation, discount rate and value of lost load.
   - PV, Wind, ElectricStorage and Generator: the costs, size limits, MACRS and ITC values from the form. The generator also gets existing size, fuel available, minimum turn-down, fuel cost, emissions factor, O&M costs and the only-during-outage flag.
   - ElectricUtility: outage start and end time steps.
3. REopt.jl solves the business-as-usual and optimal cases with HiGHS, using Solver Tolerance as the relative MIP gap and Maximum Solver Runtime as the time limit. The objective is the life-cycle cost of utility purchases, technology capital, O&M, fuel and, during the specified outage, unserved critical load valued at Value of Lost Load.
4. If Outage Start Hour is above 0, REopt's `simulate_outages` runs on the optimal design. It starts an outage at every hour of the year and records how many hours the critical load can be served with the sized PV, wind, battery and generator. The results give the resilience-by-hour series, the minimum, maximum and average survived hours, and the survival-probability curve.
5. The model reads results.json and REoptInputs.json (for REopt default values such as PV O&M, degradation, tax rate, incentives and MACRS schedules), builds the tables, charts and `ProForma.xlsx`, and stores the outputs.

REopt itself fills in all values the model does not set, such as PV O&M cost, PV degradation, electricity cost escalation, tax rates and incentives. Those defaults appear in the ProForma tables.

## Assumptions and Limitations

- Requires internet access: REopt fetches PVWatts solar data, Wind Toolkit wind data and URDB tariffs from NREL web services.
- The first run on a server installs Julia 1.9.4 and builds the REopt system image, which can take a long time. After that, each scenario still takes up to Maximum Solver Runtime per solve plus Julia start-up time, so runs usually take longer than the 2-minute estimate the app shows. A multi-site run solves one scenario per column plus the combined scenario.
- **Critical Load Factor** and **User-supplied Critical Load Shape (.csv)?** are ignored. The critical load always comes from the critical load CSV, which is required even though its label says "Optional". If it has fewer columns than the load file, the run fails.
- MicrogridUP still passes its load shapes as text in `loadShape` and `criticalLoadShape`. While it does, that text is used in place of the stored files. Once MicrogridUP names its files in `loadShapeDataFileName` and `criticalLoadShapeDataFileName`, this fallback can go.
- The curtail and export settings for solar also apply to wind.
- The Outage Start Hour tooltip says that 0 runs an economic optimization without fossil generation. The generator is still sent to REopt with the same cost and size limits. With "Fossil gen only runs during outage?" = Yes it has no hours in which it may run, but with No it can be sized and dispatched for economic reasons.
- With Outage Start Hour = 0, no resilience results are produced, so the resilience charts and the overview's survived-outage cell are left empty.
- Labels that do not match their values: Average Load is in kW, not kWh. "Fossil Fuel consumed during specified Outage" is annual fuel use. The "Present value of annual ... bill" rows are year-one bills. "PV degradation rate (%/year)" shows a fraction. Battery Charge Percentage shows a 0-1 fraction.
- "Percent electricity from on-site renewable resources" comes from REopt's on-site-and-grid renewable fraction, so it may include renewable energy in grid purchases.
- In a multi-site run, `ProForma.xlsx`, `results.json` and the other raw REopt files are overwritten for each scenario, so the files left in the model folder belong to the last (Single-site) scenario. The on-page tables cover every scenario.
- If the business-as-usual year-one bill is zero (for example, a zero-cost tariff), the percent bill reduction divides by zero and the run fails.
- The Fossil Generator Cost tooltip says $/kWh; the input is in $/kW. The Wind, Battery and Fossil MACRS tooltips say "for solar"; each applies to its own technology.

## Related Models

- [derConsumer](Models-~-derConsumer.md): cost-benefit analysis for a residential member enrolling behind-the-meter DERs in a utility program; uses REopt.jl for the battery and generator. Hidden from the New Model menu.
- [derUtilityCost](Models-~-derUtilityCost.md): cost-benefit analysis for a utility enrolling and controlling a fleet of member-owned behind-the-meter DERs; uses REopt.jl for the battery and generator. Hidden from the New Model menu.
- [solarFinancial](Models-~-solarFinancial.md): detailed financial analysis of a single PV system, without optimization.
- [storagePeakShave](Models-~-storagePeakShave.md): demand-charge savings, NPV and payback of a given battery fleet used for peak shaving, without REopt.
- [microgridControl](Models-~-microgridControl.md): operational switching and dispatch of networked microgrids on a feeder during an outage. Hidden, and currently fails on every run.
