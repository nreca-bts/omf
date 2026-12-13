## Introduction

The pvWatts model estimates the AC power output of a single photovoltaic (PV) array at a given latitude and longitude, and shows the irradiance and weather data behind that estimate. It is a quick way for engineers and planners to see how a PV system of a given size, orientation and tracking type is likely to perform over a period of hours or days in a typical year.

The model runs NLR's PVWatts version 8 through the PySAM library (`PySAM.Pvwattsv8`, wrapped in `omf/solvers/pysam`). Weather comes from the NSRDB GOES typical meteorological year (TMY) v4.0.0 data set, which the model downloads from the NLR developer API (developer.nlr.gov) for the entered location every time it runs. An internet connection is required. More information on PVWatts is available at [pvwatts.nlr.gov](https://pvwatts.nlr.gov/).

## Walkthrough

### Running the example

Choose **pvWatts** from the New Model menu on the OMF home page and give the model a name. The default inputs describe a 10 kW-DC array at latitude 39.10, longitude -94.67 (near Kansas City) on a 1-axis tracker facing south (azimuth 180), with an 8 kW-AC inverter. The default simulation covers 100 hours starting on April 1. No input files are needed. Click **Run Model**; the model's runtime estimate is about 30 seconds, much of it spent downloading the weather data.

### Inputs

**System Specifications**

| Input | Default | Units | Description |
|---|---|---|---|
| Latitude (`latitude`) | 39.10 | decimal degrees | Site latitude; positive is north. Used to download weather and to position the array. |
| Longitude (`longitude`) | -94.67 | decimal degrees | Site longitude; negative is west. |
| System Size (kWp-DC) (`systemSize`) | 10 | kW-DC | Positive DC nameplate rating of the PV array. Fractional kW are allowed. |
| Inverter Size (kW-AC) (`inverterSize`) | 8 | kW-AC | Total AC capacity of the inverters. Enter 0 to use the same kW rating as the panels. |

**Advanced Options**

| Input | Default | Units | Description |
|---|---|---|---|
| Tracking Mode (`trackingMode`) | 1 Axis Tracking (value 2) | - | Fixed Open Rack (0), Fixed Roof Rack (1), 1 Axis Tracking (2), 1 Axis Back Tracking (3) or 2 Axis Tracking (4). |
| Azimuth (degrees) (`azimuth`) | 180 | degrees | Direction the array faces, 0 to 360. 180 is due south. |
| Tracker Rotation Limit (degrees) (`rotlim`) | 45 | degrees | Maximum rotation of a tracker from horizontal. PVWatts accepts 0 to 90 degrees for this setting, even on fixed arrays. |
| Tilt (degrees) (`tilt`) | 45 | degrees | Panel or tracker axis tilt from horizontal, 0 to 90 degrees. Enter `-` to use the absolute value of the site latitude. |
| Inverter Efficiency (%) (`inverterEfficiency`) | 97.5 | % | Nominal DC-to-AC conversion efficiency, 90 to 99.5 percent inclusive. |

**Simulation Specifications**

| Input | Default | Units | Description |
|---|---|---|---|
| Simulation Start Date (YYYY-MM-DD) (`simStartDate`) | 2013-04-01 | date | First day of the results window, starting at 00:00 UTC. The month and day select where in the typical year the window starts. The year only labels the timestamps; it does not select historical weather. |
| Simulation Length (`simLength`) | 100 | hours or days | Positive whole number of time steps to show. |
| Length Units (`simLengthUnits`) | Hours | - | Hours or Days. Sets the step size of the results. |

### Outputs

Results appear below the inputs after the run finishes. Charts can be zoomed by dragging across the time axis.

- **Location line.** "Showing data for longitude and latitude ..." gives the coordinates of the NSRDB grid point whose weather was used. This can differ slightly from the entered location.
- **Solar Generation.** The red line shows average AC power in watts over each selected hour or day. The dashed lines mark the panel and inverter ratings. Multiply a daily value by 24 hours to get energy in Wh.

![pvWatts power output chart](images/pvWatts_SystemOutput.png)

*An older screenshot of this chart, when the section was titled "System Output". The chart itself still has the same layout.*

- **Irradiance.** Plane of array irradiance (total sunlight reaching the tilted or tracking panels), global horizontal radiation, beam normal irradiance (direct sunlight on a surface facing the sun) and diffuse irradiance (sunlight scattered by the sky), all in W/m^2.
- **Other Climate Variables.** Ambient and cell temperatures in °F and wind speed in m/s. Cell temperature matters because module efficiency drops as cells heat up.
- **Raw Input and Output Files.** Links to the files in the model folder, including `allInputData.json`, `allOutputData.json`, `output_tmy_data.csv` (the downloaded NSRDB weather file) and `solar_resource.json` (the weather data as passed to PySAM).

## Methodology

1. **Weather download.** The model requests the NSRDB GOES TMY v4.0.0 file for the entered latitude and longitude, with the attributes DNI, DHI, GHI, wind speed and air temperature, in UTC and without leap days. The file is saved as `output_tmy_data.csv`. A TMY is a composite of typical months drawn from many years, so it represents typical conditions, not any actual year.
2. **Relabel the year.** Every row of the TMY is given the year from Simulation Start Date, so the weather becomes 8,760 hourly records in that year.
3. **PVWatts run.** PVWatts calculates AC power for all 8,760 hours using the specified tracking mode, azimuth, tilt, rotation limit, inverter efficiency and panel capacity. The ratio of panel kW to inverter kW sets the DC-to-AC ratio. The default 10 kW array and 8 kW inverter give a ratio of 1.25. The model uses 15.53% DC losses, thin-film modules, a ground coverage ratio of 0.3 and the elevation and time zone from the weather file.
4. **Window and aggregation.** A 00:30 UTC hourly weather observation represents the hour starting at 00:00 UTC. The model rejects gaps, duplicate samples, invalid clock fields and missing weather readings. The shared PVWatts reader also rejects negative irradiance or wind speed and temperatures below absolute zero, which can indicate missing-data codes. If the file has multiple regular samples per hour, the model averages them after PVWatts calculates AC power. The model returns exactly the requested number of steps. Days mode averages the 24 hourly values of each variable, including AC power, irradiance, temperature and wind speed.

## Assumptions and Limitations

- **Typical-year weather.** Results use TMY weather relabeled to the entered year. Past December 31 the weather repeats from January 1. The typical year has no leap day, so February 29 uses February 28 data.
- **Internet required.** Each run downloads weather from the NLR developer API. If the API is unreachable or rejects the request, the run fails with an error.
- **Saved models.** Earlier versions used the same code for 1 Axis Tracking and 1 Axis Back Tracking, and saved 2 Axis Tracking as code 3. Check the tracking selection before rerunning an older study. Rerun the model to update inverter limits, temperature units and daily averages.
- **Fixed losses and module type.** The form fixes DC losses at 15.53% and module type at thin film.
- **UTC time axis.** Weather is requested in UTC and the charts are drawn in UTC. For the default site near Kansas City, the daily output peak falls around 18:00 on the time axis, not at local noon.
- **No summary values.** The model does not report annual energy, capacity factor or specific yield, and it has no data download apart from the raw files.

## Related Models

- [solarFinancial](Models-~-solarFinancial.md): runs the same PVWatts generation step and adds an owner cash flow with ROI, NPV and IRR, or, for a utility-scale co-op plant, a bottom-up cost build and levelized cost of energy under several financing structures.
- [solarConsumer](Models-~-solarConsumer.md): uses the same NSRDB and PVWatts generation step to compare a household's lifetime electricity cost with no solar against buying a rooftop system, a PPA/lease or a community-solar subscription.
- [solarCashflow](Models-~-solarCashflow.md): uses the same generation step to show how member-owned rooftop solar changes a distribution co-op's power purchases, revenue and member bills.
- [hostingExpansion](Models-~-hostingExpansion.md): uses the same PySAM PVWatts wrapper, with historical NSRDB weather, to build PV profiles for hosting capacity studies.
- [weatherPull](Models-~-weatherPull.md): downloads a year of hourly weather data from several sources, including NSRDB, without running a PV simulation.
- [microgridDesign](Models-~-microgridDesign.md): finds the lowest life-cycle-cost mix of PV, wind, storage and fossil generation for a site, estimating PV production internally.
