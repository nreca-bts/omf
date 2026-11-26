### Overview

This model generates a communications network on top of a feeder. It calculates the cost of the communications network equipment and if the bandwidth is sufficient to handle each meter sending a packet simultaneously.

### Walkthrough:

##### Defining the inputs:

![](images/commsBandwidthInputs.png)

**Feeder** (Open Editor button; default `Olin Barre LatLon`, which has 198 triplex meters and 12 closed switches): select a feeder to generate a communications map on top of. See here for information on selecting a feeder and [using the grid editing tool](Other-~-gridEdit.md).

The feeder must be a GridLAB-D-style circuit with:

* latitude and longitude on its nodes,
* a substation node that has a `bustype` property (normally `bustype SWING`; if several objects have a `bustype`, the first one in the file is used as the substation),
* `meter` or `triplex_meter` objects, and
* at least one closed switch, reachable from the substation by following the circuit's `from`/`to` direction.

Open switches are ignored. Circuits imported in OpenDSS syntax (which have loads instead of meters and no SWING bus) are not supported, and a feeder with no closed switch, no `bustype` node, or a switch that cannot be reached from the substation stops the run with an error. No power flow is run.

The model generates a communications network as follows:
Fiber is created between the substation and switches, following the grid (the path with the fewest circuit connections from the substation to each collector).

An RF collector is created at each closed switch, on the switch's upstream ("from") node. Only one collector is placed at any one location.

Every meter and triplex_meter is marked as a smart meter, and connected to the nearest RF collector via RF. "Nearest" is the straight-line distance between latitude/longitude points; RF range and signal propagation are not checked.

Bandwidth Inputs (all three must be whole numbers; a decimal value stops the run with an error):

Fiber Bandwidth (`fiberCapacity`, default 1,000,000 kbps): Bandwidth capacity of each fiber segment.

RF Bandwidth (`rfCapacity`, default 5,000 kbps): Bandwidth capacity of each RF collector.

Meter Packet Size (`meterPacket`, default 10): size of the packets that the meters send, in the same unit as the bandwidth inputs (the on-page tooltip gives kbps). This model simulates all meters sending packets at the same time to verify all RF collectors and fiber lines can handle a theoretical maximum as the packets travel to the substation. A collector's traffic is the sum of its meters' packets; a fiber segment's traffic is the sum of the traffic of every collector whose fiber path uses that segment.

Cost inputs:
See buried deployment materials / aerial deployment materials for a guide.
Fiber Cost (`fiber_cost`, default $3): cost of fiber per unit of line length. The model multiplies this by the `length` of each circuit line that carries fiber. GridLAB-D line lengths are normally in feet, so in practice this is a cost per foot, although the on-page tooltip says per meter. Connections that have no line length (for example, parent-child links) add no fiber cost.

See Wireless deployment section in guide
RF Collector Cost (`rf_collector_cost`, default $30,000): Cost of each RF collector. Use the guide to generate an estimate. The model creates an RF collector on each switch on the grid. This can later be edited.

Smart Meter Cost (`smart_meter_cost`, default $1,000): Cost to make each meter and triplex_meter a smart meter that can communicate with the RF collector. (Microwave reciever)

Guide for estimating comms network costs. 
https://broadbandusa.ntia.doc.gov/sites/default/files/resource-files/networkcosts_factsheet_may_2017.pdf

##### Outputs:

![](images/commsBandwidthOutput.png)

Fiber status: Displays whether there is sufficient fiber bandwidth to handle traffic from collectors to the substation ("passed" or "insufficient").
Overloaded Fiber: List of fiber where the bandwidth is less than the aggregate size of packets. Each entry is a (from node, to node) pair, shown as a raw list.

RF Status: Displays whether all RF collectors have bandwidth to handle packets sent from connected meters ("passed" or "insufficient").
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
Smart meters will connect to nearest RF Collector with RF lines.

Search Enter in the name of a node and click find object. This will trigger the popup
![](images/commsBandwidth_find_node.png)

Change values in the object popup and click save updates. 
The placement of a node and it's properties will update immediately. You must click Redisplay grid to rerun the calculation to add or remove fiber and RF lines when objects on the grid change.

Click Save omc file to save your changes to the grid. If you want your edits saved, use this button to save the updated comms network. Note: If make edits in the grid editing tool first. Use the comms editor for comms specific changes.

Satelite View / Road View switch the background map between aerial imagery and street map tiles.

The Extend Mesh and Decrease Mesh buttons show or hide mesh-level outlines. The network this model generates does not include mesh outlines, so these buttons have no visible effect on it.

### Limitations

* The analysis is a worst case in which every meter transmits one packet at the same time. Latency, protocols, mesh hopping and RF range are not modeled.
* Fiber cost uses the circuit's line-length unit (normally feet), not meters.
* The bandwidth inputs must be whole numbers.
* Feeders without a `bustype` (SWING) node, without a closed switch, or with a switch not reachable from the substation, and OpenDSS-syntax circuits, cause an error.
* Changes made in the Communications Map are not reflected in the status and cost results on the model page. Running the model again regenerates the `.omc` file from the feeder and overwrites any saved map edits.