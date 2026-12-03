## Introduction

The vbatDispatch model estimates how much a utility could save by using a fleet of thermostatically controlled loads (air conditioners, heat pumps, refrigerators or water heaters) as a "virtual battery" (VBAT) to lower its monthly peak demand. Each device can shift its consumption a little within its temperature deadband; added across a fleet, that flexibility behaves like a battery with hourly power and energy limits.

The model is intended for utility planners evaluating a direct load control program. It uses PNNL's virtual-battery device models (`omf/solvers/VB.py`) to compute the fleet's hourly power and energy limits, then solves a linear program with PuLP and the CBC solver to schedule the fleet over one year. It reports the hourly dispatch, a monthly bill comparison with and without the program, and a cash-flow projection with net present value (NPV) and simple payback period (SPP).

The thermal-device parts of the [derUtilityCost](Models-~-derUtilityCost.md) and [derConsumer](Models-~-derConsumer.md) models call this model's calculation directly.

## Walkthrough

### Running the example

Create a new vbatDispatch model from the New Model menu on the OMF home page. The default inputs describe a fleet of 1,000 electric water heaters serving one year of hourly system load. The example files are in `omf/static/testFiles/vbatDispatch/`:

- `Texas_1yr_Load.csv`: 8760 hourly demand values, about 7,850 to 26,500 kW.
- `Texas_1yr_Temp.csv`: 8760 hourly outdoor temperatures, -10.6 to 42.2 °C.
- `TOU_rate_schedule.csv`: 8760 hourly wholesale energy prices with two levels, $0.02369/kWh and $0.13758/kWh.
- `utility_monthly_demand_charges.csv`: 12 monthly demand charges, all $25/kW.
- `water_heater_random_numbers.csv`: 50 rows of random numbers for the water-heater simulation (used only when "Use the user-provided random numbers?" is Yes).

Click Run Model. With the default Water Heater load type, a run can take several minutes, because the water heaters are simulated at 1-minute resolution for a full year. The other load types run much faster.

### Inputs

All inputs are in the "Simulation Specs" section of the form.

| Input | Default | Units | Description |
|---|---|---|---|
| Load Type (`load_type`) | Water Heater (`4`) | - | Device type in the fleet: Air Conditioner (`1`), Heat Pump (`2`), Refrigerator (`3`) or Water Heater (`4`). Changing it fills in the device presets listed below. |
| Number of Devices (`number_devices`) | 1000 | devices | Fleet size. The form accepts whole numbers of 100 or more. |
| Rated Power (kW) (`power`) | 4.5 | kW per device | Maximum power draw of one device. |
| Thermal Capacitance (kWh/°C) (`capacitance`) | 0.4 | kWh/°C | Thermal capacitance C of one device. |
| Thermal Resistance (°C/kW) (`resistance`) | 230 | °C/kW | Thermal resistance R of one device. |
| COP (`cop`) | 1 | - | Coefficient of performance of one device. |
| Temperature Setpoint (°C) (`setpoint`) | 48.5 | °C | Thermostat setpoint. |
| Temperature Deadband (°C) (`deadband`) | 3 | °C | Width of the band around the setpoint within which the device may float. A wider band gives more flexibility. |
| Unit Cost ($/unit) (`unitDeviceCost`) | 150 | $ per device | One-time cost to equip each device for load control (for example, a load control switch). |
| Upkeep Cost ($/unit/year) (`unitUpkeepCost`) | 5 | $ per device per year | Annual maintenance cost per device. |
| Monthly Demand Charges (.csv file) (stored as `input_monthlyDemandCharges.csv`, named in `monthlyDemandChargesDataFileName`; name shown in `monthlyDemandChargesFileName`) | `utility_monthly_demand_charges.csv` | $/kW | Demand charge the utility pays for each month's peak. See the file format below. |
| Financial Projection Length (years) (`projectionLength`) | 15 | years | Number of years of savings in the cash-flow projection. Enter a whole number; a decimal value causes an error. |
| Discount Rate (%) (`discountRate`) | 2 | % | Discount rate for the NPV. |
| Demand Curve (.csv file) (stored as `input_demandCurve.csv`, named in `demandCurveDataFileName`; name shown in `fileName`) | `Texas_1yr_Load.csv` | kW | Hourly load to be reduced. |
| Temperature Curve in °C (.csv file) (stored as `input_temperatureCurve.csv`, named in `temperatureCurveDataFileName`; name shown in `temperatureFileName`) | `Texas_1yr_Temp.csv` | °C | Hourly outdoor temperature. |
| Energy Rate Curve (.csv file) (stored as `input_energyRateCurve.csv`, named in `energyRateCurveDataFileName`; name shown in `energyRateFileName`) | `TOU_rate_schedule.csv` | $/kWh | Hourly wholesale price of energy bought by the utility. |
| PuLP Random Seed (`random_seed_PuLP`) | 2147483647 | integer, 0 to 2147483647 | Random seed passed to the CBC solver. Used only when the next input is Yes. |
| Use the user-provided random numbers? (`set_random_numbers`) | No | Yes / No | Yes: use the PuLP Random Seed above and, for water heaters, the uploaded random-numbers file, so a run can be repeated exactly. No: the model draws a new solver seed and new water-heater random numbers on each run. |
| Random Numbers for Water Heater (.csv file) (stored as `input_randomNumbers.csv`, named in `randomNumbersDataFileName`; name shown in `randomNumbersFileName`) | `water_heater_random_numbers.csv` | - | Random numbers for the 50 simulated water heaters. Used only when Load Type is Water Heater and the previous input is Yes. |

Device presets filled in when Load Type changes:

| Load Type | Capacitance (kWh/°C) | Resistance (°C/kW) | Rated Power (kW) | COP | Deadband (°C) | Setpoint (°C) |
|---|---|---|---|---|---|---|
| Air Conditioner | 2 | 2 | 5.6 | 2.5 | 0.625 | 22.5 |
| Heat Pump | 2 | 2 | 5.6 | 3.5 | 0.625 | 19.5 |
| Refrigerator | 0.6 | 90 | 0.3 | 2 | 1.5 | 2.5 |
| Water Heater | 0.4 | 120 | 4.5 | 1 | 3 | 48.5 |

Note that the Water Heater preset sets the resistance to 120 °C/kW, while a new model starts with 230 °C/kW.

### Input file formats

All five files are plain text with one value (or one row) per line and no header row.

**Demand Curve.** 8760 hourly values in kW, one per line, in the first column. The run stops with an error if there are not exactly 8760 rows. Example from `omf/static/testFiles/vbatDispatch/Texas_1yr_Load.csv`:

```csv
18584.343617
18524.141392
18532.056616
...
```

**Temperature Curve.** 8760 hourly outdoor temperatures in °C, one per line. A line containing exactly `999.0` is treated as missing and replaced by the Temperature Setpoint. Example from `omf/static/testFiles/vbatDispatch/Texas_1yr_Temp.csv`:

```csv
-3.28
-2.78
-2.22
...
```

**Energy Rate Curve.** 8760 hourly prices in $/kWh, one per line. Example from `omf/static/testFiles/vbatDispatch/TOU_rate_schedule.csv` (the first day is $0.02369 from midnight to 6 am, $0.13758 from 6 am to 7 pm, then $0.02369 again):

```csv
0.02369
0.02369
0.02369
...
```

**Monthly Demand Charges.** 12 values in $/kW, one per line, January first. Example from `omf/static/testFiles/vbatDispatch/utility_monthly_demand_charges.csv`:

```csv
25
25
25
...
```

**Random Numbers for Water Heater.** 50 rows (one per simulated water heater) of three comma-separated numbers: the column of the hot-water draw profile file to use (an integer from 0 to 18), a time-shift value (an integer from -14 to 0; the profile is shifted by this value plus 1 minute), and a noise factor (0 to 1) that adds up to plus or minus 5% of the profile. When "Use the user-provided random numbers?" is No and Load Type is Water Heater, the model writes the numbers it drew to `water_heater_random_numbers.csv` in the model's output files; you can download that file and upload it here to repeat the run. Example from `omf/static/testFiles/vbatDispatch/water_heater_random_numbers.csv`:

```csv
16.0,-5.0,0.2092334309280378
16.0,-11.0,0.2745899659231128
7.0,-14.0,0.5489484822693608
...
```

### Outputs

**VBAT Energy Available & Demand Impact.** An hourly line chart for the year. Drag across the chart to zoom in; hold Shift and drag to pan. Click a series name in the legend to hide or show it. The series are:

- Optimal dispatch (kW), black: the fleet's scheduled power. Positive values are load reductions; negative values are extra consumption (for example, pre-cooling or pre-heating).
- VBAT state of charge (kWh), orange: the energy stored in the fleet relative to its normal operation. It starts from 0 before the first hour and swings above and below 0 within the fleet's energy limit.
- Demand (kW), gray: the input demand curve.
- Demand after VBAT (kW), blue: demand minus the optimal dispatch.
- Temperature (°C), red, on the right-hand axis: the input temperature curve.

If the fleet has no flexibility for the given inputs (all power limits are zero), the chart shows the message "VBAT returns no values for your inputs".

**Monthly Cost Comparison.** A table with one column per month and these rows:

- Peak Demand (kW) and Adjusted Peak Demand (kW): the month's highest hourly demand before and after VBAT.
- Energy (kWh) and Adjusted Energy (kWh): the month's total energy before and after VBAT.
- Energy Cost ($) and Energy Cost using VBAT ($): the sum over the month of hourly demand times the hourly Energy Rate Curve price.
- Demand Charge ($) and Demand Charge using VBAT ($): the monthly peak times that month's demand charge.
- Total Cost ($) and Total Cost using VBAT ($): energy cost plus demand charge.
- Savings ($): Total Cost minus Total Cost using VBAT.

The screenshot below is from an earlier example run; the rows are the same as today's table.

![Monthly Cost Comparison table](images/VBATMonthlyCostComparison.JPG)

**Cash Flow Projection.** Columns show Net Benefits for each year after installation: year 0 is the negative equipment cost (Unit Cost times Number of Devices); each later year is the annual savings (sum of the monthly Savings) minus the annual upkeep (Upkeep Cost times Number of Devices). The Cumulative Return line is the running total. The caption at the lower right gives the NPV and the SPP in years.

Below the charts, the raw output files can be downloaded, including `allOutputData.json` (which also holds the solver seed used, as `random_seed_PuLP`, and the fleet's hourly power and energy limits) and, for water heaters, `water_heater_random_numbers.csv`.

## Methodology

1. **Fleet power and energy limits.** For each hour, the PNNL virtual-battery model gives a lower power limit (how much load the fleet can shed, equal to its baseline consumption), an upper power limit (how much extra load it can add, up to rated power) and an energy limit (plus or minus).
   - Air conditioners: participation rises with outdoor temperature along an arctangent curve centered at 27 °C (0 at or below 20 °C, 1 at or above 45 °C). Baseline power per device is (outdoor temperature - setpoint) / (R × COP), floored at 0.
   - Heat pumps: participation falls with outdoor temperature along an arctangent curve centered at 10 °C (1 at or below 0 °C, 0 at or above 25 °C). Baseline power per device is (setpoint - outdoor temperature) / (R × COP), floored at 0.
   - Refrigerators: participation is always 1. Baseline power per device is (outdoor temperature - setpoint) / (R × COP), floored at 0.
   - For these three types, fleet limits are: shed = N × participation × baseline; add = N × participation × (rated power - baseline), floored at 0; energy = N × participation × C × deadband / (2 × COP).
   - Water heaters: the model simulates 50 representative tanks at 1-minute steps for a full year. Hot-water use comes from measured 1-minute draw profiles in `omf/static/testFiles/Flow_raw_1minute_BPA.csv` (19 profiles), with each tank assigned a profile, time shift and noise factor from the random numbers. The outdoor temperature is used as the tank's surroundings and to estimate the inlet water temperature. The simulated on/off states and tank temperatures give the fleet's baseline power and energy limits, which are scaled from 50 tanks to Number of Devices. Power limits are hourly averages of the 1-minute values; the energy limit is the value at the last minute of each hour.
2. **Dispatch.** A linear program over the 8760 hours chooses the fleet's hourly power within its power limits, with stored energy following energy(t) = (1 - 1/(C × R)) × energy(t-1) + power(t), starting from 0 and kept within the energy limits. The objective is to minimize the sum of the 12 monthly peaks of demand plus fleet power. Months use fixed hour ranges for a 365-day year. The problem is built with PuLP and solved by CBC using 8 threads.
3. **Monthly costs.** Adjusted demand = demand - dispatch. Energy costs use the hourly Energy Rate Curve; demand charges use each month's peak and that month's demand charge.
4. **Cash flow.** Capital cost = Unit Cost × Number of Devices, in year 0. Annual net savings = total annual savings - Upkeep Cost × Number of Devices, repeated for each projection year. NPV is computed with `numpy_financial.npv` at the Discount Rate, with year 0 undiscounted. SPP = capital cost / annual net savings.

## Assumptions and Limitations

- One device type per run, with identical device parameters across the fleet.
- The year is 365 days (8760 hours); leap-year data must be trimmed. The model assumes perfect knowledge of the year's load and temperature.
- The dispatch minimizes the sum of monthly peaks in kW. The monthly demand charges and the energy prices are applied only after the schedule is chosen, so the schedule is not cost-optimal when monthly charges differ or energy prices vary by hour. Energy cost using VBAT can be higher than without it.
- Comfort, rebound and customer opt-out are not modeled beyond the deadband energy limits.
- The dispatch LP's self-discharge factor is 1 - 1/(C × R). It becomes negative if C × R is less than 1.
- Water-heater runs are slow (several minutes). Without the "Yes" setting, results vary slightly from run to run because the solver seed and water-heater random numbers are drawn fresh. The PuLP Random Seed is ignored when "Use the user-provided random numbers?" is No.
- The water-heater inlet-water temperature is derived from monthly temperature averages, but the code reads those averages from the wrong slices of the 1-minute temperature series, so the seasonal variation of inlet temperature does not follow the input temperature curve.
- Input lengths are checked only for the demand and temperature files (8760 rows). An Energy Rate Curve that is not 8760 rows, a Monthly Demand Charges file that is not 12 rows, or a random-numbers file that is not 50 rows of 3 values causes an error rather than a clear message.
- The missing-temperature marker must be exactly `999.0`; `999` is not recognized.
- If annual savings equal annual upkeep the run fails (division by zero in the payback period); if savings are less than upkeep, SPP is negative.
- The form tooltips give ranges (for example, resistance 1.5 to 140, deadband 0.125 to 2) that the water-heater defaults exceed; the model does not enforce them.
- The Discount Rate field accepts only whole numbers from 1 to 999, so 0% or fractional rates cannot be entered.
- Financial Projection Length is read as a whole number; the form accepts a decimal such as 15.5, but the run then fails.
- The dates on the hourly chart's x-axis are nominal (the chart does not use a data year).

## Related Models

- [vbatStacked](Models-~-vbatStacked.md): uses the same virtual-battery device model but values the fleet across wholesale cost reduction, frequency regulation and upgrade deferral.
- [derUtilityCost](Models-~-derUtilityCost.md) (experimental, hidden from the New Model menu): utility-side value of a mix of DERs; uses this model for air conditioners, heat pumps and water heaters.
- [derConsumer](Models-~-derConsumer.md) (experimental, hidden from the New Model menu): consumer-side value of DERs; uses this model for thermal devices.
- [storagePeakShave](Models-~-storagePeakShave.md): monthly peak shaving with a physical battery instead of a virtual one.
- [demandResponse](Models-~-demandResponse.md): estimates load change from price-based programs (CPP, PTR, time-of-use) instead of direct load control.
