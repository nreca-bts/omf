## Introduction

**Saved studies only.** You can still open and rerun an existing newResDist study. For new studies, use [outageResilience](Models-~-outageResilience.md) to compare the costs and benefits of feeder upgrades.

`newResDist` screens every outage in a CSV. It lists candidate mitigations from the recorded component type and cause. When the outage matches a feeder line, OpenDSS solves the feeder with that line disabled. The report lists each alternative's cost separately.

## Walkthrough

### Running the example

1. Open a saved **newResDist** study.
2. The example includes these inputs.
   - The Iowa 240-bus feeder, copied from `omf/static/publicFeeders/iowa240.clean.dss.omd`.
   - Three synthetic outages on two Iowa lines, copied from `omf/static/examples/distribution-resilience/iowa-240-line-outages.csv`.
   - Critical Loads `load_1004,load_1005` and the cost defaults listed below.
3. Click **Run Model**. OpenDSS disables the 638 ft overhead line `l_1002_1004` and exports the resulting bus voltages. The report estimates $9,570 for undergrounding, $3,190 for vegetation clearance and $10,000 for a recloser. These are separate options. The model does not simulate their benefits. Next it disables the 394 ft line to bus 1005 independently. The final squirrel incident reuses the first line’s simulation with different mitigation rules. The two lines interrupt 14 and 13 loads respectively. The first interrupts both critical loads and the second interrupts only `load_1005`.
4. To try a different outage, edit or replace the CSV. The example contains the three required columns.

```csv
outage_id,component_name,component_type,cause_of_outage
1,l_1002_1004,overhead_line,tree
2,l_1004_1005,overhead_line,wind
3,l_1002_1004,overhead_line,squirrel
```

### Inputs

**Simulation Specs**

| Input | Default | Units | Description |
|---|---|---|---|
| Feeder (`feederName1`, Open Editor button) | iowa240.clean.dss | - | The feeder stored with the model. It is converted to an OpenDSS circuit (`circuit.dss`). |
| Outage history (`outageDataFileName`, display name in `outageUIDisplay`) | iowa-240-line-outages.csv | - | CSV of past outages. Format below. Supply one row per event. |
| Critical Loads (`criticalLoads`) | load_1004,load_1005 | comma-separated load names | List load names to highlight when they lose power. |

**Financial Specs**

| Input | Default | Units | Description |
|---|---|---|---|
| Undergrounding Line Unit Cost ($/ft) (`undergroundLineCost`) | 15 | $/ft | Price of moving a line underground. |
| Recloser Cost ($) (`recloserCost`) | 10000.0 | $ per recloser | Price of adding a recloser. |
| Vegetation Clearance Cost ($/ft) (`vegetationClearanceCost`) | 5 | $/ft | Price of clearing vegetation along a line. |

Undergrounding and vegetation clearance use the line length in feet times the respective price per foot. The model applies explicit length and unit changes from matching OpenDSS `edit` commands in feeder order. Supported length units are ft, kft, mi, in, m, km, cm and mm. With missing length or units, the per-foot estimates are unavailable. The recloser estimate uses the price of one unit.

### Input file formats

**Outage history (.csv).** Use one row per outage. The required fields are `component_name`, `component_type` and `cause_of_outage`. An optional `outage_id` identifies each event in the report. Older studies can keep the other columns shown below.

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

The older example in `omf/static/examples/distribution-resilience/outage-history-unmatched-lines.csv` includes this second row.

```
2,line_72108,underground_line,-102.763832596 32.990052702,16,2020-10-04,1 2 3 4 5 6 7,2000-12-03 14:13:00,2000-12-03 14:15:00,earthquake
```

To check the unmatched case, select the older example and run again. Its first row names `line_20549`, which is absent from Iowa 240. The report identifies the mismatch and leaves costs unavailable. A saved study keeps its own CSV until you replace it.

### Outputs

**Outage screening** lists each event in file order with its component, cause, power flow case, interrupted loads and critical load names, line length and separate cost estimates. A load counts as interrupted if it was energized in the base case and none of its terminals remain above 1 volt. Unmatched events remain in the report without a power flow or price. The output JSON includes all rows in `outages`, plus `solvedEvents` and `solvedLines`. The top-level `component`, `outageSolved` and `mitigation_costs` still describe the first row for older clients.

**Raw Input and Output Files** includes `circuit.dss` and, when any line matched, `outage_cases.zip`. Each case folder contains `outage_circuit.dss` and `voltages.csv`. The folder number is the first matching event's position in the CSV, starting at one. The first event also has standalone files if matched. Rerunning the model replaces these results.

## Methodology

1. Validate all CSV rows and convert the selected OMD feeder to OpenDSS. Enter all three required fields on every row.
2. Solve the original circuit, then start from that circuit for each distinct matched line. Apply the outage after feeder edits, preserve explicit voltage bases, verify that the line was disabled, compare energized loads and export voltages. Repeated faults on one line share the same power flow.
3. Match the recorded component type and cause against the following rules. A matching exclusion removes that option.

   | Mitigation | Component | Causes it addresses | Excluded causes |
   |---|---|---|---|
   | undergrounding | line | vegetation_contact, wildlife, above-ground weather, equipment_failure | underground weather |
   | vegetation_clearance | line | vegetation_contact, equipment_failure | none |
   | recloser | line or transformer | above-ground weather, wildlife, vegetation_contact | scheduled_maintenance |
   | backup_generation | load | equipment_failure, underground weather, wildlife, vegetation_contact, above-ground weather | none |

The rule lookup treats `squirrel` as wildlife and `tree` as vegetation contact. Flooding and earthquakes map to underground weather. Wind, ice, lightning, hail, tornadoes and hurricanes map to above-ground weather.

## Assumptions and Limitations

- Events are independent snapshots. The model does not combine overlapping outages or weight by duration. Transformer and load outages can match rules but have no outage solve or cost estimates.
- Candidate options depend on the recorded type and cause. The model does not check construction suitability, simulate mitigated circuits or predict avoided outages.
- The load count measures complete loss of voltage. A partial phase loss or low voltage can still disrupt service. DG Unit Cost and Max DG Per Generator have no effect on the results.
- No internet connection is needed.

## Related Models

- [outageCost](Models-~-outageCost.md) (saved studies only) computes reliability indices and shows an outage timeline and map.
- [smartSwitching](Models-~-smartSwitching.md) (deprecated) simulates the effect of adding a recloser.
- [voltageDrop](Models-~-voltageDrop.md): its fault option injects a fault into a circuit and reports the protective device response and the voltages and currents it leaves.
