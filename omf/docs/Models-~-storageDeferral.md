## Introduction

The storageDeferral model estimates how many battery units are needed to keep the loading of a substation transformer or a line at or below a user-defined limit for one year, and compares the cost of those batteries with the carrying cost of the equipment upgrade they would defer. The limit stands for a thermal or voltage limit of the equipment.

The model is meant for quick screening of "non-wires" alternatives by utility planners. It is a rule-based, hour-by-hour Python simulation combined with a unit-by-unit search for the battery count. It uses no grid model and no optimization solver, and needs no internet connection.

## Walkthrough

### Running the example

Create a new storageDeferral model from the OMF home page and give it a name. The default inputs describe:

- Battery units of 7 kWh and 5 kW each, at $7,140 per unit installed.
- A loading limit of 6.3 MVA (treated as 6,300 kW).
- A $2,000,000 upgrade that would otherwise be needed in 2 years, with a 7% per year carrying cost.
- The hourly loading in `omf/static/testFiles/negativeDemand.csv`: 8760 values from -6,746 kW to 5,348 kW. Negative values mean reverse power flow; 5,818 hours are negative. The magnitude exceeds 6,300 kW in 15 hours, all of them reverse-flow hours, so the default run sizes storage to reduce backfeed. The file name box shows "FrankScadaValidCSV_Copy.csv", but the data loaded is from negativeDemand.csv.

Click **Run Model**. The model reports the number of units it found, the state of charge over the year, and the avoided-cost comparison.

![storageDeferral input form](images/storageDeferral_modelInputs.png)

The screenshot above shows the input form. It was taken with older default values (6.6 MVA threshold, Substation Transformer); the current defaults are listed below.

### Inputs

Under the "Economic Variables" header (battery specifications, costs and the load file):

| Input (field) | Default | Units | Description |
|---|---|---|---|
| Unit Capacity (kWh-AC) (`cellCapacity`) | 7 | kWh per unit | Energy rating of one battery unit. |
| Charge Rating (kW) (`chargeRate`) | 5 | kW per unit | Maximum charging power of one unit. |
| Discharge Rating (kW) (`dischargeRate`) | 5 | kW per unit | Maximum discharging power of one unit. |
| Maximum Depth of Discharge (%) (`dodFactor`) | 100 | % | Share of nameplate energy that can be used. Usable energy = number of units x Unit Capacity x DoD. |
| Battery Round Trip Efficiency (%) (`batteryEfficiency`) | 92 | % | DC round-trip efficiency. Used only in the recharge cost. |
| Inverter & Transformer Efficiency (%) (`inverterEfficiency`) | 97.5 | % | One-way conversion efficiency. AC round-trip efficiency = Battery Round Trip Efficiency x (Inverter & Transformer Efficiency)^2. Used only in the recharge cost. |
| Unit Cost (installed) (`cellCost`) | 7140 | $ per unit | Installed cost of one unit. |
| Battery Cycles in Lifetime (`batteryCycleLife`) | 5000 | full cycles (whole number) | Used for the battery life estimate and LCOE. |
| Electricity Cost ($/kW) (`retailCost`) | 0.06 | $/kWh | Price of the energy used to recharge the battery. The value is used as $/kWh, although the label says $/kW. |
| Demand Curve (.csv file) (`demandCurve`, file name shown in `fileName`) | contents of negativeDemand.csv | kW | Hourly loading of the transformer or line for one year. Negative values are reverse flow. |

Under the "Transformer Deferral" header:

| Input (field) | Default | Units | Description |
|---|---|---|---|
| Deferral Type (`deferralType`) | Transmission Line | - | Substation Transformer or Transmission Line. The choice is saved but does not change any result. |
| Capacity Threshold (MVA) (`transformerThreshold`) | 6.3 | MVA | Loading limit. It is multiplied by 1,000 and compared directly with the kW load, which assumes unity power factor. |
| Hardware Replacement Cost ($) (`avoidedCost`) | 2000000 | $ (whole number) | Cost of the upgrade being deferred. |
| Time to Replacement (yrs) (`yearsToReplace`) | 2 | years (whole number) | How long the upgrade is deferred. |
| Carrying Cost Per Year (%) (`carryingCost`) | 7 | % per year | Annual cost of the capital tied up in the upgrade, as a percent of the replacement cost. |

### Input file formats

The demand curve is a CSV file with exactly one column, no header row, and exactly 8760 numeric rows (one per hour of a non-leap year, starting 1 January 00:00), in kW. Decimals and negative values are accepted. A file with the wrong number of rows or columns stops the run with "Incorrect CSV size. Required: 8760 rows..." (or columns). Blank lines are skipped when the file is read, so they change the row count. A value read as missing (for example `NaN`) stops the run with a "NaNs detected" message, and any other non-numeric value also stops the run with an error. A header row is not allowed (it counts as an extra row).

First rows of `omf/static/testFiles/negativeDemand.csv`:

```csv
-2409.12
-2409.12
-2397.6
-2377.44
-2404.8
...
```

Another valid demand file (all positive values) is [demandExampleWinterPeak.csv](./images/demandExampleWinterPeak.csv). If the load never exceeds the threshold, the run stops with "Demand Curve does not exceed Threshold Capacity. Lower Threshold Capacity and run again."

### Outputs

**Demand Before and After Storage** is an hourly line chart in watts. "Historical" is the uploaded load and "After Storage" is the load with the battery operating; both keep the sign of the original data. "Storage Discharge" is the reduction in load magnitude (positive when discharging, negative when recharging). A blue dash-dot line marks +threshold and a green dash-dot line marks -threshold. A dashed line labeled "Max Power" marks the largest hourly discharge, given in kW.

**Battery State of Charge** shows the hourly state of charge (%) relative to nameplate energy, with a dashed line labeled "Max specified DOD" at the lowest allowed SoC (100% minus the depth of discharge). The caption gives the annual Cycle Equivalents and the Battery Life in years.

**Avoided Cost** is a bar chart in US dollars with three bars:

- "Carrying Cost over Y years", where Y is Time to Replacement: Carrying Cost Per Year x Hardware Replacement Cost x Time to Replacement. At the defaults this is 7% x $2,000,000 x 2 = $280,000.
- "Cost of N batteries": N is the number of units the model found. The bar is N x Unit Cost plus one year of recharge energy cost (see Limitations).
- "Net Avoided Cost": Carrying Cost minus N x Unit Cost. It does not include the recharge energy cost. A positive value means the batteries cost less than carrying the upgrade over the deferral period.

The chart caption gives the LCOE ($/kWh).

The page ends with links to the raw input and output files of the run, including `demand.csv`, `allInputData.json` and `allOutputData.json`.

## Methodology

1. **Excess load.** For each hour the model uses the magnitude of the load, |load|, and computes excess = |load| - threshold (kW), where threshold = Capacity Threshold x 1,000.
2. **Overload events.** An event starts at the first hour with positive excess and continues while the running sum of excess over the event stays positive; hours below the limit count as room to recharge. When the running sum reaches zero or less, the event ends at the next hour and the sum of its positive excess (kWh) is recorded; that next hour is not itself tested as the start of a new event.
3. **First guess.** Number of units = ceiling(largest event energy in kWh / Charge Rating).
4. **Hourly simulation.** The battery starts the year full. In each hour:
   - if |load| > threshold, discharge min(units x Discharge Rating, stored energy, excess);
   - otherwise, charge min(units x Charge Rating, usable energy - stored energy, threshold - |load|), so that recharging never pushes the load above the limit.
5. **Unit search.** If the load stays at or below the limit in every hour, one unit is removed and the year is simulated again. When a count first fails, one unit is added back, the year is simulated once more, and that count is reported.
6. **Signs.** After the search, the original sign of each hour is restored for the charts.
7. **Cycles and battery life.** SoC (%) = stored energy / (nameplate energy) x 100 + (100 - DoD %), where nameplate energy = number of units x Unit Capacity; the unusable reserve is counted as always stored. Cycle Equivalents = the sum of all hour-to-hour drops in SoC, divided by 100. Battery Life (years) = Battery Cycles in Lifetime / Cycle Equivalents.
8. **Costs.**
   - Carrying cost avoided = Carrying Cost Per Year x Hardware Replacement Cost x Time to Replacement (not discounted).
   - Recharge cost = total discharged energy / AC round-trip efficiency x Electricity Cost. The discharged energy is summed from the chart series, which is in W (see Limitations).
   - Net Avoided Cost = carrying cost avoided - units x Unit Cost.
   - LCOE ($/kWh) = Electricity Cost + Unit Cost / (Battery Cycles in Lifetime x usable fleet energy).

## Assumptions and Limitations

- One year of hourly data with perfect knowledge of the load. The same year is assumed for every year of the deferral period; no load growth is modeled.
- The financial comparison is not discounted and has no NPV. Degradation, O&M and battery replacement are not modeled.
- MVA is treated as MW (unity power factor).
- Reverse flow is handled by magnitude: during a reverse-flow overload the battery "discharges" to reduce the magnitude of the backfeed. A real battery would have to charge to absorb reverse flow, so state of charge, cycles and recharge cost do not describe that case physically. In the default data every overload hour is reverse flow.
- Deferral Type has no effect on the results.
- The "Cost of N batteries" bar adds a recharge cost that is computed from the discharge series in watts rather than kilowatts, so that part of the bar is 1,000 times too large. "Net Avoided Cost" does not include recharge cost, so the three bars do not add up.
- LCOE divides the cost of a single unit, not the whole fleet, by the fleet's lifetime energy.
- The unit search can under-size the battery: if the first guess already fails, the model adds one unit and stops without checking whether that count is enough. When the first guess is much too large, the search removes one unit per full-year simulation and can be slow.
- An overload event that is still in progress at the end of the year is not counted. If the only overloads are at year end, the run stops with "Demand Curve does not exceed Threshold Capacity".
- Hardware Replacement Cost, Time to Replacement and Battery Cycles in Lifetime must be whole numbers. The form accepts decimals, but a decimal value stops the run with an error.
- The Electricity Cost label says $/kW; the value is used as $/kWh.
- The default file name box shows "FrankScadaValidCSV_Copy.csv" while the loaded data come from negativeDemand.csv.
- The calendar is 2011 (365 days); the charts start on 1 January 2011.

## Related Models

- [storagePeakShave](Models-~-storagePeakShave.md): the same battery inputs and charts, used to value monthly demand-charge reduction.
- [storageArbitrage](Models-~-storageArbitrage.md): the same battery inputs, used to value buying low-price energy and discharging at high prices.
- [vbatStacked](Models-~-vbatStacked.md): applies the same deferral economics (carrying cost x replacement cost x years) to virtual batteries built from flexible loads, alongside other value streams.
- [microgridDesign](Models-~-microgridDesign.md): sizes storage and other DERs with REopt optimization, though not against an equipment loading limit.
