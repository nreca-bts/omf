## Introduction

The vbatStacked model estimates the value of a fleet of thermostatically controlled loads (air conditioners, heat pumps, refrigerators or water heaters) used as a "virtual battery" (VBAT) when its flexibility is shared ("stacked") across up to three services:

- **Arbitrage**: lowering the utility's wholesale power cost under one of two cost structures.
- **Regulation**: selling frequency regulation capacity at hourly regulation prices.
- **Deferral**: keeping load below a capacity threshold to postpone a hardware (for example, transformer) upgrade.

It is intended for utility planners comparing the combined value of a direct load control program with its cost. The model was developed with the Pacific Northwest National Laboratory (PNNL). It uses PNNL's virtual-battery device models (`omf/solvers/VB.py`, shared with [vbatDispatch](Models-~-vbatDispatch.md)) for the fleet's hourly power and energy limits, then solves a one-year linear program with PuLP and the CBC solver.

## Walkthrough

### Running the example

Create a new vbatStacked model from the New Model menu on the OMF home page. The default inputs describe 2,000 air conditioners, all three services on, and the "Peak Percentile Multiplier" power cost. The example files are:

- Input CSV: `omf/static/testFiles/fhec_knievel_demand_reduction_input.csv`, one year of hourly load (about 1,480 to 3,560 kW) with hourly regulation-up and regulation-down prices.
- Temperature Curve: `omf/static/testFiles/Texas_1yr_Temp.csv`, 8760 hourly temperatures in °C (-10.6 to 42.2 °C).
- G&T Curve: `omf/static/testFiles/fhec_2017_gt.csv`, 8760 hourly G&T system loads in kW (about 4,390 to 10,890 kW). Used only with the "G&T Peak Charge" power cost.

Click Run Model.

### Inputs

**Simulation Specs**

| Input | Default | Units | Description |
|---|---|---|---|
| Load Type (`load_type`) | Air Conditioner (`1`) | - | Air Conditioner (`1`), Heat Pump (`2`), Refrigerator (`3`) or Water Heater (`4`). Changing it fills in device presets (the same presets as [vbatDispatch](Models-~-vbatDispatch.md)). |
| Deferral (`use_deferral`) | On | On / Off | Include the deferral service. |
| Arbitrage (`use_arbitrage`) | On | On / Off | Include power-cost reduction. |
| Regulation (`use_regulation`) | On | On / Off | Include frequency regulation. |
| Number of Devices (`number_devices`) | 2000 | devices | Fleet size; whole numbers of 100 or more. |
| Rated Power (kW) (`power`) | 5.6 | kW per device | Maximum power of one device. |
| Thermal Capacitance (kWh/°C) (`capacitance`) | 2 | kWh/°C | Thermal capacitance C of one device. |
| Thermal Resistance (°C/kW) (`resistance`) | 2 | °C/kW | Thermal resistance R of one device. |
| COP (`cop`) | 2.5 | - | Coefficient of performance. |
| Temperature Setpoint (°C) (`setpoint`) | 22.5 | °C | Thermostat setpoint. |
| Temperature Deadband (°C) (`deadband`) | 0.625 | °C | Width of the allowed temperature band. |
| Unit Cost ($/unit) (`unitDeviceCost`) | 20 | $ per device | One-time cost to equip each device for load control. |
| Upkeep Cost ($/unit/year) (`unitUpkeepCost`) | 2 | $ per device per year | Annual maintenance per device. |
| Financial Projection Length (years) (`projectionLength`) | 15 | years | Years in the cash flow. Enter a whole number; a decimal value causes an error. |
| Discount Rate (%) (`discountRate`) | 2 | % | Discount rate for the NPV. The field accepts whole numbers from 1 to 999. |
| Dispatch Limit (`userHourLimit`) | 2400 | hours per year | Maximum number of hours in the year in which the fleet may be dispatched or offer regulation. Must not exceed 8760. |
| Input CSV (.csv file) (`inputCsv`, file name in `inputCsvFileName`) | `fhec_knievel_demand_reduction_input.csv` | - | Hourly load and regulation prices. See the file format below. |
| Temperature Curve in °C (.csv file) (`tempCurve`, file name in `tempCurveFileName`) | `Texas_1yr_Temp.csv` | °C | Hourly outdoor temperature. |
| Power Cost (`payment_structure`) | Peak Percentile Multiplier (`ppm`) | - | Wholesale cost structure used for Arbitrage: G&T Peak Charge (`gt`) or Peak Percentile Multiplier (`ppm`). See the note after this table. |

Device presets set by Load Type:

| Load Type | Capacitance (kWh/°C) | Resistance (°C/kW) | Rated Power (kW) | COP | Deadband (°C) | Setpoint (°C) |
|---|---|---|---|---|---|---|
| Air Conditioner | 2 | 2 | 5.6 | 2.5 | 0.625 | 22.5 |
| Heat Pump | 2 | 2 | 5.6 | 3.5 | 0.625 | 19.5 |
| Refrigerator | 0.6 | 90 | 0.3 | 2 | 1.5 | 2.5 |
| Water Heater | 0.4 | 120 | 4.5 | 1 | 3 | 48.5 |

**G&T Peak Charge** (used only when Power Cost is G&T Peak Charge)

| Input | Default | Units | Description |
|---|---|---|---|
| G&T Curve (.csv file) (G&T Peak Charge) (`gt_demandCurve`, file name in `gt_demandCurveFileName`) | `fhec_2017_gt.csv` | kW | Hourly load of the G&T (wholesale supplier) system, used to decide which hours are peak hours. |
| Peak Multiplier (`peakMultiplier`) | 5 | multiplier | The energy price is multiplied by this factor in peak hours. |
| Peak Percentile (`peakPercentile`) | 0.99 | fraction, 0 to less than 1 | Hours in which the G&T load is above this percentile of the year are peak hours (with 0.99, roughly the top 1% of hours). A value of 1 causes the run to fail. |
| Energy Cost ($/kWh) (`electricityCost`) | 0.041 | $/kWh | Wholesale energy price outside peak hours. |

**Peak Percentile Multiplier** (used only when Power Cost is Peak Percentile Multiplier)

| Input | Default | Units | Description |
|---|---|---|---|
| Annual Peak Charge ($/kW) (`annual_peak_charge`) | 100 | $/kW per year | Charge on the year's highest hourly load. |
| Avg Demand Charge ($/kW) (`avg_demand_charge`) | 120 | $/kW per year | Charge on the year's average load. |
| Fuel Charge ($/kWh) (`fuel_charge`) | 0.002 | $/kWh | Energy charge. Used by the optimizer only; see Limitations. |

Despite their names, the two Power Cost options compute the following: "Peak Percentile Multiplier" is an annual peak charge plus an average-demand charge (plus the fuel charge inside the optimizer); "G&T Peak Charge" is an energy charge that is multiplied in the G&T system's percentile peak hours.

**Transformer Deferral** (used only when Deferral is On)

| Input | Default | Units | Description |
|---|---|---|---|
| Capacity Threshold (`transformerThreshold`) | 3500 | kW | Load level that must not be exceeded to defer the upgrade. |
| Hardware Replacement Cost ($) (`avoidedCost`) | 2,000,000 | $ | Cost of the upgrade being deferred. |
| Time to Replacement (yrs) (`yearsToReplace`) | 2 | years | Years of deferral credited. |
| Carrying Cost Per Year (%) (`carryingCost`) | 7 | % per year | Annual carrying cost of the hardware investment. |

### Input file formats

**Input CSV.** A CSV with a header row and exactly 8760 data rows. These columns are required, with these exact (case-sensitive) names (the two price columns are read only when Regulation is On):

- `Hour`: hour of the year, 1 to 8760, in order.
- `Load (kW)`: hourly load to be managed, kW.
- `Reg-dn Price ($/MW)`: hourly regulation-down price, $/MW.
- `Reg-up Price ($/MW)`: hourly regulation-up price, $/MW.

Other columns are ignored; the example file also has `Date/Time` and four virtual-battery limit columns, which the model overwrites with its own calculation. Example from `omf/static/testFiles/fhec_knievel_demand_reduction_input.csv`:

```csv
Date/Time,Hour,Load (kW),Reg-dn Price ($/MW),Reg-up Price ($/MW),VB Power upper (kW),VB Power lower (kW),VB Energy upper (kWh),VB Energy lower (kWh)
1/1/17 0:00,1,2296,25.15645413,21.88319024,0,0,0,0
1/1/17 1:00,2,2215,3.909569975,26.35868515,0,0,0,0
...
```

**Temperature Curve.** 8760 hourly temperatures in °C, one per line, no header. Blank lines are skipped. Example from `omf/static/testFiles/Texas_1yr_Temp.csv`:

```csv
-3.28
-2.78
-2.22
...
```

**G&T Curve.** 8760 hourly G&T loads in kW, one per line, no header, with no blank lines (including at the end of the file; see Limitations). Example from `omf/static/testFiles/fhec_2017_gt.csv`:

```csv
7009.0
6916.0
6832.0
...
```

### Outputs

**Demand before and after VBAT.** Hourly Demand (gray) and Demand after VBAT (blue) in kW. Small black markers along the bottom ("Days dispatched") mark each day in which the fleet was dispatched or offered regulation in at least one hour. When Deferral is On, a green dash-dot line is drawn at the Capacity Threshold.

![Demand before and after VBAT](images/vbatStacked_1.png)

**VBAT Energy and Power Limits and Breakdown.** Hourly series:

- VBAT energy: the fleet's stored-energy state (kWh), shown with its sign reversed.
- VB Power upper, VB Power lower, VB Energy upper, VB Energy lower: the fleet's hourly limits (kW and kWh). Hidden by default; click the names in the legend to show them.
- Regulation: regulation capacity offered each hour (kW).
- Arbitrage: the fleet's scheduled power (kW). Negative values reduce load; positive values add load. The series has this name whatever service the power serves, so it also shows power scheduled for Deferral.

The y-axis is labeled kW, but the energy series are in kWh. This chart's x-axis has no start date, so its dates begin at 1 January 1970.

![VBAT Energy and Power Limits and Breakdown](images/vbatStacked_3.png)

**G&T demand.** Shown only with the G&T Peak Charge option: the input G&T Curve in kW.

**Annual Savings Breakdown.** A table with Before, After and Savings columns:

- Price Structure: annual power cost under the chosen Power Cost option, before and after VBAT.
- Deferral: Before is the negative of the deferral value (Carrying Cost × Time to Replacement × Hardware Replacement Cost; -$280,000 with the defaults). After is $0 if the load after VBAT never exceeds the Capacity Threshold, and otherwise equals Before. Savings is After minus Before.
- Regulation: regulation revenue (Before is always $0).
- Gross Savings: the sum of the three savings.
- Upkeep Cost: Upkeep Cost × Number of Devices.
- Total Savings: Gross Savings minus Upkeep Cost.

Below the table, a line reports the number of days with any dispatch or regulation ("There were N daily dispatches.").

**Cash Flow.** Net Benefits columns by year after installation: year 0 is minus Unit Cost × Number of Devices, and every following year is the Total Savings. The Cumulative Return line is the running total. The caption gives the NPV and the simple payback period (SPP, in years).

![Annual Savings Breakdown, daily dispatches and Cash Flow](images/vbatStacked_2.png)

## Methodology

1. **Fleet limits.** The hourly power and energy limits of the fleet come from the PNNL virtual-battery device model, computed the same way as in [vbatDispatch](Models-~-vbatDispatch.md) (temperature-dependent participation for air conditioners and heat pumps, and a 1-minute simulation of 50 representative tanks for water heaters).
2. **Choosing usable hours.** Each hour gets a rough value score from the width of its energy band (upper minus lower energy limit): with Arbitrage or Deferral on, times the average-demand charge / 8760 (Peak Percentile Multiplier) or the hourly energy price, multiplied in peak hours (G&T Peak Charge); with Regulation on, plus (reg-up + reg-down price) / 1000 times the band. Only the top-scoring hours, up to the Dispatch Limit, may have non-zero fleet power or regulation.
3. **Optimization.** A linear program over 8760 hours (PuLP with the CBC solver) chooses the fleet's hourly power and regulation capacity. Stored energy follows energy(t) = exp(-1/(C × R)) × energy(t-1) + power(t), starting at 0, within the energy limits. Regulation up and down are equal each hour, and the stored energy must have room for one hour of regulation in either direction. The objective adds the terms for the services that are on:
   - Arbitrage, Peak Percentile Multiplier: Annual Peak Charge × annual peak + Avg Demand Charge × average load + Fuel Charge × annual energy, all of net load.
   - Arbitrage, G&T Peak Charge: Energy Cost × net load in each hour, times Peak Multiplier in peak hours (hours whose G&T load exceeds the Peak Percentile).
   - Regulation: minus the sum over hours of (reg-up price × regulation-up + reg-down price × regulation-down) / 1000.
   - Deferral: 1000 × the annual peak of net load. The Capacity Threshold is not a constraint; the optimizer simply pushes the annual peak down.
4. **Accounting.** Price Structure costs are recomputed from the load before and after VBAT (for Peak Percentile Multiplier, annual peak × Annual Peak Charge + average load × Avg Demand Charge; for G&T Peak Charge, the hourly energy charge with peak hours defined as G&T load at or above the percentile). Regulation revenue is the sum of regulation capacity (kW) × Reg-up Price / 1000. The deferral credit is counted only if the net load never exceeds the Capacity Threshold.
5. **Cash flow.** Total Savings is repeated for each projection year after a year-0 capital cost of Unit Cost × Number of Devices. NPV uses `numpy_financial.npv` at the Discount Rate (year 0 undiscounted). SPP = capital cost / Total Savings.

## Assumptions and Limitations

- One device type per run, perfect knowledge of the year's load, temperature and prices, and a 365-day year. The demand chart's dates start on 2001-01-01; the dates are nominal.
- Changing the Power Cost selection also resets Rated Power, Thermal Capacitance, Thermal Resistance, COP, Temperature Setpoint and Temperature Deadband to the presets of the selected Load Type. Re-enter any custom device values after changing Power Cost.
- The deferral credit (Carrying Cost × Time to Replacement × Hardware Replacement Cost) is a multi-year amount, but it is added to the savings of every year in the cash flow, which raises the NPV and shortens the payback. It is all-or-nothing: a single hour above the threshold removes the whole credit.
- The reported regulation revenue uses only the regulation-up price, although the optimizer is paid both the up and down prices. In addition, each hour's regulation capacity is paired with the previous hour's price, and the first hour is dropped.
- The Fuel Charge is part of the optimization but is not included in the Price Structure costs in the savings table.
- Peak hours for G&T Peak Charge are defined slightly differently in the optimizer (above the percentile value) and in the savings table (at or above it).
- The energy reserve for regulation is fixed at one full hour.
- A G&T Curve file that ends with a blank line causes the run to fail. Remove trailing blank lines before uploading.
- A Dispatch Limit larger than 8760 causes the run to fail.
- With G&T Peak Charge, a Peak Percentile of 1 causes the run to fail.
- Financial Projection Length is read as a whole number; the form accepts a decimal such as 15.5, but the run then fails.
- Water-heater runs take several minutes, and their results vary from run to run because the water-draw random numbers are drawn fresh each time; this model has no seed or random-number inputs.
- If Total Savings is zero the run fails (division by zero in the payback period); if it is negative, SPP is negative.
- The form tooltips give device-parameter ranges that the model does not enforce.

## Related Models

- [vbatDispatch](Models-~-vbatDispatch.md): same device model, used to minimize monthly peaks with monthly demand charges and hourly energy prices, with reproducibility controls.
- [storageDeferral](Models-~-storageDeferral.md): upgrade deferral with a physical battery, using the same deferral inputs (carrying cost, years to replacement, replacement cost).
- [storagePeakShave](Models-~-storagePeakShave.md): energy-price arbitrage with a physical battery, in its Arbitrage mode.
- [derUtilityCost](Models-~-derUtilityCost.md) (experimental, hidden from the New Model menu): utility-side value of a mix of DERs, including thermal loads, without regulation revenue.
