'''
Solve a GridLAB-D feeder (an OMD tree) as an OpenDSS time series, the OpenDSS engine of the solarEngineering model.

gldToDss.gldTreeToDss converts the circuit. Players become OpenDSS loadshapes on the loads they drive, or step the swing bus voltage.
Solar objects follow the feeder's TMY2 climate file through GridLAB-D 4.0's solar and inverter equations (gldToDss.solarPower), and
their generators get the resulting loadshape. Each step is one yearly-mode OpenDSS solution. Houses, their end uses, wind turbines,
schedules and other objects that change by their own rules have no equivalent here, so a feeder with them is refused rather than
solved without them. Regulator taps and capacitor switches stay where the converter puts them; the results read them back from
OpenDSS at every step.
'''
import bisect, cmath, datetime, math, os, re, tempfile, warnings
from collections import defaultdict
from pathlib import Path
import opendssdirect as dss
from omf.solvers.opendss import gldToDss

_SECONDS = {'': 1, 's': 1, 'm': 60, 'h': 3600, 'd': 86400}
# Offsets from UTC, in hours, of the abbreviations a player timestamp can end with.
_ABBREVIATIONS = {'UTC': 0, 'GMT': 0, 'Z': 0, 'AST': -4, 'ADT': -3, 'EST': -5, 'EDT': -4, 'CST': -6, 'CDT': -5, 'MST': -7, 'MDT': -6,
	'PST': -8, 'PDT': -7, 'AKST': -9, 'AKDT': -8, 'HST': -10}
_LOAD_NODES = {'node', 'meter', 'load', 'triplex_node', 'triplex_meter', 'triplex_load'}
_LOSS_LINKS = {'overhead_line', 'underground_line', 'triplex_line', 'transformer'} # The classes solarEngineering's GridLAB-D collectors sum.
_MAP_SECONDS = 3600 # solarEngineering's GridLAB-D map recorders sample hourly.


class Clock:
	''' A GridLAB-D clock timezone written as standard abbreviation, hours west of UTC and an optional daylight abbreviation, such as
	PST+8PDT or GMT0. Daylight time follows the US rules GridLAB-D 4.0's tzinfo.txt gives such zones: from the second Sunday in March to
	the first Sunday in November from 2007, and from the first Sunday in April to the last Sunday in October before. '''

	def __init__(self, spec):
		match = re.fullmatch(r'([A-Za-z]{3,5})([+-]?\d{1,2})([A-Za-z]{3,5})?', str(spec or 'GMT0').strip('\'" '))
		if not match:
			raise ValueError(f'The OpenDSS engine reads clock timezones such as PST+8PDT, not {spec}.')
		self.standard, west, self.daylight = match.groups()
		self.offset = -datetime.timedelta(hours=int(west))

	def _daylightUtc(self, year):
		''' The UTC instants when daylight time starts and ends in year. '''
		def sunday(month, nth):
			days = [datetime.datetime(year, month, d) for d in range(1, 32) if d <= 28 or (datetime.date(year, month, 1)
				+ datetime.timedelta(days=d - 1)).month == month]
			return [d for d in days if d.weekday() == 6][nth]
		start, end = (sunday(3, 1), sunday(11, 0)) if year >= 2007 else (sunday(4, 0), sunday(10, -1))
		hour = datetime.timedelta(hours=2)
		return start + hour - self.offset, end + hour - self.offset - datetime.timedelta(hours=1)

	def isDaylight(self, utc):
		if not self.daylight:
			return False
		start, end = self._daylightUtc(utc.year)
		return start <= utc < end

	def toLocal(self, utc):
		''' (wall clock time, timezone abbreviation) at the naive UTC time utc. '''
		daylight = self.isDaylight(utc)
		return utc + self.offset + datetime.timedelta(hours=daylight), self.daylight if daylight else self.standard

	def toUtc(self, local):
		''' The naive UTC time of the wall clock time local. '''
		utc = local - self.offset
		return utc - datetime.timedelta(hours=1) if self.isDaylight(utc - datetime.timedelta(hours=1)) else utc


def readTmy2(text):
	''' The hourly records of a TMY2 file, in file order, in GridLAB-D 4.0's units: direct normal, diffuse horizontal and global horizontal
	sun in W/sf, temperature in F, wind speed in mph, and precipitable water (which GridLAB-D reports as rainfall) and snow depth in inches. '''
	# Field columns from NREL's User's Manual for TMY2s (NREL/SP-463-7668, 1995), its table of TMY2 data elements: global horizontal 18-21,
	# direct normal 24-27 and diffuse horizontal 30-33 in Wh/m2, dry bulb 68-71 in 0.1 C, wind speed 96-98 in 0.1 m/s, precipitable water
	# 124-126 in mm and snow depth 134-136 in cm. GridLAB-D 4.0's units (10.7639 W/m2 per W/sf, 0.44704 m/s per mph) were checked against
	# its climate recorder in tests.test_solar_engineering_engines.
	records = []
	for number, line in enumerate(text.splitlines()[1:], 2):
		if not line.strip():
			continue
		try:
			records.append({'direct': int(line[23:27]) / 10.7639, 'diffuse': int(line[29:33]) / 10.7639, 'global': int(line[17:21]) / 10.7639,
				'temperature': int(line[67:71]) / 10 * 1.8 + 32, 'wind': int(line[95:98]) / 10 / 0.44704,
				'rainfall': int(line[123:126]) / 25.4, 'snow': int(line[133:136]) / 2.54})
		except ValueError:
			raise ValueError(f'Line {number} of the TMY2 climate file is not a TMY2 record.') from None
	if len(records) != 8760:
		raise ValueError(f'The TMY2 climate file has {len(records)} hourly records, not 8760.')
	return records


def weatherAt(records, local, interpolate='NONE'):
	''' The climate reading at wall clock time local, as GridLAB-D 4.0's climate object gives it: at hour H it takes the record for the hour
	ending at H+1 on the same month and day, whatever the year and the file's own timezone, and 29 February takes 1 March's records.
	LINEAR interpolates between the records for H and H+1, and QUADRATIC through those for H, H+1 and H+2. An interpolated sun reading
	stops at zero, as GridLAB-D's does around sunrise and sunset. '''
	mode = str(interpolate or 'NONE').strip('\'" ').upper()
	if mode not in ('NONE', 'LINEAR', 'QUADRATIC'):
		raise ValueError(f'The OpenDSS engine reads climate interpolation NONE, LINEAR or QUADRATIC, not {interpolate}.')
	month, day = (3, 1) if (local.month, local.day) == (2, 29) else (local.month, local.day)
	hour = (datetime.date(2001, month, day).timetuple().tm_yday - 1) * 24 + local.hour
	t = (local.minute * 60 + local.second) / 3600
	points = [records[(hour + i) % len(records)] for i in range(3)]
	if mode == 'NONE' or not t:
		weights = (1, 0, 0)
	elif mode == 'LINEAR':
		weights = (1 - t, t, 0)
	else:
		weights = ((t - 1) * (t - 2) / 2, t * (2 - t), t * (t - 1) / 2)
	reading = {key: sum(w * p[key] for w, p in zip(weights, points)) for key in points[0]}
	for key in ('direct', 'diffuse', 'global'):
		reading[key] = max(reading[key], 0.0)
	return reading


def readPlayer(text, clock):
	''' ([naive UTC times], [values]) from a GridLAB-D player file. Timestamps are absolute, in the clock's timezone or with a timezone
	abbreviation, or +N[s|m|h|d] after the previous line. '''
	times, values = [], []
	for number, line in enumerate(text.splitlines(), 1):
		line = line.split('#')[0].strip()
		if not line:
			continue
		stamp, _, value = (part.strip() for part in line.partition(','))
		relative = re.fullmatch(r'\+(\d+(?:\.\d+)?)\s*([smhd]?)', stamp)
		absolute = re.fullmatch(r'(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d)(?:\.\d+)?\s*([A-Za-z]+)?', stamp)
		if relative and times:
			when = times[-1] + datetime.timedelta(seconds=float(relative.group(1)) * _SECONDS[relative.group(2)])
		elif absolute:
			local = datetime.datetime.fromisoformat(absolute.group(1).replace('T', ' '))
			zone = (absolute.group(2) or '').upper()
			if zone and zone not in _ABBREVIATIONS:
				raise ValueError(f'Line {number} of a player has timezone {zone}, which the OpenDSS engine does not read.')
			when = local - datetime.timedelta(hours=_ABBREVIATIONS[zone]) if zone else clock.toUtc(local)
		else:
			raise ValueError(f'Line {number} of a player has no timestamp the OpenDSS engine reads.')
		if times and when < times[-1]:
			raise ValueError(f'Line {number} of a player goes back in time.')
		reading = gldToDss._cplx({'value': value, 'name': 'player'}, 'value')
		times.append(when)
		values.append(reading.real if not reading.imag else reading)
	return times, values


def _playerAt(player, utc):
	''' The value a player holds at utc: its last value at or before then, or None before its first. '''
	times, values = player
	index = bisect.bisect_right(times, utc)
	return values[index - 1] if index else None


def _attachment(name, attachments, workDir):
	''' The text of a file the feeder names: an attachment, or else a plain file name in workDir, as GridLAB-D would find it. '''
	name = str(name).strip('\'" ')
	if name in attachments:
		return attachments[name]
	if workDir and name and os.path.basename(name) == name and name not in ('.', '..') and Path(workDir, name).is_file():
		return Path(workDir, name).read_text()
	raise ValueError(f'The feeder needs the file {name}, which is not attached.')


def _players(objects, attachments, workDir, clock):
	''' [(kind, values key, player, parent)]: kind 'swing' for a SWING node voltage, else 'load', with the gldTreeToDss values key. '''
	swings = {name for name, ob in objects.items() if ob.get('bustype', '').upper().startswith('SWING')}
	players = []
	for name, ob in objects.items():
		if ob['object'] != 'player':
			continue
		prop, parent = ob.get('property', 'value'), ob.get('parent', '')
		if str(ob.get('loop', '0')).strip() not in ('0', ''):
			raise ValueError(f'The OpenDSS engine does not repeat player {name}. Set its loop to 0, or choose GridLAB-D.')
		player = readPlayer(_attachment(ob.get('file', ''), attachments, workDir), clock)
		if not parent:
			players.append(('load', f'{name}.{prop}', player, None))
		elif parent in swings and re.fullmatch(r'voltage_[ABC]', prop):
			players.append(('swing', f'{parent}.{prop}', player, parent))
		elif objects.get(parent, {}).get('object') in _LOAD_NODES:
			players.append(('load', f'{parent}.{prop}', player, parent))
		else:
			kind = objects.get(parent, {}).get('object', 'missing')
			raise ValueError(f'The OpenDSS engine cannot follow the player on {parent}.{prop} ({kind}). Choose GridLAB-D.')
	return players


def _convert(tree, path, values, links=None, injections=None):
	''' Convert tree to path, refusing a feeder whose conversion would leave out objects or take player or schedule values as 1. '''
	with warnings.catch_warnings(record=True) as caught:
		warnings.simplefilter('always')
		buses = gldToDss.gldTreeToDss(tree, path, values, linkElements=links, injectionElements=injections)
	for warning in caught:
		if not issubclass(warning.category, UserWarning):
			continue
		text = str(warning.message)
		if text.startswith('Left out objects'):
			raise ValueError('The OpenDSS engine cannot follow these GridLAB-D objects over time: ' + text.partition(': ')[2]
				+ '. Replace them with loads driven by players, or choose GridLAB-D.')
		if text.startswith('Took these player and schedule values'):
			raise ValueError('The OpenDSS engine cannot evaluate these schedules or players in the feeder\'s loads: ' + text.partition(': ')[2]
				+ '. Drive the loads with players, or choose GridLAB-D.')
		raise ValueError('Converting the feeder to OpenDSS: ' + text)
	return buses


_INJECTION = re.compile(r'new object=(load|generator)\.(\S+) .*?\bkw=(\S+) kvar=(\S+) model=(\d+)')


def _injections(text):
	''' {element: (kW, kvar, model)} for the loads and generators in a converted circuit's text. '''
	found = {}
	for line in text.splitlines():
		match = _INJECTION.match(line)
		if match:
			kind, name, kw, kvar, model = match.groups()
			found[f'{kind}.{name}'.lower()] = (float(kw), float(kvar), int(model))
	return found


def _perUnit(series, reference):
	''' series as multiples of reference, or None when reference is zero and the series is not. '''
	if not reference:
		return None if any(series) else [0.0] * len(series)
	return [value / reference for value in series]


def _phasors(parts):
	return [complex(real, imag) for real, imag in zip(parts[::2], parts[1::2])]


def _balanced(volts):
	return all(''.join(v) == 'ABC' and all(abs(v[p] / v['A'] / cmath.rect(1, math.radians(gldToDss._ANGLES[p])) - 1) < 1e-6 for p in 'BC')
		for v in volts.values())


def run(tree, attachments, workDir, start, step, count, climateFile=None, probes=()):
	''' Solve tree in OpenDSS at count steps of step seconds from start, a naive wall clock time in the feeder clock's timezone, and
	return {'stamps': GridLAB-D style times with the timezone abbreviation, 'supply': complex VA into the feeder from its sources,
	'swingVolts': {SWING node: phase A volts}, 'nodeVolts': {name in probes: phase A volts}, 'losses': W in lines and transformers,
	'dg': W from generators, 'meters' and 'meterVolts': each triplex meter's voltage_12 magnitude over two, 'regulators' and
	'capacitors': {name: {'phases', 'A', 'B', 'C'}} with taps and closed (1) phases, 'climate': the climate readings when the feeder has a
	climate object, 'frames': hourly node voltages and line currents (from and to ends) for the voltage map, with 'classes', the GridLAB-D
	class of each node they give, 'buses', 'controls': the number of OpenDSS
	regulator and capacitor controls, 'notes'}, each series with a value per step. Attachments and workDir supply the player and climate
	files the feeder names; climateFile, when given, is the climate file's text. '''
	with warnings.catch_warnings():
		warnings.simplefilter('ignore')
		objects = gldToDss._prepare(tree, {})
	clock = Clock(next((ob.get('timezone') for ob in tree.values() if isinstance(ob, dict) and 'clock' in ob), 'GMT0'))
	startUtc = clock.toUtc(start)
	instants = [startUtc + datetime.timedelta(seconds=step * k) for k in range(count)]
	wallClock = [clock.toLocal(utc) for utc in instants]
	stamps = [f'{local:%Y-%m-%d %H:%M:%S} {zone}' for local, zone in wallClock]
	climates = [ob for ob in objects.values() if ob['object'] == 'climate']
	if len(climates) > 1:
		raise ValueError('The feeder has more than one climate object.')
	weather = []
	if climates:
		climate = climates[0]
		if climate.get('reader') or not str(climate.get('tmyfile', '')).lower().endswith('.tmy2'):
			raise ValueError('The OpenDSS engine reads a climate object\'s TMY2 file (a tmyfile ending in .tmy2). Choose GridLAB-D for other weather.')
		records = readTmy2(climateFile if climateFile is not None else _attachment(climate['tmyfile'], attachments, workDir))
		reflectivity = gldToDss._num(climate, 'ground_reflectivity', default=0.3) # GridLAB-D 4.0's default, as its climate recorder reports it.
		weather = [dict(weatherAt(records, local, climate.get('interpolate', 'NONE')), reflectivity=reflectivity) for local, _ in wallClock]
	# Each solar inverter's output: from the climate, or GridLAB-D's static weather without one.
	solar = {}
	for name, ob in objects.items():
		if ob['object'] != 'solar':
			continue
		inverter = objects.get(ob.get('parent', ''), {})
		if inverter.get('object') != 'inverter':
			raise ValueError(f'Solar {name} needs an inverter as its parent.')
		try:
			static = gldToDss.solarPower(ob, inverter)
		except ValueError:
			raise ValueError(f'The OpenDSS engine cannot follow solar {name}: it follows solar objects with the DEFAULT orientation and '
				'solar_power_model under an inverter other than FOUR_QUADRANT in CONSTANT_PF mode. Choose GridLAB-D.') from None
		if any(x.get('generator_status', 'ONLINE').upper() == 'OFFLINE' for x in (ob, inverter)):
			static, series = 0j, [0j] * count
		else:
			series = [gldToDss.solarPower(ob, inverter, w) for w in weather] if weather else [static] * count
		solar[inverter['name']] = (static, series)
	players = _players(objects, attachments, workDir, clock)
	playerValues = [{key: _playerAt(player, utc) for _, key, player, _ in players} for utc in instants]
	# A player that drives a property leaves it unchanged before its first value; one that loads read by name must have a value.
	named = [key for _, key, _, parent in players if parent is None]
	for stamp, values in zip(stamps, playerValues):
		missing = [key for key in named if values[key] is None]
		if missing:
			raise ValueError(f'The players {missing} have no value at {stamp}. Start the study within their data, or choose GridLAB-D.')
	swingKeys = sorted(key for kind, key, _, _ in players if kind == 'swing')
	loadKeys = sorted(key for kind, key, _, _ in players if kind == 'load')
	def swingVolts(values):
		''' {SWING node: {phase: complex volts}} with the players' values. '''
		volts = {}
		for name in {key.rsplit('.', 1)[0] for key in swingKeys}:
			ob = dict(objects[name], **{key.rsplit('.', 1)[1]: values[key] for key in swingKeys
				if key.startswith(name + '.') and values.get(key) is not None})
			volts[name] = gldToDss._swingVolts(ob)
		return volts
	# Reference values for the circuit: the first unbalanced swing voltages, so that each phase gets its own source if any step needs
	# it, each load player's largest value, so every load that ever draws power is in the circuit, and solar at its static output.
	referenceStep = next((k for k, values in enumerate(playerValues) if not _balanced(swingVolts(values))), 0) if swingKeys else 0
	reference = {key: playerValues[referenceStep][key] for key in swingKeys if playerValues[referenceStep][key] is not None}
	for key in loadKeys:
		values = [v[key] for v in playerValues if v[key] is not None]
		if values:
			reference[key] = max(values, key=abs) if any(values) else 1.0
	for name, (static, _) in solar.items():
		reference[name + '.VA_Out'] = static
	links, injections = {}, {}
	with tempfile.TemporaryDirectory() as tmp:
		path = Path(tmp, 'circuit.dss')
		buses = _convert(tree, str(path), reference, links, injections)
		circuitText = path.read_text()
		base = _injections(circuitText)
		loadElements = [e for e in base if e.startswith('load.')]
		cache, loads = {}, defaultdict(list)
		for values in playerValues:
			key = tuple((k, values[k]) for k in loadKeys if values[k] is not None)
			if key not in cache:
				if loadKeys:
					stepValues = {k: v for k, v in reference.items() if k not in loadKeys}
					stepValues.update(key)
					_convert(tree, str(Path(tmp, 'step.dss')), stepValues)
					cache[key] = _injections(Path(tmp, 'step.dss').read_text())
					extra = sorted({e for e in cache[key] if e.startswith('load.')} - set(loadElements))
					if extra:
						raise ValueError(f'The players add loads {extra[:3]} that are not in the circuit. Choose GridLAB-D.')
				else:
					cache[key] = base
			for element in loadElements:
				kw, kvar, model = cache[key].get(element, (0.0, 0.0, base[element][2]))
				if model != base[element][2]:
					raise ValueError(f'The players change the load model of {element}. Choose GridLAB-D.')
				loads[element].append((kw, kvar))
		engine = dss.NewContext()
		engine.Basic.AllowChangeDir(False)
		engine.Text.Commands(f'redirect "{path}"')
	shapes, commands = {}, []
	def shape(mult, qmult=None, actual=False):
		''' The name of a loadshape with these multipliers, defined once. '''
		key = (tuple(f'{m:.12g}' for m in mult), tuple(f'{q:.12g}' for q in qmult) if qmult is not None else None, actual)
		if key not in shapes:
			shapes[key] = f'omfshape{len(shapes) + 1}'
			text = f'new loadshape.{shapes[key]} npts={count} sinterval={step} mult=[{" ".join(key[0])}]'
			if qmult is not None:
				text += f' qmult=[{" ".join(key[1])}]'
			commands.append(text + (' useactual=yes' if actual else ''))
		return shapes[key]
	for element, series in loads.items():
		(kw0, kvar0, _), kws, kvars = base[element], [s[0] for s in series], [s[1] for s in series]
		if all(math.isclose(kw, kw0, rel_tol=1e-12, abs_tol=1e-12) and math.isclose(kvar, kvar0, rel_tol=1e-12, abs_tol=1e-12) for kw, kvar in series):
			continue
		mult, qmult = _perUnit(kws, kw0), _perUnit(kvars, kvar0)
		commands.append(f'{element}.yearly=' + (shape(kws, kvars, actual=True) if mult is None or qmult is None else shape(mult, qmult)))
	for inverter, (static, series) in solar.items():
		for element, _ in injections.get(inverter, []):
			if static.real and any(p != static for p in series):
				commands.append(f'{element.lower()}.yearly={shape([p.real / static.real for p in series])}')
	if commands:
		engine.Text.Commands('\n'.join(commands))
	engine.Text.Command(f'set mode=yearly stepsize={step}s number=1 maxiterations=200 tolerance=0.000001')
	# Each source's SWING node and first phase, to step its voltage.
	swingOf = {buses[name].lower(): name for name in objects if name in buses and objects[name].get('bustype', '').upper().startswith('SWING')}
	sources = []
	for line in circuitText.splitlines():
		match = re.match(r'new object=(circuit|vsource)\.(\S+) phases=\d+ bus1=([^.\s]+)((?:\.\d)*)', line)
		if match:
			kind, name, bus, nodes = match.groups()
			sources.append(('source' if kind == 'circuit' else name.lower(), swingOf.get(bus.lower()), 'ABC'[int(nodes[1]) - 1] if nodes else 'A'))
	referenceVolts = swingVolts(reference) if swingKeys else {}
	lossElements = [e for name, elements in links.items() if objects.get(name, {}).get('object') in _LOSS_LINKS for e in elements]
	dgElements = [e for e in base if e.startswith('generator.')]
	regulators = {name: elements for name, elements in links.items() if objects.get(name, {}).get('object') == 'regulator'}
	capacitorPhases = {}
	for line in circuitText.splitlines():
		match = re.match(r'new object=capacitor\.(\S+) phases=1 bus1=\S+?\.(\d)', line)
		if match:
			capacitorPhases[match.group(1).lower()] = 'ABC'[int(match.group(2)) - 1]
	capacitors = {}
	for name, ob in objects.items():
		if ob['object'] == 'capacitor':
			stem = re.sub(r'[^A-Za-z0-9_\-]', '_', name + '_').lower()
			capacitors[name] = [e for e in capacitorPhases if e.startswith(stem) and re.fullmatch(r'[abc]{1,2}(?:_\d+)?', e[len(stem):])]
	meters = [(name, buses[name].lower()) for name, ob in objects.items() if ob['object'] == 'triplex_meter' and name in buses]
	mapNodes = [(name, buses[name].lower(), 'S' in ob.get('phases', '').upper(), gldToDss._phases(ob))
		for name, ob in objects.items() if ob['object'] in _LOAD_NODES and name in buses]
	mapLines = {name: elements for name, elements in links.items() if objects.get(name, {}).get('object') in ('overhead_line', 'underground_line')}
	result = {'stamps': stamps, 'supply': [], 'swingVolts': {name: [] for name in swingOf.values()}, 'nodeVolts': {name: [] for name in probes},
		'losses': [], 'dg': [], 'meters': [name for name, _ in meters], 'meterVolts': [],
		'regulators': {name: {'phases': objects[name].get('phases', ''), 'A': [], 'B': [], 'C': []} for name in regulators},
		'capacitors': {name: {'phases': objects[name].get('phases', ''), 'A': [], 'B': [], 'C': []} for name in capacitors},
		'frames': [], 'buses': buses, 'classes': {name: objects[name]['object'] for name, *_ in mapNodes}, 'notes': []}
	if weather:
		result['climate'] = weather
	def element(name):
		if engine.Circuit.SetActiveElement(name) < 0:
			raise ValueError(f'OpenDSS did not create {name}.')
		return engine.CktElement
	for k, values in enumerate(playerValues):
		if swingKeys:
			volts = swingVolts(values)
			for source, swing, phase in sources:
				if swing in volts and phase in volts[swing]:
					engine.Vsources.Name(source)
					engine.Vsources.PU(abs(volts[swing][phase]) / abs(referenceVolts[swing][phase]))
					engine.Vsources.AngleDeg(math.degrees(cmath.phase(volts[swing][phase])))
		engine.Solution.Solve()
		if not engine.Solution.Converged():
			raise ValueError(f'OpenDSS did not converge at {stamps[k]}.')
		nodes = dict(zip((n.lower() for n in engine.Circuit.AllNodeNames()), _phasors(engine.Circuit.AllBusVolts())))
		result['supply'].append(-1000 * sum((complex(*element('vsource.' + name).TotalPowers()[:2]) for name in engine.Vsources.AllNames()), 0j))
		for bus, name in swingOf.items():
			result['swingVolts'][name].append(abs(nodes.get(bus + '.1', 0j)))
		for name in probes:
			result['nodeVolts'][name].append(abs(nodes.get(buses[name].lower() + '.1', 0j)) if name in buses else 0.0)
		result['losses'].append(sum(element(e).Losses()[0] for e in lossElements))
		result['dg'].append(-1000 * sum(element(e).TotalPowers()[0] for e in dgElements))
		result['meterVolts'].append([abs(nodes.get(bus + '.1', 0j) - nodes.get(bus + '.2', 0j)) / 2 for _, bus in meters])
		for name, elements in regulators.items():
			config = objects.get(objects[name].get('configuration', ''), {})
			regulation = gldToDss._num(config, 'regulation') / (gldToDss._num(config, 'raise_taps') or math.inf)
			typeA = str(config.get('Type', 'B')).upper() in ('A', '1')
			taps = {}
			for e in elements:
				phase = 'ABC'[element(e).NodeOrder()[0] - 1]
				engine.Transformers.Name(e.split('.', 1)[1])
				engine.Transformers.Wdg(2)
				ratio = engine.Transformers.Tap()
				taps[phase] = round(((ratio - 1) if typeA else (1 - 1 / ratio)) / regulation) if regulation else 0
			for phase in 'ABC':
				result['regulators'][name][phase].append(taps.get(phase, 0))
		for name, elements in capacitors.items():
			closed = set()
			for e in elements:
				engine.Capacitors.Name(e)
				if element('capacitor.' + e).Enabled() and any(engine.Capacitors.States()):
					closed.add(capacitorPhases[e])
			for phase in 'ABC':
				result['capacitors'][name][phase].append(int(phase in closed))
		if (instants[k] - startUtc).total_seconds() % _MAP_SECONDS == 0:
			frame = {'stamp': stamps[k], 'volts': {}, 'currents': {}}
			for name, bus, split, phases in mapNodes:
				frame['volts'][name] = [abs(nodes.get(f'{bus}.{i}', 0j)) if (i < 3 if split else p in phases) else 0.0 for i, p in zip((1, 2, 3), 'ABC')]
			for name, elements in mapLines.items():
				ends = [[0.0] * 3, [0.0] * 3]
				for e in elements:
					ckt = element(e)
					n, amps = ckt.NumConductors(), _phasors(ckt.Currents())
					for terminal in (0, 1):
						for node, current in zip(ckt.NodeOrder()[terminal * n:(terminal + 1) * n], amps[terminal * n:(terminal + 1) * n]):
							if 1 <= node <= 3:
								ends[terminal][node - 1] = max(ends[terminal][node - 1], abs(current))
				frame['currents'][name] = ends
			result['frames'].append(frame)
	result['controls'] = engine.RegControls.Count() + engine.CapControls.Count()
	if not result['controls'] and (regulators or capacitors):
		result['notes'].append('OpenDSS holds every regulator tap and capacitor switch where the feeder saves them.')
	if any(ob['object'] == 'volt_var_control' for ob in objects.values()):
		result['notes'].append('The feeder\'s volt_var_control is not modeled in OpenDSS.')
	return result
