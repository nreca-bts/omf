## Introduction

This model is experimental and is hidden from the OMF's New Model menu.

The flisr model simulates fault location, isolation and service restoration (FLISR) for one faulted line on a distribution feeder. Given the faulted line and a list of normally-open tie lines, it decides which switching devices to open to cut the fault off from every power source. It then decides which tie lines to close to re-energize the healthy sections that lost power. It reports the final state of each device in a table and on a map.

The switching decisions are made by a rule-based graph search over the feeder's connectivity, written in Python. No electrical limits are checked. After the switching is chosen, the model runs a GridLAB-D power flow on the resulting circuit, but its results are not shown or used. The same `flisr()` function is used by the [outageCost](Models-~-outageCost.md) model to compute FLISR-adjusted reliability indices.

## Walkthrough

### Running the example

Because the model is hidden, it does not appear in the New Model menu. A logged-in user can still create it with a POST request to `/newModel/flisr/<model name>`. The request must come from the OMF site in the same browser session and carry its CSRF token. The simplest way is to open the OMF home page, run `createModelName('flisr')` in the browser's JavaScript console, and enter a model name. This is the same function the New Model menu uses, and it opens the new model page.

The defaults are:

- **Feeder:** `omf/static/publicFeeders/Olin Barre Fault Test 2.omd`. It has 16 reclosers, 330 overhead lines, 93 underground lines and one swing bus (`BURLINGTON`).
- **Faulted line:** the overhead line `19186`.
- **Tie lines:** `omf/static/testFiles/testOlinBarreFault.csv`, which lists 16 normally-open ties named `tie1` to `tie16`.

Click **Run Model**. In a recent default run (about 11 seconds), the model:

- opened 12 reclosers;
- closed 11 ties (`tie1`, `tie2`, `tie4`, `tie6` to `tie13`);
- left 5 ties open (`tie3`, `tie5`, `tie14`, `tie15`, `tie16`);
- left 4 reclosers closed.

### Inputs

All inputs are under **Model Specifications**.

| Input | Default | Units | Description |
|---|---|---|---|
| Feeder (Open Editor button; `feederName1`) | `Olin Barre Fault Test 2` | - | The feeder, edited in the OMF feeder editor. Devices that can be opened are `recloser` objects and line-type objects with a `switch` property starting with `y`. Power sources are objects with a `bustype` value, for example `SWING`. |
| Tie Data (.csv file) (`tieData`, file name in `tieFileName`) | `testOlinBarreFault.csv` | - | Normally-open tie lines that may be closed. Ties are tried in file order. See Input file formats. |
| Radial? (`radial`) | Yes (`True`) | - | Yes: open one device per source path and move on (a simplification for radial feeders). No: keep opening devices until each source can no longer reach the fault. |
| Show Leaflet Map? (`drawMap`) | Yes (`True`) | - | Yes: build the Restored System map. No: no map data is built. The on-page tooltip for this input repeats the Radial? tooltip. |
| Faulted Line (`faultedLine`) | `19186` | - | Exact name of the faulted line object in the feeder. Required. |
| Run Powerflow? (`runPowerflow`) | Yes (`True`) | - | Not used. The power flow always runs. See Assumptions and Limitations. |

### Input file formats

**Tie Data (.csv file).** Header `name,phases,from,to,object`, then one row per normally-open tie:

- `name`: tie name.
- `phases`: phases, for example `ABCN`.
- `from`, `to`: node names in the feeder.
- `object`: GridLAB-D object type for the tie when it is closed, for example `overhead_line`.

Example (first rows of `omf/static/testFiles/testOlinBarreFault.csv`):

```
name,phases,from,to,object
tie1,ABCN,nodeT6246302591020208,nodeT6246301683718573,overhead_line
tie2,ABCN,node2044520881,nodeT6246302228919964,overhead_line
tie3,ABCN,nodeT6246301555719583,nodeT6246301745119750,overhead_line
```

The file `omf/static/testFiles/flisr_test.csv` holds the same ties but has extra non-CSV lines at the top and bottom, so it is not a valid tie file.

### Outputs

**Switch Stats.** A table with columns Name, Status, From and To, listed in this order:

1. Ties the model closed (Closed).
2. Devices the model opened to isolate the fault (Open).
3. Ties left unused (Open).
4. Reclosers that remain in service (Closed).

**Restored System (Yellow Closed Ties, Cyan Open Reclosers, Red Fault, Orange Buses, Purple Unclosed Ties, Blue Closed Reclosers, Silver Powered Subtree).** A Leaflet map with OpenStreetMap tiles. It has content only when Show Leaflet Map? is Yes.

- Feeder lines are black and feeder nodes are small gray circles.
- Yellow lines are closed ties, cyan lines are opened devices, the red line is the faulted line, and purple lines are unused ties.
- Orange points are swing buses, and silver points are nodes that are energized after switching.
- Blue "closed recloser" lines are drawn with zero length, so they do not appear.
- Click a node or a highlighted line to see its name.
- The layout is schematic, not geographic. The feeder is drawn with a force-directed (Kamada-Kawai) layout, and that drawing is placed on the map tiles at an arbitrary location.

**Raw output files.** These include `switchStats.html`, `geoDict.js`, `geoJsonFeatures.js`, `geoJsonMap.html`, a copy of the tie CSV, and the GridLAB-D files from the power flow run.

## Methodology

The model builds an undirected graph from the feeder. Every line-type object becomes an edge between its `from` and `to` nodes. This includes overhead, underground and triplex lines, switches, reclosers, transformers, fuses, regulators, relays and links. Objects without `from` and `to` (such as meters attached only by name) are not part of the graph. The "fault node" is the `from` node of the faulted line.

1. **Isolate.** For each source (an object with a `bustype` value) that can still reach the fault node, find a path from the source to the fault. Walk back from the fault toward the source and open the first openable device on the path, which is the device nearest the fault.
   - With Radial? = Yes, the source is then considered isolated.
   - With Radial? = No, the search repeats until the source cannot reach the fault.
   - If no openable device is found on the path, the source is recorded as unsolvable. This is printed to the run log but not shown on the page.
2. **Find candidates.** Nodes reachable from a source are powered. Sources are objects with a `bustype` value or the object named `sourcebus`. All other nodes are unpowered. A tie is a candidate when one end is powered and the other is unpowered.
3. **Choose.** Take the first candidate in tie-file order.
4. **Restore.**
   - If the tie's unpowered end is still connected to the fault, open the device nearest the fault on that path, then close the tie. With Radial? = No, devices are opened until the connection is broken.
   - If no device can be opened, drop that candidate and try the next.
   - If the unpowered end is not connected to the fault, close the tie.
   - After a tie is closed, return to step 2. Stop when there are no candidates.
5. **Power flow.** Add a GridLAB-D powerflow module (forward-backward sweep) to the switched circuit and run GridLAB-D once.

## Assumptions and Limitations

- Topology only. No line capacity, voltage, load or protection coordination is checked when ties are closed. The power flow results are not read, so overloaded or low-voltage restorations are not detected.
- Tie selection is greedy: the first viable tie in file order is used. The model does not compare alternatives.
- Run Powerflow? has no effect. GridLAB-D is always run.
- The run does not check whether GridLAB-D succeeded. On the default feeder the GridLAB-D run fails, because the feeder includes a `schedules.glm` file that is not supplied. The model still finishes and shows the switching results.
- If the Faulted Line name does not match a line in the feeder exactly, no device is opened and no error is shown.
- Any object with a non-empty `bustype` counts as a source, not only swing buses.
- Fuses, and GridLAB-D `switch` objects without a `switch` property starting with `y`, are not treated as openable devices. They are still edges in the graph, so a path through them stays connected.
- Path searches take the first path found from each source. On meshed feeders the result depends on search order.
- Map defects:
  - The map does not use the feeder's real coordinates.
  - Map points for ties and devices are found by partial name matching, so a node whose name is contained in another node's name can be drawn in the wrong place.
  - With Show Leaflet Map? = No, the page still shows the Restored System heading, but the map script fails because there is no map data, so the map area is empty.
- The map needs internet access. Leaflet is loaded from unpkg.com, and map tiles from OpenStreetMap over plain http.
- The model's Help? link currently opens the documentation index rather than this page.

## Related Models

- [outageCost](Models-~-outageCost.md): applies this FLISR algorithm to every outage in a historical outage file to compute FLISR-adjusted SAIDI, SAIFI and MAIFI.
- [smartSwitching](Models-~-smartSwitching.md): estimates the reliability change from adding one recloser, using GridLAB-D fault simulation.
- [restoration](Models-~-restoration.md): experimental model that computes optimal switching, load and generator controls to restore power with networked microgrids.
- [faultAnalysis](Models-~-faultAnalysis.md): injects a fault and reports fault currents, voltages and protective device response.
