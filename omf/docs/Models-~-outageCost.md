## Introduction

The outageCost model analyzes a CSV file of historical outages on a feeder. It answers: what were this feeder's reliability indices (SAIDI, SAIFI, MAIFI, CAIDI, ASAI) for the recorded outages, and how would they change if fault location, isolation and service restoration (FLISR) switching had been used with a given set of tie lines? It also plots an outage timeline and shows the outages on a filterable map.

Despite its name, the model does not compute any dollar cost. It is meant for utility reliability engineers who have outage records with times, locations and affected meters. The indices are computed in Python with pandas. The FLISR adjustment uses the OMF's FLISR switching algorithm (`omf/flisr.py`), which also runs a GridLAB-D power flow for each outage. The map uses Leaflet with OpenStreetMap tiles.

The model can also generate synthetic faults from the historical data and show them on the map and on their own timeline. See Synthetic fault generation under Methodology.

## Walkthrough

### Running the example

Choose outageCost from the New Model menu and give the model a name. The defaults are:

- **Feeder:** `omf/static/publicFeeders/Olin Barre Fault Test 2.omd`. It has 192 triplex meters, 330 overhead lines, 93 underground lines, 16 reclosers and one swing bus.
- **Outage data:** `omf/static/testFiles/smartswitch_outagesNew3.csv`, stored in the model as `input_outage.csv`. It has 1,073 outages during 2000: 984 on overhead lines and 89 on underground lines. Causes are bird, squirrel, earthquake and human, and 27 rows have no cause. 25 rows have a blank Meters Affected cell.
- **Tie lines:** `omf/static/testFiles/testOlinBarreFault.csv`, with 16 normally-open ties.

Click **Run Model**. The FLISR step runs once for every outage row, and each run includes a GridLAB-D power flow call, so the default case takes much longer than the index calculation alone.

With the defaults, the Reliability Metrics for Input Data are SAIDI 125.91146, SAIFI 1.89062, MAIFI 106.45833, CAIDI 66.59797 and ASAI 0.99976. The FLISR-adjusted table is not meaningful on the default data. See Assumptions and Limitations.

### Inputs

All inputs are under **Model Specifications**. None of the text fields is checked before the run.

| Input | Default | Units | Description |
|---|---|---|---|
| Feeder (Open Editor button; `feederName1`) | `Olin Barre Fault Test 2` | - | The feeder. It is used for the map background and for the FLISR switching topology. |
| Outage Data (.csv file) (stored as `input_outage.csv`, named in `outageDataFileName`; your file name in `outageFileName`) | `smartswitch_outagesNew3.csv` | - | One row per outage. See Input file formats. |
| Tie Line Data (.csv file) (stored as `input_tie.csv`, named in `tieDataFileName`; your file name in `tieFileName`) | `testOlinBarreFault.csv` | - | Normally-open tie lines that FLISR may close. See Input file formats. |
| Generate Faults? (`generateRandom`) | No New Faults (`0`) | - | `1` Simple Method or `2` Lattice Method generates synthetic faults from the input data. See Methodology. |
| Data to be Graphed (`graphData`) | Graph Original Faults (`1`) | - | Which faults appear on the map: Graph All Faults (`0`), Graph Original Faults (`1`) or Graph Generated Faults (`2`). Generated faults get their timeline only with `0` or `2`. |
| Number of Customers (`numberOfCustomers`) | 192 | customers | Total customers (meters) on the feeder. This is the denominator of every index. It is not read from the feeder. |
| Sustained Outage Threshold (`sustainedOutageThreshold`) | 200 | seconds (integer) | Outages longer than this are sustained (SAIDI, SAIFI, CAIDI, ASAI). Outages at or below it are momentary (MAIFI). |
| Cause Filter (`causeFilter`) | 0 | - | Map only. `0` shows all causes. Any other value shows only outages whose Cause matches it exactly, for example `bird`. |
| Component Type Filter (`componentTypeFilter`) | Overhead Line (`overhead_line`) | - | All Components (`All`), Overhead Line, Underground Line or Triplex Line. Filters the map: the default hides underground-line outages. The Lattice Method also gives every generated fault this component type. |
| Fault Type Filter (`faultTypeFilter`) | All Faults (`All`) | - | Map only. Shows only outages with this GridLAB-D fault code, for example `SLG-A`, `DLG-BC`, `LL-AB`, `TLG`, `OC-A`, `OC2-AB` or `OC3`. |
| Minimum Time Filter (`timeMinFilter`) | `2000-01-01 00:00:01` | `YYYY-MM-DD HH:MM:SS` | Map only. Earliest outage Finish time shown. |
| Maximum Time Filter (`timeMaxFilter`) | `2000-12-15 00:00:30` | `YYYY-MM-DD HH:MM:SS` | Map only. Latest outage Finish time shown. |
| Minimum Meter Filter (`meterMinFilter`) | 0 | meters | Map only. Minimum number of meters affected. |
| Maximum Meter Filter (`meterMaxFilter`) | 100 | meters | Map only. Maximum number of meters affected. |
| Minimum Duration Filter (`durationMinFilter`) | 120 | seconds | Map only. Shortest outage shown. |
| Maximum Duration Filter (`durationMaxFilter`) | 1000000 | seconds | Map only. Longest outage shown. |
| Number of Faults Generated (`faultsGeneratedStr`) | 1000 | faults | Number of synthetic faults to generate. |
| Number of Grid Lines (`gridLinesStr`) | 100 | - | N for the N x N lattice in the Lattice Method. |
| Duration Distribution Generator (`test`) | Dependent Normal Distributions (`dependent`) | - | How synthetic durations are drawn: Input Durations (`0`), Chi-Squared Test (`chi_square`), Kolmogorov-Smirnov Test (`p_value`) or Dependent Normal Distributions (`dependent`). |
| Dependent Variables for Distribution (`depDist`) | Cause/time/location (`0`) | - | For Dependent Normal Distributions: the variables that durations depend on. Options are Cause/time/location, Cause/time, Cause/location, Time/location, Cause, Time or Location (`0` to `6`). |

Apart from the Lattice Method's use of the Component Type Filter, the filters affect only which outages are drawn on the map. They do not change the indices or the timelines. With the default filters some outages are hidden: all underground-line outages, outages that finish after 2000-12-15 00:00:30, outages shorter than 120 seconds, and outages that affect more than 100 meters (18 rows in the default file). For the meter filters, a blank Meters Affected cell counts as one meter.

### Input file formats

**Outage Data (.csv file).** Header row, then one row per outage. Columns used:

| Column | Required | Format | Used for |
|---|---|---|---|
| `Start` | yes | `YYYY-MM-DD HH:MM:SS` | Durations, indices, map, number of years. |
| `Finish` | yes | `YYYY-MM-DD HH:MM:SS` | Durations, timeline day, map time filter. |
| `Meters Affected` | yes | Meter names separated by spaces. May be blank. | Customer counts. A blank cell means the outage affected no meters and it is skipped in the indices. |
| `Object Name` | yes | Name of the faulted line in the feeder | Faulted line passed to FLISR. |
| `Location` | yes | `longitude latitude`, separated by a space, each with a decimal point | Map position. Use the coordinate system OMF uses to display the feeder. |
| `Cause` | no | text | Map popup and Cause Filter. |
| `Component Type` | no | `overhead_line`, `underground_line` or `triplex_line` | Map popup and Component Type Filter. |
| `Fault Type` | no | GridLAB-D fault code | Map popup and Fault Type Filter. |

Other columns are ignored. Example (first row of `omf/static/testFiles/smartswitch_outagesNew3.csv`; the `Meters Affected` list of 16 meter names is shortened here):

```
Index,Annual Event #,Metric Interval Event #,Start,Finish,Component Type,Object Name,Inducing Object,Protective Device,Desired Fault type,Fault Type,Number customers affected,Secondary number of customers affected,Location,Meters Affected,Cause
0,1,1,2000-01-01 02:00:00,2000-01-01 02:02:00,overhead_line,20549,RandEvent,F7508,TLG,SLG-A,16,0,-102.763875791 32.9940978669,node62473239131T62473239069 node62462231529T62462231545 ...,squirrel
```

**Tie Line Data (.csv file).** Header `name,phases,from,to,object`, then one row per normally-open tie. `from` and `to` are node names in the feeder, and `object` is the GridLAB-D link type. Example from `omf/static/testFiles/testOlinBarreFault.csv`:

```
name,phases,from,to,object
tie1,ABCN,nodeT6246302591020208,nodeT6246301683718573,overhead_line
tie2,ABCN,node2044520881,nodeT6246302228919964,overhead_line
```

### Outputs

**Reliability Metrics for Input Data.** One line with SAIDI, SAIFI, MAIFI, CAIDI and ASAI for the outage file. Each index is per customer and per year:

- SAIDI is in minutes.
- SAIFI and MAIFI are interruptions.
- CAIDI is in minutes per interruption.
- ASAI is the fraction of time service was available.

**Reliability Metrics for Input Data (with FLISR Implemented).** The same indices after FLISR switching is applied to each outage. In this table SAIDI is in hours, CAIDI is in hours rounded to a whole number, and the indices are not divided by the number of years. The two tables are therefore not directly comparable. When SAIDI is 0, CAIDI reads "Error: Check sustained outage threshold". On the default data this table drops nearly every affected meter, so it overstates the FLISR benefit. See Assumptions and Limitations.

**Outage Timeline for Input Data.** A stacked bar chart. The x axis is the day of the year (0 to 364) of each outage's Finish time. The y axis is outage duration in seconds, with one stacked segment per outage.

**Outage Timeline for Randomly Generated Faults.** The same chart for the generated faults. It is empty unless Generate Faults? is `1` or `2` and Data to be Graphed is `0` or `2`. In that case the model also computes SAIDI, SAIFI, CAIDI, ASAI and MAIFI for the generated faults with the base formulas, but it only prints them to the server log.

**Outage Map (Original Faults Marked in Blue, New Faults Marked in Red).** A Leaflet map with OpenStreetMap tiles:

- Feeder lines are black and feeder nodes are small gray circles.
- Outages from the CSV file are blue circles. Synthetic outages are red.
- Click an outage to see its start time, duration in seconds, location, cause, the meters affected and their count, line type and fault type.
- Only outages that pass all of the map filters are drawn.

**Raw output files.** These include `statsCalc.html`, `flisrStatsCalc.html`, `geoDict.js`, `geoJsonFeatures.js`, `geoJsonMap.html`, copies of the two input CSV files, the feeder line coordinates the Lattice Method writes (`lines.csv` and `faultLines.csv`), and the files written by the FLISR runs (`switchStats.html` from the last row, plus the GridLAB-D `.glm` input files and the `stdout.txt` and `stderr.txt` logs).

## Methodology

**Base indices.** N is Number of Customers and Y is the number of distinct calendar years in the `Start` column. For each outage with a non-blank Meters Affected, m is the number of meter names and d is Finish minus Start in seconds. An outage is sustained if d is greater than the Sustained Outage Threshold, and momentary otherwise.

- SAIDI = sum over sustained outages of (d/60 x m) / N / Y
- SAIFI = sum over sustained outages of m / N / Y
- MAIFI = sum over momentary outages of m / N / Y
- CAIDI = SAIDI / SAIFI, or 0 when SAIDI is 0
- ASAI = 1 - (sum over sustained outages of d/60 x m) / (N x 8760 x 60 x Y)

All values are rounded to 5 decimals.

**FLISR-adjusted indices.** For each outage row the model calls the flisr algorithm with the feeder, the tie file and the row's `Object Name` as the faulted line:

1. Open the switching device nearest the fault on the path from each source, one device per source (FLISR's radial mode).
2. Close the first tie lines that connect a powered node to an unpowered node.

FLISR reports as powered every node that is still connected to a source after switching. If the fault was not isolated, that includes the faulted section. Meters listed in Meters Affected whose names are in this powered set are dropped. The remaining meters are counted as follows:

- SAIDI = sum over sustained outages of (d/3600 x m) / N
- SAIFI = sum over sustained outages of m / N
- MAIFI = sum over momentary outages of m / N
- CAIDI = SAIDI / SAIFI, rounded to an integer
- ASAI = 1 - (customer-hours) / (N x 8760)

**Synthetic fault generation.** Both methods build frequency tables from the input rows. Each generated fault gets a start time sampled from the input's Start values, and a cause and fault type sampled from the pairs that occurred in the input on its component type.

- The Simple Method copies the Location, Component Type and Meters Affected of one input row, choosing each combination as often as it occurs in the input. Its faults therefore sit exactly on input outage locations.
- The Lattice Method lays an N x N grid over the bounding box of the input outages, plus 5% on each side. It weights each grid point by 1 / (distance to its 4th-nearest input outage), samples a point, and moves it onto the feeder near that point (see Assumptions and Limitations). Meters Affected is copied from the first input outage on the nearest line that had an outage, and Component Type is the Component Type Filter.

Durations are drawn in one of these ways, depending on Duration Distribution Generator:

- resampled from the input (Input Durations);
- from one of ten scipy distributions fitted to the data (Chi-Squared or Kolmogorov-Smirnov);
- from a normal distribution whose mean is the average of the median durations conditioned on cause, time and location (Dependent Normal Distributions). Its standard deviation is divided by 100, so the generated durations stay close to that mean.

The generated faults are drawn on the map and on their own timeline as set by Data to be Graphed, and their indices are computed with the base formulas.

## Assumptions and Limitations

- No cost is calculated, despite the model name.
- Number of Customers is entered by hand. It is not counted from the feeder.
- No major-event-day exclusion or other IEEE 1366 adjustments are applied.
- The map filters change only the map, apart from the Lattice Method's use of the Component Type Filter.
- The FLISR table uses different units from the base table: hours instead of minutes, and no division by years.
- On the default data, the FLISR adjustment removes nearly every affected meter, so the FLISR table does not estimate a FLISR benefit:
  - Numeric `Object Name` values (as in the default file) are read as numbers and never match the feeder's line names, which are text. No fault is located, so nothing is isolated and no tie is closed.
  - With nothing isolated, every node is still connected to the swing bus. All 192 triplex meters are connected through transformers, so all of them are in the powered set, and every feeder meter named in Meters Affected is dropped.
  - Only entries that are not feeder meter names are still counted: 87 rows list their meters by number (`1 2 3 ...`, 1,361 entries in all), the 25 blank cells count as one meter each (see below), and two cells hold the cause `earthquake`. All of these rows are momentary, so the table shows SAIDI 0.0, SAIFI 0.0, MAIFI 7.22917 (1,388 / 192), CAIDI "Error: Check sustained outage threshold" and ASAI 1.0.
- If isolation fails for a fault (no openable device between the source and the fault), the faulted section stays connected to the source and its meters are also dropped as powered.
- FLISR runs once per outage row, and each run includes a GridLAB-D power flow whose results are not used. On the default feeder that GridLAB-D run fails, because the feeder includes a `schedules.glm` file that is not supplied, and the failure is not reported. Large outage files make the model slow.
- FLISR runs in its radial mode, which opens one switching device per source. On a feeder with more than one path between a source and the fault, the fault can stay connected.
- In the FLISR table, a blank Meters Affected cell is counted as one affected meter. The base table skips such rows.
- Synthetic fault generation:
  - With Data to be Graphed `1`, generated faults are not shown anywhere.
  - Their indices are only printed to the server log.
  - The Lattice Method places each fault next to the starting node of the feeder line whose starting node is nearest the sampled grid point, not at the nearest point on a line, because its projection onto each line divides by the line's length only once.
  - The Lattice Method needs a Component Type Filter that names a component type found in the outage file. With All Components, or with Triplex Line on the default file, the run stops with a KeyError. On the default data it takes about 45 seconds for 1,000 faults. The Simple Method takes a few seconds.
  - The Simple Method is meant to skip rows whose Fault Type is `None`, but pandas 2 and later reads `None` as a blank cell, so those rows (29 in the default file) are used.
  - A blank Location or Component Type cell stops the Simple Method with a KeyError.
  - Dependent Variables for Distribution options other than Cause/time/location stop the run.
  - On the default file the Chi-Squared Test option stops the run: it selects the gamma distribution and then passes it one parameter too many.
  - The Chi-Squared and Kolmogorov-Smirnov options fit distributions to the rank of each duration, not to the durations in seconds. Both options then select the worst-fitting distribution: the highest chi-square statistic or the lowest p-value.
- The outage timeline has 365 day bins, so an outage that finishes on December 31 of a leap year (day 366) stops the run.
- Sustained Outage Threshold must be a whole number of seconds. A decimal value makes the run fail.
- The map needs internet access. Leaflet is loaded from unpkg.com, and map tiles from OpenStreetMap over plain http.

## Related Models

- [smartSwitching](Models-~-smartSwitching.md): simulates faults in GridLAB-D to estimate the reliability change from adding one recloser. Its outage CSV uses the same `Start`, `Finish` and `Location` columns.
- [voltageDrop](Models-~-voltageDrop.md): its fault option injects a single fault and reports the protective device response and the voltages and currents it leaves.
- [restoration](Models-~-restoration.md): experimental model that computes switching and restoration controls and reliability indices for networked microgrids.
