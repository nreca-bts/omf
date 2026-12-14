## Introduction

The phaseBalance model asks how much a feeder's phase unbalance changes when rooftop solar is added, and how much of that unbalance can be removed by having the solar inverters supply or absorb reactive power. It is intended for distribution engineers and co-op planners who want to compare three cases on one feeder: no solar (Base), solar with no reactive-power control (Solar), and solar under control (Controlled). For each case it reports feeder power totals, substation power factor, voltage unbalance and estimated motor derating at three-phase buses, and a simple set of cost figures.

GridLAB-D is the default power flow engine. Select **OpenDSS (snapshot)** to convert the same GridLAB-D feeder and solve all three cases in OpenDSS. Both engines use the [voltageDrop](Models-~-voltageDrop.md) map. With decentralized control, the Controlled case comes from an iterative controller (`omf/solvers/SteinmetzController.py`) that applies the Steinmetz method: it computes the per-phase reactive power that would cancel the unbalance at one chosen "critical node" and divides it among the inverters downstream of that node.

## Walkthrough

### Running the example

Choose **phaseBalance** from the New Model menu on the OMF home page, give the model a name, and create it. The new model is loaded with the test feeder `omf/static/examples/phase-balance/r1-12-47-1-delta.omd`. This feeder has a SWING bus named `R1-12-47-1_node_617`, 20 load objects, 598 triplex meters, and 598 solar panels with GridLAB-D inverters on split phases AS, BS and CS. Every inverter has `rated_power` 10000 VA; the 415 on phases AS and BS have `P_Out` 5000 W and the 183 on phase CS have `P_Out` 10000 W. The default critical node is `R1-12-47-1_node_17`, a three-phase (ABCN) node.

The defaults run with PV Connection = Delta, Objective Function = Phase to Ground (VUF), Strategy = constant and Constant Power Factor = 1.10.

The feeder can be viewed or edited with the **Open Editor** button next to **Feeder**. A second test feeder, `omf/static/examples/phase-balance/r1-12-47-2-wye.omd`, is in the repository. It was used with critical node `R1-12-47-2_node_28`, Wye connection and Force Directed layout, but it is not loaded by default.

The selected engine solves the Base, Solar and Controlled cases. Decentralized control also solves the controller’s starting point and each iteration.

### Inputs

**Feeder**

| Input | Default | Description |
|---|---|---|
| Feeder (`feederName1`, Open Editor button) | r1-12-47-1-delta | The feeder to study. It must have a SWING bus, PV modeled as GridLAB-D `inverter` objects with numeric `P_Out` (W) and `rated_power` (VA), and a three-phase critical node with an upstream measurement link. |
| Power Flow Engine (`powerFlowEngine`) | GridLAB-D | GridLAB-D or OpenDSS for both the controller and the case reports. Saved studies without this setting retain GridLAB-D. |

**Financial Variables**

| Input | Default | Units | Description |
|---|---|---|---|
| Production Energy Cost ($/kWh) (`productionCost`) | 0.03 | $/kWh | The utility's cost of supplying energy. Used in Energy Cost and Energy Revenue. |
| Retail Energy Cost ($/kWh) (`retailCost`) | 0.05 | $/kWh | The retail rate. Used in Energy Revenue. |
| PF Penalty (`pf_penalty`) | 50000 | $ | Penalty applied in a case when the substation power factor is at or below the threshold. |
| PF Threshold (`pf_threshold`) | 0.95 | power factor | Threshold for the penalty. |
| Avg motor value ($/MW) (`motor_value`) | 67000 | $/MW | Used to value estimated motor capacity lost to derating. |
| Avg motor lifetime (years) (`motor_lifetime`) | 20 | years | Used in the motor life-reduction formula. |
| Discount Rate (%) (`discountRate`) | 7 | % | Not used in any calculation. |

**Controller Parameters**

| Input | Default | Units / options | Description |
|---|---|---|---|
| Strategy (`strategy`) | constant | `constant`, `decentralized` | `decentralized`: the Controlled case uses the reactive power set by the Steinmetz controller. The `constant` strategy applies the selected power factor to each Wye inverter or equivalent Delta PV load. |
| Constant Power Factor (`constant_pf`) | 1.10 | unitless | Used only when Strategy = constant. A value between 0 and 1 sets a lagging power factor equal to the value. A value between 1 and 2 sets a leading power factor equal to 2 minus the value, so 1.10 means 0.90 leading. A value of 1.0 sets unity power factor and zero reactive power. |
| Zip Code (`zipCode`) | 64735 | 5-digit zip code | Not used in any calculation. |
| PV Connection (`pvConnection`) | Delta | `Wye`, `Delta` | `Wye`: the inverters stay as they are and the controller sets each one's `Q_Out`. `Delta`: each inverter and its panel are replaced with a delta-connected negative constant-power load at the nearest upstream three-phase node. Phase A PV goes to AB, phase B to BC and phase C to CA. Delta conversion requires one primary phase per PV unit. |
| Objective Function (`objectiveFunction`) | Phase to Ground (`VUF`) | `VUF` (Phase to Ground), `I0` (Phase to Phase) | `VUF` minimizes negative-sequence voltage unbalance at the critical node. `I0` minimizes zero-sequence current. `I0` is rejected when PV Connection is Delta. |
| Critical Node (`criticalNode`) | R1-12-47-1_node_17 | node name | The bus whose unbalance the controller minimizes. Only PV downstream of this node are controlled. |
| Iterations (`iterations`) | 5 | whole number | The maximum number of controller iterations. The controller stops early when the objective changes by less than 1e-5 between iterations. |

**Display Options** (these only affect the maps)

| Input | Default | Options | Description |
|---|---|---|---|
| Node Coloring By (`nodeCol`) | Per-Unit Voltage (`perUnitVoltage`) | Voltage (V), Voltage Imbalance (%), Per-Unit Voltage (unitless), 120 V Scaled Per-Unit Voltage (V), No Node Coloring | The value used to color nodes. |
| Layout Algorithm (`layoutAlgorithm`) | Geospatial | Geospatial, Force Directed | Geospatial uses the feeder's coordinates. Force Directed spaces elements evenly and is useful for feeders without coordinates. |
| Line Coloring By (`edgeCol`) | No Line Coloring (`None`) | Current (A), Apparent Power (kVA), Line Rating (A), Current vs. Line Rating (%), No Line Coloring | The value used to color lines. Apparent power sums the phase kVA at the sending end. Line colors use their own automatic scale. |
| Node Labels (`nodeLabs`) | No Label (`None`) | Component Name, Simulation Value, No Label | Text labels on nodes. |
| Line Labels (`edgeLabs`) | No Label (`None`) | Component Name, Fault Location, Simulation Value, Protective Devices, No Label | Text labels on lines. Fault Location shows no labels because this model does not place a fault. Protective Devices marks fuses (F), switches (S), reclosers (R) and sectionalizers (X). Simulation Value needs a Line Coloring By choice other than No Line Coloring. |
| Color Map (`customColormap`) | Viridis (`False`) | Viridis; Gray, Red, Blue | The color gradient. |
| Color Min (`colorMin`) | 0.92 | number or `auto` (lower case) | The lower end of the node color scale, in the selected node units. |
| Color Max (`colorMax`) | 1.08 | number or `auto` (lower case) | The upper end of the node color scale. |
| Image Resolution (sq. in.) (`rezSqIn`) | 225 | 1 to 9999 | The map image size. |

There are no file uploads.

### Outputs

**Circuit Locational Metrics.** Three tabs, Base, Solar and Controlled, each showing a map of the feeder for that case. The maps are colored by the Node Coloring and Line Coloring settings, which by default is per-unit voltage on a 0.92 to 1.08 scale. They are not colored by unbalance unless you choose Voltage Imbalance (%).

![Base, Solar and Controlled feeder maps](images/phaseBalance_1.png)

**Feeder Power Summary.** A table with columns Base Case, With Solar and Controlled Solar. All values come from the first recorded time step of a snapshot run. When GridLAB-D records several solver iterations for that instant, the report uses the final iteration.

- Load (W): total real power drawn by load objects, triplex nodes and triplex loads. For three-phase and split-phase ZIP loads the model adds the real power of the constant-current and impedance components at the simulated terminal voltage. This correction also applies to the motor and cost tables. The split-phase total includes both 120 V legs and the 240 V connection. With Delta connection, the PV loads' generation is added back so that this row shows customer load only.
- Distributed Generation (W): total real power from the PV.
- Losses (W): total real-power losses in transformers and overhead, underground and triplex lines.
- Substation Power (W): total real power measured at the SWING bus. Negative values indicate export.
- Substation VARs: total measured reactive power at the SWING bus. This includes the effects of capacitor banks and inverter dispatch.
- Substation Power Factor: P / sqrt(P² + Q²), where P and Q are the first recorded sample of `measured_power_A`, `_B` and `_C` at the SWING bus, summed over the three phases. When a link ends at the SWING bus, the meter can miss its flow. In that case the model sums signed real and reactive power at the SWING ends of all attached links. The sign follows P, so the value is negative if power flows back toward the substation, and a negative value always triggers the PF Penalty. It does not say whether the power factor is leading or lagging. At zero apparent power the factor is unavailable and no penalty applies.
- Max Derating: the largest motor derating (%) over the motors in the table below.
- Average Motor Lifetime Reduction (Years): the mean of the life-reduction value over the motors in the table below.

The last two rows show N/A when no loaded three-phase devices are found.

**Financial Summary.** Same columns. Rows: Energy Cost, Energy Revenue, PF Penalty and Estimated Value of Derated Motor Capacity (formulas under Methodology). Costs are shown with a leading minus sign.

**Inverter Power Outputs.** One row per PV unit, with complex power in VA for the Uncontrolled Solar and Controlled Solar cases. Columns are A, B, C for Wye connection and AB, BC, AC for Delta. Positive real power is generation. Wye fixed-PQ output is divided equally among the unit’s connected primary phases. A split-phase inverter’s entire output appears on its supplying primary phase. The table can be sorted and searched.

![Inverter Power Outputs table (Delta connection)](images/phaseBalance_3.png)

The screenshot was taken with an earlier version of the test feeder, so its power values (1000 to 3000 W) differ from the current file's 5000 and 10000 W.

**Three Phase Motor Loads Voltage and Imbalance.** Three tables, Base, Solar and Controlled. Each has one row for every three-phase load or node with positive real power on each of the three phases. Columns:

- Name
- Watts and VARs: sum over the three phases.
- V_A, V_B, V_C: voltage magnitudes in volts.
- Unbalance: in %.
- Motor Derating: in %.
- Life Reduction (Years)

When Strategy is `decentralized`, the critical node's row is highlighted in yellow. The tables can be sorted and searched.

**Raw Input and Output Files.** Links to the model's input and output files, including the GLM files and CSVs from each run.

## Methodology

### OpenDSS snapshots

OpenDSS converts the feeder separately for each case and controller iteration. It keeps the saved taps, capacitor switches and protective states fixed. Supply fixed inverter setpoints and static loads. Choose GridLAB-D for players, schedules, weather-dependent demand or house end uses. The controller measures complex voltages and incoming currents at the critical end of the upstream link. It uses the same inverter ratings, reactive limits and stopping rule in both engines.

The report uses solved terminal power for loads and inverters, including ZIP load components and negative Delta loads. Explicit constant-current load phasors retain their original angles. Supply power comes from the voltage sources. Each case saves its converted circuit and a voltage CSV. Line and transformer losses are net input minus output power in both engines. This avoids counting transfers between mutually coupled phases as real energy dissipation.

The offline test `tests/test_interconnection_engines.py` compares all three reports and every energized phase voltage against GridLAB-D on the loaded IEEE 13, IEEE 37 and Olin Barre co-op feeders. It adds a three-inverter fleet and runs two decentralized control iterations with a 1% tolerance. These fixed-control cases do not validate dynamic protection, automatic regulation or time-series behavior.

### GridLAB-D snapshots

1. **Base case.** The model reads the feeder and sets every `solar` and `inverter` object to OFFLINE. It tags each load or node object that has phases A, B and C as a three-phase bus to check for motor load. It then adds collectors for load, split-phase power, losses and inverter output, and a recorder for measured power at the SWING bus. The case is solved with the voltageDrop model's `drawPlot` function: a 20-second GridLAB-D run starting 2000-01-01 00:00:00, with schedules and climate removed and a voltage dump at the end.
2. **Controller.** `SteinmetzController` writes the feeder to GLM and finds the SWING bus, the feeder's topology, the line feeding the critical node and the PV downstream of it. Each PV's maximum reactive power is Q_max = sqrt(rated_power² − P_Out²). An inverter already running at its rating, as with the 10000 W units in the test feeder, has Q_max = 0. For decentralized control, the controller then repeats the following steps:
   - It runs GridLAB-D for one simulated minute.
   - It measures voltage and current at the critical node. The current points toward the node, even if the feeder defines the link in the opposite direction. The topology search skips fully open links, including normally open ties.
   - It computes the per-phase reactive power for a Steinmetz compensator. For Wye with VUF, this cancels the negative-sequence current. For Wye with I0, it cancels the zero-sequence current. For Delta with VUF, it uses the line-to-line Steinmetz formulas.
   - It splits each phase's reactive power among the downstream PV on that phase in proportion to their ratings, limits each share to ±Q_max, and writes the new setpoints (`Q_Out` for Wye, the PV loads' `constant_power` for Delta).

   The loop stops after Iterations passes or when the change in the objective (VUF in % or |I0| in A) falls below 1e-5. The controller saves the starting feeder (with PV, before any control) and the final feeder.
3. **Solar case.** The controller's starting feeder is solved like the Base case.
4. **Controlled case.** The controller's final feeder is solved like the Base case. For constant control, each PV unit has real power P = PF × P₀ and reactive power magnitude √(P₀² − P²), where P₀ is the initial real generation. A setting above one means PF = 2 − setting. Leading settings inject reactive power and lagging settings absorb it. Wye inverter setpoints use the generator sign convention. Equivalent Delta loads use the opposite sign.
5. **Unbalance at each three-phase bus** comes from the voltage dump:
   - With VUF, unbalance = |V₂| / |V₁| × 100, where V₁ and V₂ are the positive- and negative-sequence voltages.
   - With I0, unbalance = max(|V_A − V_B|, |V_A − V_C|, |V_B − V_C|) / mean(V_A, V_B, V_C) × 100, using voltage magnitudes.
6. **Motor effects** (u = unbalance in %):
   - Derating % = 0.0179 + 0.402·u + 0.134·u²
   - Life reduction (years) = motor_lifetime − 19.8·e^(−0.679·u)

   The code comments describe both formulas as curve fits to an NREL analysis. The previous version of this page cited the DOE motor guide listed under References.
7. **Financial rows:**
   - Energy Cost ($/h) = productionCost × Load (W) / 1,000
   - Energy Revenue ($/h) = (retailCost × Load (W) − productionCost × Distributed Generation (W)) / 1,000
   - PF Penalty = pf_penalty if the substation power factor is ≤ pf_threshold, otherwise 0
   - Estimated Value of Derated Motor Capacity ($) = motor_value ($/MW) × sum of each motor’s real power (MW) times its derating percentage divided by 100.

## Assumptions and Limitations

- Offline inverters do not participate in Delta conversion or reactive power dispatch. Each case is a single snapshot. PV output is each inverter's fixed `P_Out` from the feeder file, not output based on weather or time of day, and loads are at their values at the snapshot time.
- The energy rows assume one hour at the snapshot power levels. They do not estimate annual energy costs or revenue.
- Objective Function = Phase to Phase (I0) cannot be combined with PV Connection = Delta. The run stops with an error.
- Zip Code and Discount Rate are not used.
- Each loaded three-phase device in the motor table stands in for a motor. Its snapshot real power approximates installed motor capacity. The value of derated capacity is a screening estimate and should be kept separate from hourly energy costs and annual penalties.
- With the default motor lifetime of 20 years, the life-reduction formula gives 0.2 years at zero unbalance. It is zero at zero unbalance only when Avg motor lifetime is 19.8.
- The model uses the selected feeder or the sole input feeder after a rename. It excludes the generated `_solar.omd` and `_controlled.omd` files on reruns.
- The results tables load the DataTables library from cdn.datatables.net for sorting and searching. Without internet access the tables still display but cannot be sorted or searched.
- The default engine needs GridLAB-D on the system path. The OpenDSS option uses OpenDSSDirect.py.

## Related Models

- [voltageDrop](Models-~-voltageDrop.md): draws the same feeder maps for a single case and can color nodes by voltage imbalance.
- [solarEngineering](Models-~-solarEngineering.md): time-series GridLAB-D study of PV impacts on feeder voltages, losses and equipment.
- [derInterconnection](Models-~-derInterconnection.md): DER impact study (load flow, short circuit and effective grounding screens) in OpenDSS, on a GridLAB-D feeder.
- [cyberInverters](Models-~-cyberInverters.md): an experimental (hidden) model of inverter control and voltage unbalance using PyCIGAR.

## References

[1] DOE EERE Advanced Manufacturing Office, Premium Efficiency Motor Selection And Application Guide, 2014, https://www.energy.gov/sites/prod/files/2014/04/f15/amo_motors_handbook_web.pdf
