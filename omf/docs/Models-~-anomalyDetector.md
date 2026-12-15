### Introduction

The various anomaly detectors in anomalyDetector take in some combination of forecasted temperature, date, and historical demand data to flag demand data-points as anomalously high or low.

The Prophet monovariate anomaly detector uses only historical demand and date to determine a range of expected demand values. Any data outside of this range is flagged as anomalous.

The Peak Forecast T-Test Method uses the daily peak demand forecast from the forecastLoad model (a support vector regression, 3-fold cross-validated over the whole data set) to predict the time and size of the peak demand for each day. The residual (predicted peak minus actual peak) is calculated for each day, and a day is flagged when the size of its residual is larger than |t(alpha/2, n)| x the standard deviation of all residuals, where alpha = 1 - the confidence level and n is the number of days.

The Elliptic Envelope method uses the scikit-learn anomaly detection library to flag anomalies in data that appears to be Gaussian. It uses scikit-learn's default contamination of 0.1, so when it runs about 10% of points are flagged. It runs only on columns that pass a normality test (see Elliptic - Gaussian Level). [Read more here in the scikit-learn user guide.](https://scikit-learn.org/stable/modules/outlier_detection.html#fitting-an-elliptic-envelope)

The Local Outlier Factor method uses the scikit-learn anomaly detection library to flag anomalies in data based on local neighborhood densities; low density neighborhoods imply higher likelyhood of being an outlier. [Read more here in the scikit-learn user guide.](https://scikit-learn.org/stable/modules/outlier_detection.html#local-outlier-factor)

The Isolation Forest method uses the scikit-learn anomaly detection library to flag anomalies in data by creating a forrest of random decision trees and computing the average path length to each data point; Shorter paths imply a greater likelyhood of being an outlier. [Read more here in the scikit-learn user guide.](https://scikit-learn.org/stable/modules/outlier_detection.html#isolation-forest)

The SAX-Sequitur method is an adaptation of the work by Dr. Lin et. al. and uses grammars generated on symbolic representations of timeseries data to identify recurrent patterns; patterns that occur least frequently are considered outliers. [Read more here on the GrammarViz website.](http://grammarviz2.github.io/grammarviz2_site/) GrammarViz is a stand-alone tool developed by Lin et. al. that performs the SAX-sequitur analysis.
 
Every method runs on each model run, except that Prophet is skipped when its package is not installed on the server (it is part of OMF's optional machine-learning dependencies), the Elliptic Envelope is skipped when no column looks Gaussian, and the Peak Forecast T-test runs only when its checkbox is ticked. The estimated run time is about 8.5 minutes.

### Walkthrough

##### Data Format
 
The input file is chosen with **Data (.csv file)** (stored as `input_file.csv`, named in `fileDataFileName`; name shown in `fileName`). The default is `omf/static/examples/forecasting/ercot-south-load-temperature-three-years.csv`: 26,280 hourly rows (3 years) with two columns, load (kW) and temperature (degrees C), and no header row.

The CSV holds one row per hour in chronological order. Omit timestamps. A header is optional. Use distinct text labels for every column if you include one. Each detector keeps the first numeric row and treats it as the first hour of the Start Date. Every data row must have the same number of finite, numeric readings. A blank or missing hour would shift later observations, so fill gaps before uploading.

The **Is the format of this file forecastLoad compliant?** checkbox (`demandTempBool`, checked by default) enables the daily peak test. Provide at least four complete days with exactly two columns, load in kW followed by temperature in °C. Clear this checkbox to analyze other numeric data. All runs need at least two readings and enough rows for a full SAX window.

**Prophet - Dependent Variable Name** (`yLabel`) selects a column by its header. Leave it blank to select the first column. The Prophet and Elliptic Envelope charts show that series. The peak test always uses the first column as load. Local Outlier Factor and Isolation Forest analyze every column and plot the first. SAX-Sequitur uses the first column alone.

#### Prophet Parameters
 
##### Prophet - Start Date (YYYY-MM-DD)
`startDate`, default 2002-01-01. The date of the first row of data. Required for the Prophet detector, and also used by the Peak Forecast T-test.

#### Elliptic Envelope Parameters

##### Elliptic - Gaussian Level (≤ 1)
`norm_confidence`, default 0.90. The required confidence level to classify the data as Gaussian. Each column is tested with the D'Agostino-Pearson normality test, and only columns with a p-value of at least (1 - this level) are used. If no column passes, the elliptic envelope method will not be run.

#### Peak Forecast T-test Parameters

##### T-Test - Confidence Level (< 1)
`confidence`, default 0.99. The confidence level of the interval generated by the Peak Forecast T-test Method, if the observed data falls outside this interval it will be flagged. The same value also sets the width of Prophet's prediction interval. Use a confidence level of at least 0.5 and less than 1.

#### Local Outlier Factor Parameters

##### Local Outlier Factor - Contamination Level 
`contaminationLof`, default 0. The percent of data expected to be anomalous, as a fraction. The algorithm selects the number of points equal to (the contamination level) * (the total number of points) with the highest anomaly score and labels them as outliers. Contamination level must be between 0 and 0.5. A value of 0 lets scikit-learn choose the threshold automatically.

##### Local Outlier Factor - Neighbors
`neighbors`, default 20. Use a positive integer. Each point can have at most one fewer neighbor than the number of observations.

#### Isolation Forest Parameters

##### Isolation Forest - Contamination Level
`contaminationIso`, default 0. Same as the contamination level for LOF.

##### Isolation Forest - Number of Estimators
`estimators`, default 100. Choose at least one tree. Increasing the number of trees increases computation time.

##### Isolation Forest - Sample Fraction
`samples`, default 0.1. The fraction (greater than 0, up to 1) of data to sample to create each decision tree. The larger the number the more confident one can be in the predictions, but the longer the algorithm takes. There is also a risk of overfitting if the sample percentage is too large. 

#### SAX-Sequitur Parameters

##### SAX - Normalization Window Size
`windowSize`, default 12. Choose a positive number of consecutive readings per word, up to the length of the input series.

##### SAX - Alphabet Size
`alphabetSize`, default 9, between 3 and 20. The number of symbols to use in representation, the greater the number of symbols the less generalized the outlier patterns are. The time-series data range is split into regions based on a gaussian distribution, each region corresponds to a symbol and every datapoint is assigned a symbol based on the region within which it falls


### Model Results

Prophet (Monovariate) Plot – This plot shows a graph of the actual data from user input in green, and in blue the upper and lower bounds of the Prophet forecast. Anomalous points (outside the bounds) are flagged in red. Prophet is fitted with yearly and daily seasonality turned on; weekly seasonality is left at Prophet's automatic setting. When Prophet is not installed, a note replaces this plot.

Elliptic Envelope Plot – This plot shows a graph of the actual data from user input in green, and anomalous points are flagged in red. This detector needs at least eight hourly rows and a nonconstant column that passes the normality test. If repeated readings leave the fitted sample with zero covariance, the other detectors still run and this chart explains why the envelope was skipped.

Peak Forecast T-Test Method – This plot shows the actual data from user input as a red line, and anomalous daily peaks as blue points at the actual peak time and size. When the T-test checkbox is not ticked, the text "Peak forecast t-test method was not run..." replaces this plot.

Local Outlier Factor Method – This plot shows a graph of the first column of the input data (against row number) in blue, and anomalous points are flagged in orange. Each feature is divided by its maximum absolute value. Zero columns remain zero. Both detectors use all columns, including temperature when present.

![](./images/anomalyDetector_lofResults.png)

Isolation Forest Method – This plot is color-coded the same as the previous one, with actual data in blue and anomalies in orange.

![](./images/anomalyDetector_isoResults.png)

SAX-Sequitur Method – Each bar shows the reading at the start of a complete window. With N readings and window size W there are N − W + 1 bars. The 26,280-row example has 26,269 twelve-hour windows.

The color score begins with the frequency of the window’s entire SAX word. The model groups repeated adjacent words into longer patterns, merging non-overlapping pairs in order of first appearance. Each repeated pattern adds its frequency to every position where it begins, including overlapping matches. A score of one denotes a unique word. Inspect low scores for unusual shapes. This chart does not set an anomaly threshold.

![](./images/anomalyDetector_saxResults.png)

### Output Files

When Prophet runs, it saves the forecast in `forecasted_<confidence>.csv` and a fingerprint of the hourly dates and selected readings in `input_data_<confidence>.csv`. Reuse requires the same timestamps, readings and confidence level. The peak test writes the hourly input to `indata.csv` and daily training rows to `train_data.csv`.

### Limitations

* Timestamps are inferred from the start date. The model cannot detect an hour omitted entirely from a CSV without timestamps.
* The peak test uses cross-validation over the input history. It measures historical residuals and can use later data when assessing an earlier day.
* The optional Prophet dependency affects only the Prophet chart. The other methods run without it.
