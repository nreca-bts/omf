## Introduction

The workPlan model helps a cooperative engineer start a Construction Work Plan (CWP) and long-range plan. It answers: if peak load grows the way the RUS-approved load forecast says, class by class, and the known new loads connect when expected, which primary lines, substation transformers, regulators and distribution-transformer primaries on this circuit break the design criteria? In which year does each fail, and what first-pass construction, with a suggested RUS code and a rough cost, would fix it?

RUS borrowers must keep a CWP, usually covering 4 years, and a long-range engineering plan covering 10 to 20 years or more ([7 CFR 1710.250](https://www.ecfr.gov/current/title-7/subtitle-B/chapter-XVII/part-1710/subpart-F/section-1710.250); the 4-year term comes from the [2019 rule](https://www.federalregister.gov/documents/2019/07/09/2019-14511/streamlining-electric-program-procedures)). The model runs an OpenDSS power flow at each year's projected peak, compares the results with the design criteria recommended in [RUS Bulletin 1724D-101B](https://www.rd.usda.gov/files/UEP_Bulletin_1724D-101B.htm), and lists projects that would clear each failure.

The model assists the engineer; it does not replace the study. As the bulletin says, management, the engineer and the RUS General Field Representative (GFR) agree on the design criteria before the study starts, and a licensed professional engineer must review the engineering work (7 CFR 1710.250(i)).

## Walkthrough

### Running the example

1. On the OMF home page, choose `workPlan` from the New Model menu and give the model a name.
2. The new model holds:
   - Circuit: the Iowa 240-bus feeder, copied from `omf/static/publicFeeders/iowa240.clean.dss.omd`. It has three 13.8 kV circuits behind a 10,000 kVA substation transformer and three 3,500 kVA substation regulators, and its loads total 1,186 kW.
   - New Loads File: `omf/static/examples/work-plan/planned-load-additions-2027-2034.csv`, an illustrative 250 kW single-phase irrigation load in 2027, a 6 MW data center in 2028 and a 3 MW grain plant in 2034.
3. Click Run Model. A run takes a few seconds.

With the defaults the model lists three CWP projects for 2028 costing $521,098: two reconductoring runs totaling 2.26 miles and one voltage project. It lists four long-range projects for 2034 costing $835,150, because by 2046 the substation transformer reaches 131% of nameplate and the three substation regulators reach 116% to 122%. The 6 MW data center on bus3118 enters service at 113.8 V in 2028 and reaches 112.8 V by 2046. The example is illustrative: its new loads are far larger than the feeder's base load, and the unit costs are placeholders.

### Comparing construction and long-range plans

Use **Long-Range Growth** to change the growth rate after the CWP. With the example's 2% growth through 2030, entering 0 holds the existing load at its 2030 level. The grain plant still adds its full 3 MW in 2034. Compare the results with the original forecast to see whether the timing or size of the substation upgrade changes.

### Growing customer classes at different rates

A load forecast usually gives each customer class its own growth rate. To try this on the example:

1. Download the illustrative classes file `omf/static/examples/work-plan/load-classes-illustrative.csv` (served at `/static/examples/work-plan/load-classes-illustrative.csv`). It puts six of the larger three-phase loads in the commercial class and one in the industrial class, and makes the largest load, `load_2040` (81.8 kW), a large-load class named Grain dryer that grows 6%/yr. These assignments are invented for the example; iowa240 itself states no classes.
2. Choose it as the **Load Classes File**, enter **3** for Commercial Growth and **4** for Industrial Growth, and leave Residential Growth and Other Growth blank. The 186 loads the file does not list stay in the default class, Unclassified, at the 2% Load Growth.
3. Run the model.

The Load Growth by Class table shows the four classes. By 2046 commercial load grows from 172.9 kW to 312.2 kW and the grain dryer from 81.8 kW to 262.2 kW. The CWP projects and their costs stay the same, though 112 instead of 110 primary service buses fall below 118 V. The substation transformer now needs at least 12,740 kVA instead of 12,503 kVA, and the long-range plan costs $847,000 instead of $835,150. A note also says that no load is in the residential class, so that rate is not used. On a mostly residential feeder, enter the residential rate as Load Growth and list only the other classes' loads in the file.

To check funding, enter **2** for Years per Project and **250000** for Annual Budget. Leave both financial rates at zero. The three projects due in 2028 now draw on both the 2027 and 2028 budgets. The annual shortfalls together total $21,098 in the CWP. The engineering need dates stay the same. A long-range project can also require CWP funds if work must begin before the CWP ends.

### Inputs

| Input | Default | Units | Description |
| --- | --- | --- | --- |
| Circuit (Open Editor button; `feederName1`) | `iowa240.clean.dss` | - | The OpenDSS circuit. Its loads must equal the base-year peak. The model runs only on OpenDSS feeders. If OpenDSS reports a circuit compilation error, the study stops to avoid projecting loads on a partially loaded circuit. |
| Base Year (`baseYear`) | 2026 | year | The year whose peak the circuit's loads represent. |
| Load Growth (%/yr) (`loadGrowth`) | 2 | %/year | Compound yearly growth, from the RUS-approved power requirements study (load forecast), of every existing load in the default class and of every class whose rate is blank. A study saved before growth by class uses it for every load. Growth may be as low as -100%. |
| Long-Range Growth (`longRangeGrowth`) | blank | %/year | Growth of every existing load, in every class, after the CWP, starting from the last CWP peak. Leave blank for each class to continue its own rate. The minimum is -100%. |
| CWP Years (`cwpYears`) | 4 | years | Projects needed in the years after the base year up to this many are labeled CWP; later ones are labeled Long-range. |
| Long-Range Years (`projectionLength`) | 20 | years | The last study year, counted from the base year. |
| New Loads File (`newLoadsDataFileName`; name shown in `newLoadsUIDisplay`) | `planned-load-additions-2027-2034.csv` | - | Optional known new loads. See Input file formats. Clear it to study load growth alone. |
| Residential, Commercial, Industrial and Other Growth (%/yr) (`residentialGrowth`, `commercialGrowth`, `industrialGrowth`, `otherGrowth`) | blank | %/year | Compound yearly growth of the existing loads in each class through the CWP. A blank rate uses Load Growth. The minimum is -100%. |
| Load Classes File (`loadClassesDataFileName`; name shown in `loadClassesUIDisplay`) | none | - | Optional class of each existing load, and optional large loads with their own rates. See Input file formats and How loads get a class. |
| Min Primary Voltage (V) (`lowVoltsThreshold`) | 118 | V on a 120 V base | Lowest allowed voltage at distribution-transformer primaries and primary-served loads. 118 V is the bulletin's 8 V maximum primary drop below a 126 V regulated source. |
| Max Primary Voltage (V) (`highVoltsThreshold`) | 126 | V on a 120 V base | Highest allowed primary voltage, the upper limit of ANSI C84.1 Range A. |
| Line Limit (%) (`lineThreshold`) | 80 | % of ampacity | Highest primary conductor loading at peak. |
| Transformer Limit (%) (`transformerThreshold`) | 105 | % of nameplate | Highest substation (power) transformer loading at peak. |
| Regulator Limit (%) (`regulatorThreshold`) | 100 | % of nameplate | Highest substation or line regulator loading at peak. |
| Reconductor ($/mile) (`reconductorCost`) | 200000 | $/mile | Installed cost of reconductoring. A placeholder: use your historical average, net of contributions. |
| Transformer ($/kVA) (`transformerCost`) | 50 | $/kVA | Installed cost of a replacement substation transformer. A placeholder. |
| Regulator ($ each) (`regulatorCost`) | 70000 | $ | Installed cost of a regulator bank. A placeholder. |
| Years per Project (`constructionYears`) | 1 | years | Positive whole number of annual payments ending in the year the project is needed. |
| Cost Escalation (`costEscalation`) | 0 | %/year | Annual change in construction prices relative to the base year. Must exceed -100%. |
| Discount Rate (`discountRate`) | 0 | %/year | Nominal annual rate used to compute the present worth of year-end payments. Must exceed -100%. |
| Annual Budget (`annualBudget`) | blank | $/year | Available funds in whole dollars per year. Enter 0 to model no funding. Leave blank to omit the comparison. |

The loading limits are the values Bulletin 1724D-101B recommends. Its 2012 revision ties the voltage-drop criterion to ANSI C84.1 instead of a fixed 8 V, so confirm all criteria with your GFR.

### Input file formats

The New Loads File is a CSV with a header row and one row per known new load:

| Column | Description |
| --- | --- |
| `year` | Calendar year the load connects. It is in service from that year on. |
| `bus` | OpenDSS bus the load connects to. It must exist in the circuit. Bus names preserve leading zeros. |
| `kw` | Peak demand in kW. It stays at this value; load growth does not scale it. |
| `pf` | Power factor. |

The load connects to every phase present at the bus, at the bus's voltage. If any connected phase has no usable voltage (0.1 pu or less) after the load is applied, the study stops and identifies the bus and phase. New primary service points enter the voltage checks in their first year of service.

The Load Classes File is a CSV with a header row and one row per existing load:

| Column | Description |
| --- | --- |
| `load` | The load's name in the circuit, as the circuit editor shows it. Case does not matter. Each load may appear once. |
| `class` | `residential`, `commercial`, `industrial`, `other` or `unclassified` (the default class). For a row with a growth rate, the name of a large-load class instead: up to 40 letters, digits, spaces and `- _ . & ( ) /` characters, other than those five names and `mixed`, which the map uses for a bus whose loads are in different classes. |
| `growth` | Optional. Leave it blank to use the class's rate from the page. A number (%/yr, at least -100) makes the load part of the large-load class named in its class column, at this rate through the CWP. Loads that share a large-load class must share its rate. |

The model checks the whole file before it solves anything. It stops with a message that names the problem when the header lacks `load` or `class`, a row has no load name or class, a load is not in the circuit (it lists up to ten such names), a load appears twice, a class is not one of the five names and has no rate, a rate is not a number of at least -100, a large-load name is one of the five class names or `mixed`, or uses other characters, or one large-load class has two rates.

### How loads get a class

Each existing load gets its class from the first of these that applies:

1. Its row in the Load Classes File.
2. An OpenDSS `class=` number stated on the load in the circuit: 1 residential, 2 commercial, 3 industrial, 4 other. OpenDSS gives `class` no meaning of its own (its default is 1). The model reads it with the numbering of GridLAB-D's `load_class` (U=0, R=1, C=2, I=3, A=4, with A, agricultural, counted as other), which EPRI's ckt5 test circuit also follows. A load that states another number, 0 included, is in the default class and counted in a note. Loads that do not state `class=` are not assumed to be class 1.
3. Otherwise the default class, Unclassified, which grows at Load Growth.

Of the OpenDSS circuits that come with OMF, the EPRI test circuits (J1, K1, M1, ckt5 and ckt7) state `class=`. The public `.dss.omd` feeders, including iowa240, do not. Check that a circuit's numbers mean what this numbering says: EPRI's J1 states `class=1` on every load, including a 5,000 kW aggregate load at 12.47 kV, which the model would then count as residential. A Load Classes File row overrides it. workPlan runs only on OpenDSS circuits, but a GridLAB-D feeder converted with OMF's GridLAB-D-to-OpenDSS converter (`gldToDss`, also used by `dssConvert.gld_to_dss`) keeps its `load_class` letters as these numbers: R, C, I and A become `class=` 1 to 4, and U (unknown) is left out. The converter splits each GridLAB-D load into one OpenDSS load per phase or connection, named after it (for example `farm_A`), so a Load Classes File for a converted feeder uses those names.

### Outputs

- **Notes.** The study basis (growth, or "at their class rates" when classes grow at different rates; CWP years and the long-range end), how many loads took their class from the file and from the circuit and how many are in the default class, any class rate that no load uses, a reminder that costs are placeholders and that a licensed PE must review the study, and any of these when they apply: nothing fails; primary lines without a stated ampacity were skipped; distribution transformers and secondaries were not checked; some lines have no length units, so their cost is blank; high voltage is listed but not priced; primary voltages fell below 114 V; the circuit exports power at the base-year peak; the power flow stopped converging.
- **Summary.** Feeder, base year, circuit kW at the base-year peak, both growth rates (`By class` when classes grow at different rates; an entered Long-Range Growth applies to every class, so it is shown as entered), project counts and costs in base-year dollars. The year each project is needed determines its plan.
- **Load Growth by Class.** Each class with at least one load in the study: number of loads, base-year kW as the circuit states it, CWP and long-range rates, kW in the last year studied and the change. Large-load classes follow the four standard classes; the default class comes last.
- **First-Pass Projects.** Year needed, plan, suggested RUS code, element, action, quantity, unit, base cost, justification, construction start year, total spending and present worth. Also saved as `output_projects.csv`.
- **Funding by Payment Period.** When projects span several years, financial rates are nonzero or a budget is supplied, this table totals payments in each planning period. The shortfalls add up year by year. Unused funds in one year do not cover an earlier or later gap.
- **Annual Construction Spending.** Projects starting, active and due in each year, including those spanning the CWP boundary. Each row shows costs in base-year dollars, payment-year estimates, present worth, budget, shortfall and the count of projects with no price. A missing price leaves the affected year and period costs and shortfalls blank. Also saved as `output_construction.csv`.
- **Cost by RUS Construction Code.** CWP and long-range cost for each code used. If a project lacks line length units, the affected code and plan totals stay blank. The notes give the subtotal for priced work.
- **Map.** The feeder, colored by the year each bus, line or transformer first fails. Elements that never fail are gray. Shown only when something fails. When any load has a class, the map's Result overlay list (and its Color circuit... menu) also offers `loadGrowthClass.csv`, which colors each load and the bus it connects to by growth class, or by CWP rate. A bus whose loads are in different classes shows Mixed and has no rate. The bus is colored too because a feeder can place a load on top of its bus, as iowa240 does.
- **Substation Transformer and Regulator Loading.** Percent of nameplate in the base year, each CWP year and the last year, as in the bulletin's loading tables.
- **Failed Checks.** Every check that fails: element, limit, first year failing, the value that year and the worst value. Also saved as `output_violations.csv`.
- **Load Forecast by Class.** For each year: each class's kW, the new loads in service and their total. These are the circuit's stated kW times each class's growth, before losses and voltage effects. Also saved as `output_load_forecast.csv`.
- **Peak Study by Year.** For each year: load multiplier (the existing loads' forecast kW over their base-year kW), kW of new loads in service, circuit kW and power factor, losses, lowest primary voltage and its bus, highest primary voltage, most loaded line and the number of failed checks.

## Methodology

1. The circuit is written to `circuit.dss` with OMF's OpenDSS converter. Commands that export, show or plot are dropped.
2. For each year from the base year to the last study year, the circuit is compiled again, so regulator taps never carry over between years. The study resets the OpenDSS solution year to zero so feeder growth curves cannot apply a second increase. Each class's multiplier is (1 + class rate)^years through the CWP, then grows at the long-range rate if one is entered. When every class has the same multiplier that year, OpenDSS's `loadmult` scales all existing loads, as the model did before growth by class. Otherwise `loadmult` stays 1 and each load's base kW and then its base kvar are multiplied by its class's multiplier, which keeps its power factor and also scales loads with `status=fixed`. The new loads in service that year are added at their stated kW, and the peak power flow is solved. If the base year does not solve the run stops with an error; if a later year does not converge the study stops at the year before.
3. Checks, each against its limit:
   - Voltage: the lowest and highest per-unit voltage, on a 120 V base, at every distribution-transformer primary and every load served at 1 kV or more. Dead phases are skipped. The model preserves assigned bus voltage bases and calculates missing ones from the feeder’s voltage list. Specify `VoltageBases` or `SetkVBase` for voltages outside OpenDSS’s defaults.
   - Lines: the highest current at either terminal as a percent of normal amps on primary lines (600 V to 21 kV line-to-neutral) that are not switches and whose `normamps` is stated on the line or its linecode.
   - Transformers: apparent power at winding 1 divided by the nameplate kVA. A transformer whose windings are all above 1 kV is a power transformer, unless a regcontrol drives it and its winding voltages match, in which case it is a regulator.
4. Each failure keeps the year it first fails and its worst value over the study. A failure already present in the base year is scheduled in the first CWP year.
5. Projects, each sized for its element's worst year so a CWP item also serves the long-range load:
   - Overloaded line sections that touch and first fail in the same year make one reconductoring project (code 300), sized to the highest ampacity needed and priced by miles.
   - An overloaded power transformer is replaced with one of at least the needed kVA (code 500), priced per kVA.
   - An overloaded regulator is replaced (code 500 at the substation, 604 on the line).
   - Low voltage gets one placeholder project (code 604) at the lowest bus in the first failing year; the engineer chooses the remedy.
   - High voltage is listed in Failed Checks but not priced.
6. Codes 300 and 500 are the RUS construction code ranges for conversions and line changes and for substation changes. Code 604 for voltage regulators follows how cooperatives' filed CWPs number them.
7. Each project starts as many years before its due year as needed for the requested number of annual payments. The earliest payment is the year after the base year. When fewer years are available, the model spreads the full base cost over those years and flags the shorter schedule. Payments split evenly in whole dollars, with leftover dollars assigned to the last payments.
8. For a payment `t` years after the base year, spending equals the base payment times `(1 + escalation)^t`. Present worth equals spending divided by `(1 + discount rate)^t`. Both rates are fractions in these formulas. The model rounds each payment and its present worth to whole dollars before summing. The annual shortfall is the amount by which spending exceeds that year's budget.

## Assumptions and Limitations

- Each class's rate applies to every existing load in that class, and one long-range rate, when entered, applies to every class. Rates are constant within each period. There is no year-by-year forecast file, diversity factor or calibration to a measured peak, so the circuit's loads must already equal the base-year peak.
- Class growth scales each load's kW as the circuit states it at the base-year feeder peak, so each class's contribution to the feeder peak grows at exactly its rate. The model does not use class load shapes, a class whose own peak falls at another hour, or changes in coincidence between classes.
- Classes come only from the Load Classes File and from OpenDSS `class=` numbers. The model does not infer a class from kW, phases, load shapes or names.
- Only the peak is studied. There is no light-load case for high voltage or reverse flow, and load growth does not scale PV, storage or generators.
- Service voltage (114 V), voltage unbalance and flicker are not checked. Below 0.95 pu OpenDSS loads switch to constant impedance, so very low voltages understate the drop.
- Lines rated only through wire data, line geometry or seasonal ratings are skipped and counted in a note.
- Distribution transformers and secondaries are not checked. The bulletin treats that work as non-site-specific and estimated from historical averages.
- Not checked: the 50% limit on major tie lines, the 70% recloser limit, regulator stages in series, circuit power factor and phase balance.
- Projects are not simulated after they are applied, so overlaps are left to the engineer: for example, reconductoring that also fixes low voltage.
- Sizes are minimum ratings. Base costs are quantity times unit cost. The budget check assumes the same nominal budget each year, with no carryover, project deferrals, financing charges or loss costs. The schedule uses one construction duration for all projects. Verify lead times and funding before committing to dates.
- RUS codes are suggestions. Non-site-specific items such as services, meters, poles and lights are not produced.
- An OpenDSS crash on a malformed circuit stops the run without a Python error message.

## Related Models

- [hostingCapacity](Models-~-hostingCapacity.md): how much solar each bus can host, on the same kind of OpenDSS circuit.
- [hostingExpansion](Models-~-hostingExpansion.md): lowest-cost upgrades to raise hosting capacity at one site.
- [voltageDrop](Models-~-voltageDrop.md): a single OpenDSS power flow and voltage map, on OpenDSS feeders or converted GridLAB-D feeders.
