## Feeder flexibility

Compare the operating cost and voltage effects of conservation voltage reduction (CVR), demand response, efficiency and a proposed distributed generator. The study uses a separate OpenDSS power flow for each distinct combination of demand and controls. It leaves the saved feeder unchanged.

Set **Study** to **Volt-VAR optimization (screening)** to search instead for a schedule of regulator taps, capacitor states and inverter reactive power over a whole load period. See [Volt-VAR optimization](#volt-var-optimization-screening-study) below. Saved studies, which have no Study input, keep the scenario comparison.

### Run the example

1. Create a **feederFlexibility** study. The supplied IEEE 37 circuit has unbalanced delta loads and two voltage regulators.
2. Review the 24 load multipliers and the hourly event window. The example repeats a representative day 30 times, with an event each day from 4 pm through 8 pm. The last hour starts at 8 pm.
3. Select **Run Model**. Check hours outside the service band before comparing savings. In **Event day**, switch between scenarios to inspect substation power, voltage and tap changes.
4. Open the CSV files under **Raw Input and Output Files** to inspect the billing components, reactive output and hourly control settings.

For example, with the supplied rates and loads, the baseline peak is about 2,565 kW. The 80 kW generator reduces that peak by about 84 kW because losses and voltage-sensitive demand also change. Try reducing the number of event days to 29. With the same peak on the remaining day, dispatch saves energy but leaves the monthly demand charge unchanged.

### Inputs

| Setting | Example | Use |
|---|---|---|
| Feeder | ieee37.dss | Open the editor to change the circuit. Save edits and refresh the study before running. |
| Hourly load multipliers | 24 comma-separated values from 0.48 to 1.00 | Enter a multiplier from 0 to 5 for each hour starting at midnight. Positive-demand loads scale their real and reactive ratings together. Fixed reactive shunts and existing generation retain their feeder settings. |
| Billing period and event days | 30 and 30 | Choose 1–31 days and at least one event day within that period. |
| Load model | As modeled | Preserve the feeder's original loads or replace positive-demand loads with constant power, current, impedance or a CVR exponent model. |
| Real and reactive power exponents | 0.8 and 2 | For the exponent model, power varies with the terminal voltage in per unit raised to each exponent. The sensitivity table tests this model even when another one is selected. |
| Voltage control method | Automatic | Adjust all enabled RegControl forward targets. When there are none, adjust source voltage. Choose **Source voltage** to test that change even with active regulators. |
| Separate control test | +1% | Apply a signed percentage change to the targets or source voltage. The result shows any violations. |
| Maximum CVR reduction | 3% | Try the requested reduction, then progressively smaller reductions on a 0.5 percentage point grid. Use the largest tested reduction meeting both voltage limits. If none works, keep the unmodified target and report any remaining violations. |
| Service limits | 0.95–1.05 pu | Check every enabled load terminal. A violation at any terminal counts as one hour outside the band. |
| Efficiency | 5% | Reduce positive-demand load ratings in every hour. |
| Event window | 16 to 21 | Include the first hour and exclude the end hour. Choose a window within one day. |
| Demand response | 10% | Curtail demand in event hours. In the combined case, the percentage applies to demand remaining after efficiency. |
| DER site and dispatch | Largest load, 80 kW, 20 kvar | Enter a load name without the `load.` prefix or leave blank. A new fixed-output generator uses that load’s bus, connection, phases and rated voltage during events. Positive kvar supplies reactive power and negative kvar absorbs it. |
| Prices | $0.08/kWh, $15/kW, $0.03/kWh | Price grid imports, the single highest import in the billing period and measured DER production respectively. |

### Reading the results

The table compares the baseline, signed voltage-control test, CVR, demand response, efficiency, DER dispatch and the combined case. **Combined** solves efficiency and CVR every day, adding demand response and DER dispatch in event hours. The separate voltage-control test is excluded. Adding the four individual savings can misstate combined savings because voltage, losses and peak hour change.

- **Imports** sum positive substation kW over one-hour intervals, weighted by the number of days each profile represents. Exports appear separately and earn no credit. The demand charge uses the largest import across event and ordinary days. Negative savings indicate a cost increase.
- **Cost** adds purchased energy, peak demand and variable DER operating costs. **Savings** subtracts each cost from the baseline cost. These estimates exclude program costs, capital costs, taxes, fixed charges and any later rebound from curtailment.
- **Service voltage** uses terminal phasors and each load’s own rating. Delta loads use line-to-line voltage and wye loads use voltage to neutral. The bounds describe modeled terminals. They cannot establish compliance at unmodeled customer meters.
- **Load response** compares five load models at the original peak hour using the same CVR target change. The CVR factor divides the fractional reduction in real load power by the fractional reduction in mean terminal voltage. A value near zero indicates little load response. A dash means the denominator or initial load was too small. Check the in-band column for each alternative.
- **flexibilitySummary.csv** contains the billing components, loss and generation energy, signed savings and voltage checks. **flexibilityHourly.csv** contains the event-day readings and, when needed, the combined profile on ordinary days. On ordinary days the standalone response and DER profiles equal the baseline. Efficiency, voltage control and CVR repeat their event-day profiles.

### Scope and checks

Each hour starts from the saved circuit, with OpenDSS solving the controls to equilibrium. This is a planning screen. It does not carry tap history, storage state of charge, temperature, weather or load-shape state across hours. A dispatch schedule assumes the resource can supply the requested output. Check equipment ratings, availability and event duration separately. OpenDSS can change the load response outside its voltage-model limits.

Use an OpenDSS feeder with inline data. External files and script commands are unsupported. A static GridLAB-D circuit can also be converted. Its regulator taps and switch states remain as modeled, and the study changes the OpenDSS source when no RegControl is present. Unsupported conversions such as houses requiring end-use simulation stop the run. Use [cvrDynamic](Models-~-cvrDynamic.md) for GridLAB-D's hourly integrated volt-VAR simulation.

The offline cross-engine tests use the loaded IEEE 13 GLM, IEEE 37 and Olin Barre with fixed controls. For each feeder they compare baseline, 2% lower source voltage, 10% demand reduction, 5% efficiency and a 5 kW / 2 kvar injection. Every energized phase voltage, substation kW and change in kW must agree within 1%. The constant-power Olin Barre case illustrates why a lower voltage can increase losses and purchased energy. This comparison covers the tested static cases. It does not validate a dynamic change of engine for cvrDynamic.

### Volt-VAR optimization (screening study)

This mode is a screening study. Its search is a heuristic: it finds a schedule that keeps the limits below where it can and lowers the objective, but it does not prove that schedule optimal, and a better one may exist. Use it to estimate what coordinated volt-VAR control could save on a feeder and which devices it would use, not as a control design.

**Run it.** Set Study to Volt-VAR optimization, choose the objective, and select **Run Model**. With the supplied IEEE 37 feeder and the other inputs at their defaults, the search covers 720 hourly steps (the representative day over 30 days) in about 6 seconds. The feeder's own regulator controls give 1,334,518 kWh of feeder energy and the optimized schedule 1,317,637 kWh, 1.3% less, with a 3 kW lower peak and no service voltage violation. It uses 1,677 tap operations where the feeder's controls use 538, up to the 30 a day allowed for one regulator. The feeder's controls load a line or transformer above its normal rating in 210 steps (at most 122%), and the optimized schedule in 179, never beyond the allowance. With loads as modeled, 15 of the feeder's 30 loads are constant power, and only its constant-impedance and exponential loads respond to the lower voltage; choose a load model to test other load responses.

**Inputs.** The mode also uses Feeder, the representative day and Billing period (when no load period file is given), Load model and exponents, Service limits and the prices above.

| Setting | Default | Use |
|---|---|---|
| Study | Scenario comparison | Volt-VAR optimization runs this mode. |
| Objective | Lower feeder demand (CVR) | Lower the feeder's net demand at the substation in each step, which over the period is its energy, or lower its losses. |
| Inverter reactive power | Scheduled reactive power | For each generator and PV system in the feeder, search one reactive power setting each step, or one volt-VAR reference voltage, or leave them as modeled. See Method. |
| Voltage limits apply at | Load terminals | Load terminals: each load's service voltage (see Scope and checks). Load terminals and bus nodes: also every phase node of every bus except the source bus, line to neutral on the bus's voltage base from the feeder's `voltagebases` setting. Use the second only for a four-wire wye feeder: on a three-wire delta feeder, such as the supplied IEEE 37, a node's voltage to ground is not a service voltage and can sit outside the limits whatever the settings. |
| Load period (.csv file) | None | Optional. A header row, then one row per time step. The `load` column multiplies every load (OpenDSS LoadMult) and the optional `der` column multiplies every generator's kW and every PV system's irradiance; a `time`, `timestamp` or `datetime` column of dates and times must advance by the load period time step in most of its first 1,000 rows, so that each row's energy covers the right hours. Other columns, and a time column of other values such as row numbers, are ignored. Values run from 0 to 5. A file can hold one year of steps. Without a file, the study repeats the 24 hourly multipliers over the billing period, with `der` 1. |
| Load period time step | 60 minutes | The time step of the file's rows, from 1 to 60 minutes. It must divide one day, and match the file's time column if it has one of dates and times. Ignored without a file. |
| Switching operations per capacitor per day | 6 | Each capacitor bank's limit of state changes in each day. Krok and Genc (2011 American Control Conference, "A Coordinated Optimization Approach to Volt/VAr Control for Large Power Distribution Networks") give 40,000 to 50,000 switching cycles as a typical bank design life, an average of 6 to 7 a day. |
| Tap operations per regulator per day | 30 | Each regulator's limit of tap steps in each day. This default is a planning assumption, not a standard value: set the limit your maintenance practice allows. |
| Search time limit | 10 minutes | After this time, the step being searched keeps the best settings found so far, the remaining steps hold them, and the page says how many. The limit is checked between power flows, so a run can end a little after it. It bounds the search only: the baseline's power flow at every step, and each held step's, run whatever the limit, so a long period on a large feeder can take longer. |

The default service limits, 0.95 to 1.05 pu, are ANSI C84.1 Range A for service voltage, 114 to 126 V on a 120 V base. Range A applies to service voltage; checked at primary bus nodes, the same per-unit limits stand in for it and do not allow for the drop through distribution transformers and secondaries.

**Method.** Each time step is a snapshot OpenDSS power flow of the circuit, compiled once.

1. **Baseline.** The feeder's own RegControls and CapControls act at each step from the settings they reached at the last step (OpenDSS static control mode), with generators and PV systems as modeled.
2. **Search.** With the feeder's controls off, each step starts from the previous step's settings (warm start) and tries, in turn: switching each capacitor in or out; moving each regulator's tap one step up or down, repeatedly while that helps; and, for inverters, a bounded golden-section search of the one continuous setting. It repeats these until no change helps, or 400 candidate settings have been solved in that step. It keeps a change only when it lowers the total voltage violation; or, with no more violation, lowers the loading of lines and transformers beyond their allowance (each one's normal rating, or the baseline's loading of it at that step where that is higher); or, with neither more, lowers the objective by more than 0.01% of it and more than 0.01 kW.
3. **Limits.** Every change stays within the regulator's tap range and its RegControl's maximum tap change per step, and within each device's daily operation limit. Operations are counted between steps, including the change into the first step of each day; the first step's settings are the starting point. A change that lowers only the objective is kept only if the device still has enough operations that day to rejoin a fallback schedule at the next step and follow it to the end of the day, so a greedy search does not use up a day's operations before a violation it must correct.
4. **Second fallback.** The fallback schedule is the baseline. If the search still leaves a step with a voltage violation or loading beyond the allowance, a pass that changes settings only to reduce them gives a second fallback schedule, the search runs again with it, and the study keeps the result with fewer voltage violation steps, then fewer steps beyond the loading allowance, then less total violation, then less loading excess, then the lower objective. The page says which fallback it kept.
5. **Inverters.** Each generator and PV system is treated as an inverter. Its reactive power limit at each step is the smaller of 44% of its kVA rating, IEEE 1547-2018 Category B's minimum reactive capability, and the kVA left after its active power; with no active power it gives none. Scheduled reactive power gives every inverter the same share of its limit, from -1 (absorb) to 1 (inject). The volt-VAR option puts every inverter on the IEEE 1547-2018 Category B default curve (no reactive power within 2% of the reference voltage, the full 44% at 8% from it, the same curve as the inverter controls in derInterconnection) and searches one reference voltage between 0.95 and 1.05 pu, the range IEEE 1547-2018 allows for it; each power flow iterates the inverters onto the curve. As modeled, in the baseline and with Inverter reactive power set to As modeled, each inverter keeps the reactive power its OpenDSS definition gives it: a generator keeps its power factor as the `der` column changes its kW, and a PV system keeps its power factor or its fixed kvar.

**Results.** A table compares the baseline and the optimized schedule: feeder energy, peak demand, losses, the energy and demand cost at the input rates (the billing peak rate is charged once, on the highest demand of the whole period, so a load period file longer than one billing period understates demand charges), steps with a violation, lowest and highest service voltage, the highest line or transformer loading, steps with an element above its normal rating, steps loading an element above both its rating and the baseline's loading, and tap and capacitor operations in total and by the busiest device in a day. Charts show demand, service voltages against the limits, and the optimized taps, capacitor states and inverter reactive power. A map shows each load's and bus's lowest and highest service voltage over the period, before and after: choose a column under Result overlay in the map's layer list. Raw files:

- `vvoSummary.csv`: the table, with the change.
- `vvoSchedule.csv`: every step's load and DER multipliers, demand, losses, lowest and highest service voltage, highest line or transformer loading, and each regulator's tap and capacitor's state for both runs, each inverter's reactive power (the setting the search chose, or its output as modeled) and the inverter setting, and whether the time limit held the step.
- `vvoVoltages.csv`: the map's values, by load and bus name for an OpenDSS feeder and by GridLAB-D object for a converted one.

**Scope and checks.**

- By default, voltage limits apply at load terminals, as in the scenario comparison: line to line for delta loads and line to neutral for wye loads, each on its own rating. Buses without loads are not checked, because a line-to-ground node voltage is not a service voltage on a delta feeder. With Voltage limits apply at set to load terminals and bus nodes, every phase node of every bus but the source bus is also checked, line to neutral; the page and `vvoSummary.csv` then call the voltages load terminal and bus node voltages instead of service voltages, and the map's bus rows include the bus nodes.
- Line and transformer loading (including regulators and switches) is checked against each element's normal rating as OpenDSS gives it: `normamps` for a line (400 A when the feeder sets none) and `normhkva` for a transformer (110% of its rating when the feeder sets none). The search never lowers the objective by loading an element above that rating, or above the baseline's loading of it at that step where the baseline already exceeds it. A change that corrects a voltage violation can raise loading, and the operation limits can leave no setting within the allowance; the page counts those steps. Emergency ratings, reverse power and short-circuit duty are not checked.
- All inverters share one setting at each step; the study does not set each inverter separately. A feeder with InvControl or ExpControl objects stops with a message, as the study sets inverter reactive power itself.
- Capacitors are switched as whole banks. A GridLAB-D feeder is converted with fixed regulator taps and no capacitor controls, so the study can switch its capacitors but cannot move its regulators.
- Each step is independent apart from the device settings carried over. Load dynamics, time delays and the order in which real controllers would act are not modeled.
- The search and its tests cover the bundled IEEE 37 feeder, the IEEE 13 node feeder with its regulators set to hold 126 V (a planted overvoltage, which the search removes in every step), an inverter at the end of a long line, and converted GridLAB-D feeders.
