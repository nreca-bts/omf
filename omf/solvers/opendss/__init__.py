"""
Run OpenDSS circuits and expose conversion, plotting, and hosting-capacity helpers for
OMF models.
"""
import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import networkx as nx
from networkx.algorithms.traversal.depth_first_search import dfs_tree
import math
import os
import warnings
import tempfile
import subprocess
from copy import deepcopy
import opendssdirect as dss
from opendssdirect import Error, DSSException
from omf.solvers.opendss import dssConvert
import multiprocessing
from functools import partial
from pathlib import Path

def _newContext():
	"""DSS can change the process directory during context creation itself."""
	cwd = os.getcwd()
	try:
		context = dss.NewContext()
		context.Basic.AllowChangeDir(False)
		return context
	finally:
		os.chdir(cwd)


def _runText(text):
	'''Run each line of text as an OpenDSS command, as the deprecated run_command() did, and return the last error.'''
	error = ''
	for line in text.splitlines():
		# Text.Command raises the engine error and clears Error.Description(), where run_command() left it.
		try:
			dss.Text.Command(line)
		except DSSException as exc:
			error = exc.args[1]
	return error

def runDssCommand(dsscmd, strict=False, logToFile=False, logFilePath=None):
	'''Execute a single opendsscmd in the current context.'''
	command_error = _runText(dsscmd)
	if not logToFile or strict:
		# With Error.UseExceptions(False), Text.Command raises nothing and leaves the error in Description(), as run_command() did.
		latest_error = command_error or Error.Description()
		if latest_error != '':
			if strict:
				raise Exception('OpenDSS Error:', latest_error)
			else:
				print('WARNING: OpenDSS Error:', latest_error)
	if logToFile:
		if logFilePath != None:
			_runText(f'export errorlog "{logFilePath}"')
		else:
			_runText(f'export errorlog')

def fill_voltage_bases(**command_options):
	"""Calculate missing bus bases without losing SetkVBase assignments."""
	runDssCommand('makebuslist', **command_options)
	bases = {}
	for bus in dss.Circuit.AllBusNames():
		dss.Circuit.SetActiveBus(bus)
		if dss.Bus.kVBase() > 0:
			bases[bus] = dss.Bus.kVBase()
	if len(bases) < dss.Circuit.NumBuses():
		runDssCommand('calcvoltagebases', **command_options)
		for bus, kv in bases.items():
			name = dssConvert._dss_name(bus)
			runDssCommand(f'setkvbase bus={name} kvln={kv}', **command_options)

def line_loading_percent():
	"""Maximum percent of normal line ampacity across both terminals."""
	# Charging current can make either end higher. Compare both ends only
	# for lines, since transformer windings have different current ratings.
	loading = {}
	for element, percent in zip(dss.PDElements.AllNames(), dss.PDElements.AllPctNorm(AllNodes=True)):
		kind, _, name = element.lower().partition('.')
		if kind == 'line':
			loading[name] = percent
	return loading

def runDSS(dssFilePath, logToFile=False, logFilePath=None, strict=False):
	'''Run DSS circuit definition file, set export/data paths, solve powerflow.'''
	# Check for valid .dss file
	assert '.dss' in os.fspath(dssFilePath).lower(), 'The input file must be an OpenDSS circuit definition file.'
	fullPath = os.path.abspath(dssFilePath)
	dssFileLoc = os.path.dirname(fullPath)
	options = dict(strict=strict, logToFile=logToFile, logFilePath=logFilePath)
	for command in ('clear', f'set datapath="{dssFileLoc}"', f'redirect "{fullPath}"'):
		runDssCommand(command, **options)
	fill_voltage_bases(**options)
	runDssCommand('solve', **options)
	if strict and not dss.Solution.Converged():
		raise ValueError(f'OpenDSS power flow did not converge for {dssFilePath}.')

def getCoords(dssFilePath):
	'''Takes in an OpenDSS circuit definition file and outputs the bus coordinates as a dataframe.'''
	# Resolve once before OpenDSS changes the working directory.
	circuit = os.path.abspath(dssFilePath)
	output = os.path.join(os.path.dirname(circuit), 'coords.csv')
	runDSS(circuit)
	runDssCommand(f'export buscoords "{output}"')
	# Some exports include a trailing comma. Only bus name, X and Y are data.
	coords = pd.read_csv(output, header=None, usecols=[0, 1, 2], dtype={0: str}, keep_default_na=False)
	coords.columns = ['Element', 'X', 'Y']
	coords['radius'] = np.hypot(coords['X'], coords['Y'])
	return coords

def _monitorPhases(frame, nodes, channels):
	"""Move first-terminal conductor channels to their actual phase columns."""
	for template in channels:
		# Read every source before replacing any columns (e.g. phases 3,1).
		values = {node: frame[template.format(i)] for i, node in enumerate(nodes, 1)
			if node in (1, 2, 3)}
		for phase in (1, 2, 3):
			frame[template.format(phase)] = values.get(phase, np.nan)


def _monitorPhaseKV(device, nodes, kv):
	"""Convert rated load kV to the node-to-ground base of a voltage monitor."""
	if device.NumPhases() > 1:
		return kv / math.sqrt(3)
	if len(nodes) == 2 and all(node in (1, 2, 3) for node in nodes):
		# At no load, split-phase legs are 180 degrees apart and phases of
		# a three-phase service are 120 degrees apart. Pick the nearer pair.
		a, b = device.VoltagesMagAng()[1::2]
		separation = abs(math.remainder(a - b, 360))
		return kv / (2 if separation > 150 else math.sqrt(3))
	return kv


def newQstsPlot(filePath, stepSizeInMinutes, numberOfSteps, keepAllFiles=False, actions={}, filePrefix='timeseries'):
	"""Run a quasi-static time series and export per-device samples by phase."""
	filePath = os.path.abspath(filePath)
	dssFileLoc = os.path.dirname(filePath)
	# Discover the actual circuit after redirects, edits and implicit source creation.
	# Keep a standalone runner for replay, but compile and run each command only once.
	circuit = _newContext()
	setup = (f'clear\nset datapath="{dssFileLoc}"\nredirect "{filePath}"\nset datapath="{dssFileLoc}"\n'
		'set maxcontroliter=1000\ncalcvoltagebases\n')
	circuit.Text.Commands(setup)
	dss_run_file = ''
	mon_nodes = {}
	base_kvs = {}
	modes = {'vsource': '0', 'isource': '0', 'load': '0', 'capacitor': '6', 'regcontrol': '2',
		'generator': '1 ppolar=no', 'pvsystem': '1 ppolar=no', 'storage': '1 ppolar=no'}
	for element in circuit.Circuit.AllElementNames():
		kind, name = element.lower().split('.', 1)
		if kind not in modes:
			continue
		circuit.Circuit.SetActiveElement(element)
		device = circuit.CktElement
		if not device.Enabled():
			continue
		mon_name = f'mon{kind}-{name}'
		if kind in ('generator', 'pvsystem', 'storage'):
			mon_name = f'mongenerator-{name}'
			if mon_name in mon_nodes:
				mon_name = f'mongenerator-{kind}.{name}'
		mon_nodes[mon_name] = device.NodeOrder()[:device.NumConductors()]
		terminal = 1
		if kind == 'load':
			# CalcVoltageBases snaps unlisted ratings to the nearest legal
			# base, which can be very different from the load's actual rating.
			circuit.Loads.Name(name)
			kv = circuit.Loads.kV()
			base_kvs[mon_name] = (kv, _monitorPhaseKV(device, mon_nodes[mon_name], kv))
		elif kind == 'regcontrol':
			circuit.RegControls.Name(name)
			element = 'transformer.' + circuit.RegControls.Transformer()
			terminal = circuit.RegControls.Winding()
		monitor = dssConvert._dss_name('monitor.' + mon_name)
		target = dssConvert._dss_name(element)
		dss_run_file += f'new object={monitor} element={target} terminal={terminal} mode={modes[kind]}\n'
	# Run DSS
	dss_run_file += f'set mode=yearly stepsize={stepSizeInMinutes}m \n'
	if actions == {}:
		# Run all steps directly.
		dss_run_file += f'set number={numberOfSteps}\n'
		dss_run_file += 'solve\n'
	else:
		# Actions defined, run them at the appropriate timestep.
		dss_run_file += f'set number=1\n'
		for step in range(1, numberOfSteps+1):
			action = actions.get(step)
			if action != None:
				print(f'Step {step} executing:', action)
				dss_run_file += action.rstrip() + '\n'
			dss_run_file += 'solve\n'
	exports = {name: f'export monitors monitorname={dssConvert._dss_name(name)}' for name in mon_nodes}
	with open(f'{dssFileLoc}/dss_run_file.dss', 'w') as run_file:
		run_file.write(setup + dss_run_file + '\n'.join(exports.values()) + '\n')
	circuit.Text.Commands(dss_run_file)
	if not circuit.Solution.Converged():
		raise ValueError(f'OpenDSS time series did not converge for {filePath}.')
	# Aggregate monitors
	all_gen_df = pd.DataFrame()
	all_load_df = pd.DataFrame()
	all_source_df = pd.DataFrame()
	all_control_df = pd.DataFrame()
	for name, command in exports.items():
		circuit.Text.Command(command)
		csv_path = circuit.Text.Result()
		df = pd.read_csv(csv_path)
		df.columns = df.columns.str.strip()
		df['Name'] = name
		if name.startswith('mongenerator-'):
			_monitorPhases(df, mon_nodes[name], ('P{} (kW)', 'Q{} (kvar)'))
			all_gen_df = pd.concat([all_gen_df, df], ignore_index=True, sort=False)
		elif name.startswith(('monload-', 'monvsource-', 'monisource-')):
			_monitorPhases(df, mon_nodes[name], ('V{}', 'VAngle{}', 'I{}', 'IAngle{}'))
			if name.startswith('monload-'):
				df['kv'], df['phase_kv'] = base_kvs[name]
				all_load_df = pd.concat([all_load_df, df], ignore_index=True, sort=False)
			else:
				all_source_df = pd.concat([all_source_df, df], ignore_index=True, sort=False)
		elif name.startswith('moncapacitor-'):
			df['Type'] = 'Capacitor'
			df = df.rename(columns={'Step_1': 'Tap(pu)'})
			all_control_df = pd.concat([all_control_df, df], ignore_index=True, sort=False)
		elif name.startswith('monregcontrol-'):
			df['Type'] = 'Transformer'
			df = df.rename(columns={'Tap (pu)': 'Tap(pu)'})
			all_control_df = pd.concat([all_control_df, df], ignore_index=True, sort=False)
		if not keepAllFiles:
			os.remove(csv_path)
	# Use the same hour and seconds fields as the monitor samples.
	switch_rows = []
	for step in range(1, numberOfSteps + 1):
		for action in actions.get(step, '').splitlines():
			parts = action.split()
			if len(parts) < 2 or parts[0].lower() not in ('open', 'close'):
				continue
			hour, seconds = divmod(step * float(stepSizeInMinutes) * 60, 3600)
			switch_rows.append({'hour': int(hour), 't(sec)': seconds,
				'Tap(pu)': int(parts[0].lower() == 'close'), 'Type': 'Switch',
				'Name': parts[1].split('=', 1)[-1]})
	if switch_rows:
		all_control_df = pd.concat([all_control_df, pd.DataFrame(switch_rows)], ignore_index=True)
	# Write final aggregates
	if not all_gen_df.empty:
		all_gen_df.sort_values(['Name','hour'], inplace=True)
		all_gen_df.columns = all_gen_df.columns.str.replace(r'[ "]','',regex=True)
		all_gen_df.to_csv(f'{dssFileLoc}/{filePrefix}_gen.csv', index=False)
	if not all_control_df.empty:
		all_control_df.sort_values(['Name','hour'], inplace=True)
		all_control_df.columns = all_control_df.columns.str.replace(r'[ "]','',regex=True)
		all_control_df.to_csv(f'{dssFileLoc}/{filePrefix}_control.csv', index=False)
	if not all_source_df.empty:
		all_source_df.sort_values(['Name','hour'], inplace=True)
		all_source_df.columns = all_source_df.columns.str.replace(r'[ "]','',regex=True)
		# Monitor currents point into the source. Report real kW delivered to the feeder.
		for phase in (1, 2, 3):
			if f'V{phase}' not in all_source_df:
				continue
			angle = all_source_df[f'VAngle{phase}'] - all_source_df[f'IAngle{phase}']
			va = all_source_df[f'V{phase}'] * all_source_df[f'I{phase}']
			all_source_df[f'P{phase}(kW)'] = -va * np.cos(np.deg2rad(angle)) / 1000
		all_source_df.to_csv(f'{dssFileLoc}/{filePrefix}_source.csv', index=False)
	if not all_load_df.empty:
		all_load_df.sort_values(['Name','hour'], inplace=True)
		all_load_df.columns = all_load_df.columns.str.replace(r'[ "]','',regex=True)
		for phase in (1, 2, 3):
			all_load_df[f'V{phase}(PU)'] = all_load_df[f'V{phase}'] / (all_load_df['phase_kv'] * 1000)
		all_load_df.drop(columns='phase_kv').to_csv(f'{dssFileLoc}/{filePrefix}_load.csv', index=False)

def get_hosting_capacity_of_single_bus(FILE_PATH:str, BUS_NAME:str, max_test_kw:float, control=None):
	'''
	- Return the maximum hosting capacity at a single bus that is possible before a thermal violation or voltage violation is reached
		- Report the limiting flags at the smallest tested size that violated either constraint.
	'''
	if not math.isfinite(max_test_kw) or max_test_kw < 0:
		raise ValueError('Maximum tested generation must be finite and nonnegative.')
	# Keep the actual injection for the last feasible trial, separate from its available kW.
	operating = {}
	lower_kw_bound = 0.0
	upper_kw_bound = min(1.0, max_test_kw)
	while True:
		results = check_hosting_capacity_of_single_bus(FILE_PATH, BUS_NAME, upper_kw_bound, control)
		thermally_limited = results['thermally_limited']
		voltage_limited = results['voltage_limited']
		if thermally_limited or voltage_limited or upper_kw_bound == max_test_kw:
			break
		operating = results.get('operating', {})
		lower_kw_bound = upper_kw_bound
		upper_kw_bound = lower_kw_bound * 2
		if upper_kw_bound > max_test_kw:
			upper_kw_bound = max_test_kw
	# - If no violations were found at the max_test_kw, then just report the hosting capacity to be the max_test_kw even though the actual hosting
	#   capacity is higher
	if not thermally_limited and not voltage_limited and upper_kw_bound == max_test_kw:
		return {'bus': BUS_NAME, 'max_kw': max_test_kw, 'reached_max': False, 'thermally_limited': thermally_limited, 'voltage_limited': voltage_limited, **results.get('operating', {})}
	# - Use the bounds to compute the hosting capacity of a single bus
	kw_step = (upper_kw_bound - lower_kw_bound) / 2
	kw = lower_kw_bound + kw_step
	# - The reported valid hosting capacity (i.e. lower_kw_bound) will be equal to the hosting capacity that causes a thermal or voltage violation
	#   minus a value that is less than 1 kW
	#   - E.g. a reported hosting capacity of 139.5 kW means that a violation probably occurred at 140 kW
	while not kw_step < .1:
		results = check_hosting_capacity_of_single_bus(FILE_PATH, BUS_NAME, kw, control)
		if results['thermally_limited'] or results['voltage_limited']:
			upper_kw_bound = kw
			# Keep the flags from the tightest violating upper bound.
			thermally_limited = results['thermally_limited']
			voltage_limited = results['voltage_limited']
		else:
			operating = results.get('operating', {})
			lower_kw_bound = kw
		kw_step = (upper_kw_bound - lower_kw_bound) / 2
		kw = lower_kw_bound + kw_step

	if control and not operating:
		# No positive trial was feasible. Do not present a voltage for an untested operating point.
		operating = dict(kw=0.0, kvar=0.0, pu=None, curtailed_kw=0.0, iterations=0)
	return {'bus': BUS_NAME, 'max_kw': lower_kw_bound, 'reached_max': True, 'thermally_limited': thermally_limited, 'voltage_limited': voltage_limited, **operating}

def check_hosting_capacity_of_single_bus(FILE_PATH:str, BUS_NAME:str, kwValue: float, control=None):
	''' Identify if an amount of generation that is added at BUS_NAME exceeds ANSI A Band voltage levels. '''
	cwd = os.getcwd()
	try:
		return _hostingTrial(os.path.abspath(FILE_PATH), BUS_NAME, kwValue, control)
	finally:
		# OpenDSS changes the process directory when setting its data path.
		os.chdir(cwd)


def _hostingTrial(fullpath, BUS_NAME, kwValue, control=None):
	filedir = os.path.dirname(fullpath)
	ansi_a_max_pu = 1.05 #	ansi_b_max_pu = 1.058
	# Never derive a limit from an incomplete redirect or failed solve.
	runDSS(fullpath, strict=True)
	if dss.Circuit.SetActiveBus(BUS_NAME) < 0 or dss.Bus.kVBase() <= 0:
		raise ValueError(f'Bus {BUS_NAME} is absent or has no voltage base.')
	phases = [node for node, pu in zip(dss.Bus.Nodes(), dss.Bus.puVmagAngle()[::2])
		if node in (1, 2, 3) and pu > 0]
	if not phases:
		raise ValueError(f'Bus {BUS_NAME} has no energized phases.')
	# OpenDSS wye generators use line-to-line kV when there is more than one phase.
	kv = dss.Bus.kVBase() * (math.sqrt(3) if len(phases) > 1 else 1)
	# Add only the trial generator to the compiled circuit. A DSS input may
	# redirect other files or already contain generators at the selected bus.
	bus = dss.Bus.Name()
	# Follow delta-only services without introducing a grounded neutral.
	# Two energized wires form a single line-to-line generator branch.
	connection = 'wye'
	generator_phases = len(phases)
	if len(phases) > 1:
		load_connections = []
		for load in dss.Bus.LoadList():
			dss.Loads.Name(load.partition('.')[2])
			if dss.CktElement.Enabled():
				load_connections.append(dss.Loads.IsDelta())
		if load_connections and all(load_connections):
			connection = 'delta'
			if len(phases) == 2:
				generator_phases = 1
	name = 'omf_hostcap'
	existing = set(dss.Generators.AllNames())
	while name in existing:
		name += '_'
	# GenMult describes the existing fleet. The added kW must be tested in full,
	# including on feeders whose scheduled generation is currently zero.
	# Set the base kV when creating the generator. Changing Generators.kV
	# afterwards leaves its constant-power voltage thresholds based on the
	# default 12.47 kV, so a nominal 480 V trial can inject 123% of its kW.
	# Extend constant power through the study range, including low-voltage buses.
	runDssCommand(f'new generator.{name} phases={generator_phases} status=fixed '
		f'conn={connection} kv={kv} kw={float(kwValue)} pf=1 vminpu=0.1 vmaxpu=2', strict=True)
	dss.Generators.Bus1(bus + ''.join(f'.{node}' for node in phases))
	def solve(power=None):
		if power is not None:
			dss.Generators.Name(name)
			dss.Generators.kW(power.real)
			dss.Generators.kvar(power.imag)
		dss.Solution.SolveSnap()
		if not dss.Solution.Converged():
			raise ValueError(f'OpenDSS power flow did not converge with {kwValue:g} kW at {bus}.')
		if power is not None:
			dss.Circuit.SetActiveBus(bus)
			if connection == 'delta':
				# Sense across the inverter branches. A two-wire service has one
				# line-to-line voltage and no neutral reference.
				raw = dss.Bus.Voltages()
				phasors = dict(zip(dss.Bus.Nodes(), map(complex, raw[::2], raw[1::2])))
				pairs = zip(phases[:generator_phases], phases[1:] + phases[:1])
				return [abs(phasors[a] - phasors[b]) / (kv * 1000) for a, b in pairs]
			volts = dict(zip(dss.Bus.Nodes(), dss.Bus.puVmagAngle()[::2]))
			return [volts[node] for node in phases]
	details = {}
	if control:
		from . import inverterControls
		details['operating'] = inverterControls.settle(solve, kwValue, control)
	else:
		solve()
	# Use phase numbers and full precision. The exported pu columns are
	# rounded and ordered by node position, which can include a neutral.
	voltages = [pu for phase in (1, 2, 3) for pu in dss.Circuit.AllNodeVmagPUByPhase(phase)]
	if not voltages or not np.isfinite(voltages).all():
		raise ValueError('OpenDSS did not return usable phase voltages.')
	volt_violation = bool(max(voltages) > ansi_a_max_pu)
	# Calc number of thermal violations.
	overloads = os.path.join(filedir, 'overloads.csv')
	runDssCommand(f'export overloads "{overloads}"', strict=True)
	# The overload report checks only the first terminal of each line.
	therm_violation = not pd.read_csv(overloads).empty or any(
		percent > 100 for percent in line_loading_percent().values())
	return {'thermally_limited':therm_violation, 'voltage_limited':volt_violation, **details}

def hosting_capacity_all(FNAME:str, max_test_kw:float=50000, BUS_LIST:list = None, failures=None, control=None):
	''' Generate hosting capacity results for all_buses. '''
	fullpath = os.path.abspath(FNAME)
	if not BUS_LIST:
		gen_buses = get_meter_buses(fullpath)
	else:
		gen_buses = BUS_LIST
	gen_buses = list(set(gen_buses))
	all_output = []
	# print('GEN_BUSES', gen_buses)
	for bus in gen_buses:
		try:
			single_output = get_hosting_capacity_of_single_bus(fullpath, bus, max_test_kw, control)
			all_output.append(single_output)
		except Exception as error:
			if failures is not None:
				failures.append(bus)
			print(f'Could not solve hosting capacity for BUS_NAME={bus}: {error}')
	# print( "multiprocessor false all_output: ", all_output )
	return all_output

def get_obj_by_name(name, tree, cmd=None):
	''' Get object with given name in tree. If multiple or zero objs found, raise exceptions. '''
	all_obs_name = [x for x in tree if x.get('object', '').endswith(f'.{name}')]
	if cmd:
		all_obs_name = [x for x in all_obs_name if x.get('!CMD','') == cmd]
	num_found = len(all_obs_name)
	if num_found == 1:
		return all_obs_name[0]
	elif num_found == 0:
		err = f'No object with name "{name}" found.'
		raise Exception(err)
	else:
		# - 2024-10-20: handle case where a transformer and a regcontrol share a name
		all_obs_name = [x for x in tree if x.get('object', '').endswith(f'.{name}') and not x.get('object').startswith('regcontrol')]
		if len(all_obs_name) == 1:
			return all_obs_name[0]
		else:
			err = f'Multiple objects with given name found: {all_obs_name}'
			raise Exception(err)

def get_subtree_obs(line, tree):
	'''Get all objects down-line from the affected line.'''
	aff_ob = get_obj_by_name(line, tree, cmd='new')
	# - 2024-10-20: handle case where aff_ob is transformer instead of a line
	if aff_ob.get('object').startswith('transformer.'):
		aff_bus = aff_ob.get('buses').strip('[]').split(',')[1].split('.')[0]
	else:
		aff_bus = aff_ob.get('bus2').split('.')[0]
	net = dssConvert.dss_to_networkx(None, tree=tree)
	sub_tree = dfs_tree(net, aff_bus)
	sub_names = [x for x in sub_tree.nodes]
	sub_obs = [x for x in tree if x.get('object','NO.NO').split('.')[1] in sub_names]
	return sub_obs

def get_subtree_lines(line, tree):
	'''Get all lines down-line from the affected line.'''
	aff_ob = get_obj_by_name(line, tree, cmd='new')
	# - 2024-10-20: handle case where aff_ob is transformer instead of a line
	if aff_ob.get('object').startswith('transformer.'):
		aff_bus = aff_ob.get('buses').strip('[]').split(',')[1].split('.')[0]
	else:
		aff_bus = aff_ob.get('bus2').split('.')[0]
	net = dssConvert.dss_to_networkx(None, tree=tree)
	sub_tree = dfs_tree(net, aff_bus)
	sub_names = [tup for tup in sub_tree.edges]
	sub_lines = [x for x in tree if (x.get('bus1', '').split('.')[0], x.get('bus2', '').split('.')[0]) in sub_names]
	return sub_lines

def _readVoltages(path):
	"""Keep text identifiers such as 001 and NA intact in OpenDSS exports."""
	return pd.read_csv(path, dtype={'Bus': str}, keep_default_na=False).set_index('Bus').astype(float)


def _phaseVoltages(frame):
	"""Index phase readings by node number, excluding neutral and padding columns."""
	nodes = [col for col in frame if col.startswith(' Node')]
	if not nodes:
		return frame
	result = frame.filter(items=[' BasekV']).copy()
	for phase in (1, 2, 3):
		for field in (' Magnitude', ' Angle', ' pu'):
			columns = [col.replace(' Node', field) for col in nodes]
			if not all(col in frame for col in columns):
				continue
			values = frame[columns].where(frame[nodes].to_numpy() == phase)
			result[field + str(phase)] = values.sum(axis=1, min_count=1)
	return result


def voltagePlot(filePath, PU=True):
	"""Export volts.csv and histogram the actual phase readings."""
	volts = _phaseVoltages(getVoltages(filePath, keep_output=True, output_filename='volts.csv'))
	field, unit = (' pu', 'PU') if PU else (' Magnitude', 'V')
	plt.title('Voltage Profile')
	plt.ylabel('Count')
	for phase in (1, 2, 3):
		plt.hist(volts[field + str(phase)].dropna(), label=f'Phase {phase}')
	plt.xlabel(f'Voltage [{unit}]')
	plt.legend()
	plt.savefig(Path(filePath).resolve().parent / f'Voltage Profile [{unit}].png')
	plt.clf()


def get_bus_kv_mappings(path_to_dss, logToFile=False, logFilePath=None):
	"""Return line-to-neutral kV without rounding through the exported voltage table."""
	cwd = os.getcwd()
	try:
		runDSS(path_to_dss, logToFile=logToFile, logFilePath=logFilePath, strict=True)
		bases = {}
		for bus in dss.Circuit.AllBusNames():
			dss.Circuit.SetActiveBus(bus)
			bases[bus.lower()] = dss.Bus.kVBase()
		return bases
	finally:
		os.chdir(cwd)


def get_bus_phasing_map(path_to_dss):
	''' Returns a map {bus_name:phase_list} where phase list a list of all powered phases (e.g. [1,3]).'''
	path_to_dss = os.path.abspath(path_to_dss)
	voltagePlot(path_to_dss)
	volt_file_loc = os.path.join(os.path.dirname(path_to_dss), 'volts.csv')
	volt_df = pd.read_csv(volt_file_loc, dtype={'Bus': str}, keep_default_na=False)
	volt_df.columns = volt_df.columns.str.strip()
	# A C-only lateral has Node1=3. The column number is the position, not the phase.
	return {row.Bus: [int(getattr(row, f'Node{i}')) for i in (1, 2, 3)
			if getattr(row, f'pu{i}') > 0 and getattr(row, f'Node{i}') in (1, 2, 3)]
		for row in volt_df.itertuples()}

def _currentCircuit(tree):
	"""Clear removes all devices, coordinates and switch states defined before it."""
	for i in reversed(range(len(tree))):
		if tree[i].get('!CMD') in ('clear', 'clearall'):
			return tree[i + 1:]
	return tree


def _activeDevices(tree):
	"""Resolve final enabled devices and whole-terminal switching for static estimates."""
	devices = {}
	openTerminals = {}
	for row in _currentCircuit(tree):
		name = row.get('object')
		if not name:
			continue
		command = row.get('!CMD', 'new')
		if command == 'new':
			# A new circuit creates the editable source Vsource.source.
			if name.startswith('circuit.'):
				name = 'vsource.source'
				devices[name] = {'bus1': 'sourcebus', **row, 'object': name}
			else:
				devices[name] = row.copy()
		elif command in ('enable', 'disable') and name in devices:
			devices[name]['enabled'] = 'yes' if command == 'enable' else 'no'
		elif command == 'edit' and name in devices:
			devices[name].update({k: v for k, v in row.items() if k != '!CMD'})
		elif command in ('open', 'close') and str(row.get('cond', 0)) == '0':
			terminal = str(row.get('term', row.get('terminal', 1)))
			opened = openTerminals.setdefault(name, set())
			if command == 'open':
				opened.add(terminal)
			else:
				opened.discard(terminal)
		if command in ('new', 'edit') and name in devices and 'bus' in row:
			device = devices[name]
			if name.startswith(('load.', 'storage.', 'generator.', 'pvsystem.', 'vsource.')):
				device['bus1'] = row['bus']
			elif name.startswith(('transformer.', 'autotrans.')):
				# An edit to one winding leaves the other terminals in place.
				buses = dssConvert._busConnections(device.get('buses', ''))
				if not buses:
					buses = [''] * int(device.get('windings', 2))
				buses[int(device.get('wdg', 1)) - 1] = dssConvert._dss_name(row['bus'])
				device['buses'] = '[' + ','.join(buses) + ']'

	active = []
	for name, device in devices.items():
		if str(device.get('enabled', 'yes')).lower() in ('no', 'false', 'n', 'f', '0'):
			continue
		opened = openTerminals.get(name)
		if opened:
			if not name.startswith(('transformer.', 'autotrans.')):
				continue
			# Opening a tertiary does not disconnect the other windings.
			buses = dssConvert._busConnections(device.get('buses', ''))
			connected = [bus for i, bus in enumerate(buses, 1) if str(i) not in opened]
			if len(connected) < 2:
				continue
			device['buses'] = '[' + ','.join(connected) + ']'
		active.append(device)
	return active


def _nominalLoadPowers(tree, devices, resolve_all=False):
	"""Resolve non-kW specifications with DSS's own defaults and assignment order."""
	# An edit can change the load from kW to kVA, or change the power factor
	# of an existing kVA load. Replaying only numeric demand properties also
	# works on partial circuits that cannot be compiled for a power flow.
	alternate = {'kva', 'xfkva', 'allocationfactor', 'kwh', 'kwhdays', 'cfactor'}
	loads = {d['object']: d for d in devices if d['object'].startswith('load.')
		and (resolve_all or 'kw' not in d or 'like' in d or alternate.intersection(d))}
	if not loads:
		return
	# A template can be disabled after a load has copied its demand.
	properties = alternate | {'kw', 'pf', 'kvar'}
	context = _newContext()
	context.Text.Command('new circuit.nominal')
	names = {}
	for row in _currentCircuit(tree):
		name = row.get('object', '')
		command = row.get('!CMD', 'new')
		if not name.startswith('load.') or command not in ('new', 'edit'):
			continue
		if command == 'new':
			names[name] = f'l{len(names)}'
		options = []
		for key, value in row.items():
			if key in properties:
				options.append(f'{key}={float(value)}')
			elif key == 'like':
				template = 'load.' + value.strip("\"'").lower()
				options.append('like=' + names[template])
		if command == 'new' or options:
			context.Text.Command(f'{command} load.{names[name]} ' + ' '.join(options))
	for name, device in loads.items():
		context.Loads.Name(names[name])
		device['kw'] = context.Loads.kW()
		if resolve_all:
			device['kvar'] = context.Loads.kvar()


def get_meter_buses(dss_file):
	"""Find connected loads after DSS resolves redirects, bus aliases and edits."""
	circuit = _newContext()
	circuit.Basic.DataPath(os.path.dirname(os.path.abspath(dss_file)))
	circuit.Text.Command(f'redirect "{os.path.abspath(dss_file)}"')
	buses = []
	index = circuit.Loads.First()
	while index:
		load = circuit.CktElement
		if load.Enabled() and any(not load.IsOpen(1, i) for i in range(1, load.NumPhases() + 1)):
			buses.append(load.BusNames()[0].partition('.')[0])
		index = circuit.Loads.Next()
	return buses


def _busNames(tree):
	"""Collect buses in circuit order, independent of optional setbusxy records."""
	buses = {}
	for item in _currentCircuit(tree):
		for key in ('bus', 'bus1', 'bus2', 'buses'):
			if key in item:
				connections = dssConvert._busConnections(item[key]) if key == 'buses' else [item[key]]
				for terminal in connections:
					bus = dssConvert._splitBus(terminal)[0]
					if bus:
						buses[bus] = None
	return list(buses)


def get_all_buses(DSS_FILE):
	"""Return all bus names in a clean DSS file."""
	return _busNames(dssConvert.dssToTree(DSS_FILE))


def currentPlot(filePath):
	''' Current plotting function.'''
	dssFileLoc = os.path.dirname(os.path.abspath(filePath))
	runDSS(filePath)
	runDssCommand(f'export currents "{dssFileLoc}/currents.csv"')
	currentDF = pd.read_csv(dssFileLoc + '/currents.csv')
	plt.xlabel('Current [A]')
	plt.ylabel('Count')
	plt.title('Current Profile')
	for i in range(1, 3):
		for j in range(1, 4):
			cur_ind = ' I' + str(i) + '_' + str(j)
			plt.hist(currentDF[cur_ind], label=cur_ind)
	plt.legend()
	plt.savefig(dssFileLoc + '/Current Profile.png')
	plt.clf()

def networkPlot(filePath, figsize=(20,20), output_name='networkPlot.png', show_labels=True, node_size=300, font_size=8):
	''' Plot the physical topology of the circuit.
	Returns a networkx graph of the circuit as a bonus. '''
	dssFileLoc = os.path.dirname(os.path.abspath(filePath))
	coords = getCoords(filePath)
	runDssCommand(f'export voltages "{dssFileLoc}/volts.csv"')
	volts = pd.read_csv(dssFileLoc + '/volts.csv', dtype={'Bus': str}, keep_default_na=False)
	coords.columns = ['Bus', 'X', 'Y', 'radius']
	G = nx.Graph()
	# Get the coordinates.
	pos = {}
	for index, row in coords.iterrows():
		bus_name = row['Bus'].upper()
		G.add_node(bus_name)
		pos[bus_name] = (float(row['X']), float(row['Y']))
	# Get the connecting edges using Pandas.
	lines = dss.utils.lines_to_dataframe()
	edges = []
	for index, row in lines.iterrows():
		#HACK: dss upercases everything in the coordinate output.
		bus1 = row['Bus1'].split('.')[0].upper()
		bus2 = row['Bus2'].split('.')[0].upper()
		edges.append((bus1, bus2))
	G.add_edges_from(edges)
	# Remove buses withouts coords
	no_pos_nodes = set(G.nodes()) - set(pos)
	if len(no_pos_nodes) > 0:
		warnings.warn(f'Node positions missing for {no_pos_nodes}')
	G.remove_nodes_from(list(no_pos_nodes))
	# We'll color the nodes according to voltage.
	volt_values = {}
	labels = {}
	for index, row in volts.iterrows():
		bus_name = row['Bus'].upper()
		if bus_name in pos:
			volt_values[bus_name] = row[' pu1']
			labels[bus_name] = row['Bus']
	colorCode = [volt_values.get(node, 0.0) for node in G.nodes()]
	# Start drawing.
	plt.figure(figsize=figsize) 
	nodes = nx.draw_networkx_nodes(G, pos, node_color=colorCode, node_size=node_size)
	edges = nx.draw_networkx_edges(G, pos)
	if show_labels:
		nx.draw_networkx_labels(G, pos, labels, font_size=font_size)
	plt.colorbar(nodes)
	plt.legend()
	plt.title('Network Voltage Layout')
	plt.tight_layout()
	plt.savefig(dssFileLoc + '/' + output_name)
	plt.clf()
	return G

def dss_to_nx_fulldata( dssFilePath, tree=None, fullData = True ):
	''' Combines dss_to_networkX and opendss.networkPlot together.

	Creates a networkx directed graph from a dss files. If a tree is provided, build graph from that instead of the file.
	Adds data to certain DSS node types

	args:
		filepath ( PathLib path ):- dss file path
		tree (list): None - tree representation of dss file
	return:
		A networkx graph of the circuit 

	Each node is tied with an "object" attribute to identify object type.
		ex: G.add_node(bus, pos=(float_x, float_y), object='bus')

	Load objects: object='load'
		Supported data: bus1, phases, conn, kv, kw, kvar
	Line objects: 'object': 'line'
		Supported data:
	Transformer objects: 'object': 'transformer'
		Supported data:
	Generator objects: object='generator'
		Supported data: kv, kw, pf, yearly
	Storage objects: object='storage'
		Supported data: phases, kv, kwrated, dispmode, kwhstored, kwhrated
	PVSystem object: object='pvsystem'
		Support data: phases, kv, kva, irradiance, pmpp, pf
	'''
	if tree == None:
		tree = dssConvert.dssToTree( dssFilePath )

	tree = _currentCircuit(tree)
	G = nx.DiGraph()
	pos = {}
	G.add_nodes_from(_busNames(tree), object='bus')
	for row in tree:
		if row.get('!CMD') == 'setbusxy' and {'bus', 'x', 'y'} <= row.keys():
			bus = row['bus']
			pos[bus] = (float(row['x']), float(row['y']))
			G.add_node(bus, pos=pos[bus], object='bus')

	devices = _activeDevices(tree)
	if fullData:
		_nominalLoadPowers(tree, devices)
	G.graph['sources'] = {item['bus1'].partition('.')[0] for item in devices
		if item['object'].startswith('vsource.') and 'bus1' in item}
	for device in devices:
		kind, _, name = device['object'].partition('.')
		if kind in ('line', 'reactor', 'capacitor') and 'bus1' in device and 'bus2' in device:
			bus1, bus2 = (device[key].partition('.')[0] for key in ('bus1', 'bus2'))
			if bus1 != bus2:  # A shunt to the same bus's neutral is not a branch.
				G.add_edge(bus1, bus2, color='blue', object=kind, **{kind + '_name': name})
		elif kind in ('transformer', 'autotrans') and 'buses' in device:
			connections = dssConvert._busConnections(device['buses'])
			buses = [dssConvert._splitBus(c)[0] for c in connections]
			terminals = {f'transformer_{i}': conn for i, conn in enumerate(connections[1:], 1)}
			for bus in dict.fromkeys(buses[1:]):
				if bus != buses[0]:
					G.add_edge(buses[0], bus, object='transformer', transformer_name=name, **terminals)

	# Read each device as a unit. Zipping per-property lists silently shifts
	# the values to another device whenever an optional property is absent.
	for device in devices:
		kind, _, name = device.get('object', '').partition('.')
		if kind not in ('load', 'generator', 'storage', 'pvsystem') or 'bus1' not in device:
			continue
		bus = device['bus1'].split('.')[0]
		# DSS identifies equipment by class and name. A bare name can
		# already refer to a bus or an unrelated device in another class.
		while name in G:
			name = kind + '.' + name
		G.add_node(name, object=kind)
		G.add_edge(bus, name)
		if bus in pos:
			pos[name] = pos[bus]
			G.nodes[name]['pos'] = pos[bus]
		if fullData:
			G.nodes[name].update({k: v for k, v in device.items()
				if k not in ('object', 'bus1') and not k.startswith('!')})
			G.nodes[name]['bus1'] = bus
	return G, pos

def THD(filePath):
	''' Calculate and plot total harmonic distortion. '''
	dssFileLoc = os.path.dirname(os.path.abspath(filePath))
	bus_coords = getCoords(filePath)
	runDssCommand('Solve mode=harmonics')
	runDssCommand('Export voltages "' + dssFileLoc + '/voltharmonics.csv"')
	# Clean up temp file.
	try:
		base = os.path.basename(filePath)
		fnameMinusExt = os.path.splitext(base)[0]
		os.remove('{}_SavedVoltages.dbl'.format(fnameMinusExt))
	except:
		pass
	voltHarmonics = pd.read_csv(dssFileLoc + '/voltharmonics.csv')
	bus_coords.columns = ['Bus', 'X', 'Y', 'radius']
	voltHarmonics.columns.str.strip()
	# for index, row in voltHarmonics.iterrows():
	voltHarmonics['THD'] = (voltHarmonics[' Magnitude1'] + voltHarmonics[' Magnitude2'] + voltHarmonics[' Magnitude3'])/3
	plt.hist(voltHarmonics['THD'])
	plt.xlabel('THD [Avg%]')
	plt.ylabel('Count')
	plt.title('Total Harmonic Distortion')
	plt.savefig(dssFileLoc + '/THD.png')
	plt.clf()

def dynamicPlot(filePath, time_step_s=0.001, iterations=100, at_elem='Vsource.SOURCE'):
	''' Do a dynamic, long-term study of the powerflow. time_step is in seconds. '''
	dssFileLoc = os.path.dirname(os.path.abspath(filePath))	
	runDSS(filePath)
	runDssCommand(f'new object=monitor.dynamic_monitor element={at_elem}')
	runDssCommand('solve')
	runDssCommand(f'solve mode=dynamics stepsize={time_step_s} number={iterations}')
	runDssCommand('export monitor dynamic_monitor filename=dynamic_monitor.csv')
	circ_name = dss.Circuit.Name()
	allDF = pd.read_csv(f'{dssFileLoc}/{circ_name}_Mon_dynamic_monitor.csv')
	fig, axs = plt.subplots(2)
	for vname in [' V1',' V2',' V3']:
		axs[0].plot(allDF[vname], label=vname)
	for cname in [' I1',' I2',' I3']:
		axs[1].plot(allDF[cname], label=cname)
	# # plt.xticks(range(iterations), [time_step_s * x for x in range(iterations)])
	axs[0].set_xlabel('Time [step]')
	axs[1].set_xlabel('Time [step]')
	axs[0].set_ylabel('Voltage [V]')
	axs[1].set_ylabel('Current [A]')
	axs[0].legend()
	fig.suptitle(f'Dynamic Simulation at {at_elem}')
	fig.tight_layout()
	fig.savefig(dssFileLoc + '/DynamicPowerPlot.png')

def faultPlot(filePath, faultCommand):
	''' Plot fault study for filePath dss and faultCommand (valid opendss fault str) ''' 
	dssFileLoc = os.path.dirname(os.path.abspath(filePath))
	runDSS(filePath)
	runDssCommand(faultCommand)
	runDssCommand('Solve Mode=FaultStudy')
	runDssCommand('Export fault "' + dssFileLoc + '/faults.csv"')
	faultDF = pd.read_csv(dssFileLoc + '/faults.csv')
	faultDF.columns = faultDF.columns.str.strip()
	plt.xlabel('Bus Index')
	plt.ylabel('Current [Amps]')
	plt.yscale('log')
	plt.title('Fault Study')
	xpos = [x*4 for x in range(len(faultDF['Bus']))]
	plt.bar(xpos, faultDF['1-Phase'], label='1-Phase to Ground [A]')
	plt.bar([x+1 for x in xpos], faultDF['3-Phase'], label='3-Phase to Ground [A]')
	plt.bar([x+2 for x in xpos], faultDF['L-L'], label='Line-to-Line [A]')
	plt.xticks([x+1 for x in xpos], [int(x/4) for x in xpos])
	plt.legend(loc='upper center')
	plt.savefig(dssFileLoc + '/Fault Currents.png')
	plt.clf()

def capacityPlot(filePath):
	''' Plot power vs. distance '''
	dssFileLoc = os.path.dirname(os.path.abspath(filePath))
	runDSS(filePath)
	runDssCommand('Export Capacity "' + dssFileLoc + '/capacity.csv"')
	capacityDF = pd.read_csv(dssFileLoc + '/capacity.csv')
	plt.title('Transformer Loading')
	plt.ylabel('Loading Normal Rating [%]')
	plt.xlabel('Component Index')
	# print(capacityDF)
	x = capacityDF['Name']
	x_pos = range(len(x))
	plt.bar(
		x_pos,
		capacityDF[' %normal'],
		color='red'
	)
	plt.tight_layout() # Otherwise the right y-label is slightly clipped
	# plt.xticks(x_pos, x) # Doesn't fit. Names too long.
	# plt.legend()
	plt.savefig(dssFileLoc + '/Capacity Profile.png')
	plt.clf()
	
def voltageCompare(in1, in2, saveascsv=False, with_plots=False, outdir='', outfilebase='voltageCompare'):
	"""Compare common buses and phases in two OpenDSS voltage exports or DataFrames.

	Use the larger circuit as reference, or the second argument for equal sizes.
	Padded and absent measurements do not contribute to the error statistics.
	"""
	frames = [_phaseVoltages(x if isinstance(x, pd.DataFrame) else _readVoltages(x)) for x in (in1, in2)]
	a, b = frames if len(frames[0]) > len(frames[1]) else frames[::-1]
	ins = a.join(b.add_prefix('b_'), how='inner', validate='one_to_one')
	if ins.empty:
		raise ValueError('The voltage reports have no buses in common.')
	units = {'basekv': 'kV', 'magnitude': 'V', 'angle': 'deg'}
	cols = [c for c in a if c in b and c.strip().lower().rstrip('0123456789') in units]
	colsP = [c + ' (0-100%)' for c in cols]
	colsD = [c + ' (' + units[c.strip().lower().rstrip('0123456789')] + ')' for c in cols]
	resultErrD = pd.DataFrame(index=ins.index)
	resultErrP = pd.DataFrame(index=ins.index)
	for i, col in enumerate(cols):
		reference = ins[col]
		difference = reference - ins['b_' + col]
		if col.strip().lower().startswith('angle'):
			difference = (difference + 180) % 360 - 180
		percent = 100 * difference / reference.replace(0, np.nan)
		resultErrP[colsP[i]] = percent.mask(difference == 0, 0)
		resultErrD[colsD[i]] = difference

	def summary(errors, labels):
		stats = errors.agg(['max', 'mean', 'min'])
		stats.loc['rms'] = np.sqrt(errors.pow(2).mean())
		stats.index = labels
		return stats

	resultSummP = summary(resultErrP, ['Max %Err', 'Avg %Err', 'Min %Err', 'RMSPE'])
	resultSummD = summary(resultErrD, ['Max Diff', 'Avg Diff', 'Min Diff', 'RMSE'])
	outroot = os.path.join(outdir, outfilebase)
	if saveascsv:

		resultSummP.to_csv(outroot + '_Perc.csv', header=True, index=True, mode='w')
		emptylineP = pd.DataFrame(index=[''],columns=colsP)
		emptylineP.to_csv(outroot + '_Perc.csv', header=False, index=True, mode='a')
		resultErrP.to_csv(outroot + '_Perc.csv', header=True, index=True, mode='a')
		
		resultSummD.to_csv(outroot + '_Diff.csv', header=True, index=True, mode='w')
		emptylineD = pd.DataFrame(index=[''],columns=colsD)
		emptylineD.to_csv(outroot + '_Diff.csv', header=False, index=True, mode='a')
		resultErrD.to_csv(outroot + '_Diff.csv', header=True, index=True, mode='a')
	if with_plots:
		# Produce boxplots to visually analyze the residuals
		from matplotlib.pyplot import boxplot
		magcols = [c for c in colsD if c.lower().startswith(' magnitude')]
		bxpltMdf = pd.DataFrame(index=ins.index,data=resultErrD,columns=magcols)
		bxpltM = []
		for item in magcols:
			bxpltM.append(bxpltMdf[item].dropna())
		figM, axM = plt.subplots()
		axM.set_title('Boxplot of Residuals: Voltage Magnitude (V)')
		plt.xticks(rotation=45)
		axM.boxplot(bxpltM)
		axM.set_xticklabels(magcols)
		figM.savefig(outroot + '_boxplot_Mag.png', bbox_inches='tight')
		plt.close()
		angcols = [c for c in colsD if c.lower().startswith(' angle')]
		bxpltAdf = pd.DataFrame(data=resultErrD[angcols],columns=angcols)
		bxpltA = []
		for item in angcols:
			bxpltA.append(bxpltAdf[item].dropna())
		figA, axA = plt.subplots()
		axA.set_title('Boxplot of Residuals: Voltage Angle (deg)')
		plt.xticks(rotation=45)
		axA.boxplot(bxpltA)
		axA.set_xticklabels(angcols)
		figA.savefig(outroot + '_boxplot_Ang.png', bbox_inches='tight')
		plt.close()
		for i,c in enumerate(cols):
			# construct a dataframe of busname, input, output, and residual
			dat = pd.concat([ins[c],ins['b_' + c],resultErrP[colsP[i]],resultErrD[colsD[i]]], axis=1,join='inner')
			dat.columns = ['buses+','buses-','residuals_P','residuals_D'] # buses+ denotes the value (voltage or angle) of the circuit with more buses; buses- denotes that of the circuit with fewer
			dat = dat.sort_values(by=['buses-','buses+'], ascending=True, na_position='first')
			# Produce plot of residuals
			#pltlenR = math.ceil(len(dat['residuals_P'])/2)
			#figR, axR = plt.subplots(figsize=(pltlenR,12))
			#axR.plot(dat['buses-'], 'k.', alpha=0.15)
			figR, axR = plt.subplots()
			axR.plot(dat['buses-'], dat['residuals_D'], 'k.', alpha=0.15)
			axR.set_title('Plot of Residuals: ' + colsD[i])
			#plt.xticks(rotation=45)
			axR.set_xlabel('Value for circuit with fewer buses: ' + colsD[i])
			axR.set_ylabel('Value of Residual')
			figR.savefig(outroot + '_residualplot_' + colsD[i] +'_.png', bbox_inches='tight')
			plt.close()
			# Produce scatter plots
			figS, axS = plt.subplots()
			axS.set_title('Scatter Plot: ' + colsD[i])
			axS.plot(dat['buses-'], dat['buses+'], 'k.', alpha=0.15)
			axS.set_xlabel('Value of ' + colsD[i] + ' for circuit with fewer buses')
			axS.set_ylabel('Value of ' + colsD[i] + ' for circuit with more buses')
			figS.savefig(outroot + '_scatterplot_' + colsD[i] +'_.png', bbox_inches='tight')
			plt.close()
	return resultSummP, resultSummD

def getVoltages(dssFilePath, keep_output=False, outdir='', output_filename='voltages.csv'):
	"""Solve and read the voltage export without replacing a saved report on a temporary run."""
	circuit = Path(dssFilePath).resolve()
	cwd = os.getcwd()
	try:
		runDSS(circuit, strict=True)
		with tempfile.TemporaryDirectory() as temp:
			directory = circuit.parent / outdir if keep_output else Path(temp)
			if keep_output:
				directory.mkdir(parents=True, exist_ok=True)
			path = directory / output_filename if keep_output else directory / 'voltages.csv'
			runDssCommand(f'export voltages "{path}"', strict=True)
			return _readVoltages(path)
	finally:
		os.chdir(cwd)


def _reductionConnections(tree):
	"""Index physical terminals separately from commands that refer to equipment."""
	buses = {}
	referenced = set()
	for row in tree:
		command = row.get('!CMD', 'new')
		if command == 'setbusxy':
			continue
		name = row.get('object', '')
		if command != 'new' and name:
			referenced.add(name)
		if 'like' in row:
			# Changing the template also changes the values inherited by its copies.
			referenced.add(name)
			referenced.add(name.partition('.')[0] + '.' + row['like'].strip('"\''))
		for key in ('element', 'monitoredobj', 'switchedobj'):
			if key in row:
				referenced.add(row[key])
		if 'transformer' in row:
			referenced.add('transformer.' + row['transformer'])
		terminals = dssConvert._busConnections(row.get('buses', ''))
		terminals.extend(row[k] for k in ('bus', 'bus1', 'bus2') if k in row)
		if name.startswith('circuit.') and not terminals:
			terminals.append('sourcebus')
		for terminal in terminals:
			bus = dssConvert._splitBus(terminal)[0]
			buses.setdefault(bus, []).append(row)
	return buses, referenced


def applyCnxns(tree):
	"""Annotate elements and buses without inventing DSS equipment for unplotted buses."""
	buses, _ = _reductionConnections(tree)
	nodes = {row['bus']: row for row in tree if row.get('!CMD') == 'setbusxy'}
	elements = {row['object']: row for row in tree if row.get('!CMD') == 'new' and 'object' in row}
	for bus, rows in buses.items():
		if bus not in nodes:
			nodes[bus] = {'!CMD': 'setbusxy', 'bus': bus, 'x': '0', 'y': '0', '!TEMP': True}
			tree.append(nodes[bus])
		nodes[bus]['!CNXNS'] = '[' + ','.join(row.get('object', '') for row in rows) + ']'
	for row in tree:
		for key in ('element', 'monitoredobj'):
			target = elements.get(row.get(key))
			if target is not None and 'object' in row:
				existing = target.get('!CNXNS', '[]')[1:-1]
				target['!CNXNS'] = '[' + (existing + ',' if existing else '') + row['object'] + ']'
	return tree


def removeCnxns(tree):
	"""Remove connection annotations and any temporary bus records."""
	tree[:] = [row for row in tree if not row.get('!TEMP')]
	for row in tree:
		row.pop('!CNXNS', None)
	return tree


def reduceCircuit(tree):
	''' Apply all 3 circuit reduction functions. '''
	tree = mergeContigLines(tree)
	tree = rollUpTriplex(tree)
	tree = rollUpLoadTransformer(tree)
	return tree


def _reducedTree(tree, removed, buses):
	"""Drop removed equipment and only the coordinates of eliminated buses."""
	return [row for row in tree if row.get('object') not in removed
		and not (row.get('!CMD') == 'setbusxy' and row['bus'] in buses)]


def _reducible(row, referenced):
	return (row.get('!CMD', 'new') == 'new' and row['object'] not in referenced
		and row.get('enabled', 'yes') not in ('no', 'n', 'false', '0')
		and row.get('switch', 'no') not in ('yes', 'y', 'true', '1'))


def _mergeContigLinesOnce(tree):
	"""Merge disjoint line pairs. Rebuild connectivity before using a merged line again."""
	buses, referenced = _reductionConnections(tree)
	removed, eliminated = set(), set()
	ignored = {'object', 'bus1', 'bus2', 'length'}
	for top in tree:
		if not top.get('object', '').startswith('line.') or not _reducible(top, referenced):
			continue
		if 'bus2' not in top or 'length' not in top:
			continue
		middle = dssConvert._splitBus(top['bus2'])[0]
		neighbors = buses[middle]
		if len(neighbors) != 2:
			continue
		bottom = neighbors[1] if neighbors[0] is top else neighbors[0]
		if bottom is top or not bottom.get('object', '').startswith('line.') or not _reducible(bottom, referenced):
			continue
		if bottom.get('bus1') != top['bus2'] or 'length' not in bottom or 'bus2' not in bottom:
			continue
		if dssConvert._splitBus(top.get('bus1', ''))[0] == dssConvert._splitBus(bottom['bus2'])[0]:
			continue
		if any(top.get(k) != bottom.get(k) for k in (top.keys() | bottom.keys()) - ignored):
			continue
		top['length'] = str(float(top['length']) + float(bottom['length']))
		top['bus2'] = bottom['bus2']
		removed.add(bottom['object'])
		eliminated.add(middle)
		referenced.update((top['object'], bottom['object']))
	return _reducedTree(tree, removed, eliminated)


def mergeContigLines(tree):
	"""Merge compatible series lines until no additional pairs can be joined."""
	tree = [row.copy() for row in tree]
	while True:
		reduced = _mergeContigLinesOnce(tree)
		if len(reduced) == len(tree):
			return reduced
		tree = reduced


def _secondaryLoads(rows, device, referenced):
	"""Only collapse a terminal serving loads exclusively, with no later edits or controls."""
	loads = [row for row in rows if row is not device]
	if not loads or not all(row.get('object', '').startswith('load.') and _reducible(row, referenced)
			and 'bus1' in row and 'bus' not in row
			for row in loads):
		return []
	return loads


def _setLoadPower(load, kw, kvar):
	# A later pf or kVA assignment overrides the new kW and kvar in DSS.
	for key in ('pf', 'kw', 'kvar', 'kva', 'xfkva', 'allocationfactor', 'kwh', 'kwhdays', 'cfactor'):
		load.pop(key, None)
	load.update(kw=str(kw), kvar=str(kvar))


def _applyLosses(groups, multiplier):
	"""Add real losses while preserving total kvar, including leading power factors."""
	loads = [load for group in groups for load in group]
	_nominalLoadPowers(loads, loads, resolve_all=True)
	for group in groups:
		kw = sum(load['kw'] for load in group)
		kvar = sum(load['kvar'] for load in group)
		_setLoadPower(group[0], kw * multiplier, kvar)


def rollUpTriplex(tree):
	"""Move loads across a single service line, allowing 0.81% for its real losses."""
	tree = [row.copy() for row in tree]
	buses, referenced = _reductionConnections(tree)
	removed, eliminated = set(), set()
	groups = []
	for line in tree:
		if not line.get('object', '').startswith('line.') or not _reducible(line, referenced):
			continue
		if 'bus1' not in line or 'bus2' not in line:
			continue
		parent, nodes = dssConvert._splitBus(line['bus1'])
		child, ends = dssConvert._splitBus(line['bus2'])
		if parent == child or nodes != ends:
			continue
		neighbors = [row for row in buses[parent] if row is not line]
		if not neighbors or any(row is not neighbors[0] for row in neighbors):
			continue
		transformer = neighbors[0]
		if not transformer.get('object', '').startswith('transformer.'):
			continue
		windings = dssConvert._busConnections(transformer.get('buses', ''))
		if not windings or dssConvert._splitBus(windings[0])[0] == parent:
			continue
		loads = _secondaryLoads(buses[child], line, referenced)
		if not loads:
			continue
		for load in loads:
			load['bus1'] = parent + dssConvert._splitBus(load['bus1'])[1]
			groups.append([load])
		removed.add(line['object'])
		eliminated.add(child)
	_applyLosses(groups, 1.0081)
	return _reducedTree(tree, removed, eliminated)


def rollUpLoadTransformer(tree, combine_loads=True):
	"""Refer secondary loads to their transformer primary, allowing 2.5% real losses."""
	tree = [row.copy() for row in tree]
	buses, referenced = _reductionConnections(tree)
	removed, eliminated = set(), set()
	groups = []
	for transformer in tree:
		if not transformer.get('object', '').startswith('transformer.') or not _reducible(transformer, referenced):
			continue
		windings = dssConvert._busConnections(transformer.get('buses', ''))
		kvs = dssConvert._busConnections(transformer.get('kvs', ''))
		if len(windings) < 2 or not kvs:
			continue
		primary, nodes = dssConvert._splitBus(windings[0])
		# Split-phase windings can share one service bus. Never detach a distinct tertiary.
		secondary = {dssConvert._splitBus(w)[0] for w in windings[1:]}
		if len(secondary) != 1 or primary in secondary:
			continue
		child = secondary.pop()
		loads = _secondaryLoads(buses[child], transformer, referenced)
		if not loads:
			continue
		conn = dssConvert._busConnections(transformer.get('conns', '[wye]'))[0]
		phases = transformer.get('phases', '3')
		# A single delta load spans two conductors. A closed delta uses all three phases.
		if conn in ('delta', 'd', 'll') and len(nodes.strip('.').split('.')) == 2:
			phases = '1'
		split_service = phases == '1' and len(windings) == 3
		if any(load.get('phases', '3') not in ((phases, '2') if split_service else (phases,)) for load in loads):
			# A balanced primary load would erase the secondary's phase imbalance.
			continue
		for load in loads:
			load.update(bus1=primary + nodes, kv=kvs[0], phases=phases, conn=conn)
		# A single representative cannot reproduce different load shapes or models.
		profiles = {(load.get('daily'), load.get('yearly'), load.get('duty'), load.get('growth'),
			load.get('model', '1'), load.get('status', 'variable'), load.get('zipv')) for load in loads}
		if combine_loads and len(profiles) == 1:
			groups.append(loads)
			if len(loads) > 1:
				loads[0]['numcust'] = str(sum(int(load.get('numcust', 1)) for load in loads))
			removed.update(load['object'] for load in loads[1:])
		else:
			groups.extend([load] for load in loads)
		removed.add(transformer['object'])
		eliminated.add(child)
	_applyLosses(groups, 1.025)
	return _reducedTree(tree, removed, eliminated)


def _tests():
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	import omf, tempfile
	fpath = ['ieee37.clean.dss','ieee123_solarRamp.clean.dss','iowa240.clean.dss','ieeeLVTestCase.clean.dss','ieee8500-unbal_no_fuses.clean.dss']
	cwd = os.getcwd()
	with tempfile.TemporaryDirectory() as tmp:
		os.chdir(tmp)
		try:
			for fname in fpath:
				ckt = omf.omfDir + '/solvers/opendss/' + fname
				print('!!!!!!!!!!!!!! ',ckt,' !!!!!!!!!!!!!!')
				tree = dssConvert.dssToTree(ckt)
				tree = reduceCircuit(tree)
				dssConvert.treeToDss(tree, fname + 'out.dss')
				runDSS(fname + 'out.dss')
		finally:
			os.chdir(cwd)

if __name__ == "__main__":
	_tests()
