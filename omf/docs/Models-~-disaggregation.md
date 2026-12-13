## Introduction

Disaggregation estimates the electricity used by individual appliances from one whole-building meter. Train the model on labeled appliance readings, then give it the whole-building readings for a different period. You can run both algorithms on CSV files offline with a standard OMF installation.

## Running the example

1. Create a Disaggregation study and leave both datasets set to **Upload CSV**. The example files are already loaded.
2. Keep **Combinatorial Optimization** selected and click **Run Model**.
3. Compare the measured and estimated power in **Test Data**. Download the per-interval results from **Raw Output Files**.
4. Select **Factorial Hidden Markov Model** and run again to compare how the models assign appliance states.

The example uses two synthetic days of hourly readings for a water heater, refrigerator and lighting. The test day has a different usage pattern and a small additional load. Both algorithms estimate 5.090 kWh of appliance use for a 5.126 kWh meter total. The mean absolute difference is 1.5 W. The example demonstrates the workflow. Field accuracy depends on the appliances and the training data.

## Inputs

| Input | Default | Purpose |
|---|---|---|
| Training Dataset | Upload CSV | Labeled whole-building and individual appliance readings |
| Testing Dataset | Upload CSV | Whole-building meter readings to split among the appliances |
| Disaggregation Algorithm | Combinatorial Optimization | Match each interval independently or infer a sequence with a factorial hidden Markov model |
| Training Data | hourly-appliance-training.csv | Copied to input_training.csv in the study |
| Testing Data | hourly-aggregate-demand.csv | Copied to input_testing.csv in the study |
| Training Building and Testing Building | 1 | Select a building from 1 to 6 when using the optional REDD dataset |

### Input file formats

Use UTF-8 CSV without column headers. The first line contains the sample period in whole seconds. Use UTC timestamps in `YYYY-MM-DD HH:MM:SS` format. Each reading represents average power in watts for the following interval. Power must be finite and nonnegative. Rows can arrive out of order, but the meter must have exactly one reading per interval with no gaps.

The training file contains three fields per reading, in the order timestamp, watts and appliance. Use the exact label `meter` for the whole building. At least one appliance is required. Include each appliance at most once per timestamp. An omitted appliance draws zero watts for that interval.

```csv
60
2024-01-01 10:00:00,175,meter
2024-01-01 10:00:00,120,Refrigerator
2024-01-01 10:00:00,55,Lighting
2024-01-01 10:01:00,120,meter
2024-01-01 10:01:00,120,Refrigerator
```

The test file contains only the timestamp and whole-building watts.

```csv
60
2024-01-02 10:00:00,121
2024-01-02 10:01:00,176
```

When sample periods differ, the longer period must be a whole multiple of the shorter one. The model averages complete groups of the shorter readings from the first timestamp. For example, use groups of 15 one-minute readings with a 15-minute meter.

## Results

- **Disaggregation Overview** ranks appliances by estimated energy in kWh. Shares use the sum of estimated appliance energy as their denominator. The table also gives the measured total and the mean absolute difference between measured and estimated whole-building watts.
- **Training Data** plots up to five appliances with the greatest training energy.
- **Test Data** compares measured watts to the estimated sum over time.
- **Disaggregation** plots each appliance's estimated watts over time.
- **Raw Output Files** includes `disaggregation.csv` with UTC timestamps, measured power, each appliance estimate, the estimated total and the residual (measured minus estimated watts). It also includes the four PNG charts, study inputs and JSON results.

## Methodology and limitations

The CSV model learns an off state and up to two positive power levels per appliance, using k-means for more than two distinct positive readings. Combinatorial Optimization chooses the combination whose sum is closest to each test reading. The factorial hidden Markov model learns transition frequencies for each appliance with additive smoothing, assumes independent transitions and uses Viterbi decoding to select the most likely joint sequence. Its Gaussian measurement variance includes the training error from approximating each appliance by its power levels.

Only appliances in the training file can be estimated. Several combinations can have the same total. A low whole-building error does not establish that individual estimates are correct. Compare with independent submeter measurements when available.

Training accepts up to 16 appliances and 100,000 joint states. For the factorial model, the limit is 256 states and 100 million state transitions across the test period. Use fewer appliances or a shorter test period for larger studies.

### Legacy REDD studies

Selecting **REDD** for either dataset uses the original NILMTK backend for both inputs. It requires the separately installed NILMTK and nilm_metadata packages and converted REDD data at `omf/solvers/nilmtk/nilmtk/data/redd.h5`. These legacy packages depend on older scientific Python libraries. The installation notes are in `omf/solvers/nilmtk/nilmtkUbuntuInstall.txt`. This backend reports the original four charts and converts uploaded CSV timestamps to US/Eastern. Select CSV for both datasets to use the built-in model and tabular results.

## Related models

[solarDisagg](Models-~-solarDisagg.md) separates behind-the-meter solar generation and load.
