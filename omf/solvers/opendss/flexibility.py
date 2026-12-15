"""Independent OpenDSS snapshots for voltage, demand and generation scenarios."""

import functools
import math
import re
import statistics

import opendssdirect as dss

from omf.solvers import opendss
from omf.solvers.opendss import dssConvert


# No script, file or output commands are needed to define a static power flow.
_OBJECTS = frozenset("""
circuit vsource isource line linecode linegeometry linespacing wiredata cndata tsdata
transformer autotrans xfmrcode regcontrol capacitor capcontrol reactor load loadshape
growthshape generator pvsystem pvtcurve tshape xycurve invcontrol storage spectrum
tcc_curve fuse relay recloser swtcontrol energymeter monitor
""".split())
_MODELS = {'native': None, 'power': 1, 'impedance': 2, 'exponential': 4, 'current': 5}
# The default characters of OpenDSS's command parser (TDSSParser in ParserDel.pas).
_BEGIN_QUOTES, _END_QUOTES, _DELIMITERS, _WHITESPACE = '("\'[{', ')"\']}', ',=', ' \t'
# Property names that read a data file (CSVFile, SngFile, DblFile, PQCSVFile), load user code (UserModel, UserData,
# ShaftModel, ShaftData, DynaDLL, DynaData, DynamicEq) or write a trace file named after the object (DebugTrace).
_FILE_PROPERTY = re.compile(r'(?i)file|dll|user|shaft|dyna|debugtrace')
# Classes whose Action property writes a file named after the object: DblSave and SngSave for shapes, Save and
# ZoneDump for meters. An object name can contain a path.
_FILE_ACTIONS = frozenset(('loadshape', 'tshape', 'monitor', 'energymeter'))
# A new circuit's properties are those of its source, Vsource.source.
_PROPERTY_CLASS = {'circuit': 'vsource'}


def _parse(line):
	"""Split a command line into (name, value) pairs as OpenDSS's parser does. Whitespace or a comma separates values,
	and = joins a name to its value. A value can be grouped, without nesting, by quotes or by (), [] or {}, and the group
	ends at the first closing character. Outside a group, ! or // starts a comment. A value without a name is
	positional. Like the engine's command loops, stop at the first empty value."""
	text = line + ' '
	last = len(text) - 1  # The engine's scans stop before the space it appends.
	pos = 0
	delimiter = ' '

	def skip():
		nonlocal pos
		while pos < last and text[pos] in _WHITESPACE:
			pos += 1

	def token():
		nonlocal pos, delimiter
		quote = _BEGIN_QUOTES.find(text[pos])
		if quote >= 0:
			pos += 1
			start = pos
			while pos < last and text[pos] != _END_QUOTES[quote]:
				pos += 1
			result = text[start:pos]
			if pos < last:
				pos += 1
		else:
			start = pos
			while pos < last:
				if text[pos] == '!' or text.startswith('//', pos):
					delimiter = '!'
					break
				if text[pos] in _DELIMITERS or text[pos] in _WHITESPACE:
					delimiter = text[pos] if text[pos] in _DELIMITERS else ' '
					break
				pos += 1
			result = text[start:pos]
		if delimiter == '!':
			pos = len(text)
			return result
		if delimiter == ' ':
			skip()
		if pos < len(text) and text[pos] in _DELIMITERS:
			delimiter = text[pos]
			pos += 1
		skip()
		return result

	skip()
	pairs = []
	while pos < len(text):
		delimiter = ' '
		name, value = '', token()
		if delimiter == '=':
			name, value = value, token() if pos < len(text) else ''
		if not value:
			break
		pairs.append((name, value))
	return pairs


@functools.lru_cache(maxsize=None)
def _property_names():
	"""Each allowed class's property names, in the order OpenDSS searches them, read from a scratch engine."""
	ctx = opendss._newContext()
	# Controls need an element to control before OpenDSS creates them.
	ctx.Text.Commands('clear\nnew circuit.omfprobe bus1=a\nnew line.omfline bus1=a bus2=b\nnew transformer.omfxfmr buses=[b c]\n'
		'new capacitor.omfcap bus1=b\nnew line.omfswitch bus1=b bus2=d switch=yes')
	needs = {'capcontrol': 'element=line.omfline capacitor=omfcap', 'regcontrol': 'transformer=omfxfmr',
		'fuse': 'monitoredobj=line.omfswitch', 'relay': 'monitoredobj=line.omfswitch',
		'recloser': 'monitoredobj=line.omfswitch', 'swtcontrol': 'switchedobj=line.omfswitch'}
	classes = {name.lower(): name for name in ctx.Basic.Classes()}
	names = {}
	for kind in sorted(_OBJECTS):
		real = _PROPERTY_CLASS.get(kind, kind)
		if real not in classes:
			continue
		element = 'source' if kind == 'circuit' else 'omfprobe'
		if kind != 'circuit':
			ctx.Text.Command(f'new {real}.{element} {needs.get(real, "")}')
		ctx.Circuit.SetActiveClass(classes[real])
		ctx.ActiveClass.Name(element)
		if ctx.Element.Name().lower() != f'{real}.{element}':
			raise ValueError(f'Could not read the OpenDSS properties of {real} objects.')
		names[kind] = tuple(ctx.Element.AllPropertyNames())
	return names


def _resolve(kind, key):
	"""The property OpenDSS sets for key on a kind object. OpenDSS takes a property whose name equals key, ignoring
	case, and otherwise the first property, in its order, whose name starts with key. Refuse a key that matches none.
	Refuse one that names or abbreviates a file, user-model or trace property, or an Action that saves a file. Every
	property that key abbreviates is checked, not only the first, so the check does not depend on that order."""
	names = _property_names().get(kind)
	if not names:
		raise ValueError(f'This snapshot study does not support {kind} objects.')
	lower = key.lower()
	matches = [name for name in names if name.lower() == lower] or [name for name in names if name.lower().startswith(lower)]
	if not matches:
		raise ValueError(f'OpenDSS {kind} objects have no property {key}.')
	if _FILE_PROPERTY.search(key) or any(_FILE_PROPERTY.search(name) or (name.lower() == 'action' and kind in _FILE_ACTIONS)
			for name in matches):
		raise ValueError('Use inline feeder data without external files, user models, trace files or saved shapes and meters.')
	return matches[0]


def _checked(command, fields):
	"""Join command and fields, each name=value, into one line and return its (name, value) pairs. OpenDSS must read the
	line as exactly these fields, so no name or value can split into more settings, merge with the next field or hide one
	in a comment. A value cannot contain = (array values such as (file=name) or (dblfile=name) read a file) or a parser
	variable (@)."""
	line = ' '.join([command] + fields)
	# Python's splitlines also breaks at \x85, \u2028 and \u2029, so a caller that splits the commands sees the same lines.
	if re.search(r'[\x00-\x08\x0a-\x1f\x7f\x85\u2028\u2029]', line):
		raise ValueError('Remove line breaks and other control characters from the feeder.')
	pairs = [('', command)]
	for field in fields:
		name = field.partition('=')[0]
		parsed = _parse(field)
		if len(parsed) != 1 or parsed[0][0] != name or not name:
			raise ValueError(f'OpenDSS would not read "{field}" as one named property. Name every property, and remove '
				'spaces, commas, quotes, brackets, = and ! from property names and values.')
		pairs += parsed
	if _parse(command) != pairs[:1] or _parse(line) != pairs:
		raise ValueError(f'OpenDSS would read "{line}" as other settings than its fields. Remove unmatched quotes or brackets.')
	for name, value in pairs[1:]:
		if '=' in value or '@' in value:
			raise ValueError('Use inline feeder data without external files, user models, trace files or saved shapes and meters.')
	return line, pairs


def circuit_commands(tree):
	"""Translate the saved OpenDSS map, leaving control of solves to this study. Only object definitions with inline data
	reach OpenDSS. Each line is checked as OpenDSS's parser will read it, and each property name as OpenDSS will match
	it, so that a feeder cannot run other commands, read or write files or load user code."""
	objects = dssConvert.evilGldTreeToDssTree(tree)
	if len(objects) != len(tree):
		raise ValueError('Some objects could not be converted to OpenDSS.')
	rows = []
	for ob in objects:
		command = str(ob['!CMD']).lower()
		if command in ('setbusxy', 'clear', 'makebuslist', 'calcvoltagebases', 'solve', 'show', 'plot', 'export'):
			continue
		if command == 'set':
			# Neither shape timing nor data paths or other global settings are inherited.
			for key in ('voltagebases', 'defaultbasefrequency'):
				if key in ob:
					value = str(ob[key])
					if not re.fullmatch(r"""[\d.,"' \[\]()]+""", value):
						raise ValueError(f'Invalid {key} setting.')
					rows.append(_checked('set', [key + '=' + value])[0])
			continue
		kind = str(ob.get('object', '')).partition('.')[0].lower()
		if command not in ('new', 'edit', 'open', 'close') or kind not in _OBJECTS:
			raise ValueError(f'This snapshot study does not support {command} {kind}.')
		# The fields dssConvert.dssLines writes, so the line is unchanged.
		fields = []
		for key, value in ob.items():
			if key == '!TEST':
				raise ValueError('Name every OpenDSS property in the feeder.')
			if not key.startswith('!'):
				if key in ('object', 'bus', 'bus1', 'bus2', 'element'):
					# A bus or object name becomes a token the study re-emits with _dss_name, which wraps a name
					# holding a space in double quotes. A double quote inside the name would end that wrapper early
					# and turn the rest of the name into further OpenDSS settings, so refuse it here, at the boundary.
					if '"' in str(value):
						raise ValueError('Remove double quotes from the feeder\'s bus and object names.')
					value = dssConvert._dss_name(str(value))
				fields.append(f'{key}={value}')
		line, pairs = _checked(str(ob['!CMD']), fields)
		# Without a class before a dot, OpenDSS would apply the line to the class used last, not to the checked kind.
		target = pairs[1][1] if len(pairs) > 1 else ''
		if pairs[1:2] != [('object', target)] or target.partition('.')[0].lower() != kind or not target.partition('.')[2]:
			raise ValueError(f'Give the object first in the feeder\'s {command} command, as class.name.')
		if command in ('open', 'close'):
			# OpenDSS reads the terminal and conductor numbers that follow by position, whatever their names.
			if [name for name, _ in pairs[2:]] != ['term', 'cond'][:len(pairs) - 2] or not all(
					value.isdigit() for _, value in pairs[2:]):
				raise ValueError(f'Give {command} {pairs[1][1]} only a terminal number, term, and a conductor number, cond.')
		else:
			for name, _ in pairs[2:]:
				_resolve(kind, name)
		rows.append(line)
	if not rows:
		raise ValueError('Expected an OpenDSS circuit in the feeder.')
	return '\n'.join(rows)


def _terminal_voltages(ctx):
	"""Load-terminal voltage divided by its rating, including delta and split-phase loads."""
	load = ctx.Loads
	phases = load.Phases()
	kv = load.kV()
	if not kv > 0:
		raise ValueError(f'Load {load.Name()} needs a positive voltage rating.')
	parts = ctx.CktElement.Voltages()
	volts = [complex(x, y) for x, y in zip(parts[::2], parts[1::2])]
	if load.IsDelta():
		# One-phase delta has two conductors, three-phase has a closed triangle.
		branches = [volts[i] - volts[(i + 1) % len(volts)] for i in range(phases)]
	else:
		branches = [v - volts[-1] for v in volts[:phases]]
		if phases > 1:
			kv /= math.sqrt(3)
	return [abs(v) / (1000 * kv) for v in branches]


class Circuit:
	"""Use a private solver and rebuild each point so previous tap changes cannot bias the next solve."""

	def __init__(self, commands, control='auto', site='', p_exponent=0.8, q_exponent=2):
		self.ctx = dss.NewContext()
		self.setup = ('clear\n' + commands + '\nset mode=snapshot maxiterations=100 maxcontroliter=250 tolerance=0.000001\n')
		self.p_exponent, self.q_exponent = p_exponent, q_exponent
		self.ctx.Text.Commands(self.setup)
		self.regulators = []
		reg = self.ctx.RegControls
		idx = reg.First()
		while idx:
			if self.ctx.CktElement.Enabled():
				self.regulators.append(reg.Name())
			idx = reg.Next()
		if control == 'auto':
			control = 'regulator' if self.regulators else 'source'
		if control == 'regulator' and not self.regulators:
			raise ValueError('No enabled RegControl found. Choose Source or Automatic voltage control.')
		if control not in ('regulator', 'source'):
			raise ValueError('Choose a voltage control method.')
		self.control = control
		# Use an existing service connection for the proposed DER, including its phase terminals.
		load = self.ctx.Loads
		sites = {}
		idx = load.First()
		while idx:
			if self.ctx.CktElement.Enabled() and load.kW() > 0:
				sites[load.Name()] = load.kW()
			idx = load.Next()
		if not sites:
			raise ValueError('The feeder needs at least one enabled load with positive kW.')
		self.site = site.strip().lower() or max(sites, key=sites.get)
		if self.site not in sites:
			raise ValueError('Enter an enabled OpenDSS load name for the DER site, or leave the site blank.')
		load.Name(self.site)
		self.bus = self.ctx.CktElement.BusNames()[0]
		self.connection = 'delta' if load.IsDelta() else 'wye'
		self.kv, self.phases = load.kV(), load.Phases()
		self.generator = 'omf_flex_der'
		if self.generator in self.ctx.Generators.AllNames():
			raise ValueError('Rename the existing omf_flex_der generator before running this study.')

	def solve(self, multiplier=1, adjustment=0, kw=0, kvar=0, model='native'):
		"""Apply one point, then measure delivered watts and service voltages from the converged solution."""
		ctx = self.ctx
		ctx.Text.Commands(self.setup)
		load = ctx.Loads
		idx = load.First()
		while idx:
			if ctx.CktElement.Enabled() and load.kW() > 0:
				if multiplier != 1:
					p, q = load.kW(), load.kvar()
					load.kW(p * multiplier)
					load.kvar(q * multiplier)
				if model != 'native':
					load.Model(_MODELS[model])
				if model == 'exponential':
					load.CVRwatts(self.p_exponent)
					load.CVRvars(self.q_exponent)
			idx = load.Next()
		if adjustment:
			factor = 1 + adjustment / 100
			if self.control == 'source':
				idx = ctx.Vsources.First()
				while idx:
					ctx.Vsources.PU(ctx.Vsources.PU() * factor)
					idx = ctx.Vsources.Next()
			else:
				for name in self.regulators:
					ctx.RegControls.Name(name)
					ctx.RegControls.ForwardVreg(ctx.RegControls.ForwardVreg() * factor)
		if kw or kvar:
			ctx.Text.Command(f'new generator.{self.generator} bus1={dssConvert._dss_name(self.bus)} '
				f'phases={self.phases} conn={self.connection} kv={self.kv} kw={kw} kvar={kvar} '
				f'kva={math.hypot(kw, kvar)} model=1 status=fixed')
		ctx.Solution.Solve()
		if not ctx.Solution.Converged() or not ctx.Solution.ControlActionsDone():
			raise ValueError(f'OpenDSS did not converge at load {multiplier:g}, voltage change {adjustment:g}% and DER {kw:g} kW.')
		der_kw, der_kvar = 0, 0
		if kw or kvar:
			ctx.Generators.Name(self.generator)
			powers = ctx.CktElement.Powers()
			der_kw, der_kvar = -sum(powers[::2]), -sum(powers[1::2])
		voltages = []
		load_kw = 0
		idx = load.First()
		while idx:
			if ctx.CktElement.Enabled():
				voltages.extend(_terminal_voltages(ctx))
				load_kw += sum(ctx.CktElement.Powers()[::2])
			idx = load.Next()
		if not voltages or min(voltages) < 1e-6:
			raise ValueError('A load is disconnected or de-energized. Check the feeder before calculating savings.')
		record = {
			'gridKW': -ctx.Circuit.TotalPower()[0], 'loadKW': load_kw,
			'lossKW': ctx.Circuit.Losses()[0] / 1000,
			'minPU': min(voltages), 'maxPU': max(voltages), 'meanPU': statistics.mean(voltages),
			'adjustmentPct': adjustment, 'derKW': der_kw, 'derKvar': der_kvar,
		}
		if not all(map(math.isfinite, record.values())):
			raise ValueError('OpenDSS returned invalid power or voltage values.')
		for name in self.regulators:
			ctx.RegControls.Name(name)
			record.setdefault('taps', {})[name] = ctx.RegControls.TapNumber()
		return record
