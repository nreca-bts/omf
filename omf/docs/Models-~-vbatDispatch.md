## Introduction

The vbatDispatch model estimates the value of a fleet of thermostatically controlled loads (air conditioners, heat pumps, refrigerators or water heaters) used as a "virtual battery" (VBAT). Each device can shift its consumption a little within its temperature deadband; added across a fleet, that flexibility behaves like a battery with hourly power and energy limits. The model is intended for utility planners evaluating a direct load control program. It has two modes:

- **Monthly Peak Shaving** (the default) answers the question: how much could the utility save by using the fleet to lower its monthly peak demand? The model schedules the fleet over one year to minimize the sum of the 12 monthly peaks, and reports the hourly dispatch and a monthly bill comparison with and without the program.
- **Stacked Services** answers the question: what could the fleet earn if its flexibility is shared ("stacked") across up to three services? The services are **Arbitrage** (lowering the utility's wholesale power cost under one of two cost structures), **Regulation** (selling frequency regulation capacity at hourly regulation prices) and **Deferral** (keeping load below a capacity threshold to postpone a hardware upgrade, for example of a transformer). This optimization was developed with the Pacific Northwest National Laboratory (PNNL).

Stacked Services replaces the former vbatStacked model: saved vbatStacked models open as vbatDispatch models in Stacked Services mode, with their inputs and results.

In both modes, the fleet's hourly power and energy limits come from PNNL's virtual-battery device models (`omf/solvers/VB.py`), and the schedule comes from a one-year linear program built with PuLP and solved with the CBC solver. Both modes end with a cash-flow projection with net present value (NPV) and simple payback period (SPP).

The thermal-device parts of the [derUtilityCost](Models-~-derUtilityCost.md) model, in both its Utility and Member perspectives, call this model's Monthly Peak Shaving calculation directly.

## Walkthrough

### Running the example

Create a new vbatDispatch model from the New Model menu on the OMF home page. The model opens in Monthly Peak Shaving mode. The default inputs describe a fleet of 1,000 electric water heaters serving one year of hourly system load. The example files are in `omf/static/examples/`:

- `loads/texas-hourly-demand.csv`: 8760 hourly demand values, about 7,850 to 26,500 kW.
- `weather/texas-hourly-temperature.csv`: 8760 hourly outdoor temperatures, -10.6 to 42.2 °C.
- `virtual-battery-dispatch/hourly-time-of-use-prices.csv`: 8760 hourly wholesale energy prices with two levels, $0.02369/kWh and $0.13758/kWh.
- `virtual-battery-dispatch/monthly-demand-charges-25-usd-per-kw.csv`: 12 monthly demand charges, all $25/kW.
- `shared/water-heater-random-samples.csv`: 50 rows of random numbers for the water-heater simulation (used only when "Use the user-provided random numbers?" is Yes).

Click Run Model. With the default Water Heater load type, a run can take several minutes, because the water heaters are simulated at 1-minute resolution for a full year. The other load types run much faster.

### Running a stacked services analysis

1. Set **Mode** to Stacked Services. The form then shows the stacked services inputs in place of the peak-shaving files. A new model has all three services on and the Peak Percentile Multiplier power cost. Its example files are in `omf/static/examples/`:
   - Input CSV: `storage/fhec-knievel-load-regulation-prices-2017.csv`, one year of hourly load (about 1,480 to 3,560 kW) with hourly regulation-up and regulation-down prices.
   - Temperature Curve: `weather/texas-hourly-temperature.csv`, the same 8760 hourly temperatures as the peak-shaving example.
   - G&T Curve: `loads/fhec-gt-load-2017.csv`, 8760 hourly G&T system loads in kW (about 4,390 to 10,890 kW). Used only with the "G&T Peak Charge" power cost.
2. The device and cost inputs that both modes share keep their values when you switch. The former vbatStacked example used 2,000 air conditioners. To reproduce it, set Load Type to Air Conditioner (which fills in the air-conditioner presets), Number of Devices to 2000, Unit Cost to 20 and Upkeep Cost to 2. With the water-heater defaults left in place, the run takes several minutes.
3. Click Run Model.

### Inputs

The form shows the inputs that both modes share and the chosen mode's inputs; the other mode's inputs keep their values. The tables below group the inputs by mode, so their order differs from the form's.

**Mode**

| Input | Default | Options | Description |
|---|---|---|---|
| Mode (`mode`) | Monthly Peak Shaving (`dispatch`) | Monthly Peak Shaving (`dispatch`), Stacked Services (`stacked`) | The analysis to run. The form shows only the chosen mode's inputs; the other mode's inputs keep their values. |

**Both modes**

| Input | Default | Units | Description |
|---|---|---|---|
| Load Type (`load_type`) | Water Heater (`4`) | - | Device type in the fleet: Air Conditioner (`1`), Heat Pump (`2`), Refrigerator (`3`) or Water Heater (`4`). Changing it fills in the device presets listed below. |
| Number of Devices (`number_devices`) | 1000 | devices | Fleet size. The form accepts whole numbers of 100 or more. |
| Rated Power (kW) (`power`) | 4.5 | kW per device | Maximum power draw of one device. |
| Thermal Capacitance (kWh/°C) (`capacitance`) | 0.4 | kWh/°C | Thermal capacitance C of one device. |
| Thermal Resistance (°C/kW) (`resistance`) | 230 | °C/kW | Thermal resistance R of one device. |
| COP (`cop`) | 1 | - | Coefficient of performance of one device. For water heaters this multiplies the electrical input to give delivered heat and converts thermal storage to equivalent electrical kWh by division. |
| Temperature Setpoint (°C) (`setpoint`) | 48.5 | °C | Thermostat setpoint. |
| Temperature Deadband (°C) (`deadband`) | 3 | °C | Width of the band around the setpoint within which the device may float. A wider band gives more flexibility. |
| Unit Cost ($/unit) (`unitDeviceCost`) | 150 | $ per device | One-time cost to equip each device for load control (for example, a load control switch). |
| Upkeep Cost ($/unit/year) (`unitUpkeepCost`) | 5 | $ per device per year | Annual maintenance cost per device. |
| Financial Projection Length (years) (`projectionLength`) | 15 | years | Number of operating years in the projection. Enter a positive whole number. |
| Discount Rate (%) (`discountRate`) | 2 | % | Annual rate for NPV. Zero and positive fractional rates are allowed. |
| Use the user-provided random numbers? (`set_random_numbers`) | No | Yes / No | Yes: for water heaters, use the uploaded random-numbers file and, in Monthly Peak Shaving, the PuLP Random Seed, so a run can be repeated exactly. No: the model draws new water-heater random numbers and a new solver seed on each run. |
| Random Numbers for Water Heater (.csv file) (stored as `input_randomNumbers.csv`, named in `randomNumbersDataFileName`; name shown in `randomNumbersFileName`) | `water-heater-random-samples.csv` | - | Random numbers for the 50 simulated water heaters. Used only when Load Type is Water Heater and the previous input is Yes. |

Device presets filled in when Load Type changes:

| Load Type | Capacitance (kWh/°C) | Resistance (°C/kW) | Rated Power (kW) | COP | Deadband (°C) | Setpoint (°C) |
|---|---|---|---|---|---|---|
| Air Conditioner | 2 | 2 | 5.6 | 2.5 | 0.625 | 22.5 |
| Heat Pump | 2 | 2 | 5.6 | 3.5 | 0.625 | 19.5 |
| Refrigerator | 0.6 | 90 | 0.3 | 2 | 1.5 | 2.5 |
| Water Heater | 0.4 | 120 | 4.5 | 1 | 3 | 48.5 |

Note that the Water Heater preset sets the resistance to 120 °C/kW, while a new model starts with 230 °C/kW.

**Monthly Peak Shaving inputs**

| Input | Default | Units | Description |
|---|---|---|---|
| Monthly Demand Charges (.csv file) (stored as `input_monthlyDemandCharges.csv`, named in `monthlyDemandChargesDataFileName`; name shown in `monthlyDemandChargesFileName`) | `monthly-demand-charges-25-usd-per-kw.csv` | $/kW | Demand charge the utility pays for each month's peak. See the file format below. |
| Demand Curve (.csv file) (stored as `input_demandCurve.csv`, named in `demandCurveDataFileName`; name shown in `fileName`) | `texas-hourly-demand.csv` | kW | Hourly load to be reduced. |
| Temperature Curve in °C (.csv file) (stored as `input_temperatureCurve.csv`, named in `temperatureCurveDataFileName`; name shown in `temperatureFileName`) | `texas-hourly-temperature.csv` | °C | Hourly outdoor temperature. |
| Energy Rate Curve (.csv file) (stored as `input_energyRateCurve.csv`, named in `energyRateCurveDataFileName`; name shown in `energyRateFileName`) | `hourly-time-of-use-prices.csv` | $/kWh | Hourly wholesale price of energy bought by the utility. |
| PuLP Random Seed (`random_seed_PuLP`) | 2147483647 | integer, 0 to 2147483647 | Random seed passed to the CBC solver. Used only when "Use the user-provided random numbers?" is Yes. |

**Stacked Services inputs**

| Input | Default | Units | Description |
|---|---|---|---|
| Deferral (`use_deferral`) | On | On / Off | Include the deferral service. |
| Arbitrage (`use_arbitrage`) | On | On / Off | Include power-cost reduction. |
| Regulation (`use_regulation`) | On | On / Off | Include frequency regulation. |
| Dispatch Limit (`userHourLimit`) | 2400 | hours per year | Maximum number of hours with dispatch or regulation. Enter an integer from 0 through 8,760. |
| Input CSV (.csv file) (stored as `input_inputCsv.csv`, named in `inputCsvDataFileName`; name shown in `inputCsvFileName`) | `fhec-knievel-load-regulation-prices-2017.csv` | - | Hourly load and regulation prices. See the file format below. |
| Temperature Curve in °C (.csv file) (stored as `input_tempCurve.csv`, named in `tempCurveDataFileName`; name shown in `tempCurveFileName`) | `texas-hourly-temperature.csv` | °C | Hourly outdoor temperature. |
| Power Cost (`payment_structure`) | Peak Percentile Multiplier (`ppm`) | - | Wholesale cost structure used for Arbitrage: G&T Peak Charge (`gt`) or Peak Percentile Multiplier (`ppm`). See the note after the next two tables. |

*G&T Peak Charge* (used only when Power Cost is G&T Peak Charge)

| Input | Default | Units | Description |
|---|---|---|---|
| G&T Curve (.csv file) (G&T Peak Charge) (stored as `input_gt_demandCurve.csv`, named in `gt_demandCurveDataFileName`; name shown in `gt_demandCurveFileName`) | `fhec-gt-load-2017.csv` | kW | Hourly load of the G&T (wholesale supplier) system, used to decide which hours are peak hours. |
| Peak Multiplier (`peakMultiplier`) | 5 | multiplier | The energy price is multiplied by this factor in peak hours. |
| Peak Percentile (`peakPercentile`) | 0.99 | fraction from 0 to 1 | Peak hours include all G&T loads at or above this percentile. Enter 1 for hours tied at the annual maximum or 0 for every hour. |
| Energy Cost ($/kWh) (`electricityCost`) | 0.041 | $/kWh | Wholesale energy price outside peak hours. |

*Peak Percentile Multiplier* (used only when Power Cost is Peak Percentile Multiplier)

| Input | Default | Units | Description |
|---|---|---|---|
| Annual Peak Charge ($/kW) (`annual_peak_charge`) | 100 | $/kW per year | Charge on the year's highest hourly load. |
| Avg Demand Charge ($/kW) (`avg_demand_charge`) | 120 | $/kW per year | Charge on the year's average load. |
| Fuel Charge ($/kWh) (`fuel_charge`) | 0.002 | $/kWh | Applied to all annual energy in both the optimization and the savings table. |

Peak Percentile Multiplier charges for annual peak demand, average demand and energy use. G&T Peak Charge multiplies the energy price during hours selected by the G&T load percentile.

*Transformer Deferral* (used only when Deferral is On)

| Input | Default | Units | Description |
|---|---|---|---|
| Capacity Threshold (`transformerThreshold`) | 3500 | kW | Load level that must not be exceeded to defer the upgrade. |
| Hardware Replacement Cost ($) (`avoidedCost`) | 2,000,000 | $ | Cost of the upgrade being deferred. |
| Time to Replacement (yrs) (`yearsToReplace`) | 2 | years | Length of the deferral. A partial final year receives a proportional credit. |
| Carrying Cost Per Year (%) (`carryingCost`) | 7 | % per year | Annual carrying cost of the hardware investment. |

Models saved before the two modes were merged have no inputs for the other mode. When such a model opens, the other mode's inputs show the defaults above, but its file inputs have no stored files: choose them before running the model in the other mode. A saved vbatStacked model also has no water-heater random-numbers file, so upload one before setting "Use the user-provided random numbers?" to Yes.

### Input file formats

All files are plain text. The one-column files have one value per line and no header row.

**Demand Curve** (Monthly Peak Shaving). 8760 hourly values in kW, one per line, in the first column. The run stops with an error if there are not exactly 8760 rows. Example from `omf/static/examples/loads/texas-hourly-demand.csv`:

```csv
18584.343617
18524.141392
18532.056616
...
```

**Temperature Curve** (both modes). 8760 hourly outdoor temperatures in °C, one per line. Blank lines are skipped, and the run stops with an error if there are not exactly 8760 values. A line containing exactly `999.0` is treated as missing and replaced by the Temperature Setpoint. Example from `omf/static/examples/weather/texas-hourly-temperature.csv` (the stacked services example, `omf/static/examples/weather/texas-hourly-temperature.csv`, is the same file):

```csv
-3.28
-2.78
-2.22
...
```

**Energy Rate Curve** (Monthly Peak Shaving). 8760 hourly prices in $/kWh, one per line. Example from `omf/static/examples/virtual-battery-dispatch/hourly-time-of-use-prices.csv` (the first day is $0.02369 from midnight to 6 am, $0.13758 from 6 am to 7 pm, then $0.02369 again):

```csv
0.02369
0.02369
0.02369
...
```

**Monthly Demand Charges** (Monthly Peak Shaving). 12 values in $/kW, one per line, January first. Example from `omf/static/examples/virtual-battery-dispatch/monthly-demand-charges-25-usd-per-kw.csv`:

```csv
25
25
25
...
```

**Random Numbers for Water Heater** (both modes). 50 rows (one per simulated water heater) of three comma-separated numbers: the column of the hot-water draw profile file to use (an integer from 0 to 18), a time-shift value (an integer from -14 to 0; the profile is shifted by this value plus 1 minute), and a noise factor (0 to 1) that adds up to plus or minus 5% of the profile. When "Use the user-provided random numbers?" is No and Load Type is Water Heater, the model writes the numbers it drew to `water-heater-random-samples.csv` in the model's output files; you can download that file and upload it here to repeat the run. Example from `omf/static/examples/shared/water-heater-random-samples.csv`:

```csv
16.0,-5.0,0.2092334309280378
16.0,-11.0,0.2745899659231128
7.0,-14.0,0.5489484822693608
...
```

**Input CSV** (Stacked Services). A CSV with a header row and exactly 8760 data rows. These columns are required, with these exact (case-sensitive) names (the two price columns are read only when Regulation is On):

- `Hour`: hour of the year, 1 to 8760, in order.
- `Load (kW)`: hourly load to be managed, kW.
- `Reg-dn Price ($/MW)`: hourly regulation-down price, $/MW.
- `Reg-up Price ($/MW)`: hourly regulation-up price, $/MW.

Other columns are ignored; the example file also has `Date/Time` and four virtual-battery limit columns, which the model overwrites with its own calculation. Example from `omf/static/examples/storage/fhec-knievel-load-regulation-prices-2017.csv`:

```csv
Date/Time,Hour,Load (kW),Reg-dn Price ($/MW),Reg-up Price ($/MW),VB Power upper (kW),VB Power lower (kW),VB Energy upper (kWh),VB Energy lower (kWh)
1/1/17 0:00,1,2296,25.15645413,21.88319024,0,0,0,0
1/1/17 1:00,2,2215,3.909569975,26.35868515,0,0,0,0
...
```

**G&T Curve** (Stacked Services). Enter 8,760 hourly G&T loads in kW, one per line. Blank lines are ignored. The example file `omf/static/examples/loads/fhec-gt-load-2017.csv` begins with these values.
```csv
7009.0
6916.0
6832.0
...
```

### Outputs

Each mode shows its own results, in the order below. Both end with the Cash Flow Projection and the raw files. If the fleet has no flexibility for the given inputs (all power limits are zero), the hourly charts show the message "VBAT returns no values for your inputs".

#### Monthly Peak Shaving

**VBAT Energy Available & Demand Impact.** An hourly line chart for the year. Drag across the chart to zoom in; hold Shift and drag to pan. Click a series name in the legend to hide or show it. The series are:

- Optimal dispatch (kW), black: the fleet's scheduled power. Positive values are load reductions; negative values are extra consumption (for example, pre-cooling or pre-heating).
- VBAT state of charge (kWh), orange: the energy stored in the fleet relative to its normal operation. It starts from 0 before the first hour and swings above and below 0 within the fleet's energy limit.
- Demand (kW), gray: the input demand curve.
- Demand after VBAT (kW), blue: demand minus the optimal dispatch.
- Temperature (°C), red, on the right-hand axis: the input temperature curve.

**Monthly Cost Comparison.** A table with one column per month and these rows:

- Peak Demand (kW) and Adjusted Peak Demand (kW): the month's highest hourly demand before and after VBAT.
- Energy (kWh) and Adjusted Energy (kWh): the month's total energy before and after VBAT.
- Energy Cost ($) and Energy Cost using VBAT ($): the sum over the month of hourly demand times the hourly Energy Rate Curve price.
- Demand Charge ($) and Demand Charge using VBAT ($): the monthly peak import times that month's demand charge. A month of net exports incurs zero demand charges.
- Total Cost ($) and Total Cost using VBAT ($): energy cost plus demand charge.
- Savings ($): Total Cost minus Total Cost using VBAT.

The screenshot below is from an earlier example run; the rows are the same as today's table.

![Monthly Cost Comparison table](images/VBATMonthlyCostComparison.JPG)

#### Stacked Services

**Demand before and after VBAT.** Hourly Demand (gray) and Demand after VBAT (blue) in kW. Small black markers along the bottom ("Days dispatched") mark each day in which the fleet was dispatched or offered regulation in at least one hour. When Deferral is On, a green dash-dot line is drawn at the Capacity Threshold.

![Demand before and after VBAT](images/vbatDispatch_StackedDemand.png)

**VBAT Energy and Power Limits and Breakdown.** Hourly series:

- VBAT energy: the fleet’s stored-energy state (kWh). Charging raises the state and load reduction lowers it relative to the decaying prior state.
- VB Power upper, VB Power lower, VB Energy upper, VB Energy lower: the fleet's hourly limits (kW and kWh). Hidden by default; click the names in the legend to show them.
- Regulation: regulation capacity offered each hour (kW).
- Arbitrage: the fleet's scheduled power (kW). Negative values reduce load; positive values add load. The series has this name whatever service the power serves, so it also shows power scheduled for Deferral.

The energy series use kWh and the power series use kW. The hourly charts share the same nominal start date.

![VBAT Energy and Power Limits and Breakdown](images/vbatDispatch_StackedLimits.png)

**G&T demand.** Shown only with the G&T Peak Charge option: the input G&T Curve in kW.

**First-Year Savings Breakdown** compares costs and revenues before and after dispatch.

| Item | Calculation |
|---|---|
| Price Structure | Annual power cost under the selected tariff. |
| Deferral | Carrying cost avoided in the first year when the original peak exceeds the threshold and adjusted load plus reserved regulation stays within the threshold every hour. |
| Regulation | Revenue from offering both regulation up and down at each hour's prices. |
| Gross Savings | Power cost reduction plus deferral and regulation earnings. |
| Upkeep Cost | Upkeep Cost × Number of Devices. |
| Total Savings | Gross Savings less upkeep. |

Delaying a $2 million replacement by two years at 7% avoids $140,000 in each of years 1 and 2. In year 3 the deferral credit ends. If baseline demand already meets the threshold, the credit is zero in every year.

Below the table, a line reports the number of days with any dispatch or regulation ("There were N daily dispatches.").

![Savings breakdown, daily dispatches and Cash Flow Projection](images/vbatDispatch_StackedSavings.png)

*This earlier screenshot shows the previous deferral calculation. The current table reports one year of savings.*

#### Both modes

**Cash Flow Projection** shows equipment cost as a negative amount in year 0. Subsequent bars show annual savings less upkeep. Monthly Peak Shaving repeats the sum of the 12 monthly savings each year. Stacked Services limits the avoided carrying cost to the years of deferral. The Cumulative Return line tracks the running total. The caption reports NPV and simple payback in years. N/A indicates no payback.

Below the charts, the raw output files can be downloaded, including `allOutputData.json` (which holds the fleet's hourly power and energy limits and, in Monthly Peak Shaving, the solver seed used, as `random_seed_PuLP`) and, for water heaters, `water-heater-random-samples.csv`.

## Methodology

### Fleet power and energy limits (both modes)

For each hour, the PNNL virtual-battery model gives a lower power limit (how much load the fleet can shed, equal to its baseline consumption), an upper power limit (how much extra load it can add, up to rated power) and an energy limit (plus or minus).

- Air conditioners: participation rises with outdoor temperature along an arctangent curve centered at 27 °C (0 at or below 20 °C, 1 at or above 45 °C). Baseline power per device is (outdoor temperature - setpoint) / (R × COP), limited to the range from 0 to rated power.
- Heat pumps: participation falls with outdoor temperature along an arctangent curve centered at 10 °C (1 at or below 0 °C, 0 at or above 25 °C). Baseline power per device is (setpoint - outdoor temperature) / (R × COP), limited to the range from 0 to rated power.
- Refrigerators: participation is always 1. Baseline power per device is (outdoor temperature - setpoint) / (R × COP), limited to the range from 0 to rated power.
- For these three types, fleet limits are: shed = N × participation × baseline; add = N × participation × (rated power - baseline), floored at 0; energy = N × participation × C × deadband / (2 × COP).
- Water heaters: the model simulates 50 representative tanks at 1-minute steps for a full year. Hot-water use comes from measured 1-minute draw profiles in `omf/static/examples/loads/bpa-water-heater-draw-one-minute.csv` (19 profiles), with each tank assigned a profile, time shift and noise factor from the random numbers. The outdoor temperature is used as the tank's surroundings and to estimate the inlet water temperature. The simulated on/off states and tank temperatures give the fleet's baseline power and energy limits, which are scaled from 50 tanks to Number of Devices. Power limits are hourly averages of the 1-minute values; the energy limit is the value at the last minute of each hour.

### Monthly Peak Shaving

1. **Dispatch.** A linear program over the 8760 hours chooses the fleet's hourly power within its power limits, with stored energy following energy(t) = exp(-1/(C × R)) × energy(t-1) + power(t), starting from 0 and kept within the energy limits. The first solve minimizes the sum of the 12 monthly peaks of demand plus fleet power. Among schedules achieving that sum, a second solve minimizes the total kWh charged and shed. This keeps idle hours from generating spurious savings or costs when many schedules produce the same peaks. Standalone runs use a 365-day non-leap calendar. Runs from derUtilityCost use its data year, keeping February 29 and dropping December 31 in leap years. The problem is built with PuLP and solved by CBC using 8 threads.
2. **Monthly costs.** Adjusted demand = demand - dispatch. Energy costs use the hourly Energy Rate Curve; demand charges use each month's peak and that month's demand charge.
3. **Cash flow.** Capital cost equals Unit Cost × Number of Devices in year 0. Each operating year earns the sum of monthly savings less Upkeep Cost × Number of Devices. NPV discounts these savings to year 0 and subtracts capital cost. Simple payback equals capital cost divided by annual net savings. It is unavailable when annual net savings are zero or negative.

### Stacked Services

1. **Choosing usable hours.** With deferral enabled, hours above the transformer threshold with available load to shed get priority. The largest overloads get the available hours first. The model ranks tied overloads and remaining hours by the estimated value of a one-hour dispatch from a neutral state. It limits a reduction by the site load, device power and available energy. At negative energy prices it values the available charging power. Under Peak Percentile Multiplier the arbitrage estimate includes the average-demand charge divided by 8,760, the fuel charge and the value of possible reductions at the annual peak. G&T Peak Charge uses the hourly energy price. Regulation ranks hours by the value of a symmetric one-hour bid. The estimate starts at a neutral thermal state and uses the available power, thermal energy, and site load. The optimizer then enforces the actual hourly thermal state. The Dispatch Limit caps the number of eligible hours. Setting it to zero or turning off all services leaves the fleet idle.
2. **Optimization.** A linear program over 8,760 hours chooses the fleet's hourly power and regulation capacity. Stored energy follows `energy(t) = exp(-1/(C × R)) × energy(t−1) + power(t)`, starting at 0 and staying within the energy limits. Regulation up and down are equal each hour. The scheduled power plus or minus regulation must fit within the hourly power limits. The fleet must also have enough energy for one hour of regulation in either direction. The objective includes each enabled service.
   - **Arbitrage under Peak Percentile Multiplier** adds the annual peak charge times peak net load, the average-demand charge times mean net load and the fuel charge times annual net energy.
   - **Arbitrage under G&T Peak Charge** adds hourly net load times the energy price. The Peak Multiplier applies whenever G&T demand is at or above the selected percentile. The optimizer and the savings table both include every hour tied at that value.
   - **Regulation** subtracts revenue for both directions at each hour's prices.
   - **Deferral** penalizes the largest overload above the Capacity Threshold at 1,000 per kW. The model includes the full regulation-down call when checking the limit, even if the original peak was below the threshold. This leaves spare capacity available for other services. Each call increases the scheduled load by the regulation capacity offered in that hour.
   - **Tied schedules.** When no eligible hour has an energy price in the objective, a second solve minimizes total kWh charged and shed while preserving the optimized peaks and regulation revenue. This prevents unnecessary changes to the energy bill when dispatching for other services.
3. **Accounting.** Apply the same tariff to the original load and the scheduled net load, including fuel charges under Peak Percentile Multiplier. For each hour, multiply regulation capacity in kW by the sum of that hour's regulation-up and regulation-down prices in $/MW and divide by 1,000. Credit deferral only if the original peak exceeds the Capacity Threshold and the scheduled net load plus regulation capacity stays at or below it in every hour.
4. **Cash flow.** Year 0 incurs the equipment cost. Each operating year includes power cost savings and regulation revenue less upkeep. Add the annual carrying cost avoided during the deferral period only. Prorate the final year for a fractional delay. NPV discounts each year's cash flow at the Discount Rate over the projection. Simple payback uses undiscounted savings until they recover the equipment cost, taking the expiration of the deferral credit into account. Payback can extend beyond the projection and is unavailable if the equipment cost cannot be recovered.

## Assumptions and Limitations

### Both modes

- One device type per run, with identical device parameters across the fleet.
- Both modes cap load reductions at the site’s positive demand. The fleet cannot create exports or increase an existing export.
- The year is 365 days (8760 hours); leap-year data must be trimmed. The model assumes perfect knowledge of the year's load, temperature and prices.
- Comfort, rebound and customer opt-out are not modeled beyond the deadband energy limits.
- Water-heater runs are slow (several minutes). Without the "Yes" setting, results vary slightly from run to run because the water-heater random numbers (and, in Monthly Peak Shaving, the solver seed) are drawn fresh.
- The inlet-water temperature model uses the annual mean outdoor temperature and the warmest minus coldest monthly mean, calculated over a 365-day year.
- The missing-temperature marker must be exactly `999.0`; `999` is not recognized.
- The form tooltips give ranges (for example, resistance 1.5 to 140, deadband 0.125 to 2) that the water-heater defaults exceed; the model does not enforce them.
- **Saved vbatStacked models.** Existing results remain available. Rerunning a saved model applies the current Stacked Services calculations and saves it as a vbatDispatch model.

### Monthly Peak Shaving

- The dispatch minimizes the sum of monthly peaks in kW. The monthly demand charges and the energy prices are applied only after the schedule is chosen, so the schedule is not cost-optimal when monthly charges differ or energy prices vary by hour. Energy cost using VBAT can be higher than without it.
- The PuLP Random Seed is ignored when "Use the user-provided random numbers?" is No.
- The dates on the hourly chart's x-axis are nominal (the chart does not use a data year).

### Stacked Services

- The hourly charts use a nominal year starting January 1, 2001 UTC.
- Deferral requires a baseline peak above the threshold. A single hour above the threshold after dispatch disqualifies the fleet for the credit.
- The energy reserve for regulation is fixed at one full hour.

## Related Models

- [derUtilityCost](Models-~-derUtilityCost.md) (experimental, hidden from the New Model menu): utility-side value of a mix of DERs or, in its Member perspective, one member's value; uses this model's Monthly Peak Shaving for air conditioners, heat pumps and water heaters, without regulation revenue.
- [storagePeakShave](Models-~-storagePeakShave.md): monthly peak shaving with a physical battery instead of a virtual one or, in its Arbitrage and Upgrade Deferral modes, energy-price arbitrage and upgrade deferral, the latter with the same deferral inputs (carrying cost, years to replacement, replacement cost).
- [demandResponse](Models-~-demandResponse.md): estimates load change from price-based programs (CPP, PTR, time-of-use) instead of direct load control.
