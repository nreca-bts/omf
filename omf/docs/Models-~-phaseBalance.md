## Introduction

The phaseBalance model asks how much a feeder's phase unbalance changes when rooftop solar is added, and how much of that unbalance can be removed by having the solar inverters supply or absorb reactive power. It is intended for distribution engineers and co-op planners who want to compare three cases on one feeder: no solar (Base), solar with no reactive-power control (Solar), and solar under control (Controlled). For each case it reports feeder power totals, substation power factor, voltage unbalance and estimated motor derating at three-phase buses, and a simple set of cost figures.

The model uses GridLAB-D. Each of the three cases is a short snapshot power flow run through the [voltageDrop](Models-~-voltageDrop.md) model's GridLAB-D code, which also draws the feeder maps. The Controlled case comes from an iterative controller (`omf/solvers/SteinmetzController.py`) that applies the Steinmetz method: it computes the per-phase reactive power that would cancel the unbalance at one chosen "critical node" and divides it among the inverters downstream of that node.

## Walkthrough

### Running the example

Choose **phaseBalance** from the New Model menu on the OMF home page, give the model a name, and create it. The new model is loaded with the test feeder `omf/static/testFiles/phase_balance_test.omd`. This feeder has a SWING bus named `R1-12-47-1_node_617`, 20 load objects, 598 triplex meters, and 598 solar panels with GridLAB-D inverters on split phases AS, BS and CS. Every inverter has `rated_power` 10000 VA; the 415 on phases AS and BS have `P_Out` 5000 W and the 183 on phase CS have `P_Out` 10000 W. The default critical node is `R1-12-47-1_node_17`, a three-phase (ABCN) node.

The defaults run with PV Connection = Delta, Objective Function = Phase to Ground (VUF), Strategy = constant and Constant Power Factor = 1.10. Under Limitations you will see that this default combination writes malformed inverter setpoints in the Controlled case, so for a clean comparison of controlled and uncontrolled solar, set Strategy to `decentralized` before clicking **Run Model**.

The feeder can be viewed or edited with the **Open Editor** button next to **Feeder**. A second test feeder, `omf/static/testFiles/phase_balance_test_2.omd`, is in the repository. It was used with critical node `R1-12-47-2_node_28`, Wye connection and Force Directed layout, but it is not loaded by default.

The run usually takes a few minutes. GridLAB-D runs three times to solve and draw the Base, Solar and Controlled maps, plus once for the controller's starting point and once per controller iteration.

### Inputs

**Feeder**

| Input | Default | Description |
|---|---|---|
| Feeder (`feederName1`, Open Editor button) | phase_balance_test | The feeder to study. It must have a SWING bus defined on an object whose type contains `node` (the controller does not look for the SWING bus on `meter` or `substation` objects), PV modeled as GridLAB-D `inverter` objects with whole-number `P_Out` and `rated_power` values, and a three-phase critical node. |

**Financial Variables**

| Input | Default | Units | Description |
|---|---|---|---|
| Production Energy Cost ($/kWh) (`productionCost`) | 0.03 | $/kWh | The utility's cost of supplying energy. Used in Energy Cost and Energy Revenue. |
| Retail Energy Cost ($/kWh) (`retailCost`) | 0.05 | $/kWh | The retail rate. Used in Energy Revenue. |
| PF Penalty (`pf_penalty`) | 50000 | $ | Penalty applied in a case when the substation power factor is at or below the threshold. |
| PF Threshold (`pf_threshold`) | 0.95 | power factor | Threshold for the penalty. |
| Avg motor value ($/MW) (`motor_value`) | 67000 | $ per motor (see Limitations) | Multiplied by the number of three-phase buses to give Motor Inefficiency. |
| Avg motor lifetime (years) (`motor_lifetime`) | 20 | years | Used in the motor life-reduction formula. |
| Discount Rate (%) (`discountRate`) | 7 | % | Not used in any calculation. |

**Controller Parameters**

| Input | Default | Units / options | Description |
|---|---|---|---|
| Strategy (`strategy`) | constant | `constant`, `decentralized` | `decentralized`: the Controlled case uses the reactive power set by the Steinmetz controller. `constant`: after the controller runs, the PV in the Controlled case are reset to the Constant Power Factor. This works only with Delta connection (see Methodology). |
| Constant Power Factor (`constant_pf`) | 1.10 | unitless | Used only when Strategy = constant. A value between 0 and 1 sets a lagging power factor equal to the value. A value between 1 and 2 sets a leading power factor equal to 2 minus the value, so 1.10 means 0.90 leading. A value of exactly 1.0 is not handled. |
| Zip Code (`zipCode`) | 64735 | 5-digit zip code | Not used in any calculation. |
| PV Connection (`pvConnection`) | Delta | `Wye`, `Delta` | `Wye`: the inverters stay as they are and the controller sets each one's `Q_Out`. `Delta`: each inverter and its panel are replaced with a delta-connected negative constant-power load at the nearest upstream three-phase node. Phase A PV goes to AB, phase B to BC and phase C to CA. |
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

**Feeder Power Summary.** A table with columns Base Case, With Solar and Controlled Solar. All values come from the first recorded time step of a snapshot run.

- Load (W): total real power drawn by load objects and triplex nodes. With Delta connection, the PV loads' generation is added back so that this row shows customer load only.
- Distributed Generation (W): total real power from the PV.
- Losses (W): total real-power losses in transformers and overhead, underground and triplex lines.
- VARs: the sum of reactive power on losses, PV and loads.
- Substation Power Factor: P / sqrt(P² + Q²), where P and Q are the first recorded sample of `measured_power_A`, `_B` and `_C` at the SWING bus, summed over the three phases. The sign follows P, so the value is negative if power flows back toward the substation, and a negative value always triggers the PF Penalty. It does not say whether the power factor is leading or lagging.
- Max Derating: the largest motor derating (%) over all three-phase buses.
- Average Motor Lifetime Reduction (Years): the mean of the life-reduction value over all three-phase buses.

The last two rows include every three-phase bus, also the ones with no load that are left out of the motor tables below.

**Financial Summary.** Same columns. Rows: Energy Cost, Energy Revenue, PF Penalty and Motor Inefficiency (formulas under Methodology). Costs are shown with a leading minus sign.

**Inverter Power Outputs.** One row per PV unit, with complex power in VA for the Uncontrolled Solar and Controlled Solar cases. Columns are A, B, C for Wye connection and AB, BC, AC for Delta. Positive real power is generation. The table can be sorted and searched.

![Inverter Power Outputs table (Delta connection)](images/phaseBalance_3.png)

The screenshot was taken with an earlier version of the test feeder, so its power values (1000 to 3000 W) differ from the current file's 5000 and 10000 W.

**Three Phase Motor Loads Voltage and Imbalance.** Three tables, Base, Solar and Controlled. Each has one row for every three-phase load or node with positive phase-A real power. Columns:

- Name
- Watts and VARs: sum over the three phases.
- V_A, V_B, V_C: voltage magnitudes in volts.
- Unbalance: in %.
- Motor Derating: in %.
- Life Reduction (Years)

When Strategy is `decentralized`, the critical node's row is highlighted in yellow. The tables can be sorted and searched.

**Raw Input and Output Files.** Links to the model's input and output files, including the GLM files and CSVs from each run.

## Methodology

1. **Base case.** The model reads the feeder and sets every `solar` and `inverter` object to OFFLINE. It tags each load or node object that has phases A, B and C as a three-phase bus ("motor"). It then adds collectors for load, triplex-node power, losses and inverter output, and a recorder for measured power at the SWING bus. The case is solved with the voltageDrop model's `drawPlot` function: a 20-second GridLAB-D run starting 2000-01-01 00:00:00, with schedules and climate removed and a voltage dump at the end.
2. **Controller.** `SteinmetzController` writes the feeder to GLM and finds the SWING bus, the feeder's topology, the line feeding the critical node and the PV downstream of it. Each PV's maximum reactive power is Q_max = sqrt(rated_power² − P_Out²). An inverter already running at its rating, as with the 10000 W units in the test feeder, has Q_max = 0. The controller then repeats the following steps:
   - It runs GridLAB-D for one simulated minute.
   - It reads the voltages at the critical node and the currents on the line feeding it.
   - It computes the per-phase reactive power for a Steinmetz compensator. For Wye with VUF, this cancels the negative-sequence current. For Wye with I0, it cancels the zero-sequence current. For Delta with VUF, it uses the line-to-line Steinmetz formulas.
   - It splits each phase's reactive power among the downstream PV on that phase in proportion to their ratings, limits each share to ±Q_max, and writes the new setpoints (`Q_Out` for Wye, the PV loads' `constant_power` for Delta).

   The loop stops after Iterations passes or when the change in the objective (VUF in % or |I0| in A) falls below 1e-5. The controller saves the starting feeder (with PV, before any control) and the final feeder.
3. **Solar case.** The controller's starting feeder is solved like the Base case.
4. **Controlled case.** The controller's final feeder is solved like the Base case. When Strategy = constant, each Delta PV load is first changed before the run. Its real power is set to PF × its current real power (PF = 2 − value for leading settings), and its reactive power is set to sqrt(P₀² − P²), where P₀ is its current real power.
5. **Unbalance at each three-phase bus** comes from the voltage dump:
   - With VUF, unbalance = |V₂| / |V₁| × 100, where V₁ and V₂ are the positive- and negative-sequence voltages.
   - With I0, unbalance = max(|V_A − V_B|, |V_A − V_C|, |V_B − V_C|) / mean(V_A, V_B, V_C) × 100, using voltage magnitudes.
6. **Motor effects** (u = unbalance in %):
   - Derating % = 0.0179 + 0.402·u + 0.134·u²
   - Life reduction (years) = motor_lifetime − 19.8·e^(−0.679·u)

   The code comments describe both formulas as curve fits to an NREL analysis. The previous version of this page cited the DOE motor guide listed under References.
7. **Financial rows:**
   - Energy Cost = productionCost × Load
   - Energy Revenue = retailCost × Load − productionCost × Distributed Generation (this assumes net metering)
   - PF Penalty = pf_penalty if the substation power factor is ≤ pf_threshold, otherwise 0
   - Motor Inefficiency = motor_value × the number of three-phase buses

## Assumptions and Limitations

- Each case is a single snapshot. PV output is each inverter's fixed `P_Out` from the feeder file, not output based on weather or time of day, and loads are at their values at the snapshot time.
- The financial rows multiply instantaneous power in watts by prices in $/kWh. They are not annual or hourly dollar amounts. Treat them as relative indicators between the three cases.
- With the default Strategy = constant and a leading Constant Power Factor (any value above 1, including the default 1.10), the code writes the PV loads' complex power without a sign between the real and imaginary parts, for example `-4500.02179.4j`. GridLAB-D cannot read this as the intended value, so the Controlled case results are not valid. A Constant Power Factor of exactly 1.0 writes the setpoint as `None`. Lagging values (below 1) are written with a correct sign. Use Strategy = decentralized to see the Steinmetz controller's results.
- Strategy = constant only changes Delta-connected PV. With Wye connection the Controlled case always shows the controller's `Q_Out` setpoints.
- Objective Function = Phase to Phase (I0) cannot be combined with PV Connection = Delta. The run stops with an error.
- If you re-open a model after changing Objective Function to Phase to Phase, the dropdown may show a different value from the one saved. Check that dropdown before running again.
- Zip Code and Discount Rate are not used.
- "Avg motor value ($/MW)" is used as dollars per three-phase bus, not per MW. Every load or node object with phases A, B and C counts as a motor, including plain three-phase junction nodes. So Motor Inefficiency is the same in all three cases and does not depend on unbalance.
- With the default motor lifetime of 20 years, the life-reduction formula gives 0.2 years at zero unbalance. It is zero at zero unbalance only when Avg motor lifetime is 19.8.
- The controller parses the GLM text line by line. `P_Out` and `rated_power` must be whole numbers, and inverter phases are read from the letters A, B or C in the `phases` field.
- The base feeder is the first `.omd` file found in the model folder. The model writes `_solar.omd` and `_controlled.omd` into the same folder, so a re-run may pick up one of those files instead of the original feeder. To avoid this, create a new model rather than re-running a finished one.
- The motor tables match names to power values by row order. If GridLAB-D writes the two outputs in a different order, a row's Watts and VARs may belong to another bus.
- The results tables load the DataTables library from cdn.datatables.net for sorting and searching. Without internet access the tables still display but cannot be sorted or searched.
- GridLAB-D must be installed and on the system path.

## Related Models

- [voltageDrop](Models-~-voltageDrop.md): draws the same feeder maps for a single case and can color nodes by voltage imbalance.
- [solarEngineering](Models-~-solarEngineering.md): time-series GridLAB-D study of PV impacts on feeder voltages, losses and equipment.
- [derInterconnection](Models-~-derInterconnection.md): DER impact study (load flow, short circuit and effective grounding screens) in OpenDSS, on a GridLAB-D feeder.
- [cyberInverters](Models-~-cyberInverters.md): an experimental (hidden) model of inverter control and voltage unbalance using PyCIGAR.

## References

[1] DOE EERE Advanced Manufacturing Office, Premium Efficiency Motor Selection And Application Guide, 2014, https://www.energy.gov/sites/prod/files/2014/04/f15/amo_motors_handbook_web.pdf
