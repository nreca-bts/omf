## Introduction

The hostingExpansion model looks at two questions for a distribution feeder. First, how does the feeder's hourly load compare with the output of a proposed solar PV system? Second, which equipment upgrades would raise the hosting capacity at one site to a target, and what would they cost? It is meant for utility planners who are screening solar interconnections and upgrade options.

The model has two independent parts:

- **Load vs. solar.** The model adds up the hourly AMI load and compares it with PV output simulated by NREL's PySAM PVWatts v8 module ([PySAM Pvwattsv8 documentation](https://nrel-pysam.readthedocs.io/en/main/modules/Pvwattsv8.html#pvwattsv8)). Weather comes from the NSRDB GOES Aggregated v4 data set ([NSRDB API documentation](https://developer.nlr.gov/docs/solar/nsrdb/nsrdb-GOES-aggregated-v4-0-0-download/)).
- **Optimal upgrades.** The OMF `decaf_cl` solver package (`omf/solvers/decaf_cl/icnn_hc`) finds a low-cost sequence of line, transformer and voltage regulator actions. It does this with a linear program over a frozen neural-network model of the Iowa 240-bus test system. This part always uses the bundled Iowa 240-bus data, not the circuit loaded in the model (see Limitations).

## Walkthrough

### Running the example

Choose **hostingExpansion** from the New Model menu and give the model a name. `new()` sets up the example as follows:

- **Circuit:** `omf/static/publicFeeders/iowa240.clean.dss.omd` (the Iowa 240-bus test feeder), stored as `feederName1` = `iowa240.clean.dss`.
- **AMI data:** `omf/static/testFiles/hostingExpansion/input_mackelroy.csv`. It holds 8,760 hourly rows for 194 loads. Their sum ranges from about 0.68 MW to 3.53 MW, with a mean of about 1.5 MW.
- **SCADA, DER pipeline and new interconnection files:** `input_ScadaData.csv`, `input_derPipelineData.csv` and `input_newInterconnData.csv` from the same folder. These are header-only placeholders, and the model does not read them.
- **PV system:** an 800 kWp-DC system at latitude 39.10, longitude -94.67 (the Kansas City area), using 2024 weather.
- **Optimal upgrades:** site `bus3131` with a target of 1.20 MW.

Click **Run Model**. The run needs internet access for the two NSRDB downloads. The upgrade planner can take several minutes.

### Inputs

![Input form](images/hostingExpansion_inputs.png)

This screenshot comes from an older version of the form. It does not show the **Optimal Upgrades Specifications** section, and the section it labels "PV Details" is now titled "PV Specifications". The Tilt value in the screenshot (39.1) is the latitude, which was written over the user's tilt by an earlier run (see Limitations).

**Initial Inputs**

| Input | Default | Units | Description |
|---|---|---|---|
| Circuit (`feederName1`) | `iowa240.clean.dss` | - | Circuit opened with the **Open Editor** button. Use **File > OpenDSS Conversion** in the editor to import an OpenDSS circuit. The model only uses it to add up the `kw` of any `pvsystem.` and `battery.` objects (see Methodology). |
| AMI Data Input File (`AmiDataFileName`) | `input_mackelroy.csv` | kW | Hourly load per meter or load. The columns are summed into the total load. See Input file formats. |
| SCADA Data Input File (`ScadaDataFileName`) | `input_ScadaData.csv` | - | Placeholder. The model does not read it. |
| DER Pipeline Input File (`derPipelineDataFileName`) | `input_derPipelineData.csv` | - | Placeholder. The model does not read it. |
| New Interconnection Input File (`newInterconnDataFileName`) | `input_newInterconnData.csv` | - | Placeholder. The model does not read it. |

**PV Specifications**

| Input | Default | Units | Description |
|---|---|---|---|
| year (`year`) | 2024 | year | Year of NSRDB weather to download. The form accepts 1998-1999, 2000-2004, 2010-2014 and 2020-2024. |
| Latitude (`latitude`) | 39.10 | degrees | Location of the PV system and the NSRDB weather point. |
| Longitude (`longitude`) | -94.67 | degrees | Location of the PV system and the NSRDB weather point. |
| System Capacity (kWp-DC) (`systemCapacity`) | 800 | kW DC | PV nameplate. Must be a positive whole number. |
| Azimuth (degrees) (`azimuth`) | 180.0 | degrees | Direction the array faces. 180 is due south. |
| Tilt (degrees) (`tilt`) | 45 | degrees | Panel tilt from horizontal, 0 to 90. Used for the "Solar Output" run only. |
| Losses (`losses`) | 15.5 | % | DC system losses. |

**Optimal Upgrades Specifications**

| Input | Default | Units | Description |
|---|---|---|---|
| Site ID (`siteID`) | `bus3131` | - | Site where new PV would connect. It must be one of the 240 site IDs in the frozen Iowa 240-bus data set. These are mostly bus names such as `bus1001`, `bus2002` or `bus3131`, and the match ignores case. |
| Target Hosting Capacity (MW) (`targetHCMW`) | 1.20 | MW | Hosting capacity the upgrades should reach at the site. Must be greater than 0. |

### Input file formats

**AMI Data Input File.** A CSV with a header row:

- The first column is a time index. The model ignores its values.
- Every other column is the load of one meter or load in kW. The model adds these columns in each row to get the total load.
- Use one row per hour, starting at the beginning of the year. The file should have no more than one year of rows (8,760). Load rows are matched by position to the solar rows, which start at January 1, 00:00 UTC.

The on-page tooltip describes a different, long format (busname, datetime, v, kW, kVAR). The code does not read that format.

Example from `omf/static/testFiles/hostingExpansion/input_mackelroy.csv` (first columns only):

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
- **Solar Output (W):** PVWatts AC output for the entered system, using the actual weather for the chosen year, plus the Storage Output value.
- **Max Solar Output (W)** (dashed green): PVWatts AC output using NSRDB clear-sky irradiance, with wind speed and air temperature set to 0 and tilt set equal to the latitude, plus the Storage Output value. This is an upper envelope for solar output.
- **DC Nameplate Capacity (W)** (dashed red): the System Capacity input as a flat line.
- **Storage Output (W)** (shaded green): a flat line equal to the summed `kw` of the `pvsystem.` and `battery.` objects in the circuit. The example circuit has none, so this trace is 0. The screenshots above come from a version without this trace.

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

The raw output files are listed below the outputs. They include `output_LoadvsPySAM.csv` (the chart data), `output_optiUpgrResults.json` (the full planner result), the two NSRDB downloads, and `circuit.dss`.

## Methodology

**Load vs. solar**

1. The model downloads two NSRDB GOES Aggregated v4 CSVs for the latitude, longitude and year: `output_aggregated_data.csv` (DNI, DHI, GHI, wind speed, air temperature) and `output_aggregated_clearsky_data.csv` (clear-sky DNI, DHI, GHI). The requests ask for UTC timestamps with no leap day.
2. PySAM PVWatts v8 runs on the actual weather. The system design uses the System Capacity, Azimuth, Tilt and Losses inputs. These settings are fixed in `omf/solvers/pysam/__init__.py` and are not inputs:
    - 1-axis tracking (`array_type` 2)
    - thin-film module (`module_type` 2)
    - 96% inverter efficiency
    - rotation limit of 45 degrees
3. A second PVWatts run uses the clear-sky irradiance with wind speed and temperature set to 0 and tilt set to the latitude. This gives the "Max Solar Output" curve.
4. Both solar series are cut to the number of rows in the AMI file. They are then placed next to the summed AMI load (kW × 1000) by row position.
5. The circuit is converted to OpenDSS objects. The `kw` attributes of any `pvsystem.` and `battery.` objects are added up to give the Storage Output line.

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
- **Circuit not used for upgrades.** The upgrade planner always uses the frozen Iowa 240-bus data set. The circuit loaded in the model has no effect on the upgrade results. The model writes `circuit.dss`, but nothing reads it.
- **Invalid Site ID or target stops the whole run.** A Site ID that is not in the frozen data set, or a target of 0, raises an error. The whole run then fails, and the load vs. solar chart is not produced either.
- **Partial plans are hidden.** When the target is not achieved, only the warning is shown. The partial plan and the fallback hosting capacity are saved only in `output_optiUpgrResults.json`.
- **File uploads do not reach the server.** The input form is not sent as `multipart/form-data`, so the browser sends only the file name. A file chosen with **Choose File** is not uploaded, and the run keeps using the default `input_mackelroy.csv` even though the displayed file name changes.
- **Placeholder files.** The SCADA, DER pipeline and new interconnection files are not used.
- **AMI format.** The AMI tooltip describes a long format (busname, datetime, v, kW, kVAR), but the code needs the wide hourly format described above.
- **Load and solar are matched by row, not by timestamp.** NSRDB timestamps are UTC. The AMI time column is ignored.
- **Tilt is overwritten after a run.** The clear-sky run sets `tilt` equal to the latitude, and this value is saved back to the model inputs. After one run, the Tilt field shows the latitude (for example 39.1). A decimal value fails the Tilt field's pattern, so you must enter a whole-number tilt again before you can rerun the model.
- **Southern-hemisphere sites fail.** Because the clear-sky run sets tilt equal to the latitude, a negative latitude gives a negative tilt, which the PVWatts setup rejects (tilt must be 0 to 90). The run then fails.
- **Tilt "-" does not work.** The Tilt tooltip says "-" uses the latitude. The form accepts "-", but the run then fails.
- **Year field.** The year field rejects 2005-2009 and 2015-2019, even though its tooltip says 1998-2024.
- **Storage Output trace.** This trace only counts `kw` attributes on `pvsystem.` and `battery.` objects. OpenDSS storage elements (`storage.`) and PV systems rated by `pmpp` or `kva` are not counted. The trace is also added to both solar curves.
- **Fixed PV settings.** The PV system is always modeled as a 1-axis tracker with thin-film modules and 96% inverter efficiency.

## Related Models

- [hostingCapacity](Models-~-hostingCapacity.md): computes hosting capacity for your own circuit and AMI data (AMI-based MoHCA and circuit-model methods). hostingExpansion adds upgrade planning, but only for the frozen Iowa 240-bus data set.
- [pvWatts](Models-~-pvWatts.md): uses the same PySAM PVWatts v8 and NSRDB weather pipeline to estimate PV output.
- [solarEngineering](Models-~-solarEngineering.md): runs detailed power-flow studies of solar on a feeder.
- [derInterconnection](Models-~-derInterconnection.md): runs a DER impact study (load flow, short circuit and effective grounding) with GridLAB-D for a single proposed DER.
