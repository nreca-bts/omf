## Introduction

The Resilient Distribution model (`resilientDist`) is a pre-event resilience planning tool. Given a distribution feeder and a map of weather hazard intensity (for example, wind speed), it generates damage scenarios for the feeder and finds the least-cost combination of line hardening, new switches, new tie lines and new distributed generation (DG) that keeps a required share of critical and non-critical load served across those scenarios. It is intended for planners comparing resilience investments on a GridLAB-D feeder.

The model chains three external tools that are bundled with the OMF:

- [General Fragility Model](https://github.com/lanl-ansi/generalized-fragility-model) (GFM, `omf/solvers/gfm/Fragility.jar`) turns the hazard grid into line damage scenarios.
- [GridLAB-D](https://www.gridlabd.org) (a bundled legacy build in `omf/solvers/gridlabdv990/`) supplies line codes and impedances for the feeder.
- [Resilient Design Tool](https://github.com/lanl-ansi/micot-application-rdt) (RDT, `omf/solvers/rdt/micot-rdt.jar`, with the SCIP 3.1.0 libraries) solves a mixed-integer problem to choose the investments.

GFM and RDT are Java programs, so the server needs a `java` executable.

## Walkthrough

### Running the example

1. From the OMF home page, choose **New Model > resilientDist** and give the model a name.
2. The new model is filled with an example:
   - Feeder: the IEEE 13-node test feeder, copied from `omf/static/publicFeeders/ieee13.omd`. Its swing bus is `sourcenode`.
   - Weather Impacts: `omf/static/testFiles/wf_clip.asc`, a 35 x 30 grid of hazard values.
   - Candidate lists that name objects in that feeder: line `L692_675` (Non-Hardenable Lines), line `L632_671` (New Line Candidates), line `L650_632` (Switch Candidates), node `nx645` (Generator Candidates) and load `ntpmLOAD634C` (Critical Loads).
   - 3 damage scenarios, with 98% of critical load and 50% of total load to be served in every scenario.
3. Click **Run Model**. When the run finishes, the outputs appear below the inputs.

To use your own feeder, click **Open Editor** next to Feeder; the feeder editor opens in a new browser tab. In the editor you can import a feeder (GridLAB-D, Milsoft, CYME or OpenDSS) from the **File** menu, add components (for example, a new tie line to list as a New Line Candidate) with **Edit > Add new objects**, edit components, and save with **File > Save**. Then return to the model page, update the candidate lists so they name objects in your feeder, and run the model.

### Inputs

Inputs are grouped as on the page. Lists of IDs are comma-separated with no spaces (for example `L632_671,L645_646`), and each ID must match an object `name` in the feeder.

**Financial Specs**

| Input | Default | Units | Description |
|---|---|---|---|
| Line Unit Cost ($/ft) (`lineUnitCost`) | 3000.0 | $/ft | Cost per foot of building a new line. Passed to RDT as the line construction cost. |
| Switch Cost ($) (`switchCost`) | 10000.0 | $ per switch | Cost of adding a switch to a line. |
| Hardening Unit Cost ($/ft) (`hardeningUnitCost`) | 10.0 | $/ft | Cost per foot of hardening a line. |
| DG Unit Cost ($/MW) (`dgUnitCost`) | 1000000.0 | $/MW | Cost per MW of new distributed generation. (The on-page tooltip says $/ft; the value is used as $/MW.) |
| Max DG Per Generator (MW) (`maxDGPerGenerator`) | 1.0 | MW | Largest amount of new DG that can be built at each generator candidate. |
| Non-Hardenable Lines (`hardeningCandidates`) | L692_675 | list of line IDs | Lines that should not be considered for hardening. See Limitations: this list is not applied correctly. |
| New Line Candidates (`newLineCandidates`) | L632_671 | list of line IDs | Lines you drew in the feeder editor that RDT may choose to build. They are left out of the base GridLAB-D power flow. |
| Switch Candidates (`switchCandidates`) | L650_632 | list of line IDs | Lines where RDT may add a switch. |
| Generator Candidates (`generatorCandidates`) | nx645 | list of node IDs | Nodes where RDT may build new DG. |
| Powerflow (`power_flow`) | Network Flow (`network_flow`) | - | Network model used by RDT. **Network Flow** is a simpler, faster flow model; **Full Powerflow** sends `lindist_flow` (a linearized distribution power flow) to RDT. |
| Critical Loads (`criticalLoads`) | ntpmLOAD634C | list of load IDs | Loads treated as critical. |

**Simulation Specs**

| Input | Default | Units | Description |
|---|---|---|---|
| Feeder (`feederName1`, Open Editor button) | ieee13 | - | The feeder stored with the model. It must be a GridLAB-D-style feeder (see Limitations). |
| Weather Impacts (.asc file) (`weatherImpacts`, file name in `weatherImpactsFileName`) | wf_clip.asc | hazard units of the grid | Grid of hazard intensity that GFM applies to the feeder. Format below. |
| Damage Scenarios (.json file) (`scenarios`, file name in `scenariosFileName`) | none | - | Optional. If supplied, these scenarios replace the ones GFM generates in the RDT input. Format below. |
| Scenario Count (`scenarioCount`) | 3 | scenarios | Number of damage scenarios GFM generates. |
| Critical Load Met (%) (`criticalLoadMet`) | 0.98 | fraction (0 to 1) | Share of critical load that must be served in each scenario. Enter a fraction, not a percentage, despite the label. |
| Non-Critical Load Met (%) (`nonCriticalLoadMet`) | 0.5 | fraction (0 to 1) | Share of total load that must be served in each scenario (sent to GFM/RDT as `total_load_met`). Enter a fraction. |
| Chance Constraint (%) (`chanceConstraint`) | 1.0 | fraction (0 to 1) | Share of scenarios in which the two load targets above must hold. Enter a fraction. |
| Phase Variation (`phaseVariation`) | 0.15 | fraction | Amount of phase imbalance allowed. |
| Simulation Date (YYYY-MM-DD) (`simulationDate`) | 2012-01-01 | date | Not used by the calculation. |
| Zip Code (`simulationZipCode`) | 64735 | - | Selects the nearest TMY2 climate file in the same state from `omf/data/Climate/` for the GridLAB-D run. Enter a 5-digit ZIP code: the form also accepts ZIP+4, but the lookup then fails with "Data not available". |
| Draw Hazard Field (`showHazardField`) | No | Yes/No | If Yes, the hazard grid is drawn as a heat map under the one-line diagram. |

### Input file formats

**Weather Impacts (.asc).** An ESRI ASCII grid: six header lines (`ncols`, `nrows`, `xllcorner`, `yllcorner`, `cellsize`, `NODATA_value`), then `nrows` rows of `ncols` space-separated hazard values. The grid's x/y coordinates must cover the feeder's node coordinates divided by 5000 (the model scales feeder map coordinates by 1/5000 before passing them to GFM). If no feeder bus falls inside the grid, the page shows a warning. The start of the example file `omf/static/testFiles/wf_clip.asc`:

```
ncols 35
nrows 30
xllcorner 0.080000000000
yllcorner 0.080000000000
cellsize 0.001333333000
NODATA_value 0
63.638 83.930 61.891 25.032 18.436 80.847 87.565 45.128 ...
```

Other example grids are in `omf/static/testFiles/` (`wf_clipSVEC.asc`, `WindGrid_lpnorm_example.asc`); check that a grid covers your feeder's scaled coordinates before using it.

**Damage Scenarios (.json).** A JSON array of RDT scenarios. Each scenario has an `id`, a list `disable_lines` of line IDs damaged in that scenario, and a list `hardened_disabled_lines` of line IDs damaged even if hardened. An example is `omf/static/testFiles/scenarios.json` (it names lines from a different feeder, so it does not match the default IEEE 13-node feeder):

```json
[ {
    "id" : "0",
    "hardened_disabled_lines" : [ ],
    "disable_lines" : [ "C_node734-710", "B_node708-733" ]
  }, {
    "id" : "1",
    "hardened_disabled_lines" : [ ],
    "disable_lines" : [ "C_node702-705", "A_node737-738", "B_node734-737" ]
  } ]
```

Both files are read in the browser and stored as text with the model, so the last uploaded file is reused on later runs until you choose another.

### Outputs

Outputs appear in this order:

1. **One Line Diagram (Scroll to Zoom, Drag to Pan).** A drawing of the feeder. Scroll to zoom and drag to pan.
   - If no feeder bus lies inside the hazard grid, the line "Warning: the hazard field does not overlap with the circuit." appears under the section title, above the drawing.
   - Line color shows how many scenarios damaged the line: black (none), yellow (1), orange (2), red (3 or more).
   - Thick lines are three-phase; dashed lines are underground.
   - Red labels on lines show RDT's choices: `S` (switch built), `H` (hardened), `SH` (both).
   - Node colors: green = swing bus, red = critical load, blue = load, dim grey with a black outline = new generator, grey = other.
   - With Draw Hazard Field = Yes, the hazard grid is drawn underneath as a faint grayscale image.
2. **Damage Scenarios.** Table with Scenario ID, Device ID, Type (Line or Hardened Line) and Result (Disabled): one row for each line GFM disabled in each scenario. Scenario IDs are shown starting at 1.
3. **Damage Scenario Load Impacts.** Table with Scenario ID, Non-crit Load Served (MW) and Crititical Load Served (MW) (spelled this way on the page), from RDT's solution for each scenario, numbered from 1.
4. **Design Solution.** Table with Device ID, Type, Action and Cost, followed by a TOTAL row.
   - One row per generator RDT builds, priced at DG Unit Cost x Max DG Per Generator.
   - One row per line RDT hardens, with an Action of "Hardened, Switch built" or "Hardened, Switch not built", priced at the line's length x Line Unit Cost (see Limitations).
   - The TOTAL row is the sum of the Cost column, shown without a $ sign.
5. **Raw Input and Output Files.** Download links for every file in the model folder, including `gfmInput.json`, `rdtInput.json`, `rdtOutput.json`, `feeder.glm`, `JSON_dump_line.json`, `feederChart.png`, `climate.tmy2`, `feederSecond.glm` and the console logs `gfmConsoleOut.txt`, `gldConsoleOut.txt` and `rdtConsoleOut.txt`.

## Methodology

1. **Convert the feeder to GFM format.**
   - Lines come from transformer, regulator, overhead_line, underground_line, fuse and switch objects. Objects with split-phase (`S`) phases are skipped.
   - Buses come from node, load and triplex_meter objects that have no parent. Bus coordinates are the feeder's map coordinates divided by 5000.
   - Loads take their per-phase maximum real and reactive power (in MW and MVAr) from `constant_power`, `constant_current` or `constant_impedance` values. A load named in Critical Loads is marked critical.
   - The swing bus becomes an existing generator with a very large capacity (5,000,000 MW). Each Generator Candidate becomes a possible new generator of up to Max DG Per Generator, priced at DG Unit Cost per MW.
2. **Generate damage scenarios.** GFM applies its fragility curves to the hazard grid and writes Scenario Count damage scenarios into `rdtInput.json`. If a Damage Scenarios file was uploaded, its scenarios replace GFM's.
3. **Get line data from GridLAB-D.** The feeder, without the New Line Candidates, is written to `feeder.glm` with a `jsondump` object and run in GridLAB-D using the climate file for the Zip Code. The resulting line codes and per-unit impedances (`JSON_dump_line.json`) replace the line data in the RDT input.
4. **Set up the RDT problem.** For each line:
   - capacity is the conductor's `rating.summer.continuous` from the feeder, or 10000 if no rating is found;
   - construction, hardening and switch costs come from the Financial Specs;
   - flags mark it as hardenable, a switch candidate, a new line, a transformer (transformers and regulators) or an existing switch.

   RDT uses the MIQP algorithm with a 300-second solver time limit per iteration and the chosen Powerflow model.
5. **Solve.** RDT chooses which lines to harden, which switches and lines to build and how much DG to add, minimizing cost while serving at least the Critical Load Met and Non-Critical Load Met shares in the share of scenarios given by Chance Constraint.
6. **Report.** The model draws the one-line diagram from RDT's design and the damage scenarios, and builds the output tables. A second GridLAB-D run of the modified feeder (`feederSecond.glm`) is attempted only on Windows; its result is not shown on the page.

## Assumptions and Limitations

- Requires Java and the bundled binaries: GFM, RDT with SCIP 3.1.0, and a legacy GridLAB-D build (`omf/solvers/gridlabdv990/gridlabd.bin` on Linux). On macOS the code expects Java 8 at a fixed path; on Windows it calls the system `gridlabd`. No internet connection is needed.
- Only GridLAB-D-style feeders work: the conversion looks for GridLAB-D object types such as `overhead_line`, `underground_line`, `node` and `load` with `constant_power` values. Feeders converted from OpenDSS are not recognized.
- Secondary (split-phase) transformers and lines are skipped.
- The hazard grid must line up with the feeder's map coordinates divided by 5000. There is no conversion from geographic latitude and longitude.
- **Non-Hardenable Lines is not applied.** The code subtracts the individual characters of the text from the set of line IDs, so in practice nearly every line-like object is offered to RDT as a hardening candidate.
- **Design Solution costs are not complete.**
  - Hardened lines are priced at length x Line Unit Cost, not Hardening Unit Cost.
  - Switches and new lines that RDT builds are not listed and are not included in TOTAL. A line that gets a switch but is not hardened does not appear in the table.
  - Every built generator is labeled "Built with 5 MW of capacity" whatever its size, and is priced at DG Unit Cost x Max DG Per Generator.
  - A hardened line's Action reads "Switch built" unless RDT's output explicitly reports `switch_built: false` for it, so a hardened line with no switch result is labeled "Hardened, Switch built".
- When you upload Damage Scenarios, the **Damage Scenarios** table still shows GFM's generated scenarios, while RDT and the diagram's damage colors use the uploaded ones.
- Critical Load Met, Non-Critical Load Met and Chance Constraint are labeled (%) but take fractions between 0 and 1.
- Simulation Date is not used.
- ZIP codes that start with 0 (for example `02134`) are not found: the form requires five digits, but the OMF's ZIP code table (`omf/static/zip_codes_altered.csv`) stores them without the leading zero, so the run stops with "Data not available".
- An uploaded Damage Scenarios file cannot be cleared from the page; it stays in use until another file is chosen (or the model is recreated).
- Draw Hazard Field does not keep its saved value: after a run, the field shows No again even if Yes was used.
- Nodes are colored blue as loads only when characters 3 to 6 of the name read `load`. A node is colored red as a critical load if its name appears anywhere in the Critical Loads text (a substring match, not an exact ID match).
- Runs can take several minutes because RDT may use up to 300 seconds per solver iteration.

## Related Models

- [newResDist](Models-~-newResDist.md): an early-stage, OpenDSS-based restructure of this model that screens mitigations for a recorded outage.
- [smartSwitching](Models-~-smartSwitching.md): estimates the reliability benefit of adding a recloser.
- [microgridDesign](Models-~-microgridDesign.md): sizes new generation and storage for resilience at a site, using REopt.
- [restoration](Models-~-restoration.md): plans switching and DER dispatch during an outage, rather than investments before one.
