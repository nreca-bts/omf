## Introduction

The demandResponse model estimates how residential customers' hourly electricity use would change under a price-based demand response program, and what that change means financially for the utility. It takes one year of hourly demand and the design of a program, and reports the load before and after the program, a first-year comparison of sales and costs, and a 25-year cash flow with net present value (NPV), payback and benefit/cost ratio.

Three program types are available: Critical Peak Pricing (CPP), Peak Time Rebate (PTR) and hourly Time of Use pricing (TOU). The load response is computed with the Brattle Group's [PRISM](https://brattlefiles.blob.core.windows.net/files/5645_prism_simulating_the_impact_of_demand_charges_in_the_absence_of_empirical_data.pdf) price-elasticity model, implemented in Python from a PNNL spreadsheet. The model runs in a few seconds and uses no external services.

## Walkthrough

### Running the example

Create a new demandResponse model from the New Model menu on the OMF home page. The defaults model a Critical Peak Pricing program that runs from February through April, with a peak period from hour 6 through hour 9 and 10 critical peak days, applied to the example demand file `omf/static/testFiles/FrankScadaValidCSV_Copy.csv` (one year of hourly demand, about 800 to 6,750 kW). A copy of this file is placed in the model's folder when the model is created. Click Run Model.

A second example demand file is available at [demandExampleWinterPeak.csv](images/demandExampleWinterPeak.csv).

### Inputs

**Base Case**

| Input | Default | Units | Description |
|---|---|---|---|
| Demand Charge Cost ($/kW) (`demandCharge`) | 10 | $/kW per month | Demand charge applied to each month's peak. Whole numbers only. |
| Retail Energy Cost ($/kWh) (`retailCost`) | 0.1 | $/kWh | Flat retail rate residential customers pay before the program. |
| Wholesale Energy Cost($/kWh) (`WholesaleEnergyCost`) | 0.07 | $/kWh | Cost of energy bought by the utility. |
| Annual Load Growth (%) (`ScalingAnnual`) | 102 | percent of the previous year | Despite the label, this is 100 plus the growth rate: 102 means benefits grow 2% per year, 100 means no growth. Entering 2 would shrink benefits to 2% of the previous year's value each year. |
| Discount Rate (%) (`DiscountRate`) | 3 | % | Discount rate for the NPV. |
| Demand Curve (.csv file) (`demandCurveDataFile`; name shown in `demandCurveUserDisplayName`, stored file name in `demandCurveDataFileName`) | `FrankScadaValidCSV_Copy.csv` | kW | One year of hourly demand. See the file format below and the upload note under Limitations. |

**Demand Response Program Variables**

| Input | Default | Units | Description |
|---|---|---|---|
| Program Type (`rateStruct`) | Critical Peak Pricing (CPP) (`2tierCPP`) | - | Peak Time Rebate (PTR) (`PTR`), Critical Peak Pricing (CPP) (`2tierCPP`) or Time of Use Hourly Pricing (TOU) (`24hourly`). |
| Program Startup Cost ($) (`DrPurchInstallCost`) | 100000 | $ | One-time cost in the first program year. |
| Annual DR operation Cost ($/year) (`AnnualDROperationCost`) | 1000 | $ per year | Operation and maintenance cost each year. |
| Load Managed by the Program (%) (`LoadunderManagement`) | 100 | % | Share of the demand that responds to the program. The rest is left unchanged. |
| CPP Critical Peak Rate ($) (`rateCPP`) | 1.80 | $/kWh | Peak-period price on critical peak days (CPP only). |
| Number of CPP Days (`numCPPDays`) | 10 | days | Number of event days in the season (CPP and PTR). Whole number, at least 1, and no more than the number of days in the season. |
| CPP Non-Critical Peak Rate ($) (`PeakRate`) | 0.20 | $/kWh | Peak-period price on other days of the season (CPP and PTR). Also used for program revenue for all program types. |
| CPP Off-Peak Rate ($) (`OffPeakRate`) | 0.083 | $/kWh | Off-peak price in the season (CPP and PTR). Also used for program revenue for all program types. |
| PTR Rate ($) (`ratePTR`) | 2.65 | $/kWh | Rebate per kWh during the peak period of event days (PTR only). Entered as a positive number. |
| Daily Price Elasticity of Demand (`DailyPriceElasticity`) | -0.02302 | - | How total daily use changes with the average daily price. |
| Substitution Price Elasticity of Demand (`SubstitutionPriceElasticity`) | -0.09522 | - | How use shifts between peak and off-peak periods with the ratio of their prices. |
| Starting Month (`startMonth`) | 2 | month, 1 to 12 | First month of the program season (from day 1). |
| Ending Month (`stopMonth`) | 4 | month, 1 to 12 | Last month of the program season (through its last day). |
| Starting Peak Hour (`startHour`) | 6 | hour, 0 to 23 | First hour of the daily peak period. Use 1 or later (see Limitations). |
| Ending Peak Hour (`stopHour`) | 9 | hour, 0 to 23 | Last hour of the daily peak period, inclusive. With the defaults, the peak period is hours 6, 7, 8 and 9. |
| TOU 24 Hourly Rates ($ CSV) (`rate24hourly`) | 0.074, 0.041, 0.020, 0.035, 0.100, 0.230, 0.391, 0.550, 0.688, 0.788, 0.859, 0.904, 0.941, 0.962, 0.980, 1.000, 0.999, 0.948, 0.904, 0.880, 0.772, 0.552, 0.341, 0.169 | $/kWh | 24 comma-separated prices, one for each hour of the day starting at hour 0 (TOU only). |

Enter months, hours and the number of CPP days as whole numbers.

Which prices drive the customer response:

- CPP: on event days, CPP Critical Peak Rate in the peak period and CPP Off-Peak Rate otherwise; on other season days, CPP Non-Critical Peak Rate in the peak period and CPP Off-Peak Rate otherwise.
- PTR: the same as CPP, except that the event-day peak price is the Retail Energy Cost plus the PTR Rate (the value to the customer of reducing use in that period).
- TOU: each hour's price from TOU 24 Hourly Rates, compared with the Retail Energy Cost. The peak hours and CPP inputs do not affect the response.

### Input file formats

**Demand Curve.** A CSV with no header and exactly 8760 rows (only the first column is read): hourly demand in kW for one 365-day year, starting at midnight on January 1. Decimal values are accepted. If the file does not have 8760 rows, the run stops with a "CSV file is incorrect format" error. Example from `omf/static/testFiles/FrankScadaValidCSV_Copy.csv`:

```csv
2409.12
2409.12
2397.6
...
```

### Outputs

**Demand Before and After Program.** Hourly line chart in kW: Historical (red) is the input demand, After Program (purple) is the demand with the program, and Difference (light gray) is Historical minus After Program (positive when the program lowers load). A dashed line marks the largest hourly reduction ("Max Difference"). Drag across the chart to zoom in.

**First Year Financial Impact.** A table with two rows, Base Case (without the program) and Demand Response Case (with it), and these columns:

- Annual Demand (kWh): sum of the hourly demand.
- Energy Sales ($): Base Case is annual kWh × Retail Energy Cost. Demand Response Case is each hour's modified demand × the program price for that hour (see Methodology, step 5).
- Energy Cost ($): annual kWh × Wholesale Energy Cost.
- Peak Demand Cost ($): Demand Charge Cost × the sum of the 12 monthly peaks.
- DR Program Cost ($): 0 for the Base Case; the Program Startup Cost for the Demand Response Case.

**Program Lifetime Cash Flow.** Columns for each of the 25 program years (the x-axis shows them as years 0 to 24): Op. and Maint. Costs (negative), Purchase Costs (the startup cost, negative, in the first year), Energy Sale Change Benefit and Peak Demand Reduction Benefit, with a Cumulative line for the running total of net benefit. The caption gives the NPV, the Payback in years and the Benefit/Cost ratio.

Below the outputs, the raw input and output files can be downloaded.

## Methodology

1. **Season and peak period.** The program season runs from day 1 of the Starting Month through the last day of the Ending Month (a 365-day year). The season may wrap past December (for example, November to February). The daily peak period runs from the Starting Peak Hour through the Ending Peak Hour, inclusive. Hours outside the season are not changed.
2. **Event days (CPP and PTR).** The model picks the Number of CPP Days as the in-season days that contain the highest hourly demands of the year (perfect foresight).
3. **PRISM response.** For each group of hours (peak and off-peak on event days; peak and off-peak on other season days; or, for TOU, each hour of the day), the model computes the old average kWh per hour from the demand curve. Then:
   - ln(new peak/off-peak usage ratio) = ln(old ratio) + Substitution Elasticity × ln(peak price / off-peak price).
   - New daily usage = old daily usage × (new load-weighted average price / Retail Energy Cost) ^ Daily Elasticity.
   - New peak and off-peak usage are split from the new daily usage using the new ratio. The percentage change in each group is applied to every in-season hour in that group.
   The same elasticities are used on event and non-event days.
4. **Participation.** Modified demand = PRISM demand × Load Managed share + original demand × (1 - Load Managed share).
5. **First-year table.** Monthly peaks are taken from fixed hour ranges. The Demand Response Case energy sales use a daily price pattern of CPP Off-Peak Rate outside and CPP Non-Critical Peak Rate inside the peak hours, applied to every day of the year, for all program types.
6. **Lifetime cash flow (25 years).**
   - Energy Sale Change Benefit in year y = (sum of original hourly demand × the step 5 program price - annual kWh × Retail Energy Cost) × (Annual Load Growth / 100) ^ (y - 1).
   - Peak Demand Reduction Benefit in year y = (Base Case Peak Demand Cost - Demand Response Case Peak Demand Cost) × (Annual Load Growth / 100) ^ (y - 1).
   - Costs: Program Startup Cost in year 1 and Annual DR operation Cost every year.
   - NPV = `numpy_financial.npv` of the yearly net benefits at the Discount Rate, with the first program year undiscounted.
   - Payback = Program Startup Cost / (total 25-year benefits / 25).
   - Benefit/Cost = total 25-year benefits / (Program Startup Cost + total 25-year operation cost), undiscounted.

The analysis life is fixed at 25 years and is not an input on the form.

## Assumptions and Limitations

- PRISM represents residential customers. Commercial and industrial loads usually respond differently. If the demand data includes C&I load, you can approximately exclude it by lowering "Load Managed by the Program" by the share of load it represents; the better approach, when metering data allows, is to use residential demand only.
- Direct load control is not available in this model, although the code contains an unused function for it. See [vbatDispatch](Models-~-vbatDispatch.md) for direct load control of thermostatic loads.
- Uploaded demand files are not currently sent to the server: the input form is not submitted as a file upload, so choosing a new file changes the displayed file name but the model runs on the demand file already stored in the model folder (the default example file for a new model). Check the "Historical" series in the output chart to confirm which data was used.
- Program revenue (Demand Response Case Energy Sales and the Energy Sale Change Benefit) always uses the CPP Non-Critical Peak Rate and CPP Off-Peak Rate on every day of the year. It ignores the program type, the CPP Critical Peak Rate, PTR rebate payments, the TOU hourly rates and the season.
- The Energy Sale Change Benefit is computed from the original demand, not the modified demand, and the wholesale energy cost savings shown in the first-year table are not included in the lifetime benefits. The payback period does not include operation costs, and the benefit/cost ratio is not discounted.
- The monthly peaks used for demand charges come from fixed hour ranges with errors: November uses October's hours, December's range covers both November and December, and the first hour of each month after January is skipped.
- A Starting Peak Hour of 0 leaves the peak hours out of the daily revenue price pattern, so the pattern has 23 minus the Ending Peak Hour prices instead of 24 (14 with an Ending Peak Hour of 9), all at the CPP Off-Peak Rate. Revenue is then computed only for the first part of the year, with prices out of step with the demand data. The customer response itself is not affected.
- For CPP and PTR, a Number of CPP Days larger than the number of days in the season can make the run never finish, and 0 causes an error.
- When the season wraps past December, the code's count of season days and months is not calculated correctly, which affects the average-usage figures PRISM starts from. Seasons within one calendar year avoid this.
- In the TOU option, the baseline off-peak usage is divided by the number of season months twice, which changes the computed hourly response when the season is longer than one month.
- The format error message for a bad demand file links to an old wiki page; this page is the current documentation.

### Elasticity references

Example elasticity estimates collected from published studies are in [DR Elasticity Estimates.xlsx](images/DR%20Elasticity%20Estimates.xlsx). The PNNL spreadsheet that this implementation of PRISM is based on is [PRISM Model Implementation by PNNL - Basis for prismDR.xls](images/PRISM%20Model%20Implementation%20by%20PNNL%20-%20Basis%20for%20prismDR.xls).

Typical CPP program designs collected from U.S. utility tariffs around 2013 to 2015 used 12 to 18 event days per season, peak periods starting between 11 am and 2 pm and ending at 6 or 7 pm, and summer seasons from May or June through September or October. Check current tariffs before using these as inputs.

## Related Models

- [vbatDispatch](Models-~-vbatDispatch.md): direct load control of thermostatic loads (a virtual battery) to reduce monthly peaks.
- [vbatStacked](Models-~-vbatStacked.md): direct load control valued across wholesale cost, frequency regulation and upgrade deferral.
- [derUtilityCost](Models-~-derUtilityCost.md) (experimental, hidden from the New Model menu): utility-side costs and benefits of customer DER programs.
- [derConsumer](Models-~-derConsumer.md) (experimental, hidden from the New Model menu): customer bill impacts of DER programs.
- [forecastTool](Models-~-forecastTool.md): forecasts peak days, which can help choose event days in practice instead of the perfect foresight assumed here.
