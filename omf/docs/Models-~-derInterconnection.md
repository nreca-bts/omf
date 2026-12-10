# Overview
The Distributed Energy Resource (DER) Interconnection model carries out the key modelling and analysis steps involved in a DER impact study including Load Flow computations, Short Circuit Analysis, and Effective Grounding Screenings. The analysis is a set of static snapshots, at peak and minimum load with the DER on and off, and not a time series analysis.

The model takes a GridLAB-D feeder, converts it to an OpenDSS circuit with the OMF's GridLAB-D-to-OpenDSS converter (`omf/solvers/opendss/gldToDss.py`, the one the voltageDrop model uses), and solves every power flow and fault in OpenDSS; GridLAB-D itself is not run. For each of 2 load conditions (peak and minimum) and each of 2 DER states (on and off) it solves 1 power flow plus 1 fault for each fault type at the POI: a single line-to-ground fault (SLG) on each phase of the breaker, and a fault on all of its phases (TLG). That is 12 solves for a single-phase POI and 20 for a three-phase one, plus one more per scenario when a regulator moves its taps (see Tap Changes). Each solve is a snapshot of the circuit as GridLAB-D 4.0 has it at its first time step, so the feeder's clock is not used.

## Feeder requirements

- The **Added System Name** must be a GridLAB-D `solar` object whose `parent` is an `inverter` of a type other than `FOUR_QUADRANT`, in the default `CONSTANT_PF` mode, with the solar object's default orientation and power model. The model switches both the solar object and its inverter `ONLINE`/`OFFLINE` for the DER on/off cases. Other solar objects in the feeder with such an inverter get the same kind of output; other inverters keep the output (`VA_Out`, or `P_Out` and `Q_Out`) the feeder sets, and the converter leaves out those without one.
- The **Generation Breaker Name** must be a link object (for example a fuse). Its `to` node is used as the point of interconnection (POI), and its phases are the phases faulted there.
- The **Generation Step-up Transformer Name** must be a link object; it is used only as a current measurement point.
- The feeder must have no `house` objects, which OpenDSS cannot model; the run stops with an error giving their number. As in the voltageDrop model, the converter leaves out generation whose output the feeder does not set (for example batteries, and wind and diesel generators), and takes a load written as a schedule or player value times a scale (`NAME*scale`) with NAME at 1.0; the notes above the results list each such warning.
- A regulator whose taps GridLAB-D moves at its first time step must be one the model follows (see Tap Changes); for any other, the run stops with an error naming the regulator and the setting to add.

In the default **Olin Barre Geo Modified DER** feeder, `addedDer` is a 2500 sf solar object (efficiency 0.2, phase C) whose parent is `inverter171927`, `addedDerStepUp` is the step-up transformer, and `addedDerBreaker` is a fuse whose `to` node `node171921` is the POI.

# Walkthrough 
The inputs to the model are used to identify the locations at which to induce faults, as well as the conditions under which to perform the analysis. The pre-assigned values in the inputs are default values that are expected to be updated by the user. The Olin Barre Geo Modified DER public feeder has been setup to run with this model, but the user can utilize their own model if they choose.

![inputs](./images/derInterconnection_modelInput.png)

The screenshot above is from an older version of the model. Some labels and defaults have changed since; the list below gives the current labels and defaults.
 
Once a feeder has been selected, the user must identify the added DER in the feeder with respect to which the analysis will be run, and copy its name property from the editor to the **Added System Name** input box. Similarly, the user must identify the transformer and the fuse for the added DER and populate the **Generation Step-up Transformer Name** and the **Generation Breaker Name** inputs respectively. 

The defaults for these three names are `addedDer`, `addedDerStepUp` and `addedDerBreaker`, which match the default feeder.

The **Added System Insolation Setting** input (`newGenerationInsolation`, default 30) controls the output of the added solar system. Values greater than 1000 are converted to 1000 and values lower than 0 are converted to 0. The value is not an insolation in W/sf: the model divides it by 1000 and sets the result as the solar object's `shading_factor`, as the model's GridLAB-D version did, and gives the solar object the output GridLAB-D 4.0 gives it with its built-in weather (no weather file). The shading factor scales the direct sunlight on top of the diffuse and reflected sunlight, so the sunlight on the panel is 97 W/sf at 0, 100 W/sf (about full sun) at the default of 30, and 190 W/sf at 1000. For the default 2500 sf DER (efficiency 0.2, PWM inverter) that is 39.28 kW, 40.39 kW and 76.14 kW of AC output.

The **Max Line loading (% rating)** input (`thermalThreshold`, default 100) is the line loading, as a percentage of the link's continuous rating, at or above which values are highlighted as violations in the results.

**Max Voltage Flicker (%)** (`flickerThreshold`, default 2) is the difference between the DER on and DER off voltages as a percentage of the DER on voltage, up or down, at or above which values are highlighted as violations in the results.

**Max Tap Position Difference** (`tapThreshold`, default 2) is the difference in regulator tap position between the DER on and DER off scenarios at or above which values are highlighted as violations.

**Max Fault Current Difference (%)** (`faultCurrentThreshold`, default 10) is the change the DER makes to a link's current during a fault at the POI, as a percentage of that link's current with the DER off, at or above which values are highlighted as violations in the results.

**Max Fault Voltage at POI (%)** (`faultVoltsThreshold`, default 138) is the highest phase voltage at the POI during a fault as a percentage of the pre-fault voltage, at or above which values are highlighted as violations.

The **Peak Load (.csv file)** (stored as `input_peakLoad.csv`) and **Min Load (.csv file)** (stored as `input_minLoad.csv`) uploads are optional. Each file has no header, and each row is an object key from the .omd feeder tree (the numeric key of the object, not its name), a comma, and a new load value, for example:

```
1234,1500.5
1235,980.0
```

The model writes each value into that object's `power_12` property (the load on a triplex node). Windows and Unix line breaks both work. A key that is not in the tree stops the run with an error. Values from a Peak Load file stay in the feeder for the minimum load runs, so a generated minimum load is based on them. There is no example load file in the repository.

If no peak load file is provided, the loads already in the feeder are used as the peak load. If no minimum load file is provided, the model computes a minimum load for every `triplex_node` that has a `power_12` value as (peak load / 3) + noise, where the noise is the peak load times 10% times a random number drawn from a triangular distribution between -1 and 1 (centered on 0). Other load objects are not changed. The noise is not seeded, so results for the minimum load case vary slightly from run to run.

**Display Format** (`layoutAlgorithm`, default Force Directed) sets how the circuit maps are drawn. Geospatial uses the coordinates from the feeder editor. Force Directed spaces the circuit elements evenly using a layout algorithm, which is useful for circuits without location data.

The Load Flow Analysis radio buttons determine the scenario for which the load flow plots will be generated.

# Model Results

![load flow plots](./images/derInterconnection_loadFlowPlots.png)

**Load Flow Analysis:** Circuit maps of Voltage, Current, and Line Loading values under all combinations of the DER (on/off) and load type (peak/minimum) settings, as well as the Flicker values under the two load types. The user can toggle between the load flow scenarios using the radio buttons, and toggle between maps by clicking on the Voltage, Current, Line Loading and Flicker tabs. On the Voltage map each node's voltage is shown on a 120 V base (node voltage / nominal voltage x 120); nodes above 126 V are outlined in red and nodes below 114 V are outlined in orange. The Current map colors each link by the sum of its phase currents (A), and the Line Loading map by its largest phase current per unit of its rating. The Flicker map is the same for DER on and DER off, because flicker compares the two.

![max and min volts](./images/derInterconnection_maxMinVolts.png)

**Maximum and Minimum Voltages:** Max and Min voltages (V) as well as the corresponding location under all four DER and Load combinations. Each node's voltage is the average of its non-zero phase voltage magnitudes.

![max flicker](./images/derInterconnection_maxFlicker.png)

**Maximum Voltage Flicker when DER is turned off:** Max flicker (%) and flicker location under the 2 different loads. Flicker is computed as 100*(1-(DER off volts/DER on volts)). The table shows the flicker of the largest size, with its sign, which is negative where the voltage rises when the DER turns off. The GridLAB-D version showed the largest positive flicker, or 0.00 with an empty location if no node had one.

![volt table](./images/derInterconnection_volts.png)

**Voltage Values:** Voltage values at every node in the feeder under all four DER and Load combinations. Percent change reflects the change from the nominal value as a percent of the nominal value. Voltage values non-compliant with ANSI C84.1 Range A Service voltages are displayed in red. In the code this means a voltage at or above 1.05 times nominal, or at or below 0.95 times nominal for nodes with a nominal voltage of 600 V or less (0.975 times nominal for nodes above 600 V).

![flicker table](./images/derInterconnection_flicker.png)

**Voltage Flicker when DER is turned off:** Voltage flicker at every node in the feeder under the two load conditions. Flicker is computed as 100*(1-(DER off volts/DER on volts)). Negative values mean the voltage when the DER was turned off were higher than when the DER was on. Flicker values whose size is greater than or equal to the input **Max Voltage Flicker**, positive or negative, are displayed in red; the GridLAB-D version flagged positive values only. A node with no voltage with the DER on shows 0.

![thermal loading table](./images/derInterconnection_thermal.png)

**Line Loading:** Line loading at each link in the feeder under all four DER and Load combinations, computed as the largest phase current magnitude divided by the link's continuous rating, in percent. A line's rating is the smaller of its configuration's `rating.summer.continuous` and `rating.winter.continuous`, at most 10000 A; a regulator's, fuse's or switch's is its `continuous_rating`; and either is 1000 A when unset. A transformer's is its power rating in amps per phase at its `from` end, where its current is read: its configuration's `powerA_rating`, `powerB_rating` and `powerC_rating` for the phases the transformer has, else its `power_rating`, divided by the number of phases and by the `from` node's nominal voltage. The GridLAB-D version divided a transformer's current by its power rating in kVA, so it showed the default DER's step-up transformer at 5% where it carries 36% of its rating. Values greater than or equal to the input **Max Line loading (% rating)** are displayed in red.

![regulator power flow table](./images/derInterconnection_reversePowerFlow.png)

**Regulator Power Flow:** Power flow values at each regulator in the feeder under all four DER and Load combinations. The power is the sum of the phase current magnitudes (A) times the average of the from and to node voltages (V), divided by 1000, so it is an apparent-power magnitude in roughly kVA; the table does not show a unit. Regulators that carry real power backward, from their `to` end to their `from` end, on any phase are displayed in red; this is the test behind the reverse flow (AR, BR or CR) that GridLAB-D reports in a regulator's `flow_direction`. This table and the Tap Changes table are empty if the feeder has no regulators.

![tap changes table](./images/derInterconnection_tapChanges.png)

**Tap Changes:** Tap positions for each regulator phase (tapA, tapB, tapC) under both load conditions as well as the difference in position between DER on and DER off scenarios. Difference greater than or equal to the input **Max Tap Position Difference** are displayed in red. The taps are those GridLAB-D 4.0 has at the end of its first time step, and the results are solved at them. A regulator starts at its `tap_A`, `tap_B` and `tap_C`, else its configuration's `tap_pos_A`, `tap_pos_B` and `tap_pos_C`, else 0. It keeps that tap under `MANUAL` control, which GridLAB-D also assumes when the configuration sets no `Control`, or when its configuration sets `tap_pos`, as GridLAB-D moves those taps only after the configuration's `time_delay` or `dwell_time`. Otherwise GridLAB-D moves each phase once at its first time step: when the voltage the regulator senses (at its `to` node, or at its `sense_node` under `REMOTE_NODE` control) is outside its band, by as many taps as it takes to reach the band center, and the model then solves the circuit again at those taps. The model follows this for a `WYE_WYE` regulator with `INDIVIDUAL` control of its output voltage or of a `sense_node`. A regulator under automatic control with neither a `time_delay` nor a `dwell_time`, which GridLAB-D keeps moving at that moment, a regulator of another kind without `tap_pos` in its configuration, or one that GridLAB-D would move but that lacks the `band_center`, `regulation` or `raise_taps` it moves by, stops the run with an error naming the setting to add. As each DER state has its own taps, the flicker values include the regulator's response to the DER.

![short circuit tables](./images/derInterconnection_shortCircuit.png)

**Short Circuit Analysis:** Under all four DER and Load combinations, the model places a fault to ground through 0.0001 ohm at the POI, the `to` node of the **Generation Breaker Name**: a single line-to-ground fault (SLG-A, SLG-B, SLG-C) on each phase the breaker has, and a fault on all of its phases (TLG). OpenDSS solves each fault as a snapshot with the scenario's loads, DER output and regulator taps. During the fault the DER is a current-limited inverter (OpenDSS's generator model 7), which gives at most 1.2 times its current at nominal voltage; GridLAB-D's own fault calculation gives an inverter no fault current. Two tables show the highest phase current during the fault (in A) at the breaker (DER Breaker Fault Current) and at the **Generation Step-up Transformer Name** (DER Transformer Fault Current), with DER on, DER off, and the difference (DER on minus DER off). The breaker carries the grid's contribution and the transformer the DER's. No fault is placed at the transformer. When the breaker has fewer than three phases, the tables have no rows for SLG faults on its missing phases, the TLG fault takes only the phases it has, and a note says so. These tables show currents during the fault since the model moved to OpenDSS: the GridLAB-D version read its results before the fault started, so its tables showed pre-fault currents, summed over the phases, and the DER's own current as the difference. The substation is an ideal source, so these currents, and those in the Fault Current Violations table, are upper bounds (see Limitations).

![fault current table](./images/derInterconnection_faultCurrent.png)

**Fault Current Violations:** The highest phase current at every link in the feeder during each fault at the POI under both load conditions, with the DER off and with it on, and the change the DER makes as a percentage of the current with the DER off: how much the DER changes the fault currents that protective devices see. A current below 0.01 A counts as none, so a link with no current while the DER is off, such as the DER's own step-up transformer, shows a change of 0. As each DER state has its own regulator taps (see Tap Changes), the change includes the regulator's response to the DER. Changes greater than or equal to the user provided input **Max Fault Current Difference** are displayed in red. The GridLAB-D version compared each link's pre-fault current with its current in the fault run, which it read before the fault started, so its changes were about 0; with the faults applied, that comparison would flag every link on the fault path whatever the DER does.

![fault volts at POI table](./images/derInterconnection_groundingScreening.png)

**Effective Grounding Screening:** Voltage at the point of interconnection (POI, the `to` node of the **Generation Breaker Name**) under all four DER and Load combinations for each fault at the POI. The table shows the pre-fault voltage (the average of the POI's phase voltages in the power flow), the post-fault voltage, which is the highest phase voltage at the POI during the fault (the rise of the unfaulted phases that the screen is about), and the post-fault voltage as a percentage of the pre-fault voltage. At a single-phase POI the faulted phase is the only one, so the post-fault voltage is about 0 and the screen cannot flag; a note says so. The substation stays connected during the fault, so the screen shows how well the feeder is grounded, not the voltage the DER could raise in an island once the substation breaker opens. Post-fault percentages greater than or equal to the user provided input **Max Fault Voltage at POI** are displayed in red. The GridLAB-D version showed the pre-fault voltage here too, at 100%.

**Raw Input and Output Files:** The model folder contains the map images (`*Chart.png`) and `circuit.dss`, the OpenDSS circuit of the last solve (minimum load, DER off), without the fault, which the model adds after loading it.

# Limitations

- The analysis is a set of static snapshots of the circuit as GridLAB-D 4.0 has it at its first time step, not a time series.
- Only a solar DER (a `solar` object with an `inverter` parent) is supported, and faults are placed at one location, the POI.
- The swing bus is an ideal source, as in GridLAB-D, so every fault current is an upper bound: a real substation source, with its own impedance, gives less. A POI close to the substation gets fault currents far higher than a real source would allow, and a note says so when the POI is less than 0.01 ohm from the swing bus.
- During a fault each load keeps its GridLAB-D load model, such as constant power, down to 0.5 per unit voltage, and is a constant impedance below that. Fault studies often take every load as a constant impedance instead; in the default case that gives the breaker 0.6% more fault current and changes the currents of the other links between the substation and the POI by about 1% at most.
- "Flicker" here is the steady-state voltage change when the DER trips offline. It is not an IEEE 1453 short-term or long-term flicker severity (Pst/Plt) calculation.
- Node voltages are averaged over the non-zero phases. The effective grounding screen compares the highest POI phase voltage during the fault with that pre-fault average, and its table also includes the TLG fault.
- Reclosers, sectionalizers and transformers without a power rating have no rating, so they show about 0% line loading.
- When no minimum load file is supplied, the generated minimum load needs a plain number in each triplex node's `power_12`. Feeders that store loads as complex numbers (for example `123.4+56.7j`) fail with an error unless a Min Load file is provided. The generated minimum load is random, so results vary between runs.
- The **Added System Insolation Setting** acts as a shading factor (value / 1000), not as an insolation in W/sf (see the input description above).