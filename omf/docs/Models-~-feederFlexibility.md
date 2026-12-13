## Feeder flexibility

Compare the operating cost and voltage effects of conservation voltage reduction (CVR), demand response, efficiency and a proposed distributed generator. The study uses a separate OpenDSS power flow for each distinct combination of demand and controls. It leaves the saved feeder unchanged.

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
