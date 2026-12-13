omf.models.resilientCommunity is a new model currently under development. It is hidden, so it does not appear in the New Model menu on the home page. Check back in the coming months for updates!


***

### Introduction

The resilientCommunity model uses technical factors alongside customer and weather hazard statistics to map the potential impact of outages on different parts of a feeder. How different statistics are valued, whether they should be used in the analysis at all, and how statistics should be combined is highly customizable by the user to fit their specific needs. 

Though the customer statistics included in this model were chosen based on the statistics used by FEMA to calculate Social Vulnerability Index in their National Risk Index dataset, the inclusion of weather data and the options to weight and exclude variables evolves the concept for use in more varied applications. 

omf.models.resilientCommunity can be used to:
  * Assess community need during emergency preparedness planning.
  * Decide how many emergency personnel are required to assist people.
  * Identify areas and pieces of equipment in need of assistance in emergencies.
  * Identify pieces of equipment near the end of their projected lifespan in more urgent need of preventative maintenance or replacement due to being in areas with high outage impact potential.
  * Create a plan to evacuate people, accounting for those who have special needs, such as those without vehicles, the elderly, or people who do not speak English well.
  * Identify areas where continued support will be needed to recover following an emergency or natural disaster.

> After running an instance of resilientCommunity for the first time, subsequent runs of the same instance will be much faster, allowing for quick analysis with different input values. This is because data is cached for future use once retrieved from the web. 

> The first run for a feeder needs internet access. For each blockgroup containing an analyzed load, the model calls the FCC Census Block API (with the Census Geocoder as a fallback, up to 10 attempts 3 seconds apart) to find the blockgroup, the Census Data API (2022 ACS 5-year and 2022 Planning Database tables) for customer statistics, and the Census TIGERweb service for the blockgroup outline. The results are cached in `blockgroupDictData.json` in the model folder and reused while the feeder name stays the same. Only blockgroups containing an eligible load in the current run enter the OIP scores, percentiles and map. New queries preserve islands and interior holes in TIGERweb outlines. Older single-ring caches retain their saved outlines. Only locations in the United States can be analyzed. Weather hazard values are not downloaded; they come from a FEMA National Risk Index file bundled with OMF (`omf/static/testFiles/resilientCommunity/census_and_NRI_database_properties_by_tractFIPS.json`).

***

### Walkthrough

The Resilient Community model requires the following user inputs:

1. A model name (chosen at time of creation)

_System Parameters_

2. A distribution feeder (in OMD format), edited with the "Open Editor" button next to **Feeder** (`feederName1`).
    * Default: `iowa240_in_Florida_copy2_no_show_voltage.dss`, a copy of the IEEE/Iowa 240-bus feeder with coordinates moved to Florida.
    * A feeder can be converted from DSS format in the feeder editor by clicking File &rarr; OpenDSS conversion 
    * Feeder requirements: every enabled load needs `latitude` and `longitude` (used to find its census blockgroup) and enough power data to compute kVA (`kw` and `kvar`, `kw` and `pf`, or `kva` and `pf`). The feeder must contain a bus or voltage source named `source`, which is used to compute each element's distance from the source. The default feeder is an OpenDSS feeder converted to OMD.
3. A **Customer Information (.csv file)** (stored as `input_customer.csv`, named in `customerDataFileName`; name shown in `customerFileName`), specifying the class of each load on the feeder, the name of the customer, and the peaking season for each load. Default: `restorationLoads.csv`.
    * This is a CSV with the header: \
      `Customer Name,Season,Business Type,Load Name`
    * The primary use of this file in Resilient Community is to determine which loads are labeled `residential` (not case-sensitive) under the `Business Type` column. The format was chosen to match the format of the same input in the [Restoration model.](Models-~-restoration.md)
    * This file is required and must contain exactly one entry for every enabled load on the feeder (matched on `Load Name`). Matching ignores capitalization and surrounding spaces while preserving leading zeros. A load with no entry or with more than one entry stops the run with an error.
4. An **Equipment Lifetime (.csv file)** (stored as `input_equipLife.csv`, named in `equipLifeDataFileName`; name shown in `equipLifeFileName`), specifying the percentage of the way through the planned usable lifetime and the average restoration time for each piece of equipment listed. 
    * This is a CSV with the header: \
    `equipment name,% through planned usable lifetime,avg hrs to restore`
    * This file is required but does not need to contain entries for every piece of equipment on the feeder. Values in `equipment name` must be unique. To exclude equipment lifetime data, a CSV containing just a header and no values can be uploaded. Default: `equipLifeExample.csv`.
    * Equipment lifetime values are only added to the map tooltips of matching elements. Blank lifetime or restoration time cells are omitted from the tooltip. These fields do not change any score or index.
5. A **Feeder Map Coloring By** dropdown (`loadCol`, default "Base Criticality Index"), specifying how loads should be colored in the Resilient Community Map output when the model is run.
   * "No Node Coloring" can be selected to use the default feeder map editor coloring.
   * "Feeder Sections" displays connected groups of buses and loads separated by enabled switches. Section 1 contains the source. The other section numbers follow their lowest circuit object names.
   * The other options can be selected to visualize the distribution of criticality metrics across the feeder.
   * This coloring can be changed after the model is run without rerunning the model by clicking "Edit" &rarr; "Color circuit" in the Resilient Community Map. 
6. The **Average Peak Demand (kva)** (`averageDemand`) for a household in the area. Default 2.0 kVA; minimum 0.01.
    * The average number of occupants per household is not an input. It is taken for each blockgroup from the Census Planning Database (`avg_Tot_Prns_in_HHD_ACS_16_20`).

_Include In Analysis_

7. The choice to include **Lines** (`lines`), **Transformers** (`transformers`), and **Fuses** (`fuses`) in the analysis (Yes or No; default Yes for all three). Equipment included in the analysis will have criticality metrics calculated for them which can be viewed in their map tooltips and in the Equipment Data Table model output. 
    * Buses are always included in the analysis, while Lines, Transformers, and Fuses are optional. Disabled equipment and loads are excluded.
    * The model traces radial branches away from the source, regardless of terminal order. Parallel phases share a downstream bus. On a loop the model follows the supplied branch directions, so check those directions before interpreting downstream scores. A fuse controls its switched branch or, if unspecified, its monitored branch.

_Outage Impact Potential (OIP)_

8. An **Aggregation Method** dropdown (`oipAggMethod`, default "Average of Min-Max-Normalized"), specifying how the variables whose weights are chosen in 9. and 10. are aggregated to create Outage Impact Potential (OIP) for each census blockgroup.
    * For options containing the phrase "of Min-Max-Normalized", each variable is scaled between 0 and 1 based on their minimum and maximum values so that variables with different units and scales can be meaningfully combined. 
    * "Average of Min-Max-Normalized" uses the weighted arithmetic mean to aggregate variables. Select this option to prioritize the impact of all values with the same weight equally in the aggregation.

        OIP(b) = sum over v in V of [ w(v) * n(v,b) ]  /  sum over v in V of w(v)

    * "RMS of Min-Max-Normalized" uses the weighted Root-Mean-Square to aggregate variables. Select this option to prioritize the impact of larger values and diminish the impact of smaller values with the same weight in the aggregation. 

        OIP(b) = sqrt( sum over v in V of [ w(v) * n(v,b)^2 ]  /  sum over v in V of w(v) )

    * Equation Key:
        * OIP(b), the OIP Score for a blockgroup b.
        * V, the set of variables used to calculate OIP (variables removed for missing data, see 12., are not in V).
        * w(v), the weight assigned to a variable v.
        * n(v,b), the normalized value of a variable v for blockgroup b: (x - min) / (max - min) across the blockgroups on the map. If a variable has the same value in every blockgroup, its normalized value is 0 (its weight still counts in the denominator).

_Outage Impact Potential - Customer Variables_

9. How heavily weighted each variable relating to customer statistics should be when aggregated to calculate OIP. Each variable has a **Weight** field: a whole number of 0 or more, default 1. A weight of 0 excludes the variable. Field names: % Age 16+ Employed (`oip_employed`), % Age 65+ (`oip_age65`), % Crowding (`oip_crowding`, housing units with more than 1.01 people per room), % Individuals Below Poverty Level (`oip_poverty`), % Individuals Disabled (`oip_disabled`), % Limited English Speaking Households (`oip_lim_eng`), % Mobile Home (`oip_mobile`), % Multi-Unit Structure (`oip_multi`, structures with 10 or more units), % No Vehicle (`oip_no_vehicle`), % Non-HS Grads (`oip_nongrad`, age 25+), % Non-Institutionalized Below Age 19 (`oip_below19`), Avg Aggregate Household Income (USD) (`oip_income`).
    * These variables only apply to residential loads. If any of these variables are given a non-zero weight, the analysis will be restricted to loads labeled residential in the Customer Information (.csv file) upload.
    * Each weight is represented by w(v) in the equations in 8.
    * Values for most listed variables are retrieved per-blockgroup from the web and normalized as described and represented by n(v,b) in 8. 
    * Percentages on the map and in `oipDF.csv` use a 0–100 scale, including the four ratios computed from Census counts (age 65+, below age 19, limited English and no vehicle). Cached fractions and the normalized scores keep their original units.
    * Negative Census missing-data codes are treated as unavailable. A missing FEMA tract leaves its hazard frequencies unavailable. Missing land area affects only the localized avalanche, landslide and lightning estimates.
    * For variables "% Age 16+ Employed", "% Individuals Disabled", and "% Non-Institutionalized Below Age 19", values are retrieved per-tract and are used as estimates for their blockgroup-resolution values.
    * For "% Age 16+ Employed" and "Avg Aggregate Household Income (USD)", their normalized values are inverted so that higher values before normalization become lower values after normalization. This is done so that they can be combined meaningfully with the other variables that imply a greater difficulty recovering from outages when values are higher. 

_Outage Impact Potential - Weather Hazards Annualized Frequency_

10. How heavily weighted the annualized frequency of each weather hazard should be when aggregated to calculate OIP. Each hazard has a **Weight** field: a whole number of 0 or more, default 1; 0 excludes it. Field names: Avalanche (`oip_af_avln`), Cold Wave (`oip_af_cwav`), Drought (`oip_af_drgt`), Earthquake (`oip_af_erqk`), Hail (`oip_af_hail`), Heat Wave (`oip_af_hwav`), Hurricane (`oip_af_hrcn`), Ice Storm (`oip_af_istm`), Landslide (`oip_af_lnds`), Lightning (`oip_af_ltng`), Strong Wind (`oip_af_swnd`), Wildfire (`oip_af_wfir`), Winter Weather (`oip_af_wntw`).
    * These variables apply to all loads. Including these variables will not impact what loads are analyzed.
    * Each weight is represented by w(v) in the equations in 8.
    * Values for each listed variable are read per-tract from the bundled FEMA National Risk Index file (not downloaded at run time) and normalized as described and represented by n(v,b) in 8.
    * For most listed variables, their tract-resolution values are used as estimates for their blockgroup-resolution values. This estimate is made on the basis that large-area hazards like heat-waves likely span entire tracts, so the frequency in each blockgroup would match that of the tract that contains them. 
    * For variables "Avalanche", "Landslide", and "Lightning", their blockgroup-resolution values are estimated by scaling their tract-resolution values by the percentage of land area in a tract that a blockgroup makes up (blockgroup `LAND_AREA` from the Census Planning Database divided by the tract `AREA` from the NRI file). This estimate is made on the basis that these hazards are highly-localized and would only occur in a single place within a particular blockgroup. 

***

### Model Results

![image](images/resilientCommunity_screenshots/resComOutputs1.png)

11. An Important message communicating to users that certain values are calculated relative to each other and only apply within the geographical bounds of the specific system being analyzed. As a result, OIP Rating, OIP Index, LCS, LCI, and BCI values cannot be compared between maps.

12. A Notice to users indicating variables that were removed from the analysis because they lacked entries in the data sources for at least one blockgroup on the map.
    * The list of blockgroups for which data was unavailable will be listed unless it is unavailable for all blockgroups on the map, in which case, it just says it is missing for "all". 
    * This notice will not appear if all variables have entries for all blockgroups. 
    * The check covers every customer and weather variable, so a variable with a weight of 0 can still be listed.

13. An interactive Resilient Community Map. This map displays circuit elements colored according to the "Feeder Map Coloring By" rule chosen in 5. Underneath those circuit elements are shapes representing blockgroups, colored according to their OIP Rating as noted in the "Outage Impact Potential Legend" in the bottom left of the map: Very High (yellow), Rel. High (light green), Rel. Moderate (green), Rel. Low (cyan), Very Low (blue), and Data Unavailable (black).
    * When a circuit element is clicked, a tooltip is brought up containing that element's data from the .omd feeder file with the addition of base crit score, base crit index, locational crit score, locational crit index, and section when applicable (loads also show their kva). If equipment lifetime information is provided for a circuit element in 4., avg hrs to restore and % through planned usable lifetime will be included in its tooltip. 
    * When a shape is clicked, a tooltip is brought up containing OIP Rating, OIP Score, and OIP Index (the percentile ranking of OIP score among other blockgroups on the map). The average values of BCS, LCS, BCI, and LCI for the blockgroup are also viewable as well as Avg Household Occupants (the Census value used in BCS), the Load Count, the total Demand (kva) of loads in the blockgroup, and the identifying Blockgroup FIPS. Below those are the blockgroup-specific values for each customer and weather variable, some or all of which may have been used to calculate OIP. 
    * Shapes can be toggled by clicking the checkbox next to "geoshapes.geojson" on the left side of the feeder map. If you are having trouble clicking a line on the map, try toggling shapes off and then reattempting to click on the line.  
    ![image](images/resilientCommunity_screenshots/resComCircuitMapColoring.png)
    * Feeder map coloring can be changed after the model is run without rerunning the model by clicking "Edit" &rarr; "Color circuit" in the Resilient Community Map, as mentioned in 5.  
    ![image](images/resilientCommunity_screenshots/resComCircuitMapSearch.png)
    * Circuit elements can be searched for by clicking in the top right corner "Edit" &rarr; "Search objects". Objects found by searching can be visualized on the map by clicking "Highlight search results" on the left side of the feeder map.

![image](images/resilientCommunity_screenshots/resComOutputs2.png)

14. A Loads Data Table containing information on each load included in the analysis. Columns: Load Name, Section, Base Criticality Score, Base Criticality Index, Locational Criticality Score, Locational Criticality Index, Outage Impact Potential Score and Outage Impact Potential Index (of the load's blockgroup), and Demand (kva).

15. An Equipment Data Table containing information on each piece of equipment included in the analysis (all buses, plus lines, transformers and fuses when selected in 7.). Columns: Equipment Name, Section, Base Criticality Score, Base Criticality Index (spelled "Criticallity" on the page), Locational Criticality Score, Locational Criticality Index.

16. A Sections Data Table containing metrics summarizing load information in each feeder section. Columns: Section, Base Criticality Score, Base Criticality Index (spelled "Criticallity" on the page), Locational Criticality Score, Locational Criticality Index, Outage Impact Potential Score, Load Count, Demand (kva).
    * Sections are portions of the feeder that can be isolated from each other by opening switches. They can be visualized by changing the feeder map coloring to "Feeder Sections". 
    * Sections are bounded by enabled feeder objects whose `switch` property is y, yes, t or true.
    * Most metrics in this table are the mean values across analyzed loads in each section. A section with no analyzed loads shows None for these and 0 for Load Count and Demand (kva).
    * Load Count and Demand (kva) in this table are total values across loads in each section. (The table's help tooltip calls the Demand column "Load Amount (kva)".)

17. A Raw Input and Output Files block present in every OMF model. Input files used in and output files generated by an instance of this model can be downloaded from here. 
    * An output file called "loadData4RestorationModel.json" can be downloaded from here and used as the Load LCI Data input to the [Restoration model.](Models-~-restoration.md) It holds, for each analyzed load, its kva, distance from source, section, blockgroup, OIP score and index, and base and locational crit scores and indices.
    * Other output files: `oipDF.csv` (one row per blockgroup with OIP Rating, Score, Index, load summaries and every variable value), `geoshapes.geojson` (blockgroup polygons shown on the map), `color_by.csv` (per-element values used for map coloring), `color_test.omd` (the feeder with the computed values and map attachments), `geoJson_offline.html` (the map page), and `blockgroupDictData.json` (the cache of web-retrieved Census data).

***

### Metric Definitions

#### Outage Impact Potential (OIP)
* <u>OIP</u> is a custom metric that represents the potential impact of an outage in a census blockgroup.
* <u>OIP Score</u> is calculated in various ways per choices made at runtime, as detailed in 8.
* <u>OIP Index</u> is the percentile ranking of an OIP Score among the blockgroups on the feeder map. 
* <u>OIP Rating</u> describes in plaintext how relatively low or high OIP is compared to other blockgroups on the feeder map. It is determined by bucketing OIP Index into 5 evenly spaced groups between 0 and 1: 0.2 or less Very Low, 0.4 or less Relatively Low, 0.6 or less Relatively Moderate, 0.8 or less Relatively High, above 0.8 Very High. 

#### Base Criticality Score (BCS) & Base Criticality Index (BCI)
* <u>BCS</u> is a criticality metric that estimates the number of people served at a load or by a piece of equipment. For a load, BCS is calculated based on the demand at that load divided by the estimated demand contribution per person. For a piece of equipment, BCS is calculated as the total of the BCS scores for all analyzed loads downline of it.   

        BCS(Load) = kva(Load) / ( pd / N(b) )

        BCS(Equipment) = sum over Load in Loads of BCS(Load)

    where,

    * kva(Load), the demand at Load, computed from the load's kw and kvar, kw and pf, or kva and pf.
    * pd, the Average Peak Demand (kva) input (6.).
    * N(b), the average number of persons per household in the blockgroup b containing Load, from the Census Planning Database (`avg_Tot_Prns_in_HHD_ACS_16_20`).
    * pd / N(b), the estimated demand contribution per person.
    * Loads, the set of analyzed loads downline of a piece of equipment.

* <u>BCI</u> is the percentile ranking of BCS among like circuit elements on the feeder. Loads are ranked among other loads and equipment is ranked among other equipment. Because equipment BCS scores are aggregates of load BCS scores, ranking them seprately prevents loads from purely occupying the lower BCI values. Consequently though, the BCI of an individual load should not be compared with that of an individual piece of equipment. 
    * Ties between loads with the same BCS are broken by distance from the `source` bus along line lengths (a load farther from the source ranks higher). Equipment ties are not broken.

#### Locational Criticality Score (LCS) & Locational Criticality Index (LCI)
* <u>LCS</u> is a criticality metric that builds off of BCS by adjusting it to account for the potential impact of outages in an area. For a load, LCS is calculated based on the BCS at that load weighted by the OIP Score for the blockgroup containing that load. For a piece of equipment, LCS is calculated as the total of the LCS scores for all loads that it serves. 

        LCS(Load) = BCS(Load) * OIP(b)

        LCS(Equipment) = sum over Load in Loads of LCS(Load)

    where,

    * OIP(b), the OIP Score for the blockgroup b which contains Load.
    * Loads, the set of analyzed loads downline of a piece of equipment.

* <u>LCI</u> is the percentile ranking of LCS among like circuit elements on the feeder. Like BCI, loads are ranked among other loads and equipment is ranked among other eqipment. Because equipment LCS scores are aggregates of load LCS scores, ranking them seprately prevents loads from purely occupying the lower LCI values. Consequently though, the LCI of an individual load should not be compared with that of an individual piece of equipment. Load ties are broken by distance from the `source` bus, as for BCI.

***

### Data Sources

Datasets Used:

1. US Census Planning Database (PDB), 2022 release (block group and tract tables, which carry 2016-2020 ACS estimates), retrieved from the Census Data API.
2. US Census ACS Data (ACS), 2022 5-year estimates, retrieved from the Census Data API.
3. US FEMA National Risk Index Dataset (NRI), tract level, read from a stripped-down copy bundled with OMF (`census_and_NRI_database_properties_by_tractFIPS.json`).

Blockgroup outlines come from the Census TIGERweb service (`tigerWMS_ACS2021`). Variables marked "tract" below are taken from the tract table and applied to every blockgroup in that tract.

| Variable Name in resilientCommunity | Variable Name(s) in Dataset (“ / “ between variable names indicates division) | Dataset |
| :---- | :---- | :---- |
| % Age 16+ Employed | `pct_Civ_emp_16p_ACS_16_20` | PDB (tract) |
| % Age 65+ | `Pop_65plus_ACS_16_20` / `Tot_Population_ACS_16_20` | PDB |
| % Crowding | `pct_Crowd_Occp_U_ACS_16_20` | PDB |
| % Individuals Below Poverty Level | `pct_Prs_Blw_Pov_Lev_ACS_16_20` | PDB |
| % Individuals Disabled | `pct_Pop_Disabled_ACS_16_20` | PDB (tract) |
| % Limited English Speaking Households | `ENG_VW_ACS_16_20` / `Tot_Occp_Units_ACS_16_20` | PDB |
| % Mobile Home | `pct_Mobile_Homes_ACS_16_20` | PDB |
| % Multi-Unit Structure | `pct_MLT_U10p_ACS_16_20` | PDB |
| % No Vehicle | `B08014_002E` / `B01001_001E` | ACS |
| % Non-HS Grads | `pct_Not_HS_Grad_ACS_16_20` | PDB |
| % Non-Institutionalized Below Age 19 | `Civ_noninst_pop_U19_ACS_16_20` / `Civ_Noninst_Pop_ACS_16_20` | PDB (tract) |
| Avg Aggregate Household Income (USD) | `avg_Agg_HH_INC_ACS_16_20` | PDB |
| Avg Household Occupants (used in BCS, not in OIP) | `avg_Tot_Prns_in_HHD_ACS_16_20` | PDB |
| n/a (not user-facing; blockgroup land area used to scale Avalanche, Landslide and Lightning) | `LAND_AREA` | PDB |
| n/a (not user-facing; tract area used to scale Avalanche, Landslide and Lightning) | `AREA` | NRI |
| Avalanche | `AVLN_AFREQ` | NRI |
| Cold Wave | `CWAV_AFREQ` | NRI |
| Drought | `DRGT_AFREQ` | NRI |
| Earthquake | `ERQK_AFREQ` | NRI |
| Hail | `HAIL_AFREQ` | NRI |
| Heat Wave | `HWAV_AFREQ` | NRI |
| Hurricane | `HRCN_AFREQ` | NRI |
| Ice Storm | `ISTM_AFREQ` | NRI |
| Landslide | `LNDS_AFREQ` | NRI |
| Lightning | `LTNG_AFREQ` | NRI |
| Strong Wind | `SWND_AFREQ` | NRI |
| Wildfire | `WFIR_AFREQ` | NRI |
| Winter Weather | `WNTW_AFREQ` | NRI |

***

### Assumptions and Limitations

* The model is hidden and under development.
* Only US locations are supported, and the first run for a feeder needs internet access to the FCC, Census Data API and TIGERweb services. If a blockgroup cannot be found after 10 attempts, the run stops with an error.
* Coastal flooding, riverine flooding, tornado, tsunami and volcanic activity from the NRI are not offered as hazards. A hazard value of -9999 in the NRI file is treated as not available, which removes that variable from the analysis (see 12.).
* Any variable with a missing, nonnumeric or nonfinite value for even one blockgroup is dropped from OIP for all blockgroups. Ratios with a zero census population are treated as missing.
* OIP Rating, OIP Index, BCI and LCI are relative to the feeder being analyzed and cannot be compared across models.
* The feeder must have a bus named `source`; feeders without one (for example most GridLAB-D feeders) fail when distances are computed. Each analyzed load needs a connected path to that source. Distances preserve fractional lengths and convert declared OpenDSS length units to feet. A line with unspecified units uses feet.
* Every load on the feeder must appear exactly once in the Customer Information file, even when only residential loads are analyzed or when all customer-variable weights are 0.
* The Equipment Lifetime file cannot be left empty; upload a header-only file to skip it. Its values are shown in tooltips only.
* No power flow is run. Scores depend only on load size, household size, blockgroup statistics and feeder topology.
* At least one variable that is not removed for missing data must have a weight above 0. If no positive weights remain after exclusions, the model asks for a positive weight on a variable available for all blockgroups.
* If the Census data has no household size (`avg_Tot_Prns_in_HHD_ACS_16_20`) or land area (`LAND_AREA`) for a blockgroup, the run stops with an error instead of dropping a variable.
* The Sections table uses `DataFrame.map`, so the model needs pandas 2.1 or later.
