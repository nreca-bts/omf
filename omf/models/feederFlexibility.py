"""Compare feeder controls, demand reductions and DER dispatch with solved OpenDSS snapshots."""

import csv
from functools import lru_cache
import json
import math
from pathlib import Path
import shutil
import tempfile
import warnings

from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers.opendss import flexibility, gldToDss


modelName, template = __neoMetaModel__.metadata(__file__)
feederEngine = 'OpenDSS'
feederFormats = ('OpenDSS', 'GridLAB-D')
tooltip = 'Compare voltage control, conservation voltage reduction, demand response, efficiency and DER dispatch on a feeder. Estimate monthly savings and check service voltages.'
hidden = False

_DEFAULTS = {
	'modelType': modelName, 'feederName1': 'ieee37.dss', 'control': 'auto', 'loadModel': 'native',
	'pExponent': '0.8', 'qExponent': '2', 'minPU': '0.95', 'maxPU': '1.05',
	'voltagePct': '1', 'maxCvrPct': '3', 'efficiencyPct': '5', 'responsePct': '10',
	'eventStart': '16', 'eventEnd': '21', 'derSite': '', 'derKW': '80', 'derKvar': '20',
	'energyRate': '0.08', 'demandRate': '15', 'derRate': '0.03', 'days': '30', 'eventDays': '30',
	'profile': '0.55, 0.51, 0.49, 0.48, 0.50, 0.57, 0.65, 0.73, 0.76, 0.74, 0.73, 0.71, '
		'0.72, 0.74, 0.78, 0.83, 0.90, 0.97, 1.00, 0.98, 0.92, 0.83, 0.72, 0.62',
}
_LOADS = {'native': 'As modeled', 'power': 'Constant power', 'current': 'Constant current',
	'impedance': 'Constant impedance', 'exponential': 'CVR exponents'}


def new(modelDir):
	"""Start from the IEEE 37 delta feeder with automatic tap controls."""
	if Path(modelDir).exists() or not __neoMetaModel__.new(modelDir, _DEFAULTS.copy()):
		return False
	file = _DEFAULTS['feederName1'] + '.omd'
	shutil.copyfile(Path(__neoMetaModel__._omfDir, 'static', 'publicFeeders', file), Path(modelDir, file))
	return True


def _settings(inputs):
	values = {**_DEFAULTS, **inputs}
	if values['loadModel'] not in _LOADS:
		raise ValueError('Select a supported load model.')
	def number(key, low, high, integer=False):
		try:
			value = float(values[key])
		except (TypeError, ValueError):
			value = math.nan
		if not low <= value <= high or (integer and not value.is_integer()):
			raise ValueError(f'{key} must be {"a whole number " if integer else ""}between {low} and {high}.')
		values[key] = int(value) if integer else value
	number('eventStart', 0, 23, True)
	number('eventEnd', values['eventStart'] + 1, 24, True)
	number('days', 1, 31, True)
	number('eventDays', 1, values['days'], True)
	number('minPU', 0.5, 1)
	number('maxPU', 1, 1.5)
	if values['minPU'] >= values['maxPU']:
		raise ValueError('Choose distinct service voltage limits.')
	number('voltagePct', -10, 10)
	number('maxCvrPct', 0, 10)
	for key in ('pExponent', 'qExponent'):
		number(key, 0, 5)
	for key in ('efficiencyPct', 'responsePct'):
		number(key, 0, 100)
	for key in ('derKW', 'derKvar', 'energyRate', 'demandRate', 'derRate'):
		number(key, -1e6 if key == 'derKvar' else 0, 1e6)
	try:
		profile = [float(x) for x in values['profile'].split(',')]
	except (AttributeError, TypeError, ValueError):
		profile = []
	if len(profile) != 24 or not all(0 <= x <= 5 for x in profile) or not any(profile):
		raise ValueError('Enter 24 hourly load multipliers between 0 and 5, separated by commas, with at least one positive hour.')
	values['profile'] = profile
	return values


def _circuit(omd, settings):
	"""Convert only static GridLAB-D feeders. Do not silently drop a house or an unsupported load."""
	if feederFormat(omd) == 'GridLAB-D':
		with tempfile.TemporaryDirectory() as folder, warnings.catch_warnings():
			warnings.simplefilter('error', UserWarning)
			path = Path(folder, 'feeder.dss')
			try:
				gldToDss.gldTreeToDss(omd['tree'], str(path))
			except UserWarning as exc:
				raise ValueError(f'Use a static feeder for OpenDSS. {exc}') from exc
			commands = path.read_text()
	else:
		commands = flexibility.circuit_commands(omd['tree'])
	return flexibility.Circuit(commands, settings['control'], settings['derSite'],
		settings['pExponent'], settings['qExponent'])


def _summary(name, event, ordinary, settings):
	"""A peak can move outside the dispatch window or onto a day with no dispatch."""
	days = settings['days']
	count = settings['eventDays']
	period = [(row, count) for row in event]
	if days > count:
		period.extend((row, days - count) for row in ordinary)
	def energy(key):
		return sum(row[key] * n for row, n in period)
	imports = sum(max(0, row['gridKW']) * n for row, n in period)
	peak = max(0, max(row['gridKW'] for row, _ in period))
	energy_cost = imports * settings['energyRate']
	demand_cost = peak * settings['demandRate']
	der_cost = energy('derKW') * settings['derRate']
	return {
		'name': name, 'importKWh': imports, 'exportKWh': imports - energy('gridKW'),
		'peakKW': peak, 'lossKWh': energy('lossKW'), 'loadKWh': energy('loadKW'),
		'derKWh': energy('derKW'), 'minPU': min(row['minPU'] for row, _ in period),
		'maxPU': max(row['maxPU'] for row, _ in period),
		'violationHours': sum(n for row, n in period if not row['inBand']),
		'energyCost': energy_cost, 'demandCost': demand_cost, 'derCost': der_cost,
		'cost': energy_cost + demand_cost + der_cost,
	}


def _study(circuit, s):
	"""Dispatch combined measures in a fresh power flow rather than adding separate savings."""
	@lru_cache(maxsize=None)
	def point(multiplier, adjustment, kw, kvar, model):
		row = circuit.solve(multiplier, adjustment, kw, kvar, model)
		row['inBand'] = row['minPU'] >= s['minPU'] and row['maxPU'] <= s['maxPU']
		return row

	# Reduce targets in half-percentage-point increments. A regulator's deadband can make
	# a smaller reduction ineffective. Start with the requested reduction and back off.
	limit = s['maxCvrPct']
	trials = [-limit] + [-step / 2 for step in range(math.ceil(limit * 2) - 1, 0, -1)]
	def cvr(multiplier, kw, kvar, model):
		for adjustment in trials:
			row = point(multiplier, adjustment, kw, kvar, model)
			if row['inBand']:
				return row
		return point(multiplier, 0, kw, kvar, model)

	mode = s['loadModel']
	efficiency = 1 - s['efficiencyPct'] / 100
	hourly = {key: [] for key in ('Baseline', 'Voltage control', 'CVR', 'Demand response',
		'Efficiency', 'DER dispatch', 'Combined')}
	ordinary = []
	for hour, multiplier in enumerate(s['profile']):
		event = s['eventStart'] <= hour < s['eventEnd']
		kw, kvar = (s['derKW'], s['derKvar']) if event else (0, 0)
		response = 1 - s['responsePct'] / 100 if event else 1
		hourly['Baseline'].append(point(multiplier, 0, 0, 0, mode))
		hourly['Voltage control'].append(point(multiplier, s['voltagePct'], 0, 0, mode))
		hourly['CVR'].append(cvr(multiplier, 0, 0, mode))
		hourly['Demand response'].append(point(multiplier * response, 0, 0, 0, mode))
		hourly['Efficiency'].append(point(multiplier * efficiency, 0, 0, 0, mode))
		hourly['DER dispatch'].append(point(multiplier, 0, kw, kvar, mode))
		hourly['Combined'].append(cvr(multiplier * efficiency * response, kw, kvar, mode))
		if s['days'] > s['eventDays']:
			ordinary.append(cvr(multiplier * efficiency, 0, 0, mode))
	days_off = {'Demand response': hourly['Baseline'], 'DER dispatch': hourly['Baseline'], 'Combined': ordinary}
	summary = []
	for name, event in hourly.items():
		totals = _summary(name, event, days_off.get(name, event), s)
		summary.append(totals)
		baseline = summary[0]
		totals.update(savings=baseline['cost'] - totals['cost'], savedKWh=baseline['importKWh'] - totals['importKWh'],
			savedKW=baseline['peakKW'] - totals['peakKW'])

	# Apply identical controls to all load models at the original peak hour.
	peak = max(range(24), key=lambda hour: hourly['Baseline'][hour]['gridKW'])
	multiplier = s['profile'][peak]
	adjustment = hourly['CVR'][peak]['adjustmentPct']
	sensitivity = []
	for model, name in _LOADS.items():
		before = point(multiplier, 0, 0, 0, model)
		after = point(multiplier, adjustment, 0, 0, model)
		drop = 1 - after['meanPU'] / before['meanPU']
		factor = (1 - after['loadKW'] / before['loadKW']) / drop if abs(drop) > 1e-5 and before['loadKW'] > 0 else None
		sensitivity.append(dict(name=name, baseKW=before['gridKW'], cvrKW=after['gridKW'],
			dropPct=100 * drop, factor=factor, minPU=after['minPU'], inBand=after['inBand']))
	return dict(summary=summary, hourly=hourly, ordinaryCombined=ordinary, sensitivity=sensitivity,
		control=circuit.control, regulators=circuit.regulators, site=circuit.site, bus=circuit.bus,
		loadModel=_LOADS[mode], peakHour=peak, peakAdjustment=adjustment, solves=point.cache_info().misses)


def work(modelDir, inputDict):
	"""Write auditable billing totals and hourly records in addition to the onscreen charts."""
	settings = _settings(inputDict)
	name = selectedFeederName(modelDir, inputDict)
	omd = json.loads(Path(modelDir, name + '.omd').read_text())
	output = _study(_circuit(omd, settings), settings)
	with Path(modelDir, 'flexibilitySummary.csv').open('w', newline='') as f:
		writer = csv.DictWriter(f, fieldnames=list(output['summary'][0]))
		writer.writeheader()
		writer.writerows(output['summary'])
	with Path(modelDir, 'flexibilityHourly.csv').open('w', newline='') as f:
		writer = csv.DictWriter(f, fieldnames=['scenario', 'hour', 'gridKW', 'loadKW', 'lossKW',
			'derKW', 'derKvar', 'minPU', 'meanPU', 'maxPU', 'inBand', 'adjustmentPct', 'taps'])
		writer.writeheader()
		for label, rows in [*output['hourly'].items(), ('Combined outside event days', output['ordinaryCombined'])]:
			for hour, row in enumerate(rows):
				writer.writerow(dict(row, scenario=label, hour=hour, taps=json.dumps(row.get('taps', {}))))
	output.update(stdout='Success', stderr='')
	return output


@neoMetaModel_test_setup
def _tests():
	"""Run the bundled IEEE 37 comparison offline."""
	with tempfile.TemporaryDirectory() as folder:
		model = Path(folder, modelName)
		assert new(model)
		result = work(model, _DEFAULTS.copy())
		assert len(result['summary']) == 7 and result['summary'][5]['derKWh'] > 0
