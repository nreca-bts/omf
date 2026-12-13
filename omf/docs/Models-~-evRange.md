## Introduction

This model is experimental and is hidden from the OMF's New Model menu.

The evRange model answers the question: which parts of the United States lie within a given straight-line distance of a public electric vehicle charging station? It maps public EV charging stations from the U.S. Department of Energy's Alternative Fuel Stations data and shades the area within the chosen radius of any station. It is meant as a quick visual of charging coverage, for example when discussing where charging gaps are.

The calculation is plain Python geometry: pyproj computes a geodesic range ring on the WGS84 ellipsoid around each charging location. Shapely merges the rings within each region. The map is drawn in the browser with Leaflet, the Leaflet.markercluster plugin and an Esri street basemap. There is no feeder or grid model.

## Walkthrough

### Running the example

Because the model is hidden, it is not offered in the New Model menu. A logged-in user can create it directly with a POST request to `/newModel/evRange/<name>`. The server rejects POST requests without the session's CSRF token; the simplest way to send one is to run `post_to_url('/newModel/evRange/<name>')` in the browser console on the OMF home page, which adds the token. The new model has a radius of 100 miles and uses the station list stored with the OMF in `omf/static/data/transportation/ev-charging-stations.json` (78,399 public electric stations, last updated in the repository on 2025-04-14). Click **Run Model** to build the map. No internet connection is needed for the calculation unless a refresh is requested, but the map page itself needs one (see Limitations).

### Inputs

| Input | Default | Units | Description |
|---|---|---|---|
| EV Range Radius (miles) (`initialRangeMiles`) | 100 | miles | Straight-line radius drawn around every station. Enter a nonnegative number. Fractions of a mile are allowed. One value applies to all stations. A radius of 0 produces no coverage area. |
| Refresh Cached Results (`refreshCachedResults`) | unchecked | - | Download public stations from the Alternative Fuel Stations API. If the download fails, the model uses the last valid stored list. If only the save fails, the map uses the new download for this run and the stored list stays unchanged. |

There are no file uploads.

### Outputs

**EV Range Map.** An 800-pixel-tall interactive map, initially centred on the contiguous United States at zoom level 4, with a scale bar.

- Fuel Stations: one marker per distinct location, grouped into clusters that count locations when zoomed out. Clusters split into individual markers at zoom level 12 and closer. Clicking a marker shows the name, street address, city and state of every station at that location.
- Coverage Polygon: the area within the chosen radius of at least one station, shaded green at 20% opacity with a green outline. There is one shape for the contiguous US and, where stations exist, one each for Alaska, Hawaii and Puerto Rico.
- A layer control in the top-right corner turns the Fuel Stations and Coverage Polygon layers on and off.

The raw output files hold the same data: the station list (`fuel_stations`), the coverage area as GeoJSON (`coverage_polygon`), the radius used (`initial_range_miles`) and a status message about the station data (`cache_message`). The page shows this status above the map along with the station count and range.

## Methodology

1. **Station data.** Without a refresh, the model reads `omf/static/data/transportation/ev-charging-stations.json`. With a refresh, it calls `https://developer.nlr.gov/api/alt-fuel-stations/v1.json` with `access=public`, `fuel_type=ELEC` and all networks, charging levels and connector types, keeps only the station name, latitude, longitude, street address, city and state, and saves the result over the stored file.
2. **Regions.** Stations are split by state into the contiguous US (all states other than AK, HI and PR), Alaska, Hawaii and Puerto Rico.
3. **Range rings.** Convert the radius to metres by multiplying by 1,609.344. Compute 64 points at equally spaced bearings on the WGS84 ellipsoid around each distinct location. Split any ring that crosses the antimeridian at 180° longitude.
4. **Union.** Merge the rings in each region and return the resulting shapes as a GeoJSON FeatureCollection. Stations with invalid or missing coordinates are excluded from both the markers and the polygons. Co-located stations share one scrollable popup. The station count above the map includes every station.

## Assumptions and Limitations

- Coverage is a straight-line circle around each station, not driving distance or vehicle range along roads.
- All public electric stations are treated alike. Charger level (Level 2 or DC fast), connector type, network, number of ports and access hours are not considered, and none of these fields are kept.
- One radius applies to all stations. Lines between the 64 vertices approximate the circle. Ranges reaching a geographic pole are unsupported.
- The stored station list dates from 2025-04-14 unless refreshed. A successful refresh updates the shared file for every user of that installation. Station requests have a 30-second timeout. An empty or invalid response, including a result count that differs from the reported total, leaves the existing cache intact.
- If no usable stations are available, the model reports a data error. Select **Refresh Cached Results** to retry the download.
- The map page loads Leaflet, Leaflet.markercluster and esri-leaflet from unpkg.com and uses Esri basemap tiles, so viewing the results needs internet access.
- Each run buffers and merges about 78,000 points, which can take a noticeable time, and drawing that many markers can make the browser slow.

## Related Models

- [evInterconnection](Models-~-evInterconnection.md): simulates fleet EV charging at one site and its effect on the site load, bills and feeder.
