## Introduction

The weatherPull model downloads one weather variable for one location from a public data source. It shows the values on a chart and saves them as a one-column CSV file that you can use as input to other OMF models. For most sources it returns hourly values for one calendar year. The NDFD source instead returns the current National Weather Service forecast.

The model is for analysts who need an hourly weather series, such as temperature or solar irradiance, for load forecasting, solar or battery studies. There is no solver. The model calls each source's web service through the helper functions in `omf/weather.py`. The GHI/DHI/DNI Estimation sources also use a small TensorFlow neural network.

The available sources are:

| Source (page label) | Data | Location given by |
|---|---|---|
| ASOS | Airport weather observations (Automated Surface Observing System), from the Iowa Environmental Mesonet | ASOS station code |
| USCRN | NOAA U.S. Climate Reference Network hourly data | USCRN station |
| PirateWeather | Pirate Weather historical ("time machine") API | Latitude/longitude |
| NSRDB | National Solar Radiation Database, GOES aggregated v4, from the NLR (formerly NREL) developer API | Latitude/longitude |
| tmy3 | Typical meteorological year data. **Does not work**; see Limitations | Latitude/longitude |
| GHI Estimation, DHI Estimation, DNI Estimation | Solar irradiance components estimated from USCRN and Pirate Weather data | USCRN station |
| NDFD Data | National Digital Forecast Database forecast from the National Weather Service | Latitude/longitude |

## Walkthrough

### Running the example

1. On the OMF home page, choose `weatherPull` from the New Model menu and give the model a name.
2. The defaults pull hourly air temperature in °C (`tmpc`) for 2013 from ASOS station `LWD`. Copernicus download is off.
3. Click Run Model. The model needs internet access. ASOS and USCRN pulls make a single request. Pirate Weather and the GHI/DHI/DNI estimators make one web request per day of the year (365 or 366 requests), so they take much longer.

### Inputs

The inputs are under "Simulation Specs". When you change Source, the page enables only the fields that source uses and greys out the rest. Greyed-out fields are not sent with the run.

| Input | Default | Used by | Description |
|---|---|---|---|
| Source (`source`) | `ASOS` | all | The data source; see the table above. The option values are `ASOS`, `USCRN`, `PirateWeather`, `NSRDB`, `tmy3`, `easySolarGhi`, `easySolarDhi`, `easySolarDni` and `ndfd`. |
| Station - ASOS (`stationASOS`) | `LWD` | ASOS | A 3- or 4-letter ASOS/METAR station code. For US stations, leave off the leading `K` (for example, `LWD` rather than `KLWD`). For stations outside the US, keep the first letter. |
| Station - USCRN (`stationUSCRN`) | `KY_Versailles_3_NNW` (shown as "KY_Versailles") | USCRN | A dropdown of 156 USCRN stations. The dropdown shows a short name; the full station name is what is sent. |
| Year (`year`) | `2013` | all except NDFD | A four-digit calendar year. The tooltip notes that tmy3 needs 2005 or earlier and the GHI/DHI/DNI estimators need a year after 2008. The field is disabled when NDFD is selected. |
| Latitude (`LatInput`) | `39.828362` | PirateWeather, NSRDB, tmy3, NDFD, Copernicus | Decimal degrees, north positive. |
| Longitude (`LonInput`) | `-98.579490` | PirateWeather, NSRDB, tmy3, NDFD, Copernicus | Decimal degrees, east positive (US longitudes are negative). |
| Weather Parameter - ASOS (`weatherParameterASOS`) | `tmpc` | ASOS | The variable to pull; see the parameter lists below. |
| Weather Parameter - USCRN (`weatherParameterUSCRN`) | `SOLARAD` | USCRN | The variable to pull. |
| Weather Parameter - PirateWeather (`weatherParameterPirateWeather`) | blank, so the first option (`precipIntensity`) is shown | PirateWeather | The variable to pull. |
| Weather Parameter - NSRDB (`weatherParameterNSRDB`) | `Pressure` | NSRDB | The variable to pull. |
| Weather Parameter - Tmy3 (`weatherParameterTmy3`) | `TBD`, so the first option is shown | tmy3 | 66 TMY3 columns. This source does not work. |
| Station - GHI/DHI/DNI Estimation (`easySolarStation`) | `TX_Austin_33_NW` | GHI/DHI/DNI Estimation | The USCRN station whose measured solar radiation is used. The model looks up the station's latitude, longitude and time zone from a built-in table. |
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
- Clouds: `skyc1`, `skyc2`, `skyc3` (cloud coverage codes), `skyl1`, `skyl2`, `skyl3` (cloud height, ft).
- Other: `presentwx` (weather codes), `asos` (raw ASOS report).

**USCRN parameters:**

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
- Humidity and pressure: `humidity`, `pressure` (hPa).
- Wind: `windSpeed`, `windGust`, `windBearing` (degrees).
- Sky: `cloudCover`, `uvIndex`, `visibility` (km), `ozone` (Dobson units).

**NSRDB parameters:**

- Irradiance (W/m²): `GHI`, `DHI`, `DNI`, and the clear-sky values `Clearsky GHI`, `Clearsky DHI`, `Clearsky DNI`.
- Temperature and moisture: `Temperature` (°C), `Dew Point` (°C), `Relative Humidity` (%), `Precipitable Water` (cm).
- Wind: `Wind Speed` (m/s), `Wind Direction` (degrees).
- Other: `Pressure` (mbar), `Solar Zenith Angle` (degrees), `Cloud Type`, `Fill Flag`, and Surface Albedo (does not work; see Limitations).

**NDFD elements:** the dropdown offers 55 NDFD element codes. They include:

- Temperature: `maxt`, `mint`, `temp`, `dew`, `appt`, `maxrh`, `minrh`.
- Precipitation and sky: `pop12`, `qpf`, `snow`, `iceaccum`, `sky`, `rh`.
- Wind: `wspd`, `wdir`, `wgust`.
- Fire weather, severe-weather and tropical-cyclone probabilities.
- 8–14-day, 30-day and 90-day outlook probabilities.
- Real-time mesoscale analysis fields.
- Text and code products: `wx`, `icons`, `wwa`.

The model requests metric units.

### Outputs

**Download Output Data:**

- *Output Download* is a link to `weather.csv`. The file has one value per line and nothing else: no header, timestamps or units. For a year of hourly data it has 8,760 lines, or 8,784 in a leap year where the source supports it. Missing values are written as the source reports them: `-9999` for ASOS and USCRN, an empty line for Pirate Weather.
- A status line follows the link: "Your search for [year] [station] is completed. There were N out of 8760, missing or corrupt values found in this set". N is the number of values equal to -9999, -99999, -999 or -99. If N is 0, the line says no errors were found. The station name appears only for ASOS and USCRN; for Pirate Weather it reads "Dark Sky Entry". For the other sources (NSRDB, the GHI/DHI/DNI estimators and NDFD) the page script stops with an error before writing the line, so no status line is shown.

**Data Pulled Plot:** a zoomable line chart of the downloaded values, one point per hour. Drag across the chart to zoom in on part of the series. The chart has no y-axis units. Missing-value codes such as -9999 are plotted as real values and appear as deep downward spikes.

## Methodology

- **ASOS:**
  - The model requests every report for the station from 1 January of the chosen year to 1 January of the next year (UTC) from the [Iowa Environmental Mesonet](https://mesonet.agron.iastate.edu/request/download.phtml?network=MD_ASOS).
  - Each report is placed in the hour slot in which it falls. If an hour has several reports, the last one is kept.
  - Hours without a report, or with a missing (`M`) value, are set to -9999. The series always has 8,760 values.
- **USCRN:** the model downloads the station's hourly file for the year from NOAA's [USCRN hourly dataset](https://www1.ncdc.noaa.gov/pub/data/uscrn/products/hourly02/) and returns the selected column. The [README](https://www1.ncdc.noaa.gov/pub/data/uscrn/products/hourly02/README.txt) describes the columns. Missing values are -9999.
- **PirateWeather:**
  - The model makes one request per day of the year to the Pirate Weather historical API, with latitude and longitude rounded to 0.01°.
  - It returns the selected variable for every hour.
  - The service uses a built-in API key. See the [Pirate Weather API documentation](https://docs.pirateweather.net/en/latest/API/) for variable definitions.
- **NSRDB:**
  - The model downloads the full GOES aggregated v4 file for the point and year, with timestamps in UTC and the leap day removed.
  - It returns the selected column as numbers.
  - The service uses a built-in API key.
- **GHI/DHI/DNI Estimation:**
  1. GHI (global horizontal irradiance) is the USCRN `SOLARAD` series for the chosen station and year.
  2. Hourly cloud cover and pressure for the station's location come from Pirate Weather, one request per day. Hours with no Pirate Weather data use 0.
  3. The model computes the solar zenith angle for each hour with NOAA's declination and equation-of-time approximation, in the station's time zone.
  4. A neural network stored at `omf/static/Neural_Net_National` predicts DHI (diffuse horizontal irradiance). Its inputs are GHI, cloud cover, hour, minute, solar zenith angle and pressure.
  5. DNI (direct normal irradiance) is calculated as (GHI − DHI) / cos(zenith).
  6. The model returns the GHI, DHI or DNI series, depending on the source chosen.
- **NDFD:**
  - The model requests the selected element from the NWS NDFD XML service, in metric units, for a period of 10 weeks. The start and end of that period are set when `omf/weather.py` is first loaded by the server process, not at each run (see Limitations). The forecast actually returned is typically about a week long.
  - The values are placed on an hourly grid for the current calendar year, starting 1 January at 00:00 (8,761 slots).
  - Hours between the first and last forecast value that have no value take the previous forecast value. All other hours are 0.
  - Each value is converted with Python `int()`, so only whole-number values can be used.
- **Copernicus:** when switched on, the model writes a Climate Data Store API key to `~/.cdsapirc` and downloads ERA5 single-level reanalysis data with the `cdsapi` package.

## Assumptions and Limitations

- **Network access.** The model needs internet access, and each run depends on the outside service being available. NOAA, the Iowa Environmental Mesonet, Pirate Weather, NLR and Copernicus can change or retire their services. Not every station, year or variable has data. If a pull fails or returns mostly missing values, try another parameter, a nearby station, another year or another source.
- **Shared API keys.**
  - The Pirate Weather, NSRDB and Copernicus API keys are built into the code and shared by every user of the OMF instance.
  - Heavy use can hit the providers' rate limits. Pirate Weather and the estimators make 365 or more requests per run.
- **One variable per run.** Each run pulls one variable for one location.
- **ASOS:**
  - ASOS data is stored in 8,760 hourly slots, so a leap year fails when it reaches the last day of the year.
  - The non-numeric parameters (`skyc1`–`skyc3`, `presentwx` and `asos`) cannot be converted to numbers, and the run fails.
- **tmy3 does not work.** Selecting it raises an error, because the helper functions it calls are missing from `omf/weather.py`.
- **NSRDB:**
  - The "Surface Albedo" option sends a column name the NSRDB file does not contain (`Surface Albedo Pressure`), and the run fails.
  - The model asks for a 60-minute interval, but the NSRDB helper in `omf/weather.py` does not pass it on to the API, so the API's default time step is used and the series may not be exactly 8,760 hourly values.
- **PirateWeather:** the page labels wind speed and wind gust as kph. The model requests SI units, in which Pirate Weather reports wind in m/s. The page labels humidity and cloud cover as percentages.
- **GHI/DHI/DNI Estimation:**
  - These sources need the optional TensorFlow dependency (the `ml` extra), which a standard install does not include.
  - DNI is not clipped, so values at hours when the sun is low or below the horizon can be unrealistic.
- **NDFD:**
  - The forecast always goes into the current calendar year, starting today. Most of the year is zero.
  - Non-numeric elements such as `wx`, `icons` and `wwa` cannot be converted, and the run fails. The same happens when an element's values are reported with a decimal point, or when the forecast contains a missing (nil) value.
  - The request period is fixed when the server process first loads `omf/weather.py`, typically at server start. On a server that has been running for a long time, the period can lie mostly or entirely in the past, and the forecast returned can be short or empty.
  - The request uses plain HTTP.
- **Year field after NDFD.** Choosing NDFD disables the Year field, and nothing on the page enables it again.
  - If you choose NDFD and then switch to another source without reloading the page, the run fails because no year is sent. Reload the page before running.
  - NDFD cannot be combined with Copernicus, because Copernicus needs the year.
  - After a run with NDFD, the saved inputs have no year. When you reopen the model the Year field is empty and disabled, and the Run Model button reports it as an error in red, whatever source you choose. Create a new weatherPull model instead.
- **Disabled fields are blank after a run.** Fields that were greyed out for a run are not saved. When you reopen the model they are empty. Empty Latitude, Longitude or Station - ASOS fields fail the page's input check even while greyed out, and the run does not start ("Please fix inputs in red"). For example, after an ASOS run, choose PirateWeather or NSRDB to enable Latitude and Longitude, fill them in, then switch back to your source. After a run with any source other than ASOS, do the same for Station - ASOS.
- **Copernicus:**
  - It requires the `cdsapi` Python package, which is not installed by default.
  - It overwrites the server user's `~/.cdsapirc` file.
  - It creates `copernicusData/` in the model folder, and a second Copernicus run of the same model fails because that folder already exists.
  - The downloaded data is not shown on the page.
  - Copernicus uses the Latitude and Longitude fields. With a source that does not use them (ASOS, USCRN or the estimators), those fields are enabled only when you change the Copernicus dropdown to On. If the dropdown already shows On when the page opens, the fields are still greyed out and are not sent, and the run fails. Switch the dropdown to Off and back to On before you run.
- **Display issues.**
  - The chart's time axis starts on 1 January 1970, not on the chosen year. Read positions along the axis as hours from the start of the series.
  - The status line always says "out of 8760", whatever the series length.
  - The list of raw input and output files is not shown on the results page.
- The model has no fixed example data file and no automated check of the downloaded values.

## Related Models

- [forecastLoad](Models-~-forecastLoad.md): forecasts load from a CSV of hourly demand and temperature. weatherPull can supply the temperature column.
- [vbatDispatch](Models-~-vbatDispatch.md): takes an hourly temperature curve in °C as a CSV upload. A weatherPull temperature series such as ASOS `tmpc` or USCRN `T_HR_AVG` is a possible source.
- [pvWatts](Models-~-pvWatts.md): fetches NSRDB weather data internally through the same `omf/weather.py` NSRDB helper.
- [wildfireAnticipation](Models-~-wildfireAnticipation.md): pulls NDFD fire-weather forecasts through the same NDFD client. It is a hidden model.
