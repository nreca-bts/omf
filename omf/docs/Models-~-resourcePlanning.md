## Resource planning for generation and transmission co-ops

Use **resourcePlanning** to estimate the hours when a generation portfolio may fall short of demand and compare firm and renewable additions over 1 to 30 years. The model first evaluates the existing fleet, then finds the least-cost expansion that meets each year's shortage limit. Use it to screen options for an integrated resource plan.

### Run a study

1. Start with the synthetic profile in `omf/static/examples/resource-planning/annual-demand-renewable-profile.csv`. The 12 existing units each supply 10 MW when available. The 10 MW of renewable capacity produces only 1.5 MW in the 110 MW peak period.
2. Replace the profile with a CSV headed `hours,demand_MW,renewable_pu`. Each row is an hour or group of hours with coincident demand and renewable output. Enter positive whole hours totaling 8,760. Renewable output per MW must be between 0 and 1. Use one common profile for existing and proposed renewables.
3. Enter unit availability assumptions as **forced outage percentages**, variable generation costs and the annual cost of owning a kW of new capacity. Include financing and fixed operation costs in that annual price. Block limits apply to the entire horizon. Set either limit to zero to exclude that technology.
4. Set the maximum expected shortage hours per year and the value of lost load. Run the study. The default adds 10 MW of firm capacity in year one. Experiment with the outage rates and growth, then compare the discounted cost and shortage hours in the two tables. If no portfolio meets the limit, the report identifies the first infeasible year and still shows the existing fleet.

### Method and interpretation

Year one uses the supplied demand. Later years compound demand growth. Independent forced outages give a binomial distribution of available units for each fleet. In every joint availability state, renewables serve demand first. Excess generation is curtailed. The lower-cost dispatchable fleet serves residual demand first. A shortage counts only when demand exceeds available MW. Summing probability-weighted hours gives expected loss of load hours (LOLH). Weighting shortfalls by their duration and probability gives expected unserved energy (MWh).

The model evaluates every allowed combination of firm and renewable blocks. Dynamic programming chooses a sequence whose installed capacity cannot decrease. It discounts annual ownership, dispatch and expected shortage costs at year end. **New MW** is cumulative. The CSV reports individual cost components and present values in dollars. Existing fixed costs are common to both cases and omitted. A more reliable plan can cost more than the baseline.

This is a single-area capacity model. It assumes additions can enter service at the start of any year. It omits transmission constraints, storage chronology, construction lead times, correlated outages and extreme weather outside the profile. Expected hours are distinct from days with shortages or outage event counts. Use multiple weather and demand cases before making an investment decision.
