## Introduction

`newResDist` is a hidden prototype for screening the first outage in a CSV. It lists candidate mitigations from the recorded component type and cause. When the outage matches a feeder line, OpenDSS solves the feeder with that line disabled. The report lists each alternative's cost separately.

## Walkthrough

### Running the example

1. The model is hidden, so it is not in the New Model menu. A developer can create one by calling `new()` in `omf/models/newResDist.py` with a new model folder.
2. The new model is filled with:
   - Feeder: the Iowa 240-bus feeder, copied from `omf/static/publicFeeders/iowa240.clean.dss.omd`.
   - A synthetic tree contact on the Iowa feeder, copied from `omf/static/testFiles/newResDist/input_iowaOutage.csv`.
   - Critical Loads `load_1004,load_1005` and the cost defaults listed below.
3. Click **Run Model**. OpenDSS disables the 638 ft overhead line `l_1002_1004` and exports the resulting bus voltages. The report estimates $9,570 for undergrounding, $3,190 for vegetation clearance and $10,000 for a recloser. These are separate options. The model does not simulate their benefits.
4. To try a different outage, edit or replace the CSV. The example contains the three required columns.

```csv
component_name,component_type,cause_of_outage
l_1002_1004,overhead_line,tree
```

### Inputs

**Simulation Specs**

| Input | Default | Units | Description |
|---|---|---|---|
| Feeder (`feederName1`, Open Editor button) | iowa240.clean.dss | - | The feeder stored with the model. It is converted to an OpenDSS circuit (`circuit.dss`). |
| Outage Data Input File (`outageDataFileName`, display name in `outageUIDisplay`) | input_iowaOutage.csv | - | CSV of past outages. Format below. Only the first row is used. |
| Critical Loads (`criticalLoads`) | load_1004,load_1005 | comma-separated load names | Reserved for future critical load analysis. |

**Financial Specs**

| Input | Default | Units | Description |
|---|---|---|---|
| Undergrounding Line Unit Cost ($/ft) (`undergroundLineCost`) | 15 | $/ft | Price of moving a line underground. |
| Recloser Cost ($) (`recloserCost`) | 10000.0 | $ per recloser | Price of adding a recloser. |
| Vegetation Clearance Cost ($/ft) (`vegetationClearanceCost`) | 5 | $/ft | Price of clearing vegetation along a line. |
| DG Unit Cost ($/MW) (`dgUnitCost`) | 1000000.0 | $/MW | Reserved for future backup generation analysis. |
| Max DG Per Generator (MW) (`maxDGPerGenerator`) | 1.0 | MW | Not used by the code. |

Undergrounding and vegetation clearance use the line length in feet times the respective price per foot. The model applies explicit length and unit changes from matching OpenDSS `edit` commands in feeder order. Supported length units are ft, kft, mi, in, m, km, cm and mm. With missing length or units, the per-foot estimates are unavailable. The recloser estimate uses the price of one unit.

### Input file formats

**Outage Data Input File (.csv).** Use one row per outage. The model reads only `component_name`, `component_type` and `cause_of_outage`. Older studies can keep the extra columns shown below.

```
outage_id,component_name,component_type,component_location,component_age,last_vegetation_trim,meters_affected,time_of_outage_start,time_of_outage_end,cause_of_outage
```

- `component_name`: the failed line name, with an optional `line.` prefix. Matching ignores case.
- `component_type`: the kind of component. The rules recognize `line`, `transformer` and `load`. Overhead, underground and triplex line types ending in `_line` all map to `line`.
- `component_location`: longitude and latitude separated by a space.
- `component_age`: age in years.
- `last_vegetation_trim`: date (YYYY-MM-DD).
- `meters_affected`: space-separated meter or node names.
- `time_of_outage_start`, `time_of_outage_end`: date and time (YYYY-MM-DD HH:MM:SS).
- `cause_of_outage`: the outage cause. The mitigation rules recognize `vegetation_contact`, `wildlife`, `equipment_failure`, `above-ground weather`, `underground weather` and `scheduled_maintenance`.

The older example in `omf/static/testFiles/newResDist/input_previousOutageData.csv` includes this second row.

```
2,line_72108,underground_line,-102.763832596 32.990052702,16,2020-10-04,1 2 3 4 5 6 7,2000-12-03 14:13:00,2000-12-03 14:15:00,earthquake
```

To check the unmatched case, select the older example and run again. Its first row names `line_20549`, which is absent from Iowa 240. The report identifies the mismatch and leaves costs unavailable. A saved study keeps its own CSV until you replace it.

### Outputs

**First Outage** shows the component, power flow status and alternatives. The output JSON includes `component`, `outageSolved` and `mitigation_costs`. Costs are separate estimates for alternatives. An unavailable cost is null.

**Raw Input and Output Files** includes the converted feeder `circuit.dss`. A matched line also produces `outage_circuit.dss` and `voltages.csv`. An unmatched rerun removes the previous outage circuit and voltages.

## Methodology

1. Read the first CSV row from the model folder and convert the selected OMD feeder to OpenDSS.
2. For a matching line, apply the outage after feeder edits in a separate circuit. Solve with the feeder’s explicit bus voltage bases preserved, verify that OpenDSS disabled the line and export bus voltages.
3. Match the recorded component type and cause against the following rules. A matching exclusion removes that option.

   | Mitigation | Component | Causes it addresses | Excluded causes |
   |---|---|---|---|
   | undergrounding | line | vegetation_contact, wildlife, above-ground weather, equipment_failure | underground weather |
   | vegetation_clearance | line | vegetation_contact, equipment_failure | none |
   | recloser | line or transformer | above-ground weather, wildlife, vegetation_contact | scheduled_maintenance |
   | backup_generation | load | equipment_failure, underground weather, wildlife, vegetation_contact, above-ground weather | none |

The rule lookup treats `squirrel` as wildlife and `tree` as vegetation contact. Flooding and earthquakes map to underground weather. Wind, ice, lightning, hail, tornadoes and hurricanes map to above-ground weather.

## Assumptions and Limitations

- Only the first row is screened. Transformer and load outages can match rules but have no outage solve or cost estimates.
- Candidate options depend on the recorded type and cause. The model does not check construction suitability, simulate mitigated circuits or predict avoided outages.
- The model exports bus voltages without classifying unserved loads. Critical Loads, DG Unit Cost and Max DG Per Generator have no effect on the results.
- No internet connection is needed.

## Related Models

- [outageCost](Models-~-outageCost.md): computes SAIDI/SAIFI/MAIFI and an outage timeline and map from an outage-history CSV on a feeder.
- [smartSwitching](Models-~-smartSwitching.md): estimates the reliability benefit of adding a recloser, one of the mitigations listed here.
- [voltageDrop](Models-~-voltageDrop.md): its fault option injects a fault into a circuit and reports the protective device response and the voltages and currents it leaves.
