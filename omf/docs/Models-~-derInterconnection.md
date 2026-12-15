# Overview
The Distributed Energy Resource (DER) Interconnection model carries out the key modelling and analysis steps involved in a DER impact study including Load Flow computations, Short Circuit Analysis, and Effective Grounding Screenings. The analysis is a set of static snapshots, at peak and minimum load with the DER on and off, and not a time series analysis.

The model takes a GridLAB-D feeder, converts it to an OpenDSS circuit with the OMF's GridLAB-D-to-OpenDSS converter (`omf/solvers/opendss/gldToDss.py`, the one the voltageDrop model uses), and solves every power flow and fault in OpenDSS; GridLAB-D itself is not run. For each of 2 load conditions (peak and minimum) and each of 2 DER states (on and off) it solves 1 power flow plus 1 fault for each fault type at the POI: a single line-to-ground fault (SLG) on each phase of the breaker, and a fault on all of its phases (TLG). That is 12 solves for a single-phase POI and 20 for a three-phase one, plus additional solves for regulator taps, optional inverter controls and island operation. The study uses snapshots and ignores the feeder clock. For each load level it holds the DER-on regulator taps fixed through the trip.

## Feeder requirements

- The **Added System Name** must be a GridLAB-D `solar` object whose `parent` is an `inverter` of a type other than `FOUR_QUADRANT`, in the default `CONSTANT_PF` mode, with the solar object's default orientation and power model. The model switches both the solar object and its inverter `ONLINE`/`OFFLINE` for the DER on/off cases. Other solar objects in the feeder with such an inverter get the same kind of output; other inverters keep the output (`VA_Out`, or `P_Out` and `Q_Out`) the feeder sets, and the converter leaves out those without one.
- The **Generation Breaker Name** must be a link object (for example a fuse). Its `to` node is the point of interconnection (POI). The breaker phases are the phases faulted there. Each studied phase at the POI and the inverter meter must have a closed path to the selected source.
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

**Max Tap Position Difference** (`tapThreshold`, default 2) highlights differences at or above this number of steps between the independent regulator targets with the DER on and off.

**Max Fault Current Difference (%)** (`faultCurrentThreshold`, default 10) is the change the DER makes to a link's current during a fault at the POI, as a percentage of that link's current with the DER off, at or above which values are highlighted as violations in the results.

**Max Fault Voltage at POI (%)** (`faultVoltsThreshold`, default 138) highlights the highest unfaulted phase voltage at or above this percentage of pre-fault voltage.

**Source R1, X1, R0 and X0 (Ω)** are the resistance and reactance of the positive- and zero-sequence source impedances at the substation swing bus, referred to its voltage level. Use the upstream system equivalent from the utility fault study. OpenDSS takes the negative-sequence impedance equal to the positive-sequence value. Enter all four nonnegative values with nonzero impedance for each sequence. The model applies them to every power flow and fault and includes them in `circuit.dss`. In grid mode this option requires one balanced three-phase swing bus, even when the POI is single phase. Leave all four blank to retain the ideal utility approximation used by older studies. In island mode supply all four values for the grid-forming source.

The **Peak Load (.csv file)** (stored as `input_peakLoad.csv`) and **Min Load (.csv file)** (stored as `input_minLoad.csv`) uploads are optional. Each file has no header, and each row is an object key from the .omd feeder tree (the numeric key of the object, not its name), a comma, and a new load value, for example:

```
1234,1500.5
1235,980.0
```

The model replaces the line-to-line power on a triplex node or meter (`power_12`) or triplex load (`constant_power_12`). The override takes precedence over `base_power_12` and leaves the separate leg loads intact. Windows and Unix line breaks both work. A key that is not in the tree stops the run with an error. Values from a Peak Load file stay in the feeder for the minimum load runs, so a generated minimum load is based on them. There is no example load file in the repository.

OpenDSS snapshots honor GridLAB-D complex values and their separate `_real` and `_reac` assignments in file order. Explicit wye (AN, BN, CN) and delta (AB, BC, CA) demand adds to the regular phase loads, including ZIP loads. A triplex file override replaces both components on terminal 12.

With no peak load file, the feeder supplies the peak loads. With no minimum load file, each load receives a factor of one third plus 0.1 times a triangular draw between −1 and 1, centered on zero. A single draw scales the load's real and reactive demand together across all connected phases or triplex legs. Constant-power, constant-current, impedance and ZIP loads retain their voltage dependence. Both minimum-load DER scenarios use the same draw. A new run samples the factors again.

**Display Format** (`layoutAlgorithm`, default Force Directed) sets how the circuit maps are drawn. Geospatial uses the coordinates from the feeder editor. Force Directed spaces the circuit elements evenly using a layout algorithm, which is useful for circuits without location data.

### Optional solar dispatch and voltage controls

**Solar Dispatch Limit** (`dispatchPct`) sets an upper limit above 0% and up to 100% of the added solar system's available AC kW. The default is 100%. **Test Inverter Control** (`inverterControl`) defaults to fixed power factor, which preserves the feeder's power factor as dispatch changes. Older studies use these defaults. The model derives the available AC kW from the solar and inverter inputs above. Selecting a voltage control replaces the added inverter's reactive power setting and leaves the other DERs unchanged.

- **Volt–VAR** (`voltVar`) uses the IEEE 1547-2018 Category B curve. It injects 44% of inverter kVA as kvar at or below 0.92 pu, ramps to zero at 0.98 pu, stays at zero through 1.02 pu and ramps to 44% absorption at 1.08 pu and above.
- **Volt–watt** (`voltWatt`) sets a second kW ceiling. It falls linearly from available kW at 1.06 pu to an assumed minimum of 20% at 1.10 pu and above. The lower of the two ceilings applies. This mode uses zero kvar.
- **Volt–VAR and volt–watt** (`voltVarWatt`) applies both curves together. **Inverter kVA / Available kW** (`inverterKvaRatio`, default 1.1, range 1–2) sets the assumed kVA rating for all voltage controls. Reactive power has priority and real power is limited to keep the combined apparent power within that rating. The rating scales with the available kW in this study, before dispatch or curtailment. Adjust the ratio for the inverter and insolation being studied.

The model solves OpenDSS repeatedly using the mean phase-to-neutral voltage at the inverter meter, in pu of its nominal voltage. It keeps the first DER-on tap positions during feedback and through the trip. It accepts a point when the control curve requests a change no larger than 0.001% of available kW, or stops after 30 solves. **Solar Dispatch** shows the pre-fault settings and curtailment at each load level. Positive kvar means injection. The fault starts from this dispatch, then uses the fault-current model below. These static curves omit control delays, ride-through and protection behavior and cannot verify IEEE 1547 compliance.

### Optional grid-forming island

**Source** (`operatingMode`) defaults to the utility grid. Choose **Grid-forming island** (`island`) to disconnect all utility sources and supply one connected section with a separate grid-forming equivalent. The tested solar inverter remains grid-following and can trip while the island stays energized.

- **Grid-forming Bus** (`gridFormingBus`) is an unparented node with a nominal voltage and one or three primary phases. Leave it blank to replace the sole utility swing at the same location.
- **Open Link** (`islandBoundary`) optionally opens one named link. It must separate the selected bus from the utility, with the POI, step-up link and solar meter on the island. Leave it blank to use existing switch states. On a fully connected feeder with no open link the entire feeder is islanded. Results exclude nodes beyond the open links. When the generation breaker forms the open boundary its current is zero.
- **Source Voltage** (`islandVoltagePu`, 0.90–1.10 pu, default 1) and **Island Frequency** (`islandFrequencyHz`, 59–61 Hz, default 60) set the internal voltage and frequency of an OpenDSS voltage source. The solution frequency follows that source. Enter all four source impedance values at the grid-forming bus in ohms at 60 Hz. For a single-phase equivalent the model uses (2 Z1 + Z0) / 3. Terminal voltage can differ from the setpoint due to impedance.
- **Grid-forming Source** (`gridFormingKva`) requires a positive kVA rating. The island table shows terminal voltage, delivered kW and kvar, and required kVA for each load and DER state. Negative kW means the source must absorb surplus generation. The required rating equals the highest phase kVA times the number of phases. A flagged overload means the specified source would need more capacity to hold that operating point.

For an example on **Olin Barre Geo Modified DER**, choose island mode, set the bus to `node171921`, open `addedDerBreaker` and enter a 100 kVA source at 1.08 pu and 59.9 Hz. Use illustrative R1, X1, R0 and X0 values of 1, 1, 2 and 2 Ω. Select combined controls at 1.1 kVA per available kW. At the default insolation the added system dispatches about 24.4 kW from 40.4 kW available. This small island has almost no load and needs a source able to absorb the solar surplus. Its single-phase POI has no healthy phase to evaluate for grounding. Replace these example values with project data for an actual study.

The Load Flow Analysis radio buttons determine the scenario for which the load flow plots will be generated.

# Model Results

![load flow plots](./images/derInterconnection_loadFlowPlots.png)

**Load Flow Analysis:** Circuit maps of Voltage, Current, and Line Loading values under all combinations of the DER (on/off) and load type (peak/minimum) settings, as well as the Flicker values under the two load types. The user can toggle between the load flow scenarios using the radio buttons, and toggle between maps by clicking on the Voltage, Current, Line Loading and Flicker tabs. On the Voltage map each node's voltage is shown on a 120 V base (node voltage / nominal voltage x 120); nodes above 126 V are outlined in red and nodes below 114 V are outlined in orange. The Current map colors each link by the sum of its phase currents (A), and the Line Loading map by its largest phase current per unit of its rating. The Flicker map is the same for DER on and DER off, because flicker compares the two.

**Impact Map:** Below the load flow maps, the OMF's interactive feeder map shows the DER's impact as result overlays. In the map, open the layer list and choose a column under Result overlay to color the feeder by it; hover over an object to read its value. The map opens colored by the peak load flicker. The columns come from two files:

- `derVoltageImpact.csv`, by node: the flicker when the DER trips at peak and at minimum load (the node's signed largest phase change, the value the Flicker map and the flicker table show), and the node-average per-unit voltage (the average of the energized phase voltages divided by the nominal voltage) with the DER on and off at each load.
- `derFaultCurrentImpact.csv`, by link: the largest change the DER makes to the link's fault current, in percent, over both load conditions and every fault at the POI, as in the Fault Current Violations table, with the DER-off and DER-on currents of that case in amps.

The map places objects by their `latitude` and `longitude`, whatever the Display Format, and gives objects without them positions from an automatic layout, as the feeder editor does. It shows the feeder as saved, not the island or load changes of the study.

![max and min volts](./images/derInterconnection_maxMinVolts.png)

**Maximum and Minimum Voltages:** Max and Min voltages (V) as well as the corresponding location under all four DER and Load combinations. Each node's voltage is the average of its non-zero phase voltage magnitudes.

![max flicker](./images/derInterconnection_maxFlicker.png)

**Maximum Voltage Flicker when DER is turned off:** Max flicker (%) and flicker location under the 2 different loads. Flicker is computed as 100*(1-(DER off volts/DER on volts)). The table shows the flicker of the largest size, with its sign, which is negative where the voltage rises when the DER turns off. The GridLAB-D version showed the largest positive flicker, or 0.00 with an empty location if no node had one.

![volt table](./images/derInterconnection_volts.png)

**Voltage Values:** The table checks each energized phase (A, B or C) or split-phase leg (L1 or L2) separately. An entirely de-energized node gets one zero-voltage row. The overview and voltage maps retain their node averages. Percent change reflects the change from the nominal value as a percent of the nominal value. Voltage values non-compliant with ANSI C84.1 Range A Service voltages are displayed in red. In the code this means a voltage at or above 1.05 times nominal, or at or below 0.95 times nominal for nodes with a nominal voltage of 600 V or less (0.975 times nominal for nodes above 600 V).

![flicker table](./images/derInterconnection_flicker.png)

**Voltage Flicker when DER is turned off:** The table compares each energized phase or leg to the same conductor with the DER off. The map shows the signed change of largest magnitude at each node. Flicker is computed as 100*(1-(DER off volts/DER on volts)). Negative values mean the voltage when the DER was turned off were higher than when the DER was on. Flicker values whose size is greater than or equal to the input **Max Voltage Flicker**, positive or negative, are displayed in red; the GridLAB-D version flagged positive values only. A node with no voltage with the DER on shows 0.

![thermal loading table](./images/derInterconnection_thermal.png)

**Line Loading:** Line loading at each link in the feeder under all four DER and Load combinations, computed as the largest phase current magnitude divided by the link's continuous rating, in percent. A line's rating is the smaller of its configuration's `rating.summer.continuous` and `rating.winter.continuous`, at most 10000 A; a regulator's, fuse's or switch's is its `continuous_rating`; and either is 1000 A when unset. A transformer's is its power rating in amps per phase at its `from` end, where its current is read: its configuration's `powerA_rating`, `powerB_rating` and `powerC_rating` for the phases the transformer has, else its `power_rating`, divided by the number of phases and by the `from` node's nominal voltage. The GridLAB-D version divided a transformer's current by its power rating in kVA, so it showed the default DER's step-up transformer at 5% where it carries 36% of its rating. Values greater than or equal to the input **Max Line loading (% rating)** are displayed in red.

![regulator power flow table](./images/derInterconnection_reversePowerFlow.png)

**Regulator Power Flow:** Power flow values at each regulator in the feeder under all four DER and Load combinations. The power is the sum of the phase current magnitudes (A) times the average of the from and to node voltages (V), divided by 1000, so it is an apparent-power magnitude in roughly kVA; the table does not show a unit. Regulators that carry real power backward, from their `to` end to their `from` end, on any phase are displayed in red; this is the test behind the reverse flow (AR, BR or CR) that GridLAB-D reports in a regulator's `flow_direction`. This table and the Tap Changes table are empty if the feeder has no regulators.

![tap changes table](./images/derInterconnection_tapChanges.png)

**Tap Changes** compares the regulator positions selected independently with the DER on and off for each load level. Differences at or above **Max Tap Position Difference** appear in red. The DER Off column gives the regulator target. For the voltage, flicker, current, loading and fault results, the model keeps the DER-on taps fixed through the trip because the regulator needs time to respond.

Each target starts at the regulator's `tap_A`, `tap_B` and `tap_C`, falling back to `tap_pos_A`, `tap_pos_B` and `tap_pos_C` in the configuration and then zero. As at GridLAB-D 4.0's first time step, manual control (the default) or an explicit configuration tap position keeps the starting value. Otherwise an automatic regulator adjusts each phase outside its band once toward the band center. The model supports `WYE_WYE` with `INDIVIDUAL` control sensing the output or a `REMOTE_NODE`. It requires a nonzero `time_delay` or `dwell_time` and reports missing settings or unsupported controls before returning results.

![short circuit tables](./images/derInterconnection_shortCircuit.png)

**Short Circuit Analysis:** Under all four DER and Load combinations, the model places a fault to ground through 0.0001 ohm at the POI, the `to` node of the **Generation Breaker Name**: a single line-to-ground fault (SLG-A, SLG-B, SLG-C) on each phase the breaker has, and a fault on all of its phases (TLG). OpenDSS solves each fault as a snapshot with the scenario's loads, DER output and regulator taps. During the fault the DER is a current-limited inverter (OpenDSS's generator model 7), which gives at most 1.2 times its current at nominal voltage; GridLAB-D's own fault calculation gives an inverter no fault current. Two tables show the highest phase current during the fault (in A) at the breaker (DER Breaker Fault Current) and at the **Generation Step-up Transformer Name** (DER Transformer Fault Current), with DER on, DER off, and the difference (DER on minus DER off). In the default grid-connected topology the breaker carries the grid's contribution and the transformer the DER's. No fault is placed at the transformer. When the breaker has fewer than three phases, the tables have no rows for SLG faults on its missing phases, the TLG fault takes only the phases it has, and a note says so. These tables show currents during the fault since the model moved to OpenDSS: the GridLAB-D version read its results before the fault started, so its tables showed pre-fault currents, summed over the phases, and the DER's own current as the difference. The report identifies the source impedance used for the study.

![fault current table](./images/derInterconnection_faultCurrent.png)

**Fault Current Violations:** The highest phase current at every link in the feeder during each fault at the POI under both load conditions, with the DER off and with it on, and the change the DER makes as a percentage of the current with the DER off: how much the DER changes the fault currents that protective devices see. A current below 0.01 A counts as none, so a link with no current while the DER is off, such as the DER's own step-up transformer, shows a change of 0. Both fault cases use the DER-on taps for that load level. Changes greater than or equal to the user provided input **Max Fault Current Difference** are displayed in red. The GridLAB-D version compared each link's pre-fault current with its current in the fault run, which it read before the fault started, so its changes were about 0; with the faults applied, that comparison would flag every link on the fault path whatever the DER does.

![fault volts at POI table](./images/derInterconnection_groundingScreening.png)

**Effective Grounding Screening** compares the highest voltage on an unfaulted breaker phase at the POI with the average pre-fault phase voltage. Percentages at or above **Max Fault Voltage at POI** appear in red. A single-phase POI and a fault on every breaker phase leave no healthy phase to screen. In those cases the table shows the residual voltage and marks the percentage **N/A**. This gives no evidence that the grounding is adequate.

**Raw Input and Output Files:** The model folder contains the map images (`*Chart.png`), the Impact Map's `derVoltageImpact.csv` and `derFaultCurrentImpact.csv`, and `circuit.dss`, the OpenDSS circuit of the last solve (minimum load, DER off), without the fault, which the model adds after loading it.

# Limitations

- The analysis is a set of static snapshots of the circuit as GridLAB-D 4.0 has it at its first time step, not a time series.
- Only a solar DER (a `solar` object with an `inverter` parent) is supported, and faults are placed at one location, the POI.
- With the source fields blank, the ideal-source approximation can greatly overstate fault current near the substation. A note flags impedance below 0.01 ohm at the POI in this mode.
- The selected source stays connected during each fault. Island mode uses a fixed voltage and frequency behind an impedance. It assumes a bidirectional source with unlimited energy and no grid-forming current limit. Check the kVA flags, absorption capability, actual grounding and fault contribution separately. The model cannot predict black start, synchronization, droop, frequency excursions, transient stability or storage duration.
- For island and controlled-dispatch studies, a fault that fails to converge is identified in the notes. Both DER states of that fault and load pair are omitted from the fault and grounding tables. Missing results cannot establish a pass.
- During a fault each load keeps its GridLAB-D load model, such as constant power, down to 0.5 per unit voltage, and is a constant impedance below that. Fault studies often take every load as a constant impedance instead; in the default case that gives the breaker 0.6% more fault current and changes the currents of the other links between the substation and the POI by about 1% at most.
- "Flicker" here is the steady-state voltage change when the DER trips offline. It is not an IEEE 1453 short-term or long-term flicker severity (Pst/Plt) calculation.
- Node voltages are averaged over the non-zero phases. The grounding screen uses that average as the pre-fault reference.
- Reclosers, sectionalizers and transformers without a power rating have no rating, so they show about 0% line loading.
- The **Added System Insolation Setting** acts as a shading factor (value / 1000), not as an insolation in W/sf (see the input description above).