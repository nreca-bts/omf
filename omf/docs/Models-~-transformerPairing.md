## Introduction

The transformerPairing model finds meters that are assigned to the wrong service transformer in GIS records and suggests corrected groupings. Customers served by the same transformer see nearly the same voltage changes from one interval to the next. The model uses this to flag transformers whose customers do not move together, and then reassigns the customers that do not fit. It is meant for utility GIS and metering staff who have interval AMI voltage and power data.

The model wraps Sandia National Laboratories' meter-to-transformer pairing code (`omf/solvers/sdsmc/MeterTransformerPairing`), developed by [Logan Blakely](https://energy.sandia.gov/programs/electric-grid/advanced-grid-modeling/key-personnel/logan-blakely/) and [Matthew Reno](https://energy.sandia.gov/programs/electric-grid/advanced-grid-modeling/key-personnel/matthew-j-reno/). It uses numpy, pandas, scikit-learn linear regression and matplotlib. It does not use a circuit model.

## Walkthrough

### Running the example

Choose **transformerPairing** from the New Model menu and give the model a name. `new()` copies these demo files from `omf/static/examples/transformer-pairing/` into the model folder:

| File | Contents |
|---|---|
| `ami-voltage-volts.csv` | Voltage, 11,520 time steps × 200 customers (about 240 V service) |
| `ami-real-power-watts.csv` | Real power, 11,520 × 200 |
| `ami-reactive-power-var.csv` | Reactive power, 11,520 × 200 |
| `ami-customer-ids.csv` | 200 customer IDs, `customer_0` to `customer_199` |
| `customer-projected-coordinates.csv` | 200 coordinate pairs in projected units |

With the example inputs unchanged, the model reads current assignments from `transformer-assignments-with-errors.csv` and verified assignments from `verified-transformer-assignments.csv` in the example folder. Two assignments in the current file are deliberately wrong. Customer 2 has label 449 instead of 1 and customer 33 has 124 instead of 59.

The default algorithm is **Reactive Power**. Click **Run Model**.

### Inputs

| Input | Default | Units | Description |
|---|---|---|---|
| Voltage AMI - Data Input File (`voltageDataFileName`) | `ami-voltage-volts.csv` | V | Voltage time series for each customer. |
| Real Power - AMI Data Input File (`realPowerDataFileName`) | `ami-real-power-watts.csv` | W | Real power time series for each customer. |
| Customer ID Data - AMI Data Input File (`customerIDDataFileName`) | `ami-customer-ids.csv` | - | Customer IDs, in the same order as the data columns. |
| Current Transformer Labels (`transformerLabelsDataFileName`) | blank | integer | Required for custom data. Provide one assignment for each customer in the same order as the AMI columns. |
| Verified Labels (`verifiedLabelsDataFileName`) | blank | integer | Optional reference assignments for measuring accuracy. |
| Choose Algorithm: Customer Distance Based or Reactive Power Based (`algorithm`) | Reactive Power (`reactivePower`) | - | **Reactive Power** uses voltage, real power and reactive power. **Customer LatLong** (`customerLatLong`) uses voltage, real power and customer coordinates. |
| Customer Coordinates - AMI Data Input File (`customerLatLongDataFileName`) | `customer-projected-coordinates.csv` | coordinate units | Customer locations. Used only by Customer LatLong. |
| Reactive Power - AMI Data Input File (`reactivePowerDataFileName`) | `ami-reactive-power-var.csv` | VAr | Reactive power time series for each customer. Used only by Reactive Power. |

The form always shows both the coordinate and reactive power uploads, whichever algorithm is selected. An uploaded file replaces the copy of the default file in the model folder.

Leave both label uploads blank to run the example. The model uses the bundled assignments only if the customer IDs and each measurement file for the selected algorithm match the example byte for byte. After you upload current labels, scoring requires a separate verified label file. Clear any previous verified file when switching to new data.

### Input file formats

All files are CSVs **without a header row**. Each customer must be in the same position in every file. Customer *i* is:

- column *i* of the voltage and power files
- line *i* of the customer ID file
- row *i* of the coordinate file
- entry *i* of the transformer label file

The model checks dimensions and customer ID uniqueness before running. It cannot detect a different customer order in files with matching dimensions. Include at least two customers and 385 time steps for a full window of 384 voltage differences.

**Voltage, real power and reactive power files.** Each row is one time step and each column is one customer. All three files must have the same number of rows and columns. Voltages must be in volts, not per unit. Each customer's average voltage is matched to the nearest of 120 V, 240 V or 7,200 V. The run fails if the rounded average differs from that nearest level by more than 80% of it (for example, a 507 V average or a per-unit value near 1.0). Zero-volt outage readings are treated as missing. Missing readings can be left as empty cells; the demo voltage file has 4,375 of them. The demo files have 11,520 rows. Example (first values of `ami-voltage-volts.csv`):

```text
247.67053244732978,247.9814015254873,248.04338466810964,247.3189453606155,...
```

Example (first values of `ami-real-power-watts.csv`):

```text
542.9478327238178,901.852451341497,553.5699190844781,989.0825117271427,...
```

**Customer ID file.** One unique, nonempty ID per line, in column order. Leading zeros are preserved. Example from `ami-customer-ids.csv`:

```text
customer_0
customer_1
customer_2
```

**Customer coordinate file.** Two columns, one row per customer, in customer order. Distances are straight-line (Euclidean) in the file's units, and the reassignment limit is 300 of those units, so use projected coordinates such as feet or meters, not degrees. Customers who share a transformer can share a location. Example from `customer-projected-coordinates.csv`:

```text
291283.39,2237805.37
291283.39,2237805.37
291283.39,2237805.37
```

**Current and verified transformer labels.** Use one row of nonnegative integer labels per file, one label per customer. Customers on the same transformer share a label. The following values come from `transformer-assignments-with-errors.csv`.

```text
1,1,449,511,511,511,511,449,449,449,182,182,...
```

### Outputs

**Meter to Transformer Pairing Algorithm Results**

![Number of flagged transformers vs. correlation coefficient threshold](images/transformerPairing_CorrelationCoefficient.png)

This line plot shows the number of flagged transformers at each correlation coefficient threshold from 0.25 to 0.91, in steps of 0.01. A transformer is flagged at a given threshold if any two customers on it have a voltage correlation below that threshold. The text on the plot ("Total Transformers = ...") gives the number of distinct transformer labels in the current label file (74 for the demo). The screenshot comes from an earlier demo data set, so the totals in a new run may differ. The model makes its corrections at a threshold of 0.7.

**Customers Whose Transformer Labels/Groupings Have Changed.** A table, sorted by customer ID as text (so `customer_10` comes before `customer_2`), with these columns:

- `customer ID`
- `Original Transformer Labels (with Errors)`
- `Predicted Transformer Labels`

Only customers whose label changed are listed. A **negative** predicted label (-1, -2, ...) marks a new grouping. Customers with the same negative label are predicted to share a transformer, but the model does not say which physical transformer that is.

**Improvement Stats.** A one-row table with these columns:

- `Num of incorrect transformers before`
- `Num of incorrect transformers after`
- `Total transformer improvement`
- `Improvement percentage`

This table appears only when verified labels are available. If the original grouping was correct, the counts still appear and the percentage is `N/A` because the starting error count is zero.

The raw output files listed below the outputs include:

- `outputs_ChangedCustomers_M2T.csv`
- `outputs_ImprovementStats.csv` when verified labels are available
- `outputs_RankedFlaggedTransformers.csv`: the transformers flagged at the 0.7 threshold, ranked by the first threshold at which each was flagged. Lower thresholds come first, with ties in label order
- `CCThresholdSweep_NumFlaggedTrans_LINE.png`
- the full label table: `outputs_PredictedTransformerLabels.csv` for Reactive Power, or `outputsAll_M2T_NoQ.csv` for Customer LatLong. The `Actual Transformer Labels` column appears only when verified labels are available.
- pickled regression matrices (`r2AffinityMatrix.pkl`, `regRDistMatrix.pkl`, `mseMatrix.pkl` and others)

## Methodology

Both algorithms share the first three steps.

1. **Per unit and differencing.** Each customer's voltage is divided by the nearest base voltage (120, 240 or 7,200 V). The model then takes the change from one time step to the next.
2. **Correlation.** Pairwise Pearson correlation coefficients of the voltage changes are computed in windows of 384 samples. Each window excludes customers with missing or constant voltage changes. Each customer must share at least one usable window with another customer. The model takes the median correlation for each pair over its shared windows. Pairs without shared windows provide no evidence for flagging or correlation-based matching.
3. **Flagging.** The model sweeps thresholds from 0.25 to 0.91 and counts flagged transformers at each one (the plot). At the fixed threshold of 0.7, every transformer with a customer pair correlated below 0.7 is flagged. A transformer with only one customer is never flagged.
4. **Reassignment.** Only simultaneous voltage and power readings count toward a regression. A fit must have more observations than parameters, including the intercept. This requires at least six readings per pair for Reactive Power and four for Customer LatLong. If a meter under consideration has no usable fit with any other meter, check power data coverage before rerunning.
    - **Reactive Power.** For each pair of customers, a linear regression of the difference between their voltages on their real and reactive currents (P/V and Q/V) estimates the resistance and reactance "distance" between them, along with a mean squared error (MSE). The four current columns must be linearly independent after centering so the fit can estimate the reactances. Pairs whose MSE is more than 0.02 above the smallest MSE are treated as far apart.
        - On each flagged transformer, a customer that correlates with none of its labeled neighbors is either given its own new transformer or grouped with the customers within a reactance distance of 0.046.
        - If a customer agrees with only a minority of its labeled neighbors, the model looks at the nearest customer (by reactance distance) on another transformer. If that customer is 0.046 or more away, or no other transformer exists, the minority group gets a new label. Otherwise, every customer within 0.046 of the current customer gets a new shared label.
        - The majority group keeps its label.
    - **Customer LatLong.** The same pairwise regression with real current only (no reactive power) gives an MSE for each pair. A customer on a flagged transformer selects the eligible peer with the lowest MSE. Ties are broken by customer ID. A peer must have a valid regression fit, a voltage correlation of at least 0.7, and be within 300 coordinate units.

        The model resolves chains of matches together. For example, if A chooses B and B chooses C on an unflagged transformer, A and B both follow C. The distance limit applies to each direct match. Groups whose members all favor their original transformer stay together if eligible pairs connect them.

        A group that reaches an unflagged transformer keeps that label. Of the remaining groups, larger groups get first choice of the most frequent available label among their members. Groups with no remaining label get a new negative one. A customer without an eligible peer counts as a group of one. If a meter has no correlation observations with any of its recorded neighbors, the distance method leaves its assignment unchanged.

5. **Optional scoring.** When verified labels are available, the model compares each original and predicted group with the verified groups and counts incorrectly grouped transformers.

These parameters are fixed in the solver code and cannot be changed from the form:

- window of 384 samples
- correlation threshold of 0.7
- MSE margin of 0.02
- reactance threshold of 0.046
- distance limit of 300

## Assumptions and Limitations

- **Customer order matters.** Use the same customer order for all inputs. The label files identify customers by position.
- **Simultaneous data needed.** Every customer needs data at the same time steps. The demo has 11,520 time steps for 200 customers.
- **Voltage levels.** Voltages must be close to 120, 240 or 7,200 V, or the run fails.
- **Distance units.** The 300-unit distance limit assumes projected coordinates such as feet or meters. Coordinates in degrees make the limit ineffective.
- **Different output file names.** The full label table has a different name for each algorithm (see Outputs).
- **Large model folders.** The demo CSVs total about 127 MB, and they are copied into every new model.
- **No map.** There is no map output, and results are not written in a format other OMF models read.

## Related Models

- [phaseId](Models-~-phaseId.md): uses the same Sandia AMI voltage-correlation approach and data layout to find each meter's phase rather than its transformer.
- [hostingCapacity](Models-~-hostingCapacity.md): its AMI-based thermal hosting capacity option needs customer-to-transformer groupings, which this model helps check.
- [networkStructure](Models-~-networkStructure.md): an experimental, hidden model that checks feeder connectivity against node locations and voltages.
