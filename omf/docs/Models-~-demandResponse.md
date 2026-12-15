## Introduction

The demandResponse model estimates how residential customers' hourly electricity use would change under a price-based demand response program, and what that change means financially for the utility. It takes one year of hourly demand and the design of a program, and reports the load before and after the program, a first-year comparison of sales and costs, and a 25-year cash flow with net present value (NPV), payback and benefit/cost ratio.

Three program types are available: Critical Peak Pricing (CPP), Peak Time Rebate (PTR) and hourly Time of Use pricing (TOU). The load response is computed with the Brattle Group's [PRISM](https://brattlefiles.blob.core.windows.net/files/5645_prism_simulating_the_impact_of_demand_charges_in_the_absence_of_empirical_data.pdf) price-elasticity model, implemented in Python from a PNNL spreadsheet. The model runs in a few seconds and uses no external services.

## Walkthrough

### Running the example

Create a new demandResponse model from the New Model menu on the OMF home page. The defaults model a Critical Peak Pricing program that runs from February through April, with a peak period from hour 6 through hour 9 and 10 critical peak days, applied to the example demand file `omf/static/examples/scada/frank-demand-2011-hourly.csv` (one year of hourly demand, about 800 to 6,750 kW). OMF saves a copy as `input_demandCurve.csv` in the model folder. Click Run Model.

A second example demand file is available at [demandExampleWinterPeak.csv](images/demandExampleWinterPeak.csv).

### Inputs

**Base Case**

| Input | Default | Units | Description |
|---|---|---|---|
| Demand Charge Cost ($/kW) (`demandCharge`) | 10 | $/kW per month | Charge applied to each calendar month's highest hourly demand. |
| Retail Energy Cost ($/kWh) (`retailCost`) | 0.1 | $/kWh | Flat retail rate residential customers pay before the program. |
| Wholesale Energy Cost($/kWh) (`WholesaleEnergyCost`) | 0.07 | $/kWh | Cost of energy bought by the utility. |
| Annual Load Multiplier (% of prior year) (`ScalingAnnual`) | 102 | % of previous year | Enter 102 for 2% annual benefit growth or 100 for no growth. |
| Discount Rate (%) (`DiscountRate`) | 3 | % | Discount rate for the NPV. |
| Demand Curve (.csv file) (`demandCurveDataFile`; name shown in `demandCurveUserDisplayName`, stored file name in `demandCurveDataFileName`) | `frank-demand-2011-hourly.csv` | kW | One year of hourly demand. See the file format below and the upload note under Limitations. |

**Demand Response Program Variables**

| Input | Default | Units | Description |
|---|---|---|---|
| Program Type (`rateStruct`) | Critical Peak Pricing (CPP) (`2tierCPP`) | - | Peak Time Rebate (PTR) (`PTR`), Critical Peak Pricing (CPP) (`2tierCPP`) or Time of Use Hourly Pricing (TOU) (`24hourly`). |
| Program Startup Cost ($) (`DrPurchInstallCost`) | 100000 | $ | One-time cost at installation in year 0. |
| Annual DR operation Cost ($/year) (`AnnualDROperationCost`) | 1000 | $ per year | Operation and maintenance cost each year. |
| Load Managed by the Program (%) (`LoadunderManagement`) | 100 | % | Share of load participating in the program, from 0 to 100. |
| CPP Event Rate ($/kWh) (`rateCPP`) | 1.80 | $/kWh | Peak-period price on critical peak days (CPP only). |
| Event Days (`numCPPDays`) | 10 | days | Number of event days in the season (CPP and PTR). Whole number, at least 1, and no more than the number of days in the season. |
| Non-Event Peak Rate ($/kWh) (`PeakRate`) | 0.20 | $/kWh | Peak price on ordinary days of the season for CPP and PTR. |
| Off-Peak Rate ($/kWh) (`OffPeakRate`) | 0.083 | $/kWh | Off-peak price throughout the season for CPP and PTR. |
| PTR Rebate ($/kWh) (`ratePTR`) | 2.65 | $/kWh reduced | Rebate on reductions during event peaks. |
| Daily Price Elasticity of Demand (`DailyPriceElasticity`) | -0.02302 | - | How total daily use changes with the average daily price. |
| Substitution Price Elasticity of Demand (`SubstitutionPriceElasticity`) | -0.09522 | - | How use shifts between peak and off-peak periods with the ratio of their prices. |
| Starting Month (`startMonth`) | 2 | month, 1 to 12 | First month of the program season (from day 1). |
| Ending Month (`stopMonth`) | 4 | month, 1 to 12 | Last month of the program season (through its last day). |
| Starting Peak Hour (`startHour`) | 6 | hour, 0 to 23 | First hour of the daily peak period. Hour 0 is midnight. |
| Ending Peak Hour (`stopHour`) | 9 | hour, 0 to 23 | Last hour of the daily peak period, inclusive. With the defaults, the peak period is hours 6, 7, 8 and 9. |
| TOU Hourly Rates ($/kWh) (`rate24hourly`) | 0.074, 0.041, 0.020, 0.035, 0.100, 0.230, 0.391, 0.550, 0.688, 0.788, 0.859, 0.904, 0.941, 0.962, 0.980, 1.000, 0.999, 0.948, 0.904, 0.880, 0.772, 0.552, 0.341, 0.169 | $/kWh | 24 comma-separated prices, one for each hour of the day starting at hour 0 (TOU only). |

The form shows only the rates for the selected program. Retail and program energy prices must be positive. Wholesale energy cost and the PTR rebate can be zero. Enter months, hours and event days as whole numbers. The starting peak hour must be at or before the ending peak hour. Hours 0 through 23 cover the full day.

### Billing rules

The utility applies program rates only to the participating load during the season. It bills all remaining energy at the flat retail rate. At 0% participation, demand, sales and wholesale costs match the base case. Program costs still apply.

| Program | What participants pay during the season |
|---|---|
| CPP | The CPP Event Rate during event peaks, the Non-Event Peak Rate during other peaks and the off-peak rate at all other hours. |
| PTR | The flat retail rate during event peaks, less a rebate for each kWh reduced below the participant's baseline in that hour. Other hours follow the CPP schedule. |
| TOU | The scheduled price for each hour from 0 through 23. Peak periods and event days do not apply. |

For PTR, PRISM uses the flat retail rate plus the rebate as the value of reducing consumption during event peaks. A participant who reduces use from 10 to 8 kWh at the default rates owes $0.80 for energy and earns a $5.30 rebate for that hour.

### Input file formats

**Demand Curve.** Supply a headerless CSV with exactly 8,760 rows starting at midnight on January 1 of a 365-day year. The first column must contain finite, nonnegative hourly kW values. Decimals are allowed. The example file `omf/static/examples/scada/frank-demand-2011-hourly.csv` begins with these readings.

```csv
2409.12
2409.12
2397.6
...
```

### Outputs

**Demand Before and After Program** plots historical demand in red, modified demand in purple and the difference in light gray. A positive difference means the program reduced load. A dashed line marks the largest hourly reduction. Drag across the chart to zoom in.

**First Year Financial Impact** compares the Base Case and the Demand Response Case.

| Column | Calculation |
|---|---|
| Annual Demand (kWh) | Sum of hourly demand. |
| Energy Sales, Net of Rebates ($) | Revenue from metered kWh at each applicable rate, less any PTR rebates. The base case uses the flat rate throughout. |
| Energy Cost ($) | Annual kWh × wholesale energy cost. |
| Peak Demand Cost ($) | Demand charge per kW × the sum of the 12 calendar-month peaks. Every hour belongs to exactly one month. |
| Startup Cost ($) | One-time startup cost for the program and zero for the base case. |

**Program Lifetime Cash Flow** shows the upfront purchase in year 0 and annual changes in energy sales, wholesale energy costs and demand charges, less operating costs, in years 1 through 25. The line tracks cumulative net benefit. The caption reports NPV, simple payback and the benefit/cost ratio.

Download the raw files below the charts. In `allOutputData.json`, `eventHours` lists each event’s first and last hour, inclusive, with hour 0 at midnight on January 1. The `rebateCost` field gives total first-year PTR payments, already deducted from energy sales.

## Methodology

### Season and customer response

The season starts on the first day of the starting month and ends on the last day of the ending month. A November–February program covers 120 days in the 365-day demand file. CPP and PTR rank the days in that season by their highest hourly demand and select the requested number of distinct event days. Ties go to the earliest day in the input file.

PRISM applies the two elasticities separately to each day using that day's historical load. CPP and PTR use the applicable event or ordinary prices for that day.

- When both periods have load, the new ratio of average peak to off-peak use equals the original ratio times (peak price / off-peak price) raised to the substitution elasticity.
- New daily energy equals original daily energy times (new load-weighted average price / flat retail rate) raised to the daily elasticity.

The model splits the new daily energy using this ratio and applies each percentage change to the corresponding hours. Hours with zero historical demand remain at zero. For TOU, the model calculates one response to the load-weighted price across all 24 hours. It multiplies each hour’s historical use by its relative price raised to the substitution elasticity and scales those values to the new energy total. A uniform price change therefore affects total consumption through daily elasticity alone. The billing calculation uses the actual TOU price in every in-season hour.

At zero daily elasticity, each day retains its own energy total. For example, consider two days with 40 and 60 kWh of peak use, respectively, out of 100 kWh each. At twice the off-peak price and a substitution elasticity of −1, the new peak shares are 25 and 42.86 kWh. Each day's off-peak use fills the balance to 100 kWh.

Modified demand is the participating share of the PRISM load plus the nonparticipating share of the original load.

### Utility cash flow

Calculate the first-year gross benefit from the two rows of the financial table.

- Retail revenue change = program energy sales after rebates − base energy sales.
- Wholesale energy savings = base energy cost − program energy cost.
- Demand charge savings = base peak demand cost − program peak demand cost.

In operating year *y*, multiply the sum of these three amounts by `(ScalingAnnual / 100)^(y − 1)` to get gross benefit. Subtract annual operating cost to get net benefit. The form uses 25 operating years.

- **NPV** discounts each year-end net benefit to year 0 and subtracts the startup cost.
- **Simple payback** divides the startup cost by the first year's net benefit after operating cost. It is unavailable when that net benefit is zero or negative.
- **Benefit/cost ratio** divides total undiscounted gross benefits by the startup cost plus all operating costs. It is unavailable when total cost is zero.

## Assumptions and Limitations

- PRISM models residential demand. For mixed systems, use metered residential load if available or estimate the residential share with Load Managed by the Program.
- For direct load control of thermostatic loads, use [vbatDispatch](Models-~-vbatDispatch.md).
- A demand file you choose is saved in the model folder when you click Run Model. If you choose no new file, the run reuses the file already stored with the model (the default example file for a new model). See [File Inputs](Other-~-File-Inputs.md) for viewing, editing and clearing it.
- The model selects events with perfect knowledge of demand for the entire season. A forecast-based program may call events on different days.
- The analysis scales first-year benefits by a single annual factor and holds operating costs constant. It assumes the same hourly load shape, prices, participation and elasticities throughout the projection.

### Elasticity references

Example elasticity estimates collected from published studies are in [DR Elasticity Estimates.xlsx](images/DR%20Elasticity%20Estimates.xlsx). The PNNL spreadsheet that this implementation of PRISM is based on is [PRISM Model Implementation by PNNL - Basis for prismDR.xls](images/PRISM%20Model%20Implementation%20by%20PNNL%20-%20Basis%20for%20prismDR.xls).

Typical CPP program designs collected from U.S. utility tariffs around 2013 to 2015 used 12 to 18 event days per season, peak periods starting between 11 am and 2 pm and ending at 6 or 7 pm, and summer seasons from May or June through September or October. Check current tariffs before using these as inputs.

## Related Models

- [vbatDispatch](Models-~-vbatDispatch.md): direct load control of thermostatic loads (a virtual battery) to reduce monthly peaks, or valued across wholesale cost, frequency regulation and upgrade deferral in its Stacked Services mode.
- [derUtilityCost](Models-~-derUtilityCost.md) (experimental, hidden from the New Model menu): utility-side costs and benefits of customer DER programs or, in its Member perspective, their customer bill impacts.
- [forecastLoad](Models-~-forecastLoad.md): its Peak Likelihood mode forecasts peak days, which can help choose event days in practice instead of the perfect foresight assumed here.
