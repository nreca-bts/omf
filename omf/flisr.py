"""
Fault location, isolation, and service restoration (FLISR) on a GridLAB-D feeder: isolate a
faulted line, then close tie switches to restore power to the isolated sections. The
outageCost model uses switchingPlan() for its after-FLISR reliability metrics.
"""
import json, os, tempfile, shutil
from os.path import join as pJoin
import pandas as pd
import networkx as nx
# OMF imports
from omf import geo
from omf.solvers.gridlabd import feeder
from omf.solvers.opendss import gldToDss
import omf
import omf.geo
import omf.distNetViz

def safeInt(x):
	"""
	Return int(x), or 0 if x cannot be converted.
	"""
	try: return int(x)
	except: return 0

def getMaxSubtree(graph, start):
	'helper function that returns all the nodes connected to a starting node in a graph'
	visited, stack = set(), [start]
	while stack:
		vertex = stack.pop()
		if vertex not in visited:
			visited.add(vertex)
			stack.extend(graph.get(vertex, set()) - visited)
	return visited

def findPathToFault(graph, start, finish):
	'helper function that returns a path from the starting point to finishing point in a graph'
	stack = [(start, [start])]
	while stack:
		(vertex, path) = stack.pop()
		for next in graph.get(vertex, set()) - set(path):
			if next == finish:
				yield path + [next]
			else:
				stack.append((next, path + [next]))

_ELECTRICAL_NODES = {'node', 'meter', 'load', 'triplex_node', 'triplex_meter', 'triplex_load', 'substation'}
_LINK_TYPES = ('underground_line', 'overhead_line', 'triplex_line', 'switch', 'recloser',
	'transformer', 'fuse', 'regulator', 'relay', 'link', 'fromTo', 'line', 'sectionalizer')


def _openLink(obj):
	"""Include the GridLAB-D banked switch and blown fuse startup states."""
	if str(obj.get('status', '')).upper() == 'OPEN':
		return True
	if not any(key.startswith('phase_') for key in obj):
		return False
	device = obj if obj.get('phases') else dict(obj, phases='ABC')
	phases = gldToDss._phases(device)
	return bool(phases) and all(gldToDss._isOpen(device, p) for p in phases)


def _connections(tree):
	"""Include electrical parent connections as well as explicit links."""
	for obj in tree.values():
		kind = obj.get('object', '')
		if kind in _ELECTRICAL_NODES and 'parent' in obj and 'name' in obj:
			yield obj['parent'], obj['name'], obj
		elif 'from' in obj and 'to' in obj and kind.startswith(_LINK_TYPES) and not _openLink(obj):
			yield obj['from'], obj['to'], obj


def adjacencyList(tree):
	"""Return the conducting links, available switches and vertices of the feeder."""
	adjacency = {}
	reclosers = []
	for start, end, obj in _connections(tree):
		if obj['object'].startswith(('recloser', 'switch')) or str(obj.get('switch', '')).lower().startswith('y'):
			reclosers.append(obj)
		adjacency.setdefault(start, set()).add(end)
		adjacency.setdefault(end, set()).add(start)
	return adjacency, reclosers, set(adjacency)


def _checkMeterPhases(tree, powered):
	"""A connected section can still lack a phase needed by a meter."""
	meters = {ob['name']: set(gldToDss._phases(ob)) for ob in tree.values()
		if ob.get('object') in ('meter', 'triplex_meter') and ob.get('name') in powered}
	if not meters:
		return powered
	paths = {}
	for start, end, obj in _connections(tree):
		device = obj if obj.get('phases') else dict(obj, phases='ABC')
		phases = {p for p in gldToDss._phases(device) if not gldToDss._isOpen(device, p)}
		paths.setdefault(start, []).append((end, phases))
		paths.setdefault(end, []).append((start, phases))
	live = {ob['name']: set(gldToDss._phases(ob) or 'ABC') for ob in tree.values() if _isSource(ob)}
	stack = list(live)
	while stack:
		bus = stack.pop()
		for other, phases in paths.get(bus, []):
			incoming = live[bus] & phases
			if not incoming <= live.setdefault(other, set()):
				live[other] |= incoming
				stack.append(other)
	return powered - {name for name, required in meters.items()
		if not live.get(name) or not required <= live[name]}


def removeRecloser(tree, treeCopy, recloser, bestReclosers, found):
	'helper function which removes a recloser (closed switch) from the tree'
	found = True
	bestReclosers.append(recloser)
	for key in treeCopy.keys():
		if treeCopy[key] == recloser:
			del (tree[key])
	
	return tree, bestReclosers, found

def _isSource(obj):
	return obj.get('bustype') in ('SWING', 'SWING_PQ') or obj.get('name') == 'sourcebus'

def cutoffFault(tree, faultedNode, bestReclosers, workDir, radial, buses):	
	'Step 1: isolate the fault from all power sources'
	tree2 = tree.copy()
	if not buses:
		buses = []
		# create a list of all power sources
		for key in tree2.keys():
			if _isSource(tree2[key]):
				buses.append(tree[key]['name'])
	# for each power source
	# create a list to hold all the buses that cannot be isolated from the fault
	badBuses = []
	while len(buses) > 0:
		# create an adjacency list representation of tree connectivity
		adjacList, reclosers, vertices = adjacencyList(tree)
		bus = buses[0]
		# check to see if there is a path between the power source and the fault 
		subtree = getMaxSubtree(adjacList, bus)
		if faultedNode == bus:
			badBuses.append(buses.pop(0))
		elif faultedNode in subtree:
			# find a path to the fault
			found = False
			path = findPathToFault(adjacList, bus, faultedNode)
			for lis in path:
				row = len(lis) - 1
				# for each path, remove the recloser nearest to the fault
				while row > 0:
					found = False
					for recloser in reclosers:
						if recloser['from'] == lis[row]:
							if recloser['to'] == lis[row-1]:
								tree, bestReclosers, found = removeRecloser(tree, tree2, recloser, bestReclosers, found)
								break
						if recloser['to'] == lis[row]:
							if recloser['from'] == lis[row-1]:
								tree, bestReclosers, found = removeRecloser(tree, tree2, recloser, bestReclosers, found)
								break
					if found == True:
						if radial == 'True':
							del (buses[0])
						break
					row -= 1
				break
			# if there is no way to isolate the fault, notify the user!
			if found == False:
				badBuses.append(buses[0])
				del (buses[0])
		else:
			del (buses[0])
	return tree, bestReclosers, badBuses

def listPotentiallyViable(tree, tieLines, workDir):
	'Step 2: find the powered and unpowered subtrees and the subset of potentially viable open switches'
	# find the adjacency list representation of connectivity
	adjacList, reclosers, vertices = adjacencyList(tree)
	# create the powered and unpowered subtrees
	powered = set()
	for key in tree.keys():
		if _isSource(tree[key]):
			powered |= getMaxSubtree(adjacList, tree[key]['name'])
	unpowered = vertices - powered
	
	# Preserve CSV order when several ties can reconnect an unpowered section.
	potentiallyViable = []
	for values in tieLines.itertuples(index=False, name=None):
		tie = dict(zip(tieLines.columns, values))
		start, end = tie['from'], tie['to']
		if (start in powered and end in unpowered) or (end in powered and start in unpowered):
			potentiallyViable.append(tie)
	return unpowered, powered, potentiallyViable

def chooseOpenSwitch(potentiallyViable):
	'Step 3: pick an open switch from the subset of potentially viable open switches'
	if len(potentiallyViable) > 0:
		openSwitch = potentiallyViable[0]
	else:
		openSwitch = None
	return openSwitch

def addTieLines(tree, faultedNode, potentiallyViable, unpowered, powered, openSwitch, tieLines, bestTies, bestReclosers, workDir, goTo2, goTo3, terminate, index, radial, faultEnd=None):
	'Step 4: Close open switches and open closed switches to power unpowered connected components'
	biggestKey = max([safeInt(x) for x in tree.keys()])
	tree2 = tree.copy()
	initialCuts = len(bestReclosers)
	# continue the algorithm until there are no more switches in the subset of potentially viable open switches
	if openSwitch != None:
		# find the node of the switch in the unpowered subtree
		if openSwitch.get('to', '') in unpowered:
			tieNode = openSwitch.get('to', '')
		else:
			tieNode = openSwitch.get('from', '')
		while (goTo2 == False) and (goTo3 == False):
			# get an adjacency list representation of tree connectivity
			adjacList, reclosers, vertices = adjacencyList(tree)
			# check if the faulted node is in the same subtree as the node connected to the unpowered subtree
			subtree = getMaxSubtree(adjacList, tieNode)
			# Trial cuts must leave both ends of the fault outside the tie's section.
			if (tieNode == faultedNode or (faultEnd in subtree and faultedNode not in subtree)
					or (radial == 'True' and len(bestReclosers) > initialCuts and faultedNode in subtree)):
				goTo3 = True
				del potentiallyViable[0]
			elif faultedNode in subtree:
				# find a path between the switch and the fault
				found = False
				path = findPathToFault(adjacList, tieNode, faultedNode)
				for lis in path:
					row = len(lis) - 1
					# open the recloser nearest to the fault
					while row > 0:
						found = False
						for recloser in reclosers:
							if recloser['to'] == lis[row]:
								if recloser['from'] == lis[row-1]:
									tree, bestReclosers, found = removeRecloser(tree, tree2, recloser, bestReclosers, found)
									break
							if recloser['from'] == lis[row]:
								if recloser['to'] == lis[row-1]:
									tree, bestReclosers, found = removeRecloser(tree, tree2, recloser, bestReclosers, found)
									break
						if found == True:
							# Recheck connectivity before closing, even on nominally radial feeders.
							break
						row -= 1
					break
				# if there is no such recloser, then the switch is deleted from the subset of potentially viable switches
				if found == False:
					goTo3 = True
					del (potentiallyViable[0])
			# if there is no path between the switch and fault, close the switch
			else:
				goTo2 = True
				bestTies.append(openSwitch)
				index += 1
				tree[str(biggestKey*10 + index)] = {'object':openSwitch.get('object',''), 'phases':openSwitch.get('phases',''), 'name':openSwitch.get('name',''), 'from':openSwitch.get('from',''), 'to':openSwitch.get('to','')}
				entry = 0
				while entry < tieLines.shape[0]:
					if openSwitch.get('name', '') == tieLines.loc[entry, 'name']:
						tieLines.drop(tieLines.index[[entry]], inplace=True)
						tieLines = tieLines.reset_index(drop=True)
						break
					entry += 1
		if goTo3:
			# A rejected candidate must not change topology for the next one.
			tree = tree2
			del bestReclosers[initialCuts:]
	# if the subset of potentially viable switches is empty, end the algorithm
	else:
		terminate = True
	return tree, potentiallyViable, tieLines, bestTies, bestReclosers, goTo2, goTo3, terminate, index

def _readTies(path):
	"""Treat names and endpoints as identifiers, including numeric strings with leading zeroes."""
	return pd.read_csv(path, dtype=str, keep_default_na=False)

def switchingPlan(tree, tieLines, faultedLine, radial='True'):
	"""Run the switching topology calculation without I/O or a power flow.
	The caller can reuse the original feeder and ties for independent faults.
	"""
	# Resolve class:id references on private copies before finding sources or
	# endpoints. Tie CSVs can use either a device's declared name or its ID.
	aliases = {obj['object']: obj.get('name', obj['object'].replace(':', '_'))
		for obj in tree.values() if ':' in obj.get('object', '')}
	if aliases:
		tree = {key: obj.copy() for key, obj in tree.items()}
		feeder.removeNumberRefs({k: obj for k, obj in tree.items() if 'object' in obj})
		faultedLine = aliases.get(faultedLine, faultedLine)
		tieLines = tieLines.replace({'from': aliases, 'to': aliases})
	line = next((obj for obj in tree.values() if 'from' in obj and 'to' in obj
		and obj.get('name') is not None and str(obj['name']) == str(faultedLine)), None)
	if line is None:
		return None
	fault = line['from']
	# Switching removes or inserts links but does not mutate their attributes.
	if _openLink(line):
		tree, opened, badBuses = tree.copy(), [], []
	else:
		tree, opened, badBuses = cutoffFault(tree.copy(), fault, [], None, radial, None)
	tieLines = tieLines.copy()
	closed = []
	index = 0
	while True:
		unpowered, powered, viable = listPotentiallyViable(tree, tieLines, None)
		if not opened or badBuses or fault in powered:
			break
		while viable:
			tree, viable, tieLines, closed, opened, changed, _, _, index = addTieLines(
				tree, fault, viable, unpowered, powered, chooseOpenSwitch(viable), tieLines,
				closed, opened, None, False, False, False, index, radial, faultEnd=line['to'])
			if changed:
				break
		else:
			break
	# A missing cut or a remaining path from a source cannot justify restoration credit.
	isolated = bool(opened) and not badBuses and fault not in powered and line['to'] not in powered
	powered = _checkMeterPhases(tree, powered)
	return {'tree': tree, 'tieLines': tieLines, 'line': line, 'bestReclosers': opened, 'aliases': aliases,
		'bestTies': closed, 'powered': powered, 'isolated': isolated}

def flisr(pathToOmd, pathToTieLines, faultedLine, workDir, radial, drawMap):
	'''Run the FLISR algorithm to isolate the fault and restore power.
	radial and drawMap are the strings 'True' or 'False'. Any other value, including the boolean True, means 'False'.'''
	if not workDir:
		workDir = tempfile.mkdtemp()
		print('@@@@@@', workDir)

	# read in the tree
	with open(pathToOmd) as inFile:
		tree = json.load(inFile)['tree']

	plan = switchingPlan(tree, _readTies(pathToTieLines), faultedLine, radial)
	if plan is None:
		raise ValueError(f"Faulted line {faultedLine!r} was not found in the feeder.")
	tree, tieLines = plan['tree'], plan['tieLines']
	bestTies, bestReclosers = plan['bestTies'], plan['bestReclosers']
	powered = plan['powered']
	busNodes = [obj['name'] for obj in tree.values() if _isSource(obj)]
	index = len(bestTies)
	# Run powerflow on the optimal solution
	biggestKey = max([safeInt(x) for x in tree.keys()])
	tree[str(biggestKey*10 + index + 1)] = {'module':'powerflow','solver_method':'FBS'}
	attachments = []
	gridlabOut = omf.solvers.gridlabd.runInFilesystem(tree, attachments=attachments, workDir=workDir)

	def switchStats(tieLines, bestTies):
		new_html_str = """
			<table cellpadding="0" cellspacing="0">
				<thead>
					<tr>
						<th>Name</th>
						<th>Status</th>
						<th>From</th>
						<th>To</th>
					</tr>
				</thead>
				<tbody>"""
		
		for openSwitch in bestTies:
			new_html_str += '<tr><td><b>' + str(openSwitch.get('name', '')) + '</b></td><td>'+'Closed'+'</td><td>'+str(openSwitch.get('from', ''))+'</td><td>'+str(openSwitch.get('to', ''))+'</td></tr>'

		for recloser in bestReclosers:
			new_html_str += '<tr><td><b>' + str(recloser.get('name', '')) + '</b></td><td>'+'Open'+'</td><td>'+str(recloser.get('from', ''))+'</td><td>'+str(recloser.get('to', ''))+'</td></tr>'

		row = 0
		while row < len(tieLines):
			new_html_str += '<tr><td><b>' + str(tieLines.loc[row, 'name']) + '</b></td><td>'+'Open'+'</td><td>'+str(tieLines.loc[row, 'from'])+'</td><td>'+str(tieLines.loc[row, 'to'])+'</td></tr>'
			row += 1

		for key in tree:
			if tree[key].get('object','') == 'recloser':
				new_html_str += '<tr><td><b>' + str(tree[key].get('name', '')) + '</b></td><td>'+('Open' if _openLink(tree[key]) else 'Closed')+'</td><td>'+str(tree[key].get('from', ''))+'</td><td>'+str(tree[key].get('to', ''))+'</td></tr>'
		new_html_str +="""</tbody></table>"""

		return new_html_str

	# print all intermediate and final costs
	switchStatsHtml = switchStats(
		tieLines = tieLines,
		bestTies = bestTies)
	with open(pJoin(workDir, 'switchStats.html'), 'w') as switchFile:
		switchFile.write(switchStatsHtml)

	# Draw a leaflet graph of the feeder with added tie lines and opened reclosers
	if drawMap == 'True':
		for key in bestReclosers:
			print(key)
			index += 1
			tree[str(max(map(safeInt, tree)) + 1)] = key.copy()
		# type: (dict) -> None
		"""Insert additional latitude and longitude data into the dictionary."""
		print("Force laying out the graph...")
		# Use graphviz to lay out the graph.
		inGraph = feeder.treeToNxGraph(tree)
		# HACK: work on a new graph without attributes because graphViz tries to read attrs.
		cleanG = nx.Graph(inGraph.edges())
		# HACK2: might miss nodes without edges without the following.
		cleanG.add_nodes_from(inGraph)
		# pos = nx.nx_agraph.graphviz_layout(cleanG, prog='neato')
		pos = nx.kamada_kawai_layout(cleanG)
		pos = {k:(1000 * pos[k][0],1000 * pos[k][1]) for k in pos} # get out of array notation
		# # Charting the feeder in matplotlib:
		# feeder.latLonNxGraph(inGraph, labels=False, neatoLayout=True, showPlot=True)
		# Insert the latlons.
		for key in tree:
			obName = tree[key].get('name','')
			thisPos = pos.get(obName, None)
			if thisPos != None:
				# lon, lat = latlon2relativeXY(thisPos[0],thisPos[1])
				tree[key]['longitude'] = thisPos[0]
				tree[key]['latitude'] = thisPos[1]

		'''Create a geojson standards compliant file (https://tools.ietf.org/html/rfc7946) from an omd.'''
		nxG = feeder.treeToNxGraph(tree)
		#use conversion for testing other feeders
		nxG = geo.graphValidator(pathToOmd, nxG)
		# nxG = convertOmd(pathToOmd)
		geoJsonDict = {
			"type": "FeatureCollection",
			"features": []
		}
		#Add nodes to geoJSON
		node_positions = {nodewithPosition: nxG.nodes[nodewithPosition]['pos'] for nodewithPosition in nx.get_node_attributes(nxG, 'pos')}
		node_types = {nodewithType: nxG.nodes[nodewithType]['type'] for nodewithType in nx.get_node_attributes(nxG, 'type')}
		for node in node_positions:
			# geo.latlon2relativeXY(node_positions[node][1], node_positions[node][0])
			geoJsonDict['features'].append({
				"type": "Feature", 
				"geometry":{
					"type": "Point",
					"coordinates": [node_positions[node][1], node_positions[node][0]]
				},
				"properties":{
					"name": node,
					#"pointType": node_types[node],
					# "pointColor": _obToCol(node_types[node])
				}
			})
		#Add edges to geoJSON
		edge_types = {edge: nxG[edge[0]][edge[1]]['type'] for edge in nx.get_edge_attributes(nxG, 'type')}
		edge_phases = {edge: nxG[edge[0]][edge[1]]['phases'] for edge in nx.get_edge_attributes(nxG, 'phases')}
		for edge in nx.edges(nxG):
			geoJsonDict['features'].append({
				"type": "Feature", 
				"geometry": {
					"type": "LineString",
					"coordinates": [[node_positions[edge[0]][1], node_positions[edge[0]][0]], [node_positions[edge[1]][1], node_positions[edge[1]][0]]]
				},
				"properties":{
					#"phase": edge_phases[edge],
					#"edgeType": edge_types[edge],
					#"edgeColor":_obToCol(edge_types[edge])
				}
			})
		outageMap = geoJsonDict

		# Use exact node IDs from the base geometry. Names on later line
		# overlays can contain node IDs, and coordinates can be integers.
		coordinates = {str(node): [pos[1], pos[0]] for node, pos in node_positions.items()}

		def addLine(link, color, name=None):
			start = coordinates.get(str(link.get('from')))
			end = coordinates.get(str(link.get('to')))
			if start is None or end is None:
				return
			outageMap['features'].append({
				'type': 'Feature',
				'geometry': {'type': 'LineString', 'coordinates': [start, end]},
				'properties': {'name': name or link.get('name', ''), 'edgeColor': color}
			})

		def addPoint(node, color, name):
			if str(node) in coordinates:
				outageMap['features'].append({
					'type': 'Feature',
					'geometry': {'type': 'Point', 'coordinates': coordinates[str(node)]},
					'properties': {'name': name, 'pointColor': color}
				})

		addLine(plan['line'], 'red', 'faultedLine')
		for tie in bestTies:
			addLine(tie, 'yellow')
		for tie in tieLines.to_dict('records'):
			addLine(tie, 'purple')
		for device in bestReclosers:
			addLine(device, 'cyan')
		openedNames = {device.get('name') for device in bestReclosers}
		for obj in tree.values():
			if obj.get('object') == 'recloser' and obj.get('name') not in openedNames:
				addLine(obj, 'blue')
			if obj.get('name') in powered:
				addPoint(obj['name'], 'silver', obj['name'])
		for index, bus in enumerate(busNodes, 1):
			addPoint(bus, 'orange', 'swingbus' + str(index))

		if not os.path.exists(workDir):
			os.makedirs(workDir)
		shutil.copy(omf.omfDir + '/templates/geoJsonMap.html', workDir)
		with open(pJoin(workDir,'geoJsonFeatures.js'),'w') as outFile:
			outFile.write('var geojson =')
			json.dump(outageMap, outFile, indent=4)

		#Save geojson dict to then read into outdata in work function below
		with open(pJoin(workDir,'geoDict.js'),'w') as outFile:
			json.dump(outageMap, outFile, indent=4)

	return {'bestReclosers':bestReclosers, 'bestTies':bestTies, 'switchStatsHtml': switchStatsHtml, 'powered': powered, 'isolated': plan['isolated']}

def _tests():
	''' Isolate a fault on the Olin Barre test feeder and check that tie switches restore power. '''
	with tempfile.TemporaryDirectory(prefix='omf-flisr-') as workDir:
		result = flisr(
			pJoin(omf.omfDir, 'static', 'publicFeeders', 'Olin Barre Fault Test 2.omd'),
			pJoin(omf.omfDir, 'static', 'examples', 'reliability', 'olin-barre-tie-switches.csv'),
			'19186', workDir, 'True', 'True')
		assert result['bestReclosers'], 'FLISR opened no switching device to isolate the fault.'
		assert result['bestTies'], 'FLISR closed no tie switch.'
		assert result['powered'], 'FLISR restored power to no loads.'
		assert os.path.isfile(pJoin(workDir, 'switchStats.html'))

if __name__ == '__main__':
	_tests()
