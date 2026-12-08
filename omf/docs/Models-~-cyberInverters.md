## Introduction

This model is experimental and is hidden from the OMF's New Model menu.

The cyberInverters model shows how a cyber attack on the controls of smart inverters, batteries, switches and voltage regulators affects a distribution feeder: substation power, voltages, voltage imbalance and oscillation, regulator tap changes, and inverter and battery behavior. It can also apply a pre-trained reinforcement-learning "defense agent" that adjusts inverter controls to limit the impact of the attack. It is intended for researchers studying DER cybersecurity.

The simulation is run by [PyCIGAR](https://dst.lbl.gov/security/project/ceds-cigar/), a framework for reinforcement learning and control experiments on distribution grids developed by Lawrence Berkeley National Laboratory (LBNL). PyCIGAR uses OpenDSS internally to solve the feeder power flow. The OMF prepares the input files, calls PyCIGAR, and charts the results. The feeder is the IEEE 37-bus test feeder, and the time step is 1 second.

PyCIGAR is not part of the OMF's installed dependencies. The current version of this model requires a modified PyCIGAR build (with a "red team" attack add-on) that is not publicly available, so the model can only be run on an OMF installation where that build has been installed separately.

## Walkthrough

### Running the example

Because the model is hidden, it does not appear in the New Model menu. The model's default inputs come from these example files in `omf/static/testFiles/pyCIGAR/ieee37busdata/`:

- `ieee37_LBL.dss`: the IEEE 37-bus feeder in OpenDSS format (30 delta-connected loads at 4.8 kV, 29 single-phase and one three-phase (`S728`); regulator controls `creg1a` and `creg1c`; no capacitors). This is the circuit PyCIGAR simulates. It is copied into the model folder at each run.
- `ieee37_LBL.omd`: the same feeder in OMF format, copied into the model folder at creation and used only by the Open Editor button.
- `load_solar_data.csv`: 14,400 one-second rows (4 hours) of load and PV data.
- `breakpoints.csv`, `misc_inputs.csv`, `device_inputs.txt`: inverter volt-VAR breakpoints, simulation parameters, and battery definitions.

The last four files are copied into the model folder when the model is created, as `input_loadSolar.csv`, `input_breakpoints.csv`, `input_miscInputs.csv` and `input_deviceInputs.txt`.

The three Attack Agent files have no default, because the OMF repository has no example of them. With PyCIGAR installed and the attack files chosen, the defaults simulate 2,000 seconds after a 50-second warm-up, with batteries included, no defense agent and no training. The time-series file is taken to start at 2019-07-01 00:00:00 UTC, so the charts start at 00:00:50. Click **Run Model** to start.

### Inputs

**System Specifications**

| Input | Field | Default | Units | Description |
| --- | --- | --- | --- | --- |
| Simulation Start Time (YYYY-MM-DDTHH:mm:SSZ) | `simStartDate` | 2019-07-01T00:00:00Z | ISO 8601 date-time, ending in `Z` or a UTC offset such as `+05:00` | Date and time of the first row of the time-series file. It is used only to label the time axis of the charts; it does not affect the simulation. |
| Simulation Timestep Units | `durationUnits` | seconds | none | Time represented by each row of the time-series file. Seconds is the only option, and the code does not read this value. |
| Simulation Length | `duration` | 2000 | time steps (seconds) | Number of time steps to simulate after the entry point. Allowed range on the form is 3 to 14,400. If entry point plus length exceeds the number of rows in the time-series file, the length is shortened to fit. |
| Simulation Entry Point | `start` | 50 | time steps (seconds) | Number of initial rows used to let the power flow settle before the experiment starts (t = 0). Must be at least 50 (maximum 9,999 on the form); smaller values cause the run to fail. |
| Include Battery? | `batteryStatus` | Yes | none | Whether the batteries defined in the Device File are included in the simulation. |
| Circuit Editor | (Open Editor button) | | | Opens the OMF feeder map editor in a new tab on `ieee37_LBL.omd` (hidden field `feederName1`, default `ieee37_LBL`). Changes made there are not simulated; see Limitations. |
| Time-Series Data File Input | stored as `input_loadSolar.csv`, named in `loadSolarDataFileName`; name shown in `loadSolarFilename` | `load_solar_data.csv` | see below | Load and PV power for every load, and battery control schedules, one row per time step. |
| Breakpoints File Input | stored as `input_breakpoints.csv`, named in `breakpointsDataFileName`; name shown in `breakpointsFilename` | `breakpoints.csv` | per-unit voltage | Volt-VAR curve breakpoints for individual inverters. |
| Miscellaneous File Input | stored as `input_miscInputs.csv`, named in `miscInputsDataFileName`; name shown in `miscInputsFilename` | `misc_inputs.csv` | various | Simulation and reinforcement-learning parameters. |
| Device File Input | stored as `input_deviceInputs.txt`, named in `deviceInputsDataFileName`; name shown in `deviceInputsFilename` | `device_inputs.txt` | see below | Battery storage devices, switches and their controllers. |

**Cyber Attack Specifications**

| Input | Field | Default | Description |
| --- | --- | --- | --- |
| Attack Agent Node Data File | stored as `input_attackNode.csv`, named in `attackNodeDataFileName`; name shown in `attackNodeFilename` | none | Attack parameters for nodes and inverters. |
| Attack Agent Switch Data File | stored as `input_attackSwitch.csv`, named in `attackSwitchDataFileName`; name shown in `attackSwitchFilename` | none | Attack parameters for switches. |
| Attack Agent Regulator Data File | stored as `input_attackDevice.csv`, named in `attackDeviceDataFileName`; name shown in `attackDeviceFilename` | none | Attack parameters for capacitors and regulators. |
| Defense Agent Variable | `defenseAgent` | None | Pre-trained defense policy to apply. The only option besides None is `policy_ieee37_imbalance_sample_feb2023`, a policy trained against voltage imbalance on the IEEE 37-bus feeder. |
| Train? | `trainAgent` | No | Whether to run PyCIGAR in training mode instead of a test run. |
| Learning Algorithm | `learningAlgorithm` | None | Placeholder ("Algorithm 1", "Algorithm 2"). The code does not read this value. |

Each file input has **Choose File**, **View**, **Edit** and **Clear** buttons (see [File Inputs](Other-~-File-Inputs.md)). A chosen file is stored in the model folder when you click **Run Model**, and the name box shows its original name. The attack files are optional: for each one that is not stored, the OMF passes `None` to PyCIGAR in place of its path. The defense agent list comes from the hidden field `defenseAgentNames`, and the circuit file name passed to PyCIGAR comes from the hidden field `circuitFilename` (default `ieee37_LBL.dss`).

The read-only fields Model Type, Created, User and (after a run) Run Time are filled in by the OMF. Model Name accepts only letters, digits, underscores and spaces.

### Input file formats

All files are stored in the model folder and passed to PyCIGAR, which defines their exact formats. The OMF code itself only reads the time-series file (to count its rows). The descriptions below are based on the example files.

**Time-Series Data File** (`load_solar_data.csv`). A CSV file with a header row and one row per 1-second time step. The default file has 14,400 rows and 62 columns:

- 30 load columns named after the loads in the feeder (`S701a`, `S701b`, ... `S744a`),
- 30 PV columns named after the load they are co-located with plus `_pv` (`S701a_pv`, ... `S744a_pv`),
- battery schedule columns `bsd_1` and `bsd_2`, named after the batteries in the Device File (all 0 in the default file).

The OMF does not define the units of the load and PV columns; they are interpreted by PyCIGAR. The file must have at least Entry Point + Simulation Length rows to simulate the full length. Excerpt (columns `S701a`, `S701a_pv`, `bsd_1`, `bsd_2` only):

```csv
S701a,S701a_pv,bsd_1,bsd_2
153.4980952,104.8470326,0,0
153.8888622,104.9867874,0,0
154.2969074,105.2758511,0,0
```

**Breakpoints File** (`breakpoints.csv`). A CSV file with a header row naming the inverters (PV column names in lower case) and five rows of per-unit voltages, which are the five breakpoints of each inverter's volt-VAR curve. Inverters not listed appear to use the `bp1 default` ... `bp5 default` values from the Miscellaneous File.

```csv
s701a_pv,s730c_pv
0.982467298,0.985155168
1.012467298,1.015155168
1.012467298,1.015155168
1.042467298,1.045155168
1.062467298,1.065155168
```

**Miscellaneous File** (`misc_inputs.csv`). A CSV file with no header and two columns, parameter name and value. The default file contains:

```csv
Oscillation Penalty,2
Action Penalty,0.1
Deviation from Optimal Penalty,4
PsetPmax Penalty,0.5
load file timestep,1
power factor,0.9
load scaling factor,1
solar scaling factor,0.1
measurement filter time constant mean,1.2
measurement filter time constant std,0.2
output filter time constant mean,0.115
output filter time constant std,0.025
bp1 default,0.98
bp2 default,1.01
bp3 default,1.01
bp4 default,1.04
bp5 default,1.07
is delta,1
```

The penalty values appear to be reward weights for the reinforcement-learning agent, and the scaling factors appear to scale the load and PV columns of the time-series file; PyCIGAR defines how each value is used.

**Device File** (`device_inputs.txt`). A text file with one device or controller per line, written as a type followed by `key=value` pairs. The default file defines two batteries and a central battery controller:

```
battery device class=battery_storage_device name=bsd_1 bus=730 default_control_setting=standby min_SOC=0.2 max_SOC=1.0 total_capacity=20 current_capacity=17 max_charge_power=25 max_discharge_power=35 max_ramp_rate=0.5
battery device class=battery_storage_device name=bsd_2 bus=701 default_control_setting=standby min_SOC=0.2 max_SOC=1.0 total_capacity=10 current_capacity=8 max_charge_power=20 max_discharge_power=30 max_ramp_rate=0.5

battery controller class=battery_controller_cent name=psc control_mode=psvf lowpass_filter_frequency=0.05 peak_active_power_target=1700 valley_active_power_target=1500 K_P=0.75 K_I=0.05 K_D=0.02 default_control_setting=standby devices=[bsd_1,bsd_2]
```

**Attack Agent data files.** CSV files read by PyCIGAR's red-team add-on. Their format is defined by that add-on and no example is included in the OMF repository.

### Outputs

All charts except Energy Balance are time series with one point per simulated second, starting at Simulation Start Time plus the Entry Point. Times are shown in UTC. Each section can be collapsed with its **Hide / Show** link. Sections for equipment that is not present show a message such as "No capacitors were found on the feeder."

1. **Energy Balance.** A bar chart with two categories. "Source" splits the energy delivered into Imported (sum of positive substation real power), DG Direct Use, and DG Exported (sum of negative substation real power, drawn below zero). "Destination" splits it into Losses and Loads (Loads = substation power + DG output - losses). The axis is labeled Energy (Wh), but the values are sums of 1-second power samples (watt-seconds); divide by 3,600 to get Wh.
2. **Power Profile at Substation.** Apparent power (VA), real power (W) and reactive power (VAR) at the substation. Technical Losses (W) and DG Real Power (W) are hidden by default; click their legend entries to show them.
3. **Transmission Voltage.** The voltage at the top of the substation ("Transmission Voltage") and at the first node after the substation regulator. Both series are labeled per unit, but the dashed reference lines are drawn at 114 and 126 (a 120 V base).
4. **Substation Power Factor.** Substation power factor on a -1 to 1 axis.
5. **Regulator Tap Changes.** One chart per regulator, with one line per phase (A blue, B red, C green) showing tap position on a -16 to +16 scale.
6. **Cap Bank Activation.** One chart per capacitor showing its control status. The default feeder has no capacitors.
7. **Switch State.** One chart per switch showing off (0) or on (1).
8. **Triplex Meter Imbalances.** Voltage imbalance at each bus, in percent, one gray line per bus.
9. **Triplex Meter Oscillation.** The voltage oscillation measure that PyCIGAR uses for its oscillation KPI, one gray line per bus, multiplied by 100. The axis is labeled "Imbalance (%)".
10. **Triplex Meter Voltage Summary.** Minimum, mean and maximum voltage across all monitored buses, in volts, with dashed lines at 114 V and 126 V.
11. **Triplex Meter Voltage Detail.** One chart per bus showing voltage by phase, in volts.
12. **Inverter Outputs.** One chart per PV inverter: terminal voltage (V, left axis) and real and reactive power output (W or VAR, right axis).
13. **Battery Outputs.** One chart per battery: real power (W), state of charge (%), and control status (discharge, standby or charge; hidden by default).
14. **Raw Input and Output Files.** Download links for the items at the top level of the model folder, such as the stored input files, `allInputData.json` and `allOutputData.json`.

Although the IEEE 37-bus feeder has no triplex (secondary) meters, sections 8 to 11 keep the "Triplex Meter" titles from the OMF model they were adapted from; they show bus data.

## Methodology

1. PyCIGAR reads the input files where they are stored in the model folder, and the bundled `ieee37_LBL.dss` is copied to `pycigar_inputs/` there as `<feederName1>.dss`.
2. The Entry Point must be at least 50 and the Simulation Length at least 0. If Entry Point + Length is larger than the number of rows in the time-series file, the length is reduced to fit.
3. The PyCIGAR mode is chosen:
   - Train? = Yes: `TRAIN`.
   - Train? = No and Defense Agent = None: `NO_DEFENSE` (attack only).
   - Train? = No and a defense agent selected: `DEFENSE`. The selected policy folder (pre-trained policy files `ARS_normalizer.csv`, `ARS_pycigar_theta1.csv` and `ARS_pycigar_theta2.csv` in `omf/static/testFiles/pyCIGAR/policy_ieee37_imbalance_sample_feb2023/`) is copied into the model folder and passed to PyCIGAR.
4. `pycigar.main` runs the simulation on the IEEE 37-bus circuit with the input files, the entry point and length, the Include Battery setting, and battery volt-VAR control turned on (fixed). The OMF passes no other attack settings (attack type, hack start and end, and hack percentage are no longer inputs); the attack is defined by the three Attack Agent files.
5. PyCIGAR writes `pycigar_outputs/pycigar_output_specs.json`. The OMF converts it to chart series. DG, inverter and battery power values are sign-flipped so that generation is shown as positive output; battery state of charge is multiplied by 100 to give percent; battery real power is the negative of the sum of PyCIGAR's power output and power input values.

PyCIGAR also returns oscillation and unbalance KPI values (`oscillation_kpi`, `oscillation_kpi_area_under_curve`, `unbalance_kpi`), a cycle count for each battery, the substation regulator voltage band (`minVoltBand`, `maxVoltBand`), and its text output (`stdout`). These are stored in `allOutputData.json` but are not shown on the page.

## Assumptions and Limitations

- The model is hidden and is not runnable on a standard OMF installation: PyCIGAR is not installed with the OMF, and the model requires a modified PyCIGAR build that is not publicly available. The repository has no example Attack Agent files, and what that build does when an attack file is not given is not documented.
- The feeder is fixed to the bundled IEEE 37-bus circuit. The Circuit Editor button edits an OMF copy of the feeder that is never simulated, so changes made there have no effect. Renaming the feeder in the editor can cause the run to fail.
- Only 1-second time steps are supported. Simulation Timestep Units and Learning Algorithm have no effect.
- Training mode (Train? = Yes) has not been tested. If a defense agent is also selected, PyCIGAR is run in training mode with that policy passed in; the OMF code does not define what this combination should do.
- The Energy Balance chart is labeled Wh but shows watt-seconds (see Outputs). The Transmission Voltage chart mixes per-unit series with 114/126 V reference lines. The Triplex Meter Oscillation axis is labeled "Imbalance (%)".
- Chart times are displayed in UTC. A Simulation Start Time with a negative UTC offset (for example `-05:00`) is not parsed correctly by the chart code, so the time axis may be wrong; use `Z`.
- Runs happen on the OMF server; no internet access is needed. Run time depends on the simulation length and on PyCIGAR.
- There are no automated tests for this model.
- A model saved before its file inputs were stored as uploads must choose all seven files again: the file text it saved is not carried over.

## Related Models

- [solarEngineering](Models-~-solarEngineering.md): the output charts of this model were adapted from it; it shows feeder-level impacts of PV (power, voltage, regulator taps, capacitors) using GridLAB-D on any feeder.
- [phaseBalance](Models-~-phaseBalance.md): studies how inverter controls change feeder voltage imbalance and how to mitigate it.
- [derInterconnection](Models-~-derInterconnection.md): checks the voltage, thermal and protection impacts of adding a DER to a feeder.
