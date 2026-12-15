"""OpenDSS harmonic distortion, short-circuit duty and protective device coordination screening."""
from collections import defaultdict
import csv
from itertools import combinations
import json
import math
import re
from pathlib import Path
import tempfile

import networkx as nx
import numpy as np
import opendssdirect as dss

from omf.models import __neoMetaModel__ as meta
from omf.models.__neoMetaModel__ import *
from omf.solvers.opendss.flexibility import circuit_commands

modelName, template = meta.metadata(__file__)
feederEngine = 'OpenDSS'
hidden = False
tooltip = 'Screen bus voltage distortion, PCC current distortion, fault current and protective device coordination on an OpenDSS feeder.'
ORDERS = (3, 5, 7, 11, 13)
FIELDS = {
	'dutyKA': ('Interrupting rating (kA)', 5, .001, 1000, False),
	'margin': ('Time margin (ms)', 20, 0, 10000, False),
	'thdLimit': ('Voltage THD limit (%)', 5, .01, 100, False),
	**{f'h{n}': (f'Order {n} current (%)', default, 0, 100, False)
		for n, default in zip(ORDERS, [3, 5, 4, 1, .5])}
}
template.globals = dict(template.globals, qualityFields=FIELDS)
CURVE = ['current_A', 'fast_clear_s', 'fuse_melt_s', 'fuse_clear_s', 'slow_trip_s']
SPECTRA = ['target'] + [f'h{n}' for n in ORDERS]
OUTPUTS = ('output_deviceDuty.csv', 'output_busScreen.csv', 'output_coordination.csv')
# Listed upstream first, for devices that watch the same element.
DEVICES = {'relay': 'Relay', 'recloser': 'Recloser', 'fuse': 'Fuse', 'swtcontrol': 'Switch control'}
_SETTINGS = {
	'relay': ('MonitoredObj', 'MonitoredTerm', 'Type', 'PhaseCurve', 'GroundCurve', 'PhaseTrip', 'GroundTrip', 'TDPhase', 'TDGround',
		'PhaseInst', 'GroundInst', 'Delay', 'BreakerTime'),
	'recloser': ('MonitoredObj', 'MonitoredTerm', 'PhaseFast', 'PhaseDelayed', 'GroundFast', 'GroundDelayed', 'PhaseTrip', 'GroundTrip',
		'PhaseInst', 'GroundInst', 'TDPhFast', 'TDPhDelayed', 'TDGrFast', 'TDGrDelayed', 'NumFast', 'Shots', 'Delay'),
	'fuse': ('MonitoredObj', 'MonitoredTerm', 'FuseCurve', 'RatedCurrent', 'Delay'),
	'swtcontrol': ('SwitchedObj',),
}
_NOT_OVERCURRENT = frozenset({'voltage', 'reversepower', '47', 'generic'})
_CURVES = {'relay': ('phasecurve', 'groundcurve'), 'recloser': ('phasefast', 'phasedelayed', 'groundfast', 'grounddelayed'),
	'fuse': ('fusecurve',), 'swtcontrol': ()}
# OpenDSS creates these curves in every circuit. Their points are generic, not manufacturer data, so a device
# that names one is only checked when the feeder defines the curve itself (or it is an IEEE C37.112 curve below).
_OPENDSS_CURVES = frozenset('a d tlink klink uv1547 ov1547 mod_inv very_inv ext_inv definite'.split())
# IEEE Std C37.112-1996, Table 1: t = TD * (A / (M**p - 1) + B) for M = I / pickup > 1. C37.112-2018 superseded the
# 1996 edition; these are the 1996 constants, taken from a manufacturer's reproduction of its table.
# OpenDSS's own mod_inv, very_inv and ext_inv curves are samples of these equations at TD = 1.
C37112 = {
	'mod_inv': ('IEEE C37.112 moderately inverse', 0.0515, 0.1140, 0.02),
	'very_inv': ('IEEE C37.112 very inverse', 19.61, 0.491, 2.0),
	'ext_inv': ('IEEE C37.112 extremely inverse', 28.2, 0.1217, 2.0),
}
# IEEE Std 519-2022 Table 1: highest nominal bus kV (line to line), individual harmonic %, THD %.
VOLTAGE_LIMITS = ((1.0, 5.0, 8.0), (69.0, 3.0, 5.0), (161.0, 1.5, 2.5), (math.inf, 1.0, 1.5))
# IEEE Std 519-2022 current distortion limits by highest nominal PCC kV (line to line): Table 2 for 120 V through
# 69 kV, Table 3 above 69 kV through 161 kV and Table 4 above 161 kV. Each row is the ISC/IL upper bound, band and
# limits in % of IL for 2<=h<11, 11<=h<17, 17<=h<23, 23<=h<35 and 35<=h<=50, then TDD. Odd orders; this model has
# no even ones. Tables 3 and 4 are as reproduced, with Table 2, in the PacifiCorp Engineering Handbook 1C.4.1
# (2024), Table 3, which states that its limits are those of IEEE 519; check them against the standard.
CURRENT_LIMITS = (
	(69.0, 'Table 2', (
		(20, 'below 20', (4.0, 2.0, 1.5, 0.6, 0.3), 5.0),
		(50, '20 to 50', (7.0, 3.5, 2.5, 1.0, 0.5), 8.0),
		(100, '50 to 100', (10.0, 4.5, 4.0, 1.5, 0.7), 12.0),
		(1000, '100 to 1000', (12.0, 5.5, 5.0, 2.0, 1.0), 15.0),
		(math.inf, '1000 and above', (15.0, 7.0, 6.0, 2.5, 1.4), 20.0))),
	(161.0, 'Table 3', (
		(20, 'below 20', (2.0, 1.0, 0.75, 0.3, 0.15), 2.5),
		(50, '20 to 50', (3.5, 1.75, 1.25, 0.5, 0.25), 4.0),
		(100, '50 to 100', (5.0, 2.25, 2.0, 0.75, 0.35), 6.0),
		(1000, '100 to 1000', (6.0, 2.75, 2.5, 1.0, 0.5), 7.5),
		(math.inf, '1000 and above', (7.5, 3.5, 3.0, 1.25, 0.7), 10.0))),
	(math.inf, 'Table 4', (
		(25, 'below 25', (1.0, 0.5, 0.38, 0.15, 0.1), 1.5),
		(50, '25 to 50', (2.0, 1.0, 0.75, 0.3, 0.15), 2.5),
		(math.inf, '50 and above', (3.0, 1.5, 1.15, 0.45, 0.22), 3.75))),
)
_BANDS = (11, 17, 23, 35, 51)
ROWS_SHOWN = 500


def new(modelDir):
	"""Create a study with an IEEE feeder and illustrative device curves."""
	inputs = {k: str(v[1]) for k, v in FIELDS.items()}
	inputs.update(modelType=modelName, feederName1='ieee37.dss', bus='735',
		curveDataFileName='input_curves.csv', curveUIDisplay='input_curves.csv',
		studyBuses='', pccBuses='', pccDemandA='', spectraDataFileName='input_spectra.csv', spectraUIDisplay='')
	if not meta.new(modelDir, inputs, files={'curveDataFileName': 'protection/fuse-recloser-time-current-curves.csv'}):
		return False
	feeder = 'ieee37.dss.omd'
	omd = json.loads(Path(meta._omfDir, 'static', 'publicFeeders', feeder).read_text())
	_exampleDevices(omd['tree'])
	Path(modelDir, feeder).write_text(json.dumps(omd, indent=4))
	return True


def _exampleDevices(tree):
	"""Add an illustrative relay, recloser and two fuses to IEEE 37, which has none.
	The recloser and fuse points are the example time-current CSV on a 100 A base. An OpenDSS fuse has one curve, so the
	fuses use the minimum melt column with no Delay and their total clearing equals minimum melt. The relay uses the
	IEEE C37.112 very inverse equation. None of the settings come from a real feeder."""
	with Path(meta._omfDir, 'static', 'examples', 'protection', 'fuse-recloser-time-current-curves.csv').open() as f:
		rows = [[float(v) for v in row] for row in list(csv.reader(f))[1:]]
	def points(column):
		return '(' + ' '.join(f'{row[column]:g}' for row in rows) + ')'
	multiples = '(' + ' '.join(f'{row[0] / 100:g}' for row in rows) + ')'
	objects = [dict(object='tcc_curve', name=f'example_{name}', npts=str(len(rows)), c_array=multiples, t_array=points(column))
		for name, column in (('fast', 1), ('fuse', 2), ('slow', 4))]
	objects += [
		dict(object='relay', name='feeder_head', monitoredobj='line.l35', monitoredterm='1', type='current',
			phasecurve='very_inv', phasetrip='600', tdphase='1'),
		dict(object='recloser', name='r710', monitoredobj='line.l30', monitoredterm='1', phasefast='example_fast',
			phasedelayed='example_slow', phasetrip='100', numfast='1', shots='4'),
		dict(object='fuse', name='f735', monitoredobj='line.l18', monitoredterm='1', fusecurve='example_fuse', ratedcurrent='100'),
		dict(object='fuse', name='f736', monitoredobj='line.l19', monitoredterm='1', fusecurve='example_fuse', ratedcurrent='100'),
	]
	key = max(int(k) for k in tree) + 1
	for i, ob in enumerate(objects):
		tree[str(key + i)] = ob


def _studyCsv(root, name, what, required=True):
	if (not isinstance(name, str) or Path(name).name != name or '\\' in name or not name.lower().endswith('.csv')
			or name.casefold() in {o.casefold() for o in OUTPUTS}):
		raise ValueError(f'Select {what} CSV in the study folder.')
	path = root / name
	if not required and not path.exists() and not path.is_symlink():
		return None
	if path.is_symlink() or not path.is_file():
		raise ValueError(f'Select {what} CSV in the study folder.')
	return path


def _curves(root, name):
	path = _studyCsv(root, name, 'a time-current')
	values = []
	with path.open(encoding='utf-8-sig', newline='') as stream:
		reader = csv.reader(stream, strict=True)
		if next(reader, []) != CURVE:
			raise ValueError('Expected ' + ','.join(CURVE))
		for i, row in enumerate(reader, 2):
			try:
				point = [float(v) for v in row]
			except ValueError:
				raise ValueError(f'Check numeric curve values on line {i}.') from None
			if (len(point) != 5 or not all(0 < v <= 1e9 for v in point) or point[2] > point[3]
					or (values and point[0] <= values[-1][0])):
				raise ValueError(f'Curve row {i} needs positive times, strictly increasing current and melt time at or before clearing.')
			values.append(point)
			if len(values) > 2000:
				raise ValueError('Use no more than 2,000 curve points.')
	if len(values) < 2:
		raise ValueError('Provide at least two time-current points.')
	return np.array(values)


def _spectra(root, name):
	"""Optional current spectra by load or bus. Without a file every load uses the order fields."""
	path = _studyCsv(root, name, 'a harmonic spectra', required=False) if name not in (None, '') else None
	if path is None:
		return []  # None chosen, or cleared in the file chooser.
	rows, seen = [], set()
	with path.open(encoding='utf-8-sig', newline='') as stream:
		reader = csv.reader(stream, strict=True)
		if [h.strip().lower() for h in next(reader, [])] != SPECTRA:
			raise ValueError('Expected spectra columns ' + ','.join(SPECTRA))
		for i, row in enumerate(reader, 2):
			if not any(cell.strip() for cell in row):
				continue
			kind, _, target = row[0].strip().lower().partition('.')
			try:
				values = [float(v) for v in row[1:]]
			except ValueError:
				raise ValueError(f'Check numeric spectra values on line {i}.') from None
			if len(row) != len(SPECTRA) or kind not in ('load', 'bus') or not target or not all(0 <= v <= 100 for v in values):
				raise ValueError(f'Spectra row {i} needs a target such as load.name or bus.name and five percentages from 0 to 100.')
			if (kind, target) in seen:
				raise ValueError(f'Spectra row {i} repeats {kind}.{target}.')
			seen.add((kind, target))
			rows.append((kind, target, values))
			if len(rows) > 10000:
				raise ValueError('Use no more than 10,000 spectra rows.')
	return rows


def _names(text, what):
	"""Bus names separated by commas or spaces."""
	if not isinstance(text, str) or '\x00' in text or len(text) > 200000:
		raise ValueError(f'Enter {what} names separated by commas.')
	return [n.lower() for n in re.split(r'[\s,]+', text.strip()) if n]


def _amps(text):
	"""Maximum demand currents separated by commas, or none to derive them from the loads."""
	if not isinstance(text, str) or not text.strip():
		return []
	try:
		values = [float(v) for v in re.split(r'[\s,]+', text.strip())]
	except ValueError:
		raise ValueError('Enter PCC maximum demand currents in amps separated by commas, or leave them blank.') from None
	if not all(0 < v < 1e7 for v in values):
		raise ValueError('PCC maximum demand currents must be positive amps.')
	return values


def _coordinate(amps, curve, margin):
	"""Use both fast total clearing and delayed tripping. Never extrapolate a device curve."""
	if amps < curve[0, 0] or amps > curve[-1, 0]:
		return dict(fastGap=None, slowGap=None, saving='Outside curve', backup='Outside curve')
	fast, melt, clear, slow = (float(np.exp(np.interp(math.log(amps), np.log(curve[:, 0]), np.log(times))))
		for times in curve.T[1:])
	a, b = 1000 * (melt - fast), 1000 * (slow - clear)
	def flag(gap):
		return 'Meets margin' if gap > 1e-9 and gap + 1e-9 >= margin else 'Review'
	return dict(fastGap=a, slowGap=b, saving=flag(a), backup=flag(b))


def _complex(values):
	if not values or len(values) % 2 or not np.isfinite(values).all():
		raise ValueError('OpenDSS returned invalid bus data.')
	return np.array(values[::2]) + 1j*np.array(values[1::2])


def _faults(nodes, voltage, shorted, z):
	"""Use phase nodes only. Ground is the reference for the single-line fault."""
	n = len(nodes)
	if len(z) != n*n or min(len(voltage), len(shorted)) != n:
		raise ValueError('No short-circuit equivalent for this bus.')
	matrix = z.reshape((n, n), order='F')
	indices = [i for i, node in enumerate(nodes) if node in (1, 2, 3)]
	def current(delta, impedance):
		if not abs(impedance) > 0:
			raise ValueError('Bus equivalent has zero fault impedance.')
		return float(abs(delta / impedance))
	result = {f'{nodes[i]}–ground': current(voltage[i], matrix[i, i]) for i in indices}
	for i, j in combinations(indices, 2):
		impedance = matrix[i,i] + matrix[j,j] - matrix[i,j] - matrix[j,i]
		result[f'{nodes[i]}–{nodes[j]}'] = current(voltage[i] - voltage[j], impedance)
	if len(indices) == n == 3:
		result['Three-phase to ground (max)'] = float(max(abs(shorted)))
	if not result or not all(math.isfinite(v) for v in result.values()):
		raise ValueError('The selected bus needs a finite phase fault solution.')
	return result


def _voltageLimits(kv):
	"""IEEE 519-2022 Table 1 (individual %, THD %) for a nominal line-to-line bus voltage in kV."""
	kv = round(kv, 6)  # A base derived as kVBase * sqrt(3) can land a hair above a class boundary.
	return next((individual, thd) for top, individual, thd in VOLTAGE_LIMITS if kv <= top)


def _currentLimits(ratio, kv):
	"""IEEE 519-2022 Table 2, 3 or 4 limits by order and TDD, or None below 120 V."""
	kv = round(kv, 6)
	if kv < .12 or not ratio > 0:
		return None
	table, rows = next((table, rows) for top, table, rows in CURRENT_LIMITS if kv <= top)
	_, band, limits, tdd = next(row for row in rows if ratio < row[0])
	return dict(table=table, band=band, tdd=tdd,
		orders={n: limits[next(i for i, top in enumerate(_BANDS) if n < top)] for n in ORDERS})


def _percent(components, reference):
	"""Root sum square of harmonic magnitudes as a percentage of a reference: the fundamental for THD, IL for TDD."""
	return math.hypot(*components) * 100 / reference


def _curveTime(curve, multiple):
	"""Seconds at a multiple of pickup: infinite below pickup, None beyond the last point (never extrapolated)."""
	if 'equation' in curve:
		a, b, p = curve['equation']
		return math.inf if multiple <= 1 else a / (multiple**p - 1) + b
	c, t = curve['points']
	if multiple < c[0]:
		return math.inf
	if multiple > c[-1]:
		return None
	return float(np.exp(np.interp(math.log(multiple), np.log(c), np.log(t))))


def _soonest(*times):
	"""The first of several element times. Unknown (None) if any is unknown; infinite if none operates."""
	return None if any(t is None for t in times) else min(times, default=math.inf)


def _element(curve, pickup, dial, amps):
	if curve is None or not pickup > 0:
		return math.inf
	t = _curveTime(curve, amps / pickup)
	return t if t is None or math.isinf(t) else dial * t


def _later(time, delay):
	return time if time is None or math.isinf(time) else time + delay


def _times(device, amps, ground):
	"""Operating times in seconds for a fault current through the device, following the OpenDSS property
	definitions: curve multiples of the pickup (RatedCurrent, PhaseTrip, GroundTrip), time dials that scale the
	curve time, Delay added to fuse and recloser times, BreakerTime added to relay times, and instantaneous
	trips at 0.01 s. Ground elements see the fault current only for a phase-to-ground fault.
	backup: time as the upstream device; clear: time to clear as the downstream device; first: first trip."""
	s, c, kind = device['settings'], device['curves'], device['kind']
	inst = [s.get('phaseinst', 0)] + ([s.get('groundinst', 0)] if ground else [])
	instant = any(0 < pickup <= amps for pickup in inst)
	if kind == 'fuse':
		melt = _element(c['fusecurve'], s['ratedcurrent'], 1, amps)
		clear = _later(melt, s['delay'])
		return dict(backup=melt, clear=clear, first=melt, melt=melt)
	if kind == 'relay':
		t = _soonest(_element(c['phasecurve'], s['phasetrip'], s['tdphase'], amps),
			*([_element(c['groundcurve'], s['groundtrip'], s['tdground'], amps)] if ground else []))
		if instant:  # Delay is zero: definite-time relays are not modeled.
			t = .01 if t is None else min(t, .01)
		t = _later(t, s['breakertime'])
		return dict(backup=t, clear=t, first=t)
	def trip(curve):
		times = [_element(c[f'phase{curve}'], s['phasetrip'], s[f'tdph{curve}'], amps)]
		if ground:
			times.append(_element(c[f'ground{curve}'], s['groundtrip'], s[f'tdgr{curve}'], amps))
		return _soonest(*times)
	fast, slow = trip('fast'), trip('delayed')
	first = fast if s['numfast'] >= 1 else slow
	last = slow if s['shots'] > s['numfast'] else fast
	if instant:
		first = .01 if first is None else min(first, .01)
	first, last = _later(first, s['delay']), _later(last, s['delay'])
	return dict(backup=last, clear=last, first=first)


def _check(label, later, sooner, margin, names):
	"""The sooner device must operate at least margin ms before the later one."""
	if later is None or sooner is None:
		return dict(check=label, gap=None, status='Outside curve', note='Fault current beyond a curve\'s last point')
	if math.isinf(sooner):
		if math.isinf(later):
			return dict(check=label, gap=None, status='Not applicable', note='Neither device operates')
		return dict(check=label, gap=None, status='Review', note=f'{names[1]} does not operate but {names[0]} does')
	if math.isinf(later):
		return dict(check=label, gap=None, status='Meets margin', note=f'{names[0]} does not operate')
	gap = 1000 * (later - sooner)
	return dict(check=label, gap=gap, status='Meets margin' if gap > 1e-9 and gap + 1e-9 >= margin else 'Review', note='')


def _pairChecks(up, down, upFault, downFault, margin):
	"""Recloser over fuse: fuse saving (fast trip before minimum melt) and backup (delayed trip after the fuse
	clears). Any other pair: the downstream device clears before the upstream device operates.
	Each fault is the (amps, phase-to-ground) that the device sees."""
	if up['problem'] or down['problem']:
		return [dict(check='Coordination', gap=None, status='No curve data', note=up['problem'] or down['problem'])]
	u, d = _times(up, *upFault), _times(down, *downFault)
	if up['kind'] == 'recloser' and down['kind'] == 'fuse':
		return [_check('Fuse saving', d['melt'], u['first'], margin, (down['name'], up['name'] + ' fast trip')),
			_check('Fuse backup', u['backup'], d['clear'], margin, (up['name'], down['name']))]
	return [_check('Selectivity', u['backup'], d['clear'], margin, (up['name'], down['name']))]


_SEVERITY = {'Review': 0, 'No curve data': 1, 'Outside curve': 2, 'Meets margin': 3, 'Not applicable': 4}


def _worst(results):
	return min(results, key=lambda r: (_SEVERITY[r['status']], math.inf if r['gap'] is None else r['gap']))


def _isGround(label):
	return label.endswith('–ground')


def _bus(name):
	return name.split('.')[0].lower()


def _number(value, label):
	try:
		number = float(value)
	except (TypeError, ValueError):
		raise ValueError(f'{label} must be a number.') from None
	if not math.isfinite(number) or number < 0:
		raise ValueError(f'{label} must be a nonnegative number.')
	return number


def _readCurve(ctx, name, defined):
	"""A curve the feeder defines, an IEEE C37.112 equation, or the reason the device cannot be checked."""
	if name in defined:
		if not re.fullmatch(r'[\w-]+', name):
			return None, f'Curve {name} needs a plain name.'
		arrays = []
		for prop in ('c_array', 't_array'):
			ctx.Text.Command(f'? tcc_curve.{name}.{prop}')
			arrays.append([float(v) for v in re.findall(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?', ctx.Text.Result())])
		c, t = arrays
		if (len(c) < 2 or len(c) != len(t) or not all(v > 0 and math.isfinite(v) for v in c + t)
				or any(b <= a for a, b in zip(c, c[1:]))):
			return None, f'Curve {name} needs two or more points with positive times and increasing currents.'
		return dict(name=name, source='Feeder TCC_Curve', points=(np.array(c), np.array(t))), None
	if name in C37112:
		label, *equation = C37112[name]
		return dict(name=name, source=label, equation=tuple(equation)), None
	if name in _OPENDSS_CURVES:
		return None, f'Curve {name} is an OpenDSS default with generic points. Define it in the feeder from manufacturer data.'
	return None, f'Curve {name} is not defined in the feeder.'


def _devices(ctx, defined):
	"""Every fuse, recloser, relay and switch control in the compiled circuit, with its settings and curves."""
	devices = []
	for kind, label in DEVICES.items():
		ctx.Circuit.SetActiveClass(kind)
		for name in ctx.ActiveClass.AllNames():
			ctx.Circuit.SetActiveElement(f'{kind}.{name}')
			raw = {p.lower(): ctx.Properties.Value(p).strip() for p in _SETTINGS[kind]}
			device = dict(name=f'{kind}.{name.lower()}', kind=kind, label=label, enabled=bool(ctx.CktElement.Enabled()),
				element=(raw.pop('monitoredobj', '') or raw.pop('switchedobj', '')).lower(), settings={}, curves={}, problem=None,
				overcurrent=True)
			problems = []
			if kind == 'swtcontrol':
				device['overcurrent'] = False
				problems.append('Switch controls have no time-current curve.')
			elif kind == 'relay' and raw['type'].lower() != 'current':
				# Voltage, reverse power and negative-sequence voltage relays do not clear faults by overcurrent, so
				# they take no part in the pairs. Other relay types (46, distance, TD21, DOC) do, but are not modeled.
				device['overcurrent'] = raw['type'].lower() not in _NOT_OVERCURRENT
				problems.append(f'{raw["type"]} relays are not modeled; only time-overcurrent (Type=Current) relays are.')
			else:
				for key, value in raw.items():
					if key in _CURVES[kind] or key == 'type':
						continue
					try:
						device['settings'][key] = _number(value, f'{device["name"]} {key}')
					except ValueError as error:
						problems.append(str(error))
				if kind == 'relay' and device['settings'].get('delay', 0) > 0:
					problems.append('Definite-time relays (Delay above 0) are not modeled.')
				for key in _CURVES[kind]:
					curveName = raw[key].lower()
					if not curveName:
						device['curves'][key] = None
						continue
					curve, problem = _readCurve(ctx, curveName, defined)
					device['curves'][key] = curve
					if problem:
						problems.append(problem)
				if not problems and not any(device['curves'].values()) and not device['settings'].get('phaseinst'):
					problems.append('No time-current curve is set.')
			device['problem'] = ' '.join(problems) or None
			devices.append(device)
	return devices


def _isOpen(ctx):
	phases = ctx.CktElement.NumPhases()
	return any(all(ctx.CktElement.IsOpen(term, phase) for phase in range(1, phases + 1))
		for term in range(1, ctx.CktElement.NumTerminals() + 1))


def _topology(ctx, devices):
	"""Orient enabled, closed series elements away from the main source and place each device on its element.
	Returns the devices on the path from the source to each bus (upstream first) and any warnings."""
	graph, warnings = nx.Graph(), []
	graph.add_nodes_from(_bus(b) for b in ctx.Circuit.AllBusNames())
	sources = []
	index = ctx.Vsources.First()
	while index:
		sources.append(_bus(ctx.CktElement.BusNames()[0]))
		index = ctx.Vsources.Next()
	if not sources:
		raise ValueError('The circuit needs a voltage source.')
	if len(sources) > 1:
		warnings.append(f'The circuit has {len(sources)} voltage sources. Paths start at {sources[0]}, and the coordination '
			'check assumes all fault current comes from it.')
	edges = {}
	index = ctx.PDElements.First()
	while index:
		name = ctx.PDElements.Name().lower()
		terminals = [_bus(b) for b in ctx.CktElement.BusNames()]
		if not ctx.PDElements.IsShunt() and not _isOpen(ctx):
			for other in dict.fromkeys(terminals[1:]):
				if other != terminals[0]:
					graph.add_edge(terminals[0], other)
					edges.setdefault(name, (terminals[0], other))
		index = ctx.PDElements.Next()
	loops = graph.number_of_edges() - graph.number_of_nodes() + nx.number_connected_components(graph)
	if loops:
		warnings.append(f'The circuit has {loops} loop(s). Paths follow the fewest elements from the source.')
	parents = dict(nx.bfs_predecessors(graph, sources[0]))
	order = [sources[0]] + list(parents)
	at = defaultdict(list)
	for i, device in enumerate(devices):
		device.update(bus=None, upstream=None, downstream=0)
		edge = edges.get(device['element'])
		if not device['enabled']:
			device['problem'] = 'Disabled in the feeder.'
		elif edge is None:
			device['problem'] = (device['problem'] or '') + ' Its element is missing, open or not a series element.'
		elif parents.get(edge[1]) == edge[0] or parents.get(edge[0]) == edge[1]:
			child = edge[1] if parents.get(edge[1]) == edge[0] else edge[0]
			device['bus'] = parents[child]
			at[child].append(i)
		else:
			device['problem'] = (device['problem'] or '') + ' Its element closes a loop and is off every source path.'
	paths = {sources[0]: []}
	for bus in order[1:]:
		here = sorted(at[bus], key=lambda i: (list(DEVICES).index(devices[i]['kind']), devices[i]['name']))
		paths[bus] = paths[parents[bus]] + here
	for path in paths.values():
		for i in path:
			devices[i]['downstream'] += 1
		for up, down in zip(path, path[1:]):
			devices[down]['upstream'] = devices[up]['name']
	for device in devices:
		device['problem'] = device['problem'].strip() if device['problem'] else None
	unreached = len(graph) - len(paths)
	if unreached:
		warnings.append(f'{unreached} bus(es) have no closed path to the source and are not traced.')
	return paths, warnings


def _loadCurrents(ctx, buses):
	"""Sum of load terminal currents at each bus by phase node."""
	total = {b: defaultdict(complex) for b in buses}
	index = ctx.Loads.First()
	while index:
		bus = _bus(ctx.CktElement.BusNames()[0])
		if bus in total:
			count = ctx.CktElement.NumConductors()
			for node, current in zip(ctx.CktElement.NodeOrder()[:count], _complex(ctx.CktElement.Currents()[:2 * count])):
				if node in (1, 2, 3):
					total[bus][node] += current
		index = ctx.Loads.Next()
	return total


def _assignSpectra(ctx, ratings, spectra):
	"""All loads take the order fields unless a spectra row names the load or its bus."""
	def spectrum(name, values):
		mags = ' '.join(repr(float(v)) for v in values)
		ctx.Text.Command(f'new spectrum.{name} numharm=6 harmonic=(1 3 5 7 11 13) %mag=(100 {mags}) angle=(0 0 0 0 0 0)')
	spectrum('omfquality', [ratings[f'h{n}'] for n in ORDERS])
	ctx.Text.Command('batchedit load..* spectrum=omfquality')
	loads = {}
	index = ctx.Loads.First()
	while index:
		loads[ctx.Loads.Name().lower()] = _bus(ctx.CktElement.BusNames()[0])
		index = ctx.Loads.Next()
	unknown = [f'{kind}.{target}' for kind, target, _ in spectra
		if target not in (loads if kind == 'load' else set(loads.values()))]
	if unknown:
		raise ValueError('Harmonic spectra name loads or load buses not in the circuit: ' + ', '.join(unknown[:5]))
	chosen = {}
	for i, (kind, target, values) in enumerate(spectra):
		spectrum(f'omfquality{i}', values)
		for load, bus in loads.items():
			if (kind == 'load' and load == target) or (kind == 'bus' and bus == target and chosen.get(load, ('bus',))[0] == 'bus'):
				chosen[load] = (kind, i)
	for load, (_, i) in chosen.items():
		ctx.Circuit.SetActiveElement(f'Load.{load}')
		ctx.Properties.Value('spectrum', f'omfquality{i}')
	return len(chosen)


def _circuit(commands, scratch):
	ctx = dss.NewContext()
	ctx.Basic.AllowChangeDir(False)
	ctx.Basic.DataPath(str(scratch))
	ctx.Text.Commands(commands)
	return ctx


def _voltageBases(commands, scratch):
	"""Line-to-line kV base of each bus, or None. The bases set the IEEE 519 voltage class of each bus and PCC and the
	nominal voltage at each device. They come from a separate copy of the circuit: run in the solving circuit,
	calcvoltagebases changes how later snapshot solutions converge (on IEEE 37, those after each harmonic solution take 3
	iterations instead of 4). That moves the harmonic voltages and fault currents within the solver tolerance, by up to
	4.3e-4 of their values on IEEE 37, so a study saved before multi-bus screening would not repeat its results."""
	ctx = _circuit(commands, scratch)
	ctx.Text.Command('calcvoltagebases')
	kv = {}
	for name in ctx.Circuit.AllBusNames():
		ctx.Circuit.SetActiveBus(name)
		kv[_bus(name)] = ctx.Bus.kVBase() * math.sqrt(3) if ctx.Bus.kVBase() > 0 else None
	# Dropping an OpenDSS context does not free its circuit, so clear the copy.
	ctx.Text.Command('clear')
	return kv


def _solve(commands, bus, ratings, scratch, options, defined):
	bases = _voltageBases(commands, scratch)
	ctx = _circuit(commands, scratch)
	# Finding buses and tracing devices need the bus list before the first solution. Unlike calcvoltagebases, building
	# it leaves the snapshot, harmonic and fault solutions as they were before multi-bus screening.
	ctx.Text.Command('makebuslist')
	if ctx.Circuit.SetActiveBus(bus) < 0 or ctx.Bus.Name().casefold() != bus.casefold():
		raise ValueError('Select a bus by its OpenDSS name, without phase suffixes.')
	allBuses = [_bus(b) for b in ctx.Circuit.AllBusNames()]
	for what in ('studyBuses', 'pcc'):
		unknown = [b for b in options[what] if b not in allBuses]
		if unknown:
			raise ValueError(f'These {"study" if what == "studyBuses" else "PCC"} buses are not in the circuit: ' + ', '.join(unknown[:5]))
	selected = list(dict.fromkeys(options['studyBuses'])) or allBuses
	devices = _devices(ctx, defined)
	paths, warnings = _topology(ctx, devices)
	# Only the settings are needed. Disabled devices cannot operate during the solutions below.
	for kind in DEVICES:
		ctx.Circuit.SetActiveClass(kind)
		if ctx.ActiveClass.Count():
			ctx.Text.Command(f'batchedit {kind}..* enabled=no')
	spectraLoads = _assignSpectra(ctx, ratings, options['spectra'])
	ctx.Text.Commands('set mode=snapshot maxiterations=100 maxcontroliter=250\nsolve')
	frequency = ctx.Solution.Frequency()
	ctx.Circuit.SetActiveBus(bus)
	nodes = ctx.Bus.Nodes()
	def read():
		if not ctx.Solution.Converged():
			raise ValueError('OpenDSS did not converge. Check the feeder and source.')
		ctx.Circuit.SetActiveBus(bus)
		if ctx.Bus.Nodes() != nodes:
			raise ValueError('Bus terminals changed during the study.')
		return _complex(ctx.Bus.Voltages())
	def network():
		return _complex(ctx.Circuit.AllBusVolts()), _loadCurrents(ctx, options['pcc'])
	base = read()
	nodeNames = ctx.Circuit.AllNodeNames()
	baseNetwork = network()
	for device in devices:
		device['loadAmps'] = device['kv'] = None
		if device['element'] and ctx.Circuit.SetActiveElement(device['element']) >= 0:
			# Current and nominal voltage at the monitored terminal.
			term = min(max(int(device['settings'].get('monitoredterm', 1)), 1), ctx.CktElement.NumTerminals())
			phases, count = ctx.CktElement.NumPhases(), ctx.CktElement.NumConductors()
			start = 2 * count * (term - 1)
			device['loadAmps'] = max(ctx.CktElement.CurrentsMagAng()[start:start + 2 * phases:2], default=None)
			device['terminal'] = _bus(ctx.CktElement.BusNames()[term - 1])
	terms = {str(node): (i, None) for i, node in enumerate(nodes) if node in (1, 2, 3)}
	for i, j in combinations([v[0] for v in terms.values()], 2):
		terms[f'{nodes[i]}–{nodes[j]}'] = (i, j)
	def magnitudes(phasors):
		return {label: float(abs(phasors[i] - (0 if j is None else phasors[j]))) for label, (i, j) in terms.items()}
	fundamental = magnitudes(base)
	if not terms or max(fundamental.values()) < 1:
		raise ValueError('Select an energized bus with at least one phase.')
	harmonics, harmonicNetwork = [], []
	for order in ORDERS:
		ctx.Text.Commands(f'set mode=harmonic\nset harmonics=({order})\nsolve')
		if not math.isclose(ctx.Solution.Frequency(), frequency*order):
			raise ValueError('The requested harmonic was not solved.')
		harmonics.append(magnitudes(read()))
		harmonicNetwork.append(network())
		ctx.Text.Commands('set mode=snapshot\nsolve')
		read()
	voltages = []
	for label, volts in fundamental.items():
		parts = [h[label] for h in harmonics]
		thd = math.hypot(*parts)*100/volts if volts > 1e-6 else None
		voltages.append(dict(phase=label, volts=volts, components=parts, thd=thd,
			status='No reference' if thd is None else 'Review' if thd > ratings['thdLimit'] else 'Within limit'))
	ctx.Text.Commands('set mode=faultstudy\nsolve')
	read()
	faults = _faults(nodes, _complex(ctx.Bus.Voc()), _complex(ctx.Bus.Isc()), _complex(ctx.Bus.ZscMatrix()))
	busFaults, kv = {}, {name: bases.get(name) for name in allBuses}
	for device in devices:
		device['kv'] = kv.get(device.pop('terminal', None))
	for name in dict.fromkeys(selected + options['pcc']):
		ctx.Circuit.SetActiveBus(name)
		try:
			busFaults[name] = _faults(ctx.Bus.Nodes(), _complex(ctx.Bus.Voc()), _complex(ctx.Bus.Isc()), _complex(ctx.Bus.ZscMatrix()))
		except ValueError:
			busFaults[name] = None
	return dict(frequency=frequency, voltages=voltages, faults=faults, devices=devices, paths=paths, warnings=warnings,
		selected=selected, busFaults=busFaults, kv=kv, nodeNames=nodeNames, network=(baseNetwork, harmonicNetwork),
		spectraLoads=spectraLoads)


def _busDistortion(names, base, harmonics):
	"""Largest THD and individual harmonic (% of fundamental) at each bus, over phase-to-ground and
	phase-to-phase voltages with at least 1 V at the fundamental."""
	index = defaultdict(dict)
	for i, name in enumerate(names):
		bus, _, node = name.rpartition('.')
		if node in ('1', '2', '3'):
			index[bus.lower()][int(node)] = i
	result = {}
	for bus, nodes in index.items():
		thd = individual = None
		for i, j in [(i, None) for i in nodes.values()] + list(combinations(nodes.values(), 2)):
			def magnitude(volts):
				return abs(volts[i] - (0 if j is None else volts[j]))
			fundamental = magnitude(base)
			if fundamental < 1:
				continue
			parts = [magnitude(h) for h in harmonics]
			thd = max(thd or 0, _percent(parts, fundamental))
			individual = max(individual or 0, max(parts) * 100 / fundamental)
		result[bus] = (thd, individual)
	return result


def _seen(device, label, amps, kv):
	"""Fault current and ground element pickup at a device. A radial path from one source carries the whole fault
	current. Across a transformer it scales with the nominal voltage ratio, and ground elements are not credited
	because a delta winding blocks zero-sequence current."""
	if device.get('kv') and kv and abs(device['kv'] - kv) > .01 * kv:
		return amps * kv / device['kv'], False
	return amps, _isGround(label)


def _protection(study, margin, display):
	"""Coordination of each adjacent device pair on the path to each selected bus, at each fault type there."""
	devices, buses, pairs = study['devices'], {}, []
	for bus in study['selected']:
		kv = study['kv'].get(bus)
		path, faults = study['paths'].get(bus), study['busFaults'].get(bus)
		row = dict(path=[devices[i]['name'] for i in path or []], status=None, gap=None, pair=None, missed=[])
		buses[bus] = row
		if path is None:
			row['status'] = 'No source path'
			continue
		if not faults:
			row['status'] = 'No fault data'
			continue
		# Switch controls and relays that do not respond to fault overcurrent are traced but have no curve to coordinate,
		# so the devices on either side of them form the pair.
		path = [i for i in path if devices[i]['overcurrent']]
		if not path:
			row['status'] = 'No devices'
			continue
		nearest = devices[path[-1]]
		if not nearest['problem']:
			row['missed'] = [label for label, amps in faults.items()
				if _times(nearest, *_seen(nearest, label, amps, kv))['clear'] == math.inf]
		checks = []
		for up, down in zip(path, path[1:]):
			results = defaultdict(list)
			for label, amps in faults.items():
				for result in _pairChecks(devices[up], devices[down], _seen(devices[up], label, amps, kv),
						_seen(devices[down], label, amps, kv), margin):
					results[result['check']].append(dict(result, fault=label, amps=amps))
			for check in results.values():
				worst = dict(bus=display(bus), upstream=devices[up]['name'], downstream=devices[down]['name'], **_worst(check))
				checks.append(worst)
				pairs.append(worst)
		statuses = {c['status'] for c in checks}
		gaps = [c for c in checks if c['gap'] is not None]
		if gaps:
			lowest = min(gaps, key=lambda c: c['gap'])
			row.update(gap=lowest['gap'], pair=f'{lowest["upstream"]} over {lowest["downstream"]} ({lowest["check"].lower()})')
		row['status'] = ('Single device' if not checks else 'Miscoordinated' if 'Review' in statuses
			else 'Incomplete' if statuses & {'No curve data', 'Outside curve'} else 'Coordinated' if 'Meets margin' in statuses
			else 'Not applicable')
	return buses, pairs


def _pccDistortion(study, options, display):
	"""Current TDD and individual harmonics at each PCC against IEEE 519-2022 Table 2, 3 or 4."""
	(_, base), harmonic = study['network'][0], [h[1] for h in study['network'][1]]
	rows = []
	for i, bus in enumerate(options['pcc']):
		fundamental = {node: abs(current) for node, current in base[bus].items()}
		derived = max(fundamental.values(), default=0)
		demand = options['demand'][i] if options['demand'] else derived
		faults = study['busFaults'].get(bus)
		isc = max(faults.values()) if faults else None
		kv = study['kv'].get(bus)
		row = dict(bus=display(bus), loads=bool(fundamental), demand=demand, demandSource='Input' if options['demand'] else 'Load data',
			isc=isc, ratio=None, kv=kv, tdd=None, components=[None] * len(ORDERS), table=None, band=None, tddLimit=None, limits=None,
			status=None)
		rows.append(row)
		if not fundamental or not demand > 0:
			row['status'] = 'No load at this bus'
			continue
		parts = {node: [abs(h[bus].get(node, 0)) for h in harmonic] for node in fundamental}
		row['tdd'] = max(_percent(p, demand) for p in parts.values())
		row['components'] = [max(p[k] for p in parts.values()) * 100 / demand for k in range(len(ORDERS))]
		if not isc or kv is None:
			row['status'] = 'No fault or voltage data'
			continue
		row['ratio'] = isc / demand
		limits = _currentLimits(row['ratio'], kv)
		if limits is None:
			row['status'] = 'Below 120 V'
			continue
		row.update(table=limits['table'], band=limits['band'], tddLimit=limits['tdd'], limits=[limits['orders'][n] for n in ORDERS])
		over = row['tdd'] > limits['tdd'] or any(v > limit for v, limit in zip(row['components'], row['limits']))
		row['status'] = 'Above limit' if over else 'Within limit'
	return rows


def _map(omd, csvText):
	"""Feeder map colored by the bus screen, built in a temporary folder so the study folder gets no extra files."""
	from omf.solvers import geo
	omd = dict(omd, attachments={'coloringFiles': {'output_busScreen.csv': {'csv': csvText, 'colorOnLoadColumnIndex': '2'}}})
	with tempfile.TemporaryDirectory() as folder:
		Path(folder, 'color.omd').write_text(json.dumps(omd))
		geo.map_omd(Path(folder, 'color.omd'), folder, open_browser=False)
		return Path(folder, 'geoJson_offline.html').read_text(encoding='utf-8')


def _write(path, header, rows):
	with path.open('w', newline='') as f:
		writer = csv.writer(f)
		writer.writerow(header)
		writer.writerows(rows)


def _cell(value, digits):
	return '' if value is None else round(value, digits)


def work(modelDir, inputDict):
	root = Path(modelDir)
	params = {}
	for k, (label, _, low, high, _) in FIELDS.items():
		try:
			value = float(inputDict[k])
		except (KeyError, TypeError, ValueError):
			value = math.nan
		if not low <= value <= high:
			raise ValueError(f'{label} must be between {low} and {high}.')
		params[k] = value
	curve = _curves(root, inputDict.get('curveDataFileName'))
	bus = str(inputDict.get('bus', '')).strip()
	if not bus or '\x00' in bus:
		raise ValueError('Enter a bus name.')
	# Studies saved before multi-bus screening lack these inputs and get the defaults: every bus, the bus
	# above as the PCC, demand from the load data and the order fields for every load.
	options = dict(studyBuses=_names(inputDict.get('studyBuses', ''), 'study bus'),
		pcc=list(dict.fromkeys(_names(inputDict.get('pccBuses', ''), 'PCC bus') or [bus.lower()])),
		demand=_amps(inputDict.get('pccDemandA', '')), spectra=_spectra(root, inputDict.get('spectraDataFileName')))
	if options['demand'] and len(options['demand']) != len(options['pcc']):
		raise ValueError('Enter one PCC maximum demand current per PCC bus, or leave them blank.')
	name = meta.selectedFeederName(root, inputDict)
	path = root / (name + '.omd')
	if path.is_symlink():
		raise ValueError('Select a local feeder.')
	omd = json.loads(path.read_text(encoding='utf-8'))
	tree = omd['tree']
	circuits = [obj.get('name','') for obj in tree.values() if str(obj.get('object')).lower() == 'circuit']
	if len(circuits) != 1 or not re.fullmatch(r'[\w .-]+', circuits[0]):
		raise ValueError('Use one named OpenDSS circuit.')
	defined = {str(ob.get('name', '')).lower() for ob in tree.values() if str(ob.get('object')).lower() == 'tcc_curve'}
	with tempfile.TemporaryDirectory(dir=root) as scratch:
		study = _solve(circuit_commands(tree), bus, params, scratch, options, defined)
	rows = [dict(fault=label, amps=amps, duty=100*amps/(1000*params['dutyKA']),
		**_coordinate(amps, curve, params['margin'])) for label, amps in study['faults'].items()]
	with (root/'output_deviceDuty.csv').open('w', newline='') as f:
		writer = csv.DictWriter(f, fieldnames=list(rows[0]))
		writer.writeheader()
		writer.writerows(rows)
	# Report buses by their names in the feeder file so the map can match them.
	names = {str(ob.get('name')).lower(): str(ob.get('name')) for ob in tree.values() if ob.get('object') == 'bus'}
	def display(b):
		return names.get(b, b)
	protection, pairs = _protection(study, params['margin'], display)
	(baseVolts, _), harmonicVolts = study['network'][0], [h[0] for h in study['network'][1]]
	distortion = _busDistortion(study['nodeNames'], baseVolts, harmonicVolts)
	busRows = []
	for b, kv in study['kv'].items():
		faults = study['busFaults'].get(b) if b in protection else None
		thd, individual = distortion.get(b, (None, None))
		limits = _voltageLimits(kv) if kv else (None, None)
		status = ('No voltage base' if kv is None else 'De-energized' if thd is None
			else 'Above limit' if thd > limits[1] or individual > limits[0] else 'Within limit')
		row = dict(bus=display(b), kv=kv, thd=thd, individual=individual, individualLimit=limits[0], thdLimit=limits[1],
			thdStatus=status, selected=b in protection, faults=None, coordination=None)
		if b in protection:
			p = protection[b]
			row.update(coordination=p['status'], gap=p['gap'], pair=p['pair'], path=p['path'], missed=p['missed'])
			if faults:
				ground = [v for k, v in faults.items() if _isGround(k)]
				pairsLL = [v for k, v in faults.items() if '–' in k and not _isGround(k)]
				row['faults'] = dict(threePhase=faults.get('Three-phase to ground (max)'), lineLine=max(pairsLL, default=None),
					groundMax=max(ground, default=None), groundMin=min(ground, default=None), max=max(faults.values()))
		busRows.append(row)
	screen = [[r['bus'], _cell(r['faults'] and r['faults']['max'], 1), r['coordination'] or '', _cell(r['thd'], 3)] for r in busRows]
	_write(root / 'output_busScreen.csv', ['bus', 'Max fault current (A)', 'Coordination', 'Voltage THD (%)'], screen)
	_write(root / 'output_coordination.csv', ['bus', 'upstream', 'downstream', 'check', 'worst fault', 'amps', 'gap_ms', 'status', 'note'],
		[[p['bus'], p['upstream'], p['downstream'], p['check'], p['fault'], _cell(p['amps'], 1), _cell(p['gap'], 1), p['status'], p['note']] for p in pairs])
	pcc = _pccDistortion(study, options, display)
	devices = [dict(name=d['name'], type=d['label'], element=d['element'], bus=display(d['bus']) if d['bus'] else None,
		upstream=d['upstream'], downstream=d['downstream'], loadAmps=d['loadAmps'], kv=d['kv'],
		curves=', '.join(sorted({f'{c["name"]} ({c["source"]})' for c in d['curves'].values() if c})) or None,
		problem=d['problem']) for d in study['devices']]
	warnings = list(study['warnings'])
	if not devices:
		warnings.append('The circuit has no fuses, reclosers, relays or switch controls, so there is nothing to coordinate.')
	# Every pair is in output_coordination.csv. The page lists those that did not meet the margin.
	flagged = [p for p in pairs if p['status'] != 'Meets margin']
	out = dict(bus=bus, frequency=study['frequency'], voltages=study['voltages'], orders=ORDERS, faults=rows,
		maxDuty=max(r['duty'] for r in rows), curves=curve.tolist(), devices=devices, busResults=busRows,
		pairs=flagged[:ROWS_SHOWN], pairsFlagged=len(flagged), pairsChecked=len(pairs),
		pcc=pcc, warnings=warnings, spectraLoads=study['spectraLoads'], rowsShown=ROWS_SHOWN)
	with open(root / 'output_busScreen.csv', newline='') as f:
		out['protectionMap'] = _map(omd, f.read())
	return out


def _tests():
	with tempfile.TemporaryDirectory() as tmp:
		root = Path(tmp, modelName)
		assert new(root)
		out = work(root, json.loads((root/'allInputData.json').read_text()))
		assert len(out['faults']) == 7 and len(out['voltages']) == 6 and out['maxDuty'] > 0
		assert len(out['devices']) == 4 and any(r['coordination'] == 'Miscoordinated' for r in out['busResults'])
