## Introduction

The storagePeakShave model estimates the value of a battery fleet owned by a distribution utility. It has two modes:

- **Peak Shaving** (the default) values the battery by the demand charges it saves (monthly peak reduction x demand charge). Energy storage can have several value streams; this mode counts only the savings in demand charges. It answers the question: for a given battery fleet, load curve and dispatch strategy, how much is each month's peak reduced, what is it worth, and what are the net present value (NPV) and simple payback period (SPP)?
- **Arbitrage** values the battery by buying energy when the hourly energy price is low and discharging when the price is high (energy price arbitrage). It answers the question: with a given fleet, a year of hourly prices, and fixed charge and discharge price thresholds, how much does the battery earn each month, and what are the NPV and SPP of the investment?

Arbitrage replaces the former storageArbitrage model: saved storageArbitrage models open as storagePeakShave models in Arbitrage mode, with their inputs and results.

Peak Shaving offers four dispatch strategies. Optimal, Daily and Custom Dispatch are rule-based, hour-by-hour Python simulations that run without a solver or internet connection. Prediction forecasts the load with a neural network (TensorFlow/Keras, through the OMF `forecast.py` library) and schedules the battery each day with a small linear program solved by PuLP. In the current code a Prediction run stops with an error before it produces results (see Assumptions and Limitations), so only Optimal, Daily and Custom Dispatch give results. Arbitrage is also a rule-based, hour-by-hour simulation with no solver or grid model, meant for quick screening; a run takes a few seconds and needs no internet connection. Both modes compute NPV with the `numpy_financial` package.

## Walkthrough

### Running the example

Create a new storagePeakShave model from the OMF home page and give it a name. The model opens in Peak Shaving mode. The default inputs describe:

- 100 battery units of 7 kWh and 5 kW each (700 kWh and 500 kW in total) at $7,140 per unit installed.
- A demand charge of $20/kW per month.
- The hourly load in `omf/static/testFiles/Texas_1yr_Load.csv`: 8760 values from about 7,846 kW to 26,499 kW. The file name box shows Texas_1yr_Load.csv.
- The Optimal dispatch strategy.

The default inputs also hold example files for the other strategies, `omf/static/testFiles/dispatchStrategy.csv` (Custom Dispatch), `omf/static/testFiles/Texas_17yr_TempAndLoad.csv` (Prediction history) and the pre-trained network `omf/static/testFiles/NCENT.h5` (Prediction model), and the price curve `omf/static/testFiles/priceCurve_Copy.csv` for Arbitrage mode. Each file name box shows the name of its example file. Click **Run Model** to see the results.

### Running an arbitrage analysis

1. Set **Mode** to Arbitrage. The form then shows the "Time Of Use Price Information" inputs in place of Demand Charge Cost, Electricity Cost and the "Dispatch Strategy" inputs. The default price curve, `omf/static/testFiles/priceCurve_Copy.csv`, holds 8760 hourly prices: $0.06/kWh in most hours and $0.20 to $0.22/kWh for four hours each evening (1,460 hours a year). With the default thresholds (discharge at $0.15/kWh or more, charge at $0.07/kWh or less), the battery empties during the evening high-price hours and refills in the low-price hours after them, about one cycle per day.
2. The battery, financial and demand inputs that both modes share keep their values when you switch. The former storageArbitrage example has a Unit Quantity of 10, a Battery Round Trip Efficiency of 92% and an Inverter & Transformer Efficiency of 97.5%, with the demand curve `omf/static/testFiles/FrankScadaValidCSV_Copy.csv` (8760 hourly substation loads from about 802 kW to 6,746 kW). Enter these to reproduce it. The demand curve changes only the Demand Before and After Storage chart, not the dollar results.
3. Click **Run Model**.

### Inputs

**Mode**

| Input | Default | Options | Description |
|---|---|---|---|
| Mode (`mode`) | Peak Shaving (`peakShave`) | Peak Shaving (`peakShave`), Arbitrage (`arbitrage`) | The analysis to run. The form shows only the chosen mode's inputs; the other mode's inputs keep their values. |

Under the "Economic Variables" header (battery specifications, costs, rates and the load file):

| Input (field) | Default | Units | Description |
|---|---|---|---|
| Unit Capacity (kWh-AC) (`cellCapacity`) | 7 | kWh per unit | Energy rating of one battery unit. |
| Charge Rating (kW) (`chargeRate`) | 5 | kW per unit | Maximum charging power of one unit. |
| Discharge Rating (kW) (`dischargeRate`) | 5 | kW per unit | Maximum discharging power of one unit. |
| Unit Quantity (`cellQuantity`) | 100 | units (whole number) | Number of identical units. Fleet power and energy are the per-unit values times this number. |
| Maximum Depth of Discharge (%) (`dodFactor`) | 100 | % | Share of nameplate energy that can be used. Usable energy = Unit Quantity x Unit Capacity x DoD. |
| Battery Round Trip Efficiency (%) (`batteryEfficiency`) | 100 | % | DC round-trip efficiency of the battery. Used only in Arbitrage mode (see Limitations). |
| Inverter & Transformer Efficiency (%) (`inverterEfficiency`) | 100 | % | One-way conversion efficiency. Used only in Arbitrage mode, whose AC round-trip efficiency is Battery Round Trip Efficiency x (Inverter & Transformer Efficiency)^2: 87.5% with the former storageArbitrage example's 92% and 97.5%. |
| Unit Cost (installed) (`cellCost`) | 7140 | $ per unit | Installed cost of one unit. Capital cost = Unit Cost x Unit Quantity, paid in year 0. |
| Battery Cycles in Lifetime (`batteryCycleLife`) | 5000 | full cycles (whole number) | Used for the battery life estimate and LCOE. |
| Demand Charge Cost ($/kW) (`demandCharge`) | 20 | $/kW per month | Peak Shaving only. Value of each kW of monthly peak reduction. |
| Electricity Cost ($/kWh) (`retailCost`) | 0.06 | $/kWh | Peak Shaving only. Cost of recharge energy. Used only in the LCOE; it does not enter the cash flow. |
| Financial Projection Length (years) (`projYears`) | 15 | years (whole number) | Length of the cash flow. |
| Discount Rate (%) (`discountRate`) | 2.5 | % per year | Rate used for NPV. |
| Demand Curve (.csv file) (stored as `input_demandCurve.csv`, named in `demandCurveDataFileName`; name shown in `fileName`) | Texas_1yr_Load.csv | kW | Hourly load for one year. In Peak Shaving it is used by Optimal, Daily and Custom Dispatch; Prediction uses the historical curve instead. In Arbitrage it is used only to draw the Demand Before and After Storage chart. |

Under the "Dispatch Strategy" header, shown in Peak Shaving mode only. All of these inputs are shown whatever the strategy; each one is used only by the strategy named in its label.

| Input (field) | Default | Units | Description |
|---|---|---|---|
| Dispatch Strategy (`dispatchStrategy`) | Optimal | - | Prediction, Optimal, Daily or Custom Dispatch. See Methodology. Prediction does not currently complete (see Limitations). |
| Daily Dispatch - Starting Peak Hour (`startPeakHour`) | 18 | hour of day, 0-23 | Daily only. First hour of the daily discharge window. |
| Daily Dispatch - Ending Peak Hour (`endPeakHour`) | 22 | hour of day, 0-23 | Daily only. Last hour of the discharge window (inclusive). |
| Custom Dispatch Strategy (.csv file) (stored as `input_customDispatchStrategy.csv`; name shown in `fileNameOther`) | dispatchStrategy.csv | 0 or 1 per hour | Custom Dispatch only. Hourly schedule (format below). |
| Prediction - Historical Curve (.csv file) (stored as `input_histCurve.csv`; name shown in `histFileName`) | Texas_17yr_TempAndLoad.csv | kW and degrees C | Prediction only. Multi-year hourly load and temperature history (format below). |
| Prediction - Epochs (`epochs`) | 1 | training passes | Prediction only, when New Model is True. Number of training passes for the neural network; the form tip estimates about 1 minute per 10 epochs. |
| Prediction - New Model (`newModel`) | False | True / False | Prediction only. True trains a new network on the history; False uses the network in Model upload. |
| Model upload (stored as `input_model.h5`; name shown in `modelFileName`) | NCENT.h5 | Keras .h5 file | Prediction only, when New Model is False. Pre-trained neural network. |

Under the "Time Of Use Price Information" header, shown in Arbitrage mode only:

| Input (field) | Default | Units | Description |
|---|---|---|---|
| Price Curve (.csv file) (stored as `input_priceCurve.csv`, named in `priceCurveDataFileName`; name shown in `priceFileName`) | priceCurve_Copy.csv | $/kWh | Hourly energy price for one year. Drives dispatch and all dollar results. |
| Price Threshold for Discharge ($) (`dischargePriceThreshold`) | 0.15 | $/kWh | The battery discharges in every hour where the price is greater than or equal to this value. |
| Price Threshold for Charge ($) (`chargePriceThreshold`) | 0.07 | $/kWh | The battery charges in every hour where the price is less than or equal to this value (and the discharge test did not apply). |

Models saved before the two modes were merged have no inputs for the other mode. When such a model opens, the other mode's inputs show the defaults above and its file inputs are empty; check them, and choose the files the other mode needs, before switching the model to that mode.

### Input file formats

**Demand curve** (kW), one value per hour of a non-leap year, starting 1 January 00:00, with no header row. Decimals are accepted. The two modes read the file differently:

- Peak Shaving needs exactly one column and exactly 8760 numeric rows. A file with the wrong number of rows or columns stops the run with an "Incorrect CSV size" message; blank lines are skipped when the file is read, so they change the row count, and a value read as missing (for example `NaN`) stops the run with a "NaNs detected" message.
- Arbitrage reads only the first column of each row and ignores the rows after the first 8760. A file with fewer than 8760 rows, a blank line within them, or a non-numeric value stops the run with "Demand CSV file is incorrect format."

First rows of `omf/static/testFiles/Texas_1yr_Load.csv`:

```csv
18584.343617
18524.141392
18532.056616
18647.444612
...
```

Other valid demand files are `omf/static/testFiles/FrankScadaValidCSV_Copy.csv` and [demandExampleWinterPeak.csv](./images/demandExampleWinterPeak.csv).

**Custom dispatch strategy** (Peak Shaving). A CSV file with one column, no header row, and exactly 8760 rows, each 1 or 0, aligned hour by hour with the demand curve. 1 means discharge at full fleet power (until empty); 0 (or any value other than 1) means charge at full fleet power (until full). There is no "idle" value. Rows 17 to 24 (16:00 to 23:00 on 1 January) of `omf/static/testFiles/dispatchStrategy.csv` (discharge from 18:00 through 22:00):

```csv
0
0
1
1
1
1
1
0
...
```

The example file has 48 hours set to 1. Because a 0 always means charge, set 1 for every hour in which charging could raise the peak.

**Prediction historical curve** (Peak Shaving). A CSV file with the header `dates,load,tempc`: a date-time, the load (kW) and the temperature (degrees C), one row per hour, at least 26,280 rows (three years). The last 8760 rows are the study year; the earlier rows are used to train the network. First rows of `omf/static/testFiles/Texas_17yr_TempAndLoad.csv` (148,920 hourly rows, 2002-01-01 to 2018-12-31):

```csv
"dates","load","tempc"
"2002-01-01 00:00:00","10336.304899346236","1.7"
"2002-01-01 01:00:00","10178.052738120132","1.7"
"2002-01-01 02:00:00","10100.887710186462","1.1"
...
```

The six-column format (`load, tempc, year, month, day, hour`) described in [Forecast-Based Dispatch](Other-~-Forecast-Based-Dispatch.md) does not work in this model.

**Price curve** (Arbitrage; $/kWh, so 15 cents per kWh is written 0.15). The same rules as the Arbitrage demand curve: no header row, only the first column of the first 8760 rows is read, and a file with fewer than 8760 rows, a blank line within them, or a non-numeric value stops the run with "Price Curve File is in an incorrect format." Rows 13 to 22 (12:00 to 21:00 on 1 January) of `omf/static/testFiles/priceCurve_Copy.csv`:

```csv
0.06
0.06
0.06
0.06
0.06
0.2
0.22
0.2
0.2
0.06
...
```

### Outputs

The page shows these results, in this order; some appear in one mode only.

**Monthly Cost Comparison** is a table with one column per month (Jan to Dec). In Peak Shaving mode its rows are:

- Existing Demand (kW): for Optimal, Daily and Custom Dispatch this row shows the month's total energy divided by 1,000 (MWh), not the peak (see Limitations). (The Prediction code path would put the month's original peak here.)
- Demand with Battery (kW): Existing Demand minus Reduction Amount, so it has the same problem. (The Prediction code path would put the month's peak with the battery here.)
- Reduction Amount (kW): original monthly peak minus the monthly peak with the battery. Correct for all strategies.
- Value of Reduction ($): Reduction Amount x Demand Charge Cost.

In Arbitrage mode its rows are:

- Energy Offset(kW): energy discharged by the battery in the month. The value is in kWh, although the row label says kW.
- Energy to Recharge (kWh): energy charged in the month divided by the AC round-trip efficiency.
- Energy Offset Savings ($): value of the discharged energy, the sum of hourly discharged kWh x hourly price.
- Cost to Recharge Battery ($): cost of the charging energy, the sum of hourly charged kWh x hourly price, divided by the AC round-trip efficiency.
- Net Benefit ($): Energy Offset Savings minus Cost to Recharge Battery.

**Demand Before and After Storage** is an hourly line chart labeled in watts. "Historical" is the load, "After Storage" is the load with the battery operating, and "Storage Discharge" is the difference (positive when discharging, negative when charging). In Peak Shaving mode the legend also lists a "Day-ahead Prediction" series; it would hold the forecast load for a Prediction run and is empty for the other strategies. A dashed line labeled "Max Power" marks the largest hourly discharge, given in kW.

**Battery State of Charge** shows the hourly state of charge (SoC, %) relative to nameplate energy, with a dashed line labeled "Max specified DOD" at the lowest allowed SoC (100% minus the depth of discharge). The caption gives the annual Cycle Equivalents and the Battery Life in years.

**Price Input** (Arbitrage only) plots the uploaded hourly price curve in $/kWh.

**Cash Flow** shows the Net Benefits for each year after installation as columns (year 0 is the negative capital cost) and the Cumulative Return as a line. The caption gives NPV, SPP and LCOE ($/kWh).

**Forecast Dispatch Accuracy and Effectiveness** (Peak Shaving only) shows the load prediction training and test accuracy. Only a Prediction run fills these values, so with the current code the section always shows "N/A". In the Prediction code the values are 100 minus the mean absolute percent error (MAPE), although the label says MAPE.

The page ends with links to the raw input and output files of the run: the stored input files (`input_demandCurve.csv`, `input_priceCurve.csv` and the others), `batteryDispatch.txt` (hourly battery output, in W, positive when discharging), `allInputData.json` and `allOutputData.json`. A Peak Shaving run also writes `demand.csv`, and a Custom Dispatch run `dispatchStrategy.csv`.

## Methodology

Fleet size: usable energy = Unit Quantity x Unit Capacity x DoD (kWh); fleet charge power = Unit Quantity x Charge Rating; fleet discharge power = Unit Quantity x Discharge Rating (kW). Optimal, Daily, Custom Dispatch and Arbitrage use a 2011 calendar to assign hours to months and days, and the battery starts the year full. Its stored energy changes one-for-one with the energy charged or discharged; losses are not simulated in the state of charge.

### Peak Shaving

**Optimal** (a perfect-foresight heuristic, not a mathematical optimization):

1. Each month gets a target = that month's original peak - shave amount. The shave amount starts at the fleet discharge power for every month.
2. The year is simulated hour by hour. When the load is above the target, the battery discharges min(load - target, fleet discharge power, stored energy). When the load is below the target, it charges min(target - load, fleet charge power, empty space), so recharging never pushes the load above the target.
3. Any month in which the battery is emptied has its shave amount reduced by 1 kW, and the year is simulated again. This repeats until no month empties the battery.

**Daily:** every day the battery discharges at full fleet power (until empty) during the hours from Starting Peak Hour through Ending Peak Hour, and charges at full fleet power (until full) in all other hours. The load does not affect dispatch.

**Custom Dispatch:** the same rule as Daily, but driven by the hourly 0/1 file: 1 = discharge at full power, 0 = charge at full power.

**Prediction** (as written in the code; a run does not currently reach the end, see Limitations):

1. The history file is split into a training period (all but the last 8760 hours) and a study year (the last 8760 hours). A neural network either is trained on the training period (New Model = True) or is loaded from Model upload (New Model = False). It predicts the load of the study year from calendar (year, hour, day of week, month), holiday, temperature (with random noise added, and its square) and previous-day load features.
2. For each day of the study year, a linear program (PuLP, default CBC solver) chooses 24 hourly battery outputs that minimize that day's peak of the predicted load. The battery may only discharge (up to fleet discharge power), starts each day full at nameplate energy, and its energy cannot go below zero. No recharging is modeled.
3. The daily schedules are applied to the actual load of the study year to compute the monthly peaks.

**Savings:** monthly peak reduction (kW) = original monthly peak - monthly peak with the battery. Monthly value = reduction x Demand Charge Cost. Annual benefit = the sum over 12 months.

**LCOE** ($/kWh) = (Cycle Equivalents x Electricity Cost + Cycle Equivalents x Unit Quantity x Unit Cost / Battery Cycles in Lifetime) / (Cycle Equivalents x usable energy).

### Arbitrage

1. **Hourly dispatch.** For each hour of the year, in order: if price >= discharge threshold, discharge min(fleet discharge power, stored energy); otherwise, if price <= charge threshold, charge min(fleet charge power, usable energy - stored energy); otherwise, do nothing.
2. **Monthly accounting.** For each month the model sums discharged kWh and their value at the hourly price, and charged kWh and their cost at the hourly price. The charged kWh and the charging cost are then divided by the AC round-trip efficiency (Battery Round Trip Efficiency x Inverter & Transformer Efficiency^2).
3. **Annual benefit** = total discharge value - total recharge cost.
4. **LCOE** ($/kWh) = Price Threshold for Charge + Unit Cost / (Battery Cycles in Lifetime x Unit Capacity).

### Both modes

- Cash flow = -(Unit Cost x Unit Quantity) in year 0, then the same annual benefit in each of the Financial Projection Length years. NPV = `numpy_financial.npv(discount rate, cash flow)`, with year 0 undiscounted. SPP = capital cost / annual benefit (years).
- SoC (%) = stored energy / (nameplate energy) x 100 + (100 - DoD %), where nameplate energy = Unit Quantity x Unit Capacity; the unusable reserve is counted as always stored. Peak Shaving plots the stored energy at the end of each hour, Arbitrage at the start of each hour. Cycle Equivalents = the sum of all hour-to-hour drops in SoC, divided by 100. Battery Life (years) = Battery Cycles in Lifetime / Cycle Equivalents.

## Assumptions and Limitations

### Both modes

- Each mode counts one value stream: Peak Shaving only demand charges, Arbitrage only energy-price arbitrage. O&M, degradation, battery replacement and price escalation are not in either cash flow, and the cash flow is not shortened when the calculated battery life is shorter than the projection.
- The battery starts the year full, and that first charge is free.
- If the battery never discharges (for example, a Custom Dispatch file of all 0s, or no hour at the Arbitrage discharge threshold), the run fails with a division-by-zero error (cycle equivalents are 0).
- The calendar is 2011 (365 days); the charts start on 1 January 2011.
- Every new model stores the 7.2 MB historical curve and the network file in its folder, whatever the mode and strategy.
- A saved storageArbitrage model keeps its inputs and results. Running it again from its page stores its demand and price curves as `input_demandCurve.csv` and `input_priceCurve.csv` and saves it as a storagePeakShave model in Arbitrage mode, with the same results.

### Peak Shaving

- Battery Round Trip Efficiency and Inverter & Transformer Efficiency are read but not used by any strategy, so the battery is effectively lossless. The cost of recharge energy is not in the cash flow.
- Optimal assumes perfect knowledge of the year's load. It reduces the shave in 1 kW steps and re-simulates the whole year for each step, so run time grows with fleet power.
- Daily and Custom Dispatch ignore the load. Charging at full power outside the discharge window can set a new monthly peak (negative savings), and discharge can exceed the load.
- For Optimal, Daily and Custom Dispatch, the "Existing Demand (kW)" and "Demand with Battery (kW)" rows of the Monthly Cost Comparison show monthly energy / 1,000 (MWh) and that value minus the peak reduction. Reduction Amount and Value of Reduction are correct.
- The energy term of the LCOE divides the electricity cost by the fleet energy, so it is very small. LCOE is mostly the battery cost per lifetime kWh.
- Prediction requires TensorFlow, which is an optional dependency (the `ml` extra) and is not installed by default. Without it, a Prediction run fails with a missing-module error.
- Even with TensorFlow installed, a Prediction run stops with an error before any results are written: `forecast.makeUsefulDf` returns a pair (feature table, load), but the model passes the pair on as if it were the feature table, which raises an AttributeError ("'tuple' object has no attribute ...") whether New Model is True or False.
- The rest of the Prediction code, which a run does not currently reach, also differs from the other strategies:
  - It ignores the Demand Curve upload; the study year is the last 8760 rows of the historical curve, but the charts still start on 1 January 2011.
  - Its demand chart values are in kW (not W, despite the axis label), discharge is shown as negative, and the "Max Power" value is zero or negative.
  - The state of charge is plotted inverted (100% minus the stored-energy percent).
  - The Discount Rate is used without dividing by 100 (2.5 is applied as 250%), so its NPV is not meaningful.
  - Battery Life and LCOE add a fixed 10 to their denominators.
  - Its daily LP ignores Maximum Depth of Discharge and assumes a full battery every morning. The battery output in the first hour of each day does not reduce the stored energy.
  - The Epochs tip says training stops early if there is no improvement within 10 epochs; the training code has no early stopping.
- Daily Dispatch hours must be whole numbers; a decimal value stops the run with an error.
- If the total monthly peak reduction is exactly zero, the run fails with a division-by-zero error (SPP). If Daily or Custom Dispatch raises the peaks overall, the annual benefit, NPV and SPP are negative.

### Arbitrage

- The thresholds are fixed for the whole year. There is no look-ahead or optimization, so the battery does not wait for the highest prices or the lowest prices within a day.
- The battery is a price-taker: its charging and discharging do not affect prices.
- Round-trip efficiency is applied only in the monthly accounting (to recharge energy and cost), not in the hourly state of charge.
- The demand curve does not limit discharge, so "After Storage" demand can fall below zero. The demand curve has no effect on any dollar result.
- The discharge test is applied first. If the charge threshold is at or above the discharge threshold, hours that meet both tests discharge.
- The input tooltips say the battery discharges when the price is "greater than" and charges when it is "less than" the threshold; the code uses "greater than or equal to" and "less than or equal to".
- The threshold labels show "($)"; the values are in $/kWh. Unit Cost (installed) is in $ per unit.
- The "Energy Offset(kW)" row of the Monthly Cost Comparison is in kWh.
- SPP has no meaning when the annual net benefit is zero or negative.
- LCOE values all stored energy at the charge threshold price, not at the prices actually paid, and ignores efficiency and depth of discharge.

## Related Models

- [storageDeferral](Models-~-storageDeferral.md): uses the same battery inputs to size storage that keeps a transformer or line under a loading limit.
- [microgridDesign](Models-~-microgridDesign.md): optimizes storage (and other DER) sizing and dispatch against a full utility tariff with REopt, instead of fixed dispatch rules or price thresholds.
- [derConsumer](Models-~-derConsumer.md): REopt-based battery and DER dispatch from the consumer's view, including demand-charge savings (experimental and hidden from the New Model menu).
- [vbatDispatch](Models-~-vbatDispatch.md): monthly peak shaving with a virtual battery built from thermostatically controlled loads.
- [vbatStacked](Models-~-vbatStacked.md): values stacked services, including arbitrage, for virtual batteries built from flexible loads.
- [Forecast-Based Dispatch](Other-~-Forecast-Based-Dispatch.md): background on the neural-network load forecast used by the Prediction strategy.
