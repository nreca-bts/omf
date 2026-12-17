## Introduction

**Saved studies only.** You can still open and rerun an existing outageCost study. For new studies, use [outageResilience](Models-~-outageResilience.md) to compare feeder upgrades under normal operating conditions. Keep your saved study for recorded meter interruptions and major-event reporting.

The outageCost model compares recorded feeder reliability with a switching estimate for fault location, isolation and service restoration (FLISR). It reports interruption indices, a timeline and a filterable outage map. It can also generate synthetic faults from the historical records.

The model uses the feeder and normally open ties to estimate which affected meters could have service after switching. All indices are per year of a study period, which defaults to the whole calendar years that the outage file spans. The annual report estimates customer interruption costs before and after switching, either from your flat rates or from published interruption cost estimates by customer class and duration (ICE / LBNL). It also compares reliability with and without major-event days.

## Walkthrough

### Running the example

Open a saved **outageCost** study. The example uses these files.

- **Feeder:** `omf/static/publicFeeders/Olin Barre Fault Test 2.omd`. It has 192 triplex meters, 330 overhead lines, 93 underground lines, 16 reclosers and one swing bus.
- **Outage data:** `omf/static/examples/reliability/olin-barre-outages-named-meters.csv`, stored in the model as `input_outage.csv`. It has 1,073 outages during 2000: 984 on overhead lines and 89 on underground lines. Causes are bird, squirrel, earthquake and human, and 27 rows have no cause. 25 rows have a blank Meters Affected cell.
- **Tie lines:** `omf/static/examples/reliability/olin-barre-tie-switches.csv`, with 16 normally-open ties.

Click **Run Model**. The study period defaults to 2000-01-01 through 2000-12-31, the calendar year that contains every outage in the file. With the default 200-second threshold, the example has 363 sustained customer interruptions totaling 24,175 customer-minutes and 20,440 momentary customer interruptions.

| Index | Units | Recorded | Estimated with FLISR |
|---|---|---:|---:|
| SAIDI | Minutes of sustained interruption per customer per year | 125.91146 | 109.36458 |
| SAIFI | Sustained interruptions per customer per year | 1.89062 | 1.32292 |
| CAIDI | Minutes per sustained customer interruption | 66.59780 | 82.66929 |
| ASAI | Fraction of customer service time available | 0.99976 | 0.99979 |
| MAIFI | Momentary interruptions per customer per year | 106.45833 | 51.18229 |

With **OpenDSS power flow** selected, the model also checks 28 distinct switching states on the example and obtains the same five indices. FLISR isolated 867 faults and could not isolate 181. No lines were unmatched. The remaining 25 events listed no meters. CAIDI rose because switching reduced the number of sustained customer interruptions proportionally more than it reduced their total customer-minutes.

### Inputs

The **Annual reliability and interruption costs** fields are optional. Leaving them blank uses whole calendar years from the first to the last outage, omits dollar amounts and adds a screen for the last year of the study period. Studies saved before the study period and cost method inputs existed open with these defaults.

| Input | Default | Units | Description |
|---|---|---|---|
| Feeder (Open Editor button; `feederName1`) | `Olin Barre Fault Test 2` | - | The feeder. It is used for the map background and for the FLISR switching topology. |
| FLISR service check (`flisrEngine`) | Connectivity | - | Choose **OpenDSS power flow** to require voltage on each restored meter’s supply phases. |
| Outage Data (.csv file) (stored as `input_outage.csv`, named in `outageDataFileName`; your file name in `outageFileName`) | `olin-barre-outages-named-meters.csv` | - | One row per outage. See Input file formats. |
| Tie Line Data (.csv file) (stored as `input_tie.csv`, named in `tieDataFileName`; your file name in `tieFileName`) | `olin-barre-tie-switches.csv` | - | Normally-open tie lines that FLISR may close. See Input file formats. |
| Generate Faults? (`generateRandom`) | No New Faults (`0`) | - | `1` Simple Method or `2` Lattice Method generates synthetic faults from the input data. See Methodology. |
| Data to be Graphed (`graphData`) | Graph Original Faults (`1`) | - | Which faults appear on the map: Graph All Faults (`0`), Graph Original Faults (`1`) or Graph Generated Faults (`2`). Generated faults get their timeline only with `0` or `2`. |
| Number of Customers (`numberOfCustomers`) | 192 | customers | Enter the feeder customer count as a positive integer. The model uses this count for SAIDI, SAIFI, MAIFI and ASAI. |
| Sustained Threshold (s) (`sustainedOutageThreshold`) | 200 | seconds | Enter a nonnegative value. Decimals are allowed. Longer outages count as sustained. Outages at or below the threshold count as momentary. |
| Study period start (`studyStart`) | Blank: January 1 of the first outage start year | `YYYY-MM-DD` | First day the outage file covers. |
| Study period end (`studyEnd`) | Blank: December 31 of the last outage start year | `YYYY-MM-DD` | Last day the outage file covers. The day is included. It must be on or after the start. Outages that start outside the period are left out of every index and cost, and the report gives their count. |
| Report year (`reportYear`) | Last year of the study period | year | Any year that overlaps the study period, including a year without outages. The annual comparison uses only the part of that year inside the period. |
| Major-event threshold (`majorDayThreshold`) | Estimate from prior years | min/customer | Supply a positive utility threshold or leave blank for the IEEE 1366 2.5 beta method. |
| Interruption cost method (`costMethod`) | Flat rates (`flat`) | - | Flat rates use the three rates below. ICE / LBNL VoS estimates (`ice`) use the class shares, tables and multiplier below. A saved study without this input uses flat rates. |
| Sustained interruption (`sustainedCost`) | Blank | $/customer interruption | Flat rates only. One fixed charge for each affected customer in a sustained outage. |
| Sustained time (`hourlyCost`) | Blank | $/customer-hour | Flat rates only. Additional cost for the full duration of sustained interruptions. |
| Momentary interruption (`momentaryCost`) | Blank | $/customer interruption | Flat rates only. One charge for each affected customer in a momentary outage. |
| Residential, Small C&I and Medium and large C&I share (`iceShareResidential`, `iceShareSmallCI`, `iceShareLargeCI`) | 100, 0, 0 | % of customers | ICE only. The shares must add up to 100, within 0.1 so that rounded shares such as 33.33 are accepted. Each share is weighted by its part of the total. Blank counts as 0. If all three are blank, every customer counts as residential. |
| Residential, Small C&I and Medium and large C&I costs (`iceCostsResidential`, `iceCostsSmallCI`, `iceCostsLargeCI`) | Blank: the LBNL table | $ per customer interruption | ICE only. Six nonnegative numbers separated by commas or spaces, for momentary, 30 minutes, 1, 4, 8 and 16 hours. They replace that class's LBNL costs. |
| Dollar-year multiplier (`iceDollarMultiplier`) | 1 | - | ICE only. Multiplies every ICE cost, including replaced tables. 1 keeps the LBNL table's 2013 dollars. To restate in another year's dollars, enter that year's consumer price index divided by the 2013 index. |
| Cause Filter (`causeFilter`) | 0 | - | Map only. `0` shows all causes. Any other value shows only outages whose Cause matches it exactly, for example `bird`. |
| Component Type Filter (`componentTypeFilter`) | Overhead Line (`overhead_line`) | - | All Components (`All`), Overhead Line, Underground Line or Triplex Line. Filters the map: the default hides underground-line outages. The Lattice Method also limits fault placement to feeder lines of the selected types with outage history. |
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

Apart from the Lattice Method's use of the Component Type Filter, the filters affect only which outages are drawn on the map. They do not change the indices or the timelines. With the default filters some outages are hidden: all underground-line outages, outages that finish after 2000-12-15 00:00:30, outages shorter than 120 seconds, and outages that affect more than 100 meters (18 rows in the default file). A blank Meters Affected cell counts as zero meters.

### Input file formats

**Outage Data (.csv file).** Include a header and one row per outage. The reliability tables need `Start`, `Finish` and `Meters Affected`. The map also needs `Location`. Each outage must finish at or after its start. Times may end with a UTC offset, such as `Z` or `-05:00`, when every row uses the same offset. The model then uses the clock time as written for dates, years and the study period.

| Column | Required | Format | Used for |
|---|---|---|---|
| `Start` | yes | `YYYY-MM-DD HH:MM:SS` | Durations, indices, map, default study period. |
| `Finish` | yes | `YYYY-MM-DD HH:MM:SS` | Durations, timeline day, map time filter. |
| `Meters Affected` | yes | Meter names separated by spaces. May be blank. | A blank cell contributes zero customer interruptions. Use the feeder meter names for the FLISR comparison. |
| `Object Name` | for FLISR credit | Exact feeder line name | FLISR matches identifiers as text. Keep leading zeros, so `0012` and `12` remain distinct. |
| `Location` | for the map | `longitude latitude`, separated by a space | Rows without locations contribute to the indices and timeline but have no map marker. Use the coordinate system OMF uses to display the feeder. |
| `Cause` | no | text | Map popup and Cause Filter. |
| `Component Type` | no | `overhead_line`, `underground_line` or `triplex_line` | Map popup and Component Type Filter. |
| `Fault Type` | no | GridLAB-D fault code | Map popup and Fault Type Filter. |

Other columns are ignored. Example (first row of `omf/static/examples/reliability/olin-barre-outages-named-meters.csv`; the `Meters Affected` list of 16 meter names is shortened here):

```
Index,Annual Event #,Metric Interval Event #,Start,Finish,Component Type,Object Name,Inducing Object,Protective Device,Desired Fault type,Fault Type,Number customers affected,Secondary number of customers affected,Location,Meters Affected,Cause
0,1,1,2000-01-01 02:00:00,2000-01-01 02:02:00,overhead_line,20549,RandEvent,F7508,TLG,SLG-A,16,0,-102.763875791 32.9940978669,node62473239131T62473239069 node62462231529T62462231545 ...,squirrel
```

**Tie Line Data (.csv file).** Use the header `name,phases,from,to,object`, then one row per normally open tie. The model reads `name`, `from` and `to` as text. Both endpoints must match feeder node names. The `object` column gives the GridLAB-D link type. Example from `omf/static/examples/reliability/olin-barre-tie-switches.csv`:

```
name,phases,from,to,object
tie1,ABCN,nodeT6246302591020208,nodeT6246301683718573,overhead_line
tie2,ABCN,node2044520881,nodeT6246302228919964,overhead_line
```

### Outputs

**Reliability Metrics for Input Data** first states the study period, whether it is the default, and how many outages start inside and outside it. The table uses every interruption that starts inside the period. **Estimated Reliability with FLISR** uses the same outages, units and study period. It also counts isolated faults, unmatched lines, failed isolations and events with no listed meters.

**Outage timelines.** Each stacked bar shows the total outage duration in seconds for one day of the year, with one segment per outage. The finish time determines the day. January 1 is day 1 and December 31 is day 365 or 366. The chart groups records from multiple years by day number.

The second chart shows generated faults when **Generate Faults?** is `1` or `2` and **Data to be Graphed** is `0` or `2`. A chart without data displays “No outages to plot.” Generated reliability indices appear only in the server log.

**Outage Map (Original Faults Marked in Blue, New Faults Marked in Red).** A Leaflet map with OpenStreetMap tiles:

- Feeder lines are black and feeder nodes are small gray circles.
- Outages from the CSV file are blue circles. Synthetic outages are red.
- Click an outage to see its start time, duration in seconds, location, cause, the meters affected and their count, line type and fault type.
- Only outages that pass all of the map filters are drawn.

**Raw output files.** The model saves the reports (`statsCalc.html` and `flisrStatsCalc.html`), the map (`geoDict.js`, `geoJsonFeatures.js` and `geoJsonMap.html`) and copies of the input CSV files. The Lattice Method also writes `lines.csv` and `faultLines.csv`.

## Methodology

### Reliability indices

Each name in `Meters Affected` counts as one customer interruption. Repeated names count once within an event. The same customer can have an interruption in each of several events. An outage is sustained only when its duration exceeds the threshold. An outage exactly at the threshold counts as momentary.

Let *N* be the customer count and *Y* the length of the study period in years. Each calendar year in the period contributes the fraction of its own days that the period covers, so a whole year counts as 1 whether it has 365 or 366 days. Only outages that start inside the period count. An outage that starts on the last day keeps all of its minutes.

The default period runs from January 1 of the year of the first outage start to December 31 of the year of the last. It therefore covers whole calendar years, like earlier versions of the model, but it also counts a year with no outages between them as a year without interruptions. Earlier versions left such a year out of *Y*. If the file covers only part of a year, or is missing a year of records, enter the dates it really covers. Otherwise the indices are understated.

| Index | Calculation |
|---|---|
| SAIDI | Sustained customer-minutes divided by (*N* × *Y*) |
| SAIFI | Sustained customer interruptions divided by (*N* × *Y*) |
| MAIFI | Momentary customer interruptions divided by (*N* × *Y*) |
| CAIDI | Sustained customer-minutes divided by sustained customer interruptions, or zero if there are none |
| ASAI | 1 minus sustained customer-minutes divided by (*N* × total minutes in the study period) |

A 10-minute sustained outage affecting 20 meters contributes 200 customer-minutes and 20 sustained customer interruptions. ASAI counts 525,600 minutes for each ordinary year and 527,040 for each leap year. For a study period of January 1 through June 30, 2024, *Y* is 182/366 years. The model rounds each final index to five decimal places.

### Annual cost and major-event comparison

The report year is the year an interruption **starts**. Assign all of its minutes to that date, even if service returns after midnight. The daily SAIDI is the sustained customer-minutes for that day divided by the number of customers.

The report year must overlap the study period. Its indices use only the part of the year inside the period and are annualized over those days, as in the all-period table. Its counts, customer-hours and costs are totals for those days. The report says when the period covers only part of the year.

For an automatic threshold, take the natural logarithms of the **positive** daily SAIDI values in the five calendar years immediately before the report year, using only days inside the study period. The IEEE 1366 2.5 beta threshold is exp(mean + 2.5 × sample standard deviation) of those logs. The report lists the years of the study period in that window, including years without outages. The estimate is provisional when the study period does not cover all five of those years. With fewer than two positive days the report omits the adjusted comparison. Enter a utility threshold to analyze a single year such as the example.

A major-event day has a recorded daily SAIDI **strictly above** the threshold. Expand the list to see the dates and values. The adjusted rows remove the same dates from both cases and keep the full customer count. The timeline still groups outages by finish date. The all-years tables keep every day.

With **Flat rates**, the annual cost is the sum of the three rates multiplied by sustained customer interruptions, sustained customer-hours and momentary customer interruptions, respectively. All rates must be nonnegative. Unspecified rates count as zero once a rate is entered. With all rates blank, dollar amounts are hidden. Avoided cost is the recorded estimate minus the FLISR estimate.

For example, at $5 per sustained interruption and $8 per customer-hour, an hour-long outage affecting two customers costs $26. Restoring one of the two immediately avoids $13. These are estimated customer costs. They exclude switching expenses and capital costs.

### ICE / LBNL interruption cost estimates

With **ICE / LBNL VoS estimates**, the model values each customer interruption with the estimated cost per event from Table ES-1 (page xii) of *Updated Value of Service Reliability Estimates for Electric Utility Customers in the United States*, Lawrence Berkeley National Laboratory report LBNL-6941E, January 2015 (https://www.osti.gov/servlets/purl/1172643). The report presents its model as the basis for the 2015 update of the Interruption Cost Estimate (ICE) Calculator. The costs are in 2013 dollars and are averages weighted by season and time of day.

| Customer class | Momentary | 30 minutes | 1 hour | 4 hours | 8 hours | 16 hours |
|---|---:|---:|---:|---:|---:|---:|
| Medium and large C&I (over 50,000 kWh/year) | $12,952 | $15,241 | $17,804 | $39,458 | $84,083 | $165,482 |
| Small C&I (under 50,000 kWh/year) | $412 | $520 | $647 | $1,880 | $4,690 | $9,055 |
| Residential | $3.9 | $4.5 | $5.1 | $9.5 | $17.2 | $32.4 |

1. **Duration.** The report treats a momentary interruption as 5 minutes. Momentary interruptions (at or below the sustained threshold) and sustained interruptions of 5 minutes or less take the momentary cost. Between 5 minutes and 16 hours, the cost is interpolated linearly in hours between the table's durations. The report truncates its estimates at 16 hours and does not cover interruptions of 24 hours or more, so a longer interruption keeps the 16-hour cost. The page counts these interruptions, because their cost is likely understated.
2. **Customer class.** The outage file and the feeder do not say which class each meter belongs to. Each customer interruption therefore takes the share-weighted average of the three class costs. For example, with 80% residential and 20% small C&I customers, a 1-hour interruption costs 0.8 × $5.1 + 0.2 × $647 = $133.48 per customer.
3. **Dollar year.** Every cost is multiplied by the dollar-year multiplier. The default of 1 reports 2013 dollars.
4. **Total.** The recorded cost is the sum over interruptions of the number of affected customers times the cost per customer. The FLISR cost uses the customers left without service after switching. Avoided cost is the difference.

The page labels these costs as estimates and states the method, the class shares, the multiplier and any replaced tables.

### FLISR comparison

The model estimates restoration independently for each fault. It reuses the result for repeated faults on the same line within a run.

1. Match `Object Name` to a feeder line. Start with the original feeder topology, including electrical parent connections. Resolve numbered GridLAB-D objects and their references. Include closed sectionalizers. Exclude links marked open and devices with no conducting phases. For banked switches, reclosers and sectionalizers, a majority of open phases opens the entire bank. Fuses and individually operated devices retain per-phase states.
2. In radial mode, open the nearest available switching device on the path from each source to the fault. Consider ties between powered and unpowered sections. Reject any tie that would reconnect either fault endpoint and undo the trial cuts for that tie.
3. If both ends of the faulted line are isolated from all sources, exclude affected meters that still have a path to a source after switching. Keep every recorded interruption for an unknown line or an unsuccessful isolation. A meter needs a conducting path on every phase specified for it. A split-phase meter needs the primary phase of its service transformer. If a link omits its phases, assume it carries all three. Keep any meter the model cannot match to a powered node.
4. With OpenDSS selected, convert the GridLAB-D feeder using the voltageDrop solver. Solve the original feeder and each distinct combination of opened devices and closed ties. A restored meter must have more than 1 volt on every required phase or both split-phase legs before the event and after switching. Unknown meter names receive no credit. The model stops if a power flow fails.
5. Recalculate all five indices using the remaining interruptions and the same study period. Recorded interruption counts and costs always come from the CSV.

### Synthetic fault generation

Both methods need Start, Finish, Location, Component Type and Fault Type. They preserve meter IDs as text and skip rows with no location, no component type or a blank or `None` fault type when sampling and fitting durations. Recorded metrics still include all rows. Each generated fault gets a start time sampled from the input's Start values, and a cause and fault type sampled in proportion to their observed frequency on that component type.

- The Simple Method copies the Location, Component Type and Meters Affected of one input row, choosing each combination as often as it occurs in the input. Its faults therefore sit exactly on input outage locations.
- The Lattice Method lays an N x N grid over the bounding box of the input outages, plus 5% on each side. It weights each grid point by 1 / (distance to its 4th-nearest input outage), samples a point, and projects it onto the nearest feeder line segment, including the endpoints. With fewer than four events it uses the farthest available neighbor. If any grid points have zero neighbor distance, they share all the probability equally. The model associates records with a feeder line using Object Name when it matches the component type, or the nearest line of that type within 0.0001 degrees. It takes Meters Affected from the first record on the projected line. If that line has no record, it uses the nearest line of the same type with a record, measured from the projected location.

Durations are drawn in one of these ways, depending on Duration Distribution Generator:

- resampled from the input (Input Durations);
- from one of ten SciPy distributions fitted to durations in seconds. The model selects the smallest chi-squared statistic across equal-probability bins or the smallest Kolmogorov-Smirnov distance. It samples the nonnegative portion of that fit. When all durations are equal, it uses the observed duration.
- from a normal distribution whose mean is the average of the median durations conditioned on the selected combination of cause, time and location (Dependent Normal Distributions). Equivalent numeric coordinates share their location history even when the CSV uses different decimal precision. For the Lattice Method, location conditioning uses all durations observed at the nearest historical location. Its standard deviation is divided by 100, so the generated durations stay close to that mean.

The generated faults are drawn on the map and on their own timeline as set by Data to be Graphed, and their indices are computed with the base formulas.

## Assumptions and Limitations

- The dollar comparison depends on the supplied rates or on the LBNL averages. It excludes synthetic faults. The LBNL costs are national averages from surveys that 10 utilities fielded between 1989 and 2012, with no data from the Northeast or mid-Atlantic. They are not appropriate for resilience planning or outages of a day or more. Prefer your own utility's survey values when you have them.
- ICE costs use one customer mix for every interruption. They do not use the season, time of day or region of each outage, or the size of each customer.
- Number of Customers is entered by hand. It is not counted from the feeder.
- The indices and the major-event screen assume complete reporting within the study period and one constant customer count. The default period assumes the file covers every day of its first and last years. Set the period to the days the file really covers before using the results for regulatory reporting.
- The map filters change only the map, apart from the Lattice Method's use of the Component Type Filter.
- Both checks assume immediate switching. The OpenDSS option tests energization at a single operating point. It does not establish acceptable service voltage, thermal capacity or protection coordination. The tie CSV supplies no impedance, so an added tie acts as a closed switch.
- The example includes numeric meter lists that do not match feeder meter names and two rows listing `earthquake` in the meter column. The model retains those entries as interruptions in both tables. Check meter identifiers before interpreting the results.
- Synthetic fault generation:
  - With Data to be Graphed `1`, generated faults are not shown anywhere.
  - Their indices are only printed to the server log.
  - The Lattice Method uses straight segments and Euclidean distance in longitude and latitude. If no line of the projected type has a matching outage, the generated meter list is empty.
  - The Lattice Method uses line types present in both the feeder and the outage file. Choose **All Components** to include every matching type. If no selected type matches, the model skips fault generation and explains why in place of the generated timeline. The recorded outage metrics and timeline remain available.
- The map needs internet access to load Leaflet from unpkg.com and tiles from OpenStreetMap.

## Related Models

- [smartSwitching](Models-~-smartSwitching.md) (deprecated) simulates faults in GridLAB-D or OpenDSS to estimate the reliability change from adding one recloser. Its outage CSV uses the same `Start`, `Finish` and `Location` columns.
- [voltageDrop](Models-~-voltageDrop.md): its fault option injects a single fault and reports the protective device response and the voltages and currents it leaves.
- [restoration](Models-~-restoration.md): experimental model that computes switching and restoration controls and reliability indices for networked microgrids.
