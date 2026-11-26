## Introduction

The gridlabMulti model runs the same GridLAB-D time-series simulation on two or more versions of a feeder and shows their results side by side. The usual use is a before/after comparison: an existing feeder, and a copy of it with a new technology added such as solar, batteries or a regulator change. You can then see how the change affects power drawn from the substation, technical losses, distributed generation (DG) output and customer meter voltages. A simple cost/benefit calculator on the results page turns the substation power of each version into capacity and energy costs and estimates savings and payback against a baseline.

The model uses GridLAB-D, running one simulation per feeder, with typical-meteorological-year (TMY2) weather from `omf/data/Climate`. The cost/benefit analysis is calculated in the browser and can be recalculated without re-running GridLAB-D. This is an older model that does not use the shared model framework, so some standard OMF features, such as the raw output file list, are not on its page.

## Walkthrough

### Running the example

Choose **gridlabMulti** from the New Model menu on the OMF home page, give the model a name, and create it. The new model contains two feeders copied from `omf/static/publicFeeders`:

- **Simple Market System** (`Simple Market System.omd`): a small residential feeder with a SWING node, a regulator, two transformers, three triplex meters, two houses with ZIP loads and water heaters, and a climate object.
- **Simple Market System Indy Solar** (`Simple Market System Indy Solar.omd`): the same feeder with two solar panels and inverters added.

The default run simulates 24 hours starting 2012-04-01 at a one-hour step, using Kansas City, MO weather (`omf/data/Climate/MO-KANSAS_CITY.tmy2`). Click **Run Model**. The page refreshes every 5 seconds until the run finishes. Large feeders or year-long simulations can take hours.

Each feeder in the model is listed with its name and an **Open Editor** button. Use it to edit that feeder in the OMF feeder editor before running. For an introduction to feeder editing, see the [OMF tutorial](Other-~-Walkthrough-of-a-Solar-Analysis.md). Feeders cannot be added to or removed from the model page. The model simulates every `.omd` feeder file in the model's folder, which is the two default feeders unless they are changed outside the page.

### Inputs

| Input | Default | Units / options | Description |
|---|---|---|---|
| Feeders (`feederName1`, `feederName2`, ..., each with an Open Editor button) | Simple Market System; Simple Market System Indy Solar | feeder (.omd) | The feeder versions to compare. |
| Simulation Length (`simLength`) | 24 | whole number of steps | The length of the simulation, in Length Units. |
| Length Units (`simLengthUnits`) | Hours | Minutes, Hours, Days | Minutes runs at a 60-second step and Hours at a 3600-second step. Days currently fails (see Limitations). |
| Simulation Start Date (YYYY-MM-DD) (`simStartDate`) | 2012-04-01 | date | The simulation start time (midnight on that date). |
| Enable Email Update (`emailStatus`) | unchecked | checkbox | Meant to send an email when the run finishes. It does not send email, and checking it makes the run end with an error (see Limitations). |

The weather location is fixed. A hidden field (`zipCode` = 64735) selects the Kansas City, MO TMY2 file, which is copied into each feeder's run folder as `climate.tmy2`. A feeder's weather comes from this file only if its climate object reads `climate.tmy2`, as the two default feeders do.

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

**Energy Balance.** A column chart with one column per feeder, stacking total **Losses** and total **Loads** (Loads = Substation Powerflow + DG − Losses), plus a **DG** point for total DG. Each total is the sum of the time steps. The axis is labeled Energy (Wh), which is correct for hourly runs. For minute runs the totals are sums of per-minute watt values, so divide by 60 to get Wh.

**Triplex Meter Voltages.** One time-series chart per feeder showing the minimum, mean and maximum voltage over all triplex meters, on a 120 V base. Two gray lines, labeled StdDev and −StdDev, are drawn at the mean plus and minus half a standard deviation. Dashed reference lines mark 114 V and 126 V (the ANSI C84.1 Range A limits), and a "Number of Meters" label is shown on the chart. The example below is from a different pair of feeders.

![Triplex Meter Voltages](images/gridlabMulti_MeterVoltages.jpg)

**Cost Benefit Analysis.** An interactive calculator with its own inputs:

| Input | Default | Units | Description |
|---|---|---|---|
| Co-op Energy Rate ($/kWh) (`distrEnergyRate`) | 0.08 | $/kWh | Price of energy drawn from the substation. |
| Capacity Rate ($/kW) (`distrCapacityRate`) | 15 | $/kW per month | Demand charge applied to each calendar month's peak substation power. |
| Baseline (radio button, one per study) | first study | - | The study that savings are measured against (see Limitations). |
| Capacity (one per study) | 0 for the first study, 30000 for the others | $ | One-time capital (equipment and installation) cost of the study's technology. |
| O&M Cost (one per study) | 0 for the first study, 1000 for the others | $/year | Annual operations and maintenance cost. |

Click **Recalculate** after changing values. The section contains:

- **Capacity Cost ($)** chart: for each study, the month's capacity charge spread evenly over that month's time steps.
- **Energy Cost ($)** chart: for each study, the month's average substation power (kW) × energy rate at each time step.
- **Cumulative Savings ($)** chart: savings against the baseline for years 0 to 29 after installation. A thin vertical line marks the fraction of a year that was simulated.
- **Table** with one row per study, named `feeder_` plus the feeder name (the chart legends use the same names). Its columns are Study, Baseline, Capacity (capital cost input), O&M Cost, Cap. Cost (capacity charges over the simulated period), En. Cost (energy cost over the simulated period), Y1 Save, Annual Save and Payback (Y). The formulas are under Methodology.

![Cost Benefit Analysis](images/gridlabMulti_CBA.jpg)

The example above is from a different pair of feeders. The baseline row's Payback shows NaN because its savings are 0 / 0.

**Study Details.** This section has two parts:

- **Simulation Location**: a US map with a dot at the weather station used (Kansas City, MO).
- **Grid Components**: a pie chart comparing the feeders by a size figure taken from the fourth line of each feeder's GridLAB-D output.

**Climate.** Weather over the simulation, recorded from the climate object of the last feeder processed. One chart is drawn, with these series:

- Wind Speed: labeled m/s, but GridLAB-D records `wind_speed` in mph
- Direct Insolation (W/ft^2)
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
3. Tags every link connected to the SWING bus and adds a collector that sums their `power_in`.
4. Sets the clock to the start date and length and sets every recorder interval to the step (60 s for minutes, 3600 s for hours).
5. Runs GridLAB-D.

Post-processing for each time step:

- **Substation Powerflow** = the sum over SWING-connected link types of sign × sqrt(P² + Q²) of `power_in`, where the sign is that of sign(P)·P² + sign(Q)·Q². This is a signed apparent power, plotted in W.
- **Technical Losses** = the sum over the four loss types and three phases of the signed magnitude of the losses.
- **DG Power** = the sum over inverters of the signed magnitude of power on each phase, plus for each wind turbine −(|V|·|I|) summed over phases.
- **Meter voltages** = the `voltage_12` statistics divided by 2, giving a 120 V base.
- **Number of Meters** = the number of occurrences of a legacy `"objectType": "triplex_meter"` entry in the feeder file. It is not a count of triplex meter objects.

Cost/benefit calculations, done in the browser:

- Cap. Cost = Σ over calendar months of (that month's peak Substation Powerflow in kW × Capacity Rate).
- En. Cost = Σ over time steps of (Substation Powerflow in kW × Co-op Energy Rate). Each step is treated as one hour.
- Fraction of year simulated f = (step length in seconds × number of time steps) / (365 × 34 × 3600). The divisor uses 34 hours per day; see Limitations.
- Annual cost = O&M Cost + (Cap. Cost + En. Cost) / f.
- Year-1 cost = Annual cost + Capacity (capital cost).
- Y1 Save = baseline year-1 cost − study year-1 cost.
- Annual Save = baseline annual cost − study annual cost.
- Payback (Y) = |Y1 Save / Annual Save|.
- Cumulative savings in year i = Y1 Save + i × Annual Save.

## Assumptions and Limitations

- Weather is always Kansas City, MO (zip code 64735). There is no location input.
- Length Units = Days fails. Each feeder's post-processing raises an error and the model run fails. To simulate whole days, use Hours (for example 168 hours for one week).
- Every feeder must contain triplex meters. A feeder without them fails during post-processing.
- A feeder that fails is left out of the results without any message on the page. Its error is written to `stderr.txt` in that feeder's subfolder of the model folder. A feeder is also left out if GridLAB-D's own error output for it contains the word ERROR or FATAL. If every feeder fails, the page shows an error message instead of results.
- The Number of Meters label shows how many times a legacy entry appears in the feeder file, not how many triplex meters the feeder has. For example, it shows 9 for Simple Market System and 11 for Simple Market System Indy Solar, which each have 3 triplex meters, and 0 for feeders without the legacy entries.
- Feeders cannot be added or removed on the model page.
- The feeder numbering (`feederName1`, `feederName2`, ...) follows the order in which files are found in the model folder, so it can change between runs.
- The Enable Email Update option does not send email. When it is checked, the code fails while looking up the user's email address after all feeders have run; this error deletes the combined results, so the page shows an error message instead of results. Leave it unchecked.
- The cost/benefit calculator should be read as a rough comparison only:
  - The fraction-of-year divisor uses 34 hours per day instead of 24, which inflates annualized costs by a factor of about 1.4.
  - Monthly capacity charges are divided by the simulated fraction of a year, as if the peak charge recurred every simulated period. For short runs this greatly overstates annual capacity cost.
  - Energy cost treats every time step as one hour, so minute runs overstate energy cost by a factor of 60.
  - Changing the Baseline radio button has no effect. The first study is always the baseline.
  - Payback is reported as an absolute value, so a study that never pays back can still show a positive payback.
  - The calculator inputs are not saved.
- The climate chart and the time axis come from the last feeder processed. The wind speed series is labeled m/s but holds GridLAB-D's mph values.
- GridLAB-D run time grows with feeder size and simulation length. A year-long simulation of a large feeder may take several hours, once per feeder.

## Related Models

- [solarEngineering](Models-~-solarEngineering.md): runs the same set of GridLAB-D recorders and time-series charts (substation power, losses, DG, meter voltages, climate) for a single feeder, with a location input.
- [cvrDynamic](Models-~-cvrDynamic.md): compares two GridLAB-D runs of one feeder (with and without conservation voltage reduction) and puts a value on the difference.
- [voltageDrop](Models-~-voltageDrop.md): a single-snapshot voltage map of a feeder, useful for checking a feeder version before a time-series run.
