"""
Read, write, convert, transform, and analyze OMF distribution feeder models represented
as GridLAB-D files, OpenDSS files, and OMF feeder trees.
"""

import datetime, copy, os, re, warnings, json, platform
from collections import deque
from pathlib import Path
import networkx as nx
import omf
from omf.solvers._layout import schematic_layout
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
	''' Turn a feeder tree object into a GLM-formatted string. Raises ValueError, naming the object and property, for anything
	outside the GLM forms that _dictToString checks. '''
	output = ''
	for key in inTree:
		output += _entryText(inTree[key]) + '\n'
	return output


def checkTree(inTree):
	''' Raise ValueError, as write would, when the tree holds anything that the GLM writer refuses, so that an import can
	refuse a feeder before it is stored. '''
	write(inTree)


def sortedWrite(inTree):
	''' Write out a GLM from a tree, and order all tree objects by their key.
	Sometimes Gridlab breaks if you rearrange a GLM. Raises ValueError, as write does.
	'''
	sortedKeys = sorted(inTree.keys(), key=int)
	output = ''
	for key in sortedKeys:
		output += _entryText(inTree[key]) + '\n'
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
	"""Write simulator text files. Saved map layers are structured data inside the OMD.
	An attachment may not have the name of a file that GridLAB-D reads on its own from the folder it runs in. With a tree, the
	directory is about to run it, so also check that the directory holds no such file and check every GLM file the tree
	#includes from it, since GridLAB-D runs that as part of the model. Raises ValueError naming the file."""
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
		if _ENGINE_FILE.fullmatch(path.name):
			raise ValueError(f'Refusing feeder attachment {name!r}: GridLAB-D would read a file with that name as its own '
				'configuration, library or table.')
		paths[name] = path
	for name, path in paths.items():
		path.parent.mkdir(parents=True, exist_ok=True)
		path.write_text(attachments[name])
	if tree is not None:
		checkRunFolder(root)
		checkIncludedFiles(tree, root)


def checkRunFolder(directory):
	''' Raise ValueError if the folder that GridLAB-D is about to run in, or a folder in it, holds a file with the name of one
	that GridLAB-D reads on its own, such as a gridlabd.conf whose macros GridLAB-D 4.0 runs or a module library. A model's
	folder can hold files that its users uploaded or saved. '''
	for folder, _, names in os.walk(directory):
		for name in names:
			if _ENGINE_FILE.fullmatch(name):
				found = os.path.relpath(os.path.join(folder, name), directory)
				raise ValueError(f'Refusing to run GridLAB-D in a folder that holds {found!r}: GridLAB-D would read a file with '
					'that name as its own configuration, library or table. Remove it from the model.')


def checkIncludedFiles(tree, directory):
	''' Check each GLM file that the tree's #include statements, and theirs in turn, name in the directory, such as a feeder's
	schedules.glm attachment. GridLAB-D reads an included file as part of the model, so it must hold only what the GLM writer
	itself would write. Raises ValueError naming the file and the statement. A file the directory lacks is GridLAB-D's own
	library file or a missing one, which GridLAB-D reports. '''
	root = Path(directory).resolve()
	pending = [('the feeder', name) for name in _includedNames(tree)]
	seen = set()
	while pending:
		source, name = pending.pop()
		_checkIncludeName(f'#include in {source}', name)
		if name in seen:
			continue
		seen.add(name)
		path = root / name
		if not path.is_file():
			continue
		# Read the line ends as they are: GridLAB-D does not treat a lone carriage return as one.
		with open(path, errors='replace', newline='') as handle:
			text = handle.read()
		label = f'included file {name!r}'
		if _LINE_BREAKS.search(text.replace('\r\n', '\n')):
			_refuse(label, 'it holds a control character or a line break other than a newline, where GridLAB-D and OMF would '
				'see different lines')
		_checkLines(label, text)
		# GridLAB-D acts on a macro at the start of any line, so check the raw lines as well as the parsed statements.
		for line in text.splitlines():
			stripped = line.strip()
			if stripped.startswith('#'):
				_checkDirectiveLine(label, stripped)
			elif '"' in line or "'" in line:
				# OMF's reader treats quotes differently from GridLAB-D's, which could see statements that OMF's does not.
				_refuse(label, 'it holds quotes outside #include; an included file may hold only schedules and other '
					'statements without them')
		if '$' in text or '\\' in text or '`' in text:
			_refuse(label, 'it holds $, a backslash or a backtick, which GridLAB-D would expand')
		try:
			included = parse(text, False)
		except Exception as error:
			_refuse(label, f'it is not a GLM file OMF can check ({error})')
		try:
			write(included)
		except ValueError as error:
			raise ValueError(f'In {label}: {error}') from None
		pending.extend((label, child) for child in _includedNames(included))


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
	# Use a schematic layout when geographic coordinates are unavailable.
	if neatoLayout:
		pos = schematic_layout(inGraph)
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


# GridLAB-D runs a GLM as a program. A macro such as #system or #start runs a shell command, GridLAB-D 4.0 runs the command in
# a script statement, #include reads more GLM, #set and #define can point globals such as savefile at any path, a class body
# can hold code to compile, and ${...} expands environment variables. A stored feeder tree can come from any GLM upload or
# editor save, so the writer emits only the statements below, with names and values that cannot end their statement or start
# another, and raises ValueError for anything else. These are the forms in the feeders and GLM files OMF ships and its models
# write, plus a few simulation settings.
_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
# Property names, with dotted parts such as panel.energy. OpenDSS trees, which OMF stores in the same form, also use the !
# and % of !CMD and %r, and a few bundled trees have a key with a space. None of these characters can end a statement.
_PROPERTY = re.compile(r'[A-Za-z_%!][A-Za-z0-9_.%!]*(?: [A-Za-z0-9_.%!]+)*')
# A class, optionally after its module and with an object id, as in node:76. An OpenDSS tree's !CMD and double-quoted types
# are a syntax error to GridLAB-D, which then stops before it runs anything.
_OBJECT_TYPE = re.compile(r'(")?!?[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)?(?::[0-9.]*)?(?(1)")')
_EMBEDDED = re.compile(r'[A-Za-z_][A-Za-z0-9_.]* object [A-Za-z_][A-Za-z0-9_]*(?::[0-9.]*)?')
_SCHEDULE_NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_.:-]*')
_CRON = re.compile(r'[A-Za-z0-9_ \t*,./;{}+-]*')
# Only .glm files: GridLAB-D also lists an included .c, .cpp, .h or extensionless file as source for the classes it compiles.
_INCLUDE = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_. +-]*\.glm')
_GLOBAL = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)=([A-Za-z0-9_.+%#=, -]*)')
# GridLAB-D formats numbers with printf and these globals, so allow only number and character conversions with short widths.
_FORMAT_CONVERSION = re.compile(r'%(?:%|[-+ 0#]*[0-9]{0,2}(?:\.[0-9]{0,2})?[lL]?[eEfFgGc])')
_CLASS = re.compile(r'class [A-Za-z_][A-Za-z0-9_]*')
_CLASS_FIELD = re.compile(r'\s*([A-Za-z_][A-Za-z0-9_]*)\s+[A-Za-z_][A-Za-z0-9_]*(?:\[[A-Za-z0-9_/*^.+ -]*\])?\s*')
_DIRECTIVE_LINE = re.compile(r'(#set|#define|#include)[ \t]+(.*?)[ \t]*;?[ \t]*')
# GridLAB-D keeps ; { and } inside double quotes, but single quotes are ordinary characters to it. It ends a value at a line
# break even inside double quotes, and a // in a value starts a comment that takes the statement's ; with it, so GridLAB-D then
# stops with a syntax error.
_DOUBLE_QUOTED = re.compile(r'"[^"\n]*"')
_ENDS_STATEMENT = re.compile(r'[";{}]')
# Control characters (a line break starts a new statement or macro), backslashes and the $ of ${...}. Tabs are fine.
_UNSAFE_CHARACTERS = re.compile(r'[\x00-\x08\x0a-\x1f\x7f\\$]')
# GridLAB-D reads a GLM, and each file it includes, in pieces of at most 10239 bytes and handles each piece as a line of its
# own: it acts on a piece that starts with # as a macro, and a // comment ends with its piece. A long line without # or //,
# such as a large schedule's rules, reads the same in pieces. The longest line in the GLMs OMF ships is under 4000 bytes.
_MAX_LINE_BYTES = 10000
# Characters other than the newline at which OMF's reader of an included file (str.splitlines) ends a line, and the NUL at
# which GridLAB-D's copy of a line ends. GridLAB-D ends a line only at a newline, so the two readers would disagree about
# where a // comment ends. A carriage return just before a newline is fine.
_LINE_BREAKS = re.compile('[\x00-\x08\x0b-\x1f\x7f\x85\u2028\u2029]')
_FILE_PROPERTY = re.compile(r'file|path|dir|folder', re.I)
# The modules OMF's feeders and models load. GridLAB-D also ships modules that reach databases, MATLAB or other programs.
_MODULES = frozenset({'assert', 'climate', 'commercial', 'generators', 'gismo', 'market', 'powerflow', 'reliability',
	'residential', 'tape'})
# Files GridLAB-D reads from the folder it runs in without being asked: GridLAB-D 4.0 runs the macros in a gridlabd.conf there
# and in the .conf files that its own gridlabd.conf includes, both versions look there first for a module's library, and they
# read their time zone and unit tables from there. A run folder holds none of these.
_ENGINE_FILE = re.compile(r'.*\.(?:conf|so(?:\.[0-9]+)*|dll|dylib)|tzinfo\.txt|unitfile\.txt', re.I)
# Simulation settings that #set and #define may change. Other globals name files, programs, servers or search paths, and
# #define can change an existing global as #set does.
_GLOBALS = frozenset({'complex_format', 'dateformat', 'deltamode_iteration_limit', 'deltamode_maximumtime',
	'deltamode_timestep', 'double_format', 'iteration_limit', 'maximum_synctime', 'minimum_timestep', 'profiler', 'quiet',
	'randomseed', 'relax_naming_rules', 'strictnames', 'suppress_repeat_messages', 'threadcount', 'verbose', 'warn'})
# Globals that name a file, which must stay in the run's folder. voltageDrop saves the solved model with savefile.
_FILE_GLOBALS = frozenset({'savefile'})
_FORMAT_GLOBALS = frozenset({'complex_format', 'double_format'})
# Properties that configure gnuplot, which the tape module can start.
_PROGRAM_PROPERTIES = frozenset({'gnuplot_path', 'plotcommands'})
# Properties that name a file although their names do not say so: violation_recorder's summary, evcharger's demand_profile
# and windturb_dg's power_curve_csv.
_FILE_NAMED_PROPERTIES = frozenset({'summary', 'demand_profile', 'power_curve_csv'})
# Tape classes whose mode picks the tape library that handles their file, and those whose file can start with the name of
# that library and a colon, as in file:volts.csv. GridLAB-D installs the file and plot libraries, and plot starts gnuplot.
_TAPE_MODE_CLASSES = frozenset({'histogram', 'multi_recorder', 'player', 'recorder', 'shaper'})
_TAPE_TYPE_CLASSES = frozenset({'collector', 'multi_recorder'})
# The settings a module block may change: those each module defines in GridLAB-D 4.0 or 6, the module statements major, minor
# and class, and convergence_error_handling, which a bundled feeder sets. Left out are the settings that name a solver library
# or a function (powerflow's lu_solver and deltamode_extra_function) or a program (tape's gnuplot_path). NR_matrix_file gets
# the file-name check; market_price_name and rootnode name an object.
_MODULE_STATEMENTS = frozenset({'class', 'major', 'minor'})
_MODULE_SETTINGS = {
	'commercial': frozenset({'warn_control', 'warn_high_temp', 'warn_low_temp'}),
	'generators': frozenset({'all_generator_delta', 'default_line_voltage', 'default_temperature_value', 'deltamode_timestep',
		'enable_subsecond_models'}),
	'market': frozenset({'bid_offset'}),
	'powerflow': frozenset({'NR_admit_change', 'NR_deltamode_iteration_limit', 'NR_island_failure_handled',
		'NR_iteration_limit', 'NR_matrix_file', 'NR_matrix_output_interval', 'NR_matrix_output_references',
		'NR_matrix_output_rhs', 'NR_solver_algorithm', 'NR_superLU_procs', 'all_frequency_measure_default',
		'all_powerflow_delta', 'convergence_error_handling', 'current_frequency', 'default_maximum_power_error',
		'default_maximum_voltage_error', 'default_resistance', 'delta_initialize_iterations', 'deltamode_timestep',
		'enable_frequency_dependence', 'enable_impedance_conversion', 'enable_inrush', 'enable_mesh_fault_current',
		'enable_subsecond_models', 'fault_impedance', 'geographic_degree', 'ground_impedance', 'inrush_integration',
		'line_capacitance', 'line_limits', 'low_voltage_impedance_level', 'market_price_name', 'master_frequency_update',
		'maximum_voltage_error', 'nominal_frequency', 'primary_voltage_ratio', 'require_voltage_control', 'rootnode',
		'show_matrix_values', 'solver_method', 'warning_overfrequency', 'warning_overvoltage', 'warning_underfrequency',
		'warning_undervoltage', 'warning_voltageangle'}),
	'reliability': frozenset({'deltamode_timestep', 'enable_subsecond_models', 'maximum_event_length', 'report_event_log'}),
	'residential': frozenset({'ANSI_voltage_check', 'all_residential_delta', 'aux_cutin_temperature', 'default_etp_iterations',
		'default_grid_frequency', 'default_horizontal_solar', 'default_humidity', 'default_line_current',
		'default_line_voltage', 'default_outdoor_temperature', 'default_solar', 'deltamode_timestep',
		'enable_subsecond_models', 'house_high_temperature_warning', 'house_low_temperature_warning',
		'implicit_enduse_source', 'implicit_enduses', 'system_dwell_time', 'thermostat_control_warning'}),
	'tape': frozenset({'csv_data_only', 'csv_keep_clean', 'delta_mode_needed', 'flush_interval'}),
}
# Property types a class block may declare. GridLAB-D compiles and runs a class block that holds code.
_CLASS_TYPES = frozenset({'bool', 'char8', 'char32', 'char256', 'char1024', 'complex', 'double', 'enduse', 'int16', 'int32',
	'int64', 'loadshape', 'object', 'randomvar', 'timestamp'})


def _brief(value):
	''' A short quoted form of a tree name or value for error messages. '''
	text = str(value)
	return repr(text if len(text) <= 60 else text[:57] + '...')


def _refuse(entry, problem):
	''' Raise the ValueError that names the tree entry, or the file, and what is wrong with it. '''
	if isinstance(entry, dict):
		kind = next((key for key in ('object', 'module', 'clock', 'omftype', 'omfEmbeddedConfigObject', '#include', '#define',
			'#set', 'class') if key in entry), None)
		label = f'{kind} {_brief(entry[kind])}' if kind else 'an entry with keys ' + _brief(', '.join(map(str, entry)))
		if 'name' in entry:
			label += ' named ' + _brief(entry['name'])
	else:
		label = str(entry)
	raise ValueError(f'Refusing {label} in a GLM: {problem}.')


def _entryKind(inDict):
	''' The statement that _dictToString writes for a tree entry, in its order of checks. '''
	for key in ('omftype', 'module', 'clock'):
		if key in inDict:
			return key
	if 'object' in inDict:
		return 'schedule' if inDict['object'] == 'schedule' else 'object'
	for key in ('omfEmbeddedConfigObject', '#include', '#define', '#set'):
		if key in inDict:
			return key
	return 'class player' if inDict.get('class') == 'player' else None


def _className(inDict):
	''' The class of an object or embedded object entry, without its module, object id or quotes, or None. '''
	if isinstance(inDict.get('object'), str):
		kind = inDict['object']
	elif isinstance(inDict.get('omfEmbeddedConfigObject'), str) and inDict['omfEmbeddedConfigObject'].split():
		kind = inDict['omfEmbeddedConfigObject'].split()[-1]
	else:
		return None
	return kind.strip('"').lstrip('!').split(':')[0].rsplit('.', 1)[-1]


def _checkValue(inDict, key, value):
	''' Refuse a property value that could end its statement, start a macro, change as GridLAB-D reads it, name a file
	outside the run's folder or make the tape module load a library other than its file library. '''
	text = str(value)
	if _UNSAFE_CHARACTERS.search(text):
		_refuse(inDict, f'{key} holds a line break, control character, backslash or $')
	if '`' in text:
		_refuse(inDict, f'{key} {_brief(text)} holds a backtick; GridLAB-D would expand the text between backticks')
	if _ENDS_STATEMENT.search(_DOUBLE_QUOTED.sub('', text) if '"' in text else text):
		_refuse(inDict, f'{key} {_brief(text)} could end its statement; only text in matching double quotes may hold ; {{ or }}')
	kind = _className(inDict)
	if key == 'mode' and kind in _TAPE_MODE_CLASSES and text.replace('"', '').strip() != 'file':
		_refuse(inDict, f'mode {_brief(text)} is not file; OMF lets tape objects write and read only plain files')
	if _FILE_PROPERTY.search(key) or key in _FILE_NAMED_PROPERTIES:
		_checkPath(inDict, key, text, kind in _TAPE_TYPE_CLASSES)


def _checkPath(inDict, key, text, typed=False):
	''' Refuse a file name that leaves the run's folder. GridLAB-D drops quotes inside a value, and the value can be a
	choice between two names, written (condition) ? name : name. A collector's or multi_recorder's file name can start with
	its output type and a colon, as in file:volts.csv, and only the file type is allowed. Subfolders are fine. '''
	if '?' in text:
		_refuse(inDict, f'{key} {_brief(text)} holds ?, which GridLAB-D reads as a choice between two values')
	for part in text.replace('"', '').split(':'):
		part = part.strip()
		if part.startswith(('/', '~')) or '..' in part.split('/'):
			_refuse(inDict, f'{key} {_brief(text)} names a file outside the run folder; use a relative name without ..')
	if typed and ':' in text and text.replace('"', '').split(':')[0].strip() != 'file':
		_refuse(inDict, f'{key} {_brief(text)} starts with an output type other than file:; OMF lets tape objects write '
			'and read only plain files')


def _checkLines(entry, text):
	''' Refuse a line longer than _MAX_LINE_BYTES that holds # or //, which GridLAB-D would read in pieces as if each were a
	line of its own. '''
	for line in text.split('\n'):
		size = len(line.encode('utf-8', 'replace'))
		if size > _MAX_LINE_BYTES and ('#' in line or '//' in line):
			_refuse(entry, f'its line {_brief(line.strip())} is {size} bytes long and holds # or //. GridLAB-D reads a long line '
				f'in pieces, so a line that holds # or // may be at most {_MAX_LINE_BYTES} bytes long')


def _entryText(inDict):
	''' The GLM text of one tree entry, with _checkLines applied to it. '''
	text = _dictToString(inDict)
	_checkLines(inDict, text)
	return text


def _checkKey(inDict, key):
	if not isinstance(key, str) or not _PROPERTY.fullmatch(key):
		_refuse(inDict, f'{_brief(key)} is not a GridLAB-D property name')
	if key in _PROGRAM_PROPERTIES:
		_refuse(inDict, f'{key} configures a program that GridLAB-D would start')


def _checkGlobal(entry, argument):
	''' Allow #set and #define only for the simulation settings in _GLOBALS and _FILE_GLOBALS. '''
	match = _GLOBAL.fullmatch(argument) if isinstance(argument, str) else None
	if not match or match.group(1) not in _GLOBALS | _FILE_GLOBALS:
		_refuse(entry, f'{_brief(argument)} is not name=value for a GridLAB-D global that OMF lets a feeder set ('
			+ ', '.join(sorted(_GLOBALS | _FILE_GLOBALS)) + '), with a value of letters, digits, spaces and _.+%#=,-')
	name, value = match.groups()
	if name in _FILE_GLOBALS:
		_checkPath(entry, name, value)
	if name in _FORMAT_GLOBALS and (len(value) > 100 or len(_FORMAT_CONVERSION.findall(value)) > 4
			or '%' in _FORMAT_CONVERSION.sub('', value)):
		_refuse(entry, f'{name} {_brief(value)} may hold only up to four number or character conversions, such as %+.12lg')


def _checkModule(entry, name):
	if not isinstance(name, str) or name not in _MODULES:
		_refuse(entry, f'{_brief(name)} is not a GridLAB-D module that OMF loads (' + ', '.join(sorted(_MODULES)) + ')')


def _checkModuleSettings(inDict):
	''' Allow a module block to change only the settings in _MODULE_SETTINGS. GridLAB-D passes any other name and value in a
	module block to the module, and some of its settings name a library or function that the module loads or calls. '''
	name = inDict['module']
	allowed = _MODULE_SETTINGS.get(name, frozenset()) | _MODULE_STATEMENTS
	for key, value in inDict.items():
		if key in ('module', 'latitude', 'longitude', 'comment') or type(value) is dict or key in allowed:
			continue
		_refuse(inDict, f'{_brief(key)} is not a {name} setting that OMF lets a feeder change. A module block may change the '
			'simulation settings of the module, such as numbers, flags and solver_method, but not settings that name a library, '
			'function or program')


def _checkIncludeName(entry, name):
	if not isinstance(name, str) or not _INCLUDE.fullmatch(name) or '..' in name:
		_refuse(entry, f'#include {_brief(name)} must name a .glm file in the run folder, in double quotes and without a path')


def _checkDirectiveLine(label, line):
	''' Check a raw GLM line that starts with #, as GridLAB-D reads it, against the macros the writer allows. '''
	match = _DIRECTIVE_LINE.fullmatch(line)
	if not match:
		_refuse(label, f'the line {_brief(line)} is not a #set, #define or #include that OMF allows')
	if match.group(1) == '#include':
		argument = match.group(2)
		if not (len(argument) >= 2 and argument[0] == argument[-1] == '"'):
			_refuse(label, f'#include {_brief(argument)} must name a file in double quotes')
		_checkIncludeName(label, argument[1:-1])
	else:
		_checkGlobal(label, match.group(2))


def _includedNames(tree):
	''' The file names that a tree's #include statements name. '''
	for entry in tree.values():
		if not isinstance(entry, dict):
			continue
		kind = _entryKind(entry)
		if kind == 'omftype' and entry['omftype'] == '#include':
			argument = str(entry.get('argument', ''))
			yield argument[1:-1] if len(argument) >= 2 and argument[0] == argument[-1] == '"' else argument
		elif kind == '#include':
			yield entry['#include']


def _checkDirective(inDict):
	''' Allow the top-level statements in the omftype form: module, class blocks that only declare properties, #set and
	#define of the allowed globals, and #include of a file in the run folder. '''
	kind, argument = inDict['omftype'], inDict['argument']
	if kind in ('#set', '#define'):
		_checkGlobal(inDict, argument)
	elif kind == '#include':
		if not (isinstance(argument, str) and len(argument) >= 2 and argument[0] == argument[-1] == '"'):
			_refuse(inDict, f'#include {_brief(argument)} must name a file in double quotes')
		_checkIncludeName(inDict, argument[1:-1])
	elif kind == 'module':
		_checkModule(inDict, argument)
	elif isinstance(kind, str) and _CLASS.fullmatch(kind):
		body = argument.strip() if isinstance(argument, str) else ''
		fields = body[1:-1].split(';') if body.startswith('{') and body.endswith('}') else None
		matches = [_CLASS_FIELD.fullmatch(field) for field in fields[:-1]] if fields else []
		if fields is None or fields[-1].strip() or not all(match and match.group(1) in _CLASS_TYPES for match in matches):
			_refuse(inDict, 'a class block may only declare properties, such as { double value; }, of the types '
				+ ', '.join(sorted(_CLASS_TYPES)))
	else:
		_refuse(inDict, f'{_brief(kind)} is not a statement OMF writes. Besides objects, schedules and the clock it writes only '
			'module, class blocks that declare properties, #set and #define of simulation settings, and #include of a file in '
			'the run folder')


def _checkCron(inDict, cron):
	text = cron if isinstance(cron, str) else str(cron)
	depth = 0
	for character in text:
		depth += {'{': 1, '}': -1}.get(character, 0)
		if depth < 0:
			break
	if depth or not _CRON.fullmatch(text) or '//' in text:
		_refuse(inDict, 'a schedule may hold only numbers, words, *, ranges, lists, ; and balanced braces on one line')


def _gatherKeyValues(inDict, keyToAvoid):
	''' Helper function: put key/value pairs for objects into the format Gridlab needs. '''
	otherKeyValues = ''
	for key in inDict:
		if type(inDict[key]) is dict:
			# Only embedded objects and configurations nest inside an object.
			if _entryKind(inDict[key]) not in ('object', 'schedule', 'omfEmbeddedConfigObject'):
				_refuse(inDict, f'its entry {_brief(key)} is not an embedded object')
			# WARNING: RECURSION HERE
			otherKeyValues += _dictToString(inDict[key])
		elif key != keyToAvoid:
			_checkKey(inDict, key)
			if key == 'comment':
				# The writer puts a comment on its own line, so it must be a GLM comment.
				comment = inDict[key]
				if not isinstance(comment, str) or _UNSAFE_CHARACTERS.search(comment) or not comment.lstrip().startswith('//'):
					_refuse(inDict, 'a comment must be one line that starts with //')
				otherKeyValues += (inDict[key] + '\n')
				continue
			_checkValue(inDict, key, inDict[key])
			if key == 'name' or key == 'parent':
				if len(inDict[key]) <= 62:
					otherKeyValues += ('\t' + key + ' ' + str(inDict[key]) + ';\n')
				else:
					# The cut must not split a double-quoted part of the value.
					_checkValue(inDict, key, str(inDict[key])[0:62])
					warnings.warn("{:s} argument is longer that 64 characters. Truncating.".format(key), RuntimeWarning)
					otherKeyValues += ('\t' + key + ' ' + str(inDict[key])[0:62] + '; // truncated from {:s}\n'.format(inDict[key]))
			else:
				otherKeyValues += ('\t' + key + ' ' + str(inDict[key]) + ';\n')
	return otherKeyValues


def _dictToString(inDict):
	''' Helper function: given a single dict representing a GLM object, concatenate it into a string.
	Raises ValueError for anything outside the forms checked above. '''
	# Handle the different types of dictionaries that are leafs of the tree root:
	if 'omftype' in inDict:
		_checkDirective(inDict)
		return inDict['omftype'] + ' ' + inDict['argument'] + ';'
	elif 'module' in inDict:
		_checkModule(inDict, inDict['module'])
		# GridLAB-D stops on a module block that holds latitude or longitude, which the circuit editor gives module entries.
		body = _gatherKeyValues({k: v for k, v in inDict.items() if k not in ('latitude', 'longitude')}, 'module')
		_checkModuleSettings(inDict)
		return 'module ' + inDict['module'] + ' {\n' + body + '};\n'
	elif 'clock' in inDict:
		## This object has known property order issues writing it out explicitly
		clock_string = 'clock {\n'
		timezone = inDict.get('timezone')
		if timezone is not None:
			_checkValue(inDict, 'timezone', timezone)
			clock_string += '\ttimezone ' + timezone + ';\n'
		else:
			warnings.warn('clock object did not have a timezone property', RuntimeWarning)
		start = 'starttime' if 'starttime' in inDict else 'timestamp'
		for key in (start, 'stoptime'):
			if key in inDict:
				_checkValue(inDict, key, inDict[key])
				clock_string += f'\t{key} {inDict[key]};\n'
		return clock_string + '};\n'
	elif 'object' in inDict and inDict['object'] == 'schedule':
		if not isinstance(inDict['name'], str) or not _SCHEDULE_NAME.fullmatch(inDict['name']):
			_refuse(inDict, 'that is not a schedule name')
		_checkCron(inDict, inDict['cron'])
		return 'schedule ' + inDict['name'] + ' {\n' + inDict['cron'] + '\n};\n'
	elif 'object' in inDict:
		if not isinstance(inDict['object'], str) or not _OBJECT_TYPE.fullmatch(inDict['object']):
			_refuse(inDict, 'that is not a GridLAB-D object type')
		return 'object ' + inDict['object'] + ' {\n' + _gatherKeyValues(inDict, 'object') + '};\n'
	elif 'omfEmbeddedConfigObject' in inDict:
		if not isinstance(inDict['omfEmbeddedConfigObject'], str) or not _EMBEDDED.fullmatch(inDict['omfEmbeddedConfigObject']):
			_refuse(inDict, 'that is not a property name, "object" and an object type')
		return inDict['omfEmbeddedConfigObject'] + ' {\n' + _gatherKeyValues(inDict, 'omfEmbeddedConfigObject') + '};\n'
	elif '#include' in inDict:
		_checkIncludeName(inDict, inDict['#include'])
		return '#include ' + '"' + inDict['#include'] + '"' + '\n'
	elif '#define' in inDict:
		_checkGlobal(inDict, inDict['#define'])
		return '#define ' + inDict['#define'] + '\n'
	elif '#set' in inDict:
		_checkGlobal(inDict, inDict['#set'])
		return '#set ' + inDict['#set'] + '\n'
	elif inDict.get('class') == 'player':
		# Older calibrated OMDs store one type and name per declared property.
		if 'double' in inDict:
			fields = [('double', inDict['double'])]
		else:
			types, names = inDict.get('variable_types'), inDict.get('variable_names')
			if not isinstance(types, list) or not isinstance(names, list) or not types or len(types) != len(names):
				raise ValueError('A player class needs a type and name for each property.')
			fields = list(zip(types, names))
		if not all(kind in _CLASS_TYPES and isinstance(name, str) and _NAME.fullmatch(name) for kind, name in fields):
			_refuse(inDict, 'a player class may only declare properties of the types ' + ', '.join(sorted(_CLASS_TYPES)))
		return 'class player {\n' + ''.join(f'\t{kind} {name};\n' for kind, name in fields) + '};\n'
	# elif 'collector' in inDict and 'group' in inDict and inDict['group'] =='class=ZIPload':
	# 	return 'object' + ' ' + inDict['object'] + ' {\n' + '	' + 'name' + ' ' + 'collector_ZIPloads' + ';'+'\n' +'group' + ' ' + inDict['group']+';'+'\n'+'property' +' '+inDict['property']+';'+'\n'+'interval'+' '+inDict['interval']+';'+'\n'+'file'+' '+inDict['file']+'\n};\n'
	_refuse(inDict, 'that is not a GridLAB-D statement OMF writes')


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
	#from omf.solvers import distNetViz
	#distNetViz.viz_mem(tree, open_file=True, forceLayout=True)
	mergeContigLines(tree)
	#dump(tree, 'Olin Barre Geo reduced.glm')
	newsz = len(tree)
	print ('Objects removed: %s (of %s). Percent reduction: %s.'%(oldsz, oldsz-newsz, (oldsz-newsz)*100/oldsz))
	

if __name__ == '__main__':
	_tests()
