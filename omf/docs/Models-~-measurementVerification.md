## Measurement and verification of avoided energy use

Use **measurementVerification** to estimate how much electricity one site saved after an efficiency or load-management project. The model fits a baseline model to a year of metered use and outdoor temperature before the project. It then projects that model into the reporting period to give the use the site would have had without the project, and subtracts metered use. The methods follow [CalTRACK 2.0](https://docs.caltrack.org/en/latest/methods.html), implemented in OMF with numpy, pandas and scipy. The model reports fit statistics and savings uncertainty against ASHRAE Guideline 14.

This is a **screening M&V estimate**, not a settlement-grade M&V report. Read [Limits](#limits) before using a result.

### Run a study

1. Start with the example. `omf/static/examples/measurement-verification/retrofit-hourly-kwh.csv` is a synthetic small commercial building with a 12% reduction from 8 January 2023. `des-moines-hourly-temperature-f.csv` holds measured hourly temperatures from the Des Moines airport (ASOS station DSM), converted to Central time, for 2022 and 2023.
2. Upload your **meter data** as a CSV with one header row, then a timestamp and the kWh for each day or each hour. A daily row carries the date it covers; an hourly row carries the start of the hour in local time. Blank, `NaN`, `null` and `M` cells are missing. Readings that carry a UTC offset, such as `2023-06-01T05:00:00Z`, are converted to the chosen **time zone**. Readings closer together than an hour must be summed to hourly first.
3. Choose a **temperature source**. Upload a CSV of outdoor dry-bulb temperatures, hourly or daily, in °F or °C, or name an **ASOS station** to download hourly temperatures from the Iowa Environmental Mesonet. CalTRACK 2.4 asks for the closest station in the same climate zone. The download needs internet access. If the Mesonet cannot be reached, or sends nothing for 60 seconds, the run stops with an error that says so; upload a temperature file to run without it.
4. Enter the **baseline** and **reporting** dates. The baseline ends the day before the project started and must cover at least 365 days. The reporting period starts once the project is complete. Days between the two are left out. If the meter data end before the reporting end date, the reporting period ends on the day of the last reading and the page says so.
5. Choose the **method** and **confidence level** and run the study.

### Methods

**CalTRACK daily** works with daily meter data, or hourly data summed to days.

* Sufficiency. The baseline is the 365 days before the baseline end (CalTRACK 2.2.1.1, 3.1.3). Days without a meter reading or a temperature are missing, as are zero readings (2.2.1.3, 2.2.1.4). A day built from hourly data needs at least half its hours and is filled to 24 times the mean of the hours present (2.2.2.1, 2.2.2.3). The run stops if more than 37 baseline days are missing (2.2.1.2).
* Candidate models. Intercept only, heating degree days (HDD) only, cooling degree days (CDD) only, and HDD plus CDD (3.4.3.1). Balance points run from 30 °F to 90 °F in 3 °F steps (3.2.1, 3.2.3), with the cooling balance point no lower than the heating one (3.2.2.1). A balance point is tried only if the baseline has at least 10 days with non-zero degree days and 20 degree days in total (3.2.2.2).
* Qualification. A candidate with a negative heating or cooling slope or a negative intercept is disqualified (3.4.3.2). CalTRACK 2.0 removed the slope p-value screen, so the model does not apply one.
* Selection. The qualified candidate with the highest adjusted R² is chosen, with adjusted R² = 1 − (SS_res / (P − c − 1)) / (SS_tot / (P − 1)), P the baseline days and c the explanatory variables other than the intercept (3.4.3.3). Ties keep the simpler model.

**CalTRACK hourly** (time of week and temperature, TOWT) needs hourly meter and temperature data.

* Temperature gaps of up to six hours are filled by linear interpolation (2.2.4.1).
* Each reporting month gets its own model, fitted to the baseline with weight 1 for the same calendar month and 0.5 for the months before and after (3.7.5). The run stops if any of those three baseline months has data for 90% or fewer of its hours (2.2.1.2).
* Each hour of the week is marked occupied or unoccupied from a weighted fit on heating and cooling degree hours at 50 °F and 65 °F: an hour is occupied if that fit underpredicts more than 65% of its baseline hours (3.8).
* If reporting temperatures go more than 10% of the baseline temperature range below the baseline minimum or above its maximum, the page warns that the month models extrapolate (3.7.5.2).
* Temperature bins have endpoints at 30, 45, 55, 65, 75 and 90 °F. Bins with fewer than 20 hours are merged (3.9). The model fits 168 hour-of-week terms and the bin terms by weighted least squares, separately for occupied and unoccupied hours when both occur (3.10, 3.11).

Both methods flag duplicate readings with different values, negative readings and baseline readings (days for the daily method, hours for the hourly method) above the median plus three times the interquartile range (2.3.2.1, 2.3.5, 2.3.6). Flags appear as warnings. The run does not drop the flagged readings.

### Outputs

* The chosen model and its coefficients with standard errors, or for the hourly method each month's occupied hours, temperature bins and parameter count.
* Baseline R², CV(RMSE) and NMBE. CV(RMSE) = √(Σ(U − Û)² / (P − c)) / Ū (CalTRACK 4.3.2.2), and NMBE = Σ(U − Û) / ((P − c) Ū). For the hourly method P and c are pooled over the month models. For the daily method, least squares with an intercept makes the baseline NMBE zero, so that check confirms the arithmetic more than the model. The hourly month models are fit with weights to three months each, so their pooled NMBE is close to zero but not exactly zero.
* A chart of metered use and the baseline model, as a fit over the baseline and as the counterfactual in the reporting period, by day.
* Avoided energy use for the reporting period and by month, with the counterfactual, metered use, the savings fraction and the uncertainty band. Savings are summed over the intervals that have both a meter reading and a temperature (CalTRACK 4.1.1) and are not annualized (4.1.2).
* `output_baseline.csv` and `output_reporting.csv` with each day or hour.

### Savings uncertainty

The fractional savings uncertainty (FSU) is

FSU = t × K × CV(RMSE) × √((P / P′)(1 + 2 / P′)(1 / Q)) / F

where t is the two-sided Student t value at the chosen confidence level for P − c degrees of freedom, P the baseline days or hours, P′ = P(1 − ρ)/(1 + ρ) the effective number of baseline intervals with ρ the lag-1 autocorrelation of the baseline residuals, Q the reporting days or hours, and F the savings fraction. The ± band is FSU × avoided energy use.

* The hourly method uses ASHRAE Guideline 14-2014 Equation 4-7 (Section 4.2.11.4), with K = 1.26.
* The daily method uses CalTRACK 4.3.2.4, which replaces 1.26 with K = aM² + bM + d for M months in the reporting period, with a = −0.00024, b = 0.03535 and d = 1.00286 for daily data. M is the reporting days divided by 30.44.

The model treats a negative ρ as zero, so negative autocorrelation never narrows the band. CalTRACK gives coefficients for daily and billing data only, which is why the hourly method keeps Guideline 14's 1.26.

### Thresholds

The page marks each result as meeting or missing these thresholds.

| Check | Threshold | Source |
| --- | --- | --- |
| CV(RMSE) | below 25% | ASHRAE Guideline 14, when no uncertainty analysis is done and 12 months of reporting data are used |
| CV(RMSE) | 100% or less | CalTRACK 4.3.2.1, for portfolio use |
| NMBE | within ±0.5% | ASHRAE Guideline 14 |
| FSU at 68% confidence | below 50% | ASHRAE Guideline 14 |

Guideline 14 is not freely available, so the three Guideline 14 thresholds were checked against published summaries rather than the Guideline itself: [Lawrence Berkeley National Laboratory report LBNL-187225 (2015)](https://eta-publications.lbl.gov/sites/default/files/lbnl-187225.pdf), page 20, for CV(RMSE); an ACEEE Summer Study 2016 paper (paper 4-821, pages 4-4 and 4-5) for CV(RMSE), NMBE and FSU; and an ASHRAE Journal article, September 2017, page 19, for FSU. The summaries give the 25% CV(RMSE) limit for 12 months of reporting data. The Guideline's limits for other reporting lengths were not checked, so the page applies 25% to every reporting period. The summaries give no Guideline 14 R² threshold, and the model does not show one.

### The example

The example's true savings are known. Over the reporting period, 15 January to 31 December 2023, the hours with a meter reading total 144,400 kWh without the project and 127,072 kWh metered, so the true avoided energy use is 17,328 kWh (12.0%).

| Method | Model | CV(RMSE) | Avoided energy use | 90% band |
| --- | --- | --- | --- | --- |
| CalTRACK daily | HDD + CDD, balance points 51 °F and 69 °F | 20.3% | 17,767 kWh (12.2%) | ±4,853 kWh |
| CalTRACK hourly | TOWT, 12 month models | 9.8% | 17,972 kWh (12.4%) | ±738 kWh |

The hourly estimate is 644 kWh (3.7%) above the true value, inside its band. The daily method fills missing hours within a day before summing, so its totals cover slightly more energy than the true value above; its estimate is 439 kWh above it, well inside its wider band.

### Comparison with OpenEEmeter

The methods were checked against OpenEEmeter 2.10.11, run on the example in a separate environment. OpenEEmeter is not a dependency of OMF.

* Daily: with the same 3 °F balance-point grid, both chose the HDD + CDD model at 51 °F and 69 °F with the same coefficients to 12 significant figures, the same CV(RMSE) and the same avoided energy use, 17,767.06 kWh. OpenEEmeter's own default uses a 1 °F grid. With it, OpenEEmeter chose 52 °F and 69 °F and estimated 17,793.5 kWh.
* Hourly: with timestamps on local clock time, OpenEEmeter estimated 17,970.3 kWh over 8,380 hours, against 17,972.3 kWh over 8,381 hours here. The one-hour difference is the last hour of the reporting period, which OpenEEmeter leaves out.
* OpenEEmeter computes the residual autocorrelation across gaps in the data and scales its uncertainty band by the baseline total. This model pairs only consecutive intervals and scales the band by the reporting-period counterfactual, as CalTRACK 4.3.2.4 states, so the bands differ.

### Limits

* It estimates savings for **one site**. It does not aggregate a portfolio of sites.
* It makes **no non-routine adjustments**. Changes in occupancy, operating hours, equipment or use other than the project are counted as savings or losses.
* It models **electricity** only, and treats zero readings as missing.
* It reports savings as metered for the reporting period and does not annualize them.
* The hourly method stops when the baseline lacks hours for a reporting month (2.2.1.2). CalTRACK 3.7.5.1 and 3.7.5.2 allow a single 365-day model in place of the month models when no more than two baseline months have an NMBE above 1% (3.7.5.1), or when reporting temperatures go more than 10% of the baseline range beyond it (3.7.5.2). The model does not fit that single model. It warns when the 3.7.5.2 temperature condition holds.
* Temperature is the only explanatory variable. There are no calendar, holiday or production terms.
* The uncertainty band assumes the baseline model stays valid in the reporting period. It does not cover meter error or temperature station error.
