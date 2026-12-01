## Introduction

The storageArbitrage model estimates the value of a battery that buys energy when the hourly energy price is low and discharges when the price is high (energy price arbitrage). It answers the question: with a given fleet of battery units, a year of hourly prices, and fixed charge and discharge price thresholds, how much does the battery earn each month, and what are the net present value (NPV) and simple payback period (SPP) of the investment?

The model is meant for quick screening by utility planners and analysts. It is a rule-based, hour-by-hour simulation written in Python (no optimization solver and no grid model). NPV is computed with the `numpy_financial` package. A run takes a few seconds and needs no internet connection.

## Walkthrough

### Running the example

Create a new storageArbitrage model from the OMF home page and give it a name. The default inputs describe a fleet of 10 battery units of 7 kWh and 5 kW each (70 kWh and 50 kW in total) at $7,140 per unit, and two example data files:

- Demand curve: `omf/static/testFiles/FrankScadaValidCSV_Copy.csv`, 8760 hourly substation loads from about 802 kW to 6,746 kW.
- Price curve: `omf/static/testFiles/priceCurve_Copy.csv`, 8760 hourly prices. The price is $0.06/kWh in most hours and $0.20 to $0.22/kWh for four hours each evening (1,460 hours a year).

With the default thresholds (discharge at $0.15/kWh or more, charge at $0.07/kWh or less), the battery empties during the evening high-price hours and refills in the low-price hours after them, about one cycle per day. Click **Run Model** to see the results.

### Inputs

The inputs appear on the page in this order. The section header "Economic Variables" sits above both the battery specifications and the financial inputs.

| Input (field) | Default | Units | Description |
|---|---|---|---|
| Unit Capacity (kWh-AC) (`cellCapacity`) | 7 | kWh per unit | Energy rating of one battery unit. |
| Charge Rating (kW) (`chargeRate`) | 5 | kW per unit | Maximum charging power of one unit. |
| Discharge Rating (kW) (`dischargeRate`) | 5 | kW per unit | Maximum discharging power of one unit. |
| Unit Quantity (`cellQuantity`) | 10 | units (whole number) | Number of identical units. Fleet power and energy are the per-unit values times this number. |
| Maximum Depth of Discharge (%) (`dodFactor`) | 100 | % | Share of nameplate energy that can be used. Usable energy = Unit Quantity x Unit Capacity x DoD. |
| Battery Round Trip Efficiency (%) (`batteryEfficiency`) | 92 | % | DC round-trip efficiency of the battery. |
| Inverter & Transformer Efficiency (%) (`inverterEfficiency`) | 97.5 | % | One-way conversion efficiency. The AC round-trip efficiency used by the model is Battery Round Trip Efficiency x (Inverter & Transformer Efficiency)^2, which is 87.5% at the defaults. |
| Unit Cost (installed) (`cellCost`) | 7140 | $ per unit | Installed cost of one unit. Capital cost = Unit Cost x Unit Quantity, paid in year 0. |
| Battery Cycles in Lifetime (`batteryCycleLife`) | 5000 | full cycles (whole number) | Used for the battery life estimate and LCOE. |
| Financial Projection Length (years) (`projYears`) | 15 | years (whole number) | Length of the cash flow. |
| Discount Rate (%) (`discountRate`) | 2.5 | % per year | Rate used for NPV. |
| Demand Curve (.csv file) (`demandCurve`, file name shown in `fileName`) | FrankScadaValidCSV_Copy.csv | kW | Hourly load for one year. It is used only to draw the Demand Before and After Storage chart; it does not change any dollar result. |

Under the "Time Of Use Price Information" header:

| Input (field) | Default | Units | Description |
|---|---|---|---|
| Price Curve (.csv file) (`priceCurve`, file name shown in `priceFileName`) | priceCurve_Copy.csv | $/kWh | Hourly energy price for one year. Drives dispatch and all dollar results. |
| Price Threshold for Discharge ($) (`dischargePriceThreshold`) | 0.15 | $/kWh | The battery discharges in every hour where the price is greater than or equal to this value. |
| Price Threshold for Charge ($) (`chargePriceThreshold`) | 0.07 | $/kWh | The battery charges in every hour where the price is less than or equal to this value (and the discharge test did not apply). |

### Input file formats

Both files are plain CSV files with one value per line, no header row, and at least 8760 rows (one per hour of a non-leap year, starting 1 January 00:00). Only the first column of each row is read, decimals are accepted, and rows after the first 8760 are ignored. A file with fewer than 8760 rows or a non-numeric value stops the run with "Demand CSV file is incorrect format." or "Price Curve File is in an incorrect format."

**Demand curve** (kW). First rows of `omf/static/testFiles/FrankScadaValidCSV_Copy.csv`:

```csv
2409.12
2409.12
2397.6
...
```

Another valid demand file is [demandExampleWinterPeak.csv](./images/demandExampleWinterPeak.csv).

**Price curve** ($/kWh; 15 cents per kWh is written 0.15). Rows 13 to 22 (12:00 to 21:00 on 1 January) of `omf/static/testFiles/priceCurve_Copy.csv`:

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

**Monthly Cost Comparison** is a table with one column per month (Jan to Dec) and these rows:

- Energy Offset(kW): energy discharged by the battery in the month. The value is in kWh, although the row label says kW.
- Energy to Recharge (kWh): energy charged in the month divided by the AC round-trip efficiency.
- Energy Offset Savings ($): value of the discharged energy, the sum of hourly discharged kWh x hourly price.
- Cost to Recharge Battery ($): cost of the charging energy, the sum of hourly charged kWh x hourly price, divided by the AC round-trip efficiency.
- Net Benefit ($): Energy Offset Savings minus Cost to Recharge Battery.

A last row, "Financial Calculations", gives the NPV ($) and the SPP (years).

**Demand Before and After Storage** is an hourly line chart in watts. "Historical" is the uploaded demand curve, "After Storage" is the demand plus battery charging minus battery discharging, and "Storage Discharge" is the difference (positive when discharging, negative when charging). A dashed line labeled "Max Power" marks the largest hourly discharge, given in kW.

**Battery State of Charge** shows the hourly state of charge (SoC, %) relative to nameplate energy. A dashed line labeled "Max specified DOD" marks the lowest allowed SoC (100% minus the depth of discharge). The caption gives the annual Cycle Equivalents and the Battery Life in years.

**Price Input** plots the uploaded hourly price curve in $/kWh.

**Cash Flow** shows the Net Benefits for each year after installation as columns (year 0 is the negative capital cost) and the Cumulative Return as a line. The caption gives NPV, SPP and LCOE ($/kWh).

The page ends with links to the raw input and output files of the run, including `demand.csv`, `priceCurve.csv`, `allInputData.json` and `allOutputData.json`.

## Methodology

1. **Battery size.** Usable energy = Unit Quantity x Unit Capacity x DoD (kWh). Fleet charge power = Unit Quantity x Charge Rating; fleet discharge power = Unit Quantity x Discharge Rating (kW).
2. **Hourly dispatch.** The battery starts the year full. For each hour of the year, in order:
   - if price >= discharge threshold, discharge min(fleet discharge power, stored energy);
   - otherwise, if price <= charge threshold, charge min(fleet charge power, usable energy - stored energy);
   - otherwise, do nothing.
   Stored energy changes one-for-one with the energy charged or discharged; losses are not simulated in the state of charge.
3. **Monthly accounting.** For each month the model sums discharged kWh and their value at the hourly price, and charged kWh and their cost at the hourly price. The charged kWh and the charging cost are then divided by the AC round-trip efficiency (Battery Round Trip Efficiency x Inverter & Transformer Efficiency^2).
4. **Cash flow.** Annual net benefit = total discharge value - total recharge cost. The cash flow is -(Unit Cost x Unit Quantity) in year 0, followed by the same annual net benefit in each of the Financial Projection Length years.
5. **NPV and SPP.** NPV = `numpy_financial.npv(discount rate, cash flow)`, with year 0 undiscounted. SPP = capital cost / annual net benefit (years).
6. **Cycles and battery life.** SoC (%) = stored energy / (nameplate energy) x 100 + (100 - DoD %), where nameplate energy = Unit Quantity x Unit Capacity; the unusable reserve is counted as always stored. Cycle Equivalents = the sum of all hour-to-hour drops in SoC, divided by 100. Battery Life (years) = Battery Cycles in Lifetime / Cycle Equivalents.
7. **LCOE** ($/kWh) = Price Threshold for Charge + Unit Cost / (Battery Cycles in Lifetime x Unit Capacity).

## Assumptions and Limitations

- The thresholds are fixed for the whole year. There is no look-ahead or optimization, so the battery does not wait for the highest prices or the lowest prices within a day.
- The battery is a price-taker: its charging and discharging do not affect prices.
- The value stream is energy arbitrage only. Demand charges, O&M cost, degradation, battery replacement and price escalation are not included. The cash flow is not shortened when the calculated battery life is shorter than the projection.
- The battery starts the year full, and that first charge is free.
- Round-trip efficiency is applied only in the monthly accounting (to recharge energy and cost), not in the hourly state of charge.
- The demand curve does not limit discharge, so "After Storage" demand can fall below zero. The demand curve has no effect on any dollar result.
- The discharge test is applied first. If the charge threshold is at or above the discharge threshold, hours that meet both tests discharge.
- The input tooltips say the battery discharges when the price is "greater than" and charges when it is "less than" the threshold; the code uses "greater than or equal to" and "less than or equal to".
- The threshold labels show "($)"; the values are in $/kWh. Unit Cost (installed) is in $ per unit.
- The "Energy Offset(kW)" row of the Monthly Cost Comparison is in kWh.
- If no hour reaches the discharge threshold, the run fails with a division-by-zero error (cycle equivalents are 0). SPP has no meaning when the annual net benefit is zero or negative.
- LCOE values all stored energy at the charge threshold price, not at the prices actually paid, and ignores efficiency and depth of discharge.
- The calendar is 2011 (365 days); the charts start on 1 January 2011.

## Related Models

- [storagePeakShave](Models-~-storagePeakShave.md): the same battery inputs and charts, but values the battery by monthly demand-charge reduction instead of energy prices.
- [storageDeferral](Models-~-storageDeferral.md): uses the same battery inputs to size storage that keeps a transformer or line under a loading limit.
- [microgridDesign](Models-~-microgridDesign.md): optimizes storage (and other DER) sizing and dispatch against a utility tariff with REopt, instead of using fixed price thresholds.
- [vbatStacked](Models-~-vbatStacked.md): values stacked services, including arbitrage, for virtual batteries built from flexible loads.
