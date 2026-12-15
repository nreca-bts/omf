## Introduction

This model is experimental and is hidden from the OMF's New Model menu.

The wildfireAnticipation model answers the question: for a chosen forecast day, what fire-weather risk does the National Weather Service forecast for each of my areas of interest? You mark areas on a map of the United States (by drawing, typing coordinates or uploading GeoJSON). For each area the model reports two forecast risk categories from NOAA's National Digital Forecast Database (NDFD): fire weather from temperature, wind and relative humidity, and fire weather from dry thunderstorms. It also overlays the NOAA Storm Prediction Center (SPC) Fire Weather Outlook for the chosen day on the map, and reports for each area the highest SPC outlook category that overlaps it and how much of the area that category covers. It is meant for utilities watching short-term wildfire weather over a service territory, for example ahead of public-safety power shutoff decisions.

The model does not use a feeder or run a power-flow engine. It queries the NDFD XML web service through `omf.solvers.weather.getSubGridData`, downloads the SPC outlook as a KMZ file for the map and as GeoJSON for the area table, and uses shapely in Python and Leaflet in the browser.

## Walkthrough

### Running the example

The model has no built-in example areas. To try it:

1. Create the model. Because it is hidden, it is not offered in the New Model menu; a logged-in user can create it directly with a POST request to `/newModel/wildfireAnticipation/<name>`. The server rejects POST requests without the session's CSRF token; the simplest way to send one is to run `post_to_url('/newModel/wildfireAnticipation/<name>')` in the browser console on the OMF home page, which adds the token. The new model has no shapes and no saved forecast day.
2. Choose a forecast day, for example **Day 1 Fire Weather Outlook**.
3. On the map, use the draw toolbar to draw a polygon or rectangle over an area in the continental US, or type at least three coordinate pairs such as `(40.69,-74.04), (40.76,-73.99), (40.72,-73.95)` into the coordinate box and click **Add shape from text**.
4. Click **Run Model**. The model needs internet access to reach NOAA.

If you run the model with no shapes, it only downloads and displays the SPC outlook.

### Inputs

| Input | Default | Units | Description |
|---|---|---|---|
| Forecast day (`forecastTimeSelect`, options "Day 1 Fire Weather Outlook" to "Day 7 Fire Weather Outlook") | Day 1 (value `0`) | days ahead | Which day's forecast to read. Day 1 starts on the earliest UTC date in the area's NDFD fire-weather forecasts. Each following day advances one calendar day. The SPC overlay is the Day 1 outlook for Day 1, the Day 2 outlook for Day 2, and the combined Day 3-8 outlook for Days 3 to 7. |
| Enter coordinates (lat,lon pairs) for areas of interest manually (`manualCoordinateInput`) and the **Add shape from text** button | empty | decimal degrees | Text of the form `(lat,lon), (lat,lon), (lat,lon), ...`. Clicking the button turns three or more pairs into a polygon on the map and clears the box. Pressing Enter in the box does not submit the form. The text itself is not used by the calculation. |
| Draw areas of interest on the map (stored in the hidden field `geojsonInput`) | no shapes; map centered on the US | - | Draw polygons or rectangles with the Leaflet draw toolbar, and edit or delete them. Every shape on the map, however it was added, is saved as a GeoJSON FeatureCollection in `geojsonInput`, which is what the server processes. Each shape gets a unique ID, such as `shape-1`. |
| Upload control (file input at the top right of the map, tooltip "Upload GeoJSON file(s)") | none | - | Adds the features of one `.geojson` file to the map each time a file is chosen. If the file is not valid JSON, the page shows "Failed to parse the GeoJSON file." Format below. |
| Save control (floppy-disk button, tooltip "Save drawn features as GeoJSON") | - | - | Downloads all shapes on the map as `drawnItems.geojson`. |

The map's layer control (top left) switches the base map between Streets, Imagery (the default), Esri Landsat and Esri Sentinel, and toggles the **Drawn Features** overlay.

### Input file formats

The upload control accepts a GeoJSON file (`.geojson`): a FeatureCollection, a single Feature, or a geometry, with polygon geometries in longitude/latitude. The model keeps unique string or integer `shape_id` values in feature properties and assigns new IDs to unnamed shapes and duplicates. The Save control includes these IDs in the downloaded file. For example:

```json
{"type": "FeatureCollection", "features": [
  {"type": "Feature", "properties": {"shape_id": 101},
   "geometry": {"type": "Polygon", "coordinates": [[[-120.5, 38.5], [-120.0, 38.5], [-120.0, 39.0], [-120.5, 39.0], [-120.5, 38.5]]]}}
]}
```

The repository does not include an example GeoJSON file for this model.

### Outputs

1. **Fire Weather Outlook overlay.** After a run, the SPC Fire Weather Outlook for the chosen day is drawn on the input map and added to the layer control as "Fire Weather Outlook", so it can be turned on and off.
2. **Shape popups.** After a run, clicking a shape opens a popup with its Shape ID, "Risk From Temperature, Wind, and Relative Humidity" and "Risk From Dry Thunderstorms". Rerun the model after adding or editing a shape to see its forecast. Selecting a different day hides the previous outlook and risk values until you rerun the model or return to the original day.
3. **Shape and Risk Chart.** A table with one row per shape:
   - Shape ID.
   - Fire Risk: No Areas, Elevated Areas, Critical Areas, Extremely Critical Areas, or Unknown.
   - Thunderstorm Risk: No Areas, Isolated, Scattered, or Unknown.

   Each value is the highest category found anywhere in the area sampled for that shape. Unknown means NDFD returned no recognized category.
4. **SPC Fire Weather Outlook by Area.** Shown after a run with at least one shape. One paragraph per SPC hazard gives the outlook's issue and valid times and any note SPC published instead of areas (for example "No Areas" or "Predictability Too Low"), or a message if that outlook could not be downloaded or read. The table has one row per shape and, for each hazard (wind and relative humidity; dry thunderstorms):
   - Highest category: the label SPC gives the most severe category that overlaps the shape, such as "Elevated Fire Risk", "Critical Fire Risk" or "Isolated Dry Thunderstorm Risk", or None if no category overlaps it. "Unavailable" means that hazard's outlook could not be read.
   - Area in it: the percentage of the shape's area inside that category.
   - Area in any: the percentage of the shape's area inside any category.

   The same results are saved in `allOutputData.json` under `spc_outlook`: `sources` (the GeoJSON URL per hazard), `hazards` (label, `notes` and `times`, or `error`, per hazard) and `areas` (per shape ID and hazard: `category`, `code`, `rank`, `fraction` and `anyFraction`, with fractions from 0 to 1). Outputs saved before this table existed have no `spc_outlook` and show no table.
5. **Raw Input and Output Files.** Download links for the model's input and output data.

## Methodology

For each shape:

1. Compute the shape's bounding box, its center point, and half its height and width in decimal degrees.
2. Request an NDFD subgrid from `https://www.weather.gov/forecasts/xml/sample_products/browser_interface/ndfdXMLclient.php` with:
   - the center point;
   - the half-height and half-width as `distanceLat` and `distanceLon`;
   - `resolutionSquare` = 0.1;
   - product `time-series`, `Unit=m`, and the elements `critfireo` (fire weather from wind and relative humidity) and `dryfireo` (fire weather from dry thunderstorms);
   - a time window of 10 weeks.
3. Match each forecast to its grid point by location key. Keep grid points inside the polygon or on its boundary, excluding the interiors of holes. Match each hazard to its named time layout and rank observations whose starting UTC date matches the selected day. A gap in one series leaves that day missing. Series without a time layout use the Nth value for Day N. No Areas = 0, Elevated Areas = 1, Critical Areas = 2, Extremely Critical Areas = 3 for fire weather; No Areas = 0, Isolated = 1, Scattered = 2 for dry thunderstorms.
4. Report the highest recognized category for each hazard separately. A missing day or empty value at one point does not discard other points. Unknown means no point in that shape had a recognized value for that hazard and day.

If there is at least one shape, intersect the shapes with the SPC categorical fire weather outlook for the chosen day:

1. Download the non-layered GeoJSON outlook for each hazard from SPC's GIS products (listed at `https://www.spc.noaa.gov/gis/`), with a 30-second timeout:
   - Days 1 and 2: `https://www.spc.noaa.gov/products/fire_wx/dayNfw_windrh.nolyr.geojson` and `dayNfw_dryt.nolyr.geojson`.
   - Days 3 to 7: `https://www.spc.noaa.gov/products/exper/fire_wx/dayNfw_windrhcat.nolyr.geojson` and `dayNfw_drytcat.nolyr.geojson`.
2. Read each feature's `DN` (category rank: 5 Elevated, 8 Critical, 10 Extremely Critical for wind and relative humidity; 5 Isolated and 8 Scattered for dry thunderstorms), `LABEL` (short code) and `LABEL2` (category name). A feature with `DN` 0 has no area; its `LABEL` is reported as a note. Invalid outlook polygons are repaired with shapely's `make_valid`.
3. Split every edge of the shapes and outlook polygons into pieces of at most 0.1 degree, then project them onto a cylindrical equal-area plane (x = longitude, y = sine of latitude), so that ratios of planar areas equal ratios of areas on a sphere.
4. For each shape, intersect it with every category's polygons. Ignore intersections with no area (shapes that only touch a category's boundary). Report the highest-ranked category that remains, the share of the shape's area in that category, and the share in the union of all categories.

If a download fails, returns an HTTP error, or is not a readable outlook, that hazard's results are replaced by a message and the run continues.

Finally, download the SPC outlook KMZ for the chosen day from `https://www.spc.noaa.gov/products/fire_wx/` (`day1fireotlk.kmz`, `day2fireotlk.kmz` or `day38fireotlk.kmz`) and pass it to the browser for display.

## Assumptions and Limitations

- Requires internet access to the NOAA NDFD and SPC services on the server, and to unpkg.com and the Esri map services in the browser.
- Forecast only, for areas covered by NDFD (the continental US). No historical or long-term risk.
- A small or narrow shape may contain no grid points. The code passes the half-extents in decimal degrees as NDFD's `distanceLat` and `distanceLon`; it has not been confirmed that NDFD reads these values as degrees, so the area actually sampled may differ from the box.
- Days 3 to 7 all show the same SPC Day 3-8 outlook overlay, while the risk table reads the NDFD value for the specific day and the SPC area table reads SPC's separate outlook for that day.
- The SPC area table is a screening summary of a forecast, not a measure of fire risk to equipment. It uses the outlook that is current when the model runs; SPC numbers its days from each outlook's issue time, which can differ from the NDFD day used in the risk chart, so check the issue and valid times shown. Running the model again later can give different results as SPC updates its outlooks. Results are not refreshed when a shape is edited until the model is rerun.
- The Day 3 to 7 outlooks come from SPC's `exper` (experimental) folder. Their categories and labels differ from Days 1 and 2 (for example "Day 3 Critical Risk"); the table reports SPC's label as published.
- Area shares treat polygon edges as straight lines in longitude and latitude and the Earth as a sphere. This is a screening approximation, not a survey-grade area.
- Model Name is read-only on this model's page.
- The NDFD request has no timeout. The separate SPC downloads each have a 30-second request timeout. If the overlay is unavailable, runs with shapes still report the NDFD values and a warning. If the SPC GeoJSON outlook is unavailable, the area table shows a message and "Unavailable". An overlay-only run requires the SPC KMZ download to succeed.
- No feeder or asset data is used or shown.

## Related Models

- [weatherPull](Models-~-weatherPull.md): pulls weather series, including the same NDFD fire-weather elements, for a location.
- [resilientCommunity](Models-~-resilientCommunity.md): ranks vulnerable areas and equipment using FEMA National Risk Index data, which includes annual wildfire frequency.
- [evRange](Models-~-evRange.md): another hidden Leaflet map model with the same Esri base maps, showing public EV charging stations.
