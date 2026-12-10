## Introduction

The voltageDrop model solves a single power flow on a distribution feeder and draws a one-line map of the circuit, with nodes and lines colored by a simulated value such as voltage, per-unit voltage, line current or loading. It answers the question "where on this feeder are voltages low or high, and does the feeder model solve at all?"

With a fault type selected, it also places that fault on a named line, operates the fuses, switches, reclosers and sectionalizers as GridLAB-D 4.0 did, and adds a table of those devices with their states before and after the fault. It then answers "which protective devices operate for this fault, which part of the feeder loses power, and what are the voltages and line currents on the rest?"

It is meant for distribution and protection engineers who want a quick visual check of a feeder model (for example after importing it into the OMF), a picture of the voltage profile along the circuit, or a check of a feeder model's response to a fault. The power flow is run with OpenDSS: a feeder in OpenDSS format is solved as it is, and a GridLAB-D feeder is first converted to an OpenDSS circuit built to solve to the same voltages as in GridLAB-D. A fault follows what GridLAB-D 4.0's reliability module did when this model ran GridLAB-D: the model works out which protective devices operate and on which phases, opens or blows those phases in the converted circuit, and solves the circuit they leave in OpenDSS. GridLAB-D itself is not run. As the response follows a GridLAB-D feeder's protective devices, a fault study needs a GridLAB-D feeder. The map is drawn with networkx and matplotlib as a static PNG image. The fault option replaces the former faultAnalysis model: saved faultAnalysis models open as voltageDrop models with their inputs and results.

## Walkthrough

### Running the example

Create a new voltageDrop model from the New Model menu on the OMF home page. The new model is given a copy of the public feeder **Olin Barre Geo** (`omf/static/publicFeeders/Olin Barre Geo.omd`), a radial feeder with a 7,200 V swing bus named BURLINGTON, overhead and underground lines, 192 service transformers, 192 triplex meters, 44 fuses and 12 switches. The display options default to a geospatial layout with nodes colored by 120 V scaled per-unit voltage, no line coloring and no labels, and Fault Type defaults to No Fault.

Click **Run Model**. A run normally takes from a few seconds to a few minutes, depending on feeder size. When it finishes, the Voltage Drop Diagram appears below the inputs.

To study a different circuit, click **Open Editor** next to Feeder. This opens the OMF feeder editor for this model's feeder, where the circuit can be edited or replaced with another feeder in GridLAB-D or OpenDSS format (for example one imported from GridLAB-D, OpenDSS, Milsoft or CYME files). Save the feeder in the editor and then run the model again.

### Running a fault study

Set Fault Type to a fault, set Fault Location to the name of the overhead line, underground line, fuse or switch to fault, and click **Run Model**. Faults need a GridLAB-D feeder; with an OpenDSS feeder the run stops with a message saying so. The editor is the place to look up the exact name. The default Fault Location, `17720`, is a three-phase overhead line on the example feeder; a Single-Line-Ground A fault there blows 6 fuses and opens 6 switches, which the Protective Device Status table below the map lists in red. The map shows the feeder after they operate: the nodes they cut off are at 0 V, and coloring lines by Current shows the load current that still flows.

The public feeder **Olin Barre Fault** (`omf/static/publicFeeders/Olin Barre Fault.omd`) is the Olin Barre circuit with a recloser (`Recloser-SW1421-Ax1`) and a sectionalizer (`SW1039-Bx1`) among its protective devices, alongside 44 fuses and 10 switches. The former faultAnalysis model ran it by default with a Single-Line-Ground A fault on line `17720`, nodes colored by Voltage (V), lines colored by Current (A) and an Image Resolution of 400; the same fault changes the same 12 devices.

### Inputs

**Feeder and map display**

| Input | Default | Units / options | Description |
|---|---|---|---|
| Feeder (`feederName1`, Open Editor button) | Olin Barre Geo | OMF feeder (.omd) in GridLAB-D or OpenDSS format | The circuit to solve. The field itself is hidden; the button opens the feeder editor. At run time the model uses the first `.omd` file it finds in the model folder. |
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
| Fault Type (`faultType`) | No Fault (`None`) | see below | The fault, under GridLAB-D's name for it. No Fault runs the plain power flow; a fault needs a GridLAB-D feeder. |
| Fault Location (Name of Line) (`faultLoc`) | 17720 | text | The exact name of the overhead line, underground line, fuse or switch where the fault is placed: the classes GridLAB-D 4.0 could fault. Any other name stops the run with a message saying what it names. |

Fault Type options (the code in parentheses is the value the model saves, GridLAB-D's name for the fault):

- No Fault (`None`): run the power flow without a fault.
- Single-Line-Ground A, B, C or Random (`SLG-A`, `SLG-B`, `SLG-C`, `SLG-X`): one phase to ground.
- Double-Line-Ground AB, BC, CA or Random (`DLG-AB`, `DLG-BC`, `DLG-CA`, `DLG-X`): two phases to ground.
- Line-Line AB, BC, CA or Random (`LL-AB`, `LL-BC`, `LL-CA`, `LL-X`): two phases shorted together.
- Triple-Line-Ground (`TLG`): all three phases to ground.
- Single Open Conductor A, B, C or Random: each appears twice in the list, once for the `OC-` code and once for the `OC1-` code (`OC-A`/`OC1-A`, and so on).
- Double Open Conductor AB, BC, CA or Random (`OC2-AB`, `OC2-BC`, `OC2-CA`, `OC2-X`).
- Triple Open Conductor (`OC3`).

"Random" (`X`) takes the phase or phases GridLAB-D 4.0 picked for the faulted line, which are the same on every run (see Methodology).

The page also shows the standard Model Type, Model Name, User, Created and (after a run) Run Time fields.

### Outputs

**Voltage Drop Diagram.** One PNG image of the feeder, shown 1000 pixels wide:

- Each node is a small dot colored by the Node Coloring By value. With No Node Coloring all nodes get the same color.
- Each line is drawn between its two end nodes. Its width is the number of phases (1 to 3 points), and its color follows Line Coloring By. With No Line Coloring all lines get the same color.
- Labels, if selected, are drawn in 8-point text on nodes and at the midpoints of lines.
- A colorbar on the right gives the scale for the node colors. Line colors are scaled separately (see Limitations).

With the default inputs, nodes are colored on a 120 V base, so values near 120 are at nominal voltage and the ANSI C84.1 Range A service band corresponds to about 114 to 126. With a fault, the map shows the circuit the protective devices leave once they operate: the nodes and lines they cut off are at 0 V and 0 A. The example below comes from a fault on line 17720 with Line Labels set to Fault Location; the faulted line is labeled "FAULT: 17720".

![voltageDrop_fault_diagram](images/voltageDrop_fault_diagram.png)

**Notes.** Shown above the map: with a fault, a note when it changes nothing or takes no phase (see Methodology); each warning from converting a GridLAB-D feeder to OpenDSS (for example houses, solar panels and other objects with no static OpenDSS equivalent that were left out, or schedules and players taken at 1.0), and each error OpenDSS reported while solving.

**Protective Device Status.** Shown after a run with a fault: a table with one row per fuse, switch, recloser and sectionalizer in the feeder:

- Protective Device Name.
- Device Type: Fuse (F), Switch (S), Recloser (R) or Sectionalizer (X).
- Initial States: the state of each phase the device has, taken from the feeder file (`phase_X_state` for switches, reclosers and sectionalizers, default CLOSED; `phase_X_status` for fuses, default GOOD).
- Final States: the state of phases A, B and C once the devices respond to the fault (Methodology step 1). Like GridLAB-D's recorders, they include phases a device does not have.
- Changes: for each phase whose state differs, "Phase A : CLOSED -> OPEN" (or GOOD -> BLOWN for a fuse) in red; otherwise "No Change".

![voltageDrop_protective_device_status](images/voltageDrop_protective_device_status.png)

The screenshot comes from an earlier version that listed phases in the order A, C, B; the current table lists them in the order A, B, C.

**Raw Input and Output Files.** Links to the files in the model folder. A run first deletes the files an earlier run made, so the list shows this run's:

- `circuit.dss`, the OpenDSS circuit that was solved, converted from the feeder when it is in GridLAB-D format. With a fault, it is the circuit the protective devices leave; there is none when the fault takes every phase off the swing bus. Converted from a GridLAB-D feeder, it leaves out the link phases that no closed path joins to the swing bus (Methodology step 2).
- With a fault, `statusTable.html`, the Protective Device Status table.
- The feeder `.omd` file, `output.png`, `allInputData.json` and `allOutputData.json`.

The page itself shows the notes, the map and, with a fault, the status table. For exact numbers, solve `circuit.dss` in OpenDSS.

## Methodology

With a fault, step 1 operates the protective devices of the GridLAB-D feeder. Steps 2 to 7 are the same with or without a fault.

1. **Protective device response** (with a fault). When this model ran faults in GridLAB-D 4.0, its reliability module applied the fault at the first time step, operated the protective devices at once, and reported the voltages and currents of the circuit they left. The model applies the same rule, worked out from GridLAB-D's source and checked against its runs, to a copy of the feeder:
    - **Fault Location.** It must be an overhead line, underground line, fuse or switch, the only classes GridLAB-D 4.0 could fault. Otherwise the run stops with "The Fault Location, `<name>`, names no line or other link on the feeder." or "The Fault Location, `<name>`, is a `<class>`."
    - **Starting states.** Each fuse, switch, recloser and sectionalizer starts as the feeder leaves it, a BANKED switch, recloser or sectionalizer with all its phases open or closed by majority (step 2). Once the response opens any of its phases, it works them one by one, as GridLAB-D 4.0 switched such a device to INDIVIDUAL.
    - **Phases taken.** A single-phase fault (SLG, OC, OC1) takes its phase, a two-phase fault (DLG, LL, OC2) its two phases and a three-phase fault (TLG, OC3) all phases, of those the link has closed at that moment: all of a line's, a switch's closed ones, and none of a fuse's, as GridLAB-D 4.0 gave a fuse its phases only after the fault. A fault that takes no phase changes nothing, and a note says so; a fault on a fuse never takes one. The exception is a single-phase fault on a phase the link does not have: GridLAB-D still ran it with no phase, so the devices respond as below, and a note says so. Open-conductor faults operate the devices exactly as the ground faults on the same phases do.
    - **Random.** SLG-X, OC-X and OC1-X take one of the link's phases; DLG-X, LL-X and OC2-X take all of a link's phases but one when it has three closed, and all of them otherwise. The phase is the one GridLAB-D 4.0 drew: each object seeded its random generator from the C library's `rand()` as the feeder loaded, so the draw follows from the link's place among the feeder's objects. Line `17720` of Olin Barre Fault always gets phase B.
    - **Device that operates.** Going up from the faulted link, the first fuse blows the phases taken; the first recloser, or sectionalizer with a recloser anywhere above it, opens all of its phases, or only those taken when its `operating_mode` is INDIVIDUAL; the first transformer or regulator is taken to explode and is left out of the circuit. A fault on a fuse stops at that fuse. Lines and switches never stop the search, and with no device up to the swing bus, the swing bus loses the phases taken.
    - **Outage area.** Below the device, or below the swing bus when it loses phases, each link keeps the phases it has closed that its from bus still has, and a split-phase link keeps its phases while any reach it. Every fuse, switch, recloser and sectionalizer reached is blown or opened on each of phases A, B and C it does not keep, including phases it does not have. A fuse keeps none at that moment, so every fuse below the device blows on all phases and everything below it goes dead. When the fault takes no phase, this starts at the link just below the device instead.
2. **OpenDSS circuit.** The model writes the feeder as an OpenDSS circuit, `circuit.dss`:
    - A GridLAB-D feeder is converted by the OMF's converter (`omf/solvers/opendss/gldToDss.py`). Line codes come from the Carson's-equation and Kron-reduction steps GridLAB-D 4.0 uses, or from a line configuration's own impedances; transformers, regulators, capacitors, loads, split-phase secondaries and switching devices become their OpenDSS counterparts with GridLAB-D's impedance bases, tap ratios and load models. Regulator taps and capacitor switches stay where the feeder sets them, and open switch phases and blown fuse phases stay open. A switch, recloser or sectionalizer in the default BANKED `operating_mode` works all its phases together, as GridLAB-D 4.0 set them when the feeder loaded: all open when more than half of its phases are set OPEN, and all closed otherwise. A load written as a schedule or player value times a scale (`NAME*scale`) is taken with NAME at 1.0. Houses, and generation whose output the feeder does not set (solar panels and the inverters they feed, batteries, and wind and diesel generators), have no static OpenDSS equivalent and are left out; an inverter whose `VA_Out`, or `P_Out` and `Q_Out`, the feeder sets becomes a constant-power generator. The converter's warnings about these become the notes above the map. A feeder the converter cannot handle (for example one with no swing bus, or with tape-shielded cable) stops the run with the converter's message.
    - With a fault, it is the copy of the feeder from step 1, with its devices' operated phases open.
    - In a GridLAB-D feeder, each link keeps only its closed phases that a path of closed phases joins to the swing bus at both of its ends, and a link with none is left out, as OpenDSS cannot solve a dead conductor that nothing joins to ground.
    - An OpenDSS feeder is written out as it is, without its `export`, `show` and `plot` commands.
3. **OpenDSS power flow.** OpenDSS solves the circuit once. Each error OpenDSS reports is added to the notes. If the solution does not converge, or gives infinite voltages, the run stops with "The feeder did not solve in OpenDSS." followed by those errors. Then:
    - Node voltages: OpenDSS nodes 1, 2 and 3 of a bus are phases A, B and C. Each GridLAB-D node takes the voltages of the bus the converter made for it; a child node, such as a triplex meter on a triplex node, shares its parent's bus. In an OpenDSS feeder, each bus, and each object on a bus (an object with a `parent`, such as a load), takes the bus's voltages.
    - Link currents: each link takes the phase currents at the from end of the OpenDSS line or transformer between its two buses. A regulator, which the converter writes as one transformer per phase, takes their sum, and so do links in parallel between the same two buses, which the map draws as one line. Open switches and blown fuses carry no current.
    - Dead phases: in a GridLAB-D feeder, each node phase and link phase that no path of closed phases joins to the swing bus gets 0 V and 0 A, as in GridLAB-D, and so does a link left out in step 1 or 2. When a fault takes every phase off the swing bus, nothing is solved and the whole feeder is at 0.
    - Protective device states: without a fault, each device stays in the state the feeder gives it, a banked one by majority (step 2); with a fault, it takes the state from step 1.
4. **Node values.** For each node, the magnitude of each non-zero phase voltage is used. Then:
    - Voltage = mean of the non-zero phase magnitudes, in volts (phase-to-neutral).
    - Per-Unit Voltage = mean of (phase magnitude / base voltage). For a GridLAB-D feeder the base is the node's `nominal_voltage`, or the swing bus nominal voltage if the node has none; for an OpenDSS feeder it is the line-to-neutral voltage base that OpenDSS gives the bus from the circuit's voltage bases.
    - 120 V Scaled Per-Unit Voltage = 120 x per-unit voltage.
    - Voltage Imbalance (three-phase nodes only) = largest difference between any two phase magnitudes divided by the mean phase magnitude. This is a fraction (0.02 = 2%).
    - All values are rounded to two decimals.
5. **Line values.** For each link with currents:
    - Current = sum of the three phase current magnitudes, in amperes.
    - Power = Current x mean of the two end nodes' Voltage values / 1000. This is an apparent-power estimate, roughly in kVA.
    - Line Rating: for a GridLAB-D feeder, the `continuous_rating` GridLAB-D 4.0 gives the link, computed from the feeder: for lines, the smaller of their line configuration's `rating.summer.continuous` and `rating.winter.continuous` (each 1000 A when unset), at most 10000 A; for transformers, the configuration's `power_rating`, or else the sum of its `powerA_rating`, `powerB_rating` and `powerC_rating`, in kVA; for regulators, fuses and switches, their own `continuous_rating` (1000 A when unset). Reclosers and sectionalizers get none. For an OpenDSS feeder, the normal amps OpenDSS gives each line and transformer (`normamps`; for a transformer, the current in its first winding at `normhkva`, which is 110% of its kVA unless set).
    - Current vs. Line Rating = largest phase current magnitude / Line Rating, as a fraction (1.0 = fully loaded). Links with no rating, or a rating of 0, are given a rating of 10^9, so their value is near zero.
6. **Drawing.** The feeder is converted to a network graph. For an OpenDSS feeder, the graph holds its buses, its links and the objects on its buses, without its settings, line codes, curves and commands; for a GridLAB-D feeder, it holds every object but the schedules include and weather objects. In geospatial mode, node positions come from the feeder's `latitude` and `longitude` values; an object without coordinates that has a `parent` is placed at its parent's position, and other nodes without coordinates are removed from the map. In force-directed mode, positions come from the Kamada-Kawai layout. Nodes are drawn with the selected color map, on the scale from Color Scale Min to Max when both are numbers; lines are colored and sized as described in Outputs, a line's phase count coming from the letters A, B and C in a GridLAB-D link's `phases` or from an OpenDSS link's number of phases.
7. **Status table** (with a fault). Initial states are read from the device properties in the feeder file and final states come from step 1. A change is reported for each phase where the two differ.

## Assumptions and Limitations

- The result is one snapshot with static loads, not a peak or a particular time of day. A GridLAB-D feeder's players and schedules are not used: a load written as a schedule or player value times a scale is taken at its scale, as the notes say.
- Generation whose output a GridLAB-D feeder does not set, such as solar panels and the inverters they feed, is left out of the power flow, and the notes list it. This model's GridLAB-D runs had no weather, so GridLAB-D gave such solar a fixed output from its default sunlight, and on feeders with solar the results differ from those runs: on Olin Barre Geo Modified DER, with one solar site of about 75 kW, the links to the site carry no current, other line currents differ by up to 45% and node voltages by up to 0.44%; on Taxonomic Feeder Rooftop Solar, with 619 rooftop systems, node voltages differ by 5.6% at the median and by up to 15%, and line currents by 77% at the median.
- A GridLAB-D feeder is solved through its OpenDSS conversion. On the public Olin Barre Geo, Olin Barre Fault and ieee37fixed feeders, node voltages from the conversion are within 0.01% of GridLAB-D's and line currents within 0.3%, and the maps colored by per-unit voltage are the same; objects the converter leaves out, which the notes list, make the results differ more.
- With a fault, 28 cases on Olin Barre Fault that GridLAB-D 4.0 ran (every fault type family, on lines, fuses and switches, at the swing bus, and on a phase the line does not have) give the same device states and the same nodes at 0 V as GridLAB-D, node voltages within 0.003% of GridLAB-D's and line currents within 0.01%. The device response also matches the rule GridLAB-D followed on every faultable link of that feeder with every fault type. Reclosers, BANKED and INDIVIDUAL, a sectionalizer below a recloser and a regulator respond as in GridLAB-D too, in runs on Olin Barre Fault with two of its fuses made reclosers and on PNNL Taxonomy Feeder 1. So do five faults on ABEC Columbia and, with and without a fault, a copy of Olin Barre Fault with one phase of a BANKED switch set OPEN. Where a fault that takes no phase is below a banked recloser or a regulator, GridLAB-D 4.0 itself never finished, repeating its first time step until its iteration limit; the model gives the device states GridLAB-D recorded and the circuit they leave.
- Faults run only on GridLAB-D feeders, as they follow GridLAB-D 4.0's protective devices. With an OpenDSS feeder and a fault selected, the run stops with "Faults need a GridLAB-D feeder, as they follow how its protective devices respond."
- A GridLAB-D feeder must have a swing bus (`bustype` SWING). Without one, the conversion stops with "The feeder has no SWING node."
- OpenDSS stops reading a circuit at the first command it cannot process, so an OpenDSS error in the notes can mean that the rest of the feeder was not solved. An OpenDSS feeder needs its voltage bases set (`set voltagebases`) for per-unit values to be right.
- In an OpenDSS feeder, only lines and transformers get currents and ratings; other links between two buses, such as series reactors, are colored with the placeholders described below. Its fuses, reclosers and switches get no Protective Devices labels.
- One fault per run, and one moment: the circuit right after the protective devices first respond. Fault currents, fault impedance, reclosing sequences, coordination between devices over time and restoration are not modeled, and reliability indices (SAIFI, SAIDI, CAIDI, ASAI and MAIFI) are not computed.
- The response is GridLAB-D 4.0's at the first time step, quirks included. As GridLAB-D faulted the line before its fuses first synced, every fuse below the device that operates blows on all phases, so the outage is far larger than fuse coordination would give: on Olin Barre Fault, Single-Line-Ground A on `17720` blows 6 fuses, opens 6 switches and cuts off 158 nodes and phase A of 17 more, where GridLAB-D faulting the same line a minute into a run blew only phase A of fuse R1201. Likewise, a fault on a fuse changes nothing unless it is on a phase the fuse lacks, and a single-phase fault on a phase the link lacks still blows every fuse in the branch below the device above it.
- The Random fault types take the phase GridLAB-D 4.0 drew with the GNU C library, which follows from the line's place among the feeder's objects: adding or removing objects earlier in the feeder can change it.
- Fault Location must name an overhead line, underground line, fuse or switch. GridLAB-D 4.0 could not fault a transformer, regulator, triplex line, recloser, sectionalizer or node, so the run stops with a message instead.
- Final States list phases A, B and C for every device, including phases a single-phase device does not have, as GridLAB-D's recorders did, while Initial States list only the phases the device has.
- In a GridLAB-D feeder that writes its objects with an id, such as `fuse:12` (for example Taxonomic Feeder Rooftop Solar), the protective devices still operate and the map shows the outage, but the Protective Device Status table lists none of them and they get no Protective Devices labels.
- A saved faultAnalysis model keeps its results, including the Protective Device Status table, which faultAnalysis showed even with No Fault. Running it again from its page saves it as a voltageDrop model, which shows the table only with a fault.
- Geospatial layout needs coordinates on the feeder's nodes. Nodes without coordinates of their own and without a parent to take them from are left off the map without a warning, as are nodes at exactly (0, 0); use Force Directed for such feeders.
- In geospatial mode the map plots `latitude` on the horizontal axis and `longitude` on the vertical axis. Feeders whose coordinates are real latitude/longitude therefore appear rotated and mirrored compared with a geographic map.
- Several unit labels on the form do not match the values shown:
    - "Voltage Imbalance (%)" is shown as a fraction, not a percentage.
    - "Current vs. Line Rating (%)" is shown as a fraction, not a percentage.
    - "Power (W)" is an apparent-power estimate in roughly kVA, not watts.
- When coloring by Voltage Imbalance, nodes that are not three-phase are given a value of 1, so single- and two-phase nodes appear at the top of the scale.
- Each child object (an object with a `parent`, such as a triplex meter attached to a triplex node or a load on an OpenDSS bus) is drawn as a connection to its parent. These connections have no simulated values and are colored with fixed placeholders: 1 for Current and Power, 0.5 for Current vs. Line Rating, and 10^9 for Line Rating. With Line Rating, the 10^9 placeholder stretches the line color scale so the real lines all fall at its low end.
- In Force Directed layout, a GridLAB-D feeder's configuration objects (line configurations, conductors, line spacings, transformer configurations) are also drawn, as unconnected dots. Nodes with no simulated value are colored with a placeholder: 1 for Voltage and Voltage Imbalance, 0.5 for Per-Unit Voltage, 120 for 120 V Scaled Per-Unit Voltage. With Voltage coloring, the placeholder 1 extends the automatic color scale down to 1 V.
- The colorbar always shows the node color scale. Line colors are scaled automatically on their own range and have no legend; when No Node Coloring is selected together with a line coloring, the colorbar does not describe the line colors.
- The "Gray, Red, Blue" color map uses a fixed 0 to 1.25 scale. It is only meaningful with Per-Unit Voltage; with Voltage or 120 V Scaled Per-Unit Voltage every node saturates at the red end.
- A blank Color Scale Min or Max is accepted by the form, but the run fails when one field is blank and the other is not `None` (for example both blank). Enter `None` for automatic scaling. If only one of the two fields is `None`, the other value is ignored and the color map's default scale is used.
- Numeric Color Scale Min/Max values work with the Viridis color map but make the run fail with "Gray, Red, Blue". Use "Gray, Red, Blue" only with both fields set to `None`.
- Choosing Simulation Value for Line Labels with No Line Coloring prints each line's full list of attributes on the map instead of a value. Choosing Simulation Value for Node Labels with No Node Coloring shows node names.
- Fault Location labels are drawn from the Fault Location field even when Fault Type is No Fault, so the named line is still labeled "FAULT: <name>" although no fault was simulated.
- The Single Open Conductor options appear twice with identical labels (one for the `OC-` codes and one for the `OC1-` codes).
- The map is a static image with no zoom or hover values.
- No internet access or external services are needed.

## Related Models

- [phaseBalance](Models-~-phaseBalance.md): draws its feeder maps with this model's GridLAB-D power-flow and mapping code.
- [evInterconnection](Models-~-evInterconnection.md): calls this model's GridLAB-D power-flow and mapping code and its protective device table to show voltages, loading and device states before and after adding EV charging load.
- [derInterconnection](Models-~-derInterconnection.md): load-flow voltage and fault-current screening for a new DER, with faults (SLG-A, SLG-B, SLG-C, TLG) at its point of interconnection, solved in OpenDSS through the same converter.
- [smartSwitching](Models-~-smartSwitching.md): compares outage costs and SAIDI/SAIFI/MAIFI with and without an added recloser.
- [hostingCapacity](Models-~-hostingCapacity.md): OpenDSS-based voltage and thermal hosting capacity analysis.
- [solarEngineering](Models-~-solarEngineering.md): time-series GridLAB-D simulation with meter voltages and a voltage map.
