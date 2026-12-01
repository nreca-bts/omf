## Introduction

This model is experimental and is hidden from the OMF's New Model menu.

The wildfireAnticipation model answers the question: for a chosen forecast day, what fire-weather risk does the National Weather Service forecast for each of my areas of interest? You mark areas on a map of the United States (by drawing, typing coordinates or uploading GeoJSON). For each area the model reports two forecast risk categories from NOAA's National Digital Forecast Database (NDFD): fire weather from temperature, wind and relative humidity, and fire weather from dry thunderstorms. It also overlays the NOAA Storm Prediction Center (SPC) Fire Weather Outlook for the chosen day on the map. It is meant for utilities watching short-term wildfire weather over a service territory, for example ahead of public-safety power shutoff decisions.

The model does not use a feeder or run a power-flow engine. It queries the NDFD XML web service through `omf.weather.getSubGridData`, downloads the SPC outlook as a KMZ file, and uses shapely in Python and Leaflet in the browser.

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
| Forecast day select (`forecastTimeSelect`; no on-page label, options "Day 1 Fire Weather Outlook" to "Day 7 Fire Weather Outlook") | Day 1 (value `0`) | days ahead | Which day's forecast to read. Day N reads the Nth daily NDFD value. The SPC overlay is the Day 1 outlook for Day 1, the Day 2 outlook for Day 2, and the combined Day 3-8 outlook for Days 3 to 7. |
| Enter coordinates (lat,lon pairs) for areas of interest manually (`manualCoordinateInput`) and the **Add shape from text** button | empty | decimal degrees | Text of the form `(lat,lon), (lat,lon), (lat,lon), ...`. Clicking the button turns three or more pairs into a polygon on the map and clears the box. Pressing Enter in the box does not submit the form. The text itself is not used by the calculation. |
| Draw areas of interest on the map (stored in the hidden field `geojsonInput`) | no shapes; map centered on the US | - | Draw polygons or rectangles with the Leaflet draw toolbar, and edit or delete them. Every shape on the map, however it was added, is saved as a GeoJSON FeatureCollection in `geojsonInput`, which is what the server processes. Each drawn or typed shape gets a numeric Shape ID. |
| Upload control (file input at the top right of the map, tooltip "Upload GeoJSON file(s)") | none | - | Adds the features of one `.geojson` file to the map each time a file is chosen. If the file is not valid JSON, the page shows "Failed to parse the GeoJSON file." Format below. |
| Save control (floppy-disk button, tooltip "Save drawn features as GeoJSON") | - | - | Downloads all shapes on the map as `drawnItems.geojson`. |

The map's layer control (top left) switches the base map between Streets, Imagery (the default), Esri Landsat and Esri Sentinel, and toggles the **Drawn Features** overlay.

### Input file formats

The upload control accepts a GeoJSON file (`.geojson`): a FeatureCollection, a single Feature, or a geometry, with polygon geometries in longitude/latitude. To get results for an uploaded shape, give each feature a unique `shape_id` in its `properties`. A file saved with the Save control already has these. For example:

```json
{"type": "FeatureCollection", "features": [
  {"type": "Feature", "properties": {"shape_id": 101},
   "geometry": {"type": "Polygon", "coordinates": [[[-120.5, 38.5], [-120.0, 38.5], [-120.0, 39.0], [-120.5, 39.0], [-120.5, 38.5]]]}}
]}
```

The repository does not include an example GeoJSON file for this model.

### Outputs

1. **Fire Weather Outlook overlay.** After a run, the SPC Fire Weather Outlook for the chosen day is drawn on the input map and added to the layer control as "Fire Weather Outlook", so it can be turned on and off.
2. **Shape popups.** After a run, clicking a shape opens a popup with its Shape ID, "Risk From Temperature, Wind, and Relative Humidity" and "Risk From Dry Thunderstorms". Shapes without a result show "Not available".
3. **Shape and Risk Chart.** A table with one row per shape:
   - Shape ID.
   - Fire Risk: No Areas, Elevated Areas, Critical Areas, Extremely Critical Areas, or Unknown.
   - Thunderstorm Risk: No Areas, Isolated, Scattered, or Unknown.

   Each value is the highest category found anywhere in the area sampled for that shape. Unknown means NDFD returned no recognized category.
4. **Raw Input and Output Files.** Download links for the model's input and output data.

## Methodology

For each shape:

1. Compute the shape's bounding box, its center point, and half its height and width in decimal degrees.
2. Request an NDFD subgrid from `http://www.weather.gov/forecasts/xml/sample_products/browser_interface/ndfdXMLclient.php` with:
   - the center point;
   - the half-height and half-width as `distanceLat` and `distanceLon`;
   - `resolutionSquare` = 0.1;
   - product `time-series`, `Unit=m`, and the elements `critfireo` (fire weather from wind and relative humidity) and `dryfireo` (fire weather from dry thunderstorms);
   - a time window of 10 weeks.
3. For every grid point returned, read the selected day's value of each element and rank it: No Areas = 0, Elevated Areas = 1, Critical Areas = 2, Extremely Critical Areas = 3 for fire weather; No Areas = 0, Isolated = 1, Scattered = 2 for dry thunderstorms.
4. Report the name of the highest rank found, or Unknown if none was recognized.

Then download the SPC outlook KMZ for the chosen day from `https://www.spc.noaa.gov/products/fire_wx/` (`day1fireotlk.kmz`, `day2fireotlk.kmz` or `day38fireotlk.kmz`) and pass it to the browser for display.

## Assumptions and Limitations

- Requires internet access to the NOAA NDFD and SPC services on the server, and to unpkg.com and the Esri map services in the browser.
- Forecast only, for areas covered by NDFD (the continental US). No historical or long-term risk.
- Each shape is reduced to its bounding box. Grid points inside the box but outside the shape count toward the result. The code passes the half-extents in decimal degrees as NDFD's `distanceLat` and `distanceLon`; it has not been confirmed that NDFD reads these values as degrees, so the area actually sampled may differ from the box.
- Days 3 to 7 all show the same SPC Day 3-8 outlook overlay, while the risk table reads the NDFD value for the specific day.
- If NDFD returns fewer daily values than the selected day, the run fails with an IndexError.
- A response with a single grid point or a single fire-weather element (for example, a very small shape) may make the run fail, because the code expects lists.
- Shape IDs are Leaflet's internal object numbers, which restart each time the page is loaded. A shape drawn or typed after reopening the model can therefore get the same Shape ID as a saved shape; shapes that share an ID share one row and one result.
- Uploaded features without a `shape_id` property all share one result, shown as a single row with Shape ID `null`, and get no popup.
- The NDFD request window starts when the OMF server process loaded the weather module, not at run time. On a server that has been running for a long time, the window can be out of date and return no forecast values.
- Model Name is read-only on this model's page.
- Requests have no timeout and the SPC download's HTTP status is not checked.
- No feeder or asset data is used or shown.

## Related Models

- [weatherPull](Models-~-weatherPull.md): pulls weather series, including the same NDFD fire-weather elements, for a location.
- [resilientCommunity](Models-~-resilientCommunity.md): ranks vulnerable areas and equipment using FEMA National Risk Index data, which includes annual wildfire frequency.
- [evRange](Models-~-evRange.md): another hidden Leaflet map model with the same Esri base maps, showing public EV charging stations.
- [resilientDist](Models-~-resilientDist.md): models weather hazard damage to a feeder and plans hardening investments.
