## Introduction

The faultAnalysis model places a fault of a chosen type on a named line of a distribution feeder, runs a GridLAB-D simulation, and shows (1) a color-coded map of the feeder during the fault and (2) a table of the fuses, switches, reclosers and sectionalizers on the circuit with their states before and after the fault. It answers the questions "what do voltages and line currents look like with this fault on the circuit?" and "which protective devices operate?"

It is intended for distribution and protection engineers checking a feeder model's response to a fault. It uses the same power-flow and mapping code as the [voltageDrop](Models-~-voltageDrop.md) model, with the GridLAB-D powerflow and reliability modules (eventgen, fault_check, metrics and power_metrics objects) supplying the fault.

## Walkthrough

### Running the example

Create a new faultAnalysis model from the New Model menu on the OMF home page. The new model is given a copy of the public feeder **Olin Barre Fault** (`omf/static/publicFeeders/Olin Barre Fault.omd`). This is the Olin Barre feeder (7,200 V swing bus BURLINGTON, 192 triplex meters) with protective devices added: 44 fuses, 10 switches, one recloser (`Recloser-SW1421-Ax1`) and one sectionalizer (`SW1039-Bx1`). The default fault is a single-line-to-ground fault on phase A (`SLG-A`) of overhead line `17720`, a three-phase line, starting at 2000-01-01 0:00:00. The map defaults to a geospatial layout with nodes colored by voltage and lines colored by current.

Click **Run Model**. When the run finishes, the Voltage Drop Diagram and the Protective Device Status table appear below the inputs.

To study another circuit, click **Open Editor** next to Feeder. This opens the OMF feeder editor, where the circuit can be edited or replaced with another feeder (for example one imported from GridLAB-D, OpenDSS, Milsoft or CYME files). The editor is also the place to look up the exact name of the line to fault. Save the feeder in the editor, set Fault Location to the line's name, and run the model again.

### Inputs

**Feeder and map display**

| Input | Default | Units / options | Description |
|---|---|---|---|
| Feeder (`feederName1`, Open Editor button) | Olin Barre Fault | OMF feeder (.omd) | The circuit to simulate. The field itself is hidden; the button opens the feeder editor. At run time the model uses the first `.omd` file it finds in the model folder. |
| Layout Algorithm (`layoutAlgorithm`) | Geospatial | Geospatial, Force Directed | Geospatial places nodes at the coordinates stored in the feeder. Force Directed computes an automatic layout (networkx Kamada-Kawai) for feeders without location data. |
| Node Coloring By (`nodeCol`) | Voltage (V) | Voltage (V); Voltage Imbalance (%); Per-Unit Voltage (unitless); 120 V Scaled Per-Unit Voltage (V); No Node Coloring | The value used to color nodes. Calculated as in [voltageDrop](Models-~-voltageDrop.md). |
| Line Coloring By (`edgeCol`) | Current (A) | Current (A); Power (W); Line Rating (A); Current vs. Line Rating (%); No Line Coloring | The value used to color lines. Current shows where fault current flows. |
| Node Labels (`nodeLabs`) | No Label | Component Name; Simulation Value; No Label | Text drawn on each node: its name, or the Node Coloring By value. |
| Line Labels (`edgeLabs`) | No Label | Component Name; Fault Location; Simulation Value; Protective Devices; No Label | Component Name labels every line with its name. Fault Location labels only the faulted line, as "FAULT: <name>". Simulation Value shows the Line Coloring By value. Protective Devices labels each fuse "F", switch "S", recloser "R" and sectionalizer "X", followed by "!" if any phase's final state (read as described under Status table in Methodology) is OPEN, or BLOWN for a fuse. Other lines get no label. |
| Color Map (`customColormap`) | Viridis | Viridis; Gray, Red, Blue | Viridis scales automatically to the node values unless a scale is set below. "Gray, Red, Blue" is a fixed 0 to 1.25 scale intended for per-unit voltage. |
| Color Scale Min (Optional) (`scaleMin`) | None | same units as the node coloring, or the word None | Lower end of the node color scale (line colors are always scaled automatically). Type a number, or `None` for automatic scaling. Do not leave the field blank (see Limitations). |
| Color Scale Max (Optional) (`scaleMax`) | None | same units as the node coloring, or the word None | Upper end of the node color scale. Both Min and Max must be numbers for a fixed scale to apply. |
| Image Resolution (sq. in.) (`rezSqIn`) | 400 | square inches, integer up to 9999 | The figure is the whole-number part of sqrt(value) inches on each side; at matplotlib's default 100 dots per inch, 400 gives a 2000 x 2000 pixel image. The page always displays it at 1000 x 1000 pixels. |

**Fault**

| Input | Default | Units / options | Description |
|---|---|---|---|
| Fault Location (Name of Line) (`faultLoc`) | 17720 | text | The exact name of the line (or other link object) where the fault is placed. The name is not checked before the run; a name that does not exist produces a GridLAB-D error. |
| Fault Type (`faultType`) | Single-Line-Ground A (`SLG-A`) | see below | The GridLAB-D eventgen fault type. |
| Simulation Time (`simTime`) | 2000-01-01 0:00:00 | date and time, `YYYY-MM-DD h:mm:ss` | Start of the 20-second simulation. The fault is applied for the whole 20 seconds. If left blank, 2000-01-01 0:00:00 is used. Use colons in the time, as in the default. |

Fault Type options (the code in parentheses is the value passed to GridLAB-D):

- No Fault (`None`): run the power flow without a fault.
- Single-Line-Ground A, B, C or Random (`SLG-A`, `SLG-B`, `SLG-C`, `SLG-X`): one phase to ground.
- Double-Line-Ground AB, BC, CA or Random (`DLG-AB`, `DLG-BC`, `DLG-CA`, `DLG-X`): two phases to ground.
- Line-Line AB, BC, CA or Random (`LL-AB`, `LL-BC`, `LL-CA`, `LL-X`): two phases shorted together.
- Triple-Line-Ground (`TLG`): all three phases to ground.
- Single Open Conductor A, B, C or Random: each appears twice in the list, once for the `OC-` code and once for the `OC1-` code (`OC-A`/`OC1-A`, and so on).
- Double Open Conductor AB, BC, CA or Random (`OC2-AB`, `OC2-BC`, `OC2-CA`, `OC2-X`).
- Triple Open Conductor (`OC3`).

"Random" (`X`) lets GridLAB-D choose the phase or phases.

The page also shows the standard Model Type, Model Name, User, Created and Run Time fields.

### Outputs

**Voltage Drop Diagram.** A PNG map of the feeder during the fault, shown at 1000 x 1000 pixels. It is drawn the same way as in voltageDrop: node dots colored by Node Coloring By, lines colored by Line Coloring By with width equal to the number of phases, optional labels, and a colorbar giving the node color scale.

The example below comes from a run with a fault on line 17720 and Line Labels set to Fault Location; the faulted line is labeled "FAULT: 17720".

![faultAnalysis_voltage_drop_diagram](images/faultAnalysis_voltage_drop_diagram.png)

**Protective Device Status.** A table with one row per fuse, switch, recloser and sectionalizer in the feeder:

- Protective Device Name.
- Device Type: Fuse (F), Switch (S), Recloser (R) or Sectionalizer (X).
- Initial States: the state of each phase the device has, taken from the feeder file (`phase_X_state` for switches, reclosers and sectionalizers, default CLOSED; `phase_X_status` for fuses, default GOOD).
- Final States: the state of phases A, B and C read from GridLAB-D's recorders after the run.
- Changes: for each phase whose state differs, "Phase A : CLOSED -> OPEN" (or GOOD -> BLOWN for a fuse) in red; otherwise "No Change".

![faultAnalysis_protective_device_status](images/faultAnalysis_protective_device_status.png)

The screenshot comes from an earlier version that listed phases in the order A, C, B; the current table lists them in the order A, B, C.

**Raw Input and Output Files.** Links to the files in the model folder, including `voltDump.csv` (node voltages), `currDump.csv` (link currents), `Fault_check_out.txt` (GridLAB-D fault_check output) and `Metrics_Output.csv` (reliability metrics report for SAIFI, SAIDI, CAIDI, ASAI and MAIFI) when a fault is selected, the line rating and protective device state CSV files, `statusTable.html` (the status table), the GridLAB-D model file (`main.<date-time>.glm`), `stdout.txt` and `stderr.txt` (GridLAB-D standard output and error output), the feeder `.omd` file, and `output.png`.

## Methodology

The model calls the voltageDrop power-flow and drawing function with the fault settings, then builds the status table.

1. **Feeder preparation.** The feeder is loaded from the `.omd` file and modified as in voltageDrop: the reliability module is added; the clock runs from Simulation Time to Simulation Time + 20 seconds; the `schedules.glm` include and weather (climate) objects are removed, so loads are static; voltage dump, current dump, line rating recorders and protective device state recorders are added.
2. **Fault objects.** Unless Fault Type is No Fault, the model adds:
    - an `eventgen` object named `ManualEventGen` with the chosen `fault_type` and `manual_outages` set to `<Fault Location>,<start>,<start + 20 s>`, so the fault lasts for the whole run;
    - a `fault_check` object (`check_mode` ONCHANGE) writing `Fault_check_out.txt`;
    - a `metrics` object reporting SAIFI, SAIDI, CAIDI, ASAI and MAIFI to `Metrics_Output.csv` (5-hour metric and report interval) and a `power_metrics` object (1-hour base time);
    - `groupid` METERTEST on every `meter` and `triplex_meter`, which defines the customer group for the metrics. If the feeder has no meters, the run stops with "No meters detected on the circuit."
3. **Simulation.** GridLAB-D is run once in the model folder. If it fails, the run stops with "GridLAB-D failed to run with the following errors:" followed by GridLAB-D's error output.
4. **Map.** Node voltages, per-unit values, imbalance, line currents, approximate power and loading are calculated from the dump files and drawn exactly as described in the [voltageDrop methodology](Models-~-voltageDrop.md). If both Color Scale Min and Max are numbers, they set the node color scale.
5. **Status table.** Initial states are read from the device properties in the feeder file. Final states are read from the first data row of each `<device>_phase_<A|B|C>_state.csv` recorder file. A change is reported for each phase where the two differ.

## Assumptions and Limitations

- One fault per run. The fault starts exactly at Simulation Time and lasts the full 20-second simulation; the fault duration and start offset cannot be changed.
- Loads are static: schedules and weather are removed before the run.
- The feeder needs a swing bus and, when a fault is selected, at least one meter or triplex meter. Every meter's `groupid` is overwritten with METERTEST in the simulated copy.
- Fault Location is free text and is not validated; a misspelled or missing line name only shows up as a GridLAB-D error.
- Final States come from the first recorded row of each state file, so later operations during the 20 seconds (for example a recloser sequence) may not be shown. Final States list phases A, B and C for every device, including single-phase devices, while Initial States list only the phases the device has.
- A blank Color Scale Min or Max is accepted by the form, but the run fails when one field is blank and the other is not `None` (for example both blank). Enter `None` for automatic scaling. If only one of the two fields is `None`, the other value is ignored and the color map's default scale is used.
- Numeric Color Scale Min/Max values work with the Viridis color map but make the run fail with "Gray, Red, Blue". Use "Gray, Red, Blue" only with both fields set to `None`.
- When a saved model is reopened, two selections are not restored: No Node Coloring is shown as Voltage (V), and Current vs. Line Rating (%) is shown as Current (A). Running again without re-selecting them uses the displayed values.
- Fault Location labels are drawn from the Fault Location field even when Fault Type is No Fault, so the named line is still labeled "FAULT: <name>" although no fault was simulated.
- The Single Open Conductor options appear twice with identical labels (one for the `OC-` codes and one for the `OC1-` codes).
- The Simulation Time tooltip shows the format "YYYY-MM-DD hh-mm-ss"; the time part should be written with colons, as in the default value.
- Fault currents and reliability indices are not shown on the page. Use line coloring or labels by current, or open `currDump.csv`, `Fault_check_out.txt` and `Metrics_Output.csv` from the raw files.
- The map shares voltageDrop's display limitations: some unit labels do not match the values (Voltage Imbalance and Current vs. Line Rating are fractions, Power is roughly kVA), line colors have no legend of their own, connections between child objects and their parents are colored with placeholder values, geospatial mode drops nodes without coordinates and plots latitude on the horizontal axis. See [voltageDrop](Models-~-voltageDrop.md).
- No internet access or external services are needed.

## Related Models

- [voltageDrop](Models-~-voltageDrop.md): the same power flow and map without a fault; this model is built on its code.
- [evInterconnection](Models-~-evInterconnection.md): reuses this model's Protective Device Status table for feeders with added EV charging load.
- [derInterconnection](Models-~-derInterconnection.md): applies GridLAB-D faults (SLG-A, SLG-B, SLG-C, TLG) to screen fault currents and voltages for a new DER.
- [smartSwitching](Models-~-smartSwitching.md): compares outage costs and SAIDI/SAIFI/MAIFI with and without an added recloser.
- [flisr](Models-~-flisr.md): fault location, isolation and service restoration study (hidden, experimental model).
