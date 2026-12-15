## Introduction

Choose one of three modes to compare historical forecasts, estimate near-term peaks or plan for long-term changes in electricity use.

- **Backtest** (the default) compares several hourly load-forecasting methods. For each method it plots the forecast against the actual load. For the neural network, Holt and rolling regression methods it also reports the mean absolute percentage error (MAPE). It is meant for utility planners and analysts who want to see how well simple statistical methods, a support-vector-machine (SVM) peak model, a neural network and Prophet would have predicted their load. Every result is a backtest over the uploaded history: this mode does not produce a forecast for any hour after the last row of your data.
- **Peak Likelihood** forecasts the next 72 hourly loads. It estimates the chance that tomorrow beats the recorded peak for that month and the other forecast days in the same month. It is meant for utility operators deciding whether to run peak-shaving or demand-response resources tomorrow to reduce a monthly demand charge.
- **Net Load Scenarios** compares annual demand growth, other load changes and solar generation over 1 to 50 years. It estimates how much power the utility needs at its busiest hour and how much energy flows back to the grid.

Peak Likelihood replaces the former forecastTool model: saved forecastTool models open as forecastLoad models in Peak Likelihood mode, with their inputs and results.

The methods and engines are:

- Backtest:
  - Holt double exponential smoothing (numpy).
  - An hour-of-week rolling linear regression on temperature (numpy).
  - A daily peak size and peak time model built from scikit-learn SVR and SVC models.
  - A dense neural network built with TensorFlow/Keras. This always runs.
  - Prophet, which runs only when you ask for it.
- Peak Likelihood: three dense neural networks built with TensorFlow/Keras, one each for 1, 2 and 3 days ahead, with the same feature code as the backtest's network. You can retrain the networks on your own history, or use the three pretrained networks stored with the model. The peak likelihood uses normal distributions from scipy. Background on the approach: <https://towardsdatascience.com/an-electric-utilitys-3-part-guide-to-peak-shaving-with-neural-networks-de5c7752d946>
- Net Load Scenarios uses hourly arithmetic in NumPy and requires no neural network training.

## Walkthrough

### Running the example

Create a new forecastLoad model from the New Model menu. The model opens in Backtest mode, and the defaults load two example files:

- Demand and Temp Curve: `omf/static/examples/forecasting/ercot-south-load-temperature-three-years.csv`. It has 26,280 hourly rows (three years) of load and temperature. The rows are dated from the Simulation Start Date, 2002-01-01.
- Neural Net Long-Term Curve: `omf/static/examples/forecasting/texas-hourly-load-temperature-calendar-2002-2018.csv`. It has 148,920 hourly rows of Texas load and temperature for 2002 to 2018.

Prophet is turned off by default (partitions = 0). Click Run Model. The page shows no runtime estimate. Training the neural network on the 17-year file is the slowest step.

### Running a peak likelihood forecast

1. Set **Mode** to Peak Likelihood. The form then shows the Peak Likelihood inputs in place of the backtest ones. Their defaults are the former forecastTool example:
   - **Historical Curve:** `omf/static/examples/forecasting/texas-hourly-history-1-pm-cutoff.csv`, hourly Texas load and temperature from 26 June 2010 to 13:00 on 19 December 2018.
   - **Weather Forecast:** `omf/static/examples/weather/texas-temperature-72-hour.csv`, which holds 72 hourly temperatures.
   - **New Model?:** False, so the three pretrained networks are used. They are `omf/static/examples/forecasting/load-forecast-one-day.h5`, `load-forecast-two-days.h5` and `load-forecast-three-days.h5`.
2. Click Run Model. The incomplete last day (19 December) is dropped, so the example forecasts 19, 20 and 21 December 2018. A run with the stored networks takes about a minute. Training new networks (New Model? = True) takes longer.

### Planning for long-term net load

1. Choose **Net Load Scenarios**. A new model includes an editable example with Texas demand, an illustrative solar profile and evening loads from 17:00 through 21:59. Older models need a profile upload.
2. Set the planning horizon and annual changes. The example projects 10 years with 1.5% annual demand growth, 500 kW of new PV and 200 kW of new evening demand each year. Use a negative annual load change to model efficiency savings instead.
3. Click **Run Model**. Compare growth alone with gross and net peaks. The example's year 10 gross peak is 32,310.72 kW and its net peak is 31,984.63 kW. The download below the chart gives the final year's 8,760 hourly net kW values in a single CSV column without a header.

### Inputs

**Mode**

| Input | Default | Options | Description |
|---|---|---|---|
| Mode (`mode`) | Backtest (`backtest`) | Backtest (`backtest`), Peak Likelihood (`peakLikelihood`), Net Load Scenarios (`netLoad`) | Choose a forecast. Other modes retain their inputs. |

**Simulation Specs** (Backtest)

| Input | Default | Units | Description |
|---|---|---|---|
| Demand and Temp Curve (.csv file) (stored as `input_demandTemp.csv`, named in `demandTempDataFileName`; name shown in `fileName`) | `ercot-south-load-temperature-three-years.csv` | kW, °C | Hourly load and temperature history for the Holt, rolling regression, daily peak and Prophet methods. See [Input file formats](#input-file-formats). |
| Neural Net Long-Term Curve (.csv file) (stored as `input_nn.csv`, named in `nnDataFileName`; name shown in `nnFileName`) | `texas-hourly-load-temperature-calendar-2002-2018.csv` | kW, temperature | Separate multi-year history used only by the neural network. It needs at least 26,280 rows. |
| Number of partitions for Prophet training (`prophet`) | 0 | integer, 0 to 24 | A value of 0 or 1 skips Prophet. A value N greater than 1 splits the demand file into N equal blocks and forecasts blocks 2 through N with Prophet cross-validation. The help text on the page says this is "the number of hours ahead". That text does not match what the code does. |
| Simulation Start Date (YYYY-MM-DD) (`simStartDate`) | 2002-01-01 | date | The date and time of the first row of the Demand and Temp Curve, starting at midnight. Each later row is one hour later. The Neural Network chart uses the dates in its own file. |
| ML Specifications (.json file, optional) (stored as `input_katSpec.json`, named in `katSpecDataFileName`; name shown in `katSpecFileName`) | none | JSON | Optional hyper-parameters for the daily peak SVM models. See [Input file formats](#input-file-formats). |

**Exponential Forecast Specs** (Backtest)

| Input | Default | Units | Description |
|---|---|---|---|
| Alpha (`alpha`) | 0.95 | 0 to 1 | Holt level smoothing factor. |
| Beta (`beta`) | 0.05 | 0 to 1 | Holt trend smoothing factor. |

**Rolling Forecast Specs** (Backtest)

| Input | Default | Units | Description |
|---|---|---|---|
| Lower Bound (`lowBound`) | 0.95 | multiplier | Forecast floor. The default allows the forecast to go 5% of the minimum load's magnitude below that minimum. |
| Upper Bound (`upBound`) | 1.05 | multiplier | Forecast ceiling. The default allows the forecast to go 5% of the maximum load's magnitude above that maximum. |
| Rolling Window (number of weeks) (`rollingWindow`) | 4 | weeks | Whole weeks of history for each regression. Use at least two. |

**Peak Likelihood Specs**

| Input | Default | Units | Description |
|---|---|---|---|
| Historical Curve (.csv file) (stored as `input_histCurve.csv`, named in `histCurveDataFileName`; name shown in `histFileName`) | `texas-hourly-history-1-pm-cutoff.csv` | kW, temperature | Hourly load and temperature history, at least 26,280 rows (three years). The forecast starts on the day after its last complete day. |
| Weather Forecast (.csv file) (stored as `input_tempCurve.csv`, named in `tempCurveDataFileName`; name shown in `tempFileName`) | `texas-temperature-72-hour.csv` | same unit as `tempc` | Hourly temperature forecast for the 72 hours after the last complete day of history. |
| Epochs (`epochs`) | 20 | training passes | Positive whole number of training epochs for each network. Used only when New Model? is True. |
| New Model? (`newModel`) | False | True / False | True trains three new networks on the Historical Curve and saves them over the stored networks. False uses the stored networks. |
| One-day model upload (stored as `input_one_day_model.h5`, named in `one_day_modelDataFileName`; name shown in `one_day_model_filename`) | `load-forecast-one-day.h5` | Keras .h5 | Network for tomorrow. |
| Two-day model upload (stored as `input_two_day_model.h5`, named in `two_day_modelDataFileName`; name shown in `two_day_model_filename`) | `load-forecast-two-days.h5` | Keras .h5 | Network for day 2. |
| Three-day model upload (stored as `input_three_day_model.h5`, named in `three_day_modelDataFileName`; name shown in `three_day_model_filename`) | `load-forecast-three-days.h5` | Keras .h5 | Network for day 3. |

Models saved before the two modes were merged have no inputs for the other mode. When such a model opens, the other mode's settings show the defaults above, but its file inputs are empty, because the default files are not in the model. Choose those files before you run it in the other mode, or the run stops with "Neural Net CSV file is incorrect format." (Backtest) or "Load CSV file is incorrect format." (Peak Likelihood). With New Model? = True, Peak Likelihood needs no network files.

### Input file formats

#### Net Load Scenarios

Choose **Hourly profiles** to supply one non-leap year on a fixed local clock. Use the exact header shown and 8,760 data rows. Hour 1 starts at midnight on January 1. Enter each hour once in ascending order. Use finite values and fill gaps before uploading.

```csv
hour,load_kW,pv_pu,change_pu
1,18584.343617,0,0
2,18524.141392,0,0
```

- `load_kW` is nonnegative base demand before the changes being studied.
- `pv_pu` is PV output per installed kW, from 0 to 1. A value of 0.8 produces 400 kW from 500 kW of capacity.
- `change_pu` is the fraction of the other load change active that hour, from 0 to 1. For an annual change of −100 kW, a fraction of 0.4 saves 40 kW in year 1 and 80 kW in year 2.

The example uses `texas-hourly-demand.csv` and averages each group of four quarter-hour values of `solar-proxy-year.csv` before dividing by its 25 kW maximum. Replace these illustrative shapes with local profiles for planning.

#### Demand and Temp Curve

- A CSV file with no header and two numeric columns:
  - load in kW
  - temperature in °C
- One row per hour, with no gaps and no timestamps. The first row is midnight on the Simulation Start Date.
- Include more than 168 × Rolling Window hourly rows. The default four-week window needs at least 673 rows. The default file has 26,280 rows.
- Example from `omf/static/examples/forecasting/ercot-south-load-temperature-three-years.csv`:

```csv
1933.9735107776723,7.8
1907.2970221830367,7.8
1883.4668700711425,7.8
1885.671399601484,7.2
...
```

A single empty cell in an hourly row is replaced with 0. A wholly empty row stops the run because removing it would shift every later timestamp. Hours with zero load remain in the forecasts and charts and are excluded from MAPE. Fill gaps before you upload. A file with a header row or with more or fewer than two columns causes the run to fail.

#### Neural Net Long-Term Curve and Historical Curve

The backtest's Neural Net Long-Term Curve and the Peak Likelihood mode's Historical Curve have the same format.

- A CSV file with a header row. It must include these columns, with names spelled exactly as shown (case matters):
  - `load`: hourly load in kW.
  - `tempc`: hourly temperature, in the same unit as the Weather Forecast. The example data are in degrees Celsius.
  - `year`, `month`, `day`, `hour`: integers, with `hour` from 0 to 23.
- Column order does not matter.
- At least 26,280 rows (three years) of consecutive hours. The rows should start at hour 0 of a day.
- In the Historical Curve, days without exactly one row per hour are dropped. The forecast starts on the day after the last complete day, so end the file at 23:00 of the day before the day you want to forecast.
- Example from `omf/static/examples/forecasting/texas-hourly-load-temperature-calendar-2002-2018.csv`:

```csv
load,tempc,year,day,hour,month
10336.304899346236,1.7,2002,1,0,1
10178.052738120132,1.7,2002,1,1,1
10100.887710186462,1.1,2002,1,2,1
...
```

The model checks that load and temperature are finite and each calendar field is an integer. If the file fails these checks, has fewer than 26,280 rows or lacks a required column, the run stops with "Neural Net CSV file is incorrect format." (Backtest) or "Load CSV file is incorrect format." (Peak Likelihood).

#### Weather Forecast

- A file with no header or blank rows and one temperature per line, exactly 72 finite numeric values.
- Lines 1 to 24 are hours 0 to 23 of tomorrow, lines 25 to 48 are day 2, and lines 49 to 72 are day 3.
- If the file does not have exactly 72 numbers, the run stops with "The Weather Forecast file needs 72 hourly temperatures, one number per line."
- Example from `omf/static/examples/weather/texas-temperature-72-hour.csv`:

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

Each mode ends with **Raw input and output files**, including the saved assumptions and full-precision results. New models include sample files for all three modes.

#### Net Load Scenarios

The peak chart compares each year's growth alone, gross demand including the other load changes, and net demand after PV. The first table reports the net peak time and the load change and solar output at that same hour. The second table shows annual energy in MWh. Net energy includes exports as negative quantities. The exports column shows the amount exported as a positive number.

#### Backtest

All charts are zoomable line charts (click and drag across the chart to zoom in on a time range) of hourly load in kW. The x-axis starts at the Simulation Start Date except on the Neural Network chart. Blue is the forecast and red is the actual load.

1. **Neural Network Forecast.** The model sorts the history by timestamp and rejects duplicate timestamps. It plots predictions and actual loads for the last 8,760 rows at their recorded hours and reports test-year MAPE. With the defaults the chart starts on 2018-01-01. The network looks up prior loads by calendar day and hour. If a past reading is missing, it uses the most recent earlier reading for that hour, or the first load in the file if none exists.
2. **Doubly Exponentially Smoothed Forecast Plot.** The Holt forecast and the actual load for the whole Demand and Temp Curve, with MAPE. The first 48 hours have no forecast.
3. **Hourly Day-of-Week Rolling Forecast.** The rolling regression forecast and the actual load, with MAPE. The first 168 × Rolling Window hours have no forecast (672 by default).
4. **Daily Peak Demand Forecasted Plot.** The actual hourly load as a red line, and one blue dot per day at the predicted peak time and peak size. The first day supplies the previous day's load. The dots begin on day two and use the same clock as the hourly series.
5. **Prophet Forecasted Plot.** Shown only when partitions is greater than 1. The Prophet forecast (`yhat`) and the actual load. The first block has no forecast. This chart shows no MAPE.
6. **Raw input and output files.** These include `input_demandTemp.csv`, `input_nn.csv` (the neural-net file), `input_katSpec.json` (when given), `indata.csv` and `train_data.csv` (daily peak model data), `prophetin.csv` and `prophetout.csv` (when Prophet runs), `allInputData.json` and `allOutputData.json`.

#### Peak Likelihood

The page first shows the banner "Showing predictions starting <weekday, month day, year>", which gives tomorrow's date.

![Load forecast chart](images/forecastLoad_LoadForecast.png)

*Example load forecast chart. The screenshot comes from an earlier version and earlier data, so the banner wording and the years shown differ from the current defaults.*

**Load forecast.** A zoomable chart of hourly load (kW) for tomorrow's month, starting on the 1st:

- Light grey lines: the same month in each earlier year of history, overlaid on the current month's dates.
- Black line: available readings in the current month before the forecast starts. A missing hour leaves a gap at that hour.
- Blue line: all 72 forecast hours, including days in the next month. Every day has 24 hours on this chart, even across daylight saving transitions. Missing history leaves a gap.
- Shaded band around the forecast: a fixed band of about ±2% in the first hour that widens to about ±10% by hour 72 (largest, about ±11%, near hour 65). The band is a hard-coded list of percentages and is not computed from the model's errors.

![Peak forecast chart](images/forecastLoad_PeakForecast.png)

*Example peak forecast chart and summary text.*

**Peak forecast.** A column chart (kW) with error bars and five categories:

1. **historical distribution:** the median of daily peaks in this month in earlier years. The error bar runs from the minimum to the maximum of those peaks.
2. **highest peak this month:** the highest actual load in the forecast month so far. The column is blank on the first day of the month.
3. **tomorrow's predicted peak:** the maximum of tomorrow's 24 forecast values. The error bar is ± the one-day network's test MAPE, as a percentage of the peak.
4. **2-day predicted peak:** the same, for day 2.
5. **3-day predicted peak:** the same, for day 3.

**Likelihood.** The result names the last date included in the comparison. For example, if tomorrow is December 30, the model compares its peak with the December record to date and the December 31 forecast. The January 1 forecast belongs to a new billing month and appears only in the charts and error table.

**Historical comparison.** The percentage of daily peaks in the same month of earlier years that fall below tomorrow's predicted peak.

**Mean Absolute Percentage Error (MAPE).** Each column shows one network's train and test error over the hours with nonzero measured load in each window. Lower values indicate smaller errors.

**Note.** A link to [storagePeakShave](Models-~-storagePeakShave.md). Clicking it creates a new storagePeakShave model named `fromForecastLoad` with that model's default inputs. No data are carried over from this model.

**Raw input and output files.** These include `input_histCurve.csv`, `input_tempCurve.csv`, `input_one_day_model.h5`, `input_two_day_model.h5`, `input_three_day_model.h5`, `allInputData.json` and `allOutputData.json`.

## Methodology

Code is in `omf/models/forecastLoad.py` and `omf/solvers/forecast/__init__.py`.

### Backtest

**MAPE.** For each backtest method, MAPE = mean(|forecast − actual| / |actual|) over hours with a forecast and nonzero actual load. The chart shows a percentage or N/A if no such hours exist.

**Holt double exponential smoothing** (`exponentiallySmoothedForecast`). For every hour *w* from hour 48 onward, the model smooths the load at the same hour on the previous days:

- level = α · load[w−24] + (1 − α) · S[w−24]
- trend = β · (level − S[w−24] + T[w−24]) + (1 − β) · T[w−24]
- forecast S[w] = level + trend

Here S is the previous smoothed value and T is the previous trend. Each is initialized from the two prior days. This method does not use temperature.

**Hour-of-week rolling regression** (`rollingDylanForecast`):

1. After the selected window, take the same hour of the week in each preceding week of the window. For four weeks, hour *w* uses hours *w* − 168, *w* − 336, *w* − 504 and *w* − 672.
2. Fit a straight line of load against temperature to those points.
3. Predict hour *w*'s load from hour *w*'s temperature.
4. For past loads with minimum *m* and maximum *M*, clamp the prediction to [*m* − (1 − Lower Bound) × |*m*|, *M* + (Upper Bound − 1) × |*M*|]. With the defaults, this allows 5% beyond each extreme for both imports and net exports.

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
- The model estimates the mean and standard deviation of each continuous feature from the training rows only, then uses those values to scale both training and test rows. Random Gaussian noise (σ = 2.5) is added to temperature before scaling.
- The network has five dense ReLU layers, each as wide as the number of features, and one output.
- Training: Nadam optimizer (learning rate 0.002), MAPE loss, 20 epochs.
- The model trains on every row except the last 8,760 and predicts the last 8,760.

**Prophet** (`prophetForecast`):

- A default Prophet model is fitted to load and timestamp only; temperature is not used.
- Prophet's `cross_validation` then runs with horizon and period both equal to the total hours ÷ N. Each later block is forecast by a model fitted on the data before it.

### Peak Likelihood

The steps are in `_peakLikelihood`, with `add_day`, `makeUsefulDf`, `train_neural_net` and `neural_net_next_day` from `omf/solvers/forecast/__init__.py`.

1. **Prepare history.** Each row's timestamp is built from `year`, `month`, `day` and `hour`. The networks and historical daily peak distribution use complete days with one reading per hour. Every available measurement before the forecast starts counts toward the month-to-date record, including readings on incomplete days.
2. **Append forecast days.** The next day's 24 forecast temperatures are added as new rows. Their load is set to a placeholder value of −999999. Day 2 and day 3 are appended the same way, in turn.
3. **Build features.** For each hour the model builds 53 features:
   - the load 24, 48 or 72 hours earlier (for the 1-, 2- and 3-day networks)
   - the year
   - one-hot hour of day (24), day of week (7) and month (12)
   - flags for six NERC holidays: New Year's, Memorial, Independence, Labor, Thanksgiving and Christmas
   - temperature and temperature squared

   Load, year and temperature are z-scored. The supplied networks use the placeholder rows in load normalization. The lagged loads, training targets, recorded peak and charts exclude those placeholders. Random Gaussian noise is added to temperature before scaling, with σ = 2.5 for day 1, 5 for day 2 and 15 for day 3. Each sample spans 24 consecutive hours with 53 features per hour. The target is the matching 24 hourly loads. Windows crossing a gap in the history are skipped.
4. **Network.** Five dense ReLU layers, each 53 wide, then Flatten, a dense layer of 636 units and a 24-value output. Training uses the Nadam optimizer (learning rate 0.002), MAPE loss and the number of epochs set on the page, with no early stopping.
5. **Train and test split.** After removing the forecast windows, the model reserves the last 8,760 windows for testing. It skips the 23 windows that overlap the first test window and trains on the earlier windows. When New Model? is True the network is trained on the training set and saved over the stored network. When False, the stored network is used without retraining. OMF computes train and test MAPE from the predicted and measured loads on the current history. The score excludes hours with zero measured load, just as in Backtest mode. Each split needs at least one nonzero reading.
6. **Forecast.** The last window runs from 00:00 through 23:00 on the forecast day. When a newer Keras version cannot infer the input shape of a bundled network, OMF recreates the architecture in step 4 and loads the saved weights.
7. **Peak likelihood.** The model treats the daily peaks as independent normal variables and uses the absolute forecast peak times the network's test MAPE divided by 100 as the standard deviation. For each possible value of tomorrow's peak above the recorded maximum, it multiplies the probabilities that the other forecast peaks in the same month fall below that value. It integrates this product over tomorrow's distribution. This accounts for the shared value of tomorrow's peak in every comparison. With three identical continuous distributions and no prior record, each day has a one-third chance of winning. With zero uncertainty the model uses the predicted value directly. A tie does not set a new record.

After each run, **New Model?** returns to False. Select True again to retrain.

## Assumptions and Limitations

### Net Load Scenarios

For each year *y*, multiply every base hourly load by (1 + annual growth / 100) raised to *y*. Add *y* times the signed annual load change times its hourly fraction to get gross demand. Subtract *y* times the annual PV addition times the hourly PV fraction to get net load. Year 0 is the unmodified base. Growth must be at least −100%, PV additions must be nonnegative, and load reductions cannot exceed demand in any hour.

Peak reduction is the gross maximum minus the net maximum. The two peaks can occur at different times. For example, if gross demand is 100 kW at noon and 90 kW at dusk, and PV produces 30 kW at noon and zero at dusk, the peak falls by 10 kW and moves to dusk. Ties use the first hour. Each year repeats the same hourly shapes with no weather changes, calendar shifts, PV degradation or curtailment. The calculation runs with the standard OMF installation.

### Backtest and Peak Likelihood

- **Required packages.** Backtest and Peak Likelihood require TensorFlow. Prophet is required when the backtest's partitions is greater than 1. Both are in OMF's optional `ml` dependencies.
- **Timestamps.** Both history files use the year, month, day and hour columns. An extra `dates` column is ignored.
- **Holiday dates.** The networks flag Memorial Day, Labor Day and Thanksgiving in each year of the data. For New Year's Day, Independence Day and Christmas they flag the actual dates and the nearest weekdays when the holidays fall on weekends.
- **Random variation.** Results change from run to run, even with stored networks, because random noise is added to temperature. Backtest neural-net and cross-validated SVM results also change because training is random.
- **Model size.** A new model holds the default files of all three modes, about 39 MB, most of it the three default networks.
- **Saved forecastTool models.** A saved forecastTool model keeps its inputs and results. Running it again from its page saves it as a forecastLoad model in Peak Likelihood mode; its saved history, weather forecast and networks become the stored files above, and the run gives the results forecastTool gave. Its Historical Curve name shows `texas-hourly-load-temperature-from-2015.csv` when it was made from the defaults, but its data are from `texas-hourly-history-1-pm-cutoff.csv`.
- **Automated test.** The model's test always runs the Net Load Scenarios example. It runs the default backtest and a Peak Likelihood forecast only when TensorFlow is installed. OMF's automated test machines do not install it, so there the test prints that it skipped those two modes.

### Backtest

- **Backtests only.** Results are backtests. No forecast is produced past the last uploaded hour.
- **Demand file timing.** The demand file has no timestamps. It must be contiguous hourly data starting at midnight on the Simulation Start Date.
- **Prophet help text.** The on-page help for the Prophet partitions input describes it as hours ahead. The code treats it as a number of cross-validation blocks.

The following limitation applies to older saved results until you rerun the model.

- **Neural Network chart dates.** The chart takes its x-axis dates from the Simulation Start Date, not from the neural-net file, so the dates shown are wrong when the two files cover different periods.

### Peak Likelihood

- **History length.** At least three years of hourly history are needed.
- **Saving trained networks.** With TensorFlow 2.17 and NumPy 1.26, Keras 3.16.0 can fail during HDF5 export with `NoneType copy mode not allowed`. The optional ml dependencies exclude Keras 3.16.0. Keras 3.15.0 and 3.15.1 both saved and reloaded a trained network in the same environment. If training or export fails for any day, all three previous network files remain intact.
- **Forecast horizon.** The likelihood covers only the displayed comparison period. Later days in the month could set a higher peak. The normal distribution and use of hourly MAPE as peak uncertainty are modeling assumptions.
- **Fixed uncertainty band.** The shaded band on the Load forecast chart uses fixed percentages. The peak chart uses the network errors.

## Related Models

- [storagePeakShave](Models-~-storagePeakShave.md): dispatches storage for peak shaving. Its prediction dispatch strategy uses the same neural-network forecast library.
- [demandResponse](Models-~-demandResponse.md): values demand response programs; the Peak Likelihood forecast can help choose event days.
- [anomalyDetector](Models-~-anomalyDetector.md): uses the same daily peak SVM model and Prophet to flag unusual load, and accepts the same two-column load and temperature CSV.
- [weatherPull](Models-~-weatherPull.md): downloads historical weather data that can be used to build the temperature columns.
