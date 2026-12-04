## Introduction

The forecastLoad model forecasts hourly electric load from a utility's own load and temperature history. It has two modes:

- **Backtest** (the default) compares several hourly load-forecasting methods. For each method it plots the forecast against the actual load. For the neural network, Holt and rolling regression methods it also reports the mean absolute percentage error (MAPE). It is meant for utility planners and analysts who want to see how well simple statistical methods, a support-vector-machine (SVM) peak model, a neural network and Prophet would have predicted their load. Every result is a backtest over the uploaded history: this mode does not produce a forecast for any hour after the last row of your data.
- **Peak Likelihood** forecasts the hourly load of the three days after the end of your history and estimates the likelihood that tomorrow will set the monthly peak. It is meant for utility operators deciding whether to run peak-shaving or demand-response resources tomorrow to reduce a monthly demand charge.

Peak Likelihood replaces the former forecastTool model: saved forecastTool models open as forecastLoad models in Peak Likelihood mode, with their inputs and results.

The methods and engines are:

- Backtest:
  - Holt double exponential smoothing (numpy).
  - An hour-of-week rolling linear regression on temperature (numpy).
  - A daily peak size and peak time model built from scikit-learn SVR and SVC models.
  - A dense neural network built with TensorFlow/Keras. This always runs.
  - Prophet, which runs only when you ask for it.
- Peak Likelihood: three dense neural networks built with TensorFlow/Keras, one each for 1, 2 and 3 days ahead, with the same feature code as the backtest's network. You can retrain the networks on your own history, or use the three pretrained networks stored with the model. The peak likelihood uses normal distributions from scipy. Background on the approach: <https://towardsdatascience.com/an-electric-utilitys-3-part-guide-to-peak-shaving-with-neural-networks-de5c7752d946>

## Walkthrough

### Running the example

Create a new forecastLoad model from the New Model menu. The model opens in Backtest mode, and the defaults load two example files:

- Demand and Temp Curve: `omf/static/testFiles/ERCOT_south_shortened.csv`. It has 26,280 hourly rows (three years) of load and temperature. The rows are dated from the Simulation Start Date, 2002-01-01.
- Neural Net Long-Term Curve: `omf/static/testFiles/d_Texas_17yr_TempAndLoad.csv`. It has 148,920 hourly rows of Texas load and temperature for 2002 to 2018.

Prophet is turned off by default (partitions = 0). Click Run Model. The page shows no runtime estimate. Training the neural network on the 17-year file is the slowest step.

### Running a peak likelihood forecast

1. Set **Mode** to Peak Likelihood. The form then shows the Peak Likelihood inputs in place of the backtest ones. Their defaults are the former forecastTool example:
   - **Historical Curve:** `omf/static/testFiles/Texas_1pm.csv`, hourly Texas load and temperature from 26 June 2010 to 13:00 on 19 December 2018.
   - **Weather Forecast:** `omf/static/testFiles/72hr_TexasTemp.csv`, which holds 72 hourly temperatures.
   - **New Model?:** False, so the three pretrained networks are used. They are `omf/static/testFiles/one_day_model.h5`, `two_day_model.h5` and `three_day_model.h5`.
2. Click Run Model. The incomplete last day (19 December) is dropped, so the example forecasts 19, 20 and 21 December 2018. A run with the stored networks takes about a minute. Training new networks (New Model? = True) takes longer.

### Inputs

**Mode**

| Input | Default | Options | Description |
|---|---|---|---|
| Mode (`mode`) | Backtest (`backtest`) | Backtest (`backtest`), Peak Likelihood (`peakLikelihood`) | The forecast to run. The form shows only the chosen mode's inputs; the other mode's inputs keep their values. |

**Simulation Specs** (Backtest)

| Input | Default | Units | Description |
|---|---|---|---|
| Demand and Temp Curve (.csv file) (stored as `input_demandTemp.csv`, named in `demandTempDataFileName`; name shown in `fileName`) | `ERCOT_south_shortened.csv` | kW, °C | Hourly load and temperature history for the Holt, rolling regression, daily peak and Prophet methods. See [Input file formats](#input-file-formats). |
| Neural Net Long-Term Curve (.csv file) (stored as `input_nn.csv`, named in `nnDataFileName`; name shown in `nnFileName`) | `d_Texas_17yr_TempAndLoad.csv` | kW, temperature | Separate multi-year history used only by the neural network. It needs at least 26,280 rows. |
| Number of partitions for Prophet training (`prophet`) | 0 | integer, 0 to 24 | A value of 0 or 1 skips Prophet. A value N greater than 1 splits the demand file into N equal blocks and forecasts blocks 2 through N with Prophet cross-validation. The help text on the page says this is "the number of hours ahead". That text does not match what the code does. |
| Simulation Start Date (YYYY-MM-DD) (`simStartDate`) | 2002-01-01 | date | The date and time of the first row of the Demand and Temp Curve, starting at midnight. Each later row is one hour later. All chart x-axes start at this date. |
| ML Specifications (.json file, optional) (stored as `input_katSpec.json`, named in `katSpecDataFileName`; name shown in `katSpecFileName`) | none | JSON | Optional hyper-parameters for the daily peak SVM models. See [Input file formats](#input-file-formats). |

**Exponential Forecast Specs** (Backtest)

| Input | Default | Units | Description |
|---|---|---|---|
| Alpha (`alpha`) | 0.95 | 0 to 1 | Holt level smoothing factor. |
| Beta (`beta`) | 0.05 | 0 to 1 | Holt trend smoothing factor. |

**Rolling Forecast Specs** (Backtest)

| Input | Default | Units | Description |
|---|---|---|---|
| Lower Bound (`lowBound`) | 0.95 | multiplier | Forecast floor. It equals Lower Bound × the lowest of the past loads used in the regression. |
| Upper Bound (`upBound`) | 1.05 | multiplier | Forecast ceiling. It equals Upper Bound × the highest of those past loads. |
| Rolling Window (number of weeks) (`rollingWindow`) | 4 | weeks | Not used. The rolling forecast always uses 5 weeks. See [Assumptions and Limitations](#assumptions-and-limitations). |

**Peak Likelihood Specs**

| Input | Default | Units | Description |
|---|---|---|---|
| Historical Curve (.csv file) (stored as `input_histCurve.csv`, named in `histCurveDataFileName`; name shown in `histFileName`) | `Texas_1pm.csv` | kW, temperature | Hourly load and temperature history, at least 26,280 rows (three years). The forecast starts on the day after its last complete day. |
| Weather Forecast (.csv file) (stored as `input_tempCurve.csv`, named in `tempCurveDataFileName`; name shown in `tempFileName`) | `72hr_TexasTemp.csv` | same unit as `tempc` | Hourly temperature forecast for the 72 hours after the last complete day of history. |
| Epochs (`epochs`) | 20 | training passes | Number of training epochs for each network. Used only when New Model? is True. |
| New Model? (`newModel`) | False | True / False | True trains three new networks on the Historical Curve and saves them over the stored networks. False uses the stored networks. |
| One-day model upload (stored as `input_one_day_model.h5`, named in `one_day_modelDataFileName`; name shown in `one_day_model_filename`) | `one_day_model.h5` | Keras .h5 | Network for tomorrow. |
| Two-day model upload (stored as `input_two_day_model.h5`, named in `two_day_modelDataFileName`; name shown in `two_day_model_filename`) | `two_day_model.h5` | Keras .h5 | Network for day 2. |
| Three-day model upload (stored as `input_three_day_model.h5`, named in `three_day_modelDataFileName`; name shown in `three_day_model_filename`) | `three_day_model.h5` | Keras .h5 | Network for day 3. |

Models saved before the two modes were merged have no inputs for the other mode. When such a model opens, the other mode's settings show the defaults above, but its file inputs are empty, because the default files are not in the model. Choose those files before you run it in the other mode, or the run stops with "Neural Net CSV file is incorrect format." (Backtest) or "Load CSV file is incorrect format." (Peak Likelihood). With New Model? = True, Peak Likelihood needs no network files.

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

#### Neural Net Long-Term Curve and Historical Curve

The backtest's Neural Net Long-Term Curve and the Peak Likelihood mode's Historical Curve have the same format.

- A CSV file with a header row. It must include these columns, with names spelled exactly as shown (case matters):
  - `load`: hourly load in kW.
  - `tempc`: hourly temperature, in the same unit as the Weather Forecast. The example data are in degrees Celsius.
  - `year`, `month`, `day`, `hour`: integers, with `hour` from 0 to 23.
- Column order does not matter.
- At least 26,280 rows (three years) of consecutive hours. The rows should start at hour 0 of a day.
- In the Historical Curve, days that do not have exactly 24 rows are dropped. The forecast starts on the day after the last complete day, so end the file at 23:00 of the day before the day you want to forecast.
- Example from `omf/static/testFiles/d_Texas_17yr_TempAndLoad.csv`:

```csv
load,tempc,year,day,hour,month
10336.304899346236,1.7,2002,1,0,1
10178.052738120132,1.7,2002,1,1,1
10100.887710186462,1.1,2002,1,2,1
...
```

If the file cannot be read, has fewer than 26,280 rows or lacks the `year`, `month`, `day` or `hour` column, the run stops with "Neural Net CSV file is incorrect format." (Backtest) or "Load CSV file is incorrect format." (Peak Likelihood). A missing `load` or `tempc` column also stops the run, with a less specific error.

#### Weather Forecast

- A file with no header and one temperature per line, exactly 72 numeric lines.
- Lines 1 to 24 are hours 0 to 23 of tomorrow, lines 25 to 48 are day 2, and lines 49 to 72 are day 3.
- If the file does not have exactly 72 numbers, the run stops with "The Weather Forecast file needs 72 hourly temperatures, one number per line."
- Example from `omf/static/testFiles/72hr_TexasTemp.csv`:

```csv
5
5
5
5
...
```

#### Network files

The three model uploads are Keras networks saved in HDF5 format (.h5), about 10 MB each for the defaults. A Peak Likelihood run with New Model? = True saves its new networks as `input_one_day_model.h5`, `input_two_day_model.h5` and `input_three_day_model.h5`, which can be downloaded from the raw files list and uploaded to another model. A network must take the 24-hour, 53-feature windows described in [Methodology](#methodology) and return 24 hourly loads.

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

Each mode shows its own results. Both end with **Raw input and output files**, links to the files in the model folder. A new model's folder holds the default input files of both modes, so that either mode runs without uploads.

#### Backtest

All charts are zoomable line charts (click and drag across the chart to zoom in on a time range) of hourly load in kW. The x-axis starts at the Simulation Start Date. Blue is the forecast and red is the actual load.

1. **Neural Network Forecast.** The neural network's prediction and the actual load for the last 8,760 rows of the Neural Net Long-Term Curve, which form the test year. The MAPE shown is the test-year MAPE. The x-axis dates come from the Simulation Start Date, not from the neural-net file. With the defaults, the 2018 test year is labeled as starting on 2002-01-01.
2. **Doubly Exponentially Smoothed Forecast Plot.** The Holt forecast and the actual load for the whole Demand and Temp Curve, with MAPE. The first 48 hours have no forecast.
3. **Hourly Day-of-Week Rolling Forecast.** The rolling regression forecast and the actual load, with MAPE. The first 840 hours (5 weeks) have no forecast.
4. **Daily Peak Demand Forecasted Plot.** The actual hourly load as a red line, and one blue dot per day at the predicted peak time and peak size. This chart shows no MAPE. See [Assumptions and Limitations](#assumptions-and-limitations) for how the dots are placed.
5. **Prophet Forecasted Plot.** Shown only when partitions is greater than 1. The Prophet forecast (`yhat`) and the actual load. The first block has no forecast. This chart shows no MAPE.
6. **Raw input and output files.** These include `input_demandTemp.csv`, `input_nn.csv` (the neural-net file), `input_katSpec.json` (when given), `indata.csv` and `train_data.csv` (daily peak model data), `prophetin.csv` and `prophetout.csv` (when Prophet runs), `allInputData.json` and `allOutputData.json`.

#### Peak Likelihood

The page first shows the banner "Showing predictions starting <weekday, month day, year>", which gives tomorrow's date.

![Load forecast chart](images/forecastLoad_LoadForecast.png)

*Example load forecast chart. The screenshot comes from an earlier version and earlier data, so the banner wording and the years shown differ from the current defaults.*

**Load forecast.** A zoomable chart of hourly load (kW) for tomorrow's month, starting on the 1st:

- Light grey lines: the same month in each earlier year of history, overlaid on the current month's dates.
- Black line: the current month's actual load up to the end of the history.
- Blue line: the forecast for tomorrow and days 2 and 3.
- Shaded band around the forecast: a fixed band of about ±2% in the first hour that widens to about ±10% by hour 72 (largest, about ±11%, near hour 65). The band is a hard-coded list of percentages and is not computed from the model's errors.

![Peak forecast chart](images/forecastLoad_PeakForecast.png)

*Example peak forecast chart and summary text.*

**Peak forecast.** A column chart (kW) with error bars and five categories:

1. **historical distribution:** the median of daily peaks in this month in earlier years. The error bar runs from the minimum to the maximum of those peaks.
2. **highest peak this month:** the highest hourly load so far this month, excluding tomorrow. It has no error bar. When tomorrow is the 1st of a month there is no earlier load that month; the value is then −999999 (the placeholder load described in [Methodology](#methodology)), so no bar is visible because the axis starts at 0.
3. **tomorrow's predicted peak:** the maximum of tomorrow's 24 forecast values. The error bar is ± the one-day network's test MAPE, as a percentage of the peak.
4. **2-day predicted peak:** the same, for day 2.
5. **3-day predicted peak:** the same, for day 3.

**Likelihood text.** "<p>% likelihood that tomorrow is a local peak". This is the estimated probability that tomorrow's peak exceeds the highest peak so far this month and also exceeds the day-2 and day-3 peaks (see [Methodology](#methodology)).

**Comparison text.** "Tomorrow's peak is higher than <q>% of all other historical loads for this month." Here q is the percentage of daily peaks in the same month of earlier years that are below tomorrow's predicted peak.

**Forecast Dispatch Accuracy and Effectiveness.** A table with rows Train and Test and columns Load, Peak, 2-Day Peak and 3-Day Peak.

- Every value is a MAPE in percent, so lower is better.
- Load and Peak both show the one-day network's error and are always equal.
- 2-Day Peak and 3-Day Peak show the 2-day and 3-day networks' errors over all 24 forecast hours.

**Note.** A link to [storagePeakShave](Models-~-storagePeakShave.md). Clicking it creates a new storagePeakShave model named `fromForecastLoad` with that model's default inputs. No data are carried over from this model.

**Raw input and output files.** These include `input_histCurve.csv`, `input_tempCurve.csv`, `input_one_day_model.h5`, `input_two_day_model.h5`, `input_three_day_model.h5`, `allInputData.json` and `allOutputData.json`.

## Methodology

Code is in `omf/models/forecastLoad.py` and `omf/forecast.py`.

### Backtest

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

### Peak Likelihood

The steps are in `_peakLikelihood`, with `add_day`, `makeUsefulDf`, `train_neural_net` and `neural_net_next_day` from `omf/forecast.py`.

1. **Prepare history.** Each row's timestamp is built from `year`, `month`, `day` and `hour`. The rows are sorted, and days without exactly 24 rows are dropped.
2. **Append forecast days.** The next day's 24 forecast temperatures are added as new rows. Their load is set to a placeholder value of −999999. Day 2 and day 3 are appended the same way, in turn.
3. **Build features.** For each hour the model builds 53 features:
   - the load 24, 48 or 72 hours earlier (for the 1-, 2- and 3-day networks)
   - the year
   - one-hot hour of day (24), day of week (7) and month (12)
   - flags for six NERC holidays: New Year's, Memorial, Independence, Labor, Thanksgiving and Christmas
   - temperature and temperature squared

   Load, year and temperature are z-scored. The placeholder rows are included when load is z-scored. Random Gaussian noise is added to temperature before scaling, with σ = 2.5 for day 1, 5 for day 2 and 15 for day 3. The features are arranged as sliding 24-hour windows, so each sample is 24 hours × 53 features and the target is the matching 24 hourly loads.
4. **Network.** Five dense ReLU layers, each 53 wide, then Flatten, a dense layer of 636 units and a 24-value output. Training uses the Nadam optimizer (learning rate 0.002), MAPE loss and the number of epochs set on the page, with no early stopping.
5. **Train and test split.** After the forecast windows are removed, the last 8,760 windows are the test set and all earlier windows are the training set. When New Model? is True the network is trained on the training set and saved over the stored network. When False, the stored network is used without retraining. In both cases the train and test MAPE come from Keras `evaluate` on the current history.
6. **Forecast.** The prediction for the last window is the forecast for that day.
7. **Peak likelihood.** Each predicted peak is treated as normally distributed, with σ = peak × test MAPE / 100. The model computes:

   likelihood = 100 × P(tomorrow > highest peak so far this month) × P(tomorrow > day-2 peak) × P(tomorrow > day-3 peak)

   - The first factor uses the normal distribution of tomorrow's peak.
   - The other two use the distribution of the difference between two peaks.
   - The three factors are multiplied as if they were independent.

After every run, New Model? is saved back as False, but as a list, which the page shows as True (see [Assumptions and Limitations](#assumptions-and-limitations)).

## Assumptions and Limitations

### Both modes

- **Required packages.** TensorFlow is required on every run, because both modes run neural networks. Prophet is required when the backtest's partitions is greater than 1. Both are in OMF's optional `ml` dependencies.
- **`dates` column.** A `dates` column in the Neural Net Long-Term Curve or the Historical Curve is not supported and causes the run to fail, even when `year`, `month`, `day` and `hour` are also present.
- **Holiday dates.** Floating holidays (Memorial Day, Labor Day, Thanksgiving) and observed holidays are taken from a fixed table, `omf/static/testFiles/holidays.pickle`. Floating holidays are listed for 1990 to 2024 and observed dates for 1992 to 2023. Holidays outside that table are not flagged.
- **Random variation.** Results change from run to run, even with stored networks, because random noise is added to temperature. Backtest neural-net and cross-validated SVM results also change because training is random.
- **Model size.** A new model holds the default files of both modes, about 39 MB, most of it the three default networks.
- **Saved forecastTool models.** A saved forecastTool model keeps its inputs and results. Running it again from its page saves it as a forecastLoad model in Peak Likelihood mode; its saved history, weather forecast and networks become the stored files above, and the run gives the results forecastTool gave. Its Historical Curve name shows `Texas_tiny.csv` when it was made from the defaults, but its data are from `Texas_1pm.csv`.
- **Automated test.** The model's test runs both modes, but OMF's automated test run skips it because the test machines do not install TensorFlow.

### Backtest

- **Backtests only.** Results are backtests. No forecast is produced past the last uploaded hour.
- **Demand file timing.** The demand file has no timestamps. It must be contiguous hourly data starting at midnight on the Simulation Start Date. A load of 0, or a blank cell (read as 0), breaks the MAPE calculation.
- **Rolling Window ignored.** The Rolling Window (number of weeks) input has no effect. The rolling regression always uses 5 weeks.
- **Prophet help text.** The on-page help for the Prophet partitions input describes it as hours ahead. The code treats it as a number of cross-validation blocks.
- **Neural Network chart dates.** The chart takes its x-axis dates from the Simulation Start Date, not from the neural-net file, so the dates shown are wrong when the two files cover different periods.
- **Daily peak dots.** On the Daily Peak Demand chart, predicted-peak dots are drawn 1 hour earlier than the predicted hour. Each dot's height is the predicted peak for the following day, so the predicted peak sizes appear one day early. The predicted peak times are on the correct day.
- **`peakTimeRegressor` with grid search.** When the ML Specifications file contains any list value (grid search), every value under the `peakTimeRegressor` key must also be a list. A single value there causes an error.

### Peak Likelihood

- **History length.** At least three years of hourly history are needed.
- **Month end.** When day 2 or day 3 falls in the next month, that is when tomorrow is one of the last two days of a month, the run fails with the error "'DataFrame' object has no attribute 'dates'".
- **Fixed uncertainty band.** The shaded band on the Load forecast chart is a fixed set of percentages, not an estimate from your data.
- **One-hour offset.** The network's 24-hour window for the forecast starts at 23:00 of the last history day. The 24 values plotted as tomorrow's 00:00 to 23:00 therefore correspond to 23:00 of the previous day through 22:00 of tomorrow.
- **Load and Peak columns.** The Load and Peak columns of the accuracy table always show the same values. All table values are errors (MAPE), not accuracies.
- **New Model? after a run.** After a run, New Model? is saved as a list rather than a plain value. When the model page is reopened, New Model? shows True, so the next run retrains the networks unless you set it back to False.

## Related Models

- [storagePeakShave](Models-~-storagePeakShave.md): dispatches storage for peak shaving. Its prediction dispatch strategy uses the same neural-network forecast library.
- [demandResponse](Models-~-demandResponse.md): values demand response programs; the Peak Likelihood forecast can help choose event days.
- [anomalyDetector](Models-~-anomalyDetector.md): uses the same daily peak SVM model and Prophet to flag unusual load, and accepts the same two-column load and temperature CSV.
- [weatherPull](Models-~-weatherPull.md): downloads historical weather data that can be used to build the temperature columns.
