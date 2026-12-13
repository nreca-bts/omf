"""
The transmission model calculates the expected powerflow voltage results per bus on a
given transmission circuit. The power flow is solved with PYPOWER, a Python port of MATPOWER.
"""

import json, os, shutil, platform, base64
from os.path import join as pJoin
import matplotlib
from matplotlib import pyplot as plt
import matplotlib.cm as cm
import networkx as nx
import numpy as np
from scipy.sparse.linalg import splu, spsolve
from pypower.api import case9, ppoption, runpf, rundcopf
from pypower.bustypes import bustypes
from pypower.ext2int import ext2int
from pypower.int2ext import int2ext
from pypower.makeB import makeB
from pypower.makeSbus import makeSbus
from pypower.makeYbus import makeYbus
from pypower.pfsoln import pfsoln
from pypower.idx_brch import F_BUS, T_BUS, BR_R, BR_X, BR_B, BR_STATUS, SHIFT, QT, TAP, PF, RATE_A, ANGMIN, ANGMAX
from pypower.idx_bus import BUS_I, BUS_TYPE, PQ, PV, REF, NONE, PD, QD, GS, BS, VM, VA
from pypower.idx_gen import GEN_BUS, GEN_STATUS, PG, QG, QMAX, QMIN, VG, PMIN, PMAX
from omf.solvers import transmission as network
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = "The transmission model imports, runs and visualizes MATPOWER transmission and generation simulations."
hidden = False

def _solverOptions(inputs):
	"""Translate the saved simulation settings into PYPOWER options."""
	algorithms = {'NR': 1, 'FDXB': 2, 'FDBX': 3, 'GS': 4}
	algorithm = inputs.get('algorithm', 'NR')
	mode = inputs.get('model', 'AC')
	limits = str(inputs.get('genLimits', 0))
	if algorithm not in algorithms or mode not in ('AC', 'DC', 'DC-N1', 'DC-OPF', 'DC-OPF-N1') or limits not in ('0', '1', '2'):
		raise ValueError('Choose an available algorithm, AC or DC model and reactive limit mode.')
	tolerance = float(inputs.get('tolerance', 1e-8))
	iterations = float(inputs.get('iteration', 10))
	if not np.isfinite(tolerance) or tolerance <= 0:
		raise ValueError('Tolerance must be finite and positive.')
	if not iterations.is_integer() or iterations < 1:
		raise ValueError('Iteration limit must be a positive integer.')
	n = int(iterations)
	options = ppoption(VERBOSE=0, OUT_ALL=0, PF_DC=mode != 'AC', PF_ALG=algorithms[algorithm],
		PF_TOL=tolerance, PF_MAX_IT=n, PF_MAX_IT_FD=n, PF_MAX_IT_GS=n)
	return options, int(limits) if mode == 'AC' else 0


def _fixedVoltageSolution(case, options):
	"""Solve AC cases with fixed voltage magnitudes and no PQ mismatches."""
	branch = case['branch']
	branch = np.pad(branch, ((0, 0), (0, max(0, QT + 1 - branch.shape[1]))))
	internal = ext2int({**case, 'branch': branch})
	base, bus, gen, branch = (internal[key] for key in ('baseMVA', 'bus', 'gen', 'branch'))
	bus[gen[:, GEN_BUS].astype(int), VM] = gen[:, VG]
	voltage = bus[:, VM] * np.exp(1j * np.deg2rad(bus[:, VA]))
	admittance = makeYbus(base, bus, branch)
	ref = np.flatnonzero(bus[:, BUS_TYPE] == REF)
	pv = np.flatnonzero(bus[:, BUS_TYPE] == PV)
	if len(pv):
		# PYPOWER's fast-decoupled solver takes a norm of an empty Q vector
		# without PQ buses. Only its P iteration is needed to solve PV angles.
		bp, _ = makeB(base, bus, branch, options['PF_ALG'])
		solver = splu(bp[pv][:, pv].tocsc())
		target = makeSbus(base, bus, gen).real
		for iteration in range(options['PF_MAX_IT_FD'] + 1):
			injection = (voltage * (admittance[0] @ voltage).conj()).real
			mismatch = (injection[pv] - target[pv]) / bus[pv, VM]
			if np.linalg.norm(mismatch, np.inf) < options['PF_TOL']:
				break
			if iteration == options['PF_MAX_IT_FD']:
				return None, False
			voltage[pv] *= np.exp(-1j * solver.solve(mismatch))
	internal['bus'], internal['gen'], internal['branch'] = pfsoln(
		base, bus, gen, branch, *admittance, voltage, ref, pv, [])
	results = int2ext(internal)
	offline = results['order']['gen']['status']['off']
	results['gen'][np.ix_(offline, [PG, QG])] = 0
	return results, True


def _startVoltages(case):
	"""Use the no-load solution for stale starts and transformer shifts."""
	bus, branch = case['bus'], case['branch']
	if not (branch[branch[:, BR_STATUS] > 0, SHIFT].any() or bus[:, VA].any() or (bus[:, VM] != 1).any()):
		return
	internal = ext2int(case)
	buses, gen = internal['bus'], internal['gen']
	ref, pv, pq = bustypes(buses, gen)
	unknown = np.r_[pv, pq]
	if not len(unknown):
		return
	# With just the slack sources connected, Y_uu V_u = -Y_ur V_ref.
	# For a two-bus PQ load, the two roots normalized by the no-load
	# voltage have real parts summing to 1. A stale low magnitude or a
	# large angle can converge to the low root even at a very light load.
	# Apply the same half-plane check as an initialization heuristic here.
	# With no load or PV control, charging and fixed shunts can drive
	# this estimate far from nominal (over 3 pu on case118). Omit them
	# from the initial guess only. The solver still uses every shunt.
	buses[:, [GS, BS]] = 0
	internal['branch'][:, BR_B] = 0
	y, _, _ = makeYbus(case['baseMVA'], buses, internal['branch'])
	buses[gen[:, GEN_BUS].astype(int), VM] = gen[:, VG]
	source = buses[ref, VM] * np.exp(1j * np.deg2rad(buses[ref, VA]))
	v = spsolve(y[unknown][:, unknown], -y[unknown][:, ref] @ source)
	angles = buses[unknown, VA]
	start = buses[unknown, VM] * np.exp(1j * np.deg2rad(angles))
	usable = np.isfinite(v) & (abs(v) > 0)
	reset = usable & ((start * v.conj()).real <= .5 * abs(v)**2)
	rows = internal['order']['bus']['status']['on'][unknown]
	update = reset | (usable & (angles == 0))
	bus[rows[update], VA] = np.angle(v[update], deg=True)
	bus[rows[reset], VM] = abs(v[reset])


def _solve(case, graph, options, limits):
	"""Apply reactive limits to voltage-controlled buses, re-solving after each conversion."""
	bus, gen = case['bus'], case['gen']
	# Only total bus injection is reported. Let PYPOWER split Q equally to avoid
	# infinite generator ranges producing NaNs, and retain the real limits separately.
	bounds = gen[:, [QMIN, QMAX]].copy()
	gen[:, [QMIN, QMAX]] = 0
	groups = {}
	if limits:
		for i in np.flatnonzero(gen[:, GEN_STATUS] > 0):
			if not bounds[i, 0] <= bounds[i, 1]:
				raise ValueError('Each generator needs Qmin less than or equal to Qmax.')
			groups.setdefault(gen[i, GEN_BUS], []).append(i)
	limited = []
	controlled = [REF, PV] if options['PF_ALG'] in (2, 3) else [REF]
	online = gen[gen[:, GEN_STATUS] > 0, GEN_BUS]
	branch = case['branch']
	live = (branch[:, BR_STATUS] > 0) & np.isin(branch[:, F_BUS], list(graph)) & np.isin(branch[:, T_BUS], list(graph))
	if options['PF_DC']:
		if (branch[live, BR_X] == 0).any():
			raise ValueError('Each energized branch needs nonzero reactance for DC power flow.')
	else:
		if ((branch[live, BR_X] == 0) & (branch[live, BR_R] == 0)).any():
			raise ValueError('Each energized branch needs nonzero impedance for AC power flow.')
		_startVoltages(case)
	while True:
		active = bus[bus[:, BUS_TYPE] != NONE]
		solver = runpf
		if (not options['PF_DC'] and np.isin(active[:, BUS_TYPE], controlled).all() and
				np.isin(active[:, BUS_I], online).all()):
			solver = _fixedVoltageSolution
		results, success = solver(case, options)
		if not success and not options['PF_DC']:
			bus[:, VM] = 1
			bus[bus[:, BUS_TYPE] != REF, VA] = 0
			_startVoltages(case)
			results, success = solver(case, options)
		if not success or not np.isfinite(results['bus'][:, [VM, VA]]).all():
			raise ValueError('Power flow did not converge. Check the network and solver settings.')
		# Fixed-voltage islands can have no mismatch equations. Check
		# injections too, even when every voltage is finite.
		power_columns = [PG] if options['PF_DC'] else [PG, QG]
		if not np.isfinite(results['gen'][:, power_columns]).all():
			raise ValueError('Power flow returned nonfinite generation. Check the network parameters.')
		if not limits:
			return results, limited

		# A bus can still hold its voltage while its online machines have
		# enough combined reactive capability. Once exhausted, fix all at the bound.
		violations = []
		for i, row in enumerate(bus):
			units = groups.get(row[BUS_I])
			if not units or row[BUS_TYPE] not in (PV, REF):
				continue
			q = results['gen'][units, QG].sum()
			lo, hi = bounds[units].sum(axis=0)
			if q < lo - 1e-6 or q > hi + 1e-6:
				violations.append((max(lo - q, q - hi), i, units, int(q > hi)))
		if not violations:
			return results, limited
		if limits == 2:
			violations = [max(violations)]
		bus[:, [VM, VA]] = results['bus'][:, [VM, VA]]
		for _, i, units, bound in violations:
			bus[i, BUS_TYPE] = PQ
			gen[units, PG] = results['gen'][units, PG]
			gen[units, QG] = bounds[units, bound]
			limited.append(int(bus[i, BUS_I]))
		# Reassign the reference inside the same island if the slack hit its limit.
		for component in nx.connected_components(graph):
			active = [i for i, row in enumerate(bus) if row[BUS_I] in component and
				row[BUS_I] in groups and row[BUS_TYPE] in (REF, PV)]
			if not active:
				raise ValueError('Reactive limits leave an island without a voltage-controlling generator.')
			if all(bus[i, BUS_TYPE] != REF for i in active):
				bus[active[0], BUS_TYPE] = REF


def _planningNetwork(case):
	"""Require one connected study area and retain each parallel branch separately."""
	bus, gen, branch = case['bus'], case['gen'], case['branch']
	if not np.isfinite(case['baseMVA']) or case['baseMVA'] <= 0:
		raise ValueError('DC planning requires a positive, finite base MVA.')
	ids = bus[:, BUS_I]
	if (not np.isfinite(bus[:, [BUS_I, BUS_TYPE, VA, PD, GS]]).all() or
			len(set(ids)) != len(ids) or (ids < 0).any() or (ids != np.floor(ids)).any() or
			not np.isin(bus[:, BUS_TYPE], [REF, PV, PQ, NONE]).all() or
			not np.isin(branch[:, [F_BUS, T_BUS]], ids).all() or not np.isin(gen[:, GEN_BUS], ids).all()):
		raise ValueError('Check bus numbers, types, loads, angles and equipment connections before DC planning.')
	active = bus[bus[:, BUS_TYPE] != NONE, BUS_I]
	lines = (branch[:, BR_STATUS] > 0) & np.isin(branch[:, [F_BUS, T_BUS]], active).all(axis=1)
	units = (gen[:, GEN_STATUS] > 0) & np.isin(gen[:, GEN_BUS], active)
	if not np.isfinite(gen[:, GEN_STATUS]).all() or not np.isfinite(gen[units, PG]).all():
		raise ValueError('DC planning requires finite generator status and active power.')
	if (not np.isin(branch[:, BR_STATUS], [0, 1]).all() or
			not np.isfinite(branch[lines][:, [BR_X, TAP, SHIFT, RATE_A, ANGMIN, ANGMAX]]).all() or
			(branch[lines, BR_X] == 0).any() or (branch[lines, TAP] < 0).any() or (branch[lines, RATE_A] < 0).any()):
		raise ValueError('Check branch status, nonzero reactance, transformer taps, angles and nonnegative rateA ratings.')
	graph = nx.MultiGraph()
	graph.add_nodes_from(active)
	for i in np.flatnonzero(lines):
		graph.add_edge(branch[i, F_BUS], branch[i, T_BUS], key=i)
	if not lines.any() or not nx.is_connected(graph) or np.count_nonzero(bus[:, BUS_TYPE] == REF) != 1:
		raise ValueError('DC planning requires one connected network with one slack bus. Check islands and offline buses.')
	return graph, np.flatnonzero(lines), np.flatnonzero(units)


def _optimalFlow(case, generators, units, options):
	"""Minimize active generator costs, keeping imported records in their original order."""
	gen, bus = case['gen'], case['bus']
	online = gen[units]
	if not np.isfinite(online[:, [PMIN, PMAX]]).all() or (online[:, PMIN] > online[:, PMAX]).any():
		raise ValueError('DC OPF requires finite generator limits with Pmin at most Pmax.')
	demand = bus[bus[:, BUS_TYPE] != NONE][:, [PD, GS]].sum()
	if not online[:, PMIN].sum() - 1e-6 <= demand <= online[:, PMAX].sum() + 1e-6:
		raise ValueError('DC OPF is infeasible. Demand including shunts is outside the total generation limits.')
	costs = np.tile([2., 0, 0, 3, 0, 0, 0], (len(gen), 1))
	keys = list(generators)
	for i in units:
		key = keys[i]
		try:
			row = [float(x) for x in str(generators[key].get('gencost', '')).split()]
			if (len(row) < 6 or not np.isfinite(row).all() or row[0] != 2 or row[3] not in (2, 3)
					or len(row) < 4 + row[3] or (row[3] == 3 and row[4] < 0)):
				raise ValueError
		except ValueError:
			raise ValueError(f'Generator {key} needs a finite linear or convex quadratic MATPOWER gencost row.') from None
		n = int(row[3])
		costs[i, -n:] = row[4:4+n]
	# MATPOWER uses (0, 0) for an unconstrained branch. PYPOWER drops either
	# endpoint independently if zero. Keep a single zero within machine epsilon
	# in the solver copy, then check the actual limits against the solved angles.
	branches = case['branch'].copy()
	for bound, other in ((ANGMIN, ANGMAX), (ANGMAX, ANGMIN)):
		singleZero = (branches[:, bound] == 0) & (branches[:, other] != 0)
		branches[singleZero, bound] = np.finfo(float).eps
	# Use PYPOWER's built-in interior point solver even when commercial solvers are present.
	result = rundcopf(dict(case, branch=branches, gencost=costs), ppoption(options, OPF_ALG_DC=200))
	dispatch = result['gen'][units, PG]
	branch = result['branch']
	rated = branch[:, RATE_A] > 0
	if (not result['success'] or not np.isfinite(result['f']) or not np.isfinite(dispatch).all()
			or not np.isfinite(result['bus'][:, VA]).all() or not np.isfinite(result['branch'][:, PF]).all()
			or abs(dispatch.sum() - demand) > 1e-4 or (dispatch < online[:, PMIN] - 1e-4).any()
			or (dispatch > online[:, PMAX] + 1e-4).any() or
			(np.abs(branch[rated, PF]) > branch[rated, RATE_A] + 1e-4).any()):
		raise ValueError('DC OPF found no feasible solution or did not converge. Check generation, branch and angle limits.')
	angles = {row[BUS_I]: row[VA] for row in result['bus'] if row[BUS_TYPE] != NONE}
	for row in case['branch']:
		start, end, lower, upper = row[[F_BUS, T_BUS, ANGMIN, ANGMAX]]
		if not row[BR_STATUS] or start not in angles or end not in angles or lower == upper == 0:
			continue
		delta = angles[start] - angles[end]
		if (lower > -360 and delta < lower - 1e-5) or (upper < 360 and delta > upper + 1e-5):
			raise ValueError('DC OPF did not satisfy the branch angle limits.')
	result['bus'][:, VM] = 1
	return result, dict(cost=float(result['f']), generators=[
		dict(id=keys[i], bus=int(gen[i, GEN_BUS]), mw=float(result['gen'][i, PG]),
			minimum=float(gen[i, PMIN]), maximum=float(gen[i, PMAX])) for i in units])


def _screenOutages(networkJson, results, graph, lines, options):
	"""Trip one in-service branch at a time at the base dispatch, with no corrective redispatch."""
	branches = networkJson['branch']
	keys = list(branches)
	bridges = {frozenset(edge) for edge in nx.bridges(graph)}
	rows = []
	for i in lines:
		key = keys[i]
		start, end = results['branch'][i, [F_BUS, T_BUS]]
		row = dict(id=key, start=int(start), end=int(end), status='Islanded')
		rows.append(row)
		if frozenset((start, end)) in bridges:
			continue
		# Rebuild the equivalent bus shunts so an opened CIM branch takes its leakage with it.
		opened = dict(branches)
		opened[key] = dict(branches[key], status='0')
		trial = network.netToPpc(dict(networkJson, branch=opened))
		trial['gen'][:, PG] = results['gen'][:, PG]
		solved, success = runpf(trial, options)
		if not success or not np.isfinite(solved['bus'][:, VA]).all() or not np.isfinite(solved['branch'][:, PF]).all():
			row['status'] = 'Did not converge'
			continue
		branch = solved['branch']
		remaining = lines[lines != i]
		rated = remaining[branch[remaining, RATE_A] > 0]
		row['unrated'] = len(remaining) - len(rated)
		if not len(rated):
			row['status'] = 'No ratings'
			continue
		loading = 100 * np.abs(branch[rated, PF]) / branch[rated, RATE_A]
		row.update(worst=keys[rated[loading.argmax()]], loading=float(loading.max()),
			overloaded=[keys[j] for j in rated[loading > 100 + 1e-6]])
		row['status'] = 'Overload' if row['overloaded'] else 'Within rated limits'
	return rows


def _projectLoad(inputs, mode, graph):
	"""Return a validated MATPOWER bus and incremental MW, or no study."""
	try:
		mw = float(inputs.get('projectMW') or 0)
	except (ValueError, TypeError):
		raise ValueError('Additional load must be a number in MW.') from None
	if not np.isfinite(mw) or mw < 0:
		raise ValueError('Additional load must be finite and nonnegative.')
	if not mw:
		return None
	if not mode.startswith('DC-'):
		raise ValueError('Choose a DC planning option to screen an additional load.')
	try:
		bus = float(inputs.get('projectBus'))
	except (ValueError, TypeError):
		raise ValueError('Enter the MATPOWER bus number for the additional load.') from None
	if bus not in graph:
		raise ValueError('The additional load must connect to an in-service MATPOWER bus.')
	return dict(bus=int(bus), mw=mw, binding=[], overloaded=[])


def work(modelDir, inputDict):
	"""Solve the selected network and render the bus results."""
	options, limits = _solverOptions(inputDict)
	files = [name[:-4] for name in os.listdir(modelDir) if name.endswith('.omt')]
	networkName = inputDict.get('networkName1')
	if networkName not in files:
		if len(files) != 1:
			raise ValueError('Select a transmission network to run.')
		networkName = files[0]
	inputDict['networkName1'] = networkName
	with open(pJoin(modelDir, networkName + '.omt')) as f:
		networkJson = json.load(f)
	outData = {'model': 'DC' if options['PF_DC'] else 'AC'}
	case = network.netToPpc(networkJson)
	bus, gen, branch = case['bus'], case['gen'], case['branch']
	mode = inputDict.get('model', 'AC')
	if mode.startswith('DC-'):
		planningGraph, lines, units = _planningNetwork(case)
	# As pandapower did, take out of service the buses that in-service branches do not connect to a slack bus with an in-service generator.
	# PYPOWER, like MATPOWER, then leaves out the branches and generators of every bus out of service (type 4).
	slackBuses = set(bus[bus[:, BUS_TYPE] == REF, BUS_I]) & set(gen[gen[:, GEN_STATUS] > 0, GEN_BUS])
	if not slackBuses:
		raise ValueError('The network has no slack bus (type 3) with an in-service generator.')
	graph = nx.Graph(branch[branch[:, BR_STATUS] > 0][:, [F_BUS, T_BUS]].tolist())
	graph.add_nodes_from(bus[:, BUS_I])
	graph.remove_nodes_from(bus[bus[:, BUS_TYPE] == NONE, BUS_I])
	connected = set().union(*[nx.node_connected_component(graph, b) for b in slackBuses])
	bus[[b not in connected for b in bus[:, BUS_I]], BUS_TYPE] = NONE
	activeGraph = graph.subgraph(connected)
	referenceAngles = {row[BUS_I]: row[VA] for row in bus if row[BUS_I] in slackBuses}
	def solve():
		if 'OPF' in mode:
			result, outData['opf'] = _optimalFlow(case, networkJson['gen'], units, options)
			outData['limitedBuses'] = []
		else:
			result, outData['limitedBuses'] = _solve(case, activeGraph, options, limits)
		return result

	project = _projectLoad(inputDict, mode, activeGraph)
	results = solve()
	if project:
		before = results['branch'][:, PF].copy()
		baseCost = outData.get('opf', {}).get('cost')
		# Update only this run's in-memory network, including the cases rebuilt for each outage.
		index = np.flatnonzero(bus[:, BUS_I] == project['bus'])[0]
		bus[index, PD] += project['mw']
		list(networkJson['bus'].values())[index]['Pd'] = float(bus[index, PD])
		try:
			results = solve()
		except ValueError as error:
			raise ValueError(f"With {project['mw']:g} MW added at bus {project['bus']}, {error}") from error
		if baseCost is not None:
			project.update(baseCost=baseCost, costChange=outData['opf']['cost'] - baseCost)
		keys = list(networkJson['gen'])
		project['generationViolations'] = [keys[i] for i in units
			if not gen[i, PMIN] - 1e-4 <= results['gen'][i, PG] <= gen[i, PMAX] + 1e-4]
		outData['project'] = project
	if mode.startswith('DC-'):
		keys = list(networkJson['branch'])
		outData['branchFlows'] = []
		for i in lines:
			row = results['branch'][i]
			if not np.isfinite(row[PF]):
				raise ValueError('The DC base case did not produce finite branch flows.')
			flow = dict(id=keys[i], start=int(row[F_BUS]), end=int(row[T_BUS]),
				mw=float(row[PF]), rating=float(row[RATE_A]),
				loading=float(100 * abs(row[PF]) / row[RATE_A]) if row[RATE_A] else None)
			if project and row[RATE_A]:
				flow.update(beforeMW=float(row[RATE_A] - abs(before[i])), afterMW=float(row[RATE_A] - abs(row[PF])))
				if flow['afterMW'] < -1e-4:
					project['overloaded'].append(keys[i])
				elif flow['afterMW'] <= 1e-4:
					project['binding'].append(keys[i])
			outData['branchFlows'].append(flow)
	if mode.endswith('N1'):
		outData['contingencies'] = _screenOutages(networkJson, results, planningGraph, lines, options)
	# Report the net power each bus draws (load plus shunt minus generation), and no voltage or power for a bus out of service.
	# Label the buses as pandapower did: bus0 is bus 1.
	bus, gen = results['bus'], results['gen']
	# Moving the slack for a Q limit changes the solver's angle reference. Report
	# angles against the input reference in each island, as MATPOWER does.
	if outData['limitedBuses']:
		for island in nx.connected_components(activeGraph):
			original = [n for n in referenceAngles if n in island]
			if all(n in outData['limitedBuses'] for n in original):
				ref = original[0]
				offset = referenceAngles[ref] - bus[bus[:, BUS_I] == ref, VA][0]
				bus[np.isin(bus[:, BUS_I], list(island)), VA] += offset
	off = bus[:, BUS_TYPE] == NONE
	genAtBus = gen[:, GEN_BUS, None] == bus[:, BUS_I]
	bus_labels = [f'bus{int(x) - 1}' for x in bus[:, BUS_I]]
	volt_amounts = [None if offline else float(v) for offline, v in zip(off, bus[:, VM])]
	# Only original bus shunts are local demand. The solver also represents
	# CIM transformer core losses and line leakage as equivalent shunts.
	gs, bs = np.array([[float(b['Gs']), float(b['Bs'])] for b in networkJson['bus'].values()]).T
	pow_amounts = np.where(off, 0, bus[:, PD] + gs * bus[:, VM]**2 - gen[:, PG] @ genAtBus).tolist()
	react_amounts = np.where(off, 0, bus[:, QD] - bs * bus[:, VM]**2 - gen[:, QG] @ genAtBus).tolist()
	if options['PF_DC']:
		react_amounts = [None] * len(bus)
	outData['busNumbers'] = [int(b) for b in bus[:, BUS_I]]
	outData['tableData'] = {
		'angles': [bus_labels, [None if offline else float(a) for offline, a in zip(off, bus[:, VA])]],
		"volts":[
			bus_labels,
			volt_amounts
		],
		"powerReal":[
			bus_labels,
			pow_amounts
		],
		"powerReact":[
			bus_labels,
			react_amounts
		]
	}
	# Color only energized buses. DC assumes unit magnitude and solves for angle.
	field = VA if options['PF_DC'] else VM
	values = dict(zip(bus[:, BUS_I], bus[:, field]))
	active = bus[~off, field]
	norm = matplotlib.colors.Normalize(vmin=min(active), vmax=max(active), clip=True)
	mapper = cm.ScalarMappable(norm=norm, cmap=plt.get_cmap('viridis'))
	fig, ax = plt.subplots(figsize=(10, 10))
	try:
		fig.colorbar(mapper, ax=ax, label='Angle (degrees)' if field == VA else 'Voltage (pu)')
		ax.axis('off')
		ax.invert_yaxis()
		ax.set_aspect('equal')
		locations = {}
		for info in networkJson['bus'].values():
			number = float(info['bus_i'])
			x, y = float(info['longitude']), float(info['latitude'])
			locations[number] = (x, y)
			color = mapper.to_rgba(values[number]) if number in connected else 'lightgray'
			ax.plot(x, y, marker='o', markersize=12, color=color, zorder=5)
		for unit in gen:
			if unit[GEN_STATUS] > 0 and unit[GEN_BUS] in connected:
				ax.plot(*locations[unit[GEN_BUS]], 's', color='gray', zorder=10, markersize=6)
		for line in results['branch']:
			start, end = line[F_BUS], line[T_BUS]
			if line[BR_STATUS] > 0 and start in connected and end in connected:
				ax.plot(*zip(locations[start], locations[end]), color='black', zorder=0)
		fig.tight_layout()
		fig.savefig(pJoin(modelDir, 'output.png'))
	finally:
		plt.close(fig)
	with open(pJoin(modelDir, 'output.png'), 'rb') as inFile:
		outData['chart'] = base64.standard_b64encode(inFile.read()).decode('ascii')
	# Stdout/stderr.
	outData["stdout"] = "Success"
	outData["stderr"] = ""
	return outData

def _getMatPath(matDir):
	# Get paths required for matpower7.0 in octave
	"""
	Internal helper for transmission get mat path processing.
	"""
	if platform.system() == "Windows":
		pathSep = ";"
	else:
		pathSep = ":"
	relativePaths = ['lib', 'lib/t', 'data', 'mips/lib', 'mips/lib/t', 'most/lib', 'most/lib/t', 'mptest/lib', 'mptest/lib/t', 'extras/maxloadlim', 'extras/maxloadlim/tests', 'extras/maxloadlim/examples', 'extras/misc', 'extras/reduction', 'extras/sdp_pf', 'extras/se', 'extras/smartmarket', 'extras/state_estimator', 'extras/syngrid/lib','extras/syngrid/lib/t']
	paths = [matDir] + [pJoin(matDir, relativePath) for relativePath in relativePaths]
	matPath = '"' + pathSep.join(paths) + '"'
	return matPath

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultInputs = {
		"user": "admin",
		"networkName1": "case9",
		"algorithm": "NR",
		"model": "AC",
		"tolerance": "0.00000001",
		"iteration": 10,
		"genLimits": 0,
		"modelType":modelName}
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs)
	try:
		with open(pJoin(__neoMetaModel__._omfDir, "static", "templates/default-network.json")) as source:
			example = json.load(source)
		# The bundled network and PYPOWER's case9 list generators in different orders.
		reference = case9()
		costs = {int(unit[GEN_BUS]): row for unit, row in zip(reference['gen'], reference['gencost'])}
		for unit in example['gen'].values():
			unit['gencost'] = ' '.join(map(str, costs[int(unit['bus'])]))
		network.save(example, pJoin(modelDir, 'case9.omt'))
	except:
		return False
	return creationCode

@neoMetaModel_test_setup
def _tests():
	# Location
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	modelLoc = pJoin(__neoMetaModel__._omfDir,"data","Model","admin","Automated Testing of " + modelName)
	# Blow away old test results if necessary.
	try:
		shutil.rmtree(modelLoc)
	except:
		# No previous test results.
		pass
	# Create New.
	new(modelLoc)
	# Pre-run.
	# renderAndShow(modelLoc)
	# Run the model, then again with infinite reactive limits (MATPOWER's way to write none) and a stored angle at bus 5 from which Newton-Raphson does not converge.
	# Neither edit may change the results: check both runs against MATPOWER's case9 power flow, which pandapower also gave: (voltage pu, MW, MVAr) per bus.
	expected = {'bus0': (1, -71.9547, -24.0690), 'bus2': (1, -85, 3.6490), 'bus1': (1, -163, -14.4601),
		'bus4': (0.975472, 90, 30), 'bus3': (0.987007, 0, 0), 'bus6': (0.985645, 100, 35),
		'bus5': (1.003375, 0, 0), 'bus8': (0.957621, 125, 50), 'bus7': (0.996185, 0, 0)}
	for edited in [False, True]:
		if edited:
			with open(pJoin(modelLoc, 'case9.omt')) as f:
				networkJson = json.load(f)
			for gen in networkJson['gen'].values():
				gen['Qmax'], gen['Qmin'] = 'Inf', '-Inf'
			networkJson['bus']['5']['Va'] = '180'
			with open(pJoin(modelLoc, 'case9.omt'), 'w') as f:
				json.dump(networkJson, f)
		__neoMetaModel__.runForeground(modelLoc)
		with open(pJoin(modelLoc, 'allOutputData.json')) as f:
			tableData = json.load(f)['tableData']
		for column, key in enumerate(['volts', 'powerReal', 'powerReact']):
			assert tableData[key][0] == list(expected), 'The table lists the buses in network file order.'
			for label, value in zip(*tableData[key]):
				assert abs(value - expected[label][column]) < 1e-4, f'{key} at {label} is {value}, not {expected[label][column]}.'
	# Show the output.
	__neoMetaModel__.renderAndShow(modelLoc)

if __name__ == '__main__':
	_tests()
