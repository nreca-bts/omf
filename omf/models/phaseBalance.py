"""
The phaseBalance tool will allow co-ops to better evaluate and simulate the consequences
of implementing distributed Steinmetz control methods to their specific feeder. The tool
will enable its users not only to see how distributed generation impacts their feeder
overall, but also the financial consequences of the implementation.
"""

import json, os, shutil, math, base64, html
from os.path import join as pJoin
from matplotlib import pyplot as plt
import numpy as np
import pandas as pd

# OMF imports 
from omf.solvers.gridlabd import feeder
from omf.solvers.opendss import gldToDss, phaseSnapshot
from omf.models import voltageDrop
from omf.solvers import SteinmetzController
from omf.solvers.SteinmetzController import parse_complex
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
# Simulation engine whose feeder format this model needs; checked before each run and shown in the feeder map.
feederEngine = 'GridLAB-D'
tooltip = "Calculate phase unbalance and determine mitigation options."
# hidden = True

def get_loss_items(tree):
	"""
	Return the loss items needed by this workflow.
	"""
	kinds = {obj.get('object', '').partition(':')[0] for obj in tree.values()}
	return [kind for kind in ('transformer', 'underground_line', 'overhead_line', 'triplex_line') if kind in kinds]

def motor_efficiency(x):
	"""
	Perform motor efficiency processing for the phase balance model.
	"""
	return .0179 + .402*x + .134*x**2 # curve fit from data from NREL analysis

def lifespan(x, ind):
	''' x is unabalance at the motor bus, ind['motor_lifetime'] is the lifetime of the motor, good default is 25 (years). '''
	return float(ind['motor_lifetime'])-19.8*math.exp(-.679*x) # curve fit from data from NREL analysis

def pf(real, var):
	"""
	Perform pf processing for the phase balance model.
	"""
	real = floats(real) if type(real) == str else float(real)
	var = floats(var) if type(var) == str else float(var)
	return float(real) / math.sqrt(real**2 + var**2)

def n(num):
	"""
	Perform n processing for the phase balance model.
	"""
	return "{:,.2f}".format(num)

def floats(f):
	"""
	Perform floats processing for the phase balance model.
	"""
	return float(f.replace(',', ''))

def respect_pf(x, constant_pf):
	"""Write the signed Delta PV load setpoint in GridLAB-D rectangular notation."""
	if not 0 < constant_pf < 2:
		raise ValueError('Constant power factor must be greater than 0 and less than 2.')
	base = parse_complex(str(x).replace('i', 'j')).real
	factor = constant_pf if constant_pf <= 1 else 2 - constant_pf
	watts = base * factor
	varsMagnitude = abs(base) * math.sqrt(1 - factor**2)
	reactive = -varsMagnitude if constant_pf > 1 else varsMagnitude
	return f'{watts}{reactive:+}j'


def _setPVLoads(tree, strategy, setting):
	"""Apply the constant PF setpoint using the load or generator sign convention."""
	for obj in tree.values():
		if obj.get('object', '').partition(':')[0] == 'inverter' and strategy == 'constant':
			if obj.get('generator_status', '').upper() == 'OFFLINE':
				continue
			target = -parse_complex(respect_pf(-float(obj['P_Out']), float(setting)))
			obj.update(P_Out=str(target.real), Q_Out=str(target.imag))
		# Only the Delta loads constructed by SteinmetzController replace PV units.
		if obj.get('object', '').partition(':')[0] != 'load' or obj.get('groupid') not in ('deltaPVAB', 'deltaPVBC', 'deltaPVCA'):
			continue
		if strategy == 'constant':
			for phase in 'ABC':
				key = 'constant_power_' + phase
				if obj.get(key, '') != '':
					obj[key] = respect_pf(obj[key], float(setting))
		obj['groupid'] = 'phaseBalancePV'


def _gridlabdMeasurements(modelDir, suffix, tree, deltaLoads):
	"""Read only the GridLAB-D recorders declared for this case."""
	# An absent device class contributes zero. A declared recorder must have produced data.
	recorded = {ob.get('file') for ob in tree.values() if ob.get('object') in ('collector', 'group_recorder')}
	byPhase = {phase: [] for phase in 'ABC'}
	generation = 0j
	for phases in ('A', 'B', 'C', 'AB', 'AC', 'BC', 'ABC'):
		filename = 'all_inverters_VA_Out_AC_' + phases + suffix + '.csv'
		if filename in recorded:
			power = _readCSV(pJoin(modelDir, filename))
			generation += complex(power['real'].sum(), power['imag'].sum())
			# A fixed-PQ Wye inverter delivers equal power on each connected phase.
			# VA_Out is the total, including for split-phase secondary inverters.
			for phase in phases:
				byPhase[phase].append(power / len(phases))
	inverters = {phase: pd.concat(frames) if frames else pd.DataFrame(columns=['real', 'imag'])
		for phase, frames in byPhase.items()}
	if deltaLoads and generation:
		generation = -generation
	load = loss = 0j
	zipPower = {}
	for kind, (filenameBase, _, _) in _LOAD_RECORDERS.items():
		filename = filenameBase + suffix + '.csv'
		if filename in recorded:
			load += _collectorPower(pJoin(modelDir, filename))
			extra = _voltageDependentPower(modelDir, suffix, tree, kind)
			load += sum(series.sum() for series in extra.values())
			if kind == 'load':
				zipPower = extra  # The motor table also needs the per-phase values.
	if deltaLoads:
		load += generation  # The class=load collector includes the negative PV loads.
	for kind in get_loss_items(tree):
		flows = pd.read_csv(pJoin(modelDir, 'Zlosses_' + kind + suffix + '.csv'), skiprows=8, nrows=1).iloc[0]
		loss += flows['sum(power_in.real)'] - flows['sum(power_out.real)']
	# Measure net VARs and power factor together. Capacitor banks and other
	# shunts are absent from the load and line-loss collectors.
	sub = _substationPower(modelDir, suffix, tree)
	df_v = pd.DataFrame()
	for phase in ['A', 'B', 'C']:
		df_phase = _readCSV(pJoin(modelDir, 'threephase_VA_'+ phase + suffix + '.csv'))
		if phase in zipPower:
			extra = zipPower[phase].reindex(df_phase.index, fill_value=0).to_numpy()
			df_phase['real'] += extra.real
			df_phase['imag'] += extra.imag
		df_phase.columns = [phase + '_' + str(c) for c in df_phase.columns]
		if df_v.shape[0] == 0:
			df_v = df_phase
		else:
			df_v = df_v.join(df_phase)
	return inverters, df_v, load, generation, loss, sub


def _dssMeasurements(tree, result, deltaLoads):
	"""Use solved terminal powers for ZIP demand, motors and PV. Positive generation is supply."""
	byPhase = {p: {} for p in 'ABC'}
	motors = {}
	load = generation = loss = 0j
	lossKinds = get_loss_items(tree)
	for name, obj in gldToDss._prepare(tree, {}).items():
		kind = obj['object']
		if kind in lossKinds:
			loss += result.losses(name)
		for terminal, power in result.powers(name):
			if kind == 'inverter':
				generation -= power
				phases = gldToDss._phases(obj)
				for p in phases:
					byPhase[p][name] = -power / len(phases)
			elif deltaLoads and kind == 'load' and obj.get('groupid') == 'phaseBalancePV':
				generation -= power
				# Delta PV uses a negative load on AB, BC or CA.
				byPhase[terminal[0]][name] = power
			else:
				load += power
				if kind in ('load', 'node') and gldToDss._phases(obj) == 'ABC':
					row = motors.setdefault(name, dict.fromkeys('ABC', 0j))
					row[terminal[0]] += power

	def components(values, prefix=''):
		return pd.DataFrame({prefix + 'real': [v.real for v in values.values()],
		                     prefix + 'imag': [v.imag for v in values.values()]}, index=list(values))

	inverters = {p: components(values) for p, values in byPhase.items()}
	motorPower = pd.concat([components({k: v[p] for k, v in motors.items()}, p + '_') for p in 'ABC'], axis=1)
	return inverters, motorPower, load, generation, loss, result.supply


def work(modelDir, ind):
	''' Run the model in its directory. '''
	useDss = phaseSnapshot.useOpenDss(ind)
	o = {'powerFlowEngine': ind.get('powerFlowEngine', 'GridLAB-D')}
	results = {}
	
	if ind['pvConnection'] == 'Delta' and ind['objectiveFunction'] == 'I0':
		raise ValueError('Delta connection does not support I0 minimization.')

	SIGN_CORRECTION = -1 if ind['pvConnection'] == 'Delta' else 1
	
	neato = False if ind.get("layoutAlgorithm", "geospatial") == "geospatial" else True
	edgeColValue = ind.get("edgeCol", None) if ind.get("edgeCol") != "None" else None
	nodeColValue = ind.get("nodeCol", None) if ind.get("nodeCol") != "None" else None
	edgeLabsValue = ind.get("edgeLabs", None) if ind.get("edgeLabs") != "None" else None
	nodeLabsValue = ind.get("nodeLabs", None) if ind.get("nodeLabs") != "None" else None
	customColormapValue = True if ind.get("customColormap", "True") == "True" else False

	# -------------------------- BASE CHART --------------------------- #
	feeders = [name for name in os.listdir(modelDir)
		if name.endswith('.omd') and name not in ('_controlled.omd', '_solar.omd')]
	selected = ind.get('feederName1', '') + '.omd'
	if selected not in feeders:
		if len(feeders) != 1:
			raise ValueError('Select a single input feeder for phase balance.')
		selected = feeders[0]
		ind['feederName1'] = selected[:-4]
	with open(pJoin(modelDir, selected)) as f:
		inputFeeder = json.load(f)
	tree_base = inputFeeder['tree']
	feeder.removeNumberRefs({k: obj for k, obj in tree_base.items() if 'object' in obj})
	feeder.writeAttachments(modelDir, inputFeeder.get('attachments'), tree_base)

	with open(pJoin(modelDir, 'input.glm'), 'w') as f:
		treeString = feeder.sortedWrite(tree_base)
		f.write(treeString)

	base_suffix = "_base"
	tree_base = _turnOffSolar(tree_base)
	if not useDss:
		tree_base = _addCollectors(tree_base, suffix=base_suffix, pvConnection=ind['pvConnection'])
	with open(pJoin(modelDir, '_base.glm'), 'w') as f:
		treeString = feeder.sortedWrite(tree_base)
		f.write(treeString)
	
	def plotCase(suffix, tree):
		deltaLoads = ind['pvConnection'] == 'Delta' and suffix != base_suffix
		display = dict(neatoLayout=neato,
			edgeCol=edgeColValue, nodeCol=nodeColValue, nodeLabs=nodeLabsValue, edgeLabs=edgeLabsValue,
			customColormap=customColormapValue, rezSqIn=int(ind['rezSqIn']),
			scaleMin=float(ind['colorMin']) if ind['colorMin'].lower() != 'auto' else None,
			scaleMax=float(ind['colorMax']) if ind['colorMax'].lower() != 'auto' else None)
		if useDss:
			result = phaseSnapshot.Snapshot(tree, pJoin(modelDir, 'circuit' + suffix + '.dss'))
			results[suffix] = _dssMeasurements(tree, result, deltaLoads)
			result.writeVoltages(pJoin(modelDir, 'voltDump' + suffix + '.csv'))
			nodes = {name: list(map(abs, values)) for name, values in result.volts.items()}
			links = {name: list(map(abs, result.current(name))) for name in result.links}
			mapped = voltageDrop._mapTree({'tree': tree})
			figure = voltageDrop.drawMap(mapped, nodes, voltageDrop._nominalVolts(mapped, nodes),
				links, voltageDrop._ratings(mapped), voltageDrop._protDevStates(mapped)[2], **display)
		else:
			figure = voltageDrop.drawPlot(pJoin(modelDir, suffix + '.glm'), workDir=modelDir, **display)
			os.replace(pJoin(modelDir, 'voltDump.csv'), pJoin(modelDir, 'voltDump' + suffix + '.csv'))
			results[suffix] = _gridlabdMeasurements(modelDir, suffix, tree, deltaLoads)
		image = pJoin(modelDir, 'output' + suffix + '.png')
		try:
			figure.savefig(image)
		finally:
			plt.close(figure)
		with open(image, 'rb') as saved:
			o[suffix[1:] + '_image'] = base64.standard_b64encode(saved.read()).decode()

	plotCase(base_suffix, tree_base)

	# ---------------------------- CONTROLLED CHART ----------------------------- #
	
	controlled_suffix = '_controlled'
	
	SteinmetzController.SteinmetzController(pJoin(modelDir, 'input.glm'),
		ind['pvConnection'], ind['criticalNode'], 
		0 if ind['strategy'] == 'constant' else int(ind['iterations']), ind['objectiveFunction'], modelDir,
		recordStartingPower=False, measure=phaseSnapshot.measure if useDss else None)

	if ind["pvConnection"] == 'Delta':
		glmPath = pJoin(modelDir, 'input_NewDeltaPV_Final.glm')
	else:
		glmPath = pJoin(modelDir, 'input_Final.glm')
	omdPath = pJoin(modelDir, '_controlled.omd')
	feeder.glmToOmd(glmPath, omdPath)
	
	with open(omdPath) as f:
		tree_controlled = json.load(f)['tree']
	
	_setPVLoads(tree_controlled, ind['strategy'], ind.get('constant_pf'))
	if not useDss:
		tree_controlled = _addCollectors(tree_controlled, suffix=controlled_suffix, pvConnection=ind['pvConnection'])
	
	with open(pJoin(modelDir, '_controlled.glm'), 'w') as f:
		treeString = feeder.sortedWrite(tree_controlled)
		f.write(treeString)
	
	plotCase(controlled_suffix, tree_controlled)

	# ---------------------------- SOLAR CHART ----------------------------- #

	if ind["pvConnection"] == 'Delta':
		glmPath = pJoin(modelDir, 'input_NewDeltaPV_Start.glm')
	else:
		glmPath = pJoin(modelDir, 'input_Wye_Start.glm')
	omdPath = pJoin(modelDir, '_solar.omd')
	feeder.glmToOmd(glmPath, omdPath)
	
	with open(omdPath) as f:
		tree_solar = json.load(f)['tree']

	_setPVLoads(tree_solar, 'uncontrolled', None)

	solar_suffix = "_solar"
	if not useDss:
		tree_solar = _addCollectors(tree_solar, suffix=solar_suffix, pvConnection=ind['pvConnection'])
	with open(pJoin(modelDir, '_solar.glm'), 'w') as f:
		treeString = feeder.sortedWrite(tree_solar)
		f.write(treeString)
	
	plotCase(solar_suffix, tree_solar)

	# --------------------------- SERVICE TABLE ----------------------------- 
	
	df_invs = {}
	df_vs = {}
	snapshots = {}
	power_factors = {}
	for suffix in (base_suffix, solar_suffix, controlled_suffix):
		df_invs[suffix], df_vs[suffix], load, generation, loss, sub = results[suffix]
		watts, reactive = sub.real, sub.imag
		power_factors[suffix[1:]] = pf(watts, reactive) if watts or reactive else None
		snapshots[suffix[1:]] = dict(load=n(load.real), distributed_gen=n(generation.real),
			losses=n(loss.real), substation_watts=n(watts), VARs=n(reactive))
	o['service_cost'] = {key: {case: row[key] for case, row in snapshots.items()}
		for key in ('load', 'distributed_gen', 'losses', 'substation_watts', 'VARs')}
	o['service_cost'].update(motor_derating={}, lifespan={})

	o['service_cost']['power_factor'] = {
		case: f'{factor:.4f}' if factor is not None else 'N/A' for case, factor in power_factors.items()}
	# ----------------------------------------------------------------------- #
	
	# -------------------------- INVERTER TABLE ----------------------------- #
	inverter_list = sorted({name for suffix in (solar_suffix, controlled_suffix)
		for phase in 'ABC' for name in df_invs[suffix][phase].index})
	inverter_rows = {
		inverter: {
			'_solarA': '0j',
			'_solarB': '0j',
			'_solarC': '0j',
			'_controlledA': '0j',
			'_controlledB': '0j',
			'_controlledC': '0j',
		} for inverter in inverter_list
	}

	for suffix in [solar_suffix, controlled_suffix]:
		for phase in 'ABC':
			for inverter, row in df_invs[suffix][phase].iterrows():
				power = SIGN_CORRECTION * complex(row['real'], row['imag'])
				if useDss:
					# Suppress solver roundoff around zero watts or VARs.
					power = complex(round(power.real, 4), round(power.imag, 4))
				inverter_rows[inverter][suffix + phase] = format(power, '.7g')

	o['inverter_table'] = ''.join([(
		"<tr>"
			"<td>{}</td><td style='border-left: solid black 1px;'>{}</td><td>{}</td><td>{}</td><td style='border-left: solid black 1px;'>{}</td><td>{}</td><td>{}</td>"
		"</tr>"
	).format(html.escape(inverter), v['_solarA'], v['_solarB'], v['_solarC'], v['_controlledA'], v['_controlledB'], v['_controlledC']) for (inverter, v) in inverter_rows.items()])
	# ----------------------------------------------------------------------- #


	# ----------------- MOTOR VOLTAGE and IMBALANCE TABLES ------------------ #
	deratedMW = {}
	for suffix in [base_suffix, solar_suffix, controlled_suffix]:
		# Use the same loaded three-phase devices for the table and the summary.
		power = df_vs[suffix]
		power = power[(power[['A_real', 'B_real', 'C_real']] > 0).all(axis=1)]
		df_all_motors = _readVoltage(pJoin(modelDir, 'voltDump' + suffix + '.csv'), power.index, ind['objectiveFunction'])
		df_all_motors = df_all_motors.join(power, on='node_name')
		
		o['motor_table' + suffix] = ''.join([(
			"<tr>"
				"<td>{0}</td><td>{1}</td><td>{2}</td><td>{3}</td><td>{4}</td><td>{5}</td><td>{6}</td><td>{7}</td><td>{8}</td>"
			"</tr>" 
				if r['node_name'] != ind['criticalNode'] or ind['strategy'] == 'constant' else 
			"<tr>"
				"<td {9}>{0}</td><td {9}>{1}</td><td {9}>{2}</td><td {9}>{3}</td><td {9}>{4}</td><td {9}>{5}</td><td {9}>{6}</td><td {9}>{7}</td><td {9}>{8}</td>"
			"</tr>"
		).format(html.escape(str(r['node_name'])), 
					n(r['A_real'] + r['B_real'] + r['C_real']),
					n(r['A_imag'] + r['B_imag'] + r['C_imag']),
					n(r['voltA']), n(r['voltB']), n(r['voltC']), 
					n(r['unbalance']), n(motor_efficiency(r['unbalance'])), n(lifespan(r['unbalance'], ind)), "style='background:yellow'") 
				for i, r in df_all_motors.iterrows()])
		derating = df_all_motors['unbalance'].apply(motor_efficiency)
		motorWatts = df_all_motors[['A_real', 'B_real', 'C_real']].sum(axis=1)
		deratedMW[suffix[1:]] = (motorWatts * derating / 100).sum() / 1e6
		o['service_cost']['motor_derating'][suffix[1:]] = n(derating.max()) if len(derating) else 'N/A'
		life = df_all_motors['unbalance'].apply(lambda x: lifespan(x, ind))
		o['service_cost']['lifespan'][suffix[1:]] = n(life.mean()) if len(life) else 'N/A'

	# ----------------------------------------------------------------------- #

	# ---------------------------- COST TABLE ------------------------------- #
	# Apply the per-kWh tariffs to one hour at the recorded watt levels.
	cost = float(ind['productionCost']) / 1000
	revenue = float(ind['retailCost']) / 1000
	pf_p = float(ind['pf_penalty'])
	pf_t = float(ind['pf_threshold'])
	motor_v = float(ind['motor_value'])

	o['service_cost']['derated_mw'] = deratedMW
	o['cost_table'] = {
		'energy_cost': {
			'base': '-$' + n(cost*floats(o['service_cost']['load']['base'])),
			'solar': '-$' + n(cost*floats(o['service_cost']['load']['solar'])),
			'controlled': '-$' + n(cost*floats(o['service_cost']['load']['controlled'])),
		},
		'energy_revenue': {
			'base': '$' + n(revenue*floats(o['service_cost']['load']['base']) - cost*floats(o['service_cost']['distributed_gen']['base'])),
			'solar': '$' + n(revenue*floats(o['service_cost']['load']['solar']) - cost*floats(o['service_cost']['distributed_gen']['solar'])),
			'controlled': '$' + n(revenue*floats(o['service_cost']['load']['controlled']) - cost*floats(o['service_cost']['distributed_gen']['controlled'])),
		},
		'pf_penalty': {
			case: '-$' + n(pf_p if factor is not None and factor <= pf_t else 0) for case, factor in power_factors.items()
		},
		'motor_inefficiency': {
			case: '-$' + n(motor_v * mw) for case, mw in deratedMW.items()
		},
	}

	# ----------------------------------------------------------------------- #

	if ind['pvConnection'] == 'Delta':
		o['inverter_header'] = "<tr><th>Name</th><th>AB (VA)</th><th>BC (VA)</th><th>AC (VA)</th><th>AB (VA)</th><th>BC (VA)</th><th>AC (VA)</th></tr>"
	else:
		o['inverter_header'] = "<tr><th>Name</th><th>A (VA)</th><th>B (VA)</th><th>C (VA)</th><th>A (VA)</th><th>B (VA)</th><th>C (VA)</th></tr>"
		
	return o

def _substationPower(modelDir, suffix, tree):
	"""A swing meter can omit links that terminate at the source in GridLAB-D."""
	links = [ob['file'] for ob in tree.values() if ob.get('file', '').startswith('substation_link' + suffix + '_')]
	if not links:
		measurement = _readCSV(pJoin(modelDir, 'substation_power' + suffix + '.csv'))
		return complex(measurement['real'].sum(), measurement['imag'].sum())
	total = 0j
	for link in links:
		row = pd.read_csv(pJoin(modelDir, link), skiprows=8, nrows=1).iloc[0]
		if 'power_out.real' in row:
			total -= complex(row['power_out.real'], row['power_out.imag'])
		else:
			total += complex(row['power_in.real'], row['power_in.imag'])
	return total


_LOAD_RECORDERS = {
	'load': ('load', 'zip_', 'ABC'),
	'triplex_node': ('load_node', 'zip_triplex_node_', ('1', '2', '12')),
	'triplex_load': ('load_triplex', 'zip_triplex_load_', ('1', '2', '12')),
}


def _voltageDependentPower(modelDir, suffix, tree, kind='load'):
	"""GridLAB-D power_* includes only constant power. Add V·conj(I + YV) per load or split-phase leg."""
	_, prefix, phases = _LOAD_RECORDERS[kind]
	files = {ob.get('file') for ob in tree.values() if ob.get('object') == 'group_recorder'}
	if prefix + 'voltage_' + phases[0] + suffix + '.csv' not in files:
		return {}
	def phasors(field, phase):
		row = _readCSV(pJoin(modelDir, prefix + field + '_' + phase + suffix + '.csv'))
		return row['real'] + 1j * row['imag']
	delta = {ob['name'].strip('"') for ob in tree.values() if kind == 'load' and ob.get('object') == 'load'
		and 'name' in ob and 'D' in ob.get('phases', '')}
	voltage = {p: phasors('voltage', p) for p in phases}
	power = {}
	for phase in phases:
		v = voltage[phase].copy()
		if delta:
			mask = v.index.isin(delta)
			v.loc[mask] -= voltage[{'A': 'B', 'B': 'C', 'C': 'A'}[phase]].loc[mask]
		shunt = phasors('shunt', phase)
		if kind == 'triplex_node':
			# The node accepts impedance in ohms as an alternative to shunt admittance.
			z = phasors('impedance', phase)
			useZ = (shunt == 0) & (z != 0)
			shunt.loc[useZ] = 1 / z.loc[useZ]
		power[phase] = v * np.conj(phasors('current', phase) + shunt * v)
	return power


def _addCollectors(tree, suffix=None, pvConnection=None):
	"""
	Internal helper for phase balance add collectors processing.
	"""
	kinds = {obj.get('object', '').partition(':')[0] for obj in tree.values()}
	for obj in tree.values():
		if obj.get('object', '').partition(':')[0] in ('load', 'node') and all(p in obj.get('phases', '') for p in 'ABC'):
			obj['groupid'] = 'threePhase'

	loss_items = get_loss_items(tree)
	# Both 120 V legs and the 240 V connection can carry load on a split-phase service.
	fields = ('base_power_', 'constant_current_', 'constant_impedance_', 'current_', 'shunt_', 'impedance_')
	for kind, (filenameBase, prefix, phases) in _LOAD_RECORDERS.items():
		if kind not in kinds:
			continue
		total = ','.join(f'sum(power_{phase}.{part})' for phase in phases for part in ('real', 'imag'))
		feeder.insert(tree, {'property': total, 'object': 'collector', 'group': 'class=' + kind,
			'limit': '0', 'file': filenameBase + suffix + '.csv'})
		if not any(ob.get('object') == kind and any(key.startswith(fields) for key in ob) for ob in tree.values()):
			continue
		for field in ('voltage', 'current', 'shunt') + (('impedance',) if kind == 'triplex_node' else ()):
			for phase in phases:
				prop = field + '_' + phase
				feeder.insert(tree, {'object': 'group_recorder', 'group': 'class=' + kind,
					'property': prop, 'limit': '0', 'file': prefix + prop + suffix + '.csv'})

	# GridLAB-D 4.0 stops on the next sync if a group recorder hits its limit.
	for phase in 'ABC':
		feeder.insert(tree, {'property':'power_' + phase, 'object':'group_recorder', 'group':'groupid=threePhase', 'limit': '0', 'file':'threephase_VA_'+ phase + suffix + '.csv'})

	# GridLAB-D's per-phase loss register counts power exchanged between coupled
	# phases as dissipated power and can be NaN on an unloaded delta transformer.
	all_losses = 'sum(power_in.real),sum(power_out.real)'
	for loss in loss_items:
		feeder.insert(tree, {'property': all_losses, 'object': 'collector', 'group': 'class='+loss, 'limit': '0', 'file': 'Zlosses_'+loss + suffix +'.csv'})

	if suffix not in ('_controlled', '_solar') or pvConnection == 'Wye':
		connections = set()
		for obj in tree.values():
			if obj.get('object', '').partition(':')[0] == 'inverter':
				phases = ''.join(p for p in 'ABC' if p in obj['phases'])
				if not phases:
					raise ValueError(f"Inverter {obj.get('name')} needs a primary phase A, B, or C.")
				obj['groupid'] = 'PV' + phases
				connections.add(phases)
		for phases in sorted(connections):
			feeder.insert(tree, {'property': 'VA_Out', 'object': 'group_recorder',
				'group': 'class=inverter AND groupid=PV' + phases, 'limit': '0',
				'file': 'all_inverters_VA_Out_AC_' + phases + suffix + '.csv'})
	elif any(obj.get('groupid') == 'phaseBalancePV' for obj in tree.values()):
		for phase in 'ABC':
			feeder.insert(tree, {'property': 'constant_power_' + phase, 'object': 'group_recorder',
				'group': 'class=load AND groupid=phaseBalancePV', 'limit': '0',
				'file': 'all_inverters_VA_Out_AC_' + phase + suffix + '.csv'})


	substation = None
	for x in tree.values():
		if x.get('bustype', '') == 'SWING':
			substation = x['name']
			x['object'] = 'meter'
	assert substation != None, "substation not found"

	feeder.insert(tree, {
		'object': 'recorder',
		'parent': substation,
		'interval': '10',
		'limit': '1440',
		'file': 'substation_power' + suffix + '.csv',
		'property': 'measured_power_A,measured_power_B,measured_power_C'
	})

	if any(ob.get('to') == substation for ob in tree.values()):
		# Use each link's SWING terminal to include losses and preserve the sign of exports.
		for key, ob in list(tree.items()):
			if 'from' not in ob or 'to' not in ob or substation not in (ob['from'], ob['to']):
				continue
			parent = ob.setdefault('name', 'substation_link_' + str(key))
			prop = 'power_in' if ob['from'] == substation else 'power_out'
			feeder.insert(tree, {'object': 'recorder', 'parent': parent, 'interval': '10',
				'property': prop + '.real,' + prop + '.imag',
				'file': 'substation_link' + suffix + '_' + str(key) + '.csv'})

	return tree

def _turnOffSolar(tree):
	"""
	Internal helper for phase balance turn off solar processing.
	"""
	for k, v in tree.items():
		if v.get("object", "").partition(":")[0] in ("solar", "inverter"):
			tree[k]["generator_status"] = "OFFLINE"
	return tree

def _readVoltage(filename, motor_names, objectiveFunction):
	"""
	Internal helper for phase balance read voltage processing.
	"""
	return_df = pd.DataFrame()
	df = pd.read_csv(filename, skiprows=1, dtype={'node_name': str}, keep_default_na=False)
	df_motors = df[df['node_name'].isin(motor_names)]
	return_df['node_name'] = df_motors['node_name']
	for phase in ['voltA', 'voltB', 'voltC']:
		return_df[phase] = np.sqrt(df_motors[phase + '_imag']**2 + df_motors[phase + '_real']**2)

	if return_df.empty:
		return_df['unbalance'] = pd.Series(dtype=float)
	elif objectiveFunction == 'VUF':
		return_df['unbalance'] = df_motors.apply(unbalanceVUF, axis=1)
	else:
		return_df['unbalance'] = return_df.apply(unbalanceI, axis=1)
	return return_df

def unbalanceVUF(r):
	"""
	Perform unbalance vuf processing for the phase balance model.
	"""
	a = complex(r['voltA_real'], r['voltA_imag'])
	b = complex(r['voltB_real'], r['voltB_imag'])
	c = complex(r['voltC_real'], r['voltC_imag'])
	j = complex(-0.5, math.sqrt(3)/2)
	V_p = (a + j*b + j*j*c)/3
	V_n = (a + j*j*b + j*c)/3
	return abs(V_n)/abs(V_p)*100

def unbalanceI(r):
	"""
	Perform unbalance i processing for the phase balance model.
	"""
	a = float(r['voltA'])
	b = float(r['voltB'])
	c = float(r['voltC'])
	avgVolts = (a + b + c)/3
	maxDiff = max([abs(a-b), abs(a-c), abs(b-c)])
	return maxDiff/avgVolts*100

def _readCSV(filename, voltage=True):
	"""
	Internal helper for phase balance read csv processing.
	"""
	# A group recorder can write several power-flow iterations at one time.
	# Use the final iteration at the first timestamp, before any later controls.
	rows = pd.read_csv(filename, skiprows=8)
	sample = rows.loc[rows.iloc[:, 0] == rows.iat[0, 0]].iloc[-1, 1:]
	phasors = np.array([parse_complex(value) for value in sample], dtype=complex)
	return pd.DataFrame({'imag': phasors.imag, 'real': phasors.real}, index=sample.index)

def _collectorPower(filename):
	"""Sum the real and reactive phase powers in the first recorded snapshot."""
	sample = pd.read_csv(filename, skiprows=8, nrows=1).iloc[0]
	return complex(sample[sample.index.str.endswith('.real)')].sum(),
	               sample[sample.index.str.endswith('.imag)')].sum())

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultInputs = {
		"feederName1": "r1-12-47-1-delta",
		"powerFlowEngine": "GridLAB-D",
		"criticalNode": "R1-12-47-1_node_17",
		"pvConnection": "Delta",
		"layoutAlgorithm": "geospatial",
		# ---------------------------------------- #
		# "feederName1": "r1-12-47-2-wye",
		# "criticalNode": 'R1-12-47-2_node_28',
		# "pvConnection": 'Wye',
		# "layoutAlgorithm": "forceDirected",
		# ---------------------------------------- #
		# "feederName1": 'bavarian_solar',
		# "criticalNode": "node2283458290",
		# "pvConnection": 'Delta',
		# "layoutAlgorithm": "geospatial",
		# ---------------------------------------- #
		# "feederName1": 'turkey_solar',
		# "criticalNode": "nodeOH5041-S1689OH15730",
		# "pvConnection": 'Delta',
		# "layoutAlgorithm": "geospatial",
		# ---------------------------------------- #
		# "feederName1": 'swaec',
		# "criticalNode": "nodespan_192258span_177328",
		# "pvConnection": 'Wye',
		# "layoutAlgorithm": "geospatial",
		# ---------------------------------------- #
		"strategy": "constant", # constant
		"constant_pf": "1.10",
		"modelType": modelName,
		"runTime": "",
		"zipCode": "64735",
		"retailCost": "0.05",
		"productionCost": "0.03",
		"pf_penalty": "50000",
		"pf_threshold": "0.95",
		"motor_value": "67000",
		"motor_lifetime": "20",
		"discountRate": "7",
		"edgeCol" : "None",
		"nodeCol" : "perUnitVoltage", #"VoltageImbalance"
		"nodeLabs" : "None",
		"edgeLabs" : "None",
		"customColormap" : "False",
		"rezSqIn" : "225",
		"colorMin": "0.92",
		"colorMax": "1.08",
		"objectiveFunction": 'VUF', #'I0'
		"iterations": "5"
	}
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs)
	try:
		shutil.copyfile(pJoin(__neoMetaModel__._omfDir, "static", "examples", "phase-balance", defaultInputs["feederName1"]+'.omd'), pJoin(modelDir, defaultInputs["feederName1"]+'.omd'))
	except:
		return False
	return creationCode

@neoMetaModel_test_setup
def _tests():
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	modelLoc = pJoin(__neoMetaModel__._omfDir,"data","Model","admin","Automated Testing of " + modelName)
	if os.path.isdir(modelLoc):
		shutil.rmtree(modelLoc)
	new(modelLoc)
	# __neoMetaModel__.renderAndShow(modelLoc)
	__neoMetaModel__.runForeground(modelLoc)
	__neoMetaModel__.renderAndShow(modelLoc)

if __name__ == '__main__':
	_tests()
