## Introduction

The voltageDrop model solves a single power flow on a distribution feeder and draws a one-line map of the circuit, with nodes and lines colored by a simulated value such as voltage, per-unit voltage, line current or loading. It answers the question "where on this feeder are voltages low or high, and does the feeder model solve at all?"

With a fault type selected, it also places that fault on a named line and adds a table of the fuses, switches, reclosers and sectionalizers on the circuit with their states before and after the fault. It then answers "what do voltages and line currents look like with this fault on the circuit, and which protective devices operate?"

It is meant for distribution and protection engineers who want a quick visual check of a feeder model (for example after importing it into the OMF), a picture of the voltage profile along the circuit, or a check of a feeder model's response to a fault. The power flow is run with GridLAB-D, whose reliability module (eventgen, fault_check, metrics and power_metrics objects) supplies the fault; the map is drawn with networkx and matplotlib as a static PNG image. The fault option replaces the former faultAnalysis model: saved faultAnalysis models open as voltageDrop models with their inputs and results.

## Walkthrough

### Running the example

Create a new voltageDrop model from the New Model menu on the OMF home page. The new model is given a copy of the public feeder **Olin Barre Geo** (`omf/static/publicFeeders/Olin Barre Geo.omd`), a radial feeder with a 7,200 V swing bus named BURLINGTON, overhead and underground lines, 192 service transformers, 192 triplex meters, 44 fuses and 12 switches. The display options default to a geospatial layout with nodes colored by 120 V scaled per-unit voltage, no line coloring and no labels, and Fault Type defaults to No Fault.

Click **Run Model**. A run normally takes from a few seconds to a few minutes, depending on feeder size. When it finishes, the Voltage Drop Diagram appears below the inputs.

To study a different circuit, click **Open Editor** next to Feeder. This opens the OMF feeder editor for this model's feeder, where the circuit can be edited or replaced with another feeder (for example one imported from GridLAB-D, OpenDSS, Milsoft or CYME files). Save the feeder in the editor and then run the model again.

### Running a fault study

Set Fault Type to a fault, set Fault Location to the name of the line to fault, and click **Run Model**. The editor is the place to look up the exact name of the line. The default Fault Location, `17720`, is a three-phase overhead line on the example feeder; a Single-Line-Ground A fault there blows 6 fuses and opens 6 switches, which the Protective Device Status table below the map lists in red. Coloring lines by Current shows where the fault current flows.

The public feeder **Olin Barre Fault** (`omf/static/publicFeeders/Olin Barre Fault.omd`) is the Olin Barre circuit with a recloser (`Recloser-SW1421-Ax1`) and a sectionalizer (`SW1039-Bx1`) among its protective devices, alongside 44 fuses and 10 switches. The former faultAnalysis model ran it by default with a Single-Line-Ground A fault on line `17720`, nodes colored by Voltage (V), lines colored by Current (A) and an Image Resolution of 400; the same fault changes the same 12 devices.

### Inputs

**Feeder and map display**

| Input | Default | Units / options | Description |
|---|---|---|---|
| Feeder (`feederName1`, Open Editor button) | Olin Barre Geo | OMF feeder (.omd) | The circuit to solve. The field itself is hidden; the button opens the feeder editor. At run time the model uses the first `.omd` file it finds in the model folder. |
| Layout Algorithm (`layoutAlgorithm`) | Geospatial | Geospatial, Force Directed | Geospatial places each node at the `latitude` and `longitude` values stored in the feeder. Force Directed computes an automatic layout (networkx Kamada-Kawai) for feeders without location data; it can be slow on very large feeders. |
| Node Coloring By (`nodeCol`) | 120 V Scaled Per-Unit Voltage (V) | Voltage (V); Voltage Imbalance (%); Per-Unit Voltage (unitless); 120 V Scaled Per-Unit Voltage (V); No Node Coloring | The value used to color nodes. See Methodology for how each is calculated. |
| Line Coloring By (`edgeCol`) | No Line Coloring | Current (A); Power (W); Line Rating (A); Current vs. Line Rating (%); No Line Coloring | The value used to color lines. See Methodology and Limitations for the actual units. |
| Node Labels (`nodeLabs`) | No Label | Component Name; Simulation Value; No Label | Text drawn on each node: its name, or the value selected in Node Coloring By. |
| Line Labels (`edgeLabs`) | No Label | Component Name; Simulation Value; Fault Location; Protective Devices; No Label | Component Name labels every line with its name. Simulation Value shows the Line Coloring By value. Fault Location labels only the line named in Fault Location, as "FAULT: <name>". Protective Devices labels each fuse "F", switch "S", recloser "R" and sectionalizer "X", followed by "!" if any phase's final state (read as described under Status table in Methodology) is OPEN, or BLOWN for a fuse; other lines get no label. |
| Color Map (`customColormap`) | Viridis | Viridis; Gray, Red, Blue | Viridis is scaled automatically to the range of node values unless a scale is set below. "Gray, Red, Blue" is a fixed scale from 0 to 1.25 intended for per-unit voltage: blue near 0, dark gray from about 0.19 to 0.88, shading to red at 1.25, and black below 0. |
| Color Scale Min (Optional) (`scaleMin`) | None | same units as the node coloring, or the word None | Lower end of the node color scale (line colors are always scaled automatically). Type a number, or `None` for automatic scaling. Do not leave the field blank (see Limitations). |
| Color Scale Max (Optional) (`scaleMax`) | None | same units as the node coloring, or the word None | Upper end of the node color scale. Both Min and Max must be numbers for a fixed scale to apply. |
| Image Resolution (sq. in.) (`rezSqIn`) | 225 | square inches, integer up to 9999 | Size of the output image. The figure is the whole-number part of sqrt(value) inches on each side; at matplotlib's default 100 dots per inch, 225 gives a 15 x 15 inch, 1500 x 1500 pixel image. Larger values help with large feeders and labels. |

**Fault**

| Input | Default | Units / options | Description |
|---|---|---|---|
| Fault Type (`faultType`) | No Fault (`None`) | see below | The GridLAB-D eventgen fault type. No Fault runs the plain power flow. |
| Fault Location (Name of Line) (`faultLoc`) | 17720 | text | The exact name of the line (or other link object) where the fault is placed. The name is not checked before the run; a name that does not exist produces a GridLAB-D error. |
| Simulation Time (`simTime`) | 2000-01-01 0:00:00 | date and time, `YYYY-MM-DD h:mm:ss` | Start of the 20-second simulation, with or without a fault. A fault is applied for the whole 20 seconds. If left blank, 2000-01-01 0:00:00 is used. Use colons in the time, as in the default. |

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

The page also shows the standard Model Type, Model Name, User, Created and (after a run) Run Time fields.

### Outputs

**Voltage Drop Diagram.** One PNG image of the feeder, shown 1000 pixels wide:

- Each node is a small dot colored by the Node Coloring By value. With No Node Coloring all nodes get the same color.
- Each line is drawn between its two end nodes. Its width is the number of phases (1 to 3 points), and its color follows Line Coloring By. With No Line Coloring all lines get the same color.
- Labels, if selected, are drawn in 8-point text on nodes and at the midpoints of lines.
- A colorbar on the right gives the scale for the node colors. Line colors are scaled separately (see Limitations).

With the default inputs, nodes are colored on a 120 V base, so values near 120 are at nominal voltage and the ANSI C84.1 Range A service band corresponds to about 114 to 126. With a fault, the map shows the circuit during the fault. The example below comes from a fault on line 17720 with Line Labels set to Fault Location; the faulted line is labeled "FAULT: 17720".

![voltageDrop_fault_diagram](images/voltageDrop_fault_diagram.png)

**Protective Device Status.** Shown after a run with a fault: a table with one row per fuse, switch, recloser and sectionalizer in the feeder:

- Protective Device Name.
- Device Type: Fuse (F), Switch (S), Recloser (R) or Sectionalizer (X).
- Initial States: the state of each phase the device has, taken from the feeder file (`phase_X_state` for switches, reclosers and sectionalizers, default CLOSED; `phase_X_status` for fuses, default GOOD).
- Final States: the state of phases A, B and C read from GridLAB-D's recorders after the run.
- Changes: for each phase whose state differs, "Phase A : CLOSED -> OPEN" (or GOOD -> BLOWN for a fuse) in red; otherwise "No Change".

![voltageDrop_protective_device_status](images/voltageDrop_protective_device_status.png)

The screenshot comes from an earlier version that listed phases in the order A, C, B; the current table lists them in the order A, B, C.

**Raw Input and Output Files.** Links to the files in the model folder, including:

- `voltDump.csv`: real and imaginary voltage for phases A, B and C at every node (GridLAB-D voltdump).
- `currDump.csv`: real and imaginary current for phases A, B and C on every link (GridLAB-D currdump).
- `<class>_cont_rating.csv`: the continuous rating of every object in each of the link classes listed under Methodology (for example `overhead_line_cont_rating.csv`).
- `fuse_phase_A_state.csv` and similar files: recorded phase states of fuses, switches, reclosers and sectionalizers.
- With a fault: `Fault_check_out.txt` (GridLAB-D fault_check output), `Metrics_Output.csv` (reliability metrics report for SAIFI, SAIDI, CAIDI, ASAI and MAIFI) and `statusTable.html` (the Protective Device Status table).
- The GridLAB-D model file that was run (`main.<date-time>.glm`), `stdout.txt` and `stderr.txt` (GridLAB-D standard output and error output), the feeder `.omd` file, `output.png`, `allInputData.json` and `allOutputData.json`.

Use `voltDump.csv` and `currDump.csv` when you need exact numbers; the page itself shows only the map and, with a fault, the status table.

## Methodology

1. **Feeder preparation.** The model reads the feeder tree from the `.omd` file and makes these changes before running:
    - adds the GridLAB-D reliability module;
    - sets the clock to run for 20 seconds starting at Simulation Time (only if the feeder has a clock object);
    - deletes the `schedules.glm` include and any object with a weather (`tmyfile`) setting, such as the climate object, so loads are held at their static values;
    - adds the `tape` module, a `voltdump` (`voltDump.csv`), a `currdump` (`currDump.csv`), `group_recorder` objects for the `continuous_rating` of each of these link classes that is present (`overhead_line`, `underground_line`, `triplex_line`, `transformer`, `regulator`, `fuse`, `switch`), and `group_recorder` objects for the phase state of every fuse, switch, recloser and sectionalizer class present.
2. **Fault objects.** Unless Fault Type is No Fault, the model also adds:
    - an `eventgen` object named `ManualEventGen` with the chosen `fault_type` and `manual_outages` set to `<Fault Location>,<start>,<start + 20 s>`, so the fault lasts for the whole run;
    - a `fault_check` object (`check_mode` ONCHANGE) writing `Fault_check_out.txt`;
    - a `metrics` object reporting SAIFI, SAIDI, CAIDI, ASAI and MAIFI to `Metrics_Output.csv` (5-hour metric and report interval) and a `power_metrics` object (1-hour base time);
    - `groupid` METERTEST on every `meter` and `triplex_meter`, which defines the customer group for the metrics. If the feeder has no meters, the run stops with "No meters detected on the circuit."
3. **Power flow.** GridLAB-D is run once in the model folder. If no `voltDump.csv` is produced, the run stops with the message "GridLAB-D failed to run with the following errors:" followed by GridLAB-D's error output.
4. **Node values.** For each node, the magnitude of each non-zero phase voltage is computed from its real and imaginary parts. Then:
    - Voltage = mean of the non-zero phase magnitudes, in volts (phase-to-neutral as reported by GridLAB-D).
    - Per-Unit Voltage = mean of (phase magnitude / node `nominal_voltage`). If a node has no `nominal_voltage`, the swing bus nominal voltage is used.
    - 120 V Scaled Per-Unit Voltage = 120 x per-unit voltage.
    - Voltage Imbalance (three-phase nodes only) = largest difference between any two phase magnitudes divided by the mean phase magnitude. This is a fraction (0.02 = 2%).
    - All values are rounded to two decimals.
5. **Line values.** For each link in `currDump.csv`:
    - Current = sum of the three phase current magnitudes, in amperes.
    - Power = Current x mean of the two end nodes' Voltage values / 1000. This is an apparent-power estimate, roughly in kVA.
    - Line Rating = the GridLAB-D `continuous_rating` recorded for the link (for lines, in amperes).
    - Current vs. Line Rating = largest phase current magnitude / continuous rating, as a fraction (1.0 = fully loaded). Links with no recorded rating are given a rating of 10^9 A, so their value is near zero.
6. **Drawing.** The feeder is converted to a network graph. In geospatial mode, node positions come from the feeder's `latitude` and `longitude` values; an object without coordinates that has a `parent` is placed at its parent's position, and other nodes without coordinates are removed from the map. In force-directed mode, positions come from the Kamada-Kawai layout. Nodes are drawn with the selected color map, on the scale from Color Scale Min to Max when both are numbers; lines are colored and sized as described in Outputs.
7. **Status table** (with a fault). Initial states are read from the device properties in the feeder file. Final states are read from the first data row of each `<device>_phase_<A|B|C>_state.csv` recorder file. A change is reported for each phase where the two differ.

## Assumptions and Limitations

- The result is one snapshot with static loads. Schedules and weather are removed, so the voltages reflect the static load values in the feeder, not a peak or a particular time of day.
- The feeder must have a swing bus (`bustype` SWING). Without one, nodes that have no `nominal_voltage` cause the run to fail. With a fault, it also needs at least one meter or triplex meter, and every meter's `groupid` is overwritten with METERTEST in the simulated copy.
- One fault per run. The fault starts exactly at Simulation Time and lasts the full 20-second simulation; the fault duration and start offset cannot be changed.
- Fault Location is free text and is not validated; a misspelled or missing line name only shows up as a GridLAB-D error.
- Final States come from the first recorded row of each state file, so later operations during the 20 seconds (for example a recloser sequence) may not be shown. Final States list phases A, B and C for every device, including single-phase devices, while Initial States list only the phases the device has.
- Fault currents and reliability indices are not shown on the page. Use line coloring or labels by current, or open `currDump.csv`, `Fault_check_out.txt` and `Metrics_Output.csv` from the raw files.
- A saved faultAnalysis model keeps its results, including the Protective Device Status table, which faultAnalysis showed even with No Fault. Running it again from its page saves it as a voltageDrop model, which shows the table only with a fault.
- Geospatial layout needs coordinates on the feeder's nodes. Nodes without coordinates of their own and without a parent to take them from are left off the map without a warning, as are nodes at exactly (0, 0); use Force Directed for such feeders.
- In geospatial mode the map plots `latitude` on the horizontal axis and `longitude` on the vertical axis. Feeders whose coordinates are real latitude/longitude therefore appear rotated and mirrored compared with a geographic map.
- Several unit labels on the form do not match the values shown:
    - "Voltage Imbalance (%)" is shown as a fraction, not a percentage.
    - "Current vs. Line Rating (%)" is shown as a fraction, not a percentage.
    - "Power (W)" is an apparent-power estimate in roughly kVA, not watts.
- When coloring by Voltage Imbalance, nodes that are not three-phase are given a value of 1, so single- and two-phase nodes appear at the top of the scale.
- Each child object (an object with a `parent`, such as a triplex meter attached to a triplex node) is drawn as a connection to its parent. These connections have no simulated values and are colored with fixed placeholders: 1 for Current and Power, 0.5 for Current vs. Line Rating, and 10^9 for Line Rating. With Line Rating, the 10^9 placeholder stretches the line color scale so the real lines all fall at its low end.
- In Force Directed layout, configuration objects in the feeder (line configurations, conductors, line spacings, transformer configurations) are also drawn, as unconnected dots. Nodes with no simulated value are colored with a placeholder: 1 for Voltage and Voltage Imbalance, 0.5 for Per-Unit Voltage, 120 for 120 V Scaled Per-Unit Voltage. With Voltage coloring, the placeholder 1 extends the automatic color scale down to 1 V.
- The colorbar always shows the node color scale. Line colors are scaled automatically on their own range and have no legend; when No Node Coloring is selected together with a line coloring, the colorbar does not describe the line colors.
- The "Gray, Red, Blue" color map uses a fixed 0 to 1.25 scale. It is only meaningful with Per-Unit Voltage; with Voltage or 120 V Scaled Per-Unit Voltage every node saturates at the red end.
- A blank Color Scale Min or Max is accepted by the form, but the run fails when one field is blank and the other is not `None` (for example both blank). Enter `None` for automatic scaling. If only one of the two fields is `None`, the other value is ignored and the color map's default scale is used.
- Numeric Color Scale Min/Max values work with the Viridis color map but make the run fail with "Gray, Red, Blue". Use "Gray, Red, Blue" only with both fields set to `None`.
- Choosing Simulation Value for Line Labels with No Line Coloring prints each line's full list of attributes on the map instead of a value. Choosing Simulation Value for Node Labels with No Node Coloring shows node names.
- Fault Location labels are drawn from the Fault Location field even when Fault Type is No Fault, so the named line is still labeled "FAULT: <name>" although no fault was simulated.
- The Single Open Conductor options appear twice with identical labels (one for the `OC-` codes and one for the `OC1-` codes).
- The Simulation Time tooltip shows the format "YYYY-MM-DD hh-mm-ss"; the time part should be written with colons, as in the default value.
- The map is a static image with no zoom or hover values.
- No internet access or external services are needed.

## Related Models

- [phaseBalance](Models-~-phaseBalance.md): draws its feeder maps with this model's power-flow and mapping code.
- [evInterconnection](Models-~-evInterconnection.md): calls this model's mapping code and protective device table to show voltages, loading and device states before and after adding EV charging load.
- [derInterconnection](Models-~-derInterconnection.md): load-flow voltage and fault-current screening for a new DER, with GridLAB-D faults (SLG-A, SLG-B, SLG-C, TLG).
- [smartSwitching](Models-~-smartSwitching.md): compares outage costs and SAIDI/SAIFI/MAIFI with and without an added recloser.
- [hostingCapacity](Models-~-hostingCapacity.md): OpenDSS-based voltage and thermal hosting capacity analysis.
- [solarEngineering](Models-~-solarEngineering.md): time-series GridLAB-D simulation with meter voltages and a voltage map.
