## Introduction

The evInterconnection (Electric Vehicle Interconnection Analysis) model answers the question: if a fleet of electric vehicles charges at one site, what does the charging load look like, what does it do to the site's annual load and electricity bill, and how does the feeder respond when the combined peak is placed at that site? It is aimed at utility engineers and fleet planners doing a first screening of a fleet charging installation.

The model combines four pieces: a Python random (Monte Carlo) simulation of vehicle charging at one-minute resolution, a fuel-cost comparison between gasoline and electric vehicles, a GridLAB-D power flow and protective-device check of the feeder (through the same code used by the [voltageDrop](Models-~-voltageDrop.md) and [faultAnalysis](Models-~-faultAnalysis.md) models), and a REopt.jl run (through `omf/solvers/reopt_jl`, which uses Julia) that prices the combined annual load. Charts are drawn with matplotlib.

With the matplotlib version in the OMF's Python 3.11 environment (3.11.2), a run currently stops with an error before any results are produced; see Assumptions and Limitations.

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
| Feeder (`feederName1`, Open Editor button) | Olin Barre Fault | - | The GridLAB-D feeder used for the power flows. Opens the feeder editor. At run time the model uses the first `.omd` file it finds in the model folder (see Limitations). |
| Layout Algorithm (`layoutAlgorithm`) | Geospatial | - | How the feeder maps are drawn. Geospatial uses the coordinates in the feeder; Force Directed spaces elements evenly (useful for feeders without location data). |
| Load Name (`loadName`) | 62474211556 | - | Name of the feeder object where the combined building and EV peak is placed. It must be a `triplex_node` or `triplex_load` (the peak is written to `power_12_real`) or a `load` or `pqload` (the peak is split evenly across `constant_power_A_real`, `_B_real` and `_C_real`). Any other object type, or a name not in the feeder, stops the run with an error. |

Site and tariff (used by REopt and the cost tables):

| Input | Default | Units | Description |
|---|---|---|---|
| Latitude (`latitude`) | 39.7817 | degrees | Site latitude passed to REopt. |
| Longitude (`longitude`) | -89.6501 | degrees | Site longitude passed to REopt. |
| Cost of Energy (`energyCost`) | 0.12 | $/kWh | Flat energy rate. Used for the EV fuel cost, the business-as-usual bill and the REopt blended energy rate. |
| Cost of Demand (`demandCost`) | 0.1 | $/kW | Flat demand rate. REopt treats it as $/kW per month; the business-as-usual line applies it once to the annual peak (see Methodology). |
| Hourly Load Shape (`loadShape`, file name in `fileName`) | input - 200 Employee Office, Springfield Illinois, 2001.csv | kW | The site's hourly load without EVs, 8760 values. See Input file formats. |
| Year (`year`) | 2001 | - | Calendar year of the load shape, passed to REopt. Four digits. |

Fleet and charging:

| Input | Default | Units | Description |
|---|---|---|---|
| Battery Size (`batterySize`) | 50 | kWh | Battery capacity of each vehicle. |
| Charge Rate (`chargeRate`) | 40 | kW | Charging power of each vehicle while it charges. |
| Efficiency (`efficiency`) | 0.5 | miles per kWh | Electric vehicle efficiency. The page label says "mpk"; the value is used as miles per kWh. |
| Gas Efficiency (`gasEfficiency`) | 8 | miles per gallon | Fuel economy of the comparable gasoline vehicle. |
| Number of Vehicles (`numVehicles`) | 50 | vehicles | Fleet size. Whole number. |
| Arrival Start Hour (`startHour`) | 8 | hour of day (0-23) | Start of the arrival window. |
| Arrival End Hour (`endHour`) | 10 | hour of day (0-23) | End of the arrival window. Each vehicle's arrival minute is drawn uniformly between the start and end hour. Must not be earlier than the start hour. |
| Charge Limit (`chargeLimit`) | 150 | kW | Site-wide cap on total EV charging used for the controlled-charging profile. |
| Minimum Necessary Charge (`minCharge`) | 10 | % | Lower bound of each vehicle's state of charge on arrival (see Methodology). |
| Maximum Necessary Charge (`maxCharge`) | 50 | % | Upper bound of each vehicle's state of charge on arrival. |
| Fuel Cost (`gasCost`) | 2.70 | $/gallon | Gasoline price. |
| Vehicle Workload (`workload`) | 40 | miles per vehicle per day | Daily distance driven, used only in the Fuel Cost Comparison. |

### Input file formats

**Hourly Load Shape (.csv file).** A CSV file with no header and exactly 8760 rows, one per hour of the year starting January 1 at 00:00. The first column is the site load in kW; any other columns are ignored. A file with a different number of rows stops the run with an error. The first rows of the example file `omf/static/testFiles/input - 200 Employee Office, Springfield Illinois, 2001.csv` are:

```
76.6992804
79.62543428
81.65211788
```

### Outputs

**EV Charging Demand.** A chart of fleet charging power (kW) against time of day over a 30-hour window (hours 0-29). The coloured bands are the individual vehicles after controlled charging, stacked. The solid black line is total uncontrolled charging (every vehicle charges at full rate as soon as it arrives); the dotted black line is total controlled charging, held at or below the Charge Limit.

![EV charging demand](images/evInterconnection_chargingDemand.png)

**Fuel Cost Comparison.** Daily gasoline and electricity use and cost for the fleet, and the daily savings per vehicle and for the whole fleet. The lines labelled "Total gas used daily" and "Total energy used daily" are per-vehicle quantities (for the defaults, 40 miles / 8 mpg = 5 gallons and 40 miles / 0.5 miles per kWh = 80 kWh per vehicle). The values are printed unrounded.

![Fuel cost comparison](images/evInterconnection_fuelCostComp.png)

**Energy Cost Comparison.** Three yearly electricity bills:

- Business as usual (no EVs): computed by the model from the uploaded load shape.
- with EVs: REopt's business-as-usual year-one bill (before tax) for the building plus EV load.
- with EVs and microgrid: REopt's optimized year-one bill (before tax). Because no generation or storage technologies are included in the REopt scenario, this equals the "with EVs" line.

![Energy cost comparison](images/evInterconnection_energyCostComp.png)

**Voltage Drop Diagram.** Three tabs of feeder maps from GridLAB-D power flows at 2000-01-01 00:00. Nodes are coloured by per-unit voltage on a 0.9 to 1.1 scale and lines by percent of their rating.

- Base: the feeder as it is.
- With Load: the Load Name object set to the peak of the combined (building + EV) load shape. The node is labelled "LOAD: <name>".
- With Load and REopt: the Load Name object set to the peak of REopt's grid-to-load series. With no technologies in the scenario, this is the same peak as With Load.

![Voltage drop diagram](images/evInterconnection_voltageDrop.png)

**Protective Device Status.** Three tabs (Base, With Load, With Load and REopt) matching the power flows above. Each table lists every fuse, switch, recloser and sectionalizer with its Protective Device Name, Device Type, Initial States and Final States per phase, and Changes. "No Change" means the device did not operate; a change is shown in red as "Phase X : initial -> final".

![Protective device status](images/evInterconnection_protectiveDeviceStatus.png)

**Load Shape Visualization.** Three tabs:

- Combined Load Shape Carpet Plot: a grid of small daily plots, each the building load (bottom band) with the 24-hour controlled EV profile stacked on top. Panels run left to right, then top to bottom, one day per panel, starting with the second day of the year. The column headings 1-12 and row numbers 1-31 are panel positions, not months and days of the month.
- Combined Load Shape Carpet Plot with REopt: the same layout built from REopt's grid-to-load series (with the EV profile subtracted for the bottom band and stacked back on top).
- Maximum Daily Combined Load Shape: the building load on the day of the combined annual peak with the EV profile stacked on top, and a dotted black line for REopt's grid-to-load series on the day of its own peak.

![Load shape visualization](images/evInterconnection_loadShape.png)

The raw output files include `output - evInterconnection combined load shapes.csv` (the 8760-hour building + EV load in kW, one value per line), the REopt input and result files (`Scenario_test_POST.json`, `REoptInputs.json`, `results.json`), and the PNG and HTML pieces of the page.

## Methodology

**Charging simulation.** For each vehicle the model draws:

- an arrival minute, uniformly at random between `startHour` x 60 and `endHour` x 60;
- an arrival state of charge, uniformly at random between `minCharge` and `maxCharge` (as fractions).

The energy needed is (1 - state of charge) x `batterySize` kWh. The vehicle charges at `chargeRate` kW from its arrival minute for int(60 x energy / `chargeRate`) minutes. Each vehicle's profile is a 1,800-minute (30-hour) array. With the defaults, each vehicle needs 25 to 45 kWh, which takes 37 to 67 minutes at 40 kW.

**Controlled charging.** The model steps through the 1,800 minutes in order. In any minute where the fleet total exceeds `chargeLimit`, every vehicle's power in that minute is multiplied by `chargeLimit` / total, and the curtailed part is moved to that vehicle's first later minute with no charging. This holds the total at the limit and pushes charging later into the day.

**Daily EV profile and combined load.** The controlled fleet profile is averaged into 24 hourly kW values using minutes 0-1439 only. The same 24-hour profile is added to every day of the 8760-hour building load to give the combined load shape.

**Fuel cost comparison.** Per vehicle per day:

- gallons = `workload` / `gasEfficiency`; gas cost = gallons x `gasCost`;
- kWh = `workload` / `efficiency`; electricity cost = kWh x `energyCost`;
- savings = gas cost - electricity cost.

Fleet totals multiply each by `numVehicles`.

**Power flows.** The feeder is solved three times in GridLAB-D (single snapshot at 2000-01-01 00:00) using `voltageDrop.drawPlot` for the maps and `faultAnalysis.drawTable` for the protective devices: once unchanged, once with the Load Name object set to max(combined load) kW, and once with it set to the maximum of REopt's grid-to-load series. For a `triplex_node` or `triplex_load` the full peak in watts is written to `power_12_real`; for a `load` or `pqload` one third is written to each phase. The modified feeder is saved in the model folder as `Olin Barre Fault - evInterconnection.omd`.

**REopt.** The combined 8760-hour load, the year, the site latitude and longitude, and the blended energy and demand rates are written to `Scenario_test_POST.json` and solved with REopt.jl through `omf.solvers.reopt_jl`. No PV, storage or generator technologies are included. The model reads `ElectricTariff.year_one_bill_before_tax_bau`, `ElectricTariff.year_one_bill_before_tax` and `ElectricUtility.electric_to_load_series_kw`. If REopt does not return an optimal status, the run stops with "Error: REopt results generated are invalid".

**Business-as-usual bill (no EVs).** max(building load) x `demandCost` + sum(building load) x `energyCost`.

## Assumptions and Limitations

- With current matplotlib releases (the OMF Python 3.11 environment has 3.11.2; the OMF does not pin a matplotlib version), the run stops with an `OSError` when the carpet plot is drawn, because the code requests the plot style named `seaborn`, which these matplotlib versions no longer provide (they name it `seaborn-v0_8`). No outputs are produced. The screenshots on this page come from an earlier working run.
- The simulation is random and not seeded, so the charging chart and all values derived from it change from run to run.
- The same weekday charging pattern is applied to every day of the year, including weekends and holidays. There is one charging site.
- Charging that runs past midnight (minutes 1440-1799 of the 30-hour window) is shown in the EV Charging Demand chart but is not included in the 24-hour profile, so that energy is missing from the combined load and the bills.
- The Fuel Cost Comparison uses Vehicle Workload and Efficiency only; it does not use the simulated charging energy, Battery Size or the arrival state of charge. Its "Total gas used daily" and "Total energy used daily" lines are per vehicle, not fleet totals.
- The "Efficiency (mpk)" label means miles per kWh. The "Minimum/Maximum Necessary Charge (%)" inputs are the range of the state of charge on arrival; the charge added is 100% minus the drawn value.
- The business-as-usual line charges demand once on the annual peak, while REopt applies the demand rate to each month's peak. The "no EVs" and "with EVs" lines are therefore not computed on the same basis, and the difference between them is not only the cost of the EV load.
- The REopt scenario contains no technologies, so the "with EVs and microgrid" bill equals the "with EVs" bill, and the "With Load and REopt" power flow and table repeat the "With Load" case.
- The entire site peak (building plus EVs) is placed on a single feeder object. The default object is a 120 V triplex node, which is not sized for a load of this size. Each power flow is a single snapshot, not a time series.
- At run time the model uses the first `.omd` file found in the model folder, not the `feederName1` value. Because each run also writes `Olin Barre Fault - evInterconnection.omd` (with the raised load) into the same folder, a later run can pick up that modified copy as its feeder.
- The arrival window must have the end hour at or after the start hour; otherwise the run stops with an error.
- If the load shape does not have 8760 rows, the error message links to an old GitHub wiki page.
- If the Load Name object has an unsupported type, the error message lists the accepted types as load, pqload, triplex_node and triplex_meter. The code actually accepts `triplex_load`, not `triplex_meter`.
- GridLAB-D and Julia with REopt.jl are required. REopt runs without a precompiled system image, which makes it slower, and the first REopt run on a server may need to install Julia and its packages.
- The model has no automated test (only a debugging routine), so it is not checked by the OMF test suite.

## Related Models

- [voltageDrop](Models-~-voltageDrop.md): the feeder voltage map used for the three Voltage Drop Diagram tabs.
- [faultAnalysis](Models-~-faultAnalysis.md): the protective-device status table used for the three Protective Device Status tabs.
- [derInterconnection](Models-~-derInterconnection.md): a feeder impact study for a new generator connection rather than a new load.
- [hostingCapacity](Models-~-hostingCapacity.md): bus-by-bus capacity for new load or generation, a broader way to ask how much load a location can take.
- [microgridDesign](Models-~-microgridDesign.md): REopt with PV, storage and generators, for sites where on-site technologies would change the bill.
- [evRange](Models-~-evRange.md) (experimental, hidden from the New Model menu): map of public EV charging stations and the area within a set distance of them.
