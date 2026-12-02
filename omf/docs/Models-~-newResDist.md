## Introduction

`newResDist` (Outage and Mitigation Modeling) is an early-stage, OpenDSS-based restructure of the [resilientDist](Models-~-resilientDist.md) model. It is meant to answer: when a recorded outage takes out a line on a feeder, which loads lose power, which mitigations (undergrounding, vegetation clearance, a recloser or backup generation) fit the outage's cause and component, and what would they cost?

The model is a prototype. It is hidden, so it does not appear in the New Model menu, because in its current state a run does not complete (see Assumptions and Limitations). This page describes the inputs and the intended workflow as they exist in the code today. It uses OpenDSS through the OMF's `omf.solvers.opendss` package; the mitigation matching is a rule table written in Python.

## Walkthrough

### Running the example

1. The model is hidden, so it is not in the New Model menu. A developer can create one by calling `new()` in `omf/models/newResDist.py` with a new model folder.
2. The new model is filled with:
   - Feeder: the Iowa 240-bus feeder, copied from `omf/static/publicFeeders/iowa240.clean.dss.omd`.
   - Outage data: `omf/static/testFiles/newResDist/input_previousOutageData.csv`, copied into the model folder.
   - Critical Loads `load_001,load_004` and the cost defaults listed below.
3. Clicking **Run Model** starts a run, but with the current code the run stops with an error (for the default inputs, "Outage data file does not exist."). The error text is shown on the model page after the failed run.

### Inputs

**Simulation Specs**

| Input | Default | Units | Description |
|---|---|---|---|
| Feeder (`feederName1`, Open Editor button) | iowa240.clean.dss | - | The feeder stored with the model. It is converted to an OpenDSS circuit (`circuit.dss`). |
| Outage Data Input File (`outageDataFileName`, display name in `outageUIDisplay`) | input_previousOutageData.csv | - | CSV of past outages. Format below. Only the first row is used. |
| Critical Loads (`criticalLoads`) | load_001,load_004 | comma-separated load names | Loads to treat as critical. The code only checks that this field is present; it does not use the names yet. |

**Financial Specs**

| Input | Default | Units | Description |
|---|---|---|---|
| Undergrounding Line Unit Cost ($/ft) (`undergroundLineCost`) | 15 | $/ft | Price of moving a line underground. |
| Recloser Cost ($) (`recloserCost`) | 10000.0 | $ per recloser | Price of adding a recloser. |
| Vegetation Clearance Cost ($/ft) (`vegetationClearanceCost`) | 5 | $/ft | Price of clearing vegetation along a line. |
| DG Unit Cost ($/MW) (`dgUnitCost`) | 1000000.0 | $/MW | Price of backup generation. (The on-page tooltip says $/ft.) |
| Max DG Per Generator (MW) (`maxDGPerGenerator`) | 1.0 | MW | Not used by the code. |

The cost inputs are collected into a price table, but the costing step is not implemented, so they do not affect any result yet.

### Input file formats

**Outage Data Input File (.csv).** One row per outage, with this header (taken from the example file; the code reads only `component_name`, `component_type` and `cause_of_outage`):

```
outage_id,component_name,component_type,component_location,component_age,last_vegetation_trim,meters_affected,time_of_outage_start,time_of_outage_end,cause_of_outage
```

- `component_name`: the name of the failed line, which must match a `line.<name>` object in the converted OpenDSS circuit.
- `component_type`: the kind of component. The mitigation rules recognize `line`, `transformer` and `load`.
- `component_location`: longitude and latitude separated by a space.
- `component_age`: age in years.
- `last_vegetation_trim`: date (YYYY-MM-DD).
- `meters_affected`: space-separated meter or node names.
- `time_of_outage_start`, `time_of_outage_end`: date and time (YYYY-MM-DD HH:MM:SS).
- `cause_of_outage`: the outage cause. The mitigation rules recognize `vegetation_contact`, `wildlife`, `equipment_failure`, `above-ground weather`, `underground weather` and `scheduled_maintenance`.

The second row of the example file `omf/static/testFiles/newResDist/input_previousOutageData.csv`:

```
2,line_72108,underground_line,-102.763832596 32.990052702,16,2020-10-04,1 2 3 4 5 6 7,2000-12-03 14:13:00,2000-12-03 14:15:00,earthquake
```

The example file does not match the default feeder: its lines (`line_20549`, `line_72108`) are not in the Iowa 240-bus feeder, whose lines are named like `l_1001_1002`, and its component types (`overhead_line`, `underground_line`) and causes (`squirrel`, `earthquake`, `wind`, `tree`) are not in the rule vocabulary above. Likewise, the default Critical Loads `load_001` and `load_004` are not in the feeder, whose loads are named like `load_1003`.

### Outputs

When a run finishes, the page is set up to show:

1. **Hosting Capacity Map.** A panel that loads a map file (`geoJson_offline.html`) from the model folder. The model does not create this file yet.
2. **Raw Input and Output Files.** Download links for files in the model folder, such as `circuit.dss`, `outage_circuit.dss` and `voltages.csv`.

The mitigation list and costs are stored in the model's output data (`mitigation_costs`) but are not displayed.

## Methodology

The intended workflow in `work()` is:

1. **Check inputs** and read the outage CSV.
2. **Convert the feeder** from the OMD file to an OpenDSS circuit (`circuit.dss`).
3. **Insert the outage.** For the first outage row, add `edit line.<component_name> enabled=false` right after that line's definition and save the result as `outage_circuit.dss`. If the line is not found, no file is written.
4. **Run the outage power flow.** Solve `outage_circuit.dss` with OpenDSS and export bus voltages to `voltages.csv`, as the basis for finding loads that lost power. (The voltages are read but not yet analyzed.)
5. **Match mitigations** to the outage's `component_type` and `cause_of_outage` using this rule table:

   | Mitigation | Component | Causes it addresses | Excluded causes |
   |---|---|---|---|
   | undergrounding | line | vegetation_contact, wildlife, above-ground weather, equipment_failure | underground weather |
   | vegetation_clearance | line | vegetation_contact, equipment_failure | none |
   | recloser | line or transformer | above-ground weather, wildlife, vegetation_contact | scheduled_maintenance |
   | backup_generation | load | equipment_failure, underground weather, wildlife, vegetation_contact, above-ground weather | none |

   The code also defines weather groups (underground weather: flooding, earthquakes; above-ground weather: wind, ice, lightning, hail, tornadoes, hurricanes) but does not yet use them to translate a cause such as `wind` into `above-ground weather`.
6. **Insert the mitigation** into the circuit and rerun the power flow on `mitigation_circuit.dss` (not implemented; the insertion step is a placeholder).
7. **Cost the mitigations** from line length and the per-foot or per-unit prices (not implemented).

## Assumptions and Limitations

- **The model does not complete a run.** In order of where a run stops:
  - The outage file check looks for the file name relative to the server's working directory instead of the model folder, so the default run stops with "Outage data file does not exist."
  - The feeder file is opened without its `.omd` extension.
  - With the example CSV, the first outage's line (`line_20549`) is not in the feeder, so `outage_circuit.dss` is not written and the outage power flow has no circuit to solve.
  - The power-flow step passes a path object to the OpenDSS helper, which expects a text path and fails on it.
  - `mitigation_circuit.dss` is never created.
  - The cost function is called with fewer arguments than it requires.
  - The map file for the output panel is never created.
- A chosen Outage Data Input File is saved in the model folder when you run the model; with no new file, the CSV copied in when the model was created is used.
- Only the first row of the outage CSV is considered.
- In the rule table, a mitigation with any excluded causes (undergrounding, recloser) can never match, because the code tests whether the exclusion list is empty rather than whether the cause is in it.
- The example outage CSV and default Critical Loads do not match the default feeder (see Input file formats).
- Max DG Per Generator and the Critical Loads names are not used.
- No internet connection is needed. The model has no automated test.

## Related Models

- [resilientDist](Models-~-resilientDist.md): the working predecessor. It optimizes line hardening, switches, new lines and DG against weather damage scenarios using GFM, GridLAB-D and RDT.
- [outageCost](Models-~-outageCost.md): computes SAIDI/SAIFI/MAIFI and an outage timeline and map from an outage-history CSV on a feeder.
- [smartSwitching](Models-~-smartSwitching.md): estimates the reliability benefit of adding a recloser, one of the mitigations listed here.
- [faultAnalysis](Models-~-faultAnalysis.md): injects faults into a circuit and reports fault currents, voltages and protective device response.
