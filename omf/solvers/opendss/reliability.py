"""Steady-state service checks for OMF's radial reliability studies."""
import os
from tempfile import TemporaryDirectory

import pandas as pd

from omf.solvers import opendss
from omf.solvers.opendss import gldToDss


def energized(tree, line=None, fault=None):
	"""Return names with voltage on every required phase in the solved switching state.

	The voltageDrop solver already implements GridLAB-D's radial fault response,
	including phase selection, banked reclosers, source trips and split-phase legs.
	Keep each solution's generated DSS file private to that simulation.
	"""
	from omf.models import voltageDrop

	tree = voltageDrop._gridlabNames(tree)
	cwd = os.getcwd()
	dataPath = opendss.dss.Basic.DataPath()
	with TemporaryDirectory() as tmp:
		try:
			(volts, *_), notes = voltageDrop.solveOpenDss({'tree': tree}, tmp, line, fault)
		finally:
			opendss.dss.Basic.DataPath(dataPath if os.path.isdir(dataPath) else cwd)
			os.chdir(cwd)
	errors = [note for note in notes if note.startswith('OpenDSS:')]
	if errors:
		raise ValueError(' '.join(errors))
	live = set()
	for obj in tree.values():
		name = obj.get('name')
		if name not in volts:
			continue
		indices = (0, 1) if 'S' in obj.get('phases', '') else [
			'ABC'.index(p) for p in gldToDss._phases(obj)]
		if indices and all(volts[name][i] > 1 for i in indices):
			live.add(name)
	return live


def replay(tree, events, faultType):
	"""Solve independent line faults and retain customer interruptions and repair delays."""
	from omf.models import voltageDrop

	# A normally open tie must not become the upstream parent of a fault.
	tree = {k: obj for k, obj in tree.items() if 'from' not in obj or voltageDrop._closedPhases(obj)}
	buses, links = voltageDrop._topology(tree)
	customers = {o['name'] for o in tree.values() if o.get('object') in ('meter', 'triplex_meter')
		or (o.get('object') == 'load' and 'parent' not in o)}
	if not customers:
		raise ValueError('Add at least one meter or parentless load to the feeder.')
	# The fault response follows from/to orientation back to the sole supply.
	parents = {}
	for obj in links.values():
		end = buses[obj['to']]
		if end in parents:
			raise ValueError('OpenDSS outage replay requires a radial feeder with links oriented away from the source.')
		parents[end] = obj
	sources = {o['name'] for o in tree.values() if o.get('bustype', '').upper().startswith('SWING')}
	if len(sources) != 1:
		raise ValueError('OpenDSS outage replay requires a single swing bus.')
	normal = energized(tree)
	cache = {}
	for line in events['Object Name'].unique():
		if line not in links or links[line]['object'] not in ('overhead_line', 'underground_line'):
			raise ValueError(f'OpenDSS outage replay requires an overhead or underground line. Check {line!r}.')
		node = buses[links[line]['from']]
		upstream = []
		visited = set()
		while node in parents and node not in visited:
			visited.add(node)
			upstream.append(parents[node])
			node = buses[parents[node]['from']]
		if node not in sources:
			raise ValueError(f'No radial source path to {line}. Check line direction and normally open devices.')
		protection = next((o for i, o in enumerate(upstream)
			if o['object'] in ('fuse', 'regulator', 'transformer', 'recloser') or
			(o['object'] == 'sectionalizer' and any(d['object'] == 'recloser' for d in upstream[i+1:]))), {})
		delay = gldToDss._num(protection, 'mean_replacement_time', 's') if protection.get('object') == 'fuse' else 0
		live = energized(tree, line, faultType)
		cache[line] = (len((customers & normal) - live), protection.get('name', node), delay)
	result = events.copy()
	names = result['Object Name']
	result['Number customers affected'] = [cache[line][0] for line in names]
	result['Protective Device'] = [cache[line][1] for line in names]
	if not result.empty:
		result['Finish'] += pd.to_timedelta([cache[line][2] for line in names], unit='s')
	return len(customers), result
