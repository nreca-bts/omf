### Introduction

The various anomaly detectors in anomalyDetector take in some combination of forecasted temperature, date, and historical demand data to flag demand data-points as anomalously high or low.

The Prophet monovariate anomaly detector uses only historical demand and date to determine a range of expected demand values. Any data outside of this range is flagged as anomalous.

The Peak Forecast T-Test Method uses the daily peak demand forecast from the forecastLoad model (a support vector regression, 3-fold cross-validated over the whole data set) to predict the time and size of the peak demand for each day. The residual (predicted peak minus actual peak) is calculated for each day, and a day is flagged when the size of its residual is larger than |t(alpha/2, n)| x the standard deviation of all residuals, where alpha = 1 - the confidence level and n is the number of days.

The Elliptic Envelope method uses the scikit-learn anomaly detection library to flag anomalies in data that appears to be Gaussian. It uses scikit-learn's default contamination of 0.1, so when it runs about 10% of points are flagged. In the current code this method does not produce results (see Limitations). [Read more here in the scikit-learn user guide.](https://scikit-learn.org/stable/modules/outlier_detection.html#fitting-an-elliptic-envelope)

The Local Outlier Factor method uses the scikit-learn anomaly detection library to flag anomalies in data based on local neighborhood densities; low density neighborhoods imply higher likelyhood of being an outlier. [Read more here in the scikit-learn user guide.](https://scikit-learn.org/stable/modules/outlier_detection.html#local-outlier-factor)

The Isolation Forest method uses the scikit-learn anomaly detection library to flag anomalies in data by creating a forrest of random decision trees and computing the average path length to each data point; Shorter paths imply a greater likelyhood of being an outlier. [Read more here in the scikit-learn user guide.](https://scikit-learn.org/stable/modules/outlier_detection.html#isolation-forest)

The SAX-Sequitur method is an adaptation of the work by Dr. Lin et. al. and uses grammars generated on symbolic representations of timeseries data to identify recurrent patterns; patterns that occur least frequently are considered outliers. [Read more here on the GrammarViz website.](http://grammarviz2.github.io/grammarviz2_site/) GrammarViz is a stand-alone tool developed by Lin et. al. that performs the SAX-sequitur analysis.
 
All six methods run on every model run. The Prophet forecasting package must be installed on the server (it is part of OMF's optional machine-learning dependencies). The estimated run time is about 8.5 minutes.

### Walkthrough

##### Data Format
 
The input file is chosen with **Data (.csv file)** (`file`). The default is `ERCOT_south_shortened.csv` from `omf/static/testFiles`: 26,280 hourly rows (3 years) with two columns, load (kW) and temperature (degrees C), and no header row.

The file must contain only numeric columns, one row per hour with no gaps, and no timestamp column. The first row is taken to be at the Prophet Start Date, and each following row is one hour later.

This model can be used with any CSV, but it is recommended to follow the CSV formatting guidelines required by forecastLoad: exactly two columns, load then temperature. If these guidelines are followed, tick the **Is the format of this file forecastLoad compliant?** checkbox (`demandTempBool`, ticked by default). If this box is not checked, the Peak Forecast T-Test Method will not be run. 

If the CSV is not in a forecastLoad compliant format, the dependent variable (i.e. which column to use for the monovariate Prophet forecast) can be specified by its header name in the **Prophet - Dependent Variable Name** field (`yLabel`, blank by default). This only works when the file has a header row. Otherwise, the first column will be used.

Note: the LOF, Isolation forest and SAX-sequitur approaches were later additions to the model. As such the data format compatibility with prior models has not been fully tested. The methods read a header row differently:

* Prophet and the T-test detect automatically whether the first row is a header.
* LOF and Isolation Forest always treat the first row as a header. If the file has no header, the first data row is skipped by these two methods.
* SAX-Sequitur assumes there is no header and fails if the file has one.

The LOF and Isolation Forest approaches are multi-variate and will consider each column to be a separate feature for the given point. The SAX-sequitur approach is mono-variate and will only consider the first column for all analysis.

#### Prophet Parameters
 
##### Prophet - Start Date (YYYY-MM-DD)
`startDate`, default 2002-01-01. The date of the first row of data. Required for the Prophet detector, and also used by the Peak Forecast T-test.

#### Eliptic Envelope Parameters

##### Elliptic - Gaussian Level (< 1)
`norm_confidence`, default 0.90. The required confidence level to classify the data as Gaussian. Each column is tested with the D'Agostino-Pearson normality test, and only columns with a p-value of at least (1 - this level) are used. If no column passes, the elliptic envelope method will not be run.

#### Peak Forecast T-test Parameters

##### T-Test - Confidenc Level (< 1)
`confidence`, default 0.99. The confidence level of the interval generated by the Peak Forecast T-test Method, if the observed data falls outside this interval it will be flagged. The same value also sets the width of Prophet's prediction interval. The form accepts values from 0.5 to 1, and a value of 1 stops the run with an error, so it must be less than 1.

#### Local Outlier Factor Parameters

##### Local Outlier Factor - Contamination Level 
`contaminationLof`, default 0. The percent of data expected to be anomalous, as a fraction. The algorithm selects the number of points equal to (the contamination level) * (the total number of points) with the highest anomaly score and labels them as outliers. Contamination level must be between 0 and 0.5. A value of 0 lets scikit-learn choose the threshold automatically.

##### Local Outlier Factor - Neighbors
`neighbors`, default 20. Used to define the neighborhood of a given point. The algorithm computes a given points density based on its n closest neighbors, where n is the user provided Number of Neighbors. 

#### Isolation Forest Parameters

##### Isolation Forest - Contamination Level
`contaminationIso`, default 0. Same as the contamination level for LOF.

##### Isolation Forest - Number of Estimators
`estimators`, default 100. Number of decision trees to generate. The larger the number the more confident one can be in the predictions, but the longer the algorithm takes.

##### Isolation Forest - Sample Percentage
`samples`, default 0.1. The fraction (greater than 0, up to 1) of data to sample to create each decision tree. The larger the number the more confident one can be in the predictions, but the longer the algorithm takes. There is also a risk of overfitting if the sample percentage is too large. 

#### SAX-Sequitur Parameters

##### SAX - Normailzation Window Size
`windowSize`, default 12. The number of data points to consider for the normalization process, also determines how many letters there are in each SAX word and therefore the smallest size anomaly that is detectable

##### SAX - Alphabet Size
`alphabetSize`, default 9, between 3 and 20. The number of symbols to use in representation, the greater the number of symbols the less generalized the outlier patterns are. The time-series data range is split into regions based on a gaussian distribution, each region corresponds to a symbol and every datapoint is assigned a symbol based on the region within which it falls


### Model Results

Prophet (Monovariate) Plot – This plot shows a graph of the actual data from user input in green, and in blue the upper and lower bounds of the Prophet forecast. Anomalous points (outside the bounds) are flagged in red. Prophet is fitted with yearly and daily seasonality turned on; weekly seasonality is left at Prophet's automatic setting.

Elliptic Envelope Plot – This plot shows a graph of the actual data from user input in green, and anomalous points are flagged in red. The text "Warning: input data is not Gaussian, so elliptic envelope method is invalid." is always shown above this plot.

Peak Forecast T-Test Method – This plot shows the actual data from user input as a red line, and anomalous daily peaks as blue points at the actual peak time and size. The text "Peak forecast t-test method was not run..." is always shown above this plot, even when the method did run.

Local Outlier Factor Method – This plot shows a graph of the first column of the input data (against row number) in blue, and anomalous points are flagged in orange. Before fitting, every column is divided by its maximum value, and all columns (including temperature, if present) are used as features.

![](./images/anomalyDetector_lofResults.png)

Isolation Forest Method – This plot is color-coded the same as the previous one, with actual data in blue and anomalies in orange.

![](./images/anomalyDetector_isoResults.png)

SAX-Sequitur Method – This bar chart of the first column is color-coded by the frequency of pattern occurance; no points are explicitly flagged. Each datapoint is colored based on the total number of occurances of all patterns that start at that given point. Lower number of occurances imply higher likelyhood of being an outlier

![](./images/anomalyDetector_saxResults.png)

### Output Files

The model folder holds `forecasted_<confidence>.csv` (the Prophet forecast), `input_data_<confidence>.csv` (a fingerprint of the input file used to reuse a saved Prophet forecast), and, when the T-test runs, `indata.csv` and `train_data.csv` (the hourly input and the daily training table).

### Limitations

* The Prophet package must be installed for any run to succeed, even though only one of the six methods uses it.
* Elliptic Envelope: if any column passes the normality test, the run stops with an error, so this method does not produce results in practice. When no column passes, the method is skipped and its chart is left blank.
* When the T-test checkbox is not ticked, the Peak Forecast T-Test chart is left blank.
* The saved Prophet forecast is reused when the input file and confidence level are unchanged, even if the Start Date or the Dependent Variable Name was changed.
* The data is assumed to be hourly. SAX-Sequitur is slow on long series, and its chart omits the last (window size) rows of the data, because one SAX word is built for each row that has a full window after it.
* LOF and Isolation Forest divide each column by its maximum, so a column whose maximum is zero or negative gives invalid results.
* The form allows 0 for Neighbors, Number of Estimators and Sample Percentage, but scikit-learn rejects these values and the run fails.
