## Introduction

The weatherPull model downloads one weather variable for one location from a public data source. It shows the values on a chart and saves them as a one-column CSV file that you can use as input to other OMF models. For most sources it returns hourly values for one calendar year. The NDFD source instead returns the current National Weather Service forecast.

The model is for analysts who need an hourly weather series, such as temperature or solar irradiance, for load forecasting, solar or battery studies. The model calls each source's web service through `omf.solvers.weather`. The GHI/DHI/DNI Estimation sources also use a small TensorFlow neural network.

The available sources are:

| Source (page label) | Data | Location given by |
|---|---|---|
| ASOS | Airport weather observations (Automated Surface Observing System), from the Iowa Environmental Mesonet | ASOS station code |
| USCRN | NOAA U.S. Climate Reference Network hourly data | USCRN station |
| PirateWeather | Pirate Weather historical ("time machine") API | Latitude/longitude |
| NSRDB | National Solar Radiation Database, GOES aggregated v4, from the NLR (formerly NREL) developer API | Latitude/longitude |
| Typical Year (NSRDB TMY) | One column of the NSRDB GOES typical meteorological year (TMY) v4, from the NLR developer API. It replaces the retired 1991–2005 TMY3 station files; see Methodology | Latitude/longitude |
| GHI Measurement, DHI Estimation, DNI Estimation | Measured GHI from USCRN or DHI and DNI estimated from USCRN and Pirate Weather data | USCRN station |
| NDFD Data | National Digital Forecast Database forecast from the National Weather Service | Latitude/longitude |

## Walkthrough

### Running the example

1. On the OMF home page, choose `weatherPull` from the New Model menu and give the model a name.
2. The defaults pull hourly air temperature in °C (`tmpc`) for 2013 from ASOS station `LWD`. Copernicus download is off.
3. Click Run Model. The model needs internet access. ASOS, USCRN and GHI pulls make a single request. Pirate Weather and the DHI/DNI estimators make 366 or 367 requests to cover the UTC year, so they take much longer.

### Inputs

**Pirate Weather access.** PirateWeather, DHI Estimation and DNI Estimation require a [Pirate Weather API key](https://pirateweather.net/). Ask the server administrator to set `PIRATE_WEATHER_API_KEY` in the OMF service environment. GHI Measurement uses NOAA data directly and needs no Pirate Weather key.

**NSRDB typical-year access.** Typical Year (NSRDB TMY) requires an [NLR developer API key](https://developer.nlr.gov/signup/). Ask the server administrator to set `NSRDB_API_KEY` in the OMF service environment. Without it the run stops with a message before any request. The NSRDB source does not use this setting; it still uses the key built into `omf.solvers.pysam`. To check a configured key, run `python -m unittest discover -s tests -p live_weather_pull.py` from the repository root; it sends one typical-year request.

Under **Simulation Specs**, select a source to enable its inputs. Turning on Copernicus also enables Year, Latitude and Longitude, even when the primary source uses a station code or a live forecast.

| Input | Default | Used by | Description |
|---|---|---|---|
| Source (`source`) | `ASOS` | all | The data source; see the table above. The option values are `ASOS`, `USCRN`, `PirateWeather`, `NSRDB`, `tmy3` (shown as Typical Year (NSRDB TMY)), `easySolarGhi`, `easySolarDhi`, `easySolarDni` and `ndfd`. |
| Station - ASOS (`stationASOS`) | `LWD` | ASOS | A 3- or 4-character ASOS/METAR station code containing letters or digits, such as `8A0`. For US stations, leave off the leading `K` (for example, `LWD` rather than `KLWD`). For stations outside the US, keep the first letter. |
| Station - USCRN (`stationUSCRN`) | `KY_Versailles_3_NNW` (shown as "KY_Versailles") | USCRN | A dropdown of 156 USCRN stations. The dropdown shows a short name; the full station name is what is sent. |
| Year (`year`) | `2013` | historical sources, Typical Year and Copernicus | Four-digit calendar year. The DHI/DNI estimators need a year after 2008. For Typical Year it sets only the calendar the typical values are placed on; the values are not observations from that year. NDFD always uses the current forecast. If Copernicus is also on, Year controls the ERA5 download only. |
| Latitude (`LatInput`) | `39.828362` | PirateWeather, NSRDB, Typical Year, NDFD, Copernicus | Decimal degrees, north positive. |
| Longitude (`LonInput`) | `-98.579490` | PirateWeather, NSRDB, Typical Year, NDFD, Copernicus | Decimal degrees, east positive (US longitudes are negative). |
| Weather Parameter - ASOS (`weatherParameterASOS`) | `tmpc` | ASOS | The variable to pull; see the parameter lists below. |
| Weather Parameter - USCRN (`weatherParameterUSCRN`) | `SOLARAD` | USCRN | The variable to pull. |
| Weather Parameter - PirateWeather (`weatherParameterPirateWeather`) | blank, so the first option (`precipIntensity`) is shown | PirateWeather | The variable to pull. |
| Weather Parameter - NSRDB (`weatherParameterNSRDB`) | `Pressure` | NSRDB | The variable to pull. |
| Weather Parameter - Typical Year (`weatherParameterTmy3`) | `GHI` | Typical Year | The NSRDB typical-year column to pull; see the parameter list below. Saved studies that name a TMY3 column get the matching NSRDB column where one exists. |
| Station - GHI/DHI/DNI Estimation (`easySolarStation`) | `TX_Austin_33_NW` | GHI/DHI/DNI Estimation | The USCRN station whose measured solar radiation is used. For DHI and DNI the model reads station coordinates from the NOAA file for the selected year and looks up its time zone in a built-in table. |
| Weather Parameter - NDFD (`ndfdParam`) | blank, so the first option (`maxt`) is shown | NDFD | The NDFD forecast element. |

Under "Climate Data Store Copernicus Weather Pulling":

| Input | Default | Description |
|---|---|---|
| Pull Climate Data Store Copernicus Data (`pullCDSCoperData`) | `off` | When `on`, the run also downloads ERA5 hourly reanalysis data from the Copernicus Climate Data Store for the chosen year, in a box ±0.01° around the latitude and longitude. The data is saved in the model folder under `copernicusData/` as six zipped NetCDF files, two months each (`month-1-2-data.zip` to `month-11-12-data.zip`). It contains 10 m and 100 m wind components, 2 m temperature, surface pressure, surface solar radiation downwards, total-sky direct solar radiation at the surface, and forecast surface roughness. This data is not plotted or added to `weather.csv`. |

**ASOS parameters** (units are on the page labels):

- Temperature: `tmpc` (°C), `tmpf` (°F).
- Dew point: `dwpc` (°C), `dwpf` (°F).
- Humidity: `relh` (relative humidity, %).
- Wind: `drct` (wind direction), `sknt` (wind speed, knots), `sped` (wind speed, mph), `gust` (wind gust, knots), `gust_mph` (wind gust, mph).
- Pressure: `alti` (altimeter, inches), `mslp` (sea-level pressure, mb).
- Precipitation: `p01m` (1-hour precipitation, mm), `p01i` (1-hour precipitation, inches).
- Visibility: `vsby` (miles).
- Cloud heights in feet (`skyl1`, `skyl2`, `skyl3`).

The model accepts numeric measurements. Cloud coverage codes (`skyc1`–`skyc3`), weather codes (`presentwx`) and raw reports (`asos`) are unavailable.

**USCRN parameters:**

Solar radiation, surface temperature and humidity readings with a nonzero quality flag appear as missing. The export retains their hourly positions.

- Air temperature (°C): `T_CALC`, `T_HR_AVG`, `T_MAX`, `T_MIN`.
- Precipitation: `P_CALC` (mm).
- Global solar radiation (W/m²): `SOLARAD` (average), `SOLARAD_MAX`, `SOLARAD_MIN`.
- Infrared surface temperature (°C): `SUR_TEMP`, `SUR_TEMP_MAX`, `SUR_TEMP_MIN`.
- Relative humidity: `RH_HR_AVG` (%).
- Soil moisture at 5, 10, 20, 50 and 100 cm (m³/m³): `SOIL_MOISTURE_5` to `SOIL_MOISTURE_100`.
- Soil temperature at the same depths (°C): `SOIL_TEMP_5` to `SOIL_TEMP_100`.

**PirateWeather parameters** (requested in SI units):

- Precipitation: `precipIntensity` (mm/hour), `precipProbability`.
- Temperature: `temperature`, `apparentTemperature`, `dewPoint` (°C).
- Humidity and pressure: `humidity` (fraction), `pressure` (hPa).
- Wind: `windSpeed` and `windGust` (m/s), `windBearing` (degrees).
- Sky: `cloudCover` (fraction), `uvIndex`, `visibility` (km), `ozone` (Dobson units).

**NSRDB parameters:**

- Irradiance (W/m²): `GHI`, `DHI`, `DNI`, and the clear-sky values `Clearsky GHI`, `Clearsky DHI`, `Clearsky DNI`.
- Temperature and moisture: `Temperature` (°C), `Dew Point` (°C), `Relative Humidity` (%), `Precipitable Water` (cm).
- Wind: `Wind Speed` (m/s), `Wind Direction` (degrees).
- Other: `Pressure` (mbar), `Solar Zenith Angle` (degrees), `Cloud Type`, `Fill Flag`, and `Surface Albedo`.

**Typical Year parameters** (NSRDB GOES TMY v4 columns):

- Irradiance (W/m²): `GHI`, `DNI`, `DHI`, and the clear-sky values `Clearsky GHI`, `Clearsky DNI`, `Clearsky DHI`.
- Temperature and moisture: `Temperature` (°C), `Dew Point` (°C), `Relative Humidity` (%), `Precipitable Water` (cm).
- Wind: `Wind Speed` (m/s), `Wind Direction` (degrees).
- Other: `Pressure` (mbar), `Surface Albedo`, `Solar Zenith Angle` (degrees).

Saved studies that chose a column of the retired TMY3 files use the NSRDB column with the same quantity and unit: `GHI (W/m^2)`, `DNI (W/m^2)` and `DHI (W/m^2)` become `GHI`, `DNI` and `DHI`; `Dry-bulb (C)` becomes `Temperature`; `Dew-point (C)` becomes `Dew Point`; `RHum (%)` becomes `Relative Humidity`; `Presssure (mbar)` becomes `Pressure`; `Wspd (m/s)` and `Wdir (degrees)` become `Wind Speed` and `Wind Direction`; `Alb (unitless)` becomes `Surface Albedo`; and `Pwat (cm)` becomes `Precipitable Water`. The other TMY3 columns, such as extraterrestrial radiation, illuminance, sky cover, visibility, ceiling height and the source and uncertainty flags, have no NSRDB equivalent. The page marks such a study in red, and a run stops with a message naming the column.

**NDFD elements** include the following numeric forecasts in metric units.

- Temperature: `maxt`, `mint`, `temp`, `dew`, `appt`, `maxrh`, `minrh`.
- Precipitation and sky: `pop12`, `qpf`, `snow`, `iceaccum`, `sky`, `rh`.
- Wind: `wspd`, `wdir`, `wgust`.
- Severe-weather and tropical-cyclone probabilities.
- 8–14-day, 30-day and 90-day outlook probabilities.
- Real-time mesoscale analysis fields.

Text and categorical products (`wx`, `icons`, `wwa`, `critfireo`, `dryfireo`, `conhazo`) are unavailable.

### Outputs

**Output Download** saves `weather.csv` with one value per hour and no header, timestamps or units. ASOS, USCRN, Pirate Weather, NSRDB and Typical Year use 8,760 hours in an ordinary year and 8,784 in a leap year. A typical year has no February 29, so in a leap year those 24 hours are `-9999`. NDFD covers the forecast window only. Check the required length before using the file in another model.

**Data Pulled Plot** shows the dates of the hourly values. Drag across the chart to zoom. The status line gives the number of missing values and the actual number of samples returned. The chart shows gaps for missing values. The CSV uses `-9999` for missing ASOS, Pirate Weather, NSRDB, Typical Year and NDFD values. USCRN retains its own missing-value codes. Check for these codes before using the data in a model that expects a continuous series.

## Methodology

- **ASOS:**
  - The model requests every report for the station from 1 January of the chosen year to 1 January of the next year (UTC) from the [Iowa Environmental Mesonet](https://mesonet.agron.iastate.edu/request/download.phtml?network=MD_ASOS). If the Mesonet cannot be reached, or sends nothing for 60 seconds, the run stops with an error that says so.
  - The model keeps the last valid numeric report in each UTC hour and ignores reports outside the requested year. An hour with no valid report gets `-9999`. This preserves the positions of February 29 and December 31 in leap years.
- **USCRN:** the model downloads the station's hourly file from NOAA's [USCRN hourly dataset](https://www.ncei.noaa.gov/pub/data/uscrn/products/hourly02/). NOAA timestamps mark the end of each UTC hour. The export starts at midnight on January 1 and puts each reading at the start of its hour. Missing rows become `-9999`. The [README](https://www.ncei.noaa.gov/pub/data/uscrn/products/hourly02/README.txt) lists the missing-value codes for individual variables.
- **PirateWeather:**
  - The model requests the local dates covering the UTC year, with latitude and longitude rounded to 0.01°.
  - It uses the Unix timestamps to place observations in UTC hours. Missing hours appear as `-9999`.
  - Python callers can pass `api_key` to `pullPirateWeather` or `pirateWeatherForecast` to override the environment setting. A matching `pullPirateWeather` cache file can be read without a key. See the [Pirate Weather API documentation](https://docs.pirateweather.net/en/latest/API/) for variable definitions.
- **NSRDB:**
  - The model requests GOES aggregated v4 data at 60-minute intervals in UTC, including February 29 in leap years.
  - It extracts the selected numeric column. Saved requests for `Surface Albedo Pressure` use the corrected `Surface Albedo` column.
  - The service uses a built-in API key.
  - If the service cannot be reached, or sends nothing for 120 seconds, the run stops with a connection or timeout error.
- **Typical Year (NSRDB TMY):**
  - This source used to download the 1991–2005 TMY3 station files from rredc.nrel.gov. That host no longer answers (checked December 2026), and OMF removed the functions that read the files in 2025. The source keeps its saved value, `tmy3`, and now requests the [NSRDB GOES TMY v4](https://developer.nlr.gov/docs/solar/nsrdb/nsrdb-GOES-tmy-v4-0-0-download/) data set (`names=tmy`, the latest typical year NSRDB publishes) at 60-minute intervals in UTC for the latitude and longitude. NSRDB is gridded, so there is no station to look up; the service picks its own grid location for the point.
  - A typical meteorological year joins months chosen from different years, so its `Year` column is not a calendar. The model places each value by its month, day and hour (UTC) on the calendar of the selected Year. Typical years have no February 29.
  - The key comes from `NSRDB_API_KEY` at run time. Error messages never repeat it.
  - If the service cannot be reached, or sends nothing for 120 seconds, the run stops with "Unable to connect to the NSRDB service."
- **GHI/DHI/DNI Estimation:**
  1. GHI (global horizontal irradiance) is the USCRN `SOLARAD` series for the chosen station and year. GHI requests return this measurement directly. Only DHI and DNI estimates require the remaining steps.
  2. Hourly cloud cover and pressure for the station's location come from Pirate Weather, using the same UTC year. If cloud cover or pressure is missing or invalid during daylight with positive GHI, the DHI and DNI estimates are missing (`-9999`). Zero cloud cover is valid.
  3. The model matches cloud cover and pressure by UTC hour. It converts that instant to station time for the hour, minute and solar zenith calculation, including daylight saving changes.
  4. A neural network stored at `omf/static/data/weather/national-solar-model` predicts DHI (diffuse horizontal irradiance). Its inputs are GHI, cloud cover, hour, minute, solar zenith angle and pressure.
  5. DNI (direct normal irradiance) is calculated as (GHI − DHI) / cos(zenith).
  6. The model returns the requested DHI or DNI series.
- **NDFD:**
  - Each run requests the selected element from the NWS XML service over HTTPS. The request starts at run time and covers ten weeks. The service typically returns a shorter forecast.
  - The first hour starts at the first forecast time in UTC. A forecast can cross December 31. Each value applies until its specified end time, or until the next forecast starts if no end time is supplied. A final value without an end time occupies one hour.
  - A gap between periods or an explicit missing value in the forecast produces `-9999`. Zero and decimal values are valid. For example, forecasts of 2.5, 0 and 3 at three-hour intervals with no end times produce `2.5, 2.5, 2.5, 0, 0, 0, 3` across seven hourly rows.
- **Copernicus:** the model downloads ERA5 single-level reanalysis data with `cdsapi`. Configure the [CDS client](https://cds.climate.copernicus.eu/how-to-api) for the account running OMF. Use its private configuration file or the CDSAPI_URL and CDSAPI_KEY environment variables.

## Assumptions and Limitations

- **Network access.** The model needs internet access, and each run depends on the outside service being available. NOAA, the Iowa Environmental Mesonet, Pirate Weather, NLR and Copernicus can change or retire their services. Not every station, year or variable has data. If a pull fails or returns mostly missing values, try another parameter, a nearby station, another year or another source.
- **Shared API keys.**
  - Users of the same OMF instance share its configured Pirate Weather, NSRDB and Copernicus credentials.
  - Heavy use can hit the providers' rate limits. Pirate Weather and the DHI/DNI estimators make 365 or more requests per run.
- **One variable per run.** Each run pulls one variable for one location.
- **Typical Year is not TMY3.** It returns NSRDB satellite-derived typical-year values for a grid cell, not the 1991–2005 station data the TMY3 files held. Values are typical, not measurements from the selected year. Only the columns listed above are available.
- **GHI/DHI/DNI Estimation:**
  - Only DHI and DNI need the optional TensorFlow dependency (the `ml` extra), which a standard install does not include.
  - Missing GHI gives `-9999` for both estimates. At night the estimates are zero. During daylight DHI stays between zero and GHI. DNI remains sensitive to measurement error near sunrise and sunset.
- **Forecast data.** Check the reporting period for variables such as multi-hour precipitation. Repeated hourly entries for an accumulation describe the same forecast amount. Summing them would overstate precipitation.
- **Copernicus:**
  - It requires the `cdsapi` Python package, which is not installed by default.
  - Rerunning a model refreshes its six archives after all requests succeed. A failed download leaves earlier archives in place.
  - The downloaded data is not shown on the page.

## Related Models

- [forecastLoad](Models-~-forecastLoad.md): forecasts load from a CSV of hourly demand and temperature. weatherPull can supply the temperature column.
- [vbatDispatch](Models-~-vbatDispatch.md): takes an hourly temperature curve in °C as a CSV upload. A weatherPull temperature series such as ASOS `tmpc` or USCRN `T_HR_AVG` is a possible source.
- [pvWatts](Models-~-pvWatts.md): fetches NSRDB weather data internally through the same `omf.solvers.weather` NSRDB helper.
- [wildfireAnticipation](Models-~-wildfireAnticipation.md): pulls NDFD fire-weather forecasts through the same NDFD client. It is a hidden model.
