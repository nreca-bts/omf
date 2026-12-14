"""
Read, write, convert, transform, and analyze OMF distribution feeder models represented
as GridLAB-D files, OpenDSS files, and OMF feeder trees.
"""

import datetime, copy, os, re, warnings, json, platform
from collections import deque
from pathlib import Path
import networkx as nx
import omf
from omf.solvers.opendss import dssConvert
import matplotlib
from matplotlib import pyplot as plt

# Wireframe for new OMD objects:
newFeederWireframe = dssConvert.newFeederWireframe

def load(inPath, attachPaths=[]):
	'''Load a .omd or .glm file in to an in-memory feeder object.
	If you're loading a .glm and it has #include attachments, specify those paths in the optional argument.
	'''
	if inPath.endswith('.omd'):
		with open(inPath, 'r') as inFile:
			return json.load(inFile)
	elif inPath.endswith('.glm'):
		tree = parse(inPath)
		omd = copy.deepcopy(newFeederWireframe)
		omd['tree'] = tree
		for attPath in attachPaths:
			fname = os.path.basename(attPath)
			with open(attPath, 'r') as attFile:
				omd['attachments'][fname] = attFile.read()
		return omd
	else:
		raise Exception('Unsupported filetype at path ' + inPath)


def save(inOmd, outPath):
	'''Save an in-memory OMD to a file, nicely formatted.'''
	with open(outPath, 'w') as outFile:
		json.dump(inOmd, outFile, indent=4)


def dump(inTree, outPath):
	''' Just dump a .glm in a file. '''
	with open(outPath, 'w') as outFile:
		outFile.write(write(inTree))


def parse(inputStr, filePath=True):
	''' Parse a GLM into a feeder tree. This is so we can walk the tree, change things in bulk, etc.
	Input can be a filepath or GLM string.
	'''
	tokens = _tokenizeGlm(inputStr, filePath)
	return _parseTokenList(tokens)


def write(inTree):
	''' Turn a feeder tree object into a GLM-formatted string. '''
	output = ''
	for key in inTree:
		output += _dictToString(inTree[key]) + '\n'
	return output


def sortedWrite(inTree):
	''' Write out a GLM from a tree, and order all tree objects by their key. 
	Sometimes Gridlab breaks if you rearrange a GLM.
	'''
	sortedKeys = sorted(inTree.keys(), key=int)
	output = ''
	try:
		for key in sortedKeys:
			# print inTree[key]
			output += _dictToString(inTree[key]) + '\n'
	except ValueError:
		raise Exception
	return output


def glmToOmd(glmPath, omdPath, attachFilePaths=[]):
	''' Read in a glm file and take a shot at writing an omd. '''
	tree = parse(glmPath, filePath=True)
	omd = copy.deepcopy(newFeederWireframe)
	omd['tree'] = tree
	# Add attachment files.
	for attPath in attachFilePaths:
		dirs, fname = os.path.split(attPath)
		with open(attPath) as f:
			omd['attachments'][fname] = f.read()
	with open(omdPath, 'w') as outFile:
		json.dump(omd, outFile, indent=4)


AMI_PLAYER_FILE = re.compile(r'player_[^/\\]+_[ABCS]\.csv(?:\.player)?')


def resolveAmiAttachments(tree, attachments):
	"""Return a copy matching older AMI attachments to their players' CSV filenames."""
	resolved = dict(attachments or {})
	legacy = [key for key in resolved if key.endswith('.player') and AMI_PLAYER_FILE.fullmatch(key)]
	if not legacy:
		return resolved
	files = {obj.get('file') for obj in tree.values() if obj.get('object') == 'player'}
	for key in legacy:
		# Older imports inserted '+' even for a signed var and appended
		# .player to the attachment key but not the player's file property.
		if isinstance(resolved[key], str):
			resolved[key] = resolved[key].replace('+-', '-').replace('++', '+')
		filename = key.removesuffix('.player')
		if filename in files and filename not in resolved:
			resolved[filename] = resolved[key]
			if key not in files:
				del resolved[key]
	return resolved


def writeAttachments(directory, attachments, tree=None):
	"""Write simulator text files. Saved map layers are structured data inside the OMD."""
	if tree is not None:
		attachments = resolveAmiAttachments(tree, attachments)
	root = Path(directory).resolve()
	paths = {}
	for name in attachments or ():
		if not isinstance(attachments[name], str):
			continue
		path = (root / name).resolve()
		if Path(name).is_absolute() or path == root or not path.is_relative_to(root):
			raise ValueError(f'Invalid feeder attachment path: {name!r}')
		paths[name] = path
	for name, path in paths.items():
		path.parent.mkdir(parents=True, exist_ok=True)
		path.write_text(attachments[name])


def omdToGlm(omdPath, outDir):
	''' Write an .omd to a .glm and associated files. '''
	# Read the omd
	with open(omdPath) as f:
		omd = json.load(f)
	# Write attachments and glm.
	writeAttachments(outDir, omd.get('attachments'), omd['tree'])
	# Write the glm.
	glmString = sortedWrite(omd['tree'])
	glmName = os.path.basename(omdPath)[0:-4] + '.glm'
	with open(os.path.join(outDir, glmName),'w') as glmFile:
		glmFile.write(glmString)


def chart(inTree, labels=False, neatoLayout=False, showPlot=False):
	''' Return a matplotlib chart of a feeder.'''
	nxG = treeToNxGraph(inTree)
	return latLonNxGraph(nxG, labels=labels, neatoLayout=neatoLayout, showPlot=showPlot)


def nameIndex(inTree):
	''' Return a dictionary mapping object names to keys in the tree.
	Massively speeds up searches if you need to do them more than once.
	'''
	return {inTree[key].get('name',''):key for key in inTree}


def getMaxKey(inTree):
	''' Find the largest key value in the tree. We need this because de-embedding causes noncontiguous keys. '''
	keys = [int(x) for x in inTree.keys()]
	return max(keys)


def insert(tree, gridlabdObject, index=None):
	''' Add an object to the tree; if index=None put it on the end.
	WARNING: the tree will be modified in-place. Consider making a copy.deepcopy of the original tree. '''
	# GLM keys are integers, JSON keys strings. Never create both 0 and "0":
	# serializing such a tree would silently overwrite one object.
	index = (getMaxKey(tree) + 1 if tree else 0) if index is None else int(index)
	while index in tree or str(index) in tree:
		key = index if index in tree else str(index)
		gridlabdObject, tree[key] = tree[key], gridlabdObject
		index += 1
	tree[index if isinstance(next(iter(tree), None), int) else str(index)] = gridlabdObject


def rekey(tree):
	"""Return consecutive string keys in numeric order for GLM or JSON trees."""
	return {str(i): tree[key] for i, key in enumerate(sorted(tree, key=int))}


def adjustTime(tree, simLength, simLengthUnits, simStartDate):
	''' Adjust a GLM clock and recorders to start/stop/step specified. '''
	# translate LengthUnits to minutes.
	if simLengthUnits == 'seconds':
		lengthInSeconds = simLength
		interval =  1
	elif simLengthUnits == 'minutes':
		lengthInSeconds = simLength * 60
		interval = 60
	elif simLengthUnits == 'hours':
		lengthInSeconds = 3600 * simLength
		interval = 3600
	elif simLengthUnits == 'days':
		lengthInSeconds = 86400 * simLength
		interval = 3600
	try: starttime = datetime.datetime.strptime(simStartDate, '%Y-%m-%d %H:%M:%S')
	except:	starttime = datetime.datetime.strptime(simStartDate, '%Y-%m-%d')
	stoptime = starttime + datetime.timedelta(seconds=lengthInSeconds)
	# alter the clocks and recorders:
	for x in tree:
		leaf = tree[x]
		if 'clock' in leaf:
			# Ick, Gridlabd wants time values wrapped in single quotes:
			leaf['starttime'] = "'" + str(starttime) + "'"
			# Apparently it needs timestamp=starttime. Gross! Bizarre!
			leaf['timestamp'] = "'" + str(starttime) + "'"
			leaf['stoptime'] = "'" + str(stoptime) + "'"
		elif 'object' in leaf and (leaf['object'] == 'recorder' or leaf['object'] == 'collector'):
			leaf['interval'] = str(interval)
			# We're trying limitless for the time being.
			# leaf['limit'] = str(simLength)
			# Also, set the file since we're already inside this data structure.
			if leaf.get('file') == 'meterRecorder_XXX.csv':
				leaf['file'] = 'meterRecorder_' + leaf['name'] + '.csv'
		else:
			# GLM directives may use the parsed argument or the direct #set form.
			for field in ('argument', '#set'):
				if str(leaf.get(field, '')).partition('=')[0].strip() == 'minimum_timestep':
					leaf[field] = 'minimum_timestep=' + str(interval)


def fullyDeEmbed(glmTree):
	''' Take any embedded objects in a GLM and make them top-level objects.

	Example, turns the tree that looks this:
		object house {name myhouse; object ZIPload {inductance bigind; power newpower;}; size 234sqft;}; 

	Into this:
		object house {name myhouse; ZIPload newZIP; size 234sqft;}; 
		object ZIPload {name newZIP; inductance bigind; power newpower;};
	'''
	lenDiff = 1
	while lenDiff != 0:
		currLen = len(glmTree)
		_deEmbedOnce(glmTree)
		lenDiff = len(glmTree) - currLen


def _mergeContigLinesOnce(tree):
	# TODO: Check for switches that prevent valid reduction opportunities
	"""
	Internal helper for feeder merge contig lines once processing.
	"""
	n2k = nameIndex(tree)
	treecopy = tree.copy()
	removedNames = []
	while treecopy:
		o = treecopy.popitem() # destructively iterate through treecopy
		o = o[1]
		if o.get('name') in removedNames:
			continue
		if (not 'to' in o):
			continue
		top = o
		node = tree[n2k[o['to']]] # get downstream node
		# Only a passive junction can disappear when joining two line segments.
		if node.get('object') != 'node' or node.get('bustype') in ('SWING', 'SWING_PQ', 'PV'):
			continue
		# Check that no other objects are attached to this node
		allBottoms = [x for x in tree.values() if (
			x.get('from', None) == node['name'] 
			or x.get('parent', None) == node['name']
			or x.get('to', None) == node['name']
			) and not x == o]
		if len(allBottoms) != 1:
			continue
		bottom = allBottoms[0]
		if bottom.get('from') != node['name'] or top.get('phases') != bottom.get('phases'):
			continue
		if (top.get('configuration','NTC') == bottom.get('configuration','NBC')) and ('length' in top) and ('length' in bottom):
			# delete node and bottom line. Make top line length = sum of both lines. Connect the new bottom.
			newLen = float(top['length']) + float(bottom['length']) # get the new length
			removedNames.append(bottom['name'])
			topTree = tree[n2k[o['name']]]
			topTree['length'] = str(newLen)
			topTree['to'] = bottom['to']
			del tree[n2k[node['name']]]
			del tree[n2k[bottom['name']]]
	#for x in removedNames: # DEBUG
	#	print(x)  # DEBUG


def mergeContigLines(tree):
	''' merge all lines that are across nodes and have the same config
	topline --to-> node <-from-- bottomline'''
	removedKeys = 1
	while removedKeys != 0:
		treeKeys = len(tree.keys())
		_mergeContigLinesOnce(tree)
		removedKeys = treeKeys - len(tree.keys())
	

def attachRecorders(tree, recorderType, keyToJoin, valueToJoin):
	''' Walk through a tree an and attach Gridlab recorders to the indicated type of node.'''
	# HACK: the biggestKey assumption only works for a flat tree or one that has a flat node for the last item...
	biggestKey = sorted([int(key) for key in tree.keys()])[-1] + 1
	# Types of recorders we can attach:
	recorders = {	'Regulator':{'interval':'1', 'parent':'X', 'object':'recorder', 'limit':'0', 'file':'Regulator_Y.csv', 'property':'tap_A,tap_B,tap_C,power_in_A.real,power_in_A.imag,power_in_B.real,power_in_B.imag,power_in_C.real,power_in_C.imag,power_in.real,power_in.imag,phases'},
					'Voltage':{'interval':'1', 'parent':'X', 'object':'recorder', 'limit':'0', 'file':'Voltage_Y.csv', 'property':'voltage_1.real,voltage_1.imag,voltage_2.real,voltage_2.imag,voltage_12.real,voltage_12.imag'},
					'Capacitor':{'interval':'1', 'parent':'X', 'object':'recorder', 'limit':'0', 'file':'Capacitor_Y.csv', 'property':'switchA,switchB,switchC,phases'},
					'Climate':{'interval':'1', 'parent':'X', 'object':'recorder', 'limit':'0', 'file':'climate.csv', 'property':'temperature,solar_direct,wind_speed,rainfall,snowdepth,solar_global'},
					'Inverter':{'interval':'1', 'parent':'X', 'object':'recorder', 'limit':'0', 'file':'inverter_Y.csv', 'property':'power_A.real,power_A.imag,power_B.real,power_B.imag,power_C.real,power_C.imag,VA_Out.real'},
					'Windmill':{'interval':'1', 'parent':'X', 'object':'recorder', 'limit':'0', 'file':'windmill_Y.csv', 'property':'voltage_A.real,voltage_A.imag,voltage_B.real,voltage_B.imag,voltage_C.real,voltage_C.imag,current_A.real,current_A.imag,current_B.real,current_B.imag,current_C.real,current_C.imag'},
					'CollectorVoltage':{'interval':'1', 'object':'collector', 'limit':'0', 'file':'VoltageJiggle.csv', 'group':'class=triplex_meter', 'property':'min(voltage_12.mag),mean(voltage_12.mag),max(voltage_12.mag),std(voltage_12.mag)'},
					'OverheadLosses':{'group':'class=overhead_line', 'interval':'1', 'object':'collector', 'limit':'0', 'file':'OverheadLosses.csv', 'property':'sum(power_losses_A.real),sum(power_losses_A.imag),sum(power_losses_B.real),sum(power_losses_B.imag),sum(power_losses_C.real),sum(power_losses_C.imag)'},
					'UndergroundLosses':{'group':'class=underground_line', 'interval':'1', 'object':'collector', 'limit':'0', 'file':'UndergroundLosses.csv', 'property':'sum(power_losses_A.real),sum(power_losses_A.imag),sum(power_losses_B.real),sum(power_losses_B.imag),sum(power_losses_C.real),sum(power_losses_C.imag)'},
					'TriplexLosses':{'group':'class=triplex_line', 'interval':'1', 'object':'collector', 'limit':'0', 'file':'TriplexLosses.csv', 'property':'sum(power_losses_A.real),sum(power_losses_A.imag),sum(power_losses_B.real),sum(power_losses_B.imag),sum(power_losses_C.real),sum(power_losses_C.imag)'},
					'TransformerLosses':{'group':'class=transformer', 'interval':'1', 'object':'collector', 'limit':'0', 'file':'TransformerLosses.csv', 'property':'sum(power_losses_A.real),sum(power_losses_A.imag),sum(power_losses_B.real),sum(power_losses_B.imag),sum(power_losses_C.real),sum(power_losses_C.imag)'}
				}
	# If the recorder doesn't have a parent don't walk the tree:
	if 'parent' not in recorders[recorderType]:
		# What class of objects are we trying to attach to?
		objectSet = set([tree[x]['object'] for x in tree.keys() if 'object' in tree[x]])
		groupClass = recorders[recorderType]['group'][6:]
		# Only attach if the right objects are there: 
		if groupClass in objectSet:
			newLeaf = copy.copy(recorders[recorderType])
			tree[biggestKey] = newLeaf
			biggestKey += 1
	# Walk the tree. Don't worry about a recursive walk (yet).
	staticTree = copy.copy(tree)
	for key in staticTree:
		leaf = staticTree[key]
		if keyToJoin in leaf and 'name' in leaf:
			parentObject = leaf['name']
			if leaf[keyToJoin] == valueToJoin:
				# DEBUG:print 'just joined ' + parentObject
				newLeaf = copy.copy(recorders[recorderType])
				newLeaf['parent'] = parentObject
				newLeaf['file'] = recorderType + '_' + parentObject + '.csv'
				tree[biggestKey] = newLeaf
				biggestKey += 1


def groupSwingKids(tree):
	"""Group SWING links by class and by which terminal is at the substation."""
	swings = {ob['name'].strip("'\"") for ob in tree.values() if ob.get('bustype') == 'SWING'}
	groups = {}
	for ob in tree.values():
		if 'from' not in ob or 'to' not in ob:
			continue
		start = ob['from'].strip("'\"") in swings
		end = ob['to'].strip("'\"") in swings
		if not start and not end:
			continue
		ob['groupid'] = 'swingKids' if start else 'swingKidsReverse'
		groups[ob['object'], ob['groupid']] = 'power_in' if start else 'power_out'

	existing = {(ob.get('group'), ob.get('file')) for ob in tree.values() if ob.get('object') == 'collector'}
	for (kind, groupid), power in groups.items():
		group = f'class={kind} AND groupid={groupid}'
		prefix = 'SwingKids_' if power == 'power_in' else 'SwingKids_reverse_'
		filename = prefix + kind + '.csv'
		if (group, filename) not in existing:
			tree[getMaxKey(tree) + 1] = {
				'interval': '1', 'object': 'collector', 'limit': '0', 'group': group,
				'file': filename, 'property': f'sum({power}.real),sum({power}.imag)'
			}


def removeNumberRefs(tree):
	''' Mutate a tree to remove the number ref names like "node:13".
	Replaces them with regular names and fixes all the references. '''
	# Generate map subValName -> Key
	subValToKeys = {}
	for key in tree.keys():
		obj = tree[key]
		for sub_key in obj:
			val = obj[sub_key]
			if type(val) is dict:
				continue # avoid sub-dicts.
			if val in subValToKeys:
				subValToKeys[val].append(key)
			else:
				subValToKeys[val] = [key]
	# Rewrite the references.
	for key in tree.keys():
		obj = tree[key]
		obType = obj.get('object','')
		if ':' in obType:
			# If it's missing a name, give it one.
			goodType = obType[0:obType.find(':')]
			if 'name' not in obj:
				goodName = obType.replace(':', '_')
				obj['name'] = goodName
			else:
				goodName = obj['name']
			obj['object'] = goodType
			# Rewrite all the bad obj:number references
			badRefs = subValToKeys.get(obType,[])
			for key in badRefs:
				for subkey in tree[key]:
					val = tree[key][subkey]
					if val == obType and subkey != 'object':
						tree[key][subkey] = goodName

def findParentCoords(inTree, item, defaultCoords):
	"""
	Find the parent coords that satisfies this workflow's search criteria.
	"""
	nameRefTree = {}
	for key in inTree:
		itemOb = inTree[key]
		if 'name' in itemOb.keys():
			itemName = itemOb['name']
			nameRefTree[itemName] = key

	if 'parent' in item.keys():
		parentName = item['parent']
		#check to see if the parent object is in nameRefTree
		if parentName in nameRefTree.keys():
			parentKey = nameRefTree[parentName]
			parentItem = inTree[parentKey]
			try:
				parentCoords = (float(parentItem['latitude']), float(parentItem['longitude']))
				print("Coordinates found for " + parentName + ", parent of " + item['name'] + " : " + str(parentCoords))
			except KeyError:
				print("No coordinates for " + parentName + ", parent of " + item['name'] + ", looking for parent coordinates now...")
				parentCoords = findParentCoords(inTree, parentItem, defaultCoords)
		else:
			print(parentName + ", parent of " + item['name'] + ", was not found in nameRefTree, assigning default coordinates.")
			parentCoords = defaultCoords
	elif 'from' in item.keys():
		#case in which the parent of an object is an edge (transformers are represented this way sometimes)
		fromName = item['from']
		if fromName in nameRefTree.keys():
			fromKey = nameRefTree[fromName]
			fromItem = inTree[fromKey]
			try:
				parentCoords = (float(fromItem['latitude']), float(fromItem['longitude']))
				print("Coordinates found for " + fromName + ", \"from\" of " + item['name'] + " : " + str(parentCoords))
			except KeyError:
				print("No coordinates for " + fromName + ", \"from\" of " + item['name'] + ", looking for parent coordinates now...")
				parentCoords = findParentCoords(inTree, fromItem, defaultCoords)
	else:
		print("No parent found for " + item['name'] + ", assigning default coordinates.")
		parentCoords = defaultCoords
	return parentCoords

def calcDefaultCoords(inTree):
	"""
	Calculate default coords for this analysis.
	"""
	lats = []
	lons = []
	for key in inTree:
		item = inTree[key]
		if 'latitude' in item.keys():
			lats.append(float(item['latitude']))
		if 'longitude' in item.keys():
			lons.append(float(item['longitude']))
	if len(lats) != 0:
		latitude_min = min(lats)
		latitude_max = max(lats)
	else:
		latitude_min = 0.0
		latitude_max = 0.0
	if len(lons) != 0:
		longitude_min = min(lons)
		longitude_max = max(lons)
	else:
		longitude_min = 0.0
		longitude_max = 0.0
	return (latitude_max, longitude_min)

def treeToNxGraph(inTree, digraph=False):
	''' Convert feeder tree to networkx graph. If digraph then make it a directed graph. '''
	if digraph:
		outGraph = nx.DiGraph()
	else:
		outGraph = nx.Graph()
	#TODO: make default coordinates change slightly each time they are assigned to a node to prevent multiple location-less nodes to just be stacked on top of each other
	defaultCoords = calcDefaultCoords(inTree)
	for key in inTree:
		item = inTree[key]
		# Unnamed links still connect their endpoints. Use the same name as
		# the OpenDSS converter without changing the source feeder.
		if 'from' in item and 'to' in item and 'name' not in item:
			item = dict(item, name=f"{item['object']}_{key}")
		if 'name' in item.keys():
			item_name = item['name']
			if 'parent' in item.keys():
				# add edge and node for an object with a parent.
				outGraph.add_edge(item_name, item['parent'], type='parentChild', phases=1)
				# set all attributes.
				for k in item:
					outGraph.nodes[item_name][k] = item[k]
				outGraph.nodes[item_name]['type'] = item['object']
				# Note that houses attached without coordinates won't have lat/lon values, so this try is a workaround.
				try:
					outGraph.nodes[item_name]['pos'] = (float(item['latitude']), float(item['longitude']))
				except KeyError:
					#if the grid object doesn't have a lat/lon, give it a lat/lon close or same to that of its parent if it has one
					print("No coordinates found for " + item_name + ", looking for parent coordinates now...")
					outGraph.nodes[item_name]['pos'] = findParentCoords(inTree, item, defaultCoords)
				except:
					outGraph.nodes[item_name]['pos'] = defaultCoords
			elif 'from' in item.keys():
				# add an edge for an edge-type object
				myPhase = _phaseCount(item.get('phases','AN'))
				outGraph.add_edge(item['from'], item['to'], name=item.get('name',''), type=item['object'], phases=myPhase)
				for k in item:
					outGraph.edges[(item['from'], item['to'])][k] = item[k]
			elif item_name in outGraph:
				# Edge already led to node's addition, so just set the attributes:
				outGraph.nodes[item_name]['type'] = item['object']
				for k in item:
					outGraph.nodes[item_name][k] = item[k]
			else:
				# else must be a node, so add it.
				outGraph.add_node(item_name, type=item['object'])
				for k in item:
					outGraph.nodes[item_name][k] = item[k]
			if 'latitude' in item.keys() and 'longitude' in item.keys():
				# Ignore lines that have "latitude" and "longitude" properties
				if 'from' not in item.keys():
					try:
						outGraph.nodes[item_name]['pos'] = (float(item['latitude']), float(item['longitude'])) 
					except:
						outGraph.nodes[item_name]['pos'] = defaultCoords
	return outGraph

def latLonNxGraph(inGraph, labels=False, neatoLayout=False, showPlot=False):
	''' Draw a networkx graph representing a feeder.'''
	# Be quiet Matplotlib.
	# warnings.filterwarnings("ignore",category=matplotlib.cbook.mplDeprecation)
	# Set up figure.
	plt.axis('off')
	plt.tight_layout()
	plt.gca().invert_yaxis()
	plt.gca().set_aspect('equal')
	# Layout the graph via GraphViz neato. Handy if there's no lat/lon data.
	if neatoLayout:
		# HACK: work on a new graph without attributes because graphViz tries to read attrs.
		cleanG = nx.Graph(inGraph.edges()) # Return a list of edges
		# HACK2: might miss nodes without edges without the following.
		cleanG.add_nodes_from(inGraph)
		# pos = nx.nx_agraph.graphviz_layout(cleanG, prog='neato')
		pos = nx.kamada_kawai_layout(cleanG)
		pos = {k:(1000 * pos[k][0],1000 * pos[k][1]) for k in pos} # get out of array notation
	else:
		pos = {n: inGraph.nodes[n].get('pos', (0, 0)) for n in inGraph}
	# Draw all the edges.
	edge_styles = {'parentChild': 'dotted', 'underground_line': 'dashed'}
	for e in inGraph.edges():
		eType = inGraph.edges[e[0], e[1]].get('type', 'underground_line')
		ePhases = inGraph.edges[e[0], e[1]].get('phases', 1)
		standArgs = {
			'edgelist': [e],
			'edge_color': _obToCol(eType),
			'width': 2,
			'style': edge_styles.get(eType, 'solid')
		}
		if ePhases == 3:
			standArgs.update({'width': 5})
			nx.draw_networkx_edges(inGraph, pos, **standArgs)
			standArgs.update({'width': 3, 'edge_color': 'white'})
			nx.draw_networkx_edges(inGraph, pos, **standArgs)
			standArgs.update({'width': 1, 'edge_color': _obToCol(eType)})
			nx.draw_networkx_edges(inGraph, pos, **standArgs)
		if ePhases == 2:
			standArgs.update({'width': 3})
			nx.draw_networkx_edges(inGraph, pos, **standArgs)
			standArgs.update({'width': 1, 'edge_color': 'white'})
			nx.draw_networkx_edges(inGraph, pos, **standArgs)
		else:
			nx.draw_networkx_edges(inGraph, pos, **standArgs)
	# Draw nodes and optional labels.
	nx.draw_networkx_nodes(
		inGraph,
		pos,
		nodelist=list(pos.keys()),
		node_color=[_obToCol(inGraph.nodes[n].get('type', 'underground_line')) for n in inGraph],
		linewidths=0,
	 	node_size=40
	)
	if labels:
		nx.draw_networkx_labels(
			inGraph,
			pos,
			font_color='black',
			font_weight='bold',
			font_size=0.25
		)
	if showPlot:
		plt.show()


def _tokenizeGlm(inputStr, filePath=True):
	''' Turn a GLM file/string into a linked list of tokens.

	E.g. turn a string like this:
	clock {clockey valley;};
	object house {name myhouse; object ZIPload {inductance bigind; power newpower;}; size 234sqft;}; 

	Into a Python list like this:
	['clock','{','clockey','valley','}','object','house','{','name','myhouse',';',
		'object','ZIPload','{','inductance','bigind',';','power','newpower','}','size','234sqft','}']
	'''
	if filePath:
		with open(inputStr,'r') as glmFile:
			data = glmFile.read()
	else:
		data = inputStr

	# A delimiter or comment marker inside a quoted GLM value is literal.
	# Keep quoted values intact, including whitespace and escaped quotes.
	pattern = r'''(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|/(?!/)|[^\s;{}"'/])+|//[^\r\n]*|[;{}]'''
	# Directives can end at a newline without a semicolon, as in ieee-13-loaded.glm.
	tokens = []
	for line in data.splitlines():
		parts = [t for t in re.findall(pattern, line) if not t.startswith('//')]
		if parts and parts[0] in ('#set', '#define', '#include') and parts[-1] != ';':
			parts.append(';')
		tokens.extend(parts)
	return tokens


def _parseTokenList(tokenList):
	''' Given a list of tokens from a GLM, parse those into a tree data structure. '''
	def currentLeafAdd(key, value):
		# Helper function to add to the current leaf we're visiting.
		current = tree
		for x in guidStack:
			current = current[x]
		current[key] = value
	def listToString(listIn):
		# Helper function to turn a list of strings into one string with some decent formatting.
		return ' '.join(listIn[1:-1])
	# Tree variables.
	tree = {}
	guid = 0
	guidStack = []
	# Pop off a full token, put it on the tree, rinse, repeat.
	tokens = deque(tokenList)
	while tokens:
		# Pop, then keep going until we have a full token (i.e. 'object house', not just 'object')
		fullToken = []
		while fullToken == [] or fullToken[-1] not in ['{',';','}']:
			if not tokens:
				raise ValueError(f'Incomplete GLM statement starting with {fullToken[0]!r}.')
			fullToken.append(tokens.popleft())
		# Work with what we've collected.
		if fullToken[-1] == ';':
			# Special case when we have zero-attribute items (like #include, #set, module).
			if guidStack == [] and fullToken != [';']:
				tree[guid] = {'omftype':fullToken[0],'argument':listToString(fullToken)}
				guid += 1
			# We process if it isn't the empty token (';')
			elif len(fullToken) > 1:
				currentLeafAdd(fullToken[0],listToString(fullToken))
		elif fullToken[-1] == '}':
			if len(fullToken) > 1:
				currentLeafAdd(fullToken[0],listToString(fullToken))
			try:
				# Need try in case of zero length stack.
				guidStack.pop()
			except:
				pass
		elif fullToken[0] == 'schedule':
			# A schedule can group its seasonal and weekday rules in inner blocks.
			depth = 1
			while depth:
				if not tokens:
					raise ValueError(f'Unclosed GLM schedule {fullToken[1]!r}.')
				token = tokens.popleft()
				fullToken.append(token)
				if token == '{':
					depth += 1
				elif token == '}':
					depth -= 1
			tree[guid] = {'object':'schedule','name':fullToken[1], 'cron':' '.join(fullToken[3:-1])}
			guid += 1
		elif fullToken[0] == 'class':
			# Special code for the weirdo class objects:
			while fullToken[-1] not in ['}']:
				fullToken.append(tokens.popleft())
			tree[guid] = {'omftype':'class ' + fullToken[1],'argument':'{\n\t' + ' '.join(fullToken[3:-2]) + ';\n}'}
			guid += 1
		elif fullToken[-1] == '{':
			currentLeafAdd(guid,{})
			guidStack.append(guid)
			guid += 1
			# Wrapping this currentLeafAdd is defensive coding so we don't crash on malformed glms.
			if len(fullToken) > 1:
				# Do we have a clock/object or else an embedded configuration object?
				if len(fullToken) < 4:
					currentLeafAdd(fullToken[0],fullToken[-2])
				else:
					currentLeafAdd('omfEmbeddedConfigObject', fullToken[0] + ' ' + listToString(fullToken))
	return tree


def _gatherKeyValues(inDict, keyToAvoid):
	''' Helper function: put key/value pairs for objects into the format Gridlab needs. '''
	otherKeyValues = ''
	for key in inDict:
		if type(inDict[key]) is dict:
			# WARNING: RECURSION HERE
			otherKeyValues += _dictToString(inDict[key])
		elif key != keyToAvoid:
			if key == 'comment':
				otherKeyValues += (inDict[key] + '\n')
			elif key == 'name' or key == 'parent':
				if len(inDict[key]) <= 62:
					otherKeyValues += ('\t' + key + ' ' + str(inDict[key]) + ';\n')
				else:
					warnings.warn("{:s} argument is longer that 64 characters. Truncating.".format(key), RuntimeWarning)
					otherKeyValues += ('\t' + key + ' ' + str(inDict[key])[0:62] + '; // truncated from {:s}\n'.format(inDict[key]))
			else:
				otherKeyValues += ('\t' + key + ' ' + str(inDict[key]) + ';\n')
	return otherKeyValues


def _dictToString(inDict):
	''' Helper function: given a single dict representing a GLM object, concatenate it into a string. '''
	# Handle the different types of dictionaries that are leafs of the tree root:
	if 'omftype' in inDict:
		return inDict['omftype'] + ' ' + inDict['argument'] + ';'
	elif 'module' in inDict:
		# GridLAB-D stops on a module block that holds latitude or longitude, which the circuit editor gives module entries.
		return 'module ' + inDict['module'] + ' {\n' + _gatherKeyValues({k: v for k, v in inDict.items() if k not in ('latitude', 'longitude')}, 'module') + '};\n'
	elif 'clock' in inDict:
		## This object has known property order issues writing it out explicitly
		clock_string = 'clock {\n'
		timezone = inDict.get('timezone')
		if timezone is not None:
			clock_string += '\ttimezone ' + timezone + ';\n'
		else:
			warnings.warn('clock object did not have a timezone property', RuntimeWarning)
		start = 'starttime' if 'starttime' in inDict else 'timestamp'
		for key in (start, 'stoptime'):
			if key in inDict:
				clock_string += f'\t{key} {inDict[key]};\n'
		return clock_string + '};\n'
	elif 'object' in inDict and inDict['object'] == 'schedule':
		return 'schedule ' + inDict['name'] + ' {\n' + inDict['cron'] + '\n};\n'
	elif 'object' in inDict:
		return 'object ' + inDict['object'] + ' {\n' + _gatherKeyValues(inDict, 'object') + '};\n'
	elif 'omfEmbeddedConfigObject' in inDict:
		return inDict['omfEmbeddedConfigObject'] + ' {\n' + _gatherKeyValues(inDict, 'omfEmbeddedConfigObject') + '};\n'
	elif '#include' in inDict:
		return '#include ' + '"' + inDict['#include'] + '"' + '\n'
	elif '#define' in inDict:
		return '#define ' + inDict['#define'] + '\n'
	elif '#set' in inDict:
		return '#set ' + inDict['#set'] + '\n'
	elif inDict.get('class') == 'player':
		# Older calibrated OMDs store one type and name per declared property.
		if 'double' in inDict:
			fields = [('double', inDict['double'])]
		else:
			types, names = inDict.get('variable_types'), inDict.get('variable_names')
			if not isinstance(types, list) or not isinstance(names, list) or not types or len(types) != len(names):
				raise ValueError('A player class needs a type and name for each property.')
			fields = zip(types, names)
		return 'class player {\n' + ''.join(f'\t{kind} {name};\n' for kind, name in fields) + '};\n'
	# elif 'collector' in inDict and 'group' in inDict and inDict['group'] =='class=ZIPload':
	# 	return 'object' + ' ' + inDict['object'] + ' {\n' + '	' + 'name' + ' ' + 'collector_ZIPloads' + ';'+'\n' +'group' + ' ' + inDict['group']+';'+'\n'+'property' +' '+inDict['property']+';'+'\n'+'interval'+' '+inDict['interval']+';'+'\n'+'file'+' '+inDict['file']+'\n};\n'


def _deEmbedOnce(glmTree):
	''' Take all objects nested inside top-level objects and move them to the top level.
	Note that this function only removes things embedded one level deep. The fullyDeEmbed runs this until
	it can't deEmbed any more. 
	'''
	for parentKey, parent in list(glmTree.items()):
		for childKey, child in list(parent.items()):
			if not isinstance(child, dict):
				continue
			if 'object' in child:
				child['parent'] = parent['name']
				if 'name' not in child:
					child['name'] = parent['name'] + child['object'] + str(childKey)
			elif 'omfEmbeddedConfigObject' in child:
				parts = child.pop('omfEmbeddedConfigObject').split()
				propertyName, kind = parts[0], parts[2]
				child['object'] = kind
				if 'name' not in child:
					child['name'] = parent['name'] + kind + str(childKey)
				parent[propertyName] = child['name']
			else:
				continue
			# Embedded keys may already be occupied after an OMD editor reorders objects.
			key = int(childKey)
			while key in glmTree or str(key) in glmTree:
				key += 1
			glmTree[str(key) if isinstance(parentKey, str) else key] = parent.pop(childKey)


def _phaseCount(phaseString):
	''' Return number of phases not including neutrals. '''
	return sum([phaseString.lower().count(x) for x in ['a','b','c']])


def _obToCol(obStr):
	''' Graph drawing helper to color by node/edge type. '''
	obToColor = {'node':'gray',
		'house':'#3366FF',
		'load':'#3366FF',
		'ZIPload':'#66CCFF',
		'waterheater':'#66CCFF',
		'triplex_meter':'#FF6600',
		'triplex_node':'#FFCC00',
		'gridNode':'#CC0000',
		'swingNode':'hotpink',
		'parentChild':'gray',
		'underground_line':'black'}
	return obToColor.get(obStr,'black')


def _tests():
	# Parser Test
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	tokens = ['clock','{','clockey','valley','}','object','house','{','name','myhouse',';',
		'object','ZIPload','{','inductance','bigind',';','power','newpower','}','size','234sqft','}']
	obType = type(_parseTokenList(tokens))
	print('Parsed tokens into object of type:', obType)
	assert obType is dict
	# GLM parsing test.
	smsTree = parse(os.path.join(omf.omfDir, 'static/examples/feeders/simple-market-system.glm'), filePath=True)
	keyLen = len(smsTree.keys())
	print('Parsed a test glm file with', keyLen, 'keys.')
	assert keyLen == 41
	# Recorder Attachment Test
	with open(os.path.join(omf.omfDir, 'static/publicFeeders/Olin Barre Geo.omd')) as inFile:
		tree = json.load(inFile)['tree']
	attachRecorders(tree, 'Regulator', 'object', 'regulator')
	attachRecorders(tree, 'Voltage', 'object', 'node')
	print('All the objects after recorder attach: ', set([ob.get('object','') for ob in tree.values()]))
	# Testing The De-Embedding
	with open(os.path.join(omf.omfDir, 'static/examples/feeders/ieee-13-embedded-residential-loads.omd')) as inFile:
		tree = json.load(inFile)['tree']
	fullyDeEmbed(tree)
	embeddedDicts = 0
	for ob in tree.values():
		for subOb in ob.values():
			if type(subOb) == 'dict':
				embeddedDicts += 1
	print('Number of objects still embedded:', embeddedDicts)
	assert embeddedDicts == 0, 'Some objects failed to disembed.'
	# groupSwingKids test
	with open(os.path.join(omf.omfDir, 'static/publicFeeders/13 Node Ref Feeder Flat.omd')) as inFile:
		tree = json.load(inFile)['tree']
	groupSwingKids(tree)
	for ob in tree.values():
		if ob.get('object','') == 'collector':
			print('Swing collector:', ob)
	# Time Adjustment Test
	with open(os.path.join(omf.omfDir, 'static/publicFeeders/Simple Market System.omd')) as inFile:
		tree = json.load(inFile)['tree']
	adjustTime(tree, 100, 'hours', '2000-09-01')
	for ob in tree.values():
		if ob.get('object','') in ['recorder','collector']:
			print('Time-adjusted collector:', ob)
	# Graph Test
	with open(os.path.join(omf.omfDir, 'static/publicFeeders/Olin Barre Geo.omd')) as inFile:
		tree = json.load(inFile)['tree']
	nxG = treeToNxGraph(tree)
	x = latLonNxGraph(nxG)

	# Contig line merging test
	#with open(os.path.join(omf.omfDir, 'static/publicFeeders/Olin Barre Geo.omd')) as inFile:
	#	tree = json.load(inFile)['tree']	
	oldsz = len(tree)
	#from omf import distNetViz
	#distNetViz.viz_mem(tree, open_file=True, forceLayout=True)
	mergeContigLines(tree)
	#dump(tree, 'Olin Barre Geo reduced.glm')
	newsz = len(tree)
	print ('Objects removed: %s (of %s). Percent reduction: %s.'%(oldsz, oldsz-newsz, (oldsz-newsz)*100/oldsz))
	

if __name__ == '__main__':
	_tests()
