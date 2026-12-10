## Introduction

The transmission model answers the question: on a given transmission network, what voltage does each bus settle at, and what net real and reactive power does each bus draw or inject? It is intended for users who want a quick steady-state AC power flow on a small MATPOWER-style case that they can build, import or edit in the OMF's graphical transmission editor.

The power flow is solved with [PYPOWER](https://github.com/rwl/PYPOWER), a Python port of [MATPOWER](https://matpower.org/). The network is stored in the OMF as a JSON network file (`.omt`), converted to MATPOWER-format bus, generator and branch tables, and solved with PYPOWER's AC power flow (`runpf`) using its default settings. Older versions of this model ran MATPOWER through Octave, and later pandapower.

## Walkthrough

### Running the example

1. On the OMF home page, choose **New Model** and then **transmission**, and give the model a name.
2. The new model contains a 9-bus example network named `case9`. It is copied from `omf/static/SimpleNetwork.json` into the model folder as `case9.omt`. It is the MATPOWER `case9` test system: 9 buses (345 kV base), 3 generators and 9 branches, on a 100 MVA system base. Bus 1 is the slack (reference) bus.
3. Optionally click **Open Editor** to view or change the network (see below).
4. Click **Run Model**.

### Network editor

The **Network** input is an **Open Editor** button. It opens the OMF transmission editor in a new browser tab. In the editor, the **Add** menu adds a Bus, Line or Generator; clicking an object opens a table where its values can be edited and saved, and where it can be deleted (buses can also be moved). The **Edit** menu has **Find...** and **Anonymization...**. The name of the current network is shown next to the button and is stored in the hidden field `networkName1` (default `case9`).

The editor's **File** menu (not shown to non-administrators on public models) has **Save**, **Rename**, **New Blank Network...**, **Download .omt File**, and two importers:

- **MATPOWER case file (.m).** Give the network a name and choose the file. Only version 2 of the MATPOWER case format is supported; a file with no recognizable case data is rejected with "The .m file does not contain any valid data." A version 1 case can be converted to version 2 with MATPOWER's `loadcase` and `savecase` functions. An imported network replaces the existing one in the model.
- **CGMES/CIM files** (`.xml`, `.rdf` or `.zip`; CGMES version 2.4.15 or 3.0). These are converted to the OMF network format through pandapower. If the files carry no bus coordinates, the OMF generates a layout for the network (MATPOWER imports are always given a generated layout).

The model always runs the network (`.omt` file) that is stored in the model folder.

### Inputs

Apart from the network, the form has a **Simulation Specs** section. These fields are shown on the page and saved with the model, but the current code does not pass any of them to the power flow solver (see Assumptions and Limitations). The solver always runs with PYPOWER's defaults, which are listed in the last column.

| Input | Field | Default | Units | What the page says it does | What is actually used |
| --- | --- | --- | --- | --- | --- |
| Algorithm | `algorithm` | NR (Newton Raphson) | none | Power flow method: Newton Raphson, Fast-Decoupled (XB), Fast-Decoupled (BX), or Gauss-Seidel | Always Newton-Raphson |
| Model | `model` | AC | none | AC or DC power flow formulation | Always AC |
| Tolerance | `tolerance` | 0.00000001 | per unit P and Q mismatch (per the tooltip) | Convergence tolerance | Always 1e-8 per unit P and Q mismatch (PYPOWER's `PF_TOL`) |
| Iteration | `iteration` | 10 | iterations | Maximum solver iterations (must be a positive number) | Always 10 (PYPOWER's `PF_MAX_IT`) |
| Generation Limit | (shares the `model` field name; default stored as `genLimits` = 0) | Do not enforce | none | Whether to enforce generator reactive power limits | Never enforced |

With the default settings, the on-page values happen to match what the solver actually uses.

The read-only fields Model Type, User, Created and Run Time are filled in by the OMF.

### Outputs

**Powerflow Voltage (P.U.) Map.** A static image of the network drawn at the bus coordinates stored in the editor. Each bus is a circle colored by its solved voltage magnitude in per unit, using the color scale on the right (dark purple is the lowest voltage in the case and yellow the highest; the scale is set by the minimum and maximum bus voltages of this run, not by fixed limits). Gray squares mark buses with generators. Black lines are branches.

![transmissionPUMap](images/transmissionPUMap.jpg)

**Detailed Powerflow Results.** A table with one row per bus, in the order the buses are stored in the network file (not necessarily sorted by number). Generators and branches are not listed.

- **Component Name**: `bus` followed by the bus number minus one, as earlier versions of this model numbered buses from zero: `bus0` is MATPOWER bus 1, `bus1` is bus 2, and so on.
- **Voltage (PU)**: solved voltage magnitude in per unit.
- **Real Power (MW)**: net real power demand at the bus: load plus shunt minus generation. Positive values are net load; negative values are net injection (for example a generator bus).
- **Reactive Power (MVARS)**: net reactive power demand at the bus, with the same sign convention, in MVAr.

Values are shown unrounded. A bus that is isolated (type 4), or that in-service branches do not connect to the slack bus, shows a voltage of NaN and zero power.

## Methodology

1. The model reads the first `.omt` network file in the model folder. This JSON file holds MATPOWER-style `bus`, `gen` and `branch` tables, `baseMVA` and `mpcVersion`.
2. `omf.transmission.netToPpc` converts `baseMVA` and the `bus`, `gen` and `branch` tables to a PYPOWER case: arrays in MATPOWER column order. No case file is written.
3. Buses that in-service branches do not connect to a slack bus (MATPOWER bus type 3) with an in-service generator are taken out of service. If no such slack bus exists, the run fails with an error. As in MATPOWER, the branches and generators of every bus out of service, whether cut off or isolated (type 4), are left out of the power flow.
4. PYPOWER's `runpf` solves the AC power flow with its defaults: Newton-Raphson, tolerance 1e-8 per unit, at most 10 iterations, and generator reactive limits not enforced. It starts from the voltages stored in the network's bus table; if that does not converge, the model tries once more from a flat start (1 per unit and 0 degrees at every bus). Generators hold the voltage of the slack bus and of type 2 buses at their setpoints. If several in-service generators at a bus have different setpoints, only one of them is used (MATPOWER uses the last one listed), so give them the same setpoint. The slack bus generator makes up the power balance. Branches use MATPOWER's pi model, so line charging (`b`) counts on every branch, including branches with a tap ratio or phase shift.
5. For each bus, the solved voltage magnitude and the net power the bus draws (load plus shunt minus generation) are written to the results table, and matplotlib draws the voltage map (viridis color scale) from the bus latitude and longitude stored in the network file.

On most networks the results match those of the earlier pandapower version of this model to about 1e-6. They differ where pandapower converted the network differently from MATPOWER: it turned line charging on a branch with a tap ratio or phase shift into transformer magnetizing current, put the tap of a transformer entered from its low-voltage bus on the wrong side, kept lines to an isolated bus energized from their other end, and let only the first generator listed at a bus control its voltage, even when that generator was out of service.

## Assumptions and Limitations

- The Algorithm, Model, Tolerance, Iteration and Generation Limit inputs have no effect. Every run is an AC Newton-Raphson power flow with PYPOWER defaults. A DC power flow is not available.
- The Generation Limit drop-down uses the same field name (`model`) as the Model drop-down, so its selection is not saved; only the Model value is submitted. On reload it shows "Do not enforce".
- Only bus voltages and net bus power are reported. Branch flows, branch loading, losses, generator dispatch, voltage angles and convergence information are not shown. If the power flow does not converge, the run fails with an error instead of producing results.
- No voltage limits are checked; out-of-range voltages are not flagged.
- The map is a static PNG drawn from editor coordinates, not a geographic map.
- The Raw Input and Output Files list is not displayed on this model's output page. The generated `output.png` is written to the model folder.
- The MATPOWER importer splits bus, generator and branch rows on tab characters. A case file whose rows are separated only by spaces is not read correctly and the import can fail without an error message. A version 1 case file is not read correctly, because the importer looks for the `mpc.bus`, `mpc.gen` and `mpc.branch` tables of the version 2 format.
- If the model folder holds more than one `.omt` file, the model runs whichever one the file system lists first.
- The model runs entirely on the OMF server and needs no internet access.

## Related Models

- [voltageDrop](Models-~-voltageDrop.md): power flow and voltage map for a distribution feeder rather than a transmission network; its fault option shows the protective device response to a fault on a distribution circuit and the voltages and currents it leaves.
- [hostingCapacity](Models-~-hostingCapacity.md): distribution-level study of how much DER a feeder can accept before voltage or thermal limits are reached.
