# Overview
The Distributed Energy Resource (DER) Interconnection model carries out the key modelling and analysis steps involved in a DER impact study including Load Flow computations, Short Circuit Analysis, and Effective Grounding Screenings. This analysis is presented in a static point-of-view of a 24hr simulation period, and not as a time series analysis.

All power flow and fault calculations are done with GridLAB-D. The model runs GridLAB-D 20 times: for each of 2 load conditions (peak and minimum) and each of 2 DER states (on and off) it runs 1 power flow plus 4 fault cases (SLG-A, SLG-B, SLG-C and TLG). The simulation uses the start and stop times of the feeder's clock, and results are read at a single point in time.

## Feeder requirements

- The **Added System Name** must be a GridLAB-D `solar` object whose `parent` is an `inverter`. The model switches both the solar object and its inverter `ONLINE`/`OFFLINE` for the DER on/off cases.
- The **Generation Breaker Name** must be a link object (for example a fuse). Its `to` node is used as the point of interconnection (POI).
- The **Generation Step-up Transformer Name** must be a link object; it is used only as a current measurement point.
- The feeder must contain at least one `meter` or `triplex_meter`, otherwise the fault runs stop with the error "No meters detected on the circuit".
- The feeder must have a clock with a start and stop time.

In the default **Olin Barre Geo Modified DER** feeder, `addedDer` is a 2500 sf solar object (efficiency 0.2, phase C) whose parent is `inverter171927`, `addedDerStepUp` is the step-up transformer, and `addedDerBreaker` is a fuse whose `to` node `node171921` is the POI.

# Walkthrough 
The inputs to the model are used to identify the locations at which to induce faults, as well as the conditions under which to perform the analysis. The pre-assigned values in the inputs are default values that are expected to be updated by the user. The Olin Barre Geo Modified DER public feeder has been setup to run with this model, but the user can utilize their own model if they choose.

![inputs](./images/derInterconnection_modelInput.png)

The screenshot above is from an older version of the model. Some labels and defaults have changed since; the list below gives the current labels and defaults.
 
Once a feeder has been selected, the user must identify the added DER in the feeder with respect to which the analysis will be run, and copy its name property from the editor to the **Added System Name** input box. Similarly, the user must identify the transformer and the fuse for the added DER and populate the **Generation Step-up Transformer Name** and the **Generation Breaker Name** inputs respectively. 

The defaults for these three names are `addedDer`, `addedDerStepUp` and `addedDerBreaker`, which match the default feeder.

The **Added System Insolation (W/sf)** input (`newGenerationInsolation`, default 30) controls the output of the added solar system. Values greater than 1000 are converted to 1000 and values lower than 0 are converted to 0. Despite the W/sf label, the model does not use the value as an insolation in W/sf: it divides the value by 1000 and sets the result as the solar object's `shading_factor`. Before running, the model deletes the feeder's climate object (any object with a `tmyfile`) and the `schedules.glm` include, so GridLAB-D's solar object sees a fixed default irradiance, and the shading factor scales it. A value of 1000 therefore gives full output under those conditions, and the default of 30 gives about 3% of it. To study the DER at a realistic output level, enter the fraction of full output you want times 1000 (for example 800 for 80%).

The **Max Line loading (% rating)** input (`thermalThreshold`, default 100) is the line loading, as a percentage of the link's continuous rating, at or above which values are highlighted as violations in the results.

**Max Voltage Flicker (%)** (`flickerThreshold`, default 2) is the difference between the DER on and DER off voltages as a percentage of the DER on voltage, at or above which values are highlighted as violations in the results.

**Max Tap Position Difference** (`tapThreshold`, default 2) is the difference in regulator tap position between the DER on and DER off scenarios at or above which values are highlighted as violations.

**Max Fault Current Difference (%)** (`faultCurrentThreshold`, default 10) is the absolute difference between pre-fault and post-fault current as a percentage of pre-fault current, at or above which values are highlighted as violations in the results.

**Max Fault Voltage at POI (%)** (`faultVoltsThreshold`, default 138) is the post-fault voltage at the POI as a percentage of the pre-fault voltage, at or above which values are highlighted as violations.

The **Peak Load (.csv file)** (`peakLoadData`) and **Min Load (.csv file)** (`minLoadData`) uploads are optional. Each file has no header, and each row is an object key from the .omd feeder tree (the numeric key of the object, not its name), a comma, and a new load value, for example:

```
1234,1500.5
1235,980.0
```

The model writes each value into that object's `power_12` property (the load on a triplex node). The model splits the file text on Windows-style line breaks (CRLF, `\r\n`) only. Browsers normally convert line breaks to CRLF when the input form is submitted, so a file uploaded through the model page is usually read correctly whatever its line endings; text that reaches the model with LF-only line breaks is read as a single row. A key that is not in the tree stops the run with an error. Values from a Peak Load file stay in the feeder for the minimum load runs, so a generated minimum load is based on them. There is no example load file in the repository.

If no peak load file is provided, the loads already in the feeder are used as the peak load. If no minimum load file is provided, the model computes a minimum load for every `triplex_node` that has a `power_12` value as (peak load / 3) + noise, where the noise is the peak load times 10% times a random number drawn from a triangular distribution between -1 and 1 (centered on 0). Other load objects are not changed. The noise is not seeded, so results for the minimum load case vary slightly from run to run.

**Display Format** (`layoutAlgorithm`, default Force Directed) sets how the circuit maps are drawn. Geospatial uses the coordinates from the feeder editor. Force Directed spaces the circuit elements evenly using a layout algorithm, which is useful for circuits without location data.

The Load Flow Analysis radio buttons determine the scenario for which the load flow plots will be generated.

# Model Results

![load flow plots](./images/derInterconnection_loadFlowPlots.png)

**Load Flow Analysis:** Circuit maps of Voltage, Current, and Line Loading values under all combinations of the DER (on/off) and load type (peak/minimum) settings, as well as the Flicker values under the two load types. The user can toggle between the load flow scenarios using the radio buttons, and toggle between maps by clicking on the Voltage, Current, Line Loading and Flicker tabs. On the Voltage map each node's voltage is shown on a 120 V base (node voltage / nominal voltage x 120); nodes above 126 V are outlined in red and nodes below 114 V are outlined in orange. The Flicker map is the same for DER on and DER off, because flicker compares the two.

![max and min volts](./images/derInterconnection_maxMinVolts.png)

**Maximum and Minimum Voltages:** Max and Min voltages (V) as well as the corresponding location under all four DER and Load combinations. Each node's voltage is the average of its non-zero phase voltage magnitudes.

![max flicker](./images/derInterconnection_maxFlicker.png)

**Maximum Voltage Flicker when DER is turned off:** Max flicker (%) and flicker location under the 2 different loads. Flicker is computed as 100*(1-(DER off volts/DER on volts)). The search for the maximum starts at 0, so if no node has a positive flicker value the table shows 0.00 with an empty location.

![volt table](./images/derInterconnection_volts.png)

**Voltage Values:** Voltage values at every node in the feeder under all four DER and Load combinations. Percent change reflects the change from the nominal value as a percent of the nominal value. Voltage values non-compliant with ANSI C84.1 Range A Service voltages are displayed in red. In the code this means a voltage at or above 1.05 times nominal, or at or below 0.95 times nominal for nodes with a nominal voltage of 600 V or less (0.975 times nominal for nodes above 600 V).

![flicker table](./images/derInterconnection_flicker.png)

**Voltage Flicker when DER is turned off:** Voltage flicker at every node in the feeder under the two load conditions. Flicker is computed as 100*(1-(DER off volts/DER on volts)). Negative values mean the voltage when the DER was turned off were higher than when the DER was on. Flicker values greater than or equal to the input **Max Voltage Flicker** are displayed in red.

![thermal loading table](./images/derInterconnection_thermal.png)

**Line Loading:** Line loading at each link in the feeder under all four DER and Load combinations, computed as the largest phase current magnitude divided by the link's `continuous_rating`, in percent. Values greater than or equal to the input **Max Line loading (% rating)** are displayed in red.

![regulator power flow table](./images/derInterconnection_reversePowerFlow.png)

**Regulator Power Flow:** Power flow values at each regulator in the feeder under all four DER and Load combinations. The power is the sum of the phase current magnitudes (A) times the average of the from and to node voltages (V), divided by 1000, so it is an apparent-power magnitude in roughly kVA; the table does not show a unit. Regulators whose GridLAB-D `flow_direction` reports reverse flow on any phase (AR, BR or CR) are displayed in red. This table and the Tap Changes table are empty if the feeder has no regulators.

![tap changes table](./images/derInterconnection_tapChanges.png)

**Tap Changes:** Tap positions for each regulator phase (tapA, tapB, tapC) under both load conditions as well as the difference in position between DER on and DER off scenarios. Difference greater than or equal to the input **Max Tap Position Difference** are displayed in red.

![short circuit tables](./images/derInterconnection_shortCircuit.png)

**Short Circuit Analysis:** Faults are induced at the user provided **Generation Breaker Name** under all four DER and Load combinations for all 3 single line-to-ground faults (SLG-A, SLG-B, SLG-C) and the triple line-to-ground fault (TLG). The fault starts 1 second after the simulation start time. Two tables show the resulting current (sum of phase current magnitudes) measured at the breaker (DER Breaker Fault Current) and at the **Generation Step-up Transformer Name** (DER Transformer Fault Current), with DER on, DER off, and the difference (DER on minus DER off). No fault is placed at the transformer.

![fault current table](./images/derInterconnection_faultCurrent.png)

**Fault Current Violations with DER On:** Fault current values at every link in the feeder under both load conditions with the DER on for all 3 Single line-to-ground faults (SLG) and the triple line-to-ground faults (TLG) as well as the percent change in pre-fault and post-fault conditions. Faults are induced at the user provided **Generation Breaker Name**. The pre-fault current is from the DER on power flow run for the same load condition. If the pre-fault current at a link is 0, its percent change is reported as 0. Fault current percent changes greater than or equal to the user provided input **Max Fault Current Difference** are displayed in red. 

![fault volts at POI table](./images/derInterconnection_groundingScreening.png)

**Effective Grounding Screening:** Voltage at the point of interconnection (POI, the `to` node of the **Generation Breaker Name**) under all four DER and Load combinations for all 3 single line-to-ground faults (SLG) and the triple line-to-ground fault (TLG). The table shows the pre-fault voltage, the post-fault voltage, and the post-fault voltage as a percentage of the pre-fault voltage. Faults are induced at the user provided **Generation Breaker Name**. Post-fault percentages greater than or equal to the user provided input **Max Fault Voltage at POI** are displayed in red.

**Raw Input and Output Files:** The model folder contains the map images (`*Chart.png`) and the GridLAB-D input and output files from the last run.

# Limitations

- The analysis is a single static snapshot at the feeder's clock time, not a time series.
- Only a solar DER (a `solar` object with an `inverter` parent) is supported, and faults are placed at one location, the DER breaker.
- "Flicker" here is the steady-state voltage change when the DER trips offline. It is not an IEEE 1453 short-term or long-term flicker severity (Pst/Plt) calculation.
- Node voltages are averaged over the non-zero phases. The effective grounding screen therefore uses the phase-averaged POI voltage rather than the highest unfaulted-phase voltage, and its table also includes the TLG fault.
- Links without a `continuous_rating` are given a rating of 10^9 A, so they show about 0% line loading.
- The Current and Line Loading maps pass link (edge) values to the node coloring. Because link names and node names differ in most feeders, nodes on these maps usually fall back to a single default color and the maps do not show current or loading differences. Use the Line Loading and fault current tables for those values.
- When no minimum load file is supplied, the generated minimum load needs a plain number in each triplex node's `power_12`. Feeders that store loads as complex numbers (for example `123.4+56.7j`) fail with an error unless a Min Load file is provided. The generated minimum load is random, so results vary between runs.
- The Peak and Min Load files are split on CRLF line breaks only. If the stored file text has LF-only line breaks (for example after editing `allInputData.json` by hand), it is read as a single row and produces an invalid GridLAB-D model.
- The **Added System Insolation (W/sf)** value acts as a shading factor (value / 1000), not as an insolation in W/sf (see the input description above).