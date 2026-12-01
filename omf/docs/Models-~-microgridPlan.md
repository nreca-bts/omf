## Introduction

This model is experimental and is hidden from the OMF's New Model menu.

The microgridPlan model is a prototype for planning a microgrid end to end on one page. It runs up to four separate tools on the same site and circuit and shows each tool's results in its own tab:

- **Generation design:** NREL's REopt (through the OMF's [microgridDesign](Models-~-microgridDesign.md) model, which runs REopt.jl in Julia) or LBNL's DER-CAM (a web API, `omf/solvers/der_cam`) to size generation and storage.
- **Control design:** Los Alamos National Laboratory's PowerModelsONM (Julia, `omf/solvers/PowerModelsONM`) to simulate microgrid operation and switching on an OpenDSS circuit.
- **Protection design:** the ProtectionSettingsOptimizer (Sandia National Laboratories' [Protection-settings-optimizer](https://github.com/sandialabs/Protection-settings-optimizer), Python package `RSO_pack`, running on OpenDSS through `omf/solvers/protsetopt`) to compute relay protection settings.

The tools run one after another but independently: no results are passed from one tool to the next. The model is intended for developers and analysts exploring a combined workflow. It is not usable from the web application in its current state (see [Assumptions and Limitations](#assumptions-and-limitations)).

## Walkthrough

### Running the example

The model cannot currently be created or run from the OMF web application:

- Its import in `omf/models/__init__.py` is commented out, so the web app does not register it.
- `new()` reads `loadShape.csv`, `criticalLoadShape.csv` and `allInputData.json` from `omf/static/testFiles/lehigh4mgs/`. These files are not in the repository, so creating an instance raises an error.

When the defaults are available, they describe the following. Selected tools: REopt, PowerModelsONM and ProtectionSettingsOptimizer (DER-CAM off). The PowerModelsONM and ProtectionSettingsOptimizer steps use the OpenDSS circuit `omf/static/testFiles/lehigh4mgs/circuit_plus_mgAll_relays_df.dss`, which has 24-hour loadshapes and relays. PowerModelsONM uses the matching settings and events files `circuit_plus_mgAll_relays.settings.json` and `circuit_plus_mgAll_relays.events.json` in the same folder. DER-CAM, if turned on, uses the workbook `omf/solvers/der_cam/testFiles/test.xlsx`. `omf/static/testFiles/lehigh4mgs/README.md` describes the circuit variants in that folder.

### Inputs

All inputs are stored in nested sections of the model's input data (`reopt_jl`, `dercam`, `pmonm`, `pso`). The page groups them the same way.

#### Tool Selection

| Input | Page group | Field | Default | Description |
|---|---|---|---|---|
| REopt | Generation Design | `run_reopt` | True | Run the REopt step. |
| DER-CAM | Generation Design | `run_dercam` | False | Run the DER-CAM step. |
| Power Models ONM | Control Design | `run_pmonm` | True | Run the PowerModelsONM step. |
| Protection Settings Optimizer | Protection Design | `run_pso` | True | Run the protection settings step. |

Each tool is a separate radio button on the page. The buttons are not pre-selected to match the stored defaults, and once selected, a radio button cannot be cleared on the page. The Protection Settings Optimizer button takes its value from `run_pmonm` rather than `run_pso`.

#### REopt Parameters

This section is a subset of the inputs of the [microgridDesign](Models-~-microgridDesign.md) model, with the same labels, field names and meanings; see that document for descriptions and units. The fields are:

- Solver: Solver Tolerance (`solverTolerance`), Maximum Solver Runtime (seconds) (`maxRuntimeSeconds`).
- Grid Parameters: Hourly Load Shape (.csv file) (`loadShape`, `fileName`), Latitude (`latitude`), Longitude (`longitude`), Year (`year`), Analysis Period (years) (`analysisYears`), Cost of Energy ($/kWh) (`energyCost`), Cost of Demand ($/kW) (`demandCost`), Wholesale Price ($/kWh) (`wholesaleCost`), Value of Lost Load ($/kWh) (`value_of_lost_load`), Use URDB Rate? (`urdbLabelSwitch`), URDB Label (`urdbLabel`), O+M Escalation (% per year) (`omCostEscalator`), Discount Rate (% per year) (`discountRate`).
- Solar: Include Solar (`solar`), Solar Cost ($/kW) (`solarCost`), Solar Minimum/Maximum Power (kW) (`solarMin`, `solarMax`), Pre-existing Solar Size (kW) (`solarExisting`), Solar power can be curtailed? (`solarCanCurtail`), Solar power can be exported? (`solarCanExport`), Solar MACRS Years (`solarMacrsOptionYears`), Solar ITC (%) (`solarItcPercent`).
- Wind: Include Wind (`wind`), Wind Cost ($/kW) (`windCost`), Wind Minimum/Maximum Power (kW) (`windMin`, `windMax`), Wind MACRS Years (`windMacrsOptionYears`), Wind ITC (%) (`windItcPercent`).
- Battery: Include Battery (`battery`), Battery Power Cost ($/kW) (`batteryPowerCost`), Battery Minimum/Maximum Power (kW) (`batteryPowerMin`, `batteryPowerMax`), Battery Capacity Cost ($/kWh) (`batteryCapacityCost`), Battery Minimum/Maximum Capacity (kWh) (`batteryCapacityMin`, `batteryCapacityMax`), Battery MACRS Years (`batteryMacrsOptionYears`), Battery ITC (%) (`batteryItcPercent`), Battery Replacement Power Cost ($/kW) (`batteryPowerCostReplace`), Battery Replacement Capacity Cost ($/kWh) (`batteryCapacityCostReplace`), Battery Inverter Replacement (years) (`batteryPowerReplaceYear`), Battery Replacement (years) (`batteryCapacityReplaceYear`).
- Resilience and fossil generation: Outage Start Hour (`outage_start_hour`), Outage Duration (hours) (`outageDuration`), User-supplied Critical Load Shape (.csv)? (`userCriticalLoadShape`), Optional Critical Load Shape (.csv) (`criticalLoadShape`, `criticalFileName`), Critical Load Factor (`criticalLoadFactor`), Pre-existing Fossil Generator Size (kW) (`genExisting`), Available Generator Fuel (gallons) (`fuelAvailable`), Minimum Generator Loading (`minGenLoading`), Fossil Generator Cost ($/kW) (`dieselGenCost`), Fossil Generator Min/Max (kW) (`dieselMin`, `dieselMax`), Fossil Fuel Cost (diesel gal equiv) (`dieselFuelCostGal`), Fossil Emissions Factor (lb CO2/gal) (`dieselCO2Factor`), Fossil O+M Cost ($/kW/year) (`dieselOMCostKw`), Fossil O+M Cost ($/kWh/year) (`dieselOMCostKwh`), Fossil gen only runs during outage? (`dieselOnlyRunsDuringOutage`), Fossil MACRS Years (`dieselMacrsOptionYears`).

The defaults for this section are meant to be loaded from `omf/static/testFiles/lehigh4mgs/allInputData.json`, `loadShape.csv` and `criticalLoadShape.csv`, which are not in the repository, so no default values can be listed here.

#### DER-CAM Parameters

| Input | Field | Default | Units | Description |
|---|---|---|---|---|
| API Key | `api_key` | (blank) | text | Your DER-CAM API key. The section header links to the sign-up page, [https://dercam-app.lbl.gov/u/api](https://dercam-app.lbl.gov/u/api). If the stored value is blank, the DER-CAM solver uses the `DER_CAM_API_KEY` environment variable on the server, and fails if that is not set. The page marks this field as required. |
| Attach model inputs? | `hasModelFile` | True (Yes) | Yes/No | Yes: run DER-CAM on an uploaded Excel workbook. No: translate the REopt scenario written by the REopt step into a DER-CAM workbook (requires the REopt step to run first). |
| Model Inputs (.xlsx file) | `modelFile`, `modelFileName` | `omf/solvers/der_cam/testFiles/test.xlsx` | .xlsx | DER-CAM input workbook. |

#### PowerModelsONM Parameters

| Input | Field | Default | Units | Description |
|---|---|---|---|---|
| Circuit (.dss file) | `circuitFile`, `circuitFileName` | `omf/static/testFiles/lehigh4mgs/circuit_plus_mgAll_relays_df.dss` | OpenDSS | Circuit to simulate. |
| Circuit Settings (.json file) | `settingsFile`, `settingsFileName` | `omf/static/testFiles/lehigh4mgs/circuit_plus_mgAll_relays.settings.json` | JSON | ONM settings file. If blank, a settings file is generated from the Advanced Options: Settings inputs below. |
| Load Priorities (.json file) | `settingsInputs.loadPrioritiesFile`, `loadPrioritiesFileName` | (blank) | JSON | Used when generating settings. A JSON object mapping load names to priority weights. |
| Microgrid Tagging (.json file) | `settingsInputs.microgridTaggingFile`, `microgridTaggingFileName` | (blank) | JSON | Used when generating settings. A JSON object mapping bus names to microgrid IDs. |
| Maximum Switch Actions | `settingsInputs.max_switch_actions` | 1 | count | Maximum switch actions per time step. |
| Voltage Lower Bound (per-unit) | `settingsInputs.vm_lb_pu` | 0.9 | p.u. | Lower voltage limit on every bus. |
| Voltage Upper Bound (per-unit) | `settingsInputs.vm_ub_pu` | 1.1 | p.u. | Upper voltage limit on every bus. |
| Sbase Factor | `settingsInputs.sbase_default` | 1000 | - | Base used to convert to per-unit. |
| Line Limit Multiplicative Factor | `settingsInputs.line_limit_mult` | Inf | multiplier | Scales every line, switch and transformer rating. |
| VAD Degrees | `settingsInputs.vad_deg` | 5 | degrees | Voltage angle difference bound (range around 0) for every line. |
| Circuit Events (.json file) | `eventsFile`, `eventsFileName` | `omf/static/testFiles/lehigh4mgs/circuit_plus_mgAll_relays.events.json` | JSON | ONM events file. If blank, an events file is generated from the Advanced Options: Events inputs below. |
| Custom Events (.json file) | `eventsInputs.custom_events_file`, `custom_events_file_name` | (blank) | JSON | Events applied after the generated events. |
| Default Switch State | `eventsInputs.default_switch_state` | PMD.OPEN (Open) | Open/Closed | Default state for switches in generated events. |
| Default Switch Dispatchable | `eventsInputs.default_switch_dispatchable` | PMD.NO (No) | Yes/No | Whether switches can be operated by the optimizer by default. |
| Default Switch Status | `eventsInputs.default_switch_status` | PMD.ENABLED (Enabled) | Enabled/Disabled | Default switch status in generated events. |

#### ProtectionSettingsOptimizer Parameters

| Input | Field | Default | Units | Description |
|---|---|---|---|---|
| Circuit (.dss file) | `circuitPath`, `circuitFileName` | `omf/static/testFiles/lehigh4mgs/circuit_plus_mgAll_relays_df.dss` | OpenDSS | Circuit with relays to optimize. |
| Ignore distributed generation and non-directional output settings? | `Force_NOIBR` | 1 (Yes) | Yes/No | Yes ignores distributed generation and non-directional settings; No computes directional overcurrent settings. |
| Enable instantaneous trip? | `enableIT` | 0 (No) | Yes/No | Allow instantaneous trip where applicable. |
| Coordination time interval (seconds .) | `CTI` | 0.25 | s | Desired coordination time interval between relays. |
| Maximum allowable operating time (seconds) | `OTmax` | 10 | s | Maximum relay operating time. |
| Enable relay type selection? | `type_select` | False (No) | Yes/No | Let the optimizer choose relay type. |
| Substation bus | `Substation_bus` | sourcebus | bus name | Bus where the system starts. |

These ProtectionSettingsOptimizer parameters are set in `new()` but are not on the page: fault resistances `Fres` = ['0.001', '1'] (ohms), fault types `Fts` = ['3ph', 'SLG', 'LL'], resistance labels `Fault_Res` = ['R0_001', 'R1'] and minimum pickup currents `Min_Ip` = [0.1, 0.1].

### Outputs

After a run, the output area shows one tab for each tool that was selected, in the order REopt, DER-CAM, PMONM, PSO.

**REopt Results.** The same results as [microgridDesign](Models-~-microgridDesign.md) for a single site:

- *Recommended Microgrid Design Overview*, one row labeled *Single-site scenario*: Total Savings ($ over analysis period; this is REopt's net present value), Average Load (kWh), Total Solar (kW), Total Wind (kW), Total Battery Power (kW), Total Battery Capacity (kWh), Total Fossil Generation (kW), Average length of survived Outage (hours) and Fossil Fuel consumed during specified Outage (diesel gal equiv). The last column is filled from REopt's annual generator fuel consumption.
- *Microgrid Lifetime Financial Performance*: demand, energy and total cost for business as usual, the microgrid and the difference.
- Charts: Load Overview, Solar Generation, Wind Generation, Fossil Generation, Battery Charge Source, Battery Charge Percentage, Resilience Overview and Outage Survival Probability. All eight sections are shown even when a technology is not included.

**DER-CAM Results.**

- *DER-CAM Model Statistics*: solution status, solver termination condition, number of iterations, variables, discrete variables and equations, run time (s), relative solver precision, objective upper and lower bounds, CPU time, binary and continuous variables, equations and non-zeros.
- *Summary & Annual Savings*: total annual energy costs ($, including annualized capital costs and electricity sales), total annual CO2 emissions (kg), and operating expense (OPEX) for the base case and the optimization with the saving (%).

**PMONM Results.** Five line charts, each against the ONM simulation time step:

- *Voltage*: minimum, maximum and mean bus voltage (p.u.).
- *Storage State of Charge*: storage SOC (%).
- *Load Served*: total load, bonus load via microgrid, feeder load and microgrid load (% served).
- *Customers*: microgrid, feeder, total and bonus-via-microgrid customers (% served).
- *Generator Profiles*: Diesel DG, Energy storage, Solar DG and Grid mix output (kW).

**PSO Results.**

- *Optimized Protection Settings*: one row per relay with columns Relay, From, To, Pickup I, TDS, TOC, Pickup I0, TDSg, TOCg, VR, IT and IT0. The values are copied as-is from the fields RSO_pack writes to `settings_rso_out.json` (Name, From, To, PickupI, TDS, TOC, PickupI0, TDSg, TOCg, VR, IT, IT0); the page does not show units or explanations for them.
- *Fitness Results*: the optimizer's fitness plot image.
- *Circuit Diagram*: the circuit plot image produced by the optimizer.

## Methodology

The selected steps run in this order, each on its own inputs:

1. **REopt.** `microgridDesign.work()` is called with the `reopt_jl` input section. REopt.jl sizes solar, wind, battery and fossil generation for least life-cycle cost and, if an outage is set, simulates outage survival. See [microgridDesign](Models-~-microgridDesign.md) for details.
2. **DER-CAM.** With an attached workbook, the workbook is uploaded to the DER-CAM API at LBNL. Otherwise the REopt scenario file from step 1 is translated into a DER-CAM workbook first. The model waits for the API to finish, then reads the sections of the returned `results.csv` (for example *Model Statistics* and *Summary*) into tables.
3. **PowerModelsONM.** If ONM is not installed on the server, the installer is run. If no settings or events file is given, one is built from the settings and events inputs. ONM is then run on the circuit, settings and events with fixed options set in `omf/solvers/PowerModelsONM` (LinDistFlow formulations for switching and dispatch, the default MIP solver with a 0.05 gap, Gurobi off, and the fault and stability studies skipped), and its output JSON (`pmonm_output.json` in the model folder) is read to make the five charts.
4. **ProtectionSettingsOptimizer.** RSO_pack is installed from GitHub if needed, then run on the circuit with the protection inputs (with plot windows suppressed). The model reads the optimized settings (`settings_rso_out.json`), `old_info_rso_out.json` (stored in the output data but not displayed) and the two plot images (`pso_plot.png`, `fitness_plot.png`) that RSO_pack writes into the circuit's folder. If any of these files is missing, the step fails.

## Assumptions and Limitations

- The model is not registered in `omf/models/__init__.py` and `new()` fails because its default REopt files are missing, so it cannot be created or run from the web app.
- The **Help?** link on the page and the address `/docs/Models-~-microgridPlan` currently open the microgridDesign document, because the web app maps this page name to microgridDesign. This document is the file `omf/docs/Models-~-microgridPlan.md`.
- The page's form fields are flat, but `work()` reads nested sections (`reopt_jl`, `dercam`, `pmonm`, `pso`), so values entered on the page are not passed to the tools; a run started from the form with REopt selected fails at the REopt step.
- Most file pickers on the page (DER-CAM Model Inputs, the two Circuit pickers, Circuit Settings, Load Priorities, Microgrid Tagging, Circuit Events and Custom Events) do not load the chosen file, and the two Circuit pickers share one element ID. Several drop-downs do not show the stored defaults, and the DER-CAM "Attach model inputs?" control posts under the name `default_switch_dispatchable`.
- When "Attach model inputs?" is No, the DER-CAM step looks for `Scenario_Test_POST.json`, while microgridDesign writes `Scenario_test_POST.json`, so the lookup fails on case-sensitive file systems.
- Generating an ONM events file (leaving Circuit Events blank) fails because the custom-events input is passed under the wrong keyword.
- The PMONM charts expect specific keys in ONM's output (for example `Total load (%)` under *Load served*); other ONM versions may not provide them.
- According to `omf/static/testFiles/lehigh4mgs/README.md`, the default circuit takes about 5 minutes in PowerModelsONM and about 21 minutes in ProtectionSettingsOptimizer, and the optimizer does not produce fitness results for it; the model still tries to read the fitness plot.
- ProtectionSettingsOptimizer writes its output files into the circuit's folder (by default inside `omf/static/testFiles/lehigh4mgs/`), not into the model folder.
- External services and installs: DER-CAM needs an LBNL API key and internet access to `microgrids1.lbl.gov`, and each DER-CAM call takes at least 30 seconds (an API limit enforced by the solver wrapper); REopt may contact NREL web services; RSO_pack is installed with pip from GitHub at run time; the PowerModelsONM installer downloads Julia 1.7.0, Gurobi 9.1.2 and PowerModelsONM 3.5.0 and can require administrator rights.
- If the DER-CAM API rejects the workbook or the model fails, the solver wrapper only prints the error to the server log; the step then fails when it tries to read `results.csv`.
- No results are passed between tools: REopt or DER-CAM sizes are not used as DER ratings in ONM, and ONM results are not used by the protection step.

## Related Models

- [microgridDesign](Models-~-microgridDesign.md): the REopt sizing model this model calls for its generation-design step, with the same inputs and outputs.
- [microgridControl](Models-~-microgridControl.md): runs PowerModelsONM on an OMF feeder with customer outage cost estimates; it covers the control step with its own input form (also hidden).
- [restoration](Models-~-restoration.md): OMF's PowerModelsONM-based restoration model.
