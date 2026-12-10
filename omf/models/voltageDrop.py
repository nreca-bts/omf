"""
The voltageDrop model runs loadflow in OpenDSS to show system voltages at all nodes. It can also put a fault on
one line of a GridLAB-D feeder, operate the fuses, reclosers, switches and sectionalizers as GridLAB-D 4.0 did,
and show the circuit they leave.
"""
import json, os, tempfile, shutil, csv, math, base64, glob, warnings, io, contextlib, collections, copy, re, html
from os.path import join as pJoin
import networkx as nx
import matplotlib
from matplotlib import pyplot as plt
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
# Faults need a GridLAB-D feeder, as they follow its protective devices.
feederEngine = 'OpenDSS'
feederFormats = ['OpenDSS', 'GridLAB-D']
tooltip = "The voltageDrop model runs loadflow in OpenDSS to show system voltages at all nodes, optionally after a fault and the protective device response."
hidden = False
# Protective device classes and their map labels. Fuses have phase_X_status (GOOD or BLOWN) where the others have phase_X_state (CLOSED or OPEN).
PROT_DEVICES = {'fuse': 'F', 'recloser': 'R', 'switch': 'S', 'sectionalizer': 'X'}
# The link classes GridLAB-D 4.0 can put a fault on.
FAULTABLE = ('overhead_line', 'underground_line', 'fuse', 'switch')

def work(modelDir, inputDict):
	''' Run the model in its directory. '''
	outData = {}
	feederName = [x for x in os.listdir(modelDir) if x.endswith('.omd')][0][:-4]
	inputDict["feederName1"] = feederName
	feederPath = pJoin(modelDir, feederName + ".omd")
	with open(feederPath) as f:
		omd = json.load(f)
	_clearOutputs(modelDir, omd, ["output.png", "*Dump.csv", "*_rating.csv", "*_state.csv", "Fault_check_out.txt", "Metrics_Output.csv", "statusTable.html"])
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
	(volts, bases, currents, ratings, states), outData["notes"] = solveOpenDss(omd, modelDir, display["faultLoc"], opt("faultType"))
	chart = drawMap(_mapTree(omd), volts, bases, currents, ratings, states, **display)
	chart.savefig(pJoin(modelDir,"output.png"))
	with open(pJoin(modelDir,"output.png"),"rb") as inFile:
		outData["voltageDrop"] = base64.standard_b64encode(inFile.read()).decode('ascii')
	# A fault adds the protective device status table. Saved faultAnalysis models, an alias of this model, always showed it.
	if opt("faultType") or inputDict.get("modelType") == "faultAnalysis":
		outData["tableHtml"] = drawTable(feederPath, final=states)
		with open(pJoin(modelDir, "statusTable.html"), "w") as tabFile:
			tabFile.write(outData["tableHtml"])
	return outData

def _clearOutputs(modelDir, omd, patterns):
	''' Clear an earlier run's outputs from modelDir, so the page lists only those this run makes: the files that match patterns, circuit.dss,
	and the .glm files, logs and attachments of omd, the loaded feeder, that the model's GridLAB-D runs left there before it ran OpenDSS. A
	.glm the feeder was imported from stays. '''
	attachments = [glob.escape(os.path.basename(name)) for name in omd.get("attachments", {})]
	for pattern in patterns + ["circuit.dss", "main.*.glm", "stdout.txt", "stderr.txt", "PID.txt"] + attachments:
		for path in glob.glob(pJoin(glob.escape(modelDir), pattern)):
			os.remove(path)

def solveOpenDss(omd, workDir, faultLoc=None, faultType=None, values=None, after=None):
	''' Solve the feeder in omd, a loaded .omd file, with OpenDSS, writing the circuit to circuit.dss in workDir. A GridLAB-D feeder is
	converted first, with the snapshot values gldToDss.gldTreeToDss takes, and keeps GridLAB-D's per-unit bases and continuous ratings. With
	faultType, a GridLAB-D feeder's protective devices first respond to that fault on the link named faultLoc, as _fault says, and the circuit
	they leave is solved. after(busOf, elements), when given, runs once the circuit has solved and before its results are read, with the OpenDSS
	bus of each node and the OpenDSS elements of each link, by name; it can run OpenDSS commands, a new solve among them. Return (volts, bases,
	currents, ratings, states) for drawMap, where states are the protective devices' final states, and notes on the fault, the
	conversion and the errors OpenDSS reported. In a GridLAB-D feeder, phases that no closed path joins to the swing bus are left out of the
	circuit's links and get 0 V and 0 A. '''
	tree, dssPath, notes = omd["tree"], pJoin(workDir, "circuit.dss"), []
	gridlab = __neoMetaModel__.feederFormat(omd) != 'OpenDSS'
	# Without a fault, a GridLAB-D feeder's protective devices stay as it leaves them, and an OpenDSS feeder's, whose phases are not letters, get no states.
	states = _protDevStates(tree)[2 if gridlab else 1]
	if faultType and not gridlab:
		raise Exception('Faults need a GridLAB-D feeder, as they follow how its protective devices respond. Choose No Fault to solve this OpenDSS feeder.')
	if gridlab:
		# The feeder's objects and module settings, such as line_capacitance, with objects written 'class:id', such as 'node:12', and references
		# to them named as the converter names them.
		base = {key: dict(ob) for key, ob in tree.items() if 'object' in ob or 'module' in ob}
		feeder.removeNumberRefs(base)
		circuit = base
		if faultType:
			circuit, states, notes = _fault({key: ob for key, ob in base.items() if not _isWeather(ob)}, faultLoc, faultType)
		live = _livePhases(circuit)
		if live and not any(live.values()): # The fault took every phase off the swing bus, so nothing is energized and OpenDSS has no source.
			buses, links = _topology(base)
			volts = {name: [0.0, 0.0, 0.0] for name in buses}
			return (volts, _nominalVolts(tree, volts), {name: [0.0, 0.0, 0.0] for name in links}, _ratings(tree), states), notes
		# OpenDSS cannot solve a conductor that no closed path joins to the swing bus and nothing joins to ground, so each link keeps only
		# its closed phases that are live at both ends, and one with none is left out. A protective device's kept phases are set CLOSED, so a banked
		# one's majority over its fewer phases cannot open them.
		buses, solved = _topology(circuit)[0], {}
		for key, ob in circuit.items():
			if 'from' in ob and 'to' in ob and gldToDss._phases(ob):
				phases = _closedPhases(ob).intersection(*(live.get(buses.get(ob[end], ob[end]), set()) for end in ('from', 'to')))
				if not phases:
					continue
				if phases != set(gldToDss._phases(ob)):
					ob = dict(ob, phases=''.join(p for p in ob['phases'] if p.upper() in phases or p.upper() not in 'ABC'),
						**{f'phase_{p}_state': 'CLOSED' for p in phases if ob['object'] in PROT_DEVICES})
			solved[key] = ob
		circuit = solved
		with warnings.catch_warnings(record=True) as caught:
			warnings.simplefilter('always')
			busOf = gldToDss.gldTreeToDss(circuit, dssPath, values)
		notes += ['Converting the feeder to OpenDSS: ' + str(w.message) for w in caught if issubclass(w.category, UserWarning)]
	else:
		dssConvert.treeToDss([ob for ob in dssConvert.evilGldTreeToDssTree(tree) if str(ob.get('!CMD')).lower() not in ('export', 'show', 'plot')], dssPath)
		# Every bus, and each object on one, such as a load, which takes its bus's voltages.
		busOf = {}
		for ob in tree.values():
			busOf.update({ob[end]: ob[end] for end in ('from', 'to') if end in ob})
			if ob.get('object') == 'bus' or 'parent' in ob:
				busOf[ob['name']] = ob.get('parent', ob['name'])
	cwd, log, dss = os.getcwd(), io.StringIO(), opendss.dss
	try:
		with contextlib.redirect_stdout(log): # runDSS prints each error OpenDSS reports, as opendss.runDssCommand does for after's commands.
			opendss.runDSS(dssPath)
			dss.Error.Number() # Reading the last error clears it, so the calls below don't raise it.
			if not dss.Circuit.NumBuses() or not dss.Solution.Converged():
				raise ValueError('OpenDSS did not converge. Check the feeder and its load before using voltage or current results.')
			elements = _linkElements(tree, busOf)
			if after:
				after(busOf, elements)
				dss.Error.Number()
	finally:
		os.chdir(cwd) # OpenDSS works in the circuit's folder.
	errors = ['OpenDSS: ' + ' '.join(text.split()) for text in log.getvalue().split('WARNING: OpenDSS Error:')[1:]]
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
	# Each link gets the summed currents of its elements.
	currents, amps = {}, {}
	for name, linkElements in elements.items():
		phases = currents.setdefault(name, [0j, 0j, 0j])
		for element in linkElements:
			dss.Circuit.SetActiveElement(element)
			amps[name] = max(amps.get(name, 0), dss.CktElement.NormalAmps())
			if dss.CktElement.Enabled():
				conductors = dss.CktElement.NumConductors()
				parts = dss.CktElement.Currents()[:2 * conductors] # The from end's currents, real and imaginary parts.
				for node, real, imag in zip(dss.CktElement.NodeOrder(), parts[::2], parts[1::2]):
					if 1 <= node <= 3:
						phases[node - 1] += complex(real, imag)
	currents = {name: [abs(current) for current in phases] for name, phases in currents.items()}
	if gridlab:
		# OpenDSS leaves any part of the circuit that is cut off from its source floating, where GridLAB-D gives it 0 V and 0 A.
		buses, links = _topology(base)
		for name in set(links) - set(_topology(circuit)[1]): # A transformer or regulator the fault removed, or a link with no live phase,
			currents.setdefault(name, [0.0, 0.0, 0.0]) # keeping the current of a live link in parallel, which the map draws under its name.
		def zero(values, ob, *ends):
			''' Zero the phases of a node's or link's values that are dead at any of its ends. A split-phase one's values are its legs. '''
			phases = set.intersection(*(live.get(buses.get(end, end), set()) for end in ends))
			legs = 'S' in ob.get('phases', '') and ob['object'] != 'transformer'
			values[ob['name']] = [value if (phases if legs else phase in phases) else 0.0 for phase, value in zip('ABC', values[ob['name']])]
		for ob in base.values():
			if ob.get('name') in volts:
				zero(volts, ob, ob['name'])
			elif ob.get('name') in currents and 'from' in ob:
				zero(currents, ob, ob['from'], ob['to'])
	# A circuit cut off from its source can converge to infinite voltages.
	if not dss.Solution.Converged() or not all(math.isfinite(volt) for phases in volts.values() for volt in phases):
		raise Exception(' '.join(['The feeder did not solve in OpenDSS.'] + errors))
	return (volts, bases, currents, _ratings(tree) if gridlab else amps, states), notes

def _linkElements(tree, busOf):
	''' Return the lines and transformers of the circuit OpenDSS has loaded that make up each named link of the feeder tree, which the map
	draws, by link name, matching the buses they join: a regulator, which the converter writes as one transformer per phase, gets all of
	them, and so do parallel links, which the map draws as one line. busOf is the OpenDSS bus of each node, by name. '''
	linkByBuses, elements = {}, {}
	for ob in tree.values():
		if 'from' in ob and 'to' in ob and 'name' in ob:
			linkByBuses[frozenset(busOf.get(ob[end].strip('\'"'), '').lower() for end in ('from', 'to'))] = ob['name'].replace('"', '')
	for element in opendss.dss.Circuit.AllElementNames():
		if element.split('.')[0].lower() not in ('line', 'transformer'):
			continue
		opendss.dss.Circuit.SetActiveElement(element)
		name = linkByBuses.get(frozenset(bus.split('.')[0].lower() for bus in opendss.dss.CktElement.BusNames()[:2]))
		if name is not None:
			elements.setdefault(name, []).append(element)
	return elements

def _fault(tree, faultLoc, faultType):
	''' Put the fault faultType on the link named faultLoc in a copy of the GridLAB-D tree, and operate its protective devices as GridLAB-D
	4.0's reliability module did when this model ran it, which applied the fault at the first time step. Return the copy as the devices
	leave it, the final states of phases A, B and C of each protective device, by name, and notes.
	- The fault takes its phases off those the link has closed. A fuse has none then, as GridLAB-D 4.0 gives a fuse its phases at its
	first sync, after the fault, so a fault on a fuse's phases changes nothing. A one-phase fault on a phase the link lacks takes none but still runs.
	- A faulted fuse, or else the first of these devices going up from the link, responds: a fuse blows the phases taken; a recloser, or a
	sectionalizer with a recloser above it, opens every phase, or those taken if its operating_mode is INDIVIDUAL; a transformer or regulator
	is removed. With none of these, the swing bus loses the phases taken.
	- Below that device, or below the link under it when no phase was taken, each link keeps the phases its from bus still has, and each
	protective device opens or blows its other phases of A, B and C. A fuse keeps none, so everything below the first fuse goes dead. '''
	tree = copy.deepcopy(tree)
	buses, links = _topology(tree)
	link = links.get(faultLoc)
	if link is None:
		raise Exception(f'The Fault Location, {faultLoc}, names no line or other link on the feeder.')
	if link['object'] not in FAULTABLE:
		raise Exception(f'The Fault Location, {faultLoc}, is a {link["object"]}. Faults go on overhead lines, underground lines, fuses and switches, as in GridLAB-D.')
	nodes, states = {ob['name']: ob for ob in tree.values() if ob.get('name') in buses}, _protDevStates(tree)[2]
	parents, children = {}, collections.defaultdict(list)
	for name, ob in links.items():
		parents[buses.get(ob['to'], ob['to'])] = name
		children[buses.get(ob['from'], ob['from'])].append(name)
	end = lambda name, side: buses.get(links[name][side], links[name][side])
	def upstream(name):
		''' The links above link name, nearest first. '''
		seen = set()
		while end(name, 'from') in parents and end(name, 'from') not in seen:
			seen.add(end(name, 'from'))
			name = parents[end(name, 'from')]
			yield name
	atFault = lambda name: set() if links[name]['object'] == 'fuse' else _closedPhases(links[name])
	def operate(name, phases):
		''' Blow or open these phases of protective device name. A switch, recloser or sectionalizer first takes the states it has, as GridLAB-D 4.0
		switched a banked one whose phases the fault removed to INDIVIDUAL. '''
		fuse = links[name]['object'] == 'fuse'
		if not fuse:
			links[name].update({'phase_' + phase + '_state': state for phase, state in states[name].items()}, operating_mode='INDIVIDUAL')
		for phase in phases:
			states[name][phase] = links[name]['phase_' + phase + ('_status' if fuse else '_state')] = 'BLOWN' if fuse else 'OPEN'
	kind, _, wanted = faultType.partition('-')
	own, single = gldToDss._phases(link), kind in ('SLG', 'OC', 'OC1')
	if wanted == 'X': # Random: the phase GridLAB-D 4.0 picks, or the one it leaves out of a two-phase fault on three closed phases.
		wanted = _gridlabdChoice(tree, faultLoc, own) if single else 'ABC'.replace(_gridlabdChoice(tree, faultLoc, 'CBA'), '') if len(atFault(faultLoc)) == 3 else 'ABC'
	taken = atFault(faultLoc) & set(wanted or 'ABC')
	if not taken and not (single and wanted not in own):
		return tree, states, [f'{faultLoc} is a fuse, and a fault on a fuse changes nothing, as in GridLAB-D 4.0.' if link['object'] == 'fuse'
			else f'The fault changes nothing, as {faultLoc} has none of the phases it faults closed.']
	notes = [] if taken else [f'{faultLoc} has no phase {wanted}, so the fault takes no phase. As in GridLAB-D 4.0, the devices below still respond.']
	below, device = faultLoc, faultLoc if link['object'] == 'fuse' else None # A fuse responds to a fault on itself.
	for up in () if device else upstream(faultLoc):
		if links[up]['object'] in ('fuse', 'recloser', 'transformer', 'regulator') or links[up]['object'] == 'sectionalizer' and any(links[u]['object'] == 'recloser' for u in upstream(up)):
			device = up
			break
		below = up
	passing = {} # The phases the device passes once it operates.
	if device is None:
		source = nodes[end(below, 'from')]
		source['phases'] = ''.join(phase for phase in source['phases'] if phase not in taken)
	elif links[device]['object'] == 'fuse':
		operate(device, taken)
		passing[device] = _closedPhases(links[device])
	elif links[device]['object'] in ('recloser', 'sectionalizer'):
		operate(device, taken if links[device].get('operating_mode', 'BANKED').upper() == 'INDIVIDUAL' else gldToDss._phases(links[device]))
		passing[device] = _closedPhases(links[device])
	else: # GridLAB-D takes it to explode, removing all its phases.
		tree = {key: ob for key, ob in tree.items() if ob is not links[device]}
		passing[device] = set()
	if taken and device is None:
		start = end(below, 'from')
		phases = {start: set(gldToDss._phases(nodes[start]))}
	else:
		first = device if taken else below
		start = end(first, 'to')
		phases = {start: set(gldToDss._phases(nodes.get(start, {}))) & passing.get(first, atFault(first))}
	stack = [start]
	while stack:
		here = stack.pop()
		for name in children[here]:
			passes = passing.get(name, atFault(name))
			kept = passes if 'S' in links[name].get('phases', '') and passes & phases[here] else passes & phases[here] # Split-phase links keep theirs.
			if links[name]['object'] in PROT_DEVICES:
				operate(name, set('ABC') - kept)
			there = end(name, 'to')
			if there not in phases:
				phases[there] = set(gldToDss._phases(nodes.get(there, {}))) & kept
				stack.append(there)
	return tree, states, notes

def _gridlabdChoice(tree, name, choices):
	''' Return the item of choices that GridLAB-D 4.0 picks at random for the object name in the GridLAB-D tree. GridLAB-D seeds each
	object's generator from the C library's rand() while the feeder loads, before it seeds rand(), so with glibc the pick follows from
	the object's place among the tree's objects in key order. '''
	place = [ob.get('name') for key, ob in sorted(tree.items(), key=lambda item: int(item[0])) if 'object' in ob].index(name)
	words = [1] # glibc's rand() after srand(1): its result k is word k + 344 shifted right a bit.
	for i in range(1, place + 345):
		words.append(16807 * words[-1] % 2147483647 if i < 31 else words[i - 31] if i < 34 else (words[i - 31] + words[i - 3]) % 2 ** 32)
	state = words[-1] >> 1
	while True: # GridLAB-D's default generator, with its state cut to 32 bits, and the unit number it draws.
		state = 44485709377909 * state % 2 ** 32
		unit = (state >> 16 & 0x7fff) / 32768
		if unit:
			return choices[int(unit * len(choices))]

def _topology(tree):
	''' Return the bus of each node of the GridLAB-D tree, by name, as a child node is on its parent's bus, and the tree's links by name, an
	unnamed one by the name the converter gives it. '''
	nodes = {ob['name']: ob for ob in tree.values() if ob.get('object') in gldToDss._NODES and 'name' in ob}
	buses = {}
	for name in nodes:
		bus = name
		while nodes[bus].get('parent') in nodes:
			bus = nodes[bus]['parent']
		buses[name] = bus
	return buses, {ob.get('name', f"{ob['object']}_{key}"): ob for key, ob in tree.items() if 'from' in ob and 'to' in ob}

def _closedPhases(ob):
	''' Return the phases, of A, B and C, that the GridLAB-D link ob closes: all of a line's, but not the open or blown phases of a protective device. '''
	return {phase for phase in gldToDss._phases(ob) if ob.get('object') not in PROT_DEVICES or not gldToDss._isOpen(ob, phase)}

def _livePhases(tree):
	''' Return the phases, of A, B and C, that reach each bus of the GridLAB-D tree from its swing bus through the closed phases of its links,
	by bus name. A split-phase bus gets the phase of the transformer that feeds it. '''
	buses, links = _topology(tree)
	paths = collections.defaultdict(list)
	for ob in links.values():
		ends = [buses.get(ob[side], ob[side]) for side in ('from', 'to')]
		paths[ends[0]].append((ends[1], _closedPhases(ob)))
		paths[ends[1]].append((ends[0], _closedPhases(ob)))
	live = {buses[ob['name']]: set(gldToDss._phases(ob)) for ob in tree.values() if ob.get('name') in buses and ob.get('bustype', '').upper().startswith('SWING')}
	stack = list(live)
	while stack:
		bus = stack.pop()
		for other, closed in paths[bus]:
			if not live[bus] & closed <= live.setdefault(other, set()):
				live[other] |= live[bus] & closed
				stack.append(other)
	return live

def drawPlot(path, workDir=None, neatoLayout=False, edgeLabs=None, nodeLabs=None, edgeCol=None, nodeCol=None, customColormap=False, scaleMin=None, scaleMax=None, rezSqIn=400, loadLoc=None):
	''' Run GridLAB-D on the GridLAB-D .glm file or OMF .omd file at path, in workDir or a temp dir when it's None, and draw the voltage drop
	on it with drawMap, whose arguments the others are. phaseBalance and evInterconnection draw their feeders with it. The run covers 20 seconds
	from 2000-01-01 0:00:00 without schedules or weather, and leaves voltDump.csv and currDump.csv in workDir. Returns a matplotlib object. '''
	tree, attachments = _readFeeder(path)
	for key in list(tree):
		if _isWeather(tree[key]):
			del tree[key]
		elif 'clock' in tree[key]:
			tree[key].update(starttime="'2000-01-01 0:00:00'", stoptime="'2000-01-01 00:00:20'")
	tree[feeder.getMaxKey(tree) + 1] = {'object': 'voltdump', 'filename': 'voltDump.csv'}
	tree[feeder.getMaxKey(tree) + 1] = {'object': 'currdump', 'filename': 'currDump.csv'}
	workDir = workDir or tempfile.mkdtemp()
	gridlabOut = gridlabd.runInFilesystem(tree, attachments=attachments, workDir=workDir)
	try:
		volts = _readDump(pJoin(workDir, 'voltDump.csv'))
	except:
		raise Exception('GridLAB-D failed to run with the following errors:\n' + gridlabOut['stderr'])
	return drawMap(tree, volts, _nominalVolts(tree, volts), _readDump(pJoin(workDir, 'currDump.csv')), _ratings(tree), _protDevStates(tree)[2], neatoLayout=neatoLayout,
		edgeLabs=edgeLabs, nodeLabs=nodeLabs, edgeCol=edgeCol, nodeCol=nodeCol, customColormap=customColormap, scaleMin=scaleMin, scaleMax=scaleMax, rezSqIn=rezSqIn, loadLoc=loadLoc)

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
	''' Return the class of each protective device in tree, the initial state of each phase it has, and the state the GridLAB-D feeder
	leaves each of its phases A, B and C in without a fault (open or blown as the converter takes it, else closed or good), by device name. '''
	types, initial, states = {}, {}, {}
	for key, obj in tree.items():
		obType = obj.get('object')
		if obType in PROT_DEVICES:
			name = obj.get('name', f'{obType}_{key}') # An unnamed one by the name the converter gives it.
			types[name] = obType
			prop, default = ('_status', 'GOOD') if obType == 'fuse' else ('_state', 'CLOSED')
			initial[name] = {phase: obj.get('phase_' + phase + prop, default) for phase in 'ABC' if phase in obj.get('phases', '')}
			states[name] = {phase: ('BLOWN' if obType == 'fuse' else 'OPEN') if gldToDss._isOpen(obj, phase) else default for phase in 'ABC'}
	return types, initial, states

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
			feedVoltage = gldToDss._num(ob, 'nominal_voltage', 'V', 1)
		nameToObject[ob.get('name','').strip("'\"")] = ob
	nominals = {}
	for name in names:
		ob = nameToObject.get(name, {})
		nominals[name] = gldToDss._num(ob, 'nominal_voltage', 'V') if ob.get('nominal_voltage') else feedVoltage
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

def drawTable(path, final=None):
	''' Return an HTML table of the initial and final phase states of each protective device in the .glm or .omd feeder at path.
	final holds the final states by device name; without it, the devices stay as the feeder leaves them without a fault. '''
	types, initial, states = _protDevStates(_readFeeder(path)[0])
	if final is None:
		final = states
	phaseStates = lambda states: ''.join("Phase " + phase + " = " + html.escape(state) + "</br>" for phase, state in states.items())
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
		changes = ''.join("Phase " + phase + " : " + html.escape(init[phase]) + " -> " + html.escape(state) + "</br>" for phase, state in final[device].items() if phase in init and init[phase] != state)
		html_str += "<tr><td>" + html.escape(device) + "</td><td>" + types[device].capitalize() + " (" + PROT_DEVICES[types[device]] + ")</td><td>" + phaseStates(init) + "</td><td>" + phaseStates(final[device]) + "</td>"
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
	Then run tax_a, a GridLAB-D feeder with an unnamed line, and the OpenDSS feeder ieee37.dss, and check that a feeder's line_capacitance
	setting reaches the circuit. '''
	faultInputs = {"feederName1": "Olin Barre Fault", "nodeCol": "Voltage", "edgeCol": "Current", "rezSqIn": "400", "faultType": "SLG-A"}
	# The phases GridLAB-D 4.0 blew or opened for that fault, by device, as its Protective Device Status table listed them.
	gridlabdChanges = {"R1201": "A", "F6537": "A", "F7423": "A", "F5187": "ABC", "F6171": "ABC", "F7167": "ABC",
		"SW1064-Ax1": "ABC", "SW1064-Bx1": "ABC", "SW1139-Ax1": "ABC", "SW1139-Bx1": "ABC", "SW1420-Ax1": "ABC", "SW1420-Bx1": "ABC"}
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
		if "faultType" in inputs:
			rows = re.findall(r'<tr><td>(.*?)</td>(.*?)</tr>', outData["tableHtml"])
			changes = {name: ''.join(re.findall(r'Phase (\w) : ', cells)) for name, cells in rows}
			assert {name: phases for name, phases in changes.items() if phases} == gridlabdChanges, "The fault changes the devices and phases GridLAB-D 4.0 changed."
	# The powerflow module's line_capacitance, which is no object, reaches the converter.
	with open(pJoin(__neoMetaModel__._omfDir, "static", "publicFeeders", "ieee37fixed.omd")) as f:
		omd = json.load(f)
	for ob in omd["tree"].values():
		if ob.get('nominal_voltage'):
			ob['nominal_voltage'] = f"{gldToDss._num(ob, 'nominal_voltage', 'V') / 1000} kV"
		if ob.get("module") == "powerflow":
			ob["line_capacitance"] = "true"
	with tempfile.TemporaryDirectory() as workDir:
		(_, bases, _, _, _), _ = solveOpenDss(omd, workDir)
		assert bases['ob711'] == 4800, 'GridLAB-D kV and V give the same per-unit base.'
		with open(pJoin(workDir, "circuit.dss")) as dssFile:
			assert re.search(r'cmatrix=\[[^\]]*[1-9]', dssFile.read()), "The circuit has the feeder's line capacitance."

if __name__ == '__main__':
	_tests()
	# _testingPlot()
