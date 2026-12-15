'''
Convert a GridLAB-D feeder (an OMD tree) to an OpenDSS circuit that solves to the same voltages.

Lines get LineCodes whose rmatrix, xmatrix and cmatrix come from the Carson's-equation and Kron-reduction steps in
GridLAB-D 4.0's overhead_line, underground_line and triplex_line code, or from a configuration's own z11-z33.
Transformers, regulators, capacitors, loads, split-phase secondaries, switching devices and inverters map to their
OpenDSS counterparts with GridLAB-D's impedance bases, tap ratios and load models. Regulator taps and capacitor
switches stay where the feeder sets them, as in a GridLAB-D run with MANUAL controls, unless gldTreeToDss is asked for
controls: then automatic regulators and VOLT capacitors get OpenDSS RegControls and CapControls. LineCodes carry the conductors'
summer continuous rating as normamps. The file has one object per line, the form omf.solvers.opendss.runDSS and
dssConvert.dssToTree read, and ends with the voltage bases and bus coordinates.
'''
import cmath, math, re, warnings
from collections import Counter, defaultdict
from copy import deepcopy
from os.path import basename, splitext
import numpy as np
from omf.solvers.gridlabd import feeder

# Carson's equations as GridLAB-D 4.0 writes them (line.h, overhead_line.cpp): 60 Hz, 100 ohm-m earth, ohm/mile from feet.
_R_EARTH, _X_EARTH, _X_LOG = 0.00158836 * 60, 0.00202237 * 60, math.log(100 / 60) / 2 + 7.6786
_EPS_AIR, _EPS_FREE = 0.014240, 0.01420 # uF/mile, as GridLAB-D's line.h has them.
_SWITCH_OHMS = 0.0001 # GridLAB-D's default_resistance, used for closed switches, fuses and regulators.
_UNITS = {'': 1, 'v': 1, 'kv': 1e3, 'va': 1, 'kva': 1e3, 'mva': 1e6, 'var': 1, 'kvar': 1e3, 'mvar': 1e6, 'w': 1, 'kw': 1e3,
	'mw': 1e6, 'a': 1, 'ohm': 1, 'pu': 1, 'ft': 1, 'in': 1 / 12, 'm': 3.28084, 'km': 3280.84, 'mile': 5280, 'sf': 1, 's': 1, 'min': 60, 'h': 3600}
_TRANSFORM = re.compile(r'(.+?)\*([-+]?[\d.]+(?:[eE][-+]?\d+)?)([-+][\d.]+(?:[eE][-+]?\d+)?)?$') # GridLAB-D's 'source*scale+bias'.
_NUMBER = re.compile(r'([-+]?[\d.]+(?:[eE][-+]?\d+)?)\s*(?:([-+])\s*([\d.]+(?:[eE][-+]?\d+)?)([ijd]))?\s*([A-Za-z]*)$')
_LOAD_COMPONENT = re.compile(r'((?:constant_)?(?:power|current|impedance)_(?:[ABC]N?|AB|BC|CA|1|2|12))_(real|reac)')
_NODES = {'node', 'meter', 'load', 'triplex_node', 'triplex_meter', 'triplex_load', 'capacitor', 'substation'}
_LINES = {'overhead_line', 'underground_line', 'triplex_line'}
_SWITCHES = {'switch', 'fuse', 'recloser', 'sectionalizer'}
_LINKS = _LINES | _SWITCHES | {'transformer', 'regulator'}
_QUIET = {'line_configuration', 'line_spacing', 'overhead_line_conductor', 'underground_line_conductor', 'triplex_line_configuration',
	'triplex_line_conductor', 'transformer_configuration', 'regulator_configuration', 'recorder', 'group_recorder', 'collector',
	'voltdump', 'currdump', 'player', 'schedule', 'climate', 'csv_reader', 'volt_var_control', 'auction', 'passive_controller',
	'complex_assert', 'double_assert'} # Configurations the links read, and outputs, weather and controls a snapshot drops.
_TRANSFORMER_TYPES = {'1': 'WYE_WYE', '2': 'DELTA_DELTA', '3': 'DELTA_GWYE', '4': 'SINGLE_PHASE', '5': 'SINGLE_PHASE_CENTER_TAPPED'}
_REGULATOR_TYPES = {'1': 'WYE_WYE', '2': 'OPEN_DELTA_ABBC', '3': 'OPEN_DELTA_BCAC', '4': 'OPEN_DELTA_CABA', '5': 'CLOSED_DELTA'}
_ANGLES = {'A': 0, 'B': -120, 'C': 120, 'AB': 30, 'BC': -90, 'CA': 150} # Nominal phase and line-to-line angles, degrees.

def gldTreeToDss(tree, outputPath, values=None, linkElements=None, sourceImpedance=None, injectionElements=None, fixedCurrent=False,
		controls=False):
	''' Write the GridLAB-D feeder tree (left unchanged) to outputPath as an OpenDSS circuit and return {gldNodeName:
	dssBusName}; a child node maps to its parent's bus. Phases A, B, C are OpenDSS nodes 1, 2, 3, and a split-phase
	secondary's legs are nodes 1 and 2. values maps 'object.property', or a player or schedule name, to its value at
	the moment being converted: anything a player sets, loads written as 'NAME*scale', and an inverter's output, for
	example {'scadaLoads.value': 0.98, 'FRIENDSHIP.voltage_A': 7402.96+0j, 'pv1.VA_Out': 4000+0j}; a 'NAME*scale' load
	whose NAME is missing from values takes NAME as 1.0, with a warning. Houses and their
	end uses have no static OpenDSS equivalent and are skipped with a warning; to keep their snapshot load, put it on
	the parent meter, for example {'meter1.power_1': 1200+300j, 'meter1.power_2': 1100+250j}.
	When supplied, linkElements receives each original link name and the DSS elements written for it.
	injectionElements optionally maps each load or inverter name to a list of (DSS element, wired terminals).
	fixedCurrent uses Isource elements for explicit load current phasors. For this mode, measure the supply at the
	Vsource terminals, as Circuit.TotalPower would also count the current sources.
	sourceImpedance optionally supplies (R1, X1, R0, X0) in ohms at a single balanced three-phase swing bus.
	By default every regulator and capacitor is held where the feeder leaves it, which is GridLAB-D's first time step.
	With controls, a regulator in OUTPUT_VOLTAGE, REMOTE_NODE or LINE_DROP_COMP control gets a RegControl per phase and
	a capacitor in VOLT control a CapControl per switched phase, so an OpenDSS solve moves them to where GridLAB-D's
	controls settle; see _regControls and _capControls for the parameter mapping and what raises ValueError. '''
	values = values or {}
	obs = _prepare(tree, values)
	nodes = {name: ob for name, ob in obs.items() if ob['object'] in _NODES}
	links = [ob for ob in obs.values() if ob['object'] in _LINKS]
	roots, buses, busNames, names = {}, {}, set(), set()
	for name in nodes:
		if name in roots:
			continue
		root = name
		path = {}
		while root not in roots and nodes[root].get('parent') in nodes:
			if root in path:
				cycle = list(path)[path[root]:] + [root]
				raise ValueError('GridLAB-D node parent cycle: ' + ' -> '.join(cycle))
			path[root] = len(path)
			root = nodes[root]['parent']
		root = roots.get(root, root)
		roots[root] = root
		for child in path:
			roots[child] = root
		buses[root] = buses.get(root) or _dssName(root, busNames)
	busOf = {name: buses[root] for name, root in roots.items()}
	# Line-to-neutral voltage bases, spread from the swing bus through transformer turns ratios.
	swings = [name for name, ob in nodes.items() if ob.get('bustype', '').upper().startswith('SWING')]
	if not swings:
		raise ValueError('The feeder has no SWING node.')
	neighbors = defaultdict(list)
	for ob in links:
		config = obs.get(ob.get('configuration'), {})
		ratio = _num(config, 'primary_voltage', 'V') / _num(config, 'secondary_voltage', 'V') if ob['object'] == 'transformer' else 1
		neighbors[roots[ob['from']]].append((roots[ob['to']], 1 / ratio))
		neighbors[roots[ob['to']]].append((roots[ob['from']], ratio))
	base, queue = {}, [(roots[name], abs(next(iter(_swingVolts(nodes[name]).values())))) for name in swings]
	while queue:
		bus, volts = queue.pop()
		if bus not in base:
			base[bus] = volts
			queue += [(other, volts * scale) for other, scale in neighbors[bus]]
	for root in set(roots.values()) - set(base):
		base[root] = _num(nodes[root], 'nominal_voltage') or 1.0 # An island no link joins to the swing bus.
	# The default approximates an ideal swing bus. Independent phase sources cannot represent mutual impedance.
	r1, x1, r0, x0 = sourceImpedance if sourceImpedance is not None else (0, 0.0001, 0, 0.0001)
	out = ['set defaultbasefrequency=60']
	for name in swings:
		volts = _swingVolts(nodes[name])
		balanced = ''.join(volts) == 'ABC' and all(abs(volts[p] / volts['A'] / cmath.rect(1, math.radians(_ANGLES[p])) - 1) < 1e-6
			for p in 'BC')
		if sourceImpedance is not None and (len(swings) != 1 or not balanced):
			raise ValueError('Source sequence impedances require one balanced three-phase SWING bus.')
		for phases in ['ABC'] if balanced else volts:
			first = splitext(basename(outputPath))[0] if len(out) == 1 else None # The first source defines the circuit.
			kind = f'circuit.{_dssName(first, names)}' if first else f'vsource.{_dssName(name + "_" + phases, names)}'
			out.append(f'new object={kind} phases={len(phases)} bus1={busOf[name]}{_dssNodes(phases)} '
				f'basekv={abs(volts[phases[0]]) * len(phases) ** 0.5 / 1000:.9g} pu=1 '
				f'angle={math.degrees(cmath.phase(volts[phases[0]])):.9g} r1={r1:.9g} x1={x1:.9g} r0={r0:.9g} x0={x0:.9g}')
	lineCap = any(str(ob.get('line_capacitance', '')).lower() in ('true', '1') for ob in tree.values() if isinstance(ob, dict))
	codes, deltaBuses, linked, controlLines = {}, set(), {busOf[name] for name in swings}, []
	for ob in links:
		kind, name, phases, config = ob['object'], _dssName(ob['name'], names), _phases(ob), obs.get(ob.get('configuration'), {})
		fromBus, toBus = busOf[ob['from']], busOf[ob['to']]
		if kind in _LINES and not _num(ob, 'length', 'ft'):
			kind = 'switch' # A zero-length line is an ideal connection, as GridLAB-D's FBS solver treats it.
		if kind in _LINES:
			if 'name' not in config:
				raise ValueError(f"Line {ob['name']} names no configuration the feeder defines.")
			undefined = sorted({v for k, v in config.items() if k.startswith('conductor_') or k == 'spacing'} - set(obs))
			if undefined:
				raise ValueError(f"Line configuration {config['name']} names {undefined}, which the feeder does not define.")
			wires = phases + 'N' * ('N' in ob.get('phases', '').upper())
			if (config['name'], wires) not in codes:
				codes[config['name'], wires] = _dssName(f"{config['name']}_{wires}", names)
				z, c = _lineMatrices(obs, kind, config, wires, lineCap)
				if not np.all(np.diag(z)):
					raise ValueError(f"Line configuration {config['name']} has a conductor with no resistance or GMR on a "
						'phase it carries.')
				amps = [_num(obs.get(config.get('conductor_' + p), {}), 'rating.summer.continuous', 'A')
					for p in ('12' if kind == 'triplex_line' else phases)]
				normamps = f' normamps={min(amps):.9g}' if min(amps) > 0 else ''
				out.append(f'new object=linecode.{codes[config["name"], wires]} nphases={len(z)} units=mi '
					f'rmatrix={_matrix(z.real)} xmatrix={_matrix(z.imag)} cmatrix={_matrix(c)}{normamps}')
			wired = '12' if kind == 'triplex_line' else phases
			out.append(f"new object=line.{name} phases={len(wired)} bus1={fromBus}{_dssNodes(wired)} bus2={toBus}{_dssNodes(wired)} "
				f"linecode={codes[config['name'], wires]} length={_num(ob, 'length', 'ft'):.9g} units=ft")
		elif kind in _SWITCHES:
			closed = '12' if 'S' in ob.get('phases', '').upper() else ''.join(p for p in phases if not _isOpen(ob, p))
			wired = _dssNodes(closed or phases)
			out.append(f'new object=line.{name} phases={len(closed or phases)} bus1={fromBus}{wired} bus2={toBus}{wired} switch=yes '
				f"r1={_SWITCH_OHMS} r0={_SWITCH_OHMS} x1=0 x0=0 c1=0 c0=0 length=1 units=none{'' if closed else ' enabled=false'}")
		elif kind == 'transformer':
			out.append(_transformer(config, ob['name'], name, fromBus, toBus, phases))
			if _TRANSFORMER_TYPES.get(config['connect_type'], config['connect_type']) == 'DELTA_DELTA':
				deltaBuses.add(toBus)
		else:
			automatic = controls and _regulatorControl(config) != 'MANUAL'
			regulatorWindings = _regulator(config, ob, name, fromBus, toBus, phases, base[roots[ob['from']]], names, automatic)
			out.extend(regulatorWindings.values())
			if automatic:
				controlLines += _regControls(config, ob, regulatorWindings, busOf, names)
			if _REGULATOR_TYPES.get(config['connect_type'], config['connect_type']) != 'WYE_WYE':
				deltaBuses.add(toBus)
		if linkElements is not None:
			if kind == 'regulator':
				linkElements[ob['name']] = list(regulatorWindings)
			else:
				elementClass = 'transformer' if kind == 'transformer' else 'line'
				linkElements[ob['name']] = [f'{elementClass}.{name}']
		if kind not in _SWITCHES or closed: # OpenDSS leaves out a bus that no enabled element names, and setbusxy would fail on it.
			linked |= {fromBus, toBus}
	# GridLAB-D holds a delta secondary's zero-sequence voltage at zero; this reactor gives OpenDSS the same reference.
	out += [f'new object=reactor.{_dssName(bus + "_ground", names)} phases=3 bus1={bus} z1=[1000000,0] z0=[0,0.001]'
		for bus in sorted(deltaBuses)]
	generators = set()
	for name, ob in obs.items():
		if ob['object'] != 'inverter' or ob.get('parent') not in nodes:
			continue
		# Offline devices and explicit zero-output snapshots are known to contribute
		# nothing. A stored P_Out setpoint must not turn either back on.
		if ob.get('generator_status', '').upper() == 'OFFLINE':
			generators.add(name)
			continue
		power = _cplx(ob, 'VA_Out')
		if not power and name + '.VA_Out' not in values:
			power = complex(_num(ob, 'P_Out'), _num(ob, 'Q_Out'))
			if not power:
				continue  # No output was specified. Include it in the warning below.
		generators.add(name)
		if not power:
			continue
		# GridLAB-D's inverter adopts the phases of the parent meter.
		parent = nodes[ob['parent']]
		wired = '12' if 'S' in parent.get('phases', '').upper() else _phases(parent)
		kv = base[roots[ob['parent']]] * (2 if wired == '12' else 3 ** 0.5 if len(wired) > 1 else 1) / 1000
		element = 'generator.' + _dssName(name, names)
		if injectionElements is not None:
			injectionElements[name] = [(element, wired)]
		out.append(f"new object={element} phases={1 if wired == '12' else len(wired)} "
			f'bus1={busOf[ob["parent"]]}{_dssNodes(wired)} kv={kv:.9g} kw={power.real / 1000:.9g} kvar={power.imag / 1000:.9g} '
			f'model=1 vminpu=0.5 vmaxpu=2')
		linked.add(busOf[ob['parent']])
	swingAngle = math.degrees(cmath.phase(next(iter(_swingVolts(nodes[swings[0]]).values())))) - _ANGLES[_phases(nodes[swings[0]])[0]]
	for name, ob in nodes.items():
		root = nodes[roots[name]]
		parts = _capacitors(ob, root, busOf[name], names, controlLines if controls else None) if ob['object'] == 'capacitor' else []
		if fixedCurrent and ob['object'] == 'load':
			# Constant current is an absolute phasor in a GridLAB-D load.
			# OpenDSS load model 5 instead rotates with the bus voltage.
			for terminal, amps in _currentPhasors(ob):
				element = 'isource.' + _dssName(name + '_' + terminal + '_i', names)
				if injectionElements is not None:
					injectionElements.setdefault(name, []).append((element, terminal))
				first, second = _dssNodes(terminal[0]), _dssNodes(terminal[1:]) or '.0'
				parts.append(f'new object={element} phases=1 bus1={busOf[name]}{first} bus2={busOf[name]}{second} '
					f'amps={abs(amps):.12g} angle={math.degrees(cmath.phase(-amps)):.12g}')
		# OpenDSS stores a load's class= without using it. Keep GridLAB-D's load_class with GridLAB-D's own numbers
		# (R=1, C=2, I=3, A=4; U, unknown, is left out) for models that group loads by class, such as workPlan.
		loadClass = {'R': ' class=1', 'C': ' class=2', 'I': ' class=3', 'A': ' class=4'}.get(str(ob.get('load_class', '')).strip().upper(), '')
		for label, terminal, model, power, kv in _loads(ob, root, base[roots[name]], swingAngle):
			element = 'load.' + _dssName(name + "_" + label, names)
			if injectionElements is not None:
				injectionElements.setdefault(name, []).append((element, terminal))
			parts.append(f'new object={element} phases=1 bus1={busOf[name]}{_dssNodes(terminal)} '
				f'kv={kv:.9g} kw={power.real / 1000:.9g} kvar={power.imag / 1000:.9g} model={model} vminpu=0.5 vmaxpu=2{loadClass}')
		out += parts
		if parts:
			linked.add(busOf[name])
	if controlLines:
		# OpenDSS's default of 10 control iterations can stop a regulator short of a tap change of many steps.
		out += ['set maxcontroliter=100'] + controlLines
	located = [(bus, nodes[root]) for root, bus in buses.items() if bus in linked and {'longitude', 'latitude'} <= set(nodes[root])]
	out.append('set voltagebases=[' + ','.join(sorted({f'{v * 3 ** 0.5 / 1000:.4g}' for v in base.values()}, key=float)) + ']')
	out.append('calcvoltagebases') # Also builds the bus list that setbusxy needs.
	out += [f"setbusxy bus={bus} x={float(ob['longitude']):.9g} y={float(ob['latitude']):.9g}" for bus, ob in located]
	skipped = Counter(ob['object'] for name, ob in obs.items() if ob['object'] not in _NODES | _LINKS | _QUIET
		and name not in generators and ob.get('parent') not in generators)
	if skipped:
		warnings.warn(f'Left out objects with no static OpenDSS equivalent: {dict(skipped)}')
	with open(outputPath, 'w') as dssFile:
		dssFile.write('\n'.join(out) + '\n')
	return busOf

def solarPower(solar, inverter, weather=None):
	''' The complex power (VA) that GridLAB-D 4.0 gives the GridLAB-D solar object solar through inverter, its parent, at its first time step with
	no climate object, the value gldTreeToDss takes as the inverter's VA_Out. GridLAB-D's static weather is 92.902 W/sf of direct, diffuse and
	ground-reflected sun at 59 F; shading_factor scales the direct part, and tilt_angle, in degrees, is taken as radians, as GridLAB-D does. The
	panel's size (its area, or else its rated_power), efficiency, temperature coefficient, derating and soiling, and the inverter's efficiency and
	power_factor follow, with GridLAB-D's defaults. Only a solar object with the DEFAULT orientation and solar_power_model, under an inverter of a
	type other than FOUR_QUADRANT in CONSTANT_PF mode, has this output.
	weather, when given, is a climate object's reading at one moment: {'direct', 'diffuse', 'global': W/sf, 'temperature': F, 'reflectivity':
	its ground_reflectivity}. With a climate object, GridLAB-D 4.0 takes the panel's insolation as shading_factor * direct normal + diffuse
	horizontal + global horizontal * (1 - cos(tilt)) * reflectivity / 2, with the tilt in degrees, and the climate's temperature as ambient. '''
	if (solar.get('orientation', 'DEFAULT').upper() != 'DEFAULT' or solar.get('solar_power_model', 'DEFAULT').upper() not in ('DEFAULT', 'BASEEFFICIENT')
		or inverter.get('inverter_type', 'PWM').upper() == 'FOUR_QUADRANT' or inverter.get('generator_mode', 'CONSTANT_PF').upper() != 'CONSTANT_PF'):
		raise ValueError(f"Solar {solar.get('name')} has no static output: that needs the DEFAULT orientation and solar_power_model, and an inverter "
			'of a type other than FOUR_QUADRANT in CONSTANT_PF mode.')
	panel = solar.get('panel_type', 'SINGLE_CRYSTAL_SILICON').upper()
	efficiency = _num(solar, 'efficiency') or {'SINGLE_CRYSTAL_SILICON': 0.2, 'MULTI_CRYSTAL_SILICON': 0.15, 'AMORPHOUS_SILICON': 0.07,
		'THIN_FILM_GA_AS': 0.3, 'CONCENTRATOR': 0.15}.get(panel, 0.1)
	perDegree = _num(solar, 'Pmax_temp_coeff') or {'SINGLE_CRYSTAL_SILICON': -0.00437, 'MULTI_CRYSTAL_SILICON': -0.00416,
		'AMORPHOUS_SILICON': 0.1745}.get(panel, 0.0) / 33.8
	if weather is None:
		sun = 92.902 * _num(solar, 'shading_factor', default=1.0) + 92.902 + 92.902 * (1 - math.cos(_num(solar, 'tilt_angle', default=45.0))) * 0.2 / 2
		ambient = 59
	else:
		sun = (_num(solar, 'shading_factor', default=1.0) * weather['direct'] + weather['diffuse']
			+ weather['global'] * (1 - math.cos(math.radians(_num(solar, 'tilt_angle', default=45.0)))) * weather['reflectivity'] / 2)
		ambient = weather['temperature']
	module = ambient + (_num(solar, 'NOCT', default=118.4) - 68) / 74.32 * sun # Degrees F.
	rated = 92.902 * efficiency * _num(solar, 'area', 'sf') or _num(solar, 'rated_power', 'W')
	dc = rated * sun / 92.902 * (1 + perDegree * (module - 77)) * _num(solar, 'derating', default=0.95) * _num(solar, 'soiling', default=0.95)
	ac = dc * (_num(inverter, 'inverter_efficiency') or (0.9 if inverter.get('inverter_type', 'PWM').upper() == 'PWM' else 0.8))
	pf = _num(inverter, 'power_factor', default=1.0)
	return complex(ac * abs(pf), math.copysign(ac * math.sin(math.acos(pf)), pf))

def _prepare(tree, values):
	''' The tree's objects by name: de-embedded, 'type:id' names fixed, quotes stripped and snapshot values applied. '''
	tree = {key: deepcopy(ob) for key, ob in tree.items() if isinstance(ob, dict) and 'object' in ob}
	feeder.fullyDeEmbed(tree)
	feeder.removeNumberRefs(tree)
	obs = {}
	for key, ob in tree.items():
		ob = {prop: text.strip('\'"') if isinstance(text, str) else text for prop, text in ob.items()}
		ob['object'] = ob['object'].split(':')[0]
		obs[ob.setdefault('name', f"{ob['object']}_{key}")] = ob
	for key, value in values.items():
		name, _, prop = key.rpartition('.')
		if name in obs:
			# Snapshot overrides apply after the GLM properties, even if a
			# later property in the file sets just one complex component.
			obs[name].pop(prop, None)
			obs[name][prop] = value
	unresolved = set()
	for name, ob in obs.items():
		resolved = {}
		for prop, text in ob.items():
			match = _TRANSFORM.match(str(text)) if ob['object'] in _NODES else None
			if match:
				if match.group(1) not in values:
					unresolved.add(match.group(1)) # Taken at 1.0, the scale alone, as a nominal value.
				text = values.get(match.group(1), 1.0) * float(match.group(2)) + float(match.group(3) or 0)
			# GridLAB-D exposes each complex load as a whole and as two
			# scalar aliases. Apply writes in order, keeping the other part.
			component = _LOAD_COMPONENT.fullmatch(prop)
			if component and ob['object'] in _NODES:
				base, part = component.groups()
				existing = _cplx(resolved, base)
				value = _num({prop: text, 'name': name}, prop)
				resolved[base] = complex(value, existing.imag) if part == 'real' else complex(existing.real, value)
			else:
				resolved[prop] = text
		obs[name] = resolved
	if unresolved:
		warnings.warn(f'Took these player and schedule values as 1.0: {sorted(unresolved)}')
	return obs

def _cplx(ob, prop, unit='', default=0j):
	''' Property prop of object ob as a complex number in unit. A bare number is already in unit; a suffix converts. '''
	text = ob.get(prop, '')
	if isinstance(text, (int, float, complex)):
		return complex(text)
	match = _NUMBER.match(text.strip())
	if not text.strip():
		return complex(default)
	if not match:
		raise ValueError(f"{ob.get('name')}.{prop} is '{text}', which the converter cannot read as a number.")
	real, sign, imag, form, suffix = match.groups()
	if form == 'd':
		value = cmath.rect(float(real), math.radians(float(sign + imag)))
	elif suffix in ('i', 'j'): # A pure imaginary number such as '-28.8j'.
		value, suffix = complex(0, float(real)), ''
	else:
		value = complex(float(real), float(sign + imag) if form else 0)
	return value * _UNITS[suffix.lower()] / _UNITS[unit.lower()] if suffix else value

def _num(ob, prop, unit='', default=0.0):
	return _cplx(ob, prop, unit, default).real

def _phases(ob):
	return ''.join(p for p in 'ABC' if p in ob.get('phases', '').upper())

def _dssNodes(phases):
	''' OpenDSS node suffix for phases, line-to-line pairs or triplex legs: 'AC' -> '.1.3', 'CA' -> '.3.1', '12' -> '.1.2'. '''
	return ''.join('.' + str('ABC'.index(p) + 1 if p in 'ABC' else p) for p in phases)

def _dssName(name, used):
	''' An OpenDSS-safe version of name that no name in used matches, ignoring case. '''
	stem = re.sub(r'[^A-Za-z0-9_\-]', '_', name)
	new, count = stem, 1
	while new.lower() in used:
		count += 1
		new = f'{stem}_{count}'
	used.add(new.lower())
	return new

def _matrix(m):
	''' Lower triangle of a square matrix in OpenDSS's [a|b,c|...] form. '''
	return '[' + '|'.join(','.join(f'{x:.9g}' for x in row[:i + 1]) for i, row in enumerate(m)) + ']'

def _isOpen(ob, phase):
	''' Whether phase of the switching device ob is open or blown. A switch, recloser or sectionalizer in the default BANKED
	operating_mode works all its phases together, as GridLAB-D 4.0 sets them when the feeder loads: open when more than half
	of its own phases are open, else closed. '''
	if ob.get('status', '').upper() == 'OPEN':
		return True
	if ob.get('object') in ('switch', 'recloser', 'sectionalizer') and ob.get('operating_mode', 'BANKED').upper() != 'INDIVIDUAL':
		states = [ob.get(f'phase_{p}_state', '').upper() for p in _phases(ob)]
		return states.count('OPEN') * 2 > len(states)
	return ob.get(f'phase_{phase}_state', '').upper() == 'OPEN' or ob.get(f'phase_{phase}_status', '').upper() == 'BLOWN'

def _swingVolts(ob):
	''' {phase: complex volts} a SWING node holds: voltage_X, or else nominal_voltage at nominal angles. '''
	nominal = _num(ob, 'nominal_voltage')
	return {p: _cplx(ob, 'voltage_' + p, default=cmath.rect(nominal, math.radians(_ANGLES[p]))) for p in _phases(ob)}

def _zSelf(resistance, gmr):
	''' Carson self impedance, or zero for a conductor GridLAB-D leaves out (no resistance or radius). '''
	return complex(resistance + _R_EARTH, _X_EARTH * (math.log(1 / gmr) + _X_LOG)) if gmr > 0 and resistance > 0 else 0j

def _zMutual(distance):
	return complex(_R_EARTH, _X_EARTH * (math.log(1 / distance) + _X_LOG)) if distance > 0 else 0j

def _kron(z, keep):
	''' Eliminate every conductor after the first keep from the primitive matrix z. '''
	return z[:keep, :keep] - z[:keep, keep:] @ np.linalg.inv(z[keep:, keep:]) @ z[keep:, :keep] if len(z) > keep else z

def _lineMatrices(obs, kind, config, wires, lineCap):
	''' Series impedance (ohm/mile) and shunt capacitance (nF/mile) over a line's phases, as GridLAB-D computes them.
	wires holds the line's phase letters, plus N when the line carries its neutral. '''
	if kind == 'triplex_line':
		# Legs 1 and 2 and the neutral at the spacings GridLAB-D assumes for a triplex bundle, neutral Kron-reduced.
		cables = [obs[config['conductor_' + k]] for k in '12N']
		diameter, insulation = _num(config, 'diameter', 'in'), _num(config, 'insulation_thickness', 'in')
		z12, z1N = _zMutual((diameter + 2 * insulation) / 12), _zMutual((diameter + insulation) / 12)
		selfZ = [_zSelf(_num(c, 'resistance'), _num(c, 'geometric_mean_radius', 'ft')) for c in cables]
		z = np.array([[selfZ[0], z12, z1N], [z12, selfZ[1], z1N], [z1N, z1N, selfZ[2]]])
		return _kron(z, 2), np.zeros((2, 2))
	pick = np.ix_(*[[i for i, p in enumerate('ABC') if p in wires]] * 2)
	noCap = np.zeros((len(pick[0]), len(pick[0])))
	if any(_cplx(config, f'z{i}{i}') for i in '123'):
		return np.array([[_cplx(config, f'z{i}{j}') for j in '123'] for i in '123'])[pick], noCap
	cond = {p: obs.get(config.get('conductor_' + p), {}) if p in wires else {} for p in 'ABCN'}
	spacing = obs.get(config.get('spacing'), {})
	def get(p, prop, unit=''):
		return _num(cond[p], prop, unit)
	def dist(p, q):
		return _num(spacing, 'distance_' + ''.join(sorted(p + q, key='ABCN'.index)), 'ft') if p in wires and q in wires else 0.0
	if kind == 'overhead_line' or not any(get(p, 'neutral_gmr', 'ft') + get(p, 'shield_gmr', 'ft') for p in 'ABC'):
		# Bare wires, or plain cables, and a neutral wire that is Kron-reduced away when the line carries it.
		res, gmr = ('resistance', 'geometric_mean_radius') if kind == 'overhead_line' else ('conductor_resistance', 'conductor_gmr')
		z = np.array([[_zSelf(get(p, res), get(p, gmr, 'ft')) if p == q else _zMutual(dist(p, q)) for q in 'ABCN'] for p in 'ABCN'])
		zAbc = _kron(z, 3) if z[3, 3] else z[:3, :3]
		used = [p for p in 'ABC' if p in wires] + ['N'] * bool(z[3, 3])
		height = {p: _num(spacing, f'distance_{p}E', 'ft') for p in 'ABCN'}
		if kind != 'overhead_line' or not lineCap or not all(get(p, 'diameter', 'in') > 0 and height[p] > 0 for p in used):
			return zAbc[pick], noCap
		# Potential coefficients with conductor images, Kron-reduced and inverted to uF/mile (Kersting 5.9-5.15).
		coeff = 1 / (_EPS_AIR * 2 * math.pi)
		pot = np.array([[(coeff * math.log(48 * height[p] / get(p, 'diameter', 'in')) if p == q
			else coeff * math.log(math.hypot(dist(p, q), 2 * math.sqrt(height[p] * height[q])) / dist(p, q)) if dist(p, q) else 0)
			if p in used and q in used else 0 for q in 'ABCN'] for p in 'ABCN'])
		return zAbc[pick], np.linalg.inv((_kron(pot, 3) if 'N' in used else pot[:3, :3])[pick]) * 1000
	if any(get(p, 'shield_gmr', 'ft') for p in 'ABC'):
		raise ValueError(f"Line configuration {config['name']} uses tape-shielded cable, which is not supported.")
	# Concentric-neutral cables: each cable's strands form a ring that is Kron-reduced away. Like GridLAB-D, ignore a
	# separate neutral conductor and use the center-to-center spacing between a conductor and another cable's ring.
	ring = {p: (get(p, 'outer_diameter', 'in') - get(p, 'neutral_diameter', 'in')) / 24 for p in 'ABC'}
	strands = {p: get(p, 'neutral_strands') for p in 'ABC'}
	z = np.zeros((6, 6), complex)
	for i, p in enumerate('ABC'):
		for j, q in enumerate('ABC'):
			z[i, j] = _zSelf(get(p, 'conductor_resistance'), get(p, 'conductor_gmr', 'ft')) if i == j else _zMutual(dist(p, q))
			z[i, 3 + j] = z[3 + j, i] = _zMutual(ring[p] if i == j else dist(p, q))
			z[3 + i, 3 + j] = _zMutual(dist(p, q))
		k = strands[p]
		ringGmr = (get(p, 'neutral_gmr', 'ft') * k * ring[p] ** (k - 1)) ** (1 / k) if k > 0 else 0
		z[3 + i, 3 + i] = _zSelf(get(p, 'neutral_resistance') / k, ringGmr) if p in wires and k > 0 else 1
	cap = [2 * math.pi * _EPS_FREE * _num(cond[p], 'insulation_relative_permitivitty', default=1.0) * 1000 / (math.log(24 * ring[p]
		/ get(p, 'conductor_diameter', 'in')) - math.log(strands[p] * get(p, 'neutral_diameter', 'in') / 24 / ring[p]) / strands[p])
		for p in 'ABC' if p in wires] if lineCap else [0] * len(pick[0])
	return _kron(z, 3)[pick], np.diag(cap)

def _transformer(config, gldName, name, fromBus, toBus, phases):
	''' An OpenDSS transformer with GridLAB-D's turns ratio and impedance in ohms. '''
	kind = _TRANSFORMER_TYPES.get(config['connect_type'], config['connect_type'])
	primary, secondary = _num(config, 'primary_voltage', 'V') / 1000, _num(config, 'secondary_voltage', 'V') / 1000
	rated = {p: _num(config, f'power{p}_rating', 'kVA') for p in 'ABC'}
	total = _num(config, 'power_rating', 'kVA') or sum(rated.values())
	rated = rated if any(rated.values()) else {p: total / 3 for p in 'ABC'} # GridLAB-D splits a total rating evenly.
	def pu(suffix=''):
		return _cplx(config, 'impedance' + suffix) or complex(_num(config, 'resistance' + suffix), _num(config, 'reactance' + suffix))
	z, shunt = pu(), _cplx(config, 'shunt_impedance') or complex(_num(config, 'shunt_resistance'), _num(config, 'shunt_reactance'))
	full, idle, rx = _num(config, 'full_load_loss'), _num(config, 'no_load_loss'), _num(config, 'reactance_resistance_ratio', default=4.5)
	if kind == 'SINGLE_PHASE_CENTER_TAPPED' and full > 0 and idle > 0: # GridLAB-D derives both from losses for center taps only.
		z, shunt = complex(full, rx * full), complex(1 / idle, rx / idle)
	core = f' %noloadloss={100 / shunt.real:.9g} %imag={100 / shunt.imag:.9g}' if shunt.real > 0 and shunt.imag > 0 else ''
	if kind == 'SINGLE_PHASE_CENTER_TAPPED':
		# The primary gets 0.5R+j0.8X and each half winding R+j0.4X unless impedance1 and impedance2 are given, all on
		# the rating of the transformer's phase. As a star, these give OpenDSS's three pairwise reactances.
		z1, z2 = pu('1') or pu('2'), pu('2') or pu('1')
		z0, z1, z2 = (z, z1, z2) if z1 else (complex(0.5 * z.real, 0.8 * z.imag), complex(z.real, 0.4 * z.imag), complex(z.real, 0.4 * z.imag))
		kva = rated[phases[0]]
		return (f'new object=transformer.{name} phases=1 windings=3 buses=[{fromBus}{_dssNodes(phases[0])},{toBus}.1.0,{toBus}.0.2] '
			f'kvs=[{primary:.9g},{secondary:.9g},{secondary:.9g}] kvas=[{kva:.9g},{kva:.9g},{kva:.9g}] '
			f'%rs=[{100 * z0.real:.9g},{100 * z1.real:.9g},{100 * z2.real:.9g}] '
			f'xhl={100 * (z0.imag + z1.imag):.9g} xht={100 * (z0.imag + z2.imag):.9g} xlt={100 * (z1.imag + z2.imag):.9g}{core}')
	if kind not in ('WYE_WYE', 'SINGLE_PHASE', 'DELTA_DELTA', 'DELTA_GWYE'):
		raise ValueError(f'Transformer {gldName} has connect_type {kind}, which is not supported.')
	# GridLAB-D's per-phase impedance is z * secondary^2 / total rating for any phase count, and OpenDSS reads
	# line-to-line kV for 2 and 3 phases, so the kVA scales by phases / 3 to give the same ohms.
	conns, kva = {'DELTA_DELTA': 'delta,delta', 'DELTA_GWYE': 'delta,wye'}.get(kind, 'wye,wye'), total * (len(phases) / 3 if len(phases) > 1 else 1)
	return (f'new object=transformer.{name} phases={len(phases)} windings=2 buses=[{fromBus}{_dssNodes(phases)},{toBus}{_dssNodes(phases)}] '
		f'conns=[{conns}] kvs=[{primary:.9g},{secondary:.9g}] kvas=[{kva:.9g},{kva:.9g}] %rs=[{50 * z.real:.9g},{50 * z.real:.9g}] '
		f'xhl={100 * z.imag:.9g}{core}')

def _regulator(config, ob, name, fromBus, toBus, phases, volts, names, automatic=False):
	''' A single-phase OpenDSS transformer for each regulated phase or phase pair, held at GridLAB-D's tap ratio:
	1 + step * tap for type A and 1 / (1 - step * tap) for type B. OPEN_DELTA_ABBC regulates A-B and B-C. An automatic
	regulator's tap goes on the winding that gives each tap position GridLAB-D's ratio, with GridLAB-D's tap range. '''
	kind = _REGULATOR_TYPES.get(config['connect_type'], config['connect_type'])
	pairs = {'WYE_WYE': [(p, p) for p in phases], 'OPEN_DELTA_ABBC': [('A', 'AB'), ('B', 'BC')]}
	if kind not in pairs:
		raise ValueError(f"Regulator {ob['name']} has connect_type {kind}, which is not supported.")
	step, out = _num(config, 'regulation') / _num(config, 'raise_taps'), {}
	typeA = config.get('Type', 'B').upper() in ('A', '1')
	raised, lowered = _num(config, 'raise_taps'), _num(config, 'lower_taps')
	for tapPhase, wired in pairs[kind]:
		tap = _num(ob, 'tap_' + tapPhase, default=_num(config, 'tap_pos_' + tapPhase))
		ratio = 1 + step * tap if typeA else 1 / (1 - step * tap)
		kv = volts * (3 ** 0.5 if len(wired) > 1 else 1) / 1000
		percentR = 100 * _SWITCH_OHMS / 2 / (kv ** 2 / 10) # Half of GridLAB-D's 1e-4 ohm in each winding, on a 10 MVA base.
		taps = f'taps=[1,{ratio:.9g}]'
		if automatic:
			# GridLAB-D (regulator.cpp) sets the ratio to 1 + step * tap for type A and 1 / (1 - step * tap) for type B,
			# taps -lower_taps to +raise_taps. An OpenDSS tap on winding 2 (output over input = tap) gives type A; one on
			# winding 1 (output over input = 1 / tap) gives type B, with the tap falling as GridLAB-D's tap rises.
			if typeA:
				taps += f' wdg=2 maxtap={1 + raised * step:.9g} mintap={1 - lowered * step:.9g} numtaps={raised + lowered:.9g}'
			else:
				taps = (f'taps=[{1 - step * tap:.9g},1] wdg=1 maxtap={1 + lowered * step:.9g} mintap={1 - raised * step:.9g} '
					f'numtaps={raised + lowered:.9g}')
		element = 'transformer.' + _dssName(f'{name}_{tapPhase}', names)
		out[element] = (f'new object={element} phases=1 windings=2 '
			f'buses=[{fromBus}{_dssNodes(wired)},{toBus}{_dssNodes(wired)}] kvs=[{kv:.9g},{kv:.9g}] kvas=[10000,10000] '
			f'%rs=[{percentR:.9g},{percentR:.9g}] xhl=0.0001 {taps}')
	return out

def _regulatorControl(config):
	return config.get('Control', 'MANUAL').upper()

def _regControls(config, ob, windings, busOf, names):
	''' One OpenDSS RegControl per phase of a WYE_WYE regulator in automatic control. GridLAB-D (regulator.cpp,
	regulator_configuration.cpp) moves a phase's tap when the monitored voltage leaves band_center +/- band_width / 2;
	OpenDSS (RegControl.pas) when the control voltage is more than band / 2 from vreg, so vreg is band_center and band
	is band_width. The monitored voltage, line to neutral: OUTPUT_VOLTAGE reads the regulator's output in volts, as
	RegControl reads winding 2 with ptratio 1; REMOTE_NODE reads sense_node, as RegControl's bus (node = phase) with
	ptratio 1; LINE_DROP_COMP takes V / power_transducer_ratio - I / current_transducer_ratio * (R + jX) with
	compensator_r_setting_X and compensator_x_setting_X in volts, which is RegControl's V / ptratio + (R + jX) * I / ctprim
	with I into winding 2, so ptratio, ctprim, R and X take those four values. GridLAB-D leaves the compensation out when
	current_transducer_ratio is 0, so R and X are then left out too, and a power_transducer_ratio of 0 raises ValueError.
	GridLAB-D waits dwell_time and then time_delay before a phase's first tap change, and both its timers must expire
	between later ones; RegControl's delay takes the sum and tapdelay the longer of the two. GridLAB-D's automatic control
	works only for WYE_WYE, so other connections, BANK control_level and reverse_flow_control other than LOCK_NONE raise
	ValueError. '''
	control, regulator = _regulatorControl(config), ob['name']
	if control not in ('OUTPUT_VOLTAGE', 'REMOTE_NODE', 'LINE_DROP_COMP'):
		raise ValueError(f'Regulator {regulator} has Control {control}, which has no OpenDSS RegControl mapping.')
	if _REGULATOR_TYPES.get(config['connect_type'], config['connect_type']) != 'WYE_WYE':
		raise ValueError(f'Regulator {regulator} is not WYE_WYE, and GridLAB-D controls only WYE_WYE regulators.')
	if config.get('control_level', 'INDIVIDUAL').upper() != 'INDIVIDUAL':
		raise ValueError(f'Regulator {regulator} has BANK control_level, which has no RegControl mapping here.')
	if config.get('reverse_flow_control', 'LOCK_NONE').upper() != 'LOCK_NONE':
		raise ValueError(f'Regulator {regulator} has a reverse_flow_control, which has no RegControl mapping here.')
	if control == 'REMOTE_NODE' and ob.get('sense_node') not in busOf:
		raise ValueError(f'Regulator {regulator} has REMOTE_NODE control and no sense_node the feeder defines.')
	ptRatio, ctRatio = _num(config, 'power_transducer_ratio'), _num(config, 'current_transducer_ratio')
	if control == 'LINE_DROP_COMP' and ptRatio <= 0:
		raise ValueError(f'Regulator {regulator} has LINE_DROP_COMP control and no power_transducer_ratio.')
	tapWinding = 2 if config.get('Type', 'B').upper() in ('A', '1') else 1
	dwell, delay = _num(config, 'dwell_time', 's'), _num(config, 'time_delay', 's')
	out = []
	for element, phase in zip(windings, _phases(ob)): # A WYE_WYE regulator has one winding per phase, in phase order.
		compensator = f' ctprim={ctRatio:.9g} r={_num(config, "compensator_r_setting_" + phase):.9g} ' \
			f'x={_num(config, "compensator_x_setting_" + phase):.9g}' if ctRatio else ''
		sense = {'REMOTE_NODE': f' bus={busOf.get(ob.get("sense_node"))}{_dssNodes(phase)} ptratio=1',
			'OUTPUT_VOLTAGE': ' ptratio=1',
			'LINE_DROP_COMP': f' ptratio={ptRatio:.9g}{compensator}'}[control]
		out.append(f'new object=regcontrol.{_dssName(f"{regulator}_{phase}_control", names)} transformer={element.split(".", 1)[1]} '
			f'winding=2 tapwinding={tapWinding} vreg={_num(config, "band_center", "V"):.9g} band={_num(config, "band_width", "V"):.9g}'
			f'{sense} delay={dwell + delay:.9g} tapdelay={max(dwell, delay):.9g}')
	return out

def _capacitors(ob, root, bus, names, controlLines=None):
	''' One single-phase capacitor per closed phase, with GridLAB-D's admittance Q / cap_nominal_voltage^2. Like any
	child node, a capacitor takes its parent's nominal_voltage in GridLAB-D. Given a list controlLines, a capacitor in
	VOLT control also gets its open phases, switched off, and _capControls adds its CapControls to the list. '''
	connected = ob.get('phases_connected', ob.get('phases', '')).upper()
	kv = (_num(ob, 'cap_nominal_voltage', 'V') or _num(root, 'nominal_voltage', 'V') or _num(ob, 'nominal_voltage', 'V')) / 1000
	closed = {p: ob.get('switch' + p, 'OPEN').upper() == 'CLOSED' for p in 'ABC'}
	if ob.get('control_level', '').upper() == 'BANK': # A bank switches together: closed if any phase in pt_phase is closed.
		closed = dict.fromkeys('ABC', any(closed[p] for p in ob.get('pt_phase', '').upper() if p in closed))
	automatic = controlLines is not None and ob.get('control', 'MANUAL').upper() != 'MANUAL'
	out, elements = [], {}
	for p, pair in zip('ABC', ('AB', 'BC', 'CA')):
		kvar = _num(ob, 'capacitor_' + p, 'VAr') / 1000
		if p in connected and (closed[p] or automatic) and kvar:
			wired = pair if 'D' in connected else p
			elements[p] = _dssName(ob["name"] + "_" + wired, names)
			out.append(f'new object=capacitor.{elements[p]} phases=1 bus1={bus}{_dssNodes(wired)} '
				f'kv={kv:.9g} kvar={kvar:.9g}' + ('' if closed[p] else ' states=[0]'))
	if automatic:
		controlLines += _capControls(ob, elements, connected, names)
	return out

def _capControls(ob, elements, connected, names):
	''' OpenDSS CapControls for a capacitor in VOLT control. GridLAB-D (capacitor.cpp) closes a phase in pt_phase when
	its parent node's line-to-neutral voltage is at or below voltage_set_low and opens it at or above voltage_set_high
	(GridLAB-D 6 instead uses voltage_deadband_center -/+ voltage_deadband / 2 when both are positive; GridLAB-D 4.0 has
	neither property); OpenDSS (CapControl.pas, type voltage) closes below ON and opens above
	OFF, reading the monitored element's terminal voltage on PTPhase over PTRatio. So each switched phase's capacitor is
	both monitored and controlled, with ON and OFF the two set points and PTRatio 1. A BANK capacitor switches all its
	phases on its one pt_phase. GridLAB-D waits dwell_time and time_delay before switching, which become Delay and
	DelayOFF; it has no dead time after opening in VOLT control, so DeadTime is 0. VAR, VARVOLT and CURRENT control,
	remote_sense, delta connections and a BANK on more than one pt_phase raise ValueError. '''
	name, control = ob['name'], ob.get('control', 'MANUAL').upper()
	sensed = ''.join(p for p in 'ABC' if p in ob.get('pt_phase', '').upper())
	if control != 'VOLT':
		raise ValueError(f'Capacitor {name} has control {control}; only VOLT has an OpenDSS CapControl mapping here.')
	if ob.get('remote_sense') or 'D' in connected or 'D' in ob.get('pt_phase', '').upper():
		raise ValueError(f'Capacitor {name} senses a remote or line-to-line voltage, which has no CapControl mapping here.')
	bank = ob.get('control_level', 'INDIVIDUAL').upper() == 'BANK'
	if bank and (len(sensed) != 1 or sensed not in elements):
		raise ValueError(f'Capacitor {name} is a BANK, which maps to a CapControl only when it senses one of its own phases.')
	center, deadband = _num(ob, 'voltage_deadband_center', 'V'), _num(ob, 'voltage_deadband', 'V')
	low, high = (center - deadband / 2, center + deadband / 2) if center > 0 and deadband > 0 else \
		(_num(ob, 'voltage_set_low', 'V'), _num(ob, 'voltage_set_high', 'V'))
	delay = _num(ob, 'dwell_time', 's') + _num(ob, 'time_delay', 's')
	return [f'new object=capcontrol.{_dssName(element + "_control", names)} element=capacitor.{elements[sensed if bank else p]} terminal=1 '
		f'capacitor={element} type=voltage on={low:.9g} off={high:.9g} ptratio=1 ptphase=1 delay={delay:.9g} delayoff={delay:.9g} deadtime=0'
		for p, element in elements.items() if bank or p in sensed]

def _currentPhasors(ob):
	"""Take explicit currents out of a private load copy. ZIP fractions stay with the ZIP load."""
	phases = _phases(ob)
	for phase, pair in zip('ABC', ('AB', 'BC', 'CA')):
		if phase not in phases:
			continue
		wired = pair if 'D' in ob.get('phases', '').upper() else phase
		for suffix, terminal in ((phase, wired), (phase + 'N', phase), (pair, pair)):
			prop = 'constant_current_' + suffix
			if prop in ob and not _num(ob, 'base_power_' + suffix) and all(p in phases for p in terminal):
				current = _cplx(ob, prop)
				del ob[prop]
				if current:
					yield terminal, current


def _loads(ob, root, volts, swingAngle):
	''' (label, terminal, OpenDSS model, VA at the terminal's base voltage, base kV) for each load part on a node.
	Terminals are phases, line-to-line pairs for delta loads, or triplex legs 1, 2 and 12. Constant power is model 1,
	constant impedance model 2 and constant current magnitude model 5. Impedance and current parts scale from
	GridLAB-D's nominal_voltage, which a child node takes from its parent, to the base the bus actually has. '''
	upper = ob.get('phases', '').upper()
	nominal = _num(root, 'nominal_voltage', 'V') or _num(ob, 'nominal_voltage', 'V') or volts
	pre = 'constant_' if ob['object'] in ('load', 'triplex_load') else '' # Load classes write constant_power_A; nodes write power_A.
	props = (pre + 'power_', pre + 'current_', pre + 'impedance_', 'shunt_')
	if 'S' in upper:
		terms = [(leg, leg, volts * len(leg), nominal * len(leg), _ANGLES[(_phases(ob) or 'A')[0]]) for leg in ('1', '2', '12')]
	else:
		delta = dict(zip('ABC', ('AB', 'BC', 'CA')))
		phases = _phases(ob)
		wiring = {p: delta[p] if 'D' in upper else p for p in phases}
		if ob['object'] == 'load':
			# Explicit wye and delta loads are additional to the phase
			# loads, even when a ZIP base replaces the latter.
			wiring.update({p + 'N': p for p in phases})
			wiring.update({pair: pair for pair in delta.values() if all(p in phases for p in pair)})
		terms = [(suffix, terminal, volts * (math.sqrt(3) if len(terminal) == 2 else 1), nominal, _ANGLES[terminal])
			for suffix, terminal in wiring.items()]
	out = []
	for suffix, terminal, base, nominalVolts, angle in terms:
		parts = defaultdict(complex)
		power, current, impedance, shunt = (_cplx(ob, prop + suffix) for prop in props)
		parts[1] += power
		parts[5] += base * current.conjugate() * cmath.rect(1, math.radians(angle + swingAngle)) # Equivalent power at nominal angle.
		parts[2] += (base ** 2 / impedance.conjugate() if impedance else 0) + base ** 2 * shunt.conjugate()
		total = _num(ob, 'base_power_' + suffix)
		if total:
			parts.clear() # GridLAB-D's ZIP form replaces the phase's constant power, current and impedance.
			# GridLAB-D's ZIP split: the power fraction takes what current and impedance leave, each part at its own pf.
			fractions = {kind: _num(ob, f'{kind}_fraction_{suffix}') for kind in ('current', 'impedance')}
			fractions['power'] = 1 - fractions['current'] - fractions['impedance']
			for kind, model, scale in (('power', 1, 1), ('current', 5, base / nominalVolts), ('impedance', 2, (base / nominalVolts) ** 2)):
				pf = _num(ob, f'{kind}_pf_{suffix}', default=1.0)
				real = total * fractions[kind] * abs(pf)
				reactive = math.copysign(real * math.sqrt(1 / pf ** 2 - 1), pf) if pf else total * fractions[kind]
				parts[model] += scale * complex(real, reactive)
		used = {model: value for model, value in parts.items() if value}
		out += [(terminal + {1: 'p', 2: 'z', 5: 'i'}[model] * (len(used) > 1), terminal, model, value, base / 1000)
			for model, value in used.items()]
	return out

def _tests():
	''' Check line matrices against Kersting's published IEEE 13 configurations 601 and 606, then convert two public
	feeders and a small inline one and compare OpenDSS voltages with GridLAB-D 4.0's at the same moment. Last, check
	the switch states and bus coordinates of a feeder with an open and a banked switch. '''
	import os, tempfile, io, contextlib, omf
	import opendssdirect as dss
	from omf.solvers import opendss
	from omf.solvers.opendss import dssConvert
	obs = {'acsr556': {'geometric_mean_radius': '0.0313', 'resistance': '0.1859'},
		'acsr4/0': {'geometric_mean_radius': '0.00814', 'resistance': '0.592'},
		'aa250': {'outer_diameter': '1.29', 'conductor_gmr': '0.0171', 'conductor_diameter': '0.567', 'conductor_resistance': '0.41',
			'neutral_gmr': '0.00208', 'neutral_resistance': '14.872', 'neutral_diameter': '0.0641', 'neutral_strands': '13'},
		'ls500': {'distance_AB': '2.5', 'distance_AC': '4.5', 'distance_BC': '7.0', 'distance_AN': '4.272', 'distance_BN': '5.6569',
			'distance_CN': '5.0'},
		'ls515': {'distance_AB': '0.5', 'distance_BC': '0.5', 'distance_AC': '1.0'}}
	lc601 = {'name': '601', 'conductor_A': 'acsr556', 'conductor_B': 'acsr556', 'conductor_C': 'acsr556', 'conductor_N': 'acsr4/0',
		'spacing': 'ls500'}
	lc606 = {'name': '606', 'conductor_A': 'aa250', 'conductor_B': 'aa250', 'conductor_C': 'aa250', 'spacing': 'ls515'}
	published = {'601': [[0.3465+1.0179j, 0.1560+0.5017j, 0.1580+0.4236j], [0.1560+0.5017j, 0.3375+1.0478j, 0.1535+0.3849j],
		[0.1580+0.4236j, 0.1535+0.3849j, 0.3414+1.0348j]], '606': [[0.7982+0.4463j, 0.3192+0.0328j, 0.2849-0.0143j],
		[0.3192+0.0328j, 0.7891+0.4041j, 0.3192+0.0328j], [0.2849-0.0143j, 0.3192+0.0328j, 0.7982+0.4463j]]}
	for config, kind, wires in ((lc601, 'overhead_line', 'ABCN'), (lc606, 'underground_line', 'ABC')):
		z, _ = _lineMatrices(obs, kind, config, wires, False)
		assert np.abs(z - published[config['name']]).max() < 1e-4, (config['name'], z)
	# A DELTA_GWYE and a center-tap transformer off one swing bus. The load's ZIP base_power_B replaces its constant_power_B,
	# and its player is missing from values, so it counts as 1.0.
	small = {'1': {'object': 'node', 'name': 'n1', 'phases': 'ABCN', 'bustype': 'SWING', 'nominal_voltage': '7200'},
		'2': {'object': 'transformer_configuration', 'name': 'dy', 'connect_type': 'DELTA_GWYE', 'power_rating': '3000',
			'primary_voltage': '12470', 'secondary_voltage': '4160', 'impedance': '0.01+0.06j'},
		'3': {'object': 'transformer', 'name': 't1', 'from': 'n1', 'to': 'n3', 'phases': 'ABCN', 'configuration': 'dy'},
		'4': {'object': 'node', 'name': 'n3', 'phases': 'ABCN', 'nominal_voltage': '2401.8'},
		'5': {'object': 'load', 'name': 'ld', 'parent': 'n3', 'phases': 'ABCN', 'constant_power_A': '500000+200000j',
			'constant_power_B': '300000+100000j', 'base_power_B': 'loadScale.value*400000', 'power_fraction_B': '0.5',
			'impedance_fraction_B': '0.5', 'power_pf_B': '0.9', 'impedance_pf_B': '0.95', 'constant_impedance_C': '20+5j'},
		'6': {'object': 'transformer_configuration', 'name': 'ct', 'connect_type': 'SINGLE_PHASE_CENTER_TAPPED', 'powerA_rating': '50',
			'primary_voltage': '7200', 'secondary_voltage': '120', 'impedance': '0.006+0.0136j'},
		'7': {'object': 'transformer', 'name': 't2', 'from': 'n1', 'to': 'tm', 'phases': 'AS', 'configuration': 'ct'},
		'8': {'object': 'triplex_meter', 'name': 'tm', 'phases': 'AS', 'nominal_voltage': '120'},
		'9': {'object': 'triplex_load', 'name': 'tl', 'parent': 'tm', 'phases': 'AS', 'constant_power_1': '4000+1500j',
			'constant_impedance_2': '6+2j', 'constant_power_12': '6000+2000j'}}
	public = lambda fileName: feeder.load(os.path.join(omf.omfDir, 'static', 'publicFeeders', fileName))['tree']
	# GridLAB-D 4.0 voltages. ieee37fixed has an open-delta regulator and a delta-delta transformer; Olin Barre LatLon is
	# a co-op feeder with center-tapped secondaries.
	cases = {'ieee37fixed': (public('ieee37fixed.omd'), {('ob711', 1): 2744.8993, ('ob840', 3): 2737.4297, ('ob775', 1): 278.45567}),
		'Olin Barre LatLon': (public('Olin Barre LatLon.omd'), {('BURLINGTON', 2): 7200.0, ('62462057863_C', 1): 118.73327}),
		'small': (small, {('n3', 1): 2359.385, ('n3', 2): 2370.9161, ('n3', 3): 2385.4472, ('tm', 1): 119.6676, ('tm', 2): 119.7046})}
	here = os.getcwd()
	for label, (tree, expected) in cases.items():
		with tempfile.TemporaryDirectory() as tempDir, warnings.catch_warnings(record=True) as caught:
			warnings.simplefilter('always')
			busMap = gldTreeToDss(tree, os.path.join(tempDir, 'converted.dss'))
			opendss.runDSS(os.path.join(tempDir, 'converted.dss'))
			os.chdir(here) # runDSS moves the working directory to the circuit's folder.
			volts = dict(zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusVMag()))
		for (node, phase), gld in expected.items():
			got = volts[f'{busMap[node]}.{phase}'.lower()]
			assert abs(got / gld - 1) < 1e-4, (label, node, phase, got, gld)
		assert label != 'small' or any('loadScale.value' in str(w.message) for w in caught), caught
	# A .glm through dssConvert.gld_to_dss. IEEE 13's Load671 is constant current, which OpenDSS holds in magnitude and
	# GridLAB-D as a fixed phasor, so its phase C is 0.29% under GridLAB-D's 2166.943 V.
	with tempfile.TemporaryDirectory() as tempDir, warnings.catch_warnings():
		warnings.simplefilter('ignore')
		busMap = dssConvert.gld_to_dss(os.path.join(omf.omfDir, 'static', 'examples', 'feeders', 'ieee-13-loaded.glm'), os.path.join(tempDir, 'c.dss'))
		opendss.runDSS(os.path.join(tempDir, 'c.dss'))
		os.chdir(here)
		assert dss.Solution.Converged()
		volts = dict(zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusVMag()))
		assert abs(volts[busMap['Load671'].lower() + '.3'] / 2166.943 - 1) < 0.005, volts[busMap['Load671'].lower() + '.3']
	# A configuration that names a conductor the feeder lacks fails with its name, before OpenDSS sees a zero matrix.
	broken = dict(small, **{'10': {'object': 'line_configuration', 'name': 'lc', 'conductor_A': 'nowhere'},
		'11': {'object': 'overhead_line', 'name': 'l1', 'from': 'n1', 'to': 'n3', 'phases': 'AN', 'length': '100', 'configuration': 'lc'}})
	with warnings.catch_warnings():
		warnings.simplefilter('ignore')
		try:
			gldTreeToDss(broken, os.devnull)
			raise AssertionError('A configuration naming an undefined conductor converted.')
		except ValueError as error:
			assert 'nowhere' in str(error), error
	# Behind an open switch, a bus that a load names keeps its coordinates, and one that nothing names gets no setbusxy, which
	# OpenDSS would reject. A BANKED switch with one of its three phases open closes all three, as in GridLAB-D 4.0.
	located = {'1': {'object': 'node', 'name': 'n1', 'phases': 'ABCN', 'bustype': 'SWING', 'nominal_voltage': '7200', 'latitude': '1', 'longitude': '1'},
		'2': {'object': 'switch', 'name': 's1', 'from': 'n1', 'to': 'n2', 'phases': 'ABCN', 'status': 'OPEN'},
		'3': {'object': 'node', 'name': 'n2', 'phases': 'ABCN', 'nominal_voltage': '7200', 'latitude': '2', 'longitude': '2'},
		'4': {'object': 'switch', 'name': 's2', 'from': 'n1', 'to': 'n3', 'phases': 'ABCN', 'phase_A_state': 'OPEN'},
		'5': {'object': 'node', 'name': 'n3', 'phases': 'ABCN', 'nominal_voltage': '7200', 'latitude': '3', 'longitude': '3'}}
	for loaded in (False, True):
		tree = dict(located, **{'6': {'object': 'load', 'name': 'ld', 'parent': 'n2', 'phases': 'ABCN', 'constant_power_A': '1000'}} if loaded else {})
		with tempfile.TemporaryDirectory() as tempDir, contextlib.redirect_stdout(io.StringIO()) as log:
			busMap = gldTreeToDss(tree, os.path.join(tempDir, 'located.dss'))
			opendss.runDSS(os.path.join(tempDir, 'located.dss')) # Prints each error OpenDSS reports.
			os.chdir(here)
		assert 'Error' not in log.getvalue(), log.getvalue()
		assert (busMap['n2'].lower() in dss.Circuit.AllBusNames()) == loaded, dss.Circuit.AllBusNames()
		for bus in dss.Circuit.AllBusNames():
			dss.Circuit.SetActiveBus(bus)
			assert dss.Bus.Coorddefined(), bus
		assert dict(zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusVMag())).get(busMap['n3'].lower() + '.1', 0) > 7000, 'The banked switch left phase A open.'
	# The solar VA_Out that GridLAB-D 4.0 recorded at three shading factors for a 2500 sf panel with no climate object, through a PWM inverter,
	# which is 0.9 efficient.
	solar = {'name': 'pv', 'area': '2500 sf', 'efficiency': '0.2', 'panel_type': 'SINGLE_CRYSTAL_SILICON'}
	for shading, recorded in ((0, 43639.5), (0.03, 44878.3), (1, 84602.3)):
		power = solarPower(dict(solar, shading_factor=shading), {'inverter_type': 'PWM', 'power_factor': '1.0'})
		assert abs(power - 0.9 * recorded) < 0.1, (shading, power)
	print('gldTreeToDss tests passed.')

if __name__ == '__main__':
	_tests()
