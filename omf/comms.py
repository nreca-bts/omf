"""
Build, analyze, and visualize communications networks overlaid on electric distribution
feeders, including smart-meter bandwidth and RF planning helpers.
"""
import json, os, shutil, math, tempfile, random, webbrowser
from os.path import join as pJoin
from collections import defaultdict
from pyproj import Proj, transform, Geod
from scipy.spatial import ConvexHull, Delaunay
import networkx as nx
import numpy as np
import omf

def treeToNxGraph(inTree):
	''' Convert feeder tree to networkx graph. '''
	outGraph = nx.Graph()
	for key in inTree:
		item = inTree[key]
		if 'name' in item.keys():
			if 'parent' in item.keys():
				outGraph.add_edge(item['name'], item['parent'], type='parentChild')
				outGraph.nodes[item['name']]['type'] = item['object']
				if 'bustype' in item.keys():
					outGraph.nodes[item['name']]['substation'] = True
				# Note that houses attached without coordinates won't have lat/lon values, so this try is a workaround.
				try:
					outGraph.nodes[item['name']]['pos'] = (float(item.get('latitude', 0)), float(item.get('longitude', 0)))
				except:
					outGraph.nodes[item['name']]['pos'] = (0.0, 0.0)
			elif 'from' in item.keys():
				outGraph.add_edge(item['from'], item['to'], name=item.get('name', ''), type=item['object'])
			elif item['name'] in outGraph:
				# Edge already led to node's addition, so just set the attributes:
				outGraph.nodes[item['name']]['type'] = item['object']
				if 'bustype' in item.keys():
					outGraph.nodes[item['name']]['substation'] = True
			else:
				outGraph.add_node(item['name'], type=item['object'])
				if 'bustype' in item.keys():
					outGraph.nodes[item['name']]['substation'] = True
			if 'latitude' in item.keys() and 'longitude' in item.keys():
				# Ignore lines that have "latitude" and "longitude" properties
				if 'from' not in item.keys():
					try:
						outGraph.nodes[item['name']]['pos'] = (float(item['latitude']), float(item['longitude'])) 
					except:
						outGraph.nodes[item['name']]['pos'] = (0.0, 0.0)
	return outGraph


def treeToCommsDiNxGraph(inTree):
	"""Build the directed circuit, retaining unnamed links and identifying actual swing buses."""
	graph = nx.DiGraph()
	for item in inTree.values():
		kind = item.get('object', '')
		if 'from' in item and 'to' in item:
			if kind == 'switch':
				phases = [p for p in 'ABC' if p in item.get('phases', 'ABC')]
				openPhases = [str(item.get(f'phase_{p}_state', 'CLOSED')).upper() == 'OPEN' for p in phases]
				openByPhase = any(openPhases)
				if str(item.get('operating_mode', '')).upper() == 'INDIVIDUAL':
					openByPhase = bool(openPhases) and all(openPhases)
				if str(item.get('status', '')).upper() == 'OPEN' or openByPhase:
					continue
			graph.add_edge(item['from'], item['to'], type=kind, length=float(item.get('length', 0)))
			continue
		if 'name' not in item:
			continue
		name = item['name']
		graph.add_node(name, type=kind)
		if 'parent' in item:
			graph.add_edge(item['parent'], name, type='parentChild', length=0)
		if 'latitude' in item and 'longitude' in item:
			graph.nodes[name]['pos'] = (float(item['latitude']), float(item['longitude']))
		if item.get('bustype') in ('SWING', 'SWING_PQ'):
			graph.nodes[name]['substation'] = True
	# Propagate each known position through nested attachments in any input order.
	# A node enters the stack only once, including in malformed parent cycles.
	positioned = list(nx.get_node_attributes(graph, 'pos'))
	while positioned:
		parent = positioned.pop()
		for child, edge in graph[parent].items():
			if edge['type'] == 'parentChild' and 'pos' not in graph.nodes[child]:
				graph.nodes[child]['pos'] = graph.nodes[parent]['pos']
				positioned.append(child)
	return graph


def createGraph(pathToOmdFile):
	'''Create networkxgraph from omd'''
	with open(pathToOmdFile) as inFile:
		tree = json.load(inFile)['tree']
	nxG = treeToCommsDiNxGraph(tree)
	#use conversion for testing other feeders
	nxG = graphValidator(pathToOmdFile, nxG)
	return nxG


def getSubstation(nxG):
	"""Return the designated source, even if a load bus was listed first."""
	for node, data in nxG.nodes(data=True):
		if data.get('substation'):
			return node
	raise ValueError('The communications network requires a SWING or SWING_PQ substation.')


def getDistance(nxG, start, end):
	'''Get the distance between two points in a graph'''
	dist = math.sqrt( (nxG.nodes[end]['pos'][1] - nxG.nodes[start]['pos'][1])**2 + (nxG.nodes[end]['pos'][0] - nxG.nodes[start]['pos'][0])**2 )
	return dist


_GEOD = Geod(ellps='WGS84')


def findNearestPoint(nxG, smartMeter, rfCollectors):
	"""Compare ground distances. A degree of longitude varies with latitude."""
	if not rfCollectors:
		raise ValueError('The communications network needs at least one RF collector. Check for closed switches.')
	lat, lon = nxG.nodes[smartMeter]['pos']
	def distance(collector):
		otherLat, otherLon = nxG.nodes[collector]['pos']
		return _GEOD.inv(lon, lat, otherLon, otherLat)[2]
	return min(rfCollectors, key=distance)


def setSmartMeters(nxG):
	'''sets all nodes with type meter or triplex meter to smartMeters''' 
	#to do add in other areas where needed
	for meter in nx.get_node_attributes(nxG, 'type'):
		if nxG.nodes[meter]['type'] in ['meter', 'triplex_meter']:
			nxG.nodes[meter]['smartMeter'] = True


def setSmartMeterBandwidth(nxG, packetSize=10):
	'''sets all smartMeter bandwidth and capacity to the packetSize'''
	for meter in nx.get_node_attributes(nxG, 'smartMeter'):
		if nxG.nodes[meter].get('smartMeter', False):
			nxG.nodes[meter]['bandwidthCapacity'] = packetSize
			nxG.nodes[meter]['bandwidthUse'] = packetSize
			if nxG.nodes[meter].get('substation') or nxG.nodes[meter].get('rfCollector'):
				nxG.nodes[meter]['meterUse'] = packetSize


def _circuitRoutes(nxG, fiberOnly=False):
	"""Route on physical connections and retain each link's orientation in the saved feeder."""
	routes = nx.Graph()
	routes.add_nodes_from(nxG)
	for u, v, edge in nxG.edges(data=True):
		if not edge.get('rf') and (not fiberOnly or edge.get('fiber')):
			routes.add_edge(u, v, endpoints=(u, v))
	return routes


def setRFCollectors(nxG, edgeType='switch'):
	"""Place a collector at each distinct upstream switch location."""
	depth = nx.single_source_shortest_path_length(_circuitRoutes(nxG), getSubstation(nxG))
	locations = set()
	for u, v, edge in nxG.edges(data=True):
		if edge.get('type') != edgeType:
			continue
		upstream = v if depth.get(v, math.inf) < depth.get(u, math.inf) else u
		node = nxG.nodes[upstream]
		if 'pos' in node and node['pos'] not in locations:
			locations.add(node['pos'])
			node['rfCollector'] = True


def setRFCollectorCapacity(nxG, rfBandwidthCap=1000):
	"""
	Set the rfcollector capacity value used by this workflow.
	"""
	for rfCollector  in nx.get_node_attributes(nxG, 'rfCollector'):
		if nxG.nodes[rfCollector].get('rfCollector', False):
			nxG.nodes[rfCollector]['bandwidthCapacity'] = rfBandwidthCap


def setFiber(nxG):
	"""Route collectors on circuit links only. An RF connection cannot carry fiber traffic."""
	clearFiber(nxG)
	source = getSubstation(nxG)
	circuit = _circuitRoutes(nxG)
	parents = {child: parent for parent, child in nx.bfs_edges(circuit, source)}
	for node, data in nxG.nodes(data=True):
		if not data.get('rfCollector'):
			continue
		while node != source:
			if node not in parents:
				raise ValueError(f'No circuit path from substation {source} to collector {node}.')
			upstream = parents[node]
			u, v = circuit[upstream][node]['endpoints']
			if nxG[u][v].get('fiber'):
				break  # The remainder of this route was installed for another collector.
			nxG[u][v].update(fiber=True, bandwidthUse=0)
			node = upstream


def setFiberCapacity(nxG, fiberBandwidthCap=1000000, setSubstationBandwidth=False):
	"""Save the segment capacity for redisplay, preserving any local collector limit."""
	source = nxG.nodes[getSubstation(nxG)]
	if setSubstationBandwidth:
		key = 'fiberCapacity' if source.get('rfCollector') else 'bandwidthCapacity'
		source[key] = fiberBandwidthCap
	capacity = source.get('fiberCapacity', source.get('bandwidthCapacity', fiberBandwidthCap))
	for _, _, edge in nxG.edges(data=True):
		if edge.get('fiber'):
			edge['bandwidthCapacity'] = capacity


def _addRFLink(nxG, collector, meter, link):
	# A DiGraph has one edge per node pair. Keep a parallel radio link separate
	# so redisplay never deletes a circuit link or overwrites fiber bandwidth.
	if nxG.has_edge(collector, meter) and not nxG[collector][meter].get('rf'):
		nxG[collector][meter]['rfLink'] = link
	else:
		nxG.add_edge(collector, meter, **link)


def _rfLinks(nxG, collector):
	for meter, edge in nxG[collector].items():
		if edge.get('rf'):
			yield meter, edge
		elif 'rfLink' in edge:
			yield meter, edge['rfLink']


def setRF(nxG):
	"""Connect each smart meter to the closest collector."""
	clearRFEdges(nxG)
	collectors = [n for n, data in nxG.nodes(data=True) if data.get('rfCollector')]
	for meter, data in nxG.nodes(data=True):
		if data.get('smartMeter'):
			collector = findNearestPoint(nxG, meter, collectors)
			_addRFLink(nxG, collector, meter, dict(rf=True, type='rf'))


def setRFEdgeCapacity(nxG):
	"""Share collector capacity among the connected meters only."""
	for collector, data in nxG.nodes(data=True):
		if data.get('rfCollector'):
			links = list(_rfLinks(nxG, collector))
			for _, link in links:
				link['bandwidthCapacity'] = data['bandwidthCapacity'] / len(links)


def calcEdgeLengths(nxG):
	'''Calculate the lengths of edges based on lat/lon position'''
	G = Geod(ellps='WGS84')
	for edge in nx.edges(nxG):
		nxG[edge[0]][edge[1]]['length'] = G.inv(nxG.nodes[edge[0]]['pos'][1], nxG.nodes[edge[0]]['pos'][0], nxG.nodes[edge[1]]['pos'][1], nxG.nodes[edge[1]]['pos'][0])[2]


def getFiberCost(nxG, fiberCostPerMeter):
	'''Calculate the cost of fiber'''
	fiber_cost = sum((nxG[edge[0]][edge[1]]['length'])*fiberCostPerMeter for edge in nx.get_edge_attributes(nxG, 'fiber') if nxG[edge[0]][edge[1]].get('fiber', False))
	return fiber_cost


def getrfCollectorsCost(nxG, rfCollectorCost):
	'''Calculate the cost of RF rfCollector equipment'''
	rfCollector_cost = len([rfCollector for rfCollector in nx.get_node_attributes(nxG, 'rfCollector') if nxG.nodes[rfCollector].get('rfCollector', False)])*rfCollectorCost
	return rfCollector_cost


def getsmartMetersCost(nxG, smartMeterCost):
	'''Calculate the cost of RF smartMeter equipment'''
	smartMeter_cost = len([smartMeter for smartMeter in nx.get_node_attributes(nxG, 'smartMeter') if nxG.nodes[smartMeter].get('smartMeter', False)])*smartMeterCost
	return smartMeter_cost


def calcBandwidth(nxG):
	"""Aggregate meter rates once per RF link and along each collector's fiber route."""
	source = getSubstation(nxG)
	fiber = _circuitRoutes(nxG, fiberOnly=True)
	# The map editor can change a meter's role between calculations. Save its
	# own rate before any collector total overwrites bandwidthUse.
	for _, node in nxG.nodes(data=True):
		if not node.get('smartMeter'):
			continue
		if node.get('rfCollector') or node.get('substation'):
			if 'meterUse' not in node:
				node['meterUse'] = node['bandwidthUse']
		elif 'meterUse' in node:
			node['bandwidthUse'] = node['bandwidthCapacity'] = node.pop('meterUse')
	collectorLoads = []
	segmentLoads = defaultdict(list)
	for collector, data in nxG.nodes(data=True):
		if not data.get('rfCollector'):
			continue
		meterLoads = []
		for meter, link in _rfLinks(nxG, collector):
			node = nxG.nodes[meter]
			link['bandwidthUse'] = node['meterUse'] if 'meterUse' in node else node['bandwidthUse']
			meterLoads.append(link['bandwidthUse'])
		traffic = math.fsum(meterLoads)
		data['bandwidthUse'] = traffic
		collectorLoads.append(traffic)
		path = nx.shortest_path(fiber, source, collector)
		for u, v in zip(path, path[1:]):
			segmentLoads[fiber[u][v]['endpoints']].append(traffic)
	for _, _, (u, v) in fiber.edges(data='endpoints'):
		nxG[u][v]['bandwidthUse'] = math.fsum(segmentLoads[u, v])
	# A collector located at the source has its own local RF demand and limit.
	key = 'substationUse' if nxG.nodes[source].get('rfCollector') else 'bandwidthUse'
	nxG.nodes[source][key] = math.fsum(collectorLoads)


def clearRFEdges(nxG):
	"""Remove the previous radio overlay, preserving the underlying circuit."""
	for u, v, link in list(nxG.edges(data=True)):
		if link.get('rf'):
			nxG.remove_edge(u, v)
		else:
			link.pop('rfLink', None)


def clearFiber(nxG):
	"""Clear fiber markings and any stale results before a new routing pass."""
	for _, _, edge in nxG.edges(data=True):
		if edge.get('fiber'):
			edge['fiber'] = False
			edge.pop('bandwidthUse', None)
			edge.pop('bandwidthCapacity', None)


'''Mesh network calculations'''

#add a mesh level - check if it can reach the point
#if count mesh level == 0, then end
#if count in mesh level == 1, draw a line, 
#if count > 1, create convex hull
#do you need to interconnect within convex hull?
#create a queue add the substation
#go into loop
	#while the queue is not empty
	#pop the 0 index
	#add mesh level
	#add convex hull that includes the previous mesh (add from start)

#keep track if node on convex hull attaches to another node (basicaly extending outward)

def setMeshLevel(nxG):
	'''Setting mesh level of substation to 0 to start'''
	substation = getSubstation(nxG)
	nxG.nodes[substation]['meshLevel'] = 0


def addMeshLevel(nxG, hull, radius):
	"""
	Perform add mesh level processing for OMF helper-library workflows.
	"""
	rfRange = radius * 2
	#go through all smart meters
	for start in hull:
		for smartMeter in nx.get_node_attributes(nxG, 'smartMeter'):
			if nxG.nodes[smartMeter]['smartMeter']:
				if nxG.nodes[smartMeter].get('meshLevel', float('inf')) > nxG.nodes[start]['meshLevel']:
					if getDistance(nxG, start, smartMeter) <= rfRange:
						addedLevel = True
						#nxG.add_edge(start, smartMeter, attr_dict={'rf': True, 'type': 'rf'})
						nxG.nodes[smartMeter]['meshLevel'] = nxG.nodes[start]['meshLevel'] + 1
						nxG.nodes[smartMeter]['meshOrigin'] = start
						#add marker that this is connector
						nxG.nodes[start]['connector'] = True


def convexMesh(nxG, meshLevel, geoJsonDict=dict()):
	'''marks nodes that make up the edges of the convex hull'''
	#meshPoints = [nxG.nodes[node]['pos'] for node in nx.get_node_attributes(nxG, 'meshLevel') if nxG.nodes[node].get('meshLevel',-1) == meshLevel]
	#mesh hull is list of points on outer hull
	meshHull = []
	#all points in the same mesh level 
	meshPoints = [(node, node[1]['pos']) for node in nxG.nodes(data=True) if node[1].get('meshLevel', float('inf')) <= meshLevel]
	points = np.array([pos[1] for pos in meshPoints])
	hull = ConvexHull(points)
	concaveBoundary = stitch_boundaries(alpha_shape(points, .0019))[0]
	concaveHull = [points.tolist()[i[0]] for i in concaveBoundary]
	polygon = points[hull.vertices].tolist()
	for node in nxG.nodes(data=True):
		if node[1].get('meshLevel', float('inf')) <= meshLevel:
			if list(node[1]['pos']) in polygon:
				nxG.nodes[node[0]]['hullEdge'] = True
				meshHull.append(node[0])
	for point in concaveHull:
		point.reverse()
	#Add first node to beginning to comply with geoJSON standard
	concaveHull.append(concaveHull[0])
	#Create dict and bump to json file
	concaveHullFeature = {
			"type": "Feature", 
			"geometry":{
				"type": "Polygon",
				"coordinates": [concaveHull]
			},
			"properties": {
				"meshLevel": meshLevel
			}
		}
	geoJsonDict['features'].append(concaveHullFeature)
	return meshHull


'''
def convexHullMesh(nxG, meshLevel, previousMeshHull):
	#meshPoints = [nxG.nodes[node]['pos'] for node in nx.get_node_attributes(nxG, 'meshLevel') if nxG.nodes[node].get('meshLevel',-1) == meshLevel]
	#mesh hull is list of points on outer hull
	if len(previousMeshHull) > 1:
		previousMeshHull.pop()

	meshHull = []
	#all points in the same mesh level 
	meshPoints = [(node, node[1]['pos']) for node in nxG.nodes(data=True) if node[1].get('meshLevel',float('inf')) <= meshLevel]
	points = np.array([pos[1] for pos in meshPoints])
	hull = ConvexHull(points)
	polygon = points[hull.vertices].tolist()
	for point in polygon:
		point.reverse()
	#Add first node to beginning to comply with geoJSON standard
	polygon.append(polygon[0])
	#Create dict and bump to json file
	geoJsonDict = {"type": "FeatureCollection",
		"features": [{
			"type": "Feature", 
			"geometry":{
				"type": "Polygon",
				"coordinates": [polygon]
			},
			"properties": {
				"meshLevel": meshLevel
			}
		}]
	}
	return geoJsonDict'''


def levelCount(nxG, meshLevel):
	'''return number of nodes at a certain mesh level'''
	return len([node for node in nxG.nodes(data=True) if node[1].get('meshLevel', float('inf')) == meshLevel])


def caclulateMeshNetwork(nxG, geoJsonMesh):
	"""
	Perform caclulate mesh network processing for OMF helper-library workflows.
	"""
	meshLevel = 1
	setMeshLevel(nxG)
	radius = .0005
	hulls = [getSubstation(nxG)]
	addMeshLevel(nxG, hulls, radius)
	while(levelCount(nxG, meshLevel)>0):
		hulls = convexMesh(nxG, meshLevel, geoJsonMesh)
		addMeshLevel(nxG, hulls, radius)
		meshLevel += 1


def meshMap(nxG):
	'''Display a comms network with a mesh map showing minimum jumps'''
	setSmartMeters(nxG)
	geoJsonMesh = {
		"type": "FeatureCollection",
		"features": []
	}
	caclulateMeshNetwork(nxG, geoJsonMesh)
	commsGeoJson = graphGeoJson(nxG)
	commsGeoJson['features'].extend(geoJsonMesh['features'])
	showOnMap(commsGeoJson)


def convexDiff(nxG):
	"""
	Perform convex diff processing for OMF helper-library workflows.
	"""
	pass
	#get the previous convex hull = cvx1
	#get the current convex hull = cvx2
	#get the points cvx2 that connect to next level - has edge
		#can networkx get edges that originate from point (successors)? yes and successor is mesh level + 1
	#get the points of cvx1 that dont connect
		#
	#points with successors
	#how to find intersection points
		#if points are in both, then remove, except connection points
		#mark point as
	#get points that are connected onward (marking off in addMeshLevel)


_SHARED_NODE_FIELDS = ('meterUse', 'fiberCapacity', 'substationUse')


def graphGeoJson(nxG):
	'''Create geojson dict for omc file type for communications network'''
	geoJsonDict = {
		"type": "FeatureCollection",
		"features": []
	}
	node_positions = {nodewithPosition: nxG.nodes[nodewithPosition]['pos'] for nodewithPosition in nx.get_node_attributes(nxG, 'pos')}
	node_types = {nodewithType: nxG.nodes[nodewithType]['type'] for nodewithType in nx.get_node_attributes(nxG, 'type')}
	for node in node_positions:
		geoJsonDict['features'].append({
			"type": "Feature", 
			"geometry":{
				"type": "Point",
				"coordinates": [node_positions[node][1], node_positions[node][0]]
			},
			"properties":{
				"name": node,
				"pointType": node_types.get(node, ''),
				"substation": nxG.nodes[node].get('substation', False),
				"rfCollector": nxG.nodes[node].get('rfCollector', False),
				"smartMeter": nxG.nodes[node].get('smartMeter', False),
				"bandwidthUse": nxG.nodes[node].get('bandwidthUse', ''),
				"bandwidthCapacity": nxG.nodes[node].get('bandwidthCapacity', ''),
				**{key: nxG.nodes[node][key] for key in _SHARED_NODE_FIELDS if key in nxG.nodes[node]}
			}
		})
	# Output separate features when one pair of nodes has both a circuit and RF link.
	for u, v, edge in nxG.edges(data=True):
		links = (edge, edge['rfLink']) if 'rfLink' in edge else (edge,)
		for link in links:
			geoJsonDict['features'].append({
				"type": "Feature",
				"geometry": {
					"type": "LineString",
					"coordinates": [list(reversed(node_positions[u])), list(reversed(node_positions[v]))]
				},
				"properties": {
					"edgeType": link.get('type', ''),
					**({'length': link['length']} if 'length' in link else {}),
					"fiber": link.get('fiber', False),
					"rf": link.get('rf', False),
					"bandwidthUse": link.get('bandwidthUse', ''),
					"bandwidthCapacity": link.get('bandwidthCapacity', ''),
					"source": u,
					"target": v
				}
			})
	return geoJsonDict


def omcToNxg(omc, fromFile=False):
	'''Convert omc to networkx graph to run calculations. Used when graph is edited in the commsNetViz.html template'''
	outGraph = nx.DiGraph()
	if fromFile:
		with open(omc) as omcFile:
			geoJsonDict = json.load(omcFile)
	else:
		geoJsonDict = omc
	geoNodes = [x for x in geoJsonDict['features'] if x['geometry']['type'] == 'Point']
	geoEdges = [x for x in geoJsonDict['features'] if x['geometry']['type'] == 'LineString']
	for node in geoNodes:
		node_attrs = {
			'substation': node['properties']['substation'],
			'smartMeter': node['properties']['smartMeter'],
			'rfCollector': node['properties']['rfCollector'],
			'type': node['properties']['pointType'],
			'bandwidthCapacity': node['properties']['bandwidthCapacity'],
			'bandwidthUse': node['properties']['bandwidthUse'],
			'pos': tuple(reversed(node['geometry']['coordinates']))
		}
		node_attrs.update({key: node['properties'][key] for key in _SHARED_NODE_FIELDS if key in node['properties']})
		outGraph.add_node(node['properties']['name'], **node_attrs)
	for edge in sorted(geoEdges, key=lambda e: e['properties']['rf']):
		edge_attrs = {
			'type': edge['properties']['edgeType'],
			'fiber': edge['properties']['fiber'],
			'rf': edge['properties']['rf'],
			'bandwidthUse': edge['properties']['bandwidthUse'],
			'bandwidthCapacity': edge['properties']['bandwidthCapacity']
		}
		source, target = edge['properties']['source'], edge['properties']['target']
		if edge_attrs['rf']:
			_addRFLink(outGraph, source, target, edge_attrs)
		else:
			# Older OMC files have no length. Match the feeder import's zero-length default.
			edge_attrs['length'] = float(edge['properties'].get('length', 0))
			outGraph.add_edge(source, target, **edge_attrs)
	return outGraph


def showOnMap(geoJson):
	'''Open a browser to display a geoJSON object on a map.'''
	tempDir = tempfile.mkdtemp()
	shutil.copy(pJoin(omf.omfDir, 'templates', 'commsNetViz.html'), tempDir)
	with open(pJoin(tempDir, 'commsGeoJson.js'), 'w') as outFile:
		outFile.write('var geojson =')
		json.dump(geoJson, outFile, indent=4)
	webbrowser.open('file://' + pJoin(tempDir, 'commsNetViz.html'))


def saveOmc(geoJson, outputPath, fileName=None):
	'''Save comms geojson dict as .omc proprietary format (it is a geojson)'''
	if fileName is None:
		fileName = 'commsGeoJson'
	if not os.path.exists(outputPath):
		os.makedirs(outputPath)
	with open(pJoin(outputPath, fileName + '.omc'),"w") as outFile:
		json.dump(geoJson, outFile, indent=4)


def graphValidator(pathToOmdFile, inGraph):
	'''If the nodes/edges positions are not in the tree, the spurces and targets in the links key of the omd.json are used. '''
	try:
		node_positions = {nodewithPosition: inGraph.nodes[nodewithPosition]['pos'] for nodewithPosition in nx.get_node_attributes(inGraph, 'pos')}
		for edge in nx.edges(inGraph):
			validator = (node_positions[edge[0]], node_positions[edge[1]])
	except KeyError:
		raise Exception('Network coordinates are not in the .omd tree. Use the anonymize menu in the circuit editor to generate a circuit with valid coordinates.')
		'''
		This code creates random positional information
		try:
			nxG = latLonValidation(convertOmd(pathToOmdFile))
		except ValueError:
			#No nodes have positions, so create random ones
			nxG = inGraph
			for nodeToChange in nxG.nodes:
				nxG.nodes[nodeToChange]['pos'] = (random.uniform(36.9900, 38.8700), random.uniform(-102.0500,-94.5900))
		return nxG'''
	#should invalid lat/lons be included
	nxG = latLonValidation(inGraph)
	return nxG


'''
def convertOmd(pathToOmdFile):
	with open(pathToOmdFile) as inFile:
		omdFile = json.load(inFile)
		links = omdFile['links']
		tree = omdFile['tree']
	nxG = nx.DiGraph()
	objectNodes = set()
	for key in links:
		objectNodes.add(key['objectType'])
		#Account for nodes that are missing names when creating edges
		try:
			sourceEdge = key['source']['name']
		except KeyError:
			try:
				sourceEdge = str(key['target']['name']) + ' Source'
			except KeyError:
				sourceEdge = str(key['source']) + ' Missing Name'
		try:
			targetEdge = key['target']['name']
		except KeyError:
			try:
				targetEdge = key['target']['name'] + ' Target'
			except KeyError:
				targetEdge = str(key['target']) + ' Missing Name'

		#nxG.add_edge(key['source']['name'], key['target']['name'])
		nxG.add_edge(sourceEdge, targetEdge)
		nxG.nodes[sourceEdge]['pos'] = (float(key['source']['y']), float(key['source']['x']))
		nxG.nodes[targetEdge]['pos'] = (float(key['target']['y']), float(key['target']['x']))
		sourceTreeIndex = str(key['source']['treeIndex'])
		targetTreeIndex = str(key['target']['treeIndex'])
		try:
			nxG.nodes[sourceEdge]['type'] = tree[sourceTreeIndex]['object']
			nxG.nodes[sourceEdge]['name'] = key['source']['name']
			#Get substation - fix later because this seems a little hacky
			if tree[sourceTreeIndex]['bustype'] == 'SWING':
				nxG.nodes[sourceEdge]['substation'] = True
		except KeyError:
			nxG.nodes[sourceEdge]['type'] = 'Undefined'
		try:
			nxG.nodes[targetEdge]['type'] = tree[targetTreeIndex]['object']
			nxG.nodes[targetEdge]['name'] = key['target']['name']
		except KeyError:
			nxG.nodes[targetEdge]['type'] = 'Undefined'
	for nodeToChange in nx.get_node_attributes(nxG, 'pos'):
		#nxG.nodes[nodeToChange]['pos'] = (latitudeCenter + nxG.nodes[nodeToChange]['pos'][1]/latitude_max, longitudeCenter 
		#								+ nxG.nodes[nodeToChange]['pos'][0]/longitude_max)
		#print(nxG.nodes[nodeToChange]['pos'][1], nxG.nodes[nodeToChange]['pos'][0])
		#print(statePlaneToLatLon(nxG.nodes[nodeToChange]['pos'][1], nxG.nodes[nodeToChange]['pos'][0]))
		nxG.nodes[nodeToChange]['pos'] = statePlaneToLatLon(nxG.nodes[nodeToChange]['pos'][1], nxG.nodes[nodeToChange]['pos'][0])
	#print(nxG.nodes)
	return nxG'''


def latLonValidation(inGraph):
	'''Checks if an omd has invalid latlons, and if so, converts to stateplane coordinates or generates random values '''
	latitude_min = min([inGraph.nodes[nodewithPosition]['pos'][1] for nodewithPosition in nx.get_node_attributes(inGraph, 'pos')])
	longitude_min = min([inGraph.nodes[nodewithPosition]['pos'][0] for nodewithPosition in nx.get_node_attributes(inGraph, 'pos')])
	latitude_max = max([inGraph.nodes[nodewithPosition]['pos'][1] for nodewithPosition in nx.get_node_attributes(inGraph, 'pos')])
	longitude_max = max([inGraph.nodes[nodewithPosition]['pos'][0] for nodewithPosition in nx.get_node_attributes(inGraph, 'pos')])
	if latitude_min < -180 or latitude_max > 180 or longitude_min < -90 or longitude_max > 90:
		for nodeToChange in nx.get_node_attributes(inGraph, 'pos'):
			inGraph.nodes[nodeToChange]['pos'] = statePlaneToLatLon(inGraph.nodes[nodeToChange]['pos'][1], inGraph.nodes[nodeToChange]['pos'][0])
	return inGraph


def statePlaneToLatLon(easting, northing, epsg = None):
	"""
	Perform state plane to lat lon processing for OMF helper-library workflows.
	"""
	if not epsg:
		# Center of the USA default
		epsg = 26978
	inProj = Proj(init = 'EPSG:' + str(epsg), preserve_units = True)
	outProj = Proj(init = 'EPSG:4326')
	lon, lat = transform(inProj, outProj, easting, northing)
	return (lat, lon)


def alpha_shape(points, alpha, only_outer=True):
	"""
	Compute the alpha shape (concave hull) of a set of points.
	:param points: np.array of shape (n,2) points.
	:param alpha: alpha value.
	:param only_outer: boolean value to specify if we keep only the outer border
	or also inner edges.
	:return: set of (i,j) pairs representing edges of the alpha-shape. (i,j) are
	the indices in the points array.
	"""
	assert points.shape[0] > 3, "Need at least four points"

	def add_edge(edges, i, j):
		"""
		Add an edge between the i-th and j-th points,
		if not in the list already
		"""
		if (i, j) in edges or (j, i) in edges:
			# already added
			assert (j, i) in edges, "Can't go twice over same directed edge right?"
			if only_outer:
				# if both neighboring triangles are in shape, it's not a boundary edge
				edges.remove((j, i))
			return
		edges.add((i, j))

	tri = Delaunay(points)
	edges = set()
	# Loop over triangles:
	# ia, ib, ic = indices of corner points of the triangle
	for ia, ib, ic in tri.simplices:
		pa = points[ia]
		pb = points[ib]
		pc = points[ic]
		# Computing radius of triangle circumcircle
		# www.mathalino.com/reviewer/derivation-of-formulas/derivation-of-formula-for-radius-of-circumcircle
		a = np.sqrt((pa[0] - pb[0]) ** 2 + (pa[1] - pb[1]) ** 2)
		b = np.sqrt((pb[0] - pc[0]) ** 2 + (pb[1] - pc[1]) ** 2)
		c = np.sqrt((pc[0] - pa[0]) ** 2 + (pc[1] - pa[1]) ** 2)
		s = (a + b + c) / 2.0
		area = np.sqrt(s * (s - a) * (s - b) * (s - c))
		circum_r = a * b * c / (4.0 * area)
		if circum_r < alpha:
			add_edge(edges, ia, ib)
			add_edge(edges, ib, ic)
			add_edge(edges, ic, ia)
	return edges

def find_edges_with(i, edge_set):
	'''helper function for stitch_boundaries '''
	i_first = [j for (x,j) in edge_set if x==i]
	i_second = [j for (j,x) in edge_set if x==i]
	return i_first, i_second

def stitch_boundaries(edges):
	'''stitch edges together for creating geojson shape'''
	edge_set = edges.copy()
	boundary_lst = []
	while len(edge_set) > 0:
		boundary = []
		edge0 = edge_set.pop()
		boundary.append(edge0)
		last_edge = edge0
		while len(edge_set) > 0:
			i,j = last_edge
			j_first, j_second = find_edges_with(j, edge_set)
			if j_first:
				edge_set.remove((j, j_first[0]))
				edge_with_j = (j, j_first[0])
				boundary.append(edge_with_j)
				last_edge = edge_with_j
			elif j_second:
				edge_set.remove((j_second[0], j))
				edge_with_j = (j, j_second[0])  # flip edge rep
				boundary.append(edge_with_j)
				last_edge = edge_with_j

			if edge0[0] == last_edge[1]:
				break

		boundary_lst.append(boundary)
	return boundary_lst

def _tests():
	#setup a comms network, run calculations and display
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	nxG = createGraph(omf.omfDir + '/static/publicFeeders/Olin Barre LatLon.omd')
	#Create a comms network
	setSmartMeters(nxG)
	setRFCollectors(nxG)
	setFiber(nxG)
	setRF(nxG)
	setSmartMeterBandwidth(nxG)
	setRFCollectorCapacity(nxG)
	setFiberCapacity(nxG, setSubstationBandwidth=True)
	setRFEdgeCapacity(nxG)
	calcBandwidth(nxG)
	print('cost of rf rfCollector equipment: ' + str(getrfCollectorsCost(nxG, 10000)))
	print('cost of rf smartMeter equipment: ' + str(getsmartMetersCost(nxG, 100)))
	print('cost of fiber: ' + str(getFiberCost(nxG, 4)))
	outDir = tempfile.mkdtemp()
	saveOmc(graphGeoJson(nxG), outDir)
	showOnMap(graphGeoJson(nxG))
	#load an omc, recalculate (as if refresh), redisplay
	newNxg = omcToNxg(pJoin(outDir, 'commsGeoJson.omc'), fromFile=True)
	clearFiber(newNxg)
	clearRFEdges(newNxg)
	setFiber(newNxg)
	setRF(newNxg)
	setFiberCapacity(newNxg)
	setRFEdgeCapacity(newNxg)
	calcBandwidth(newNxg)
	showOnMap(graphGeoJson(newNxg))
	#Display mesh network levels on a leaflet map
	nxG = createGraph(omf.omfDir + '/static/publicFeeders/Olin Barre LatLon.omd')
	setSmartMeters(nxG)
	meshMap(nxG)

if __name__ == '__main__':
	_tests()
