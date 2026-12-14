"""Screening volt-VAR optimization (VVO) and conservation voltage reduction over a load time series.

Each time step is an OpenDSS snapshot power flow. A discrete coordinate search sets capacitor states and regulator taps,
and a bounded one-dimensional search sets inverter reactive power, starting from the previous step's settings. The search
is a heuristic. It does not prove that a schedule is optimal, and it checks only the limits listed in Study.run.
"""

import math
import time

import numpy as np
import opendssdirect as dss

from omf.solvers.opendss import flexibility, inverterControls


# IEEE 1547-2018 Category B (clause 5.2): a DER must be able to inject and absorb reactive power up to 44% of its
# nameplate apparent power. The volt-VAR curve is the Category B default that inverterControls.target implements:
# no reactive power within 2% of the reference voltage, and 44% of nameplate kVA at 8% from it.
Q_SHARE = 0.44
# IEEE 1547-2018 clause 5.3.3 limits the volt-VAR reference voltage VRef to 0.95-1.05 of nominal voltage
# (as EPRI's OpenDSS ExpControl documentation states it).
VREF_LIMITS = (0.95, 1.05)
OBJECTIVES = {'demand': 'Feeder demand (CVR)', 'losses': 'Feeder losses'}
DER_CONTROLS = {'none': 'As modeled', 'fixedQ': 'Scheduled reactive power', 'voltVar': 'Volt-VAR reference voltage'}
_CURVE = dict(mode='voltVar', ratio=1)
_GOLDEN = (math.sqrt(5) - 1) / 2


def curveShare(pu, reference=1.0):
	"""Category B volt-VAR reactive power, as a signed share of nameplate kVA, with the curve centered on reference."""
	return inverterControls.target(pu + 1 - reference, 1, _CURVE).imag


# The limits a candidate must not exceed, in the order the search corrects them: service voltage, then line and transformer
# loading beyond the allowance (see Study._solve). A voltage correction may raise loading; a lower objective may not.
_LIMITS = ('violation', 'excess')


def _corrects(new, old):
	"""Whether new lowers the voltage violation, or the loading excess at no more voltage violation."""
	for key in _LIMITS:
		if new[key] < old[key] - 1e-7:
			return True
		if new[key] > old[key] + 1e-7:
			return False
	return False


def _improves(new, old, objective):
	"""Prefer smaller voltage violations, then a smaller loading excess, then a lower objective by more than a small
	tolerance.

	The tolerance keeps the search from spending an operation on a change that saves almost nothing."""
	if any(abs(new[key] - old[key]) > 1e-7 for key in _LIMITS):
		return _corrects(new, old)
	return new[objective] < old[objective] - max(1e-4 * abs(old[objective]), 0.01)


def _score(metrics, objective):
	"""A scalar for the continuous search: any voltage violation outweighs any loading excess, and either outweighs any
	objective change on a feeder."""
	return metrics['violation'] * 1e9 + metrics['excess'] * 1e6 + metrics[objective]


class Study:
	"""One private OpenDSS circuit, compiled once and re-solved at each time step."""

	def __init__(self, commands, loadModel='native', pExponent=0.8, qExponent=2, minPU=0.95, maxPU=1.05, busNodes=False):
		if loadModel not in flexibility._MODELS:
			raise ValueError('Select a supported load model.')
		if not 0 < minPU < maxPU:
			raise ValueError('Choose distinct voltage limits.')
		self.minPU, self.maxPU = minPU, maxPU
		ctx = self.ctx = dss.NewContext()
		ctx.Text.Commands('clear\n' + commands + '\nset mode=snapshot maxiterations=100 maxcontroliter=250 tolerance=0.000001\n')
		if any(name.lower().startswith(('invcontrol.', 'expcontrol.')) for name in ctx.Circuit.AllElementNames()):
			raise ValueError('Remove InvControl and ExpControl objects for volt-VAR optimization. The study sets inverter reactive power itself.')
		self.regulators = self._regulators()
		self.capacitors = self._capacitors()
		self.initial = self._read()
		ctx.Solution.Solve()
		if not ctx.Solution.Converged():
			raise ValueError('OpenDSS did not converge for the feeder as modeled.')
		self.position = {node.lower(): i for i, node in enumerate(ctx.Circuit.AllNodeNames())}
		# Service voltage at every enabled load terminal, which is where ANSI C84.1 service limits apply in a feeder model.
		self.services = []
		load = ctx.Loads
		idx = load.First()
		while idx:
			if ctx.CktElement.Enabled():
				if load.kW() > 0 and loadModel != 'native':
					load.Model(flexibility._MODELS[loadModel])
					if loadModel == 'exponential':
						load.CVRwatts(pExponent)
						load.CVRvars(qExponent)
				if not load.kV() > 0:
					raise ValueError(f'Load {load.Name()} needs a positive voltage rating.')
				pairs = self._terminal(load.IsDelta(), load.Phases(), load.kV())
				if any(i is None for i, _, _ in pairs):
					raise ValueError(f'Load {load.Name()} has a phase connected to ground.')
				for pair in pairs:
					self.services.append((load.Name(), ctx.CktElement.BusNames()[0].split('.')[0].lower(), pair))
			idx = load.Next()
		if not self.services:
			raise ValueError('The feeder needs at least one enabled load.')
		self.busNodes = bool(busNodes)
		if self.busNodes:
			self.services += self._busNodes()
		self.ders = self._ders()
		self.dersChanged = False
		# Lines (including switches) and transformers (including regulators), whose loading OpenDSS gives as a percentage of
		# their normal rating: NormAmps for a line, and for a transformer normhkVA, 110% of its rating unless set.
		names = ctx.PDElements.AllNames()
		self.branches = np.array([i for i, name in enumerate(names) if name.lower().startswith(('line.', 'transformer.'))], dtype=int)
		self.allowance = np.full(len(self.branches), 100.0)
		self.solves = 0

	def _terminal(self, delta, phases, kv):
		"""The node pairs whose voltage difference is the active element's terminal voltage, with the volts that are one per
		unit: line to line for delta connections and line to neutral for wye, as flexibility._terminal_voltages measures them."""
		element = self.ctx.CktElement
		bus = element.BusNames()[0].split('.')[0].lower()
		count = element.NumConductors()
		node = lambda number: None if number == 0 else self.position.get(f'{bus}.{number}')
		conductors = [node(number) for number in element.NodeOrder()[:count]]
		if delta:
			pairs = [(conductors[i], conductors[(i + 1) % count]) for i in range(phases)]
			base = 1000 * kv
		else:
			pairs = [(conductors[i], conductors[-1]) for i in range(phases)]
			base = 1000 * kv / (math.sqrt(3) if phases > 1 else 1)
		return [(i, j, base) for i, j in pairs]

	def _busNodes(self):
		"""Each phase node of every bus but the source's, line to neutral on its bus's voltage base, to check the voltage
		limits at bus nodes as well as at load terminals. These are service voltages only on a four-wire wye feeder: on a
		three-wire delta feeder, a node's voltage to ground is not one."""
		ctx = self.ctx
		ctx.Text.Command('calcvoltagebases')  # Each bus's base from the feeder's voltagebases setting.
		sources, idx = set(), ctx.Vsources.First()
		while idx:
			sources.add(ctx.CktElement.BusNames()[0].split('.')[0].lower())
			idx = ctx.Vsources.Next()
		found = []
		for bus in ctx.Circuit.AllBusNames():
			bus = bus.lower()
			ctx.Circuit.SetActiveBus(bus)
			kv = ctx.Bus.kVBase()
			if bus in sources or not kv > 0:
				continue
			for number in ctx.Bus.Nodes():
				i = self.position.get(f'{bus}.{number}')
				if 1 <= number <= 3 and i is not None:
					found.append((None, bus, (i, None, 1000 * kv)))
		return found

	def _regulators(self):
		ctx, reg = self.ctx, self.ctx.RegControls
		found, idx = [], reg.First()
		while idx:
			if ctx.CktElement.Enabled():
				found.append(dict(name=reg.Name(), transformer=reg.Transformer(), winding=reg.Winding(), maxChange=reg.MaxTapChange()))
			idx = reg.Next()
		for item in found:
			xf = ctx.Transformers
			xf.Name(item['transformer'])
			xf.Wdg(item['winding'])
			step = (xf.MaxTap() - xf.MinTap()) / xf.NumTaps() if xf.NumTaps() else 0
			if not step > 0:
				raise ValueError(f'Regulator {item["name"]} needs a tap range.')
			item.update(low=math.ceil((xf.MinTap() - 1) / step - 1e-9), high=math.floor((xf.MaxTap() - 1) / step + 1e-9))
		if len({(r['transformer'], r['winding']) for r in found}) != len(found):
			raise ValueError('Each regulated transformer winding can have only one RegControl.')
		return found

	def _capacitors(self):
		ctx, cap = self.ctx, self.ctx.Capacitors
		found, idx = [], cap.First()
		while idx:
			if ctx.CktElement.Enabled():
				found.append(dict(name=cap.Name(), kvar=cap.kvar()))
			idx = cap.Next()
		return found

	def _ders(self):
		"""Generators and PV systems are taken to be inverters whose reactive power the study may set."""
		ctx, found = self.ctx, []
		for kind, api in (('generator', ctx.Generators), ('pvsystem', ctx.PVsystems)):
			idx = api.First()
			while idx:
				if ctx.CktElement.Enabled():
					kva = api.kVARated()
					ctx.Text.Command(f'? {kind}.{api.Name()}.conn')
					delta = ctx.Text.Result().strip().lower().startswith(('d', 'l'))
					# OpenDSSDirect's PVsystems interface has no kV, so read the rating as a property for both kinds.
					ctx.Text.Command(f'? {kind}.{api.Name()}.kv')
					try:
						kv = float(ctx.Text.Result())
					except ValueError:
						kv = math.nan
					terminal = self._terminal(delta, ctx.CktElement.NumPhases(), kv) if kv > 0 else []
					if not kva > 0 or not kv > 0 or any(i is None for i, _, _ in terminal):
						raise ValueError(f'{kind.capitalize()} {api.Name()} needs a connected bus, a voltage rating and a positive kVA rating.')
					base = api.kW() if kind == 'generator' else api.Irradiance()
					# How the feeder sets its reactive power, to restore after a search sets it: a generator keeps its power factor
					# as its kW changes, and a PV system keeps its power factor, or its kvar when it has no power factor below 1.
					pf = api.PF() if kind == 'generator' else api.pf()
					found.append(dict(kind=kind, name=api.Name(), kva=kva, base=base, kvar=api.kvar(), pf=pf, terminal=terminal))
				idx = api.Next()
		return found

	def _api(self, der):
		api = self.ctx.Generators if der['kind'] == 'generator' else self.ctx.PVsystems
		api.Name(der['name'])
		return api

	def _read(self):
		"""The present settings: each regulator's tap number and whether each capacitor is in service."""
		ctx = self.ctx
		taps = []
		for item in self.regulators:
			ctx.RegControls.Name(item['name'])
			taps.append(ctx.RegControls.TapNumber())
		caps = []
		for item in self.capacitors:
			ctx.Capacitors.Name(item['name'])
			caps.append(int(all(ctx.Capacitors.States())))
		return tuple(taps), tuple(caps)

	def _setStep(self, load, der):
		self.ctx.Solution.LoadMult(load)
		for item in self.ders:
			api = self._api(item)
			if item['kind'] == 'generator':
				api.kW(item['base'] * der)
			else:
				api.Irradiance(item['base'] * der)

	def _apply(self, taps, caps, kvars):
		"""Set taps and capacitor states, and each inverter's kvar unless kvars is None, which leaves them as modeled."""
		ctx = self.ctx
		for item, tap in zip(self.regulators, taps):
			ctx.RegControls.Name(item['name'])
			ctx.RegControls.TapNumber(tap)
		for item, state in zip(self.capacitors, caps):
			ctx.Capacitors.Name(item['name'])
			if state:
				ctx.Capacitors.Close()
			else:
				ctx.Capacitors.Open()
		if kvars is not None:
			self.dersChanged = self.dersChanged or bool(self.ders)
			for item, kvar in zip(self.ders, kvars):
				self._api(item).kvar(kvar)

	def _restoreDers(self):
		"""Return inverters set by an earlier search to their modeled reactive power: setting kvar replaces a power factor."""
		for item in self.ders:
			api = self._api(item)
			if item['kind'] == 'generator':
				api.PF(item['pf'])
			elif abs(item['pf']) < 1 - 1e-9:
				api.pf(item['pf'])
			else:
				api.kvar(item['kvar'])
		self.dersChanged = False

	def _derOutputs(self):
		"""Each inverter's reactive power output in the last solve, in kvar, positive when it injects."""
		outputs = []
		for item in self.ders:
			self._api(item)
			outputs.append(round(-sum(self.ctx.CktElement.Powers()[1::2]), 4) + 0.0)
		return tuple(outputs)

	def _solve(self):
		ctx = self.ctx
		ctx.Solution.Solve()
		self.solves += 1
		if not ctx.Solution.Converged():
			return None
		parts = ctx.Circuit.AllBusVolts()
		volts = [complex(x, y) for x, y in zip(parts[::2], parts[1::2])]
		pu = [abs(volts[i] - (0 if j is None else volts[j])) / base for _, _, (i, j, base) in self.services]
		power = ctx.Circuit.TotalPower()
		# Each line's and transformer's loading, in percent of its normal rating, and the sum of its excess over the
		# allowance in per unit: 100% of the rating, or the feeder's own controls' loading at that step where it is higher.
		loading = np.nan_to_num(np.asarray(ctx.PDElements.AllPctNorm(), dtype=float)[self.branches], nan=0.0, posinf=0.0, neginf=0.0)
		metrics = dict(demand=-power[0], kvar=-power[1], losses=ctx.Circuit.Losses()[0] / 1000, pu=pu, volts=volts,
			minPU=min(pu), maxPU=max(pu), violation=sum(max(0, self.minPU - v) + max(0, v - self.maxPU) for v in pu),
			loading=loading, maxLoading=float(loading.max()) if len(loading) else 0.0,
			excess=float(np.maximum(loading - self.allowance, 0).sum()) / 100)
		if not all(math.isfinite(metrics[key]) for key in ('demand', 'losses', 'minPU', 'maxPU')) or metrics['minPU'] < 1e-3:
			return None
		return metrics

	@staticmethod
	def _terminalPu(volts, terminal):
		return sum(abs(volts[i] - (0 if j is None else volts[j])) / base for i, j, base in terminal) / len(terminal)

	def _derLimits(self):
		"""Each DER's reactive power limit at its present active power: Category B's 44% of nameplate kVA, within the kVA
		left after active power, and none when the DER produces no active power."""
		limits = []
		for item in self.ders:
			self._api(item)
			kw = -sum(self.ctx.CktElement.Powers()[::2])
			limits.append(min(Q_SHARE * item['kva'], math.sqrt(max(0, item['kva'] ** 2 - kw ** 2))) if kw > 1e-6 else 0.0)
		return limits

	def _evaluate(self, taps, caps, mode, setting, limits, warm):
		"""Solve one candidate. Under volt-VAR, iterate each inverter onto its curve with damping."""
		if mode == 'fixedQ':
			kvars = [setting * limit + 0.0 for limit in limits]
		elif mode == 'voltVar':
			kvars = [max(-limit, min(limit, q)) for q, limit in zip(warm, limits)]
		else:
			kvars = None  # As modeled, as in the baseline.
		for _ in range(40):
			self._apply(taps, caps, kvars)
			metrics = self._solve()
			if metrics is None or mode != 'voltVar':
				break
			volts = metrics['volts']
			targets = [max(-limit, min(limit, curveShare(self._terminalPu(volts, item['terminal']), setting) * item['kva']))
				for item, limit in zip(self.ders, limits)]
			if all(abs(t - q) <= 1e-3 * item['kva'] for t, q, item in zip(targets, kvars, self.ders)):
				break
			kvars = [q + 0.5 * (t - q) for t, q in zip(targets, kvars)]
		else:
			metrics = None
		if metrics is not None:
			metrics['kvars'] = tuple(kvars) if kvars is not None else self._derOutputs()
		return metrics

	def run(self, loads, ders=None, stepHours=1.0, objective='demand', derControl='none', capOpsPerDay=6, tapOpsPerDay=30,
			maxSeconds=600, maxEvaluations=400):
		"""Compare the feeder's own controls with a searched schedule over the load multipliers in loads.

		Limits the search keeps, where a reachable setting allows it: every load terminal's service voltage (and, with
		busNodes, every bus node's voltage) within [minPU, maxPU], then every line's and transformer's loading within its normal rating, or within the feeder's own controls'
		loading at that step where that is higher (a voltage correction may raise loading, a lower objective may not). Limits
		it always keeps: regulator taps within their range and RegControl MaxTapChange per step, capacitor and tap operations
		per device per day, and inverter reactive power within Category B capability. After
		maxSeconds, the step being searched keeps the best settings found so far, the remaining steps hold them, and the result
		counts them as held."""
		if objective not in OBJECTIVES:
			raise ValueError('Choose demand or losses as the objective.')
		if derControl not in DER_CONTROLS:
			raise ValueError('Choose an inverter reactive power control.')
		ders = list(ders) if ders is not None else [1.0] * len(loads)
		if not loads or len(ders) != len(loads):
			raise ValueError('Give a DER multiplier for each load step.')
		perDay = round(24 / stepHours)
		if perDay < 1 or not math.isclose(perDay * stepHours, 24):
			raise ValueError('The time step must divide one day.')
		started = time.monotonic()
		self.solves = 0
		if self.dersChanged:
			self._restoreDers()
		extremes = lambda: ([math.inf] * len(self.services), [-math.inf] * len(self.services))
		tracker = dict(baseline=extremes())
		baseline = self._baseline(loads, ders, tracker['baseline'])
		# The search may spend an operation on the objective only while it can still fall back on the feeder's own controls.
		# If that leaves a violation, search again falling back on a schedule from a pass that spends operations only to
		# correct violations, and keep the result with fewer violations, then the lower objective.
		limits = (perDay, objective, derControl, capOpsPerDay, tapOpsPerDay, started + maxSeconds, maxEvaluations)
		tracker['optimized'] = extremes()
		optimized = self._optimize(loads, ders, baseline, baseline, *limits, tracker['optimized'])
		fallback = 'feeder controls'
		if any(row[key] > 1e-7 for row in optimized for key in _LIMITS):
			reference = self._optimize(loads, ders, baseline, baseline, *limits, None, feasibility=True)
			if any((r['taps'], r['caps']) != (b['taps'], b['caps']) for r, b in zip(reference, baseline)):
				key = lambda rows: (sum(row['violation'] > 1e-7 for row in rows), sum(row['excess'] > 1e-7 for row in rows),
					round(sum(row['violation'] for row in rows), 6), round(sum(row['excess'] for row in rows), 6),
					sum(row[objective] for row in rows))
				track = extremes()
				rows = self._optimize(loads, ders, baseline, reference, *limits, track)
				if key(rows) < key(optimized):
					optimized, tracker['optimized'], fallback = rows, track, 'violation corrections'
		result = dict(objective=objective, derControl=derControl if self.ders else 'none', stepHours=stepHours, steps=len(loads),
			stepsPerDay=perDay, regulators=[r['name'] for r in self.regulators], capacitors=[c['name'] for c in self.capacitors],
			ders=[f"{d['kind']}.{d['name']}" for d in self.ders], minPULimit=self.minPU, maxPULimit=self.maxPU, busNodes=self.busNodes,
			capOpsPerDay=capOpsPerDay, tapOpsPerDay=tapOpsPerDay, load=list(loads), derMultiplier=ders,
			baseline=self._summary(baseline, stepHours, perDay), optimized=self._summary(optimized, stepHours, perDay),
			optimizedSteps=sum(1 for row in optimized if not row['held']), heldSteps=sum(1 for row in optimized if row['held']),
			fallback=fallback, solves=self.solves, runtimeSeconds=time.monotonic() - started, nodes=self._nodes(tracker))
		for name, rows in (('baselineSchedule', baseline), ('schedule', optimized)):
			result[name] = dict(
				taps={r['name']: [row['taps'][i] for row in rows] for i, r in enumerate(self.regulators)},
				capacitors={c['name']: [row['caps'][i] for row in rows] for i, c in enumerate(self.capacitors)},
				derKvar={d: [row['kvars'][i] for row in rows] for i, d in enumerate(result['ders'])},
				derSetting=[row.get('setting') for row in rows], held=[row['held'] for row in rows],
				**{key: [row[key] for row in rows] for key in ('demand', 'kvar', 'losses', 'minPU', 'maxPU', 'violation', 'maxLoading', 'excess')})
		return result

	@staticmethod
	def _track(row, tracker):
		"""Keep each node's extremes, not every step's voltages, so long periods on large feeders fit in memory."""
		row.pop('volts', None)
		row.pop('loading', None)
		pu = row.pop('pu')
		if tracker is None:
			return row
		low, high = tracker
		for i, v in enumerate(pu):
			if v < low[i]:
				low[i] = v
			if v > high[i]:
				high[i] = v
		return row

	def _baseline(self, loads, ders, tracker):
		"""The feeder's own RegControls and CapControls act at each step from the settings they reached at the last one."""
		ctx = self.ctx
		ctx.Text.Command('set controlmode=static')
		self._apply(*self.initial, None)
		self.allowance = np.full(len(self.branches), 100.0)
		rows = []
		for load, der in zip(loads, ders):
			self._setStep(load, der)
			metrics = self._solve()
			if metrics is None or not ctx.Solution.ControlActionsDone():
				raise ValueError(f'OpenDSS did not converge with the feeder\'s own controls at load multiplier {load:g}.')
			taps, caps = self._read()
			# The branches the feeder's own controls load above their rating, which set the search's allowance at this step.
			over = {int(i): float(metrics['loading'][i]) for i in np.flatnonzero(metrics['loading'] > 100)}
			rows.append(self._track(dict(metrics, taps=taps, caps=caps, kvars=self._derOutputs(), held=False, overloaded=over, excess=0.0),
				tracker))
		return rows

	def _optimize(self, loads, ders, baseline, reference, perDay, objective, derControl, capLimit, tapLimit, deadline,
			maxEvaluations, tracker, feasibility=False):
		"""Search each step's settings in turn. With feasibility, accept a tap or capacitor change only when it reduces
		violations. Otherwise also accept one that lowers the objective, if the operations left still allow a return to
		the reference schedule."""
		ctx = self.ctx
		ctx.Text.Command('set controlmode=off')
		mode = derControl if self.ders else 'none'
		low, high = {'fixedQ': (-1.0, 1.0), 'voltVar': VREF_LIMITS}.get(mode, (0.0, 0.0))
		devices = [('taps', i, tapLimit) for i in range(len(self.regulators))] + [('caps', i, capLimit) for i in range(len(self.capacitors))]
		def distance(a, b, key, i):
			return abs(a[key][i] - b[key][i])
		# The operations the reference schedule makes after each step until the end of that step's day.
		rest = {(key, i): [0] * len(reference) for key, i, _ in devices}
		for k in range(len(reference) - 2, -1, -1):
			if (k + 1) // perDay == k // perDay:
				for key, i, _ in devices:
					rest[key, i][k] = rest[key, i][k + 1] + distance(reference[k + 1], reference[k], key, i)
		if feasibility:
			better = _corrects
		else:
			better = lambda new, old: _improves(new, old, objective)
		rows, previous, used = [], None, None
		for step, (load, der) in enumerate(zip(loads, ders)):
			if step % perDay == 0:
				used = dict(caps=[0] * len(self.capacitors), taps=[0] * len(self.regulators))
			self._setStep(load, der)
			self.allowance = np.full(len(self.branches), 100.0)
			for i, value in baseline[step]['overloaded'].items():
				self.allowance[i] = value
			limits = []
			if mode != 'none':
				# Active power does not depend on the settings searched, so measure it once a step.
				self._apply(*self.initial, [0.0] * len(self.ders))
				if self._solve() is None:
					raise ValueError(f'OpenDSS did not converge at load multiplier {load:g}.')
				limits = self._derLimits()
			base, ref = baseline[step], reference[step]
			warm = previous['kvars'] if previous else tuple(0.0 for _ in self.ders)
			cache = {}

			def evaluate(taps, caps, value):
				value = round(value, 4)
				key = (taps, caps, value)
				if key not in cache:
					cache[key] = self._evaluate(taps, caps, mode, value, limits, warm)
				return cache[key]

			def allowed(taps, caps):
				if previous is None:
					return all(r['low'] <= t <= r['high'] for r, t in zip(self.regulators, taps))
				for i, (r, t) in enumerate(zip(self.regulators, taps)):
					moved = abs(t - previous['taps'][i])
					if not r['low'] <= t <= r['high'] or moved > r['maxChange'] or used['taps'][i] + moved > tapLimit:
						return False
				return all(used['caps'][i] + (c != previous['caps'][i]) <= capLimit for i, c in enumerate(caps))

			def reserved(taps, caps):
				"""Spend an operation on the objective only if enough remain to rejoin the reference schedule at the next step and
				follow it to the end of that day. A greedy search could otherwise use a day's operations early and be left
				unable to correct a violation later. Devices whose reference schedule exceeds the limit get no reserve."""
				later = step + 1
				if later >= len(reference):
					return True
				state = dict(taps=taps, caps=caps)
				sameDay = later // perDay == step // perDay
				for key, i, limit in devices:
					if rest[key, i][later] > limit:
						continue
					spent = used[key][i] + (distance(state, previous, key, i) if previous else 0)
					if distance(state, reference[later], key, i) + rest[key, i][later] > (limit - spent if sameDay else limit):
						return False
				return True

			def accept(candidate, metrics, taps, caps):
				return candidate is not None and better(candidate, metrics) and (_corrects(candidate, metrics) or reserved(taps, caps))

			held = previous is not None and time.monotonic() > deadline
			# Start from the last step's settings and, when the limits allow moving to them, the reference schedule's and the
			# feeder's own controls' settings. The first start wins ties, so the violation pass moves only to reduce violations.
			value = round(previous['setting'], 4) if previous and mode != 'none' else (1.0 if mode == 'voltVar' else 0.0)
			starts = [(previous['taps'], previous['caps'])] if previous else [(ref['taps'], ref['caps'])]
			for row in (ref, base):
				if not held and (row['taps'], row['caps']) not in starts and allowed(row['taps'], row['caps']):
					starts.append((row['taps'], row['caps']))
			best = None
			for taps, caps in starts:
				metrics = evaluate(taps, caps, value)
				if metrics is not None and (best is None or better(metrics, best[1])):
					best = ((taps, caps), metrics)
			if best is None:
				raise ValueError(f'OpenDSS did not converge for any starting setting at load multiplier {load:g}.')
			(taps, caps), metrics = best
			# The time limit can also end the search within a step, which keeps the best settings found so far.
			searching = lambda: len(cache) < maxEvaluations and time.monotonic() <= deadline
			while not held and searching():
				improved = False
				for i in range(len(self.capacitors)):
					trial = caps[:i] + (1 - caps[i],) + caps[i + 1:]
					if allowed(taps, trial):
						candidate = evaluate(taps, trial, value)
						if accept(candidate, metrics, taps, trial):
							caps, metrics, improved = trial, candidate, True
				for i in range(len(self.regulators)):
					for direction in (1, -1):
						while searching():
							trial = taps[:i] + (taps[i] + direction,) + taps[i + 1:]
							if not allowed(trial, caps):
								break
							candidate = evaluate(trial, caps, value)
							if not accept(candidate, metrics, trial, caps):
								break
							taps, metrics, improved = trial, candidate, True
				if mode != 'none':
					found, candidate = self._line(lambda x: evaluate(taps, caps, x), low, high, value, objective)
					if candidate is not metrics:
						value, metrics, improved = round(found, 4), candidate, True
				if not improved:
					break
			if previous is not None:
				for i, t in enumerate(taps):
					used['taps'][i] += abs(t - previous['taps'][i])
				for i, c in enumerate(caps):
					used['caps'][i] += c != previous['caps'][i]
			previous = dict(metrics, taps=taps, caps=caps, setting=value if mode != 'none' else None, held=held)
			rows.append(self._track(dict(previous), tracker))
		return rows

	def _line(self, evaluate, low, high, start, objective):
		"""Bounded golden-section search of one continuous setting. Return the start's result unless a setting beats it."""
		best = (start, evaluate(start))
		def score(x):
			metrics = evaluate(x)
			return (math.inf, metrics) if metrics is None else (_score(metrics, objective), metrics)
		a, b = low, high
		c, d = b - _GOLDEN * (b - a), a + _GOLDEN * (b - a)
		fc, fd = score(c), score(d)
		for _ in range(12):
			if fc[0] < fd[0]:
				b, d, fd = d, c, fc
				c = b - _GOLDEN * (b - a)
				fc = score(c)
			else:
				a, c, fc = c, d, fd
				d = a + _GOLDEN * (b - a)
				fd = score(d)
		for x, (_, metrics) in ((low, score(low)), (high, score(high)), (c, fc), (d, fd)):
			if metrics is not None and _improves(metrics, best[1], objective):
				best = (x, metrics)
		return best

	def _summary(self, rows, stepHours, perDay):
		"""Energy, peak, losses and violations over the period, and the operations of each device."""
		def changes(a, b, key, index):
			return abs(a[key][index] - b[key][index]) if key == 'taps' else int(a[key][index] != b[key][index])
		def daily(key, index):
			"""The most operations of one device in one day, counting the change into each day's first step."""
			most = 0
			for start in range(0, len(rows), perDay):
				series = rows[max(0, start - 1):start + perDay]
				most = max(most, sum(changes(a, b, key, index) for a, b in zip(series[1:], series)))
			return most
		ops = {}
		for i, item in enumerate(self.regulators):
			ops['regulator.' + item['name']] = sum(changes(a, b, 'taps', i) for a, b in zip(rows[1:], rows))
		for i, item in enumerate(self.capacitors):
			ops['capacitor.' + item['name']] = sum(changes(a, b, 'caps', i) for a, b in zip(rows[1:], rows))
		return dict(
			energyKWh=sum(row['demand'] for row in rows) * stepHours,
			peakKW=max(row['demand'] for row in rows),
			lossKWh=sum(row['losses'] for row in rows) * stepHours,
			minPU=min(row['minPU'] for row in rows), maxPU=max(row['maxPU'] for row in rows),
			violationSteps=sum(row['violation'] > 1e-7 for row in rows),
			maxLoadingPct=max(row['maxLoading'] for row in rows), overloadSteps=sum(row['maxLoading'] > 100 + 1e-6 for row in rows),
			excessSteps=sum(row['excess'] > 1e-7 for row in rows),
			tapOps=sum(v for k, v in ops.items() if k.startswith('regulator.')),
			capOps=sum(v for k, v in ops.items() if k.startswith('capacitor.')),
			ops=ops,
			maxDailyTapOps=max([daily('taps', i) for i in range(len(self.regulators))] or [0]),
			maxDailyCapOps=max([daily('caps', i) for i in range(len(self.capacitors))] or [0]))

	def _nodes(self, tracker):
		"""The lowest and highest checked voltage over the period, before and after optimization, at each load and at each
		bus with loads, or with busNodes at each bus checked."""
		groups = {}
		for i, (load, bus, _) in enumerate(self.services):
			if load is not None:
				groups.setdefault(('load', load), []).append(i)
			groups.setdefault(('bus', bus), []).append(i)
		return [dict(kind=kind, name=name, **{label + suffix: pick(values[i] for i in members)
				for label, (low, high) in tracker.items() for suffix, pick, values in (('MinPU', min, low), ('MaxPU', max, high))})
			for (kind, name), members in groups.items()]
