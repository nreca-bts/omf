## Introduction

The storagePeakShave model estimates the value of a battery fleet owned by a distribution utility. It has three modes:

- **Peak Shaving** (the default) values the battery by the demand charges it saves (monthly peak reduction x demand charge). Energy storage can have several value streams; this mode counts only the savings in demand charges. It answers the question: for a given battery fleet, load curve and dispatch strategy, how much is each month's peak reduced, what is it worth, and what are the net present value (NPV) and simple payback period (SPP)?
- **Arbitrage** values the battery by buying energy when the hourly energy price is low and discharging when the price is high (energy price arbitrage). It answers the question: with a given fleet, a year of hourly prices, and fixed charge and discharge price thresholds, how much does the battery earn each month, and what are the NPV and SPP of the investment?
- **Upgrade Deferral** finds the number of battery units needed to keep the loading of a substation transformer or a line at or below a limit for one year, and compares the cost of those batteries with the carrying cost of the equipment upgrade they would defer. The limit stands for a thermal or voltage limit of the equipment. This mode is meant for quick screening of "non-wires" alternatives by utility planners.

Arbitrage replaces the former storageArbitrage model, and Upgrade Deferral the former storageDeferral model: saved storageArbitrage and storageDeferral models open as storagePeakShave models in Arbitrage or Upgrade Deferral mode, with their inputs and results.

Peak Shaving offers four dispatch strategies. Optimal, Daily and Custom Dispatch are rule-based, hour-by-hour Python simulations that run without a solver or internet connection. Prediction forecasts the load with a neural network (TensorFlow/Keras, through the OMF `forecast.py` library) and schedules the battery each day with a small linear program solved by PuLP. In the current code a Prediction run stops with an error before it produces results (see Assumptions and Limitations), so only Optimal, Daily and Custom Dispatch give results. Arbitrage is also a rule-based, hour-by-hour simulation, and Upgrade Deferral combines one with a unit-by-unit search for the battery count. Neither uses a solver or grid model; both are meant for quick screening, a run usually takes a few seconds, and neither needs an internet connection. Peak Shaving and Arbitrage compute NPV with the `numpy_financial` package; Upgrade Deferral compares undiscounted costs.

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
2. The inputs that the modes share keep their values when you switch. The former storageArbitrage example has a Unit Quantity of 10, a Battery Round Trip Efficiency of 92% and an Inverter & Transformer Efficiency of 97.5%, with the demand curve `omf/static/testFiles/FrankScadaValidCSV_Copy.csv` (8760 hourly substation loads from about 802 kW to 6,746 kW). Enter these to reproduce it. The demand curve changes only the Demand Before and After Storage chart, not the dollar results.
3. Click **Run Model**.

### Running an upgrade deferral analysis

1. Set **Mode** to Upgrade Deferral. The form then shows the "Transformer Deferral" inputs and hides Unit Quantity (this mode finds the number of units), Demand Charge Cost, Financial Projection Length, Discount Rate and the "Dispatch Strategy" inputs. The defaults describe a loading limit of 26 MVA (treated as 26,000 kW) and a $2,000,000 upgrade that would otherwise be needed in 2 years, with a 7% per year carrying cost.
2. Choose a demand curve that is over the limit in some hours only (see Assumptions and Limitations). A new model's default, Texas_1yr_Load.csv, is over the limit in 5 hours, and the run finds 184 units.
3. The former storageDeferral example has a Capacity Threshold of 6.3 MVA, a Battery Round Trip Efficiency of 92% and an Inverter & Transformer Efficiency of 97.5%, with the demand curve `omf/static/testFiles/negativeDemand.csv`. That file holds 8760 hourly loadings from -6,746 kW to 5,348 kW. Negative values mean reverse power flow; 5,818 hours are negative. The magnitude exceeds 6,300 kW in 15 hours, all of them reverse-flow hours, so the example sizes storage to reduce backfeed. Enter these to reproduce it. The run finds 223 units, whose $1,592,220 cost is more than the $280,000 carrying cost they avoid (a Net Avoided Cost of -$1,312,220).
4. Click **Run Model**. The model reports the number of units it found, the state of charge over the year, and the avoided-cost comparison.

### Inputs

**Mode**

| Input | Default | Options | Description |
|---|---|---|---|
| Mode (`mode`) | Peak Shaving (`peakShave`) | Peak Shaving (`peakShave`), Arbitrage (`arbitrage`), Upgrade Deferral (`deferral`) | The analysis to run. The form shows only the chosen mode's inputs; the other modes' inputs keep their values. |

Under the "Economic Variables" header (battery specifications, costs, rates and the load file). Inputs that only some modes use are shown in those modes only:

| Input (field) | Default | Units | Description |
|---|---|---|---|
| Unit Capacity (kWh-AC) (`cellCapacity`) | 7 | kWh per unit | Energy rating of one battery unit. |
| Charge Rating (kW) (`chargeRate`) | 5 | kW per unit | Maximum charging power of one unit. |
| Discharge Rating (kW) (`dischargeRate`) | 5 | kW per unit | Maximum discharging power of one unit. |
| Unit Quantity (`cellQuantity`) | 100 | units (whole number) | Peak Shaving and Arbitrage only. Number of identical units. Fleet power and energy are the per-unit values times this number. Upgrade Deferral finds the number of units itself. |
| Maximum Depth of Discharge (%) (`dodFactor`) | 100 | % | Share of nameplate energy that can be used. Usable energy = number of units x Unit Capacity x DoD. |
| Battery Round Trip Efficiency (%) (`batteryEfficiency`) | 100 | % | DC round-trip efficiency of the battery. Used only in Arbitrage and Upgrade Deferral modes (see Limitations). |
| Inverter & Transformer Efficiency (%) (`inverterEfficiency`) | 100 | % | One-way conversion efficiency. Used only in Arbitrage and Upgrade Deferral modes, whose AC round-trip efficiency is Battery Round Trip Efficiency x (Inverter & Transformer Efficiency)^2: 87.5% with the former storageArbitrage and storageDeferral examples' 92% and 97.5%. |
| Unit Cost (installed) (`cellCost`) | 7140 | $ per unit | Installed cost of one unit. Capital cost = Unit Cost x number of units; Peak Shaving and Arbitrage pay it in year 0 of the cash flow. |
| Battery Cycles in Lifetime (`batteryCycleLife`) | 5000 | full cycles (whole number) | Used for the battery life estimate and LCOE. |
| Demand Charge Cost ($/kW) (`demandCharge`) | 20 | $/kW per month | Peak Shaving only. Value of each kW of monthly peak reduction. |
| Electricity Cost ($/kWh) (`retailCost`) | 0.06 | $/kWh | Peak Shaving and Upgrade Deferral only. Cost of recharge energy. Peak Shaving uses it only in the LCOE, not in the cash flow; Upgrade Deferral uses it in the LCOE and in the "Cost of N batteries" bar. |
| Financial Projection Length (years) (`projYears`) | 15 | years (whole number) | Peak Shaving and Arbitrage only. Length of the cash flow. |
| Discount Rate (%) (`discountRate`) | 2.5 | % per year | Peak Shaving and Arbitrage only. Rate used for NPV. |
| Demand Curve (.csv file) (stored as `input_demandCurve.csv`, named in `demandCurveDataFileName`; name shown in `fileName`) | Texas_1yr_Load.csv | kW | Hourly load for one year. In Peak Shaving it is used by Optimal, Daily and Custom Dispatch; Prediction uses the historical curve instead. In Arbitrage it is used only to draw the Demand Before and After Storage chart. In Upgrade Deferral it is the hourly loading of the transformer or line; negative values are reverse flow. |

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

Under the "Transformer Deferral" header, shown in Upgrade Deferral mode only:

| Input (field) | Default | Units | Description |
|---|---|---|---|
| Deferral Type (`deferralType`) | Transmission Line (`line`) | - | Substation Transformer (`subTransformer`) or Transmission Line (`line`). The choice is saved but does not change any result. |
| Capacity Threshold (MVA) (`transformerThreshold`) | 26 | MVA | Loading limit. It is multiplied by 1,000 and compared directly with the kW load, which assumes unity power factor. |
| Hardware Replacement Cost ($) (`avoidedCost`) | 2000000 | $ (whole number) | Cost of the upgrade being deferred. |
| Time to Replacement (yrs) (`yearsToReplace`) | 2 | years (whole number) | How long the upgrade is deferred. |
| Carrying Cost Per Year (%) (`carryingCost`) | 7 | % per year | Annual cost of the capital tied up in the upgrade, as a percent of the replacement cost. |

Models saved before the modes were merged have no inputs for the other modes. When such a model opens, the other modes' inputs show the defaults above and their file inputs are empty; check them, and choose the files the other mode needs, before switching the model to that mode.

### Input file formats

**Demand curve** (kW), one value per hour of a non-leap year, starting 1 January 00:00, with no header row. Decimals are accepted. The modes read the file differently:

- Peak Shaving and Upgrade Deferral need exactly one column and exactly 8760 numeric rows. A file with the wrong number of rows or columns stops the run with an "Incorrect CSV size" message; a header row counts as an extra row, and blank lines are skipped when the file is read, so they change the row count. A value read as missing (for example `NaN`) stops the run with a "NaNs detected" message, and any other non-numeric value also stops the run with an error. Upgrade Deferral accepts negative values, which mean reverse power flow; it compares the magnitude of the load with the limit.
- Arbitrage reads only the first column of each row and ignores the rows after the first 8760. A file with fewer than 8760 rows, a blank line within them, or a non-numeric value stops the run with "Demand CSV file is incorrect format."

First rows of `omf/static/testFiles/Texas_1yr_Load.csv`:

```csv
18584.343617
18524.141392
18532.056616
18647.444612
...
```

First rows of `omf/static/testFiles/negativeDemand.csv`, the former storageDeferral example, which starts in reverse flow:

```csv
-2409.12
-2409.12
-2397.6
-2377.44
-2404.8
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

The page shows these results, in this order; some appear in some modes only.

**Monthly Cost Comparison** (Peak Shaving and Arbitrage) is a table with one column per month (Jan to Dec). In Peak Shaving mode its rows are:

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

**Demand Before and After Storage** is an hourly line chart labeled in watts. "Historical" is the load, "After Storage" is the load with the battery operating, and "Storage Discharge" is the difference (positive when discharging, negative when charging). In Peak Shaving mode the legend also lists a "Day-ahead Prediction" series; it would hold the forecast load for a Prediction run and is empty for the other strategies. In Upgrade Deferral mode "Historical" and "After Storage" keep the sign of the uploaded load, "Storage Discharge" is the reduction in load magnitude, and a blue dash-dot line marks +threshold and a green dash-dot line marks -threshold. A dashed line labeled "Max Power" marks the largest hourly discharge, given in kW.

**Battery State of Charge** shows the hourly state of charge (SoC, %) relative to nameplate energy, with a dashed line labeled "Max specified DOD" at the lowest allowed SoC (100% minus the depth of discharge). The caption gives the annual Cycle Equivalents and the Battery Life in years.

**Price Input** (Arbitrage only) plots the uploaded hourly price curve in $/kWh.

**Cash Flow** (Peak Shaving and Arbitrage) shows the Net Benefits for each year after installation as columns (year 0 is the negative capital cost) and the Cumulative Return as a line. The caption gives NPV, SPP and LCOE ($/kWh).

**Avoided Cost** (Upgrade Deferral, in place of Cash Flow) is a bar chart in US dollars with three bars:

- "Carrying Cost over Y years", where Y is Time to Replacement: Carrying Cost Per Year x Hardware Replacement Cost x Time to Replacement. At the defaults this is 7% x $2,000,000 x 2 = $280,000.
- "Cost of N batteries": N is the number of units the model found. The bar is N x Unit Cost plus one year of recharge energy cost (see Limitations).
- "Net Avoided Cost": Carrying Cost minus N x Unit Cost. It does not include the recharge energy cost. A positive value means the batteries cost less than carrying the upgrade over the deferral period.

The Avoided Cost caption gives the LCOE ($/kWh).

**Forecast Dispatch Accuracy and Effectiveness** (Peak Shaving only) shows the load prediction training and test accuracy. Only a Prediction run fills these values, so with the current code the section always shows "N/A". In the Prediction code the values are 100 minus the mean absolute percent error (MAPE), although the label says MAPE.

The page ends with links to the raw input and output files of the run: the stored input files (`input_demandCurve.csv`, `input_priceCurve.csv` and the others), `batteryDispatch.txt` (hourly battery output, in W, positive when discharging), `allInputData.json` and `allOutputData.json`.

## Methodology

Fleet size: usable energy = number of units x Unit Capacity x DoD (kWh); fleet charge power = number of units x Charge Rating; fleet discharge power = number of units x Discharge Rating (kW). The number of units is Unit Quantity in Peak Shaving and Arbitrage; Upgrade Deferral finds it (see below). Optimal, Daily, Custom Dispatch and Arbitrage use a 2011 calendar to assign hours to months and days. In these and in Upgrade Deferral the battery starts the year full, and its stored energy changes one-for-one with the energy charged or discharged; losses are not simulated in the state of charge.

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

### Upgrade Deferral

1. **Excess load.** For each hour the model uses the magnitude of the load, |load|, and computes excess = |load| - threshold (kW), where threshold = Capacity Threshold x 1,000.
2. **Overload events.** An event starts at the first hour with positive excess and continues while the running sum of excess over the event stays positive; hours below the limit count as room to recharge. When the running sum reaches zero or less, the event ends at the next hour and the sum of its positive excess (kWh) is recorded; that next hour is not itself tested as the start of a new event.
3. **First guess.** Number of units = ceiling(largest event energy in kWh / Charge Rating).
4. **Hourly simulation.** The battery starts the year full. In each hour:
   - if |load| > threshold, discharge min(units x Discharge Rating, stored energy, excess);
   - otherwise, charge min(units x Charge Rating, usable energy - stored energy, threshold - |load|), so that recharging never pushes the load above the limit.
5. **Unit search.** If the load stays at or below the limit in every hour, one unit is removed and the year is simulated again. When a count first fails, one unit is added back, the year is simulated once more, and that count is reported.
6. **Signs.** After the search, the original sign of each hour is restored for the charts.
7. **Costs.**
   - Carrying cost avoided = Carrying Cost Per Year x Hardware Replacement Cost x Time to Replacement (not discounted).
   - Recharge cost = total discharged energy / AC round-trip efficiency x Electricity Cost. The discharged energy is summed from the chart series, which is in W (see Limitations).
   - Net Avoided Cost = carrying cost avoided - units x Unit Cost.
   - LCOE ($/kWh) = Electricity Cost + Unit Cost / (Battery Cycles in Lifetime x usable fleet energy).

### All modes

- SoC (%) = stored energy / (nameplate energy) x 100 + (100 - DoD %), where nameplate energy = number of units x Unit Capacity; the unusable reserve is counted as always stored. Peak Shaving and Upgrade Deferral plot the stored energy at the end of each hour, Arbitrage at the start of each hour. Cycle Equivalents = the sum of all hour-to-hour drops in SoC, divided by 100. Battery Life (years) = Battery Cycles in Lifetime / Cycle Equivalents.
- Cash flow (Peak Shaving and Arbitrage) = -(Unit Cost x Unit Quantity) in year 0, then the same annual benefit in each of the Financial Projection Length years. NPV = `numpy_financial.npv(discount rate, cash flow)`, with year 0 undiscounted. SPP = capital cost / annual benefit (years).

## Assumptions and Limitations

### All modes

- Each mode counts one value stream: Peak Shaving only demand charges, Arbitrage only energy-price arbitrage, and Upgrade Deferral only the carrying cost of the deferred upgrade. O&M, degradation, battery replacement and price escalation are not modeled, and the Peak Shaving and Arbitrage cash flows are not shortened when the calculated battery life is shorter than the projection.
- The battery starts the year full, and that first charge is free.
- If the battery never discharges (for example, a Custom Dispatch file of all 0s, or no hour at the Arbitrage discharge threshold), the run fails with a division-by-zero error (cycle equivalents are 0).
- Battery Cycles in Lifetime must be a whole number. The form accepts decimals, but a decimal value stops the run with an error.
- The calendar is 2011 (365 days); the charts start on 1 January 2011.
- Every new model stores the 7.2 MB historical curve and the network file in its folder, whatever the mode and strategy.
- A saved storageArbitrage model keeps its inputs and results. Running it again from its page stores its demand and price curves as `input_demandCurve.csv` and `input_priceCurve.csv` and saves it as a storagePeakShave model in Arbitrage mode, with the same results. A saved storageDeferral model likewise stores its demand curve as `input_demandCurve.csv` and is saved as a storagePeakShave model in Upgrade Deferral mode, with the same results.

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
- If the total monthly peak reduction is exactly zero, as it is with the example inputs for Daily and Custom Dispatch, there is no payback period, and the Cash Flow caption shows "SPP:none". If Daily or Custom Dispatch raises the peaks overall, the annual benefit, NPV and SPP are negative.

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

### Upgrade Deferral

- One year of hourly data with perfect knowledge of the load. The same year is assumed for every year of the deferral period; no load growth is modeled.
- The cost comparison is not discounted and has no NPV.
- MVA is treated as MW (unity power factor).
- Reverse flow is handled by magnitude: during a reverse-flow overload the battery "discharges" to reduce the magnitude of the backfeed. A real battery would have to charge to absorb reverse flow, so state of charge, cycles and recharge cost do not describe that case physically. In the former storageDeferral example every overload hour is reverse flow.
- Deferral Type has no effect on the results.
- The "Cost of N batteries" bar adds a recharge cost that is computed from the discharge series in watts rather than kilowatts, so that part of the bar is 1,000 times too large. "Net Avoided Cost" does not include recharge cost, so the three bars do not add up.
- LCOE divides the cost of a single unit, not the whole fleet, by the fleet's lifetime energy.
- The unit search can under-size the battery: if the first guess already fails, the model adds one unit and stops without checking whether that count is enough. When the first guess is much too large, the search removes one unit per full-year simulation and can be slow.
- An overload event that is still in progress at the end of the year is not counted. If no event ends before the end of the year, the run stops with "Demand Curve does not exceed Threshold Capacity. Lower Threshold Capacity and run again.", although the load does exceed it. A load that is over the limit in every hour always stops this way, because its one event never ends.
- Hardware Replacement Cost and Time to Replacement must be whole numbers. The form accepts decimals, but a decimal value stops the run with an error.
- A saved storageDeferral model made with the former defaults shows "FrankScadaValidCSV_Copy.csv" in its file name box, although its demand curve holds the data of negativeDemand.csv, as the former form did.

## Related Models

- [microgridDesign](Models-~-microgridDesign.md): optimizes storage (and other DER) sizing and dispatch against a full utility tariff with REopt, instead of fixed dispatch rules or price thresholds, though not against an equipment loading limit.
- [derUtilityCost](Models-~-derUtilityCost.md): in its Member perspective, REopt-based battery and DER dispatch from the consumer's view, including demand-charge savings (experimental and hidden from the New Model menu).
- [vbatDispatch](Models-~-vbatDispatch.md): monthly peak shaving with a virtual battery built from thermostatically controlled loads or, in its Stacked Services mode, stacked services including arbitrage and upgrade deferral with the same deferral economics (carrying cost x replacement cost x years).
- [Forecast-Based Dispatch](Other-~-Forecast-Based-Dispatch.md): background on the neural-network load forecast used by the Prediction strategy.
