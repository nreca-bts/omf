"""OpenDSS bus harmonic voltages, short-circuit duty and fuse coordination screening."""
import csv
from itertools import combinations
import json
import math
import re
from pathlib import Path
import shutil
import tempfile

import numpy as np
import opendssdirect as dss

from omf.models import __neoMetaModel__ as meta
from omf.models.__neoMetaModel__ import *
from omf.solvers.opendss.flexibility import circuit_commands

modelName, template = meta.metadata(__file__)
feederEngine = 'OpenDSS'
hidden = False
tooltip = 'Screen bus voltage distortion, interrupting duty and fuse saving against user-supplied time-current curves.'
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


def new(modelDir):
	"""Create a study with an IEEE feeder and illustrative device curves."""
	inputs = {k: str(v[1]) for k, v in FIELDS.items()}
	inputs.update(modelType=modelName, feederName1='ieee37.dss', bus='735',
		curveDataFileName='input_curves.csv', curveUIDisplay='input_curves.csv')
	if not meta.new(modelDir, inputs, files={'curveDataFileName': 'protection/fuse-recloser-time-current-curves.csv'}):
		return False
	feeder = 'ieee37.dss.omd'
	shutil.copyfile(Path(meta._omfDir, 'static', 'publicFeeders', feeder), Path(modelDir, feeder))
	return True


def _curves(root, name):
	if not isinstance(name, str) or Path(name).name != name or '\\' in name or not name.lower().endswith('.csv') or name.casefold() == 'output_deviceduty.csv':
		raise ValueError('Select a time-current CSV in the study folder.')
	path = root / name
	if path.is_symlink() or not path.is_file():
		raise ValueError('Select a time-current CSV in the study folder.')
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


def _solve(commands, bus, ratings, scratch):
	ctx = dss.NewContext()
	ctx.Basic.AllowChangeDir(False)
	ctx.Basic.DataPath(str(scratch))
	ctx.Text.Commands(commands)
	mags = ' '.join(str(ratings[f'h{n}']) for n in ORDERS)
	ctx.Text.Commands(f'new spectrum.omfquality numharm=6 harmonic=(1 3 5 7 11 13) %mag=(100 {mags}) angle=(0 0 0 0 0 0)\n'
		'batchedit load..* spectrum=omfquality\nset mode=snapshot maxiterations=100 maxcontroliter=250\nsolve')
	if ctx.Circuit.SetActiveBus(bus) < 0 or ctx.Bus.Name().casefold() != bus.casefold():
		raise ValueError('Select a bus by its OpenDSS name, without phase suffixes.')
	frequency = ctx.Solution.Frequency()
	nodes = ctx.Bus.Nodes()
	def read():
		if not ctx.Solution.Converged():
			raise ValueError('OpenDSS did not converge. Check the feeder and source.')
		ctx.Circuit.SetActiveBus(bus)
		if ctx.Bus.Nodes() != nodes:
			raise ValueError('Bus terminals changed during the study.')
		return _complex(ctx.Bus.Voltages())
	base = read()
	terms = {str(node): (i, None) for i, node in enumerate(nodes) if node in (1, 2, 3)}
	for i, j in combinations([v[0] for v in terms.values()], 2):
		terms[f'{nodes[i]}–{nodes[j]}'] = (i, j)
	def magnitudes(phasors):
		return {label: float(abs(phasors[i] - (0 if j is None else phasors[j]))) for label, (i, j) in terms.items()}
	fundamental = magnitudes(base)
	if not terms or max(fundamental.values()) < 1:
		raise ValueError('Select an energized bus with at least one phase.')
	harmonics = []
	for order in ORDERS:
		ctx.Text.Commands(f'set mode=harmonic\nset harmonics=({order})\nsolve')
		if not math.isclose(ctx.Solution.Frequency(), frequency*order):
			raise ValueError('The requested harmonic was not solved.')
		harmonics.append(magnitudes(read()))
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
	return frequency, voltages, faults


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
	name = meta.selectedFeederName(root, inputDict)
	path = root / (name + '.omd')
	if path.is_symlink():
		raise ValueError('Select a local feeder.')
	tree = json.loads(path.read_text(encoding='utf-8'))['tree']
	circuits = [obj.get('name','') for obj in tree.values() if str(obj.get('object')).lower() == 'circuit']
	if len(circuits) != 1 or not re.fullmatch(r'[\w .-]+', circuits[0]):
		raise ValueError('Use one named OpenDSS circuit.')
	with tempfile.TemporaryDirectory(dir=root) as scratch:
		freq, volts, faults = _solve(circuit_commands(tree), bus, params, scratch)
	rows = [dict(fault=label, amps=amps, duty=100*amps/(1000*params['dutyKA']),
		**_coordinate(amps, curve, params['margin'])) for label, amps in faults.items()]
	with (root/'output_deviceDuty.csv').open('w', newline='') as f:
		writer = csv.DictWriter(f, fieldnames=list(rows[0]))
		writer.writeheader()
		writer.writerows(rows)
	return dict(bus=bus, frequency=freq, voltages=volts, orders=ORDERS, faults=rows,
		maxDuty=max(r['duty'] for r in rows), curves=curve.tolist())


def _tests():
	with tempfile.TemporaryDirectory() as tmp:
		root = Path(tmp, modelName)
		assert new(root)
		out = work(root, json.loads((root/'allInputData.json').read_text()))
		assert len(out['faults']) == 7 and len(out['voltages']) == 6 and out['maxDuty'] > 0
