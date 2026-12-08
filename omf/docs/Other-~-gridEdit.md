## Introduction

The GIS feeder editor shows a model's feeder on a map and lets you view and change its equipment in the browser. It works with GridLAB-D and OpenDSS feeders. On a model's page, click **Open Editor** next to the feeder to open the editor in a new tab.

![The GIS feeder editor with an overhead line's properties open over a satellite map](images/mapEditor_overview.png)

The title bar names the feeder and its model, then gives the simulation engine in parentheses: the engine the model runs, such as (OpenDSS), or, for a model that does not name one, the feeder's format, such as (GridLAB-D feeder). When the model runs a different engine from the feeder's format, the label says that the model converts the feeder, or warns that the feeder is in another format. On the right are **Help**, which opens this guide, and the **Edit** and **File** menus. Only the model's owner and the admin see the **File** menu.

Each node sits at the `latitude` and `longitude` stored in the feeder. A feeder without coordinates is laid out around a point in eastern Kansas. Coordinates that are not latitude and longitude, such as state plane coordinates, are converted and moved to that point, and nodes without coordinates in an otherwise mapped feeder are placed near the others. When you can see the **File** menu, the editor saves the feeder as soon as it opens, which stores these coordinates.

## The map

- Drag the map to pan. Scroll, double-click or use the **+** and **−** buttons to zoom.
- The layers box switches the background between **Satellite**, **Streets**, **Topo** and **Blank**. Its **Display full circuit** and **Highlight search results** buttons turn search highlighting off and on, and it lists the GeoJSON layers you add, each with a check box.
- The crosshair button zooms to the whole circuit.
- The ruler button measures distances in meters: click points on the map, then double-click or press Escape to end the path. Click the button again to turn the ruler off.
- The magnifier button finds a place or address with OpenStreetMap and zooms to it.

Nodes are gray circles, except loads (blue), capacitors (purple) and generators (red). Lines are black, except transformers (orange), regulators (red) and underground lines (gray). A dotted line joins a child object, one with a `parent` property, to its parent.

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

**Edit > Download data...** downloads the feeder as you see it, unsaved edits included, as a GeoJSON file named `geojson.json`. Check **Add coloring CSVs properties to GeoJSON file** to add the values from your Color circuit files to the objects' properties.

## Edit menu

![The Edit menu](images/mapEditor_editMenu.png)

Besides **Search objects...**, **Add new objects** and **Download data...**, the **Edit** menu has these tools:

- **Add AMI profiles...**: see [AMI load modeling](#ami-load-modeling).
- **Anonymization...** saves your edits, then rewrites the feeder to hide identifying details with the options you choose:
    - **Names and Labels**: **Pseudonymize** replaces each name with the object's type and a random number; **Randomize** replaces it with a random number.
    - **Locations**: **Randomize** gives every object random coordinates; **Force layout** lays the circuit out again, with a scale factor from 0.001 (street density) to 1 (state density); **Translate** moves the circuit's center to a new latitude and longitude, shifts it right and up by a number of meters, and rotates it counterclockwise by a number of degrees.
    - **Electrical properties**:
        - **Modify conductor length and cable size** sets the length of each overhead, underground and triplex line, and the size of its conductors, to random values of up to twice the original, then recomputes the conductors' resistance, so line impedances change.
        - **Smooth AMI Loadshapes** keeps only the on-the-hour readings of the `subScadaCalibrated1.player` attachment, a substation load player that some calibrated feeders have. On a feeder without such readings, anonymization fails; see [Known problems](#known-problems).
        - **Shuffle loads and generators** swaps the parents of about the given percentage of houses and of ZIP loads, and the `from` ends of triplex lines, among objects of the same type. It moves no `load` objects or generators, so a feeder without houses, ZIP loads or triplex lines does not change.
        - **Add Noise** applies **Modify conductor length and cable size**, then changes each object's `latitude` and `longitude`, and any `climate` or `ambient_temperature` value, by a random amount of up to the given percentage of the value. Even 1% moves objects tens of kilometers.
- **Attachments...** shows each file stored with the feeder, such as `schedules.glm`, weather files, players and color files, in a box you can edit. **Save** applies your edits, which **File > Save** then stores; **Reset to last save** puts back the text as it was at the last **Save**.
- **Climate...** adds weather to a GridLAB-D feeder. **USCRN import** downloads a year of data, from 2006 to 2019, from a U.S. Climate Reference Network station. **tmy import** attaches the typical-year weather file of the OMF climate location nearest a ZIP code in its state, with a `climate` object that reads it.
- **SCADA loadshapes...**: see [SCADA loadshapes](#scada-loadshapes).
- **Color circuit...** colors nodes from a CSV file whose first row holds column names and whose first column holds node names. After you add the file, choose a column and click **Color**: nodes named in the file take colors from a legend, a color scale when the column has more than 20 different values and one color per value otherwise, and the rest of the circuit turns gray. **Apply column color on page load** colors the map whenever the editor opens, and **Reset colors** restores the normal colors.
- **Add GeoJSON data...** adds a file holding a GeoJSON feature collection, such as service territory boundaries, as a layer you can turn on and off in the layers box. **Show GeoJSON on page load** shows it whenever the editor opens.

Color files and GeoJSON layers are stored with the feeder when you save it. Anonymization, AMI profiles, Climate and SCADA loadshapes run on the server, show a message while they work and reload the page when they finish. AMI profiles, Climate and SCADA loadshapes change the saved feeder, so save your edits before you use them.

## File menu

![The File menu](images/mapEditor_fileMenu.png)

- **Save** writes the feeder to the model.
- **Rename...** saves your edits and gives the feeder a new name.
- **Load from model...** replaces the feeder's contents with a copy of a public feeder or of a feeder from one of your models. The feeder keeps its name.
- **New blank feeder...** replaces the feeder with a small GridLAB-D starter circuit, with a regulator, two transformers and one house, under a new name.
- **Windmil conversion...**, **GridLAB-D conversion...**, **CYMDIST conversion...** and **OpenDSS conversion...** convert a Milsoft WindMil export (a `.std` data file and a `.seq` equipment file), a GridLAB-D `.glm` file, a CYME `.mdb` database or an OpenDSS `.dss` file into a feeder with the name you give, which replaces the model's feeder. A circuit without coordinates is laid out automatically. See [WindMil data import](Other-~-Windmil-Data-Import.md) and [OpenDSS syntax requirements](Other-~-OpenDSS-Syntax-Requirements.md).

Load from model, New blank feeder and the conversions delete or overwrite the current feeder, and unsaved edits are lost. They run on the server and reload the page with the new feeder when they finish. A new feeder name may hold letters, digits, underscores and single hyphens and spaces; spaces become underscores. Rename and the conversions refuse a name the model already uses.

## AMI load modeling

**Edit > Add AMI profiles...** attaches measured load profiles from advanced metering infrastructure (AMI) to the loads of a GridLAB-D feeder. Choose a CSV file and click **Import**. For each meter in the file:

- a `load` with the same name gets a GridLAB-D player that sets its `constant_power_A`, `constant_power_B` or `constant_power_C` from the rows for that phase;
- a `triplex_node` with the same name gets a player that sets its `power_12` from the rows with phase `S`.

Rows whose name matches no load or triplex node are ignored. The players appear on the map as child objects of their loads, and their data is stored with the feeder as attachments. The model's simulation start date should fall within the file's dates.

The file has a header row and these columns, separated by commas:

| Column | Contents |
|---|---|
| `meterName` | The `name` of a `load` or `triplex_node` in the feeder |
| `phase` | `A`, `B` or `C` for a load; `S` for a triplex node |
| `readDateTime` | Time of the reading, as `YYYY-MM-DD HH:MM:SS` followed by a time zone, such as `2001-01-01 00:00:00 EST` |
| `wh` | Real energy in the interval, in watt-hours |
| `var` | Reactive energy in the interval, in var-hours |

Each row becomes the player entry `readDateTime,wh+varj`, which GridLAB-D reads as power, so hourly readings act as the average power in each hour. Keep each meter's rows in time order. An example, with rows from the test file `Input - AMI measurements 13 node.csv` in `omf/static/testFiles`, a day of hourly readings for ten meters on the IEEE 13 node feeder:

```
meterName,phase,readDateTime,wh,var
trip,S,2001-01-01 00:00:00 EST,1000,90
trip,S,2001-01-01 01:00:00 EST,1169,83
645,B,2001-01-01 00:00:00 EST,201507,135599
645,B,2001-01-01 01:00:00 EST,202036,107395
```

GridLAB-D cannot open the players this tool adds at present; see [Known problems](#known-problems).

## SCADA loadshapes

**Edit > SCADA loadshapes...** calibrates the loads of a GridLAB-D feeder to measured substation power. Choose a CSV file and click **Import**. On the server, the editor:

1. turns each load, and each triplex node that carries load, into a ZIP load whose power is its original power times each reading divided by the largest reading;
2. runs GridLAB-D over the period of the file and compares the substation power with the readings, then scales the loads and runs again, up to five runs in all, until the total energy is within 5%;
3. replaces the feeder with the calibrated one, and keeps the old feeder in the model's folder as `<feeder name>.omd.backup`.

The file has a header row, a `timestamp` column in `MM/DD/YYYY HH:MM:SS` format with one row per hour, and a `power` column with the substation's real power in kW. Other columns are ignored. The model's simulation start date should fall within the file's dates. The first rows of the test file `FrankScadaValidCSV.csv` in `omf/static/testFiles`, a year of hourly readings:

```
timestamp,power
01/01/2011 00:00:00,2409.12
01/01/2011 01:00:00,2409.12
01/01/2011 02:00:00,2397.6
```

This tool does not work at present; see [Known problems](#known-problems).

## Known problems

- **Add AMI profiles** adds players that GridLAB-D cannot open. Each player names the file `player_<meter>_<phase>.csv`, but the editor stores the data as the attachment `player_<meter>_<phase>.csv.player`, so a GridLAB-D run stops with "Unable to open player file".
- **Anonymization** fails with "The anonymization process failed" when **Smooth AMI Loadshapes** is checked, unless the feeder has a `subScadaCalibrated1.player` attachment with readings on the hour. None of the chosen options are then applied.
- **Climate**: USCRN import fails with "cannot access local variable 'dt' where it is not associated with a value". The tmy import fails with "dictionary changed size during iteration" when the feeder already has weather data, such as a `climate` object or a `.tmy2` attachment; it works on a feeder without them.
- **SCADA loadshapes** fails for every file with "The CSV used is incorrectly formatted": the upload step reads the file as comma-separated and the calibration reads it as tab-separated. A comma-separated file such as `FrankScadaValidCSV.csv` fails in the calibration, and a tab-separated one such as the test file `FrankScada.csv` fails on upload.
- **Color circuit** does not color lines: coloring a line fails, so a line named in the file stays gray like the rest of the circuit.
