"""
The voltageDrop model runs loadflow to show system voltages at all nodes. It can also put a fault on
one line and show how the fuses, reclosers, switches and sectionalizers respond.
"""
import json, os, tempfile, shutil, csv, math, base64
from os.path import join as pJoin
import networkx as nx
import matplotlib
from matplotlib import pyplot as plt
# dateutil imports
from dateutil import parser
from dateutil.relativedelta import *
# OMF imports 
import omf
from omf.solvers.gridlabd import feeder
from omf.solvers import gridlabd
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
# Simulation engine whose feeder format this model needs; checked before each run and shown in the feeder map.
feederEngine = 'GridLAB-D'
tooltip = "The voltageDrop model runs loadflow to show system voltages at all nodes, optionally with a fault and the protective device response."
hidden = False
# Protective device classes and their map labels. Fuses have phase_X_status (GOOD or BLOWN) where the others have phase_X_state (CLOSED or OPEN).
PROT_DEVICES = {'fuse': 'F', 'recloser': 'R', 'switch': 'S', 'sectionalizer': 'X'}

def work(modelDir, inputDict):
	''' Run the model in its directory. '''
	outData = {}
	feederName = [x for x in os.listdir(modelDir) if x.endswith('.omd')][0][:-4]
	inputDict["feederName1"] = feederName
	feederPath = pJoin(modelDir, feederName + ".omd")
	# Clear an earlier run's fault outputs, so the page lists only those this run makes.
	for name in ["statusTable.html", "Fault_check_out.txt", "Metrics_Output.csv"]:
		try:
			os.remove(pJoin(modelDir, name))
		except OSError:
			pass
	# The word None in an input means no value.
	opt = lambda key: None if inputDict.get(key, "None") == "None" else inputDict[key]
	chart = drawPlot(
		feederPath,
		workDir = modelDir,
		neatoLayout = inputDict.get("layoutAlgorithm", "geospatial") != "geospatial",
		edgeCol = opt("edgeCol"),
		nodeCol = opt("nodeCol"),
		nodeLabs = opt("nodeLabs"),
		edgeLabs = opt("edgeLabs"),
		customColormap = inputDict.get("customColormap", "True") == "True",
		scaleMin = opt("scaleMin"),
		scaleMax = opt("scaleMax"),
		faultLoc = inputDict.get("faultLoc"),
		faultType = opt("faultType"),
		rezSqIn = int(inputDict["rezSqIn"]),
		simTime = inputDict.get("simTime") or '2000-01-01 0:00:00')
	chart.savefig(pJoin(modelDir,"output.png"))
	with open(pJoin(modelDir,"output.png"),"rb") as inFile:
		outData["voltageDrop"] = base64.standard_b64encode(inFile.read()).decode('ascii')
	# A fault adds the protective device status table. Saved faultAnalysis models, an alias of this model, always showed it.
	if opt("faultType") or inputDict.get("modelType") == "faultAnalysis":
		outData["tableHtml"] = drawTable(feederPath, workDir=modelDir)
		with open(pJoin(modelDir, "statusTable.html"), "w") as tabFile:
			tabFile.write(outData["tableHtml"])
	return outData

def drawPlot(path, workDir=None, neatoLayout=False, edgeLabs=None, nodeLabs=None, edgeCol=None, nodeCol=None, faultLoc=None, faultType=None, customColormap=False, scaleMin=None, scaleMax=None, rezSqIn=400, simTime='2000-01-01 0:00:00', loadLoc=None):
	''' Draw a color-coded map of the voltage drop on a feeder.
	path is the full path to the GridLAB-D .glm file or OMF .omd file.
	workDir is where GridLAB-D will run, if it's None then a temp dir is used.
	neatoLayout=True means the circuit is displayed using a force-layout approach.
	edgeCol property must be either 'Current', 'Power', 'Rating', 'PercentOfRating', or None
	nodeCol property must be either 'Voltage', 'VoltageImbalance', 'perUnitVoltage', 'perUnit120Voltage', or None
	edgeLabs and nodeLabs properties must be either 'Name', 'Value', or None
	edgeCol and nodeCol can be set to false to avoid coloring edges or nodes
	customColormap=True means use a one that is nicely scaled to perunit values highlighting extremes.
	faultType and faultLoc are the type of fault and the name of the line that it occurs on.
	Returns a matplotlib object.'''
	tree, attachments = _readFeeder(path)
	# add fault object to tree
	def safeInt(x):
		try: return int(x)
		except: return 0
	biggestKey = max([safeInt(x) for x in tree.keys()])
	# Add Reliability module
	tree[str(biggestKey*10)] = {"module":"reliability","maximum_event_length":"18000","report_event_log":"true"}
	CLOCK_START = simTime
	dt_start = parser.parse(CLOCK_START)
	dt_end = dt_start + relativedelta(seconds=+20)
	CLOCK_END = str(dt_end)
	CLOCK_RANGE = CLOCK_START + ',' + CLOCK_END
	if faultType != None:
		# Add eventgen object (the fault)
		tree[str(biggestKey*10 + 1)] = {"object":"eventgen","name":"ManualEventGen","parent":"RelMetrics", "fault_type":faultType, "manual_outages":faultLoc + ',' + CLOCK_RANGE} # TODO: change CLOCK_RANGE to read the actual start and stop time, not just hard-coded
		# Add fault_check object
		tree[str(biggestKey*10 + 2)] = {"object":"fault_check","name":"test_fault","check_mode":"ONCHANGE", "eventgen_object":"ManualEventGen", "output_filename":"Fault_check_out.txt"}
		# Add reliabilty metrics object
		tree[str(biggestKey*10 + 3)] = {"object":"metrics", "name":"RelMetrics", "report_file":"Metrics_Output.csv", "module_metrics_object":"PwrMetrics", "metrics_of_interest":'"SAIFI,SAIDI,CAIDI,ASAI,MAIFI"', "customer_group":'"groupid=METERTEST"', "metric_interval":"5 h", "report_interval":"5 h"}
		# Add power_metrics object
		tree[str(biggestKey*10 + 4)] = {"object":"power_metrics","name":"PwrMetrics","base_time_value":"1 h"}
		
		# HACK: set groupid for all meters so outage stats are collected.
		noMeters = True
		for key in tree:
			if tree[key].get('object','') in ['meter', 'triplex_meter']:
				tree[key]['groupid'] = "METERTEST"
				noMeters = False
		if noMeters:
			raise Exception("No meters detected on the circuit. Please add at least one meter to allow for collection of outage statistics.")
	for key in tree:
		if 'clock' in tree[key]:
			tree[key]['starttime'] = "'" + CLOCK_START + "'"
			tree[key]['stoptime'] = "'" + CLOCK_END + "'"
	
	# dictionary to hold info on lines present in glm
	edge_bools = dict.fromkeys(['underground_line','overhead_line','triplex_line','transformer','regulator', 'fuse', 'switch'], False)
	# Map to speed up name lookups.
	nameToIndex = {tree[key].get('name',''):key for key in tree.keys()}
	# Get rid of schedules and climate and check for all edge types:
	for key in list(tree.keys()):
		obtype = tree[key].get("object","")
		if obtype == 'underground_line':
			edge_bools['underground_line'] = True
		elif obtype == 'overhead_line':
			edge_bools['overhead_line'] = True
		elif obtype == 'triplex_line':
			edge_bools['triplex_line'] = True
		elif obtype == 'transformer':
			edge_bools['transformer'] = True
		elif obtype == 'regulator':
			edge_bools['regulator'] = True
		elif obtype == 'fuse':
			edge_bools['fuse'] = True
		elif obtype == 'switch':
			edge_bools['switch'] = True
		if tree[key].get("argument","") == "\"schedules.glm\"" or tree[key].get("tmyfile","") != "":
			del tree[key]
	# Make sure we have a voltage dump and current dump:
	tree[str(biggestKey*10 + 5)] = {"object":"voltdump","filename":"voltDump.csv"}
	tree[str(biggestKey*10 + 6)] = {"object":"currdump","filename":"currDump.csv"}
	# Line rating dumps
	tree[feeder.getMaxKey(tree) + 1] = {
		'module': 'tape'
	}
	for key in edge_bools.keys():
		if edge_bools[key]:
			tree[feeder.getMaxKey(tree) + 1] = {
				'object':'group_recorder', 
				'group':'"class='+key+'"',
				'property':'continuous_rating',
				'file':key+'_cont_rating.csv'
			}
	# Record the phase states of each fuse, recloser, switch and sectionalizer.
	protDevTypes = _protDevStates(tree)[0]
	protDevFinalStatus = {name: {} for name in protDevTypes}
	for key in PROT_DEVICES:
		if key in protDevTypes.values():
			for phase in ['A', 'B', 'C']:
				tree[feeder.getMaxKey(tree) + 1] = {
					'object':'group_recorder', 
					'group':'"class='+key+'"',
					'property':'phase_' + phase + ('_status' if key == 'fuse' else '_state'),
					'file':key + '_phase_' + phase + '_state.csv'
				}

	# Run Gridlab.
	if not workDir:
		workDir = tempfile.mkdtemp()
		print('@@@@@@', workDir)
	# for i in range(6):
	# 	gridlabOut = gridlabd.runInFilesystem(tree, attachments=attachments, workDir=workDir)
	# 	#HACK: workaround for shoddy macOS gridlabd build.
	# 	if 'error when setting parent' not in gridlabOut.get('stderr','OOPS'):
	# 		break
	gridlabOut = gridlabd.runInFilesystem(tree, attachments=attachments, workDir=workDir)
	# A failed run leaves no state files; the voltDump check below reports its errors.
	try:
		_readFinalStates(protDevFinalStatus, protDevTypes, workDir)
	except:
		pass
	#read voltDump values into a dictionary.
	try:
		with open(pJoin(workDir, 'voltDump.csv'), newline='') as dumpFile:
			reader = csv.reader(dumpFile)
			next(reader) # Burn the header.
			keys = next(reader)
			voltTable = []
			for row in reader:
				rowDict = {}
				for pos,key in enumerate(keys):
					rowDict[key] = row[pos]
				voltTable.append(rowDict)
	except:
		raise Exception('GridLAB-D failed to run with the following errors:\n' + gridlabOut['stderr'])
	# read currDump values into a dictionary
	with open(pJoin(workDir, 'currDump.csv'), newline='') as currDumpFile:
		reader = csv.reader(currDumpFile)
		next(reader) # Burn the header.
		keys = next(reader)
		currTable = []
		for row in reader:
			rowDict = {}
			for pos,key in enumerate(keys):
				rowDict[key] = row[pos]
			currTable.append(rowDict)
	# read line rating values into a single dictionary
	lineRatings = {}
	rating_in_VA = []
	for key1 in edge_bools.keys():
		if edge_bools[key1]:
			for name, rating in _readRecorder(pJoin(workDir, key1 + '_cont_rating.csv')).items():
				lineRatings[name] = abs(float(rating))
	#edgeTupleRatings = lineRatings copy with to-from tuple as keys for labeling
	edgeTupleRatings = {}
	for edge in lineRatings:
		for obj in tree.values():
			if obj.get('name','').replace('"','') == edge:
				nodeFrom = obj.get('from')
				nodeTo = obj.get('to')
				coord = (nodeFrom, nodeTo)
				ratingVal = lineRatings.get(edge)
				edgeTupleRatings[coord] = ratingVal
	# Calculate average node voltage deviation. First, helper functions.
	def digits(x):
		''' Returns number of digits before the decimal in the float x. '''
		return math.ceil(math.log10(x+1))
	def avg(l):
		''' Average of a list of ints or floats. '''
		# HACK: add a small value to the denominator to avoid divide by zero for out of service locations (i.e. zero voltage).
		return sum(l)/(len(l) + 0.00000000000000001)
	# Detect the feeder nominal voltage:
	for key in tree:
		ob = tree[key]
		if type(ob)==dict and ob.get('bustype','')=='SWING':
			feedVoltage = float(ob.get('nominal_voltage',1))
	# Tot it all up.
	nodeVolts = {}
	nodeVoltsPU = {}
	nodeVoltsPU120 = {}
	voltImbalances = {}
	for row in voltTable:
		allVolts = []
		allVoltsPU = []
		allDiffs = []
		nodeName = row.get('node_name','')
		for phase in ['A','B','C']:
			realVolt = abs(float(row['volt'+phase+'_real']))
			imagVolt = abs(float(row['volt'+phase+'_imag']))
			phaseVolt = math.sqrt((realVolt ** 2) + (imagVolt ** 2))
			if phaseVolt != 0.0:
				treeKey = nameToIndex.get(nodeName, 0)
				nodeObj = tree.get(treeKey, {})
				try:
					nominal_voltage = float(nodeObj['nominal_voltage'])
				except:
					nominal_voltage = feedVoltage
				allVolts.append(phaseVolt)
				normVolt = (phaseVolt/nominal_voltage)
				allVoltsPU.append(normVolt)
		avgVolts = avg(allVolts)
		avgVoltsPU = avg(allVoltsPU)
		avgVoltsPU120 = 120 * avgVoltsPU
		nodeVolts[nodeName] = float("{0:.2f}".format(avgVolts))
		nodeVoltsPU[nodeName] = float("{0:.2f}".format(avgVoltsPU))
		nodeVoltsPU120[nodeName] = float("{0:.2f}".format(avgVoltsPU120))
		if len(allVolts) == 3:
			voltA = allVolts.pop()
			voltB = allVolts.pop()
			voltC = allVolts.pop()
			allDiffs.append(abs(float(voltA-voltB)))
			allDiffs.append(abs(float(voltA-voltC)))
			allDiffs.append(abs(float(voltB-voltC)))
			maxDiff = max(allDiffs)
			voltImbal = maxDiff/avgVolts
			voltImbalances[nodeName] = float("{0:.2f}".format(voltImbal))
		# Use float("{0:.2f}".format(avg(allVolts))) if displaying the node labels
	nodeLoadNames = {}
	nodeNames = {}
	for key in nodeVolts.keys():
		nodeNames[key] = key
		if key == loadLoc:
			nodeLoadNames[key] = "LOAD: " + key
	# find edge currents by parsing currdump
	edgeCurrentSum = {}
	edgeCurrentMax = {}
	for row in currTable:
		allCurr = []
		for phase in ['A','B','C']:
			realCurr = abs(float(row['curr'+phase+'_real']))
			imagCurr = abs(float(row['curr'+phase+'_imag']))
			phaseCurr = math.sqrt((realCurr ** 2) + (imagCurr ** 2))
			allCurr.append(phaseCurr)
		edgeCurrentSum[row.get('link_name','')] = sum(allCurr)
		edgeCurrentMax[row.get('link_name','')] = max(allCurr)
	# When just showing current as labels, use sum of the three lines' current values, when showing the per unit values (current/rating), use the max of the three
	#edgeTupleCurrents = edgeCurrents copy with to-from tuple as keys for labeling
	edgeTupleCurrents = {}
	#edgeValsPU = values normalized per unit by line ratings
	edgeValsPU = {}
	#edgeTupleValsPU = edgeValsPU copy with to-from tuple as keys for labeling
	edgeTupleValsPU = {}
	#edgeTuplePower = dict with to-from tuples as keys and sim power as values for debugging
	edgeTuplePower = {}
	#edgeTupleNames = dict with to-from tuples as keys and names as values for debugging
	edgeTupleNames = {}
	#edgeTupleFaultNames = dict with to-from tuples as keys and the name of the Fault as the only value
	edgeTupleFaultNames = {}
	#edgeTupleProtDevs = dict with to-from tuples as keys and the initial of the type of protective device as the value
	edgeTupleProtDevs = {}
	#linePhases = dictionary containing the number of phases on each line for line-width purposes
	linePhases = {}
	edgePower = {}
	for edge in edgeCurrentSum:
		for obj in tree.values():
			obname = obj.get('name','').replace('"','')
			if obname == edge:
				objType = obj.get('object')
				nodeFrom = obj.get('from')
				nodeTo = obj.get('to')
				coord = (nodeFrom, nodeTo)
				currVal = edgeCurrentSum.get(edge)
				voltVal = avg([nodeVolts.get(nodeFrom), nodeVolts.get(nodeTo)])
				power = (currVal * voltVal)/1000
				lineRating = lineRatings.get(edge, 10.0**9)
				edgePerUnitVal = (edgeCurrentMax.get(edge))/lineRating
				edgeTupleCurrents[coord] = "{0:.2f}".format(currVal)
				edgeTuplePower[coord] = "{0:.2f}".format(power)
				edgePower[edge] = power
				edgeValsPU[edge] = edgePerUnitVal
				edgeTupleValsPU[coord] = "{0:.2f}".format(edgePerUnitVal)
				edgeTupleNames[coord] = edge
				if faultLoc == edge:
					edgeTupleFaultNames[coord] = "FAULT: " + edge
				phaseStr = obj.get('phases','').replace('"','').replace('N','').replace('S','')
				numPhases = len(phaseStr)
				if (numPhases < 1) or (numPhases > 3):
					numPhases = 1
				linePhases[edge] = numPhases
				# Protective devices get their letter, and ! when a phase opened or blew.
				opened = objType in PROT_DEVICES and ('BLOWN' if objType == 'fuse' else 'OPEN') in protDevFinalStatus[obname].values()
				edgeTupleProtDevs[coord] = PROT_DEVICES.get(objType, '') + ('!' if opened else '')
	#define which dict will be used for edge line color
	edgeColors = edgeValsPU
	#define which dict will be used for edge label
	edgeLabels = edgeTupleValsPU
	# Build the graph.
	fGraph = feeder.treeToNxGraph(tree)
	# TODO: consider whether we can set figsize dynamically.
	wlVal = int(math.sqrt(float(rezSqIn)))
	voltChart = plt.figure(figsize=(wlVal, wlVal))
	plt.axes(frameon = 0)
	plt.axis('off')
	voltChart.gca().set_aspect('equal')
	plt.tight_layout()
	#set axes step equal
	if neatoLayout:
		# HACK: work on a new graph without attributes because graphViz tries to read attrs.
		cleanG = nx.Graph(fGraph.edges())
		cleanG.add_nodes_from(fGraph)
		# positions = graphviz_layout(cleanG, prog='neato')
		positions = nx.kamada_kawai_layout(cleanG)
		positions = {k:(1000 * positions[k][0],1000 * positions[k][1]) for k in positions} # get out of array notation		
	else:
		remove_nodes = [n for n in fGraph if fGraph.nodes[n].get('pos', (0, 0)) == (0, 0)]
		fGraph.remove_nodes_from(remove_nodes)
		positions = {n:fGraph.nodes[n].get('pos',(0,0)) for n in fGraph}
	# Need to get edge names from pairs of connected node names.
	edgeNames = []
	for e in fGraph.edges():
		edgeNames.append((fGraph.edges[e].get('name','BLANK')).replace('"',''))
	#create custom colormap
	if customColormap:
		if scaleMin != None and scaleMax != None:
			scaleDif = scaleMax - scaleMin
			custom_cm = matplotlib.colors.LinearSegmentedColormap.from_list('custColMap',[(scaleMin,'blue'),(scaleMin+(0.12*scaleDif),'darkgray'),(scaleMin+(0.56*scaleDif),'darkgray'),(scaleMin+(0.8*scaleDif),'red')])
			vmin = scaleMin
			vmax = scaleMax
		else:
			custom_cm = matplotlib.colors.LinearSegmentedColormap.from_list('custColMap',[(0.0,'blue'),(0.15,'darkgray'),(0.7,'darkgray'),(1.0,'red')])
			vmin = 0
			vmax = 1.25
		custom_cm.set_under(color='black')
	else:
		custom_cm = plt.colormaps.get_cmap('viridis')
		if scaleMin != None and scaleMax != None:
			vmin = scaleMin
			vmax = scaleMax
		else:
			vmin = None
			vmax = None
	drawColorbar = False
	emptyColors = {}
	#draw edges with or without colors
	if edgeCol != None:
		drawColorbar = True
		if edgeCol == "Current":
			edgeList = [edgeCurrentSum.get(n,1) for n in edgeNames]
			drawColorbar = True
		elif edgeCol == "Power":
			edgeList = [edgePower.get(n,1) for n in edgeNames]
			drawColorbar = True
		elif edgeCol == "Rating":
			edgeList = [lineRatings.get(n, 10.0**9) for n in edgeNames]
			drawColorbar = True
		elif edgeCol == "PercentOfRating":
			edgeList = [edgeValsPU.get(n,.5) for n in edgeNames]
			drawColorbar = True
		else:
			edgeList = [emptyColors.get(n,.6) for n in edgeNames]
			print("WARNING: edgeCol property must be 'Current', 'Power', 'Rating', 'PercentOfRating', or None")
	else:
		edgeList = [emptyColors.get(n,.6) for n in edgeNames]
	edgeIm = nx.draw_networkx_edges(
		fGraph,
		pos = positions,
		edge_color = edgeList,
		width = [linePhases.get(n,1) for n in edgeNames],
		edge_cmap = custom_cm
	)
	#draw edge labels
	if edgeLabs != None:
		if edgeLabs == "Name":
			edgeLabels = edgeTupleNames
		elif edgeLabs == "Fault":
			edgeLabels = edgeTupleFaultNames
		elif edgeLabs == "Value":
			if edgeCol == "Current":
				edgeLabels = edgeTupleCurrents
			elif edgeCol == "Power":
				edgeLabels = edgeTuplePower
			elif edgeCol == "Rating":
				edgeLabels = edgeTupleRatings
			elif edgeCol == "PercentOfRating":
				edgeLabels = edgeTupleValsPU
			else:
				edgeLabels = None
				print("WARNING: edgeCol property cannot be set to None when edgeLabs property is set to 'Value'")
		elif edgeLabs == "ProtDevs":
			edgeLabels = edgeTupleProtDevs
		else:
			edgeLabs = None
			print("WARNING: edgeLabs property must be either 'Name', 'Value', or None")
	if edgeLabs != None:
		if edgeLabels is None:
			edgeLabels = {(u, v): data for u, v, data in fGraph.edges(data=True)} # The labels networkx draws when given none.
		# networkx takes a line whose two ends share a position for a self-loop and raises an error on its label, so those
		# labels are drawn here, at that point, in networkx's style.
		atPoint = {edge: label for edge, label in edgeLabels.items() if positions[edge[0]] == positions[edge[1]]}
		nx.draw_networkx_edge_labels(fGraph, pos=positions, font_size=8,
			edge_labels={edge: label for edge, label in edgeLabels.items() if edge not in atPoint})
		for edge, label in atPoint.items():
			plt.text(*positions[edge[0]], str(label), size=8, ha='center', va='center', bbox=dict(boxstyle='round', ec='white', fc='white'))
	# draw nodes with or without color
	if nodeCol != None:
		if nodeCol == "Voltage":
			nodeList = [nodeVolts.get(n,1) for n in fGraph.nodes()]
			drawColorbar = True
		elif nodeCol == "VoltageImbalance":
			nodeList = [voltImbalances.get(n,1) for n in fGraph.nodes()]
			drawColorbar = True
		elif nodeCol == "perUnitVoltage":
			nodeList = [nodeVoltsPU.get(n,.5) for n in fGraph.nodes()]
			drawColorbar = True
		elif nodeCol == "perUnit120Voltage":
			nodeList = [nodeVoltsPU120.get(n,120) for n in fGraph.nodes()]
			drawColorbar = True
		else:
			nodeList = [emptyColors.get(n,1) for n in fGraph.nodes()]
			print("WARNING: nodeCol property must be 'Voltage', 'VoltageImbalance', 'perUnitVoltage', 'perUnit120Voltage', or None")
	else:
		nodeList = [emptyColors.get(n,.6) for n in fGraph.nodes()]

	nodeIm = nx.draw_networkx_nodes(fGraph,
		pos = positions,
		node_color = nodeList,
		linewidths = 0,
		node_size = 30,
		vmin = vmin,
		vmax = vmax,
		cmap = custom_cm)
	#draw node labels
	nodeLabels = {}
	if nodeLabs != None:
		if nodeLabs == "Name":
			nodeLabels = nodeNames
		elif nodeLabs == "Value":
			if nodeCol == "Voltage":
				nodeLabels = nodeVolts
			elif nodeCol == "VoltageImbalance":
				nodeLabels = voltImbalances
			elif nodeCol == "perUnitVoltage":
				nodeLabels = nodeVoltsPU
			elif nodeCol == "perUnit120Voltage":
				nodeLabels = nodeVoltsPU120
			else:
				nodeLabels = None
				print("WARNING: nodeCol property cannot be set to None when nodeLabs property is set to 'Value'")
		#HACK: add hidden node label option for displaying specified load name
		elif nodeLabs == "Load":
			nodeLabels = nodeLoadNames
		else:
			nodeLabs = None
			print("WARNING: nodeLabs property must be either 'Name', 'Value', or None")
	if nodeLabs != None:
		nodeLabelsIm = nx.draw_networkx_labels(fGraph,
			pos = positions,
			labels = nodeLabels,
			font_size = 8)
	plt.sci(nodeIm)
	# plt.clim(110,130)
	if drawColorbar:
		plt.colorbar()
	return voltChart

def _readFeeder(path):
	''' Return the tree and attachments of the GridLAB-D .glm file or OMF .omd file at path. '''
	if path.endswith('.glm'):
		return feeder.parse(path), []
	if path.endswith('.omd'):
		with open(path) as f:
			omd = json.load(f)
		return omd.get('tree', {}), omd.get('attachments',[])
	raise Exception('Invalid input file type. We require a .glm or .omd.')

def _protDevStates(tree):
	''' Return the class and the initial state of each phase of each protective device in tree, by device name. '''
	types, initial = {}, {}
	for obj in tree.values():
		obType = obj.get('object')
		if obType in PROT_DEVICES:
			name = obj.get('name', '')
			types[name] = obType
			prop, default = ('_status', 'GOOD') if obType == 'fuse' else ('_state', 'CLOSED')
			initial[name] = {phase: obj.get('phase_' + phase + prop, default) for phase in 'ABC' if phase in obj.get('phases', '')}
	return types, initial

def _readRecorder(path):
	''' Return the first values that a GridLAB-D group_recorder wrote to the csv file at path, by object name: the row after the '# timestamp' header. '''
	with open(path, newline='') as f:
		reader = csv.reader(f)
		for row in reader:
			if '# timestamp' in row:
				return {name: value for name, value in zip(row, next(reader)) if name != '# timestamp'}
	return {}

def _readFinalStates(final, types, workDir):
	''' Set final[name][phase] to the first state that drawPlot's recorders wrote in workDir for each protective device. '''
	for key in PROT_DEVICES:
		if key in types.values():
			for phase in ['A', 'B', 'C']:
				for name, state in _readRecorder(pJoin(workDir, key + '_phase_' + phase + '_state.csv')).items():
					final[name][phase] = state

def drawTable(path, workDir=None):
	''' Return an HTML table of the initial and final phase states of each protective device in the .glm or .omd feeder at path, after drawPlot ran it in workDir. '''
	types, initial = _protDevStates(_readFeeder(path)[0])
	final = {name: {} for name in types}
	_readFinalStates(final, types, workDir)
	phaseStates = lambda states: ''.join("Phase " + phase + " = " + state + "</br>" for phase, state in states.items())
	html_str = """
		<table cellpadding="0" cellspacing="0">
			<thead>
				<tr>
					<th>Protective Device Name</th>
					<th>Device Type</th>
					<th>Initial States</th>
					<th>Final States</th>
					<th>Changes</th>
				</tr>
			</thead>
			<tbody>"""
	for device, init in initial.items():
		changes = ''.join("Phase " + phase + " : " + init[phase] + " -> " + state + "</br>" for phase, state in final[device].items() if phase in init and init[phase] != state)
		html_str += "<tr><td>" + device + "</td><td>" + types[device].capitalize() + " (" + PROT_DEVICES[types[device]] + ")</td><td>" + phaseStates(init) + "</td><td>" + phaseStates(final[device]) + "</td>"
		html_str += ("<td style=\"color: red;\">" + changes if changes else "<td>No Change") + "</td></tr>"
	return html_str + """</tbody></table>"""

def glmToModel(glmPath, modelDir):
	''' One shot model creation from glm. '''
	tree = feeder.parse(glmPath)
	print("glmPath:    " + glmPath)
	print("modelDir:   " + modelDir)
	# Run powerflow. First name the folder for it.
	# Remove old copy of the model.
	shutil.rmtree(modelDir, ignore_errors=True)
	# Create the model directory.
	new(modelDir)
	# Create the .omd.
	os.remove(modelDir + '/Olin Barre Geo.omd')
	with open(modelDir + '/Olin Barre Geo.omd','w') as omdFile:
		omd = dict(feeder.newFeederWireframe)
		omd['tree'] = tree
		json.dump(omd, omdFile, indent=4)

def new(modelDir, **inputs):
	''' Create a new instance of this model. Returns true on success, false on failure. Keyword arguments replace default inputs. '''
	defaultInputs = {
		"feederName1": "Olin Barre Geo",
		"modelType": modelName,
		"runTime": "",
		"layoutAlgorithm": "geospatial",
		"edgeCol" : "None",
		"nodeCol" : "perUnit120Voltage",
		"nodeLabs" : "None",
		"edgeLabs" : "None",
		"customColormap" : "False",
		"scaleMin" : "None",
		"scaleMax" : "None",
		"rezSqIn" : "225",
		"faultType" : "None",
		"faultLoc" : "17720",
		"simTime" : "2000-01-01 0:00:00",
		**inputs
	}
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs)
	try:
		shutil.copyfile(pJoin(__neoMetaModel__._omfDir, "static", "publicFeeders", defaultInputs["feederName1"]+'.omd'), pJoin(modelDir, defaultInputs["feederName1"]+'.omd'))
	except:
		return False
	return creationCode

def _testingPlot():
	"""
	Internal helper for voltage drop testing plot processing.
	"""
	PREFIX = omf.omfDir + '/scratch/CIGAR/'
	# FNAME = 'test_base_R4-25.00-1.glm_CLEAN.glm'
	FNAME = 'test_Exercise_4_2_1.glm'
	# FNAME = 'test_ieee37node.glm'
	# FNAME = 'test_ieee123nodeBetter.glm'
	# FNAME = 'test_large-R5-35.00-1.glm_CLEAN.glm'
	# FNAME = 'test_medium-R4-12.47-1.glm_CLEAN.glm'
	# FNAME = 'test_smsSingle.glm'
	# Hack: Agg backend doesn't work for interactivity. Switch to something we can use:
	# plt.switch_backend('MacOSX')
	chart = drawPlot(PREFIX + FNAME, neatoLayout=True, edgeCol="PercentOfRating", nodeCol="perUnitVoltage", nodeLabs="Value", edgeLabs="Name", customColormap=True, rezSqIn=225)
	chart.savefig(PREFIX + "YO_WHATS_GOING_ON.png")
	# plt.show()

@neoMetaModel_test_setup
def _tests():
	''' Run the default model, then the fault the retired faultAnalysis model ran by default: phase A to ground on line 17720 of Olin Barre Fault. '''
	faultInputs = {"feederName1": "Olin Barre Fault", "nodeCol": "Voltage", "edgeCol": "Current", "rezSqIn": "400", "faultType": "SLG-A"}
	for suffix, inputs in [("", {}), (" Fault", faultInputs)]:
		modelLoc = pJoin(__neoMetaModel__._omfDir,"data","Model","admin","Automated Testing of " + modelName + suffix)
		# Blow away old test results if necessary.
		shutil.rmtree(modelLoc, ignore_errors=True)
		new(modelLoc, **inputs)
		__neoMetaModel__.runForeground(modelLoc)
		__neoMetaModel__.renderAndShow(modelLoc)
		with open(pJoin(modelLoc, "allOutputData.json")) as f:
			outData = json.load(f)
		assert ("tableHtml" in outData) == bool(inputs), "Only the fault run has a protective device table."
		assert not inputs or "BLOWN" in outData["tableHtml"], "The fault blows fuses."

if __name__ == '__main__':
	_tests()
	# _testingPlot()
