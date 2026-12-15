## Introduction

The solarEngineering model shows the technical effects of solar (and other distributed generation) that is already modeled on a distribution feeder. It runs a time-series power flow and reports:

- power drawn from the substation, technical losses and DG output;
- substation voltage and power factor;
- regulator tap positions and capacitor switching;
- the range of customer (triplex meter) voltages;
- an animated map of node voltages and line loading.

It is meant for distribution engineers who want to see how a feeder with PV behaves over a day or more.

The default engine is GridLAB-D (`omf.solvers.gridlabd`). The model adds recorders and collectors to the feeder, runs GridLAB-D for the chosen period, and reads the results back. A detailed study can use OpenDSS instead (see [OpenDSS engine](#opendss-engine)). It converts the same GridLAB-D feeder and solves the same period and step. Weather comes from a TMY2 typical-year file chosen by zip code from the OMF's `omf/data/Climate` library. The voltage map animation is drawn with matplotlib and saved as an MP4 with ffmpeg.

![solarEngineering power consumption chart](images/solarEngineering_PowerConsumption.png)

## Comparing feeder designs

**Detailed feeder** runs the first feeder and produces the full engineering report with an animated voltage map. **Compare feeders** runs each design separately and compares real power, energy, losses, generation, meter voltages, costs and payback. See the [comparison guide](Models-~-gridlabMulti.md) for the billing formulas and an example.

1. Save the baseline in **Open Editor** and refresh the study.
2. Select **Compare feeders** and click **Copy baseline**. Each copy starts from the first saved feeder. Open its editor and make the planned changes.
3. Save the design and refresh the study. Choose **Compare feeders** again if needed, then run. You can choose a different baseline and recalculate costs on the results page.

Switching to **Detailed feeder** leaves other designs in place. Saved `gridlabMulti` studies open in comparison mode with their original feeder order and calculator. Existing `solarEngineering` studies open in detailed mode.

## Walkthrough

### Running the example

Choose **solarEngineering** from the New Model menu on the OMF home page and give the model a name. The new model contains a copy of the example feeder `omf/static/publicFeeders/Olin Barre GH EOL Solar AVolts CapReg.omd`. That feeder has:

- 333 houses with ZIP loads and 233 water heaters behind 192 triplex meters;
- one solar object of 505,000 sq ft at 20% efficiency, on a constant-power-factor inverter;
- one small wind turbine;
- one voltage regulator (`testReg`) and one 0.3 MVAr capacitor bank (`CAP134`, 0.1 MVAr per phase), coordinated by a volt-var controller with a 7,100 to 7,300 V band;
- a climate object that reads `climate.tmy2`.

The default run is 24 hours from 2012-04-02 with weather for zip code 59001, which maps to the Billings, Montana TMY2 file. Click **Run Model**. GridLAB-D runs can take from under a minute for the example to hours for large feeders or long simulations.

### Preparing a feeder

The results depend entirely on the feeder, which must already contain the solar you want to study. Click **Open Editor** next to Feeder to open the model's feeder in the OMF's map-based feeder editor. There you can edit objects, add distributed generation, or load a different feeder through the editor's File menu, and then save it back to the model.

The feeder must be a GridLAB-D feeder (`.omd`) that contains:

- a node or meter with `bustype` SWING (the substation);
- a `climate` object whose `tmyfile` is `climate.tmy2`;
- for solar results, `solar` objects connected to `inverter` objects (wind turbines, `windturb_dg`, are also counted as DG).

The model uses the selected feeder (`feederName1`). If it cannot find the selected feeder, it can use the only `.omd` file in the folder.

GridLAB-D `solar` objects are specified by area and efficiency, not kW. A rule of thumb for converting a kW-DC rating is:

```
efficiency = 0.155
area = 75 ft^2 per kW
```

For example, a 1.4 MW array is about 105,000 sq ft at efficiency 0.155.

### Inputs

| Input | Default | Units | Description |
|---|---|---|---|
| Feeder ("Open Editor" button) | Olin Barre GH EOL Solar AVolts CapReg | - | Opens the feeder editor (see above). |
| Power Flow Engine (`powerFlowEngine`) | GridLAB-D | GridLAB-D or OpenDSS | OpenDSS converts the GridLAB-D feeder and solves each time step (see [OpenDSS engine](#opendss-engine)). Detailed studies only; comparison mode always uses GridLAB-D. Studies saved without this setting use GridLAB-D. |
| Zip Code (`zipCode`) | 59001 | 5-digit zip | Location for weather. The model finds the nearest city in the same state that has a TMY2 file in `omf/data/Climate`. Zip codes not in `omf/static/data/geography/climate-zip-codes.csv` cause an error. |
| Simulation Length (`simLength`) | 24 | time steps | Number of steps to simulate, 3 to 9999. |
| Length Units (`simLengthUnits`) | Hours | Hours or Minutes | Size of each time step and the recording interval of the charts. |
| Simulation Start Date (YYYY-MM-DD) (`simStartDate`) | 2012-04-02 | date | Start of the simulation, at midnight in the feeder's time zone. TMY2 weather is a typical year, so the year mainly affects the calendar. |

### Outputs

Every section except the raw file list has a **Hide / Show** toggle. The sections appear in this order. An OpenDSS study starts with an **OpenDSS Engine** section that lists what it models differently from GridLAB-D.

**Power Consumption From Transmission System.** Three time series in watts:

- Substation Powerflow: total power entering the feeder from the substation. Negative values mean the feeder is exporting.
- Technical Losses: overhead, underground and triplex line losses plus transformer losses. Hidden by default; click the legend to show it.
- DG Power: output of all inverters and wind turbines. Hidden by default. Under GridLAB-D the inverter part is the inverters' `VA_Out`, which is apparent power for a PWM inverter: 1% above real power on the example's 0.9899 power factor inverter. Under OpenDSS the series is named DG Real Power and is real power.

All three show signed real power. Reactive power does not contribute to the energy totals. Rerun saved studies to regenerate these series.

**Transmission Voltage.** Phase A voltage magnitude at the swing bus (V). If the feeder has a volt-var controller, a second line shows the phase A voltage at the controller's measurement node ("First Node after Regulator"). Dashed lines mark the controller's minimum and maximum voltages.

**Substation Power Factor.** |real power| / |apparent power| at the swing bus, on a 0 to 1 scale. A gap indicates zero apparent power, where power factor is undefined.

**Energy Balance.** Two stacked bars:

- The source bar shows imported grid energy and total DG output.
- The destination bar shows energy exported to the grid, technical losses and loads.

The totals are computed as follows:

- Loads = grid imports + DG output − exports − losses.
- Positive substation readings measure imports. Negative readings contribute their magnitude to exports.
- Each watt sample contributes one Wh in Hours mode and 1/60 Wh in Minutes mode.

The screenshot below is from an earlier run.

![solarEngineering energy balance](images/solarEngineering_EnergyBalance.png)

**Regulator Tap Changes.** One line chart per regulator on the feeder, with the tap position of each phase (axis -17 to 17). If the feeder has no regulators, a "No Regulators were found on the feeder." message appears.

![solarEngineering regulator taps](images/solarEngineering_RegTap.png)

**Cap Bank Activation.** One stacked-column chart per capacitor bank, with the switch state of each phase (1 = closed, 0 = open). If there are none, a "No Capacitors were found on the feeder." message appears.

![solarEngineering capacitor activation](images/solarEngineering_CapBank.png)

**Triplex Meter Voltages.** Minimum, mean and maximum voltage over all triplex meters at each step, on a 120 V base: the 240 V split-phase voltage divided by 2. Dashed lines at 114 V and 126 V mark ANSI C84.1 Range A.

![solarEngineering meter voltages](images/solarEngineering_MeterVoltage.png)

**System Voltage Map.** An MP4 video of the feeder with one frame per simulated hour.

- Node colors show voltage on a 120 V base, from 110 V to 130 V: blue is low, grey is normal (about 115 to 125 V) and yellow is high. Nodes below 110 V, including nodes with no recorded voltage, are black.
- Overhead and underground lines are colored by loading, as described under Methodology.
- Node positions come from the feeder's coordinates. If fewer than 25% of objects have coordinates, the model uses an automatic (Kamada-Kawai) layout instead.

The still below is from an earlier version without line coloring.

![solarEngineering voltage map](images/solarEngineering_VoltageMap.png)

**Solar Data.** Global horizontal irradiance from the climate object, in W/m^2.

**Other Climate Variables.** Wind speed (m/s), temperature (degrees F) and snow depth (in) at each time step. The model multiplies GridLAB-D's wind speed in mph by 0.44704.

**Study Details.** A US map marking the TMY2 weather city, next to the GridLAB-D console output, or a summary of an OpenDSS run.

**Gridlab-D Warnings.** GridLAB-D's error and warning output. An OpenDSS study shows **OpenDSS Notes** here instead.

**Raw Input and Output Files.** Links to the generated GLM, every recorder CSV, the climate file, the MP4 and the JSON input and output files. An OpenDSS study writes no GLM or recorder CSVs; files left from an earlier GridLAB-D run of the same study stay in the list.

## Methodology

1. **Weather.** The zip code is mapped to the nearest same-state city with a TMY2 file. That file is copied into the model folder as `climate.tmy2`, which the feeder's climate object reads.
2. **Recorders.** The model adds the following to the feeder:
   - recorders on every regulator (taps), capacitor (switch states), inverter (total and per-phase power), wind turbine (voltages and currents) and the climate object;
   - collectors summing line and transformer losses;
   - a collector of triplex meter voltage minimum, mean, maximum and standard deviation;
   - a collector of power flowing into the links attached to the swing bus;
   - a recorder at the swing bus (phase A voltage, real power and apparent power);
   - a recorder at the volt-var controller's measurement node, if the feeder has a controller;
   - hourly group recorders of node, meter and load voltages (including triplex devices and the swing meter) and of overhead and underground line currents, continuous ratings and flow direction, used for the map.
3. **Clock.** The simulation runs from the start date for Simulation Length steps. All recorders and collectors use the step size (3,600 s for hours, 60 s for minutes). The map's group recorders always record hourly.
4. **Power flow.** GridLAB-D runs the feeder with its attachments: the example feeder's three phase-voltage player files and `schedules.glm`. If GridLAB-D produces no voltage output, the run stops and shows GridLAB-D's error log.
5. **Power, losses and DG.** Sum the real components of the substation, inverter and loss recorders across their phases and devices. GridLAB-D records current into each turbine, so its generation is −Re(V × conj(I)) summed across phases. For a link ending at the swing bus, the model subtracts its output power so that losses are included in imports. In this case the power factor also uses all signed swing-link terminal readings. Inverter generation uses the real part of total AC output, including split-phase equipment. The model aligns inverter, turbine and loss readings to substation sample times before calculating the energy balance. The substation collector can start one interval after the swing voltage recorder.
6. **Voltage normalization.** Each node's active phase magnitudes are averaged and scaled to a 120 V base using its nominal voltage. When the nominal voltage is missing, the model uses 120 V for triplex recordings and the swing bus nominal voltage for other nodes.
7. **Line loading.** Each frame compares the largest phase current magnitude at either end with the line’s continuous amp rating. Cable charging can cause an overload at one end even with no load at the other end. Lines at or above their rating are red in either flow direction. Lines below their rating are green. Gray indicates missing current or rating data, a nonpositive rating or a different type of connection.

### OpenDSS engine

With **Power Flow Engine** set to OpenDSS, `omf.solvers.opendss.gldTimeSeries` runs the study:

1. **Conversion.** `gldToDss` converts the GridLAB-D feeder into one OpenDSS circuit. It converts it again for each distinct set of load player values, to read each load's power at those values. Each player becomes an OpenDSS loadshape on the loads it drives, or steps the swing bus voltage. Player times follow the feeder clock's time zone and US daylight time rules.
2. **Weather and PV.** The solver reads the same `climate.tmy2` as GridLAB-D 4.0 does: each hour takes the record for the hour ending one hour later on the same month and day. It uses the same units and the climate object's NONE, LINEAR or QUADRATIC interpolation. Each solar object's output uses GridLAB-D 4.0's equations for panel insolation, module temperature, efficiency, derating and soiling, and for a PWM or other non-four-quadrant inverter in constant power factor mode. Each generator gets the resulting loadshape. The climate readings and PV output match GridLAB-D's recorders (see the engine comparison below).
3. **Power flow.** OpenDSS solves one yearly-mode step per time step. Each step is a converged solution.
4. **Results.** The solver reports the same quantities. Head-end power is the power from the source. Losses cover overhead, underground and triplex lines and transformers. DG is the generators' real power. Meter voltages are each triplex meter's 240 V magnitude divided by 2. Taps and capacitor states are read back from OpenDSS. The voltage map uses hourly frames of node voltages and line currents.

It refuses a feeder it cannot follow over time, with a message that names the objects. Refused objects are houses and their end uses (ZIP loads, water heaters), wind turbines, loads driven by schedules, looping players, players on other classes, and weather other than a TMY2 file. It also refuses solar objects whose output `gldToDss.solarPower` does not give (a non-default orientation or power model, or a FOUR_QUADRANT or non-CONSTANT_PF inverter), and any other object the converter leaves out. The example feeder has houses, so it runs in GridLAB-D only as saved.

### Engine comparison

`tests/test_solar_engineering_engines.py` runs both engines on the same feeder and compares the results. On the example feeder, each triplex meter's houses are replaced by one ZIP triplex load on a shared player, and the wind turbine is removed. The player's daily shape is made up; both engines read the same file. The second feeder, Orville Tree Pond Calibrated, runs as saved for 2014-07-15. Its SCADA load player is constant on some days in 2014. "Held" means the regulator and capacitor are MANUAL and the volt-var controller is removed. Each cell is the largest absolute difference (GridLAB-D minus OpenDSS) over the run, with its share of the GridLAB-D series' peak.

| Quantity | Example, held, 1-minute steps, 12 h | Example, held, hourly, 24 h | Example, saved controls, hourly, 24 h | Orville Tree Pond, hourly, 24 h |
|---|---|---|---|---|
| Head-end real power (kW) | 42.2 (0.78%) | 254 (4.7%) | 237 (4.4%) | 0.03 (0.001%) |
| Losses (kW) | 12.1 (1.4%) | 64.2 (7.5%) | 76.4 (8.7%) | 0.01 (0.04%) |
| PV real power (kW) | 0.02 (0.0003%) | 0.02 (0.0003%) | 0.02 (0.0003%) | 0.0002 (0.0002%) |
| Substation power factor | 0.018 | 0.17 | 0.28 | 0.00001 |
| Minimum meter voltage (V) | 0.02 (0.01%) | 0.07 (0.06%) | 3.35 (2.8%) | 0.001 (0.001%) |
| Mean meter voltage (V) | 0.06 (0.05%) | 0.31 (0.25%) | 2.14 (1.7%) | 0.001 (0.001%) |
| Maximum meter voltage (V) | 0.35 (0.25%) | 0.97 (0.68%) | 3.14 (2.2%) | 0.001 (0.001%) |
| Meter voltage spread, StdDev (V) | 0.07 | 0.26 | 1.68 | 0.0002 |

On the example, peak PV is about 7 MW and peak export about 5.4 MW. Climate readings agree within 0.01 in their units.

Systematic differences:

- **Time steps.** At hourly steps, while the PV ramps, GridLAB-D's PV meter put up to 5.5% more or less power into the network than its inverter recorded: 6,074 kW against 5,755 kW at 09:00. The large gaps went the same way as the meter's voltage change since the previous step. OpenDSS puts the inverter's power into the network, so the head-end power parts by most of that gap (254 kW at 09:00). In the 1-minute run the gap at 09:00 was 6.6 kW. There the remaining differences are largest on the hour, when the players step, and they also follow the PV meter gap. Why GridLAB-D's meter and inverter disagree at a step is not established. Before sunrise both engines agree within 0.1%.
- **Controls.** OpenDSS holds the regulator taps and capacitor switches where the feeder saves them. GridLAB-D's volt-var controller moved the example's regulator up to four steps of 0.83%, so meter voltages differ by up to 2.8%. Losses and head-end power follow the voltages.
- **DG series.** See Outputs: GridLAB-D's page series is apparent power for PWM inverters.
- **Not explained.** On the example, night-time losses differ by about 0.3 kW of 3 kW (10%). Most of the gap is in overhead lines. Head-end power still agrees within 0.3 kW. On Orville Tree Pond, losses agree within 0.04%.

The tests require these largest differences, as a share of the GridLAB-D series' peak; the power factor and the spread are absolute:

| Quantity | Example, held, 1-minute steps | Example, held, hourly | Example, saved controls | Orville Tree Pond |
|---|---|---|---|---|
| Head-end real power | 1% | 6% | Not compared | 1% |
| Losses | 2% | 10% | Not compared | 2% |
| PV real power | 0.5% | 0.5% | 0.5% | 0.5% |
| Substation power factor | 0.05 | 0.2 | Not compared | 0.05 |
| Minimum meter voltage | 0.5% | 0.5% | Not compared | 0.5% |
| Mean meter voltage | 0.5% | 0.5% | 5% | 0.5% |
| Maximum meter voltage | 0.5% | 1% | Not compared | 0.5% |
| Meter voltage spread, StdDev | 0.25 V | 0.5 V | Not compared | 0.25 V |
| Climate readings, in their units | 0.01 | 0.01 | Not compared | 0.01 |

In the hourly example, the wider limits on head-end power and losses allow for the PV meter gap, and the power factor limit allows for 07:00, when the net power is near zero and the power factor moves most for the same difference in power. Its head-end power in each of the first five hours, before sunrise, must still agree within 0.1% of GridLAB-D's value. Both held example runs record GridLAB-D's PV meter and require the head-end difference at every step to equal the PV meter gap within 30% of the gap plus 0.2% of peak; the 30% allows for the losses and voltage-dependent loads the gap also moves. The 1-minute run also requires the regulator and capacitor states to match. With the saved controls, GridLAB-D moves the regulator taps and OpenDSS holds them, so that test compares only the PV and the mean meter voltage. It also requires OpenDSS's taps to stay fixed, GridLAB-D's to differ from them, and the OpenDSS notes to say that the volt_var_control is not modeled. The tests also allow 0.5% on the measured node voltage, but only a feeder with a volt_var_control records one: the saved-controls run, which does not compare it.

## Assumptions and Limitations

- Requires GridLAB-D (for the default engine) and ffmpeg on the OMF server. Runtime grows with feeder size and the number of steps. The automated test of this model is not run on Windows.
- Weather is a TMY2 typical year from the OMF's climate library, chosen by nearest city in the same state, not measured data for the simulated dates.
- The model studies the feeder as given. It does not add solar, compare with a no-solar base case, or sweep penetration levels.
- The feeder needs a SWING bus.
- The model uses the selected feeder. If that name is missing, the model folder must contain exactly one .omd file.
- The voltage map uses hourly frames even in Minutes mode. The time-series charts use the selected step size and the simulation clock.
- The OpenDSS engine holds regulator taps and capacitor switches where the feeder saves them, and it does not model volt-var controllers (the page notes one). It refuses feeders with houses, wind turbines or schedule-driven loads. Its run time grows with the number of distinct load player values, since each one means another conversion of the feeder (0.07 s for the example feeder with stand-in loads and 0.14 s for Orville Tree Pond on the test machine). It is a screening option for feeders whose loads are driven by players; use GridLAB-D for controls and end-use loads.

## Related Models

- Use [solarEngineering comparison mode](Models-~-gridlabMulti.md) to compare GridLAB-D results across designs, such as a feeder with and without solar.
- [derInterconnection](Models-~-derInterconnection.md): a steady-state OpenDSS study of a single DER interconnection on a GridLAB-D feeder, including fault currents.
- [hostingCapacity](Models-~-hostingCapacity.md): how much DER a feeder can host, using OpenDSS.
- [hostingExpansion](Models-~-hostingExpansion.md): OpenDSS and PySAM PV time series for hosting capacity and upgrade scenarios.
- [voltageDrop](Models-~-voltageDrop.md): a static voltage map of a feeder at one moment.
- [cvrDynamic](Models-~-cvrDynamic.md): a GridLAB-D time series focused on regulator and capacitor control for conservation voltage reduction.
- [solarFinancial](Models-~-solarFinancial.md): the cost and financing side of a solar project; its Utility-Scale Financing mode covers a utility-scale plant.
