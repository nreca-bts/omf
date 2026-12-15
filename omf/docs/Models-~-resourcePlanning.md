## Resource planning for generation and transmission co-ops

Use **resourcePlanning** to screen a generation portfolio for shortage risk over 1 to 30 years and to compare firm and renewable additions. The model reports expected shortage hours, unserved energy, installed capacity, expected energy, costs and the effective load carrying capability (ELCC) of each resource, year by year. It then finds the least-cost staged expansion that meets each year's shortage limit. Use it to screen options for an integrated resource plan, not to replace a production cost or resource adequacy study.

### Run a study

1. Start with the synthetic profile in `omf/static/examples/resource-planning/annual-demand-renewable-profile.csv`. The 12 existing units each supply 10 MW when available. The 10 MW of renewable capacity produces only 1.5 MW in the 110 MW peak period. The scheduled resource table starts empty.
2. Replace the profile with your own (see **Profile file** below). Use an hourly profile for storage, for shortage days and for meaningful ELCC values.
3. Optionally, upload a **scheduled resource table** of existing and committed thermal, solar, wind and storage resources, each with its own online and retirement year.
4. Enter the built-in existing fleet, the candidate blocks and their annual ownership costs. Enter unit availability as **forced outage percentages**. Include financing and fixed operation costs in the annual $/kW-yr price. Block limits apply to the entire horizon. Set either limit to zero to exclude that technology.
5. Set the maximum expected shortage hours per year and the value of lost load, and run the study. If no portfolio meets the limit, the report names the first infeasible year and still shows the resources without additions.

Run time grows with the number of firm units and of distinct unit sizes, the storage rows (each one doubles the load cases), the candidate block limits and the planning years. On one CPU core the default study takes well under a second and the example files below about a second. A 30-year hourly study with 94 scheduled thermal units rated in whole MW, 4 storage units and both block limits at 15 took about 7 minutes; with the same units rated to 0.1 MW, a year took about 30 seconds.

To try every feature, use `hourly-demand-solar-wind-profile.csv` and `scheduled-resources-example.csv` from the same folder. The hourly profile is synthetic, not measured: one year of demand peaking at 113 MW in the early evening, a solar shape (`renewable_pu`) and a wind shape (`wind_pu`). The resource table is illustrative: a steam unit that retires at the start of year 4, a peaker that retires at the start of year 8, a solar farm from year 1, a wind farm from year 2 and a 20 MW, 4-hour battery from year 3. The battery's 85% round-trip efficiency is the representative value that NREL's 2020 Annual Technology Baseline adopted from Cole and Frazier (2020). The example forced outage rates and costs repeat the model's default inputs and are not from a published source.

### Profile file

A CSV headed `hours,demand_MW,renewable_pu`. Each row is an hour, or a group of hours with the same coincident demand and renewable output. Hours are positive whole numbers totaling 8,760 in each year. Renewable output per MW (`_pu`) is between 0 and 1.

- **Grouped or hourly.** A year of exactly 8,760 one-hour rows is an hourly profile. The rows must run in time order from midnight on 1 January, so each block of 24 rows is one day. Storage and shortage days need an hourly profile in every year.
- **Several years.** Add a first column named `year`, numbered 1, 2, 3 and so on, with the rows of each year together. Each planning year uses its own profile year as given. Planning years after the last profile year reuse it, with demand growth compounding from then on. With one profile year, year 1 uses the profile and growth applies from year 2, as before. Profile years beyond the planning horizon are ignored.
- **More solar and wind shapes.** Add columns named `<name>_pu`, such as `wind_pu`. `renewable_pu` always drives the built-in existing renewable MW and the renewable candidate blocks. Scheduled solar and wind resources name the column they use.

### Scheduled resource table

A CSV with these columns, in this order. Blank optional cells take the default. At most 100 rows, of which at most 4 storage (each combination of storage outages is a separate load case).

| Column | Meaning | Applies to | Default |
| --- | --- | --- | --- |
| `name` | Unique name: up to 40 letters, digits, spaces and `_.()&/#+-`, starting with a letter or digit | all | required |
| `type` | `thermal`, `solar`, `wind` or `storage` | all | required |
| `MW` | Nameplate MW (storage: charge and discharge power) | all | required |
| `forced_outage_pct` | Forced outage rate | thermal, storage | 0 |
| `cost_per_MWh` | Fuel and variable cost | thermal | 0 |
| `fixed_cost_per_kW_yr` | Fixed cost, counted each year in service | all | 0 |
| `online_year` | First year in service (1 to 30) | all | 1 |
| `retire_year` | First year out of service; blank means never | all | blank |
| `duration_h` | Hours of discharge at full power (energy MWh = MW × hours) | storage | required |
| `efficiency_pct` | Round-trip efficiency | storage | required |
| `profile` | Name of the profile column with this resource's output per MW | solar, wind | `renewable_pu` |

The built-in existing fleet and existing renewable MW stay in service every year. To retire existing units, set **Existing firm units** to 0 and list the units in the table instead. Studies saved before this table existed have no table and give the same results as before.

### Method

**Capacity outage probability table.** Each firm unit (the built-in fleet, scheduled thermal resources and new firm blocks) is either fully available or fully out, independently of the others, with its forced outage rate. The model convolves the units one group at a time into a table of available MW and its probability (R. Billinton and R. N. Allan, *Reliability Evaluation of Power Systems*, 2nd ed., 1996, ch. 2). This is exact enumeration: there is no Monte Carlo sampling and no random seed.

**Net load.** Solar and wind output from the profile is subtracted from demand. Storage then charges and discharges by the rule below. Output above demand is curtailed.

**Reliability.** A shortage happens when net load is above available MW; equal is not a shortage.

- Expected shortage hours (LOLH, h/year) add each hour's probability that available MW is below net load.
- Expected unserved energy (EUE, MWh/year) adds each hour's expected shortfall.
- Expected shortage days (LOLE, days/year, hourly profiles only) add each day's probability that available MW is below that day's peak net load. Like the usual daily LOLE, this assumes the outage state lasts the day.

**Energy and cost.** Firm groups are dispatched in order of $/MWh, the built-in fleet first among equals. A group's expected energy is the drop in expected unserved energy when it joins the cheaper groups (probabilistic production costing). Solar and wind energy is reported before curtailment. Storage charging that surplus solar and wind cannot cover is served by the firm units, so its cost is in their fuel cost.

**Storage dispatch rule.** Each storage unit starts the year full and follows one schedule, peak shaving and valley filling day by day:

1. The discharge level is the lowest net load that one full discharge, within the unit's MW and MWh, could hold the day's peak to.
2. The charge level is the lowest level at which charging below it, within the unit's MW, would take back the energy that discharge uses, divided by the round-trip efficiency. It never exceeds the discharge level. Hours of surplus, where net load is negative, are the lowest, so charging uses them first.
3. Hour by hour, the unit discharges above the discharge level as far as its stored energy allows, and charges below the charge level as far as its free capacity allows. Stored energy stays between zero and the MWh rating. All of the round-trip loss is taken on charging.

The charge level takes back only the energy that the day's own schedule plans to discharge. A unit that ends a day below full, for example after a day with too few low hours to recharge, is not refilled beyond that, so it can be short of energy at a later peak. With the example files, the 20 MW, 4-hour battery delivers about 97% of its planned discharge in year 3 and falls short on 117 days, 2 of them among the 20 days with the highest net peak.

Several storage units are scheduled one after another in table order, each against the net load the earlier ones leave. The schedules come from net load alone, so they are the same in every outage state of the firm units. A storage unit's forced outage rate is the chance that its schedule is missing, and each combination of available and unavailable storage units is a load case weighted by its probability.

**Expansion plan.** The model evaluates every allowed combination of firm and renewable blocks each year. Dynamic programming chooses a sequence whose installed blocks never decrease and whose expected shortage hours meet the limit every year. It discounts annual ownership, fixed, fuel and expected shortage costs at year end. **New MW** is cumulative. Fixed costs of the built-in fleet are common to every plan and omitted. A more reliable plan can cost more than the baseline. With no scheduled resources and a single-year profile, the original grouped calculation chooses the plan, so saved studies give the same plan and costs as before.

**Effective load carrying capability.** ELCC is how much more load, added equally in every hour, the system can carry with a resource than without it at the same reliability. The model follows the preferred method of A. Keane et al., "Capacity Value of Wind Power", *IEEE Transactions on Power Systems* 26(2):564-572, 2011, Section II-A, which builds on L. L. Garver, "Effective Load Carrying Capability of Generating Units", *IEEE Transactions on Power Apparatus and Systems* 85(8):910-919, 1966:

1. Without the resource, find by bisection the load increase (or decrease) at which expected shortage hours first reach the shortage limit.
2. Add the resource.
3. Find by bisection the load increase at which expected shortage hours first reach the limit again. ELCC is the difference between the two.

The reliability metric is expected shortage hours. With a shortage limit of zero, the target is the expected shortage hours of the system without the resource at the study's own load, and ELCC is undefined (shown as a dash) when that system has no shortage risk. A perfectly reliable unit's ELCC equals its MW. The report gives ELCC each year for each resource in service in the recommended plan (or without additions, when no plan meets the limit): the built-in existing fleet as a whole, existing renewables, each scheduled resource, all new firm blocks together and all new renewable blocks together. **Next firm block** and **Next renewable block** give the ELCC of one more candidate block. With a grouped profile, shortage hours change in steps, so ELCC values are coarse; use an hourly profile for capacity values.

### Outputs

- **Recommended expansion** and **No additions** tables by year: peak and net peak MW, new MW, expected shortage hours, expected shortage days (hourly profiles), unserved MWh, curtailed MWh and annual cost. Shaded rows exceed the limit.
- Charts of installed capacity and expected energy by resource group, and of expected shortage hours against the limit.
- Tables by resource and year of installed capacity, expected energy (with storage charging) and ELCC, a table of annual costs and a list of the scheduled resources.
- `output_resourcePlan.csv`: annual fuel, ownership, scheduled fixed, shortage and discounted costs for both cases.
- `output_resourceDetail.csv`: MW and expected MWh by case, year and resource.
- `output_resourceElcc.csv`: ELCC in MW and percent of nameplate by year and resource.

### Screening limits

This is a single-area capacity screen. Read its results with these limits in mind.

- No transmission: the system is one bus with no imports, exports or deliverability limits.
- No unit commitment, ramping, minimum run, start-up costs, operating reserves or maintenance schedules. Only forced outages are modeled.
- Units are two-state (no partial outages) and fail independently. Correlated, common-mode and weather-driven outages are not modeled.
- Each profile year is one weather and load pattern. There is no weather-year or load-forecast uncertainty, and an hourly year has 365 days.
- Solar and wind follow their profile exactly and have no forced outages.
- Storage follows one daily schedule in every outage state and does not respond to particular unit outages, as it would in a chronological Monte Carlo study, so its reliability value here can differ from such a study. It cycles within each day only; there is no multi-day storage. Each day it recharges only what that day's schedule plans to discharge, so after a day it cannot fully recharge it can stay partly empty.
- Only two candidate block types are offered. Additions can enter service at the start of any year with no construction lead time, and retirements are inputs, not choices.
- ELCC uses expected shortage hours, not shortage days or unserved energy, as its reliability metric.

Use several weather and demand cases, and a detailed study, before making an investment decision.
