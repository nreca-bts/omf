## Introduction

The transmission model answers the question: on a given transmission network, what voltage does each bus settle at, and what net real and reactive power does each bus draw or inject? It is intended for users who want a quick steady-state AC or DC power flow on a small MATPOWER-style case that they can build, import or edit in the OMF's graphical transmission editor.

The power flow is solved with [PYPOWER](https://github.com/rwl/PYPOWER), a Python port of [MATPOWER](https://matpower.org/). The network is stored in the OMF as a JSON network file (`.omt`), converted to MATPOWER-format bus, generator and branch tables, and solved with PYPOWER's `runpf` using the selected settings. Older versions of this model ran MATPOWER through Octave, and later pandapower.

## Walkthrough

### Running the example

1. On the OMF home page, choose **New Model** and then **transmission**, and give the model a name.
2. The new model contains a 9-bus example network named `case9`. It is copied from `omf/static/SimpleNetwork.json` into the model folder as `case9.omt`. It is the MATPOWER `case9` test system: 9 buses (345 kV base), 3 generators and 9 branches, on a 100 MVA system base. Bus 1 is the slack (reference) bus.
3. Optionally click **Open Editor** to view or change the network (see below).
4. Click **Run Model**.

### Network editor

The **Network** input is an **Open Editor** button. It opens the OMF transmission editor in a new browser tab. In the editor, the **Add** menu adds a Bus, Line or Generator; clicking an object opens a table where its values can be edited and saved, and where it can be deleted (buses can also be moved). The **Edit** menu has **Find...** and **Anonymization...**. The name of the current network is shown next to the button and is stored in the hidden field `networkName1` (default `case9`).

The editor's **File** menu (not shown to non-administrators on public models) has **Save**, **Rename**, **New Blank Network...**, **Download .omt File**, and two importers:

- **MATPOWER case file (.m).** Give the network a name and choose the file. Only version 2 of the MATPOWER case format is supported; a file with no recognizable case data is rejected with "The .m file does not contain any valid data." A version 1 case can be converted to version 2 with MATPOWER's `loadcase` and `savecase` functions. The importer reads literal bus, generator and branch matrices with space, tab or comma separators. It does not run MATLAB code or import generator cost data. An imported network replaces the existing one in the model.
- **CGMES/CIM files** (`.xml`, `.rdf` or `.zip`; CGMES version 2.4.15 or 3.0). These are converted to the OMF network format through pandapower. If the files carry no bus coordinates, the OMF generates a layout for the network (MATPOWER imports are always given a generated layout).

The model always runs the network (`.omt` file) that is stored in the model folder.

### Inputs

The simulation settings control the PYPOWER solve.

| Input | Field | Default | Behavior |
| --- | --- | --- | --- |
| Algorithm | `algorithm` | NR | AC method. Choose Newton-Raphson, fast-decoupled XB or BX, or Gauss-Seidel. The latter methods can require more iterations. |
| Model | `model` | AC | AC solves bus voltage magnitudes and angles. DC solves only angles and real power, assumes 1 pu magnitude and ignores the AC settings. |
| Tolerance | `tolerance` | 1e-8 | Positive per-unit convergence tolerance for the AC method. |
| Iteration | `iteration` | 10 | Positive integer iteration limit per AC solve. |
| Reactive Power Limits | `genLimits` | 0 | Leave limits off (0), convert all violating voltage-controlled buses simultaneously (1), or convert the bus with the largest violation first (2). |

The read-only fields Model Type, User, Created and Run Time are filled in by the OMF.

### Outputs

**Powerflow Voltage (P.U.) Map.** A static image of the network drawn at the bus coordinates stored in the editor. Each bus is a circle colored by its solved voltage magnitude in per unit, using the color scale on the right (dark purple is the lowest voltage in the case and yellow the highest; the scale is set by the minimum and maximum bus voltages of this run, not by fixed limits). DC runs color the buses by solved angle in degrees. Light gray circles indicate offline buses. Gray squares mark online generation and black lines show in-service branches.

![transmissionPUMap](images/transmissionPUMap.jpg)

**Detailed Powerflow Results.** A table with one row per bus, in the order the buses are stored in the network file (not necessarily sorted by number). Generators and branches are not listed.

- **Component Name**: `bus` followed by the bus number minus one, as earlier versions of this model numbered buses from zero: `bus0` is MATPOWER bus 1, `bus1` is bus 2, and so on.
- **Voltage (PU)**: solved voltage magnitude in per unit.
- **Angle (degrees)** is measured against the current reference bus.
- **Real Power (MW)**: net real power demand at the bus: load plus shunt minus generation. Positive values are net load; negative values are net injection (for example a generator bus).
- **Reactive Power (MVAr)**: net reactive power demand at the bus, with the same sign convention, in MVAr.

Values are shown unrounded. A bus that is isolated (type 4), or that in-service branches do not connect to the slack bus, shows dashes for voltage and angle and zero net demand. DC runs show a dash for reactive power throughout.

## Methodology

1. The model reads the selected `.omt` network file in the model folder, falling back to the only file when the saved name is stale. This JSON file holds MATPOWER-style `bus`, `gen` and `branch` tables, `baseMVA` and `mpcVersion`.
2. `omf.transmission.netToPpc` converts `baseMVA` and the `bus`, `gen` and `branch` tables to a PYPOWER case: arrays in MATPOWER column order. No case file is written.
3. Buses that in-service branches do not connect to a slack bus (MATPOWER bus type 3) with an in-service generator are taken out of service. If no such slack bus exists, the run fails with an error. As in MATPOWER, the branches and generators of every bus out of service, whether cut off or isolated (type 4), are left out of the power flow.
4. PYPOWER runs the selected solver. An AC solve starts from the stored voltages and retries once from 1 pu and 0 degrees if needed. Generators at voltage-controlled buses should share a voltage setpoint. The slack generator balances real power. If only energized slack buses remain, the AC model calculates their injections directly from their voltage setpoints and angles. Branches use the MATPOWER pi model, including line charging on branches with taps or phase shifts.
5. When enabled, reactive limits apply to the combined capability of online generators at each PV or slack bus. A bus outside its range switches to fixed real and reactive power at the applicable bound. The model solves again until no violations remain. If the slack bus reaches a limit, another voltage-controlled bus on the same island must be available to take over. The report lists converted buses by their MATPOWER numbers.
6. The table reports bus voltage, angle and net demand. The map uses the network editor coordinates. For the default example the slack generator supplies 71.95 MW in AC and 67 MW in lossless DC.

With the default AC settings the results match those of the earlier pandapower version of this model to about 1e-6. They differ where pandapower converted the network differently from MATPOWER: it turned line charging on a branch with a tap ratio or phase shift into transformer magnetizing current, put the tap of a transformer entered from its low-voltage bus on the wrong side, kept lines to an isolated bus energized from their other end, and let only the first generator listed at a bus control its voltage, even when that generator was out of service.

## Assumptions and Limitations

- Bus voltages, angles and net power are reported. Branch flows, branch loading, losses, generator dispatch and convergence information are not shown. If the power flow does not converge, the run fails with an error instead of producing results.
- No voltage limits are checked; out-of-range voltages are not flagged.
- The map is a static PNG drawn from editor coordinates, not a geographic map.
- The MATPOWER importer splits bus, generator and branch rows on tab characters. A case file whose rows are separated only by spaces is not read correctly and the import can fail without an error message. A version 1 case file is not read correctly, because the importer looks for the `mpc.bus`, `mpc.gen` and `mpc.branch` tables of the version 2 format.
- The model runs entirely on the OMF server and needs no internet access.

## Related Models

- [voltageDrop](Models-~-voltageDrop.md): power flow and voltage map for a distribution feeder rather than a transmission network; its fault option shows the protective device response to a fault on a distribution circuit and the voltages and currents it leaves.
- [hostingCapacity](Models-~-hostingCapacity.md): distribution-level study of how much DER a feeder can accept before voltage or thermal limits are reached.
