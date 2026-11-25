## Introduction

This model is experimental and is hidden from the OMF's New Model menu.

The evRange model answers the question: which parts of the United States lie within a given straight-line distance of a public electric vehicle charging station? It maps public EV charging stations from the U.S. Department of Energy's Alternative Fuel Stations data and shades the area within the chosen radius of any station. It is meant as a quick visual of charging coverage, for example when discussing where charging gaps are.

The calculation is plain Python geometry: each station is buffered by the radius with shapely in a projected coordinate system (pyproj), and the buffers are merged into one coverage area per region. The map is drawn in the browser with Leaflet, the Leaflet.markercluster plugin and an Esri street basemap. There is no feeder or grid model.

## Walkthrough

### Running the example

Because the model is hidden, it is not offered in the New Model menu. A logged-in user can create it directly with a POST request to `/newModel/evRange/<name>`. The server rejects POST requests without the session's CSRF token; the simplest way to send one is to run `post_to_url('/newModel/evRange/<name>')` in the browser console on the OMF home page, which adds the token. The new model has a radius of 100 miles and uses the station list stored with the OMF in `omf/static/ev_fueling_stations.json` (78,399 public electric stations, last updated in the repository on 2025-04-14). Click **Run Model** to build the map. No internet connection is needed for the calculation unless a refresh is requested, but the map page itself needs one (see Limitations).

### Inputs

| Input | Default | Units | Description |
|---|---|---|---|
| EV Range Radius (miles) (`initialRangeMiles`) | 100 | miles | Straight-line radius drawn around every station. Must be a whole number, 0 or more (the browser rejects decimals in this field). One value applies to all stations. A radius of 0 produces no coverage area. |
| Refresh Cached Results (`refreshCachedResults`) | unchecked | - | When checked, the run downloads the current list of public electric stations from the Alternative Fuel Stations API and overwrites the stored station file before mapping. If the download or the save fails, the stored file is used instead; if the stored file is also missing, the run stops with an error. |

There are no file uploads.

### Outputs

**EV Range Map.** An 800-pixel-tall interactive map, initially centred on the contiguous United States at zoom level 4, with a scale bar.

- Fuel Stations: one marker per station, grouped into numbered clusters when zoomed out. Clusters split into individual markers at zoom level 12 and closer. Clicking a marker shows the station name, street address, city and state.
- Coverage Polygon: the area within the chosen radius of at least one station, shaded green at 20% opacity with a green outline. There is one shape for the contiguous US and, where stations exist, one each for Alaska, Hawaii and Puerto Rico.
- A layer control in the top-right corner turns the Fuel Stations and Coverage Polygon layers on and off.

The raw output files hold the same data: the station list (`fuel_stations`), the coverage area as GeoJSON (`coverage_polygon`), the radius used (`initial_range_miles`) and a status message about the station data (`cache_message`). The status message is not shown on the map page.

## Methodology

1. **Station data.** Without a refresh, the model reads `omf/static/ev_fueling_stations.json`. With a refresh, it calls `https://developer.nlr.gov/api/alt-fuel-stations/v1.json` with `access=public`, `fuel_type=ELEC` and all networks, charging levels and connector types, keeps only the station name, latitude, longitude, street address, city and state, and saves the result over the stored file.
2. **Regions.** Stations are split by state into the contiguous US (all states other than AK, HI and PR), Alaska, Hawaii and Puerto Rico.
3. **Buffers.** The radius is converted to metres (miles x 1609.34). Each station point is projected, buffered by that distance, and projected back to latitude and longitude. The contiguous US uses an Albers Equal Area projection (standard parallels 29.5 and 45.5 degrees N, origin 37.5 degrees N, 96 degrees W). Alaska, Hawaii and Puerto Rico use Web Mercator (EPSG:3857).
4. **Union.** The buffers in each region are merged into one shape, and the shapes are returned as a GeoJSON FeatureCollection.

## Assumptions and Limitations

- Coverage is a straight-line circle around each station, not driving distance or vehicle range along roads.
- All public electric stations are treated alike. Charger level (Level 2 or DC fast), connector type, network, number of ports and access hours are not considered, and none of these fields are kept.
- The radius is a single value for all stations, although the model's tooltip describes an editable radius at each location.
- Buffers for Alaska, Hawaii and Puerto Rico are computed in Web Mercator, which stretches distances away from the equator. The shaded circles have a ground radius of about cos(latitude) times the stated radius: about 48% at 61 degrees N (Alaska), and about 93% to 95% in Hawaii and Puerto Rico.
- The stored station list dates from 2025-04-14 unless a refresh has been run. A refresh overwrites the shared file in the OMF installation, so it changes the data for every user on that server, and it fails if that folder is read-only. The API call has no timeout.
- Whether the data came from the stored file, a refresh, or a failed refresh is reported only in `cache_message` in the raw output, not on the map. If the stored file is missing and no refresh was requested, the run still finishes and the map is shown with no stations and no coverage.
- The map page loads Leaflet, Leaflet.markercluster and esri-leaflet from unpkg.com and uses Esri basemap tiles, so viewing the results needs internet access.
- Each run buffers and merges about 78,000 points, which can take a noticeable time, and drawing that many markers can make the browser slow.

## Related Models

- [evInterconnection](Models-~-evInterconnection.md): simulates fleet EV charging at one site and its effect on the site load, bills and feeder.
