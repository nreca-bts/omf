## Introduction

The outageResilience model answers one planning question: given a feeder, which capital investments (hardening, undergrounding, vegetation work, reclosers and fuses, switches and their automation, tie lines, backup generation, storage and solar) keep customers, especially critical loads, energized through outages, and at what cost?

It works by guess and check. The user states what fails (an outage history, declared scenarios, or failure rates) and what could change where (candidate investments with unit costs). For every candidate the model works out which customers each outage would still interrupt and for how long, prices those interruptions, weights them by how often the outages happen, and compares the outage cost avoided each year with the candidate's annualized cost. The candidates come back ranked. The model can also suggest candidates, size backup systems with REopt, build one portfolio with a greedy search, and export the problem for a mixed-integer solver.

It is meant to take over from the outage code spread over resilientDist (Gen 1), the outage-record models such as outageCost, smartSwitching and flisr (Gen 1.5), and newResDist (Gen 2). Those models stay in omf; the tests check this model against their numbers where they are sound (see [Testing](#testing) and [Where the pieces came from](#where-the-pieces-came-from)).

## How it works

```
Feeder + Customers + EventSet + candidate Portfolios
        -> Evaluator: for each portfolio and each event
             1. line work cuts the event's rate (events a year) by the effectiveness for its cause
             2. the extent engine decides which loads are out, from when to when
             3. backup generation and storage carry the loads they serve for as long as they last
             4. indices (SAIFI, SAIDI, CAIDI, MAIFI, ASAI) and the cost model's dollars, times events a year
        -> economics against the baseline (no changes): annualized cost, avoided cost, B/C, NPV, payback
        -> ranked report, targets met or missed, map
        -> optimizer (optional): proposes the next portfolios to the same evaluator
```

Each step is a small family of classes in `models/outageResilience.py`, so a step can be replaced without touching the others:

| step | classes | contract |
| --- | --- | --- |
| circuit | `Feeder` | the circuit as a tree rooted at the source: loads below any element, protective devices and their zones (`zones()`), switches, lengths, coordinates, load shapes, existing generation |
| customers | `Customers` | customers, class and critical weight per load |
| events | `HistoryRecord`, `DeclaredScenario`, `RateModel` (all `EventSource`), collected in an `EventSet` | `OutageEvent`s: failed element or elements, minutes, cause, events a year |
| candidates | `LineWork`, `ProtectiveDevice`, `Automation`, `TieSwitch`, `BackupDER` (all `Mitigation`), grouped in `Portfolio`s | cost, and how the candidate changes the `NetworkState` (the feeder as a portfolio leaves it; the `Feeder` itself never changes) |
| extent | `ZoneExtent`, `DownstreamExtent`, `PowerFlowExtent`, `RecordExtent` (all `ExtentEngine`) | `LoadStatus`: each load's interruptions in one event, with start and end |
| cost | `DamageFunction`, `LostLoadValue`, `UtilityCost`, `CriticalLoadValue` (all `CostModel`) | `price(status, event)`: dollars for one event's `LoadStatus` |
| indices | `reliabilityIndices`, `majorEventDays` | IEEE 1366 indices from a table of interruptions |
| search | `ManualChoice`, `GreedySearch`, `REoptMultiOutage`, `MILPSearch` (all `Optimizer`) | `propose(candidates, results)`: the portfolios to evaluate next |

`LoadStatus` is a table of interruptions (load, start, end, in minutes from the event's start), not a loads x hours matrix, because hours cannot hold a two-minute blink or a five-minute switching time. `toMatrix()` and `fromMatrix()` convert to and from the matrix form at any time step, so an engine that works in time steps can feed the same indices and costs.

## Inputs

Every input is defined once, in the `INPUTS` registry at the top of the model file, with its type, default, lower and upper bound and help text. The form is generated from the registry, and `readInputs` checks every value against it before the run starts.

### Circuit and protection

**Circuit** - edited or imported in the circuit editor. OpenDSS circuits get every feature. GridLAB-D circuits are read for their topology, protective devices (fuses, reclosers, sectionalizers, switches), line lengths and loads; they get no power-flow checks, no written circuits and no LPNORM export. Outage files, scenarios and candidates refer to the circuit's element, bus and load names; a `line.` / `transformer.` / `load.` prefix is optional. A circuit with no loads connected to its source stops the run with the reason.

**Outage Extent** - how the model decides who loses power:

- *Protection zones* (default). A permanent fault is cleared by the nearest protective device above the failed element (the source when there is none), so that device's whole zone goes out. The faulted section is everything still connected to the failed element once the switches and devices around it open. The faulted section stays out for the whole outage; the loads between the device and the faulted section come back once the section's upstream switch is opened and the device recloses (after the manual switching time, or the automated time if that switch is automated); loads cut off beyond the faulted section come back only through a tie whose other end is energized. A momentary fault is cleared by the nearest breaker or recloser above it, and its whole zone sees a momentary interruption.
- *Downstream only*. Only the loads below the failed element go out (the MicrogridUP and newResDist assumption); protective devices are ignored, ties still restore branches beyond switches.

When the outage history names the device that operated (`protective_device`), that device clears the fault, unless a candidate adds a device between it and the fault. Elements that fail together are planned one by one; a tie restores a branch only once its far end is back from the other failures.

**Manual Switching Time** - minutes for a crew to open an isolating switch or close an existing tie. Blank means nobody switches manually.

**Existing ties** - normally open lines in the circuit (`enabled=false`, or opened with an `open` command) between two energized buses are ties: after a fault they pick up cut-off branches once the tie is closed and the branch isolated, after the manual switching time or an automation candidate's time.

**Check Restorations with Power Flow** - when yes (OpenDSS circuits), every tie restoration is confirmed with an OpenDSS snapshot: failed element and isolating switch open, tie closed. The tie restores the branch only when every one of its load buses is energized (above 0.05 per unit, newResDist's test) and at or above the **Minimum Restored Voltage**, and no line or transformer is loaded above the **Maximum Loading** that was not already so before the outage. The circuits and their results are kept as `tiecheck_<n>.dss`, `tiecheck_<n>_voltages.csv` and `tiecheck_<n>_capacity.csv`.

**Protective Devices** - a table (`device,element`) of breakers, reclosers, fuses, sectionalizers and switches at the upstream end of an element. The model already finds switches in the circuit, its `Fuse`, `Recloser` and `Relay` objects (or GridLAB-D's fuse, recloser, sectionalizer and switch objects), and a fuse cutout on every service transformer (a winding under the **Service Transformer Voltage**; 0 turns that off); rows here add to or override those, and `none` removes one. Breakers and reclosers reclose; fuses and sectionalizers clear permanent faults below them; every device and switch can be opened to isolate a faulted section. The bundled iowa240 circuit has no protection of its own, so the defaults put a reclosing breaker at each feeder head (`cb_101`, `cb_201`, `cb_301`) and fuses on five laterals. When outages are cleared at the source for lack of devices, the report says how many.

**Underground Line Keywords** - words that mark a line as underground when they appear in its line code or name. GridLAB-D underground lines, and components the outage history calls `underground_line`, are always underground.

### Outages

Events from all three sources are evaluated together.

**Outage History** - a CSV of past outages, one row per outage. Each outage counts as 1 / (Years of Record) events a year; when Years of Record is blank it is taken from the first and last outage dates.

| column (aliases) | meaning |
| --- | --- |
| `component_name` (`ComponentAff`, `Object Name`) | the failed element or load; several names (separated by spaces, commas, semicolons or +) failed together |
| `time_of_outage_start`, `time_of_outage_end` (`Start`, `Finish`) | the outage duration is their difference |
| `duration_min` | used when there are no times |
| `cause_of_outage` (`Cause`) | free text, folded into a cause category by keyword (whole words): vegetation, wildlife, weather, flood, equipment, vehicle, scheduled, unknown |
| `category` | the cause category, when the keywords would get it wrong |
| `meters_affected` (`Meters Affected`, `customers_affected`) | load, meter or bus names in any list format (`a b`, `a, b`, `[a, b]`), or a number of customers (optional) |
| `protective_device` | the device that operated (optional) |
| `events_per_year` | a rate for this row alone (optional) |
| `component_type` | shown in the tables; `underground_line` marks the component as underground |
| `component_age` (months), `last_vegetation_trim` | shown in the outage statistics by cause and component type |

This is the newResDist format plus `protective_device`, `category` and `events_per_year`; MicrogridUP's (`ComponentAff, Start, Finish, Duration_min, Meters Affected`) and outageCost's (`Object Name, Start, Finish, Cause, Meters Affected`) files work too. Outages that name components not in the circuit are skipped with a warning.

**Use Recorded Meters** - when yes, for outages with `meters_affected` the baseline is the record itself: every recorded load is out for the recorded duration. A candidate shortens a recorded load's outage by the minutes the extent engine says the candidate saves that load, so a candidate is never credited with the difference between the record and the model. When the record gives a number of customers, the extent engine's loads stand in for them, scaled to that number.

**Momentary Threshold** - interruptions this long or shorter are momentary. IEEE 1366 uses 5 minutes.

**Failure Rates** - outages that are not in the history, as a table: `component_type` (overhead_line, underground_line, transformer, switch), `cause`, `failures_per_year`, `per` (mile or unit), `repair_hours` (mean), `repair_hours_sd` and `temporary_share`. Every matching element fails failures_per_year x (its miles, or 1) times a year. The temporary share of those faults clears by reclosing (a one-minute interruption). The rest last the repair time, a lognormal with the given mean and standard deviation that enters as three events at its 10th, 50th and 90th percentiles with 30%, 40% and 30% of the rate (Swanson's rule), because outage costs do not grow in proportion to duration. There are no random draws. The history and the rates add up, so the rates should cover only what the history leaves out.

**Declared Scenarios** - risks that are not in the history, one row each: `element,cause,duration_hours,events_per_year`. Elements separated by spaces become separate events with the same rate; elements joined with `+` fail together in one event; `below:<element>` names every line at or below an element and `bbox:lon1,lat1,lon2,lat2` every line with an end inside the box. `events_per_year` is a number, or `nri:<hazard>` for the FEMA National Risk Index's annualized frequency of a hazard in the circuit's census tract, optionally times the share of those hazards that cause the failure (`nri:SWND*0.05`). Hazards: AVLN, CFLD, CWAV, DRGT, ERQK, HAIL, HWAV, HRCN, ISTM, LNDS, LTNG, RFLD, SWND, TRND, TSUN, VLCN, WFIR, WNTW. The tract is the **Census Tract** input, else it is looked up from the circuit's coordinates (internet connection needed).

### Customers

**Customer File** - a CSV with `load_name`, `customers` (the count behind the load), `customer_class` (`residential` or a business type: manufacturing, construction, finance, public, retail, utilities, mining, services, agriculture) and optionally `critical` (yes/no, or a weight). The restoration model's customer file (`Customer Name, Season, Business Type, Load Name`) also works; a file with one row per customer and no count is counted by rows. Loads not in the file are residential with (average kW / Average kW per Residential Customer) customers, at least one. The bundled iowa240 file uses the restoration model's business types and spreads about 1,120 customers over the residential loads in proportion to their demand.

**Load Data** - optional hourly kW for a year, 8760 rows with one column per load (MicrogridUP's `loads.csv`; a column of hour numbers is ignored, duplicate names and values that are not numbers stop the run). Listed loads use it instead of the circuit's load shapes. Without it a load uses its `yearly` or `daily` loadshape, else the circuit's `default` loadshape, else a flat shape; `useactual` shapes are read as kW, and `interval`, `minterval` and `sinterval` set the step.

**Critical Loads** - load names, each optionally followed by a colon and a weight (`hospital:10,school:2`); tick them in the list under the box or type them. Their outages are reported separately (critical customer-hours, weighted), a backup system can be set to carry only them, and the **Value of a Critical Customer-Hour** can price them.

### Candidate investments

One row per mitigation: `candidate,mitigation,element,params,unit_cost,fixed_cost,life_years`. Rows with the same candidate name are one portfolio. `params` holds `key=value` pairs; every mitigation accepts `om_per_year` (yearly O&M, $). Capital = unit_cost x quantity + fixed_cost. Blank costs and lives take the **Default Unit Costs** table's. A candidate with a row that cannot be read is left out whole. Rows that start with `#` are ignored. The names the older models use (`undergrounding`, `vegetation_clearance`, `backup_generation`, ...) are accepted.

| mitigation | element | quantity (unit) | params | effect |
| --- | --- | --- | --- | --- |
| `underground`, `vegetation`, `harden` | lines (names, `below:`, `bbox:`) | total length (ft) | `effectiveness` overrides the table's nonzero entries | cuts the events-a-year of outages on those lines by the effectiveness for each cause |
| `recloser`, `fuse`, `sectionalizer`, `switch` | lines or transformers | count | | a new device at the upstream end of each element |
| `automation` | switches and existing ties (or lines for new switches) | count | `switch_minutes` (default 2) | operating the switch takes switch_minutes instead of the manual time |
| `tie` | two buses | length (ft) | `length_ft` (default: distance between the buses), `switch_minutes` (5), `automate_isolation` (yes), `linecode` | a normally open tie line with an automated switch that picks up cut-off branches |
| `generator` | load names, or one line that isolates an island | kW | `kw`, `fuel_gal`, `min_turndown`, `gal_per_kwh`, `fail_to_start`, `mttf_hours`, `serves=critical`, `island=yes`, `use_existing=no`, `bus` | backup generation carrying the listed loads (a transfer switch at each) or the island's loads |
| `battery` | as generator | kWh | `kw`, `kwh`, `soc_init` (1), `soc_min` (0.2), `efficiency` | as generator |
| `solar`, `wind` | as generator | kW | `kw`, `shape` (a loadshape of the circuit, per unit) or `capacity_factor` (0.2 solar, 0.3 wind) | output that lowers what the generator and battery must carry, and charges the battery |
| `reopt` | as generator | one system | `max_gen_kw`, `max_batt_kw`, `max_batt_kwh`, `max_solar_kw` (0 = none, the default), `fuel_gal`, `voll`, cost overrides | REopt sizes the generator, battery and solar; the row becomes rows of those sizes |

Eligibility, after the restructure deck's mitigation table: undergrounding and vegetation work apply to overhead lines; reclosers and hardening to lines, switches and transformers. Elements a mitigation does not apply to are left out of the row with a note.

Backup rows of the same candidate and element form one system. With `island=yes` the island is found from the listed loads: the smallest part of the feeder that holds them all, below one switch point. Generation, solar and storage already inside an island join its system at no cost (generators with fuel for **Fuel on Hand at Existing Generators** hours).

**Line Work Effectiveness** - the fraction of failures prevented on covered lines, by cause category. The defaults are assumptions to replace with the utility's own:

| mitigation | vegetation | wildlife | weather | flood | equipment | vehicle | scheduled | unknown |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| underground | 1.0 | 1.0 | 1.0 | 0 | 0 | 0.9 | 0 | 0.5 |
| vegetation | 0.8 | 0 | 0.3 | 0 | 0 | 0 | 0 | 0.1 |
| harden | 0.5 | 0.8 | 0.5 | 0 | 0.3 | 0.2 | 0 | 0.3 |

**Default Unit Costs** - placeholders inside the restructure deck's ranges (vegetation $3-5/ft, undergrounding $350-990/ft for primary lines, recloser $5,000-30,000): vegetation $5/ft, undergrounding $350/ft, recloser $30,000.

**Suggest Candidates** - the model proposes candidates from the outages and the eligibility rules: line work for every element that failed, where its type and causes allow it, with a first estimate of what it avoids (the baseline cost of that element's outages times the effectiveness for each cause); a recloser where two or more momentary faults hit one element; a generator at each critical load that loses power. *List* shows them as rows to copy into Candidates, *Evaluate* also evaluates them, *None* skips them.

**Search** - *None* evaluates each candidate as written. *Greedy* also builds one portfolio: it repeatedly adds the candidate with the largest ratio of extra outage cost avoided to annualized cost, while that ratio is at least 1 and the capital stays within the **Budget**.

**Export for MILP Solvers** - writes `lpnorm_export.json`: the circuit, one scenario per sustained outage (`disable_lines`, plus `weight` in outages a year and `duration` in hours) and the candidates (`can_harden`, `can_add_switch`, new lines and generators with their costs) in the LPNORM format that LANL's RDT and PowerModelsDistributionRDT read. The model does not run those solvers. Quantities are in RDT's units; PowerModelsDistributionRDT needs them per-unitized first.

### Costs and economics

**Customer Cost Model**

- *Damage function* - interruption cost per customer and interruption by class, average demand, season and duration: the Lawton et al. (LBNL, 2003) survey curves carried by the microgridControl and restoration models (`customerCost1`), scaled by the **Damage Function Dollar Multiplier** (1.78 for October 2025 dollars). Every interrupted customer is priced, momentary ones included, once per interruption. It differs from `customerCost1` in five places: outages longer than 25 hours extend the last hour's slope; business types outside the survey's nine use the all-business average (not the public sector's); residential customers always use the residential season ratios (not the large-business ones above 10 kW); sizes between the survey's are interpolated in one step; and one typo in the source table (16000 instead of 160000 at 3 hours for 5000 kW customers) is fixed.
- *Value of lost load* - $/kWh of energy not served, at each load's average demand.

**Utility costs** are added to either: the margin on energy not sold ($/kWh), crew cost per hour of each sustained outage, and parts per sustained outage. **Value of a Critical Customer-Hour** adds a price on critical loads' time without power, times their weights.

**Economics** - annualized cost = capital x CRF(discount rate, life) + O&M, where CRF = r(1+r)^n / ((1+r)^n - 1). Avoided cost = the baseline's expected outage cost a year - the portfolio's. Net benefit = avoided - annualized cost; B/C = avoided / annualized cost; NPV = net benefit x the present value of $1 a year over the analysis period; payback = capital / (avoided - O&M).

### Backup power

Backup systems ride through an outage for as long as they last: a port of REopt.jl's outage simulator (`simulate_outage`, v0.59.2) runs the served loads' profile, less solar and wind, in 15-minute steps, generator first and battery for the rest, from the outage's start hour. An outage without a start time is tried from every hour of the day (24 hours spread over the year when a shape is yearly). A generator fails to start with the **Generator Failure to Start** probability and fails while running with probability 1 - exp(-hours / **Generator Mean Time to Failure**), taken to happen halfway through the outage; each of those outcomes is evaluated with its probability. An island rides through only faults outside it (not on the line whose switch bounds it, and not below it).

**REopt sizing** (mitigation `reopt`) uses REopt.jl's multiple-outage mode where omf's REopt is installed: REopt gets the served loads' hourly demand, the lengths and shares of the outages that interrupt them in the baseline (tried around the loads' peak in each quarter of the year), the technologies' costs and size limits, and a value of lost load times the number of those outages a year. Unless the row gives `voll`, the value of lost load is what the cost model in use charges those loads per kWh on average, so that REopt weighs outages as the evaluator does. A run takes about half a minute per system. Solar needs an internet connection (PVWatts).

### Targets and report

**Targets** are pass/fail flags on the results, not constraints: critical load served per outage (% of its energy), load served per outage, SAIDI and SAIFI. A portfolio that misses a target is still evaluated and ranked.

**Rank Portfolios By** - benefit/cost ratio (default), net benefit, or outage cost avoided.

**Outages on the Map** - the number of outages, largest first, that get their own map columns.

## Outputs

- **Warnings** - skipped rows, unknown names, outages cleared at the source, and notes such as ties that fail the power-flow check.
- **Candidate Portfolios** - annualized cost against outage cost avoided for every candidate, ranked, with capital, net benefit, benefit/cost ratio, NPV, payback, critical customer-hours and the targets met or missed.
- **Reliability** - SAIFI, SAIDI, CAIDI, MAIFI, ASAI and customer-minutes a year for every portfolio, with and without major event days (IEEE 1366's 2.5 beta method on the recorded outages' daily SAIDI).
- **Greedy Search** - the candidates in the order the search added them, with each step's marginal ratio.
- **Candidate Costs** - the bill of materials: quantity, unit cost, capital and annualized cost of every mitigation row.
- **Suggested Candidates** - the rows the model proposes, with their estimates, and the same rows as text to copy.
- **Backup Power** - each backup system against its loads: peak and average demand, sizes, hours of fuel and storage, hours survived from different start hours, and the share of start hours that survive each outage length.
- **Critical Loads** - minutes a year each critical load is expected to be without power, by portfolio.
- **Outage Statistics** - the recorded outages' customer-minutes by month, baseline against any portfolio; outages, customer-minutes and cost a year by cause and by component type, with the components' mean age and time since the last vegetation trim.
- **Protection Zones** - per protective device, the lines whose faults it clears and who loses power when it operates.
- **Outage Map** - the circuit colored by each load's expected outage minutes per customer-year. The map's color menu switches to the minutes each portfolio avoids (`outage_minutes_by_load.csv`), the customer-minutes a year caused by faults on each element (`fault_impact_by_element.csv`), the candidate sites (`candidate_sites.csv`), and one file per portfolio (`extent_<n>_<portfolio>.csv`) with a column per outage: who is on, out, restored early, momentary or saved by the portfolio, and which element failed.
- **Outage Events** - one row per event for the portfolio chosen in the dropdown: events a year after line work, the device that cleared it, customers out, momentary customers, customer-minutes, each critical load's minutes out, cost per event and expected cost a year.
- **Raw files** - `results_portfolios.csv`, `results_mitigations.csv`, `results_events.csv` (every event x portfolio), `results_critical_loads.csv`, `results_zones.csv`, `results_interruptions_baseline.csv` (the baseline's interruptions, one row per event and load), the coloring files, `circuit.dss`, one `circuit_<n>_<candidate>.dss` per candidate with its devices, ties and backup equipment written in (backup equipment disabled, since it runs only in outages), the tie checks, REopt's inputs and results, and `lpnorm_export.json`.

## Extending the model

- **A new input** - add an entry to `INPUTS`; the form field, its default and its bounds follow.
- **A new mitigation** - subclass `Mitigation`: `quantity()` for pricing and `apply(state)` to change the `NetworkState` (devices, automated switches, ties, backup systems, line work). Register it in `MITIGATION_CLASSES`, `DEFAULT_COSTS_CSV` and, when it applies only to some components, `ELIGIBILITY`.
- **A new extent engine** - subclass `ExtentEngine` and return a `LoadStatus` from `status(event, state)`, e.g. a PowerModelsONM restoration per event (`LoadStatus.fromMatrix` takes its time steps). `ZoneExtent.tieWorks` is the hook `PowerFlowExtent` uses to add physics to the topology.
- **A new event source** - subclass `EventSource`.
- **Optimization** - subclass `Optimizer`: `propose(candidates, results)` returns the portfolios to evaluate next and sees every result so far, so a knapsack, a genetic search or a solver's design can be dropped in beside `GreedySearch`.

## Limitations

- The extent engine works on the circuit as a radial tree from the source; closed loops are treated as normally open ties (with a warning).
- Faults are either momentary or permanent by their duration; there is no fault-current or protection-coordination study. Service transformers are assumed fused. A sectionalizer is treated as clearing faults below it; the blink its recloser gives the customers above it is not counted.
- Restoration chains are not modeled: a tie picks up a branch only when its far end is energized, not through another restored branch.
- Line work removes a share of failures; it does not change repair times. Backup systems start without delay. Energy not served uses each load's average demand.
- Damage function values are survey averages; they dominate results where commercial customers are out for hours.
- GridLAB-D circuits: topology, devices, lengths and loads only; load shapes are flat.
- Not built: PowerModelsONM as an extent engine, running a mixed-integer solver, a map widget for drawing vulnerable areas (the `bbox:` selector stands in for it), and tagging recorded outages with weather records (major event days come from the record itself).

## Testing

`python -m omf.models.outageResilience` runs `_tests()`: the input registry and the form; cause folding and list parsing; the circuit reader on the bundled iowa240 circuit, on a GridLAB-D co-op feeder with fuses (Olin Barre) and on IEEE 8500 with its Fuse objects; every event source; the extent engines, including a check of the topology against OpenDSS (the loads OpenDSS leaves dead when a device opens are the device's zone); the design deck's three user stories (vegetation clearance, undergrounding for repeated weather outages, a recloser for repeated momentary faults); ties, automation and the power-flow limits; backup power; record mode; targets; the searches and the ranking; suggestions; the written circuits; the LPNORM export; REopt sizing (where REopt is installed); and full model runs through the framework (defaults, the other options, a GridLAB-D circuit, a circuit that cannot be used).

Parity with the older models: SAIFI, SAIDI, CAIDI, MAIFI and ASAI equal `outageCost.stats` on the same record, and the damage function equals `restoration.customerCost1` wherever both follow the survey.

`omf.runAllTests` (the CI workflow) discovers `_tests()`. `outageResilience._writeTestData()` regenerates the bundled `static/testFiles/outageResilience/outage_history.csv` (25 synthetic outages over 2023-2025 shaped for the user stories) and `customers.csv`. The record is made without the model's extent engine: the device that operated comes from networkx's shortest path, and the meters affected are the loads OpenDSS leaves without voltage when that device opens, less about one in twenty.

## Where the pieces came from

| piece | from |
| --- | --- |
| outage history format, cause categories, eligibility rules, cost ranges | the restructure deck and newResDist (Gen 2); MicrogridUP `microgridup_resilience` and outageCost formats (Gen 1.5) |
| protection zones, fuses, reclosers, sectionalizers | smartSwitching and faultAnalysis (Gen 1.5), without GridLAB-D |
| isolation and tie restoration | flisr (Gen 1.5), with switching times and voltage and loading limits |
| power-flow check of restorations | newResDist's critical-load power-flow review (Gen 2) |
| declared scenarios, candidate vocabulary, LPNORM export | resilientDist's damage scenarios and upgrade options (Gen 1) |
| failure rates and repair-time distributions | smartSwitching (Gen 1.5) |
| reliability indices | outageCost `stats` (IEEE 1366) |
| load status table and matrix | restoration's load status map |
| customer damage function | microgridControl and restoration `customerCost1` |
| utility outage costs | smartSwitching `valueOfAdditionalRecloser`, microgridControl `utilityOutageTable`, with the units put right |
| backup survival, sizing | REopt.jl `simulate_outage` and multiple-outage mode; failure to start after `backup_reliability` |
| island finder, hourly load file, existing generation, bill of materials, input registry, feasibility bounds | MicrogridUP |
| hazard frequencies | FEMA National Risk Index file of resilientCommunity |
| map coloring files | resilientCommunity and newResDist |

Left behind: the GFM/RDT/GridLAB-D solver chain (resilientDist), GridLAB-D event generation and reliability objects (smartSwitching, faultAnalysis), PowerModelsONM as a requirement (microgridControl, restoration), DER-CAM and the relay-setting optimizer (microgridPlan), wind rasters and fragility curves. They need unmaintained or uninstallable toolchains; the `Optimizer` and `ExtentEngine` seams are where a solver can come back.
