"""Independent OpenDSS snapshots for voltage, demand and generation scenarios."""

import math
import re
import statistics

import opendssdirect as dss

from omf.solvers.opendss import dssConvert


# No script, file or output commands are needed to define a static power flow.
_OBJECTS = frozenset("""
circuit vsource isource line linecode linegeometry linespacing wiredata cndata tsdata
transformer autotrans xfmrcode regcontrol capacitor capcontrol reactor load loadshape
growthshape generator pvsystem pvtcurve tshape xycurve invcontrol storage spectrum
tcc_curve fuse relay recloser swtcontrol energymeter monitor
""".split())
_MODELS = {'native': None, 'power': 1, 'impedance': 2, 'exponential': 4, 'current': 5}


def circuit_commands(tree):
	"""Translate the saved OpenDSS map, leaving control of solves to this study."""
	objects = dssConvert.evilGldTreeToDssTree(tree)
	if len(objects) != len(tree):
		raise ValueError('Some objects could not be converted to OpenDSS.')
	rows = []
	for ob in objects:
		command = ob['!CMD'].lower()
		if command in ('setbusxy', 'clear', 'makebuslist', 'calcvoltagebases', 'solve', 'show', 'plot', 'export'):
			continue
		if command == 'set':
			# Neither shape timing nor data paths or other global settings are inherited.
			for key in ('voltagebases', 'defaultbasefrequency'):
				if key in ob:
					value = str(ob[key])
					if not re.fullmatch(r"""[\d.,"' \[\]()]+""", value):
						raise ValueError(f'Invalid {key} setting.')
					rows.append('set ' + key + '=' + value)
			continue
		kind = ob.get('object', '').partition('.')[0].lower()
		if command not in ('new', 'edit', 'open', 'close') or kind not in _OBJECTS:
			raise ValueError(f'This snapshot study does not support {command} {kind}.')
		line = next(dssConvert.dssLines([ob])).rstrip('\n')
		if (any(char in line for char in '\r\n\0') or
				re.search(r'(?i)(?:file|user[\w]*|shaftmodel|dynadll|dll)\s*=', line)):
			raise ValueError('Use inline feeder data without external files or user models.')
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
