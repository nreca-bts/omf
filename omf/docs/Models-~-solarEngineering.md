## Introduction

The solarEngineering model shows the technical effects of solar (and other distributed generation) that is already modeled on a distribution feeder. It runs a time-series power flow and reports:

- power drawn from the substation, technical losses and DG output;
- substation voltage and power factor;
- regulator tap positions and capacitor switching;
- the range of customer (triplex meter) voltages;
- an animated map of node voltages and line loading.

It is meant for distribution engineers who want to see how a feeder with PV behaves over a day or more.

The engine is GridLAB-D (`omf.solvers.gridlabd`). The model adds recorders and collectors to the feeder, runs GridLAB-D for the chosen period, and reads the results back. Weather comes from a TMY2 typical-year file chosen by zip code from the OMF's `omf/data/Climate` library. The voltage map animation is drawn with matplotlib and saved as an MP4 with ffmpeg.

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
| Zip Code (`zipCode`) | 59001 | 5-digit zip | Location for weather. The model finds the nearest city in the same state that has a TMY2 file in `omf/data/Climate`. Zip codes not in `omf/static/data/geography/climate-zip-codes.csv` cause an error. |
| Simulation Length (`simLength`) | 24 | time steps | Number of steps to simulate, 3 to 9999. |
| Length Units (`simLengthUnits`) | Hours | Hours or Minutes | Size of each time step and the recording interval of the charts. |
| Simulation Start Date (YYYY-MM-DD) (`simStartDate`) | 2012-04-02 | date | Start of the simulation, at midnight in the feeder's time zone. TMY2 weather is a typical year, so the year mainly affects the calendar. |

### Outputs

Every section except the raw file list has a **Hide / Show** toggle. The sections appear in this order.

**Power Consumption From Transmission System.** Three time series in watts:

- Substation Powerflow: total power entering the feeder from the substation. Negative values mean the feeder is exporting.
- Technical Losses: overhead, underground and triplex line losses plus transformer losses. Hidden by default; click the legend to show it.
- DG Power: output of all inverters and wind turbines. Hidden by default.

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

**Study Details.** A US map marking the TMY2 weather city, next to the GridLAB-D console output.

**Gridlab-D Warnings.** GridLAB-D's error and warning output.

**Raw Input and Output Files.** Links to the generated GLM, every recorder CSV, the climate file, the MP4 and the JSON input and output files.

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

## Assumptions and Limitations

- Requires GridLAB-D and ffmpeg on the OMF server. Runtime grows with feeder size and the number of steps. The automated test of this model is not run on Windows.
- Weather is a TMY2 typical year from the OMF's climate library, chosen by nearest city in the same state, not measured data for the simulated dates.
- The model studies the feeder as given. It does not add solar, compare with a no-solar base case, or sweep penetration levels.
- The feeder needs a SWING bus.
- The model uses the selected feeder. If that name is missing, the model folder must contain exactly one .omd file.
- The voltage map uses hourly frames even in Minutes mode. The time-series charts use the selected step size and the simulation clock.

## Related Models

- Use [solarEngineering comparison mode](Models-~-gridlabMulti.md) to compare GridLAB-D results across designs, such as a feeder with and without solar.
- [derInterconnection](Models-~-derInterconnection.md): a steady-state OpenDSS study of a single DER interconnection on a GridLAB-D feeder, including fault currents.
- [hostingCapacity](Models-~-hostingCapacity.md): how much DER a feeder can host, using OpenDSS.
- [hostingExpansion](Models-~-hostingExpansion.md): OpenDSS and PySAM PV time series for hosting capacity and upgrade scenarios.
- [voltageDrop](Models-~-voltageDrop.md): a static voltage map of a feeder at one moment.
- [cvrDynamic](Models-~-cvrDynamic.md): a GridLAB-D time series focused on regulator and capacitor control for conservation voltage reduction.
- [solarFinancial](Models-~-solarFinancial.md): the cost and financing side of a solar project; its Utility-Scale Financing mode covers a utility-scale plant.
