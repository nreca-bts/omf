## Introduction

This model is experimental and is hidden from the OMF's New Model menu.

The wteFeasibility (waste-to-energy feasibility) model screens the economics of a utility or cooperative waste-to-energy program. A generator fueled by gas from a waste conversion process (biogas from anaerobic digestion or syngas from plasma gasification) is dispatched against the utility's wholesale energy and demand charges. The model reports the change in the utility's hourly demand, monthly energy and demand-charge savings, program costs and participant compensation, a multi-year cash flow, net present value (NPV) and simple payback period (SPP).

Generator dispatch comes from NREL's REopt optimization, run locally through REopt.jl in Julia (`omf/solvers/reopt_jl`) with the HiGHS solver. The cost, savings and cash-flow calculations are done in Python after REopt returns. The model is an early alpha: several inputs on the form do not yet affect the results (see [Assumptions and Limitations](#assumptions-and-limitations)).

## Walkthrough

### Running the example

Because the model is hidden it does not appear in the New Model menu. A logged-in user can create it with a POST request to `/newModel/wteFeasibility/<name>`; the simplest way to send one with the session's CSRF token is to run `post_to_url('/newModel/wteFeasibility/<name>')` in the browser console on the OMF home page.

The default inputs are built from the files in `omf/static/testFiles/wteFeasibility/`:

- Demand curve: `example_load_utility_kW_2018.csv`, 8760 hourly utility-level demand values in kW for 2018 (minimum about 190,000 kW, peak about 477,000 kW).
- Wholesale energy rate curve: `example_TODrate66a13566e90ecdb7d40581d2.csv`, 8760 hourly prices in $/kWh: $0.1525/kWh from 14:00 to 21:59 every day and $0.06/kWh at all other hours.
- Monthly demand charges: `example_utility_monthly_demand_charges.csv`, 12 values of $50/kW.
- Wholesale rate structure: `example_TODrate66a13566e90ecdb7d40581d2.json`, a REopt custom-tariff JSON with the same time-of-day energy rates and a flat $4/kW demand rate. It is used only when the JSON checkbox is ticked (unticked by default).
- Gas production curve: `example_gas_production.csv`, 8760 hourly values in cubic feet per hour (4.17 ft³/h in every hour).
- Site location: latitude 39.969753, longitude -104.812599 (Brighton, Colorado).
- One existing 20 kW generator, $0.50 per cubic foot gas cost, $200,000 program startup cost, $20,000 one-time and $1,000/month ongoing operational costs, a 25-year projection and a 1% discount rate.

The example pays the participant nothing per event and $0.02 per kWh. Click **Run Model**. The first REopt run on a server installs Julia and builds the REopt system image, which can take a long time; later runs are faster.

Note that the default example pairs a 20 kW generator with a utility load whose peak is roughly 477 MW, so the generator's effect on demand and cost is very small relative to the totals in the output table.

### Inputs

#### General Model Inputs

| Input | Default | Units | Description |
|---|---|---|---|
| Demand Curve (.csv file) (stored as `input_demandCurve.csv`, named in `demandCurveDataFileName`; name shown in `fileName`) | `example_load_utility_kW_2018.csv` | kW | Hourly utility demand for one year. Must have exactly 8760 values. See [Input file formats](#input-file-formats). |
| Year (`year`) | 2018 | year | Calendar year of the demand curve. Used to build hourly timestamps (weekday/weekend and month boundaries) and passed to REopt. |
| Random Seed - GEN (`random_seed_HiGHS_REopt`) | 2147483647 | integer, 0 to 2147483647 | Random seed for the HiGHS solver. Used only when the next input is Yes. |
| Latitude (`latitude`) | 39.969753 | degrees | Site latitude passed to REopt. |
| Longitude (`longitude`) | -104.812599 | degrees | Site longitude passed to REopt. |
| Use the user-provided random numbers? (`set_random_numbers`) | No | Yes/No | Yes uses Random Seed - GEN. No draws a random seed for each run. Either way the seed used is appended to `random_seeds.csv` in the model folder. |

#### General Financial Inputs

| Input | Default | Units | Description |
|---|---|---|---|
| Use Wholesale Energy & Demand Rate Structure (.json) file? (`useWholesaleJSONBool`) | unchecked | checkbox | Checked: use the JSON rate structure instead of the two CSV files below. Unchecked: use the energy rate curve and monthly demand charge CSVs. |
| Wholesale Energy & Demand Rate Structure (.json file) (stored as `input_wholesaleRateStructure.json`, named in `wholesaleRateStructureDataFileName`; name shown in `wholesaleRateStructureFileName`) | `example_TODrate66a13566e90ecdb7d40581d2.json` | URDB-style JSON | Time-of-use energy and demand rate structure. Used only when the checkbox is ticked. |
| (Optional) Wholesale Energy Rate Curve (.csv file) (stored as `input_wholesaleRateCurve.csv`, named in `wholesaleRateCurveDataFileName`; name shown in `wholesaleRateCurveFileName`) | `example_TODrate66a13566e90ecdb7d40581d2.csv` | $/kWh | Hourly wholesale energy price, 8760 values. Used when the checkbox is unticked. |
| (Optional) Monthly Demand Charges (.csv file) (stored as `input_monthlyDemandCharges.csv`, named in `monthlyDemandChargesDataFileName`; name shown in `monthlyDemandChargesFileName`) | `example_utility_monthly_demand_charges.csv` | $/kW | Twelve monthly demand charge rates, January to December. Used when the checkbox is unticked. |
| Financial Projection Length (years) (`projectionLength`) | 25 | years | Number of years in the cash-flow projection. Also passed to REopt as the analysis period. Accepts 1 to 75 whole years. |
| Discount Rate (%) (`discountRate`) | 1 | percent | Nonnegative annual discount rate for the NPV and the REopt offtaker. Fractional rates and zero are supported. |

#### WTE Financial Inputs

| Input | Default | Units | Description |
|---|---|---|---|
| Program Startup Costs ($) (`startupCosts`) | 200000 | $ | Charged once, in the first month of year 1. |
| Operational Costs - One-Time ($) (`operationalCosts_onetime`) | 20000 | $ | Charged once, in the first month of year 1. |
| Operational Costs - Ongoing ($/month) (`operationalCosts_ongoing`) | 1000 | $/month | Charged every month of every year. |
| Compensation - Per Dispatch/Event ($) (`compensation_perEvent`) | 0 | $ per hour of generator output | Amount paid to the participant for each hour in which the generator produces power. |
| Energy Compensation Rate ($/kWh) (`compensation_rateEnergy`) | 0.02 | $/kWh | Amount paid to the participant for each kWh the generator delivers to load. |
| Cost to Produce Gas ($/cubic ft) (`gasProductionCost`) | 0.50 | $/ft³ | Converted to a price per energy-equivalent gallon for dispatch. |

#### Waste Characterization Inputs

| Input | Default | Units | Description |
|---|---|---|---|
| Gas Production Curve (cubic ft/hr) (.csv file) (stored as `input_gasProductionCurve.csv`, named in `gasProductionCurveDataFileName`; name shown in `gasProductionFileName`) | `example_gas_production.csv` | ft³/h | Hourly gas production, 8760 values. The sum supplies the annual fuel budget. |

#### Conversion Inputs

| Input | Default | Units | Description |
|---|---|---|---|
| Conversion Type (`conversion_type`) | 1 (Anaerobic Digestion (Biogas Product)) | choice | 1 = Anaerobic Digestion (Biogas Product), 2 = Plasma Gasification (Syngas Product). Not used in the calculation. |
| Gas HHV (`gasHeatingValue`) | 600 | Btu/ft³ | Higher heating value per cubic foot. The default is a biogas example. Enter the value for your gas, especially for syngas. |
| Rated Generator Power Capacity (kW) (`existing_gen_kw`) | 20 | kW | Size of the generator, modeled in REopt as one existing generator. A rating of zero runs the grid-only case. REopt is not allowed to add new generator capacity. |

### Input file formats

All CSV inputs are a single column of numbers, one value per line, with no header row and no timestamps. Each row needs one finite number. A blank row interrupts the timeline and stops the run. The demand and gas curves must be nonnegative.

**Demand Curve** (`input_demandCurve.csv`): 8760 hourly values in kW, starting at 00:00 on January 1 of the Year input. For a leap year, remove December 31 so that there are 8760 values (the model keeps February 29 and drops December 31). Example file `omf/static/testFiles/wteFeasibility/example_load_utility_kW_2018.csv`:

```
283416
275434
267785
263793
```

**Wholesale Energy Rate Curve** (`input_wholesaleRateCurve.csv`): 8760 hourly energy prices in $/kWh, on the same hourly grid as the demand curve. Example file `omf/static/testFiles/wteFeasibility/example_TODrate66a13566e90ecdb7d40581d2.csv`:

```
0.0600
0.0600
0.0600
0.0600
```

**Monthly Demand Charges** (`input_monthlyDemandCharges.csv`): exactly 12 values in $/kW, January through December. The model warns if all values are zero, since demand savings will then be zero. Example file `omf/static/testFiles/wteFeasibility/example_utility_monthly_demand_charges.csv`:

```
50
50
50
50
```

**Gas Production Curve** (`input_gasProductionCurve.csv`): 8760 hourly values in cubic feet per hour. The model checks for exactly 8760 finite, nonnegative values. A year with no production runs the grid-only case. Example file `omf/static/testFiles/wteFeasibility/example_gas_production.csv`:

```
4.17
4.17
4.17
4.17
```

**Wholesale Energy & Demand Rate Structure** (`input_wholesaleRateStructure.json`): a JSON object in the format produced by the REopt custom electric rate tool (the URDB rate format). The model reads these keys:

Each energy or demand tier may also supply an `adj` amount that adds to its rate.

- `energyratestructure`: a list of rate periods; each period is a list of tiers with `rate` ($/kWh) and optional `max` (kWh per month). Required.
- `energyweekdayschedule`, `energyweekendschedule`: 12 lists (one per month) of 24 period numbers (one per hour).
- `demandratestructure`: a list of demand periods; each period has tiers with `rate` ($/kW) and optional `max` (width in kW). Each block of peak demand is charged at its own rate.
- `demandweekdayschedule`, `demandweekendschedule`: 12 x 24 demand period numbers.
- Optional `flatdemandmonths` selects a period from `flatdemandstructure` for each month. The facility demand charge applies to the monthly peak.

Example file `omf/static/testFiles/wteFeasibility/example_TODrate66a13566e90ecdb7d40581d2.json` (abridged):

```
{"energyratestructure": [[{"rate": 0, "unit": "kWh"}], [{"rate": 0.06, "unit": "kWh"}], [{"rate": 0.1525, "unit": "kWh"}]],
 "demandratestructure": [[{"rate": 0, "unit": "kW"}], [{"rate": 4, "unit": "kW"}]],
 "energyweekdayschedule": [[1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 2, 2, 2, 2, 2, 2, 2, 2, 1, 1], ...],
 ...}
```

The example was built from a Colorado utility's time-of-day rate in the U.S. Utility Rate Database ([https://apps.openei.org/USURDB/rate/view/66a13566e90ecdb7d40581d2](https://apps.openei.org/USURDB/rate/view/66a13566e90ecdb7d40581d2)). Instructions for building such a file with the REopt tool are at [https://github.com/NatLabRockies/REopt-Analysis-Scripts/wiki/5.-Custom-Electric-Rates](https://github.com/NatLabRockies/REopt-Analysis-Scripts/wiki/5.-Custom-Electric-Rates).

### Outputs

The output sections appear in this order.

**Impact to Demand.** An hourly area chart of the year. *Original Demand* is the input demand curve; *New Demand* is the demand minus the generator's output. The y-axis is in watts (the model multiplies kW by 1000 for plotting).

**DER Serving Load Overview.** A stacked hourly area chart, in watts, of *Grid Serving Load* and *Generator Serving Load*. Together they make up the demand.

**Monthly Cost Comparison.** A table with one column per month (Jan to Dec) of year 1 and these rows:

| Row | Meaning |
|---|---|
| Total Peak Demand (kW) | Monthly peak of the original demand. |
| Total Adjusted Peak Demand (kW) | The same for the demand after subtracting the generator. |
| Demand Charge ($) | Peak demand x monthly demand rate, before the generator. |
| Adjusted Demand Charge ($) | The same, after the generator. |
| Demand Cost Savings ($) | Demand Charge minus Adjusted Demand Charge. |
| Energy (kWh) | Monthly energy of the original demand. |
| Adjusted Energy (kWh) | Monthly energy after the generator. |
| Energy Cost ($) | Sum over the month of hourly kWh x hourly rate. |
| Adjusted Energy Cost ($) | The same, after the generator. |
| Energy Cost Savings ($) | Energy Cost minus Adjusted Energy Cost. |
| Fixed and Minimum Bill Charges ($), original and adjusted | Fixed charge plus any amount required to meet the tariff minimum. Shown when applicable. |
| Total Cost of Service ($) | Sum of energy, demand, fixed and minimum bill charges. |
| Adjusted Total Cost of Service ($) | Same charges calculated after dispatch. |
| Total Consumer Compensation ($) | Payment for generator output in that month. |
| Program Startup and Operational Costs ($) | Ongoing operational cost each month, plus the startup and one-time operational costs in January. |
| Total Utility Savings ($) | Original total bill minus adjusted total bill. |
| Total Utility Costs ($) | Consumer compensation plus startup and operational costs. |
| Net Utility Savings ($) | Total Utility Savings minus Total Utility Costs. |

**Cash Flow Projection.** A column chart by year after installation: *Utility Savings* (positive), *Utility Costs* (negative) and a *Cumulative Return* line (running sum of net savings). The chart title shows the NPV in dollars and the SPP in years. It shows “No payback” if annual savings do not exceed recurring costs.

**Savings Breakdown.** A stacked column chart by year: *Generator Demand Savings*, *Generator Consumption Savings* and *PPA Compensation* (the compensation cost, shown as negative). A separate series shows the change in minimum bill charges when the minimum limits savings. If the generator never runs, the chart is replaced by the message "The generator supplied no energy to the load."

The raw output files include the REopt input scenario (`reopt_input_scenario.json`), REopt's results (`results.json`), the saved input files, `random_seeds.csv`, and standalone Plotly copies of the two demand charts (`Plot_NewDemand.html`, `Plot_DerServingLoadOverview.html`).

## Methodology

1. **Input checks and calendar.** The demand curve must contain exactly 8760 values. Hourly timestamps are built for the Year input; for a leap year, February 29 is kept and December 31 is dropped. Fixed hour ranges mark the start and end of each month.
2. **Tariff.**
   - CSV route (checkbox unticked): the hourly energy rate curve (8760 values) and 12 monthly demand rates are read and sent to REopt as `tou_energy_rates_per_kwh` and `monthly_demand_rates`.
   - JSON route (checkbox ticked): an hourly energy rate array is built from the weekday/weekend schedules, the rate periods and any kWh tiers (an hour that crosses a monthly kWh threshold is split between the applicable tiers). The JSON is sent to REopt as `urdb_response`. The billing report includes the first-meter fixed charge and any minimum bill. A daily charge applies to the modeled days in each month. An annual fixed charge is spread over 12 months. Any shortfall against an annual minimum is charged in December. For URDB v3 files, the report applies both `minmonthlycharge` and `annualmincharge` when present. A modern `mincharge` with a supported `minchargeunits` takes precedence, including an explicit zero.
3. **REopt run.** The REopt scenario contains the site latitude and longitude, the hourly demand as the electric load, the tariff, the entered projection length and discount rate, and a generator with:
   - existing capacity = Rated Generator Power Capacity (one unit), with new capacity fixed at 0 kW;
   - allowed to run at any time, not only during outages;
   - annual fuel in equivalent gallons = sum of hourly cubic feet × gas HHV / 3,412 Btu per kWh / 40.7 kWh per gallon
   - fuel price per equivalent gallon = price per cubic foot × 3,412 × 40.7 / gas HHV.

   For example, 1,000 ft³ at 600 Btu/ft³ supplies about 175.85 kWh of heat, or 56.62 kWh of electricity at REopt’s default 32.2% efficiency. At $0.02/ft³, burning all of it costs $20. The price affects dispatch. The utility pays the participant according to the compensation inputs.

   REopt.jl is run with a relative optimality gap of 0.0001 and the HiGHS random seed described above. The generator output is REopt's `electric_to_load_series_kw`. The model rejects solver errors, explicit nonoptimal results, and incomplete or nonfinite series. Grid and generator output must balance each hour of load. The model allows 1 W of rounding error in the hourly kW outputs. For billing and charts, the generator can supply at most its rating or the load, whichever is smaller. The grid serves the remainder.
4. **Adjusted demand.** Adjusted demand = demand - generator output, hour by hour.
5. **Energy cost.** For each month, energy cost = sum of hourly kWh x hourly $/kWh, for both the original and adjusted demand. Tiered tariffs use each curve’s own cumulative monthly kWh. Energy savings are the difference.
6. **Demand cost.**
   - CSV route: for each month, the peak hour of the original and adjusted demand is found; demand charge = peak kW x the month's $/kW.
   - JSON route: each demand period is billed once at its highest kW across the month. Any facility demand charge applies separately to the highest kW across the whole month. A tariff can set a floor for that charge with `lookbackpercent`, a fraction of the highest import in the previous `lookbackrange` months or the months marked in `lookbackmonths`. A rolling lookback wraps January to December. The reported peak and time-of-use charges still use measured hourly values.
   - Demand savings equal the difference between original and adjusted demand charges. The JSON calculation assigns that difference to the sole generator. The CSV calculation scales output at the original peak by the ratio of peak reduction to generator output at that hour, so a shift in peak hour counts only once.
7. **Costs.**
   - For each month, add the payment per kWh delivered to the load and the payment per hour of positive generation. The annual cost is the sum of those monthly payments.
   - Operational costs = ongoing $/month x 12 each year, plus the one-time amount in year 1. Startup costs are added in year 1.
8. **Savings over time.** Year-1 utility savings (original bill minus adjusted bill) are repeated unchanged for every year of the projection, as are the recurring costs.
9. **NPV and payback.** NPV subtracts startup and one-time operational costs at installation and discounts each year’s net operating savings from year end. SPP = (startup costs + one-time operational costs) / (year-1 savings - year-1 recurring costs).

## Assumptions and Limitations

- REopt pools all production into an annual budget. This assumes sufficient gas storage and ignores the timing of production, storage limits and losses. Conversion Type records the process. It does not change the heating value or the generic generator efficiency. Saved studies without a heating value use 600 Btu/ft³ on rerun.
- The bill report applies daily and monthly minimums to each billing month. For dispatch, REopt converts daily charges using 30.4375 days per month and applies the largest annualized minimum. The report uses the modeled calendar days and applies each monthly minimum separately, so dispatch and reported bills can differ.
- Savings and costs are the same every year after year 1: no load growth, rate escalation, or equipment degradation is modeled.
- `random_seeds.csv` is not cleared between runs, so it grows with one line per run.
- The model needs Julia and REopt.jl. The first run installs Julia and builds the REopt system image, which can take a long time. REopt may contact NREL web services during a run, so the server should have internet access.
- The model assumes a single generator at a single utility-level load point; there is no feeder or network model.

## Related Models

- [derUtilityCost](Models-~-derUtilityCost.md): the utility DER program cost model this model was derived from; it shares the monthly cost table, Fval demand-savings method and cash-flow charts, and models batteries, thermal storage and generators; its Member perspective gives the consumer-side DER savings with the same REopt.jl generator workflow.
- [microgridDesign](Models-~-microgridDesign.md): REopt-based sizing and dispatch of solar, wind, storage and fossil generation for a site, with full generator fuel and cost inputs.
- [storagePeakShave](Models-~-storagePeakShave.md): monthly demand-charge savings from dispatching storage against peaks.
