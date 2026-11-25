## Introduction

This model is experimental and is hidden from the OMF's New Model menu.

The microgridControl model answers the question: during a given outage on a feeder with networked microgrids, what sequence of switching, load shedding and pickup, and generator and battery dispatch keeps the most load served, and what does the outage cost customers and the utility? It is aimed at distribution engineers evaluating microgrid hardware and load priorities on a specific feeder.

The control actions come from Los Alamos National Laboratory's PowerModelsONM (Optimization of Networked Microgrids), a Julia package that the OMF runs through `omf/solvers/PowerModelsONM`. The feeder is converted from OMF format to OpenDSS before it is passed to ONM. A Python outage cost model then estimates customer interruption costs and a utility outage cost. The model can also skip ONM and read a previously saved ONM output file, which is what the default inputs do.

The model currently fails on every run: before ONM or the cost model starts, it calls a feeder-conversion function (`dssConvert.dssCleanLists`) that no longer exists in the OMF. The rest of this page describes the inputs and the outputs the page is built to show. The [restoration](Models-~-restoration.md) model, which is also hidden, runs PowerModelsONM with similar feeder, events, load priority, microgrid tagging and customer inputs and does not call the removed function. It has no cached-output, settings-file or utility cost inputs.

## Walkthrough

### Running the example

A new microgridControl model is created with the Iowa 240-bus test feeder and matching ONM files, all from `omf/static/testFiles/`:

- Feeder: `iowa240_dwp_22.dss.omd`, copied into the model folder as the feeder. It has 192 loads, 4 PV systems, 3 storage units and 1 generator.
- Events: `iowa240_dwp_22.events.json` (22 switch events). At time step 1 it opens the breakers `cb_101`, `cb_102`, `cb_201` to `cb_204` and `cb_301` to `cb_303` and makes them non-dispatchable; later events make them dispatchable again or re-open `cb_101` (step 7) and `cb_201` (step 15).
- Settings: `iowa240_dwp_22.settings.json`.
- Cached output: `iowa240_dwp_22.output.json`, a saved ONM result with 24 one-hour time steps. Because **Cached Output?** defaults to Yes, ONM is not run.
- Load priorities: `iowa240_dwp_22.loadPriority.basic.json`.
- Microgrid tagging: `iowa240_dwp_22.microgridTagging.basic.json`.
- No customer file, so customers are generated from the feeder (see Input file formats).

Because the model is hidden for every user, including administrators, it can only be created through the app's `/newModel/microgridControl/<name>` route, which takes a POST request from a logged-in user with the session's CSRF token. Then click **Run Model**. As noted above, the run currently stops with an error.

### Inputs

#### Model Specifications

| Input | Default | Units | Description |
|---|---|---|---|
| Feeder (Open Editor button, `feederName1`) | `iowa240_dwp_22.dss` | OMF feeder (.omd) | The feeder in the model folder. Open Editor opens it in the OMF feeder editor. It must convert to OpenDSS (feeders imported from OpenDSS work best) and have coordinates for the map. |
| Event Information (.json file) (`eventData`, file name in `eventFileName`) | `iowa240_dwp_22.events.json` | ONM events JSON | The outage to simulate. Required. |
| Solution Fidelity (`solFidelity`) | 0.05 (Medium) | MIP relative gap | Low = 0.10 (fastest), Medium = 0.05, High = 0.02 (slowest). Used only when ONM runs. See Limitations about the preselected option. |
| Generate Default Settings? (`genSettings`) | No | Yes/No | Yes builds an ONM settings file from the circuit, applying the load priorities and microgrid tagging files. No uses the uploaded settings file; if no settings file is available, settings are generated anyway. |
| Settings (.json file) (`settingsData`, file name in `settingsFileName`) | `iowa240_dwp_22.settings.json` | ONM settings JSON | Network and operating limits used by ONM when Generate Default Settings? is No. |
| Load Priorities (.json file) (`loadPriorityData`, file name in `loadPriorityFileName`) | `iowa240_dwp_22.loadPriority.basic.json` | JSON | Relative importance of loads. Applied only when settings are generated. |
| Cached Output? (`useCache`) | Yes | Yes/No | Yes skips ONM and uses the Cached Output file. No runs ONM with the events file. |
| Cached Output (.json file) (`outputData`, file name in `outputFileName`) | `iowa240_dwp_22.output.json` | ONM output JSON | A saved ONM result. |
| Microgrid Tagging (.csv file) (`microgridTaggingData`, file name in `microgridTaggingFileName`) | `iowa240_dwp_22.microgridTagging.basic.json` | JSON | Assigns buses to microgrids. Despite the label, the file is read as JSON. Applied only when settings are generated. |

#### Outage Cost Parameters

| Input | Default | Units | Description |
|---|---|---|---|
| Customer Information (.csv file) (`customerData`, file name in `customerFileName`) | none | CSV | Customers used for the cost estimates. If omitted, customers are generated from the feeder. |
| Restoration Cost ($/hr) (`restoration_cost`) | 100 | $/hour, whole number | Utility restoration labor cost, multiplied by the total simulated hours. |
| Hardware Cost ($) (`hardware_cost`) | 550 | $, whole number | A one-time restoration hardware cost added to the utility outage cost. |
| Energy Sales Margin (`profit_on_energy_sales`) | 0.03 | $ per kWh not sold | The utility's margin on energy sales. The code multiplies it by unserved kW times hours, so it acts as a $/kWh margin. |

### Input file formats

**Event Information (.json).** A JSON list of events in the PowerModelsONM input-events schema ([input-events.schema.json](https://github.com/lanl-ansi/PowerModelsONM.jl/blob/main/schemas/input-events.schema.json)). An outage is usually modeled as switches that are opened and made non-dispatchable. Each event names a time step, an affected switch (prefixed `line.`) and the switch data. From `iowa240_dwp_22.events.json`:

```
[
    {
        "event_data": {
            "status": 1,
            "dispatchable": false,
            "type": "breaker",
            "state": "open"
        },
        "timestep": 1,
        "affected_asset": "line.cb_101",
        "event_type": "switch"
    },
    ...
]
```

Only JSON is accepted on this form.

**Settings (.json).** An ONM settings file in the PowerModelsONM input-settings schema ([input-settings.schema.json](https://github.com/lanl-ansi/PowerModelsONM.jl/blob/main/schemas/input-settings.schema.json)). Example: `omf/static/testFiles/iowa240_dwp_22.settings.json`.

**Load Priorities (.json).** A JSON object mapping load names to priority weights; larger numbers mean more important loads. From `iowa240_dwp_22.loadPriority.basic.json`:

```
{
	"load_1012": 1,
	"load_2011": 1e1,
	"load_3024": 1e2
}
```

**Microgrid Tagging (.json).** A JSON object mapping bus names to a microgrid ID. From `iowa240_dwp_22.microgridTagging.basic.json`:

```
{
	"bus1001": "1",
	"bus1002": "1",
	"bus1003": "1",
	"bus2001": "2",
	"bus2002": "2",
	"bus2003": "2",
	"bus3001": "3",
	"bus3002": "3",
	"bus3003": "3"
}
```

**Cached Output (.json).** A PowerModelsONM output file. The model reads its "Simulation time steps" (at least two), "Generator profiles", "Voltages", "Load served", "Storage SOC (%)", "Device action timeline" and "Powerflow output" sections; all must be present. "Storage SOC (%)" is read but not plotted. Example: `omf/static/testFiles/iowa240_dwp_22.output.json`.

**Customer Information (.csv).** A CSV with the header `Customer Name,Season,Business Type,Load Name`. Season is `summer` or `winter`; any value other than `summer` is treated as winter. Business Type must be one of `residential`, `manufacturing`, `construction`, `finance`, `retail`, `services`, `utilities`, `agriculture`, `mining` or `public`. Load Name must match a load name in the feeder. Example rows from `omf/static/testFiles/restoration/customerInfoExample.csv`:

```
Customer Name,Season,Business Type,Load Name
load_1003,summer,residential,load_1003
load_1004,summer,residential,load_1004
```

If no customer file is given (or it cannot be read), the model creates one customer per feeder load that has more than 0.1 kW and is shed in the first time step. Each such customer is named after its load, assigned the summer season, and given a business type from its rated kW divided by 2.5: up to 10 residential, up to 20 retail, up to 39 agriculture, up to 50 public, up to 100 services, and manufacturing above that.

### Outputs

The output sections appear in this order.

**Generator Profiles.** Power (kW) of Diesel DG, Energy Storage, Solar DG and Grid Mix at each simulation time step (hours).

**Voltages.** Minimum, maximum and mean bus voltage in per unit at each time step. The y axis is labeled "Power (p.u.)" but shows voltage.

**Loads Served.** Feeder Load, Microgrid Load and Bonus Load via Microgrid, each as a percentage, at each time step.

**Customer Outage Plots (wrt duration).** One line per customer showing estimated interruption cost ($) against outage duration, plotted for 0 to 8 hours.

**Customer Outage Cost.** A table with Customer Name, Duration (hours shed), Season, Average kW/hr (average demand in kW), Business Type, Load Name and Outage Cost ($). Customers shed for less than 0.1 hour, or with average demand below 0.1 kW, are left out, as are customers whose Load Name does not match a load in the circuit.

**Customer Outage Histogram.** Number of customers by outage cost, in 45 bins between the lowest and highest customer cost, stacked by business type. A dashed line marks the mean customer outage cost.

**Utility Outage Cost.** One row with:

- Lost kWh Sales: (sum of the customers' average kW, rounded down) x Energy Sales Margin x total simulated hours. Shown without a $ sign.
- Restoration Labor Cost: Restoration Cost x total simulated hours.
- Restoration Hardware Cost: Hardware Cost.
- Utility Outage Cost: the sum of the three.

**Timeline.** A sortable table of control actions with Device, Time (time step index, starting at 0), Action (Switch Opening, Switch Closing, Load Shed, Load Pickup, Generator Control or Battery Control), Before and After (switch state, load online/offline, or kW setpoint).

**Outage Map and Time Slider.** A Leaflet map of the feeder (gray nodes and black lines) on OpenStreetMap tiles, with each action drawn at its device: load and dispatch actions as colored circles, switch actions as colored lines. Colors: Load Shed blue, Load Pickup green, Switch Opening orange, Switch Closing purple, Battery Control yellow, Generator Control light cyan. Click a marker for its location, device, time and before/after values. The slider and the minimum and maximum boxes limit the highlighted actions to a range of time steps; actions outside the range are drawn small and black.

**Raw Input and Output Files.** Links to the files in the model folder, including `circuit.dss`, `settings.json`, `output.json`, `timelineStats.html`, `customerOutageTable.html`, `utilityOutageTable.html`, `geoJsonFeatures.js` and `geoJsonMap.html`.

## Methodology

1. **Feeder conversion.** The first `.omd` file in the model folder is converted to OpenDSS twice, as `circuit.dss` (for ONM) and `circuitOmfCompatible.dss` (for reading load shapes). The model then calls `dssConvert.dssCleanLists` on the second file, which is where every run currently fails. In `circuit.dss`, comma-separated number lists are changed to space-separated lists, and spectrum lines and `object=` prefixes are removed, because ONM does not accept them.
2. **Settings.** With Generate Default Settings? = No and a settings file supplied, that file is used. Otherwise ONM's `build_settings_file` creates settings from the circuit with voltage limits of 0.9 to 1.1 per unit, a base power of 1000, at most one switch action per time step, no line-rating multiplier limit (Inf) and a 5 degree voltage-angle limit, plus any load priorities and microgrid tags.
3. **Optimization.** With Cached Output? = No, ONM runs with the LinDistFlow formulation for both switching and dispatch, a MIP solver, the "global" switching algorithm and the "block" problem type. Fault and stability studies are skipped. The Gurobi option is off. Solution Fidelity sets the MIP relative gap. With Cached Output? = Yes, the uploaded output file is used instead.
4. **Timeline.** Switch actions are changes in each switch's state between consecutive time steps. A load is recorded as Load Shed the first time it appears in a step's list of shed loads. Generator and battery control actions are recorded when a unit's real-power setpoint changes by more than 50% relative to the previous step.
5. **Customer cost.** For each customer, duration = (number of time steps the load is shed) x step size. Average kW comes from the load's daily load shape (mean/peak of the shape times rated kW, or the shape mean when the shape is in actual kW), or is half the rated kW when there is no load shape. Interruption-cost curves (cost at 0 to 25 hours) are interpolated from survey tables by average kW, separately for residential and non-residential customers. The curve is scaled by a season multiplier and, for non-residential customers, a business-type multiplier, then multiplied by 1.21 to adjust from 2008 to 2020 dollars. The customer's cost is read from the curve at its duration, with linear interpolation between whole hours. Code comments attribute the survey data to a study by Lawton et al.
6. **Utility cost.** As described under Outputs, using total simulated hours = step size x number of time steps.

## Assumptions and Limitations

- Every run currently fails with an error because the model calls `dssConvert.dssCleanLists`, which has been removed from the OMF. The model also reads `circuitOmfCompatible_cleanLists.dss`, a file that function used to write.
- After the feeder conversion step (so not reached in the current code), if PowerModelsONM is not marked as installed on the server, the model tries to install Julia 1.7, PowerModelsDistribution 0.14.1 and PowerModelsONM 3.5.0 (plus Gurobi 9.1.2 on Linux and macOS) before it continues, even when cached output is used. The installer downloads from the internet, uses `sudo` on macOS, and unpacks Julia into `/usr/local` on Linux, so it needs administrator rights.
- The map needs internet access for the Leaflet and noUiSlider libraries and for OpenStreetMap tiles, which are requested over plain http.
- Solution Fidelity: the saved value never matches the options on the form, so the form always shows Low, and a re-run submits Low (0.10) unless you change it.
- Restoration Cost and Hardware Cost must be whole numbers. The form accepts decimals, but a decimal value causes an error.
- Lost kWh Sales and Restoration Labor Cost use the total simulation length for every customer, not each customer's own outage duration.
- The timeline marks a load as Load Pickup whenever it is still in the shed list at the next time step, so a load shed for several consecutive steps alternates between Load Shed and Load Pickup entries.
- Customer cost curves stop at 25 hours. A customer shed for 25 hours or more causes an error. The Customer Outage Plots show only 0 to 8 hours.
- A Business Type outside the 10 listed causes an error.
- Without a customer file, only loads shed in the first time step are included in the cost results.
- If the model folder holds more than one `.omd` file, the model uses whichever it finds first.
- The Timeline table is first listed in the order actions were found: all switch and load actions in time order, followed by all generator and battery actions in time order. Click the Time header to sort by time.

## Related Models

- [restoration](Models-~-restoration.md): also hidden; runs PowerModelsONM with similar feeder, events, load priority, microgrid tagging and customer inputs and adds outage incidence and reliability metrics by microgrid, without the cached-output and utility cost options.
- [outageCost](Models-~-outageCost.md): reliability indices (SAIDI, SAIFI and others), an outage timeline and an outage map from recorded outage data. Despite its name, it computes no dollar costs.
- [resilientDist](Models-~-resilientDist.md): resilience planning for distribution systems under damage scenarios.
- [microgridDesign](Models-~-microgridDesign.md): sizes PV, wind, storage and fossil generation for a microgrid site with REopt.
