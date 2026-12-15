## Introduction

The transmission model answers the question: on a given transmission network, what voltage does each bus settle at, and what net real and reactive power does each bus draw or inject? It is intended for users who want a quick steady-state AC or DC power flow on a small MATPOWER-style case that they can build, import or edit in the OMF's graphical transmission editor.

The power flow is solved with [PYPOWER](https://github.com/rwl/PYPOWER), a Python port of [MATPOWER](https://matpower.org/). The network is stored in the OMF as a JSON network file (`.omt`), converted to MATPOWER-format bus, generator and branch tables, and solved with PYPOWER's `runpf` for power flow or `rundcopf` for optimal dispatch. Older versions of this model ran MATPOWER through Octave, and later pandapower.

## Walkthrough

### Running the example

1. On the OMF home page, choose **New Model** and then **transmission**, and give the model a name.
2. The new model contains a 9-bus example network named `case9`. OMF builds `case9.omt` from `omf/static/templates/default-network.json` with the generator costs from PYPOWER’s case9, matched by bus number. It is the MATPOWER `case9` test system: 9 buses (345 kV base), 3 generators and 9 branches, on a 100 MVA system base. Bus 1 is the slack (reference) bus.
3. Optionally click **Open Editor** to view or change the network (see below).
4. Click **Run Model**.

### Network editor

The **Network** input is an **Open Editor** button. It opens the OMF transmission editor in a new browser tab. In the editor, the **Add** menu adds a Bus, Line or Generator; clicking an object opens a table where its values can be edited and saved, and where it can be deleted (buses can also be moved). The **Edit** menu has **Find...** and **Anonymization...**. The name of the current network is shown next to the button and is stored in the hidden field `networkName1` (default `case9`).

The editor's **File** menu (not shown to non-administrators on public models) has **Save**, **Rename**, **New Blank Network...**, **Download .omt File**, and two importers:

- **MATPOWER case file (.m).** Give the network a name and choose the file. The importer reads version 2 cases with literal bus, generator, branch and optional generator cost matrices. Columns can be separated by spaces, tabs or commas. Bus numbers must be unique nonnegative integers. Each branch and generator must reference existing buses. Use bus types 1–4 and branch status 0 (offline) or 1 (online). The importer generates a network layout and replaces the selected network in the model. Generator cost data stays with each unit for export. Only the optimal power flow options use it.
- **CGMES/CIM files** (`.xml`, `.rdf` or `.zip`, CGMES version 2.4.15 or 3.0). Pandapower converts the network to OMF format. OMF keeps supplied bus coordinates and generates positions for any missing buses. Check these positions in the editor before using the diagram.

The model always runs the network (`.omt` file) that is stored in the model folder.

### Inputs

The simulation settings control the PYPOWER solve.

| Input | Field | Default | Behavior |
| --- | --- | --- | --- |
| Algorithm | `algorithm` | NR | AC method. Choose Newton-Raphson, fast-decoupled XB or BX, or Gauss-Seidel. The latter methods can require more iterations. |
| Model | `model` | AC | AC solves bus voltage magnitudes and angles. DC solves only angles and real power, assumes 1 pu magnitude and ignores the AC settings. Three additional DC options support economic dispatch and branch outage screening. |
| Tolerance | `tolerance` | 1e-8 | Positive per-unit convergence tolerance for the AC method. |
| Iteration | `iteration` | 10 | Positive integer iteration limit per AC solve. |
| Reactive Power Limits | `genLimits` | 0 | Leave limits off (0), convert all violating voltage-controlled buses simultaneously (1), or convert the bus with the largest violation first (2). |

The read-only fields Model Type, User, Created and Run Time are filled in by the OMF.

### DC planning options

Select a study under **Model**. All three options require one connected network with a single slack bus and an online generator there. Mark intentionally disconnected buses as type 4. Check that each in-service branch has nonzero reactance and that its continuous rating (`rateA`) is correct. The branch table shows signed MW flows from the first bus to the second. The DC approximation compares absolute MW with the MVA rating. A zero rating means the branch has no thermal constraint and its loading percentage is unknown.

- **DC N−1 screening** (`DC-N1`) solves the regular DC base case. It then opens each active line or transformer separately, with parallel circuits treated as individual outages. Each trial starts from the base dispatch. The slack balances changes in shunt demand. The report gives the most heavily loaded remaining rated branch, every branch above 100% and the number with no rating. An islanded outage gets a separate flag and no flow estimate. Review unrated and unsolved cases separately.
- **DC optimal power flow** (`DC-OPF`) minimizes the total hourly cost of online units with PYPOWER’s interior point solver. It enforces active power balance, generator `Pmin` and `Pmax`, branch `rateA` limits and branch angle bounds. A pair of zero angle limits disables the constraint. A lone zero remains a bound. The report shows the optimized generator MW and total cost in the units of the input curves. The map and bus results use this dispatch. The saved network remains unchanged.
- **DC optimal flow + N−1** (`DC-OPF-N1`) optimizes the base case once and screens outages at that dispatch. An overload identifies a case for further study. The optimization does not enforce post-outage constraints or schedule corrective actions.

For optimization, give every online generator a MATPOWER active `gencost` row. A linear row such as `2 0 0 2 20 0` charges 20 per MWh. A convex quadratic row `2 0 0 3 a b c` gives an hourly cost of `a P² + b P + c` at P MW, with a nonnegative quadratic coefficient. The solver ignores startup, shutdown and reactive power costs in this single snapshot. Missing or unsupported costs, infeasible generation limits and failed optimization stop the study with an error. Older networks without costs can still use plain power flow and N−1 screening.

For a quick check, run **DC optimal flow + N−1** on a new case9 example. The generators at buses 1, 2 and 3 supply about 86.56, 134.38 and 94.06 MW. Together they serve 315 MW at a cost of 5,216.03 per hour. Three of the nine single-branch outages split the network.

### Large load interconnection

In a DC planning mode, enter **New load bus** (`projectBus`, the MATPOWER bus number) and **Additional load (MW)** (`projectMW`). For example, select **DC optimal flow + N−1**, enter bus 5 and 50 MW, and run case9. Bus 5 now draws 140 MW and system demand rises from 315 to 365 MW. Blank or zero additional load leaves the original study unchanged.

The model solves the original and proposed cases without editing the network file. Headroom is the branch rating minus absolute flow in the DC approximation. A negative value indicates an overload. The report flags branches at their ratings and generators outside their MW limits. With optimization, the report compares hourly dispatch costs and stops if it cannot find a feasible solution. Without optimization the slack supplies the added load. The map, bus table and any outage screen use the proposed load.

This is a steady-state screen at one demand level. It does not size upgrades, establish firm interconnection capacity or estimate construction costs. Check voltage, reactive demand, available fault current and protection separately.

To find a load limit at a bus against new N−1 overloads, and to screen a feeder bus for the same load, use [largeLoad](Models-~-largeLoad.md).

### Outputs

**Powerflow Voltage (P.U.) Map.** A static image of the network drawn at the bus coordinates stored in the editor. Each bus is a circle colored by its solved voltage magnitude in per unit, using the color scale on the right (dark purple is the lowest voltage in the case and yellow the highest; the scale is set by the minimum and maximum bus voltages of this run, not by fixed limits). DC runs color the buses by solved angle in degrees. Light gray circles indicate offline buses. Gray squares mark online generation and black lines show in-service branches.

![transmissionPUMap](images/transmissionPUMap.jpg)

**Detailed Powerflow Results.** A table with one row per bus, in the order the buses are stored in the network file (not necessarily sorted by number). The MATPOWER bus column identifies each bus by its original number. Separate DC planning tables use the network’s generator and branch keys and the original MATPOWER bus numbers.

- **Component Name**: `bus` followed by the bus number minus one, as earlier versions of this model numbered buses from zero: `bus0` is MATPOWER bus 1, `bus1` is bus 2, and so on.
- **Voltage (PU)**: solved voltage magnitude in per unit.
- **Angle (degrees)** is measured against the current reference bus.
- **Real Power (MW)**: net real power demand at the bus: load plus shunt minus generation. Positive values are net load; negative values are net injection (for example a generator bus).
- **Reactive Power (MVAr)**: net reactive power demand at the bus, with the same sign convention, in MVAr.

Values are shown unrounded. A bus that is isolated (type 4), or that in-service branches do not connect to the slack bus, shows dashes for voltage and angle and zero net demand. DC runs show a dash for reactive power throughout.

## Methodology

1. The model reads the selected `.omt` network file in the model folder, falling back to the only file when the saved name is stale. This JSON file holds MATPOWER-style `bus`, `gen` and `branch` tables, `baseMVA` and `mpcVersion`.
2. `omf.solvers.transmission.netToPpc` converts `baseMVA` and the `bus`, `gen` and `branch` tables to a PYPOWER case: arrays in MATPOWER column order. No case file is written.
3. Buses that in-service branches do not connect to a slack bus (MATPOWER bus type 3) with an in-service generator are taken out of service. If no such slack bus exists, the run fails with an error. As in MATPOWER, the branches and generators of every bus out of service, whether cut off or isolated (type 4), are left out of the power flow.
4. PYPOWER runs the selected solver. An AC solve starts from the stored voltages and retries once from 1 pu and 0 degrees at non-reference buses if needed. For a network with transformer shifts or non-flat initial voltages, the model estimates no-load voltages from the network admittance matrix. It omits shunts and line charging only in this initial estimate. It uses their angles in place of zero starting angles. If an initial voltage projects onto its no-load phasor at half the no-load magnitude or less, the model starts that bus at the no-load voltage. This helps prevent stale starting values from steering Newton’s method to a low-voltage solution. The check affects initialization only. An energized AC branch needs nonzero impedance. A DC branch needs nonzero reactance. Generators at voltage-controlled buses should share a voltage setpoint. The slack generator balances real power. If every energized bus has a fixed voltage magnitude, the fast-decoupled methods only need to solve for angles at PV buses. If only slack buses remain, the model calculates their injections directly from their voltage setpoints and angles.
5. When enabled, reactive limits apply to the combined capability of online generators at each PV or slack bus. A bus outside its range switches to fixed real and reactive power at the applicable bound. The model solves again until no violations remain. If the slack bus reaches a limit, another voltage-controlled bus on the same island must be available to take over. The report lists converted buses by their MATPOWER numbers.
6. The table reports bus voltage, angle and net demand. The map uses the network editor coordinates. For the default example the slack generator supplies 71.95 MW in AC and 67 MW in lossless DC.

With the default AC settings the results match those of the earlier pandapower version of this model to about 1e-6. They differ where pandapower converted the network differently from MATPOWER: it turned line charging on a branch with a tap ratio or phase shift into transformer magnetizing current, put the tap of a transformer entered from its low-voltage bus on the wrong side, kept lines to an isolated bus energized from their other end, and let only the first generator listed at a bus control its voltage, even when that generator was out of service.

CIM imports retain transformer core losses and line leakage on the corresponding branch. PYPOWER and MATPOWER use equivalent shunts at the two ends, adjusted for the transformer tap. The OMF results table counts these losses on the branch so they remain visible in the net power supplied by the source. A MATPOWER export includes the equivalent shunts in the bus data for the current switch positions.

CIM imports also keep external grid real and reactive power limits. Missing bounds use pandapower's generator defaults. The reactive limit setting applies to these sources. Real power limits constrain the slack unit only in DC optimal power flow.

Each in-service HVDC link appears as two generator records, one per converter. For a 20 MW transfer with 2% proportional loss and 0.1 MW fixed loss, the sending converter draws 20 MW and the receiving converter injects 19.5 MW. Each end keeps its own voltage setpoint. The records represent a fixed operating point, so if you edit the transfer, update both ends.

## Assumptions and Limitations

- DC planning approximates active power without series losses. Check critical cases with AC power flow before making operating decisions. The outage screen covers branches only. It does not test generator outages, voltage stability, reactive limits or emergency ratings.
- No voltage limits are checked; out-of-range voltages are not flagged.
- The map is a static PNG drawn from editor coordinates, not a geographic map.
- The importer does not execute MATLAB code. For a version 1 case or a file that calculates table entries, use MATPOWER's `loadcase` and `savecase` to produce a literal version 2 case before importing.
- The model runs entirely on the OMF server and needs no internet access.

## Related Models

- [voltageDrop](Models-~-voltageDrop.md): power flow and voltage map for a distribution feeder rather than a transmission network; its fault option shows the protective device response to a fault on a distribution circuit and the voltages and currents it leaves.
- [hostingCapacity](Models-~-hostingCapacity.md): distribution-level study of how much DER a feeder can accept before voltage or thermal limits are reached.
