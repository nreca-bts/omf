## Introduction

The **Compare feeders** option in [solarEngineering](Models-~-solarEngineering.md) runs the same GridLAB-D time-series simulation on two or more versions of a feeder and shows their results side by side. The usual use is a before/after comparison: an existing feeder, and a copy of it with a new technology added such as solar, batteries or a regulator change. You can then see how the change affects power drawn from the substation, technical losses, distributed generation (DG) output and customer meter voltages. A simple cost/benefit calculator on the results page turns the substation power of each version into capacity and energy costs and estimates savings and payback against a baseline.

The model uses GridLAB-D, running one simulation per feeder, with typical-meteorological-year (TMY2) weather from `omf/data/Climate`. The cost/benefit analysis is calculated in the browser and can be recalculated without re-running GridLAB-D. Saved gridlabMulti studies use this mode automatically.

## Walkthrough

### Running the example

Create a **solarEngineering** study, choose **Compare feeders**, then **Copy baseline**. Use the new design’s **Open Editor** button to change the copy. Each click makes a separate saved copy of the first feeder. Save map changes and refresh the study page before running.

The original comparison example is available from Python using `solarEngineering.newComparison(modelDir)` or the compatible `gridlabMulti.new(modelDir)`. To reproduce it in the browser, open each design in the editor and load the following public feeders in order.

- **Simple Market System** (`Simple Market System.omd`): a small residential feeder with a SWING node, a regulator, two transformers, three triplex meters, two houses with ZIP loads and water heaters, and a climate object.
- **Simple Market System Indy Solar** (`Simple Market System Indy Solar.omd`): the same feeder with two solar panels and inverters added.

The original example simulates 24 hours starting 2012-04-01 at a one-hour step, using Kansas City, MO weather (`omf/data/Climate/MO-KANSAS_CITY.tmy2`). Click **Run Model**. The page refreshes every 5 seconds until the run finishes. Large feeders or year-long simulations can take hours.

Each feeder in the model is listed with its name and an **Open Editor** button. Use it to edit that feeder before running; see the [GIS feeder editor guide](Other-~-gridEdit.md). The comparison simulates every `.omd` feeder file in the study folder.

### Inputs

| Input | Original example | Units / options | Description |
|---|---|---|---|
| Feeders (`feederName1`, `feederName2`, ..., each with an Open Editor button) | Simple Market System; Simple Market System Indy Solar | feeder (.omd) | The feeder versions to compare. |
| Simulation Length (`simLength`) | 24 | whole number of steps | The length of the simulation, in Length Units. |
| Length Units (`simLengthUnits`) | Hours | Minutes, Hours, Days | Minutes records every minute. Hours and Days record hourly. Days groups displayed power and voltage readings by calendar day. |
| Simulation Start Date (YYYY-MM-DD) (`simStartDate`) | 2012-04-01 | date | The simulation start time (midnight on that date). |
| Enable Email Update (`emailStatus`) | unchecked | checkbox | Request a status message at the signed-in account’s email address. Delivery requires configured email service. Failed delivery leaves results intact. |

For the original example, set **Zip Code** to 64735. This selects the Kansas City, MO TMY2 file, which is copied into each feeder's run folder as `climate.tmy2`. A feeder's weather comes from this file only if its climate object reads `climate.tmy2`, as the two default feeders do.

The Cost Benefit Analysis section of the results page has its own inputs. They are described under Outputs. They are not saved with the model and return to their defaults when the page is reloaded.

There are no file uploads.

### Outputs

Each results section has a **Hide / Show** toggle. Charts are drawn per feeder, labeled with the feeder name. Hover over a line to see its value at each time step.

**Power Consumption From Transmission System.** One time-series chart per feeder, in watts:

- **Substation Powerflow**: power drawn from the substation. Negative values usually mean power is flowing back to the transmission system (the sign rule is under Methodology).
- **Technical Losses**: total losses in lines and transformers.
- **DG Power**: total inverter and wind turbine output.

Technical Losses and DG Power are hidden until you click their names in the legend. The example below is from a different pair of feeders.

![Power Consumption From Transmission System](images/gridlabMulti_PowerConsumption.jpg)

**Energy Balance.** A column chart with one column per feeder, stacking total **Losses** and total **Loads** (Loads = Substation Powerflow + DG − Losses), plus a **DG** point for total DG. Each total weights the plotted power by the hours recorded, including partial days. New runs use real power in watts. Rerun a saved comparison to replace older apparent-power estimates.

**Triplex Meter Voltages.** One time-series chart per feeder showing the minimum, mean and maximum voltage over all triplex meters, on a 120 V base. Two gray lines, labeled StdDev and −StdDev, are drawn at the mean plus and minus one standard deviation. Dashed reference lines mark 114 V and 126 V (the ANSI C84.1 Range A limits), and a "Number of Meters" label is shown on the chart. The example below is from a different pair of feeders.

![Triplex Meter Voltages](images/gridlabMulti_MeterVoltages.jpg)

**Cost Benefit Analysis.** An interactive calculator with its own inputs:

| Input | Original example | Units | Description |
|---|---|---|---|
| Co-op Energy Rate ($/kWh) (`distrEnergyRate`) | 0.08 | $/kWh | Price of energy drawn from the substation. |
| Capacity Rate ($/kW) (`distrCapacityRate`) | 15 | $/kW per month | Demand charge applied to each calendar month's peak substation power. |
| Baseline (radio button, one per study) | first study | - | The study that savings are measured against. |
| Capacity (one per study) | 0 for the first study, 30000 for the others | $ | One-time capital (equipment and installation) cost of the study's technology. |
| O&M Cost (one per study) | 0 for the first study, 1000 for the others | $/year | Annual operations and maintenance cost. |

Click **Recalculate** after changing values. The section contains:

- **Capacity Cost ($)** chart: for each study, the month's capacity charge spread evenly over that month's time steps.
- **Energy Cost ($)** chart: for each study, the monthly energy charge spread evenly over its recorded time steps.
- **Cumulative Savings ($)** chart: savings against the baseline for years 0 to 29 after installation. A thin vertical line marks the fraction of a year that was simulated.
- **Table** with one row per study, named `feeder_` plus the feeder name (the chart legends use the same names). Its columns are Study, Baseline, Capacity (capital cost input), O&M Cost, Cap. Cost (capacity charges over the simulated period), En. Cost (energy cost over the simulated period), Y1 Save, Annual Save and Payback (Y). The formulas are under Methodology.

![Cost Benefit Analysis](images/gridlabMulti_CBA.jpg)

The screenshot predates the current calculator. The baseline row now shows zero payback.

**Study Details.** This section has two parts:

- **Simulation Location**: a US map with a dot at the weather station used.
- **Grid Components** compares feeder sizes when the fourth line of GridLAB-D output includes a component count.

**Climate.** Weather over the simulation, recorded from the climate object of the last successful feeder with climate data. One chart is drawn, with these series:

- Wind Speed (m/s), converted from GridLAB-D’s mph
- Direct Insolation (W/ft^2), averaged over recorded samples in Days mode. The rainfall rate (in/h) in the output file uses the same averaging.
- Temperature (°F)
- Snow Depth (in)

**Model Runtime Statistics.** The GridLAB-D standard output for each feeder.

## Methodology

For each `.omd` file in the model folder, the model:

1. Copies the feeder into its own subfolder together with the TMY2 weather file.
2. Attaches GridLAB-D recorders and collectors for:
   - regulators, capacitors, inverters and wind turbines (`windturb_dg`)
   - the climate object
   - triplex-meter voltage statistics (min, mean, max and standard deviation of `voltage_12` magnitude)
   - total `power_losses` on overhead, underground and triplex lines and on transformers
3. Groups links by which end connects to the SWING bus. Imports sum `power_in` at the starting ends and subtract `power_out` at the receiving ends.
4. Sets the clock to the start date and length and sets every recorder interval to the step (60 s for minutes, 3600 s for hours).
5. Runs GridLAB-D.

Post-processing for each time step:

- **Substation Powerflow** sums real power measured on the links connected to the SWING bus. Imports are positive and exports negative. Inverter generation uses total real AC output so split-phase inverters are included.
- **Technical Losses** sums real power losses across all phases, line types and transformers.
- **DG Power** sums real inverter generation and the real power injected by wind turbines. For each turbine phase this equals −Re(V × conj(I)) because the current points into the turbine.
- **Meter voltages** = the `voltage_12` statistics divided by 2, giving a 120 V base.
- **Number of Meters** counts the `triplex_meter` objects in the feeder tree. Each example feeder has three.

Cost/benefit calculations, done in the browser:

- Energy cost uses the sum of measured substation real power (kW) times the recorded interval (hours) times the energy rate. Export earns the same energy rate as import. Saved results without real-power samples use their plotted signed apparent power until rerun.
- Capacity cost sums one charge per represented calendar month, including a partial month. The charge uses the highest recorded import kW in that month times the monthly capacity rate. An export-only month has zero import demand.
- Projected annual operating cost is annual O&M plus energy cost projected to 8,760 hours plus 12 times the average observed monthly capacity charge. A short run can miss a monthly or seasonal peak.
- Annual savings are the selected baseline’s annual operating cost minus the study’s. Year-one savings subtract the study’s additional installation cost from annual savings.
- Simple payback divides additional installation cost by annual savings. A positive premium with zero or negative savings shows **No payback**. With no capital premium, payback is zero.
- The cumulative savings chart starts with the capital difference at installation and adds operating savings for each elapsed year.

## Assumptions and Limitations

- All designs use the same zip code. Each feeder must reference the supplied climate file to use its weather.
- The substation collector can start one recording interval after the simulation begins. Billing uses the samples actually recorded, including hourly readings in Days mode.
- When a feeder has no triplex voltage readings, the report labels that chart as unavailable and keeps power and billing data.
- The report lists failed feeders above the comparison. Expand a feeder name to see its error. A malformed OMD or an OpenDSS feeder leaves the other GridLAB-D results available. If all feeders fail, the model shows the errors and clears previous results.
- Detailed engineering charts and the animated map are available separately for the first feeder in **Detailed feeder** mode.
- The model preserves configured feeder order, appends new .omd files by name and uses the first successful study as the default baseline.
- Calculator inputs return to their defaults when the page is reloaded.
- The climate chart uses weather from the last successful feeder.
- GridLAB-D run time grows with feeder size and simulation length. A year-long simulation of a large feeder may take several hours, once per feeder.

## Related Models

- [solarEngineering](Models-~-solarEngineering.md): runs the same set of GridLAB-D recorders and time-series charts (substation power, losses, DG, meter voltages, climate) for a single feeder, with a location input.
- [cvrDynamic](Models-~-cvrDynamic.md): compares two GridLAB-D runs of one feeder (with and without conservation voltage reduction) and puts a value on the difference.
- [voltageDrop](Models-~-voltageDrop.md): a single-snapshot voltage map of a feeder, useful for checking a feeder version before a time-series run.
