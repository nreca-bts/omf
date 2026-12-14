## Introduction

The hosting capacity model calculates hosting capacity for DERs.

Three methods are available which can be used: <br />

* An AMI-based option or the "Model Free Hosting Capacity Analysis" ( MoHCA ) option <br />
  * Voltage-constrained and/or thermal-constrained.
* A model-based or "Traditional" circuit-based option <br />
  * Voltage-constrained and thermal-constrained
* A "Downline Load" option which provides a rough estimate of hosting capacity

Each method has its own On/Off selector, and all three are On in a new model. Methods that are On run one after another, and the results page shows a section for each. A new model uses the `nreca_secondaryTestSet` example circuit and the matching example AMI file `mohca-ami-46-meters-hourly-2014.csv`, so it can be run without uploading anything.

## Walkthrough <br />

### Defining the Inputs <br />

![ModelInputs](images/hostingCapacity_modelInputs.png)

**Input 0: Circuit** (Open Editor button; stored in `feederName1`, default `nreca_secondaryTestSet`, 88 buses, 46 loads)<br />
The model-based and downline load methods run on this circuit. The circuit is also used to draw the results map on every run, so a circuit must be present even when only the AMI-based method is On. For the AMI-based results to color the map, the `busname` values in the meter data file must match bus names in the circuit. If none match, a "Map Display Warning" is shown, and the map is hidden when the other two methods are Off.

To upload a circuit file:

1. Click "Open Editor" on hosting capacity model page.
2. Click "File" on the top left navigation bar in map interface.
3. Click "OpenDSS Conversion" to upload OpenDSS circuit file.

### AMI-Based Inputs <br />

The AMI-Based Hosting Capacity provides voltage-constrained and thermal-constrained hosting capacity results depending on given inputs.

**Input 1: Apply AMI-Based Hosting Capacity** (`runAmiAlgorithm`, default On)
Select On to run the AMI-based (model-free) hosting capacity.

**Input 2: Algorithm** (`algorithm`, default `sandia1`)

* There are two model-free algorithm options: <br />
  * Regression-Based - sandia1 <br />
  * PINN-Based - Iowa State (`iastate`) <br />
    * Iowa State uses the uploaded meter CSV to estimate voltage limits only. It requires PyTorch, installed separately.
    * Use readings on a 120 V base and one row per bus at each timestamp. Use consistent timestamps such as `2019-01-01 00:00:00+00:00`. The solver aligns readings in UTC and preserves exact bus names, including leading zeros.

**Input 3: Meter Data Input File** (`AmiDataFileName`, uploaded file name shown in `AmiUIDisplay`; default `mohca-ami-46-meters-hourly-2014.csv`: 46 buses, hourly readings for 2014)

CSV file with 5 columns: <br />

* [busname, datetime, volts reading, kWatts reading, kVAR reading]

| Input Title      | Input Datatype                                  |
| -------------    | -------------                                   |
| busname          | string                                          |
| datetime         | YYYY-MM-DDTHH:mm                                |
| v_reading        | float/decimal, must be actual not PU            |
| kw_reading       | float, avg over the measurement interval        |
| kvar_reading     | float, avg over the measurement interval        |

* Input titles must match those shown above for both model-free algorithms to run successfully.
* kW and kVAR are positive for load (consumption).
* Sandia can estimate voltage limits without `kvar_reading`. It then skips thermal limits and shows a warning.
* Iowa State requires finite voltage, kW and kvar readings. Each quantity must vary across the dataset for normalization. A constant kvar column, including all zeros, cannot replace missing measurements.
* Use at least one year of readings for a study, for example 8,760 hourly readings or 35,040 readings at 15-minute intervals. Iowa State accepts shorter windows for testing. Results cover only the supplied timestamps.

#### Example of .csv input file (sandia1): <br />

```text
busname,datetime,v_reading,kw_reading,kvar_reading
bus1,2019-01-01T00:00,124.8201353,3.907200098,0.712799966
bus1,2019-01-01T00:15,124.589564,4.658400059,0.686399996
bus1,2019-01-01T00:30,124.6299914,4.963200092,1.051200032
```

#### Example of .csv input file (Iowa State): <br />

```text
busname,datetime,v_reading,kw_reading,kvar_reading
bus1,2019-01-01 00:00:00+00:00,124.8201353,3.907200098,0.712799966
bus1,2019-01-01 01:00:00+00:00,124.589564,4.658400059,0.686399996
bus1,2019-01-01 02:00:00+00:00,124.6299914,4.963200092,1.051200032
```

#### Additional Model-Free Inputs for Further Specifications - sandia1 algorithm ONLY

The sandia1 algorithm has the option to return both voltage and thermal constrained hosting capacity algorithms
<br />

If the user does not input kvar_readings thermal constrained hosting capacity will not be calculated.

**Input 4 - Load Power Factor (pu)** (`load_pf_est`, default 1.0) := If no reactive power ( kvar_reading ) is available in the dataset, a power factor can be included to help calculate voltage-constrained hosting capacity. This has no impact in thermal-constrained hosting capacity since that will not be calculated if kvar_reading is not present.
It is estimated that the percentage of error from lack of reactive power and assumed power factor is that of the power factor. i.e. if missing reactive power and given load power factor is 0.9 - the results are 90% accurate.<br />
**Input 5 - DG Inverter Setting** (`dgInverterSetting`, default Constant Power Factor) := Calculate hosting capacity based on the assumption DG is either at a fixed power factor (Constant Power Factor) or following a volt-VAR curve (volt-VAR).<br />
**Input 6 - DG Power Factor** (`derPF`, default 1.0) := Power factor of the DG output, used with Constant Power Factor. The value must be between 0 and 1; a negative value or a value above 1 stops the run with the error "DG Power Factor must be between 0 and 1".<br />
**Input 7 - volt-VAR Setting** (`vvPoints`, default `0.8,0.44,0.92,0.44,0.98,0,1.02,0,1.08,-0.44,1.2,-0.44`) := Points on the volt-VAR response curve, as voltage (pu) and reactive power (pu) pairs. Only needed when DG Inverter Setting is set to volt-VAR. Default provided. (x1,y1,x2,y2,x3,y3,...) Note: commas in between values, no spaces in between commas. If volt-VAR is selected, the curve replaces the DG Power Factor input.<br />
**Input 8 - Overload Constraint** (`overloadConstraint`, default 1.2) := Multiple of the transformer kVA rating allowed for reverse power flow (1.2 = 120%). Required for thermal-constrained hosting capacity.

**Input 9 - XF Lookup Table** (optional; `xfLookupDataFileName`, uploaded file name shown in `xfLookupUIDisplay`; default `transformer-impedance-lookup-template.csv`) := table of known service transformer kVA ratings and impedances, used for thermal-constrained hosting capacity. The default file contains only the header row; a file with no data rows is treated as not given, and the algorithm then uses its own generic table. Formatting:

| Input Title      | Input Datatype                               |
| -------------    | -------------                                |
| kVA              | int                                          |
| R_ohms_LV        | float                                        |
| X_ohms_LV        | float                                        |

##### Example of .csv input file for xf_lookup table: <br />

```text
kVA,R_ohms_LV,X_ohms_LV
5,0.164960640000000,0.167040000000000
10,0.0757440000000000,0.0952704000000000
15,0.0398380218181818,0.0702541963636364
```

**Input 10 - Customer Transforming Pairing Available** (`custTransPairingPresent`, default Compute)
Customer to Transformer Pairing information is required for thermal-constrained hosting capacity. There are three options for this requirement. The form enables only the inputs that the selected option uses; disabled inputs are not saved with the model.

* Not Available := If user does not have the required data for this pairing, Not Available is an option. The sandia1 algorithm will only return voltage-constrained hosting capacity results
* Compute := The Hosting Capacity model will compute the pairing and automatically use that output for thermal-constrained hosting capacity.
  * This requires inputs 11, 12, and 13.
* Completed := If user has completed customer to transformer pairing information already they can upload it and the model will use that data.
  * Input 14

**Input 11 - Num of Transformers in System** (`numOfXfmrs`, default 12) := Must be a whole number. Entering 0 means the count is unknown: the pairing is then computed without a transformer count and without bus coordinates (Input 12 is treated as False and Input 13 is not used), and a "Num of Transformers Note" is shown. <br />
**Input 12 - Exact Num of Transformers** (`exactXfmrs`, default False) := Choose True to require the supplied count or False to use it as an inclusive minimum. Computed groups are estimates and can vary across runs. The model reports an error if no candidate grouping meets the count. Choose Completed if the actual customer assignments are known.<br />
**Input 13 - Bus Coords** (`busCoordsDataFileName`, uploaded file name shown in `busCoordsUIDisplay`; default `secondary-feeder-bus-coordinates.csv`, 46 rows) := Customer bus coordinates used to calculate the transformer-customer pairing. In Compute mode this file is always used unless Input 11 is 0. Supply one coordinate pair for each exact meter ID, preserving any leading zeros. The pairing algorithm matches coordinates by ID and aligns readings by timestamp before comparing voltage changes. Each meter must have one reading at every timestamp used for pairing.

| Input Title      | Input Datatype                               |
| -------------    | -------------                                |
| busname          | string                                       |
| X                | float                                        |
| Y                | float                                        |

##### Example of .csv input file for transformer & Customer bus coords: <br />

```text
busname,X,Y
bus1,0.15,0.435
bus2,0.33,0.44
```

**Input 14 - Completed Transformer Labeling Info** (`completed_xfmrCustDataFileName`, uploaded file name shown in `completed_xfmrCustUIDisplay`; default `transformer-customer-pairing-template.csv`) := If transformer-customer pairing has already been completed, you can input the completed results here and Inputs 11-13 won't be used. The default file contains only the header row. If the file has no data rows, only voltage-constrained hosting capacity is calculated and a warning is shown. The [TransformerPairing](Models-~-transformerPairing.md) model in the OMF provides a way to get pairing results, but its output files use a different layout and must be converted to the columns below before upload.

| Input Title               | Input Datatype                               |
| -------------             | -------------                                |
| busname                   | string                                       |
| Transformer Index         | int                                          |
| X                         | float                                        |
| Y                         | float                                        |

##### Example of .csv input file for completed transformer customer pairing <br />

```text
busname,Transformer Index,X,Y
bus1,1,0.15,0.435
bus2,2,0.33,0.44
```

### Model-Based Inputs <br />

**Apply Model-Based Hosting Capacity** (`runModelBasedAlgorithm`, default On) := Select On to run the model-based (OpenDSS) hosting capacity on the circuit.

**Maximum kW Tested** (`modelBasedHCMaxTestKw`, default 50000 kW) := The largest generator size tried at each bus. Must be a whole number. If no violation occurs at this size, the bus is reported at this value even though its true hosting capacity may be higher.

**Test Inverter Control** (`inverterControl`) applies only to the added OpenDSS trial generator. The default, `fixed`, preserves unity power factor for existing studies. **Inverter kVA / Available kW** (`inverterKvaRatio`, default 1.1, range 1–2) sizes the inverter for each trial with voltage controls enabled.

- **Volt–VAR** (`voltVar`) uses the IEEE 1547-2018 Category B curve. It supplies 44% of rated kVA as kvar below 0.92 pu, decreases linearly to zero at 0.98 pu, remains zero through 1.02 pu and increases absorption linearly to 44% at 1.08 pu and above.
- **Volt–watt** (`voltWatt`) reduces available active power linearly from 100% at 1.06 pu to an assumed 20% at 1.10 pu and above. This mode uses zero kvar. Its response begins above the 1.05 pu limit, so it alone cannot clear an overvoltage at a feasible operating point.
- **Volt–VAR and volt–watt** (`voltVarWatt`) applies both curves. Reactive power has priority within the apparent power rating.

Each controlled trial measures line-to-line voltage on delta services and phase-to-neutral voltage on wye services. It iterates OpenDSS on the mean of these local voltages until the requested change in complex power is within 0.001% of available kW. The voltage screen still checks individual phases throughout the circuit. A trial that fails to settle within 30 solves leaves the bus in the list of unsolved buses. To compare controls, run the same feeder and maximum kW first with unity power factor and then with volt–VAR. Compare both the voltage and thermal flags because reactive absorption can raise current.

### Downline Load Inputs <br />

**Apply Downline Hosting Capacity Algorithm** (`runDownlineAlgorithm`, default On) := Select On to run the downline load estimate. The algorithm relies on the circuit; no other inputs are needed.

## Defining the Outputs:

### Warnings and Notes

These appear at the top of the results page when they apply:

* **Model-Free Hosting Capacity Analysis Warning**: Sandia received no reactive power data and calculated voltage limits only. Iowa State requires reactive power data.
* **Map Display Warning**: no `busname` in the meter data file matches a bus in the circuit, so the AMI-based results cannot color the map.
* **Num of Transformers Note**: Num of Transformers in System was 0 (see Input 11).
* **Customer to Transformer Pairing Note**: pairing was set to Not Available, so no thermal-constrained AMI-based results are given.
* A second **Map Display Warning** title is also used when Completed was selected but the completed labeling file had no data rows. Despite the title, this warning is about thermal results, not the map.

### Hosting Capacity Map

Map view of the given circuit with buses colored by hosting capacity. The map is drawn whenever any method runs, unless the only method that ran is AMI-based and none of its buses match the circuit. When the map opens it is colored by the AMI-based `min_allowed_kW` if that method ran, otherwise by the model-based `max_kw`, otherwise by the downline `kw`. The other results can be selected from the map's coloring menu. If all three methods are Off, nothing is calculated and the map area is empty. Each run rebuilds the map using only the selected methods.
![HCMap](images/hostingCapacity_resultsMap.png) <br />

### Model-Free Outputs

The runtime of the AMI-based calculation (hours:minutes:seconds.milliseconds) is shown first.

A distribution (histogram) of the voltage hosting capacity, and of the thermal hosting capacity when it was calculated, from the MoHCA algorithm based on AMI data.
![Distribution](images/hostingCapacity_modelFreeDistribution.png) <br />

A graph of the voltage and thermal hosting capacity by bus computed by MoHCA algorithm based on AMI data. Additional bar specifies the maximum hosting capacity for that bus.
The maximum hosting capacity is determined by the minimum between the voltage and thermal HC results.
![MoCHAByBus](images/hostingCapacity_modelFreeByBus.png) <br />

Data table of value outputs from the MoHCA algorithm based on AMI data. Columns: `busname`, `min_allowed_kW`, `voltage_cap_kW` and, when thermal results were calculated, `thermal_cap_kW` (all in kW). In a voltage-only run, `min_allowed_kW` equals `voltage_cap_kW`. For a combined run, the report matches the current voltage and thermal results by the exact bus name, including leading zeros. A missing, nonnumeric, negative or nonfinite limit makes the combined limit unknown. The table displays **Unknown**, the CSV leaves the value blank, and the map leaves that value uncolored. Duplicate bus names in either result file stop the run. Sandia marks a meter with `E03` in the raw voltage results when it has too few qualifying changes to fit the voltage response or no usable readings between 09:00 and 15:00. Its limit appears as **Unknown** and other meters still run. The voltage calculation checks absolute headroom at every valid daytime reading, including the first one, and accepts a unity power factor meter reporting zero kvar. Thermal impedance fits omit voltage dropouts. A transformer without usable coincident forward flow or with missing daytime power measurements has an unknown thermal limit.
![MoCHADataTable](images/hostingCapacity_AMIDataTable.png) <br />

### Model-Based Outputs

The model-based method works as follows. For every bus in the circuit that has a load, OpenDSS adds a trial generator on the energized phases at that bus. The trial uses delta when all enabled loads at a bus use delta. On a two-wire delta service it connects one generator across the two wires. Other services use wye. Unity power factor is the default. Its voltage base is set when OpenDSS creates the generator so the trial delivers the requested power on secondary networks as well as primary feeders. The first trial is 1 kW or the specified maximum if smaller. The size doubles until a violation occurs or Maximum kW Tested is reached; the size is then narrowed by bisection until the step is under 0.1 kW. A violation is an unrounded voltage above 1.05 pu on any of the three phases (ANSI C84.1 Range A) or any overloaded element reported by OpenDSS. The trial preserves explicit bus voltage bases and checks both ends of each line against its normal ampacity. Both limit flags describe the smallest tested generator size that caused a violation. Each bus is tested on its own with no other added generation. OpenDSS resolves the load buses after redirects and edits. The generation multiplier (`GenMult`) for existing resources leaves the trial generator's available kW unchanged.

The runtime of the model-based calculation is shown first.

Bar graph of the hosting capacity (`max_kw`, the largest generator size in kW that caused no violation) for each load bus, computed by the model-based or "traditional" hosting capacity calculations.
![THCBarGraph](images/hostingCapacity_modelBasedByBus.png) <br />

Data table of value outputs from the Model Based or Traditional Hosting Capacity algorithm. Columns:

* `bus`: load bus name.
* `max_kw`: hosting capacity in kW. A violation on the first trial triggers bisection down toward zero. Zero means no positive capacity was found at the search resolution.
* `reached_max`: True when a violation was found at or below Maximum kW Tested. False when no violation occurred up to Maximum kW Tested; `max_kw` then equals Maximum kW Tested and the true hosting capacity is at least that value.
* `thermally_limited`: True when the limiting violation was an overload.
* `voltage_limited`: True when the limiting violation was a voltage above 1.05 pu.
* For voltage controls, `max_kw` is the available kW at the largest feasible trial. The report and CSV also give the settled injection (`kw`, `kvar`), mean terminal voltage (`pu`), `curtailed_kw` and solver `iterations` at that size. Negative kvar means absorption. When no positive trial is feasible, the voltage is blank and the iteration count is zero.

![ModelBasedDataTable](images/hostingCapacity_modelBasedDataTable.png) <br />

### Downline Load Outputs

The downline load method converts the circuit to a directed graph. It applies device edits, enable and disable commands, and whole-terminal switch operations. It follows series reactors and capacitors and keeps the connected windings of a transformer when another winding opens. For loads specified in kVA or by energy usage, OpenDSS calculates the nominal kW. On a radial network with one source it traces branches away from that source, even if some equipment terminals are reversed. Meshed sections, islands without a source and networks with multiple sources use the entered terminal order. For each bus, it adds up the kW of every load downstream of that bus, then subtracts the kW of downstream generators, the rated kW of downstream storage, and an amount for each downstream PV system (see Limitations). The result is a rough estimate of how much generation the bus could serve locally. The buses `eq_source_bus` and `bus_xfmr` are left out.

The page shows the runtime and a table with columns `bus` and `kw` (net downstream load in kW). The note above the table reads "Load = generation - storage - pvsystem"; the value actually calculated is load minus generation, storage and PV.

![DownlineLoad](images/hostingCapacity_downlineLoadResults.png)

### Output Files

The model folder holds these result files: `outputMohcaVoltageHC.csv` (Sandia or Iowa State voltage results), `outputMohcaThermalHC.csv` (thermal results), `output_IsuXfmrCustPairing.csv` (computed customer-transformer pairing), `output_modelFreeFull.csv` (AMI-based table), `circuit.dss` and `output_tradHC.csv` (model-based input and results), `colorByModelBased.csv`, `downlineLoad.dss` and `output_downlineLoad.csv` (downline input and results), and `color.omd` (the circuit with the coloring data attached, used to draw the map) and `geoJson_offline.html` (the map page).

## Limitations

* Hosting capacity is calculated for one location at a time and is not cumulative: each bus result assumes no other new DER is added.
* Protection, fault current, substation and transmission impacts are not checked.
* The voltage limit is fixed at 1.05 pu for both the AMI-based and model-based methods.
* Model-based controls simulate steady-state inverter response. They omit dynamic response, ride-through and certification tests. The DG Power Factor and custom volt-VAR inputs under AMI apply only to the Sandia method. The search assumes a single transition from feasible to violating sizes. Discrete control changes may produce other feasible intervals.
* The model-based method runs many OpenDSS power flows per load bus, so it can take a long time on large circuits.
* The report lists buses where the circuit or trial generator failed to solve. Their limits are omitted from the chart and table. The run stops if no load bus yields a valid result.
* DG Power Factor must be between 0 and 1; a leading/lagging sign is not accepted.
* Iowa State tests 0 kW first, then adds generation at one bus in 0.5 kW steps with kvar unchanged. It reports the last step at which every predicted meter voltage at every timestamp was strictly below 1.05 pu. A prediction exactly at 1.05 pu stops the search.
* A 0 kW Iowa State result means the baseline passed and the first 0.5 kW trial reached the limit. If the baseline already reaches the limit or the search ends without a crossing, the table shows **Unknown** and the CSV leaves the limit blank.
* After the baseline check, Iowa State allows 100,000 neural network batches per bus by default. One positive trial checks all timestamps in batches of up to 200. A year of 8,760 hourly readings takes 44 batches per trial, allowing 2,272 trials through 1,136 kW. A first crossing there gives 1,135.5 kW. If all trials pass, the solver warns and leaves the result unknown. Long searches can take minutes even after training.
* The **Maximum kW Tested** form field controls only the model-based method. Python callers can set a positive trial count with `PINN_HC(..., max_steps=...)`. To search farther, select fewer buses with `nodes_selected` and request extra trials. The total number of batches for positive trials across selected buses cannot exceed 100,000 times the number of input buses. Oversized requests fail before training. Counts above 16,777,216 are also rejected because consecutive 0.5 kW steps lose precision in the model's input format.
* The downline estimate subtracts PV nameplate kW times irradiance, capped by inverter kVA times the absolute power factor when given. It ignores conversion losses and phase-specific switching.
* If a feeder already uses the name `color.omd`, the model builds its map in a temporary file and preserves the feeder. If several circuits are present, select the feeder before running the study.
* If the meter data file has the wrong format, the error message links to an old wiki page; the format is described on this page under Input 3.

## Background on Hosting Capacity Methods

Solar photovoltaic (PV) system costs are now dominated by non-hardware or “soft” costs (e.g., customer acquisition, permitting, and interconnection costs). Public-facing hosting capacity (HC) maps have been key factors to reducing solar soft costs; HC maps, like the example in Figure 1, are visual representations of the maximum amount of solar that can be installed at various locations without adverse effects on the distribution network (i.e., locational HC). These maps can enable streamlined interconnection processes and direct access to siting and permitting data for stakeholders and decision-makers.

| ![InterconnectionMap](images/hostingCapacity_map.png) |
|:--:|
| *Figure 1. Public-facing HCA map example* |

However, hosting capacity analysis (HCA) must be performed to generate the data for these maps. Conventional model-based HCA methods are time-consuming and computationally intensive, making them impractical for many utilities and co-ops; they require iterative simulations on detailed distribution system models with long computation times. The accuracy of the HC solution is dependent upon the accuracy of the models, which are prone to errors because they require highly detailed information about many different components and are typically created and maintained manually. Some examples of the various inputs required for a typical distribution network model are shown in Figure 2. 

| ![ModelBasedHCA](images/hostingCapacity_modelBased.png) |
|:--:| 
| *Figure 2. Requirements for conventional model-based HCA* |

Once the model has been created, the locational hosting capacity analysis is conducted by placing a PV system at a specific location in the model and iteratively increasing its size to determine the largest PV system that can be installed at that location without violating any operational constraints. Once the HC for that location has been calculated, the process is repeated at each location in the model. This type of locational HCA is helpful to streamline interconnection requests by determining ahead of time the maximum PV installation size for each potential location. Note that any time the system changes (e.g., due to equipment upgrades or new PV installations) the analysis would have to be re-run. Given the high computational burden, most HC maps are updated very infrequently (often just once or twice per year). Aside from being time consuming, conventional model-based HCA is highly sensitive to modeling errors.

### Model-free HCA Approach

An overview of the model-free HCA approach is shown in Figure 3. First, smart meter data from a potential PV location is passed into the model-free HCA tool. Next, data-driven algorithms are applied to calculate HC subject to voltage and thermal constraints, and an HC map can be generated and updated for that location. This process can then be repeated for all locations with smart meter data available to fill out the HC map.

| ![ModelFreeHCA](images/hostingCapacity_modelFree.png) |
|:--:| 
| *Figure 3. Model-free HCA overview* |

This approach has many advantages over conventional model-based HCA methods: 1) it does not require any grid models or power flow simulations, so it is much faster, 2) any changes to the distribution network are inherently captured in the smart meter data, meaning it is robust to phase changes, network upgrades, etc. without user intervention, 3) it captures low-voltage secondary network characteristics, which are often missing or over-simplified in utility models.  The reduced computational burden also means that HC maps can be updated more frequently to keep pace with increasing levels of interconnection requests, making it useful for streamlining behind-the-meter (BTM) PV interconnection requests. For example, model-free HCA results can be used as a screening method to fast-track approvals or flag locations that require more analysis.

The input and output requirements of the model-free algorithms are summarized in Figure 4. It is assumed that no distribution system model or topology information is known. Previously developed algorithms to determine customer phasing, transformer groupings, and secondary network information may be leveraged. Note that the MoHCA algorithms are only able to assess local impacts of the interconnection. Impacts on substation equipment, the transmission system, or on protection are outside the scope of this project. All results from MoHCA algorithms will be compared to conventional model-based HCA results for the same datasets.

| ![MohcaIO](images/hostingCapacity_mohcaIO.png) |
|:--:| 
| *Figure 4. MOHCA inputs and outputs.* |

### Algorithm Updates and Publications

#### “Improving Behind-the-Meter PV Impact Studies with Data-Driven Modeling and Analysis” [1]

This work showcases the vulnerability of model-based HC results to modeling errors, and highlights the potential improvements associated with data-driven analyses. The impacts of common modeling errors like incorrect customer phase labels or customer-transformer groupings were mostly local, affecting the HC results of nearby locations. Other modeling errors like incorrect parameters for voltage regulation equipment or simplified models of low-voltage secondary networks affected the HC results across the entire feeder.

| ![ModelBasedErrors](images/hostingCapacity_modelErrorsEx.png) |
|:--:| 
| *Figure 5. Change in HC results due to different model error scenarios.* |

#### “Conditions for Estimation of Sensitivities of Voltage Magnitudes to Complex Power Injections” [2]

Before the voltage-constrained HC can be determined, the voltage sensitivity to changes in real and reactive power at a given location must be understood. This work paper expands on the theoretical basis and algorithms for analyzing sensitivity matrices relating voltage magnitudes to active and reactive power injections. 

| ![PowerFactor](images/hostingCapacity_powerFactor.png) |
|:--:| 
| *Figure 6. Net reactive and active power injections as parameterized functions of the power factor.* |

#### “Calculating PV Hosting Capacity in Low-Voltage Secondary Networks Using Only Smart Meter Data” [3]

This paper presents a linear-regression based algorithm for calculating the voltage-constrained HC using smart meter data. A surface fit was applied to determine the coefficients of real and reactive power changes, which informed an extrapolation step that calculated the maximum PV injections. This algorithm was tested on two different smart meter datasets and was within 0.3 kW of the model-based HC results, on average.

| ![Regression](images/hostingCapacity_regression.png) |
|:--:| 
| *Figure 7. Model-free regression-based HC results compared to model-based results.* |

#### “Predicting Voltage Changes of Low-Voltage Secondary Networks Using Deep Neural Networks” [4]

In this work, a deep neural network (DNN) was trained to predict ∆V given ∆P and ∆Q. After training, the DNN was used to predict voltage impacts of PV injections to calculate V-HC. Two versions of the algorithm were developed (depending on whether customer-transformer groupings are known) and evaluated on two different test circuits. Overall, the DNN approach worked well on the smaller, less complex test cases, but struggled as the size of the feeder and the complexity increased.

| ![DNNVHC](images/hostingCapacityDNNHC.png) |
|:--:| 
| *Figure 8. DNN-based V-HC algorithm.* |

#### “A Model-free Approach for Estimating Service Transformer Capacity Using Residential Smart Meter Data” [5] (pending publication)

Before the thermal-constrained HC can be calculated for a specific location, the rating of the service transformer supplying it must be determined. This work adapts parameter estimation techniques to determine the impedance values of two nearby service transformers and then converts those to capacity ratings using a look-up table of known values. Since the topology information is unknown, geographic distance is used as a proxy for electrical distance, and multiples estimates are calculated for the same target transformer using a pair-wise estimation approach from each nearby transformer. Averaging these estimates resulted in 584/591 correct capacity predictions (98.82% accuracy).

| ![TransformerCap](images/hostingCapacity_transformerCap.png) |
|:--:| 
| *Figure 9. Example of nearby service transformers used to estimate the impedance of the target transformer. * |

### References

1. J. A. Azzolini et al., "Improving Behind-the-Meter PV Impact Studies with Data-Driven Modeling and Analysis," in 2022 IEEE 49th Photovoltaics Specialists Conference (PVSC), 2022. Available: https://www.researchgate.net/publication/361172380_Improving_Behind-the-Meter_PV_Impact_Studies_with_Data-Driven_Modeling_and_Analysis
2. S. Talkington, D. Turizo, S. Grijalva, J. Fernandez, and D. K. Molzahn, "Conditions for Estimation of Sensitivities of Voltage Magnitudes to Complex Power Injections," IEEE Transactions on Power Systems, 2023. doi: 10.1109/TPWRS.2023.3237505. Available: https://ieeexplore.ieee.org/document/10018530
3. J. A. Azzolini, M. J. Reno, J. Yusuf, S. Talkington, and S. Grijalva, "Calculating PV Hosting Capacity in Low-Voltage Secondary Networks Using Only Smart Meter Data," in IEEE Innovative Smart Grid Technologies (ISGT) North America, 2023. doi: 10.1109/ISGT51731.2023.10066372. Available: https://www.researchgate.net/publication/367078155_Calculating_PV_Hosting_Capacity_in_Low-Voltage_Secondary_Networks_Using_Only_Smart_Meter_Data
4. J. Yusuf, J. A. Azzolini, and M. J. Reno, "Predicting Voltage Changes of Low-Voltage Secondary Networks Using Deep Neural Networks," in IEEE Power and Energy Conference at Illinois (PECI), 2023. Available: https://www.researchgate.net/publication/368982378_Predicting_Voltage_Changes_in_Low-Voltage_Secondary_Networks_using_Deep_Neural_Networks
5. J. A. Azzolini, M. J. Reno, and J. Yusuf, "A Model-free Approach for Estimating Service Transformer Capacity Using Residential Smart Meter Data," in IEEE Photovoltaic Specialists Conference (PVSC), 2023. 

### About Sandia

Sandia National Laboratories is a multimission laboratory managed and operated by National Technology & Engineering Solutions of Sandia, LLC, a wholly owned subsidiary of Honeywell International Inc., for the U.S. Department of Energy’s National Nuclear Security Administration under contract DE-NA0003525.