## Introduction

The voltageDrop model solves a single power flow on a distribution feeder and draws a one-line map of the circuit, with nodes and lines colored by a simulated value such as voltage, per-unit voltage, line current or loading. It answers the question "where on this feeder are voltages low or high, and does the feeder model solve at all?"

It is meant for distribution engineers who want a quick visual check of a feeder model (for example after importing it into the OMF) and a picture of the voltage profile along the circuit. The power flow is run with GridLAB-D; the map is drawn with networkx and matplotlib as a static PNG image.

## Walkthrough

### Running the example

Create a new voltageDrop model from the New Model menu on the OMF home page. The new model is given a copy of the public feeder **Olin Barre Geo** (`omf/static/publicFeeders/Olin Barre Geo.omd`), a radial feeder with a 7,200 V swing bus named BURLINGTON, overhead and underground lines, 192 service transformers and 192 triplex meters. The display options default to a geospatial layout with nodes colored by 120 V scaled per-unit voltage, no line coloring and no labels.

Click **Run Model**. A run normally takes from a few seconds to a few minutes, depending on feeder size. When it finishes, the Voltage Drop Diagram appears below the inputs.

To study a different circuit, click **Open Editor** next to Feeder. This opens the OMF feeder editor for this model's feeder, where the circuit can be edited or replaced with another feeder (for example one imported from GridLAB-D, OpenDSS, Milsoft or CYME files). Save the feeder in the editor and then run the model again.

### Inputs

| Input | Default | Units / options | Description |
|---|---|---|---|
| Feeder (`feederName1`, Open Editor button) | Olin Barre Geo | OMF feeder (.omd) | The circuit to solve. The field itself is hidden; the button opens the feeder editor. At run time the model uses the first `.omd` file it finds in the model folder. |
| Layout Algorithm (`layoutAlgorithm`) | Geospatial | Geospatial, Force Directed | Geospatial places each node at the `latitude` and `longitude` values stored in the feeder. Force Directed computes an automatic layout (networkx Kamada-Kawai) for feeders without location data; it can be slow on very large feeders. |
| Node Coloring By (`nodeCol`) | 120 V Scaled Per-Unit Voltage (V) | Voltage (V); Voltage Imbalance (%); Per-Unit Voltage (unitless); 120 V Scaled Per-Unit Voltage (V); No Node Coloring | The value used to color nodes. See Methodology for how each is calculated. |
| Line Coloring By (`edgeCol`) | No Line Coloring | Current (A); Power (W); Line Rating (A); Current vs. Line Rating (%); No Line Coloring | The value used to color lines. See Methodology and Limitations for the actual units. |
| Node Labels (`nodeLabs`) | No Label | Component Name; Simulation Value; No Label | Text drawn on each node: its name, or the value selected in Node Coloring By. |
| Line Labels (`edgeLabs`) | No Label | Component Name; Simulation Value; No Label | Text drawn on each line: its name, or the value selected in Line Coloring By. |
| Color Map (`customColormap`) | Viridis | Viridis; Gray, Red, Blue | Viridis is scaled automatically to the range of node values. "Gray, Red, Blue" is a fixed scale from 0 to 1.25 intended for per-unit voltage: blue near 0, dark gray from about 0.19 to 0.88, shading to red at 1.25, and black below 0. |
| Image Resolution (sq. in.) (`rezSqIn`) | 225 | square inches, integer up to 9999 | Size of the output image. The figure is the whole-number part of sqrt(value) inches on each side; at matplotlib's default 100 dots per inch, 225 gives a 15 x 15 inch, 1500 x 1500 pixel image. Larger values help with large feeders and labels. |

The page also shows the standard Model Type, Model Name, User, Created and (after a run) Run Time fields.

### Outputs

**Voltage Drop Diagram.** One PNG image of the feeder, shown 1000 pixels wide:

- Each node is a small dot colored by the Node Coloring By value. With No Node Coloring all nodes get the same color.
- Each line is drawn between its two end nodes. Its width is the number of phases (1 to 3 points), and its color follows Line Coloring By. With No Line Coloring all lines get the same color.
- Labels, if selected, are drawn in 8-point text on nodes and at the midpoints of lines.
- A colorbar on the right gives the scale for the node colors. Line colors are scaled separately (see Limitations).

With the default inputs, nodes are colored on a 120 V base, so values near 120 are at nominal voltage and the ANSI C84.1 Range A service band corresponds to about 114 to 126.

**Raw Input and Output Files.** Links to the files in the model folder, including:

- `voltDump.csv`: real and imaginary voltage for phases A, B and C at every node (GridLAB-D voltdump).
- `currDump.csv`: real and imaginary current for phases A, B and C on every link (GridLAB-D currdump).
- `<class>_cont_rating.csv`: the continuous rating of every object in each of the link classes listed under Methodology (for example `overhead_line_cont_rating.csv`).
- `fuse_phase_A_state.csv` and similar files: recorded phase states of fuses, switches, reclosers and sectionalizers.
- The GridLAB-D model file that was run (`main.<date-time>.glm`), `stdout.txt` and `stderr.txt` (GridLAB-D standard output and error output), the feeder `.omd` file, `output.png`, `allInputData.json` and `allOutputData.json`.

Use `voltDump.csv` and `currDump.csv` when you need exact numbers; the page itself shows only the map.

## Methodology

1. **Feeder preparation.** The model reads the feeder tree from the `.omd` file and makes these changes before running:
    - adds the GridLAB-D reliability module;
    - sets the clock to run for 20 seconds starting at 2000-01-01 00:00:00 (only if the feeder has a clock object);
    - deletes the `schedules.glm` include and any object with a weather (`tmyfile`) setting, such as the climate object, so loads are held at their static values;
    - adds the `tape` module, a `voltdump` (`voltDump.csv`), a `currdump` (`currDump.csv`), `group_recorder` objects for the `continuous_rating` of each of these link classes that is present (`overhead_line`, `underground_line`, `triplex_line`, `transformer`, `regulator`, `fuse`, `switch`), and `group_recorder` objects for the phase state of every fuse, switch, recloser and sectionalizer class present.
2. **Power flow.** GridLAB-D is run once in the model folder. If no `voltDump.csv` is produced, the run stops with the message "GridLAB-D failed to run with the following errors:" followed by GridLAB-D's error output.
3. **Node values.** For each node, the magnitude of each non-zero phase voltage is computed from its real and imaginary parts. Then:
    - Voltage = mean of the non-zero phase magnitudes, in volts (phase-to-neutral as reported by GridLAB-D).
    - Per-Unit Voltage = mean of (phase magnitude / node `nominal_voltage`). If a node has no `nominal_voltage`, the swing bus nominal voltage is used.
    - 120 V Scaled Per-Unit Voltage = 120 x per-unit voltage.
    - Voltage Imbalance (three-phase nodes only) = largest difference between any two phase magnitudes divided by the mean phase magnitude. This is a fraction (0.02 = 2%).
    - All values are rounded to two decimals.
4. **Line values.** For each link in `currDump.csv`:
    - Current = sum of the three phase current magnitudes, in amperes.
    - Power = Current x mean of the two end nodes' Voltage values / 1000. This is an apparent-power estimate, roughly in kVA.
    - Line Rating = the GridLAB-D `continuous_rating` recorded for the link (for lines, in amperes).
    - Current vs. Line Rating = largest phase current magnitude / continuous rating, as a fraction (1.0 = fully loaded). Links with no recorded rating are given a rating of 10^9 A, so their value is near zero.
5. **Drawing.** The feeder is converted to a network graph. In geospatial mode, node positions come from the feeder's `latitude` and `longitude` values; an object without coordinates that has a `parent` is placed at its parent's position, and other nodes without coordinates are removed from the map. In force-directed mode, positions come from the Kamada-Kawai layout. Nodes are drawn with the selected color map; lines are colored and sized as described in Outputs.

## Assumptions and Limitations

- The result is one snapshot with static loads. Schedules and weather are removed, so the voltages reflect the static load values in the feeder, not a peak or a particular time of day.
- The feeder must have a swing bus (`bustype` SWING). Without one, nodes that have no `nominal_voltage` cause the run to fail.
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
- Choosing Simulation Value for Line Labels with No Line Coloring prints each line's full list of attributes on the map instead of a value. Choosing Simulation Value for Node Labels with No Node Coloring shows node names.
- The map is a static image with no zoom or hover values.
- No internet access or external services are needed.

## Related Models

- [faultAnalysis](Models-~-faultAnalysis.md): uses the same power-flow and mapping code, adds a fault on a chosen line and a protective device status table.
- [phaseBalance](Models-~-phaseBalance.md): draws its feeder maps with this model's power-flow and mapping code.
- [evInterconnection](Models-~-evInterconnection.md): calls this model's mapping code to draw voltage and loading maps before and after adding EV charging load.
- [derInterconnection](Models-~-derInterconnection.md): load-flow voltage and fault-current screening for a new DER.
- [hostingCapacity](Models-~-hostingCapacity.md): OpenDSS-based voltage and thermal hosting capacity analysis.
- [solarEngineering](Models-~-solarEngineering.md): time-series GridLAB-D simulation with meter voltages and a voltage map.
