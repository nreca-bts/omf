## Introduction

The solarConsumer model estimates what one residential member would pay for electricity over the life of a solar system in four cases: a base case with no solar, buying a rooftop system, a third-party power purchase agreement (PPA) or lease, and a community solar subscription. Each solar case is billed under one of three metering rules that you choose. The model is meant for co-op member services staff and for members comparing these options.

Solar output comes from PySAM PVWatts v8 (through the OMF wrapper in `omf/solvers/pysam`), run on a typical meteorological year (TMY) of hourly weather from the NSRDB GOES TMY v4 data set. The weather is downloaded from the National Laboratory of the Rockies (NLR) developer API for the latitude and longitude you enter. Bills are then calculated month by month in Python.

## Walkthrough

### Running the example

On the OMF home page, choose **solarConsumer** from the New Model menu and give the model a name. The default inputs describe a household near Denton, Texas (latitude 33.2164, longitude -97.1292) that uses 3,000 kWh every month, pays $0.11/kWh with a 2.5% yearly increase, and is billed under net energy metering. The three solar offers are a $17,500 rooftop system, a third-party PPA at $0.09/kWh rising 3.5% a year, and a community solar subscription with a $10,000 upfront cost and a $10 monthly charge. There are no file uploads; every input is typed into the form. Click **Run Model**. The run needs an internet connection to download the weather data.

### Inputs

**Solar System Parameters**

| Input | Default | Units | Description |
|---|---|---|---|
| Latitude (`latitude`) | 33.2164 | decimal degrees | Site latitude, used to download weather and run PVWatts. |
| Longitude (`longitude`) | -97.1292 | decimal degrees | Site longitude. Negative for the western hemisphere. |
| System Size (kWp-DC) (`SystemSize`) | 9 | kW DC | Intended DC rating of the rooftop array. This value is not used in the current code; see Assumptions and Limitations. |
| Projected System Life (years) (`years`) | 25 | years | Length of the analysis. Whole years up to 100; a fractional entry is truncated. |

**Financial Variables**

| Input | Default | Units | Description |
|---|---|---|---|
| Retail Energy Cost ($/kWh) (`retailCost`) | 0.11 | $/kWh | Residential retail energy rate in year 1. |
| Rate Increase (%) (`rateIncrease`) | 2.5 | %/year | Yearly escalation of the retail rate. |
| Value of Solar Monthly Rate ($) (`valueOfSolarRate`) | 0.07 | $/kWh | Credit paid per kWh of solar under the Production and Excess Energy Metering rules. Despite the label, it is a per-kWh rate. It does not escalate. |
| Metering Type (`meteringType`) | Net Energy Metering | - | Billing rule for the solar cases: Net Energy Metering (`netEnergyMetering`), Production (`production`) or Excess Energy Metering (`excessEnergyMetering`). See Methodology. |
| Renewables in G&T Fuel Mix (%) (`greenFuelMix`) | 12 | % | Share of renewable energy in the power the member buys from the grid. Used only for the renewables column of the results table. |
| Rooftop Upfront Costs ($) (`roofUpfrontCosts`) | 17,500 | $ | One-time cost of buying the rooftop system. The tooltip gives a typical range of $2.75 to $4.15 per Wdc. |
| Utility Solar Charge ($) (`utilitySolarMonthlyCharge`) | 0 | $/month | Monthly charge the utility adds to the bill of a rooftop or third-party solar member. Not applied to the community solar case. |
| 3rd Party Rate ($) (`ThirdPartyRate`) | 0.09 | $/kWh | Price the member pays the third party for each kWh the array produces. |
| 3rd Party Annual Rate Increase (%) (`ThirdPartyRateIncrease`) | 3.5 | %/year | Yearly escalation of the third-party rate. |
| Community Solar Upfront Cost ($) (`comUpfrontCosts`) | 10,000 | $ | One-time cost of the community solar subscription. |
| Community Solar Monthly Charge ($) (`comMonthlyCharge`) | 10 | $/month | Fixed monthly community solar fee. |
| Community Solar Rate ($/kWh) (`comRate`) | 0 | $/kWh | Rate used for energy in the community solar case. In the code it replaces the retail rate for the member's grid energy; see Methodology. |
| Community Solar Rate Increase (%) (`comRateIncrease`) | 0 | %/year | Yearly escalation of the community solar rate. |
| Monthly Demand (kWh CSV) (`monthlyDemand`) | 3000 for each month | kWh/month | Twelve comma-separated whole numbers, January to December, giving the member's monthly use in a typical year. The same 12 values are repeated every year. |

All percentages are entered as whole numbers (2.5 means 2.5%).

### Outputs

**Lifetime Energy Costs.** A column chart of the total dollars each case costs over the analysis period: Base Case, Community Solar, 3rd Party PPA and Rooftop Solar. Upfront costs are included. The chart's internal series name reads "Levelized Cost ($/MWh)", but the bars are total lifetime dollars.

![Lifetime Energy Costs chart](images/solarConsumer_Lifetime.jpg)

This screenshot is from an earlier version of the model; the layout is the same but values from a current run will differ.

**Cumulative Costs.** One line per case showing the running total of bills, month by month, over the analysis period. The rooftop and community lines start above zero because the upfront cost is charged in the first month. The point where a solar line crosses below the Base Case line is roughly where that option pays back. The date axis starts in January 2013 and advances 31 days per month, so its dates drift later over a long analysis (about half a year over 25 years); count months rather than reading calendar dates.

![Cumulative Costs chart](images/solarConsumer_Cumulative.jpg)

This screenshot is also from an earlier version of the model.

**Detailed Costs By Purchase Type.** A table with one row each for Base Case, Community Solar, Rooftop Solar and 3rd Party Solar:

- Purchase Cost: the upfront cost input for rooftop and community solar; 0 for the base case and the third-party case.
- Lifetime Cost: same values as the Lifetime Energy Costs chart.
- Total Saved vs. Base: Base Case lifetime cost minus this case's lifetime cost.
- Average Monthly Bill: lifetime cost divided by the number of months, so upfront costs are spread across all months.
- Energy Cost ($/kWh): lifetime cost divided by lifetime demand.
- Simple Payback (years): years until cumulative savings against the base case turn positive (see Methodology). The base case shows "None".
- Consumption From Renewables (%): the base case shows the G&T fuel-mix input; the three solar cases all show the same calculated value.

**Hourly Solar Generation.** Hourly AC output in watts for one year from PVWatts. The time axis is labeled with 2013 dates.

**Irradiance.** Hourly plane-of-array irradiance and global horizontal irradiance in W/m^2.

**Other Climate Variables.** Hourly ambient temperature, cell temperature and wind speed (m/s). The temperature series are labeled (F) but the values are degrees Celsius as reported by PVWatts.

**Raw Input and Output Files.** Links to the model's input and output files, including the downloaded weather file `output_tmy_data.csv`.

## Methodology

1. **Weather and PV output.** The model downloads hourly NSRDB GOES TMY v4 data (DNI, DHI, GHI, wind speed and air temperature) for the entered latitude and longitude and runs PySAM PVWatts v8 with these fixed settings: fixed open-rack array (array type 0), tilt 45 degrees, azimuth 180 degrees (due south), DC losses 15.53%, inverter efficiency 96%, thin-film module type, and a 10 kW DC system. Other PVWatts settings use the PySAM defaults.
2. **Monthly solar energy.** Hourly AC output is summed by calendar month and converted to kWh. Each year the monthly solar values are reduced by 0.5% (multiplied by 0.995), starting in year 2.
3. **Net energy.** For each month, net energy = monthly demand - monthly solar. It is negative in months where solar exceeds demand.
4. **Monthly bills.** Rates are fixed within a year and escalate once a year by their own increase percentages (retail by `rateIncrease`, third-party by `ThirdPartyRateIncrease`, community by `comRateIncrease`). PV is the month's solar energy in kWh and VOS is the Value of Solar rate.
   - Base case (all metering types): retail rate x demand.
   - Net Energy Metering:
     - Rooftop: retail rate x net energy + utility solar charge.
     - 3rd party: retail rate x net energy + 3rd party rate x PV + utility solar charge.
     - Community: community rate x net energy + community monthly charge.
   - Production:
     - Rooftop: retail rate x demand + utility solar charge - VOS x PV.
     - Community: community rate x demand + community monthly charge - VOS x PV.
     - 3rd party: same formula as under Net Energy Metering.
   - Excess Energy Metering:
     - In months where demand exceeds solar, the rooftop and community bills use the Production formulas.
     - In months where solar meets or exceeds demand, only the excess (PV - demand) is credited at VOS, so the rooftop bill is retail rate x demand + utility solar charge - VOS x excess, and the community bill is community rate x demand + community monthly charge - VOS x excess.
     - 3rd party: same formula as under Net Energy Metering.
   - Under Net Energy Metering a month with more solar than demand produces a negative bill (a credit at the retail rate).
5. **Upfront costs.** The rooftop and community upfront costs are added to the first month's bill.
6. **Totals.** Lifetime cost is the sum of all monthly bills. Savings, average monthly bill and $/kWh are computed from it as described under Outputs.
7. **Simple payback.** The model builds the monthly savings series (base bill - option bill) and finds the first month i (counting from 0) where cumulative savings are zero or more. Payback in years = (i + |savings in month i-1| / savings in month i) / 12. If the payback month is the first month (i = 0), the savings of the last month of the analysis are used in place of month i-1. If cumulative savings never reach zero the function returns -1, which is then divided by 12.
8. **Renewables share.** If lifetime solar energy is at least lifetime demand, the share is 100%. Otherwise it is (solar / demand) x 100 + ((demand - solar) / demand) x G&T fuel mix, using lifetime totals. The same value is reported for all three solar cases.

There is no discounting, financing, tax credit or incentive in any case, and the base case has no fixed customer charge.

## Assumptions and Limitations

- **System size is ignored.** The form posts `SystemSize`, but the PV wrapper reads `systemSize`, so every run simulates a 10 kW DC system whatever size you enter. For the same reason the Nameplate line on the Hourly Solar Generation chart is not drawn.
- **Fixed PV design.** Tilt (45 degrees), azimuth (180 degrees), losses (15.53%), fixed open-rack mounting and thin-film module type are not adjustable from the form. The rooftop, third-party and community solar cases all use the same simulated array output.
- **Community solar grid energy.** In the community solar case the Community Solar Rate replaces the retail rate for the member's grid energy (and, under Production and Excess metering, for all of the member's demand). With the default rate of 0, the community case pays nothing for grid energy, so its lifetime cost is much lower than a member would actually pay.
- **Excess Energy Metering.** In months with more solar than demand, the rooftop and community bills credit only the excess at the Value of Solar rate and give no credit for the solar that served the member's own load. This differs from the description in the Metering Type tooltip, which says production is credited at the retail rate.
- **Third-party case ignores the metering type.** The 3rd Party PPA case is always billed with the net-metering formula.
- **Value of Solar rate does not escalate**, and the community and rooftop upfront costs are not financed.
- **Monthly netting.** Solar and demand are netted by month, not by hour, so self-consumption and export within a month are not distinguished.
- **Payback display.** The payback calculation uses the previous month's savings rather than the cumulative balance (and the last month's savings when payback occurs in the first month), and it can fail with a division-by-zero error if the savings in the payback month are exactly zero. An option that never pays back shows -0.08 rather than "None".
- **Re-running a model.** After a run, the Monthly Demand field is saved as a bracketed list of decimals (for example `[3000.0, 3000.0, ...]`). That value does not pass the form's input check, so to run the model again you must retype the 12 comma-separated values.
- **Month assignment.** Hourly output is assigned to months using 2012 (leap-year) dates, so the month boundaries after February are shifted by one day.
- **Weather.** Results use a single typical meteorological year, not a specific year, and the same weather is repeated for every year of the analysis.
- **Internet required.** Each run downloads weather from the NLR developer API. If the request fails the run stops with an error that begins "nlr_get_nsrdb_data() :: API Request Failed" and gives the HTTP status code.
- **Labels.** "Value of Solar Monthly Rate ($)" and "3rd Party Rate ($)" are $/kWh rates; the climate chart's temperatures are in degrees Celsius although labeled (F).

## Related Models

- [solarCashflow](Models-~-solarCashflow.md): the utility-side view of member-owned rooftop solar, showing its effect on co-op revenue, power purchases and the bills of solar and non-solar members.
- [solarFinancial](Models-~-solarFinancial.md): detailed cash flow, NPV and payback for an owned solar system, with more PV design and financial inputs.
- [pvWatts](Models-~-pvWatts.md): runs the same PVWatts and NSRDB weather step with adjustable array settings, useful for checking the generation assumed here.
- [derUtilityCost](Models-~-derUtilityCost.md): in its Member perspective, member-side economics of batteries, generators and thermal loads using real tariffs (hidden model).
