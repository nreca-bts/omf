## Introduction

The outageResilience model finds the investments that keep a feeder's customers energized through outages and prices them. It weighs hardening, undergrounding, covered conductor, vegetation work, animal guards, reclosers, fuses, sectionalizers, switches and their remote control, tie lines and backup diesel generators against the feeder's outages, and proposes the set that pays on the customers' cost of outages.

The model answers these questions.

- Which upgrades keep customers energized through outages, and at what cost?
- How much does each upgrade lower the customers' and the utility's cost of outages a year?
- How do SAIDI, SAIFI, CAIDI, MAIFI_E and ASAI change with the upgrades?
- Does a utility's own plan pay for itself, and what would the model add to it?
- Where on the feeder do the outages and their costs concentrate?

It is for outages under normal conditions. It is not a recovery tool for storms or major event days, since failure rates are averages over normal weather and the model discards no outage of a record, so leave the outages of such days out of it.

The user states what fails, an outage record or failure rates, and lists what it wants built, which the model installs whatever its benefit/cost, with a warning for one that does not pay. With Default Model Upgrades On it also generates line work, animal guards, protective devices, remote control, new ties between feeders and backup generators from the feeder's structure and its outages, the way utilities place them. For every portfolio, a set of upgrades evaluated together, it works out which customers each outage still interrupts and for how long, prices those interruptions, weights them by how often the outages happen and compares the yearly cost of outages avoided with the yearly cost of the upgrades. A greedy search then adds the generated options that pay, one at a time. The circuit upgrades, the model's proposal, are the custom user upgrades and the search's picks.

```text
Feeder + Customers + OutageSet + custom user and default model UpgradeSets
  -> Evaluator, for each portfolio and each group of overlapping outages
       1. line work and animal guards prevent their share of the outages they address
       2. the extent engine decides which loads are out, when, and the crews' switching steps
       3. overlapping outages go on one timeline
       4. backup generators carry their loads after a 10-second takeover while their fuel lasts
       5. indices and the customers' and utility's costs, weighted by how often each case happens
  -> economics against the existing circuit (annual cost, avoided cost, B/C, NPV, payback)
  -> the custom user upgrades installed, then the greedy search and its removal pass
  -> the report, the maps and the search's log
```

### Moving from an older outage study

Start a new **outageResilience** study to compare feeder upgrades. Saved **newResDist** and **outageCost** studies still open and rerun with their original models. To reuse an outage history, prepare the [Outages File](#outages-file) with the failed components, causes and start and end times. The model determines which loads lose power from the feeder topology. Recorded meter lists and critical-load flags do not transfer automatically.

## Walkthrough

The defaults are loaded and ready to run, on the bundled iowa240 circuit with a small outage record, one customer row, three custom user upgrades and a $250,000 Budget. To study a feeder of your own, change these inputs first.

- [Circuit](#circuit) holds the feeder.
- [Outages File](#outages-file) or [Failure Rates File](#failure-rates-file) says what fails, as [Outages Data Selection](#outages-data-selection) chooses.
- [Customer File](#customer-file) gives loads a class or costs of their own.
- [Custom User Upgrades](#custom-user-upgrades_1) lists what the utility wants built.
- [Budget ($)](#budget) limits the up-front cost.

Each input's File menu has Choose File, View, Edit and Clear (see [File Inputs](Other-~-File-Inputs.md)), and Clear takes the file out of its input. The Customer File and the Custom User Upgrades file are optional and name iowa240's loads and buses, so for another circuit clear them or upload that circuit's own. The three files of the [Islands](#islands) section are optional too and start empty. A run without a required file in use stops with an error that names the input. Every CSV follows the same rules, and breaking one stops the run with the file, the line and the reason.

- The header holds every column of the file and no other, in any order and letter case, but `input_customers.csv` may leave out its optional columns.
- Names are the circuit's names in any letter case, and a name the circuit lacks is an error. Where classes share a name, write the class too, as `line.x`.
- A cell that holds a comma is in double quotes, and an optional value is a blank cell.
- Times are ISO 8601, as `2024-06-01 08:30:00` or `2024-06-01`.
- A comment row is an error.

### Circuit and Protection

#### Circuit

The circuit is the feeder the model studies, edited or imported in the circuit editor. The default is `iowa240.clean.dss`, a public test circuit of a real Midwest utility's three feeders, with the bus coordinates the generated ties need.

OpenDSS circuits get every feature. GridLAB-D circuits give the topology, devices, lengths and loads, with flat load shapes and no power flow, fault study or upgraded circuit file, and the run warns. Load shapes come from the circuit alone, the shape a load names or a flat `kw`. The circuit must be a radial tree from its one source. The source is the Vsource named `source`, or the circuit's other Vsource when nothing connects to that one, and several others on different buses are an error. A closed loop is an error that names its elements, so open one of them and it becomes a normally open tie. A normally open line between two energized buses is a tie of the circuit's own. The commands after an object's definition count as OpenDSS counts them, `edit`, `enable`, `disable`, `open`, `close` and a property set by its full name, as `line.l1.enabled=no`. A line that a SwtControl holds open is open. An object written `like` another takes the other's properties but for its buses. A load that is disabled is left out with a warning. `batchedit` and `reconductor` are errors, and `set loadmult`, `allocateloads` and a load edited through its `kva`, `xfkva` or `kwh` get a warning, since the model reads each load's `kw`.

An OpenDSS circuit is solved as uploaded before anything else. One that does not converge at its own limits gets them raised to 50 iterations and 200 control rounds in the model's working copy, with a warning, and stops the run if it still does not converge. The run warns about buses outside 0.95 to 1.05 pu, ANSI C84.1's Range A, and elements above 100% of their normal rating. A line with no length unit or no length is read by three rules with a warning, as a jumper under 0.01 ohm, with the unit of its line code's other lines, or with its map distance times the circuit's ratio of line length to map distance, and a line no rule settles is an error. A line is underground when a whole word of its line code or name is `ug`, `underground` or `cable`, or it is a GridLAB-D `underground_line`.

With Default Model Upgrades On and two or more three-phase feeders, every backbone bus needs a latitude and longitude other than 0, 0 for the generated ties, or the run stops naming up to 10 buses. Generation and storage in the circuit are not backup power, since the model cannot tell whether they island, but for what lies inside an island of the [Islands File](#islands-file), whose hours count it.

#### Outage Extent

Outage Extent decides who loses power. The default is Protection zones, since that is how a circuit's protection clears a fault.

- Protection zones. A permanent fault trips the nearest protective device above it, and the faulted section stays out for the whole outage. Loads between the device and the section come back once the section's upstream switch is opened and the device recloses. Loads beyond it come back only through a tie whose far end is energized, once the switch that cuts them off is opened and then the tie closed, each step in its own switching time (Brown 2009, p. 216). Where remote-controlled and manual switches mix, the first of two stages operates only the remote-controlled switches (Brown 2009, pp. 218-219). A momentary fault blinks the zone of the nearest breaker or recloser above it. A permanent fault that a line fuse under fuse saving or a sectionalizer clears first blinks that zone for 2 seconds (`BLINK_SECONDS`), the first reclose of RUS's and FPL's line reclosers, since IEEE 1366 counts every interruption within 5 minutes as one momentary event.
- Downstream only. Only the loads below the failed component go out, the MicrogridUP and newResDist assumption, and ties still restore.

#### Manual Switching Time (min)

It is the minutes a crew takes to open an isolating switch, close a tie or replace a blown fuse. A tie restoration by crew takes two steps, 120 minutes at the default. Each step before the repair is a restoration crew trip at the Crew Cost for this time. It must be given, from 0 to 1440. The default is 60, Short's typical switching time, which counts finding the fault (Short 2014, p. 521).

#### Automated Switching Time (min)

It is the minutes a remote-controlled switch takes to open or close, with no crew. A tie with both of its switches remote controlled restores in 4 minutes at the defaults, and with one of them in 62. The default is 2, the automated switching of Brown's test feeder (Brown 2009, p. 292). Customers an automated restoration brings back within the Momentary Threshold count in MAIFI_E, and above it in SAIFI and SAIDI (Venkata and Pahwa 2022, p. 229).

#### Fuse Coordination

It sets how fuses and reclosing devices share temporary faults. The default is Fuse saving.

- Fuse saving. A temporary fault blinks the zone of the nearest breaker or recloser above it, which trips before the fuse melts.
- Fuse blowing. A temporary fault below a fuse blows it, and its customers wait the Manual Switching Time for a crew. With a record this holds for new fuses above a recorded momentary outage, since the record shows how the circuit's own behaved.

A fuse on a lateral at least 80% cable always blows (Short 2014, p. 477), and so does one below a device that does not reclose. On an OpenDSS circuit a fuse where its fault currents keep the choice from working takes the other scheme, with a warning. A 1996 survey found 40% of utilities saving fuses, 27% blowing them and 33% mixing the two, and one of 2000 found 66% using fuse saving (S&C 766-T84).

#### Minimum Restored Voltage (pu)

On an OpenDSS circuit a power flow confirms every tie restoration. The tie restores the branch only when every load bus is energized and at or above this voltage, and no element ends above the Maximum Loading and more than 1 percentage point over its prior loading. A power flow that does not converge refuses the restoration, and a GridLAB-D circuit's ties restore by topology alone. The default is 0.917, the bottom of ANSI C84.1 Range B, 110 V on a 120 V base, which utilities may use in emergencies (Venkata and Pahwa 2022, p. 106).

#### Maximum Loading (% of emergency rating)

It is the highest loading a line, transformer or capacitor may carry after a tie restoration, in percent of its emergency rating, the circuit's own or 150% of the normal rating for a line. The default is 100, since Brown sizes a transfer by the emergency rating less the normal loading (Brown 2009, p. 268).

#### Service Transformer Voltage (kV)

A transformer with a winding below this voltage is a service transformer with a fuse cutout on its primary, and 0 turns that off. The default is 1.0, between service voltages of at most 600 V and primary voltages of 2.4 kV and up.

#### Load Growth (per year)

It is how fast the peak load grows a year. On an OpenDSS circuit every protective device is sized and set for the peak 5 years out at this rate, and no outage cost changes. The default is 0.025, OpenDSS's own default of 2.5% a year.

#### Spare Capacity of Ties (kW)

It is what the feeder beyond a tie can take on, for every tie. A tie restores a cut-off section only when the section's load at the outage's start fits, and a section picked up more than 30 minutes after the outage starts counts twice, for cold-load pickup. Each tie is tested alone, with a warning when one outage draws on one feeder through two or more ties. The default is 1,000, the cautious low end of the roughly 1,000 to 4,500 kW a neighboring feeder can usually lend, and it limits none of iowa240's switch sections.

### Outages

#### Outages Data Selection

A run takes its outages from an outage record or from failure rates. The default is Upload input_outages.csv file, since a utility's own outages show where its circuit fails.

#### Outages File

The record holds past or synthetic outages under normal conditions, one row per failed component. The default is `input_outages.csv`, four outages in five rows on iowa240 over 2024 and 2025. A larger record, [`iowa-240-thirteen-outages-2023-2025.csv`](../static/examples/outage-resilience/iowa-240-thirteen-outages-2023-2025.csv) with 13 outages over 2023 to 2025, is bundled beside it.

| column | meaning |
| --- | --- |
| `outage_id` | Rows that share it are one outage, with the same times. |
| `cause` | `vegetation`, `wildlife`, `wind_ice_heat`, `lightning`, `flood`, `equipment`, `vehicle`, `scheduled` or `unknown`. |
| `outage_start`, `outage_end` | ISO 8601 times, the end after the start. |
| `component_name` | The failed line, transformer, switch or load, which must carry power. |
| `component_type` | `overhead_line`, `underground_line`, `service_transformer`, `substation_transformer`, `voltage_regulator`, `switch` or `load`. |

```text
outage_id,cause,outage_start,outage_end,component_name,component_type
3,wind_ice_heat,2025-03-26 22:24:00,2025-03-27 08:55:44,l_2026_2027,overhead_line
3,wind_ice_heat,2025-03-26 22:24:00,2025-03-27 08:55:44,l_2027_2032,overhead_line
```

The columns can come in any order.

The record covers whole calendar years, and each outage counts as 1 divided by the number of those years, which is 1/2 a year for the default file. A record under 3 years gets a warning, since Brown calls 3 years the least for calibrating a feeder (Brown 2009, p. 333). An outage's start sets the weekday and hour of the business damage function and the hour backup power starts from.

#### Failure Rates File

The file has one row per component type, line part and cause. The default is `input_failureRates.csv`, Brown's typical values for a US distribution system (Brown 2009, Tables 4.1 to 4.3, pp. 183-185, and Willis 2004, Table 23.5, p. 846).

| column | meaning |
| --- | --- |
| `component_type` | A type of the Outages File but `load`. |
| `line_part` | `backbone` for the three-phase backbone, `lateral` for the rest, or `all`. |
| `cause` | A cause of the Outages File. |
| `failures_per_year`, `per` | Failures a year of each energized element, per `mile` or per `unit`. |
| `repair_hours_mean`, `repair_hours_sd` | The repair time, lognormal with a spread, entering as its 10th, 50th and 90th percentiles with 30%, 40% and 30% of the rate (Swanson's rule), or one outage at the mean. |
| `share_of_failures_cleared_by_reclosing` | The share, 0 to 1, that clears as 2-second interruptions. |

```text
component_type,line_part,cause,failures_per_year,per,repair_hours_mean,repair_hours_sd,share_of_failures_cleared_by_reclosing
overhead_line,backbone,vegetation,0.03125,mile,4,0,0.2
```

An undergrounded span takes the `underground_line` rows of its part, so a part with `overhead_line` rows needs one too. The bundled file gives overhead lines 0.1846 failures a mile-year on the backbone and 0.2954 on laterals with 4-hour repairs, Brown's 0.10 and 0.16 permanent failures, cable 0.07 with 10-hour repairs, a service transformer 0.01 with 5, a substation transformer 0.04 with 40, Brown's under 25 MVA, and a voltage regulator 0.029 with 4. For units over 25 MVA Brown gives 0.03 a year with 70-hour repairs (Table 4.3, p. 185), to which the row can be edited. The overhead rate is split by cause, equipment 0.25, vegetation 0.25, wildlife 0.18, unknown 0.16 and lightning, wind, ice and heat and vehicle 0.05 each and flood 0.01, a judgment over APPA (2024), Rocky Mountain Power (2024) and the Pennsylvania PUC (2025). The shares cleared by reclosing, 0.05 for equipment and vehicles, 0.2 for vegetation, 0.7 for wildlife and unknown, 0.85 for lightning, 0.4 for wind, ice and heat and 0 for flood, follow Short (2014, pp. 660, 416 and 97). The service transformer wildlife row, 0.001162, holds the 57% of overhead wildlife failures at transformers (EPRI TE-114915). To calibrate, scale the failures until the Existing circuit's SAIFI and MAIFI_E match the feeder's, then the repair hours until SAIDI does (Brown 2009, pp. 274-275).

#### Momentary Threshold (min)

Interruptions this long or shorter are momentary (MAIFI_E), and longer ones sustained (SAIFI, SAIDI). The default is 5, IEEE 1366's.

### Customers

#### Customer File

The file lists only the loads that need what the circuit does not say. Without it every load takes the class of its phases, three-phase `other_business` and one- or two-phase `residential`. Every load is one customer, as under [Reliability metrics](#reliability-metrics). The default is `input_customers.csv`, which gives load_2029, a water well pumping station, a value of lost load of $600 a kWh, FEMA's $150 a person a day for the about 900 people it serves over its 226 kWh a day.

| column | meaning |
| --- | --- |
| `load_name` | The load, required. |
| `customer_class` | `residential`, `manufacturing`, `health_care`, `education`, `retail` or `other_business`, the classes ICE Calculator 2 tells apart. |
| `cost_per_interruption` | Dollars for each interruption, momentary ones included. |
| `value_of_lost_load` | Dollars a kWh not served at the load's average kW. |
| `description` | Free text for the generator-supported loads. |

```text
load_name,customer_class,cost_per_interruption,value_of_lost_load,description
load_2029,,,600,water well pumping station serving about 900 people
```

The damage function's 5-minute price stands for the interruption and the rest for its length, so a cost of the load's own replaces only its part, and with both costs no damage function prices the load.

### Custom User Upgrades

#### Custom User Upgrades

The file lists what the utility wants built, which the model installs exactly as the rows ask whatever its benefit/cost. A custom user upgrade whose benefit/cost as it goes in is under the Benefit/Cost Floor gets a warning with what it saves and costs a year. The default is `input_customUserUpgrades.csv`, a $6,300 trim of the six spans from bus3030 to bus3053, a $40,000 recloser on l_3030_3035 and a $9,000 standby generator for the home at load_3056, on iowa240's feeder 3. The generator does not pay, saving $8 a year for $928, so the default run has the warning on it.

| column | meaning |
| --- | --- |
| `upgrade_id` | A whole number. Rows that share it are one custom user upgrade. |
| `description` | Optional text. |
| `upgrade` | One of the twelve kinds below. |
| `bus1`, `bus2` | The buses that place the row, a generator `bus1` alone. |
| `up_front_cost` | The row's dollars, split over its parts, or blank for the Default Model Upgrade Costs. |

```text
upgrade_id,description,upgrade,bus1,bus2,up_front_cost
2,Recloser on the backbone of feeder 3,recloser,bus3030,bus3035,
```

| upgrade | what it builds |
| --- | --- |
| `vegetation`, `underground`, `harden`, `covered` | Line work on the overhead spans of the path between the buses, on one feeder. |
| `recloser`, `fuse`, `sectionalizer`, `switch` | A device on the element that joins the buses, a sectionalizer or switch never in place of a breaker. |
| `remote_control` | Remote control of the device or tie on the buses, in its custom user upgrade. |
| `animal_guard` | A kit on the service transformer that joins the buses. |
| `tie` | A normally open three-phase tie, 1.3 times the map distance between its buses long. |
| `generator` | A generator at every load on `bus1`. |

A row covers every element that joins its two buses, each priced on its own. A user's device that fails a protection check or replaces a device is installed anyway, with a warning. A row takes its life and maintenance from its kind's default row, and every tie takes the Spare Capacity of Ties. Two rows that conflict on one place are an error, the same kind of line work twice, undergrounding with other line work, or two devices, remote controls, guard kits, generators or ties on one place. Without a Budget the custom user upgrades are installed in the file's order, and with one the best benefit/cost first while one fits, the rest named in a warning. The greedy search never changes them.

### Default Model Upgrades

#### Default Model Upgrades

With On the model generates its own options and the greedy search adds the ones that pay, by the rules under [Generated Options and the Search](#generated-options-and-the-search). With Off it generates none, which evaluates a utility's own plan alone, and a run with no custom user upgrade either stops. The default is On, so that the model proposes what a utility's own planning rules would.

#### Default Model Upgrade Costs

The file holds the costs, lives and maintenance of the generated options and of the custom user upgrades, one row for each kind. The default is `input_defaultCosts.csv`, defaults for the utility to replace.

| column | meaning |
| --- | --- |
| `upgrade` | The kind. A missing, repeated or unknown kind is an error. |
| `unit_cost`, `unit` | The price per `ft`, `device` or `kW`. |
| `fixed_cost` | Added once for each part. |
| `life_years` | The life the up-front cost is spread over. |
| `maintenance_cost_per_unit_per_year` | Yearly maintenance per unit. |

```text
upgrade,unit_cost,unit,fixed_cost,life_years,maintenance_cost_per_unit_per_year
recloser_3_phase,40000,device,0,30,300
```

| upgrade | price | source |
| --- | --- | --- |
| vegetation | $5 a ft | the restructure deck's $3-5/ft, a 4-year cycle (Texas vegetation reports) |
| underground_1_phase | $115 a ft | North Carolina Public Staff 2003, Duke 2018, Dominion 2019 |
| underground_2_phase | $180 a ft | midway, North Carolina 2003, Garkane Energy Cooperative 2022 |
| underground_3_phase | $250 a ft | North Carolina 2003, Duke's 2018 floor |
| harden | $40 a ft | no maintenance (CenterPoint, FPL) |
| covered | $81 a ft | $430,000 a mile (Joint IOU Covered Conductor Working Group) |
| recloser_1_phase, recloser_2_phase | $5,000 a phase | Grayson, Kenergy, KEM and Mor-Gran-Sou, maintenance at Southwest Iowa REC's crew rate |
| recloser_3_phase | $40,000 | four cooperatives' $44,227 to $50,000 with remote operation |
| fuse | $3,000 | no maintenance (Short 2014, p. 525) |
| sectionalizer | $15,000 | an inspection every 5 years (CPUC General Order 165) |
| switch | $8,000 | Salt River and Kenergy's $5,500 to $6,500, California's $22,000 to $34,632 |
| switch_remote_control | $37,000 | Nolin, Adams-Columbia and NOVEC, PNM's 2022 maintenance |
| recloser_remote_control | $7,500 | a radio (NRECA 2014, Brown 2009, p. 395) |
| recloser_1_phase_pad_mounted, recloser_2_phase_pad_mounted, sectionalizer_pad_mounted | $24,375, $48,750, $73,125 | estimates, the row on a pole times 4.875 |
| recloser_3_phase_pad_mounted | $85,000 | Adams-Columbia's $39,970 (NRECA 2014), $70,100 in 2025, and the pad |
| fuse_pad_mounted | $15,000 | Clallam County PUD's fuse cabinet, 2024 |
| switch_pad_mounted | $60,000 | Kenergy's 2016 budget, $61,900 in 2025 |
| switch_remote_control_pad_mounted | $67,000 | Southern California Edison's unit cost guides |
| tie | $50 a ft and $8,000 | cooperatives' $24-62 a foot and the `switch` row |
| animal_guard | $300 | La Plata Electric and NYSEG and RG&E, EPRI 1016043 |
| generator, islanding_switch, generator_disconnect | $910, $55 and $35 a kW, $27,500, $2,000 and $500 | REopt Web Tool User Manual, 2025, Table 49 |

The 4.875 is the average of the pad-mounted fuse's, switch's and three-phase recloser's ratios to their rows on a pole. A device on a cable span whose span above is cable too is pad-mounted. A recloser of the circuit's own is assumed hydraulic, so its remote control costs a new recloser with remote control. Cable lasts 30 years and overhead circuits 40 (Short 2014, p. 144), devices 30 (Willis 2004, p. 541) and remote control 15.

#### Benefit/Cost Floor

The search adds an option only while its marginal benefit/cost ratio, the extra cost of outages avoided a year over the extra annual cost, is at least this, which must be above 0. The default is 1, so every pick pays for itself.

#### Trimming Effectiveness

It is the share of the vegetation failures on its spans that trimming prevents, from 0 to 1. The default is 0.25, ranging 0.10 to 0.45, from Hydro One's and Connexus Energy's trim-cycle studies of a regular 5- to 8-year cycle.

#### Covered Conductor Effectiveness

It is the share of the vegetation and wildlife failures on its spans that covered conductor prevents. The default is 0.5, ranging 0.35 to 0.7 for vegetation, after the Joint IOU Covered Conductor Working Group (2022), Exponent (2021) and EPRI 3002006780, and 0.2 to 0.8 for wildlife, after EPRI 1008506.

#### Hardening Effectiveness on Equipment

It is the share of the equipment failures on its spans that hardening prevents. The default is 0.3, ranging 0.15 to 0.5, after San Diego Gas and Electric's 39% over ten years (Joint IOU Grid Hardening Working Group, 2025).

#### Hardening Effectiveness on Wind, Ice and Heat

It is the share of the wind, ice and heat failures on its spans that hardening prevents. The default is 0.2, ranging 0.1 to 0.4, from 69% of Florida's hardened feeders going out in Hurricane Irma against 82% of the others (Florida Public Service Commission, 2018).

#### Animal Guard Effectiveness

It is the share of a service transformer's own wildlife failures that animal guards prevent. The default is 0.8, ranging 0.5 to 0.9, from Duke Power (Chow and Taylor, 1995) and Lincoln, Nebraska (Hamilton and others, 1989), as EPRI 1001883 and Short (2014, p. 117) report them.

### Outage Costs and Economics

The cost of outages a year has two buckets. The customers' is priced by ICE Calculator 2's damage function for each load's class, or the load's own costs, once for every interruption, in two parts, sustained interruptions, longer than the Momentary Threshold, and momentary ones, a generator's 10-second takeover among them. Interruptions under 5 minutes are priced as 5 minutes. The utility's has five parts, lost revenue at the Utility Margin on the energy not sold, repair crews at the Crew Cost for every hour of a sustained outage, restoration crews at the Crew Cost for the Manual Switching Time of each step done by hand, repair materials at the Materials per Repair of each failed component, and the Outage Credit. The annual cost of an upgrade is up-front cost x CRF(discount rate, life) + maintenance + backup fuel, where CRF = r(1+r)^n / ((1+r)^n - 1). On the customers' cost, B/C = avoided cost / annual cost and payback = up-front cost / (avoided - maintenance - fuel).

#### Damage Function Dollar Multiplier

It scales the damage functions. The default is 1.0, which keeps their 2025 dollars.

#### Business Electricity Price ($/kWh)

It is a term of the business damage function. The default is 0.13, the 13.37 cents US commercial customers paid in 2025 (EIA).

#### Utility Margin ($/kWh)

It is the revenue lost on each kWh not served. The default is 0.04, the 4.05 cents of the average US price that paid for distribution in 2025 (EIA).

#### Crew Cost ($/hour)

It is the hourly cost of a two-person line crew with a bucket truck. The default is 200, from Southwest Iowa REC's 2025 rates, $228 an hour.

#### Materials per Repair: Overhead Line ($)

Each Materials per Repair input is the parts of one sustained failure of its type in 2025 dollars, the crew being in the Crew Cost. The default is 200, Kenergy's overhead repairs (Kentucky PSC case 2023-00276) at bid prices of Tacoma Power, Greenville Utilities, Dover and Lake Worth Beach, with a pole in one repair of 20. A record that also counts outages a new fuse link alone restored averages about $90. The range is $90 to $520.

#### Materials per Repair: Underground Line ($)

The default is 600, two 15 kV splice kits at $186 (Tacoma Power, 2024) and about 30 ft of cable (Greenville Utilities, 2025) in three failures of four, and an elbow or a replaced section in the rest, after EPRI's survey of cable failures. The range is $250 to $1,900.

#### Materials per Repair: Service Transformer ($)

The default is 2400, cooperatives' mix of 85% pole units, 12% single-phase pads and 3% three-phase pads, which the 2025 work plans of Owen Electric, Meade County RECC and Jackson Purchase Energy bear out. A record that also counts outages a new fuse link alone restored averages about $550. The range is $1,650 to $4,700.

#### Materials per Repair: Substation Transformer ($)

The default is 80000, site repairs plus a tenth of failures needing a new or rewound unit, a 10 MVA transformer costing about $860,000 (Le Sueur, Minnesota, and Milford, Iowa) and a rewind 79% of that (Lamar, Colorado). The range is $35,000 to $200,000, the top Ofgem's weighting (2021, Table 218).

#### Materials per Repair: Voltage Regulator ($)

The default is 8000, controls and tap changer parts plus the failures that need a rebuilt or new regulator, about $40,400 for a 333 kVA unit (Tipp City, Ohio) and $2,060 for a control (Meade County RECC), over assumed shares of failures. The range is $4,000 to $15,000.

#### Materials per Repair: Switch ($)

The default is 3700, 0.68 of a new $5,500 gang-operated switch (Tacoma Power, 2024) by Ofgem's weighting of 15% incipient, 25% degraded and 60% catastrophic failures (2021, Table 218). The range is $300 to $7,600.

#### Materials per Repair: Load ($)

The default is 150, a connector, drop or meter at Greenville Utilities' and Jackson Purchase Energy's 2025 prices, beside Horry Electric Cooperative's $150 for a damaged meter. The range is $30 to $250.

#### Backup Fuel Price ($/gal)

It is the diesel price. The default is 2.25, REopt's default for a generator.

#### Outage Credit ($ per customer)

It is what the utility pays each customer for every interruption longer than the Outage Credit After. The default is 0, for a utility whose regulator sets none.

#### Outage Credit After (hours)

Longer interruptions earn the credit. The default is 24, Puget Sound Energy's threshold outside major storms.

#### Budget ($)

It is the up-front cost limit for all the circuit upgrades, blank for none. The default is 250000, what a cooperative spends on all distribution work for iowa240's 194 customers in one 4-year work plan, about $320 a customer a year.

#### Discount Rate

It is the real rate for annual costs and the NPV, since every cost is in today's dollars. The default is 0.07, OMB Circular A-94's real rate of 1992.

#### Analysis Period (years)

It is the years the NPV counts. The default is 20, the long end of the 10- to 20-year plans 7 CFR 1710.250 asks of cooperatives.

### Islands

An island is a microgrid designed elsewhere, a boundary that opens, the loads behind it and how long it carries them. The model installs the islands before every other upgrade at no cost and scores the circuit with them against the circuit without them. It never sizes, prices, dispatches or searches for one, so their benefit is not weighed against what they cost. With Default Model Upgrades Off and no custom user upgrade the islands are scored alone, and with it On the search picks its upgrades on top of them. Without these files a run has no island.

#### Islands File

One row for each load of an island. There is no default file.

| column | meaning |
| --- | --- |
| `island_name` | The island, the same in any letter case. |
| `boundary_component_name` | The line, switch or transformer that opens to island it, named as in `input_outages.csv` and the same on all of the island's rows. |
| `load_name` | A load on the load side of the boundary. |

```text
island_name,boundary_component_name,load_name
north,cb_302,load_3065
north,cb_302,load_3067
```

A load is in one island and a boundary bounds one island. An island may lie inside another, and its loads are then in the inner one alone. What lies inside an island is every line and transformer still connected on the load side of its boundary with every island's boundary open, so no boundary is inside an island. A load behind a boundary that the file leaves out is not carried, with a warning.

#### Island Survival Hours File

How many hours each island carries its loads when an outage starts in each hour of the year, needed with the Islands File. The header row holds the island names, and 8,760 rows follow, the first for the first hour of January 1 of a 365-day year, each value from 0 to 8,760. An outage that starts on February 29 takes February 28's hours. The hours must be for the loads the island carries, its critical ones alone with Island Load Shedding On. There is no default file.

```text
north,south
12,48.5
12,47.5
```

#### Critical Loads File

The circuit's critical loads, in or out of an island, a row each in the one column `load_name`. They say what an island that sheds load carries and split the [reliability metrics](#reliability-metrics) by load group, and every load keeps its price. There is no default file, and a run without one has no critical load.

#### Island Load Shedding

With Off an island carries every load of it. With On it carries its critical loads alone, and its other loads stay out exactly as they would without the island. An island with no critical load then carries nothing, with a warning. The default is Off, since the model sheds no load on its own.

## Model Results

The default run proposes seven upgrades for $248,600, and the customers' cost of outages falls from $298,728 to $87,941 a year, SAIDI from 215.9 to 43.3 minutes and SAIFI from 0.688 to 0.231. The results compare the circuit upgrades with the existing circuit, the circuit as it is. A line opens them, "**outageResilience:** 6 warnings, in outageResilience_log_warnings.csv. Its workflow is in outageResilience_log_workflow.csv.", with a link on each file. The workflow is how the results were computed. A run without a warning has no warnings file, and its line reads "no warnings". The page shows no notes and no warnings, which are rows of those logs. The three maps have an Existing circuit tab and an Upgraded circuit tab, the tables under them switch with the tabs, and a click on a row finds its elements on the map. Each map's layer list also has a Result overlay dropdown with the views of all three maps on both tabs, as "New equipment" or "Upgraded circuit, Outage ID 1". A pick of one of the map's own views switches the card's tab, dropdowns and table with the map, a pick of another map's view changes this map alone, and Off gives the circuit its plain colors and leaves the card as it is.

### NPV over 20 years

The heading names the Analysis Period, the one place it counts. The chart gives the customers' avoided outage cost and NPV, and the utility's avoided outage cost, new equipment and labor cost and NPV, usually negative, since the utility pays for the upgrades. Each is a yearly amount times the present value of $1 a year at the Discount Rate.

### Annual outage costs

The chart gives the customers' sustained and momentary interruption costs and the utility's lost revenue, repair crews, restoration crews, repair materials and outage credits, a year on the Existing circuit and the Upgraded circuit. A column's hover box gives the cost on both and what the upgrades avoid.

### Annual cost reduction by upgrade

A headline gives the total, as "$210,787 saved for customers every year by 7 upgrades, 71% of today's outage costs". The chart under it starts with what outages cost customers a year on the Existing circuit and ends with what they still cost on the Upgraded circuit. Between the two each upgrade has one step, its savings on all its outages added up, the largest first. The step's hover box lists the outages, or with failure rates gives their count. With many upgrades the ten that change the cost the most have a step each and one more step, as "13 more upgrades", holds the rest. An upgrade that saves nothing has no step, and one that raises the cost has a step the other way. The steps are sorted by size, not in the order the upgrades went in, which is the order the savings are credited in. Without upgrades there is no headline and no chart.

The table gives what each upgrade saves on each outage, or with failure rates on all its outages together. Savings are credited in pick order, the custom user upgrades first and then the search's picks, each with what it saves on top of the ones before it, so they add up to the Total row. The avoided cell reads "$46,402 of $59,196 (78%)" for the first upgrade on an outage and "$3,198 of the remaining $12,793 (25%) or $3,198 of the whole $59,196 (5%)" for a later one. The description says how the upgrade lowers the cost, "by preventing the outage", "by making the outage happen less often", "by keeping more loads energized during the outage" or "by restoring loads sooner during the outage". A None row lists the outages no upgrade changes.

### Equipment and upgrade locations

The map colors the existing equipment on the Existing circuit tab and only the new equipment and labor on the Upgraded circuit tab, each kind in its own color, a dot or line several upgrades share split between their colors. New ties are lines and new generators dots beside their loads. The table under the Existing circuit tab lists the existing equipment, and the one under the Upgraded circuit tab the circuit upgrades with their parts, places and outages and an Upgrade description, the rule that put each there and a device's size and settings, as "A 50T fuse link (tlink curve) in a 100 A cutout."

### Restoration times

The map colors each load by how long it is out. Two dropdowns under it choose all outages, with "Reliability metric: SAIDI", SAIFI, CAIDI or MAIFI_E, or one outage of a record, whose failed components are red. Up to 20 values take the map's own twenty colors from the lowest up, more take its viridis scale, and a load never out is gray. On the Existing circuit tab a load's time is its actual time out. On the Upgraded circuit tab it is weighted, its time out when the outage happens there times how often it still happens, so it is not a time a customer sees when the outage happens less often. A time reads with how the load comes back, "until repair", "until switched on" or "5 min or less", or as "Fed 10.5 h by generator, until repair", "by island" for a load an island carries.

For one outage a table under the dropdowns gives its cause, start, end, duration, failed components and customer outage time, which is how long the customers were without power added up over every customer, momentary interruptions left out. A word follows the time.

- On the Existing circuit tab the word is "(actual)".
- On the Upgraded circuit tab a time of zero is "(actual)".
- Any other time there is "(weighted)" when the upgrades make the outage happen less often, or when the outage can go more than one way there with a customer's interruption differing between the ways, and "(actual)" otherwise.

So outage 1 of the default run reads "665.4 h (actual)" and "62.8 h (weighted)", since the trim makes it happen 75% as often. The column Customer outage time calculation says how the time comes about, as "135 customers x 4.93 h = 665.4 h" on the Existing circuit tab and "17 customers x 4.93 h = 83.8 h" and "x 75% as often as on the existing circuit = 62.8 h" on the Upgraded circuit tab, whose table ends with the upgrades credited on the outage.

The column Outage time explanation says in sentences why the outage went as it did on the tab's circuit. It names the device that cleared the fault and why that one, how many loads lost power, and how they came back, with the repair or sooner by switching. On the Upgraded circuit tab it goes on with what each upgrade did in the outage. An island or a generator that did nothing for a load the outage interrupts has its reason there, which is one of these.

- The failed component is inside the island, or the load itself failed.
- The outage, or the load's own time out, is not longer than the Momentary Threshold.
- Its hours or its fuel ran out, and an island can share its hours with an outage that overlaps or touches this one.
- The load is shed, with Island Load Shedding on.

A tie, new or the circuit's own, that reaches loads the outage cut off and restored nothing has its reason on both tabs, which is one of these.

- The section draws more than the Spare Capacity of Ties.
- The power-flow check fails, with the limit it passes.
- No switch isolates the tie's end from the fault.
- The switching takes as long as the repair or longer.
- The outage takes out the tie's other end too.
- The section would trip a breaker or recloser beyond the tie.

An upgrade that has nothing to do with the outage's loads is not mentioned. An outage that can go more than one way has its sentences for each way, with its share of the cases.

On the page a customer outage time is always in hours. A duration reads in seconds up to 60 seconds, in minutes up to 120 minutes and in hours above that.

### Reliability metrics

Six charts give SAIDI, SAIFI, CAIDI, MAIFI_E, ASAI and the energy not served (ENS) on each circuit, a year. The first five are IEEE 1366's.

| metric | how it is calculated |
| --- | --- |
| SAIDI | customer-minutes of sustained interruptions / customers served |
| SAIFI | sustained customer interruptions / customers served |
| CAIDI | SAIDI / SAIFI |
| MAIFI_E | customer momentary events / customers served. An outage counts once for a customer however many times a device trips and recloses in it, and not at all for a customer it also interrupts for longer. The 10-second takeover of an island or a backup generator counts here even when its hours or its fuel run out before power returns, and the rest of the outage is then an interruption of its own, which counts in SAIFI when it is sustained. MAIFI, which counts every operation, can be close to twice as high. |
| ASAI | 1 - SAIDI / 525,600, the minutes in a year |
| ENS | each interrupted load's average kW x the hours it is out, momentary interruptions included, weighted by how often each outage happens |

CAIDI can rise as reliability improves, since upgrades that prevent the briefer interruptions leave the longer ones (Brown 2009, p. 59, and Willis 2004, p. 113). SAIDI and CAIDI show one decimal and SAIFI and MAIFI_E two (Brown 2009, p. 68). Every load is one customer. A load that stands for several customers, such as a service transformer feeding several homes, counts once in every index, and its interruptions are priced as one customer's at the load's whole energy use, which is well below what those customers would lose together. To count and price them separately, give each customer its own load in the circuit.

Two dropdowns above the charts choose what the charts show.

- Year lists an average year of the record, as "All years (average, 2 outages a year)", and then each calendar year with its outages, as "2024 (2 outages)". It shows with an outage record, whose outages have dates.
- Customers lists all customers, as "All customers (194 loads)", and then four groups of loads with their counts, the critical and the noncritical loads in an island and outside an island. It shows in a run with critical loads or islands, with failure rates too. A load in an island counts there whether the island carries it or not.

The metrics of every year are together in `existing_vs_upgraded_indices_by_year.csv`, and those of every group in `existing_vs_upgraded_indices_by_load_group.csv`. A group's own loads are its customers, so the groups' SAIDI, SAIFI and MAIFI_E weighted by their loads, and their ENS, add up to the circuit's. A group without a load has charts that read "n/a". An interruption counts in the year it starts, and ASAI alone splits a sustained interruption at January 1.

### Outage timeline

The chart gives a record's customer outage time by month. Each month with an outage has two bars, the existing circuit's at the left and the upgraded circuit's at the right in lighter colors, each stacked by cause, and the legend lists the causes of each circuit, as "Existing circuit, vegetation". A cause's bar on the upgraded circuit counts how often each outage still happens there, so outage 1 of the default run stands at 665.4 h and 62.8 h in March 2024. The tables Outages by cause and Outages by failed component type give both circuits side by side under each measure. Outages from failure rates have no dates, so the section then has the two tables alone. A run that proposes nothing shows the existing circuit alone. The cause `unknown` of a file reads "unknown outage cause" and `wind_ice_heat` "wind, ice and heat" wherever the page shows a cause, with a capital first letter in its tables and in the timeline's hover box, and the results files keep the files' words.

### Outage log

The log has two tabs of its own and a row for each outage that happens on the tab's circuit. Times / yr counts line work and animal guards, so outage 1 of the default run reads 0.5 times a year and a customer outage time of 665.4 h on the Existing circuit tab and 0.375 and 83.8 h on the Upgraded circuit tab.

Outage time explanation is the column of the table under the restoration times map (above), here for every outage, those of failure rates too.

The log ends with the names of the loads. Loads out lists the loads the outage interrupts on the tab's circuit, for longer or for a moment. In a run with islands the column Loads carried by island follows. A load an island carries through the outage loses power only for the 10 seconds of the takeover, and it stands in this column alone. A load whose island runs out before its power returns stands under Loads out. The log is wider than its box, which scrolls sideways. A switch of tabs keeps the outage at the top of the box, the place to the side and the sort. When the other tab does not have that outage, the next one it has comes to the top.

### New backup generators

The table Generator-supported loads gives each load with a proposed generator, its own costs, the generator's cost, kW, runtime on a full tank and fuel, and the load's time without power a year. The default run gives load_2029 a $40,000 generator of 10 kW with 25 hours of fuel, and load_3056 has the custom user upgrade's of $9,000 and 4 kW with 26 hours. Without a generator the section reads "No generator is proposed, so no load has a generator."

### Protection zones

The map colors each protection zone, the Upgraded circuit tab keeping the existing zones' colors, with a Show/hide box for each zone. The tables give each zone's device, status, loads and own SAIFI, SAIDI, CAIDI, MAIFI_E, ASAI and energy not served, so a reader sees where outages concentrate. The default run has four zones on the existing circuit and seven on the upgraded one.

### Bill of materials

A pie splits the up-front costs by type, a part's type being the row of `input_defaultCosts.csv` that prices it, as "Switch + Tie" for two parts. A custom user upgrade with a price of its own has a slice of its own, as "Generator (custom user upgrade 3)". The table under it gives each part's quantity, costs, lifespan, maintenance and annual cost, with each new device's size and settings in its Notes, and a generator's fuel a year in a row of its own. The Total row adds up the costs, $248,600 up front for the default run.

### Raw Input and Output Files

This is omf's list of the run's files, the results tables as CSV files, the logs and, on an OpenDSS circuit, `upgraded_circuit.dss`. `log_greedy_upgrades_search.csv` holds every option of every step of the search with its verdict, and `generator_survival_curves.csv` each generator's survival curve. With islands `island_loads.csv` gives each load of an island, whether it is critical and carried, its seconds without power a year on both circuits and the seconds a year it is carried.

Every time in the results files that says how long power is out, or how long something lasts in an outage, is in seconds, in a column with `seconds` in its name. `duration_seconds` is the length of an outage or an interruption, and `customer_outage_seconds` the customers' time out, each customer's added up. SAIDI and CAIDI stay in minutes, the unit of IEEE 1366, and the map files keep the units of the map. A file about outages starts with the outage's columns, its ID, cause, start, end, duration, failed component and component type, as far as it has them. In `customer_outage_cost_reductions_by_upgrade.csv` the upgrade comes before the outage.

A run on an outage record also writes its results date by date, each on the existing circuit and on the upgraded circuit. An interruption counts in the year it starts, and rates are per customer.

| file | what it holds |
| --- | --- |
| `existing_vs_upgraded_indices_by_year.csv` | SAIDI, SAIFI, CAIDI, ASAI, MAIFI_E and the energy not served of each calendar year of the record. ASAI splits a sustained interruption at January 1. |
| `existing_vs_upgraded_customer_outage_time_by_month.csv` | The Outage timeline chart's total of each month with an outage. An outage counts in the month it starts, on the upgraded circuit times how often it still happens, and momentary interruptions are left out, so a month with nothing else has 0. |
| `existing_vs_upgraded_loads_by_outage.csv` | The loads each outage interrupts, their count, customer outage time and average time out, and the loads a generator or an island carries in it. A load an earlier overlapping outage already has out is that outage's. |
| `existing_vs_upgraded_caidi_by_load_category.csv` | CAIDI of the critical and the noncritical loads, in an island and outside, with islands or critical loads alone. |
| `existing_vs_upgraded_interruptions.csv` | Every stretch of every load's interruptions, `out`, `takeover` for the 10 seconds a generator or an island takes to start, `fed` while it carries the load, the one kind with power, and `ran_out` once its cover is over. |

With islands or critical loads `existing_vs_upgraded_indices_by_load_group.csv` holds the six metrics of all customers and of each load group on both circuits, `year` being `all` for an average year and, with an outage record, each calendar year too. `existing_vs_upgraded_outages.csv` ends with the Outage log's names of loads, `loads_out` and with islands `loads_carried_by_island`, and then with its explanation, `outage_time_explanation`.

A run that finishes without an error deletes its directory `runtime`, unless `KEEP_RUNTIME_FILE_DIRECTORY` is `True` at the top of `outageResilience.py`.

## Running the Model from Another Program

A program can run this model on a circuit of its own and show the model's page as part of its own pages, as MicrogridUP does with its microgrids as islands. It writes these inputs into `allInputData.json` with the others. They have no field in the form, a run from the page keeps them, and a blank one takes its default, which gives the page this document describes.

| input | default | what it does |
| --- | --- | --- |
| `existingCircuitName` | `Existing circuit` | The name of the circuit as it is, on tabs, charts and headers. |
| `upgradedCircuitName` | `Upgraded circuit` | The name of the circuit with the upgrades. |
| `existingCircuitPhrase` | blank | The same circuit inside a sentence, such as `the circuit without the microgrids`. When blank it is the name after "the", in quotes unless the name ends with "circuit". |
| `upgradedCircuitPhrase` | blank | The circuit with the upgrades inside a sentence. |
| `islandName` | `island` | The word for one island, in small letters. Its plural adds an s. |
| `shownSections` | `all` | The sections to show, separated by spaces or commas, always in the page's order. They are `input`, `logs`, `npv`, `annualCosts`, `costReductions`, `equipment`, `restoration`, `reliability`, `timeline`, `outageLog`, `generators`, `zones`, `billOfMaterials` and `files`. `input` is the form with the run controls, which shows anyway until a run has finished, `logs` the line that counts the warnings, and `files` the list of the run's files. |
| `showDollars` | `on` | `off` leaves the dollar columns and dollar texts out of the sections that show other things too. The sections `npv`, `annualCosts`, `costReductions` and `billOfMaterials` are about dollars alone, so leave them out with `shownSections`. |
| `timelineColors` | `cause` | `circuit` gives each circuit's bars in the Outage timeline chart the color that circuit has in the Reliability metrics charts, when the record has one cause alone. With two or more causes the chart keeps a color for each cause, so that the causes can be told apart. |

The names are in every text of the page and of the two logs. The results files and the keys of `allOutputData.json` keep `Existing circuit`, `Upgraded circuit` and `island`, whatever the names are, and so do the names of the inputs in the form.

The model's two logs, `outageResilience_log_warnings.csv` and `outageResilience_log_workflow.csv`, hold the model's own entries alone. A program that has warnings and a workflow of its own writes them to files of its own, and the page links them.

After the run, `outageResilience.writeStandalonePage(modelDir, path=None, linkBase=None, plotlySource=None, callerLogs=None)` writes the page into one HTML file, for a web server that serves it as a plain file, in an iframe or on its own. It has the chosen sections but never `input` and `files`, and none of omf's header or buttons.

- `path` is the file to write, `standalone_page.html` in the model's folder by default.
- `linkBase` is the address of the model's folder for the links to the two logs, relative to the page. By default it is the way from the file's folder to the model's folder on disk, so serve both as they lie on disk or give the address.
- `plotlySource` is the address of a plotly.js file the page loads in place of its own copy of 4.6 MB.
- `callerLogs` gives the program's own logs a line under the model's, as "**MicrogridUP:** 2 warnings, in microgridUP_resilience_warnings.csv. Its workflow is in microgridUP_resilience_workflow.csv." It is a dict of `name`, the program's name, `warningCount`, how many warnings it has, and `warnings` and `workflow`, the addresses of its two files as the page sees them. `warnings` goes with a count above 0 and only then, and either file may be left out.

```python
outageResilience.writeStandalonePage(modelDir, 'tab.html', callerLogs={'name': 'MicrogridUP', 'warningCount': 2,
    'warnings': 'microgridUP_resilience_warnings.csv', 'workflow': 'microgridUP_resilience_workflow.csv'})
```

The file holds the page's style sheet, results and map. The map loads its map library and its background pictures from the web, as every map of omf does.

## How Outages Are Simulated

Outages whose times overlap are one outage, so no load is counted twice. Line work and animal guards prevent their effectiveness share of the outages they address. Undergrounding takes every failure of its spans away. Hardening addresses equipment and wind, ice and heat, covered conductor vegetation and wildlife, trimming vegetation and animal guards their transformer's wildlife failures. Only undergrounding addresses lightning. In a record an addressed outage keeps 1 minus the share of its weight, under failure rates its rate falls by the share, and kinds on one span combine, so covered conductor and trimming leave 0.5 x 0.75 = 37.5% of a tree outage.

A backup generator carries all of its load after a 10-second takeover, NFPA 110's Type 10, priced as a momentary interruption, until power returns or its day of fuel runs out. A port of REopt.jl's `simulate_outage` runs it in 15-minute steps. Its fuel is gal/h = 0.066 x kW output + idle burn per rated kW x rated kW, the idle burn per rated kW 0.01375 at 20 kW, 0.0085 at 100 kW, 0.00455 at 500 kW and 0.00405 at 1000 kW, interpolated on the logarithm of the rating. The constants are fitted to the diesel fuel-consumption chart that generator rental and fuel suppliers publish, within 5%.

An island acts for the loads it carries that an outage interrupts for longer than the Momentary Threshold. They are out for the same 10-second takeover, and the island then carries them until power returns or its hours run out, counted from the outage's start by the hour it starts in. An outage without a start time tries 24 start hours spread over the year. An island never fails to start or while running. It gives no cover in an outage with a failed component inside it, and a fault of its boundary is outside it. Outages that interrupt the island's loads and overlap, or start just as one ends, share the hours of the first, since the island has no time to recharge or refuel between them, even where switching brings its loads back in between, and any gap starts new hours. An island changes no protection and no switching.

## Protection Rules

Every feeder has a breaker, so the model assumes one, at no price and with a warning, where a feeder leaves the substation without a breaker or recloser of its own. It takes the circuit's own devices, a relay being a breaker, and assumes a fuse cutout on every service transformer. A breaker or recloser at least 80% of whose own zone is cable does not reclose, so a momentary fault it would clear locks it out for the Manual Switching Time. iowa240 has no protection of its own, so every fault on its lines clears at the breaker assumed at its feeder's head.

On an OpenDSS circuit a fault study follows the power flow, with every load at its peak grown at the Load Growth for 5 years, and gives each backbone and lateral bus its bolted faults and its ground fault through 40 ohms on overhead line or 15 ohms on cable. The circuit's storage is left out of the fault studies, with a warning, since OpenDSS's fault study cannot run with it and its inverters limit what it adds to a fault, and it stays in every power flow. The protection rules then size, set and check every breaker, recloser, fuse and sectionalizer. A new fuse is the smallest T link that passes its checks, as the 50T at l_2021_2022 on the default run, and a new recloser or assumed breaker picks up at twice the peak it carries 5 years out. The search skips a site where a new device would fail a check, and a lateral head where no link passes gets a sectionalizer option. The circuit's own devices keep their settings, and a warning names each one that fails. A tie restoration that would load a breaker or recloser of the circuit's own past 80% of its phase pickup, or its leftover current past 50% of its ground pickup, is refused. After the search a second fault study checks the upgraded circuit with each tie closed, and a breaker or three-phase recloser the model sets that fails there gets a second setting group. `upgraded_circuit.dss` holds every setting. The constants are below, graded A for a regulation, a standard's requirement or measured utility data, B for a design standard or rule of thumb of a utility, a cooperative body or an IEEE guide, and C for a vendor's figure, a textbook's example or the model's convention.

| Constant | Value | Source, grade | Range |
| --- | --- | --- | --- |
| `MAX_DEVICES_IN_SERIES` | 4 breakers, reclosers and fuses on a path | Willis 2004, p. 531, B, and Brown 2009, p. 408 | 3 to 5 |
| `UNDERGROUND_SHARE` | 0.8 cable | Short 2014, p. 477, B | 0.2 to 0.8 |
| `COLD_LOAD_FACTOR` | 2 times the load | Venkata and Pahwa 2022, pp. 115 and 189, and FMPA 2021, B | 2 to 5 |
| `COLD_LOAD_MINUTES` | 30 min | Venkata and Pahwa 2022, p. 189, and FMPA 2021, B | none given |
| `PROTECTION_GROWTH_YEARS` | 5 years | RUS p. 60, B | 3 to 5 years |
| `MAX_DEVICE_LOADING` | 0.8 of the continuous rating | Owen, Licking Valley, Fleming-Mason and Cumberland Valley work plans, B | 0.7 to 0.85, 0.95 at 50 A and up |
| `GROUND_FAULT_OHMS` | 40 ohms overhead, 15 ohms cable | Kentucky cooperatives and RUS pp. 6-7, B | 25 to 40 and 10 to 20 ohms |
| `GROUND_REACH_MARGIN` | 1.0 | Kentucky cooperatives, B | 1.0 to 1.35, RUS's examples, C |
| `BOLTED_REACH_FACTOR` | 1.5 | FPL DERM 2.1.2, p. 11, B | 1.43 to 2.0 |
| `PHASE_PICKUP_MULTIPLE` | 2 times the projected peak | RUS pp. 92 and 103, B, Short 2014, p. 455 | 1.5 to 2.5, 3.0 in IEEE C37.230 |
| `GROUND_PICKUP_FLOOR` | 100 A | RUS pp. 100-102, B | from 100 A |
| `PICKUP_RATIO` | 0.95 | PG&E TD-1470P-01, B | at most 0.95 |
| `MINIMUM_PICKUP_AMPS` | 5 A | S&C TripSaver II, C | 5 A, up to Siemens SDR's 40 A |
| `FUSE_MELT_FLOOR` | 2 times a link's rating | IEEE C37.42 through S&C TCC 170-6-2, A | 2.2 above 100 A |
| `T_LINK_RATINGS` | 6, 8, 10, 12, 15, 20, 25, 30, 40, 50, 65, 80, 100, 140 and 200 A | Hubbell's and Eaton's catalogs, C | |
| `CUTOUT_RATINGS` | 7,100 A for links up to 100 A, 8,600 A up to 200 A | S&C 842-31, C, Columbus TDMIS 2704, B | 7,100 to 7,500 A, 12,000 A asymmetrical |
| `COLD_LOAD_POINTS` | 6 times the peak for 1 s, 3 for 10 s, 2 for 900 s | FMPA 2021, B | 2 to 5 times (RUS p. 77) |
| `INRUSH_POINTS` | 12 times full-load current for 0.1 s, 25 for 0.01 s | FMPA 2021, B | |
| `FUSE_MELT_SECONDS` | 20 s at the zone's smallest fault | RUS p. 67, B | at most 20 s |
| `TRANSFORMER_FUSE_RATING` | 6 A on every service transformer | S&C's load-side row, Columbus's 6K and Ameren's 8T, B | |
| `FUSE_COORDINATION_AMPS` | the largest fault each link coordinates to over a 6T or 6K | S&C 352-170, Tables 7 and 5, C | |
| `FUSE_SAVING_FACTORS` | 1.25 for one fast trip, 1.35 for two with recloses of 60 cycles or more, 1.8 for shorter | RUS p. 65, B | 1.25 to 1.8 |
| `FUSE_MARGIN_SECONDS` | 0.35 s | IEEE C37.230 (PSRC 076, p. 7), B, 2002 PSRC survey, A | 0.2 to 0.4 s |
| `DEVICE_MARGIN_SECONDS` | 0.35 s | RUS pp. 48-49, B, 2002 PSRC survey, A | 0.2 to 0.5 s |
| `LINE_RECLOSER_SEQUENCE` | 2 fast and 2 delayed trips, reclosing after 2 s | RUS pp. 64-65 and FPL, B | 1 to 3 fast, 3 to 4 trips, 1 to 5 s |
| `BREAKER_SEQUENCE` | 4 trips, reclosing at 0.4, 15 and 30 s | FPL DERM, Short pp. 478-484, Willis p. 533, B | 2 to 4 trips |
| `BREAKER_SECONDS` | 0.05 s | FPL's 3-cycle breakers, B | 0.05 to 0.08 s |
| `FAST_CURVE`, `DELAYED_CURVE`, `COORDINATED_CURVE`, `FUSE_CURVE` | a, d, ext_inv and tlink | OpenDSS, C, C37.230, Short p. 435 and RUS p. 54, B | |
| `DEFAULT_TIME_DIAL` | 1 | OpenDSS, C | |
| `INSTANT_SECONDS` | 0.01 s | OpenDSS's Relay, C | |
| `RECLOSER_RATINGS` | 630 A and 12,500 A, 200 A and 4,000 A on one or two phases | Eaton NOVA, S&C TripSaver II, C | 8,000 to 16,000 A, 40 to 200 A and 4,000 to 6,300 A on fewer phases |
| `SECTIONALIZER_RATINGS` | 400 A and 10,000 A for 1 s, 300 A and 4,000 A on one or two phases | Cooper GV, Hubbell PRS, C | down to 2,000 A |
| `SECTIONALIZER_ACTUATING_SHARE` | 0.8 of the pickups above | Cooper GWC, Hubbell PRS, C | |
| `SECTIONALIZER_OPEN_SECONDS` | 2 s after the last count | G&W GWAG04-2019, C | at least 2 s |
| `RECEIVING_PICKUP_SHARE` | 0.8 of the phase pickup | Riverside DDM-1, PG&E TD-1470P-01, VEC 2024, B | 0.7 to 0.83 |
| `RECEIVING_GROUND_SHARE` | 0.5 of the ground pickup | Alabama Power and SEL 2009, PG&E, B, Hydro One and GE, C | 0.3, National Grid's, to 0.5 |

## Generated Options and the Search

The placement rules follow utility practice, RUS Bulletin 1724E-102 for fuses and reclosers, FPL's model feeder criteria and Dominion's and FPL's programs for whole-lateral undergrounding and whole-backbone hardening, SCE's covered-conductor results, and DOE SGIG measurements with Ameren's and PHI's section counts for automation. Every lateral head gets a fuse option (Willis 2004, p. 524, and Short 2014, p. 453), and one over 20 A, longer than a mile or with a tree outage a recloser option too. The backbone points nearest 1/2, 1/3 and 2/3 of a zone's customers and every three-phase branch head get device and switch options, and a load that passes the generator screen a recloser just downstream of its tap (Venkata and Pahwa 2022, p. 258). No path holds more than four breakers, reclosers and fuses. The backbone is the three-phase part reachable from the source through three-phase elements, and the rest of the primary is laterals. Line work covers the whole lateral or backbone zone of a failed span, and trimming the whole feeder too, ranked by location (Brown 2009, p. 154). Remote control goes on existing switches first, then new switches while a feeder has under four sections. A load whose outages cost more than a generator gets one, and a transformer with wildlife outages an animal guard kit.

A feeder is a line with customers below it that leaves the substation bus, the first bus where the circuit fans out, whatever its phases (Willis 2004, p. 464). New ties join the three-phase backbones of two feeders by two rules on the map. Rule A gives each switch section, everything below a switch or recloser on the backbone, a tie to the closest backbone bus of another feeder (Willis 2004, pp. 483 to 486, Xcel Energy and Southern California Edison). Rule B ties the deepest switch sections of each two feeders, where their far ends meet (IEEE PSRC 2013). A tie is 1.3 times the straight map distance between its buses long, since tie lines follow roads and Willis's grid routes run 1.0 to 1.41 times the straight distance (p. 453), and one over 2 miles or parallel to a tie the circuit has, its ends within 100 ft, is not offered. Each tie comes with every mix of remote control over its switches, and each new switch site also with the tie rule A puts below it, since often only the pair pays. The run warns when the spans are a median of more than twice their map distance, as iowa240's are at 3.55, since the ties then come out too short and too cheap.

The search starts from the circuit with the custom user upgrades in. Its first step tries every option on top of them, and an option under the Benefit/Cost Floor there leaves the search. Each step adds the option with the largest marginal ratio while it reaches the floor and fits the Budget, with one device on an element, one measure of each kind of line work on a span and one mix on a tie, a clash tried only as a swap, and the options are generated again after each pick, since a new device splits a zone. A removal pass then drops, one in each round, the picks that later picks left under the floor, since projects change each other's effectiveness (Brown 2009, p. 350).

## Assumptions and Limitations

- The circuit must be radial, and a tie picks up a branch only when its far end is energized.
- No fault is simulated in time, and a recorded sustained outage counts as permanent even where a fuse cleared it, so a new recloser is credited only for its smaller zone and momentary outages.
- The placement rules are rules of thumb, and the greedy search can miss an option that pays only with a later pick.
- Each tie's capacity is tested alone, and generated ties are placed by straight map distances.
- Line work prevents the same share on every outage, and the evidence is thin for hardening against wind, ice and heat, covered conductor against wildlife and the temporary-fault shares.
- The damage functions are survey averages with national characteristics.
- An island's hours are taken as given, and it carries its loads on nothing but them.
- On iowa240 the default run takes about 5 seconds and the bundled failure rates about 30 minutes, while IEEE 8500 with failure rates needs more than 12 GB of memory.

## Related Models

- [newResDist](Models-~-newResDist.md) (saved studies only) reports interrupted critical loads and unmatched lines for individual outages.
- [outageCost](Models-~-outageCost.md) (saved studies only) reports recorded meter interruptions, major-event days and estimated switching benefits.
- [smartSwitching](Models-~-smartSwitching.md) (deprecated) remains available for single-recloser simulations with chronological GridLAB-D faults or OpenDSS snapshots.
- [restoration](Models-~-restoration.md) computes switching and restoration controls for networked microgrids.
- [microgridDesign](Models-~-microgridDesign.md) sizes generation and storage for one site.

## References

| Cited as | Work |
| --- | --- |
| Brown 2009 | Brown, *Electric Power Distribution Reliability*, 2009 |
| Short 2014 | Short, *Electric Power Distribution Handbook*, 2014 |
| Willis 2004 | Willis, *Power Distribution Planning Reference Book*, 2004 |
| Venkata and Pahwa 2022 | Venkata and Pahwa, *Electric Power and Energy Distribution Systems*, 2022 |
| RUS | RUS Bulletin 1724E-102 |
| FMPA 2021 | FMPA, *Fuse Coordination Fundamentals*, 2021 |
| ICE Calculator 2 | interruption.2.2.0, Berkeley Lab and Resource Innovations for DOE, February 2026 |
| REopt | REopt.jl `simulate_outage` and the REopt Web Tool User Manual, 2025 |
| S&C 766-T84 | S&C Electric's technical paper 766-T84 |
| EIA | *Electric Power Annual 2025* and *Annual Energy Outlook 2026* |
| EPRI | TE-114915, 1001883, 1008506, 1016043 and 3002006780 |
| IEEE PSRC | the IEEE Power System Relaying Committee, 2013, and IEEE C37.230 |
