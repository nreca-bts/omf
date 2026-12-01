## Introduction

The Disaggregation model does non-intrusive load monitoring (NILM). Given the power readings of one whole-building (site) meter, it estimates how much of that power each appliance is using. It learns what each appliance looks like from a training dataset that has both site-meter readings and per-appliance submeter readings. It then applies what it learned to a test dataset that has site-meter readings only.

The model is for analysts who want an appliance-level breakdown of a building's load. It uses the legacy disaggregation algorithms of the open-source NILMTK toolkit: Combinatorial Optimisation and an exact Factorial Hidden Markov Model. It uses matplotlib for the charts. NILMTK is not bundled with the OMF. On a standard OMF install the model cannot run; see [Assumptions and Limitations](#assumptions-and-limitations).

## Walkthrough

### Running the example

1. On the OMF home page, choose `disaggregation` from the New Model menu and give the model a name.
2. The default inputs train on building 1 of the REDD low-frequency dataset and test on building 1 of the same dataset, using Combinatorial Optimization.
3. Click Run Model.

The REDD dataset is not shipped with the OMF. The model looks for a NILMTK-format HDF5 copy of REDD at `./solvers/nilmtk/nilmtk/data/redd.h5`. That path is relative to the web server's working directory, normally the `omf/` folder. The REDD option works only after you download REDD, convert it with NILMTK, and save it at that path. The repository has no example CSV files for the upload option.

### Inputs

All inputs are under "Disaggregation Parameters".

![Inputs with REDD selected](images/disaggregation_modelInput1.png)

![Inputs with Upload CSV selected](images/disaggregation_modelInput2.png)

| Input | Default | Description |
|---|---|---|
| Training Dataset (`trainSet`) | `REDD` (shown as "REDD Low Freq") | The data used to train the model. The choices are `REDD` (REDD Low Freq) or `CSV` (Upload CSV). The appliances in this data are the appliances the test meter is split into. |
| Testing Dataset (`testSet`) | `REDD` | The site-meter data to disaggregate. The choices are `REDD` or `CSV`. |
| Dissagregation Algorithm (`disaggAlgo`) | `combOpt` | `combOpt` (Combinatorial Optimization) or `fhmm` (Hidden Markov Model, the exact factorial HMM). |
| Training Data (.csv file) (`trainingData`, file name in `trainFileName`) | empty | Appears only when Training Dataset is Upload CSV. See [Input file formats](#input-file-formats). |
| Testing Data (.csv file) (`testingData`, file name in `testFileName`) | empty | Appears only when Testing Dataset is Upload CSV. See [Input file formats](#input-file-formats). |
| Training Building (`trainBuilding`) | `1` | The building in the training dataset. REDD offers building 1 to building 6. It is hidden when Upload CSV is selected, because uploaded data is always stored as building 1. |
| Testing Building (`testBuilding`) | `1` | The building in the testing dataset, with the same choices and behaviour as Training Building. |

You can train and test on different buildings, for example train on REDD building 1 and test on REDD building 3.

### Input file formats

Both uploads are plain-text CSV files with no header row.

- **Line 1** holds a single number: the sample period in seconds (the time between readings).
- **Each later line** starts with a timestamp in `YYYY-MM-DD HH:MM:SS` format, followed by a power reading in watts. The model stores this reading as apparent power.
- Timestamps are read as UTC and converted to US/Eastern time.
- Lines must be separated by CRLF (`\r\n`). Files uploaded through the browser form arrive this way.

**Testing Data:** each data line has two fields, `timestamp,watts`. All lines are readings from the site meter. Example (illustrative values):

```
3
2011-04-18 09:22:09,222.2
2011-04-18 09:22:12,223.6
2011-04-18 09:22:15,221.9
```

**Training Data:** each data line has three fields, `timestamp,watts,appliance`. The file must include rows whose appliance name is exactly `meter`; these are the whole-site readings. If there are no `meter` rows the run fails. Write one row for each appliance at each timestamp. When several appliances are on at the same time, give each its own row with the same timestamp. At any timestamp in the file where an appliance has no row, the model sets that appliance's power to 0 W. Appliance names become the labels on the output charts: underscores are replaced with spaces and the first letter is capitalised. Example (illustrative values):

```
3
2011-04-18 09:22:09,222.2,meter
2011-04-18 09:22:09,6.0,refrigerator
2011-04-18 09:22:09,190.0,dishwasher
2011-04-18 09:22:12,223.6,meter
2011-04-18 09:22:12,6.1,refrigerator
```

A script that builds files in this format from REDD is at `omf/scratch/disaggDataGeneration/nilmtk/code/generateOmfDisaggCSV.py`.

### Outputs

Every output is a static PNG image produced by matplotlib. The example images below are from an earlier OMF install.

![Disaggregation overview pie chart](images/disaggregation_pieChart.png)

**Dissaggregation Overview:** a pie chart showing each appliance's share of the total disaggregated energy over the test period. The legend lists the appliances from largest to smallest with their percentages.

![Training data chart](images/disaggregation_training.png)

**Training Data, top 5 appliances:** power over time for the five training submeters with the most energy.

![Test data chart](images/disaggregation_test.png)

**Test Data:** the sum of all predicted appliance power, labelled "total disaggregation output", plotted with the meters of the test building. The two curves will not match exactly, because the disaggregation is an estimate. How close they come depends mostly on how well the training data represents the test building.

![Disaggregation time series](images/disaggregation_timeSeries.png)

**Disaggregation:** the predicted power of each appliance over the test period. Summing these series gives the total shown on the Test Data chart.

**Raw output files:** every file in the model folder: the four PNG images (`disaggPie.png`, `trainPlot.png`, `testPlot.png`, `disaggPlot.png`), `allInputData.json` and `allOutputData.json`. When CSVs are uploaded, the list also includes the converted NILMTK files `trainData.h5` and `testData.h5` and the YAML metadata folders `train/` and `test/`.

## Methodology

1. **Load the data.** Uploaded CSVs are converted into NILMTK HDF5 datastores with NILMTK metadata. In the training file, the `meter` rows become the site meter (meter 1), and each other appliance becomes a submeter with its own meter number. All uploaded data is stored as building 1. REDD is read from `redd.h5`.
2. **Choose the sample period.** The model reads the sample period of the training data and of the test data and uses the larger of the two.
3. **Train.** The chosen NILMTK algorithm is trained on the submeters of the training building, resampled to that sample period.
   - *Combinatorial Optimization* (`CombinatorialOptimisation`) clusters each appliance's power into a few on/off or multi-level states. At each time step it picks the combination of appliance states whose total is closest to the site-meter reading.
   - *Hidden Markov Model* (`fhmm_exact.FHMM`) models each appliance as a hidden Markov model. It combines these into one factorial HMM and uses that to infer the most likely state of each appliance at each time step.
4. **Disaggregate.** The site-meter data of the test building is loaded in chunks at the same sample period. Missing values are dropped, and each chunk is disaggregated into per-appliance power.
5. **Summarise.** Predicted power is summed across appliances to give the total disaggregated power. It is summed over time to rank appliances by energy and give their percentage shares.

## Assumptions and Limitations

- **The model cannot run on a standard OMF install.**
  - The NILMTK and nilm_metadata packages are not bundled: `omf/solvers/nilmtk` contains only the install notes `nilmtkUbuntuInstall.txt`. The model imports them from `omf.solvers.nilmtk`. If the imports fail at startup the error is hidden, and a run then fails with a Python `NameError`.
  - These legacy packages need old versions of their dependencies, including scipy 0.19.1, scikit-learn 0.19.2 and a pinned hmmlearn commit. Those versions conflict with the OMF's current dependencies.
- **A run can try to install software.** If the folder `./solvers/nilmtk/nilmtk` does not exist under the server's working directory, the run first tries to install NILMTK from inside the model run. It uses `sudo apt-get`, `sudo pip3` and `git clone` from GitHub, so it needs internet access and administrator rights. This happens only when both datasets are REDD. If either dataset is an uploaded CSV, the run fails earlier, while converting the file.
- **The REDD data is not included.** You must download REDD separately, convert it to `redd.h5` and place it at `./solvers/nilmtk/nilmtk/data/redd.h5`, relative to the server's working directory.
- **The model can only find appliances that are in the training data.** It labels them with the training names.
- **Fixed settings:**
  - The time zone is fixed at US/Eastern, and timestamps in uploaded files are read as UTC.
  - Power is always treated as apparent power in watts.
- **Uploaded CSVs:**
  - Lines must be separated by CRLF. A file with LF-only line endings, for example one sent through the API, is not parsed correctly.
  - The training file must contain `meter` rows.
- **Saved choices are not restored.** When you reopen a model, the dropdowns show their first options again: REDD Low Freq, Combinatorial Optimization and building 1. Running it again then uses those values, not the ones saved earlier. Check every dropdown before each run.
- **Output size.** The charts are saved at 600 dpi and embedded in the page, so output pages can be large.
- **Labels.** The on-page labels "Dissagregation Algorithm" and "Dissaggregation Overview" are misspelled in the interface.
- The model has no automated tests.

## Related Models

- [solarDisagg](Models-~-solarDisagg.md): also splits measured meter data into components, in that case behind-the-meter solar generation and load, rather than appliances. It is a hidden model, so it does not appear in the New Model menu.
