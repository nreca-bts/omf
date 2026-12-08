## Introduction

The cvrDynamic model estimates the costs and benefits of conservation voltage reduction (CVR) on a distribution feeder, including peak demand, energy and loss reductions. It is intended for utility planners and engineers evaluating a CVR or volt-VAR program. It has two modes:

- **Hourly Simulation** (the default) answers the question: if an integrated volt-VAR controller (IVVC) lowers voltage on this feeder, how much do peak demand, energy sales and line losses change over a period of time, and what is that worth to the utility? The model runs two hourly time-series power flows in GridLAB-D (forward-backward sweep solver): one with the feeder's existing controls ("No CVR") and one with a GridLAB-D `volt_var_control` object added ("With CVR"). It then compares the two runs and values the differences with the economic inputs.
- **Quick Estimate** answers the question: given this feeder and its monthly average and peak demand, how much would lowering the substation regulator tap save each month, and how long would a CVR investment take to pay back? It is a first-pass estimate without hourly load data. The model converts the feeder's residential loads to ZIP loads, solves single-time-step power flows at ten load levels with a baseline regulator tap and with a lowered (CVR) tap (20 GridLAB-D runs), interpolates the results to each month's average and peak load, and values the reductions with the economic inputs.

The Quick Estimate replaces the former cvrStatic model: saved cvrStatic models open as cvrDynamic models in Quick Estimate mode, with their inputs and results. For background on how load composition affects CVR, see [Load Profile Effect on CVR](Other-~-Load-Profile-effect-on-CVR.md).

## Walkthrough

### Running the example

1. From the OMF home page, choose New Model and select cvrDynamic.
2. The model is created in Hourly Simulation mode with the public feeder `ABEC Frank pre calib` (`omf/static/publicFeeders/ABEC Frank pre calib.omd`) and a 100-hour simulation starting 2011-01-01. The loads on this feeder are constant `triplex_node` loads (fixed `power_12` values with no players or schedules), so the substation load does not follow a daily shape; only controller actions change the results from hour to hour.
3. For time-varying results, click **Open Editor** and use the editor's "Load from model..." option to load the public feeder `ABEC Frank Calibrated with Voltage` (`omf/static/publicFeeders/ABEC Frank Calibrated with Voltage.omd`). That feeder drives its loads from an hourly SCADA player (`subScadaCalibrated1.player`, covering 2011-01-01 00:00 to 2011-12-31 23:00) and the substation voltage from three phase voltage players.
4. In the editor, find a node near the end of the feeder, copy its name, and paste it into **Voltage Node Name**. The IVVC uses this node's voltage to decide how far it can lower voltage.
5. Click **Run Model**. Run time depends on feeder size and simulation length; each run performs two GridLAB-D simulations of the full period.

### Running a quick estimate

1. Set **Mode** to Quick Estimate. The form then shows the quick estimate's inputs in place of the hourly ones.
2. The former cvrStatic example used the public feeder `ABEC Columbia` (`omf/static/publicFeeders/ABEC Columbia.omd`); the default monthly loads in the Avg Load and Peak Load rows are those of the Coloma substation that feeds it. To reproduce it, click **Open Editor** and use "Load from model..." to load `ABEC Columbia`. The quick estimate also runs on the default `ABEC Frank pre calib` feeder, but the default monthly loads are not that feeder's.
3. Click **Run Model**. The 20 GridLAB-D runs are single time steps, so the run takes from several seconds to about a minute.

### Inputs

**Feeder.** An **Open Editor** button that opens the model's feeder in the OMF map editor. In both modes the feeder must have a SWING bus and a regulator whose `from` end is the SWING bus (the substation regulator). The Hourly Simulation needs triplex meters for the meter-voltage charts; capacitors are optional. The Quick Estimate scales the feeder's residential loads, which must be `triplex_node` objects with a `power_12` value written as `P+Qj` (for example `1607.04+635.894j`).

**Mode and costs**

| Input | Default | Units | Description |
|---|---|---|---|
| Mode (`mode`) | Hourly Simulation (`hourly`) | Hourly Simulation (`hourly`), Quick Estimate (`quickEstimate`) | The analysis to run. The form shows only the chosen mode's inputs; the other mode's inputs keep their values. |
| Capital Cost (`capitalCost`) | 30000 | $ | Up-front cost of the CVR/IVVC installation. |
| OM Cost (`omCost`) | 1000 | $ per year | Operation and maintenance cost subtracted from savings each year. |
| Wholesale Energy Cost ($/kWh) (`wholesaleEnergyCostPerKwh`) | 0.06 | $/kWh | Cost of purchased energy; used to value loss reduction and in the energy-sales margin. |
| Retail Energy Cost ($/kWh) (`retailEnergyCostPerKwh`) | 0.10 | $/kWh | Price of energy sold to members; used in the energy-sales margin. |
| Spring Demand Charge ($/kW) (`peakDemandCostSpringPerKw`) | 5 | $/kW per month | Demand charge applied to March, April and May. |
| Summer Demand Charge ($/kW) (`peakDemandCostSummerPerKw`) | 10 | $/kW per month | Demand charge applied to June, July and August. |
| Fall Demand Charge ($/kW) (`peakDemandCostFallPerKw`) | 6 | $/kW per month | Demand charge applied to September, October and November. |
| Winter Demand Charge ($/kW) (`peakDemandCostWinterPerKw`) | 8 | $/kW per month | Demand charge applied to December, January and February. |

**Hourly Simulation inputs**

| Input | Default | Units | Description |
|---|---|---|---|
| Voltage Node Name (`voltageNodes`) | blank | node name | Name of the end-of-line node whose voltage the IVVC measures (passed to the `volt_var_control` object's `voltage_measurements`). There is no default; enter a node name from the feeder. |
| Simulation start date (YYYY-MM-DD) (`simStart`) | 2011-01-01 | date | First day of the simulation; the run starts at 00:00 on this date. |
| Simulation length (HOURS) (`simLengthHours`) | 100 | hours | Number of hourly time steps to simulate. The run must end in the same calendar year it starts in. |

When using a SCADA-driven feeder such as `ABEC Frank Calibrated with Voltage`, keep the simulation dates inside the period covered by its player files (2011 for that feeder). The last SCADA point is 2011-12-31 23:00, so a full 8760-hour run starting 2011-01-01 (which ends at 2012-01-01 00:00) also shows the date warning described below.

**Quick Estimate inputs**

| Input | Default | Units | Description |
|---|---|---|---|
| Baseline Tap (`baselineTap`) | 3 | tap steps | Substation regulator tap position for the no-CVR case, on all three phases. The model configures the regulator with 10 raise and 10 lower taps and 10% regulation, so each step is 1% of nominal voltage and the range is -10 to +10. |
| Z (%) (`z_percent`) | 0.5 | fraction (0 to 1) | Constant-impedance share of each load. |
| I (%) (`i_percent`) | 0.0 | fraction (0 to 1) | Constant-current share of each load. |
| P (%) (`p_percent`) | 0.5 | fraction (0 to 1) | Constant-power share of each load. Z + I + P should equal 1. |
| Power factor (`power_factor`) | 0.9 | power factor | Power factor applied to the impedance, current and power parts of every load. |

Although labeled "%", the Z, I and P inputs are fractions: enter 0.5, not 50. Loads with a higher constant-impedance share respond more to voltage and give larger CVR savings.

The monthly loads are a 2 x 12 table, one column per month, in watts (W). Avg Load is the month's average demand at the substation; Peak Load is the month's maximum demand.

| Month | Avg Load (`janAvg` ... `decAvg`) | Peak Load (`janPeak` ... `decPeak`) |
|---|---|---|
| January | 914000 | 1290000 |
| February | 897000 | 1110000 |
| March | 731000 | 1030000 |
| April | 864000 | 2170000 |
| May | 1620000 | 4580000 |
| June | 2210000 | 5550000 |
| July | 3570000 | 6260000 |
| August | 3380000 | 5610000 |
| September | 1370000 | 3740000 |
| October | 1030000 | 1940000 |
| November | 1020000 | 1340000 |
| December | 1030000 | 1280000 |

Models saved before the two modes were merged have no inputs for the other mode, so the form shows a new model's defaults for them: a saved cvrDynamic model shows the quick estimate defaults above, and a saved cvrStatic model shows a blank Voltage Node Name and the default simulation start and length. Check these before switching such a model to the other mode.

### Outputs

Each mode shows its own results, in the order below. Both show the lifetime savings chart described at the end.

#### Hourly Simulation

**Warnings.** A warning box appears only when the feeder includes a `subScadaCalibrated1.player` attachment. It reports if the simulation dates fall outside the SCADA data (and the feeder has no `house` objects), and if the Voltage Node Name does not match any object in the feeder.

**Total loads and Losses.** Stacked columns for "With CVR" and "No CVR". Each column shows the delivered load (substation energy minus real line and transformer losses) and the real losses, in MWh, summed over the simulated period.

**Powerflow at Substation.** Hourly real power (W) entering the substation regulator, With CVR and No CVR. The gap between the lines is the demand reduction from CVR.

![cvrDynamic_Powerflow](images/cvrDynamic_Powerflow.jpg)

*Example from a time-varying (SCADA-driven) feeder over 100 hours.*

**Voltages at All Meters.** Two charts (With CVR, No CVR) showing the maximum, mean and minimum voltage across all triplex meters each hour, on a 120 V base (meter `voltage_12` divided by 2).

**Regulator Tap Positions.** Two charts (With CVR, No CVR) of the substation regulator's tap position on phases A, B and C each hour.

![cvrDynamic_Taps](images/cvrDynamic_Tap.jpg)

*Example from a time-varying feeder: with CVR the controller moves the phase A and C taps well below their no-CVR positions.*

**Capacitor Switch Positions.** Two charts (With CVR, No CVR) of the switch state of phases A, B and C of the first capacitor in the feeder. The OMF reads GridLAB-D's `OPEN` as 1 and `CLOSED` as 0, so 1 = open and 0 = closed. These charts are empty if the feeder has no capacitors.

**Substation Voltages.** Two charts (With CVR, No CVR) of the phase A, B and C voltage magnitude at the output (`to` node) of the substation regulator, divided by 60 to put a 7.2 kV phase-to-neutral voltage on a 120 V base.

**Projected Savings From CVR by Month.** A table with one row (January) and three columns:

- Peak Reduction ($): reduction in the month's peak demand (kW) times the seasonal demand charge.
- Losses Reduction ($): reduction in real losses (kWh) times the wholesale energy cost.
- Energy Reduction ($): reduction in delivered energy (kWh) times (wholesale cost minus retail price). With retail above wholesale this is negative: it is the margin the utility loses on reduced energy sales.

![cvrDynamic_Savings](images/cvrDynamic_Savings.jpg)

*Example from an older run; values depend on the feeder, dates and economic inputs.*

The lifetime savings chart follows. The Raw Input and Output Files section lists the GridLAB-D input and recorder files and several matplotlib PNG images that are generated but not shown on the page.

#### Quick Estimate

**Historical Loads.** Column chart of each month's peak and average load in kW, taken directly from the inputs. Use it to check the monthly values for typing errors.

**One Line Diagram.** An image of the feeder network, colored by component type, to confirm the model ran on the intended feeder.

**Projected Savings by Month.** Stacked columns of utility savings in dollars for each month: Energy Reduction, Loss Reduction and Peak Reduction. Energy Reduction is normally negative because reduced energy sales lose the retail-minus-wholesale margin. With the default inputs the energy and loss bars are very small compared with the peak bar (see Limitations).

![cvrDynamic_QuickEstimateSavings](images/cvrDynamic_QuickEstimateSavings.jpg)

*Example from an older run with different inputs. The Peak Reduction series has been turned off in the legend, so only the energy and loss bars are visible.*

The lifetime savings chart follows, then two tables:

**Power Flows at Various Loads.** Despite its title, this table lists the monthly results, one row per month, with these columns: `monthId`, `monthName`, `histAverage` (W), `histPeak` (W), `season`, `peakReduction` (W), `energyReduction` (W), `lossReduction` (VA), `energyReductionDollars`, `peakReductionDollars`, `lossReductionDollars`.

**Savings at Various Loads.** The same monthly table from the `season` column onward.

The per-load-level power flow results are not shown on the page. They are in the Raw Input and Output Files section as `powerflowTable.png`, with columns `doingCvr`, `loadLevel` (W), `realPower` (W), `powerFactor`, `losses`, `subVoltage` (120 V base), `lowVoltage` and `highVoltage` (120 V base). The raw files also include `moneyTable.png`, `spendChart.png`, `savingsChart.png`, `scadaChart.png`, `feederChart.png` and the GridLAB-D input and recorder files.

#### Both modes

**Projected Savings From CVR Over System Lifetime.** Cumulative net savings in dollars for years 0 through 30 after installation. Year 0 equals minus the capital cost; each year adds the yearly savings minus the O&M cost. The yearly savings are the hourly simulation's total for the simulated period, or the quick estimate's total for the 12 months. A vertical "Simple Payback" line marks the first year in which cumulative savings reach zero or more; it is omitted if that does not happen within 30 years, and for an hourly simulation shorter than a year (8760 hours), whose savings do not cover a year. Hovering over a year shows the net return after that many years.

![cvrDynamic_LifetimeSavings](images/cvrDynamic_LifetimeSavings.jpg)

*Example from an older quick estimate with different inputs.*

In a quick estimate on `ABEC Columbia` with the default inputs, annual savings were about $761, below the $1,000 O&M cost, so cumulative savings fell each year and no Simple Payback line was drawn.

## Methodology

### Hourly Simulation

1. **Feeder preparation.** The model reads the feeder (`.omd`) in the model folder and sets every `solver_method` to FBS (forward-backward sweep). It locates the SWING bus and the regulator connected from it. Capacitors whose `control` is MANUAL are changed to VOLT control; this applies to both runs.
2. **Recorders.** Hourly recorders and collectors are attached for: real and reactive losses summed over all overhead lines, underground lines and transformers (phases A, B, C); substation regulator taps and `power_in`; minimum, mean, maximum and standard deviation of `voltage_12` magnitude over all triplex meters; voltages at the SWING node and at the regulator output node; and switch states of every capacitor. The clock is set to start at `simStart` 00:00 and run for `simLengthHours` with a 3600 s interval.
3. **No CVR run.** GridLAB-D runs the feeder with its existing regulator and capacitor controls.
4. **With CVR run.** A `volt_var_control` object named `IVVC1` is added with these fixed settings:
    - `control_method`: ACTIVE
    - `desired_pf`: 0.99
    - `d_max`: 0.6, `d_min`: 0.1
    - `regulator_delay`: the `time_delay` of the feeder's regulator configuration (the last one in the feeder if there are several; 30 s if the feeder has none)
    - `capacitor_delay`: 300 s
    - `substation_link`: the substation regulator
    - `regulator_list` and `capacitor_list`: all regulators and capacitors in the feeder
    - `voltage_measurements`: the Voltage Node Name input

    GridLAB-D then runs the same period again.
5. **Energy totals.** Substation energy is the sum of hourly regulator `power_in.real`. Losses are the sum of hourly real losses from lines and transformers. Delivered load = substation energy minus losses. All are reported in MWh.
6. **Monthly savings.** Hours are grouped into months starting at the first simulated hour, with each month's length taken from the calendar (leap years handled). For each month:
    - Peak savings ($) = (maximum hourly substation kW without CVR - maximum with CVR) x seasonal demand charge.
    - Loss savings ($) = (loss kWh without CVR - loss kWh with CVR) x wholesale cost.
    - Energy savings ($) = (delivered kWh without CVR - delivered kWh with CVR) x (wholesale cost - retail price).
7. **Lifetime savings.** The period savings S is the sum of the peak, loss and energy dollars over all simulated months. Cumulative savings in year n = (S - O&M cost) x n - capital cost, for n = 0 to 30.

### Quick Estimate

1. **Feeder preparation.**
    - The GridLAB-D clock is set to a single time step at 2013-01-01 00:00.
    - The substation regulator is the regulator whose `from` end is the SWING bus. Its configuration is replaced with: MANUAL control, INDIVIDUAL control level, 10 raise and 10 lower taps, regulation 0.10, and tap position `baselineTap` on phases A, B and C.
    - Every `triplex_node` is replaced by a `triplex_load` with base power equal to the real part of its `power_12`, the ZIP fractions and power factor from the inputs, and 120 V nominal voltage.
    - Recorders capture: real and reactive losses summed over overhead lines, underground lines and transformers; substation regulator taps and `power_in`; minimum and maximum triplex meter `voltage_12` magnitude; and voltages at the SWING node and the regulator output.
2. **Load levels.** The smallest of the 24 monthly values is rounded down and the largest rounded up to one significant figure. Ten evenly spaced levels are taken from that range. With the defaults the range is 700,000 W to 7,000,000 W in steps of 630,000 W (700,000 W to 6,370,000 W).
3. **Baseline runs.** For each load level, all triplex loads are scaled proportionally so their total base power equals the level, and GridLAB-D solves the feeder at `baselineTap`.
4. **CVR runs.** For each load level, the CVR tap is chosen from that level's baseline minimum meter voltage Vmin (120 V base):
    - lower = floor((Vmin / 114 - 1) x 100) - 1
    - If lower is negative, the CVR tap equals `baselineTap`; otherwise CVR tap = `baselineTap` - lower.

    This lowers voltage in 1% steps while aiming to keep the lowest meter voltage at or above about 114 V. GridLAB-D then solves the feeder again at the CVR tap.
5. **Recorded results per run.** Substation real power (W), power factor (P/S at the regulator input), total losses (sum of the magnitudes of complex losses over all lines and transformers), average of the three phase voltage magnitudes at the regulator output divided by 60, and minimum and maximum meter voltage divided by 2.
6. **Monthly reductions.** For each month, the peak reduction (baseline minus CVR substation real power) is linearly interpolated between two load levels around Peak Load. The energy reduction (same quantity) and loss reduction are interpolated around Avg Load.
7. **Dollars.**
    - Energy ($) = energy reduction (kW) x (wholesale cost - retail price)
    - Peak ($) = peak reduction (kW) x seasonal demand charge
    - Loss ($) = loss reduction (kW) x wholesale cost
8. **Lifetime savings.** Annual savings A = sum of the 36 monthly dollar values. Cumulative savings in year n = (A - O&M cost) x n - capital cost, for n = 0 to 30.

## Assumptions and Limitations

### Both modes

- The feeder must have a regulator whose `from` end is the SWING bus; a feeder without one fails.
- If the yearly savings equal the O&M cost, the payback calculation divides by zero and the run fails.
- A saved cvrStatic model keeps its inputs and results. Running it again from its page saves it as a cvrDynamic model in Quick Estimate mode. Its savings then change, because cvrStatic paired each load level with the other level's reduction: the public demo's yearly savings go from $1,698 to $3,047, and its payback from year 21 to year 11.
- The model needs no internet access. It requires GridLAB-D, which is installed with the OMF.

### Hourly Simulation

- The default feeder (`ABEC Frank pre calib`) has constant loads, so its time series are flat apart from controller actions. Use a feeder with time-varying loads, such as `ABEC Frank Calibrated with Voltage`, for meaningful results.
- Savings are not annualized. The yearly figure used for the lifetime chart is the total for the simulated hours only (100 hours by default). To get an annual estimate, simulate a full year (8760 hours, starting January 1).
- The monthly savings table always shows only January. Months after January are calculated but not displayed, and if the simulation does not include January the row shows no valid values.
- The first month's hours are counted from the simulation start, not from the start of the calendar month, so a run that starts mid-month assigns hours to the wrong months.
- A simulation that extends past December 31 of its start year fails.
- The Voltage Node Name has no default and is not checked unless the feeder includes `subScadaCalibrated1.player`. Enter a valid node name; a blank or incorrect value is passed to GridLAB-D as is.
- The search for the substation regulator depends on object order in the feeder: a feeder can stop with "Invalid feeder selected" if any regulator is listed before the SWING bus. The Quick Estimate does not have this limitation.
- Capacitors in MANUAL control are switched to VOLT control in both runs, so the No CVR case may differ from the feeder as built.
- Only the first capacitor is charted; only the substation regulator is recorded.
- Voltages are put on a 120 V base by fixed factors: substation voltage divided by 60 (assumes 7.2 kV phase-to-neutral) and meter `voltage_12` divided by 2 (assumes 240 V triplex service).
- The IVVC settings (desired power factor 0.99, `d_max` 0.6, `d_min` 0.1, 300 s capacitor delay) are fixed and cannot be changed from the input form.

### Quick Estimate

- Each load level is a single static power flow; time-of-day load shape and controller dynamics are not modeled.
- The 114 V minimum-voltage target and the regulator settings (10 taps each way, 10% regulation, all phases moved together) are fixed. The CVR tap is not limited to the -10 to +10 range.
- Only `triplex_node` loads are converted and scaled. Three-phase `load` objects stay at their original values at every load level.
- Known calculation defects that affect the monthly and payback results:
    - For a value between two load levels, the bracketing levels are the level below and the second level above, skipping the nearest level above. Values below the lowest level use the first two levels, and values above the ninth level use the last two levels.
    - Energy and loss dollars multiply a kW reduction by a $/kWh rate without multiplying by the hours in the month, so they amount to roughly one hour of savings per month. This is why energy and loss bars are very small compared with peak savings, and why annual savings and payback are dominated by peak reduction.
    - Losses are summed as apparent-power magnitudes (VA) and valued at an energy rate. The energy reduction is measured at the substation and already includes the loss reduction, so loss savings are counted in both terms.
- The ZIP, power factor and Baseline Tap fields are not validated. Z + I + P is not checked to equal 1.
- The run fails if any `triplex_node` lacks `power_12`, if a `power_12` value has a negative reactive part (for example `100-50j`), if any monthly value is 0, or if the rounded minimum and maximum monthly values are equal (the load-level step becomes zero). A `power_12` value with no reactive part (for example `100`) does not fail, but its last character is dropped.

## Related Models

- [gridlabMulti](Models-~-gridlabMulti.md): general side-by-side comparison of GridLAB-D runs.
- [solarEngineering](Models-~-solarEngineering.md): GridLAB-D time series with regulator tap, capacitor switching and meter voltage outputs.
- [voltageDrop](Models-~-voltageDrop.md): snapshot view of voltage along the feeder, useful for choosing an end-of-line node or checking end-of-line voltage before choosing a baseline tap.
- Background reading: [Load Profile Effect on CVR](Other-~-Load-Profile-effect-on-CVR.md).
