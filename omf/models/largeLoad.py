"""
Screen a proposed large load, such as a data center, for interconnection. A distribution screen finds by
bisection a limit at a feeder bus: a size that adds no voltage, line or transformer loading violation in
OpenDSS, while the next size tested above it does. An optional transmission screen finds a limit the same way
at a MATPOWER bus against new DC N-1 overloads, using the transmission model's DC power flow, optimal flow and
outage screen. The search does not test every size: regulator tap steps on the feeder, and redispatch in DC
optimal power flow, can make sizes below a limit fail.
This is a steady-state screening study: no dynamics, short circuit or stability analysis.
"""

import copy
import csv
import io
import json
import math
import os
import re
import shutil
import tempfile
from pathlib import Path

import networkx as nx
import numpy as np
from pypower.idx_brch import PF, RATE_A
from pypower.idx_bus import NONE
from pypower.idx_gen import GEN_BUS, PG, PMAX, PMIN

from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.models import transmission as transmissionModel
from omf.solvers import geo, opendss
from omf.solvers import transmission as network
from omf.solvers.opendss import flexibility

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
# Simulation engine whose feeder format this model needs; checked before each run and shown in the feeder map.
feederEngine = 'OpenDSS'
tooltip = 'Screen a large new load, such as a data center, for feeder voltage and thermal limits and transmission N-1 overloads.'
hidden = False

_DEFAULTS = {
	'modelType': modelName,
	'requestedMW': '1',
	'powerFactor': '0.95',
	'runDistribution': 'yes',
	'feederName1': 'ieee13',
	'candidateBus': '675',
	'screenAllBuses': 'no',
	'maxTestMW': '3',
	# ANSI C84.1-2020, Table 1, Range A service voltage for 120-600 V systems: 114 V to 126 V on a 120 V base,
	# that is 95% to 105% of nominal. For service above 600 V, Range A's minimum is 97.5% and its maximum 105%.
	# The standard is not freely available. These limits were checked against utility publications that
	# reproduce it: Con Edison specification EO-2096 (2024), section 7.0, which follows ANSI C84.1-2020
	# (13,200 V: 12,870 V to 13,860 V), and PG&E's Voltage Tolerance guide (120 V: 114 V to 126 V).
	'minVoltage': '0.95',
	'maxVoltage': '1.05',
	'loadShape': 'flat',
	'loadShapeFileName': 'data-center-and-feeder-hourly.csv',
	'loadShapeDataFileName': 'input_loadShape.csv',
	'runTransmission': 'yes',
	'transmissionCaseFileName': 'case9.m',
	'transmissionCaseDataFileName': 'input_transmissionCase.m',
	'transmissionBus': '7',
	'transmissionDispatch': 'DC-N1',
	'transmissionMaxTestMW': '200',
}
_DISPATCH = {'DC-N1': 'DC power flow, slack bus supplies the load', 'DC-OPF-N1': 'DC optimal power flow'}
# Points in the coarse sweep that brackets the first violation and draws the margin chart. The screen of every
# primary bus uses fewer. Bisection then narrows the bracket to 1/1000 of the largest load tested.
_SWEEP_POINTS, _ALL_BUS_POINTS, _RESOLUTION = 12, 6, 1000
# Distribution voltages are checked up to the 34.5 kV class, whose line-to-neutral base is 19.92 kV.
_MAX_CHECKED_KV_LN = 34.5 / math.sqrt(3) * 1.001
# A primary bus has a nominal line-to-line voltage above 1 kV and at most 34.5 kV.
_PRIMARY_KV_LN = (1 / math.sqrt(3), _MAX_CHECKED_KV_LN)
_BUS_NAME = re.compile(r'[^\s"\'\[\]=.,!()]+')
_NEW_LOAD = 'omf_largeload'
_CIRCUIT_FILE = 'largeLoadCircuit.dss'
_UNSOLVED = 'The feeder does not solve in OpenDSS without the added load. Check it in the circuit editor.'
# Most load points an hourly shape checks at each size. Each point is one OpenDSS solve per size tested, so this bounds an
# hourly run to this many times the solves of a flat one. A longer frontier, such as that of a facility that sheds load as
# feeder load rises, is merged into this many points (see _boundHours).
_MAX_HOURS = 50


def new(modelDir):
	"""Start from the IEEE 13 bus feeder in OpenDSS format and the MATPOWER case9 network."""
	if Path(modelDir).exists():
		return False
	created = __neoMetaModel__.new(modelDir, _DEFAULTS.copy(), files={
		'loadShapeDataFileName': 'large-load/data-center-and-feeder-hourly.csv',
		'transmissionCaseDataFileName': 'transmission/case9.m'})
	if not created:
		return False
	shutil.copyfile(Path(__neoMetaModel__._omfDir, 'static', 'examples', 'large-load', 'ieee13-opendss.omd'),
		Path(modelDir, _DEFAULTS['feederName1'] + '.omd'))
	return True


def _settings(inputs):
	"""Validate the inputs. Saved studies without newer inputs take the defaults."""
	values = {**_DEFAULTS, **{k: v for k, v in inputs.items() if v is not None}}
	def number(key, low, high, label):
		try:
			value = float(values[key])
		except (TypeError, ValueError):
			value = math.nan
		if not low <= value <= high:
			raise ValueError(f'{label} must be a number from {low:g} to {high:g}.')
		values[key] = value
	number('requestedMW', 0, 100000, 'Requested load (MW)')
	if values['requestedMW'] <= 0:
		raise ValueError('Requested load (MW) must be greater than zero.')
	number('powerFactor', -1, 1, 'Power factor')
	if abs(values['powerFactor']) < 0.5:
		raise ValueError('Enter a power factor magnitude from 0.5 to 1. A negative value means leading.')
	for key in ('runDistribution', 'runTransmission', 'screenAllBuses'):
		if values[key] not in ('yes', 'no'):
			raise ValueError(f'{key} must be yes or no.')
	if values['runDistribution'] == 'no' and values['runTransmission'] == 'no':
		raise ValueError('Choose the distribution screen, the transmission screen or both.')
	if values['runDistribution'] == 'yes':
		number('maxTestMW', 0, 100000, 'Largest load to test on the feeder (MW)')
		number('minVoltage', 0.8, 1, 'Minimum voltage (pu)')
		number('maxVoltage', 1, 1.2, 'Maximum voltage (pu)')
		if values['minVoltage'] >= values['maxVoltage']:
			raise ValueError('The minimum voltage must be below the maximum voltage.')
		if values['maxTestMW'] < values['requestedMW']:
			raise ValueError('The largest load to test on the feeder must be at least the requested load.')
		if values['loadShape'] not in ('flat', 'hourly'):
			raise ValueError('Choose a flat or hourly load shape.')
		values['candidateBus'] = _busName(values['candidateBus'])
	if values['runTransmission'] == 'yes':
		number('transmissionMaxTestMW', 0, 1000000, 'Largest load to test on the transmission case (MW)')
		if values['transmissionMaxTestMW'] < values['requestedMW']:
			raise ValueError('The largest load to test on the transmission case must be at least the requested load.')
		if values['transmissionDispatch'] not in _DISPATCH:
			raise ValueError('Choose DC power flow or DC optimal power flow for the transmission screen.')
		try:
			bus = float(values['transmissionBus'])
		except (TypeError, ValueError):
			bus = math.nan
		if not math.isfinite(bus) or not bus.is_integer() or bus < 0:
			raise ValueError(f'Transmission bus "{values["transmissionBus"]}" must be a whole MATPOWER bus number.')
		values['transmissionBus'] = int(bus)
	return values


def _busName(text):
	"""A plain OpenDSS bus name: no phase suffix, spaces, quotes or other command syntax."""
	name = str(text or '').strip()
	if not name:
		raise ValueError('Enter the feeder bus where the load would connect.')
	if not _BUS_NAME.fullmatch(name):
		raise ValueError(f'Bus "{name}" is not a valid bus name. Enter the bus name only, without phase numbers '
			'such as .1.2.3, spaces, quotes, brackets or equals signs.')
	return name.lower()


def _readShape(text):
	"""Return the load points to check: (feeder multiplier, facility share, hour) for every hour that no other hour
	exceeds in both feeder load and facility load, merged into at most _MAX_HOURS points by _boundHours, with the
	frontier hours each point stands for. Each column is divided by its own maximum."""
	rows = list(csv.reader(io.StringIO(text)))
	rows = [row for row in rows if any(cell.strip() for cell in row)]
	if not rows:
		raise ValueError('The hourly load shape file is empty. Upload a CSV file with a facility column, or choose a flat load.')
	header = [cell.strip().lower() for cell in rows[0]]
	if 'facility' not in header:
		raise ValueError('The hourly load shape file needs a header row with a facility column and, optionally, a feeder column.')
	columns = [header.index('facility')] + ([header.index('feeder')] if 'feeder' in header else [])
	values = []
	for number, row in enumerate(rows[1:], 2):
		try:
			cells = [float(row[i]) for i in columns]
		except (IndexError, ValueError):
			raise ValueError(f'Row {number} of the hourly load shape needs a number in each column.') from None
		if not all(math.isfinite(x) and x >= 0 for x in cells):
			raise ValueError(f'Row {number} of the hourly load shape has a negative or nonfinite value.')
		values.append(cells)
	if not 24 <= len(values) <= 8784:
		raise ValueError(f'The hourly load shape needs 24 to 8784 rows of hourly values, not {len(values)}.')
	table = np.array(values)
	peaks = table.max(axis=0)
	if (peaks <= 0).any():
		raise ValueError('Each load shape column needs at least one positive value.')
	table = table / peaks
	facility = table[:, 0]
	feeder = table[:, 1] if table.shape[1] > 1 else np.ones(len(table))
	# Voltage drop and loading increase with both the feeder load and the facility load, so the worst hour
	# lies on this frontier. Scan from the highest feeder load and keep each hour that raises the facility load.
	hours, best = [], -1
	for i in sorted(range(len(table)), key=lambda i: (-feeder[i], -facility[i], i)):
		if facility[i] > best:
			hours.append((float(feeder[i]), float(facility[i]), i + 1))
			best = facility[i]
	points, covers, excess = _boundHours(hours)
	return dict(hours=points, covers=covers, excess=excess, frontier=len(hours), rows=len(values), hasFeeder=table.shape[1] > 1)


def _boundHours(frontier, limit=_MAX_HOURS):
	"""Cover the frontier with at most limit load points (feeder multiplier, facility share, hour). Return the points, the
	frontier hours each one stands for, and the most by which a point exceeds an hour it stands for, in per unit of the
	column's peak. Along the frontier, from the feeder peak hour to the facility peak hour, feeder load falls and facility
	load rises. A frontier of at most limit hours is checked as it is. Otherwise both end hours are still checked as they
	are, and the hours between are split into the fewest runs of neighbors whose feeder load and facility load each vary by
	at most a tolerance: the smallest multiple of 0.1% of peak that leaves at most limit points. Each run is checked once,
	at its first hour's feeder load and its last hour's facility load, the highest of each in the run, and is labeled by its
	first hour, the one with the highest feeder load. The other hours of a run can fall anywhere in the year. That point is
	at or above every hour in the run in both loads. Where voltage drop and loading rise with load, as the frontier already
	assumes, a size that passes the point passes each hour in the run, so merging can lower the limit but not raise it."""
	if len(frontier) <= limit:
		return list(frontier), [[hour] for _, _, hour in frontier], 0.0
	middle = frontier[1:-1]

	def runs(tolerance):
		found, start = [], 0
		for i in range(1, len(middle) + 1):
			# The small allowance keeps rounding in the per-unit values from splitting a run.
			if i == len(middle) or middle[start][0] - middle[i][0] > tolerance + 1e-9 or middle[i][1] - middle[start][1] > tolerance + 1e-9:
				found.append(middle[start:i])
				start = i
		return found

	# Greedy runs are the fewest for a tolerance, and their number falls as the tolerance grows. At 100% of peak every
	# hour between the two ends is one run, so the search always ends.
	low, high = 0, 1000
	while low < high:
		step = (low + high) // 2
		if len(runs(step / 1000)) <= limit - 2:
			high = step
		else:
			low = step + 1
	groups = [[frontier[0]]] + runs(high / 1000) + [[frontier[-1]]]
	points = [(group[0][0], group[-1][1], group[0][2]) for group in groups]
	excess = max(max(group[0][0] - group[-1][0], group[-1][1] - group[0][1]) for group in groups)
	return points, [[hour for _, _, hour in group] for group in groups], excess


class _Feeder:
	"""One OpenDSS circuit in a private engine, compiled fresh for every solve so regulator taps and switched capacitors
	never carry over from another load level. OpenDSS's error text can quote a file it read, so no error passes it on:
	each names the line of the circuit or the step that failed instead."""

	def __init__(self, commands, tree, minVoltage, maxVoltage, folder):
		self.commands = commands
		self.minVoltage, self.maxVoltage = minVoltage, maxVoltage
		self.ctx = dss = opendss._newContext()
		# Compile line by line once, to name a line OpenDSS rejects. Later solves compile the whole circuit at once.
		self._run('clear', 'OpenDSS could not start a new circuit.')
		# The commands use no files. Should OpenDSS write one, it goes to the model folder.
		dss.Basic.DataPath(str(folder))
		for number, line in enumerate(commands.split('\n'), 1):
			pairs = flexibility._parse(line)
			what = pairs[1][1] if pairs[1][0] == 'object' else pairs[1][0]
			self._run(line, f'OpenDSS rejected line {number} of {_CIRCUIT_FILE}, {pairs[0][1]} {what}. Check it in the circuit editor.')
		self._settings()
		self._run('solve', _UNSOLVED)
		if not dss.Solution.Converged():
			raise ValueError(_UNSOLVED)
		self.bases = {}
		for bus in dss.Circuit.AllBusNames():
			dss.Circuit.SetActiveBus(bus)
			self.bases[bus.lower()] = dss.Bus.kVBase()
		self.checked = {bus for bus, kv in self.bases.items() if 0 < kv <= _MAX_CHECKED_KV_LN}
		stated = {row.get('object', '').lower() for row in tree if 'normamps' in row}
		self.rated, self.unrated = set(), []
		for line in dss.Lines:
			name = line.Name().lower()
			if line.IsSwitch():
				continue
			if f'line.{name}' in stated or f'linecode.{line.LineCode().lower()}' in stated:
				self.rated.add(name)
			else:
				self.unrated.append(name)
		self.loadNames = {name.lower() for name in dss.Loads.AllNames()}
		self.newLoad = _NEW_LOAD
		while self.newLoad in self.loadNames:
			self.newLoad += '_'

	def _run(self, text, problem):
		"""Run OpenDSS commands. On an error, raise problem without OpenDSS's own message, which stays out of the traceback."""
		try:
			self.ctx.Text.Commands(text)
		except Exception:
			raise ValueError(problem) from None

	def _compile(self):
		self._run('clear\n' + self.commands, f'OpenDSS rejected {_CIRCUIT_FILE}. Check the feeder in the circuit editor.')
		self._settings()

	def _settings(self):
		"""Snapshot mode, and each bus's voltage base, as opendss.fill_voltage_bases sets them, in this engine."""
		dss = self.ctx
		self._run('set mode=snapshot\nset year=0\nmakebuslist', 'OpenDSS could not set up the snapshot solution.')
		bases = {}
		for bus in dss.Circuit.AllBusNames():
			dss.Circuit.SetActiveBus(bus)
			if dss.Bus.kVBase() > 0:
				bases[bus] = dss.Bus.kVBase()
		if len(bases) < dss.Circuit.NumBuses():
			self._run('calcvoltagebases', 'OpenDSS could not calculate the voltage bases. Check the feeder\'s voltage bases.')
			for bus, kv in bases.items():
				self._run(f'setkvbase bus={opendss.dssConvert._dss_name(bus)} kvln={kv}', 'OpenDSS could not keep a bus voltage base.')

	def connection(self, name):
		"""How the new load connects at a bus: three-phase delta, single-phase line to line, or line to neutral."""
		dss = self.ctx
		self._compile()
		self._run('solve', _UNSOLVED)
		if dss.Circuit.SetActiveBus(name) < 0:
			buses = sorted(self.bases)
			listed = ', '.join(buses[:25]) + (', ...' if len(buses) > 25 else '')
			raise ValueError(f'Bus "{name}" is not in the feeder. Feeder buses: {listed}')
		base = dss.Bus.kVBase()
		nodes = [node for node, pu in zip(dss.Bus.Nodes(), dss.Bus.puVmagAngle()[::2]) if 1 <= node <= 3 and pu > 0.1]
		if base <= 0 or not nodes:
			raise ValueError(f'Bus "{name}" has no energized phase or no voltage base.')
		if base > _MAX_CHECKED_KV_LN:
			raise ValueError(f'Bus "{name}" is above 34.5 kV. Choose a distribution bus.')
		bus = dss.Bus.Name()
		terminal = opendss.dssConvert._dss_name(bus + ''.join(f'.{n}' for n in nodes))
		if len(nodes) == 3:
			# A large three-phase customer is normally served through its own delta-primary transformer.
			spec = dict(phases=3, conn='delta', kv=base * math.sqrt(3))
		elif len(nodes) == 2:
			spec = dict(phases=1, conn='delta', kv=base * math.sqrt(3))
		else:
			spec = dict(phases=1, conn='wye', kv=base)
		return dict(bus=bus, terminal=terminal, nodes=nodes, kvBase=base, **spec)

	def solve(self, connection, kw, pf, multiplier):
		"""Solve one load level. Return the measurements, or None if the power flow does not converge."""
		dss = self.ctx
		self._compile()
		if multiplier != 1:
			# Snapshot solutions skip the multiplier for fixed loads. Scale every existing load.
			for name in self.loadNames:
				dss.Loads.Name(name)
				dss.Loads.Status(0)
			self._run(f'set loadmult={multiplier!r}', 'OpenDSS could not scale the feeder\'s loads.')
		if kw > 0:
			# Constant power through the study range. status=fixed keeps it out of the multiplier.
			self._run(f'new load.{self.newLoad} bus1={connection["terminal"]} phases={connection["phases"]} '
				f'conn={connection["conn"]} kv={connection["kv"]!r} kw={float(kw)!r} pf={float(pf)!r} model=1 '
				'status=fixed vminpu=0.7 vmaxpu=1.3', f'OpenDSS could not add the load at bus {connection["bus"]}.')
		try:
			dss.Text.Command('solve')
			converged = dss.Solution.Converged()
		except Exception:
			converged = False
		if not converged:
			return None
		voltages = {}
		for node, pu in zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusMagPu()):
			bus, _, phase = node.lower().partition('.')
			# Skip neutrals, dead phases and buses above the distribution class.
			if phase not in ('1', '2', '3') or not pu > 0.1 or bus not in self.checked:
				continue
			low, high = voltages.get(bus, (pu, pu))
			voltages[bus] = (min(low, pu), max(high, pu))
		# Percent of normal ampacity at the higher of a line's two terminals, as opendss.line_loading_percent gives it.
		lines = {}
		for element, percent in zip(dss.PDElements.AllNames(), dss.PDElements.AllPctNorm(AllNodes=True)):
			kind, _, name = element.lower().partition('.')
			if kind == 'line' and name in self.rated:
				lines[name] = percent
		transformers = {}
		for name in [transformer.Name() for transformer in dss.Transformers]:
			# Select the transformer in both interfaces: its winding data and its terminal currents.
			dss.Transformers.Name(name)
			dss.Circuit.SetActiveElement('transformer.' + name)
			dss.Transformers.Wdg(1)
			kva = dss.Transformers.kVA()
			try:
				normal = float(dss.Properties.Value('normhkva'))
			except ValueError:
				normal = 0
			amps = dss.CktElement.NormalAmps()
			if kva > 0 and normal > 0 and amps > 0:
				# The highest winding 1 phase current in percent of the nameplate kVA current. OpenDSS's own
				# normal rating defaults to 110% of nameplate, so scale its normal amps back to the kVA.
				phases = dss.CktElement.NumPhases()
				current = max(dss.CktElement.CurrentsMagAng()[:2 * phases:2])
				transformers[name.lower()] = 100 * current / (amps * kva / normal)
		return dict(voltages=voltages, lines=lines, transformers=transformers)

	def violations(self, measured):
		"""Every check outside its limit, as {(check, element): (value, limit)}."""
		found = {}
		for bus, (low, high) in measured['voltages'].items():
			if low < self.minVoltage:
				found[('Undervoltage', bus)] = (low, self.minVoltage)
			if high > self.maxVoltage:
				found[('Overvoltage', bus)] = (high, self.maxVoltage)
		for kind, values in (('Line', measured['lines']), ('Transformer', measured['transformers'])):
			for name, percent in values.items():
				if percent > 100:
					found[(kind, name)] = (percent, 100.0)
		return found


def _exceedance(check, value, limit):
	"""How far a check is past its limit, in percent of nominal voltage or of rating."""
	if check == 'Undervoltage':
		return 100 * (limit - value)
	if check == 'Overvoltage':
		return 100 * (value - limit)
	return value - limit


def _distributionTrial(feeder, connection, settings, hours, existing, mw):
	"""Solve every checked hour at one size. A check (check, element) in existing fails in some hour with no added load.
	It is reported, not screened, in every hour: an element that is already out of range at one load level cannot set
	the limit, for example when a regulator tap step moves its output bus across the limit at another level."""
	result = dict(mw=mw, converged=True, violations=[], voltageMargin=None, thermalMargin=None, minPu=None, maxPu=None,
		maxLoading=None, buses={}, elements={})
	for multiplier, share, hour in hours:
		measured = feeder.solve(connection, 1000 * mw * share, settings['powerFactor'], multiplier)
		if measured is None:
			result['converged'] = False
			result['violations'].append(dict(check='Power flow', element='did not converge', value=None, limit=None, hour=hour, exceedance=math.inf))
			continue
		for (check, element), (value, limit) in feeder.violations(measured).items():
			if (check, element) not in existing:
				result['violations'].append(dict(check=check, element=element, value=value, limit=limit, hour=hour,
					exceedance=_exceedance(check, value, limit)))
		voltages = measured['voltages'].items()
		margins = [100 * (low - feeder.minVoltage) for bus, (low, high) in voltages if ('Undervoltage', bus) not in existing]
		margins += [100 * (feeder.maxVoltage - high) for bus, (low, high) in voltages if ('Overvoltage', bus) not in existing]
		loadings = {(kind, name): pct for kind, values in (('Line', measured['lines']), ('Transformer', measured['transformers']))
			for name, pct in values.items()}
		thermal = [100 - pct for key, pct in loadings.items() if key not in existing]
		for key, values, pick in (('voltageMargin', margins, min), ('thermalMargin', thermal, min),
				('minPu', [v[0] for _, v in voltages], min), ('maxPu', [v[1] for _, v in voltages], max),
				('maxLoading', list(loadings.values()), max)):
			if values:
				result[key] = pick(values) if result[key] is None else pick(result[key], pick(values))
		for bus, (low, high) in voltages:
			old = result['buses'].get(bus, (low, high))
			result['buses'][bus] = (min(old[0], low), max(old[1], high))
		for key, pct in loadings.items():
			result['elements'][key] = max(pct, result['elements'].get(key, pct))
	# The worst first. Then drop the sort key: an unsolved case has infinite exceedance, which is not valid JSON.
	result['violations'].sort(key=lambda v: -v['exceedance'])
	for violation in result['violations']:
		del violation['exceedance']
	result['passed'] = not result['violations']
	return result


def _requestedFits(requestedMW, passed, limit, high):
	"""Whether the requested size fits, and whether its own test contradicts the search. The search passed the limit and
	failed the first failing size; it did not test the sizes between the two, so either result is consistent there."""
	failMW = high['mw'] if high else None
	fits = passed and (failMW is None or requestedMW < failMW)
	contradicts = (passed and failMW is not None and requestedMW >= failMW) or (not passed and requestedMW <= limit)
	return fits, contradicts


def _bisect(trial, maxMW, points):
	"""Sweep evenly from zero to maxMW, then bisect the first interval that ends in a violation.
	Returns the last passing trial, the first failing trial (None when every size passes) and all trials."""
	evaluated = [trial(maxMW * i / points) for i in range(points + 1)]
	failed = next((i for i, row in enumerate(evaluated) if not row['passed']), None)
	if failed is None:
		return evaluated[-1], None, evaluated
	if failed == 0:
		return None, evaluated[0], evaluated
	low, high = evaluated[failed - 1], evaluated[failed]
	step = maxMW / _RESOLUTION
	while True:
		while high['mw'] - low['mw'] > step:
			middle = trial((low['mw'] + high['mw']) / 2)
			evaluated.append(middle)
			if middle['passed']:
				low = middle
			else:
				high = middle
		# Bisection finds a size where a violation appears, not necessarily the first. A regulator tap step can clear a
		# violation for a narrow range of sizes, so check one step below the limit and search again below it if that fails.
		if low['mw'] <= step:
			break
		below = trial(low['mw'] - step)
		evaluated.append(below)
		if below['passed']:
			break
		high = below
		low = max((row for row in evaluated if row['passed'] and row['mw'] < below['mw']), key=lambda row: row['mw'])
	evaluated.sort(key=lambda row: row['mw'])
	return low, high, evaluated


def _feederPaths(modelDir, inputDict):
	"""The selected feeder's OpenDSS commands, also written to the model folder, and its rows as OpenDSS objects. The
	commands pass the check feederFlexibility and feederQuality use (flexibility.circuit_commands): only object
	definitions with inline data, the voltage bases and the base frequency. No other command, file, user model or saved
	output reaches OpenDSS."""
	name = selectedFeederName(modelDir, inputDict)
	omdPath = Path(modelDir, name + '.omd')
	omd = json.loads(omdPath.read_text(encoding='utf-8'))
	commands = flexibility.circuit_commands(omd['tree'])
	Path(modelDir, _CIRCUIT_FILE).write_text(commands + '\n', encoding='utf-8')
	return name, omdPath, commands, opendss.dssConvert.evilGldTreeToDssTree(omd['tree'])


def _past(value, limit, digits):
	"""The value with enough decimals, up to two more than digits, that a value just past its limit does not print as the limit."""
	shown = next((d for d in range(digits, digits + 2) if round(value, d) != round(limit, d)), digits + 2)
	return f'{value:.{shown}f}'


def _violationText(violation):
	"""One line for the binding constraint, in plain words."""
	if violation is None:
		return ''
	check, element, value = violation['check'], violation['element'], violation['value']
	hour = f' in hour {violation["hour"]}' if violation.get('hour') else ''
	if violation.get('merged'):
		# The other hours of a merged point are near its loads, not near its hour: they can fall anywhere in the year.
		hour = f' at the merged point for hour {violation["hour"]} and {violation["merged"] - 1} other frontier hours'
	if check == 'Power flow':
		return f'OpenDSS power flow did not converge{hour}'
	if check in ('Undervoltage', 'Overvoltage'):
		return f'{check} at bus {element}: {_past(value, violation["limit"], 4)} pu (limit {violation["limit"]:g} pu){hour}'
	return f'{check} {element}: {_past(value, violation["limit"], 2)}% of rating{hour}'


def _distributionScreen(modelDir, inputDict, settings, outData):
	"""Find the limit by bisection at the candidate bus, and optionally at every primary bus."""
	feederName, omdPath, commands, tree = _feederPaths(modelDir, inputDict)
	if settings['loadShape'] == 'hourly':
		# The settings hold the default file name for a saved study that lacks it.
		text = inputText(modelDir, settings, 'loadShapeDataFileName')
		if not text:
			raise ValueError('Upload an hourly load shape file, or choose a flat load shape.')
		shape = _readShape(text)
	else:
		shape = dict(hours=[(1.0, 1.0, None)], covers=[[None]], excess=0.0, frontier=1, rows=0, hasFeeder=False)
	hours = shape['hours']
	# Merged points by their label, the run's hour with the highest feeder load, with the number of frontier hours each
	# stands for.
	merged = {hour: len(covered) for (_, _, hour), covered in zip(hours, shape['covers']) if len(covered) > 1}

	def marked(violations):
		"""Mark violations found at a merged point, so the page does not present them as found in the run's first hour."""
		for violation in violations:
			if violation.get('hour') in merged:
				violation['merged'] = merged[violation['hour']]
		return violations

	feeder = _Feeder(commands, tree, settings['minVoltage'], settings['maxVoltage'], modelDir)

	def screen(busName, points):
		connection = feeder.connection(busName)
		# Checks already outside their limits with no added load, in any hour: {(check, element): (worst value, limit, hour)}.
		existing = {}
		for multiplier, share, hour in hours:
			measured = feeder.solve(connection, 0, settings['powerFactor'], multiplier)
			if measured is None:
				raise ValueError('The feeder does not solve in OpenDSS without the added load' + (f' in hour {hour}.' if hour else '.'))
			for key, (value, limit) in feeder.violations(measured).items():
				if key not in existing or _exceedance(key[0], value, limit) > _exceedance(key[0], *existing[key][:2]):
					existing[key] = (value, limit, hour)
		trial = lambda mw: _distributionTrial(feeder, connection, settings, hours, set(existing), mw)
		low, high, evaluated = _bisect(trial, settings['maxTestMW'], points)
		return connection, existing, low, high, evaluated, trial

	candidate = settings['candidateBus']
	connection, existing, low, high, evaluated, trial = screen(candidate, _SWEEP_POINTS)
	requested = trial(settings['requestedMW'])
	base = evaluated[0]
	limit = low['mw'] if low else 0.0
	marked(requested['violations'][:10] + (high or {}).get('violations', [])[:10])
	binding = high['violations'][0] if high else None
	# Pre-existing violations, with their value at the limit to show whether the load makes them worse.
	atLimit = low or base
	preexisting = []
	for (check, element), (value, limitValue, hour) in sorted(existing.items()):
		if check in ('Undervoltage', 'Overvoltage'):
			later = atLimit['buses'].get(element)
			after = None if later is None else later[0] if check == 'Undervoltage' else later[1]
		else:
			after = atLimit['elements'].get((check, element))
		preexisting.append(dict(check=check, element=element, hour=hour, base=value, atLimit=after, limit=limitValue))
	result = dict(
		feeder=feederName, bus=connection['bus'], phases=len(connection['nodes']), connection=connection['conn'],
		kv=connection['kv'], limitMW=limit, failMW=high['mw'] if high else None, reachedMax=high is None,
		binding=binding, bindingText=_violationText(binding), bindingAll=(high or {}).get('violations', [])[:10],
		requestedPasses=requested['passed'], requestedViolations=requested['violations'][:10],
		resolutionMW=settings['maxTestMW'] / _RESOLUTION, maxTestMW=settings['maxTestMW'],
		preexisting=preexisting, unratedLines=sorted(feeder.unrated), ratedLines=sorted(feeder.rated),
		checkedBuses=len(feeder.checked),
		hours=[dict(hour=h, feeder=m, facility=f, covers=len(covered)) for (m, f, h), covered in zip(hours, shape['covers'])],
		shapeRows=shape['rows'], shapeHasFeeder=shape['hasFeeder'], loadShape=settings['loadShape'],
		# How many hours were checked, and why the others were not: an hour that another hour matches or exceeds in both
		# feeder and facility load is dominated, and a frontier hour in a merged point is checked at or above its loads.
		hoursChecked=len(hours), frontierHours=shape['frontier'], hoursDominated=shape['rows'] - shape['frontier'] if shape['rows'] else 0,
		hoursMerged=sum(merged.values()), mergedPoints=len(merged), mergeExcess=shape['excess'], maxHoursChecked=_MAX_HOURS,
		minVoltage=settings['minVoltage'], maxVoltage=settings['maxVoltage'],
		sweep=[dict(mw=row['mw'], voltageMargin=row['voltageMargin'], thermalMargin=row['thermalMargin'],
			minPu=row['minPu'], maxPu=row['maxPu'], maxLoading=row['maxLoading'], passed=row['passed']) for row in evaluated],
	)
	result['fits'], result['nonMonotonic'] = _requestedFits(settings['requestedMW'], requested['passed'], limit, high)
	# Per-bus results in the map's coloring file format: bus name first, then values.
	busRows = {bus: dict(minPu=v[0], maxPu=v[1]) for bus, v in atLimit['buses'].items()}
	if settings['screenAllBuses'] == 'yes':
		primary = sorted(bus for bus, kv in feeder.bases.items() if _PRIMARY_KV_LN[0] < kv <= _PRIMARY_KV_LN[1])
		allBuses = []
		for bus in primary:
			try:
				_, _, busLow, busHigh, _, _ = screen(bus, _ALL_BUS_POINTS)
			except ValueError as error:
				# For example a bus that an open switch de-energizes. Keep the other buses' results.
				allBuses.append(dict(bus=bus, limitMW=None, reachedMax=False, binding=f'Not screened: {error}'))
				continue
			busLimit = busLow['mw'] if busLow else 0.0
			allBuses.append(dict(bus=bus, limitMW=busLimit, reachedMax=busHigh is None,
				binding=_violationText(marked(busHigh['violations'][:1])[0]) if busHigh else ''))
			busRows.setdefault(bus, {})['limitMW'] = busLimit
		result['allBuses'] = allBuses
	outData['distribution'] = result
	omd = json.loads(omdPath.read_text(encoding='utf-8'))
	_writeBusCsv(modelDir, busRows, settings['screenAllBuses'] == 'yes', _busNames(omd))
	_busMap(modelDir, omd, outData)


_BUS_CSV = 'largeLoadBuses.csv'


def _busNames(omd):
	"""OpenDSS gives bus names in lowercase. The map and the circuit editor's Color circuit match the feeder's names exactly."""
	return {str(row.get('name', '')).lower(): row['name'] for row in omd.get('tree', {}).values()
		if isinstance(row, dict) and row.get('object') == 'bus' and 'name' in row}


def _writeBusCsv(modelDir, rows, withLimits, names):
	"""Write per-bus results in the coloring file format of the feeder map: a header, then the bus name, as the feeder
	spells it, and values."""
	columns = ['minimum voltage at limit (pu)', 'maximum voltage at limit (pu)'] + (['load limit (MW)'] if withLimits else [])
	with open(Path(modelDir, _BUS_CSV), 'w', newline='') as f:
		writer = csv.writer(f)
		writer.writerow(['bus'] + columns)
		for bus in sorted(rows):
			row = rows[bus]
			cells = [row.get('minPu'), row.get('maxPu')] + ([row.get('limitMW')] if withLimits else [])
			writer.writerow([names.get(bus, bus)] + ['' if value is None else f'{value:.6g}' for value in cells])


def _busMap(modelDir, omd, outData):
	"""Color the feeder map by the per-bus results. Build it in a temporary folder so the model folder gets no extra files."""
	text = Path(modelDir, _BUS_CSV).read_text()
	column = '3' if len(next(csv.reader(io.StringIO(text)))) > 3 else '1'
	omd['attachments'] = {'coloringFiles': {_BUS_CSV: {'csv': text, 'colorOnLoadColumnIndex': column}}}
	with tempfile.TemporaryDirectory() as folder:
		path = Path(folder, 'color.omd')
		path.write_text(json.dumps(omd))
		geo.map_omd(path, folder, open_browser=False)
		outData['busMap'] = Path(folder, 'geoJson_offline.html').read_text(encoding='utf-8')


def _readCase(modelDir, inputDict):
	"""Read the uploaded MATPOWER version 2 case, or an OMF network (.omt) JSON file, without executing code."""
	text = inputText(modelDir, inputDict, 'transmissionCaseDataFileName')
	if not text.strip():
		raise ValueError('Upload a transmission case (MATPOWER .m file), or turn off the transmission screen.')
	try:
		if text.lstrip().startswith('{'):
			case = json.loads(text)
			if not isinstance(case, dict) or not all(isinstance(case.get(table), dict) for table in ('bus', 'gen', 'branch')):
				raise ValueError('An OMF network file needs bus, gen and branch tables.')
			network.netToPpc(case)
		else:
			case = network.parse(text, filePath=False)
	except (ValueError, KeyError, TypeError, AttributeError) as error:
		raise ValueError(f'The transmission case could not be read: {error}') from None
	return case


def _transmissionTrial(case, busKey, dispatch, mw):
	"""Add load at one bus, solve the DC base case, then trip each branch with the transmission model's outage screen."""
	net = copy.deepcopy(case)
	net['bus'][busKey]['Pd'] = repr(float(net['bus'][busKey]['Pd']) + mw)
	ppc = network.netToPpc(net)
	options, _ = transmissionModel._solverOptions({'model': dispatch})
	graph, lines, units = transmissionModel._planningNetwork(ppc)
	# MATPOWER reads a rateA of 0 as unlimited, so those branches are never overloaded.
	result = dict(mw=mw, violations=[], contingencies=[], baseLoading=None, worstLoading=None, generators=[],
		inService=len(lines), rated=int((ppc['branch'][lines, RATE_A] > 0).sum()))
	try:
		if dispatch == 'DC-OPF-N1':
			solved, _ = transmissionModel._optimalFlow(ppc, net['gen'], units, options)
		else:
			solved, _ = transmissionModel._solve(ppc, nx.Graph(graph), options, 0)
	except ValueError as error:
		result['violations'].append(dict(key=('Base case', 'not solved'), outage=None, branches=[], loading=None, text=str(error)))
		result['passed'] = False
		return result
	keys = list(net['branch'])
	branch = solved['branch']
	rated = [i for i in lines if branch[i, RATE_A] > 0]
	loading = {keys[i]: 100 * abs(branch[i, PF]) / branch[i, RATE_A] for i in rated}
	result['baseLoading'] = max(loading.values(), default=None)
	for key, percent in loading.items():
		if percent > 100 + 1e-6:
			result['violations'].append(dict(key=('Base case', key), outage=None, branches=[key], loading=percent,
				text=f'Branch {_branchName(net, key)} at {_past(percent, 100, 1)}% of rateA with all branches in service'))
	rows = transmissionModel._screenOutages(net, solved, graph, lines, options)
	result['contingencies'] = rows
	worst = [row['loading'] for row in rows if row.get('loading') is not None]
	result['worstLoading'] = max(worst, default=None)
	for row in rows:
		if row['status'] == 'Did not converge':
			result['violations'].append(dict(key=(row['id'], 'not solved'), outage=row['id'], branches=[], loading=None,
				text=f'Outage of branch {_branchName(net, row["id"])} did not solve'))
		for key in row.get('overloaded', []):
			result['violations'].append(dict(key=(row['id'], key), outage=row['id'], branches=[key], loading=row['loading'],
				text=f'Outage of branch {_branchName(net, row["id"])} overloads branch {_branchName(net, key)}'))
	gen = solved['gen']
	genKeys = list(net['gen'])
	result['generators'] = [dict(id=genKeys[i], bus=int(gen[i, GEN_BUS]), mw=float(gen[i, PG]), minimum=float(ppc['gen'][i, PMIN]),
		maximum=float(ppc['gen'][i, PMAX])) for i in units]
	return result


def _branchName(net, key):
	"""A branch by its record number and end buses, as the transmission model's tables show it."""
	row = net['branch'][key]
	return f'{key} ({row["fbus"]}–{row["tbus"]})'


def _transmissionScreen(modelDir, inputDict, settings, outData):
	"""Find the limit by bisection at a MATPOWER bus against new DC N-1 overloads."""
	case = _readCase(modelDir, settings)
	number = settings['transmissionBus']
	matches = [key for key, row in case['bus'].items() if float(row['bus_i']) == number]
	if not matches:
		buses = sorted(int(float(row['bus_i'])) for row in case['bus'].values())
		listed = ', '.join(map(str, buses[:30])) + (', ...' if len(buses) > 30 else '')
		raise ValueError(f'Transmission bus {number} is not in the case. Case buses: {listed}')
	busKey = matches[0]
	if float(case['bus'][busKey]['type']) == NONE:
		raise ValueError(f'Transmission bus {number} is isolated (type 4). Choose an in-service bus.')
	dispatch = settings['transmissionDispatch']
	base = _transmissionTrial(case, busKey, dispatch, 0)
	if not base['rated']:
		raise ValueError('No in-service branch in the transmission case has a rateA rating, so the N-1 screen would check '
			'nothing. Add branch ratings to the case, or turn off the transmission screen.')
	if any(v['key'][1] == 'not solved' and v['outage'] is None for v in base['violations']):
		raise ValueError('The transmission case does not solve without the added load: ' + base['violations'][0]['text'])
	existing = {v['key'] for v in base['violations']}

	def trial(mw):
		row = base if mw == 0 else _transmissionTrial(case, busKey, dispatch, mw)
		new = [v for v in row['violations'] if v['key'] not in existing]
		# The highest loading first. An unsolved case is the most severe. On a tie, such as a radial branch that carries the
		# same flow in every case, the overload with all branches in service comes first.
		new.sort(key=lambda v: (-(round(v['loading'], 6) if v['loading'] is not None else math.inf), v['outage'] is not None))
		return dict(row, passed=not new, newViolations=new)

	maxMW = settings['transmissionMaxTestMW']
	low, high, evaluated = _bisect(trial, maxMW, _SWEEP_POINTS)
	requested = trial(settings['requestedMW'])
	limit = low['mw'] if low else 0.0
	binding = high['newViolations'][0] if high else None
	atLimit = low or evaluated[0]
	net = case
	result = dict(
		bus=number, dispatch=dispatch, dispatchText=_DISPATCH[dispatch], limitMW=limit, failMW=high['mw'] if high else None,
		reachedMax=high is None, binding=_jsonViolation(binding), bindingText=binding['text'] if binding else '',
		bindingAll=[_jsonViolation(v) for v in (high or {}).get('newViolations', [])[:10]],
		requestedPasses=requested['passed'], requestedViolations=[_jsonViolation(v) for v in requested['newViolations'][:10]],
		resolutionMW=maxMW / _RESOLUTION, maxTestMW=maxMW,
		preexisting=[_jsonViolation(v) for v in base['violations']],
		islanding=[row['id'] for row in base['contingencies'] if row['status'] == 'Islanded'],
		inServiceBranches=base['inService'], unratedBranches=base['inService'] - base['rated'],
		contingencies=[dict(id=row['id'], start=row['start'], end=row['end'], status=row['status'], worst=row.get('worst'),
			loading=row.get('loading'), overloaded=row.get('overloaded', [])) for row in atLimit['contingencies']],
		generators=atLimit['generators'],
		sweep=[dict(mw=row['mw'], baseLoading=row['baseLoading'], worstLoading=row['worstLoading'], passed=row['passed']) for row in evaluated],
	)
	result['generatorLimits'] = [g['id'] for g in atLimit['generators'] if not g['minimum'] - 1e-4 <= g['mw'] <= g['maximum'] + 1e-4]
	result['fits'], result['nonMonotonic'] = _requestedFits(settings['requestedMW'], requested['passed'], limit, high)
	outData['transmission'] = result


def _jsonViolation(violation):
	if violation is None:
		return None
	return dict(outage=violation['outage'], branches=violation['branches'], loading=violation['loading'], text=violation['text'])


def work(modelDir, inputDict):
	"""Run the selected screens and summarize the limits against the requested load."""
	settings = _settings(inputDict)
	modelDir, cwd = os.path.abspath(modelDir), os.getcwd()
	outData = dict(requestedMW=settings['requestedMW'], powerFactor=settings['powerFactor'], summary=[])
	try:
		if settings['runDistribution'] == 'yes':
			_distributionScreen(modelDir, inputDict, settings, outData)
	finally:
		# The private OpenDSS engine may not change the working directory, but restore it in any case.
		os.chdir(cwd)
	if settings['runTransmission'] == 'yes':
		_transmissionScreen(modelDir, inputDict, settings, outData)
	for key, label in (('distribution', 'Distribution'), ('transmission', 'Transmission N-1')):
		if key in outData:
			row = outData[key]
			where = f"bus {row['bus']} of {row['feeder']}" if key == 'distribution' else f"bus {row['bus']}, {row['dispatchText']}"
			outData['summary'].append(dict(screen=label, where=where, requestedMW=settings['requestedMW'], limitMW=row['limitMW'],
				reachedMax=row['reachedMax'], binding=row['bindingText'] or f"No violation up to {row['maxTestMW']:g} MW", fits=row['fits']))
	outData['fits'] = all(row['fits'] for row in outData['summary'])
	outData['stdout'] = 'Success'
	outData['stderr'] = ''
	return outData


def runtimeEstimate(modelDir):
	''' Estimated runtime of model in minutes. '''
	return 1.0


@neoMetaModel_test_setup
def _tests():
	"""Run both screens on the bundled IEEE 13 feeder and case9 network, offline."""
	modelLoc = Path(__neoMetaModel__._omfDir, 'data', 'Model', 'admin', 'Automated Testing of ' + modelName)
	shutil.rmtree(modelLoc, ignore_errors=True)
	assert new(modelLoc)
	__neoMetaModel__.renderAndShow(modelLoc)
	__neoMetaModel__.runForeground(modelLoc)
	with open(Path(modelLoc, 'allOutputData.json')) as f:
		out = json.load(f)
	assert 0 < out['distribution']['limitMW'] < out['distribution']['maxTestMW'], out['distribution']['limitMW']
	assert out['distribution']['binding'] is not None
	assert 49.5 < out['transmission']['limitMW'] < 50.5, out['transmission']['limitMW']
	__neoMetaModel__.renderAndShow(modelLoc)


if __name__ == '__main__':
	_tests()
