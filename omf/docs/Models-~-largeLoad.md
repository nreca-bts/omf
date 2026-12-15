## Large load interconnection screen

Use **largeLoad** when a customer such as a data center asks to connect a large new load at a feeder bus and you want a first answer: how many MW fit there before a voltage or thermal limit is reached, which element sets that limit, and whether the requested size fits. An optional transmission screen asks the same question of a MATPOWER case under single branch outages.

This is a steady-state screening study. It does not model dynamics, motor starting or flicker, short-circuit current or protection, harmonics, or voltage, transient or small-signal stability, and it does not size upgrades. A passing result identifies a candidate for a detailed system impact study, not firm capacity.

### Run the example

1. Open **New Model → largeLoad**. The example screens a 1 MW load at power factor 0.95 at bus `675` of the IEEE 13 node feeder, searching from 0 to 3 MW. It also screens the same load at bus 7 of the MATPOWER `case9` network, searching from 0 to 200 MW. The feeder is `omf/static/examples/large-load/ieee13-opendss.omd`, converted from `omf/solvers/opendss/ieee13.clean.dss`. The network is `omf/static/examples/transmission/case9.m`.
2. Click **Run Model**. The summary gives:
   - **Distribution:** a limit of about 0.408 MW. At 0.410 MW the regulator transformer `reg3` reaches 100.02% of its 1,666 kVA rating, so the requested 1 MW does not fit. The table of violations with no added load lists the regulator output bus `rg60` at 1.056 pu and transformer `xfm1` at 118% of its 500 kVA rating. These fail before any load is added, so they are reported, not screened.
   - **Transmission N-1:** a limit of about 50.0 MW. Above it, opening branch 6 (buses 7–8) overloads branch 5 (buses 6–7, 150 MW rateA). Outages of branches 1, 4 and 7 split the network and are not screened.
3. To use an hourly shape, choose **Hourly file** under **Load shape** and run again. The example file `data-center-and-feeder-hourly.csv` has a `feeder` column copied from `omf/static/examples/loads/texas-hourly-demand.csv` and an illustrative `facility` column: full load in every hour except 75% in the feeder's 50 highest hours. Two hours are checked at each size: hour 4792 (feeder peak, facility 75%) and hour 4265 (feeder 92%, facility 100%). The limit rises to about 0.545 MW of facility peak, again set by `reg3`, in hour 4792. The model then solves all 8,760 hours of the file at that limit, finds no new violation in any of them, and reports the limit as checked in every hour. The requested 1 MW has new violations in 196 hours.

### Inputs

| Input | Field | Default | Behavior |
| --- | --- | --- | --- |
| Requested load (MW) | `requestedMW` | 1 | Peak real power of the facility. Both screens test it. |
| Power factor | `powerFactor` | 0.95 | Magnitude 0.5 to 1. Positive is lagging, negative leading. Used by the distribution screen only. |
| Screen the feeder | `runDistribution` | yes | Turn off to run only the transmission screen. |
| Feeder | `feederName1` | ieee13 | An OpenDSS feeder. **Edit** opens it in the circuit editor. |
| Candidate bus | `candidateBus` | 675 | OpenDSS bus name without phase numbers such as `.1.2.3`. |
| Largest load to test (MW) | `maxTestMW` | 3 | Upper end of the feeder search. At least the requested load. |
| Minimum and maximum voltage (pu) | `minVoltage`, `maxVoltage` | 0.95, 1.05 | Applied at every checked bus. See [Voltage limits](#voltage-limits). |
| Screen every primary bus | `screenAllBuses` | no | Also find the limit at every bus from 1 kV to 34.5 kV and color the map by it. Slower: each primary bus adds about 17 sizes to the search. See [Run time](#run-time). |
| Load shape | `loadShape` | flat | **Flat** checks the requested load at the feeder peak. **Hourly file** reads the CSV below. |
| Hourly load shape (.csv) | `loadShapeDataFileName` | the example file | A header row with a `facility` column and, optionally, a `feeder` column, then 24 to 8784 hourly rows of nonnegative numbers. Other columns are ignored. Each column is divided by its own maximum. The search checks at most 50 load points at each size, and by default the candidate bus's limit is then checked in every hour; each hour that fails that check becomes another load point, beyond the 50; see [Hourly shapes](#hourly-shapes). |
| Check the limit in every hour | `verifyHours` | yes | With an hourly shape, solve every hour of the shape at the candidate bus's limit, and search again below it if an hour fails. See [All-hours check](#all-hours-check). Turn it off only where it takes too long, as on a feeder the size of IEEE 8500, where each check takes most of an hour (see [Run time](#run-time)), or where hours of the shape do not solve in OpenDSS, which stops the check (see [All-hours check](#all-hours-check)). |
| Screen a transmission case | `runTransmission` | yes | Turn off to run only the distribution screen. |
| Transmission case (.m) | `transmissionCaseDataFileName` | case9.m | A MATPOWER version 2 case with literal tables, or an OMF network (`.omt`) file. |
| Transmission bus | `transmissionBus` | 7 | MATPOWER bus number where the load connects. |
| Dispatch | `transmissionDispatch` | DC-N1 | **DC power flow** (the slack bus supplies the added load) or **DC optimal power flow** (needs a `gencost` row for every online generator). |
| Largest load to test (MW) | `transmissionMaxTestMW` | 200 | Upper end of the transmission search. At least the requested load. |

A saved study that lacks any of these inputs runs with the defaults above.

### Distribution screen

The model writes the selected feeder for OpenDSS with the same checked translation as [feederFlexibility](Models-~-feederFlexibility.md#scope-and-checks) and [feederQuality](Models-~-feederQuality.md) (`omf.solvers.opendss.flexibility.circuit_commands`). Only object definitions with inline data, the voltage bases and the base frequency reach OpenDSS. The feeder's other `set` options and its `solve`, `calcvoltagebases`, `export`, `show` and `plot` commands are left out, as the model sets snapshot mode and fills in missing voltage bases itself. A feeder that runs script commands such as `redirect`, `compile` or `save`, reads shape or array data from files, uses user models or trace files, saves shapes or meters, or names a property its OpenDSS object does not have stops the run with a message that names the problem. When OpenDSS rejects a line, the message gives its line number in `largeLoadCircuit.dss` instead of OpenDSS's own text. The model compiles the circuit again for every solve, so regulator taps and switched capacitors start from the same state at every size. Regulators and capacitor controls then act as in an OpenDSS snapshot solution.

The new load is a constant-power load (OpenDSS `model=1`) with `status=fixed`, held at constant power from 0.7 to 1.3 pu. At a three-phase bus it is a three-phase delta load, as a large customer is normally served through its own transformer. At a two-phase bus it is connected line to line, and at a single-phase bus line to neutral. A two-phase bus is assumed to be two phases of a three-phase system, so a split-phase 120/240 V secondary is not supported.

Each solve checks:

- **Voltage** at every energized phase node of every bus whose nominal voltage is at most the 34.5 kV class, including secondary buses.
- **Line loading** as the higher terminal current in percent of `normamps`, but only for lines whose `normamps` is stated on the line or on its linecode. OpenDSS gives other lines a default of 400 A, which is not a rating, so the page lists those lines as unchecked. Switches are not checked. The IEEE 13 example states no line ratings.
- **Transformer loading** as the highest winding 1 phase current in percent of the nameplate kVA current. Transformers that model regulators are checked the same way.

A check that already fails with no added load, in any checked hour, cannot set the limit. It is listed separately with its value with no added load and at the limit, so you can see whether the load makes it worse. This also keeps a regulator tap step at a bus that is already out of range from setting the limit.

#### Voltage limits

The defaults are ANSI C84.1-2020 Range A service voltage limits for 120–600 V systems: 114 V to 126 V on a 120 V base, or 95% to 105% of nominal. Applied at primary buses, they stand in for the service voltage of customers served through distribution transformers. For service above 600 V, Range A is 97.5% to 105% of nominal: 12,870 V to 13,860 V for a 13,200 V system. If the facility takes primary service, enter 0.975 as the minimum. It then applies at every checked bus. The standard is not freely available. These limits were checked against utility publications that reproduce it: Con Edison specification EO-2096 (2024), section 7.0, and PG&E's Voltage Tolerance Boundary guide.

#### Search

The model solves 13 evenly spaced sizes from 0 to the largest load to test. It then bisects the interval that ends in the first violation until the bracket is narrower than 1/1000 of the largest load tested, and solves the size one such step below the low end. If that size fails, the search starts again below it. The limit is the low end of the final bracket: a size with no new violation, whose next tested size above fails and whose size one step below passes. The page shows the first failing size and the binding constraint, which is the violation farthest past its limit at that size: voltage in percent of nominal, loading in percent of rating.

Bisection assumes violations, once they appear, persist at larger sizes. Regulator tap steps break that assumption: a tap step raises voltage, which lowers the current of constant-power loads, so a line can be overloaded at one size and within its rating at a slightly larger one. The check one step below the limit catches such a window when it ends within one step of the limit. A window that appears and clears elsewhere between two tested sizes is still missed. The model also tests the requested size directly. The page warns when that test contradicts the search: the requested size fails although it is at or below the limit, or passes although it is at or above the first failing size. Review the margin chart in that case. A requested size between the limit and the first failing size was not decided by the search, so its own test decides whether it fits.

#### Hourly shapes

The feeder model's loads are taken as the feeder peak. In each checked hour the model scales every existing load by the `feeder` column (with OpenDSS `loadmult`) and sets the new load to the requested size times the `facility` column. Without a `feeder` column, the facility peak is checked at the feeder peak.

Rather than solve all 8,760 hours at each size, the search checks only the hours that no other hour exceeds in both feeder load and facility load: the frontier. Voltage drop and loading increase with both loads, so the worst hour would be one of these. Capacitor or regulator controls can make a different hour worse. For example, with the example file at bus `611` of the IEEE 13 node feeder, the frontier's limit is 0.141 MW, but hours 4767, 4864, 4866 and 4887, which are off the frontier, are undervoltage at bus `611` at that size. The [all-hours check](#all-hours-check) catches such hours at the candidate bus. The limit is in MW of facility peak.

The frontier is short when the facility load is steady, rises with feeder load, or takes few distinct values. The example file's facility runs at full load except for 75% in the feeder's 50 highest hours, so it has two frontier hours. It is long when the facility sheds load as feeder load rises, as a flexible data center or crypto-mining load on demand response does. Then nearly every hour is on it. To bound the run time, the model checks at most 50 load points at each size:

- A frontier of 50 hours or fewer is checked hour by hour.
- A longer frontier is merged. The feeder peak hour and the facility peak hour are still checked as they are. The frontier hours between them are split into the fewest runs of neighboring frontier hours whose feeder load and facility load each vary by at most a tolerance: the smallest multiple of 0.1% of peak that leaves at most 50 points. Each run is checked once, at the highest feeder load and the highest facility load in the run, and is labeled by the hour in the run with the highest feeder load. The other hours in a run can fall anywhere in the year. That point is at or above every hour in the run in both loads. If voltage drop and loading only rose with load, as the frontier assumes, merging could lower the limit but not raise it, by an amount that depends on the excess: a merged point has up to that much more feeder load and facility load than an hour it stands for. Regulator taps and switched capacitors break that assumption, and merging leaves more hours to it than the frontier does: the extra load at a merged point can move a regulator up a tap and raise the voltage, so an hour the point stands for can fail at a size the point passes. See the example below. The all-hours check solves those hours too at the candidate bus. A violation found at a merged point is reported as at the merged point for its labeled hour and the number of other frontier hours it stands for.

The page and `allOutputData.json` (under `distribution`) give the number of rows (`shapeRows`), frontier hours (`frontierHours`), hours not checked because another hour matches or exceeds them in both loads (`hoursDominated`), load points checked at each size, including any hours the all-hours check added (`hoursChecked`), merged points (`mergedPoints`) and the frontier hours they stand for (`hoursMerged`), and the most a merged point exceeds an hour it stands for, in per unit of each column's peak (`mergeExcess`). `hours` lists each checked point with the number of frontier hours it stands for (`covers`).

For example, take the example file's `feeder` column with a facility that falls from full load at the feeder minimum to half load at the feeder peak, written to six decimals. 8,633 of the 8,760 hours are on the frontier. Solving each of them at every size took 17 to 20 minutes on the IEEE 13 node feeder. The search instead checks 48 points, merged with an excess of at most 1.5% of peak. At bus `675` it finds the same limit as the full frontier, 0.816 MW of facility peak, set by `reg3` in the feeder peak hour, which is checked as it is, and the all-hours check finds no hour that fails at it: about 10 seconds in all. At bus `611` the merged points give 0.195 MW, but 5 frontier hours fail at that size when checked one by one (undervoltage at bus `611` of 0.9490 pu in hour 4769). The merged point that stands for those hours has enough extra load to put regulator `reg3` one tap higher than in hour 4769, which raises the voltage at bus `611` to 0.9549 pu. The all-hours check finds these hours, and the limit it reports at bus `611` is 0.177 MW (below).

#### All-hours check

With an hourly shape, the model checks the candidate bus's limit in every hour of the shape, unless **Check the limit in every hour** is off. It solves every hour at the limit with the checks the search uses: a violation counts in an hour unless its check already fails with no added load at a load point the search checks (as above), or in that hour itself. Hours with the same feeder and facility load are solved once. If an hour fails, each failing hour becomes a load point of its own, never merged, and the search runs again below the limit: every size it already tested is checked at the new points, the highest size that passes all of them is the new low end, and the bisection and the check one step below the limit run as before. If an added hour fails a check with no added load that no load point failed before, that check leaves the screen, and the search starts again from the evenly spaced sizes. The model then checks the new limit in every hour, and so on, for at most 5 all-hours checks. A limit reached that way is reported as checked in every hour. A limit of zero adds no load, so it adds no new violation in any hour and needs no check. If the fifth check still finds a failing hour, the model adds those hours, searches once more, and reports that limit as not checked in every hour: it passes every load point checked, including every hour that failed a check, but it was not solved in every hour, so it can still be too high.

The model also solves every hour at the requested size, so the page says whether the requested load has a new violation in any hour, and in which hours. Once every hour is solved, the merged points, which stand above the hours they cover, no longer decide whether the requested load fits.

An hour that fails at the limit or at the requested size is solved again with no added load. If it does not solve in OpenDSS then either, the run stops with an error that names the hour, as it does for a load point that does not solve with no added load, and says to check the feeder at that hour's load or to turn the check off. The model cannot tell whether such an hour fails because of the added load. For example, the IEEE 8500 node feeder converted from `ieee8500-unbal_no_fuses.clean.dss` does not solve with no added load at feeder loads of 80% of peak or less: tested in steps of 2.5% of peak, it solves from 82.5% to 100%, and from 30% to 80% its controls reach OpenDSS's limit of 10 control iterations. 8,248 of the example file's 8,760 hours have a feeder load of 80% of peak or less. At bus `l3270814`, with 48 rows of the example file (the two frontier hours and hours 1 to 46), the run stopped with this error after about 35 seconds; with the check off, it gave a limit of 0 MW in 15 seconds.

The check covers the limit and the requested size only. Sizes below the limit, such as the size one step below it that the search tests, were tested only at the load points, not in every hour, and, as without an hourly shape, sizes below the limit can fail. The limits at other buses with **Screen every primary bus** are not checked in every hour.

On the IEEE 13 node feeder, with a largest load to test of 3 MW:

| Bus | Load shape | Limit from the search | Limit checked in every hour | All-hours checks | Hours added |
| --- | --- | --- | --- | --- | --- |
| `675` | the example file | 0.545 MW | 0.545 MW | 1 | none |
| `675` | the facility that sheds load (above) | 0.816 MW | 0.816 MW | 1 | none |
| `611` | the example file | 0.141 MW | 0.122 MW | 4 | 9 (4767, 4864, 4866 and 4887, then 4768, 4769, 4790 and 4865, then 4815) |
| `611` | the facility that sheds load | 0.195 MW | 0.177 MW | 3 | 8 (4769, 4790, 4864, 4866 and 4887, then 4768, 4815 and 4865) |
| `652` | the example file | 0.084 MW | 0.076 MW | 2 | 165, most on June to August afternoons |

At bus `611` each added hour failed with undervoltage at bus `611`, and at bus `652` with overvoltage at bus `675`, at a size that passed every hour the search checked. At bus `611`, a search that checked every hour of the example file at each size gave 0.117 MW, set in hour 4817, and one that checked every frontier hour of the shedding facility gave 0.170 MW. Both are below the limits checked here, and they do not contradict each other: with the example file, hour 4817 fails at 0.1175 to 0.1185 MW, but every size from 0.119 MW to 0.1225 MW passes every hour, and 0.123 MW fails hour 4815. Regulator taps can make a size below a limit fail, and bisection finds a size where a violation appears, not the lowest one.

`allOutputData.json` gives the check under `distribution.verification`: `verified` (true when the limit was checked in every hour), `rounds` (all-hours checks of the limit), `maxRounds` (5), `solves` (power flows the check of the limit added, including the new searches), `hours` (rows of the shape), `levels` (distinct load levels solved in each check), `limitBeforeMW` (the search's limit before the check), `added` (each added hour, with the check that added it, the size it failed at (`mw`), its loads, the number of hours with the same loads (`sameLoads`) and its worst violation), and `requested` (`passed`, the number of hours with a new violation at the requested size (`hoursFailed`), those hours as runs of consecutive hours (`failedRanges`), the 10 worst violations and the solves). The `hours` list marks each added load point with the check that added it (`added`). The summary row gives `verified` too. With a flat load, or with the check off, there is no `verification`.

#### Every primary bus

With **Screen every primary bus**, each bus from 1 kV to 34.5 kV is screened with 7 evenly spaced sizes, the same bisection and the same load points as the candidate bus, without the hours the candidate bus's all-hours check added. These per-bus limits are not checked in every hour: with an hourly shape, an hour off the frontier, or an hour a merged point stands for, can fail at a bus's limit. For example, the table gives bus `611` 0.141 MW with the example file, where hours fail; checked in every hour as the candidate bus, its limit is 0.122 MW. A bus that cannot be screened, for example one with no energized phase, is listed with the reason, and the others are still screened.

#### Run time

Each size tested solves one OpenDSS power flow for each load point: one for a flat load, up to 50 for an hourly shape, plus any hours the all-hours check adds. The circuit is compiled again for every solve. The candidate bus takes about 23 sizes: 13 sweep sizes, about 7 bisection steps, the check one step below the limit, the requested size and a pass with no added load. With **Screen every primary bus**, each primary bus adds about 17: 7 sweep sizes, about 8 bisection steps, the check one step below and a pass with no added load. The number of solves is about

load points × (23 + 17 × primary buses)

and the run time is that number times the time of one solve, which grows with the size of the feeder. Measured on the IEEE 13 node feeder, which has 14 primary buses, on a shared 4-core test machine, at about 5 to 11 ms per solve:

| Load shape | Load points | Candidate bus only | Every primary bus |
| --- | --- | --- | --- |
| Flat | 1 | 23 solves, under 1 second | 261 solves, about 2 seconds |
| The example hourly file, all-hours check off | 2 | 46 solves, under 1 second | 522 solves, about 4 seconds |
| A facility that sheds load at the feeder peak (above), all-hours check off | 48 | 1,104 solves, 6 to 10 seconds | 12,528 solves, about 85 seconds |

A larger feeder takes proportionally longer. For example, with 300 primary buses, 50 load points and 50 ms per solve, screening every primary bus would take about 3.5 hours, and the study shows as running until it ends. Screen the candidate bus first, and screen every primary bus with a flat load or with an hourly shape whose frontier is short.

The [all-hours check](#all-hours-check) solves every distinct load level of the shape, up to 8,784, at the limit; again at each later limit, if an hour fails; and once at the requested size. Where a level has a violation that no load point fails with no added load, it also solves that hour with no added load. Each failing check then adds a search below the limit at the new points. So a run whose limit is above zero takes at least two all-hours checks, each about as many power flows as the shape has rows. Compiling a circuit takes most of a solve on a small feeder (about 4 of 5 ms on IEEE 13), so where the only controls are regulators and capacitor controls, the check compiles the circuit once and, before each hour, puts back the transformer taps and capacitor steps those controls set and restarts OpenDSS's solution, so every hour starts from the circuit as compiled. The results are equal, to the last bit, to compiling the circuit for each hour; the tests check this with capacitor controls switching. A circuit with other controls or elements that can keep a state between solves, such as relays, fuses, switch controls, inverter controls, generators, PV or storage, is compiled for every hour. Measured on the same shared machine:

| Feeder and shape | Search | Each all-hours check | Whole run |
| --- | --- | --- | --- |
| IEEE 13, the example hourly file, bus `675` | 46 solves, 0.3 seconds | 8,759 solves, about 2 seconds (40 to 50 seconds if compiled for every hour) | 17,760 solves, 4.6 seconds |
| IEEE 13, the facility that sheds load, bus `675` | 1,104 solves | 8,759 solves, about 2 seconds | 18,629 solves, 9.7 seconds; 62.7 seconds with every primary bus |
| IEEE 13, the example hourly file, bus `611` (4 checks of the limit) | 46 solves | about 2 seconds | 52,897 solves, 13.5 to 15 seconds |
| Iowa 240 (`iowa240.clean.dss.omd`, 241 primary buses), the example hourly file, bus `bus3043`, largest load 3 MW | 44 solves, 1.0 second | 8,759 solves, 42.5 to 50 seconds (about 26 ms for each hour if compiled for every hour, in a separate measurement) | 73.5 to 88 seconds |
| IEEE 8500 (converted from `ieee8500-unbal_no_fuses.clean.dss`, 2,520 primary buses), the example hourly file, bus `l3270814` | 44 solves, 13.9 seconds, with the check off; limit 0 MW | 314 ms for each hour that solves, measured on the 20 hours of highest feeder load, so about 46 minutes for 8,759 hours: it has a relay, so it is compiled for every hour (85 ms an hour if compiled once) | would stop with an error after solving every hour, because most hours do not solve (measured with 48 rows; see [All-hours check](#all-hours-check)) |

At the 50 ms per solve of the example above, a check compiled for every hour takes about 7.3 minutes, and a run with a limit above zero at least twice that. On a feeder the size of IEEE 8500, turn **Check the limit in every hour** off, read the limit as not checked in every hour, as the page then says, and check the hours of concern in a detailed study.

### Transmission screen

The model reads the case with `omf.solvers.transmission`: a MATPOWER version 2 file with literal tables, without executing any MATLAB code, or an OMF `.omt` network. To use a CGMES/CIM network, import it in the [transmission](Models-~-transmission.md) model's editor and download the `.omt` file.

The requested MW is added to the bus's real power demand. The model then runs the [transmission](Models-~-transmission.md) model's DC planning code without changing it:

- **DC power flow** solves the DC base case. The slack generator supplies the added load, whatever its `Pmax`. The page flags generators outside their MW limits at the screen's limit.
- **DC optimal power flow** dispatches generators at least cost with PYPOWER's interior point solver, within generator limits and branch `rateA`. When no feasible dispatch exists, that size fails.
- The **N−1 screen** opens each in-service branch in turn at the base dispatch, with no corrective redispatch. It compares absolute DC flow with `rateA` on the remaining rated branches. Outages that split the network are listed and not screened. A branch with a `rateA` of 0, which MATPOWER reads as unlimited, is never checked; the page counts these branches, and a case with no rated in-service branch is refused because the screen would check nothing.

The same search finds a limit: a size with no new overload, with all branches in service or after an outage, whose next tested size above has one. With DC power flow, the added load changes every flow in proportion, so an overload, once it appears, stays at larger sizes, and no size below the limit fails. With DC optimal power flow, redispatch can make an overload appear and clear again as the load grows, so sizes below the limit can fail. For example, with `case9` given linear generator costs (bus 3's generator cheapest, then bus 1's), no generator minimums and branch 3 (buses 5–6) rated 60 MW, load at bus 5 overloads branch 3 after the outage of branch 9 from about 64 MW, and redispatch clears that overload again at about 100 MW. With 600 MW as the largest load to test, the evenly spaced sizes miss that window and the limit is about 136 MW. If the requested size is in that window, the page warns that its own test disagrees with the limit. Overloads present with no added load are listed and not screened.

### Outputs

- **Screening summary:** for each screen, the location, requested MW, limit, binding constraint and whether the requested load fits. A limit shown as ≥ means no violation was found up to the largest load tested. With an hourly shape and **Check the limit in every hour** on, the limit says whether it was checked in every hour; with the check off, the distribution screen says it was not.
- **Distribution screen:** the connection used, the limit and first failing size, a chart of the voltage and thermal margins against added load, the new violations at the first failing size and at the requested size, the violations with no added load, and the lines that state no rating. With an hourly shape, the number of hours checked at each size and why the others were not, whether the limit was checked in every hour, the limit before that check, the hours each all-hours check added and why, whether the requested size has a new violation in any hour and in which hours, and a table of the load points checked with the number of frontier hours each stands for. With every primary bus screened, a table of the limit at each bus.
- **Map:** the feeder colored by each bus's minimum voltage at the limit, or by its load limit when every primary bus is screened. The same values are in `largeLoadBuses.csv` in the feeder editor's color file format: a header row, then one row per bus with its name in the first column:

  ```csv
  bus,minimum voltage at limit (pu),maximum voltage at limit (pu),load limit (MW)
  675,0.958992,1.042,0.544922
  ```

  The last column appears only when every primary bus is screened. To load the file into another copy of the feeder, use **Edit > Color circuit...** in the circuit editor.
- **Transmission screen:** the limit and first failing size, a chart of the highest branch loading with all branches in service and after the worst outage against added load, the new overloads at the first failing size and at the requested size, and the result of every outage at the limit.
- `largeLoadCircuit.dss` is the feeder as written for OpenDSS, after the checks above.

### Assumptions and limitations

- Each screen solves single snapshots: the feeder peak, or at most 50 load points of an hourly shape at each size, plus any hours the candidate bus's all-hours check adds, and, with that check on, every hour of the shape at the candidate bus's limit and at the requested size. It does not simulate a year with controls that carry over from hour to hour, load growth, or other queued projects.
- With an hourly shape, the search takes the hours it does not check, those off the frontier and those in a merged point, to be no worse than the points it checks. Regulator taps and switched capacitors can make them worse: at bus `611` of the IEEE 13 node feeder, the search's limit was 11% to 15% above the limit checked in every hour. The all-hours check closes this for the candidate bus's limit, unless it is turned off or reaches 5 checks, and the page says which. The limits of **Screen every primary bus** are not checked in every hour and can be too high. See [All-hours check](#all-hours-check).
- The two screens are separate. The transmission case does not include the feeder, and the feeder's source is an ideal voltage source behind its stated impedance.
- The new load draws constant power at a fixed power factor. It has no motor, inverter or harmonic model.
- The DC approximation ignores losses, voltage and reactive power. The N−1 screen covers branch outages only, uses `rateA` only, and does not redispatch after an outage.
- Lines without a stated ampacity are not checked. Check their ratings before relying on a feeder result.
- Results depend on the regulator, capacitor and source data in the feeder. Compare the base voltages with field measurements before using a limit.

### Related Models

- [hostingCapacity](Models-~-hostingCapacity.md): the corresponding screen for generation added at feeder buses.
- [transmission](Models-~-transmission.md): AC and DC power flow, DC optimal dispatch and the N−1 branch screen this model reuses, plus a single-size check of an added load.
- [workPlan](Models-~-workPlan.md): schedules feeder upgrades for load growth and new loads.
