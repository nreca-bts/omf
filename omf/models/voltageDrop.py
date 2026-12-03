"""
The voltageDrop model runs loadflow in OpenDSS to show system voltages at all nodes. It can also put a fault on
one line and show how the fuses, reclosers, switches and sectionalizers respond; faults still run in GridLAB-D.
"""
import json, os, tempfile, shutil, csv, math, base64, glob, warnings, io, contextlib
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
from omf.solvers import gridlabd, opendss
from omf.solvers.opendss import dssConvert, gldToDss
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
# Simulation engine this model runs and the feeder formats it takes, converting GridLAB-D feeders; checked before each run and shown in the feeder map.
# Faults still run in GridLAB-D, so they need a GridLAB-D feeder.
feederEngine = 'OpenDSS'
feederFormats = ['OpenDSS', 'GridLAB-D']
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
	with open(feederPath) as f:
		omd = json.load(f)
	# Clear an earlier run's outputs, from either engine (a GridLAB-D run also writes the .glm it ran and the feeder's attachments),
	# so the page lists only those this run makes. A .glm the feeder was imported from stays.
	attachments = [glob.escape(os.path.basename(name)) for name in omd.get("attachments", {})]
	for pattern in ["output.png", "circuit.dss", "main.*.glm", "stdout.txt", "stderr.txt", "PID.txt", "*Dump.csv", "*_rating.csv", "*_state.csv", "Fault_check_out.txt", "Metrics_Output.csv", "statusTable.html"] + attachments:
		for path in glob.glob(pJoin(glob.escape(modelDir), pattern)):
			os.remove(path)
	# The word None in an input means no value.
	opt = lambda key: None if inputDict.get(key, "None") == "None" else inputDict[key]
	display = dict(
		neatoLayout = inputDict.get("layoutAlgorithm", "geospatial") != "geospatial",
		edgeCol = opt("edgeCol"),
		nodeCol = opt("nodeCol"),
		nodeLabs = opt("nodeLabs"),
		edgeLabs = opt("edgeLabs"),
		customColormap = inputDict.get("customColormap", "True") == "True",
		scaleMin = opt("scaleMin"),
		scaleMax = opt("scaleMax"),
		faultLoc = inputDict.get("faultLoc"),
		rezSqIn = int(inputDict["rezSqIn"]))
	if opt("faultType"):
		# Faults run in GridLAB-D's reliability module until OpenDSS has a fault mode here.
		if __neoMetaModel__.feederFormat(omd) == 'OpenDSS':
			raise Exception('Faults still run in GridLAB-D, so they need a GridLAB-D feeder. Choose No Fault to solve this OpenDSS feeder.')
		chart = drawPlot(feederPath, workDir=modelDir, faultType=opt("faultType"), simTime=inputDict.get("simTime") or '2000-01-01 0:00:00', **display)
		states = None # drawTable reads them from GridLAB-D's recorders.
	else:
		(volts, bases, currents, ratings, states), outData["notes"] = solveOpenDss(omd, modelDir)
		chart = drawMap(_mapTree(omd), volts, bases, currents, ratings, states, **display)
	chart.savefig(pJoin(modelDir,"output.png"))
	with open(pJoin(modelDir,"output.png"),"rb") as inFile:
		outData["voltageDrop"] = base64.standard_b64encode(inFile.read()).decode('ascii')
	# A fault adds the protective device status table. Saved faultAnalysis models, an alias of this model, always showed it.
	if opt("faultType") or inputDict.get("modelType") == "faultAnalysis":
		outData["tableHtml"] = drawTable(feederPath, workDir=modelDir, final=states)
		with open(pJoin(modelDir, "statusTable.html"), "w") as tabFile:
			tabFile.write(outData["tableHtml"])
	return outData

def solveOpenDss(omd, workDir):
	''' Solve the feeder in omd, a loaded .omd file, with OpenDSS, writing the circuit to circuit.dss in workDir. A GridLAB-D feeder is
	converted first and keeps GridLAB-D's per-unit bases and continuous ratings. Return (volts, bases, currents, ratings, states) for
	drawMap, and notes on the conversion and on the errors OpenDSS reported. With no fault, each protective device ends in the state the feeder gives it. '''
	tree, dssPath, notes = omd["tree"], pJoin(workDir, "circuit.dss"), []
	gridlab = __neoMetaModel__.feederFormat(omd) != 'OpenDSS'
	if gridlab:
		with warnings.catch_warnings(record=True) as caught:
			warnings.simplefilter('always')
			busOf = gldToDss.gldTreeToDss(tree, dssPath)
		notes = ['Converting the feeder to OpenDSS: ' + str(w.message) for w in caught if issubclass(w.category, UserWarning)]
	else:
		dssConvert.treeToDss([ob for ob in dssConvert.evilGldTreeToDssTree(tree) if str(ob.get('!CMD')).lower() not in ('export', 'show', 'plot')], dssPath)
		# Every bus, and each object on one, such as a load, which takes its bus's voltages.
		busOf = {}
		for ob in tree.values():
			busOf.update({ob[end]: ob[end] for end in ('from', 'to') if end in ob})
			if ob.get('object') == 'bus' or 'parent' in ob:
				busOf[ob['name']] = ob.get('parent', ob['name'])
	cwd, log = os.getcwd(), io.StringIO()
	try:
		with contextlib.redirect_stdout(log): # runDSS prints each error OpenDSS reports.
			opendss.runDSS(dssPath)
	finally:
		os.chdir(cwd) # OpenDSS works in the circuit's folder.
	dss = opendss.dss
	dss.Error.Number() # Reading the last error clears it, so the calls below don't raise it.
	errors = ['OpenDSS: ' + ' '.join(text.split()) for text in log.getvalue().split('WARNING: OpenDSS Error:')[1:]]
	# A circuit cut off from its source can converge to infinite voltages.
	if not dss.Solution.Converged() or not all(math.isfinite(volt) for volt in dss.Circuit.AllBusVMag()):
		raise Exception(' '.join(['The feeder did not solve in OpenDSS.'] + errors))
	notes += errors
	busVolts = {}
	for node, volt in zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusVMag()):
		bus, phase = node.rsplit('.', 1)
		if phase in ('1', '2', '3'):
			busVolts.setdefault(bus, [0.0, 0.0, 0.0])[int(phase) - 1] = volt
	volts = {name: busVolts.get(bus.lower(), [0.0, 0.0, 0.0]) for name, bus in busOf.items()}
	if gridlab:
		bases = _nominalVolts(tree, volts)
	else:
		busBases = {}
		for bus in dss.Circuit.AllBusNames():
			dss.Circuit.SetActiveBus(bus)
			busBases[bus] = dss.Bus.kVBase() * 1000
		bases = {name: busBases.get(bus.lower()) for name, bus in busOf.items()}
	# Named links, which the map draws, by the buses they join. A regulator, which the converter writes as one transformer per phase,
	# gets their summed currents, and so do parallel links, which the map draws as one line.
	linkByBuses = {}
	for ob in tree.values():
		if 'from' in ob and 'to' in ob and 'name' in ob:
			linkByBuses[frozenset(busOf.get(ob[end].strip('\'"'), '').lower() for end in ('from', 'to'))] = ob['name'].replace('"', '')
	currents, amps = {}, {}
	for element in dss.Circuit.AllElementNames():
		if element.split('.')[0].lower() not in ('line', 'transformer'):
			continue
		dss.Circuit.SetActiveElement(element)
		name = linkByBuses.get(frozenset(bus.split('.')[0].lower() for bus in dss.CktElement.BusNames()[:2]))
		if name is None:
			continue
		phases = currents.setdefault(name, [0j, 0j, 0j])
		amps[name] = max(amps.get(name, 0), dss.CktElement.NormalAmps())
		if dss.CktElement.Enabled():
			conductors = dss.CktElement.NumConductors()
			values = dss.CktElement.Currents()[:2 * conductors] # The from end's currents, real and imaginary parts.
			for node, real, imag in zip(dss.CktElement.NodeOrder(), values[::2], values[1::2]):
				if 1 <= node <= 3:
					phases[node - 1] += complex(real, imag)
	currents = {name: [abs(current) for current in phases] for name, phases in currents.items()}
	return (volts, bases, currents, _ratings(tree) if gridlab else amps, _protDevStates(tree)[1]), notes

def drawPlot(path, workDir=None, neatoLayout=False, edgeLabs=None, nodeLabs=None, edgeCol=None, nodeCol=None, faultLoc=None, faultType=None, customColormap=False, scaleMin=None, scaleMax=None, rezSqIn=400, simTime='2000-01-01 0:00:00', loadLoc=None):
	''' Run GridLAB-D on a feeder and draw a color-coded map of the voltage drop on it with drawMap.
	path is the full path to the GridLAB-D .glm file or OMF .omd file.
	workDir is where GridLAB-D will run, if it's None then a temp dir is used.
	faultType and faultLoc are the type of fault and the name of the line that it occurs on.
	The other arguments are drawMap's. Returns a matplotlib object.'''
	tree, attachments = _readFeeder(path)
	return drawMap(tree, *_solveGridlabd(tree, attachments, workDir, faultLoc, faultType, simTime), neatoLayout=neatoLayout, edgeLabs=edgeLabs, nodeLabs=nodeLabs,
		edgeCol=edgeCol, nodeCol=nodeCol, faultLoc=faultLoc, customColormap=customColormap, scaleMin=scaleMin, scaleMax=scaleMax, rezSqIn=rezSqIn, loadLoc=loadLoc)

def _solveGridlabd(tree, attachments, workDir, faultLoc, faultType, simTime):
	''' Run GridLAB-D on the feeder tree for 20 seconds from simTime, with the fault faultType on the line faultLoc when faultType is set,
	in workDir, or in a temp dir when it's None. Adds the objects the run needs to tree. Return (volts, bases, currents, ratings, states) for drawMap. '''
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
	
	# Get rid of schedules and climate:
	for key in list(tree.keys()):
		if _isWeather(tree[key]):
			del tree[key]
	# Make sure we have a voltage dump and current dump:
	tree[str(biggestKey*10 + 5)] = {"object":"voltdump","filename":"voltDump.csv"}
	tree[str(biggestKey*10 + 6)] = {"object":"currdump","filename":"currDump.csv"}
	# Record the phase states of each fuse, recloser, switch and sectionalizer.
	tree[feeder.getMaxKey(tree) + 1] = {
		'module': 'tape'
	}
	protDevTypes = _protDevStates(tree)[0]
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
	try:
		volts = _readDump(pJoin(workDir, 'voltDump.csv'))
	except:
		raise Exception('GridLAB-D failed to run with the following errors:\n' + gridlabOut['stderr'])
	return volts, _nominalVolts(tree, volts), _readDump(pJoin(workDir, 'currDump.csv')), _ratings(tree), _readFinalStates(protDevTypes, workDir)

def drawMap(tree, volts, bases, currents, ratings, states, neatoLayout=False, edgeLabs=None, nodeLabs=None, edgeCol=None, nodeCol=None, faultLoc=None, customColormap=False, scaleMin=None, scaleMax=None, rezSqIn=400, loadLoc=None):
	''' Draw a color-coded map of the voltage drop on the feeder tree from its solved power flow, by object name:
	volts and currents are the phase A, B and C magnitudes at each node and on each link, bases the volts that are one per unit at each node,
	ratings each link's continuous rating and states each protective device's final phase states.
	neatoLayout=True means the circuit is displayed using a force-layout approach.
	edgeCol property must be either 'Current', 'Power', 'Rating', 'PercentOfRating', or None
	nodeCol property must be either 'Voltage', 'VoltageImbalance', 'perUnitVoltage', 'perUnit120Voltage', or None
	edgeLabs and nodeLabs properties must be either 'Name', 'Value', or None
	edgeCol and nodeCol can be set to false to avoid coloring edges or nodes
	customColormap=True means use a one that is nicely scaled to perunit values highlighting extremes.
	faultLoc is the name of the line that edgeLabs='Fault' labels.
	Returns a matplotlib object.'''
	#edgeTupleRatings = ratings copy with to-from tuple as keys for labeling
	edgeTupleRatings = {}
	for edge in ratings:
		for obj in tree.values():
			if obj.get('name','').replace('"','') == edge:
				nodeFrom = obj.get('from')
				nodeTo = obj.get('to')
				coord = (nodeFrom, nodeTo)
				ratingVal = ratings.get(edge)
				edgeTupleRatings[coord] = round(ratingVal, 2)
	# Calculate average node voltage deviation. First, helper functions.
	def digits(x):
		''' Returns number of digits before the decimal in the float x. '''
		return math.ceil(math.log10(x+1))
	def avg(l):
		''' Average of a list of ints or floats. '''
		# HACK: add a small value to the denominator to avoid divide by zero for out of service locations (i.e. zero voltage).
		return sum(l)/(len(l) + 0.00000000000000001)
	# Tot it all up.
	nodeVolts = {}
	nodeVoltsPU = {}
	nodeVoltsPU120 = {}
	voltImbalances = {}
	for nodeName, phaseVolts in volts.items():
		allVolts = [phaseVolt for phaseVolt in phaseVolts if phaseVolt != 0.0]
		allVoltsPU = [phaseVolt/bases[nodeName] for phaseVolt in allVolts]
		allDiffs = []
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
	# Total and largest phase current on each link.
	edgeCurrentSum = {name: sum(phaseCurrents) for name, phaseCurrents in currents.items()}
	edgeCurrentMax = {name: max(phaseCurrents) for name, phaseCurrents in currents.items()}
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
				lineRating = ratings.get(edge) or 10.0**9 # Unrated, or rated 0.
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
				numPhases = int(phaseStr) if phaseStr.isdigit() else len(phaseStr) # OpenDSS feeders give a count, GridLAB-D feeders the letters.
				if (numPhases < 1) or (numPhases > 3):
					numPhases = 1
				linePhases[edge] = numPhases
				# Protective devices get their letter, and ! when a phase opened or blew.
				opened = objType in PROT_DEVICES and ('BLOWN' if objType == 'fuse' else 'OPEN') in states.get(obname, {}).values()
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
			edgeList = [ratings.get(n, 10.0**9) for n in edgeNames]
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

def _isWeather(ob):
	''' Whether ob is the schedules include or a weather object of a GridLAB-D feeder, which one power flow does not use. '''
	return ob.get("argument","") == "\"schedules.glm\"" or ob.get("tmyfile","") != ""

def _mapTree(omd):
	''' Return the objects of the loaded .omd file omd that the map draws: a GridLAB-D feeder's but its schedules and weather, as a GridLAB-D
	run leaves them out, or an OpenDSS feeder's buses, links and the objects on its buses, without the settings, curves and commands it holds. '''
	if __neoMetaModel__.feederFormat(omd) == 'OpenDSS':
		return {key: ob for key, ob in omd["tree"].items() if ob.get('object') == 'bus' or 'from' in ob or 'parent' in ob}
	return {key: ob for key, ob in omd["tree"].items() if not _isWeather(ob)}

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

def _readFinalStates(types, workDir):
	''' Return the first state that drawPlot's recorders wrote in workDir for each phase of each protective device, by device name. '''
	final = {name: {} for name in types}
	for key in PROT_DEVICES:
		if key in types.values():
			for phase in ['A', 'B', 'C']:
				for name, state in _readRecorder(pJoin(workDir, key + '_phase_' + phase + '_state.csv')).items():
					final.setdefault(name, {})[phase] = state
	return final

def _readDump(path):
	''' Return the phase A, B and C magnitudes in the GridLAB-D voltdump or currdump file at path, by object name. '''
	with open(path, newline='') as dumpFile:
		reader = csv.reader(dumpFile)
		next(reader) # Burn the header.
		next(reader) # The column names: name, then the real and imaginary parts of phases A, B and C.
		return {row[0]: [math.sqrt(float(row[i]) ** 2 + float(row[i + 1]) ** 2) for i in (1, 3, 5)] for row in reader}

def _nominalVolts(tree, names):
	''' Return the volts that are one per unit at each GridLAB-D node in names: its nominal_voltage, or else the swing bus's. '''
	feedVoltage, nameToObject = None, {}
	for ob in tree.values():
		if type(ob)==dict and ob.get('bustype','')=='SWING':
			feedVoltage = float(ob.get('nominal_voltage',1))
		nameToObject[ob.get('name','')] = ob
	nominals = {}
	for name in names:
		try:
			nominals[name] = float(nameToObject[name]['nominal_voltage'])
		except:
			nominals[name] = feedVoltage
	return nominals

def _ratings(tree):
	''' Return the continuous rating that GridLAB-D 4.0 gives each line (amps), transformer (kVA), regulator, fuse and switch in the GridLAB-D tree,
	by name: the smaller of a line configuration's summer and winter ratings, up to 10000; a transformer configuration's power rating; or the
	object's own continuous_rating. Ratings left unset are 1000. Reclosers and sectionalizers get none, as they had none when GridLAB-D recorded them,
	and nor do unnamed links, which the map does not draw. '''
	nameToObject = {ob.get('name','').strip('\'"'): ob for ob in tree.values()}
	ratings = {}
	for ob in tree.values():
		if 'name' not in ob:
			continue
		# The configuration written inside the object, as the GridLAB-D parser keeps it, or else the one it names.
		config = next((value for value in ob.values() if isinstance(value, dict) and value.get('omfEmbeddedConfigObject', '').startswith('configuration ')),
			nameToObject.get(str(ob.get('configuration','')).strip('\'"'), {}))
		if ob.get('object') in ('overhead_line', 'underground_line', 'triplex_line'):
			rating = min(10000, gldToDss._num(config, 'rating.summer.continuous', 'A', 1000), gldToDss._num(config, 'rating.winter.continuous', 'A', 1000))
		elif ob.get('object') == 'transformer':
			rating = gldToDss._num(config, 'power_rating', 'kVA') or sum(gldToDss._num(config, 'power' + phase + '_rating', 'kVA') for phase in 'ABC')
		elif ob.get('object') in ('regulator', 'fuse', 'switch'):
			rating = gldToDss._num(ob, 'continuous_rating', 'A', 1000)
		else:
			continue
		ratings[ob['name'].replace('"','')] = rating
	return ratings

def drawTable(path, workDir=None, final=None):
	''' Return an HTML table of the initial and final phase states of each protective device in the .glm or .omd feeder at path.
	final holds the final states by device name; without it, they are read from the recorders drawPlot left in workDir. '''
	types, initial = _protDevStates(_readFeeder(path)[0])
	if final is None:
		final = _readFinalStates(types, workDir)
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
	''' Run the default model, then the fault the retired faultAnalysis model ran by default: phase A to ground on line 17720 of Olin Barre Fault.
	Then run tax_a, a GridLAB-D feeder with an unnamed line, and the OpenDSS feeder ieee37.dss. '''
	faultInputs = {"feederName1": "Olin Barre Fault", "nodeCol": "Voltage", "edgeCol": "Current", "rezSqIn": "400", "faultType": "SLG-A"}
	for suffix, inputs in [("", {}), (" Fault", faultInputs), (" tax_a", {"feederName1": "tax_a"}), (" OpenDSS", {"feederName1": "ieee37.dss"})]:
		modelLoc = pJoin(__neoMetaModel__._omfDir,"data","Model","admin","Automated Testing of " + modelName + suffix)
		# Blow away old test results if necessary.
		shutil.rmtree(modelLoc, ignore_errors=True)
		new(modelLoc, **inputs)
		__neoMetaModel__.runForeground(modelLoc)
		__neoMetaModel__.renderAndShow(modelLoc)
		with open(pJoin(modelLoc, "allOutputData.json")) as f:
			outData = json.load(f)
		assert ("tableHtml" in outData) == ("faultType" in inputs), "Only the fault run has a protective device table."
		assert "faultType" not in inputs or "BLOWN" in outData["tableHtml"], "The fault blows fuses."

if __name__ == '__main__':
	_tests()
	# _testingPlot()
