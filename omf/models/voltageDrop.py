"""
The voltageDrop model runs loadflow in OpenDSS to show system voltages at all nodes. It can also put a fault on
one line of a GridLAB-D feeder, operate the fuses, reclosers, switches and sectionalizers as GridLAB-D 4.0 did,
and show the circuit they leave.
"""
import json, os, tempfile, shutil, csv, math, base64, glob, warnings, io, contextlib, collections, copy, re, html
from os.path import join as pJoin
from pathlib import Path
import networkx as nx
import matplotlib
from matplotlib import pyplot as plt
# OMF imports
import omf
from omf.solvers.gridlabd import feeder
from omf.solvers import geo, gridlabd, opendss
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
	feederName = __neoMetaModel__.selectedFeederName(modelDir, inputDict)
	feederPath = pJoin(modelDir, feederName + ".omd")
	with open(feederPath) as f:
		omd = json.load(f)
	_clearOutputs(modelDir, omd, ["output.png", "*Dump.csv", "*_rating.csv", "*_state.csv", "Fault_check_out.txt", "Metrics_Output.csv", "statusTable.html", "voltageDropNodes.csv"])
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
		faultLoc = inputDict.get("faultLoc") if opt("faultType") else None,
		rezSqIn = int(inputDict.get("rezSqIn") or 400))
	(volts, bases, currents, ratings, states), outData["notes"] = solveOpenDss(omd, modelDir, display["faultLoc"], opt("faultType"))
	chart = drawMap(_mapTree(omd), volts, bases, currents, ratings, states, **display)
	chart.savefig(pJoin(modelDir,"output.png"))
	plt.close(chart)
	with open(pJoin(modelDir,"output.png"),"rb") as inFile:
		outData["voltageDrop"] = base64.standard_b64encode(inFile.read()).decode('ascii')
	# Per-unit voltages by name, which the result map offers as overlays.
	nodes = nodeVoltageCsv(volts, bases)
	with open(pJoin(modelDir, "voltageDropNodes.csv"), "w", newline='') as nodeFile:
		nodeFile.write(nodes)
	outData["voltageMap"] = resultMap(omd, {"voltageDropNodes.csv": {"csv": nodes, "colorOnLoadColumnIndex": "1"}})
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

def _gridlabNames(tree):
	"""Use the converter's identifiers for topology, plotted results and device states."""
	objects = {key: dict(ob) for key, ob in tree.items() if 'object' in ob or 'module' in ob}
	for ob in objects.values():
		for field in ('name', 'parent', 'from', 'to', 'configuration'):
			if field in ob and isinstance(ob[field], str):
				ob[field] = ob[field].strip("'\"")
	feeder.removeNumberRefs(objects)
	return objects


def solveOpenDss(omd, workDir, faultLoc=None, faultType=None, values=None, after=None, sourceImpedance=None):
	''' Solve the feeder in omd, a loaded .omd file, with OpenDSS, writing the circuit to circuit.dss in workDir. A GridLAB-D feeder is
	converted first, with the snapshot values and optional sourceImpedance gldToDss.gldTreeToDss takes, and keeps GridLAB-D's per-unit bases and continuous ratings. With
	faultType, a GridLAB-D feeder's protective devices first respond to that fault on the link named faultLoc, as _fault says, and the circuit
	they leave is solved. after(busOf, elements), when given, runs once the circuit has solved and before its results are read, with the OpenDSS
	bus of each node and the OpenDSS elements of each link, by name; it can run OpenDSS commands, a new solve among them. Return (volts, bases,
	currents, ratings, states) for drawMap, where states are the protective devices' final states, and notes on the fault, the
	conversion and the errors OpenDSS reported. In a GridLAB-D feeder, phases that no closed path joins to the swing bus are left out of the
	circuit's links and get 0 V and 0 A. '''
	tree, dssPath, notes = omd["tree"], pJoin(workDir, "circuit.dss"), []
	gridlab = __neoMetaModel__.feederFormat(omd) != 'OpenDSS'
	if gridlab:
		tree = _gridlabNames(tree)
		if faultLoc:
			faultLoc = faultLoc.strip("'\"")
	# Without a fault, a GridLAB-D feeder's protective devices stay as it leaves them, and an OpenDSS feeder's, whose phases are not letters, get no states.
	states = _protDevStates(tree)[2 if gridlab else 1]
	if faultType and not gridlab:
		raise Exception('Faults need a GridLAB-D feeder, as they follow how its protective devices respond. Choose No Fault to solve this OpenDSS feeder.')
	elements = {}
	if gridlab:
		base = tree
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
			busOf = gldToDss.gldTreeToDss(circuit, dssPath, values, linkElements=elements, sourceImpedance=sourceImpedance)
		notes += ['Converting the feeder to OpenDSS: ' + str(w.message) for w in caught if issubclass(w.category, UserWarning)]
	else:
		dssConvert.treeToDss([ob for ob in dssConvert.evilGldTreeToDssTree(tree) if str(ob.get('!CMD')).lower() not in ('export', 'show', 'plot')], dssPath)
		# Every bus, and each object on one, such as a load, which takes its bus's voltages.
		busOf = {}
		for ob in tree.values():
			if ob.get('object') in ('line', 'transformer') and 'from' in ob:
				elements[ob['name']] = [ob['object'] + '.' + ob['name']]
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
			if dss.Circuit.SetActiveElement(element) < 0:
				raise ValueError(f'OpenDSS could not find {element} to read currents for {name}.')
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
			currents[name] = [0.0, 0.0, 0.0]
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
		path = set()
		while bus not in buses and nodes[bus].get('parent') in nodes:
			if bus in path:
				raise ValueError(f'GridLAB-D node parent cycle at {bus}.')
			path.add(bus)
			bus = nodes[bus]['parent']
		root = buses.get(bus, bus)
		buses[bus] = root
		for child in path:
			buses[child] = root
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

def _solvedDeviceStates(path, devices):
	"""Read final device states from the GridLAB-D XML savefile after protection operated."""
	# A recorder can sample before a fuse opens and never sample again when the
	# feeder's minimum timestep exceeds the snapshot. The savefile runs at exit.
	# GridLAB-D 4 writes raw names (including unescaped '&') in one tag per line.
	# Its GLM savefile omits inherited fields such as sectionalizer phase states.
	states = {}
	startTags = {f'<{kind}>': kind for kind in PROT_DEVICES}
	kind = None
	with path.open(errors='replace') as dump:
		for line in dump:
			tag = line.strip()
			if tag in startTags:
				kind = startTags[tag]
				fields = {}
			elif kind and tag == f'</{kind}>':
				name = fields.get('name')
				if name in devices:
					suffix = 'status' if kind == 'fuse' else 'state'
					states[name] = {p: fields.get(f'phase_{p}_{suffix}') for p in devices[name]}
				kind = None
			elif kind:
				match = re.fullmatch(r'<(name|phase_[ABC]_(?:status|state))>(.*)</\1>', tag)
				if match:
					fields[match[1]] = match[2]
	for name, phases in devices.items():
		if name not in states or any(not states[name][p] for p in phases):
			raise RuntimeError(f'GridLAB-D did not save the final phase states of {name}.')
	return states


def drawPlot(path, workDir=None, neatoLayout=False, edgeLabs=None, nodeLabs=None, edgeCol=None, nodeCol=None, customColormap=False, scaleMin=None, scaleMax=None, rezSqIn=400, loadLoc=None, returnDeviceStates=False):
	''' Run GridLAB-D on the GridLAB-D .glm file or OMF .omd file at path, in workDir or a temp dir when it's None, and draw the voltage drop
	on it with drawMap, whose arguments the others are. phaseBalance and evInterconnection draw their feeders with it. The run covers 20 seconds
	from 2000-01-01 0:00:00 without schedules or weather, and leaves voltDump.csv and currDump.csv in workDir. Returns the chart or, with returnDeviceStates, the chart and final protective device states. '''
	tree, attachments = _readFeeder(path)
	for key in list(tree):
		if _isWeather(tree[key]):
			del tree[key]
		elif 'clock' in tree[key]:
			tree[key].update(starttime="'2000-01-01 0:00:00'", stoptime="'2000-01-01 00:00:20'")
	tree[feeder.getMaxKey(tree) + 1] = {'object': 'voltdump', 'filename': 'voltDump.csv'}
	tree[feeder.getMaxKey(tree) + 1] = {'object': 'currdump', 'filename': 'currDump.csv'}
	# EV studies reuse the same directory across scenarios. Require both
	# measurements from this solve, even if an earlier one succeeded.
	folder = contextlib.nullcontext(workDir) if workDir else tempfile.TemporaryDirectory()
	with folder as directory, contextlib.ExitStack() as cleanup:
		if returnDeviceStates:
			normalized = _gridlabNames(tree)
			for key, ob in normalized.items():
				if ob.get('object') in PROT_DEVICES:
					tree[key].setdefault('name', ob.get('name', f"{ob['object']}_{key}"))
			devices = _protDevStates(normalized)[1]
			if devices:
				# Each solve has a private dump. Keep it out of the model's raw downloads.
				with tempfile.NamedTemporaryFile(dir=directory, suffix='.xml', delete=False) as tmp:
					dump = Path(tmp.name)
				cleanup.callback(dump.unlink, missing_ok=True)
				tree[feeder.getMaxKey(tree) + 1] = {'#set': 'savefile=' + dump.name}
		voltageFile = Path(directory, 'voltDump.csv')
		currentFile = Path(directory, 'currDump.csv')
		voltageFile.unlink(missing_ok=True)
		currentFile.unlink(missing_ok=True)
		gridlabOut = gridlabd.runInFilesystem(tree, attachments=attachments, workDir=directory)
		errors = gridlabOut.get('stderr', '')
		if any(marker in errors for marker in ('ERROR', 'FATAL', 'Traceback')) or not (voltageFile.is_file() and currentFile.is_file()):
			raise RuntimeError('GridLAB-D failed to produce voltage and current dumps. ' + errors)
		volts, currents = _readDump(voltageFile), _readDump(currentFile)
		if returnDeviceStates:
			states = _solvedDeviceStates(dump, devices) if devices else {}
		else:
			states = _protDevStates(tree)[2]
	chart = drawMap(tree, volts, _nominalVolts(tree, volts), currents, _ratings(tree), states, neatoLayout=neatoLayout,
		edgeLabs=edgeLabs, nodeLabs=nodeLabs, edgeCol=edgeCol, nodeCol=nodeCol, customColormap=customColormap, scaleMin=scaleMin, scaleMax=scaleMax, rezSqIn=rezSqIn, loadLoc=loadLoc)
	return (chart, states) if returnDeviceStates else chart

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
	graph = feeder.treeToNxGraph(tree)
	if neatoLayout:
		positions = {name: tuple(point) for name, point in nx.kamada_kawai_layout(graph).items()}
	else:
		graph.remove_nodes_from([n for n, data in graph.nodes(data=True) if data.get('pos', (0, 0)) == (0, 0)])
		# The feeder stores (latitude, longitude). Plot longitude on the horizontal axis.
		positions = {n: data['pos'][::-1] for n, data in graph.nodes(data=True)}

	# A measured zero (e.g. after a fault) is distinct from a missing measurement.
	nodeValues, nodeLabels = {}, {}
	for node in graph:
		if nodeLabs == 'Name':
			nodeLabels[node] = node
		elif nodeLabs == 'Load' and node == loadLoc:
			nodeLabels[node] = 'LOAD: ' + node
		if node not in volts:
			continue
		active = [v for v in volts[node] if v]
		mean = sum(active) / len(active) if active else 0
		if nodeCol == 'Voltage':
			nodeValues[node] = mean
		elif nodeCol == 'VoltageImbalance' and len(active) == 3:
			nodeValues[node] = 100 * (max(active) - min(active)) / mean
		elif nodeCol in ('perUnitVoltage', 'perUnit120Voltage') and bases.get(node):
			nodeValues[node] = mean / bases[node] * (120 if nodeCol == 'perUnit120Voltage' else 1)
		if nodeLabs == 'Value' and node in nodeValues:
			nodeLabels[node] = f'{nodeValues[node]:.2f}'

	edgeValues, edgeLabels, widths = {}, {}, []
	for edge in graph.edges:
		data = graph.edges[edge]
		name = data.get('name', '').strip('"')
		kind = data.get('object')
		phases = str(data.get('phases', '')).strip('"')
		count = int(phases) if phases.isdigit() else sum(p in phases for p in 'ABC')
		widths.append(count if 1 <= count <= 3 else 1)
		amps = currents.get(name)
		rating = ratings.get(name)
		# GridLAB-D transformer configurations give kVA, while the map compares amperes.
		# Convert to primary amps using the rated phase-to-neutral voltage.
		if kind == 'transformer' and rating and ('configuration' in data or any(
			isinstance(v, dict) and v.get('omfEmbeddedConfigObject', '').startswith('configuration ') for v in data.values())):
			base = bases.get(data['from'])
			rating = rating * 1000 / (count * base) if count and base else None
		if edgeCol == 'Rating' and rating:
			edgeValues[edge] = rating
		elif edgeCol == 'PercentOfRating' and amps and rating:
			edgeValues[edge] = 100 * max(amps) / rating
		elif edgeCol == 'Current' and amps:
			edgeValues[edge] = sum(amps)
		elif edgeCol == 'Power' and amps and data['from'] in volts:
			# The solver reports current at the from end, including on transformers.
			edgeValues[edge] = sum(i * v for i, v in zip(amps, volts[data['from']])) / 1000

		if edgeLabs == 'Name' and name:
			edgeLabels[edge] = name
		elif edgeLabs == 'Fault' and name and faultLoc and name == faultLoc.strip("'\""):
			edgeLabels[edge] = 'FAULT: ' + name
		elif edgeLabs == 'Value' and edge in edgeValues:
			edgeLabels[edge] = f'{edgeValues[edge]:.2f}'
		elif edgeLabs == 'ProtDevs' and kind in PROT_DEVICES:
			opened = ('BLOWN' if kind == 'fuse' else 'OPEN') in states.get(name, {}).values()
			edgeLabels[edge] = PROT_DEVICES[kind] + ('!' if opened else '')

	size = math.sqrt(float(rezSqIn))
	chart, ax = plt.subplots(figsize=(size, size))
	ax.set_axis_off()
	ax.set_aspect('equal')
	cmap = plt.get_cmap('viridis')
	if customColormap:
		cmap = matplotlib.colors.LinearSegmentedColormap.from_list('custColMap',
			[(0, 'blue'), (.15, 'darkgray'), (.7, 'darkgray'), (1, 'red')])
		cmap.set_under('black')
	units = {'Voltage': 'Voltage (V)', 'VoltageImbalance': 'Voltage imbalance (%)',
		'perUnitVoltage': 'Voltage (p.u.)', 'perUnit120Voltage': '120 V base (V)',
		'Current': 'Current (A)', 'Power': 'Apparent power (kVA)', 'Rating': 'Rating (A)',
		'PercentOfRating': 'Loading (%)'}

	def colors(items, values, metric, low=None, high=None):
		"""Use the same normalization for the visible measurements and their legend."""
		if not values:
			return ['lightgray'] * len(items)
		lower = min(values.values()) if low is None else low
		upper = max(values.values()) if high is None else high
		if lower >= upper:
			if low is not None and high is not None:
				raise ValueError('Color Scale Max must be greater than Color Scale Min.')
			if low is None:
				lower = upper - (abs(upper) * .01 or 1)
			if high is None:
				upper += abs(lower) * .01 or 1
		scale = matplotlib.cm.ScalarMappable(norm=matplotlib.colors.Normalize(lower, upper), cmap=cmap)
		chart.colorbar(scale, ax=ax, label=units[metric])
		return [scale.to_rgba(values[key]) if key in values else matplotlib.colors.to_rgba('lightgray') for key in items]

	def bound(value):
		if value in (None, '', 'None'):
			return None
		value = float(value)
		if not math.isfinite(value):
			raise ValueError('Color scale limits must be finite.')
		return value

	low, high = bound(scaleMin), bound(scaleMax)
	if customColormap and low is None and high is None and nodeCol in ('perUnitVoltage', 'perUnit120Voltage'):
		low, high = 0, 1.25 if nodeCol == 'perUnitVoltage' else 150
	nodeColors = colors(graph.nodes, nodeValues, nodeCol, low, high)
	edgeColors = colors(graph.edges, edgeValues, edgeCol)
	nx.draw_networkx_edges(graph, pos=positions, width=widths, edge_color=edgeColors, ax=ax)
	nx.draw_networkx_nodes(graph, pos=positions, node_color=nodeColors, linewidths=0, node_size=30, ax=ax)
	if nodeLabels:
		nx.draw_networkx_labels(graph, pos=positions, labels=nodeLabels, font_size=8, ax=ax)
	# NetworkX treats coincident endpoints as a self-loop and cannot label them.
	separate = {}
	for edge, label in edgeLabels.items():
		if positions[edge[0]] == positions[edge[1]]:
			ax.text(*positions[edge[0]], label, size=8, ha='center', va='center',
				bbox=dict(boxstyle='round', ec='white', fc='white'))
		else:
			separate[edge] = label
	if separate:
		nx.draw_networkx_edge_labels(graph, pos=positions, font_size=8, edge_labels=separate, ax=ax)
	return chart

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
	return {key: ob for key, ob in _gridlabNames(omd["tree"]).items() if not _isWeather(ob)}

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
	"""Resolve voltage bases for solver objects and the solar map's named measurement records."""
	circuit = _gridlabNames(tree)
	records = [circuit.get(key, ob) for key, ob in tree.items()]
	named = {ob['name'].strip("'\""): ob for ob in records if 'name' in ob}
	feedVoltage = next((gldToDss._num(ob, 'nominal_voltage', 'V', 1) for ob in records
		if ob.get('bustype', '').upper().startswith('SWING')), None)
	bases = {}
	nominals = {}
	for name in names:
		node = name
		path = set()
		while node in named and node not in bases:
			if node in path:
				raise ValueError(f'GridLAB-D node parent cycle at {node}.')
			path.add(node)
			base = gldToDss._num(named[node], 'nominal_voltage', 'V')
			if base:
				bases[node] = base
				break
			parent = named[node].get('parent')
			node = parent.strip("'\"") if isinstance(parent, str) else None
		nominals[name] = bases.get(node, feedVoltage)
		bases.update(dict.fromkeys(path, nominals[name]))
	return nominals


def _ratings(tree):
	''' Return the continuous rating that GridLAB-D 4.0 gives each line (amps), transformer (kVA), regulator, fuse and switch in the GridLAB-D tree,
	by name: the smaller of a line configuration's summer and winter ratings, up to 10000; a transformer configuration's power rating; or the
	object's own continuous_rating. Ratings left unset are 1000. Reclosers and sectionalizers get none, as they had none when GridLAB-D recorded them,
	and unnamed links use the names from the converter. '''
	nameToObject = {ob.get('name','').strip('\'"'): ob for ob in tree.values()}
	ratings = {}
	for key, ob in tree.items():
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
		name = ob.get('name', f"{ob['object']}_{key}")
		ratings[name.replace('"','')] = rating
	return ratings

def nodeVoltageCsv(volts, bases):
	''' Return CSV text of each node's mean, lowest and highest phase voltage in per unit, by name, from volts and bases as solveOpenDss
	returns them. A phase at 0 V is left out, as in drawMap, and a node with every phase at 0 V, such as one a fault took off the source, gets 0. '''
	text = io.StringIO()
	writer = csv.writer(text, lineterminator='\n')
	writer.writerow(['name', 'voltage pu', 'lowest phase pu', 'highest phase pu'])
	for name, phases in volts.items():
		if not bases.get(name):
			continue
		active = [v / bases[name] for v in phases if v] or [0.0]
		writer.writerow([name, round(sum(active) / len(active), 5), round(min(active), 5), round(max(active), 5)])
	return text.getvalue()

def resultMap(omd, coloringFiles):
	''' Return the offline map of the loaded .omd file omd with coloringFiles, {CSV file name: {'csv': text, 'colorOnLoadColumnIndex': '1'}},
	whose columns the map's Result overlay list offers. The first column of each CSV names the feeder's objects. The map is built in a
	temporary folder so the model folder gets no extra files, as workPlan's is. '''
	with tempfile.TemporaryDirectory() as folder:
		with open(pJoin(folder, 'color.omd'), 'w') as f:
			json.dump(dict(omd, attachments={'coloringFiles': coloringFiles}), f)
		geo.map_omd(pJoin(folder, 'color.omd'), folder, open_browser=False)
		with open(pJoin(folder, 'geoJson_offline.html'), encoding='utf-8') as f:
			return f.read()

def drawTable(path, final=None):
	''' Return an HTML table of the initial and final phase states of each protective device in the .glm or .omd feeder at path.
	final holds the final states by device name; without it, the devices stay as the feeder leaves them without a fault. '''
	types, initial, states = _protDevStates(_gridlabNames(_readFeeder(path)[0]))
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
	Then run a rooftop solar GridLAB-D feeder with an unnamed line and the OpenDSS feeder ieee37.dss, and check that a feeder's line_capacitance
	setting reaches the circuit. '''
	faultInputs = {"feederName1": "Olin Barre Fault", "nodeCol": "Voltage", "edgeCol": "Current", "rezSqIn": "400", "faultType": "SLG-A"}
	# The phases GridLAB-D 4.0 blew or opened for that fault, by device, as its Protective Device Status table listed them.
	gridlabdChanges = {"R1201": "A", "F6537": "A", "F7423": "A", "F5187": "ABC", "F6171": "ABC", "F7167": "ABC",
		"SW1064-Ax1": "ABC", "SW1064-Bx1": "ABC", "SW1139-Ax1": "ABC", "SW1139-Bx1": "ABC", "SW1420-Ax1": "ABC", "SW1420-Bx1": "ABC"}
	solarInputs = {"feederName1": "Taxonomic Feeder Rooftop Solar 212 Inverters Online"}
	for suffix, inputs in [("", {}), (" Fault", faultInputs), (" Rooftop Solar", solarInputs), (" OpenDSS", {"feederName1": "ieee37.dss"})]:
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
