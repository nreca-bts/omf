## Introduction

The forecastTool model forecasts the next day's hourly electric load. It also forecasts days 2 and 3 when they fall in the same month, and it estimates the likelihood that tomorrow will set the monthly peak. It is meant for utility operators deciding whether to run peak-shaving or demand-response resources tomorrow to reduce a monthly demand charge.

The forecasts come from three dense neural networks built with TensorFlow/Keras, one each for 1, 2 and 3 days ahead. You can retrain the networks on your own history, or use the three pretrained networks stored with the model. The peak likelihood uses normal distributions from scipy.

Background on the approach: <https://towardsdatascience.com/an-electric-utilitys-3-part-guide-to-peak-shaving-with-neural-networks-de5c7752d946>

## Walkthrough

### Running the example

Create a new forecastTool model from the New Model menu. The defaults are:

- **Historical Curve:** the contents of `omf/static/testFiles/Texas_1pm.csv`. This is hourly Texas load and temperature from 26 June 2010 to 13:00 on 19 December 2018. The file-name box shows `Texas_tiny.csv`, but the data loaded are from `Texas_1pm.csv`.
- **Weather forecast:** `omf/static/testFiles/72hr_TexasTemp.csv`, which holds 72 hourly temperatures.
- **New Model?:** False, so the three pretrained networks are used. They are `omf/static/testFiles/one_day_model.h5`, `two_day_model.h5` and `three_day_model.h5`, and they are stored in the model's inputs.

The incomplete last day (19 December) is dropped, so the example forecasts 19, 20 and 21 December 2018. Click Run Model. The stored runtime for the example is about one minute. Training new networks (New Model? = True) takes longer.

### Inputs

| Input | Default | Units | Description |
|---|---|---|---|
| Historical Curve (.csv file) (`histCurve`, name shown in `histFileName`) | Contents of `Texas_1pm.csv` | kW, temperature | Hourly load and temperature history, at least 26,280 rows (three years). See [Input file formats](#input-file-formats). |
| Weather forecast(.csv file) (`tempCurve`, name shown in `tempFileName`) | `72hr_TexasTemp.csv` | same unit as `tempc` | Hourly temperature forecast for the 72 hours after the last complete day of history. |
| Epochs (`epochs`) | 20 | training passes | Number of training epochs for each network. Used only when New Model? is True. The page's help text mentions early stopping, but the code does not stop early. |
| New Model? (`newModel`) | False | True / False | True trains three new networks on the Historical Curve. False uses the three uploaded or stored networks. |
| One-day model upload (`one_day_model`, name in `one_day_model_filename`) | `one_day_model.h5` | Keras .h5 | Network for tomorrow. |
| Two-day model upload (`two_day_model`, name in `two_day_model_filename`) | `two_day_model.h5` | Keras .h5 | Network for day 2. |
| Three-day model upload (`three_day_model`, name in `three_day_model_filename`) | `three_day_model.h5` | Keras .h5 | Network for day 3. |

The model files are about 10 MB each and are stored in the model's input data as base64 text, about 13.5 MB each. Uploading your own .h5 file through the page does not currently work; see [Assumptions and Limitations](#assumptions-and-limitations).

### Input file formats

#### Historical Curve

- A CSV file with a header row. Column names are case-sensitive and the order does not matter:
  - `load`: hourly load in kW.
  - `tempc`: hourly temperature, in the same unit as the weather forecast. The example data are in degrees Celsius.
  - `year`, `month`, `day`, `hour`: integers, with `hour` from 0 to 23.
- At least 26,280 rows (three years).
- Days that do not have exactly 24 rows are dropped. The forecast starts on the day after the last complete day, so end the file at 23:00 of the day before the day you want to forecast.
- If the file cannot be read, has fewer than 26,280 rows or lacks the `year`, `month`, `day` or `hour` column, the run stops with "Load CSV file is incorrect format." A missing `load` or `tempc` column also stops the run, with a less specific error.
- Example from `omf/static/testFiles/Texas_1pm.csv`:

```csv
load,tempc,year,day,hour,month
13035.34160859354,27.2,2010,26,7,6
14414.962495859423,27.2,2010,26,8,6
15826.336717837983,26.7,2010,26,9,6
...
```

#### Weather forecast

- A file with no header and one temperature per line, exactly 72 numeric lines.
- Lines 1 to 24 are hours 0 to 23 of tomorrow, lines 25 to 48 are day 2, and lines 49 to 72 are day 3.
- If the file does not have exactly 72 numbers, the run fails and the error message shows the file's contents.
- Example from `omf/static/testFiles/72hr_TexasTemp.csv`:

```csv
5
5
5
5
...
```

### Outputs

The page first shows the banner "Showing predictions starting <weekday, month day, year>", which gives tomorrow's date.

![Load forecast chart](images/forecastTool_1.png)

*Example load forecast chart. The screenshot comes from an earlier version and earlier data, so the banner wording and the years shown differ from the current defaults.*

**Load forecast.** A zoomable chart of hourly load (kW) for tomorrow's month, starting on the 1st:

- Light grey lines: the same month in each earlier year of history, overlaid on the current month's dates.
- Black line: the current month's actual load up to the end of the history.
- Blue line: the forecast for tomorrow, plus days 2 and 3 when they are in the same month.
- Shaded band around the forecast: a fixed band of about ±2% in the first hour that widens to about ±10% by hour 72 (largest, about ±11%, near hour 65). The band is a hard-coded list of percentages and is not computed from the model's errors.

![Peak forecast chart](images/forecastTool_2.png)

*Example peak forecast chart and summary text.*

**Peak forecast.** A column chart (kW) with error bars and five categories:

1. **historical distribution:** the median of daily peaks in this month in earlier years. The error bar runs from the minimum to the maximum of those peaks.
2. **highest peak this month:** the highest hourly load so far this month, excluding tomorrow. It has no error bar. When tomorrow is the 1st of a month there is no earlier load that month; the value is then −999999 (the placeholder load described in [Methodology](#methodology)), so no bar is visible because the axis starts at 0.
3. **tomorrow's predicted peak:** the maximum of tomorrow's 24 forecast values. The error bar is ± the one-day network's test MAPE, as a percentage of the peak.
4. **2-day predicted peak:** the same, for day 2. It shows 0 if day 2 is in the next month.
5. **3-day predicted peak:** the same, for day 3. It shows 0 if day 3 is in the next month.

**Likelihood text.** "<p>% likelihood that tomorrow is a local peak". This is the estimated probability that tomorrow's peak exceeds the highest peak so far this month and also exceeds the day-2 and day-3 peaks (see [Methodology](#methodology)).

**Comparison text.** "Tomorrow's peak is higher than <q>% of all other historical loads for this month." Here q is the percentage of daily peaks in the same month of earlier years that are below tomorrow's predicted peak.

**Forecast Dispatch Accuracy and Effectiveness.** A table with rows Train and Test and columns Load, Peak, 2-Day Peak and 3-Day Peak.

- Every value is a MAPE in percent, so lower is better.
- Load and Peak both show the one-day network's error and are always equal.
- 2-Day Peak and 3-Day Peak show the 2-day and 3-day networks' errors over all 24 forecast hours. They show `nan` when that day is in the next month.

**Note.** A link to [storagePeakShave](Models-~-storagePeakShave.md). Clicking it creates a new storagePeakShave model named `fromForecastTool` with that model's default inputs. No data are carried over from this model.

**Raw input and output files.** These include `hist.csv`, `one_day_model.h5`, `two_day_model.h5`, `three_day_model.h5`, `allInputData.json` and `allOutputData.json`.

## Methodology

Code is in `omf/models/forecastTool.py` and `omf/forecast.py` (`add_day`, `makeUsefulDf`, `train_neural_net`, `neural_net_next_day`).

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
5. **Train and test split.** After the forecast windows are removed, the last 8,760 windows are the test set and all earlier windows are the training set. When New Model? is True the network is trained on the training set. When False, the stored network is used without retraining. In both cases the train and test MAPE come from Keras `evaluate` on the current history.
6. **Forecast.** The prediction for the last window is the forecast for that day. Days 2 and 3 are forecast only if they are in the same month as tomorrow.
7. **Peak likelihood.** Each predicted peak is treated as normally distributed, with σ = peak × test MAPE / 100. The model computes:

   likelihood = 100 × P(tomorrow > highest peak so far this month) × P(tomorrow > day-2 peak) × P(tomorrow > day-3 peak)

   - The first factor uses the normal distribution of tomorrow's peak.
   - The other two use the distribution of the difference between two peaks.
   - The three factors are multiplied as if they were independent.

After a run, the three networks are saved to the model folder and written back into the model's inputs. New Model? is also written back as False.

## Assumptions and Limitations

- **Required packages.** TensorFlow is required (OMF's optional `ml` dependencies). OMF's test runner (`omf/runAllTests.py`) lists this model as not supported on Windows.
- **History length.** At least three years of hourly history are needed.
- **`dates` column.** A `dates` column used in place of `year`, `month`, `day` and `hour` is not supported and causes the run to fail.
- **Fixed uncertainty band.** The shaded band on the Load forecast chart is a fixed set of percentages, not an estimate from your data.
- **Month boundaries.**
  - Day-2 and day-3 forecasts are skipped when they fall in the next month.
  - In that case the likelihood shows `nan%` and the table shows `nan` for those days.
  - The Load forecast chart also shifts at month end. The blue forecast is drawn 24 hours early when tomorrow is the second-to-last day of the month, and 48 hours early when tomorrow is the last day. The black history line is cut short by the same amount.
- **New Model? at month end.** With New Model? = True, the run fails when tomorrow is the last day of a month, or when day 3 falls in the next month. The 2-day or 3-day network is not trained in that case, so its .h5 file is not created, and the model then fails when it reads that file. A file left in the model folder by an earlier run avoids the error.
- **One-hour offset.** The network's 24-hour window for the forecast starts at 23:00 of the last history day. The 24 values plotted as tomorrow's 00:00 to 23:00 therefore correspond to 23:00 of the previous day through 22:00 of tomorrow.
- **Load and Peak columns.** The Load and Peak columns of the accuracy table always show the same values. All table values are errors (MAPE), not accuracies.
- **Uploaded model files.** Uploading .h5 model files through the page does not work. The browser reads the file as text, but the model expects base64-encoded data. Only the stored default networks, or networks trained by a previous run, can be used.
- **Saved inputs after a run.** After a run, the saved inputs are stored as lists rather than plain values. When the model page is reopened, New Model? shows True, so the next run retrains the networks unless you set it back to False.
- **Model size.** The default inputs carry three models of about 10 MB each, stored as about 13.5 MB of base64 text each, so the model's input data and page are large (more than 40 MB).
- **Random variation.** Results change from run to run, even with stored networks, because random noise is added to temperature.
- **Holiday dates.** Floating and observed holidays come from a fixed table (`omf/static/testFiles/holidays.pickle`). Floating holidays are listed for 1990 to 2024 and observed dates for 1992 to 2023.
- **Wrong file name in the example.** The default Historical Curve name box shows `Texas_tiny.csv`, but the loaded data are from `Texas_1pm.csv`.
- **No automated test.** The model is excluded from OMF's automated test run.

## Related Models

- [forecastLoad](Models-~-forecastLoad.md): backtests several forecasting methods, including a neural network built with the same feature code and CSV format, over your full history.
- [storagePeakShave](Models-~-storagePeakShave.md): dispatches storage for peak shaving. Its prediction strategy uses the same neural-network forecast library.
- [weatherPull](Models-~-weatherPull.md): downloads historical weather data that can be used to build the `tempc` column.
