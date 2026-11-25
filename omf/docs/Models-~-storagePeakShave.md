## Introduction

The storagePeakShave model estimates the value of a battery that a distribution utility uses to lower its monthly peak demand. Energy storage can have several value streams; this model counts only the savings in demand charges (monthly peak reduction x demand charge). It answers the question: for a given battery fleet, load curve and dispatch strategy, how much is each month's peak reduced, what is it worth, and what are the net present value (NPV) and simple payback period (SPP)?

The model offers four dispatch strategies. Optimal, Daily and Custom Dispatch are rule-based, hour-by-hour Python simulations that run without a solver or internet connection. Prediction forecasts the load with a neural network (TensorFlow/Keras, through the OMF `forecast.py` library) and schedules the battery each day with a small linear program solved by PuLP. In the current code a Prediction run stops with an error before it produces results (see Assumptions and Limitations), so only Optimal, Daily and Custom Dispatch give results. NPV is computed with the `numpy_financial` package.

## Walkthrough

### Running the example

Create a new storagePeakShave model from the OMF home page and give it a name. The default inputs describe:

- 100 battery units of 7 kWh and 5 kW each (700 kWh and 500 kW in total) at $7,140 per unit installed.
- A demand charge of $20/kW per month.
- The hourly load in `omf/static/testFiles/Texas_1yr_Load.csv`: 8760 values from about 7,846 kW to 26,499 kW. The file name box shows "FrankScadaValidCSV_Copy.csv", but the data loaded is from Texas_1yr_Load.csv.
- The Optimal dispatch strategy.

The default inputs also hold example files for the other strategies: `omf/static/testFiles/dispatchStrategy.csv` (Custom Dispatch), `omf/static/testFiles/Texas_17yr_TempAndLoad.csv` (Prediction history, shown as "d_Texas_17yr_TempAndLoad.csv") and the pre-trained network `omf/static/testFiles/NCENT.h5` (Prediction model). The Custom Dispatch file-name box is empty by default even though the example schedule is loaded. Click **Run Model** to see the results.

### Inputs

Under the "Economic Variables" header (battery specifications, costs, rates and the load file):

| Input (field) | Default | Units | Description |
|---|---|---|---|
| Unit Capacity (kWh-AC) (`cellCapacity`) | 7 | kWh per unit | Energy rating of one battery unit. |
| Charge Rating (kW) (`chargeRate`) | 5 | kW per unit | Maximum charging power of one unit. |
| Discharge Rating (kW) (`dischargeRate`) | 5 | kW per unit | Maximum discharging power of one unit. |
| Unit Quantity (`cellQuantity`) | 100 | units (whole number) | Number of identical units. |
| Maximum Depth of Discharge (%) (`dodFactor`) | 100 | % | Share of nameplate energy that can be used. Usable energy = Unit Quantity x Unit Capacity x DoD. |
| Battery Round Trip Efficiency (%) (`batteryEfficiency`) | 100 | % | DC round-trip efficiency. Currently has no effect on results (see Limitations). |
| Inverter & Transformer Efficiency (%) (`inverterEfficiency`) | 100 | % | One-way conversion efficiency. Currently has no effect on results. |
| Unit Cost (installed) (`cellCost`) | 7140 | $ per unit | Installed cost of one unit. Capital cost = Unit Cost x Unit Quantity, paid in year 0. |
| Battery Cycles in Lifetime (`batteryCycleLife`) | 5000 | full cycles (whole number) | Used for the battery life estimate and LCOE. |
| Demand Charge Cost ($/kW) (`demandCharge`) | 20 | $/kW per month | Value of each kW of monthly peak reduction. |
| Electricity Cost ($/kWh) (`retailCost`) | 0.06 | $/kWh | Cost of recharge energy. Used only in the LCOE; it does not enter the cash flow. |
| Financial Projection Length (years) (`projYears`) | 15 | years (whole number) | Length of the cash flow. |
| Discount Rate (%) (`discountRate`) | 2.5 | % per year | Rate used for NPV. |
| Demand Curve (.csv file) (`demandCurve`, file name shown in `fileName`) | contents of Texas_1yr_Load.csv | kW | Hourly load for one year. Used by Optimal, Daily and Custom Dispatch; Prediction uses the historical curve instead. |

Under the "Dispatch Strategy" header. All of these inputs are always shown; each one is used only by the strategy named in its label.

| Input (field) | Default | Units | Description |
|---|---|---|---|
| Dispatch Strategy (`dispatchStrategy`) | Optimal | - | Prediction, Optimal, Daily or Custom Dispatch. See Methodology. Prediction does not currently complete (see Limitations). |
| Daily Dispatch - Starting Peak Hour (`startPeakHour`) | 18 | hour of day, 0-23 | Daily only. First hour of the daily discharge window. |
| Daily Dispatch - Ending Peak Hour (`endPeakHour`) | 22 | hour of day, 0-23 | Daily only. Last hour of the discharge window (inclusive). |
| Custom Dispatch Strategy (.csv file) (`customDispatchStrategy`, file name shown in `fileNameOther`) | contents of dispatchStrategy.csv | 0 or 1 per hour | Custom Dispatch only. Hourly schedule (format below). |
| Prediction - Historical Curve (.csv file) (`histCurve`, file name shown in `histFileName`) | contents of Texas_17yr_TempAndLoad.csv | kW and degrees C | Prediction only. Multi-year hourly load and temperature history (format below). |
| Prediction - Epochs (`epochs`) | 1 | training passes | Prediction only, when New Model is True. Number of training passes for the neural network; the form tip estimates about 1 minute per 10 epochs. |
| Prediction - New Model (`newModel`) | False | True / False | Prediction only. True trains a new network on the history; False uses the network in Model upload. |
| Model upload (`model`, file name shown in `modelFileName`) | NCENT.h5 | Keras .h5 file | Prediction only, when New Model is False. Pre-trained neural network. Only the default network can be loaded (see Limitations). |

### Input file formats

**Demand curve.** A CSV file with exactly one column, no header row, and exactly 8760 numeric rows (one per hour of a non-leap year, starting 1 January 00:00), in kW. Decimals are accepted. A file with the wrong number of rows or columns stops the run with an "Incorrect CSV size" message; blank lines are skipped when the file is read, so they change the row count, and a value read as missing (for example `NaN`) stops the run with a "NaNs detected" message. First rows of `omf/static/testFiles/Texas_1yr_Load.csv`:

```csv
18584.343617
18524.141392
18532.056616
18647.444612
...
```

Another valid demand file is [demandExampleWinterPeak.csv](./images/demandExampleWinterPeak.csv).

**Custom dispatch strategy.** A CSV file with one column, no header row, and exactly 8760 rows, each 1 or 0, aligned hour by hour with the demand curve. 1 means discharge at full fleet power (until empty); 0 (or any value other than 1) means charge at full fleet power (until full). There is no "idle" value. Rows 17 to 24 (16:00 to 23:00 on 1 January) of `omf/static/testFiles/dispatchStrategy.csv` (discharge from 18:00 through 22:00):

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

**Prediction historical curve.** A CSV file with the header `dates,load,tempc`: a date-time, the load (kW) and the temperature (degrees C), one row per hour, at least 26,280 rows (three years). The last 8760 rows are the study year; the earlier rows are used to train the network. First rows of `omf/static/testFiles/Texas_17yr_TempAndLoad.csv` (148,920 hourly rows, 2002-01-01 to 2018-12-31):

```csv
"dates","load","tempc"
"2002-01-01 00:00:00","10336.304899346236","1.7"
"2002-01-01 01:00:00","10178.052738120132","1.7"
"2002-01-01 02:00:00","10100.887710186462","1.1"
...
```

The six-column format (`load, tempc, year, month, day, hour`) described in [Forecast-Based Dispatch](Other-~-Forecast-Based-Dispatch.md) does not work in this model.

### Outputs

**Monthly Cost Comparison** is a table with one column per month (Jan to Dec):

- Existing Demand (kW): for Optimal, Daily and Custom Dispatch this row shows the month's total energy divided by 1,000 (MWh), not the peak (see Limitations). (The Prediction code path would put the month's original peak here.)
- Demand with Battery (kW): Existing Demand minus Reduction Amount, so it has the same problem. (The Prediction code path would put the month's peak with the battery here.)
- Reduction Amount (kW): original monthly peak minus the monthly peak with the battery. Correct for all strategies.
- Value of Reduction ($): Reduction Amount x Demand Charge Cost.

**Demand Before and After Storage** is an hourly line chart labeled in watts. "Historical" is the load, "After Storage" is the load with the battery operating, and "Storage Discharge" is the difference (positive when discharging, negative when charging). The legend also lists a "Day-ahead Prediction" series; it would hold the forecast load for a Prediction run and is empty for the other strategies. A dashed line labeled "Max Power" marks the largest hourly discharge, given in kW.

**Battery State of Charge** shows the hourly state of charge (%) relative to nameplate energy, with a dashed line labeled "Max specified DOD" at the lowest allowed SoC. The caption gives the annual Cycle Equivalents and the Battery Life in years.

**Cash Flow** shows the Net Benefits for each year after installation as columns (year 0 is the negative capital cost) and the Cumulative Return as a line. The caption gives NPV, SPP and LCOE ($/kWh).

**Forecast Dispatch Accuracy and Effectiveness** shows the load prediction training and test accuracy. Only a Prediction run fills these values, so with the current code the section always shows "N/A". In the Prediction code the values are 100 minus the mean absolute percent error (MAPE), although the label says MAPE.

The page ends with links to the raw input and output files of the run, including `demand.csv`, `batteryDispatch.txt` (hourly battery output, in W, positive when discharging), `dispatchStrategy.csv` (Custom Dispatch), `allInputData.json` and `allOutputData.json`.

## Methodology

Fleet size: usable energy = Unit Quantity x Unit Capacity x DoD (kWh); fleet charge power = Unit Quantity x Charge Rating; fleet discharge power = Unit Quantity x Discharge Rating (kW). Optimal, Daily and Custom Dispatch use a 2011 calendar to assign hours to months and days, and the battery starts the year full.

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

**Savings and finance (all strategies):**

- Monthly peak reduction (kW) = original monthly peak - monthly peak with the battery. Monthly value = reduction x Demand Charge Cost. Annual benefit = the sum over 12 months.
- Cash flow = -(Unit Cost x Unit Quantity) in year 0, then the same annual benefit in each projection year. NPV = `numpy_financial.npv(discount rate, cash flow)`, with year 0 undiscounted. SPP = capital cost / annual benefit (years).
- SoC (%) = stored energy / (nameplate energy) x 100 + (100 - DoD %), where nameplate energy = Unit Quantity x Unit Capacity; the unusable reserve is counted as always stored. Cycle Equivalents = the sum of all hour-to-hour drops in SoC, divided by 100. Battery Life (years) = Battery Cycles in Lifetime / Cycle Equivalents.
- LCOE ($/kWh) = (Cycle Equivalents x Electricity Cost + Cycle Equivalents x Unit Quantity x Unit Cost / Battery Cycles in Lifetime) / (Cycle Equivalents x usable energy).

## Assumptions and Limitations

- Only demand-charge savings are counted. Energy arbitrage, the cost of recharge energy, O&M, degradation and battery replacement are not in the cash flow.
- Battery Round Trip Efficiency and Inverter & Transformer Efficiency are read but not used by any strategy, so the battery is effectively lossless.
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
- Uploading a new .h5 file through Model upload fails, because the browser reads it as text while the server expects base64. Only the default NCENT.h5 network can be loaded when New Model is False.
- The default inputs include the 7.2 MB historical curve and the encoded network even when Prediction is not used, which makes the model page large and slow to load and submit.
- The Monthly Cost Comparison table uses the grid.js library, which the page loads from unpkg.com. Without internet access the table does not appear.
- Daily Dispatch hours must be whole numbers; a decimal value stops the run with an error.
- If the battery never discharges (for example, a Custom Dispatch file of all 0s), the run fails with a division-by-zero error (cycle equivalents are 0). The same happens if the total monthly peak reduction is exactly zero (SPP). If Daily or Custom Dispatch raises the peaks overall, the annual benefit, NPV and SPP are negative.
- The default file name boxes show "FrankScadaValidCSV_Copy.csv" (the data are from Texas_1yr_Load.csv) and "d_Texas_17yr_TempAndLoad.csv" (the data are from Texas_17yr_TempAndLoad.csv).

## Related Models

- [storageArbitrage](Models-~-storageArbitrage.md): the same battery inputs and charts, valued by buying low-price energy and discharging at high prices instead of demand charges.
- [storageDeferral](Models-~-storageDeferral.md): uses the same battery inputs to size storage that keeps a transformer or line under a loading limit.
- [microgridDesign](Models-~-microgridDesign.md): optimizes storage (and other DER) sizing and dispatch against a full utility tariff with REopt.
- [derConsumer](Models-~-derConsumer.md): REopt-based battery and DER dispatch from the consumer's view, including demand-charge savings (experimental and hidden from the New Model menu).
- [vbatDispatch](Models-~-vbatDispatch.md): monthly peak shaving with a virtual battery built from thermostatically controlled loads.
- [Forecast-Based Dispatch](Other-~-Forecast-Based-Dispatch.md): background on the neural-network load forecast used by the Prediction strategy.
