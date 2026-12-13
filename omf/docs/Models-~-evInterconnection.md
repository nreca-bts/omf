## Introduction

The evInterconnection (Electric Vehicle Interconnection Analysis) model answers the question: if a fleet of electric vehicles charges at one site, what does the charging load look like, what does it do to the site's annual load and electricity bill, and how does the feeder respond when the combined peak is placed at that site? It is aimed at utility engineers and fleet planners doing a first screening of a fleet charging installation.

The model combines four pieces: a Python random (Monte Carlo) simulation of vehicle charging at one-minute resolution, a fuel-cost comparison between gasoline and electric vehicles, a feeder power flow and protective-device check using GridLAB-D or OpenDSS through [voltageDrop](Models-~-voltageDrop.md), and a REopt.jl run (through `omf/solvers/reopt_jl`, which uses Julia) that prices the combined annual load. Charts are drawn with matplotlib.

## Walkthrough

### Running the example

Choose **evInterconnection** from the New Model menu and give the model a name. The new model is set up with:

- Feeder: `Olin Barre Fault`, copied from `omf/static/publicFeeders/Olin Barre Fault.omd` into the model folder.
- Load shape: `input - 200 Employee Office, Springfield Illinois, 2001.csv` from `omf/static/testFiles/`, an hourly load for one year for a 200-employee office building.
- Site location: Springfield, Illinois (latitude 39.7817, longitude -89.6501), year 2001.
- Fleet: 50 vehicles with 50 kWh batteries charging at 40 kW, arriving between 08:00 and 10:00, with the site's EV charging capped at 150 kW.
- Load Name: `62474211556`, a 120 V `triplex_node` in the Olin Barre Fault feeder. The combined building and EV peak is placed on this object for the "With Load" power flows.

Click **Run Model**. A run on the example took about one minute in the screenshot below.

![Model inputs](images/evInterconnection_modelInputs.png)

### Inputs

Feeder and map:

| Input | Default | Units | Description |
|---|---|---|---|
| Feeder (`feederName1`, Open Editor button) | Olin Barre Fault | - | The GridLAB-D feeder used for the power flows. Opens the feeder editor. The model uses the selected input feeder. |
| Power Flow Engine (`powerFlowEngine`) | GridLAB-D | - | Use GridLAB-D or OpenDSS for all three feeder snapshots. Both options read the same GridLAB-D feeder. Existing studies default to GridLAB-D. |
| Layout Algorithm (`layoutAlgorithm`) | Geospatial | - | How the feeder maps are drawn. Geospatial uses the coordinates in the feeder; Force Directed spaces elements evenly (useful for feeders without location data). |
| Load Name (`loadName`) | 62474211556 | - | Name of the feeder object where the combined building and EV peak is placed. Choose a named `triplex_node` or `triplex_load` for a split-phase service, or a named `load` or `pqload` for one to three phases. Any other object type, or a name not in the feeder, stops the run with an error. |

Site and tariff (used by REopt and the cost tables):

| Input | Default | Units | Description |
|---|---|---|---|
| Latitude (`latitude`) | 39.7817 | degrees | Site latitude passed to REopt. |
| Longitude (`longitude`) | -89.6501 | degrees | Site longitude passed to REopt. |
| Cost of Energy (`energyCost`) | 0.12 | $/kWh | Flat energy rate. Used for the EV fuel cost, the business-as-usual bill and the REopt blended energy rate. |
| Demand (`demandCost`) | 0.1 | $/kW-month | Flat rate applied to the peak of each month in all three bills. |
| Hourly Load Shape (stored as `input_loadShape.csv`, named in `loadShapeDataFileName`; name shown in `fileName`) | input - 200 Employee Office, Springfield Illinois, 2001.csv | kW | The site's hourly load without EVs, 8760 values. See Input file formats. |
| Year (`year`) | 2001 | - | Calendar year of the load shape, passed to REopt. Four digits. |

Fleet and charging:

| Input | Default | Units | Description |
|---|---|---|---|
| Battery Size (`batterySize`) | 50 | kWh | Battery capacity of each vehicle. |
| Charge Rate (`chargeRate`) | 40 | kW | Charging power of each vehicle while it charges. |
| Efficiency (`efficiency`) | 0.5 | miles per kWh | Electric vehicle efficiency used for the daily mileage comparison. |
| Gas Efficiency (`gasEfficiency`) | 8 | miles per gallon | Fuel economy of the comparable gasoline vehicle. |
| Number of Vehicles (`numVehicles`) | 50 | vehicles | Fleet size. Whole number. |
| Arrival Start Hour (`startHour`) | 8 | hour of day (0-23) | Start of the arrival window. |
| Arrival End Hour (`endHour`) | 10 | hour of day (0-23) | Last possible arrival. An end hour earlier than the start crosses midnight. Equal hours put every arrival at that time. |
| Charge Limit (`chargeLimit`) | 150 | kW | Site-wide cap on total EV charging used for the controlled-charging profile. |
| Min. arrival charge (%) (`minCharge`) | 10 | % | Lowest battery state of charge on arrival. |
| Max. arrival charge (%) (`maxCharge`) | 50 | % | Highest battery state of charge on arrival. Both bounds must be within 0 to 100 and ordered. |
| Fuel Cost (`gasCost`) | 2.70 | $/gallon | Gasoline price. |
| Vehicle Workload (`workload`) | 40 | miles per vehicle per day | Daily distance driven, used only in the Fuel Cost Comparison. |

### Input file formats

**Hourly Load Shape (.csv file).** A CSV file with no header and exactly 8760 rows, one per hour of the year starting January 1 at 00:00. For a leap year include February 29 and omit December 31 to match REopt. The first column must contain finite, nonnegative site consumption in kW. The model ignores other columns and rejects negative readings because this scenario has no generation or export tariff. A file with a different number of rows stops the run with an error. The first rows of the example file `omf/static/testFiles/input - 200 Employee Office, Springfield Illinois, 2001.csv` are:

```
76.6992804
79.62543428
81.65211788
```

### Outputs

**EV Charging Demand.** The chart shows the repeating daily profile, including any overnight charging. The coloured bands show individual vehicles after controlled charging. The solid black line shows uncontrolled demand and the dotted line shows controlled demand. The daily energy total includes the fraction of the final minute needed to fill each battery.

![EV charging demand](images/evInterconnection_chargingDemand.png)

**Fuel Cost Comparison.** Daily gasoline and electricity use, costs and savings appear separately per vehicle and for the fleet. With the defaults each vehicle uses 5 gallons or 80 kWh daily for the entered mileage. For 50 vehicles this equals 250 gallons or 4,000 kWh. This mileage calculation is independent of the simulated charging schedule.

![Fuel cost comparison](images/evInterconnection_fuelCostComp.png)

**Energy Cost Comparison.** Three annual electricity bills before tax and the incremental cost of EVs.

- Building only uses the uploaded load shape and monthly peaks.
- Building with EVs uses the REopt business-as-usual bill for building plus controlled EV demand.
- Building with EVs (REopt optimized) uses the REopt year-one bill. The scenario includes no generation or storage, so this matches the other EV bill.
- Incremental EV cost is the building bill with EVs less the building-only bill.

![Energy cost comparison](images/evInterconnection_energyCostComp.png)

**Voltage Drop Diagram.** Three tabs show maps from the selected engine. GridLAB-D uses 2000-01-01 00:00 and OpenDSS uses the static feeder values. Nodes are coloured by per-unit voltage on a 0.9 to 1.1 scale and lines by percent of their rating.

- Base: the feeder as it is.
- With Load: the Load Name object set to the peak one-minute site demand. Both EV snapshots disconnect demand players on the selected object so recorded readings cannot override its peak. The base feeder keeps its original players. Each minute includes that hour's building load and the fleet's controlled charging power. The node is labelled "LOAD: <name>".
- With Load and REopt: the Load Name object set to the peak of REopt's grid-to-load series adjusted for the within-hour EV charging peak. With no technologies in the scenario, this is the same peak as With Load.

![Voltage drop diagram](images/evInterconnection_voltageDrop.png)

**Protective Device Status.** Three tabs (Base, With Load, With Load and REopt) matching the power flows above. Each table lists every fuse, switch, recloser and sectionalizer with its Protective Device Name, Device Type, Initial States and Final States per phase, and Changes. The model reads the final phase states from each GridLAB-D solve or the static fuse check in OpenDSS. "No Change" means the final states match the input states. A temporary operation that resets before the solve ends does not appear as a change.

![Protective device status](images/evInterconnection_protectiveDeviceStatus.png)

**Load Shape Visualization.** Three tabs:

- Combined Load Shape Carpet Plot: a grid of small daily plots, each the building load (bottom band) with the 24-hour controlled EV profile stacked on top. Panels run left to right, then top to bottom, one day per panel, starting with January 1. The column headings 1-12 and row numbers 1-31 are panel positions, not months and days of the month.
- Combined Load Shape Carpet Plot with REopt: the same layout built from REopt's grid-to-load series (with the EV profile subtracted for the bottom band and stacked back on top).
- Maximum Daily Combined Load Shape: the building load on the day of the combined annual peak with the EV profile stacked on top, and a dotted black line for REopt's grid-to-load series on that same day.

![Load shape visualization](images/evInterconnection_loadShape.png)

The raw output files include `output - evInterconnection combined load shapes.csv` (the 8760-hour building + EV load in kW, one value per line), the REopt input and result files (`Scenario_test_POST.json`, `REoptInputs.json`, `results.json`), and the PNG and HTML pieces of the page.

## Methodology

**Charging simulation.** For each vehicle the model draws:

- an arrival minute, uniformly at random between `startHour` x 60 and `endHour` x 60;
- an arrival state of charge, uniformly at random between `minCharge` and `maxCharge` (as fractions).

Each vehicle needs (1 − arrival state of charge) × `batterySize` kWh. Uncontrolled charging starts at arrival and continues at `chargeRate` until full. The average power in the final minute delivers exactly the remaining energy.

**Controlled charging.** Each minute, connected vehicles request up to their charger rating or the energy remaining on their battery. If the fleet exceeds the available site power, the model scales requests proportionally and carries the balance forward. It reserves any power already allocated to the same clock minute in the repeating profile. A run stops with an error if the fleet cannot finish charging before the next daily arrival under this sharing rule.

**Daily EV profile and combined load.** The model assigns charging after midnight to the corresponding early hours of the repeated day. It averages each set of 60 minute values into hourly kW and adds the 24-hour profile to every day of the 8,760-hour building load. For example, a 10 kWh session starting at 23:00 with a 7 kW charger and 5 kW site cap adds 5 kWh before midnight and 5 kWh after midnight, or 3,650 kWh per year.

**Fuel cost comparison.** Per vehicle per day:

- gallons = `workload` / `gasEfficiency`; gas cost = gallons x `gasCost`;
- kWh = `workload` / `efficiency`; electricity cost = kWh x `energyCost`;
- savings = gas cost - electricity cost.

Fleet totals multiply each by `numVehicles`.

**Power flows.** The selected engine solves the original feeder, the maximum one-minute site demand and the corresponding maximum grid supply with REopt. Each case starts from the original feeder. The voltage map and device table use the same final solution. The model treats building demand as constant within each hour. It adds the difference between the peak and mean charging power for that hour to the hourly site or grid supply. A 60 kW charger running for 15 minutes on a 10 kW building load gives a 70 kW feeder snapshot and a 25 kW billing-hour average.

**OpenDSS screening.** OpenDSS converts the feeder for each case with regulator taps and capacitor states held fixed. For each fuse with a positive current limit, it compares phase current in amperes with the limit, opens overloaded phases and solves again until no further phases open. Disconnected services show zero voltage. Switches, reclosers and sectionalizers retain their starting states. This is a steady-state overload check. It cannot predict trip timing or coordination. Choose GridLAB-D for player-driven demand, house end uses and weather-dependent `pqload` objects.

The offline regression in `tests/test_interconnection_engines.py` compares the source real power and every energized phase voltage to GridLAB-D within 1% at three load levels on IEEE 13, IEEE 37 and the Olin Barre co-op feeder. A separate case checks that a blown fuse does not carry over to a later run.

The combined profile includes the building, so the two EV snapshots replace all real demand on the selected object. They retain fixed reactive power but remove its ZIP, current and impedance loads, including their reactive components. Other objects on the same bus are unchanged. A split-phase service receives the full peak between the two legs through `power_12_real` on a `triplex_node` or `constant_power_12_real` on a `triplex_load`. For a `load` or `pqload`, the model splits the peak equally among its connected A, B and C phases. A `pqload` uses explicit wye or delta constant-power terminals so a three-phase parent meter can serve a single-phase site. For example, a 90 kW site on phases B and C receives 45 kW on each. If the feeder omits the phases property, the model assumes three phases. The modified feeder is saved in the model folder as `Olin Barre Fault - evInterconnection.omd`.

**REopt.** The combined 8760-hour load, the year, the site latitude and longitude, and the blended energy and demand rates are written to `Scenario_test_POST.json` and solved with REopt.jl through `omf.solvers.reopt_jl`. No PV, storage or generator technologies are included. The model reads `ElectricTariff.year_one_bill_before_tax_bau`, `ElectricTariff.year_one_bill_before_tax` and `ElectricUtility.electric_to_load_series_kw`. If REopt does not return an optimal status, the run stops with "Error: REopt results generated are invalid".

**Building-only bill.** Sum of the 12 monthly peaks in kW × `demandCost` + annual building kWh × `energyCost`. A flat 10 kW load at $5/kW-month incurs $600 per year in demand charges.

## Assumptions and Limitations

- The simulation is random and not seeded, so the charging chart and all values derived from it change from run to run.
- The same weekday charging pattern is applied to every day of the year, including weekends and holidays. There is one charging site.
- Workload and efficiency determine the daily driving comparison. The electricity bill uses the simulated energy required to fill the batteries, which can differ from the mileage estimate.
- No generation or storage is included in REopt. The optimized bill, power flow and status table therefore repeat the building-with-EVs case.
- The entire site peak (building plus EVs) is placed on a single feeder object. The default object is a 120 V triplex node, which is not sized for a load of this size. Each power flow is a single snapshot, not a time series.
- If the selected feeder is missing, the model folder must contain exactly one input `.omd` file. It skips `Olin Barre Fault - evInterconnection.omd`, the copy with the raised load that each run writes into the same folder.
- The default engine requires GridLAB-D. OpenDSS uses OpenDSSDirect.py. Both routes use Julia with REopt.jl for pricing. REopt runs without a precompiled system image, which makes it slower, and the first REopt run on a server may need to install Julia and its packages.
- The automated test replaces REopt with the result it gives the default scenario, in which the grid serves the whole load, so the OMF test suite does not check the REopt run itself.

## Related Models

- [voltageDrop](Models-~-voltageDrop.md): the feeder voltage map used for the three Voltage Drop Diagram tabs, and the protective-device status table of its fault option used for the three Protective Device Status tabs.
- [derInterconnection](Models-~-derInterconnection.md): a feeder impact study for a new generator connection rather than a new load.
- [hostingCapacity](Models-~-hostingCapacity.md): bus-by-bus capacity for new load or generation, a broader way to ask how much load a location can take.
- [microgridDesign](Models-~-microgridDesign.md): REopt with PV, storage and generators, for sites where on-site technologies would change the bill.
- [evRange](Models-~-evRange.md) (experimental, hidden from the New Model menu): map of public EV charging stations and the area within a set distance of them.
