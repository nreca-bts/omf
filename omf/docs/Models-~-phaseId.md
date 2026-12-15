## Introduction

The Phase ID model finds meters whose recorded service phase is probably wrong. Meter phases can change during transformer maintenance and load balancing. If those changes are not recorded, later load-balancing and planning studies use the wrong phases. Power-line-carrier meter reading systems can usually detect meter phase automatically, but the radio-frequency AMI systems now being widely deployed cannot.

The model groups meters whose voltage moves together over time. Meters on the same phase see similar voltage changes. Each group is then assigned the phase that most of its meters are already labelled with. The model runs offline. It uses the co-association matrix ensemble spectral clustering method developed by Logan Blakely and Matthew Reno at Sandia National Laboratories. The code is Sandia's open-source distribution-system-model-calibration package (sdsmc), vendored in `omf/solvers/sdsmc`. For the full method see the [published methodology](https://ietresearch.onlinelibrary.wiley.com/doi/pdf/10.1049/iet-stg.2019.0280) [Blakely 2020], the [accuracy comparison](https://ieeexplore.ieee.org/stamp/stamp.jsp?arnumber=9382379) [Therrien], or the [open-source code](https://github.com/sandialabs/distribution-system-model-calibration/tree/main/sdsmc/PhaseIdentification).

## Walkthrough

### Running the example

1. On the OMF home page, choose `phaseId` from the New Model menu and give the model a name.
2. The default input file is `omf/static/examples/phase-identification/sandia-ami-voltages-and-recorded-phases.csv`, Sandia's sample dataset. It holds voltage data for 200 meters (named `customer_0` to `customer_199`), with 2,880 readings per meter. Some of the meters in this file have deliberately wrong phase labels.
3. Click Run Model.

### Inputs

The inputs are under "Simulation Specs".

| Input | Default | Units | Description |
|---|---|---|---|
| AMI Meter Data (.csv file) (stored as `input_amiMeter.csv`, named in `amiMeterDataFileName`; name shown in `amiMeterDataName`) | `sandia-ami-voltages-and-recorded-phases.csv` | volts | Meter IDs, recorded phases and voltage time series. See [Input file formats](#input-file-formats). |
| Clusters (`kFinal`) | `7` | count | The number of final groups the meters are sorted into. Each group is assigned one phase. Seven is a good starting point. On feeders with voltage regulators, try 3 × (number of regulators) + 2. Values from 3 to 25 are recommended. Enter a whole number. |
| Window Size (`windowSize`) | `default` | consecutive voltage differences | Enter a positive whole number or `default` for 384 differences (four days at 15-minute intervals). |

### Input file formats

**AMI Meter Data** is a CSV file with one column per meter, or per separately metered phase, and no timestamp column.

- **Row 1:** a unique ID for each meter. These IDs appear in the results table.
- **Row 2:** the current recorded phase for each meter, as the integer `1`, `2` or `3` (phase A, B or C).
- **Rows 3 onward:** voltage magnitude readings in volts. All meters must be read at the same times, so each row is one time step. Leave a cell blank where a reading is missing.

The model treats zero-volt outages as missing before estimating each meter's base voltage. It picks whichever of 120, 208, 240, 277, 480 or 7,200 V is closest to the meter's mean reading (rounded to the nearest volt). If the mean differs from that nearest base voltage by more than 80% of it, the run stops with a request to check the voltage units and nominal levels. A meter whose readings are all blank is kept, but it cannot be analysed (see the `N/A` rows under [Outputs](#outputs)).

Example (the first rows and five columns of the example file):

```
customer_0,customer_1,customer_2,customer_3,customer_4,...
2,3,3,3,2,...
246.068647,247.746983,248.241421,247.675835,243.026172,...
247.343224,247.903942,247.790884,247.847893,244.108587,...
```

Data length:

- At least 2,880 readings per meter is recommended, which is one month of 15-minute data. A year of hourly readings (8,760 points) should also be enough.
- The method is an ensemble, so more data generally helps, especially when the data has missing values.
- The model excludes a meter from any window in which its voltage stays constant. A window needs one more reading than the number of differences. For the default, at least seven meters must have 385 complete readings in the same window.
- 15-minute readings are preferred; 30- and 60-minute readings also work.

Three-phase loads:

- If each phase of a three-phase load is metered separately, give each phase its own column, with its own ID and recorded phase.
- If a three-phase load is metered as a single value averaged across the phases, you can still include it. It cannot be matched to one phase, so expect it to get a low confidence score.

### Outputs

**Results Analysis** lists every phase that contains fewer than 5% or at least 80% of the classified meters. A missing phase is shown as 0%. If you expect all three phases, check coverage and confirm the phase of a meter in each cluster before updating records.

**Meter Phase Identification Overview:** a confusion matrix.

- Rows are the input (recorded) phase, 1 to 3, and columns are the predicted phase.
- Counts on the diagonal are meters whose recorded phase was confirmed.
- Counts off the diagonal are meters the model suggests re-phasing. For example, a count in row 1, column 2 is the number of meters recorded on phase 1 but predicted to be on phase 2.
- Meters that could not be analysed (predicted phase `-99`) are not counted in the matrix.

**Confidence Scores Overview:** a histogram of the confidence score of every analysed meter. The score is a modified silhouette coefficient, from -1 to 1. It compares how strongly a meter is grouped with the other meters in its own cluster against the nearest cluster that was assigned a different phase. Larger values mean higher confidence. Values below 0.2 should be treated as low confidence.

**Predicted Phases (Proposed Changes in Red)** lists one row per meter. A red row indicates a prediction that differs from the recorded phase.

- **customer ID**: the ID from row 1 of the input.
- **Original Phase Labels (with errors)**: the recorded phase from row 2 of the input.
- **Predicted Phase Labels**: the phase the model assigns.
- **Confidence Score**: the modified silhouette coefficient, shown as a percentage (multiplied by 100, so the 0.2 low-confidence threshold is 20%).
- **Final Cluster Label**: the cluster the meter was placed in.

Meters that could not be analysed appear at the end of the table. Their prediction, cluster and confidence are shown as `N/A`. The summary counts these meters separately from proposed changes. The raw CSV uses `-99` for unavailable values.

**Raw output files:**

- `outputs_PI_CAEns.csv`, which holds the table data with the raw confidence scores.
- `output-conf-matrix.png`, the confusion matrix.
- `ModifiedSC_HIST.png`, the confidence histogram.
- `input_amiMeter.csv`, the input CSV.
- `allInputData.json` and `allOutputData.json`, the saved inputs and outputs.

## Methodology

1. **Convert to per unit.** Each meter's voltages are divided by the base voltage nearest its mean: 120, 208, 240, 277, 480 or 7,200 V.
2. **Filter bad data.** Readings at or above 1.1 pu, or at or below 0.8 pu, are treated as missing.
3. **Take differences.** Each time series becomes the change in voltage from one reading to the next.
4. **Cluster each window.** The data is split into consecutive windows of Window Size voltage differences. In each window, meters with missing or entirely constant voltage readings are left out. The remaining meters are grouped by spectral clustering four times, with 6, 12, 15 and 30 clusters. A clustering is skipped when there are not more meters than clusters.
5. **Build the co-association matrix.** The model counts how often each pair of meters lands in the same cluster, across all windows and all four clusterings.
6. **Find the final clusters.** Spectral clustering of the co-association matrix gives Clusters (`kFinal`) final groups.
7. **Assign phases.** Each final group is assigned the most common original phase label among its meters. If two or more phases tie for the highest count, the group gets no prediction.
8. **Score confidence.** A modified silhouette coefficient is computed for each meter from the co-association matrix (distance = 1 - co-association). Distances use only pairs that appeared together in a clustering. The within-cluster mean excludes the meter itself. The comparison uses the nearest cluster assigned a different phase. No observed peers, no observed alternative phase or two zero distances give a score of zero.
9. **Omit meters with no data.** Meters without a clustering window or with tied votes get the value -99.

## Assumptions and Limitations

- **The predicted phase depends on the existing labels.** The model assumes most of the original labels in each group are correct. If half or more of a group is mislabelled, its predicted phase will be wrong, even though the grouping itself should still be right. To confirm the actual phasing, field-verify the phase of one meter in each cluster (see the Final Cluster Label column).
- **Ground truth and phase counts are not used.** The model has no input for ground-truth labels or for the number of phases per meter, so it reports no accuracy figure.
- **Regulator-heavy feeders.** Sandia's sensor-based method for feeders with voltage regulators [Blakely 2021] is not used. Feeders with regulators are handled only by raising Clusters.
- **The model ignores the time stamps of readings.** All columns must already be aligned in time.
- The model needs no internet access.

## Related Models

- [transformerPairing](Models-~-transformerPairing.md): uses the same Sandia sdsmc package and similar AMI voltage data to find which transformer each meter is connected to.
- [phaseBalance](Models-~-phaseBalance.md): studies phase unbalance on a feeder, which depends on correct meter phase assignments.

## References

[Therrien] Therrien, Francis, Logan Blakely, and Matthew J. Reno. ["Assessment of Measurement-Based Phase Identification Methods."](https://ieeexplore.ieee.org/stamp/stamp.jsp?arnumber=9382379) IEEE Open Access Journal of Power and Energy 8 (2021): 128-137.

[Blakely 2021] Blakely, Logan, et al. ["Leveraging Additional Sensors for Phase Identification in Systems with Voltage Regulators."](https://www.researchgate.net/profile/Matthew-Reno-2/publication/350845178_Leveraging_Additional_Sensors_for_Phase_Identification_in_Systems_with_Voltage_Regulators/links/6075a128a5c0b34b72ace9cc/Leveraging-Additional-Sensors-for-Phase-Identification-in-Systems-with-Voltage-Regulators.pdf) 2021 IEEE Power and Energy Conference at Illinois (PECI). IEEE, 2021.

[Blakely 2020] Blakely, Logan, and Matthew J. Reno. ["Phase identification using co-association matrix ensemble clustering."](https://ietresearch.onlinelibrary.wiley.com/doi/pdf/10.1049/iet-stg.2019.0280) IET Smart Grid 3.4 (2020): 490-499.

[Pena] Pena, Bethany D., Logan Blakely, and Matthew J. Reno. ["Parameter tuning analysis for phase identification algorithms in distribution system model calibration."](https://ieeexplore.ieee.org/document/9446218) 2021 IEEE Kansas Power and Energy Conference (KPEC). IEEE, 2021.

[Short] Short, Tom. (2013). [Advanced Metering for Phase Identification, Transformer Identification, and Secondary Modeling](http://distributionhandbook.com/papers/ieee_smart_grid_tshort_AMI_for_phase_identification_accepted_draft_2012-07-11.pdf). IEEE Transactions on Smart Grid. 4. 651-8. 10.1109/TSG.2012.2219081.

[Padullaparti] Padullaparti, Harsha, Santosh Veda, Surya Dhulipala, Murali Baggu, Tom Bialek, and Martha Symko-Davies. 2019. [Considerations for AMI-Based Operations for Distribution Feeders: Preprint](https://www.nrel.gov/docs/fy19osti/72773.pdf). Golden, CO: National Renewable Energy Laboratory. NREL/CP-5D00-72773.
