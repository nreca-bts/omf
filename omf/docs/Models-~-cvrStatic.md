## Introduction

The cvrStatic model gives a quick estimate of the costs and benefits of conservation voltage reduction (CVR) on a distribution feeder, including peak demand, energy and loss reductions. It answers the question: given this feeder and its monthly average and peak demand, how much would lowering the substation regulator tap save each month, and how long would a CVR investment take to pay back? It is intended for utility planners who want a first-pass estimate without hourly load data.

The model uses GridLAB-D to solve single-time-step power flows. It converts the feeder's residential loads to ZIP loads, solves the feeder at ten load levels with a baseline regulator tap and with a lowered (CVR) tap (20 GridLAB-D runs), interpolates the results to each month's average and peak load, and values the reductions with the economic inputs. For an hour-by-hour simulation with a volt-VAR controller, see [cvrDynamic](Models-~-cvrDynamic.md). For background on how load composition affects CVR, see [Load Profile Effect on CVR](Other-~-Load-Profile-effect-on-CVR.md).

## Walkthrough

### Running the example

1. From the OMF home page, choose New Model and select cvrStatic.
2. The model is created with the public feeder `ABEC Columbia` (`omf/static/publicFeeders/ABEC Columbia.omd`) and monthly average and peak loads for the Coloma substation that feeds it (the defaults in the Avg Load and Peak Load rows).
3. Click **Run Model**. The model's code notes that the 20 GridLAB-D runs can take about a minute; on a fast machine they finish sooner.

To use a different feeder, click **Open Editor** and use the editor's "Load from model..." option. The feeder must have a SWING bus with a regulator connected directly from it, and its residential loads must be `triplex_node` objects with a `power_12` value written as `P+Qj` (for example `1607.04+635.894j`).

![cvrStatic_Inputs](images/cvrStatic_Inputs.jpg)

*The input form. The cost and demand-charge values in this screenshot differ from the current defaults listed below.*

### Inputs

**Feeder.** An **Open Editor** button that opens the model's feeder in the OMF map editor.

**Costs and load model**

| Input | Default | Units | Description |
|---|---|---|---|
| Capital Cost (`capitalCost`) | 30000 | $ | Up-front cost of the CVR installation. |
| OM Cost (`omCost`) | 1000 | $ per year | Operation and maintenance cost subtracted from savings each year. |
| Wholesale Energy Cost ($/kWh) (`wholesaleEnergyCostPerKwh`) | 0.06 | $/kWh | Cost of purchased energy; values loss reduction and is used in the energy-sales margin. |
| Retail Energy Cost ($/kWh) (`retailEnergyCostPerKwh`) | 0.10 | $/kWh | Price of energy sold to members; used in the energy-sales margin. |
| Spring Demand Charge ($/kW) (`peakDemandCostSpringPerKw`) | 5 | $/kW per month | Applied to March, April and May. |
| Summer Demand Charge ($/kW) (`peakDemandCostSummerPerKw`) | 10 | $/kW per month | Applied to June, July and August. |
| Fall Demand Charge ($/kW) (`peakDemandCostFallPerKw`) | 6 | $/kW per month | Applied to September, October and November. |
| Winter Demand Charge ($/kW) (`peakDemandCostWinterPerKw`) | 8 | $/kW per month | Applied to December, January and February. |
| baselineTap (`baselineTap`) | 3 | tap steps | Substation regulator tap position for the no-CVR case, on all three phases. The model configures the regulator with 10 raise and 10 lower taps and 10% regulation, so each step is 1% of nominal voltage and the range is -10 to +10. |
| Z (%) (`z_percent`) | 0.5 | fraction (0 to 1) | Constant-impedance share of each load. |
| I (%) (`i_percent`) | 0.0 | fraction (0 to 1) | Constant-current share of each load. |
| P (%) (`p_percent`) | 0.5 | fraction (0 to 1) | Constant-power share of each load. Z + I + P should equal 1. |
| Power factor (`power_factor`) | 0.9 | power factor | Power factor applied to the impedance, current and power parts of every load. |

Although labeled "%", the Z, I and P inputs are fractions: enter 0.5, not 50. Loads with a higher constant-impedance share respond more to voltage and give larger CVR savings.

**Monthly loads.** A 2 x 12 table, one column per month. Values are in watts (W).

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

Avg Load is the month's average demand at the substation; Peak Load is the month's maximum demand.

### Outputs

Outputs appear in this order on the model page.

**Historical Loads.** Column chart of each month's peak and average load in kW, taken directly from the inputs. Use it to check the monthly values for typing errors.

**One Line Diagram.** An image of the feeder network, colored by component type, to confirm the model ran on the intended feeder.

**Projected Savings by Month.** Stacked columns of utility savings in dollars for each month: Energy Reduction, Loss Reduction and Peak Reduction. Energy Reduction is normally negative because reduced energy sales lose the retail-minus-wholesale margin. With the default inputs the energy and loss bars are very small compared with the peak bar (see Limitations).

![cvrStatic_Savings](images/cvrStatic_ProjectedSavings.jpg)

*Example from an older run with different inputs. The Peak Reduction series has been turned off in the legend, so only the energy and loss bars are visible.*

**Projected Avoided Cost.** Cumulative net savings in dollars for years 0 through 30. Year 0 equals minus the capital cost. A vertical "Simple Payback" line marks the first year in which cumulative savings reach zero or more; it is omitted if that does not happen within 30 years.

![cvrStatic_AvoidedCost](images/cvrStatic_ProjectedAvoidedCost.jpg)

*Example from an older run with different inputs.*

In a run with the current default inputs, annual savings were about $424, below the $1,000 O&M cost, so cumulative savings fell each year and no Simple Payback line was drawn.

**Power Flows at Various Loads.** Despite its title, this table lists the monthly results, one row per month, with these columns: `monthId`, `monthName`, `histAverage` (W), `histPeak` (W), `season`, `peakReduction` (W), `energyReduction` (W), `lossReduction` (VA), `energyReductionDollars`, `peakReductionDollars`, `lossReductionDollars`.

**Savings at Various Loads.** The same monthly table from the `season` column onward.

The per-load-level power flow results are not shown on the page. They are in the Raw Input and Output Files section as `powerflowTable.png`, with columns `doingCvr`, `loadLevel` (W), `realPower` (W), `powerFactor`, `losses`, `subVoltage` (120 V base), `lowVoltage` and `highVoltage` (120 V base). The raw files also include `moneyTable.png`, `spendChart.png`, `savingsChart.png`, `scadaChart.png`, `feederChart.png` and the GridLAB-D input and recorder files.

## Methodology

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

- Each load level is a single static power flow; time-of-day load shape and controller dynamics are not modeled.
- The 114 V minimum-voltage target and the regulator settings (10 taps each way, 10% regulation, all phases moved together) are fixed. The CVR tap is not limited to the -10 to +10 range.
- Only `triplex_node` loads are converted and scaled. Three-phase `load` objects stay at their original values at every load level.
- Known calculation defects that affect the monthly and payback results:
    - The interpolation pairs the lower load level with the reduction at the higher level and vice versa, so each monthly reduction is mirrored within its bracket.
    - For a value between two load levels, the bracketing levels are the level below and the second level above, skipping the nearest level above. Values below the lowest level use the first two levels, and values above the ninth level use the last two levels.
    - Energy and loss dollars multiply a kW reduction by a $/kWh rate without multiplying by the hours in the month, so they amount to roughly one hour of savings per month. This is why energy and loss bars are very small compared with peak savings, and why annual savings and payback are dominated by peak reduction.
    - Losses are summed as apparent-power magnitudes (VA) and valued at an energy rate. The energy reduction is measured at the substation and already includes the loss reduction, so loss savings are counted in both terms.
- The ZIP, power factor and baselineTap fields are not validated. Z + I + P is not checked to equal 1.
- The run fails if the feeder has no regulator connected directly from the SWING bus, if any `triplex_node` lacks `power_12`, if a `power_12` value has a negative reactive part (for example `100-50j`), if any monthly value is 0, if the rounded minimum and maximum monthly values are equal (the load-level step becomes zero), or if annual savings exactly equal the O&M cost (the payback calculation divides by zero). A `power_12` value with no reactive part (for example `100`) does not fail, but its last character is dropped.
- The model needs no internet access. It requires GridLAB-D, which is installed with the OMF.

## Related Models

- [cvrDynamic](Models-~-cvrDynamic.md): hourly GridLAB-D simulation with an integrated volt-VAR controller; same economic inputs and similar savings outputs.
- [gridlabMulti](Models-~-gridlabMulti.md): general side-by-side comparison of GridLAB-D runs.
- [voltageDrop](Models-~-voltageDrop.md): snapshot view of voltage along the feeder, useful for checking end-of-line voltage before choosing a baseline tap.
