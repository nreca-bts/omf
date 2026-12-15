## Feeder voltage distortion and protection

Use **feederQuality** to screen an OpenDSS feeder for harmonic distortion, fault current, interrupting duty and protective device coordination. It finds the fuses, reclosers and relays in the circuit, traces the protective path from the source to each bus, and checks each adjacent pair of devices at each type of fault at that bus. It also checks voltage distortion at every bus and current distortion at the points of common coupling (PCCs) against IEEE 519-2022.

The study solves a static OpenDSS circuit. It is a screen, not a protection study. Use actual equipment data and have a protection engineer check the results before selecting devices or changing settings. [What the screen leaves out](#what-the-screen-leaves-out) lists its limits.

### Run the example

1. Open **New Model → feederQuality**. The example uses IEEE 37 with an illustrative relay, recloser and two fuses that the model adds to its copy of the feeder (IEEE 37 itself has no protective devices):
   - relay `feeder_head` on line `l35` at the feeder head: IEEE C37.112 very inverse curve, 600 A pickup, time dial 1;
   - recloser `r710` on line `l30`: one fast and three delayed operations, 100 A pickup;
   - fuses `f735` on line `l18` and `f736` on line `l19`, rated 100 A.

   The recloser's fast and delayed curves and the fuses' minimum melt curve are columns of the example time-current CSV below, on a 100 A base. An OpenDSS fuse has only one curve and the example fuses have no `Delay`, so in the bus screen their total clearing equals minimum melt. The fuse backup check at bus 735 therefore shows about 224 ms of margin there, against about 185 ms in the detail table, which uses the CSV's clearing column. None of these settings comes from a real feeder.
2. Bus `735` is the detail bus. Enter a bus name without node suffixes when changing circuits. Leave **Study buses** blank to study every bus, or list buses separated by commas.
3. Set the interrupting rating in kA, the coordination margin in milliseconds and the voltage THD limit for the detail bus. The defaults are 5 kA, 20 ms and 5%.
4. Enter the default load current at orders 3, 5, 7, 11 and 13 as percentages of the fundamental. The example uses 3%, 5%, 4%, 1% and 0.5%, which are illustrative. Optionally upload a spectra file to give some loads or buses their own spectrum.
5. Optionally list PCC buses and their maximum demand currents. By default the PCC is the detail bus and its maximum demand comes from the load data.
6. Run the study. In the example:
   - bus 735 is **Miscoordinated**: at the largest fault current, about 1,815 A, the recloser's fast trip clears 15.4 ms before fuse `f735` starts to melt, short of the 20 ms margin;
   - bus 736 is **Coordinated**, the buses below only the relay show **Single device**, and the substation buses show **No devices**;
   - IEEE 37 is an ungrounded delta system, so phase-to-ground faults draw about 2 A and no overcurrent device operates for them. The table says so in its last column.

### Inputs

| Input | Default | Meaning |
|---|---|---|
| OpenDSS bus name | `735` | The detail bus for the single-bus tables and the default PCC. |
| Time-current curves | example CSV | One recloser and fuse curve pair for the detail-bus fuse saving table. |
| Study buses | blank (every bus) | Buses for the fault and coordination study. |
| Interrupting rating | 5 kA | Duty at the detail bus. |
| Time margin | 20 ms | Required margin for every coordination check. |
| Voltage THD limit | 5% | Limit for the detail-bus table only. The bus table uses IEEE 519. |
| Order 3 to 13 current | 3, 5, 4, 1, 0.5% | Spectrum for every load that the spectra file does not name. |
| Spectra by load or bus | none | Optional CSV, described below. |
| PCC buses | blank (the detail bus) | Buses for the current distortion check. |
| PCC maximum demand | blank (from the load data) | One current in amps per PCC bus, separated by commas. |

The feeder goes through the same checks as [feederFlexibility](Models-~-feederFlexibility.md#scope-and-checks): only object definitions with inline data, the voltage bases and the base frequency reach OpenDSS, and a feeder that uses script commands, files, user models or property names OpenDSS does not have stops the run.

Studies saved before these inputs existed still run: they study every bus, use the detail bus as the PCC, take demand from the load data and use the order fields for every load.

### Protective devices and paths

The model reads every `Fuse`, `Recloser`, `Relay` and `SwtControl` object from the compiled OpenDSS circuit. OpenDSS has no sectionalizer or breaker object; a relay stands for a breaker and its relay. GridLAB-D feeders are not accepted.

Each device sits on the element it monitors (`MonitoredObj`). The model joins the enabled, closed series elements into a network and orients it away from the main voltage source by breadth-first search. The devices on the elements between the source and a bus form that bus's protective path. The device table gives each device's upstream bus, the next device upstream, the number of buses beyond it and the load current through it in the snapshot solution. A device is listed but not used when it is disabled, its element is missing or open, or its element closes a loop.

Devices only supply settings: they are disabled during the power flow, harmonic and fault solutions so none of them operates.

### Device curves

Device curves come from two sources:

- `TCC_Curve` objects defined in the feeder. Current values are multiples of the device pickup (`RatedCurrent` for a fuse, `PhaseTrip` or `GroundTrip` for a recloser or relay).
- The IEEE C37.112 inverse-time equations, t = TD × (A / (M^p − 1) + B) for M > 1, where M is the current divided by the pickup. A relay or recloser that names `mod_inv`, `very_inv` or `ext_inv` without the feeder defining that curve uses these constants from IEEE Std C37.112-1996, Table 1. C37.112-2018 superseded that edition; the constants were taken from a relay manufacturer's reproduction of the 1996 table, not from the standard itself:

| Curve | A | B | p |
|---|---|---|---|
| `mod_inv`, moderately inverse | 0.0515 | 0.1140 | 0.02 |
| `very_inv`, very inverse | 19.61 | 0.491 | 2.0 |
| `ext_inv`, extremely inverse | 28.2 | 0.1217 | 2.0 |

OpenDSS's own `mod_inv`, `very_inv` and `ext_inv` curves are samples of these equations, and the tests check that they agree. OpenDSS also defines `A`, `D`, `TLink`, `KLink` and other default curves with generic points. The model has no fuse curves of its own because it has no cited source for K or T link points, so a device that relies on one of these defaults is reported as **No curve data** until the feeder defines the curve from manufacturer data.

Operating times follow the OpenDSS property definitions:

- **Fuse.** Minimum melt is the curve time. Total clearing adds `Delay`, which OpenDSS describes as the fuse clearing time. With `Delay` at 0 the screen uses one curve for both.
- **Recloser.** Each curve time is multiplied by its time dial (`TDPhFast`, `TDPhDelayed` and the ground equivalents) and `Delay` is added. The first operation uses the fast curve when `NumFast` is at least 1. Lockout uses the delayed curve when `Shots` exceeds `NumFast`. `PhaseInst` and `GroundInst` trip the first operation in 0.01 s plus `Delay`.
- **Relay.** Only overcurrent relays (`Type=Current`) with a curve or instantaneous setting are checked. The curve time is multiplied by `TDPhase` or `TDGround`, `PhaseInst` and `GroundInst` trip in 0.01 s, and `BreakerTime` is added. Definite-time relays (`Delay` above 0) and other relay types are listed but not checked. Voltage, reverse power, 47 and generic relays do not clear faults by overcurrent, so like switch controls they are left out of the pairs and the devices on either side of them are paired. A 46, distance, TD21 or DOC relay is a fault-clearing device the screen cannot time, so the pairs it belongs to have **No curve data**.
- Ground elements see the fault current only for a phase-to-ground fault.
- Below the first point of a curve the device does not operate. Beyond the last point the model does not extrapolate and reports **Outside curve**.

### Fault study and coordination

The OpenDSS fault study gives each selected bus's open-circuit voltages and short-circuit impedance matrix. For a phase-to-ground fault the model divides that phase's voltage by its driving-point impedance. For a phase pair it uses the voltage difference and the sum of the two self impedances minus both mutual terms. For a bus with three phase terminals it also reports the largest current with all three grounded. These are symmetrical RMS currents for bolted faults.

On a radial path from one source every device carries the whole fault current. Across a transformer the current is scaled by the ratio of the nominal voltages, and ground elements on the other side are not credited because a delta winding blocks zero-sequence current.

Each adjacent pair of devices on a bus's path is checked at every fault type at that bus, and the worst result is kept:

- **Recloser over fuse**, two checks. *Fuse saving*: the recloser's first trip must come at least the margin before the fuse's minimum melt. *Fuse backup*: the recloser's lockout trip must come at least the margin after the fuse's total clearing.
- **Any other pair** (fuse over fuse, relay over recloser, relay over fuse, recloser over recloser and so on). *Selectivity*: the upstream device's backup time (fuse minimum melt, recloser lockout trip or relay trip) must come at least the margin after the downstream device clears.

A check **meets margin**, needs **review** (gap below the margin, or the device that should operate first does not operate while the other does), is **outside curve**, has **no curve data**, or is **not applicable** (neither device operates). A bus is **Coordinated**, **Miscoordinated** (any review), **Incomplete** (missing or out-of-range data), **Single device**, **No devices** or **No source path**. The bus table also lists the fault types for which the nearest device does not operate.

The page lists the pair checks that did not meet the margin, with the reason: **Review**, **Outside curve**, **No curve data** or **Not applicable**. `output_coordination.csv` has every pair at every bus with its worst fault, current and margin.

### Detail bus tables

The first two tables keep the single-bus screen. The voltage table reports RMS volts to ground for individual phase nodes and between phases for pairs at the detail bus, and its THD is checked against the THD limit input. The duty table compares each fault current at the detail bus with the interrupting rating and checks the uploaded curve pair, assuming both devices carry the full bus fault current. `output_deviceDuty.csv` holds that table.

Replace the illustrative CSV with manufacturer data on a common current axis. Include the following header, then 2 to 2,000 rows. Current in amperes must be positive and strictly increasing. Times in seconds must be positive and minimum melt must be at or before total clearing.

```csv
current_A,fast_clear_s,fuse_melt_s,fuse_clear_s,slow_trip_s
100,0.3,5,8,12
200,0.15,1.5,2.4,4
```

### Harmonic spectra

OpenDSS solves the fundamental and each of orders 3, 5, 7, 11 and 13 separately. Loads inject current at each order as a percentage of their fundamental current, with zero specified phase angles. Every load uses the order fields unless the optional spectra CSV names it or its bus:

```csv
target,h3,h5,h7,h11,h13
load.s735c,2,6,4,2,1
bus.742,0,8,5,3,2
```

A `bus.` row applies to every load at that bus. A `load.` row wins over its bus's row. Percentages run from 0 to 100. A target that is not a load, or a bus with no load, stops the run.

### Voltage distortion by bus

The model reads every node voltage at the fundamental and each order. A bus's THD is the largest, over its phase-to-ground and phase-to-phase voltages of at least 1 V, of 100 times the root sum of squares of the harmonic voltages divided by the fundamental. Its largest order is the largest single harmonic voltage as a percentage of the fundamental.

Both are checked against IEEE Std 519-2022, Table 1, by the bus's nominal line-to-line voltage from the OpenDSS voltage bases:

| Bus voltage at PCC | Individual harmonic (%) | THD (%) |
|---|---|---|
| 1 kV and below | 5.0 | 8.0 |
| Above 1 kV to 69 kV | 3.0 | 5.0 |
| Above 69 kV to 161 kV | 1.5 | 2.5 |
| Above 161 kV | 1.0 | 1.5 |

IEEE 519 sets these limits at the PCC. Applying them at every bus is a screening convention. A bus without a voltage base is reported as **No voltage base**, and a bus with no fundamental voltage as **De-energized**.

### Current distortion at the PCC

The current at a PCC is the sum of the load currents at that bus, by phase. For each phase, the model computes each order's current and the total demand distortion (TDD) as percentages of the maximum demand current IL, and reports the largest phase.

IL is the entered maximum demand current for that PCC, or, when the field is blank, the largest phase current of the loads at the PCC in the fundamental solution. The derived value equals maximum demand only if the load kW in the feeder is the peak demand. The page shows which source was used.

ISC is the largest fault current at the PCC bus from the fault study. The nominal line-to-line voltage of the PCC bus selects the table of IEEE Std 519-2022 and the ratio ISC/IL selects its row. The limits are percentages of IL.

Table 2, systems rated 120 V through 69 kV:

| ISC/IL | 2 ≤ h < 11 | 11 ≤ h < 17 | 17 ≤ h < 23 | 23 ≤ h < 35 | 35 ≤ h ≤ 50 | TDD |
|---|---|---|---|---|---|---|
| below 20 | 4.0 | 2.0 | 1.5 | 0.6 | 0.3 | 5.0 |
| 20 to below 50 | 7.0 | 3.5 | 2.5 | 1.0 | 0.5 | 8.0 |
| 50 to below 100 | 10.0 | 4.5 | 4.0 | 1.5 | 0.7 | 12.0 |
| 100 to below 1000 | 12.0 | 5.5 | 5.0 | 2.0 | 1.0 | 15.0 |
| 1000 and above | 15.0 | 7.0 | 6.0 | 2.5 | 1.4 | 20.0 |

Table 3, systems rated above 69 kV through 161 kV:

| ISC/IL | 2 ≤ h < 11 | 11 ≤ h < 17 | 17 ≤ h < 23 | 23 ≤ h < 35 | 35 ≤ h ≤ 50 | TDD |
|---|---|---|---|---|---|---|
| below 20 | 2.0 | 1.0 | 0.75 | 0.3 | 0.15 | 2.5 |
| 20 to below 50 | 3.5 | 1.75 | 1.25 | 0.5 | 0.25 | 4.0 |
| 50 to below 100 | 5.0 | 2.25 | 2.0 | 0.75 | 0.35 | 6.0 |
| 100 to below 1000 | 6.0 | 2.75 | 2.5 | 1.0 | 0.5 | 7.5 |
| 1000 and above | 7.5 | 3.5 | 3.0 | 1.25 | 0.7 | 10.0 |

Table 4, systems rated above 161 kV:

| ISC/IL | 2 ≤ h < 11 | 11 ≤ h < 17 | 17 ≤ h < 23 | 23 ≤ h < 35 | 35 ≤ h ≤ 50 | TDD |
|---|---|---|---|---|---|---|
| below 25 | 1.0 | 0.5 | 0.38 | 0.15 | 0.1 | 1.5 |
| 25 to below 50 | 2.0 | 1.0 | 0.75 | 0.3 | 0.15 | 2.5 |
| 50 and above | 3.0 | 1.5 | 1.15 | 0.45 | 0.22 | 3.75 |

The values of Tables 3 and 4 were taken from a utility handbook that reproduces them as the IEEE 519 limits (PacifiCorp Engineering Handbook 1C.4.1, 2024), not from the standard itself; check them against the standard before relying on them. The model's orders are all odd, so the standard's reduced limits for even harmonics do not arise. The standard's last two rows of Tables 2 and 3 read "100 < 1000" and "> 1000", so a ratio of exactly 1000 is ambiguous; the model puts it in the top row. A PCC below 120 V is reported as **Below 120 V** and not checked. A PCC bus with no load is reported as **No load at this bus**.

### Map

`output_busScreen.csv` has one row per bus, named as in the feeder file: the largest fault current, the coordination result and the voltage THD. It uses the map's color file format, with bus names in the first column. The page shows the feeder map colored by the coordination result. Choose fault current or THD in the map's **Result overlay** menu.

### What the screen leaves out

- **One source, radial paths.** Fault current through every device on a path is taken to be the bus fault current. Distributed generation, other sources, parallel paths, load current and motor contribution are ignored. A loop or second source produces a warning.
- **Transformers** are handled only by the nominal voltage ratio. The phase shift of delta-wye transformers, which changes how an unbalanced fault's current divides among phases, is ignored.
- **Bolted, symmetrical faults.** No fault resistance, DC offset, asymmetrical or peak duty.
- **Coordination** compares the curves at each bus's fault currents only. It does not model fuse preloading or ambient temperature, device tolerances, reset times, cumulative heating over recloser shots, the recloser's sequence coordination with another recloser's fast curve, or any 75% or similar melt-ratio rule. Use the margin input for your practice's allowance.
- **Curves** are only as good as the feeder's `TCC_Curve` data. The example settings are illustrative.
- **Harmonics** use one current spectrum per load with zero phase angles, five orders, a single snapshot and the loads' OpenDSS harmonic models. Phase diversity among sources, other orders, resonance outside the solved orders and changes over time can change actual distortion.
- **IEEE 519** is applied as a screen. The standard assesses measured values over time, with percentile statistics, at the PCC between the utility and a customer. It is not a measurement plan.
