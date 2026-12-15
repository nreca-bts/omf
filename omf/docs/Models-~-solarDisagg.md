## Introduction

This model is experimental and is hidden from the OMF's New Model menu.

The solarDisagg model estimates how much of each home's metered net load is behind-the-meter (rooftop) solar generation and how much is the home's underlying consumption. It is intended for utility analysts who have interval net-load data for a group of homes with solar but no separate solar metering.

It uses Contextually Supervised Source Separation (CSSS), implemented in `omf/solvers/CSSS` (class `SolarDisagg_IndvHome`), which solves a convex optimization with the `cvxpy` library. The solar part of each home's load is modeled as a scaled copy of an uploaded solar proxy signal. The combined underlying load of the homes is modeled as a piecewise-linear function of outdoor temperature, which the model downloads from the Iowa Environmental Mesonet ASOS archive for a chosen weather station.

The model needs the optional `cvxpy` package, which is not installed with the OMF. Its automated test uses a stored weather download instead of the live one. See [Assumptions and Limitations](#assumptions-and-limitations).

## Walkthrough

### Running the example

Because the model is hidden, it does not appear in the New Model menu. A model of type `solarDisagg` can still be created by a logged-in user through the same `/newModel/solarDisagg/<model name>` request the menu sends for other models, or from Python with `omf.models.solarDisagg.new(<model folder>)`.

The default inputs use example files from `omf/static/examples/solar-disaggregation/`:

- `meter-loads-90-days.csv`: 90 days of 15-minute net load for three homes (House 1, House 2, House 3).
- `solar-proxy-90-days.csv`: a matching 15-minute solar proxy signal.
- `house-solar-weather-coordinates.csv`: map locations for three houses, a solar proxy site and an ASOS station.

The start date is 2017-01-01 and the weather station is CHO (Charlottesville, Virginia). The example locations in `house-solar-weather-coordinates.csv` are in Arizona, so they do not correspond to the CHO station; they only affect the map. Click **Run Model** to run it.

### Inputs

All inputs are in the **Model Parameters** section.

| Input | Default | Units | Description |
|---|---|---|---|
| Aggregate Net Loads (.csv file) (stored as `input_meter.csv`, named in `meterDataFileName`; name shown in `meterFileName`) | `meter-loads-90-days.csv` | as in the file (charts label W) | Net load of each home at 15-minute intervals. See the file formats below. |
| Solar Load (.csv file) (stored as `input_solar.csv`, named in `solarDataFileName`; name shown in `solarFileName`) | `solar-proxy-90-days.csv` | as in the file | Solar proxy signal: a time series whose shape follows local solar production, for example a nearby metered PV system. It is used as the regressor for every home's solar. |
| LatLon Coordinates Dynamic (.csv file) (stored as `input_latLon.csv`, named in `latLonDataFileName`; name shown in `latLonFileName`) | `house-solar-weather-coordinates.csv` | decimal degrees | Points to show on the Meter Locations map. Not used in the calculation. |
| Start Date (`year`) | 2017-01-01 | YYYY-MM-DD | First day of the uploaded data. The model always analyzes the 90 days starting at this date. |
| ASOS Weather Station (`asosStation`) | CHO | station ID | Station whose air temperature is downloaded. The drop-down lists stations from `omf/static/data/weather/asos-stations.csv` as State-County-Station Name-Station Id, for example VA-Albemarle-CHARLOTTESVILLE-CHO. Choose the station closest to the homes. |

### Input file formats

All three files are plain CSV with comma separators and numeric values unquoted.

**Aggregate Net Loads.** The first row holds one unique name per home. Leave no names blank and avoid the reserved names `all` and `AggregateLoad`. Each later row is one 15-minute interval, with one numeric column per home. The file must cover exactly 90 days from the Start Date, which is 8,640 data rows. Positive values are consumption; solar export appears as negative net load. The example file is `omf/static/examples/solar-disaggregation/meter-loads-90-days.csv`:

```
House 1,House 2,House 3
1.0995656071333615,1.2253711046489797,0.6018451837953251
1.120041451063444,0.9460255206317314,0.6612510448168073
0.8161412010933814,0.9879801250847373,1.1376411837588576
```

**Solar Load.** A single numeric column with no header row and the same number of rows as the net-load data (8,640). The example file is `omf/static/examples/solar-disaggregation/solar-proxy-90-days.csv`. It is 0.0 at night and rises during daylight; rows 23 to 29 are:

```
0.0
0.0
0.0
1.0869565217391304
2.1739130434782608
3.260869565217391
4.3478260869565215
```

**LatLon Coordinates Dynamic.** No header row. Each row is `name,latitude,longitude`. On the map, names containing "Solar" are drawn yellow, names containing "ASOS" orange, and all others grey. The names do not need to match the meter names. The example file is `omf/static/examples/solar-disaggregation/house-solar-weather-coordinates.csv`:

```
House 0,33.7295124574421,-111.992924991775
House 1,33.567381390112,-111.328466843594
House 2,34.295139710244,-111.524570907451
Solar Proxy 1,33.9,-111.42
ASOS Station,34,-111.33
```

### Outputs

**Solar Disaggregation Results.** A column of Plotly charts:

1. Temperature: the ASOS air temperature readings (orange markers, "Real weather data") and the values interpolated to 15-minute intervals (red line, "Interpolated weather"), in degrees Fahrenheit.
2. Solar Proxy: the uploaded solar proxy signal.
3. One chart per home, with three series. Values are in the units of the uploaded data (the model labels them Watts).
   - "Measured Net Load" (green): the uploaded net load.
   - "Estimated Consumption" (blue): the estimated underlying consumption, equal to net load minus estimated solar.
   - "Estimated Solar (negative)" (gold): the estimated solar contribution. Adding it to estimated consumption gives the measured net load.

**Meter Locations.** An OpenStreetMap map with clustered circle markers for each row of the LatLon file. Hover over a marker to see its name.

**Raw Input and Output Files.** Links to the uploaded CSVs (`input_meter.csv`, `input_solar.csv` and `input_latLon.csv`), the downloaded weather file (`weather.csv`), `allInputData.json` and `allOutputData.json`.

## Methodology

1. **Read inputs.** The net-load file becomes a matrix with one column per home. The solar proxy becomes a single column.
2. **Weather.** The model requests the `tmpf` (air temperature, degrees F) field for the selected station from `https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py`. The request covers the Start Date through Start Date + 90 days, in UTC. Missing readings ("M") are dropped. The remaining readings are merged with a 15-minute UTC time index, gaps are filled by linear interpolation in both directions, and only the 15-minute points are kept.
3. **Load regressors.** Temperature is split into 20 degree F bins, from the bin containing the minimum temperature through the bin containing the maximum. Each 15-minute interval gets one column per bin. A full bin contributes 20, the bin holding the current temperature contributes the remainder, and higher bins contribute 0. A fitted intercept represents baseline consumption. The bin coefficients describe how load changes with temperature.
4. **CSSS optimization.** The aggregate signal is the sum of all homes' net loads. The model defines one solar source per home and one aggregate load source. Each solar source is modeled as the solar proxy times a fitted coefficient. The aggregate load source is modeled as the temperature regressors times fitted coefficients. The optimization minimizes the sum of squared errors between each source and its model, with equal weights, subject to:
   - the sources add up exactly to the aggregate net load at every interval;
   - each home's solar is at most 0 (generation is negative) and at most that home's net load;
   - the aggregate load is at least 0.
5. **Results.** Each home's estimated solar is the solved solar source. Its estimated consumption is its net load minus that solar.

## Assumptions and Limitations

- **Needs `cvxpy`.** The CSSS solver needs `cvxpy`, which is not installed with the OMF. With `pip install cvxpy` the model runs. Without it, the model's automated test prints that it was skipped.
- **Automated test.** The test runs the example offline. In place of the live download it reads `omf/static/examples/weather/asos-cho-2017-temperature.csv`, an earlier download of station CHO's 2017 readings, in tenths of a degree F where the service now gives whole degrees. It checks that each home has a chart and that each home's estimated solar meets the solver's limits: at most 0 and at most its net load. It also checks that each chart shows estimated consumption as net load minus estimated solar, which is how the model computes it. It does not test the live download or how accurate the split is.
- **Solar at night.** The estimated solar is not forced to 0 when the solar proxy is 0. In the example, the proxy is 0 in 4,500 of the 8,640 intervals, and in those intervals each home's estimated solar has a median of about -3.7. The solar estimates take up load variation that the temperature-only load model leaves out. Houses 1 and 2, whose net load never drops below 0, get more estimated solar at night (mean about -2.7) than in daylight (mean about -1.1).
- The analysis window is fixed at 90 days from the Start Date, at 15-minute resolution (8,640 rows). Uploaded net-load or solar files of any other length cause an error.
- Weather is always downloaded live from the Iowa Environmental Mesonet. An internet connection is required, and the ASOS archive may have gaps for some stations and dates.
- The map uses Leaflet and marker-cluster libraries from unpkg.com and cdnjs.cloudflare.com and OpenStreetMap tiles, so it also needs internet access.
- All homes share one solar proxy shape. Each home's solar is that shape scaled by a single coefficient, so differences in orientation or shading between homes are not captured.
- Only the aggregate load of all homes is modeled from temperature, not each home's load. Time of day is not used as a regressor.
- The model reports no estimated PV size and no accuracy metrics.
- The **Help?** link on the model page opens the documentation for the separate disaggregation (NILM) model instead of this page, because the docs server redirects `/docs/Models-~-solarDisagg` to `Models-~-disaggregation`.

## Related Models

- [disaggregation](Models-~-disaggregation.md): appliance-level disaggregation of a home's load (NILM), a different problem and method.
- [weatherPull](Models-~-weatherPull.md): downloads ASOS and other weather data, including from the same Iowa Environmental Mesonet source.
- [pvWatts](Models-~-pvWatts.md): simulates PV production from weather, which can be used to build a solar proxy signal.
