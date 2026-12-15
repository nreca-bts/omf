"""
The Distributed Energy Resource (DER) Interconnection model carries out the key
modelling and analysis steps involved in a DER impact study including Load Flow
computations, Short Circuit Analysis, and Effective Grounding Screenings. It solves
a GridLAB-D feeder in OpenDSS as snapshots at peak and minimum load, with the DER on
and off, and not as a time series analysis.
"""
import csv, json, os, shutil, math, random, copy, base64, warnings, io
from os.path import join as pJoin
import networkx as nx
from matplotlib import pyplot as plt
from omf.solvers.gridlabd import feeder
from omf.solvers import opendss
from omf.solvers.opendss import gldToDss, inverterControls
from omf.models import __neoMetaModel__, voltageDrop
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
# Simulation engine this model runs and the feeder formats it takes, converting GridLAB-D feeders; checked before each run and shown in the feeder map.
# Its inputs name GridLAB-D objects, so it takes GridLAB-D feeders only.
feederEngine = 'OpenDSS'
feederFormats = ['GridLAB-D']
tooltip = ('The derInterconnection model runs the key modelling and analysis steps involved '
	'in a DER Impact Study including Load Flow computations, Short Circuit analysis, '
	'and Effective Grounding screenings.')
#hidden = True
# GridLAB-D's regulator Control settings, which a feeder can also write as numbers.
_CONTROLS = {'1': 'MANUAL', '2': 'OUTPUT_VOLTAGE', '3': 'REMOTE_NODE', '4': 'LINE_DROP_COMP'}

def _sourceImpedance(inputs):
	"""Use the existing stiff source unless the study supplies both sequence impedances."""
	fields = [str(inputs.get('source' + key, '')).strip() for key in ('R1', 'X1', 'R0', 'X0')]
	if not any(fields):
		return None
	try:
		values = tuple(map(float, fields))
	except ValueError:
		raise ValueError('Enter all four source impedances (R1, X1, R0, X0) in ohms or leave all four blank.') from None
	if not all(math.isfinite(x) and x >= 0 for x in values) or not any(values[:2]) or not any(values[2:]):
		raise ValueError('Source R and X must be finite and nonnegative, with nonzero positive and zero sequence impedances.')
	return values

def _checkGridConnection(tree, breaker, meter):
	"""The grid-following inverter needs a live source on each studied phase."""
	buses, _ = voltageDrop._topology(tree)
	live = voltageDrop._livePhases(tree)
	for node, phases in [(breaker['to'], gldToDss._phases(breaker)), (meter.get('name'), gldToDss._phases(meter))]:
		if not phases or node not in buses:
			raise ValueError('The breaker and the DER inverter must each connect to a feeder node with phases.')
		missing = set(phases) - live.get(buses[node], set())
		if missing:
			raise ValueError(f"Node {node} has no closed path to the grid on phase(s) {''.join(sorted(missing))}. "
				'Check the switches and fuses. An island needs a separate grid-forming source.')

def _island(tree, inputs, impedance):
	"""Replace all utility swings by a single V/f source and retain only its closed component."""
	if inputs.get('operatingMode', 'grid') == 'grid':
		return tree, None
	if inputs['operatingMode'] != 'island':
		raise ValueError('Choose grid or island operating mode.')
	if impedance is None:
		raise ValueError('Island operation requires all four source impedances in ohms for the grid-forming source.')
	try:
		rating = float(inputs.get('gridFormingKva', ''))
		pu = float(inputs.get('islandVoltagePu', 1))
		hz = float(inputs.get('islandFrequencyHz', 60))
	except (TypeError, ValueError):
		raise ValueError('Enter the grid-forming source rating (kVA), voltage (pu) and frequency (Hz).') from None
	if not (math.isfinite(rating) and rating > 0 and .90 <= pu <= 1.10 and 59 <= hz <= 61):
		raise ValueError('Island operation requires a positive kVA rating, 0.90–1.10 pu and 59–61 Hz.')
	buses, links = voltageDrop._topology(tree)
	swings = [ob['name'] for ob in tree.values() if ob.get('bustype', '').upper().startswith('SWING')]
	bus = inputs.get('gridFormingBus', '').strip() or (swings[0] if len(swings) == 1 else '')
	if not bus or buses.get(bus) != bus:
		raise ValueError('Choose an existing unparented node for the grid-forming source.')
	boundary = inputs.get('islandBoundary', '').strip()
	if boundary and boundary not in links:
		raise ValueError('Choose an existing feeder link to open at the island boundary.')
	# The source voltage setpoint must not change the nominal voltage bases of the feeder.
	circuit = {}
	for key, ob in tree.items():
		name = ob.get('name')
		if boundary and ob is links[boundary]:
			continue
		if name in swings:
			ob = dict(ob, bustype='PQ')
		if name == bus:
			ob = dict(ob, bustype='SWING')
			for phase in 'ABC':
				ob.pop('voltage_' + phase, None)
			phases = gldToDss._phases(ob)
			nominal = gldToDss._num(ob, 'nominal_voltage', 'V')
			if len(phases) not in (1, 3) or 'S' in ob.get('phases', '').upper() or not 0 < nominal < math.inf:
				raise ValueError('The grid-forming bus needs one or three primary phases and a positive nominal voltage.')
		circuit[key] = ob
	live = voltageDrop._livePhases(circuit)
	inside = {name for name, root in buses.items() if live.get(root)}
	if boundary and (sum(links[boundary][end] in inside for end in ('from', 'to')) != 1 or inside.intersection(swings)):
		raise ValueError('The open boundary must separate the grid-forming bus from the utility. Check for alternate paths.')
	outside = buses.keys() - inside
	# Exclude loads and inverters behind open links as well as their child objects.
	while True:
		children = {ob['name'] for ob in circuit.values() if 'name' in ob and ob.get('parent') in outside}
		if children <= outside:
			break
		outside.update(children)
	isolated = {}
	for key, ob in circuit.items():
		if any(ob.get(prop) in outside for prop in ('name', 'parent', 'from', 'to')):
			continue
		name = ob.get('name')
		if name in inside and set(gldToDss._phases(ob)) - live[buses[name]]:
			raise ValueError(f'Grid-forming source cannot supply every phase at {name}. Check the island boundary and source phases.')
		isolated[key] = ob
	if inputs['newGenerationStepUp'] not in voltageDrop._topology(isolated)[1]:
		raise ValueError('The island must contain the tested DER step-up link.')
	return isolated, dict(bus=bus, boundary=boundary, phases=phases, voltagePu=pu, frequencyHz=hz,
		ratingKva=rating, impedance=impedance, nodeCount=len(inside), excludedCount=len(buses) - len(inside))


def _sourceCommands(island):
	"""Specify the grid-forming source behind its Thevenin impedance, in ohms at 60 Hz."""
	r1, x1, r0, x0 = island['impedance']
	if len(island['phases']) == 1:
		r1 = r0 = (2 * r1 + r0) / 3
		x1 = x0 = (2 * x1 + x0) / 3
	return [f"edit vsource.source pu={island['voltagePu']} frequency={island['frequencyHz']} r1={r1} x1={x1} r0={r0} x0={x0}",
		f"set frequency={island['frequencyHz']}", 'solve']


def _energize(island):
	"""Set source and solution frequency together. Report the kVA required on the busiest phase."""
	dss = opendss.dss
	if dss.Vsources.Count() != 1:
		raise ValueError('Island operation requires exactly one grid-forming source.')
	for command in _sourceCommands(island):
		opendss.runDssCommand(command, strict=True)
	if not dss.Solution.Converged() or not math.isclose(dss.Solution.Frequency(), island['frequencyHz']):
		raise ValueError('OpenDSS could not solve the island at the requested frequency.')
	dss.Circuit.SetActiveElement('vsource.source')
	n = dss.CktElement.NumPhases()
	powers = dss.CktElement.Powers()[:2*n]
	s = [-complex(p, q) for p, q in zip(powers[::2], powers[1::2])]
	required = n * max(map(abs, s))
	if not all(math.isfinite(abs(z)) for z in s):
		raise ValueError('OpenDSS returned nonfinite power from the grid-forming source.')
	return dict(kw=sum(s).real, kvar=sum(s).imag, requiredKva=required, overloaded=required > island['ratingKva'],
		frequencyHz=dss.Solution.Frequency())


def _dispatch(inputs):
	try:
		percent = float(inputs.get('dispatchPct', 100))
	except (TypeError, ValueError):
		percent = math.nan
	if not 0 < percent <= 100:
		raise ValueError('DER dispatch must be above 0 and at most 100%.')
	return percent / 100


def _controlledFlow(circuit, values, modelDir, impedance, island, inverter, control, dispatch):
	"""Close the inverter loop at the first snapshot's taps. Leave its settled P/Q in the fault inputs."""
	field = inverter['name'].strip('\'"') + '.VA_Out'
	meter = inverter['parent']
	available = values[field].real / 1000
	if available <= 0:
		raise ValueError('Inverter voltage control requires positive available solar kW.')
	data = {}
	def solve(power):
		snapshot = {**values, field: power * 1000}
		data.update(_powerFlow(circuit, snapshot, modelDir, impedance, fixedTaps=data.get('tapPositions'), island=island))
		voltages = data['phaseVolts'][meter].values()
		return [v / data['nominalVolts'][meter] for v in voltages]
	point = inverterControls.settle(solve, available, control, dispatch)
	return data, dict(point, availableKw=available, kva=available * control['ratio'])


def _minimumLoadValues(tree):
	"""Scale the snapshot's load components at each customer by one common factor."""
	values = {}
	for name, ob in gldToDss._prepare(tree, {}).items():
		if ob['object'] not in gldToDss._NODES:
			continue
		factor = None
		for prop in ob:
			field, _, phase = prop.rpartition('_')
			if phase not in ('A', 'B', 'C', 'AN', 'BN', 'CN', 'AB', 'BC', 'CA', '1', '2', '12'):
				continue
			if field not in ('base_power', 'power', 'constant_power', 'current', 'constant_current',
						'impedance', 'constant_impedance', 'shunt'):
				continue
			if factor is None:
				factor = 1 / 3 + 0.1 * random.triangular(-1, 1)
			value = gldToDss._cplx(ob, prop)
			# At fixed voltage, load varies inversely with series impedance and directly with admittance.
			values[f'{name}.{prop}'] = value / factor if field in ('impedance', 'constant_impedance') else value * factor
	return values


def _applyLoadFile(tree, text):
	"""Replace the specified line-to-line demand, leaving the two leg loads intact."""
	for row in csv.reader(text.splitlines()):
		if not row or (len(row) == 1 and not row[0].strip()):
			continue
		if len(row) != 2:
			raise ValueError('Each load file row needs a triplex object key and a power value.')
		key, value = (item.strip() for item in row)
		ob = tree.get(key, {})
		kind = ob.get('object', '').split(':')[0]
		if kind not in ('triplex_node', 'triplex_meter', 'triplex_load') or not value:
			raise ValueError(f'Load file row for {key} needs a triplex object key and a power value.')
		# A nonzero ZIP base replaces constant power in the converter.
		ob.pop('base_power_12', None)
		prop = 'constant_power_12' if kind == 'triplex_load' else 'power_12'
		ob.pop(prop + '_real', None)
		ob.pop(prop + '_reac', None)
		ob[prop] = value


def work(modelDir, inputDict):
	''' Run the model in its directory. '''
	
	outData = {}

	feederName = __neoMetaModel__.selectedFeederName(modelDir, inputDict)
	
	with open(pJoin(modelDir,feederName + '.omd')) as f:
		omd = json.load(f)
	mapOmd = copy.deepcopy(omd) # The feeder as saved, for the impact map. The study changes objects of omd's tree.
	voltageDrop._clearOutputs(modelDir, omd, ['*Chart.png', '*Dump.csv', '*_rating.csv', 'tap_?.csv', 'regulatorFlowDirection.csv', 'Fault_check_out.txt', 'Metrics_Output.csv', 'derVoltageImpact.csv', 'derFaultCurrentImpact.csv'])
	if inputDict.get('layoutAlgorithm', 'geospatial') == 'geospatial':
		neato = False
	else:
		neato = True 

	# The feeder without its schedules and weather, which a snapshot does not use.
	tree = voltageDrop._mapTree(omd)

	# Map to speed up name lookups.
	nameToIndex = {tree[key].get('name',''):key for key in tree.keys()}
	
	# find the key of the relavant added DER components  
	addedDerKey = nameToIndex.get(inputDict['newGeneration'])
	addedDerInverterKey = nameToIndex.get(tree.get(addedDerKey, {}).get('parent'))
	if tree.get(addedDerKey, {}).get('object') != 'solar' or tree.get(addedDerInverterKey, {}).get('object') != 'inverter':
		raise Exception(f'The added DER must be a solar object whose parent is an inverter, and the feeder has no such solar object named {inputDict["newGeneration"]}.')
	if not gldToDss.solarPower(tree[addedDerKey], tree[addedDerInverterKey]): # Raises a clear error for a DER whose output it cannot give.
		raise Exception(f'The added DER {inputDict["newGeneration"]} gives no power, so the DER on and off cases would be the same. '
			'Give it an area or a rated_power, and a derating and soiling above 0.')
	for key in ['newGenerationStepUp', 'newGenerationBreaker']:
		if 'from' not in tree.get(nameToIndex.get(inputDict[key]), {}):
			raise Exception(f'The feeder has no link, such as a transformer or a fuse, named {inputDict[key]}.')
	houses = sum(ob.get('object') == 'house' for ob in tree.values())
	if houses:
		raise Exception(f'The feeder has {houses} houses, which OpenDSS cannot model. Choose a feeder without houses.')
	addedBreakKey = nameToIndex[inputDict['newGenerationBreaker']]
	poi, phases = tree[addedBreakKey]['to'], gldToDss._phases(tree[addedBreakKey])
	if not phases or 'S' in tree[addedBreakKey].get('phases', '').upper():
		raise Exception(f'The model faults phases A, B and C at the POI, so the breaker {inputDict["newGenerationBreaker"]} must have at least '
			'one of them, and must not be on a split-phase (triplex) circuit.')
	sourceImpedance = _sourceImpedance(inputDict)
	outData['sourceImpedance'] = sourceImpedance
	breaker = tree[addedBreakKey]
	loadTree = tree
	tree, island = _island(tree, inputDict, sourceImpedance)
	if island:
		# Apply the V/f equivalent in each solve, including the fault cases.
		sourceImpedance = None
		outData['island'] = island
		outData['islandSnapshots'] = []
		if addedDerKey not in tree:
			raise ValueError('The island must contain the tested DER and its inverter.')
	inverter = tree[addedDerInverterKey]
	_checkGridConnection(tree, breaker, tree.get(nameToIndex.get(inverter.get('parent')), {}))
	control = inverterControls.settings(inputDict)
	dispatch = _dispatch(inputDict)
	if control or dispatch != 1:
		outData['inverterControl'] = control or dict(label='Fixed power factor')
		outData['inverterSnapshots'] = []
	outData['fixedTaps'] = True

	# set solar generation to provided insolation value
	insolation = float(inputDict['newGenerationInsolation'])
	if insolation > 1000:
		insolation = 1000
	elif insolation < 0:
		insolation = 0
	# The value / 1000 is the solar object's shading factor, which scales the direct sun of GridLAB-D's built-in weather on top of
	# its diffuse and reflected sun (gldToDss.solarPower): 0 gives 97 W/sf, 30 gives 100 W/sf and 1000 gives 190 W/sf.
	tree[addedDerKey]['shading_factor'] = insolation/1000
	
	# initialize variables
	flickerViolations = []
	flickerThreshold = float(inputDict['flickerThreshold'])
	voltageViolations = []
	[upperVoltThresh, lowerVoltThresh, lowerVoltThresh600] = [1.05,0.95,0.975]
	thermalViolations = []
	thermalThreshold = float(inputDict['thermalThreshold'])/100
	reversePowerFlow = []
	tapViolations = []
	tapThreshold = float(inputDict['tapThreshold'])
	# Faults at the POI on the phases of the breaker: each to ground (SLG), and all of them (TLG).
	faults ={'SLG-' + phase: phase for phase in phases}
	faults['TLG'] = phases
	faultBreaker = []
	faultStepUp = []
	faultCurrentViolations = []
	faultCurrentThreshold = float(inputDict['faultCurrentThreshold'])
	faultPOIVolts = []
	faultVoltsThreshold = float(inputDict['faultVoltsThreshold'])
	notes = []
	# Each node's per-unit voltage and flicker, and each link's largest fault current change, for the impact map.
	nodeImpact, linkImpact = {}, {}
	poiShortCircuit = {} if sourceImpedance is None and not island else None
	if len(phases) < 3:
		notes.append(f'The breaker {inputDict["newGenerationBreaker"]} has phases {phases} only, so the fault tables show no SLG fault on another phase, and TLG faults {phases} alone.'
			+ (' The POI has no unfaulted phase, so the effective grounding screen cannot show a voltage rise there.' if len(phases) == 1 else ''))

	# Only load and generator status change across the plotted scenarios.
	plot_graph = feeder.treeToNxGraph(tree)
	positions = _plot_positions(plot_graph, neato)

	# run analysis for both load conditions
	peakLoadData = inputText(modelDir, inputDict, 'peakLoadDataFileName')
	minLoadData = inputText(modelDir, inputDict, 'minLoadDataFileName')
	for loadCondition in ['Peak', 'Min']:
		loadValues = {}

		# Minimum values override the peak snapshot only at the listed sites.
		if loadCondition == 'Peak':
			_applyLoadFile(loadTree, peakLoadData)
		elif minLoadData.strip():
			_applyLoadFile(loadTree, minLoadData)
		else:
			loadValues = _minimumLoadValues(tree)

		flicker, derOnFaultCurrents, faultVoltRows = {}, {}, {}
		[maxFlickerLocation, maxFlickerVal] = ['',0]
		tapPositions = None

		# run analysis with DER on and off under both load conditions
		for der in ['On', 'Off']:


			# if der is Off set added DER offline, if its On set DER online
			if der == 'Off':
				tree[addedDerKey]['generator_status'] = 'OFFLINE'
				tree[addedDerInverterKey]['generator_status'] = 'OFFLINE'
			else: # der is on 
				tree[addedDerKey]['generator_status'] = 'ONLINE'
				tree[addedDerInverterKey]['generator_status'] = 'ONLINE'

			# solve the circuit in OpenDSS
			circuit, values, solarNotes = _snapshot(tree)
			values.update(loadValues)
			# A DER trip is faster than the regulator delay. Freeze this load's DER-on taps for the off state.
			if der == 'On' and control:
				data, point = _controlledFlow(circuit, values, modelDir, sourceImpedance, island, inverter, control, dispatch)
				outData['inverterSnapshots'].append(dict(point, load=loadCondition))
			else:
				if der == 'On' and dispatch != 1:
					field = inverter['name'].strip('\'"') + '.VA_Out'
					base = values[field] / 1000
					values[field] *= dispatch
					outData['inverterSnapshots'].append(dict(load=loadCondition, availableKw=base.real, kw=base.real * dispatch,
						kvar=base.imag * dispatch, curtailed_kw=base.real * (1 - dispatch)))
				data = _powerFlow(circuit, values, modelDir, sourceImpedance, fixedTaps=tapPositions, island=island)
			if island:
				outData['islandSnapshots'].append(dict(data['source'], load=loadCondition, der=der,
					terminalPu=data['nodeVolts'][island['bus']] / data['nominalVolts'][island['bus']]))
			if data['nodeVolts'][poi] <= 0:
				raise ValueError(f'POI {poi} has no pre-fault voltage. Check its connection to the grid.')
			notes += solarNotes + data['notes']
			for key, volts in data['nodeVolts'].items():
				if data['nominalVolts'].get(key):
					nodeImpact.setdefault(key, {})[f'{loadCondition} DER {der}'] = volts / data['nominalVolts'][key]

			# generate voltage, current and thermal plots
			filename = 'voltageDer' + der + loadCondition
			chart = _draw_plot(plot_graph, positions, nodeDict=data['percentChangeVolts'], nodeFlagBounds=[114, 126], defaultNodeVal=120)
			chart.savefig(pJoin(modelDir, filename + 'Chart.png'))
			with open(pJoin(modelDir,filename + 'Chart.png'),'rb') as inFile:
				outData[filename] = base64.standard_b64encode(inFile.read()).decode('ascii')

			filename = 'currentDer' + der + loadCondition
			chart = _draw_plot(plot_graph, positions, edgeDict=data['edgeCurrentSum'])
			chart.savefig(pJoin(modelDir, filename + 'Chart.png'))
			with open(pJoin(modelDir,filename + 'Chart.png'),'rb') as inFile:
				outData[filename] = base64.standard_b64encode(inFile.read()).decode('ascii')

			filename = 'thermalDer' + der + loadCondition
			chart = _draw_plot(plot_graph, positions, edgeDict=data['edgeValsPU'])
			chart.savefig(pJoin(modelDir, filename + 'Chart.png'))
			with open(pJoin(modelDir,filename + 'Chart.png'),'rb') as inFile:
				outData[filename] = base64.standard_b64encode(inFile.read()).decode('ascii')


			# Retain the node averages for the overview, but screen each phase separately.
			[maxVoltsLocation, maxVoltsVal] = ['',0]
			[minVoltsLocation, minVoltsVal] = ['',float('inf')]
			for key in data['nodeVolts'].keys():
				
				voltVal = float(data['nodeVolts'][key])
				nominalVoltVal = float(data['nominalVolts'][key])
				
				if maxVoltsVal <= voltVal:
					maxVoltsVal = voltVal
					maxVoltsLocation = key
				if minVoltsVal >= voltVal:
					minVoltsVal = voltVal
					minVoltsLocation = key

				lower = lowerVoltThresh600 if nominalVoltVal > 600 else lowerVoltThresh
				for phase, voltage in data['phaseVolts'][key].items():
					location = f'{key} {phase}' if phase else key
					pu = voltage / nominalVoltVal
					voltageViolations.append([location, nominalVoltVal, voltage, 100 * (pu - 1),
						loadCondition + ' Load, DER ' + der, pu >= upperVoltThresh or pu <= lower])

			outData['maxVolts'+loadCondition+'Der'+der] = [maxVoltsLocation, maxVoltsVal]
			outData['minVolts'+loadCondition+'Der'+der] = [minVoltsLocation, minVoltsVal]

			# check for thermal violations
			for key in data['edgeValsPU'].keys():
				thermalVal = float(data['edgeValsPU'][key])
				content = [key, 100*thermalVal,\
					loadCondition+' Load, DER '+der,(thermalVal>=thermalThreshold)]
				thermalViolations.append(content)

			# check for reverse regulator powerflow
			for key, reverseFlow in data['reverseFlow'].items():
				powerVal = float(data['edgePower'][key])
				content = [key, powerVal,\
					loadCondition+' Load, DER '+der,reverseFlow]
				reversePowerFlow.append(content)

			# check for tap_position values and violations
			if der == 'On':
				tapPositions = data['tapPositions']
			else: # der off
				for tapType in ['tapA','tapB','tapC']:
					for key in tapPositions[tapType].keys():
						# calculate tapPositions
						tapDerOn = int(tapPositions[tapType][key])
						tapDerOff = int(data['targetTapPositions'][tapType][key])
						tapDifference = abs(tapDerOn-tapDerOff)
						# check for violations
						content = [loadCondition, key+' '+tapType, tapDerOn, \
							tapDerOff,tapDifference, (tapDifference>=tapThreshold)]
						tapViolations.append(content)

			# fault the POI with the same loads, DER output and taps, and measure each link's highest phase current and the POI's
			# voltages during the fault
			for faultType, faultPhases in faults.items():
				if der == 'Off' and faultType not in derOnFaultCurrents:
					continue
				try:
					(faultVolts, _, faultCurrents, _, _), faultNotes = voltageDrop.solveOpenDss({'tree': circuit}, modelDir,
						values=data['values'], after=_fault(poi, faultPhases, poiShortCircuit, island, bool(control or dispatch != 1)),
						sourceImpedance=sourceImpedance)
				except _UnsolvedFault:
					# A comparison requires both measurements. Keep the valid load flows and other fault pairs.
					notes.append(f'OpenDSS did not converge for {loadCondition} load, DER {der}, fault {faultType}. '
						'Both DER states for this fault are omitted from the fault and grounding tables.')
					outData.setdefault('omittedFaults', []).append(f'{loadCondition} load, {faultType}')
					continue
				notes += faultNotes
				faultCurrents = {key: max(amps) for key, amps in faultCurrents.items()}
				if island and addedBreakKey not in tree:
					faultCurrents[inputDict['newGenerationBreaker']] = 0.0  # Open at the island boundary.

				if der == 'On':
					derOnFaultCurrents[faultType] = faultCurrents
				else:
					for rows, link in [(faultBreaker, 'newGenerationBreaker'), (faultStepUp, 'newGenerationStepUp')]:
						on = derOnFaultCurrents[faultType][inputDict[link]]
						off = faultCurrents[inputDict[link]]
						rows.append([loadCondition, faultType, on, off, on - off])
					# get the change the DER makes to each link's fault current, as a percentage of the current without it. A current
					# below 0.01 A, such as the round-off OpenDSS leaves on a link with no load, counts as none.
					for key, derOffVal in faultCurrents.items():
						derOnVal = derOnFaultCurrents[faultType][key]
						percentChange = 100*abs(derOnVal-derOffVal)/derOffVal if derOffVal >= 0.01 else 0
						faultCurrentViolations.append([loadCondition, poi, faultType, key, derOffVal, derOnVal, percentChange, \
							(percentChange>=faultCurrentThreshold)])
						if key not in linkImpact or percentChange > linkImpact[key][0]:
							linkImpact[key] = [percentChange, derOffVal, derOnVal]

				# With no healthy phase, show the residual voltage but do not imply that grounding passed.
				preFaultval = data['nodeVolts'][poi]
				healthy = set(phases) - set(faultPhases)
				postFaultVal = max(faultVolts[poi]['ABC'.index(p)] for p in (healthy or phases))
				percentChange = 100 * postFaultVal / preFaultval if healthy else None
				faultVoltRows[der, faultType] = [f'Der {der} {loadCondition} Load', poi, faultType, preFaultval,
					postFaultVal, percentChange, percentChange is not None and percentChange >= faultVoltsThreshold]

			# Compare the same conductor in the two solves. Opposite changes can cancel in an average.
			if der == 'On':
				onVolts = data['phaseVolts']
			else:
				for key, readings in onVolts.items():
					flicker[key] = 0
					for phase, derOn in readings.items():
						derOff = data['phaseVolts'][key].get(phase, 0)
						change = 100 * (1 - derOff / derOn) if derOn else 0
						location = f'{key} {phase}' if phase else key
						if abs(change) >= abs(flicker[key]):
							flicker[key] = change
						if abs(change) >= abs(maxFlickerVal):
							maxFlickerLocation, maxFlickerVal = location, change
						flickerViolations.append([location, change, loadCondition + ' Load', abs(change) >= flickerThreshold])

		# Report only successfully paired faults, in the original DER-on then DER-off order.
		faultPOIVolts.extend(row for (_, fault), row in faultVoltRows.items() if ('Off', fault) in faultVoltRows)

		for key, change in flicker.items():
			nodeImpact.setdefault(key, {})[f'{loadCondition} flicker'] = change

		# plot flicker
		filename = 'flicker' + loadCondition
		chart = _draw_plot(plot_graph, positions, nodeDict=flicker)
		chart.savefig(pJoin(modelDir,filename + 'Chart.png'))
		with open(pJoin(modelDir,filename + 'Chart.png'),"rb") as inFile:
			outData[filename] = base64.standard_b64encode(inFile.read()).decode('ascii')

		# save max flicker info to output dictionary
		outData['maxFlicker'+loadCondition] = [maxFlickerLocation, maxFlickerVal]

	outData['voltageViolations'] = voltageViolations
	outData['flickerViolations'] = flickerViolations
	outData['thermalViolations'] = thermalViolations
	outData['reversePowerFlow'] = reversePowerFlow	
	outData['tapViolations'] = tapViolations
	outData['faultBreaker']	 = faultBreaker
	outData['faultStepUp'] = faultStepUp
	outData['faultCurrentViolations'] = faultCurrentViolations
	outData['faultPOIVolts'] = faultPOIVolts
	if poiShortCircuit is not None and poiShortCircuit['zsc'] < 0.01:
		notes.append(f'The POI {poi} is {poiShortCircuit["zsc"]:.4f} ohm from the swing bus, which the model, like GridLAB-D, takes as an ideal source, '
			'so its fault currents are far higher than a real source would allow.')
	if island:
		# The converter writes the last pre-fault circuit. Keep it reproducible with the V/f override.
		with open(pJoin(modelDir, 'circuit.dss'), 'a') as file:
			file.write('\n'.join(_sourceCommands(island)) + '\n')
	outData['notes'] = list(dict.fromkeys(notes))
	outData['impactMap'] = _impactMap(modelDir, mapOmd, nodeImpact, linkImpact)

	plt.close('all')
	return outData

def _impactMap(modelDir, omd, nodeImpact, linkImpact):
	''' Write each node's voltages and flicker and each link's largest fault current change as CSV files named by feeder object, and
	return the feeder map that offers their columns as result overlays. nodeImpact maps a node to {'Peak DER On': pu, ..., 'Peak flicker':
	percent, ...}; linkImpact maps a link to [largest percent change, DER-off amps, DER-on amps] over both load conditions and every fault. '''
	names = {str(ob.get('name')) for ob in omd['tree'].values()}
	columns = [('Peak flicker', 'peak load flicker when DER trips (%)'), ('Min flicker', 'min load flicker when DER trips (%)'),
		('Peak DER On', 'peak load DER on pu'), ('Peak DER Off', 'peak load DER off pu'),
		('Min DER On', 'min load DER on pu'), ('Min DER Off', 'min load DER off pu')]
	files = {}
	for filename, header, rows in [
			('derVoltageImpact.csv', [label for _, label in columns],
				([name] + [round(values[key], 5) if key in values else '' for key, _ in columns] for name, values in nodeImpact.items())),
			('derFaultCurrentImpact.csv', ['fault current change (%)', 'DER off fault current (A)', 'DER on fault current (A)'],
				([name] + [round(value, 5) for value in values] for name, values in linkImpact.items()))]:
		text = io.StringIO()
		writer = csv.writer(text, lineterminator='\n')
		writer.writerow(['name'] + header)
		writer.writerows(row for row in rows if row[0] in names)
		with open(pJoin(modelDir, filename), 'w', newline='') as f:
			f.write(text.getvalue())
		files[filename] = {'csv': text.getvalue()}
	# Color by the peak load flicker when the map opens.
	files['derVoltageImpact.csv']['colorOnLoadColumnIndex'] = '1'
	return voltageDrop.resultMap(omd, files)

def _snapshot(tree):
	''' Return the circuit to solve for the GridLAB-D tree, without its offline solar objects and their inverters, and the snapshot values
	(see gldToDss.gldTreeToDss) that give the inverter of each online solar object the output GridLAB-D 4.0 gives it at its first time step
	with no climate object (gldToDss.solarPower). An inverter whose output GridLAB-D works out another way, such as a FOUR_QUADRANT one,
	keeps the output the feeder sets, and notes, also returned, say why. '''
	nameToKey = {ob.get('name'): key for key, ob in tree.items()}
	offline, values, notes = set(), {}, []
	for key, ob in tree.items():
		inverterKey = nameToKey.get(ob.get('parent'))
		inverter = tree.get(inverterKey, {})
		if ob.get('object') != 'solar' or inverter.get('object') != 'inverter':
			continue
		if 'OFFLINE' in (ob.get('generator_status', '').upper(), inverter.get('generator_status', '').upper()):
			offline |= {key, inverterKey}
			continue
		try:
			values[inverter['name'].strip('\'"') + '.VA_Out'] = gldToDss.solarPower(ob, inverter)
		except ValueError as error:
			notes.append(f'{error} Its inverter keeps the output the feeder sets, if any.')
	return {key: ob for key, ob in tree.items() if key not in offline}, values, notes

def _powerFlow(circuit, values, modelDir, sourceImpedance=None, fixedTaps=None, island=None):
	''' Solve circuit, a GridLAB-D feeder tree, in OpenDSS with the snapshot values gldToDss.gldTreeToDss takes, at the regulator taps that
	GridLAB-D 4.0 has at the end of its first time step (_taps), and sum up the results as the model shows them, by name: each node's
	average phase voltage (leaving out phases at 0 V), to 0.01 V, its nominal voltage, and that average as a share of 120 V on it; each
	link's summed phase currents and its highest phase current per unit of its continuous rating (a transformer's in amps per phase at its
	from end); and each regulator's taps, whether real power flows backward through any of its phases, and its summed current times the
	average voltage of its ends (kVA). With fixedTaps, solve at those positions but retain the independently calculated
	tap targets for the Tap Changes table. Also return the values with the applied taps and the notes of the solve. '''
	with warnings.catch_warnings():
		warnings.simplefilter('ignore') # The notes of the solve give the converter's warnings.
		obs = gldToDss._prepare(circuit, values)
	regulators = [name for name, ob in obs.items() if ob['object'] == 'regulator']
	read = {}
	def after(busOf, elements):
		if island:
			read['source'] = _energize(island)
		read['reverseFlow'] = {name: any(_terminalPower(element) < -0.001 for element in elements.get(name, [])) for name in regulators}
	(volts, bases, currents, ratings, states), notes = voltageDrop.solveOpenDss({'tree': circuit}, modelDir,
		values=values, after=after, sourceImpedance=sourceImpedance)
	taps, moved = _taps(obs, volts)
	targets = {'tap' + phase: {name: phaseTaps[phase] for name, phaseTaps in taps.items()} for phase in 'ABC'}
	applied = targets if fixedTaps is None else fixedTaps
	if moved or applied != targets:
		values = {**values, **{f'{name}.tap_{phase}': tap for phase in 'ABC' for name, tap in applied['tap' + phase].items()}}
		(volts, bases, currents, ratings, states), notes = voltageDrop.solveOpenDss({'tree': circuit}, modelDir,
			values=values, after=after, sourceImpedance=sourceImpedance)
	for name, ob in obs.items(): # A transformer is rated in kVA: give it in amps per phase at its from end, where its current is read.
		phases = gldToDss._phases(ob) if ob['object'] == 'transformer' else ''
		if phases and bases.get(ob['from']):
			config = obs.get(ob.get('configuration'), {}) # The ratings of its own phases, as a configuration can rate phases it lacks, else the total.
			kva = sum(gldToDss._num(config, f'power{phase}_rating', 'kVA') for phase in phases) or ratings.get(name, 0)
			ratings[name] = kva * 1000 / len(phases) / bases[ob['from']]
	nodeVolts, phaseVolts = {}, {}
	for name, readings in volts.items():
		# OpenDSS uses nodes 1 and 2 for the two legs of a center-tapped secondary.
		# Parent and child can share a DSS bus while using different phases.
		if 'S' in obs[name].get('phases', '').upper():
			labels = wired = ('L1', 'L2')
		else:
			labels = 'ABC'
			wired = gldToDss._phases(obs[name]) or labels
		live = {phase: v for phase, v in zip(labels, readings) if phase in wired and v}
		phaseVolts[name] = live or {'': 0.0}
		nodeVolts[name] = round(sum(live.values()) / len(live), 2) if live else 0.0
	return dict(read, values=values, notes=notes, nodeVolts=nodeVolts, phaseVolts=phaseVolts, nominalVolts=bases,
		percentChangeVolts={name: volt / bases[name] * 120 for name, volt in nodeVolts.items()},
		edgeCurrentSum={name: sum(amps) for name, amps in currents.items()},
		edgeValsPU={name: max(amps) / (ratings.get(name) or 1e9) for name, amps in currents.items()},
		edgePower={name: sum(currents[name]) * (nodeVolts[obs[name]['from']] + nodeVolts[obs[name]['to']]) / 2 / 1000 for name in regulators},
		tapPositions=applied, targetTapPositions=targets)

def _taps(obs, volts):
	''' Return the taps of each regulator in obs, the feeder's objects by name as gldToDss reads them, at the end of GridLAB-D 4.0's first
	time step, by phase A, B and C, and whether GridLAB-D moves any there; volts are the nodes' phase voltages solved at the starting taps.
	A regulator starts at its tap_X, else its configuration's tap_pos_X, else 0. It keeps that tap under MANUAL control, GridLAB-D's default,
	or when tap_pos_X is set, as GridLAB-D moves its taps only after the configuration's time_delay or dwell_time. Otherwise GridLAB-D moves the phase once,
	toward the band center, if the voltage the regulator senses is outside the band: at its to node under OUTPUT_VOLTAGE control, or at
	its sense_node under REMOTE_NODE. A regulator that GridLAB-D moves in other ways at its first time step raises an error. '''
	taps, moved = {}, False
	for name, ob in obs.items():
		if ob['object'] != 'regulator':
			continue
		config = obs.get(ob.get('configuration'), {})
		num = lambda prop: gldToDss._num(config, prop)
		taps[name] = {phase: int(gldToDss._num(ob, 'tap_' + phase, default=num('tap_pos_' + phase))) for phase in 'ABC'}
		control = str(config.get('Control', 'MANUAL')).upper()
		control = _CONTROLS.get(control, control)
		if control == 'MANUAL':
			continue
		if not num('time_delay') and not num('dwell_time'):
			raise Exception(f'Regulator {name} has no time_delay or dwell_time, so GridLAB-D would move its taps again and again at the '
				'moment this model shows. Set a time_delay, such as 30 s, in its configuration.')
		unset = [phase for phase in gldToDss._phases(ob) if 'tap_pos_' + phase not in config]
		if not unset:
			continue
		sensed = volts.get(ob.get('sense_node') if control == 'REMOTE_NODE' else ob['to'])
		if (control not in ('OUTPUT_VOLTAGE', 'REMOTE_NODE') or sensed is None
			or gldToDss._REGULATOR_TYPES.get(config.get('connect_type'), config.get('connect_type')) != 'WYE_WYE'
			or str(config.get('control_level', 'INDIVIDUAL')).upper() not in ('INDIVIDUAL', '1')
			or str(config.get('reverse_flow_control', 'LOCK_NONE')).upper() != 'LOCK_NONE'):
			raise Exception(f'Regulator {name} has no tap_pos_{unset[0]} in its configuration, and this model follows how GridLAB-D sets the '
				'taps of such a regulator only for a WYE_WYE one with INDIVIDUAL control of its output voltage or of a sense_node in the feeder. '
				'Set tap_pos_A, tap_pos_B and tap_pos_C.')
		if not (num('band_center') and num('regulation') and num('raise_taps')):
			raise Exception(f'Regulator {name} has no tap_pos_{unset[0]}, so GridLAB-D would move its taps, which needs a band_center, '
				'regulation and raise_taps in its configuration. Set them, or set tap_pos_A, tap_pos_B and tap_pos_C.')
		center, step = num('band_center'), num('band_center') * num('regulation') / num('raise_taps')
		for phase in unset:
			gap = center - sensed['ABC'.index(phase)]
			if abs(gap) > num('band_width') / 2:
				tap = taps[name][phase] + math.copysign(math.ceil(abs(gap) / step), gap)
				taps[name][phase] = int(max(-num('lower_taps'), min(num('raise_taps'), tap)))
				moved = True
	return taps, moved

class _UnsolvedFault(ValueError):
	"""A failed fault solve has no usable currents or voltages."""


def _fault(poi, phases, read, island=None, controlled=False):
	''' Return an after function for voltageDrop.solveOpenDss that optionally records the positive-sequence short-circuit impedance
	at the POI for the ideal-source warning, then faults phases of poi to ground through 0.0001 ohm. Each generator, which the converter
	writes only for inverters, becomes OpenDSS's simple inverter (model 7) for the fault: it holds its output down to 0.8333 per unit
	voltage, and below that the current it gives there, 1.2 times its current at nominal voltage. '''
	def after(busOf, elements):
		if island:
			_energize(island)
		if read is not None and 'zsc' not in read:
			opendss.dss.Circuit.SetActiveBus(busOf[poi])
			opendss.dss.Bus.ZscRefresh()
			read['zsc'] = abs(complex(*opendss.dss.Bus.Zsc1()))
			# ZscRefresh replaces the operating point with test voltages. Model 7
			# cannot start from zero on the other phases when Z0 equals Z1.
			opendss.runDssCommand('solve')
		for command in ['BatchEdit Generator..* model=7 vminpu=0.8333',
			f'new object=fault.poi phases={len(phases)} bus1={busOf[poi]}{gldToDss._dssNodes(phases)} r=0.0001', 'solve']:
			opendss.runDssCommand(command, strict=bool(island or controlled))
		if (island or controlled) and not opendss.dss.Solution.Converged():
			raise _UnsolvedFault('OpenDSS fault calculation did not converge.')
	return after

def _terminalPower(element):
	''' The real power (kW) that flows into the OpenDSS element named element at its first terminal. '''
	opendss.dss.Circuit.SetActiveElement(element)
	return sum(opendss.dss.CktElement.Powers()[:2 * opendss.dss.CktElement.NumConductors():2])

def _plot_positions(graph, force_layout):
	if force_layout:
		layout_graph = nx.Graph(graph.edges())
		layout_graph.add_nodes_from(graph)
		positions = nx.kamada_kawai_layout(layout_graph)
		return {node: (1000 * x, 1000 * y) for node, (x, y) in positions.items()}
	return {node: graph.nodes[node].get('pos', (0, 0))[::-1] for node in graph}


def _draw_plot(fGraph, positions, nodeDict=None, edgeDict=None, nodeFlagBounds=(-float('inf'), float('inf')), defaultNodeVal=1):
	''' Draw the graph at positions with a colorbar, coloring either its nodes by nodeDict, with gray links and with the nodes below and
	above nodeFlagBounds outlined in orange and red, or its links by edgeDict, by name, without nodes. '''
	chart = plt.figure(figsize=(20, 20))
	plt.axes(frameon = 0)
	plt.axis('off')
	chart.gca().set_aspect('equal')
	plt.tight_layout()
	if edgeDict is None:
		nx.draw_networkx_edges(fGraph, pos=positions, edge_color='gray', width=1)
	else:
		# Edges are named by their link; parent-child edges have no link value.
		edgeList = [edgeDict.get(fGraph.edges[e].get('name', '').replace('"', ''), 0) for e in fGraph.edges()]
		plt.sci(nx.draw_networkx_edges(fGraph, pos=positions, edge_color=edgeList, width=4, edge_cmap=plt.colormaps['viridis']))
	if nodeDict is not None:
		nodeList = [nodeDict.get(n, defaultNodeVal) for n in fGraph.nodes()]
		edgecolors = ['#ffa500' if value < nodeFlagBounds[0] else 'r' if value > nodeFlagBounds[1] else 'None' for value in nodeList]
		plt.sci(nx.draw_networkx_nodes(fGraph, pos=positions, node_color=nodeList, edgecolors=edgecolors, linewidths=2, node_size=30,
			cmap=plt.colormaps['viridis']))
	plt.colorbar()
	return chart

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultInputs = {
		'feederName1': 'Olin Barre Geo Modified DER',
		'modelType': modelName,
		'runTime': '',
		'layoutAlgorithm': 'forceDirected',
		'flickerThreshold': '2',
		'newGeneration': 'addedDer',
		'newGenerationStepUp': 'addedDerStepUp',
		'newGenerationBreaker': 'addedDerBreaker',
		'thermalThreshold': '100',
		'peakLoadDataFileName': 'input_peakLoad.csv',
		'minLoadDataFileName': 'input_minLoad.csv',
		'tapThreshold': '2',
		'faultCurrentThreshold': '10',
		'faultVoltsThreshold': '138',
		'newGenerationInsolation': '30',
		'inverterControl': 'fixed',
		'inverterKvaRatio': '1.1',
		'dispatchPct': '100',
		'operatingMode': 'grid',
		'gridFormingBus': '',
		'islandBoundary': '',
		'gridFormingKva': '',
		'islandVoltagePu': '1',
		'islandFrequencyHz': '60'
	}
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs)
	try:
		shutil.copyfile(pJoin(__neoMetaModel__._omfDir, "static", "publicFeeders", defaultInputs["feederName1"]+'.omd'), pJoin(modelDir, defaultInputs["feederName1"]+'.omd'))
	except:
		return False
	return creationCode

@neoMetaModel_test_setup
def _tests():
	''' Check the regulator rule, reverse flow, and the taps a REMOTE_NODE regulator moves to against GridLAB-D 4.0, and that a DER that gives
	no power stops the run. Then run the default model and check its key outputs against the GridLAB-D version's: the voltages, the MANUAL
	regulator's taps, and the faults at the POI, which has phase C only. '''
	# Each customer keeps its phase balance and ZIP behavior when peak demand is scaled down.
	minimum = _minimumLoadValues({'1': dict(object='load', name='site', phases='ABCN',
		constant_power_A='60+30j kVA', base_power_B='90 kW', constant_impedance_C='240')})
	factor = minimum['site.base_power_B'].real / 90000
	assert 0.23 < factor < 0.44
	assert abs(minimum['site.constant_power_A'] - (60000+30000j)*factor) < 1e-8
	assert abs(minimum['site.constant_impedance_C'] * factor - 240) < 1e-8
	# GridLAB-D 4.0 moved each phase of this regulator from tap 0 to tap 5 at its first time step, with 7200 V at its output (band
	# 7370-7430 V, 46.25 V a tap), and with no time_delay or dwell_time it moved the taps again at that moment.
	obs = {'reg': {'object': 'regulator', 'configuration': 'config', 'phases': 'ABC', 'from': 'n1', 'to': 'n2'},
		'config': {'object': 'regulator_configuration', 'connect_type': '1', 'band_center': '7400', 'band_width': '60', 'regulation': '0.10',
			'raise_taps': '16', 'lower_taps': '16', 'Control': 'OUTPUT_VOLTAGE', 'time_delay': '0', 'dwell_time': '5'}}
	assert _taps(obs, {'n2': [7200.0] * 3}) == ({'reg': {'A': 5, 'B': 5, 'C': 5}}, True), 'The regulator moves its taps once.'
	# Without a Control, GridLAB-D 4.0 took the configuration as MANUAL and kept the taps at 0.
	manual = {'reg': obs['reg'], 'config': {key: value for key, value in obs['config'].items() if key != 'Control'}}
	assert _taps(manual, {'n2': [7200.0] * 3}) == ({'reg': {'A': 0, 'B': 0, 'C': 0}}, False), 'A regulator without a Control keeps its taps.'
	obs['config']['dwell_time'] = '0'
	try:
		_taps(obs, {'n2': [7200.0] * 3})
	except Exception as error:
		assert 'time_delay' in str(error), error
	else:
		raise AssertionError('A regulator that GridLAB-D keeps moving at its first time step raises an error.')
	modelLoc = pJoin(__neoMetaModel__._omfDir,"data","Model","admin","Automated Testing of " + modelName)
	# Blow away old test results if necessary.
	shutil.rmtree(modelLoc, ignore_errors=True)
	new(modelLoc)
	# A DER that gives no power stops the run, instead of the model comparing the feeder with itself.
	feederPath = pJoin(modelLoc, 'Olin Barre Geo Modified DER.omd')
	with open(feederPath) as f:
		omd = json.load(f)
	next(ob for ob in omd['tree'].values() if ob.get('name') == 'addedDer')['area'] = '0 sf'
	with open(feederPath, 'w') as f:
		json.dump(omd, f)
	try:
		work(modelLoc, {'newGeneration': 'addedDer'})
	except Exception as error:
		assert 'gives no power' in str(error), error
	else:
		raise AssertionError('A DER that gives no power stops the run.')
	new(modelLoc) # Puts the default feeder back.
	def powerFlow(feederName, change, status):
		''' The power flow of a public feeder, changed by change(its objects by name), with its added DER ONLINE or OFFLINE. '''
		with open(pJoin(__neoMetaModel__._omfDir, 'static', 'publicFeeders', feederName + '.omd')) as f:
			tree = voltageDrop._mapTree(json.load(f))
		named = {ob.get('name'): ob for ob in tree.values()}
		change(named)
		named['addedDer']['shading_factor'] = 0.03
		named['addedDer']['generator_status'] = named[named['addedDer']['parent']]['generator_status'] = status
		return _powerFlow(*_snapshot(tree)[:2], modelLoc)
	# GridLAB-D's flow_direction for Simple Market's regulator is CR|BN|AF with the DER on: power flows backward on phase C.
	for status, reverse in (('ONLINE', True), ('OFFLINE', False)):
		assert powerFlow('Simple Market Modified DER', lambda named: None, status)['reverseFlow'] == {'Reg1': reverse}, 'Reverse flow follows the DER.'
	def remote(named):
		''' Put the default feeder's regulator under REMOTE_NODE control with no starting taps, and make the DER 10000 sf. '''
		regulator, config = named['regulator171929'], named[named['regulator171929']['configuration']]
		del regulator['tap_A'], config['tap_pos_A'], config['tap_pos_B'], config['tap_pos_C']
		regulator['sense_node'] = 'node1790318206'
		config.update(Control='REMOTE_NODE', control_level='INDIVIDUAL', band_center='7300', band_width='60', dwell_time='5')
		named['addedDer']['area'] = '10000 sf'
	# GridLAB-D 4.0 moved those taps at its first time step at peak load, and gave these voltages at the sense node. With the DER on, it gave
	# the DER's 110 kVA, 7200 V step-up transformer 22.01 A, which is 144% of its rating in amps.
	for status, taps, volts, loading in (('ONLINE', (3, 2, 2), 7332.7, 1.4407), ('OFFLINE', (2, 2, 3), 7315.31, 0)):
		data = powerFlow('Olin Barre Geo Modified DER', remote, status)
		assert tuple(data['tapPositions']['tap' + phase]['regulator171929'] for phase in 'ABC') == taps, data['tapPositions']
		assert abs(data['nodeVolts']['node1790318206'] / volts - 1) < 2e-4, 'The circuit is solved again at the new taps.'
		assert abs(data['edgeValsPU']['addedDerStepUp'] - loading) < 0.01, data['edgeValsPU']['addedDerStepUp']
	__neoMetaModel__.runForeground(modelLoc)
	__neoMetaModel__.renderAndShow(modelLoc)
	with open(pJoin(modelLoc, 'allOutputData.json')) as f:
		outData = json.load(f)
	# GridLAB-D gave 7320.39 V and 120.55 V as the highest and lowest voltages at peak load with the DER on.
	assert abs(outData['maxVoltsPeakDerOn'][1] / 7320.39 - 1) < 2e-4 and abs(outData['minVoltsPeakDerOn'][1] / 120.55 - 1) < 2e-4, outData['maxVoltsPeakDerOn']
	assert {tuple(row[1:4]) for row in outData['tapViolations']} == {('regulator171929 tapA', 2, 2), ('regulator171929 tapB', 1, 1), ('regulator171929 tapC', 1, 1)}, 'The MANUAL regulator keeps its taps.'
	assert not any(row[3] for row in outData['reversePowerFlow']), 'No power flows backward through the regulator.'
	assert [row[:2] for row in outData['faultBreaker']] == [['Peak', 'SLG-C'], ['Peak', 'TLG'], ['Min', 'SLG-C'], ['Min', 'TLG']], 'The POI has phase C only.'
	assert any('phases C only' in note for note in outData['notes']), outData['notes']
	# GridLAB-D's own fault calculation gave the breaker 1623.86 A for this fault, with no DER.
	assert all(abs(row[3] / 1623.86 - 1) < 0.02 for row in outData['faultBreaker']), outData['faultBreaker']
	# The DER gives 40.39 kW, which is 5.61 A at 7200 V.
	assert all(abs(row[2] / (1.2 * 40390.5 / 7200) - 1) < 0.02 and row[3] < 0.01 for row in outData['faultStepUp']), 'The DER gives 1.2 times its current to the fault, and nothing when off.'
	assert not any(row[7] for row in outData['faultCurrentViolations']), 'The DER changes no fault current by 10%, and round-off on links with no load counts as none.'
	assert outData['currentDerOnPeak'] != outData['currentDerOffPeak'], 'The current maps show the scenarios.'

if __name__ == '__main__':
	_tests()
