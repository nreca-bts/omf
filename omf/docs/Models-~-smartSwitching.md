## Introduction

The smartSwitching model estimates how much a feeder's reliability changes when one existing line segment is replaced by a recloser. It simulates about a year of faults on the feeder twice in GridLAB-D, once without and once with the new recloser, and compares SAIDI, SAIFI and MAIFI along with a simple outage-cost roll-up.

It is meant for planners screening a candidate recloser location. Faults can be generated randomly from probability distributions, or replayed from a CSV of outage records. The simulation uses the GridLAB-D powerflow and reliability modules (`eventgen`, `fault_check`, `metrics` and `power_metrics` objects). Post-processing is done in Python, and the charts are drawn with Plotly and matplotlib.

## Walkthrough

### Running the example

Choose smartSwitching from the New Model menu and give the model a name. The defaults are:

- **Feeder:** the IEEE 37-node fault test feeder, `omf/static/publicFeeders/ieee37nodeFaultTester.omd`. It has 35 underground lines, one transformer and 26 loads. It has no meters, so the model adds one meter to each of the 25 loads that have no parent, and GridLAB-D reports 25 customers.
- **Candidate recloser:** the line `node709-708`.
- **Faults:** random three-phase-to-ground (`TLG`) faults on the underground lines over one simulated year starting 2000-01-01.
- **Outage file:** `omf/static/testFiles/smartswitch_outagesNew5.csv` (saved in the model as `outagesNew5.csv`). It is used only when Generate Random Faults? is set to No.

Click **Run Model**. On the default feeder the run takes a few seconds. Each run draws a new random seed, so results change from run to run.

### Inputs

All inputs are under **Model Specifications**.

| Input | Default | Units | Description |
|---|---|---|---|
| Feeder (Open Editor button; `feederName1`) | `ieee37nodeFaultTester` | - | The feeder, edited in the OMF feeder editor. The model converts it to GridLAB-D format. It must contain meters, triplex meters or parent-less loads, which become the customers. |
| Outage Data (.csv file) (`outageData`, file name in `outageFileName`) | `outagesNew5.csv` | - | Outage records to replay when Generate Random Faults? is No. Ignored otherwise. See Input file formats. |
| Generate Random Faults? (`generateRandomFaults`) | Yes (`True`) | - | Yes: generate random faults from the distributions below. No: replay the outages in the CSV file. In that case the distribution inputs, Line for Faults and Maximum Fault Length are not used for the simulation. |
| Line for Faults (`lineTypeForFaults`) | Underground Lines (`underground_line`) | - | The class of line that random faults can hit: Underground Lines, Overhead Lines or Triplex Lines. Random mode only. |
| Recloser Location (`recloserLocation`) | `node709-708` | - | Exact name of an existing line in the feeder. In the with-recloser run, that line is removed and replaced by a recloser with the same from node, to node and phases. |
| Failure Distribution (`failureDistribution`) | Exponential (`EXPONENTIAL`) | - | Distribution of time to failure used by the GridLAB-D `eventgen` object (`failure_dist`). Options: Uniform, Normal, Bernoulli, Lognormal, Pareto, Exponential, Weibull, Gamma, Beta, Triangle. |
| Failure Dist. Param. 1 (`failureDistParam1`) | 3.858e-7 | depends on distribution | `eventgen` `failure_dist_param_1`. For the exponential distribution this is the failure rate per second for each line. 3.858e-7 per second is a mean time to failure of about 30 days. |
| Failure Dist. Param. 2 (`failureDistParam2`) | 0.0 | depends on distribution | `eventgen` `failure_dist_param_2`. Not used by the exponential distribution. |
| Restoration Distribution (`restorationDistribution`) | Pareto (`PARETO`) | - | Distribution of outage duration (`restoration_dist`). Same options as above. |
| Restoration Dist. Param. 1 (`restorationDistParam1`) | 1.0 | depends on distribution | `eventgen` `restoration_dist_param_1`. |
| Restoration Dist. Param. 2 (`restorationDistParam2`) | 1.0002778 | depends on distribution | `eventgen` `restoration_dist_param_2`. |
| Maximum Fault Length (`maxFaultLength`) | 10000 | seconds | Upper limit on the length of any generated outage (`eventgen` `max_outage_length`). Random mode only. |
| KWH Cost (`kwh_cost`) | 1 | intended as $/kWh | Not used by the current calculation. See Limitations. |
| Restoration Cost (`restoration_cost`) | 1 | $ per second of outage | Multiplied by the total outage duration in seconds. |
| Average Hardware Cost (`average_hardware_cost`) | 1 | $ per outage event | Multiplied by the number of outage events. |
| Simulation Start Time (`simTime`) | `2000-01-01 0:00:00` | date and time | Start of the simulation. The simulation stops 12 months and 1 week later, at midnight. |
| Fault type (`faultType`) | `TLG` | - | GridLAB-D fault type applied to every event, for example `SLG-A`, `DLG-AB`, `LL-BC`, `TLG` or `OC-A`. This is a free-text field. The same codes are listed in the Fault Type Filter of the [outageCost](Models-~-outageCost.md) model. |
| Sustained Outage Threshold (`sustainedOutageThreshold`) | 60 | seconds | Events longer than this count as sustained interruptions (SAIDI, SAIFI). Events at or below it count as momentary interruptions (MAIFI). |

KWH Cost, Restoration Cost, Average Hardware Cost and Sustained Outage Threshold must be non-negative numbers. The four distribution parameters are required.

### Input file formats

**Outage Data (.csv file).** This file is used only when Generate Random Faults? is No. It has a header row and one row per outage. The model reads three columns and ignores the rest:

- `Start`: outage start, `YYYY-MM-DD HH:MM:SS`.
- `Finish`: outage end, `YYYY-MM-DD HH:MM:SS`.
- `Location`: the point where the fault occurred, written as `longitude latitude` separated by a space. Both numbers must include a decimal point. The coordinates must be in the same coordinate system that OMF uses to display the feeder. The point must lie on the straight segment between a line's two end nodes, within a tolerance of 1e-9.

Each row is matched to the line it lies on, then replayed as a manual GridLAB-D outage on that line. Events must fall inside the simulated period that starts at Simulation Start Time.

Example (first rows of `omf/static/testFiles/smartswitch_outagesNew5.csv`, which has 477 events in 2000; the long `Meters Affected` column is shortened here):

```
Index,Annual Event #,Metric Interval Event #,Start,Finish,Object type,Object Name,Inducing Object,Protective Device,Desired Fault type,Implemented Fault Type,Number customers affected,Secondary number of customers affected,Location,Meters Affected,Cause
0,1,1,2000-01-01 21:31:20,2000-01-01 21:31:29,underground_line,node720-707,RandEvent,SwingNode781,TLG,TLG,26,0,-102.762312261 32.9854616316,1 2 3 ... 26,bird
1,2,2,2000-01-04 08:37:01,2000-01-04 08:37:02,underground_line,node737-738,RandEvent,SwingNode781,TLG,TLG,26,0,-102.76392234 32.9925513472,1 2 3 ... 26,bird
```

### Outputs

**Feeder Diagram (Added Recloser Shown in Pink, Other Reclosers Shown as Black Dotted Lines).** A PNG drawing of the feeder network with the recloser in place. The layout is a force-directed (Kamada-Kawai) layout, not the feeder's geographic coordinates. In the current version all edges are drawn the same way (black, dashed) and the added recloser is not highlighted in pink. See Limitations.

**Outage Cost Comparison.** A table with a No-Recloser column and a Recloser column. Values are whole numbers with no currency symbol:

- **Lost kWh Sales:** SAIDI (hours) x number of customers x average meter nominal voltage. See Methodology.
- **Restoration Labor Cost:** total duration in seconds of all events in that run, except events on the recloser line, x Restoration Cost.
- **Restoration Hardware Cost:** number of events in the with-recloser run x Average Hardware Cost.
- **Outage Cost:** the sum of the three rows above.

**Change in SAIDI/SAIFI and MAIFI Values.** Two bar charts. The left chart shows `noRecl-SAIDI`, `noRecl-SAIFI`, `recl-SAIDI` and `recl-SAIFI`. The right chart shows `noRecl-MAIFI` and `recl-MAIFI`. SAIDI is in hours per customer. SAIFI and MAIFI are interruptions per customer over the analyzed year. A lower `recl-` bar means the recloser reduced the index.

![SAIDI, SAIFI and MAIFI bar charts](images/smartSwitching.image5.png)

*An earlier screenshot of this chart. The current chart has no legend, and the values change on every run.*

**Outage Distribution Data.** Two curves drawn from the distribution inputs, not from the simulation results. The left curve is the failure distribution against "Time to failure (seconds)". The right curve is the restoration distribution against "Time to restoration (seconds)". The chart is drawn even when faults come from the CSV file. Only the Pareto, Exponential and Gamma choices produce a curve. See Limitations.

![Failure and restoration distribution charts for the default inputs](images/smartSwitching.image2.png)

*An earlier screenshot of this chart. The current chart has no legend, and it adds the subplot titles Failure Distribution and Restoration Distribution and the axis titles listed above.*

**Outage Timeline.** A stacked bar chart of the events in the with-recloser run. The x axis is the day of the year (0 to 364) of each event's finish time. The y axis is outage duration in seconds, with one stacked segment per event.

**Raw output files.** These include the GridLAB-D reliability report `Metrics_Output.csv` (the event log of the last run), `costStatsCalc.html`, `feeder_chart.png`, the generated `.glm` files, and voltage, current and device-state recorder files.

## Methodology

1. **Feeder preparation.** The model converts the feeder `.omd` to a GridLAB-D `.glm`. It adds a meter (group `METERTEST`) to every load with no parent, and puts every meter and triplex meter in that group, which defines the customers. Weather and schedule objects are removed. It adds the GridLAB-D reliability module (`maximum_event_length` 18000 s), a `metrics` object (SAIFI, SAIDI, CAIDI, ASAI, MAIFI; `report_interval` 1 yr), a `power_metrics` object (1 h base) and a `fault_check` object (`strictly_radial` true). The clock runs from Simulation Start Time to 12 months and 1 week later.
2. **Random-fault mode, Run A (no recloser).** An `eventgen` object targets every object of the chosen line class with the chosen fault type, distributions, parameters and Maximum Fault Length. A random seed between 1 and 999 is set for each model run.
3. **Random-fault mode, Run B (with recloser).** The line named in Recloser Location is replaced by a `recloser` object with `retry_time` 1 s and `max_number_of_tries` 3. Every Run A event that was not on that line is replayed as a manual `eventgen` outage with the same line, start and finish. Both runs therefore see the same faults, and only the number of customers each fault interrupts can change.
4. **CSV mode.** Each CSV row is mapped to a line by its Location. Each row not on the recloser line becomes a manual `eventgen` outage. Run A is simulated without the recloser and Run B with it.
5. **Indices.** For each run, the model reads the events in the first annual block of `Metrics_Output.csv`. N is the "Number of customers" reported by GridLAB-D. Events on the recloser line are excluded. Duration is finish minus start, in seconds.
   - SAIDI = sum over sustained events of (duration in hours x customers affected) / N
   - SAIFI = sum over sustained events of customers affected / N
   - MAIFI = sum over momentary events of customers affected / N
   - Sustained means duration > Sustained Outage Threshold. Momentary means duration <= threshold.
6. **Costs.** Lost kWh Sales = SAIDI x N x (mean `nominal_voltage` of all meters and triplex meters). Restoration Labor Cost = (sum of event durations in seconds) x Restoration Cost. Restoration Hardware Cost = (number of Run B events) x Average Hardware Cost. Each value is truncated to an integer.

## Assumptions and Limitations

- One candidate recloser per run. The recloser replaces the whole named line, so that line's impedance is removed from the with-recloser case. Only `retry_time` and `max_number_of_tries` are set. There are no other coordination settings.
- If Recloser Location does not match a line name exactly, no recloser is added and no warning is shown. The two runs are then the same circuit.
- In random-fault mode, results are stochastic. A new random seed is drawn each run, there is no seed input, and there is no averaging over multiple runs.
- With the default distributions most generated outages last only a few seconds. In one default run there were about 430 events with a median length of 2 seconds, and only 7 lasted longer than 60 seconds. As a result MAIFI is large, and SAIDI, SAIFI and the cost table often come out the same with and without the recloser.
- If no event is longer than the Sustained Outage Threshold, SAIFI is zero and the run fails with a division-by-zero error.
- Sustained Outage Threshold must be a whole number of seconds. The form accepts a decimal such as `60.5`, but the run then fails.
- Only events in the first GridLAB-D annual report interval are analyzed. That interval is 365 days long (with the default start it ends at 2000-12-31 00:00:00), so the extra week of simulation is not used.
- The outage timeline has 365 day bins. An analyzed event that finishes on December 31 of a leap year (day 366) stops the run. This can happen when Simulation Start Time is in a leap year but later than January 1 at 00:00:00.
- Cost calculation defects:
  - KWH Cost is not used.
  - Lost kWh Sales multiplies SAIDI by the average meter nominal voltage in volts, not by an energy quantity, so it is not a dollar value.
  - Restoration Cost is applied per second of outage, not per hour, and includes momentary events.
  - Restoration Hardware Cost uses the with-recloser event count in both columns, so the two values are always equal.
- Feeder diagram defect: the code that marks the added recloser does not set edge types under the current networkx version. All edges are drawn black and dashed, and the added recloser is not shown in pink.
- Outage Distribution Data chart defects:
  - Choosing Bernoulli or Beta for either distribution makes the run fail.
  - Uniform, Normal, Lognormal, Weibull and Triangle produce no usable curve.
  - The Exponential curve uses Param. 1 as a location shift with a fixed scale of 1 s, not as a rate. It does not reflect the failure rate that GridLAB-D uses.
  - The Pareto curve treats Param. 1 as the shape and Param. 2 as the scale.
  - The Gamma curve uses 1/Param. 2 as its location, so Param. 2 = 0 makes the run fail.
- CSV mode limitations:
  - Locations must lie on a line segment within 1e-9 in the feeder's display coordinates. A row that matches no line is passed to GridLAB-D with the line name `None`.
  - Node coordinates are looked up by partial name match, which can pick the wrong node when one node name contains another.
  - The file text is stored in the page form without escaping. If the CSV contains a double-quote character, the saved copy is cut off at that character the next time the model page is opened, and a later run without re-uploading the file uses the shortened data.
- The feeder must work with GridLAB-D's radial `fault_check` and must contain meters or parent-less loads. Otherwise the run stops with "No meters detected on the circuit".

## Related Models

- [outageCost](Models-~-outageCost.md): computes the same reliability indices from historical outage records rather than simulated faults. Its outage CSV uses the same `Start`, `Finish` and `Location` columns.
- [faultAnalysis](Models-~-faultAnalysis.md): injects a single GridLAB-D fault and reports fault currents, voltages and protective device response.
- [derInterconnection](Models-~-derInterconnection.md): also induces GridLAB-D reliability-module faults (SLG and TLG) to check fault currents and voltages with and without a new DER.
- [restoration](Models-~-restoration.md): experimental model that computes switching and restoration controls and reliability indices for networked microgrids.
