## Introduction

The solarSunda model is a screening tool for a cooperative that is considering a utility-scale solar PV plant. It answers two questions: roughly what would the plant cost to build, and what would its energy cost per MWh over a 25-year analysis under five ways of paying for it (Direct Loan, NCREBs Financing, Lease Buyback, Tax Equity Flip, and a third-party PPA for comparison)? It also reports what community-solar subscribers would have to pay per panel to cover the plant's cost.

The cost and financing calculations are a Python port of the SUNDA Solar Costing and Financing Screening Tool, an Excel workbook from NRECA's SUNDA (Solar Utility Network Deployment Acceleration) project. Energy production comes from NLR's PVWatts version 8, run through PySAM (`PySAM.Pvwattsv8`, wrapped in `omf/solvers/pysam`), on NSRDB GOES typical meteorological year (TMY) v4 weather that is downloaded from the NLR developer API for the entered latitude and longitude. An internet connection is required. NPV, loan payment and IRR calculations use `numpy_financial`.

The cost defaults and financing structures date from the 2015 SUNDA tool and have not been updated since. See [Assumptions and Limitations](#assumptions-and-limitations) before relying on the results.

## Walkthrough

### Running the example

Choose **solarSunda** from the New Model menu on the OMF home page and give the model a name. The defaults describe the SUNDA 1 MW-AC template plant: a 1,000 kW-AC system on 6 acres of co-op-owned land at latitude 33.2164, longitude -97.1292 (near Denton, Texas), with 2015-era equipment and labor costs, a 2.32% discount rate and a 2% loan. No input files are needed. Click **Run Model**. The run downloads TMY weather, runs PVWatts for one year at hourly resolution, and then runs the cost and financing calculations.

Note that the System Array Size input is currently overridden by the code: every run uses 750 kW-DC (see [Assumptions and Limitations](#assumptions-and-limitations)).

### Inputs

Enter percentages as whole numbers (2.32, not 0.0232).

**Location and size** (top of the form)

| Input | Default | Units | Description |
|---|---|---|---|
| Latitude (`latitude`) | 33.2164 | decimal degrees | Site latitude. Used for the weather download and the PVWatts run. |
| Longitude (`longitude`) | -97.1292 | decimal degrees | Site longitude (negative for the western hemisphere). |
| System Array Size (kW-DC) (`systemSize`) | 1390.8 | kW-DC | Intended DC nameplate of the array. Currently ignored: the code replaces it with 750 kW-DC before any calculation and saves 750 back into the form after the run. The tooltip's "-" option (1.4 x AC size) cannot be used. |
| System Output Size (kW-AC) (`inverterSize`) | 1000 | kW-AC | Total inverter capacity. Sets the number of 500 kW inverters, the switchgear tier, the balance-of-system cost, the clipping limit and the capacity factor denominator. |

**PV System Specs**

| Input | Default | Units | Description |
|---|---|---|---|
| PV Degradation (%/year) (`degradation`) | 0.8 | %/year | Annual compounding loss of output. Year *n* output = year 1 output x (1 - degradation)^(n-1). |
| Inverter Efficiency (%) (`inverterEfficiency`) | 96 | % | Passed to PVWatts. Must be greater than 90 and at most 99.5, or the run stops with an error (the form itself accepts 1 to 100). |
| Non-Inverter Efficiency (%) (`nonInverterEfficiency`) | 87 | % | Intended to cover soiling, shading, wiring and similar losses. Currently has no effect; PVWatts uses a fixed 15.53% system loss. |
| Tilt (degrees) (`tilt`) | 0 | degrees | Passed to PVWatts as the tilt. Because the model runs PVWatts with single-axis tracking, this is the tilt of the tracker axis. The form accepts whole degrees from 0 to 90; the "-" (use latitude) option in the tooltip makes the run fail. |
| Azimuth (degrees) (`azimuth`) | 180 | degrees | Direction the array (tracker axis) faces; 180 is due south. The form accepts 0 up to (but not including) 360; enter 360 as 0. |

**Construction Costs**

| Input | Default | Units | Description |
|---|---|---|---|
| Land (acres) (`landAmount`) | 6 | acres | Site area. Drives surveying, fencing, grading, landscaping and construction-equipment costs, and land cost or lease. |
| Land Acquisition (`landOwnership`) | Owned | choice | Owned: no land cost. Purchased: Land Cost x acres is added to the up-front cost. Leased: Land Cost x acres is charged every year as a lease, escalating 1% per year. |
| Land Cost ($/acre) (`costAcre`) | 10,000 | $/acre | Purchase price per acre, or annual lease per acre when Leased. |
| Module Cost ($/Wp) (`moduleCost`) | 0.70 | $/W-DC | PV module price. |
| Racking Cost ($/Wp) (`rackCost`) | 0.137 | $/W-DC | Racking price. |
| Inverter Unit Cost ($) (`inverterCost`) | 107,000 | $ per inverter | Price of each inverter. The model always assumes 500 kW-AC units: count = ceiling(AC kW / 500). |
| Mechanical Labor ($/hr) (`mechLabor`) | 35 | $/hour | Applied to 239.98 fixed hours of blueprints, mobilization and mobilization material in site preparation. |
| Electrical Labor ($/hr) (`elecLabor`) | 50 | $/hour | Applied to 317 fixed hours of electrical installation. |
| Project Management Cost ($) (`pmCost`) | 15,000 | $ | Co-op time and expense; added to design costs. |
| Interconnect Costs ($) (`interCost`) | 25,000 | $ | Connection from the plant's medium-voltage transformer to the substation. Added to the installed cost after development fees. |
| Development Costs (%) (`devCost`) | 2 | % of construction cost | Consulting, legal and banking fees. |
| EPC Markup (%) (`EPCRate`) | 3 | % of hardware cost | Engineering, procurement and construction contractor markup. |

**Financing Information**

| Input | Default | Units | Description |
|---|---|---|---|
| Discount Rate (%) (`discRate`) | 2.32 | %/year | Co-op cost of capital. Used to discount both costs and energy in every levelized cost. |
| Loan Interest Rate (%) (`loanRate`) | 2.00 | %/year | Rate on the 25-year level-payment loan in the Direct Loan case. |
| NCREB Tax Credit Rate (%) (`NCREBRate`) | 4.06 | %/year | Treasury rate used for the NCREB 70% interest credit. The borrowing rate is 1.1 times this value. |
| Lease Buyback Rate (%) (`taxLeaseRate`) | -4.63 | %/year | Effective lease rate in the Lease Buyback case. Negative values are allowed. |
| Targeted Tax Equity Return (%) (`taxEquityReturn`) | 8.50 | % | After-tax IRR the tax-equity investor must reach in the Tax Equity Flip case. |
| Distribution Adder ($/kWH) (`distAdder`) | 0 | $/MWh (see note) | Cost of delivering the plant's energy to members, so the result can be compared with a retail rate. The label says $/kWh, but the value is multiplied by annual MWh, so enter it in $/MWh. |

**PPA Information**

| Input | Default | Units | Description |
|---|---|---|---|
| First year energy cost ($/MWh) (`firstYearEnergyCostPPA`) | 57.5 | $/MWh | Price of a third-party PPA in year 1. Set to 0 if no comparison is needed. |
| Annual Escalation Rate (%) (`annualEscRatePPA`) | 3 | %/year | Yearly escalation of the PPA price. |

### Outputs

**Levelized Cost Comparison (based on a 25yr system life).** A column chart of the levelized cost of energy ($/MWh) for Direct Loan, NCREBs Financing, Lease Buyback, Tax Equity Flip and PPA Comparison (the PPA column is gold). Beside it a table repeats each levelized cost and, for the four co-op-owned structures, two community-solar prices:

- Cost per Panel, Community Solar: the absolute net present value of the co-op's 25 years of costs divided by the number of 305 W panels.
- Cost per 10W of Panel, Community Solar: the per-panel cost divided by 305 and multiplied by 10.

A lower levelized cost means a cheaper option for the co-op over the analysis period. The screenshot below is from an earlier version of the model, so its values differ from a current run.

![solarSunda levelized cost comparison](images/solarSUNDA_LevelizedCost.jpg)

**Cost Breakdown.** A pie chart and table of the construction cost by component class: Land; Design/Engineering/PM/EPC; PV Modules; Racking; Inverters & Switchgear; BOS; and Site Prep, Constr. Eq. and Installation. The table gives each class in dollars and as a percentage of the Installed System Cost. Development fees and interconnect costs are part of the Installed System Cost but are not a slice of the pie, so the table percentages add up to less than 100. The screenshot is from an earlier version.

![solarSunda cost breakdown](images/solarSUNDA_CostBreakdown.jpg)

**Additional Output.** A US map (see Limitations: the site marker is not drawn) and these values:

- Installed System Cost ($): construction cost plus development fees plus interconnect cost.
- $/Wp-DC Installed: Installed System Cost divided by the DC size in watts (750,000 W in current runs).
- Calculated Capacity Factor (%): first-year AC energy divided by (System Output Size x 8,766 hours).
- Percentage Clipping (%): share of the PVWatts AC output removed by limiting each hour to the System Output Size.
- First Year System Output (MWh-AC).
- Length of Analysis: always 25 years.
- Climate TMY Data Selected: see Limitations (shows "undefined").

**Download Full Model.** A link to the Excel version of the SUNDA tool, which exposes more of the underlying assumptions: [SUNDA Solar Costing & Financing Screening Tool (.xlsm)](https://www.dropbox.com/s/piyh2qc806c7ab2/SUNDA%20Solar%20Costing%20%20Financing%20Screening%20Tool%20-%20released.xlsm?dl=1).

**Raw Input and Output Files.** Links to the model's files, including the downloaded weather (`output_tmy_data.csv`), the PVWatts resource file (`solar_resource.json`), `allInputData.json` and `allOutputData.json`.

**Pop-up warnings.** When the results load, the page may show browser alerts:

- If Land (acres) is below a minimum computed as round((DC kW / 1390.8 x 5 + 1) x cos 22.5 deg / cos 30 deg). With the forced 750 kW-DC this is 4 acres. The message says the minimum is "based on its latitude", but the formula does not use latitude.
- If System Array Size is more than twice System Output Size. Because the saved System Array Size is 750 after every run, this appears when System Output Size is below 375 kW.

## Methodology

**1. Energy.** The model downloads an NSRDB GOES TMY v4 file (DNI, DHI, GHI, wind speed, air temperature) for the latitude and longitude and runs PVWatts v8 for 8,760 hours with:

- system capacity 750 kW-DC (fixed in code), single-axis tracking (PVWatts array type 2), 45 degree rotation limit, module type 2 (thin film), 15.53% DC system losses;
- the entered tilt, azimuth and inverter efficiency.

Each hour's AC output is then capped at the System Output Size. The sum is the first-year energy, and later years are reduced by the degradation rate, compounding, for 25 years.

**2. Construction cost.** The number of panels is DC W / 305. The number of inverters is ceiling(AC kW / 500).

- Hardware, all multiplied by 1.02 for shipping:
  - modules = DC kW x 1000 x module $/Wp;
  - racking = DC kW x 1000 x racking $/Wp;
  - inverters = count x Inverter Unit Cost;
  - switchgear = $15,000 if AC is 250 kW or less, $18,000 if 600 kW or less, otherwise $22,000 per MW-AC;
  - balance of system = AC kW x 1.3908 x $134;
  - combiners = $1,800 per 456 panels (rounded up);
  - wire management = $1.50 per kW-DC;
  - transformer $28,000 and weather station $12,500.
- Design, engineering, PM and EPC:
  - design labor = 160 x sqrt(DC/1390) hours at $65/hour;
  - electrical engineering = 80 x sqrt(DC/1391) hours at $75/hour;
  - plus Project Management Cost and EPC Markup x hardware.
- Site preparation:
  - The perimeter is 4 x sqrt(acres x 43,560) feet. Surveying costs $2.25 per foot, fencing $6.75 per foot and grading $2.50 per foot.
  - Inverter pads cost $8,000 per pair of inverters.
  - Landscaping costs $750 per acre.
  - Other site materials are a fixed $24,700.
  - Labor is Mechanical Labor x 239.98 hours.
- Construction equipment = $6,000 + $16,200 x sqrt(acres).
- Installation = $29 per panel + $20 per kW-DC (pier driving) + $100 per kW-DC (BOS installation) + Electrical Labor x 317 hours.
- Land = Land Cost x acres when Purchased, otherwise 0.
- Installed System Cost = (sum of the above) x (1 + Development Costs %) + Interconnect Costs.

**3. Annual operating costs**, used by every co-op-owned case:

- O&M is $15 per kW-DC in year 1, escalating 1% a year.
- Insurance is 0.37% of the Installed System Cost, escalating 2.5% a year.
- Land lease, when Leased, is Land Cost x acres, escalating 1% a year.

**4. Financing structures.** For each year, the co-op's net cost is financing plus operating costs. The Distribution Adder x annual MWh is added on top.

- Direct Loan: a 25-year level annual payment on the Installed System Cost at the Loan Interest Rate.
- NCREBs Financing: semiannual level payments over 22 years (44 periods) at 1.1 x the NCREB rate. They are offset by a credit equal to 70% of the interest computed at the NCREB rate. No financing cost is charged in years 23 to 25.
- Lease Buyback: 12 annual lease payments, each equal to the Installed System Cost divided by the 12-year annuity factor at the Lease Buyback Rate. The rate is reduced by 2.61 percentage points in years 10 to 12. A buyout of 20% of the Installed System Cost is paid in year 12. There are no lease payments in years 13 to 25.
- Tax Equity Flip: a special-purpose entity owns the plant for six years.
  - The tax-equity investor contributes 53% of the Installed System Cost. The co-op contributes 47%, financed over 25 years at a fixed 2.7%.
  - In years 1 to 6 the co-op buys all output from the entity at a flat PPA price and receives 1% of the entity's EBITDA. The entity pays O&M, insurance and a $10,000 per year management fee (escalating 1%).
  - In year 6 the co-op buys the investor out. The buyout is 5% of the present value, at 12%, of the post-flip EBITDA, plus 7.25% of the co-op's investment.
  - From year 7 on, the co-op pays O&M and insurance directly.
  - The investor's return includes 99% of EBITDA and a 30% investment tax credit on 98.22% of the cost. It also includes 5-year MACRS depreciation on a basis reduced by half the credit, at a 35% tax rate.
  - The model raises the years 1 to 6 PPA price from $0 in steps of $0.01/MWh, up to $500/MWh, until the investor's after-tax IRR reaches the Targeted Tax Equity Return. If the target is not reached by $500/MWh, the result for the last price tried is reported without a warning.
- PPA Comparison: annual MWh x First year energy cost x (1 + escalation)^(year - 1).

**5. Levelized cost.** For each structure, LCOE ($/MWh) = -NPV(annual net costs) / NPV(annual MWh). Both are discounted at the Discount Rate over the same 25 years.

## Assumptions and Limitations

- The analysis is fixed at 25 years, with no salvage value.
- The cost defaults and many hard-coded unit costs are from the 2015 SUNDA tool. Examples: 305 W panels, 500 kW inverters, $134/kW BOS, $15/kW-year O&M and labor hours. Update the inputs to current prices before using the results.
- The financing structures reflect rules in force when the SUNDA tool was built:
  - New NCREBs (New Clean Renewable Energy Bonds) cannot be issued after 2017.
  - The tax-equity case uses a 35% corporate tax rate and a 30% investment tax credit.
  - Direct-pay (elective pay) tax credits for co-ops are not modeled.
- Weather is a typical meteorological year, not a specific year. The model needs internet access to the NLR developer API, and the run fails if the download fails.
- Known issues a user will notice:
  - System Array Size (kW-DC) is ignored. Every run uses 750 kW-DC for energy and for every DC-based cost (modules, racking, labor, $/Wp), and 750 is written back into the form after the run.
  - Non-Inverter Efficiency (%) has no effect. PVWatts uses a fixed 15.53% loss.
  - PVWatts is run with single-axis tracking, although the form describes a fixed tilt. Entering "-" for Tilt causes an error.
  - Because the DC size is fixed at 750 kW, the PVWatts AC output stays below 750 kW. The model's clip at System Output Size therefore has no effect unless System Output Size is set below that, and with the default 1,000 kW-AC Percentage Clipping is 0%. The model also does not set PVWatts' DC-to-AC ratio, so PVWatts applies its own default inverter limit.
  - The Distribution Adder is labeled $/kWh but is applied per MWh. It is also subtracted from the NCREBs case instead of added, so a nonzero adder lowers that case's levelized cost while raising the others.
  - In the Tax Equity Flip case, a land lease (Land Acquisition = Leased) is counted as a credit to the co-op rather than a cost, in all 25 years.
  - The map on the Additional Output panel does not show the site, and "Climate TMY Data Selected" shows "undefined".
  - The Tax Equity Flip search can take noticeable time when the target return requires a high PPA price.
- The SUNDA Excel tool linked from the results page allows more of the assumptions to be edited. Walkthrough videos recorded with an earlier version of this model and of the Excel tool are on YouTube: [solarSunda walkthrough](https://www.youtube.com/watch?v=aGwr7qyieZs&index=2&list=PLpJntTwNLWwqCAJnAsUl4_JNHqLFTh_GY) and [SUNDA Excel tool walkthrough](https://www.youtube.com/watch?v=idhf-NytEVM&index=1&list=PLpJntTwNLWwqCAJnAsUl4_JNHqLFTh_GY). The input form shown in those videos differs from the current one, for example it has a Zip Code input instead of Latitude and Longitude.

## Related Models

- [solarFinancial](Models-~-solarFinancial.md): same PySAM PVWatts and NSRDB weather, with owner economics (NPV, IRR, payback) at a retail rate instead of financing-structure comparison.
- [pvWatts](Models-~-pvWatts.md): the PVWatts energy simulation alone, with more control over the array design.
- [solarCashflow](Models-~-solarCashflow.md): the effect of member-owned rooftop solar on a co-op's annual finances, rather than a co-op-owned plant.
- [microgridDesign](Models-~-microgridDesign.md): REopt-based sizing and economics of utility-owned PV and storage.
- [solarEngineering](Models-~-solarEngineering.md): the technical impacts of solar on a distribution feeder.
