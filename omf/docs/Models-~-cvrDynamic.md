## Introduction

The cvrDynamic model estimates the costs and benefits of conservation voltage reduction (CVR) on a distribution feeder over a period of time. It answers the question: if an integrated volt-VAR controller (IVVC) lowers voltage on this feeder, how much do peak demand, energy sales and line losses change, and what is that worth to the utility? It is intended for utility planners and engineers evaluating a CVR or volt-VAR program.

The model runs two hourly time-series power flows in GridLAB-D (forward-backward sweep solver): one with the feeder's existing controls ("No CVR") and one with a GridLAB-D `volt_var_control` object added ("With CVR"). It then compares the two runs and values the differences with the economic inputs. Compared with the [cvrStatic](Models-~-cvrStatic.md) model, which solves single snapshots at a set of load levels, cvrDynamic simulates the controller's behavior hour by hour.

## Walkthrough

### Running the example

1. From the OMF home page, choose New Model and select cvrDynamic.
2. The model is created with the public feeder `ABEC Frank pre calib` (`omf/static/publicFeeders/ABEC Frank pre calib.omd`) and a 100-hour simulation starting 2011-01-01. The loads on this feeder are constant `triplex_node` loads (fixed `power_12` values with no players or schedules), so the substation load does not follow a daily shape; only controller actions change the results from hour to hour.
3. For time-varying results, click **Open Editor** and use the editor's "Load from model..." option to load the public feeder `ABEC Frank Calibrated with Voltage` (`omf/static/publicFeeders/ABEC Frank Calibrated with Voltage.omd`). That feeder drives its loads from an hourly SCADA player (`subScadaCalibrated1.player`, covering 2011-01-01 00:00 to 2011-12-31 23:00) and the substation voltage from three phase voltage players.
4. In the editor, find a node near the end of the feeder, copy its name, and paste it into **Voltage Node Name**. The IVVC uses this node's voltage to decide how far it can lower voltage.
5. Click **Run Model**. Run time depends on feeder size and simulation length; each run performs two GridLAB-D simulations of the full period.

### Inputs

The **Feeder** field is an **Open Editor** button that opens the model's feeder in the OMF map editor. The feeder must have a SWING bus and a regulator whose `from` end is the SWING bus (the substation regulator). Triplex meters are needed for the meter-voltage charts; capacitors are optional.

| Input | Default | Units | Description |
|---|---|---|---|
| Voltage Node Name (`voltageNodes`) | blank | node name | Name of the end-of-line node whose voltage the IVVC measures (passed to the `volt_var_control` object's `voltage_measurements`). There is no default; enter a node name from the feeder. |
| Capital Cost (`capitalCost`) | 30000 | $ | Up-front cost of the CVR/IVVC installation. |
| OM Cost (`omCost`) | 1000 | $ per year | Operation and maintenance cost subtracted from savings each year. |
| Wholesale Energy Cost ($/kWh) (`wholesaleEnergyCostPerKwh`) | 0.06 | $/kWh | Cost of purchased energy; used to value loss reduction and in the energy-sales margin. |
| Retail Energy Cost ($/kWh) (`retailEnergyCostPerKwh`) | 0.10 | $/kWh | Price of energy sold to members; used in the energy-sales margin. |
| Spring Demand Charge ($/kW) (`peakDemandCostSpringPerKw`) | 5 | $/kW per month | Demand charge applied to March, April and May. |
| Summer Demand Charge ($/kW) (`peakDemandCostSummerPerKw`) | 10 | $/kW per month | Demand charge applied to June, July and August. |
| Fall Demand Charge ($/kW) (`peakDemandCostFallPerKw`) | 6 | $/kW per month | Demand charge applied to September, October and November. |
| Winter Demand Charge ($/kW) (`peakDemandCostWinterPerKw`) | 8 | $/kW per month | Demand charge applied to December, January and February. |
| Simulation start date (YYYY-MM-DD) (`simStart`) | 2011-01-01 | date | First day of the simulation; the run starts at 00:00 on this date. |
| Simulation length (HOURS) (`simLengthHours`) | 100 | hours | Number of hourly time steps to simulate. The run must end in the same calendar year it starts in. |

When using a SCADA-driven feeder such as `ABEC Frank Calibrated with Voltage`, keep the simulation dates inside the period covered by its player files (2011 for that feeder). The last SCADA point is 2011-12-31 23:00, so a full 8760-hour run starting 2011-01-01 (which ends at 2012-01-01 00:00) also shows the date warning described below.

### Outputs

Outputs appear in this order on the model page.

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

**Projected Savings From CVR Over System Lifetime.** A line chart (series name "Annual Savings") of cumulative net savings in dollars for years 0 through 30 after installation. Year 0 equals minus the capital cost; each year adds (simulated-period savings minus O&M cost).

The Raw Input and Output Files section lists the GridLAB-D input and recorder files and several matplotlib PNG images that are generated but not shown on the page.

## Methodology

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

## Assumptions and Limitations

- The default feeder (`ABEC Frank pre calib`) has constant loads, so its time series are flat apart from controller actions. Use a feeder with time-varying loads, such as `ABEC Frank Calibrated with Voltage`, for meaningful results.
- Savings are not annualized. The yearly figure used for the lifetime chart is the total for the simulated hours only (100 hours by default). To get an annual estimate, simulate a full year (8760 hours, starting January 1).
- The monthly savings table always shows only January. Months after January are calculated but not displayed, and if the simulation does not include January the row shows no valid values.
- The first month's hours are counted from the simulation start, not from the start of the calendar month, so a run that starts mid-month assigns hours to the wrong months.
- A simulation that extends past December 31 of its start year fails.
- The Voltage Node Name has no default and is not checked unless the feeder includes `subScadaCalibrated1.player`. Enter a valid node name; a blank or incorrect value is passed to GridLAB-D as is.
- The feeder must have a regulator whose `from` end is the SWING bus. The search for it depends on object order in the feeder: a feeder can stop with "Invalid feeder selected" if the regulator is listed before the SWING bus, and a feeder without such a regulator fails.
- Capacitors in MANUAL control are switched to VOLT control in both runs, so the No CVR case may differ from the feeder as built.
- Only the first capacitor is charted; only the substation regulator is recorded.
- Voltages are put on a 120 V base by fixed factors: substation voltage divided by 60 (assumes 7.2 kV phase-to-neutral) and meter `voltage_12` divided by 2 (assumes 240 V triplex service).
- The IVVC settings (desired power factor 0.99, `d_max` 0.6, `d_min` 0.1, 300 s capacitor delay) are fixed and cannot be changed from the input form.
- If period savings equal the annual O&M cost, the payback calculation divides by zero and the run fails.
- The model needs no internet access. It requires GridLAB-D, which is installed with the OMF.

## Related Models

- [cvrStatic](Models-~-cvrStatic.md): quick CVR estimate from monthly average and peak loads using snapshot power flows; uses the same economic inputs.
- [gridlabMulti](Models-~-gridlabMulti.md): general side-by-side comparison of GridLAB-D runs.
- [solarEngineering](Models-~-solarEngineering.md): GridLAB-D time series with regulator tap, capacitor switching and meter voltage outputs.
- [voltageDrop](Models-~-voltageDrop.md): snapshot view of voltage along the feeder, useful for choosing an end-of-line node.
- Background reading: [Load Profile Effect on CVR](Other-~-Load-Profile-effect-on-CVR.md).
