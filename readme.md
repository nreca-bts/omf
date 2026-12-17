# Open Modeling Framework

OMF helps electric utilities model their grids and evaluate changes such as adding solar, installing batteries, and improving reliability. [Open OMF in your browser](https://omf.coop/), [read the full documentation](./omf/docs/README.md), or install your own copy with `python -m pip install 'git+https://github.com/nreca-bts/omf'`

<!-- omf-catalog:start -->
## Overview

#### GIS feeder editor

Select a line on the map to inspect its connections or edit its properties. [GIS feeder editor guide](./omf/docs/Other-~-gridEdit.md)

[![GIS feeder editor showing a feeder on a satellite map with an overhead line's properties open](./omf/docs/images/mapEditor_overview.png)](./omf/docs/images/mapEditor_overview.png)

#### DER interconnection

Compare feeder voltages at peak and minimum load with a proposed generator on or off. [DER interconnection guide](./omf/docs/Models-~-derInterconnection.md)

[![Peak-load voltages on a 120-volt base with the proposed generator on](./omf/docs/images/overview/der-interconnection.png)](./omf/docs/images/overview/der-interconnection.png)

#### Solar hosting capacity

Find where the feeder can accommodate more solar and how much each site can add. [Hosting capacity guide](./omf/docs/Models-~-hostingCapacity.md)

[![Feeder map color-coded by hosting capacity in kilowatts with one bus selected](./omf/docs/images/overview/hosting-capacity.png)](./omf/docs/images/overview/hosting-capacity.png)

#### Microgrid resilience

See how long a microgrid can serve critical loads depending on when an outage begins. [Microgrid design guide](./omf/docs/Models-~-microgridDesign.md)

[![Hours of critical load served by outage start time and the probability of serving it for up to 72 hours](./omf/docs/images/overview/microgrid-resilience.png)](./omf/docs/images/overview/microgrid-resilience.png)

---

The six featured studies cover common co-op decisions. **Beta** studies offer additional analyses. Check their assumptions against local data before using the results.

## Plan grid upgrades and evaluate new connections

| Model | Question it answers | Inputs | Outputs |
| --- | --- | --- | --- |
| [circuitRealTime](./omf/docs/Models-~-circuitRealTime.md) · Beta | How does a circuit respond as I change it? | Circuit components and parameters | Interactive voltages, currents, and waveforms |
| [cvrDynamic](./omf/docs/Models-~-cvrDynamic.md) · Beta | How does conservation voltage reduction affect a feeder over time, and what could it save? | Feeder, energy and program costs, and a simulation period or, for a quick estimate, monthly average and peak demand | With/without CVR load, losses, voltages, tap changes, and savings, or a quick estimate of monthly energy, loss, and peak reductions and their dollar value |
| [derInterconnection](./omf/docs/Models-~-derInterconnection.md) · Beta | How would a proposed generator affect the feeder? | Feeder, DER location and equipment, operating scenarios, and screening thresholds | Voltage and thermal maps, flicker and tap checks, fault-current tables, and an interactive map of voltage and fault-current changes |
| [evInterconnection](./omf/docs/Models-~-evInterconnection.md) · Beta | Can a feeder serve a proposed EV charging load? | Feeder and charging location, vehicle and charger assumptions, and rates | Charging demand, feeder voltages, protective device response, and energy costs |
| [feederFlexibility](./omf/docs/Models-~-feederFlexibility.md) · Beta | What could we save with voltage control, demand response, efficiency or local generation? | OpenDSS feeder, daily load or a load period, control targets, dispatch, operation limits and rates | Energy bills, peak demand, voltage violations and load sensitivity, or a screening volt-VAR schedule with switching counts and a before-and-after voltage map |
| [feederQuality](./omf/docs/Models-~-feederQuality.md) · Beta | Do harmonic distortion, fault duty or protective device coordination warrant a closer look? | OpenDSS feeder with its protective devices, buses to study, load current spectra, points of common coupling, rating and margin | Fault current and coordination by bus, IEEE 519 voltage and current distortion checks, and a map |
| [hostingCapacity](./omf/docs/Models-~-hostingCapacity.md) | How much additional solar can the grid host? | AMI data or a feeder model, depending on the method | Hosting capacity estimates, tables, and maps where supported |
| [hostingExpansion](./omf/docs/Models-~-hostingExpansion.md) · Beta | How does proposed solar generation line up with system load? | AMI or direct load data, site and year, and solar system size | Plots comparing estimated solar output with system demand and, for the Iowa 240 test circuit only, an upgrade plan to reach a hosting capacity target |
| [largeLoad](./omf/docs/Models-~-largeLoad.md) · Beta | How much new load, such as a data center, can a feeder bus take, and would a transmission branch outage limit it? | OpenDSS feeder and bus, requested MW and power factor, optional hourly shape, and optional MATPOWER case and bus | Screening limits with the binding voltage, line, transformer or N-1 constraint, margin charts and a per-bus map |
| [phaseBalance](./omf/docs/Models-~-phaseBalance.md) · Beta | Could inverter controls reduce phase imbalance on this feeder? | Feeder, inverter and control settings, and cost assumptions | Voltage and imbalance comparisons and estimated financial effects |
| [solarEngineering](./omf/docs/Models-~-solarEngineering.md) · Beta | How do solar or other changes affect feeder performance? | One GridLAB-D feeder (solved in GridLAB-D or OpenDSS) or multiple GridLAB-D cases, simulation period and cost assumptions | Generation, meter voltages, controls and side-by-side power and cost comparisons |
| [resourcePlanning](./omf/docs/Models-~-resourcePlanning.md) · Beta | Which capacity additions meet our reliability target at least cost? | Coincident load, solar and wind profiles for one or more years, generator and storage availability, online and retirement years, growth, costs and shortage limit | Expected shortage hours and days, unserved energy, capacity, energy, ELCC and costs by year, and a discounted expansion plan |
| [transmission](./omf/docs/Models-~-transmission.md) · Beta | Where could a branch outage overload the network, and what dispatch would minimize cost? | MATPOWER case with buses, branches, generators and, for optimization, costs and limits | AC or DC power flow, DC optimal dispatch, a branch N-1 contingency screen and optional checks for a proposed load |
| [voltageDrop](./omf/docs/Models-~-voltageDrop.md) | Where are voltages high or low on a feeder, and how will it and its protection respond to a fault? | Feeder, display options, and an optional fault type and location | Color-coded voltage map across the feeder, per-unit node voltages as an interactive map overlay and, with a fault, protective device response |
| [workPlan](./omf/docs/Models-~-workPlan.md) | Which upgrades should the co-op schedule, and what would each year cost? | OpenDSS circuit, load growth by customer class, new loads, design criteria, unit costs and optional annual budget | Equipment violations, proposed projects and phased construction spending with budget gaps |

## Improve reliability and plan communications coverage

| Model | Question it answers | Inputs | Outputs |
| --- | --- | --- | --- |
| [commsBandwidth](./omf/docs/Models-~-commsBandwidth.md) · Beta | Can the communications network carry simultaneous meter traffic? | Feeder, meter packet size, and radio and fiber capacities | Network layout, overloaded collectors or links, and equipment costs |
| [newResDist](./omf/docs/Models-~-newResDist.md) · Beta | Which lines and critical loads do the recorded outages affect? | Feeder, outage history, critical loads and unit costs | Per-event interruptions, unmatched records and mitigation cost estimates |
| [outageCost](./omf/docs/Models-~-outageCost.md) | What do outages cost members, and how much could switching help? | Outage records, study period, feeder, ties, customer count and optional flat interruption costs or ICE / LBNL estimates by customer class | Reliability indices, major-event days and estimated interruption costs with and without fault location, isolation and service restoration (FLISR) |
| [outageResilience](./omf/docs/Models-~-outageResilience.md) · Beta | Which circuit upgrades reduce the cost of outages the most within a budget? | Feeder, outage record or failure rates, upgrade costs, budget, and an optional customer file and custom user upgrades | Reliability indices and outage costs of the existing and upgraded circuit, the upgrades picked with their benefit/cost, and maps of protection zones and restoration times |
| [rfCoverage](./omf/docs/Models-~-rfCoverage.md) · Beta | Where might a radio tower provide coverage? | Tower coordinates, height, power, frequency, and terrain | Map of estimated signal coverage |
| [smartSwitching](./omf/docs/Models-~-smartSwitching.md) · Beta | How much reliability benefit could an added recloser provide? | Feeder, proposed recloser location, and historical or simulated faults | Before/after reliability metrics, outage costs, and feeder graphic |

## Compare solar, microgrid and storage investments

| Model | Question it answers | Inputs | Outputs |
| --- | --- | --- | --- |
| [microgridDesign](./omf/docs/Models-~-microgridDesign.md) · Beta | Which mix of generation and storage is economical for a site? | A year of load, site details, tariffs, technology costs, and outage assumptions | REopt equipment sizing, financial results, dispatch, and outage resilience |
| [pvWatts](./omf/docs/Models-~-pvWatts.md) · Beta | How much electricity would a PV system generate? | Site, array size and orientation, inverter efficiency, and simulation period | Estimated AC generation over time |
| [solarCashflow](./omf/docs/Models-~-solarCashflow.md) · Beta | How might member-owned solar change utility finances and customer bills? | Utility costs and rates, member counts, and solar adoption and size | Monthly generation, revenue, and bills for solar and non-solar members |
| [solarConsumer](./omf/docs/Models-~-solarConsumer.md) · Beta | How do rooftop purchase, community solar, and a solar PPA compare for a household? | Site, monthly use, retail and solar prices, and metering rules | Estimated generation and costs under each option |
| [solarFinancial](./omf/docs/Models-~-solarFinancial.md) · Beta | What is the financial return of a PV project, and how does financing affect a co-op solar plant's cost? | Site and PV specs, and installation and operating costs and energy value or, for a utility-scale plant, construction costs and financing assumptions | Generation estimates, annual and cumulative cash flow, and project returns, or a cost breakdown and levelized cost by financing structure |
| [storagePeakShave](./omf/docs/Models-~-storagePeakShave.md) | How much could a battery save in demand charges or earn by charging at low prices and discharging at high prices, and how much storage would keep a transformer or line below its limit? | Load profile, battery specs and costs, and demand charges and dispatch strategy, hourly prices, or an equipment loading limit and upgrade costs | Monthly peak reductions, arbitrage value, or required batteries and deferral economics, with battery dispatch and cash flow or avoided cost |

## Forecast demand, compare rates and check meter data

| Model | Question it answers | Inputs | Outputs |
| --- | --- | --- | --- |
| [anomalyDetector](./omf/docs/Models-~-anomalyDetector.md) · Beta | Which load readings look unusually high or low? | Time-stamped demand history and, for some methods, weather | Demand plots with flagged observations |
| [demandResponse](./omf/docs/Models-~-demandResponse.md) | How might customers respond to a peak-time rebate, critical-peak, or time-of-use rate? | A year of hourly demand and program or rate assumptions | Changed load profile, peak reduction, and costs and benefits |
| [disaggregation](./omf/docs/Models-~-disaggregation.md) · Beta | How much of the meter total did each appliance use? | Labeled training readings and whole-building test readings | Estimated appliance loads, energy and residual error |
| [forecastLoad](./omf/docs/Models-~-forecastLoad.md) · Beta | When might demand peak, and how could growth and solar change future net load? | Historical demand and temperatures for short-term forecasts, or hourly profiles and growth assumptions for long-term scenarios | Forecast errors, peak likelihood or projected net load under different scenarios |
| [measurementVerification](./omf/docs/Models-~-measurementVerification.md) · Beta | How much energy did an efficiency project save at one site? | Daily or hourly meter data, temperatures or an airport weather station, and baseline and reporting dates | CalTRACK baseline model, fit statistics against ASHRAE Guideline 14, and avoided energy by month with its uncertainty |
| [phaseId](./omf/docs/Models-~-phaseId.md) · Beta | Which phase is each meter likely connected to? | AMI voltage time series, meter IDs, and recorded phases | Inferred phases, confidence, and flagged discrepancies |
| [transformerPairing](./omf/docs/Models-~-transformerPairing.md) · Beta | Which meters may be mapped to the wrong transformer? | Customer IDs and AMI voltage, real power, and reactive power | Suspected mapping corrections and correlation results |
| [vbatDispatch](./omf/docs/Models-~-vbatDispatch.md) · Beta | How much peak demand could flexible thermal loads avoid, and what could they earn across stacked services? | Device counts and settings, temperature and demand profiles, and tariffs or, for stacked services, hourly load, regulation prices, and service and payment assumptions | Virtual battery capacity, dispatch, adjusted peaks, and bill savings, or stacked revenue, cash flow, and payback |
| [weatherPull](./omf/docs/Models-~-weatherPull.md) · Beta | What historical weather data can I use for a model? | Data source, location or station, year, and parameter | Weather time series and downloadable CSV |
<!-- omf-catalog:end -->

## General platform functionality

OMF's Python libraries let you build custom studies from the same circuit, mapping, and simulation tools used by the models above.

- **Reuse circuit models across tools.** Import Milsoft WindMil and CYME feeder exports, SMART-DS OpenDSS feeders, and unbalanced, multi-voltage GeoJSON and distribution CIM feeders. Convert GridLAB-D and compatible OpenDSS circuits to OMF's JSON feeder format (`.omd`), which stores equipment, connectivity, coordinates, and attachments. [WindMil import](./omf/docs/Other-~-Windmil-Data-Import.md) · [OpenDSS import requirements](./omf/docs/Other-~-OpenDSS-Syntax-Requirements.md)
- **Map and edit feeder topology.** Add or move equipment and edit its electrical parameters in the browser. From Python, export a feeder as GeoJSON for GIS work, generate a standalone HTML map, or trace the shortest path between two devices. [GIS feeder editor guide](./omf/docs/Other-~-gridEdit.md) · [Geospatial library](./omf/solvers/geo.py) · [Feeder viewer](./omf/solvers/distNetViz.py)
- **Drive simulations with measured load and weather.** Apply interval meter readings as load shapes at individual feeder objects or calibrate a feeder against substation SCADA data. Pull historical temperature, wind, and irradiance series for load and generation studies. [Load modeling](./omf/docs/Other-~-gridEdit.md#ami-load-modeling) · [Weather tools](./omf/docs/Models-~-weatherPull.md)
- **Script power flow, generation, and optimization.** Run distribution studies with GridLAB-D or OpenDSS, solve MATPOWER-format transmission cases with PYPOWER, estimate solar output with PySAM, and size and dispatch microgrid resources with REopt. [Solver interfaces](./omf/solvers) · [Transmission library](./omf/solvers/transmission/__init__.py)
- **Simplify OpenDSS feeders for larger studies.** Merge compatible line segments and aggregate secondary loads and service transformers to reduce the number of elements a simulation has to solve. [Feeder reduction guide](./omf/docs/Other-~-modelReduction.md)
- **Prepare circuit data for sharing.** Replace equipment and bus names, move or randomize coordinates, and perturb selected electrical values on a copy of a distribution or transmission model. [Anonymization library](./omf/solvers/anonymization.py)

## Installation

Run OMF locally with Git and a Python environment.

~~~bash
python -m pip install 'git+https://github.com/nreca-bts/omf'
~~~

See the [installation and test guide](./omf/docs/Dev-~-Installation-Instructions.md) for solver setup, smoke tests, and Docker.
