omf.models.restoration is a new model currently under development. It is hidden, so it does not appear in the New Model menu on the home page. Check back in the coming months for updates!

It replaces the microgridControl model, whose settings file, cached ONM output and Utility Outage Cost options it now has; saved microgridControl models open as restoration models (see [Saved microgridControl models](#saved-microgridcontrol-models)).


***

### Introduction
The Restoration model uses the PowerModelsONM optimization library from Los Alamos National Labs to find the optimal series of control actions by which microgrids can support loads in an outage scenario. The Restoration model can be informed by social considerations in addition to traditional  financial and technical factors. Users can upload their own load priorities and choose to include metrics for social vulnerability in the restoration approach used. 

The Restoration model seeks to answer the following questions:
* For a given set of microgrid hardware and (optionally) specified load priorities, what is the optimal series of control actions to keep critical loads available?
* How does the incorporation of outage impact potential affect the availability of loads, the costs to the utility and consumer-members, and the ability to recover in the case of outage?

### Live solver setup

OMF uses PowerModelsONM 4.0, PowerModelsDistribution 0.16 and the open-source HiGHS solver for switching and dispatch. A study with both saved settings and cached output runs without Julia.

1. Install Julia 1.9 or newer (1.10 recommended). Put `julia` on `PATH` or set `OMF_JULIA_BINDIR` to its binary directory.
2. The first live run installs the Julia packages. To prepare the environment in advance, run `python -c "from omf.solvers import PowerModelsONM as onm; onm.install_onm()"` as the account running OMF. Allow time for package downloads and compilation.
3. The solver project defaults to `~/.cache/omf/onm-4.0`. Set `OMF_ONM_PROJECT` to a dedicated writable directory to change it. The Julia package depot must also be writable during installation. OMF uses its own project and leaves the default Julia environment unchanged.

After installation, run `python -m unittest discover -s tests -p live_onm.py` from the repository root for a live two-hour switching study. The check opens and then closes a breaker, confirming that the interrupted load returns to service.

OMF passes Solution Fidelity to HiGHS as the relative MIP gap. It runs full-lookahead switching and linearized dispatch. The adapter reads existing settings through ONM's compatibility parser and applies run options in memory. It does not require a commercial solver license.

> The feeder is converted to OpenDSS (`circuit.dss`) and simplified (`circuit_simplified.dss`) before it is sent to ONM. Simplification converts the file to lowercase, removes fuses and `show` commands, re-saves the circuit through OpenDSS to clean its format, and then removes TCC curves, spectra, growth shapes, the unused default loadshape, voltage base commands and power flow commands. Device names such as `showroom` and shape names such as `default.day` are preserved. With generated settings, ONM is run with at most 1 switch action per time step and voltage limits of 0.9 to 1.1 p.u. The MIP optimality gap is set by Solution Fidelity (5.). A settings file or a cached ONM output can be used instead (see PowerModelsONM Settings and Cached Output).


***

### Walkthrough
![image](images/restoration_screenshots/resto_inputs.png)

The Restoration model requires the following user inputs:

1. A model name (chosen at time of creation)

_Model Specifications_

2. A distribution feeder (in OMD format), edited with the "Open Editor" button next to **Feeder** (`feederName1`). Default: `iowa240_in_Florida_copy2_no_show_voltage.dss`, a 24-hour Iowa 240-bus test case with coordinates in Florida.
    * Simulation time steps are defined in the OMD file by `npts` and the dimensions of `mult` and `qmult` variables in loadshapes, which must all match. Due to restrictions from PowerModelsONM, `interval` must be set to `1`, indicating that each point represents one hour. These definitions will be utilized by the model according to the OpenDSS usage. For example: in a 24-hour simulation window, each loadshape should have `"npts": "24"`, `"interval": "1"`,  and each `mult` and `qmult` should contain 24 values.
    * PV scaling can be defined as a loadshape used by PV systems in the OMD file. [PVWatts](https://pvwatts.nrel.gov/) and [PySoda](https://github.com/Ignacio-Losada/SoDa) are available tools to use for generating PV profiles. 
    * Loadshapes must be assigned to other circuit objects through the `daily` property due to the timescale of interest for this model and PowerModelsONM. The report uses each load's daily profile to estimate average kW and lost kWh. A load without a daily shape uses its fixed kW.
    * Loadshapes must not use the `useactual` property or they must have it set to `"useactual": "no"`. If you have loadshapes with `"useactual": "yes"`, you can convert them to electrically equivalent definitions in the following way:
        * Replace all `mult` and `qmult` values in loadshapes that have `"useactual": "yes"` with half of their original values like so: `"mult": "(2,4,6)"` &rarr; `"mult": "(1,2,3)"`.
        * For all loads that use those loadshapes, set `"kw": "2"`.
        * Replace `"useactual": "yes"` with `"useactual": "no"`
        * Since `mult` values are multipliers for the `kw` values, the above method is equivalent to just using the `mult` values as `kw` values, per `"useactual": "yes"`. The simpler approach of setting `"kw": "1"` and not dividing `mult` and `qmult` values in half is not  viable because PowerModelsONM struggles with loads having `"kw": "1"`.
    * The OMD file must not contain any InvControl objects because they are not supported by PowerModelsONM.  
    * Single-phase elements must use a single node reference consistent with the declared phase identity. 
        ```
        Yes:
        "object": "pvsystem", 
        "name": "yes_example",
        "phases": "1",
        "!CONNCODE": ".1", ...
        ```
        ```
        No:
        "object": "pvsystem", 
        "name": "no_example",
        "phases": "1",
        "!CONNCODE": ".1.2", ...
        ```  
    * A feeder can be converted from DSS format in the feeder editor by clicking "File" &rarr; "OpenDSS conversion" 
    
    > To reduce simulation runtimes, users can process their feeder file through this [model reduction code](Other-~-modelReduction.md) before uploading. The larger the feeder, the more drastic the improvement is likely to be since feeder complexity increases simulation runtime non-linearly. 
3. A **Customer Information (.csv file)** (stored as `input_customer.csv`, named in `customerDataFileName`; name shown in `customerFileName`), specifying the class of each load on the feeder, the name of the customer, and the peaking season for each load. Default: `customerInfoExample.csv`.
    * This is a CSV with the header: \
      `Customer Name,Season,Business Type,Load Name`
    * `Season` is `summer` or `winter`. `Business Type` is one of `residential`, `manufacturing`, `construction`, `finance`, `retail`, `services`, `utilities`, `agriculture`, `mining` or `public`. Both fields ignore case and surrounding spaces. Unsupported values stop the run with an error.
    * `Load Name`, load priorities and Load LCI Data match feeder names case-insensitively. A row whose load name does not match gets no outage cost.
    * When supplied, this file limits customer outage cost estimates to listed loads. Lost kWh and Demand Not Served cover all enabled loads.
    * If the file is omitted, the model creates summer customer entries for loads above 0.1 kW shed at any time during the simulation. It estimates business type from kW. A supplied file must be readable as CSV.
4. An **Event Information (.json file)** (stored as `input_event.json`, named in `eventDataFileName`; name shown in `eventFileName`), which specifies the outage being simulated. The schema for this file is available [here](https://lanl-ansi.github.io/PowerModelsONM.jl/stable/schemas/input-events.schema.html). Outages are modeled by switches set to open and non-dispatchable, representing actions taken to isolate a fault down the line. A fault being cleared is then represented by the switch being set to dispatchable (but not explicitly open - when to open it is determined by the simulation). Default: `iowa240_dwp_22.events.json`. Unless Cached Output? uses a stored output, a run without this file stops with an error before PowerModelsONM starts. Example entry: \
    `{"timestep": 1, "event_type": "switch", "affected_asset": "line.cb_101", "event_data": {"type": "breaker", "state": "open", "dispatchable": false, "status": 1}}`
<!--- COMMENT NOTE: uncomment the below block (and delete repetitive text above) when the quirks of fault duration are better understood.
Outages can be modeled in one of two ways: 
    * `"event_type": "switch"`, for which switches are opened and set to non-dispatchable, representing actions taken to isolate a fault down the line. 
    * `"event_type": "fault"`, for which faults are defined for pieces of equipment with durations in ms, and switch actions will be taken by the simulation to isolate the faults when it runs. The variable `duration_ms` can only accept values in multiples of `3.6e6`, the amount of ms in an hour, and does not accept `-1` to indicate a permanent fault. 
--->
5. **Solution Fidelity** (`solFidelity`, default Medium), which trades off model runtime for precision in the results. It sets the MIP solver optimality gap passed to PowerModelsONM: Low = 0.10 (10%), Medium = 0.05 (5%), High = 0.02 (2%).
6. A **Load Priorities (.json file)** (stored as `input_loadPriority.json`, named in `loadPriorityDataFileName`; name shown in `loadPriorityFileName`; default `iowa240_dwp_22.loadPriority.basic.json`), which permits the user to specify the relative importance of loads on the system.
    * Loads should be given the following priority values according to their importance:\
        `1.0` for typical loads\
        `10.0` for essential loads \
        `100.0` for critical loads
    * Any load priorities not explicitly assigned in the file are given a value of `1.0` (typical) by default. Consequently, the user only has to explicitly denote the priority of non-typical loads. 
    * Priorities must be between 1 and 100 inclusive; a file with any value outside that range stops the run with an error. A file containing only `{}` is allowed, and without a file every load has the default priority, as with `{}`.
    <!--- COMMENT NOTE: The above is done explicitly in our code, though it's not 100% clear if that is true within PowerModelsONM. If the restoration code changes, adjust this appropriately -->
    * Example load priorities file contents: \
      `{"load_1002": 1.0, "load_1003": 10.0, "load_3004": 100.0}`
7. A **Microgrid Tagging (.json file)** (stored as `input_microgridTagging.json`, named in `microgridTaggingDataFileName`; name shown in `microgridTaggingFileName`; default `iowa240_dwp_22.microgridTagging.basic.json`), which labels various microgrids for easier analysis of results. 
    * Any buses not explicitly assigned a microgrid label are labeled automatically based on the layout of the circuit, agnostic to the microgrid labels assigned to other buses in this file. Loads are assigned microgrid labels based on the microgrid of the bus to which they most closely connect. To have all microgrid labels assigned automatically, the user can upload a .JSON file containing only the contents `{}`.
    * Microgrid labels should only be assigned in such a way that there are switches on the circuit at the boundary of two microgrids, and all buses labeled as belonging to the same microgrid should be reachable from each other without passing through a different microgrid. Labeling infeasible microgrids (such as a microgrid consisting of two buses at opposite ends of the circuit, separated by a different microgrid) may result in erroneous simulation output. 
    * Note: the microgrid of every bus on the feeder, both those labeled explicitly and automatically, can be found in the file microgridAssignmentOutputs.csv generated when the model is run.
    * Example microgrid tagging file contents: \
      `{"bus1001": "1", "bus1002": "1", "bus2001": "2", "bus2002": "2"}`


_Include Locational Data in Analysis_

8. A **Load LCI Data (.json file)** (stored as `input_rescomOutput.json`, named in `rescomOutputDataFileName`; name shown in `rescomOutputFileName`; default `rescomOutputForIowa240.json`) which contains metrics summarizing locational data like weather hazard risks and customer statistics for loads on the feeder. More information about Locational Criticality Index (LCI) can be found at the [resilientCommunity documentation page](Models-~-resilientCommunity.md).
    * This file can be generated by running the resilientCommunity model with the same feeder and customer information file as used in restoration.
    * The version of this file generated by a successful run of resilientCommunity will be called loadData4RestorationModel.json and will be located in the "Raw Input and Output Files" output at the bottom of the model. 
    * Keys are `load.<load name>`; each entry must contain `locational crit index`, `locational crit score` and `base crit score`. Scores must be finite and nonnegative, and the index must be between 0 and 1. Loads without an entry are simulated with their plain load priority and left out of LCI-based outputs.
9. **Use LCI** (`useLci`, default Yes), a selection for whether the information in the file upload described by 8. should be considered in the restoration analysis.
    * If you don't want to include locational data or you don't have a file to upload, selecting "No" will cause whatever file, including the default file in the field described by 8, to be disregarded. 
10. **Impact of LCI** (`lciImpact`, default High), which determines the level of impact LCI should have on the results of the simulation compared to user-selected load priorities as described by 6. 
    * Ratio of `LCI:Load Priorities` for each option: \
    `High: 1:1`, `Medium: 1:2.5`, `Low: 1:10`, `None: 0:1`
    * Selecting "None" excludes LCI from the simulation but includes it in the output for the sake of analysis. 
    * Each load’s LCI (0 to 1) is first mapped onto the ONM priority scale as expLCI = 100^LCI, so LCI 0, 0.5 and 1 become 1, 10 and 100. With k = 1.0 (High), 0.4 (Medium), 0.1 (Low) or 0.0 (None), the merged priority is sqrt((k x expLCI^2 + priority^2) / (1 + k)). If the file has no priorities for enabled feeder loads or is missing, the merged priority is max(1, k x expLCI). Loads without LCI keep their priority. The merged values are written to `loadWeightsMerged.json` and passed to ONM.

_PowerModelsONM Settings and Cached Output_

These inputs come from the retired microgridControl model. With the defaults, ONM runs on generated settings. The file inputs are shown only when they are used.

| Input | Default | Description |
|---|---|---|
| **Generate Default Settings?** (`genSettings`) | Yes | Yes generates the ONM settings (`settings.json`) from the simplified circuit, the merged priorities (6. and 10.) and the Microgrid Tagging file (7.). No uses the Settings file instead; if none is stored, the settings are generated anyway. |
| **Settings (.json file)** (stored as `input_settings.json`, named in `settingsDataFileName`; name shown in `settingsFileName`) | none | A settings file in the PowerModelsONM [input-settings schema](https://github.com/lanl-ansi/PowerModelsONM.jl/blob/main/schemas/input-settings.schema.json), with the solver options described above. The merged priorities and Microgrid Tagging file are not applied to it, though the priorities still weight the results (23. and 25.). The `microgrid_id` of each of its buses sets the microgrids in the results. Example: `iowa240_dwp_22.settings.json` in `omf/static/testFiles`. |
| **Cached Output?** (`useCache`) | No | Yes uses the Cached Output file as ONM's result and does not run ONM, so the Event Information file (4.) and Solution Fidelity (5.) are not used and an Event Information file is not needed. If no Cached Output file is stored, ONM runs. |
| **Cached Output (.json file)** (stored as `input_output.json`, named in `outputDataFileName`; name shown in `outputFileName`) | none | A PowerModelsONM output file for this feeder and settings, copied to `output.json`. The model reads its "Simulation time steps" (at least two consecutive hourly samples, with one device action record and one power flow record per sample), "Generator profiles", "Voltages", "Load served", "Storage SOC (%)", "Device action timeline" and "Powerflow output". Each displayed voltage or load-served series must have one reading per simulation hour. An output without "Total load (%)" in "Load served", such as the example, gives a Demand Served graph (14.) without the % Total Demand Served line. Example: `iowa240_dwp_22.output.json` in `omf/static/testFiles`, a 2021 ONM output for the feeder `iowa240_dwp_22.dss.omd` with the example settings. |

_Utility Outage Cost_

| Input | Default | Description |
|---|---|---|
| **Utility Outage Cost** (`utilityOutageCost`) | No | Yes adds the Utility Outage Cost table to the results (after 17.). The three cost inputs are shown only then. |
| **Restoration Cost ($/hr)** (`restoration_cost`) | 100 | The utility's restoration labor cost per hour of the simulation. Decimal amounts are accepted. |
| **Hardware Cost ($)** (`hardware_cost`) | 550 | A one-time restoration hardware cost. Decimal amounts are accepted. |
| **Energy Sales Margin** (`profit_on_energy_sales`) | 0.03 | The utility's margin on energy sales, in $ per kWh not sold. |


***

### Model Results

![image](images/restoration_screenshots/resto_outputs_1_gen_volt_demand.png)

11. A graph of generator profiles for the whole system over the course of the simulation: a stacked area chart of kW from Grid, Solar DG, Energy Storage and Diesel DG (each shown only if ONM reports that device type), plus Demand Not Served, at each hour. Energy Storage is plotted as the negative of the ONM storage setpoint. 

12. A series of graphs of generator profiles for each microgrid. This also includes a graph of generator profiles in areas that are considered to be part of no microgrids. 

13. A graph of voltage per-unit over the course of the simulation: minimum, maximum and mean bus voltage at each hour. The y-axis is labeled "Power (p.u.)" but the values are voltages in per-unit. 

14. A graph of demand served over the course of the simulation.  
    * <u>% Total Demand Served:</u> The percent of total demand that is successfully served by any resource.
    * <u>% Microgrid Demand Served:</u> The percent of demand in microgrids that is successfully served by any resource. 
    * <u>% Non-Microgrid Demand Served By Microgrids:</u> The percent of additional demand that microgrid resources can support outside their predefined microgrid zones.
    * <u>% Non-Microgrid Demand Served By Grid:</u> The percent of demand outside microgrids that is served by the grid.
    * The screenshot above was taken with an earlier version and shows older legend names.
    <!-- https://github.com/lanl-ansi/PowerModelsONM.jl/blob/bbde2fd915d5c7a114035e60a46d85e9ad90d2dc/schemas/output-load_served.schema.json#L9 -->

![image](images/restoration_screenshots/resto_outputs_2_outage_costs.png)

15. A graph of customer outage plots, illustrating estimated outage costs for each load with respect to total outage duration.

    * Outage cost curves for each load are estimated by interpolating data from [this analysis](https://eta-publications.lbl.gov/sites/default/files/lbnl-54365.pdf) by Lawton et al. to match the curve associated with the average kW of that load during the simulation. 
    * Interpolation is linear between average kW levels. Above the highest available level the report uses the last curve (100 kW residential, 5,000 kW commercial). The 5,000 kW three-hour value is an estimate halfway between the two- and four-hour values, or $160,000 before adjustments.
    * That estimated outage cost curve is then scaled based on business type and season using data from that same analysis and subsequently adjusted for inflation from the time that data was collected (a fixed factor of 1.78).
    * Outage duration for a load is the number of hours it is shed during the simulation.
    * Each interruption is priced separately. Costs accumulate across restorations and subsequent interruptions, with each individual interruption capped at 25 hours of survey data.
    
16. A customer outage cost table containing sortable columns of the information graphed in 15.: Customer Name, Duration (hours), Season, Time Average kW, Business Type, Load Name, Outage Cost ($).
    * Only loads from the Customer Information file with an outage duration of at least 0.1 hours and a time average of at least 0.1 kW appear in 15., 16. and 17. Loads that are never shed are left out.

17. A customer outage cost histogram color-coded by business type to illustrate how many loads incurred different degrees of estimated cost. A dashed line marks the mean outage cost. 

With **Utility Outage Cost** set to Yes, a Utility Outage Cost table follows, with one row. The simulation length is the time step size x the number of time steps, in whole hours.
* Lost kWh Sales: the cumulative kWh lost in 18. multiplied by the Energy Sales Margin.
* Restoration Labor Cost: Restoration Cost x the simulation length.
* Restoration Hardware Cost: Hardware Cost.
* Utility Outage Cost: the sum of the three.

18. A graph of utility outage plots, illustrating lost kWh sales for all feeder loads, including loads omitted from the optional Customer Information file, both hourly ("kWh Sales Lost at Timestep") and cumulatively ("kWh Sales Lost Cumulative") over the course of the simulation. Values are in kWh; the plot title notes that they can be converted to dollars by multiplying by your $/kWh rate.

![image](images/restoration_screenshots/resto_outputs_3_taofi_taodi.png)

19. A histogram of Time Average Outage Frequency Index (TAOFI) values. 
    * Each load has its own TAOFI value, calculated as `TAOFI = 1 / (average period between the onset of outages, in hours)`, computed as `(number of load sheds - 1) / (hour of last load shed - hour of first load shed)`.
    * A lower TAOFI value indicates more time between outages on average for a load.
    * TAOFI is undefined for loads that experience fewer than two outages during the simulation window.

20. A scatter plot of TAOFI vs LCI for each load that has an LCI value in the Load LCI Data file. Loads without a TAOFI value have no point.
    * This plot appears conditionally when the Use LCI dropdown in 9. is set to "Yes".
    * This plot includes a correlation coefficient (R, with a plain-language strength label, in the plot title) and a least-squares trendline that can be hovered for more details. 
    * Note that while this can be helpful in analyzing the relationship between the factors that contribute to LCI and the freqency of outages for each load during the simulation, the relationship between those variables is complex and should be analyzed in context of other information available.
        * If the Annualized Frequency of Lightning was heavily weighted when LCI was generated, we may naturally see a higher correlation during a simulated lightning storm. This is an example where causality may be more confidently inferred.
        * If % Age 65+ was heavily weighted when LCI was generated, it may be harder to infer causality, but observing a high correlation could aid in decision making about where to direct resources during outage events to better support the needs of older customers. 
        * The granularity of feeder areas that can be islanded while others are powered can also impact the relationship between these factors and should be accounted for when interpreting this plot. On one extreme, a circuit with only one switch that would cut the whole feeder off from vsource when repairs need to be conducted downline would likely show a very low correlation. On the other extreme, a circuit with point-of-load switches and generation resources at every load may yield a very informative plot since sections can be islanded with extreme granularity.
 
21. A histogram of Time Average Outage Duration Index (TAODI) values. 
    * Each load has its own TAODI value, calculated as the percent of the total simulation time during which that load is experiencing an outage.

22. A scatter plot of TAODI vs LCI for each load that has an LCI value in the Load LCI Data file. 
    * This plot appears conditionally when the Use LCI dropdown in 9. is set to "Yes".
    * This plot includes a correlation coefficient and a trendline that can be hovered for more details.
    * Note that while this can be helpful in analyzing the the relationship between the factors that contribute to LCI and the total relative duration of outages for each load during the simulation, the relationship between those variables is complex and should be analyzed in context of other information available.
        * See the examples laid out in 20. 

![image](images/restoration_screenshots/resto_outputs_4_OI_and_metrics.png)

23. A plot of outage incidence for the whole system over the course of the simulation. Outage incidence is the percent of loads on a feeder experiencing an outage at a given time. The plot contains both unweighted and weighted outage incidence at each timestep as well as a mean line for each.
    * Unweighted outage incidence at each timestep is calculated as 

            (number of loads experiencing an outage) / (number of loads on the feeder)

    * Unweighted outage incidence can also be thought of as the average load status at a timestep where status(Load) is 1 if Load is experiencing an outage and 0 otherwise.
    * Weighted outage incidence is calculated by taking the weighted average load status at a timestep. Weights are the merged priorities from `loadWeightsMerged.json` (the load priorities uploaded in 6., combined with LCI as described in 10.), with 1 as the default weight for loads that do not have an explicitly assigned priority. 
    * Weighted outage incidence can be used to analyze how effectively simulated restoration actions support the user's priorities compared to unweighted outage incidence which considers all loads identically.  

24. A series of plots of outage incidence for each microgrid over the course of the simulation. This also includes a plot of outage incidence in areas that are considered to be part of no microgrids. 

25. A table of simulation-constrained (SC) metrics for the whole system, for each microgrid, and for areas considered to be part of no microgrid. SC metrics are calculated for the course of the simulation, unlike their annual counterparts.
    * Columns: Microgrid, SC-SAIDI, SC-SAIFI, SC-CAIDI, SC-CAIFI, Loads Served.
    * Disabled loads are excluded from load priorities, interruption indices, outage incidence and unserved energy.
    * Definitions, for the set of loads in the row: CS (customers served) = number of loads; CI (customer interruptions) = number of load shed actions; CMI (customer minutes interrupted) = total hours that loads are offline x 60; DCI (distinct customers interrupted) = number of loads offline at any point. SC-SAIDI = CMI / CS (minutes), SC-SAIFI = CI / CS, SC-CAIDI = CMI / CI (minutes), SC-CAIFI = CI / DCI. Loads Served is CS.
    * The columns "Est. People Served", "LCI of Average Load", and "Avg. Load Priorities modified by LCI" rely on locational data and only appear conditionally when the Use LCI dropdown in 9. is set to "Yes".
    * Est. People Served is the sum of the base crit scores (BCS) from the Load LCI Data file. LCI of Average Load is the percentile rank of the average locational crit score of the row's loads among all loads. Avg. Load Priorities modified by LCI is the mean merged priority of those loads.
    * Metrics that rely on locational data only consider loads in each microgrid that have locational data. 

26. A table of simulation-constrained (SC) metrics organized by LCI quartiles. As in 25., SC metrics are calculated for the course of the simulation, unlike their annual counterparts.
    * This table only appears conditionally when the Use LCI dropdown in 9. is set to "Yes".
    * Rows are Low LCI, Low-Medium LCI, High-Medium LCI and High LCI, split at the 25th, 50th and 75th percentiles of the loads' LCI values. Columns: LCI Quartile, SC-SAIDI, SC-SAIFI, SC-CAIDI, SC-CAIFI, Loads Served, Est. Household Residents Served, LCI of Average Residential Load, Avg. Load Priorities modified by LCI. The last three are computed the same way as Est. People Served, LCI of Average Load and Avg. Load Priorities modified by LCI in 25.
    * All metrics in this table only consider loads that have locational data. 

![image](images/restoration_screenshots/resto_outputs_5_Timeline_Map.png)

27. A timeline of device actions taken during the simulation period for loads, switches, batteries, and generators. Actions include load shed, load pickup, switch opening, switch closing, battery control, and generator control.
    * Columns: Device, Time, Action, Before, After. Before and After are open/closed for switches, online/offline for loads, and the real power setpoint in kW for generators and batteries.
    * A Generator Control or Battery Control action is recorded when the device's real power setpoint changes by more than 50% from the previous time step. As on the generation plots, an absent generator or battery contributes zero kW. A switch omitted from a step retains its last state, with switches assumed closed before their first observation.

28. An outage map and time slider that allow users to visualize the device actions taken during the simulation that are detailed in the table in 27. 
    * <u>Map Key:</u> A base feeder map is drawn with black lines and grey nodes. As device actions are taken, those lines and nodes are drawn over in color to indicate the action taken. 

        | Appearance | Device Action |
        | :------------: | :------------ |
        | <span title="Black Line" style="color:#000000; font-size:1.4em; font-weight:bold;">━</span> | No Action Taken - Line |
        | <span title="Orange Line" style="color:#FF8000; font-size:1.4em; font-weight:bold;">━</span> | Switch Opening |
        | <span title="Purple Line" style="color:#9370DB; font-size:1.4em; font-weight:bold;">━</span> | Switch Closing |
        | <span title="Grey Circle" style="color:#808080; font-size:1.4em;">●</span> | No Action Taken - Other Circuit Object |
        | <span title="Blue Circle" style="color:#0000FF; font-size:1.4em;">●</span> | Load Shed |
        | <span title="Green Circle" style="color:#00C957; font-size:1.4em;">●</span> | Load Pickup |
        | <span title="Yellow Circle" style="color:#FFFF00; font-size:1.4em;">●</span> | Battery Control |
        | <span title="White Circle" style="color:#E0FFFF; font-size:1.4em;">●</span> | Generator Control |
    * <u>Tooltips:</u> Users can click on a circuit object to bring up a tooltip detailing the device's coordinates, name, microgrid ID if it has one, and kW if the object has a `kw` property. If a device action has been taken within the range of timesteps set with the two-way time slider, the tooltip for that device will also contain the latest action for the device in that range, at what timestep it occurred, and the device's state before and after that action. 
    * <u>Time Slider:</u> A two-way time slider, with number boxes at each end, is located at the top of the map which sets the earliest and latest timestep for which device actions should be displayed. A feeder map with black lines and grey nodes is always drawn, then different colored lines and circles are drawn on top of that map to represent different device actions with ones that occur later in the timeline being drawn over earlier ones. This allows the feeder to be used in 3 different ways:
        * To visualize the state of all circuit objects on the map at a particular timestep, keep the left slider at 0 and move the right slider to the desired timestep. Since later device actions are drawn over earlier ones, the most recent actions for each device will be visible. For example, any loads that are grey or green are powered because since the start of the simulation, they were never shed (grey) or were shed at one point but their most recent action was load pickup. Likewise, any loads that are blue are not powered because their most recent action since the start of the simulation was load shed. 
        * To visualize device actions that occurred between two timesteps, adjust the the left slider to the lower timestep and the right slider to the higher timestep. Any actions that occurred before or after that range will not be visible on the map.
        * To visualize device actions that occurred at a specific timestep, move both the left and right sliders to that same timestep. 

![image](images/restoration_screenshots/resto_outputs_6_Files.png)

29. A Raw Input and Output Files block present in every OMF model. Input files used in and output files generated by an instance of this model can be downloaded from here.

***

### Saved microgridControl models

microgridControl is now an alias of restoration. A saved microgridControl model opens as a restoration model with its feeder, file names and options, Use LCI set to No and Utility Outage Cost set to Yes. Its next run stores the file text it saved as `input_event.json`, `input_settings.json`, `input_output.json`, `input_loadPriority.json` and `input_microgridTagging.json` (and `input_customer.csv` if it had a customer file), and makes it a restoration model. Its results come from restoration's code: microgridControl's voltages, demand served, generator kW, customers, outage durations and Utility Outage Cost table, with these differences:
* Customer outage costs are in restoration's dollars (x 1.78 instead of x 1.21), and each customer's cost curve runs to its outage duration instead of 8 hours.
* The Timeline counts time steps from 1 instead of 0, records the first time step's switch, generator and battery actions, and records Load Shed and Load Pickup without microgridControl's alternation between them while a load stays shed.
* The graphs start at hour 1, as the Timeline does. microgridControl's started at ONM's first time step, which is 1 in the example cached output but 0 in later ONM outputs.
* restoration's other results (11. to 29.) are added.

### Assumptions and Limitations

* The model is hidden and under development.
* Each time step is assumed to be one hour starting at hour 1: CMI multiplies offline time steps by 60 minutes, and TAOFI does not scale by step size.
* Customer outage costs are capped at 25 hours per interruption. The Customer Outage Plots title flags longer interruptions.
* Daily profiles must supply one point per hour. The report rejects other intervals.
* Loads without a daily loadshape use their fixed kW.
* ONM can only apply switch events to switches present in the feeder. The example event file also covers the older Iowa feeder. The Florida example omits three tie switches (`cb_102`, `cb_204` and `cb_303`), so ONM skips their six event records.
* Generating settings or running the optimization requires PowerModelsONM. A study with both stored settings and cached output can be replayed without Julia or ONM.
* Labor is charged for the full simulation. Lost sales use each load’s actual outage hours.
* LCI values are relative to the feeder analyzed in resilientCommunity.
