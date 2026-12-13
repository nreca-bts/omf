"""Screen G&T resource adequacy and stage capacity additions at minimum expected cost."""
import csv
import json
import math
from pathlib import Path
import tempfile

import numpy as np
from scipy.stats import binom

from omf.models import __neoMetaModel__ as meta
from omf.models.__neoMetaModel__ import *  # Common model actions used by the web server.

modelName, template = meta.metadata(__file__)
tooltip = 'Estimate shortage risk and compare staged firm and renewable capacity additions at a G&T cooperative.'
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


def new(modelDir):
	"""Use synthetic coincident periods totaling a non-leap year."""
	inputs = {key: str(field[1]) for key, field in FIELDS.items()}
	inputs.update(modelType=modelName, profileDataFileName='input_resourceProfile.csv',
		profileUIDisplay='annual-demand-renewable-profile.csv')
	return meta.new(modelDir, inputs, files={'profileDataFileName': 'resource-planning/annual-demand-renewable-profile.csv'})


def _inputs(modelDir, inputs):
	p = {}
	for key, (label, _, lo, hi, whole) in FIELDS.items():
		try:
			value = float(inputs[key])
		except (KeyError, TypeError, ValueError):
			value = math.nan
		if not lo <= value <= hi or (whole and not value.is_integer()):
			raise ValueError(f'{label} must be {"a whole number " if whole else ""}from {lo} to {hi}.')
		p[key] = int(value) if whole else value
	name = inputs.get('profileDataFileName')
	if not isinstance(name, str) or Path(name).name != name or '\\' in name or not name.lower().endswith('.csv') or name.casefold() == 'output_resourceplan.csv':
		raise ValueError('Choose a resource profile CSV in the model folder.')
	path = Path(modelDir, name)
	if not path.is_file() or path.is_symlink():
		raise ValueError('Choose a resource profile CSV in the model folder.')
	profile = []
	with path.open(encoding='utf-8-sig', newline='') as stream:
		reader = csv.reader(stream, strict=True)
		if next(reader, []) != ['hours', 'demand_MW', 'renewable_pu']:
			raise ValueError('Expected hours,demand_MW,renewable_pu.')
		for i, row in enumerate(reader, 2):
			try:
				count, mw, pu = map(float, row)
				if not (count.is_integer() and 1 <= count <= 8760 and 0 <= mw <= 1e7 and 0 <= pu <= 1):
					raise ValueError
			except ValueError:
				raise ValueError(f'Check profile row {i}. Use whole hours, nonnegative MW and a renewable fraction from 0 to 1.') from None
			profile.append((count, mw, pu))
			if len(profile) > 8760:
				raise ValueError('Use at most 8,760 periods.')
	if sum(row[0] for row in profile) != 8760:
		raise ValueError('Profile hours must total 8,760.')
	return p, np.array(profile).T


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


def plan(p, profile):
	"""Choose a nondecreasing sequence of portfolios subject to each year's reliability target."""
	supplies = [_supply(p, i) for i in range(p['maxFirm'] + 1)]
	paths = {(0, 0): (0., [])}
	baseline, first_failure = [], None
	for year in range(1, p['years'] + 1):
		rows = _year(p, profile, year, supplies)
		baseline.append(rows[0, 0])
		next_paths = {}
		for (f, r), row in rows.items():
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


def work(modelDir, inputDict):
	p, profile = _inputs(modelDir, inputDict)
	result = plan(p, profile)
	with Path(modelDir, 'output_resourcePlan.csv').open('w', newline='') as stream:
		writer = csv.DictWriter(stream, fieldnames=['case', *result['baseline'][0]])
		writer.writeheader()
		for case in ('baseline', 'selected'):
			for row in result[case]:
				writer.writerow(dict(row, case=case))
	return result


def _tests():
	with tempfile.TemporaryDirectory() as directory:
		root = Path(directory, modelName)
		assert new(root)
		result = work(root, json.loads((root/'allInputData.json').read_text()))
		assert len(result['selected']) == 10
		assert all(row['lolh'] <= 2.4 for row in result['selected'])
