"""Compare feeder controls, demand reductions and DER dispatch with solved OpenDSS snapshots, or screen a volt-VAR
optimization schedule over a load period."""

from collections import Counter
import csv
from functools import lru_cache
import io
import json
import math
from pathlib import Path
import re
import shutil
import tempfile
import warnings

from dateutil import parser as dateParser

from omf.models import __neoMetaModel__, voltageDrop
from omf.models.__neoMetaModel__ import *
from omf.solvers.opendss import flexibility, gldToDss, vvo


modelName, template = __neoMetaModel__.metadata(__file__)
feederEngine = 'OpenDSS'
feederFormats = ('OpenDSS', 'GridLAB-D')
tooltip = ('Compare voltage control, conservation voltage reduction, demand response, efficiency and DER dispatch on a feeder. '
	'Estimate monthly savings and check service voltages, or screen a volt-VAR optimization schedule over a load period.')
hidden = False

_DEFAULTS = {
	'modelType': modelName, 'feederName1': 'ieee37.dss', 'control': 'auto', 'loadModel': 'native',
	'pExponent': '0.8', 'qExponent': '2', 'minPU': '0.95', 'maxPU': '1.05',
	'voltagePct': '1', 'maxCvrPct': '3', 'efficiencyPct': '5', 'responsePct': '10',
	'eventStart': '16', 'eventEnd': '21', 'derSite': '', 'derKW': '80', 'derKvar': '20',
	'energyRate': '0.08', 'demandRate': '15', 'derRate': '0.03', 'days': '30', 'eventDays': '30',
	'profile': '0.55, 0.51, 0.49, 0.48, 0.50, 0.57, 0.65, 0.73, 0.76, 0.74, 0.73, 0.71, '
		'0.72, 0.74, 0.78, 0.83, 0.90, 0.97, 1.00, 0.98, 0.92, 0.83, 0.72, 0.62',
	# Volt-VAR optimization. Saved studies without these inputs keep the scenario comparison.
	'study': 'scenarios', 'vvoObjective': 'demand', 'vvoDerControl': 'fixedQ', 'vvoStepMinutes': '60',
	'vvoSeriesDataFileName': 'input_vvoSeries.csv', 'vvoSeriesFileName': '',
	# Krok and Genc, "A Coordinated Optimization Approach to Volt/VAr Control for Large Power Distribution Networks",
	# 2011 American Control Conference: capacitor banks are typically designed for 40,000-50,000 switching cycles,
	# an average of 6-7 a day. The tap limit is a planning assumption, not a standard value.
	'vvoCapOps': '6', 'vvoTapOps': '30', 'vvoMaxMinutes': '10',
	# Where the voltage limits apply: load terminals, or also every bus node (line to neutral).
	'vvoVoltageAt': 'loads',
}
# The service voltage limits default to ANSI C84.1 Range A for 120-600 V service, 114-126 V on a 120 V base (0.95-1.05 pu).
_STUDIES = {'scenarios': 'Scenario comparison', 'vvo': 'Volt-VAR optimization'}
_VOLTAGE_AT = {'loads': 'Load terminals', 'nodes': 'Load terminals and bus nodes'}
# A year of 15-minute steps.
_MAX_STEPS = 366 * 96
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
	if values['study'] not in _STUDIES:
		raise ValueError('Choose a scenario comparison or volt-VAR optimization.')
	if values['vvoObjective'] not in vvo.OBJECTIVES:
		raise ValueError('Choose feeder demand or losses as the optimization objective.')
	if values['vvoDerControl'] not in vvo.DER_CONTROLS:
		raise ValueError('Choose an inverter reactive power control.')
	if values['vvoVoltageAt'] not in _VOLTAGE_AT:
		raise ValueError('Choose where the voltage limits apply: load terminals, or load terminals and bus nodes.')
	number('vvoStepMinutes', 1, 60, True)
	if 1440 % values['vvoStepMinutes']:
		raise ValueError('Choose a time step that divides one day, such as 15, 30 or 60 minutes.')
	number('vvoCapOps', 0, 1000, True)
	number('vvoTapOps', 0, 10000, True)
	number('vvoMaxMinutes', 0.1, 240)
	return values


def _series(modelDir, inputs, settings):
	"""Load and DER multipliers for each step of the uploaded period, or the representative day repeated over the
	billing period at one-hour steps when no file is given."""
	text = inputText(modelDir, inputs, 'vvoSeriesDataFileName') if modelDir else ''
	if not text.strip():
		loads = settings['profile'] * settings['days']
		return loads, [1.0] * len(loads), 1.0, 'profile'
	rows = [row for row in csv.reader(text.splitlines()) if any(cell.strip() for cell in row)]
	header = [cell.strip().lower() for cell in rows[0]]
	if 'load' not in header or len(set(header)) != len(header):
		raise ValueError('The load period file needs a header row with a load column, and optionally der and time columns.')
	columns = {name: header.index(name) for name in ('load', 'der') if name in header}
	step = settings['vvoStepMinutes']
	if not 1 <= len(rows) - 1 <= _MAX_STEPS * 15 // step:
		raise ValueError(f'The load period file needs between 1 and {_MAX_STEPS * 15 // step} rows at {step}-minute steps (one year).')
	# A column of dates and times must advance by the time step, which sets each row's hours of energy. Its first rows show it.
	for name in ('time', 'timestamp', 'datetime'):
		if name in header:
			index = header.index(name)
			found = _timeStep([row[index].strip() if index < len(row) else '' for row in rows[1:1001]])
			if found is not None and found != step:
				raise ValueError(f'The {name} column of the load period file advances {found:g} minutes a row, but the load period '
					f'time step is {step} minutes. Set the time step to match the file.')
			break
	values = {name: [] for name in columns}
	for line, row in enumerate(rows[1:], 2):
		for name, index in columns.items():
			try:
				value = float(row[index])
			except (IndexError, ValueError):
				value = math.nan
			if not 0 <= value <= 5:
				raise ValueError(f'Row {line} of the load period file needs a {name} multiplier from 0 to 5.')
			values[name].append(value)
	return values['load'], values.get('der', [1.0] * len(values['load'])), step / 60, 'file'


def _timeStep(values):
	"""The most common number of minutes between rows of a column of dates and times, or None when the column holds
	something else, such as row numbers or hours, which the study does not read."""
	if len(values) < 2 or not all(re.search(r'\d[-/]\d', value) for value in values):
		return None
	try:
		times = [dateParser.parse(value) for value in values]
		gaps = Counter(round((b - a).total_seconds() / 60, 6) for a, b in zip(times, times[1:]))
	except (ValueError, OverflowError, TypeError):
		return None
	return gaps.most_common(1)[0][0]


def _commands(omd):
	"""Convert only static GridLAB-D feeders. Do not silently drop a house or an unsupported load. Also return the
	feeder's names on each OpenDSS bus, where they differ from the bus name, for the result map."""
	if feederFormat(omd) == 'GridLAB-D':
		with tempfile.TemporaryDirectory() as folder, warnings.catch_warnings():
			warnings.simplefilter('error', UserWarning)
			path = Path(folder, 'feeder.dss')
			try:
				buses = gldToDss.gldTreeToDss(omd['tree'], str(path))
			except UserWarning as exc:
				raise ValueError(f'Use a static feeder for OpenDSS. {exc}') from exc
			names = {}
			for name, bus in buses.items():
				names.setdefault(bus.lower(), []).append(name)
			return path.read_text(), names
	return flexibility.circuit_commands(omd['tree']), None


def _circuit(omd, settings):
	return flexibility.Circuit(_commands(omd)[0], settings['control'], settings['derSite'],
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


def _vvo(omd, settings, series):
	"""Run the volt-VAR search and add the costs of energy and the billing peak."""
	loads, ders, stepHours, source = series
	commands, names = _commands(omd)
	study = vvo.Study(commands, settings['loadModel'], settings['pExponent'], settings['qExponent'], settings['minPU'], settings['maxPU'],
		busNodes=settings['vvoVoltageAt'] == 'nodes')
	output = study.run(loads, ders, stepHours, settings['vvoObjective'], settings['vvoDerControl'], settings['vvoCapOps'],
		settings['vvoTapOps'], settings['vvoMaxMinutes'] * 60)
	for case in (output['baseline'], output['optimized']):
		case['cost'] = max(0, case['energyKWh']) * settings['energyRate'] + max(0, case['peakKW']) * settings['demandRate']
	output.update(study='vvo', seriesSource=source, loadModel=_LOADS[settings['loadModel']])
	# Name the map's objects as the feeder does: OpenDSS loads and buses, or the GridLAB-D objects on each bus.
	rows = []
	lookup = {str(ob['name']).lower(): str(ob['name']) for ob in omd['tree'].values() if 'name' in ob}
	for row in output['nodes']:
		if names is None and row['name'] in lookup:
			rows.append(dict(row, mapNames=[lookup[row['name']]]))
		elif names is not None and row['kind'] == 'bus':
			rows.append(dict(row, mapNames=names.get(row['name'], [])))
	output['nodes'] = rows
	return output


def _vvoFiles(modelDir, output, omd):
	"""Write the summary, the control schedule and each map object's voltages before and after, which the map shows."""
	base, best = output['baseline'], output['optimized']
	where = 'load terminal or bus node' if output.get('busNodes') else 'service'
	labels = [('energyKWh', 'Feeder energy (kWh)'), ('peakKW', 'Peak demand (kW)'), ('lossKWh', 'Losses (kWh)'),
		('cost', 'Energy and demand cost ($)'), ('violationSteps', f'Steps with a {where} voltage violation'),
		('minPU', f'Lowest {where} voltage (pu)'), ('maxPU', f'Highest {where} voltage (pu)'),
		('maxLoadingPct', 'Highest line or transformer loading (% of normal rating)'),
		('overloadSteps', 'Steps with a line or transformer above its normal rating'),
		('excessSteps', 'Steps loading a line or transformer above its rating and the baseline'),
		('tapOps', 'Regulator tap operations'), ('capOps', 'Capacitor switching operations'),
		('maxDailyTapOps', 'Most tap operations by one regulator in a day'),
		('maxDailyCapOps', 'Most switching operations by one capacitor in a day')]
	with Path(modelDir, 'vvoSummary.csv').open('w', newline='') as f:
		writer = csv.writer(f)
		writer.writerow(['measure', 'baseline', 'optimized', 'change'])
		for key, label in labels:
			writer.writerow([label, base[key], best[key], best[key] - base[key]])
	schedule, baseline = output['schedule'], output['baselineSchedule']
	columns = [('load multiplier', output['load']), ('DER multiplier', output['derMultiplier'])]
	for key, label in (('demand', 'demand kW'), ('losses', 'losses kW'), ('minPU', 'lowest pu'), ('maxPU', 'highest pu'),
			('maxLoading', 'highest loading %')):
		columns += [(f'baseline {label}', baseline[key]), (f'optimized {label}', schedule[key])]
	for name in output['regulators']:
		columns += [(f'baseline tap {name}', baseline['taps'][name]), (f'optimized tap {name}', schedule['taps'][name])]
	for name in output['capacitors']:
		columns += [(f'baseline capacitor {name} on', baseline['capacitors'][name]), (f'optimized capacitor {name} on', schedule['capacitors'][name])]
	for name in output['ders']:
		columns.append((f'optimized {name} kvar', schedule['derKvar'][name]))
	columns += [('optimized DER setting', schedule['derSetting']), ('held after time limit', schedule['held'])]
	with Path(modelDir, 'vvoSchedule.csv').open('w', newline='') as f:
		writer = csv.writer(f)
		writer.writerow(['step', 'hour'] + [label for label, _ in columns])
		for step in range(output['steps']):
			writer.writerow([step, step * output['stepHours']] + [values[step] for _, values in columns])
	text = io.StringIO()
	writer = csv.writer(text, lineterminator='\n')
	writer.writerow(['name', 'baseline lowest pu', 'optimized lowest pu', 'baseline highest pu', 'optimized highest pu'])
	# A load can share its name with a bus. The map colors one object by each name, so keep the load's row.
	seen = set()
	for row in output['nodes']:
		for name in row['mapNames']:
			if name not in seen:
				seen.add(name)
				writer.writerow([name] + [round(row[key], 5) for key in ('baselineMinPU', 'optimizedMinPU', 'baselineMaxPU', 'optimizedMaxPU')])
	Path(modelDir, 'vvoVoltages.csv').write_text(text.getvalue())
	output['vvoMap'] = voltageDrop.resultMap(omd, {'vvoVoltages.csv': {'csv': text.getvalue(), 'colorOnLoadColumnIndex': '2'}})


def work(modelDir, inputDict):
	"""Write auditable billing totals and hourly records in addition to the onscreen charts."""
	settings = _settings(inputDict)
	name = selectedFeederName(modelDir, inputDict)
	omd = json.loads(Path(modelDir, name + '.omd').read_text())
	for stale in ('flexibilitySummary.csv', 'flexibilityHourly.csv', 'vvoSummary.csv', 'vvoSchedule.csv', 'vvoVoltages.csv'):
		Path(modelDir, stale).unlink(missing_ok=True)
	if settings['study'] == 'vvo':
		output = _vvo(omd, settings, _series(modelDir, inputDict, settings))
		_vvoFiles(modelDir, output, omd)
		output.update(stdout='Success', stderr='')
		return output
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
	"""Run the bundled IEEE 37 comparison and two days of volt-VAR optimization offline."""
	with tempfile.TemporaryDirectory() as folder:
		model = Path(folder, modelName)
		assert new(model)
		result = work(model, _DEFAULTS.copy())
		assert len(result['summary']) == 7 and result['summary'][5]['derKWh'] > 0
		result = work(model, dict(_DEFAULTS, study='vvo', days='2', eventDays='2'))
		base, best = result['baseline'], result['optimized']
		assert best['violationSteps'] == 0 and best['energyKWh'] <= base['energyKWh'] and best['maxDailyTapOps'] <= 30
		assert Path(model, 'vvoVoltages.csv').exists() and 'vvoVoltages.csv' in result['vvoMap']
