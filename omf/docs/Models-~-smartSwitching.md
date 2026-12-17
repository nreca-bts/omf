## Introduction

**Deprecated.** For new recloser studies, choose [outageResilience](Models-~-outageResilience.md). To evaluate one location, list the recloser in **Custom User Upgrades** and turn **Default Model Upgrades** off. You can still select smartSwitching from **New Model** for chronological GridLAB-D simulations or randomly generated faults.

The smartSwitching model estimates how much a feeder's reliability changes when one existing line segment is replaced by a recloser. It evaluates a year of faults on the feeder twice, once without and once with the new recloser, and compares SAIDI, SAIFI and MAIFI along with a simple outage-cost roll-up.

It is meant for planners screening a candidate recloser location. Faults can be generated randomly from probability distributions, or replayed from a CSV of outage records. The default simulation uses the GridLAB-D powerflow and reliability modules (`eventgen`, `fault_check`, `metrics` and `power_metrics` objects). Alternatively, **OpenDSS snapshots** evaluates the same events independently using a converted GridLAB-D feeder. Post-processing is done in Python, and the charts are drawn with Plotly and matplotlib.

## Walkthrough

### Running the example

Choose smartSwitching from the New Model menu and give the model a name. The defaults are:

- **Feeder:** the IEEE 37-node fault test feeder, `omf/static/publicFeeders/ieee37nodeFaultTester.omd`. It has 35 underground lines, one transformer and 26 loads. It has no meters, so the model adds one meter to each of the 25 loads that have no parent, and GridLAB-D reports 25 customers.
- **Candidate recloser:** the line `node709-708`.
- **Faults:** random three-phase-to-ground (`TLG`) faults on the underground lines over one simulated year starting 2000-01-01.
- **Outage file:** `omf/static/examples/reliability/ieee-37-outages.csv`, stored in the model as `input_outage.csv`. It is used only when Generate Random Faults? is set to No.

Click **Run Model**. On the default feeder the run takes a few seconds. Each run draws a new random seed, so results change from run to run.

### Inputs

All inputs are under **Model Specifications**.

| Input | Default | Units | Description |
|---|---|---|---|
| Feeder (Open Editor button; `feederName1`) | `ieee37nodeFaultTester` | - | The feeder, edited in the OMF feeder editor. The model converts it to GridLAB-D format. It must contain meters, triplex meters or parent-less loads, which become the customers. |
| Outage simulation (`reliabilityEngine`) | GridLAB-D | - | Choose GridLAB-D for a chronological study or OpenDSS for independent power flows with the same reliability and cost formulas. |
| Outage Data (.csv file) (stored as `input_outage.csv`, named in `outageDataFileName`; name shown in `outageFileName`) | `ieee-37-outages.csv` | - | Outage records to replay when Generate Random Faults? is No. Ignored otherwise. See Input file formats. |
| Generate Random Faults? (`generateRandomFaults`) | Yes (`True`) | - | Yes: generate random faults from the distributions below. No: replay the outages in the CSV file. In that case the distribution inputs, Line for Faults and Maximum Fault Length are not used for the simulation. |
| Line for Faults (`lineTypeForFaults`) | Underground Lines (`underground_line`) | - | The class of line that random faults can hit: Underground Lines, Overhead Lines or Triplex Lines. Random mode only. |
| Recloser Location (`recloserLocation`) | `node709-708` | - | Exact name of an existing line in the feeder. In the with-recloser run, that line is removed and replaced by a recloser with the same from node, to node and phases. |
| Failure Distribution (`failureDistribution`) | Exponential (`EXPONENTIAL`) | - | Distribution of time to failure used by the GridLAB-D `eventgen` object (`failure_dist`). Options: Uniform, Normal, Lognormal, Pareto, Exponential, Weibull, Gamma, Triangle. Bernoulli and Beta are not offered; see Retired distributions. |
| Failure Dist. Param. 1 (`failureDistParam1`) | 3.858e-7 | depends on distribution | `eventgen` `failure_dist_param_1`. For the exponential distribution this is the failure rate per second for each line. 3.858e-7 per second is a mean time to failure of about 30 days. |
| Failure Dist. Param. 2 (`failureDistParam2`) | 0.0 | depends on distribution | `eventgen` `failure_dist_param_2`. Not used by the exponential distribution. |
| Restoration Distribution (`restorationDistribution`) | Pareto (`PARETO`) | - | Distribution of outage duration (`restoration_dist`). Same options as above. |
| Restoration Dist. Param. 1 (`restorationDistParam1`) | 1.0 | depends on distribution | `eventgen` `restoration_dist_param_1`. |
| Restoration Dist. Param. 2 (`restorationDistParam2`) | 1.0002778 | depends on distribution | `eventgen` `restoration_dist_param_2`. |
| Maximum Fault Length (`maxFaultLength`) | 10000 | seconds | Upper limit on the length of any generated outage (`eventgen` `max_outage_length`). Random mode only. |
| Customer Load (`average_load_kw`) | blank | kW per interrupted customer | Enter an estimated average load to price lost sales. |
| Energy Price (`kwh_cost`) | 1 | $/kWh | Revenue per kWh of interrupted sales. |
| Restoration Cost (`restoration_cost`) | 1 | $ per second of outage | Multiplied by the total outage duration in seconds. |
| Average Hardware Cost (`average_hardware_cost`) | 1 | $ per outage event | Multiplied by the number of outage events. |
| Simulation Start Time (`simTime`) | `2000-01-01 0:00:00` | date and time | Start of the simulation. The study covers one year. The simulation continues for one extra week so late faults can finish. A longer Maximum Fault Length in random mode or a later restoration in CSV mode extends the simulation to cover those events. |
| Fault type (`faultType`) | `TLG` | - | GridLAB-D fault type applied to every event, for example `SLG-A`, `DLG-AB`, `LL-BC`, `TLG` or `OC-A`. This is a free-text field. The same codes are listed in the Fault Type Filter of the [outageCost](Models-~-outageCost.md) model. |
| Sustained Outage Threshold (`sustainedOutageThreshold`) | 60 | seconds | Events longer than this count as sustained interruptions (SAIDI, SAIFI). Events at or below it count as momentary interruptions (MAIFI). |

Enter nonnegative values for the prices, customer load and sustained outage threshold. Fractional seconds are allowed. The four distribution parameters are required.

**Retired distributions.** Earlier versions also offered Bernoulli and Beta. Both draw values between 0 and 1, and the model reads every draw as a time in seconds. As a failure distribution, either one started a new fault every second. OpenDSS stopped with "Over 100,000 events in one year", and GridLAB-D logged about 300,000 events in the first simulated day of the default feeder and kept running. As a restoration distribution, either one made every outage last one second. They are no longer offered for failure or restoration. A saved study that chose one still opens and runs:

- When the page opens, it shows a red notice above the distribution inputs, and the form shows the default distribution for that input with its default parameters: Exponential (3.858e-7, 0.0) for failure, Pareto (1.0, 1.0002778) for restoration.
- When the study runs, the model uses the distribution in the form (the default, unless you chose another) and saves it as the study's input. A run that does not go through the form, such as one started from the API, uses the default. Either way, the output page shows a warning above the outputs that names the retired distribution and the distribution the run used instead. The form sends the retired choice in a hidden field for this, and the model does not save that field once the run finishes.

### Input file formats

**Outage Data (.csv file).** This file is used only when Generate Random Faults? is No. It has a header row and one row per outage. The model reads three columns and ignores the rest:

- `Start`: outage start, `YYYY-MM-DD HH:MM:SS`.
- `Finish`: outage end, `YYYY-MM-DD HH:MM:SS`.
- `Location`: the point where the fault occurred, written as `longitude latitude` separated by a space. The coordinates must be in the same coordinate system that OMF uses to display the feeder. The point must lie on the straight segment between a line's two end nodes, within a tolerance of 1e-9.

If the feeder has no coordinates, omit the `Location` column and use `Object Name` with the exact line name, including any leading zeros. When `Location` is present, each row is matched to the line it lies on. Only outages starting at or after Simulation Start Time and before the first anniversary are replayed. Their full durations count, including time after the anniversary. Enter timestamps on a uniform clock without daylight saving changes. GridLAB-D uses UTC0 to preserve the supplied times and elapsed seconds in the reports.

Example (first rows of `omf/static/examples/reliability/ieee-37-outages.csv`, which has 477 events in 2000; the long `Meters Affected` column is shortened here):

```
Index,Annual Event #,Metric Interval Event #,Start,Finish,Object type,Object Name,Inducing Object,Protective Device,Desired Fault type,Implemented Fault Type,Number customers affected,Secondary number of customers affected,Location,Meters Affected,Cause
0,1,1,2000-01-01 21:31:20,2000-01-01 21:31:29,underground_line,node720-707,RandEvent,SwingNode781,TLG,TLG,26,0,-102.762312261 32.9854616316,1 2 3 ... 26,bird
1,2,2,2000-01-04 08:37:01,2000-01-04 08:37:02,underground_line,node737-738,RandEvent,SwingNode781,TLG,TLG,26,0,-102.76392234 32.9925513472,1 2 3 ... 26,bird
```

### Outputs

**Feeder Diagram (Added Recloser Shown in Pink, Other Reclosers Shown as Black Dashed Lines).** A PNG drawing of the feeder network with the recloser in place. The layout is a force-directed (Kamada-Kawai) layout, not the feeder's geographic coordinates.

**Outage Cost Comparison.** The two columns compare each scenario in dollars, rounded to cents for display.

- **Lost kWh Sales** equals sustained customer-hours interrupted × Customer Load × Energy Price.
- **Restoration Labor Cost** equals the total event duration in seconds × Restoration Cost.
- **Restoration Hardware Cost** equals that scenario’s event count × Average Hardware Cost.
- **Outage Cost** sums the three components before rounding.

**Change in SAIDI/SAIFI and MAIFI Values.** Two bar charts. The left chart shows `noRecl-SAIDI`, `noRecl-SAIFI`, `recl-SAIDI` and `recl-SAIFI`. The right chart shows `noRecl-MAIFI` and `recl-MAIFI`. SAIDI is in hours per customer. SAIFI and MAIFI are interruptions per customer over the analyzed year. A lower `recl-` bar means the recloser reduced the index.

![SAIDI, SAIFI and MAIFI bar charts](images/smartSwitching.image5.png)

*An earlier screenshot of this chart. The current chart has no legend, and the values change on every run.*

**Outage Distribution Data.** Two curves drawn from the distribution inputs, not from the simulation results. The left curve is the failure distribution against "Time to failure (seconds)". The right curve is the restoration distribution against "Time to restoration (seconds)". The chart is drawn even when faults come from the CSV file. The curves show probability density from the 0.1st through 99.9th percentile, except Pareto which stops at the 95th percentile to keep the peak visible. Each plot has a separate vertical scale.

![Failure and restoration distribution charts for the default inputs](images/smartSwitching.image2.png)

*An earlier screenshot of this chart. The current chart has no legend, and it adds the subplot titles Failure Distribution and Restoration Distribution and the axis titles listed above.*

**Outage Timeline.** The stacked bars group events in the with-recloser run by the day of year they end. January 1 is day 1. In a leap year December 31 is day 366. Each segment gives the event duration in seconds.

**Raw output files.** OpenDSS writes `noRecl_events.csv` and `recl_events.csv` with start and finish times, affected customer counts and protective devices. Both modes save `costStatsCalc.html` and `feeder_chart.png`. GridLAB-D outputs also include the reliability report `Metrics_Output.csv` (the event log of the last run), the generated `.glm` files, and voltage, current and device-state recorder files.

## Methodology

### OpenDSS snapshots

The input remains a GridLAB-D feeder. The OpenDSS option uses OMF’s voltageDrop converter and radial protection logic. Each scenario starts from an intact network. The modified feeder replaces the selected line with a recloser. The same events are evaluated on both feeders and faults on the replaced line are excluded.

- Supply one swing bus and radial lines directed away from it. OpenDSS handles faults on overhead and underground lines. Use GridLAB-D for triplex faults. Protective devices are selected by topology. A fuse’s specified replacement time extends the interruption.
- Each distinct fault location is solved once per scenario. A complete source trip leaves no energized buses. Other cases use the remaining live phases in OpenDSS. A customer counts as interrupted if service drops from above 1 volt to at most 1 volt on at least one required phase or split-phase leg.
- Random mode samples the input distributions per line using a new random generator each run. Waiting and restoration times round to whole seconds with a minimum of one second. The maximum length applies to generated restorations before any fuse replacement. A study with more than 100,000 generated events stops with a message.
- The recorded IEEE 37 example has 472 eligible events. For these events both engines return SAIDI of 0.30667 hours without the recloser and 0.28498 with it, SAIFI of 8 and 7.36, and MAIFI of 464 and 367.36 respectively.
- Snapshots reset service between events. Overlapping faults, protection state carried between events and random sequences can differ from GridLAB-D. The original chronological method remains the default.

### GridLAB-D reliability and shared reporting

On a two-wire delta load, the model connects its synthetic meter to the two supply conductors on an unloaded sensing branch. This allows GridLAB-D to register restoration when the conductors regain voltage. For example, a three-phase fault on IEEE 13 line `overhead_line6` followed the next day by a one-minute fault on `overhead_line11` interrupts nine customers each time. Replacing `overhead_line4` with a recloser reduces the first count to six. Both engines give these counts.

1. **Feeder preparation.** The model converts the feeder `.omd` to a GridLAB-D `.glm`. It adds a meter (group `METERTEST`) to every load with no parent, and puts every meter and triplex meter in that group, which defines the customers. Weather and schedule objects are removed. It adds the GridLAB-D reliability module (`maximum_event_length` 18000 s or the selected maximum in random mode, whichever is longer), a `metrics` object (SAIFI, SAIDI, CAIDI, ASAI, MAIFI; `report_interval` 1 yr), a `power_metrics` object (1 h base) and a `fault_check` object (`strictly_radial` true). Only faults starting in the study year count toward the comparison.
2. **Random-fault mode, Run A (no recloser).** An `eventgen` object targets every object of the chosen line class with the chosen fault type, distributions, parameters and Maximum Fault Length. A random seed between 1 and 999 is set for each model run.
3. **Random-fault mode, Run B (with recloser).** The line named in Recloser Location is replaced by a `recloser` object with `retry_time` 1 s and `max_number_of_tries` 3. Every Run A event that was not on that line is replayed as a manual `eventgen` outage with the same line, start and finish. If there are no eligible faults, the model skips the replay and reports zero interruptions in both scenarios.
4. **CSV mode.** Each CSV row is mapped to a line by its Location. Each row outside the recloser line becomes a manual `eventgen` outage. At least one such row in the study year is required. Run A is simulated without the recloser and Run B with it. Both runs use the same event order and random seed so faults such as SLG-X select the same phases.
5. **Indices.** For each run, the model reads events starting in the study year across all report blocks of `Metrics_Output.csv`. N is the "Number of customers" reported by GridLAB-D. Events on the recloser line are excluded. Duration is finish minus start, in seconds.
   - SAIDI = sum over sustained events of (duration in hours x customers affected) / N
   - SAIFI = sum over sustained events of customers affected / N
   - MAIFI = sum over momentary events of customers affected / N
   - Sustained means duration > Sustained Outage Threshold. Momentary means duration <= threshold.
6. **Costs.** Both runs exclude the replaced line. Labor and hardware include momentary events. Sales count only sustained events. For example, five customers interrupted for two hours at 1.5 kW each and $0.25/kWh yield $3.75 in lost sales. With Customer Load blank, the table shows N/A for lost sales and total cost unless sustained customer-hours or the price are zero.

Distribution inputs follow [GridLAB-D random variates](https://github.com/gridlab-d/gridlab-d/blob/master/gldcore/random.cpp). Uniform and Triangle take lower and upper bounds. Normal takes mean and standard deviation. Lognormal takes those values in log space. Exponential takes a rate. Pareto takes minimum then shape, Weibull scale then shape, and Gamma shape then scale. The model checks both distributions and their parameters before it starts GridLAB-D or OpenDSS.

## Assumptions and Limitations

- One candidate recloser per run. The recloser replaces the whole named line, so that line's impedance is removed from the with-recloser case. Only `retry_time` and `max_number_of_tries` are set. There are no other coordination settings.
- Recloser Location must identify an overhead, underground or triplex line by its exact name. A missing line or a bus name stops the comparison before simulation.
- In random-fault mode, results are stochastic. A new random seed is drawn each run, there is no seed input, and there is no averaging over multiple runs.
- With the default distributions most generated outages last only a few seconds. In one default run there were about 430 events with a median length of 2 seconds, and only 7 lasted longer than 60 seconds. As a result MAIFI is large, and SAIDI, SAIFI and the cost table often come out the same with and without the recloser. Runs with only momentary interruptions have zero SAIDI and SAIFI.
- GridLAB-D writes 365-day report blocks. The model includes events starting on the last day of a leap year and excludes events starting on or after the next anniversary.
- CSV mode limitations:
  - The model uses exact node names for line endpoints. Locations must lie on a line segment within 1e-9 in the feeder's display coordinates. An unmatched location stops the run and appears in the error message.
- The feeder must work with GridLAB-D's radial `fault_check` and must contain meters or parent-less loads. Otherwise the run stops with "No meters detected on the circuit".

## Related Models

- [outageCost](Models-~-outageCost.md) (saved studies only) computes reliability indices from recorded meter interruptions. Its outage CSV uses the same `Start`, `Finish` and `Location` columns.
- [voltageDrop](Models-~-voltageDrop.md): its fault option injects a single fault and reports the protective device response and the voltages and currents it leaves.
- [derInterconnection](Models-~-derInterconnection.md): also places faults (SLG and TLG) at a new DER's point of interconnection, solved in OpenDSS, to check fault currents and voltages with and without the DER.
- [restoration](Models-~-restoration.md): experimental model that computes switching and restoration controls and reliability indices for networked microgrids.
