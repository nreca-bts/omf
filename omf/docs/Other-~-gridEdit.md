## Introduction

The GIS feeder editor shows a model's feeder on a map and lets you view and change its equipment in the browser. It works with GridLAB-D and OpenDSS feeders. On a model's page, click **Open Editor** next to the feeder to open the editor in a new tab.

![The GIS feeder editor with an overhead line's properties open over a satellite map](images/mapEditor_overview.png)

The title bar names the feeder and its model, then gives the simulation engine in parentheses: the engine the model runs, such as (OpenDSS), or, for a model that does not name one, the feeder's format, such as (GridLAB-D feeder). When the model runs a different engine from the feeder's format, the label says that the model converts the feeder, or warns that the feeder is in another format. On the right are **Help**, which opens this guide, and the **Edit** and **File** menus. Only the model's owner and the admin see the **File** menu.

Each node sits at the `latitude` and `longitude` stored in the feeder. A feeder without coordinates is laid out around a point in eastern Kansas. Coordinates that are not latitude and longitude, such as state plane coordinates, are converted and moved to that point, and nodes without coordinates in an otherwise mapped feeder are placed near the others. When you can see the **File** menu, the editor saves the feeder as soon as it opens, which stores these coordinates.

## The map

- Drag the map to pan. Scroll, double-click or use the **+** and **−** buttons to zoom.
- The layers box switches the background between **Satellite**, **Streets**, **Topo** and **Blank**. Its **Display full circuit** and **Highlight search results** buttons turn search highlighting off and on, and it lists the GeoJSON layers you add, each with a check box.
- When a map includes result CSVs, use **Result overlay** in the layers box to choose a column and file. Hover over a colored node or line for its exact value. Choose **Off** to restore the normal colors and remove the legend. Switching overlays does not change the saved default. You can also load results with **Edit > Color circuit...**. Objects that undo, redo or **Add new objects** draw while an overlay is on are drawn in it too: in their result color, or gray when the file has no value for them.
- The grouping button above the crosshair groups nearby nodes into numbered circles. See [Grouping nodes](#grouping-nodes).
- The crosshair button zooms to the whole circuit.
- The **↶** and **↷** buttons under it undo and redo edits. See [Undoing changes](#undoing-changes).
- The ruler button measures distances in meters: click points on the map, then double-click or press Escape to end the path. Click the button again to turn the ruler off.
- The magnifier button finds a place or address with OpenStreetMap and zooms to it.

Nodes are gray circles, except loads (blue), capacitors (purple) and generators (red). Lines are black, except transformers (orange), regulators (red) and underground lines (gray). A dotted line joins a child object, one with a `parent` property, to its parent.

### Grouping nodes

Large circuits draw faster when nearby nodes are grouped. Each time the editor opens, grouping is on for a circuit with more than 5,000 nodes and off for a smaller one. A map that opens colored by results opens with grouping off at any size, so that every node shows its result color. That includes the result maps on model pages that open colored, such as the voltageDrop voltage map, and any circuit with a Color circuit file set to **Apply column color on page load**. On a large circuit such a map redraws more slowly when you zoom. Click the grouping button to turn it on or off. Its border is green while grouping is on. The choice lasts until the page reloads.

While grouping is on, a numbered circle stands for the nodes near it, and lines are drawn as usual. Click a circle to zoom in on its nodes. Zoomed in as far as the pin zooms, every node is drawn on its own, so you can click, drag and edit it.

- The pin in the search results zooms to a node and opens its properties, even when the node was inside a group.
- Traces and selections are drawn over the map, so their blue circles show where their nodes are grouped.
- Search highlights show only on nodes drawn on their own. Zoom in to see the rest.
- Undo, redo and new objects work as usual. A node that is added or put back joins the groups.
- While a result overlay is on, a numbered circle is filled with the result color of its nodes when they all share one, gray when none of them is in the result file, and white when their colors differ (with a dashed ring). It never uses the green, yellow and orange of a normal group, which are not result colors. Zoom in or turn grouping off to see each node's color.

## Viewing and editing properties

Click a node or line to open its properties.

![Properties of a triplex node, with buttons to delete and add properties, zoom to the node and delete it](images/mapEditor_properties.png)

The table shows the object's ID (its key in the feeder) and type, then a node's latitude and longitude, then each property in a text box. Type a new value and press Enter, or click elsewhere, to apply it. The editor refuses an empty `name` or one that another object already has, a `from`, `to` or `parent` value that does not name another node or line, a line whose `from` and `to` are the same, and a `latitude` or `longitude` that is not a number.

- The trash can beside a property deletes that property. `name`, `from`, `to`, `parent`, `latitude` and `longitude` cannot be deleted.
- The green **+** adds a property: type its name, press Enter, then type its value.
- The pin zooms the map to the object.
- The trash can at the bottom right deletes the object. Deleting a node also deletes the lines connected to it and its child objects. Deleting a line leaves its end nodes in place.

To move a node, drag it or type a new latitude or longitude. Its lines follow it.

Edits stay in the browser until you click **File > Save**.

## Undoing changes

**↶** (Undo) and **↷** (Redo) step back and forward through your edits:

- adding or deleting objects;
- moving or dragging a node;
- editing, adding or deleting a property;
- connecting a line or child to another object by changing `from`, `to` or `parent`;
- bulk edits.

Each drag, property change and bulk edit is one step. Hover over a button to see which edit it will undo or redo.

The keyboard shortcuts are:

- Ctrl+Z (Cmd+Z on a Mac) to undo;
- Ctrl+Shift+Z, Cmd+Shift+Z or Ctrl+Y to redo.

While you type in a text box, these keys undo your typing instead.

Undo puts objects back exactly as they were, with the same IDs, names and connections. When you undo deleting a node, the lines and children deleted with it come back too.

A new edit after an undo removes the steps you could have redone. The editor keeps the last 100 steps, or fewer after very large bulk edits. The history is lost when the page reloads, and the editor reloads after server operations such as loading or converting a feeder.

Undo does not cover attachments: the files and layers changed through **Edit > Attachments...**, **Edit > Color circuit...** and **Edit > Add GeoJSON data...**.

Undo and redo change only the circuit in your browser. Click **File > Save** to save the result, as with any other edit.

## Tracing and editing several objects

Click a node or line and choose **Upstream** or **Downstream**. The map traces the connections in cyan, including the starting object. Downstream follows `from` to `to` and parent to child. Upstream goes the other way. The selection panel counts each object once, even in a loop. **Zoom** fits the selection on the map and **Clear** removes the highlight.

**Stop at open devices**, under the trace buttons, is checked by default. A trace then stops at each open switching device: the device and anything attached to it are part of the trace, but the trace does not go past it. Those devices are drawn in red and named in the selection panel. A trace that starts on an open device stops there. Uncheck the box to follow the recorded connections through open devices instead. Your browser remembers the choice.

A device counts as open when:

- GridLAB-D: a `switch`, `fuse`, `recloser` or `sectionalizer` has `status` `OPEN`, or is open on every phase in its `phases`. A switch, recloser or sectionalizer in `BANKED` mode, the default, opens all its phases when more than half of its `phase_A_state` to `phase_C_state` values are `OPEN`. In `INDIVIDUAL` mode, and on a fuse, a phase is open when its `phase_X_state` is `OPEN` or its `phase_X_status` is `BLOWN`. This is the rule the GridLAB-D to OpenDSS converter uses, and GridLAB-D 4.0 gave the same result in our checks.
- OpenDSS: a line or other element is out of service, is opened by an `open` command on all its conductors that no later `close` command undoes, or is held open by a `SwtControl`: by its `state`, including a state set by a later edit, or, when it has no state, by a `normal` or `action` of open. An element is out of service when its `enabled` setting is no, or when a later `disable`, `edit <element> enabled=no` or `<element>.enabled=no` command says so and no `enable` or `enabled=yes` command follows. Commands count in the order the feeder lists them.

A trace shows the switch states saved in the feeder. It does not run a power flow, so it cannot prove that equipment is energized. It does not follow single phases: a device that is still closed on one phase does not stop it. It ignores the state of OpenDSS `Fuse`, `Recloser` and `Relay` controls, later edits of a `SwtControl`'s `normal` or `action`, other GridLAB-D link types, and players, schedules or protection that operate switches during a simulation.

Use **± Select** in an object's properties to add it to the selection or remove it. In **Edit > Search objects...**, **Select results** replaces the selection with the matching nodes and lines. Configuration objects and the dotted links between parents and children are excluded from bulk edits.

For example, search for `overhead_line`, select the results, choose `length`, enter a number and check the count on **Apply** before clicking it. The editor offers supported numeric fields only when every selected object has the same type and units and the field already holds a plain number on every object. It skips formulas and values with unit suffixes.

Each bulk change is one step that **↶** (Undo) or Ctrl+Z reverses, restoring each object's old value. Moving, renaming, rewiring, adding or deleting equipment clears the selection. Use **File > Save** to keep the edits.

## Searching

**Edit > Search objects...** opens a search panel at the left of the map.

![A search for underground lines, with the results listed in the panel and highlighted on the map](images/mapEditor_search.png)

A search condition has a property: **&lt;All Fields&gt;**, **ID** or any property in the circuit, such as `object` or `phases`; an operator: `=`, `!=`, `contains`, `! contains`, `exists`, `! exists`, `<`, `<=`, `>` or `>=`; and a value. **&lt;All Fields&gt;** offers only `contains` and `! contains`, and `exists` and `! exists` take no value. Text comparisons ignore case. The green **+** adds another condition, joined with **and** or **or**, and the trash can beside a condition removes it. **Search** runs the search and **Clear** starts over.

The results are counted and listed under **Configuration objects**, **Nodes** and **Lines**. Expand a result to see its properties, with the same buttons as on the map. Configuration objects, such as line and transformer configurations, are not drawn on the map, so this panel is where you view and edit them.

To mark the results on the map, choose **Highlight search results** in the layers box: matching lines turn green and matching nodes get a green outline. **Display full circuit** removes the highlight. The **×** at the top right closes the panel.

## Adding objects

**Edit > Add new objects** opens a panel of components to add, grouped into configuration objects, nodes and lines: GridLAB-D components for a GridLAB-D feeder and OpenDSS components for an OpenDSS feeder. The search controls at the top filter the list.

![The Add New Objects panel with a triplex meter component open](images/mapEditor_addObjects.png)

Expand a component, change its properties if needed, then use its button:

- **Add a node**: click the button, then click the map where the node goes. A child object attaches to the object named in `parent` or, if that name is not valid, to the nearest node that has no parent.
- **Add a line**: click the button, then click the map. The line runs between the objects named in `from` and `to` or, if those names are not valid, between the two nodes without a parent that are nearest the click.
- **Add a config object**: the configuration object is added at once.

The new object takes the component's name, with `_` and its ID added when another object already has that name.

## Saving and downloading

**File > Save** writes the feeder to the model. To use your changes, go back to the model's page and run the model again.

**Edit > Download data...** includes unsaved edits and leaves the saved feeder unchanged.

- **Download GeoJSON** saves `geojson.json`. Check **Include color CSV values in GeoJSON** to add values from your Color circuit files to the objects' properties.
- If you can edit the feeder online, choose **Download GLM ZIP** for a GridLAB-D feeder or **Download DSS ZIP** for an OpenDSS feeder. Extract `feeder.zip` before opening the circuit so its simulation files stay together. The export uses the feeder's own format, even when the model runs a different solver.

## Edit menu

![The Edit menu](images/mapEditor_editMenu.png)

Besides **Search objects...**, **Add new objects** and **Download data...**, the **Edit** menu has these tools:

- **Add AMI profiles...**: see [AMI load modeling](#ami-load-modeling).
- **Anonymization...** saves your edits, then rewrites the feeder to hide identifying details with the options you choose:
    - **Names and Labels**: **Pseudonymize** replaces each name with the object's type and a random number; **Randomize** replaces it with a random number.
    - **Locations**: **Randomize** gives every object random coordinates; **Force layout** lays the circuit out again, with a scale factor from 0.001 (street density) to 1 (state density); **Translate** moves the circuit's center to a new latitude and longitude, shifts it right and up by a number of meters, and rotates it counterclockwise by a number of degrees.
    - **Electrical properties**:
        - **Modify conductor length and cable size** sets the length of each overhead, underground and triplex line, and the size of its conductors, to random values of up to twice the original, then recomputes the conductors' resistance, so line impedances change.
        - **Smooth AMI Loadshapes** replaces evenly spaced readings in each AMI or substation SCADA player with their hourly averages. It averages real and reactive power separately and keeps repeated hours with different time zones distinct. The feeder needs at least one such player with valid readings. If a player cannot be read, the feeder stays unchanged.
        - **Shuffle loads and generators** swaps the parents of about the given percentage of houses and of ZIP loads, and the `from` ends of triplex lines, among objects of the same type. It moves no `load` objects or generators, so a feeder without houses, ZIP loads or triplex lines does not change.
        - **Add Noise** applies **Modify conductor length and cable size**, then changes each object's `latitude` and `longitude`, and any `climate` or `ambient_temperature` value, by a random amount of up to the given percentage of the value. Even 1% moves objects tens of kilometers.
- **Attachments...** shows each file stored with the feeder, such as `schedules.glm`, weather files, players and color files, in a box you can edit. **Save** applies your edits, which **File > Save** then stores; **Reset to last save** puts back the text as it was at the last **Save**.
- **Climate...** adds weather to a GridLAB-D feeder. **USCRN import** downloads a year of data, from 2006 to 2019, from a U.S. Climate Reference Network station. **tmy import** attaches the typical-year weather file of the OMF climate location nearest a ZIP code in its state, with a `climate` object that reads it.
- **SCADA loadshapes...**: see [SCADA loadshapes](#scada-loadshapes).
- **Color circuit...** colors nodes and lines from a CSV file whose first row holds column names and whose first column holds node and line names. After you add the file, choose a column and click **Color**: nodes and lines named in the file take colors from a legend, a color scale when the column has more than 20 different values and one color per value otherwise, and the rest of the circuit turns gray. **Apply column color on page load** colors the map whenever the editor opens, and **Reset colors** restores the normal colors.
- **Add GeoJSON data...** adds a file holding a GeoJSON feature collection, such as service territory boundaries, as a layer you can turn on and off in the layers box. **Show GeoJSON on page load** shows it whenever the editor opens.

Color files and GeoJSON layers are stored with the feeder when you save it. Anonymization, AMI profiles, Climate and SCADA loadshapes run on the server, show a message while they work and reload the page when they finish. AMI profiles, Climate and SCADA loadshapes change the saved feeder, so save your edits before you use them.

## File menu

![The File menu](images/mapEditor_fileMenu.png)

- **Save** writes the feeder to the model.
- **Rename...** saves your edits and gives the feeder a new name.
- **Load from model...** replaces the feeder's contents with a copy of a public feeder or of a feeder from one of your models. The feeder keeps its name.
- **New blank feeder...** replaces the feeder with a small GridLAB-D starter circuit, with a regulator, two transformers and one house, under a new name.
- **SMART-DS, GeoJSON or CIM...** imports [an OpenDSS snapshot](#importing-distribution-feeders) from a ZIP, GeoJSON or RDF/XML file. The dialog includes example files for GeoJSON and CIM.
- **Windmil conversion...**, **GridLAB-D conversion...**, **CYMDIST conversion...** and **OpenDSS conversion...** convert a Milsoft WindMil export (a `.std` data file and a `.seq` equipment file), a GridLAB-D `.glm` file, a CYME `.mdb` database or an OpenDSS `.dss` file into a feeder with the name you give, which replaces the model's feeder. A circuit without coordinates is laid out automatically. See [WindMil data import](Other-~-Windmil-Data-Import.md) and [OpenDSS syntax requirements](Other-~-OpenDSS-Syntax-Requirements.md).

GridLAB-D runs a `.glm` file as a program, so the GridLAB-D conversion, and every model that runs GridLAB-D, refuses a feeder with statements that OMF does not write. Besides objects, schedules and the clock, OMF writes only `module` for the simulation modules its models use, `class` blocks that only declare properties, `#set` and `#define` of simulation settings such as `minimum_timestep`, and `#include` of a `.glm` file named without a folder, such as a `schedules.glm` attachment. A `module` block may change only the module's simulation settings, such as `solver_method` or `NR_iteration_limit`, and not a setting that names a solver library, function or program, such as `lu_solver`. Property values may not hold line breaks, backslashes, `$` or backticks, and may hold `;`, `{` and `}` only inside double quotes. GridLAB-D reads a very long line in pieces, so a line of the `.glm` file longer than 10,000 bytes may not hold `#` or `//`. An included `.glm` file may hold only what OMF itself would write, with no quotes outside `#include`, and its lines must end with a plain or Windows line end, not another control character. Tape objects may only write and read plain files: the `mode` of a recorder, player, shaper, histogram or multi_recorder may only be `file`, and a collector's or multi_recorder's file name may start only with the `file:` type. A property whose name contains `file`, `path`, `dir` or `folder`, such as a recorder's `file` or a climate object's `tmyfile`, the `summary`, `demand_profile` and `power_curve_csv` properties, and the `savefile` setting may not use an absolute path, a `~` home path, a `..` folder or a `?`; other properties are not checked as file names. The model's folder may not hold a file that GridLAB-D reads on its own, such as a `gridlabd.conf`, a `.so` library or a `tzinfo.txt`. A model run reports the object and property it refused; the conversion reports that the file is incorrectly formatted.

Load from model, New blank feeder and the conversions delete or overwrite the current feeder, and unsaved edits are lost. They run on the server and reload the page with the new feeder when they finish. A new feeder name may hold letters, digits, underscores and single hyphens and spaces; spaces become underscores. Rename and the conversions refuse a name the model already uses.

## Importing distribution feeders

Try a public feeder in **voltageDrop** with **Open Editor > File > Load from model...**. Choose **SMART-DS P5R 10 Bus** for a small rural network or **SMART-DS P1U 84 Bus** for an urban feeder. The examples include transformers, customer loads and solar generation. Both are static snapshots. Each feeder's `SMART-DS.txt` attachment includes the original data source, changes and license.

To use your own file, open **File > SMART-DS, GeoJSON or CIM...**, give the feeder a new name beginning with a letter or digit and choose **Import**. **A successful import replaces the current feeder.** Duplicate the model first if you need both versions. The map reloads after conversion. Run the model to calculate results. The importer reads UTF-8 data up to 16 MiB and never runs uploaded commands.

### SMART-DS ZIP

Download one feeder from the [OEDI SMART-DS dataset](https://data.openei.org/submissions/2981). Prefer a peak planning scenario. In the [OpenDSS directory](https://github.com/openEDI/documentation/blob/891a5081942955e5426d0548ef2e87acf7072ace/SMART-DS/Readme.md#opendss), find the individual feeder under its substation. Zip that feeder directory with its one `Master.dss`, all redirected equipment files and the `Buscoords` file. Preserve the relative paths. Omit separate annual profile CSVs. The ZIP must contain at most 1,024 entries and 64 MiB of uncompressed data.

The importer reads equipment declarations, winding settings, switch operations, voltage bases and bus coordinates. It uses the declared kW or kVA ratings and drops time profiles, monitors, energy meters, solve settings and reports. In a time-series scenario, individual load maxima can overstate simultaneous demand. Use static equipment with named properties and inline values. External files referenced by an equipment property, custom libraries, scripts and unsupported commands are rejected. Lines and transformer windings need explicit terminal buses.

### GeoJSON and distribution CIM

Both formats can describe unbalanced feeders with several voltage levels. They can include single-, two- and three-phase lines and loads, and transformers between voltage levels. Use one three-phase source and distinct bus names. Equipment names may contain letters, digits, underscores and hyphens. Names are case-insensitive. The map draws straight links between terminal buses.

The importer checks the whole file before it creates a feeder, and the dialog shows the first problem it finds:

| Problem | Example message |
| --- | --- |
| Unknown phases | `Line "farm_lateral" has unknown phases "ABD". Give phases as the letters A, B and C, such as "ABC", "AC" or "B".` |
| A phase that is not supplied | `Load "barn_lights" uses phase A at bus "barn", but phase A does not reach that bus from the source.` |
| Voltage mismatch across a line or switch | `Voltage mismatch across Switch "orchard_cutout": bus "orchard_tap" is 12.47 kV and bus "orchard" is 0.48 kV. Lines and switches cannot change voltage; use a transformer between voltage levels.` |
| Voltage mismatch at a bus | `Voltage mismatch at bus "barn": Transformer "barn_xfmr" is 0.24 kV but Bus "barn" is 0.208 kV. Connect different voltages through a transformer.` |
| Dangling transformer | `Transformer "plant_xfmr" is dangling: connect each end to a defined bus.` A transformer is also dangling when an end has no terminal or when neither side has a path to the source. |

#### GeoJSON

For a GeoJSON `.geojson` FeatureCollection, give each feature a `name` and `object` in its properties. Coordinates are WGS84 longitude and latitude in decimal degrees. The dialog has two GeoJSON examples. The first supplies 150 kW and 30 kvar through one line. The second is a 12.47 kV feeder with a phase B lateral, a two-phase A-C lateral with a cutout, a delta-wye transformer to a 480 V plant and a single-phase transformer to a 208 V barn.

| Object | Geometry | Properties |
| --- | --- | --- |
| `source` | Point | `kv` is the line-to-line source voltage in kV. The point also defines the supply bus. The source supplies phases A, B and C. |
| `bus` | Point | Optional `kv` gives the bus's nominal voltage. |
| `line` | LineString | `r_ohm` and `x_ohm` are the total positive-sequence ohms. Optional `r0_ohm` and `x0_ohm` are the total zero-sequence ohms. Without them, each phase conductor has impedance `r_ohm` + j`x_ohm` and no coupling to the other phases. Optional `phases` and `kv`. |
| `switch` | LineString | A boolean `open`. Optional `phases` and `kv`. |
| `transformer` | LineString | `kv_from` and `kv_to` give the nominal voltage of the from and to buses. `kva` is the rating. `r_pct` is the total winding resistance and `x_pct` the leakage reactance, both in percent on `kva`. Optional `phases`, and `conn_from` and `conn_to` as `wye` (the default) or `delta`. |
| `load` | Point | `bus`, `kw` and `kvar` give the connection and total demand. Optional `phases`, `conn` as `wye` (the default) or `delta`, and `kv`. |

- `phases` is a string of the letters A, B and C, such as `"ABC"`, `"AC"` or `"B"`. A trailing `N` for the neutral is allowed. A missing `phases`, or the number 3, means ABC, so earlier balanced files import unchanged.
- Every phase that equipment uses must reach its buses from the source through lines, switches and transformers that carry that phase.
- Lines, switches and transformers take their terminals from the `from` and `to` bus names. Without them, the first and last coordinates must match unique bus or source points.
- Every `kv` value is the nominal line-to-line kV of the bus's voltage level, even at a bus with one or two phases. Buses joined by lines and switches form one level. The source and each transformer end set the kV of their level. Use `kv` on a bus, line or load to check a level or to give a level its voltage.
- A wye load on one phase is connected from that phase to neutral, at `kv` divided by the square root of 3. A wye load on two or three phases is split evenly between its phases. A delta load needs two phases, connected across them, or three phases.
- A transformer with phases ABC is a three-phase transformer, wye or delta on each side. With one phase letter it is a single-phase transformer from that phase to neutral on both sides. With two letters it is connected across those two phases. `phases` applies to both sides. Each winding gets half of `r_pct`. Wye windings are grounded.
- GeoJSON has no center-tapped transformers, capacitors or regulators. Use CIM for these.

#### Distribution CIM

For CIM, supply a single RDF/XML document (`.xml` or `.rdf`) with the equipment and its terminals. The importer reads distribution CIM100 files, such as those from CIMHub or the OpenDSS `export cim100` command, and the earlier single-voltage profile used by the CIM example. Each `Terminal` links a conducting equipment ID to a `ConnectivityNode` or `TopologicalNode`. Use terminal sequence numbers to specify line direction. Optional `Location` and `PositionPoint` records place the equipment on the map. The importer uses WGS84 positions as given. Positions in any other coordinate system, such as the local bus coordinates in an OpenDSS export, keep the feeder's shape but move it to a default location.

| Equipment | CIM records read |
| --- | --- |
| Source | `EnergySource` or `ExternalNetworkInjection`, three-phase, with `nominalVoltage` or a `BaseVoltage`. Optional `voltageMagnitude`, `voltageAngle` and Thevenin `r`, `x`, `r0` and `x0` in ohms. |
| Lines | `ACLineSegment` with `ACLineSegmentPhase` records for one-, two- and three-phase segments, using phases A, B, C, N, s1 and s2. Each segment needs a `PerLengthPhaseImpedance` with `PhaseImpedanceData`, a `PerLengthSequenceImpedance`, or total `r` and `x` (with optional `r0`, `x0`, `bch` and `b0ch`). |
| Switches | `Switch`, `Breaker`, `LoadBreakSwitch`, `Disconnector`, `Fuse`, `Recloser`, `Sectionaliser` or `Jumper` with `open` or `normalOpen`, and optional `SwitchPhase` records. |
| Loads | `EnergyConsumer`, `ConformLoad` or `NonConformLoad` with total `p` and `q`, or one `EnergyConsumerPhase` per phase. A delta load phase with one letter connects that phase to the next: A is A-B, B is B-C and C is C-A. A `LoadResponseCharacteristic` sets constant power, current or impedance, a ZIP mix, or voltage exponents for real and reactive power (the OpenDSS exponential load model, model 4). |
| Capacitors | `LinearShuntCompensator` with `nomU`, `bPerSection`, `maximumSections` and `sections`, and optional `LinearShuntCompensatorPhase` records for single-phase or per-phase banks. |
| Transformers | `PowerTransformer` with `PowerTransformerEnd` records (`ratedU`, `ratedS`, `r`, `connectionKind`, `TransformerMeshImpedance` and `TransformerCoreAdmittance`), or with `TransformerTank` records. A tank's `TransformerTankEnd` records give each end's phases, and its `TransformerTankInfo` gives the `TransformerEndInfo`, `ShortCircuitTest` and `NoLoadTest` data. Ends may be at different voltage levels. A single-phase tank whose second and third ends share a bus, with phases s1 and s2, is a center-tapped 120/240 V transformer. |
| Regulators | `RatioTapChanger` on a transformer end, at its present `step`. An enabled voltage-mode `TapChangerControl` becomes an OpenDSS regulator control with its target voltage, band, PT ratio, CT rating, line drop compensation and delays. A `targetValue` above 300 V is read as the primary voltage, phase to neutral or, on a three-phase end, line to line, and is converted to the PT secondary base with `ptRatio`. A smaller one is already on that base, usually 120 V. Without a control, the tap is fixed. |
| Voltage levels | `BaseVoltage` on equipment and transformer ends gives the nominal voltage of each bus. |

CIM100 distribution files are in volts, watts, ohms and siemens, with per-length impedances per metre. Files with a CGMES `FullModel` header, and files with no voltage of 1,000 or more, are read in kV, MW and MVAr, like the CIM example. A volt-based file that holds only a low-voltage network is therefore misread. In kV-based files, lines need total `r` and `x`. Shunt susceptance is converted to capacitance at 60 Hz.

The importer has these limits:

- Wye windings and wye loads are solidly grounded. Grounding impedances are ignored.
- Transformer phase shifts other than 0 or 30 degrees (clock numbers 0, 1 and 11) are rejected.
- Capacitor controls are not read, so capacitors are fixed. Delta capacitor banks given phase by phase are rejected.
- Lines described only by wire and spacing catalogs are rejected. Time series are not read.
- Distributed energy resources, such as solar, batteries and generators, and any other conducting equipment are rejected. The message names the class.

For multi-profile CGMES transmission networks, use the [transmission model](Models-~-transmission.md).

## AMI load modeling

**Edit > Add AMI profiles...** attaches measured load profiles from advanced metering infrastructure (AMI) to the loads of a GridLAB-D feeder. Choose a CSV file and click **Import**. For each meter in the file:

- a `load` with the same name gets a GridLAB-D player that sets its `constant_power_A`, `constant_power_B` or `constant_power_C` from the rows for that phase;
- a `triplex_node` or `triplex_load` receives the total measured split-phase service power across the 240 V connection. The measurement replaces the modeled load on both legs.

Unmatched meter names are ignored. On a polyphase load, phases absent from the file retain their original load. The players appear on the map as child objects of their loads, and their data is stored with the feeder as attachments. The model's simulation start date should fall within the file's dates.

The file has a header row and these columns, separated by commas:

| Column | Contents |
|---|---|
| `meterName` | The `name` of a `load`, `triplex_load` or `triplex_node` in the feeder |
| `phase` | `A`, `B` or `C` for a load; `S` for a triplex node |
| `readDateTime` | Time of the reading, as `YYYY-MM-DD HH:MM:SS` followed by a time zone, such as `2001-01-01 00:00:00 EST` |
| `wh` | Real energy in the interval, in watt-hours |
| `var` | Reactive energy in the interval, in var-hours |

Each timestamp marks the start of an interval. The importer divides watt-hours and var-hours by the hours until the next reading for the same meter and phase. For example, 250 Wh and 75 varh over 15 minutes give 1,000 W and 300 var. The final reading uses the preceding interval length. A meter phase with a single reading uses one hour. If two rows have the same meter, phase and instant, the last entry supplies that interval. An example, with rows from the test file `omf/static/examples/ami/ieee-13-meter-readings-2001.csv`, a day of hourly readings for ten meters on the IEEE 13 node feeder:

```
meterName,phase,readDateTime,wh,var
trip,S,2001-01-01 00:00:00 EST,1000,90
trip,S,2001-01-01 01:00:00 EST,1169,83
645,B,2001-01-01 00:00:00 EST,201507,135599
645,B,2001-01-01 01:00:00 EST,202036,107395
```

## SCADA loadshapes

**Edit > SCADA loadshapes...** calibrates the loads of a GridLAB-D feeder to measured substation power. Choose a CSV file and click **Import**. On the server, the editor:

1. turns each load, and each triplex node that carries load, into a ZIP load whose power is its original power times each reading divided by the largest reading;
2. runs GridLAB-D over the period of the file and compares the substation power with the readings, then scales the loads and runs again, up to five runs in all, until the total energy is within 5%;
3. on convergence, replaces the feeder with the calibrated one and keeps a copy in the model's folder as `<feeder name>.omd.backup`. If the energy error remains above 5%, the editor reports it and retains the original feeder.

Supply a comma- or tab-separated file with a header row, one `timestamp` in `MM/DD/YYYY HH:MM:SS` format per minute or per hour, and a `power` column with substation real power in kW. Use the local time of the feeder clock. The first five readings allow the simulation to settle. Other columns are ignored. The model's simulation start date should fall within the file's dates. The first rows of the test file `omf/static/examples/scada/frank-power-2011.csv`, a year of hourly readings:

```
timestamp,power
01/01/2011 00:00:00,2409.12
01/01/2011 01:00:00,2409.12
01/01/2011 02:00:00,2397.6
```
