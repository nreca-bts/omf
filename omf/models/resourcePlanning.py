"""Screen G&T resource adequacy and stage capacity additions at minimum expected cost."""
import csv
from itertools import product
import json
import math
from pathlib import Path
import re
import tempfile

import numpy as np
from scipy.stats import binom

from omf.models import __neoMetaModel__ as meta
from omf.models.__neoMetaModel__ import *  # Common model actions used by the web server.

modelName, template = meta.metadata(__file__)
tooltip = 'Estimate shortage risk and ELCC, and compare staged capacity additions with storage and retirements, at a G&T cooperative.'
hidden = False
# label, default, minimum, maximum, integer
FIELDS = {
	'years': ('Planning years', 10, 1, 30, True),
	'growth': ('Demand growth (%/yr)', 2, -50, 20, False),
	'discount': ('Real discount rate (%)', 5, 0, 100, False),
	'units': ('Existing firm units', 12, 0, 100, True),
	'unitMW': ('MW per existing unit', 10, 0.01, 10000, False),
	'outage': ('Existing forced outage (%)', 4, 0, 100, False),
	'fuel': ('Existing cost ($/MWh)', 45, 0, 10000, False),
	'existingPV': ('Existing renewable MW', 10, 0, 100000, False),
	'blockMW': ('New firm block (MW)', 10, 0.01, 10000, False),
	'blockOutage': ('New forced outage (%)', 3, 0, 100, False),
	'blockFuel': ('New firm cost ($/MWh)', 90, 0, 10000, False),
	'blockCost': ('Firm cost ($/kW-yr)', 115, 0, 10000, False),
	'maxFirm': ('Firm block limit', 8, 0, 15, True),
	'pvMW': ('Renewable block (MW)', 10, 0.01, 10000, False),
	'pvCost': ('Renewable cost ($/kW-yr)', 95, 0, 10000, False),
	'maxPV': ('Renewable block limit', 8, 0, 15, True),
	'target': ('Shortage limit (h/yr)', 2.4, 0, 8760, False),
	'voll': ('Unserved cost ($/MWh)', 10000, 0, 1000000, False)
}
template.globals = dict(template.globals, resourceFields=FIELDS)
# One row per existing or committed resource. Blank optional cells take their defaults.
RESOURCE_COLUMNS = ['name', 'type', 'MW', 'forced_outage_pct', 'cost_per_MWh', 'fixed_cost_per_kW_yr',
	'online_year', 'retire_year', 'duration_h', 'efficiency_pct', 'profile']
RESOURCE_TYPES = ('thermal', 'solar', 'wind', 'storage')
# Report names for the fleet and candidates set by the number inputs.
BUILT_IN = ('Existing firm fleet', 'Existing renewable', 'New firm blocks', 'New renewable blocks', 'Next firm block', 'Next renewable block')
OUTPUTS = ('output_resourceplan.csv', 'output_resourcedetail.csv', 'output_resourceelcc.csv')
# Storage outages are enumerated (2^n load cases), and a capacity table must fit in memory.
MAX_RESOURCES, MAX_STORAGE, MAX_STATES = 100, 4, 200000
# Chart groups, in legend order. The page gives each group a fixed color.
CATEGORIES = ('Existing firm fleet', 'Scheduled thermal', 'Solar and wind', 'Storage', 'New firm blocks', 'New renewable blocks')


def new(modelDir):
	"""Use synthetic coincident periods totaling a non-leap year and an empty scheduled resource table."""
	inputs = {key: str(field[1]) for key, field in FIELDS.items()}
	inputs.update(modelType=modelName, profileDataFileName='input_resourceProfile.csv',
		profileUIDisplay='annual-demand-renewable-profile.csv', resourcesDataFileName='input_resources.csv',
		resourcesUIDisplay='scheduled-resources.csv')
	return meta.new(modelDir, inputs, files={'profileDataFileName': 'resource-planning/annual-demand-renewable-profile.csv',
		'resourcesDataFileName': 'resource-planning/scheduled-resources.csv'})


def _fileName(inputs, key, label):
	name = inputs.get(key)
	if not isinstance(name, str) or Path(name).name != name or '\\' in name or not name.lower().endswith('.csv') or name.casefold() in OUTPUTS:
		raise ValueError(f'Choose a {label} CSV in the model folder.')
	return name


def _study(modelDir, inputs):
	"""Validate the inputs. Return the numbers and the profile years, scheduled resources and calculation path."""
	p = {}
	for key, (label, _, lo, hi, whole) in FIELDS.items():
		try:
			value = float(inputs[key])
		except (KeyError, TypeError, ValueError):
			value = math.nan
		if not lo <= value <= hi or (whole and not value.is_integer()):
			raise ValueError(f'{label} must be {"a whole number " if whole else ""}from {lo} to {hi}.')
		p[key] = int(value) if whole else value
	name = _fileName(inputs, 'profileDataFileName', 'resource profile')
	path = Path(modelDir, name)
	if not path.is_file() or path.is_symlink():
		raise ValueError('Choose a resource profile CSV in the model folder.')
	years, columns = _profile(path)
	resources = []
	# Studies saved before scheduled resources have no table. A cleared table is no table.
	if inputs.get('resourcesDataFileName'):
		table = _fileName(inputs, 'resourcesDataFileName', 'scheduled resource')
		if table.casefold() == name.casefold():
			raise ValueError('Use different files for the profile and the scheduled resources.')
		path = Path(modelDir, table)
		if path.is_symlink():
			raise ValueError('Choose a scheduled resource CSV in the model folder.')
		if path.is_file():
			resources = _resources(path, columns)
	# Rows of at least one hour that total 8,760 are one-hour rows only when there are 8,760 of them.
	hourly = all(len(year['hours']) == 8760 for year in years)
	if not hourly and any(r['type'] == 'storage' for r in resources):
		raise ValueError('Storage needs a chronological profile with 8,760 one-hour rows in each year.')
	return p, dict(years=years, hourly=hourly, resources=resources, profile=years[0]['table'][:3],
		legacy=not resources and len(years) == 1)


def _inputs(modelDir, inputs):
	"""Return the numbers and the first profile year as hours, demand and renewable output rows."""
	p, study = _study(modelDir, inputs)
	return p, study['profile']


def _profile(path):
	"""Read hours,demand_MW,renewable_pu rows, optionally after a year column and before more _pu columns."""
	years = []
	with path.open(encoding='utf-8-sig', newline='') as stream:
		reader = csv.reader(stream, strict=True)
		header = next(reader, [])
		dated = header[:1] == ['year']
		extra = header[3 + dated:]
		if (header[dated:3 + dated] != ['hours', 'demand_MW', 'renewable_pu'] or len(set(extra)) != len(extra)
			or not all(re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,30}_pu', c) and c != 'renewable_pu' for c in extra)):
			raise ValueError('Expected hours,demand_MW,renewable_pu, optionally after a year column and before more _pu columns.')
		for i, row in enumerate(reader, 2):
			try:
				values = list(map(float, row))
				if len(values) != len(header):
					raise ValueError
				year = values.pop(0) if dated else 1.
				count, mw, *pu = values
				if not (year.is_integer() and count.is_integer() and 1 <= count <= 8760 and 0 <= mw <= 1e7 and all(0 <= x <= 1 for x in pu)):
					raise ValueError
			except ValueError:
				raise ValueError(f'Check profile row {i}. Use whole hours, nonnegative MW and a renewable fraction from 0 to 1.') from None
			if year == len(years) + 1 and year <= 30:
				years.append([])
			elif year != len(years):
				raise ValueError(f'Check profile row {i}. Number the years 1, 2, 3 and so on, up to 30, and keep the rows of each year together.')
			years[-1].append((count, mw, *pu))
			if len(years[-1]) > 8760:
				raise ValueError('Use at most 8,760 periods.')
	if not years:
		raise ValueError('Profile hours must total 8,760.')
	for number, rows in enumerate(years, 1):
		if sum(row[0] for row in rows) != 8760:
			raise ValueError(f'Profile hours must total 8,760{f" in year {number}" if dated else ""}.')
	columns = header[2 + dated:]
	tables = [np.array(rows).T for rows in years]
	return [dict(table=t, hours=t[0], demand=t[1], pu=dict(zip(columns, t[2:]))) for t in tables], columns


def _number(cells, key, lo, hi, default=None, whole=False):
	text = cells[key]
	if text == '':
		if default is None:
			raise ValueError(f'enter {key}.')
		return default
	try:
		value = float(text)
	except ValueError:
		value = math.nan
	if not lo <= value <= hi or (whole and not value.is_integer()):
		raise ValueError(f'{key} must be {"a whole number " if whole else ""}from {lo} to {hi}.')
	return int(value) if whole else value


def _resource(cells, columns, names):
	if cells is None:
		raise ValueError(f'use {len(RESOURCE_COLUMNS)} cells, one per column.')
	name = cells['name']
	# A name that starts with a letter or digit cannot start a spreadsheet formula in the output CSVs.
	if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9 _.()&/#+-]{0,39}', name):
		raise ValueError('start the name with a letter or digit and use at most 40 letters, digits, spaces and _.()&/#+- characters.')
	if name.casefold() in names:
		raise ValueError(f'the name {name} is already in use.')
	names.add(name.casefold())
	kind = cells['type'].casefold()
	if kind not in RESOURCE_TYPES:
		raise ValueError('type must be thermal, solar, wind or storage.')
	r = dict(name=name, type=kind, MW=_number(cells, 'MW', 0.001, 100000),
		outage=_number(cells, 'forced_outage_pct', 0, 100, 0.), cost=_number(cells, 'cost_per_MWh', 0, 10000, 0.),
		fixed=_number(cells, 'fixed_cost_per_kW_yr', 0, 10000, 0.), online=_number(cells, 'online_year', 1, 30, 1, True))
	r['retire'] = _number(cells, 'retire_year', r['online'] + 1, 100, 0, True) or None
	variable, storage = kind in ('solar', 'wind'), kind == 'storage'
	if variable and r['outage']:
		raise ValueError('solar and wind output comes from the profile. Leave forced_outage_pct blank.')
	if kind != 'thermal' and r['cost']:
		raise ValueError('cost_per_MWh applies to thermal resources only. Leave it blank.')
	for key, used in (('duration_h', storage), ('efficiency_pct', storage), ('profile', variable)):
		if not used and cells[key]:
			raise ValueError(f'{key} applies to {"storage" if key != "profile" else "solar and wind"} only. Leave it blank.')
	if storage:
		r.update(duration=_number(cells, 'duration_h', 0.01, 1000), efficiency=_number(cells, 'efficiency_pct', 1, 100))
	if variable:
		r['profile'] = cells['profile'] or 'renewable_pu'
		if r['profile'] not in columns:
			raise ValueError('profile must name a column of the profile file, such as renewable_pu.')
	return r


def _resources(path, columns):
	"""Read the scheduled resources table."""
	resources, names = [], {name.casefold() for name in BUILT_IN}
	with path.open(encoding='utf-8-sig', newline='') as stream:
		reader = csv.reader(stream, strict=True)
		header = next(reader, None)
		if header is None:
			return resources
		if [c.strip() for c in header] != RESOURCE_COLUMNS:
			raise ValueError('Expected scheduled resource columns ' + ','.join(RESOURCE_COLUMNS) + '.')
		for i, cells in enumerate(reader, 2):
			if not any(c.strip() for c in cells):
				continue
			try:
				row = dict(zip(RESOURCE_COLUMNS, (c.strip() for c in cells))) if len(cells) == len(RESOURCE_COLUMNS) else None
				resources.append(_resource(row, columns, names))
			except ValueError as error:
				raise ValueError(f'Check scheduled resource row {i}: {error}') from None
			if len(resources) > MAX_RESOURCES:
				raise ValueError(f'Use at most {MAX_RESOURCES} scheduled resources.')
	if sum(r['type'] == 'storage' for r in resources) > MAX_STORAGE:
		raise ValueError(f'Use at most {MAX_STORAGE} storage resources. Combine identical units into one row.')
	return resources


def _supply(p, firm):
	"""Joint states of independent existing and new generators, including complete outages."""
	a = np.arange(p['units'] + 1)[:, None]
	b = np.arange(firm + 1)
	chance = binom.pmf(a, p['units'], 1 - p['outage']/100) * binom.pmf(b, firm, 1 - p['blockOutage']/100)
	base, new = a * p['unitMW'], b * p['blockMW']
	first = base if p['fuel'] <= p['blockFuel'] else new
	return chance, first, base + new


def _periods(hours, demand):
	"""Integrate the net-load duration curve above any set of capacity levels."""
	order = demand.argsort()[::-1]
	load = demand[order]
	h = np.r_[0., np.cumsum(hours[order])]
	mwh = np.r_[0., np.cumsum(load * hours[order])]
	def above(mw):
		# Equal demand and available capacity do not constitute a shortage.
		i = np.searchsorted(-load, -(mw + 1e-9))
		return h[i], np.maximum(mwh[i] - h[i] * mw, 0.)
	return above


def _year(p, profile, year, supplies):
	hours, original, pu = profile
	demand = original * (1 + p['growth']/100) ** (year - 1)
	low, high = sorted((p['fuel'], p['blockFuel']))
	states = {}
	for renew in range(p['maxPV'] + 1):
		output = pu * (p['existingPV'] + renew * p['pvMW'])
		net = np.maximum(demand - output, 0)
		required = float(net @ hours)
		above = _periods(hours, net)
		for firm, (chance, cheap, available) in enumerate(supplies):
			duration, energy = above(available)
			lolh = float(np.sum(chance * duration))
			eue = float(np.sum(chance * energy))
			remaining = float(np.sum(chance * above(cheap)[1]))
			variable = max(0, required - remaining)*low + max(0, remaining - eue)*high
			fixed = 1000 * (renew*p['pvMW']*p['pvCost'] + firm*p['blockMW']*p['blockCost'])
			annual = variable + fixed + eue * p['voll']
			states[firm, renew] = dict(year=year, peakMW=float(demand.max()), netPeakMW=float(net.max()),
				firmMW=firm*p['blockMW'], renewableMW=renew*p['pvMW'], lolh=lolh, eue=eue,
				curtailmentMWh=float(np.maximum(output-demand, 0) @ hours), fixed=fixed, variable=variable,
				shortageCost=eue*p['voll'], annual=annual, present=annual/(1+p['discount']/100)**year)
	return states


def plan(p, profile, rows=None):
	"""Choose a nondecreasing sequence of portfolios subject to each year's reliability target. rows(year) gives each
	year's portfolios; by default they come from the grouped calculation of the profile alone."""
	if rows is None:
		supplies = [_supply(p, i) for i in range(p['maxFirm'] + 1)]
		rows = lambda year: _year(p, profile, year, supplies)
	paths = {(0, 0): (0., [])}
	baseline, first_failure = [], None
	for year in range(1, p['years'] + 1):
		states = rows(year)
		baseline.append(states[0, 0])
		next_paths = {}
		for (f, r), row in states.items():
			if row['lolh'] > p['target'] * (1 + 1e-12):
				continue
			previous = min((v for (i, j), v in paths.items() if i <= f and j <= r),
				key=lambda v: v[0], default=None)
			if previous:
				next_paths[f, r] = (previous[0] + row['present'], previous[1] + [row])
		paths = next_paths
		if not paths and first_failure is None:
			first_failure = year
	cost, selected = min(paths.values(), key=lambda v: v[0], default=(None, []))
	base = sum(r['present'] for r in baseline)
	return dict(baseline=baseline, selected=selected, failedYear=first_failure, basePresent=base,
		planPresent=cost, savings=base-cost if selected else None)


def _units(mw, outage, count=1):
	"""Available MW levels and probabilities of identical, independent two-state units."""
	k = np.arange(count + 1)
	return k * mw, binom.pmf(k, count, 1 - outage/100)


def _convolve(first, second):
	"""Combine independent capacity distributions: add levels, multiply probabilities and merge equal levels."""
	levels = np.add.outer(first[0], second[0]).ravel()
	chance = np.multiply.outer(first[1], second[1]).ravel()
	levels, index = np.unique(np.round(levels, 6), return_inverse=True)
	if len(levels) > MAX_STATES:
		raise ValueError('The firm units have too many distinct capacity combinations. Round unit MW or combine identical units.')
	return levels, np.bincount(index, chance, len(levels))


def copt(units):
	"""Capacity outage probability table of (MW, forced outage %) units as available MW levels and probabilities,
	adding one unit at a time (R. Billinton and R. N. Allan, Reliability Evaluation of Power Systems, 2nd ed., 1996, ch. 2)."""
	table = (np.zeros(1), np.ones(1))
	for mw, outage in units:
		table = _convolve(table, _units(mw, outage))
	return table


def _least(fits, low, high):
	"""Least level in [low, high] at which the nondecreasing test fits holds, for many days at once by bisection.
	Days where it does not hold even at high get high."""
	high = np.where(fits(low), low, high)
	for _ in range(60):
		middle = (low + high) / 2
		ok = fits(middle)
		low, high = np.where(ok, low, middle), np.where(ok, middle, high)
	return high


def _dispatch(net, mw, mwh, efficiency):
	"""Shave each day's peak of hourly net load and refill in the day's lowest hours, with one storage unit that starts
	the year full (peak shaving and valley filling).

	Each calendar day has two levels. The discharge level is the lowest that one full discharge could hold net load to
	that day within the unit's power and energy. The charge level is the lowest at which charging within the unit's
	power, below that level, would take back the energy that discharge uses, divided by the round-trip efficiency. It
	never exceeds the discharge level. Hour by hour, the unit discharges above the discharge level as far as its stored
	energy allows and charges below the charge level as far as its free capacity allows. Hours of surplus, where net load
	is negative, are the lowest, so charging uses them first. All of the round-trip loss is taken on charging. The charge
	level ignores the energy stored at the start of the day, so a unit that ends a day below full is not refilled beyond
	what each later day plans to discharge. The levels come from net load alone, so the schedule is the same in every
	outage state of the other units. Return the hourly charge and discharge MW and the stored MWh at the end of each
	hour."""
	days = net.reshape(-1, 24)
	peak = _least(lambda level: np.maximum(days - level[:, None], 0).sum(1) <= mwh, days.max(1) - mw, days.max(1))
	need = np.maximum(days - peak[:, None], 0).sum(1) / efficiency
	valley = _least(lambda level: np.minimum(np.maximum(level[:, None] - days, 0), mw).sum(1) >= need, days.min(1), peak)
	charge, discharge, stored, energy = [], [], [], mwh
	for load, top, bottom in zip(net.tolist(), np.repeat(peak, 24).tolist(), np.repeat(valley, 24).tolist()):
		take = put = 0.
		if load > top:
			take = min(mw, load - top, energy)
			energy -= take
		elif load < bottom:
			put = min(mw, bottom - load, (mwh - energy) / efficiency)
			energy = min(mwh, energy + put * efficiency)
		charge.append(put)
		discharge.append(take)
		stored.append(energy)
	return np.array(charge), np.array(discharge), np.array(stored)


def _first(risk, level, low, high, tolerance):
	"""Smallest shift in [low, high] at which the nondecreasing risk reaches level, given risk(high) does."""
	while high - low > tolerance:
		middle = (low + high) / 2
		if risk(middle) >= level:
			high = middle
		else:
			low = middle
	return high


def _crossing(risk, level, guess, step, tolerance):
	"""Smallest load increase at which the nondecreasing risk reaches level (level > 0): search out from guess in steps
	that double, then bisect. None if the risk never reaches level."""
	low = high = guess
	for power in range(64):
		if risk(high) >= level:
			break
		low, high = high, guess + step * 2. ** power
	else:
		return None
	# Risk falls to zero as load falls, so this ends.
	while risk(low) >= level:
		high, low, step = low, low - step, 2 * step
	return _first(risk, level, low, high, tolerance)


def _elcc(withRisk, withoutRisk, nameplate, criterion):
	"""Effective load carrying capability of a resource by the preferred method of A. Keane et al., "Capacity Value of
	Wind Power", IEEE Trans. Power Systems 26(2):564-572, 2011, Sec. II-A, after L. L. Garver, "Effective Load Carrying
	Capability of Generating Units", IEEE Trans. Power Apparatus and Systems 85(8):910-919, 1966. Both risks give
	expected shortage hours as a function of a load increase applied equally in every hour. Step 1: move the load until
	the system without the resource just reaches the reliability target. Steps 2 and 3: add the resource and increase the
	load until the target is reached again. ELCC is the difference between the two load increases, each found by
	bisection. The target is the shortage limit, or with a limit of zero the expected shortage hours of the system
	without the resource at the study's own load. Return None when there is no shortage risk to match."""
	mw = float(nameplate)
	tolerance = 1e-7 * max(1., mw)
	target = criterion if criterion > 0 else withoutRisk(0.)
	if target <= 1e-9:
		return None
	shift = _crossing(withoutRisk, target, 0., max(1., mw), tolerance)
	# A resource lowers net load by at most its MW in any hour, so the second search starts one nameplate higher.
	# Charging storage can raise risk, and then the result is negative.
	reach = None if shift is None else _crossing(withRisk, target, shift + mw, max(1., mw), tolerance)
	return None if reach is None else reach - shift


class _Engine:
	"""Evaluate portfolios: a capacity outage probability table of the firm units against net load cases.

	Net load is demand less solar and wind output, plus each storage unit's fixed peak-shaving schedule when the unit is
	available. Storage outages are independent each hour, so each combination of available storage units is a load case
	weighted by its probability."""

	def __init__(self, p, study):
		self.p, self.study = p, study
		self._year, self._loads, self._tables = None, {}, {}

	def demand(self, year):
		"""Profile year (the last one repeats) and its demand. Growth compounds after the last profile year."""
		k = min(year, len(self.study['years']))
		data = self.study['years'][k - 1]
		return data, data['demand'] * (1 + self.p['growth']/100) ** (year - k)

	def active(self, year, drop=None):
		"""Scheduled resources in service: from the start of online_year until the start of retire_year."""
		return [(i, r) for i, r in enumerate(self.study['resources'])
			if r['online'] <= year < (r['retire'] or math.inf) and i != drop]

	def _cache(self, store, key, make):
		# Keep one year at a time. Load curves of hourly profiles are large.
		if key[0] != self._year:
			self._year = key[0]
			self._loads.clear()
			self._tables.clear()
		if key not in store:
			store[key] = make(*key)
		return store[key]

	def loads(self, year, renew, drop=None):
		return self._cache(self._loads, (year, renew, drop), self._makeLoads)

	def tables(self, year, firm, drop=None):
		return self._cache(self._tables, (year, firm, drop), self._makeTables)

	def _makeLoads(self, year, renew, drop):
		p, hourly = self.p, self.study['hourly']
		data, demand = self.demand(year)
		hours = data['hours']
		existing = 0. if drop == 'renewable' else p['existingPV']
		output = data['pu']['renewable_pu'] * (existing + renew * p['pvMW'])
		energy = {'Existing renewable': existing * float(data['pu']['renewable_pu'] @ hours),
			'New renewable blocks': renew * p['pvMW'] * float(data['pu']['renewable_pu'] @ hours)}
		storage, charging = [], {}
		for _, r in self.active(year, drop):
			if r['type'] in ('solar', 'wind'):
				shape = r['MW'] * data['pu'][r['profile']]
				output = output + shape
				energy[r['name']] = float(shape @ hours)
			elif r['type'] == 'storage':
				storage.append(r)
		raw = demand - output
		units, net = [], raw
		for r in storage:
			charge, discharge, _ = _dispatch(net, r['MW'], r['MW'] * r['duration'], r['efficiency'] / 100)
			units.append((r, charge - discharge))
			up = 1 - r['outage'] / 100
			energy[r['name']] = up * float(discharge.sum())
			charging[r['name']] = up * float(charge.sum())
			net = net + charge - discharge
		cases = []
		for states in product((True, False), repeat=len(units)):
			chance = math.prod(1 - r['outage']/100 if up else r['outage']/100 for (r, _), up in zip(units, states))
			if chance <= 0:
				continue
			load = raw + sum(shift for (_, shift), up in zip(units, states) if up)
			daily = _periods(np.ones(365), load.reshape(365, 24).max(1)) if hourly else None
			cases.append((chance, _periods(hours, load), daily, float(np.maximum(-load, 0) @ hours)))
		return dict(cases=cases, peak=float(demand.max()), netPeak=max(float(raw.max()), 0.), energy=energy,
			curtailment=sum(c[0] * c[3] for c in cases), charging=charging)

	def _makeTables(self, year, firm, drop):
		p = self.p
		groups = []
		if p['units'] and drop != 'fleet':
			groups.append(('Existing firm fleet', p['fuel'], _units(p['unitMW'], p['outage'], p['units'])))
		for _, r in self.active(year, drop):
			if r['type'] == 'thermal':
				groups.append((r['name'], r['cost'], _units(r['MW'], r['outage'])))
		if firm:
			groups.append(('New firm blocks', p['blockFuel'], _units(p['blockMW'], p['blockOutage'], firm)))
		# Merit order: the stable sort keeps the existing fleet first among equal costs.
		groups.sort(key=lambda g: g[1])
		cumulative = [(np.zeros(1), np.ones(1))]
		for group in groups:
			cumulative.append(_convolve(cumulative[-1], group[2]))
		return groups, cumulative

	def evaluate(self, year, firm, renew):
		"""Annual results of one portfolio. Expected generation of each firm group in merit order is the drop in
		expected unserved energy when the group joins the cheaper groups (probabilistic production costing)."""
		p, hourly = self.p, self.study['hourly']
		load = self.loads(year, renew)
		groups, cumulative = self.tables(year, firm)
		def expect(table, part, curves=1):
			return sum(c[0] * float(table[1] @ c[curves](table[0])[part]) for c in load['cases'])
		unserved = [expect(table, 1) for table in cumulative]
		energy = {g[0]: max(0., a - b) for g, a, b in zip(groups, unserved, unserved[1:])}
		eue, lolh = unserved[-1], expect(cumulative[-1], 0)
		variable = sum(g[1] * energy[g[0]] for g in groups)
		fixed = 1000 * (renew*p['pvMW']*p['pvCost'] + firm*p['blockMW']*p['blockCost'])
		scheduled = 1000 * sum(r['MW'] * r['fixed'] for _, r in self.active(year))
		annual = variable + fixed + scheduled + eue * p['voll']
		row = dict(year=year, peakMW=load['peak'], netPeakMW=load['netPeak'], firmMW=firm*p['blockMW'],
			renewableMW=renew*p['pvMW'], lolh=lolh, eue=eue, curtailmentMWh=load['curtailment'], fixed=fixed,
			scheduledFixed=scheduled, variable=variable, shortageCost=eue*p['voll'], annual=annual,
			present=annual/(1+p['discount']/100)**year)
		days = expect(cumulative[-1], 0, 2) if hourly else None
		return row, dict(energy={**load['energy'], **energy}, loleDays=days)

	def states(self, year):
		"""Every portfolio of candidate blocks in one year, in the order the grouped calculation uses."""
		return {(f, r): self.evaluate(year, f, r)[0] for r in range(self.p['maxPV'] + 1) for f in range(self.p['maxFirm'] + 1)}

	def lines(self, year, firm, renew):
		"""Name, kind and installed MW of each resource in a portfolio, in report order."""
		p = self.p
		lines = [('Existing firm fleet', 'thermal', p['units'] * p['unitMW']), ('Existing renewable', 'renewable', p['existingPV'])]
		lines += [(r['name'], r['type'], r['MW']) for _, r in self.active(year)]
		lines += [('New firm blocks', 'thermal', firm * p['blockMW']), ('New renewable blocks', 'renewable', renew * p['pvMW'])]
		return [line for line in lines if line[2] > 0]

	def portfolio(self, year, firm, renew):
		"""Capacity, expected energy and reliability of one portfolio."""
		row, detail = self.evaluate(year, firm, renew)
		energy, charging = detail['energy'], self.loads(year, renew)['charging']
		return dict(year=year, firm=firm, renew=renew, lolh=row['lolh'], loleDays=detail['loleDays'], eue=row['eue'],
			resources=[[name, kind, mw, energy.get(name, 0.)] for name, kind, mw in self.lines(year, firm, renew)],
			storageChargeMWh=sum(charging.values()), storageDischargeMWh=sum(energy[name] for name in charging),
			curtailmentMWh=row['curtailmentMWh'])

	def risk(self, year, firm, renew, drop=None):
		"""Expected shortage hours as a function of extra load in every hour. A uniform load change moves each day's
		storage levels with it, so the storage schedules stay the same.

		The system without a dropped resource is needed once, so its outage table and load cases are not cached.
		Dropping the fleet or a thermal unit leaves the load cases as they are, and dropping any other resource leaves
		the outage table as it is."""
		thermal = drop == 'fleet' or (isinstance(drop, int) and self.study['resources'][drop]['type'] == 'thermal')
		loads = self._makeLoads(year, renew, drop) if drop is not None and not thermal else self.loads(year, renew)
		tables = self._makeTables(year, firm, drop) if thermal else self.tables(year, firm)
		cases, (levels, chance) = loads['cases'], tables[1][-1]
		return lambda shift: sum(c[0] * float(chance @ c[1](levels - shift)[0]) for c in cases)

	def elcc(self, year, firm, renew):
		"""ELCC of each resource in a portfolio, and of one more candidate block of each kind."""
		p, results = self.p, []
		def add(name, kind, mw, withoutRisk, withRisk):
			value = _elcc(withRisk, withoutRisk, mw, p['target'])
			results.append(dict(year=year, resource=name, kind=kind, MW=mw, elccMW=value,
				elccPercent=None if value is None else 100 * value / mw))
		present = self.risk(year, firm, renew)
		without = {'Existing firm fleet': lambda: self.risk(year, firm, renew, 'fleet'),
			'Existing renewable': lambda: self.risk(year, firm, renew, 'renewable'),
			'New firm blocks': lambda: self.risk(year, 0, renew), 'New renewable blocks': lambda: self.risk(year, firm, 0)}
		for i, r in self.active(year):
			without[r['name']] = lambda i=i: self.risk(year, firm, renew, i)
		for name, kind, mw in self.lines(year, firm, renew):
			add(name, kind, mw, without[name](), present)
		add('Next firm block', 'thermal', p['blockMW'], present, self.risk(year, firm + 1, renew))
		add('Next renewable block', 'renewable', p['pvMW'], present, self.risk(year, firm, renew + 1))
		return results


def _category(name, kind):
	if name in BUILT_IN[:1] + BUILT_IN[2:4]:
		return name
	return {'thermal': 'Scheduled thermal', 'storage': 'Storage'}.get(kind, 'Solar and wind')


def _report(engine, p, study, result):
	"""Capacity, expected energy and reliability of the no-additions and recommended portfolios each year, ELCC in the
	recommended portfolio (or with no additions when no plan meets the limit), and chart series."""
	years = range(1, p['years'] + 1)
	chosen = [(round(r['firmMW'] / p['blockMW']), round(r['renewableMW'] / p['pvMW'])) for r in result['selected']]
	portfolios = {'baseline': [], 'selected': []}
	elcc = []
	for year in years:
		portfolios['baseline'].append(engine.portfolio(year, 0, 0))
		f, r = chosen[year - 1] if chosen else (0, 0)
		if chosen:
			portfolios['selected'].append(engine.portfolio(year, f, r))
		elcc += engine.elcc(year, f, r)
	case = 'selected' if chosen else 'baseline'
	def stacks(column):
		sums = {name: [0.] * len(years) for name in CATEGORIES}
		for i, item in enumerate(portfolios[case]):
			for line in item['resources']:
				sums[_category(line[0], line[1])][i] += line[column]
		return [dict(name=name, values=values) for name, values in sums.items() if any(values)]
	def table(items, value):
		rows = {}
		for i, item in enumerate(items):
			for line in item:
				rows.setdefault(line['resource'] if isinstance(line, dict) else line[0], [None] * len(years))[i] = value(line)
		return [dict(name=name, values=values) for name, values in rows.items()]
	return dict(method='grouped' if study['legacy'] else 'resources', hourly=study['hourly'],
		profileYears=len(study['years']), resources=study['resources'], portfolios=portfolios, elcc=elcc, elccCase=case,
		capacityTable=table([item['resources'] for item in portfolios[case]], lambda line: line[2]),
		energyTable=table([item['resources'] for item in portfolios[case]], lambda line: line[3]),
		elccTable=table([[e for e in elcc if e['year'] == year] for year in years], lambda e: [e['elccMW'], e['elccPercent']]),
		charts=dict(years=list(years), capacity=stacks(2), energy=stacks(3),
			shortage=[dict(name=label, values=[item['lolh'] for item in portfolios[key]]) for key, label in
				(('baseline', 'No additions'), ('selected', 'Recommended plan')) if portfolios[key]]))


def work(modelDir, inputDict):
	p, study = _study(modelDir, inputDict)
	engine = _Engine(p, study)
	# Without scheduled resources or later profile years, the original grouped calculation chooses the plan exactly as
	# before. Every study gets the capacity, energy, reliability and ELCC report.
	result = plan(p, study['profile']) if study['legacy'] else plan(p, None, engine.states)
	with Path(modelDir, 'output_resourcePlan.csv').open('w', newline='') as stream:
		writer = csv.DictWriter(stream, fieldnames=['case', *result['baseline'][0]])
		writer.writeheader()
		for case in ('baseline', 'selected'):
			for row in result[case]:
				writer.writerow(dict(row, case=case))
	result.update(_report(engine, p, study, result))
	with Path(modelDir, 'output_resourceDetail.csv').open('w', newline='') as stream:
		writer = csv.writer(stream)
		writer.writerow(['case', 'year', 'resource', 'kind', 'MW', 'MWh'])
		for case, items in result['portfolios'].items():
			for item in items:
				writer.writerows([case, item['year'], *line] for line in item['resources'])
	with Path(modelDir, 'output_resourceElcc.csv').open('w', newline='') as stream:
		writer = csv.DictWriter(stream, fieldnames=['year', 'resource', 'kind', 'MW', 'elccMW', 'elccPercent'])
		writer.writeheader()
		writer.writerows(result['elcc'])
	return result


def _tests():
	with tempfile.TemporaryDirectory() as directory:
		root = Path(directory, modelName)
		assert new(root)
		result = work(root, json.loads((root/'allInputData.json').read_text()))
		assert len(result['selected']) == 10
		assert all(row['lolh'] <= 2.4 for row in result['selected'])
		# Hourly solar and wind, storage and a retirement.
		examples = Path(meta._omfDir, 'static', 'examples', 'resource-planning')
		inputs = json.loads((root/'allInputData.json').read_text())
		(root/inputs['profileDataFileName']).write_bytes((examples/'hourly-demand-solar-wind-profile.csv').read_bytes())
		(root/inputs['resourcesDataFileName']).write_bytes((examples/'scheduled-resources-example.csv').read_bytes())
		result = work(root, inputs)
		assert result['method'] == 'resources' and result['hourly']
		assert all(row['lolh'] <= 2.4 for row in result['selected'])
		assert any(e['kind'] == 'storage' and e['elccMW'] > 0 for e in result['elcc'])
