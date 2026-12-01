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
| System Size (kWp-DC) (`systemSize`) | 10 | kW-DC | DC nameplate rating of the PV array. Must be a whole number (see Limitations). |
| Inverter Size (kW-AC) (`inverterSize`) | 8 | kW-AC | Only sets the "Inverter Nameplate" line on the output chart; 0 draws that line at the system size. It is not used in the calculation (see Limitations). |

**Advanced Options**

| Input | Default | Units | Description |
|---|---|---|---|
| Tracking Mode (`trackingMode`) | 1 Axis Tracking (value 2) | - | Mounting or tracking type. Options: Fixed Open Rack, Fixed Roof Rack, 1 Axis Tracking, 1 Axis Back Tracking, 2 Axis Tracking. Two of these options do not run what their labels say (see Limitations). |
| Azimuth (degrees) (`azimuth`) | 180 | degrees | Direction the array faces, 0 to 360. 180 is due south. |
| Tracker Rotation Limit (degrees) (`rotlim`) | 45 | degrees | Maximum rotation of a tracker from horizontal. Only affects tracking arrays. Allowed range 0 to 360. |
| Tilt (degrees) (`tilt`) | 45 | degrees | Angle between the panels and the ground, whole numbers 0 to 90. For a 1-axis tracker this is the tilt of the tracker axis. |
| Inverter Efficiency (%) (`inverterEfficiency`) | 97.5 | % | Nominal DC-to-AC conversion efficiency. The run fails unless the value is greater than 90 and at most 99.5. |

**Simulation Specifications**

| Input | Default | Units | Description |
|---|---|---|---|
| Simulation Start Date (YYYY-MM-DD) (`simStartDate`) | 2013-04-01 | date | First day of the results window, starting at 00:00 UTC. The month and day select where in the typical year the window starts. The year only labels the timestamps; it does not select historical weather. |
| Simulation Length (`simLength`) | 100 | hours or days | Number of time steps to show. |
| Length Units (`simLengthUnits`) | Hours | - | Hours or Days. Sets the step size of the results. |

### Outputs

Results appear below the inputs after the run finishes. Charts can be zoomed by dragging across the time axis.

- **Location line.** "Showing data for longitude and latitude ..." gives the coordinates of the NSRDB grid point whose weather was used. This can differ slightly from the entered location.
- **Hourly Solar Generation.** A red line of AC power output (W-AC) for each time step, with two dashed orange reference lines: "Panels Nameplate" (System Size x 1000 W) and "Inverter Nameplate" (Inverter Size x 1000 W, or the system size if Inverter Size is 0). In Days mode each point is the sum of the hourly values for that day (Wh per day), although the axis still reads W-AC.

![pvWatts power output chart](images/pvWatts_SystemOutput.png)

*An older screenshot of this chart, when the section was titled "System Output". The chart itself still has the same layout.*

- **Irradiance.** Plane of array irradiance (total sunlight reaching the tilted or tracking panels), beam normal irradiance (direct sunlight on a surface facing the sun) and diffuse irradiance (sunlight scattered by the sky), all in W/m^2.
- **Other Climate Variables.** Ambient (air) temperature, cell (module) temperature and wind speed (m/s). The temperatures are labeled (F) but are in degrees Celsius (see Limitations). Cell temperature matters because module efficiency drops as cells heat up.
- **Raw Input and Output Files.** Links to the files in the model folder, including `allInputData.json`, `allOutputData.json`, `output_tmy_data.csv` (the downloaded NSRDB weather file) and `solar_resource.json` (the weather data as passed to PySAM).

## Methodology

1. **Weather download.** The model requests the NSRDB GOES TMY v4.0.0 file for the entered latitude and longitude, with the attributes DNI, DHI, GHI, wind speed and air temperature, in UTC and without leap days. The file is saved as `output_tmy_data.csv`. A TMY is a composite of typical months drawn from many years, so it represents typical conditions, not any actual year.
2. **Relabel the year.** Every row of the TMY is given the year from Simulation Start Date, so the weather becomes 8,760 hourly records in that year.
3. **PVWatts run.** PySAM Pvwattsv8 runs for the full year with these system settings:
   - from the form: array type (Tracking Mode value), azimuth, tilt, tracker rotation limit, inverter efficiency and system capacity;
   - fixed by the OMF: DC system losses 15.53% and module type 2 (thin film);
   - PySAM defaults: DC-to-AC ratio 1.1 (so AC output is limited to about System Size / 1.1) and ground coverage ratio 0.3;
   - site elevation and time zone are taken from the NSRDB file header.
4. **Window and aggregation.** NSRDB timestamps fall on the half hour, so the model selects results from the start date at 00:30 through the start plus the simulation length, then sums them into hourly or daily bins. All times are UTC, so a day in Days mode runs from 00:00 to 24:00 UTC, not local midnight to midnight. Each output series (AC power, irradiance, temperature, wind) is aggregated the same way.

## Assumptions and Limitations

- **Typical-year weather.** Results use TMY weather relabeled to the entered year. They do not reproduce the weather of a specific historical date. The Start Date tooltip ("1998-2024 accepted") refers only to the label year.
- **Internet required.** Each run downloads weather from the NLR developer API. If the API is unreachable or rejects the request, the run fails with an error.
- **Window limited to one calendar year.** A window that runs past December 31 is cut off at the end of the year. The TMY has no February 29, so in a leap year every variable shows zero for all of February 29.
- **Tracking Mode labels.** "1 Axis Back Tracking" submits the same value as "1 Axis Tracking" and runs a 1-axis tracker without backtracking. "2 Axis Tracking" submits value 3, which PVWatts runs as a 1-axis tracker with backtracking. True 2-axis tracking cannot be selected. After a run with "2 Axis Tracking", the form shows "1 Axis Back Tracking" as the saved choice.
- **Inverter Size is not used in the calculation.** PVWatts limits AC output using its own DC-to-AC ratio of 1.1. With the defaults (10 kW-DC, 8 kW-AC), the AC power curve can rise above the "Inverter Nameplate" line.
- **Fixed losses and module type.** DC losses (15.53%) and module type (thin film) cannot be changed from the form.
- **Temperature units.** Ambient and cell temperatures are labeled (F) but the values are PVWatts outputs in degrees Celsius.
- **Days mode sums every variable.** In Days mode, power becomes daily energy in Wh while the axis still says W-AC, and the nameplate lines are no longer comparable. Irradiance, temperature and wind speed are also summed over the day, so they are about 24 times their hourly values.
- **Whole-number system size.** The form accepts a decimal System Size such as 7.5, but the run fails because the value is converted to an integer.
- **Tilt.** Only whole-number tilts from 0 to 90 work. The tooltip says "-" uses the latitude of the zip code, but there is no zip code input and entering "-" makes the run fail.
- **Output range.** The window is selected inclusively, so the charts can show one more step than the Simulation Length. In Days mode that extra day holds only a single hour of data.
- **UTC time axis.** Weather is requested in UTC and the charts are drawn in UTC. For the default site near Kansas City, the daily output peak falls around 18:00 on the time axis, not at local noon.
- **No summary values.** The model does not report annual energy, capacity factor or specific yield, and it has no data download apart from the raw files.

## Related Models

- [solarFinancial](Models-~-solarFinancial.md): runs the same PVWatts generation step and adds an owner cash flow with ROI, NPV and IRR.
- [solarConsumer](Models-~-solarConsumer.md): uses the same NSRDB and PVWatts generation step to compare a household's lifetime electricity cost with no solar against buying a rooftop system, a PPA/lease or a community-solar subscription.
- [solarCashflow](Models-~-solarCashflow.md): uses the same generation step to show how member-owned rooftop solar changes a distribution co-op's power purchases, revenue and member bills.
- [solarSunda](Models-~-solarSunda.md): uses the same generation step for a utility-scale co-op plant, with a bottom-up cost build and levelized cost of energy under several financing structures.
- [hostingExpansion](Models-~-hostingExpansion.md): uses the same PySAM PVWatts wrapper, with historical NSRDB weather, to build PV profiles for hosting capacity studies.
- [weatherPull](Models-~-weatherPull.md): downloads a year of hourly weather data from several sources, including NSRDB, without running a PV simulation.
- [microgridDesign](Models-~-microgridDesign.md): finds the lowest life-cycle-cost mix of PV, wind, storage and fossil generation for a site, estimating PV production internally.
