### Overview

This model estimates equipment cost and checks whether each fiber segment and RF collector can carry all smart meters transmitting simultaneously.

### Walkthrough:

##### Defining the inputs:

![](images/commsBandwidthInputs.png)

**Feeder** (Open Editor button; default `Olin Barre LatLon`, which has 198 triplex meters and 12 closed switches): select a feeder to generate a communications map on top of. See here for information on selecting a feeder and [using the grid editing tool](Other-~-gridEdit.md).

The feeder must be a GridLAB-D-style circuit with:

* latitude and longitude on its nodes,
* a substation marked `bustype SWING` or `SWING_PQ` (the first designated source if several exist),
* `meter` or `triplex_meter` objects, and
* at least one closed switch, connected to the substation.

Numbered GridLAB-D equipment such as `meter:42` and references to those objects are supported. The model uses initial device states. A banked switch, recloser or sectionalizer opens when a majority of its phases start open. An individually operated device remains connected while any installed phase is closed. The analysis excludes devices marked open and fuses with every installed phase blown. Each collector needs a path to the substation. The analysis uses circuit connectivity and runs no power flow.

The model generates a communications network as follows:
Fiber is created between the substation and switches, following the grid (the path with the fewest circuit connections from the substation to each collector).

An RF collector is created at each closed switch, at the endpoint closer to the substation by circuit hops. The stored direction of a line or switch does not affect radial feeder routes. Only one collector is placed at any one location.

Each meter and triplex_meter sends data to the closest RF collector by ground distance on the WGS84 ellipsoid. Equipment without coordinates inherits its parent's location when available. The model does not simulate RF range or propagation.

Bandwidth inputs are nonnegative rates in kbps. Decimals are accepted.

Fiber Bandwidth (`fiberCapacity`, default 1,000,000 kbps): Bandwidth capacity of each fiber segment.

RF Bandwidth (`rfCapacity`, default 5,000 kbps): Bandwidth capacity of each RF collector.

Meter Rate (`meterPacket`, default 10 kbps) is the simultaneous transmission rate per meter. Each collector shares its capacity equally across its RF links. The model adds the rates of meters assigned to each collector, then adds collector traffic on every fiber segment it traverses. A collector at the substation receives meter traffic locally. Traffic at exactly the rated limit passes.

Cost inputs:
See buried deployment materials / aerial deployment materials for a guide.
Fiber Cost (`fiber_cost`, default $3) is the price per foot. Bare line lengths are in feet. The model also accepts explicit ft, feet, in, mi, m, km and cm units and converts them to feet before pricing. The model counts each shared fiber segment once. Connections without a line length, including parent-child links, add no fiber cost.

See Wireless deployment section in guide
RF Collector Cost (`rf_collector_cost`, default $30,000) is the installed cost per distinct switch location.

Smart Meter Cost (`smart_meter_cost`, default $1,000) is the installed cost per meter or triplex meter.

Guide for estimating comms network costs. 
https://broadbandusa.ntia.doc.gov/sites/default/files/resource-files/networkcosts_factsheet_may_2017.pdf

##### Outputs:

![](images/commsBandwidthOutput.png)

The report shows total meter traffic and the highest individual fiber and RF loads. At the default 10 kbps per meter, the 198 meters on Olin Barre send 1,980 kbps to six collectors. The busiest collector serves 63 meters at 630 kbps. A collector limit of 620 kbps flags this location. The busiest fiber segment carries 1,980 kbps.

Fiber status: Displays whether there is sufficient fiber bandwidth to handle traffic from collectors to the substation ("passed" or "insufficient").
Overloaded Fiber lists the endpoints of every fiber segment whose traffic exceeds its limit.

RF Status shows whether each collector can carry its assigned meters' traffic.
Overloaded Collectors: List of collectors with insufficient bandwidth, shown as a raw list of node names.

Cost: Breakdown of cost for each component along with the total, in dollars:

* Fiber Cost = total length of fiber lines x Fiber Cost
* RF Collector Cost = number of collectors x RF Collector Cost
* Smart Meter Cost = number of smart meters x Smart Meter Cost
* Total Equipment Cost = sum of the three

The generated network is also saved as `<feeder name>.omc` (GeoJSON) in the model's output files.

Communications Map: Click this button to view the communications map in a new window.
See instructions for interacting with the network below: 

Substation is orange.
Smart meters are blue.
RF Collectors are green.
Fiber lines are highlighted in yellow.
RF connections between RF collectors and smart meters are dotted red lines.

Click the show full grid option to display components on the grid that are non comms objects. They will show up semi transparent.
![](images/commsBandwidth_full_grid.png)

Click Show comms grid to display only objects that are part of the communications network.
![](images/commsBandwidth_comms_grid.png)

Redisplay grid. This will redraw the grid with any edits you made.
Fiber will connect substation to all the RF Collectors.
Smart meters will connect to the closest RF collector. The map keeps the radio and circuit links separate even when they share endpoints.

When a collector is at the substation, its `bandwidthUse` and `bandwidthCapacity` describe local RF traffic. The additional fields `substationUse` and `fiberCapacity` show the total traffic and the capacity per fiber segment. A meter that also serves as a collector or substation stores its own rate in `meterUse`.

Search Enter in the name of a node and click find object. This will trigger the popup
![](images/commsBandwidth_find_node.png)

Change values in the object popup and click save updates. 
The placement of a node and it's properties will update immediately. You must click Redisplay grid to rerun the calculation to add or remove fiber and RF lines when objects on the grid change.

Click Save omc file to save your changes to the grid. If you want your edits saved, use this button to save the updated comms network. Note: If make edits in the grid editing tool first. Use the comms editor for comms specific changes.

Satelite View / Road View switch the background map between aerial imagery and street map tiles.

The Extend Mesh and Decrease Mesh buttons show or hide mesh-level outlines. The network this model generates does not include mesh outlines, so these buttons have no visible effect on it.

### Limitations

* The analysis is a worst case in which every meter transmits at the specified rate at the same time. Latency, protocols, mesh hopping and RF range are not modeled.
* Fiber cost assumes that lengths without explicit units represent feet.
* Supply finite geographic coordinates. If any position is outside longitude and latitude bounds, the legacy projection assumes the entire feeder uses NAD83 / Kansas South (EPSG:26978) in meters. Schematic layouts can give misleading RF assignments.
* Feeders without a meter, without a SWING or SWING_PQ node, without a closed switch, or with a switch not reachable from the substation, and OpenDSS-syntax circuits, cause an error.
* Changes made in the Communications Map are not reflected in the status and cost results on the model page. Running the model again regenerates the `.omc` file from the feeder and overwrites any saved map edits.