## Introduction

The forecastLoad model compares several hourly load-forecasting methods on a utility's own load and temperature history. For each method it plots the forecast against the actual load. For the neural network, Holt and rolling regression methods it also reports the mean absolute percentage error (MAPE). It is meant for utility planners and analysts who want to see how well simple statistical methods, a support-vector-machine (SVM) peak model, a neural network and Prophet would have predicted their load.

Every result is a backtest over the uploaded history. The model does not produce a forecast for any hour after the last row of your data. For an operational next-day forecast, see [forecastTool](Models-~-forecastTool.md).

The methods and engines are:

- Holt double exponential smoothing (numpy).
- An hour-of-week rolling linear regression on temperature (numpy).
- A daily peak size and peak time model built from scikit-learn SVR and SVC models.
- A dense neural network built with TensorFlow/Keras. This always runs.
- Prophet, which runs only when you ask for it.

## Walkthrough

### Running the example

Create a new forecastLoad model from the New Model menu. The defaults load two example files:

- Demand and Temp Curve: `omf/static/testFiles/ERCOT_south_shortened.csv`. It has 26,280 hourly rows (three years) of load and temperature. The rows are dated from the Simulation Start Date, 2002-01-01.
- Neural Net Long-Term Curve: `omf/static/testFiles/d_Texas_17yr_TempAndLoad.csv`. It has 148,920 hourly rows of Texas load and temperature for 2002 to 2018.

Prophet is turned off by default (partitions = 0). Click Run Model. The page shows no runtime estimate. Training the neural network on the 17-year file is the slowest step.

### Inputs

**Simulation Specs**

| Input | Default | Units | Description |
|---|---|---|---|
| Demand and Temp Curve (.csv file) (stored as `input_demandTemp.csv`, named in `demandTempDataFileName`; name shown in `fileName`) | `ERCOT_south_shortened.csv` | kW, °C | Hourly load and temperature history for the Holt, rolling regression, daily peak and Prophet methods. See [Input file formats](#input-file-formats). |
| Neural Net Long-Term Curve (.csv file) (stored as `input_nn.csv`, named in `nnDataFileName`; name shown in `nnFileName`) | `d_Texas_17yr_TempAndLoad.csv` | kW, temperature | Separate multi-year history used only by the neural network. It needs at least 26,280 rows. |
| Number of partitions for Prophet training (`prophet`) | 0 | integer, 0 to 24 | A value of 0 or 1 skips Prophet. A value N greater than 1 splits the demand file into N equal blocks and forecasts blocks 2 through N with Prophet cross-validation. The help text on the page says this is "the number of hours ahead". That text does not match what the code does. |
| Simulation Start Date (YYYY-MM-DD) (`simStartDate`) | 2002-01-01 | date | The date and time of the first row of the Demand and Temp Curve, starting at midnight. Each later row is one hour later. All chart x-axes start at this date. |
| ML Specifications (.json file, optional) (stored as `input_katSpec.json`, named in `katSpecDataFileName`; name shown in `katSpecFileName`) | none | JSON | Optional hyper-parameters for the daily peak SVM models. See [Input file formats](#input-file-formats). |

**Exponential Forecast Specs**

| Input | Default | Units | Description |
|---|---|---|---|
| Alpha (`alpha`) | 0.95 | 0 to 1 | Holt level smoothing factor. |
| Beta (`beta`) | 0.05 | 0 to 1 | Holt trend smoothing factor. |

**Rolling Forecast Specs**

| Input | Default | Units | Description |
|---|---|---|---|
| Lower Bound (`lowBound`) | 0.95 | multiplier | Forecast floor. It equals Lower Bound × the lowest of the past loads used in the regression. |
| Upper Bound (`upBound`) | 1.05 | multiplier | Forecast ceiling. It equals Upper Bound × the highest of those past loads. |
| Rolling Window (number of weeks) (`rollingWindow`) | 4 | weeks | Not used. The rolling forecast always uses 5 weeks. See [Assumptions and Limitations](#assumptions-and-limitations). |

### Input file formats

#### Demand and Temp Curve

- A CSV file with no header and two numeric columns:
  - load in kW
  - temperature in °C
- One row per hour, with no gaps and no timestamps. The first row is midnight on the Simulation Start Date.
- The file must have more than 840 rows (5 weeks), because the rolling regression needs 5 weeks of history. The default file has 26,280 rows.
- Example from `omf/static/testFiles/ERCOT_south_shortened.csv`:

```csv
1933.9735107776723,7.8
1907.2970221830367,7.8
1883.4668700711425,7.8
1885.671399601484,7.2
...
```

Empty cells are replaced with 0. A load of 0 makes the MAPE calculations divide by zero, so the run can stop with an error or report an infinite MAPE. Fill gaps before you upload. A file with a header row or with more or fewer than two columns causes the run to fail.

#### Neural Net Long-Term Curve

- A CSV file with a header row. It must include these columns, with names spelled exactly as shown (case matters):
  - `load`: hourly load in kW.
  - `tempc`: hourly temperature.
  - `year`, `month`, `day`, `hour`: integers, with `hour` from 0 to 23.
- Column order does not matter.
- At least 26,280 rows (three years) of consecutive hours. The rows should start at hour 0 of a day.
- Example from `omf/static/testFiles/d_Texas_17yr_TempAndLoad.csv`:

```csv
load,tempc,year,day,hour,month
10336.304899346236,1.7,2002,1,0,1
10178.052738120132,1.7,2002,1,1,1
10100.887710186462,1.1,2002,1,2,1
...
```

If the file cannot be read, has fewer than 26,280 rows or lacks the `year`, `month`, `day` or `hour` column, the run stops with "Neural Net CSV file is incorrect format." A missing `load` or `tempc` column also stops the run, with a less specific error.

#### ML Specifications

This optional JSON file sets hyper-parameters for the daily peak model's scikit-learn estimators. It can have these top-level keys:

- `peakSize` ([SVR](https://scikit-learn.org/stable/modules/generated/sklearn.svm.SVR.html)): predicts the size of the daily peak. Defaults: `C` 10000, `epsilon` 0.25, `gamma` 0.0001.
- `peakTimeClassifier` ([SVC](https://scikit-learn.org/stable/modules/generated/sklearn.svm.SVC.html)): decides whether the peak falls in the morning or the afternoon. Defaults: `C` 10, `gamma` 0.001.
- `peakTimeRegressorMorning` (SVR): predicts the hour of a morning peak. Defaults: `C` 10, `epsilon` 0.05, `gamma` 0.1.
- `peakTimeRegressorAfternoon` (SVR): predicts the hour of an afternoon peak. Defaults: `C` 10, `epsilon` 0.25, `gamma` 0.1.
- `peakTimeRegressor`: sets the same values for both the morning and the afternoon regressors.

You can leave out any key or parameter; the default is then used. If you give a list of values for any parameter, the model runs a [grid search](https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.GridSearchCV.html) over the listed values. Example:

```json
{
  "peakSize": {
    "C": [1, 10],
    "epsilon": [0.05, 0.25],
    "gamma": 0.05
  },
  "peakTimeClassifier": {
    "C": 0.5,
    "gamma": 0.3
  }
}
```

If the file is missing or is not valid JSON, the defaults are used. A top-level key other than the five above causes an error.

### Outputs

All charts are zoomable line charts (click and drag across the chart to zoom in on a time range) of hourly load in kW. The x-axis starts at the Simulation Start Date. Blue is the forecast and red is the actual load.

1. **Neural Network Forecast.** The neural network's prediction and the actual load for the last 8,760 rows of the Neural Net Long-Term Curve, which form the test year. The MAPE shown is the test-year MAPE. The x-axis dates come from the Simulation Start Date, not from the neural-net file. With the defaults, the 2018 test year is labeled as starting on 2002-01-01.
2. **Doubly Exponentially Smoothed Forecast Plot.** The Holt forecast and the actual load for the whole Demand and Temp Curve, with MAPE. The first 48 hours have no forecast.
3. **Hourly Day-of-Week Rolling Forecast.** The rolling regression forecast and the actual load, with MAPE. The first 840 hours (5 weeks) have no forecast.
4. **Daily Peak Demand Forecasted Plot.** The actual hourly load as a red line, and one blue dot per day at the predicted peak time and peak size. This chart shows no MAPE. See [Assumptions and Limitations](#assumptions-and-limitations) for how the dots are placed.
5. **Prophet Forecasted Plot.** Shown only when partitions is greater than 1. The Prophet forecast (`yhat`) and the actual load. The first block has no forecast. This chart shows no MAPE.
6. **Raw input and output files.** These include `input_demandTemp.csv`, `input_nn.csv` (the neural-net file), `input_katSpec.json` (when given), `indata.csv` and `train_data.csv` (daily peak model data), `prophetin.csv` and `prophetout.csv` (when Prophet runs), `allInputData.json` and `allOutputData.json`.

## Methodology

Code is in `omf/models/forecastLoad.py` and `omf/forecast.py`.

**MAPE.** For each method, MAPE = mean(|forecast − actual| / actual) over the hours that have a forecast. It is shown as a percentage.

**Holt double exponential smoothing** (`exponentiallySmoothedForecast`). For every hour *w* from hour 48 onward, the model smooths the load at the same hour on the previous days:

- level = α · load[w−24] + (1 − α) · S[w−24]
- trend = β · (level − S[w−24] + T[w−24]) + (1 − β) · T[w−24]
- forecast S[w] = level + trend

Here S is the previous smoothed value and T is the previous trend. Each is initialized from the two prior days. This method does not use temperature.

**Hour-of-week rolling regression** (`rollingDylanForecast`):

1. For each hour *w* from hour 840 onward, take the same hour of the week in each of the previous 5 weeks (*w* − 168, *w* − 336, … *w* − 840).
2. Fit a straight line of load against temperature to those 5 points.
3. Predict hour *w*'s load from hour *w*'s temperature.
4. Clamp the prediction between Lower Bound × the minimum and Upper Bound × the maximum of the same 5 past loads.

The method uses the actual temperature for hour *w*, not a forecast.

**Daily peak model** (`nextDayPeakKatrinaForecast`):

1. Hourly data are grouped into days. For each day the model computes:
   - weekend flags for today and tomorrow
   - mean temperature today and tomorrow
   - today's peak load
   - the hour of tomorrow's peak
2. Peak size: an SVR predicts tomorrow's peak load from today's peak load, today's mean temperature and tomorrow's mean temperature.
3. Peak time: an SVC classifies tomorrow's peak as morning (before 12:00) or afternoon. A morning SVR or an afternoon SVR then predicts the hour. These models use tomorrow's mean temperature and weekend flag.
4. All predictions are 3-fold cross-validated over the uploaded period. Each day is predicted by models trained on the other folds, not only on earlier data. The peak-time folds are shuffled.

**Neural network** (`makeUsefulDf`, `neural_net_predictions`):

- Features for each hour:
  - the load 24 hours earlier
  - the 24 hourly loads of the previous day
  - the year
  - one-hot hour of day, day of week and month
  - flags for six NERC holidays: New Year's, Memorial, Independence, Labor, Thanksgiving and Christmas
  - temperature and temperature squared
- Load, year and temperature are z-scored. Random Gaussian noise (σ = 2.5) is added to temperature before scaling.
- The network has five dense ReLU layers, each as wide as the number of features, and one output.
- Training: Nadam optimizer (learning rate 0.002), MAPE loss, 20 epochs.
- The model trains on every row except the last 8,760 and predicts the last 8,760.

**Prophet** (`prophetForecast`):

- A default Prophet model is fitted to load and timestamp only; temperature is not used.
- Prophet's `cross_validation` then runs with horizon and period both equal to the total hours ÷ N. Each later block is forecast by a model fitted on the data before it.

## Assumptions and Limitations

- **Backtests only.** Results are backtests. No forecast is produced past the last uploaded hour.
- **Required packages.** TensorFlow is required on every run, because the neural network always runs. Prophet is required when partitions is greater than 1. Both are in OMF's optional `ml` dependencies.
- **Demand file timing.** The demand file has no timestamps. It must be contiguous hourly data starting at midnight on the Simulation Start Date. A load of 0, or a blank cell (read as 0), breaks the MAPE calculation.
- **Rolling Window ignored.** The Rolling Window (number of weeks) input has no effect. The rolling regression always uses 5 weeks.
- **Prophet help text.** The on-page help for the Prophet partitions input describes it as hours ahead. The code treats it as a number of cross-validation blocks.
- **Neural Network chart dates.** The chart takes its x-axis dates from the Simulation Start Date, not from the neural-net file, so the dates shown are wrong when the two files cover different periods.
- **Daily peak dots.** On the Daily Peak Demand chart, predicted-peak dots are drawn 1 hour earlier than the predicted hour. Each dot's height is the predicted peak for the following day, so the predicted peak sizes appear one day early. The predicted peak times are on the correct day.
- **Neural-net file name.** After you upload a Neural Net Long-Term Curve, its file name appears in the Demand and Temp Curve name box, and the neural-net name box keeps the old name. The uploaded data are used correctly.
- **`dates` column.** A `dates` column in the neural-net file is not supported and causes the run to fail, even when `year`, `month`, `day` and `hour` are also present.
- **`peakTimeRegressor` with grid search.** When the ML Specifications file contains any list value (grid search), every value under the `peakTimeRegressor` key must also be a list. A single value there causes an error.
- **Holiday dates.** Floating holidays (Memorial Day, Labor Day, Thanksgiving) and observed holidays are taken from a fixed table, `omf/static/testFiles/holidays.pickle`. Floating holidays are listed for 1990 to 2024 and observed dates for 1992 to 2023. Holidays outside that table are not flagged.
- **Random variation.** Neural-net and cross-validated SVM results change from run to run, because training and temperature noise are random.
- **No automated test.** The model has no automated test.

## Related Models

- [forecastTool](Models-~-forecastTool.md): uses the same neural-network feature code and the same historical CSV format to forecast the next one to three days and estimate the chance of a new monthly peak.
- [storagePeakShave](Models-~-storagePeakShave.md): its prediction dispatch strategy uses the same neural-network forecast to dispatch storage for peak shaving.
- [anomalyDetector](Models-~-anomalyDetector.md): uses the same daily peak SVM model and Prophet to flag unusual load, and accepts the same two-column load and temperature CSV.
- [weatherPull](Models-~-weatherPull.md): downloads historical weather data that can be used to build the temperature columns.
