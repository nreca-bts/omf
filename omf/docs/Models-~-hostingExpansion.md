## Introduction

The hostingExpansion model looks at two questions for a distribution feeder. First, how does the feeder's hourly load compare with the output of a proposed solar PV system? Second, for the Iowa 240-bus test circuit only, which equipment upgrades would raise the hosting capacity at one site to a target, and what would they cost? It is meant for utility planners who are screening solar interconnections and upgrade options.

The model has two independent parts:

- **Load vs. solar.** The model adds up the hourly AMI load and compares it with PV output simulated by NREL's PySAM PVWatts v8 module ([PySAM Pvwattsv8 documentation](https://nrel-pysam.readthedocs.io/en/main/modules/Pvwattsv8.html#pvwattsv8)). Weather comes from the NSRDB GOES Aggregated v4 data set ([NSRDB API documentation](https://developer.nlr.gov/docs/solar/nsrdb/nsrdb-GOES-aggregated-v4-0-0-download/)).
- **Optimal upgrades.** The OMF `decaf_cl` solver package (`omf/solvers/decaf_cl/icnn_hc`) finds a low-cost sequence of line, transformer and voltage regulator actions. It does this with a linear program over a frozen neural-network model of the Iowa 240-bus test system, which this page calls DECAF's Iowa 240-bus study. The planner cannot read another circuit, so the model runs it only when the loaded circuit has the same buses as OMF's Iowa 240-bus feeder. For any other circuit it skips upgrade planning, says so on the page, and still produces the load vs. solar chart (see Limitations).

## Walkthrough

### Running the example

Choose **hostingExpansion** from the New Model menu and give the model a name. `new()` sets up the example as follows:

- **Circuit:** `omf/static/publicFeeders/iowa240.clean.dss.omd` (the Iowa 240-bus test feeder), stored as `feederName1` = `iowa240.clean.dss`.
- **AMI data:** `omf/static/examples/hosting-expansion/mackelroy-hourly-loads-kw.csv`. It holds 8,760 hourly rows for 194 loads. Their sum ranges from about 0.68 MW to 3.53 MW, with a mean of about 1.5 MW.
- **SCADA, DER pipeline and new interconnection files:** `three-phase-scada-template.csv`, `der-pipeline-template.csv` and `interconnection-requests-template.csv` from the same folder. These are header-only placeholders, and the model does not read them.
- **PV system:** an 800 kWp-DC system at latitude 39.10, longitude -94.67 (the Kansas City area), using 2024 weather.
- **Optimal upgrades:** site `bus3131` with a target of 1.20 MW.

Click **Run Model**. The run needs internet access for the two NSRDB downloads. The upgrade planner took about 15 seconds for the example in testing. It takes longer when the target is out of reach, because it then searches for a lower target.

### Inputs

![Input form](images/hostingExpansion_inputs.png)

This screenshot comes from an older version of the form. It does not show the **Optimal Upgrades Specifications (Iowa 240 circuit only)** section, and the section it labels "PV Details" is now titled "PV Specifications". The current form preserves the entered tilt when you run the model.

**Initial Inputs**

| Input | Default | Units | Description |
|---|---|---|---|
| Circuit (`feederName1`) | `iowa240.clean.dss` | - | Circuit opened with the **Open Editor** button. Use **File > OpenDSS Conversion** in the editor to import an OpenDSS circuit. The chart uses the circuit to total the enabled storage ratings. |
| AMI Data Input File (`AmiDataFileName`) | `mackelroy-hourly-loads-kw.csv` | kW | Hourly load per meter or load. The columns are summed into the total load. See Input file formats. |
| SCADA Data Input File (`ScadaDataFileName`) | `three-phase-scada-template.csv` | - | Placeholder. The model does not read it. |
| DER Pipeline Input File (`derPipelineDataFileName`) | `der-pipeline-template.csv` | - | Placeholder. The model does not read it. |
| New Interconnection Input File (`newInterconnDataFileName`) | `interconnection-requests-template.csv` | - | Placeholder. The model does not read it. |

**PV Specifications**

| Input | Default | Units | Description |
|---|---|---|---|
| year (`year`) | 2024 | year | NSRDB weather year from 1998 through 2024. |
| Latitude (`latitude`) | 39.10 | degrees | Location of the PV system and the NSRDB weather point. |
| Longitude (`longitude`) | -94.67 | degrees | Location of the PV system and the NSRDB weather point. |
| System Capacity (kWp-DC) (`systemCapacity`) | 800 | kW DC | PV nameplate. Must be a positive whole number. |
| Azimuth (degrees) (`azimuth`) | 180.0 | degrees | Direction the array faces. 180 is due south. |
| Tilt (degrees) (`tilt`) | 45 | degrees | Panel tilt from horizontal, 0 to 90 including decimals. Enter `-` to use the absolute site latitude. |
| Losses (`losses`) | 15.5 | % | DC system losses. |

**Optimal Upgrades Specifications (Iowa 240 circuit only)**

These inputs are used only when the circuit is Iowa 240 (see Methodology). On any other circuit the model ignores them.

| Input | Default | Units | Description |
|---|---|---|---|
| Site ID (`siteID`) | `bus3131` | - | Primary bus where new PV would connect, such as `bus1001`, `bus2002` or `bus3131`. It must be a bus in the circuit and one of the sites in DECAF's Iowa 240-bus study. The match ignores case and surrounding spaces. Secondary buses (`t_bus####_l`), `bus1`, `bus_xfmr` and `eq_source_bus` are not sites. DECAF's `pv312tap` site is not a bus in OMF's feeder, so the model does not accept it. |
| Target Hosting Capacity (MW) (`targetHCMW`) | 1.20 | MW | Hosting capacity the upgrades should reach at the site. Must be a finite number greater than 0. |

### Input file formats

**AMI Data Input File.** Upload a CSV with a header row.

- Use hour numbers 1 through 8760 in the first column. Hour 1 begins at 00:00 UTC on January 1. If the file includes a zero, hour numbers run from 0 through 8759. You can also use timestamps on the hour, such as `2024-03-01T00:00:00Z`. Timestamps without an offset are treated as UTC.
- Each remaining column gives the hourly average kW of one meter. Supply a numeric reading for every meter in each row.
- Use one row per distinct hour in the weather year. Partial years are supported. The model sorts by UTC hour and matches solar output to each supplied hour. Omit February 29 to match the NSRDB calendar.

Example from `omf/static/examples/hosting-expansion/mackelroy-hourly-loads-kw.csv` (first columns only):

```text
hour,load_1003,load_1004,load_1005,load_1006,load_1007,load_1008,...
1,15.29,6.892,4.916,5.04,4.163,14.096,...
2,14.901,6.672,5.335,4.76,3.07,14.937,...
```

**SCADA, DER Pipeline and New Interconnection files.** The form accepts these, but `work()` never reads them. The example files contain only header text (`busname,kVA` for the two DER files).

### Outputs

**Total Load vs PySAM PVWatts Output**

![Total load vs. solar output over a year](images/hostingExpansion_outputs_tsLoad.png)

![Zoomed view of several days](images/hostingExpansion_outputs_zoom.png)

This is a time-series chart in watts. Drag across it to zoom, as in the second screenshot. It has five traces:

- **Total Load (W):** the sum of all AMI load columns, converted from kW to W.
- **Solar Output (W)** shows hourly average PVWatts AC power using the entered tilt and historical weather.
- **Clear-Sky Solar Output (W)** shows the dashed green reference curve using clear-sky irradiance, zero wind speed and air temperature, and tilt equal to the absolute latitude.
- **DC Nameplate Capacity (W)** (dashed red): the System Capacity input as a flat line.
- **Storage Rating (W)** shows the total stated power rating of enabled batteries as a flat green line. Both solar traces exclude storage. This model has no battery dispatch schedule.

**Optimal Upgrades Note (other circuits).** When the circuit is not Iowa 240, this note replaces every upgrade output below. It says that upgrade planning did not run and how the circuit's buses differ from Iowa 240. The load vs. solar chart still runs; it uses the circuit only for the storage rating. `allOutputData.json` records the same text in `optUpg_skipReason`, with `optUpg_skipped` set to true.

**Optimal Upgrades Source.** On Iowa 240, this note says that the upgrade results come from DECAF's Iowa 240-bus study, not from a power flow of the loaded circuit, and names the file that holds the planner's full result. `allOutputData.json` records `optUpg_study` and `optUpg_file`, with `optUpg_skipped` set to false. Results saved before this check existed show the note without the file name.

**Optimal Upgrades Warning / Note.** If the planner cannot reach the target, a red warning shows the reason, and the upgrade tables and chart below are not shown. If the baseline hosting capacity already meets the target, a note says no upgrades are needed.

**Optimal Upgrades Summary.** A one-row table with these columns:

- Site (Bus)
- Baseline HC (MW)
- Target HC (MW)
- Post Upgrade HC (MW)
- HC Released (MW): post-upgrade minus baseline
- Upgrade Required
- Target Achieved
- Number of Upgrades
- Total Upgrade Cost (USD)
- Runtime (sec)

**Hosting Capacity by Upgrade Step.** A bar chart. A dark green bar shows the baseline hosting capacity, and lighter green bars show the hosting capacity after each upgrade in sequence. A dashed red line marks the target.

**Ranked Upgrades.** One row per upgrade with these columns:

- Rank: the order the planner chose. Thermal upgrades come first, sorted by asset type and then asset ID, and the voltage regulator (if any) comes last.
- Asset ID, Asset Type (Primary Line, Primary Transformer or Regulator), Action (Catalog Replacement for lines and transformers)
- Old Setting, New Setting: a rating with its unit (A for lines, kVA for transformers), for example `rating: 340.0, unit: A`. For a regulator, New Setting is the lowest tap in its hourly schedule.
- Cost (USD)
- HC Before (MW), HC After (MW), HC Gain (MW)
- kW Gained per $1k: HC gain in kW divided by cost in thousands of dollars

The table starts sorted by Rank. Click any column header to sort by that column, and click it again to reverse the order. A voltage regulator action is shown as "Voltage Regulator Installation", with Old Setting "No Regulator".

**Binding Constraints Relieved by Each Upgrade.** For each upgrade, this table lists the constraints that limited hosting capacity just before that upgrade (up to 200 per upgrade). Its columns are Rank and Asset ID (of the upgrade), Constraint Family (Voltage or Thermal), Hour (the hour-of-year index of the critical hour) and Constraint. Voltage constraints are named like `upper_margin__bus1003.1` or `lower_margin__bus1003.1` (bus and phase). Thermal constraints are named by asset type, asset and phase, like `primary_transformer__sub_xfmr.1`.

The raw output files are listed below the outputs. They include `output_LoadvsPySAM.csv` (the chart data), the two NSRDB downloads, `circuit.dss` and, on Iowa 240, the full planner result. The planner result is named after the site and the target in kW, for example `decaf-iowa240-bus3131-upgrade-plan-1200-kw.json` for `bus3131` at 1.20 MW. Earlier versions saved every result as `bus-3131-upgrade-plan-1200-kw.json`, whatever the site and target. Each run deletes that file and any planner result from an earlier run. The storage column in the CSV is now called `storage_rating_w` (formerly `storage_output_w`).

## Methodology

**Load vs. solar**

1. The model downloads two NSRDB GOES Aggregated v4 CSVs for the latitude, longitude and year: `output_aggregated_data.csv` (DNI, DHI, GHI, wind speed, air temperature) and `output_aggregated_clearsky_data.csv` (clear-sky DNI, DHI, GHI). The requests ask for UTC timestamps with no leap day.
2. PySAM PVWatts v8 runs on the actual weather. The system design uses the System Capacity, Azimuth, Tilt and Losses inputs. These settings are fixed in `omf/solvers/pysam/__init__.py` and are not inputs:
    - 1-axis tracking (`array_type` 2)
    - thin-film module (`module_type` 2)
    - 96% inverter efficiency
    - rotation limit of 45 degrees
3. A second PVWatts run uses clear-sky irradiance with wind speed and temperature set to 0 and tilt set to the absolute site latitude. This reference run leaves the entered tilt unchanged.
4. The model averages each hour’s PVWatts AC power samples in watts. It matches both hourly series to the summed meter readings converted to watts by UTC timestamp.
5. The storage trace applies edits, enable and disable commands, and whole-terminal switch operations before summing explicit `kwrated` values on enabled OpenDSS `storage.` elements and ratings from legacy `battery.` elements (`kwrated` or `kw`). OpenDSS storage `kw` controls dispatch and does not count as a rating.

**Which circuits get upgrade planning**

The model reads the bus names of the loaded circuit, in lower case, and compares them with the bus names of `omf/static/publicFeeders/iowa240.clean.dss.omd`. That feeder has 436 buses: 239 of DECAF's 240 sites, 194 secondary buses and three source and substation buses. Upgrade planning runs only when the two sets are identical. The circuit's name does not matter. `ieee240.dss.omd` has the same buses, so it also gets upgrade planning. The check looks only at bus names, so a copy of Iowa 240 with changed lines, loads or equipment still gets the plan for the unchanged study.

On Iowa 240, the model checks the Site ID and target before the NSRDB downloads. It then calls `decaf_cl.ia_toplevel.optimal_upgrades`, saves the result it returns, and builds the tables and chart from it.

**Optimal upgrades (decaf_cl)**

The planner works on a frozen data set, `omf/solvers/decaf_cl/icnn_hc/data/iowa240_runtime_data.npz`, built offline for the Iowa 240-bus system. It contains:

- 240 candidate sites and 80 pre-selected critical hours of the year
- an input-convex neural network (ICNN) that predicts node voltage margins from load and PV injections
- per-MW thermal loading sensitivities for 471 primary line and 305 primary transformer constraint rows
- a cost catalog

The steps are:

1. **Hosting capacity.** Hosting capacity at a site is the largest PV injection (MW) for which, at all 80 critical hours:
    - the ICNN-predicted voltages stay within 0.95-1.05 pu, with a 0.0004 pu guard band
    - every line and transformer stays at or below its rating

    This is solved as a single linear program with SciPy `linprog` (HiGHS). The constraints that bind at the optimum are reported as the binding constraints.

2. **Baseline check.** If the baseline hosting capacity already meets the target, the run stops with no upgrades.

3. **Thermal upgrades first.** For each line or transformer that would be overloaded at the target, the planner picks the smallest catalog rating that is large enough. The catalog has:
    - Lines: 125-4,000 A, priced per km of line length (about $0.40M to $10.6M per km)
    - Transformers: 3,333-20,000 kVA, $250,000 to $947,000

4. **Voltage regulator last.** If voltage limits are still violated at the target, the planner tries 233 frozen candidate line locations for one new regulator bank. At each location, a mixed-integer program (SciPy `milp`) finds the smallest hourly tap schedule (-16 to 0, widened to -16 to +16 if needed) that fixes every critical hour. The planner keeps the location with the least total tap movement. The cost is $70,000 for installation plus $2,000 per tap of peak tap range, summed over phases.

5. **Fallback when the target is out of reach.** If the catalog cannot reach the target, the planner searches for a lower target it can reach. It tries 75%, 50% and 25% of the gap above baseline, then bisects. It then reports that the target was not achieved, with a reason.

6. **Recording.** The chosen actions are applied one at a time, and the LP is solved again after each one. This gives the HC Before, HC After and HC Gain in the Ranked Upgrades table. The total cost is the sum of the action costs.

## Assumptions and Limitations

- **Internet needed.** Each run makes two calls to the NSRDB API at developer.nlr.gov. The run fails if either call fails.
- **Upgrade planning covers Iowa 240 only.** The planner uses DECAF's frozen Iowa 240-bus study. On any other circuit the model skips it and shows only the load vs. solar chart. On Iowa 240, edits to lines, loads or equipment have no effect on the upgrade results. The model writes `circuit.dss`, but nothing reads it.
- **An invalid Site ID or target stops an Iowa 240 run.** On Iowa 240, a Site ID that is not a DECAF site, or a target that is not a positive number, raises an error before the NSRDB downloads, and no outputs are produced. On other circuits these inputs are not used.
- **Partial plans are hidden.** When the target is not achieved, only the warning is shown. The partial plan and the fallback hosting capacity are saved only in the planner result file (`decaf-iowa240-<site>-upgrade-plan-<kW>-kw.json`).
- **Stored input files are reused.** A file chosen with **Choose File** is saved in the model folder when you run the model. With no new file, the run reuses the stored copy, which for a new model is the default `mackelroy-hourly-loads-kw.csv`.
- **Placeholder files.** The SCADA, DER pipeline and new interconnection files are not used.
- **Fixed PV settings.** The PV system is always modeled as a 1-axis tracker with thin-film modules and 96% inverter efficiency.

## Related Models

- [hostingCapacity](Models-~-hostingCapacity.md): computes hosting capacity for your own circuit and AMI data (AMI-based MoHCA and circuit-model methods). hostingExpansion adds upgrade planning, but only for the frozen Iowa 240-bus data set.
- [pvWatts](Models-~-pvWatts.md): uses the same PySAM PVWatts v8 and NSRDB weather pipeline to estimate PV output.
- [solarEngineering](Models-~-solarEngineering.md): runs detailed power-flow studies of solar on a feeder.
- [derInterconnection](Models-~-derInterconnection.md): runs a DER impact study (load flow, short circuit and effective grounding) in OpenDSS for a single proposed DER on a GridLAB-D feeder.
