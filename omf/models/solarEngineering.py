"""
The Solar Engineering model calculates the technical system impacts of solar on a feeder
including the amount of distributed power generated, regulator tap changes, capacitor
activation, current flows, and meter voltages. GridLAB-D is the default engine. A detailed
study can instead convert the GridLAB-D feeder and solve the same period and step in
OpenDSS (omf.solvers.opendss.gldTimeSeries). Comparison mode runs each feeder variant in
GridLAB-D in its own folder and compares performance, costs and payback against a
selectable baseline.
"""

import json, os, csv, shutil, datetime, math, gc, platform, statistics
from os.path import join as pJoin
from functools import reduce
import numpy as np
import networkx as nx
import matplotlib
from matplotlib import pyplot as plt
from matplotlib import animation
from matplotlib.animation import FuncAnimation
from pathlib import Path
from flask import has_request_context, session
from omf import web
from omf.solvers import weather
from omf.solvers.gridlabd import feeder
from omf.solvers import gridlabd
from omf.solvers.opendss import gldTimeSeries, phaseSnapshot
from omf.models import __neoMetaModel__, voltageDrop
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
# Feeder format this model needs; checked before each run and shown in the feeder map. Both engines read a GridLAB-D
# feeder: GridLAB-D (the default) runs it, and the optional OpenDSS engine (powerFlowEngine) converts it.
feederEngine = 'GridLAB-D'
# Comparison runs must keep successful feeders even when another feeder is incompatible.
checksFeedersIndividually = True
tooltip = "Inspect solar generation, regulator taps, capacitor switching and voltage maps or compare multiple feeder designs, costs and payback."
hidden = False

def _timestamps(data):
	"""Recorders and collectors use different GridLAB-D timestamp headers."""
	return data.get('# timestamp') or data.get('# property.. timestamp', [])


def _consumption(recorders, steps):
	"""Align signed real watts to substation samples, which can start one interval late."""
	swing = next((data for name, data in recorders.items()
		if name.startswith('SwingKids_') and name.endswith('.csv')), {})
	stamps = _timestamps(swing)[:steps]
	if not stamps:
		raise ValueError("No substation power samples were recorded.")
	totals = {key: [0] * len(stamps) for key in ('Power', 'DG', 'Losses')}
	for filename, data in recorders.items():
		if not filename.endswith('.csv'):
			continue
		if filename.startswith('SwingKids_'):
			key, watts = 'Power', gridlabd.swingPower(data)
		elif filename.startswith('Inverter_'):
			key = 'DG'
			watts = gridlabd.inverterWatts(data)
		elif filename.startswith('Windmill_'):
			key = 'DG'
			# GridLAB-D records current into the turbine. Negate Re(V * conj(I)) for generation.
			absorbed = vecSum(*(vecProd(data[f'voltage_{p}.{part}'], data[f'current_{p}.{part}'])
				for p in 'ABC' for part in ('real', 'imag')))
			watts = [-value for value in absorbed]
		elif filename in ('OverheadLosses.csv', 'UndergroundLosses.csv', 'TriplexLosses.csv', 'TransformerLosses.csv'):
			key = 'Losses'
			watts = vecSum(*(data[f'sum(power_losses_{p}.real)'] for p in 'ABC'))
		else:
			continue
		times = _timestamps(data)
		if times != stamps or len(watts) != len(stamps):
			readings = dict(zip(times, watts))
			try:
				watts = [readings[stamp] for stamp in stamps]
			except KeyError as exc:
				raise ValueError(f'{filename} is missing the reading for {exc.args[0]}.') from exc
		totals[key] = vecSum(totals[key], watts)
	totals['timeStamps'] = stamps
	return totals


def _swingPowerFactors(rows, recorders):
	"""Use terminal powers when the GridLAB-D swing meter omits incoming links."""
	links = [data for name, data in recorders.items() if name.startswith('SwingKids_') and name.endswith('.csv')]
	if not any('sum(power_out.real)' in data for data in links):
		factors = []
		for row in rows:
			apparent = stringToMag(row[3])
			factors.append(abs(float(row[2])) / apparent if apparent else None)
		return factors
	# Collectors may start a step later than the swing voltage recorder.
	readings = [dict(zip(_timestamps(data), map(complex, gridlabd.swingPower(data), gridlabd.swingPower(data, 'imag'))))
		for data in links]
	factors = []
	for stamp, *_ in rows:
		value = sum(link[stamp] for link in readings) if all(stamp in link for link in readings) else None
		factors.append(abs(value.real) / abs(value) if value else None)
	return factors


# Group recorders match an exact class. Preserve the original node and triplex file names.
_VOLTAGE_FILES = {
	phase.lower() + suffix + 'VoltDump.csv': (kind, phase)
	for kind, phases, suffix in (
		('node', 'ABC', ''), ('meter', 'ABC', 'm'), ('load', 'ABC', 'l'), ('pqload', 'ABC', 'p'),
		('triplex_node', '12', 'n'), ('triplex_meter', '12', 'm'), ('triplex_load', '12', 'l'))
	for phase in phases
}


def _attachMapRecorders(tree):
	"""Record each bus class present after the swing bus is converted to a meter."""
	kinds = {obj.get('object') for obj in tree.values()}
	def record(kind, prop, filename):
		tree[feeder.getMaxKey(tree) + 1] = {'object': 'group_recorder', 'group': f'"class={kind}"',
			'interval': 3600, 'property': prop, 'file': filename}
	for filename, (kind, phase) in _VOLTAGE_FILES.items():
		if kind in kinds:
			record(kind, 'voltage_' + phase, filename)
	for kind, prefix in (('overhead_line', 'OH'), ('underground_line', 'UG')):
		if kind in kinds:
			for phase in 'ABC':
				record(kind, 'current_out_' + phase, f'{prefix}_line_current_phase{phase}.csv')
				record(kind, 'current_in_' + phase, f'{prefix}_line_current_in_phase{phase}.csv')
			record(kind, 'continuous_rating', prefix + '_line_cont_rating.csv')
			record(kind, 'flow_direction', prefix + '_line_flow_direc.csv')


def _mapTimestamps(rawOut):
	"""Use the first available voltage recorder, excluding the extra stop-time sample."""
	stamps = []
	for name in _VOLTAGE_FILES:
		stamps = _timestamps(rawOut.get(name, {}))
		if stamps:
			break
	swing = _timestamps(rawOut.get('subVoltsA.csv', {}))
	if swing and stamps and stamps[-1] not in swing:
		return stamps[:-1]
	return stamps


def _lineColors(graph, rawOut, step):
	"""Compare the largest current magnitude with each line's continuous amp rating."""
	colors = []
	for _, _, line in graph.edges(data=True):
		prefix = {'overhead_line': 'OH', 'underground_line': 'UG'}.get(line.get('object'))
		color = 'lightgray'
		if prefix:
			name = line.get('name', '').strip("'\"")
			ratings = rawOut.get(f'{prefix}_line_cont_rating.csv', {})
			# Older CSV readers converted numeric column headers to floats.
			if name not in ratings and name.isdigit():
				name = float(name)
			rating = ratings.get(name, [])
			currents = [rawOut.get(f'{prefix}_line_current{end}_phase{p}.csv', {}).get(name, [])
				for end in ('', '_in') for p in 'ABC']
			amps = [stringToMag(values[step]) for values in currents if step < len(values)]
			if amps and step < len(rating) and float(rating[step]) > 0:
				color = 'red' if max(amps) >= float(rating[step]) else 'green'
		colors.append(color)
	return colors


def roundSig(x, sig=3):
	''' Round to a given number of sig figs. '''
	roundPosSig = lambda y,sig: round(y, sig-int(math.floor(math.log10(y)))-1)
	if x == 0: return 0
	elif x!=x: return 0 # This is handling float's NaN.
	elif x < 0: return -1*roundPosSig(-1*x, sig)
	else: return roundPosSig(x, sig)

def run(modelDir):
	"""Capture the requesting user before starting a worker without a Flask context."""
	with web.locked_open(pJoin(modelDir, 'allInputData.json')) as f:
		inputs = json.load(f)
	recipient = None
	if inputs.get('emailStatus') == 'on' and has_request_context():
		recipient = session.get('_user_id')
	return __neoMetaModel__._startBackground(modelDir, runForeground, recipient=recipient)


def runForeground(modelDir, test_mode=False, recipient=None):
	"""Publish the comparison through the shared model runner before optional notification."""
	heavyProcessing(modelDir, test_mode=test_mode)
	if recipient and '@' in recipient:
		status = "finished" if Path(modelDir, "allOutputData.json").is_file() else "failed"
		try:
			web._send_email(recipient, "OMF model status", f"Your model {Path(modelDir).name} {status}.")
		except Exception as error:
			print("Could not send solarEngineering status update:", error)



def baselineCopy(modelDir, metadata):
	"""Prepare a new comparison design without changing the original or overwriting an existing file."""
	root = Path(modelDir)
	slots = [int(k[10:]) for k in metadata if k.startswith('feederName') and k[10:].isdigit()]
	source = metadata.get('feederName1')
	if not source or source not in {p.stem for p in root.glob('*.omd') if p.is_file() and not p.is_symlink()}:
		raise ValueError('Select a baseline feeder before making a comparison copy.')
	with web.locked_open(root / (source + '.omd')) as f:
		circuit = json.load(f)
	number = max(slots) + 1
	for index in range(number, number + 1000):
		name = f'Design {index}'
		if not (root / name).exists() and not (root / (name + '.omd')).exists():
			return number, name, circuit
	raise ValueError('Could not find an unused comparison name.')


def _attachStudyRecorders(tree):
	"""Use the same recorder definitions and sign conventions in both modes."""
	feeder.removeNumberRefs({k: obj for k, obj in tree.items() if 'object' in obj})
	# Set up GLM with correct time and recorders:
	feeder.attachRecorders(tree, "Regulator", "object", "regulator")
	feeder.attachRecorders(tree, "Capacitor", "object", "capacitor")
	feeder.attachRecorders(tree, "Inverter", "object", "inverter")
	feeder.attachRecorders(tree, "Windmill", "object", "windturb_dg")
	feeder.attachRecorders(tree, "CollectorVoltage", None, None)
	feeder.attachRecorders(tree, "Climate", "object", "climate")
	feeder.attachRecorders(tree, "OverheadLosses", None, None)
	feeder.attachRecorders(tree, "UndergroundLosses", None, None)
	feeder.attachRecorders(tree, "TriplexLosses", None, None)
	feeder.attachRecorders(tree, "TransformerLosses", None, None)
	feeder.groupSwingKids(tree)


def work(modelDir, inputDict):
	"""Old gridlabMulti studies have no mode and retain their comparison reports. Studies saved without an engine run GridLAB-D."""
	mode = inputDict.get('mode', 'comparison' if inputDict.get('modelType') == 'gridlabMulti' else 'detail')
	useDss = phaseSnapshot.useOpenDss(inputDict)
	if mode == 'comparison':
		if useDss:
			raise ValueError('The OpenDSS engine runs Detailed feeder studies. Choose GridLAB-D to compare feeders.')
		return _compareFeeders(modelDir, inputDict)
	if mode != 'detail' or inputDict.get('simLengthUnits') not in ('minutes', 'hours'):
		raise ValueError('For a detailed study, select Minutes or Hours.')
	return _detail(modelDir, inputDict)


def _detail(modelDir, inputDict):
	''' Run the model in its directory. WARNING: GRIDLAB CAN TAKE HOURS TO COMPLETE. '''
	feeders = [x[:-4] for x in os.listdir(modelDir) if x.endswith('.omd')]
	feederName = inputDict.get('feederName1')
	if feederName not in feeders:
		if len(feeders) != 1:
			raise ValueError('Select a single input feeder for solar engineering.')
		inputDict['feederName1'] = feederName = feeders[0]
	inputDict["climateName"] = weather.zipCodeToClimateName(inputDict["zipCode"])
	shutil.copy(pJoin(__neoMetaModel__._omfDir, "data", "Climate", inputDict["climateName"] + ".tmy2"),
		pJoin(modelDir, "climate.tmy2"))
	with open(pJoin(modelDir, feederName + '.omd')) as f:
		feederJson = json.load(f)
	# Both engines take a GridLAB-D feeder. The OpenDSS engine converts it with omf.solvers.opendss.gldToDss.
	if feederFormat(feederJson) == 'OpenDSS':
		raise ValueError('Select a GridLAB-D feeder for solar engineering.')
	if phaseSnapshot.useOpenDss(inputDict):
		return _detailOpenDss(modelDir, inputDict, feederJson)
	tree = feederJson["tree"]
	_attachStudyRecorders(tree)
	for key in tree:
		if 'bustype' in tree[key].keys():
			if tree[key]['bustype'] == 'SWING':
				tree[key]['object'] = 'meter'
				swingN = tree[key]['name']
	_attachMapRecorders(tree)
	swingRecord = {'object':'recorder', 'property':'voltage_A,measured_real_power,measured_power','file':'subVoltsA.csv','parent':swingN, 'interval':60}
	tree[feeder.getMaxKey(tree) + 1] = swingRecord
	for key in tree:
		if 'omftype' in tree[key].keys() and tree[key]['argument']=='minimum_timestep=3600':
			tree[key]['argument'] = 'minimum_timestep=60'
	# If there is a varvolt object in the tree, add recorder to swingbus and node from voltage_measurements property
	# Find var_volt object
	downLineNode = 'None'
	for key in tree:
		if 'object' in tree[key].keys() and tree[key]['object']=='volt_var_control':
			downLineNode = tree[key]['voltage_measurements']
	if downLineNode != 'None':
		downNodeRecord = {'object':'recorder', 'property':'voltage_A','file':'firstDownlineVoltsA.csv','parent':downLineNode, 'interval':60}
		tree[feeder.getMaxKey(tree) + 1] = downNodeRecord
	feeder.adjustTime(tree=tree, simLength=float(inputDict["simLength"]),
		simLengthUnits=inputDict["simLengthUnits"], simStartDate=inputDict["simStartDate"])
	# The solver reads every CSV in the folder, including output from removed devices.
	previous = {entry.name: entry.stat().st_mtime_ns for entry in os.scandir(modelDir)
		if entry.name.endswith('.csv') and entry.is_file()}
	# RUN GRIDLABD IN FILESYSTEM (EXPENSIVE!)
	rawOut = gridlabd.runInFilesystem(tree, attachments=feederJson.get("attachments", {}),
		keepFiles=True, workDir=pJoin(modelDir))
	for name, modified in previous.items():
		if name in rawOut and os.stat(pJoin(modelDir, name)).st_mtime_ns == modified:
			del rawOut[name]
	if not _mapTimestamps(rawOut):
		raise RuntimeError("GridLAB-D returned no new voltage samples. Error log:\n" + rawOut.get('stderr', ''))
	outData = {}
	# Std Err and Std Out
	outData['stderr'] = rawOut['stderr']
	outData['stdout'] = rawOut['stdout']
	# The hourly map recorders can have fewer samples than the other recorders.
	level = inputDict.get('simLengthUnits','hours')
	# Climate
	for key in rawOut:
		if key.startswith('Climate_') and key.endswith('.csv'):
			outData['climate'] = {}
			outData['climate']['Rain Fall (in/h)'] = hdmAgg(rawOut[key].get('rainfall'), sum, level)
			outData['climate']['Wind Speed (m/s)'] = hdmAgg([mph * 0.44704 for mph in rawOut[key]['wind_speed']], avg, level)
			outData['climate']['Temperature (F)'] = hdmAgg(rawOut[key].get('temperature'), max, level)
			outData['climate']['Snow Depth (in)'] = hdmAgg(rawOut[key].get('snowdepth'), max, level)
			outData['climate']['Direct Normal (W/sf)'] = hdmAgg(rawOut[key].get('solar_direct'), sum, level)
			#outData['climate']['Global Horizontal (W/sf)'] = hdmAgg(rawOut[key].get('solar_global'), sum, level)	
			climateWbySFList= hdmAgg(rawOut[key].get('solar_global'), sum, level)
			#converting W/sf to W/sm
			climateWbySMList= [x*10.76392 for x in climateWbySFList]
			outData['climate']['Global Horizontal (W/sm)']=climateWbySMList			
	# Voltage Band
	if 'VoltageJiggle.csv' in rawOut:
		outData['allMeterVoltages'] = {'timeStamps': _timestamps(rawOut['VoltageJiggle.csv'])}
		outData['allMeterVoltages']['Min'] = hdmAgg([float(i / 2) for i in rawOut['VoltageJiggle.csv']['min(voltage_12.mag)']], min, level)
		outData['allMeterVoltages']['Mean'] = hdmAgg([float(i / 2) for i in rawOut['VoltageJiggle.csv']['mean(voltage_12.mag)']], avg, level)
		outData['allMeterVoltages']['StdDev'] = hdmAgg(gridlabd.meterVoltageStdDev(rawOut['VoltageJiggle.csv']), avg, level)
		outData['allMeterVoltages']['Max'] = hdmAgg([float(i / 2) for i in rawOut['VoltageJiggle.csv']['max(voltage_12.mag)']], max, level)
	outData['Consumption'] = _consumption(rawOut, int(inputDict['simLength']))
	for key in rawOut:
		if key.startswith('Regulator_') and key.endswith('.csv'):
			newkey = key.removesuffix('.csv')
			outData[newkey] ={}
			outData[newkey]['RegTapA'] = [0] * int(inputDict["simLength"])
			outData[newkey]['RegTapB'] = [0] * int(inputDict["simLength"])
			outData[newkey]['RegTapC'] = [0] * int(inputDict["simLength"])
			outData[newkey]['RegTapA'] = rawOut[key]['tap_A']
			outData[newkey]['RegTapB'] = rawOut[key]['tap_B']
			outData[newkey]['RegTapC'] = rawOut[key]['tap_C']
			outData[newkey]['RegPhases'] = rawOut[key]['phases'][0]
		elif key.startswith('Capacitor_') and key.endswith('.csv'):
			newkey = key.removesuffix('.csv')
			outData[newkey] ={}
			# The GridLAB-D CSV reader encodes OPEN as 1. The chart shows 1 when active (CLOSED).
			for phase in 'ABC':
				outData[newkey]['Cap1' + phase] = [1 - state for state in rawOut[key]['switch' + phase]]
			outData[newkey]['CapPhases'] = rawOut[key]['phases'][0]
	# The swing recorder follows the simulation step, including minute runs. Ignore
	# optional blank lines and comments, retaining the last recorded measurement.
	def rows(filename):
		if filename not in rawOut:
			raise RuntimeError(f"GridLAB-D did not update {filename}.")
		with open(pJoin(modelDir, filename), newline='') as f:
			return [row for row in csv.reader(f) if row and row[0].strip() and not row[0].startswith('#')]

	subData = rows('subVoltsA.csv')
	downData = rows('firstDownlineVoltsA.csv') if downLineNode != 'None' else []
	stamps = [row[0] for row in subData]
	outData['timeStamps'] = stamps
	outData['swingTimestamps'] = stamps
	outData['swingVoltage'] = [stringToMag(row[1]) for row in subData]
	outData['downlineNodeVolts'] = [stringToMag(row[1]) for row in downData]
	outData['powerFactors'] = _swingPowerFactors(subData, rawOut)
	# If there is a var volt system, find the min and max voltage for a band
	minVoltBand = []
	maxVoltBand = []
	if downLineNode != 'None':
		for key in tree:
			objKeys = tree[key].keys()
			if 'object' in objKeys:
				if tree[key]['object']=='volt_var_control':
					minVoltBand.append(float(tree[key]['minimum_voltages']))
					maxVoltBand.append(float(tree[key]['maximum_voltages']))
		outData['minVoltBand'] = minVoltBand
		outData['maxVoltBand'] = maxVoltBand
	# What percentage of our keys have lat lon data?
	latKeys = [tree[key]['latitude'] for key in tree if 'latitude' in tree[key]]
	latPerc = 1.0*len(latKeys)/len(tree)
	if latPerc < 0.25: doNeato = True
	else: doNeato = False
	# Generate the frames for the system voltage map time traveling chart.
	genTime, mapTimestamp = generateVoltChart(tree, rawOut, modelDir, neatoLayout=doNeato)
	outData['genTime'] = genTime
	outData['mapTimestamp'] = mapTimestamp
	# Aggregate up the timestamps:
	if level=='days':
		outData['timeStamps'] = aggSeries(stamps, stamps, lambda x:x[0][0:10], 'days')
	elif level=='months':
		outData['timeStamps'] = aggSeries(stamps, stamps, lambda x:x[0][0:7], 'months')
	return outData

def _detailOpenDss(modelDir, inputDict, feederJson):
	"""Solve the same period and step in OpenDSS and report the keys the GridLAB-D study does. See gldTimeSeries.run for what the
	conversion keeps and what it refuses."""
	tree = feederJson['tree']
	level = inputDict['simLengthUnits']
	try:
		start = datetime.datetime.strptime(inputDict['simStartDate'], '%Y-%m-%d %H:%M:%S')
	except ValueError:
		start = datetime.datetime.strptime(inputDict['simStartDate'], '%Y-%m-%d')
	controls = [ob for ob in tree.values() if ob.get('object') == 'volt_var_control']
	downLineNode = controls[0]['voltage_measurements'].strip('\'"') if controls else None
	result = gldTimeSeries.run(tree, feederJson.get('attachments', {}), modelDir, start, 60 if level == 'minutes' else 3600,
		int(inputDict['simLength']), probes=[downLineNode] if downLineNode else [])
	stamps = result['stamps']
	outData = {'powerFlowEngine': 'OpenDSS', 'openDssNotes': result['notes'], 'openDssControls': result['controls'],
		'stderr': '\n'.join(result['notes']),
		'stdout': (f'OpenDSS time series of the converted feeder: {len(stamps)} steps of {"1 minute" if level == "minutes" else "1 hour"} '
			f'from {stamps[0]}.\n{len(result["buses"])} GridLAB-D nodes, {len(result["meters"])} triplex meters, '
			f'{len(result["regulators"])} regulators and {len(result["capacitors"])} capacitors.\n')}
	if 'climate' in result:
		readings = result['climate']
		outData['climate'] = {'Rain Fall (in/h)': [w['rainfall'] for w in readings],
			'Wind Speed (m/s)': [w['wind'] * 0.44704 for w in readings],
			'Temperature (F)': [w['temperature'] for w in readings],
			'Snow Depth (in)': [w['snow'] for w in readings],
			'Direct Normal (W/sf)': [w['direct'] for w in readings],
			'Global Horizontal (W/sm)': [w['global'] * 10.76392 for w in readings]}
	if result['meters']:
		# GridLAB-D's collector takes the sample standard deviation of voltage_12 and gives NaN for one meter, which the report shows as 0.
		volts = result['meterVolts']
		outData['allMeterVoltages'] = {'timeStamps': stamps, 'Min': [min(v) for v in volts], 'Mean': [statistics.mean(v) for v in volts],
			'StdDev': [statistics.stdev(v) if len(v) > 1 else 0.0 for v in volts], 'Max': [max(v) for v in volts]}
	outData['Consumption'] = {'Power': [s.real for s in result['supply']], 'DG': result['dg'], 'Losses': result['losses'], 'timeStamps': stamps}
	for name, taps in result['regulators'].items():
		outData['Regulator_' + name] = {'RegTapA': taps['A'], 'RegTapB': taps['B'], 'RegTapC': taps['C'], 'RegPhases': taps['phases']}
	for name, states in result['capacitors'].items():
		outData['Capacitor_' + name] = {'Cap1A': states['A'], 'Cap1B': states['B'], 'Cap1C': states['C'], 'CapPhases': states['phases']}
	outData['timeStamps'] = outData['swingTimestamps'] = stamps
	outData['swingVoltage'] = next(iter(result['swingVolts'].values()), [])
	outData['downlineNodeVolts'] = result['nodeVolts'].get(downLineNode, [])
	outData['powerFactors'] = [abs(s.real) / abs(s) if s else None for s in result['supply']]
	if controls:
		outData['minVoltBand'] = [float(ob['minimum_voltages']) for ob in controls]
		outData['maxVoltBand'] = [float(ob['maximum_voltages']) for ob in controls]
	latKeys = [key for key in tree if 'latitude' in tree[key]]
	outData['genTime'], outData['mapTimestamp'] = generateVoltChart(tree, _openDssMapRecords(tree, result), modelDir,
		neatoLayout=len(latKeys) < 0.25 * len(tree))
	return outData


def _openDssMapRecords(tree, result):
	"""Arrange OpenDSS's hourly frames as the GridLAB-D map recorders would, for generateVoltChart."""
	frames = result['frames']
	stamps = [frame['stamp'] for frame in frames]
	records = {'subVoltsA.csv': {'# timestamp': stamps}}
	for filename, (kind, phase) in _VOLTAGE_FILES.items():
		index = 'ABC'.index(phase) if phase in 'ABC' else int(phase) - 1
		data = {name: [frame['volts'][name][index] for frame in frames] for name, found in result['classes'].items() if found == kind}
		if data:
			records[filename] = {'# timestamp': stamps, **data}
	ratings = voltageDrop._ratings(tree)
	lines = {name for name in (frames[0]['currents'] if frames else {})}
	for kind, prefix in (('overhead_line', 'OH'), ('underground_line', 'UG')):
		names = [ob.get('name', '').strip("'\"") for ob in tree.values() if ob.get('object') == kind]
		names = [name for name in names if name in lines]
		if not names:
			continue
		for i, phase in enumerate('ABC'):
			records[f'{prefix}_line_current_phase{phase}.csv'] = {name: [frame['currents'][name][1][i] for frame in frames] for name in names}
			records[f'{prefix}_line_current_in_phase{phase}.csv'] = {name: [frame['currents'][name][0][i] for frame in frames] for name in names}
		records[prefix + '_line_cont_rating.csv'] = {name: [ratings.get(name, 0)] * len(frames) for name in names}
	return records


def _mapVoltages(tree, rawOut):
	"""Average the recorded phase magnitudes on each node's own 120 V base."""
	readings = {}
	for filename in _VOLTAGE_FILES:
		for name, values in rawOut.get(filename, {}).items():
			if name not in ('# timestamp', '# property.. timestamp'):
				readings.setdefault(name, []).append(values)
	bases = voltageDrop._nominalVolts(tree, readings)
	for obj in tree.values():
		if obj.get('object') in ('triplex_node', 'triplex_meter', 'triplex_load') and not obj.get('nominal_voltage'):
			bases[obj.get('name', '').strip("'\"")] = 120
	frames = []
	for step in range(len(_mapTimestamps(rawOut))):
		frame = {}
		for name, phases in readings.items():
			magnitudes = [stringToMag(values[step]) for values in phases if step < len(values)]
			active = [v for v in magnitudes if v]
			if active and bases[name] and bases[name] > 0:
				frame[name] = avg(active) * 120 / bases[name]
		frames.append(frame)
	return frames


def generateVoltChart(tree, rawOut, modelDir, neatoLayout=True):
	''' Map the voltages on a feeder over time using a movie.'''
	# We need to timestamp frames with the system clock to make sure the browser caches them appropriately.
	genTime = str(datetime.datetime.now()).replace(':','.')
	# Make a graph object.
	fGraph = feeder.treeToNxGraph(tree)
	if neatoLayout:
		# HACK: work on a new graph without attributes because graphViz tries to read attrs.
		cleanG = nx.Graph(fGraph.edges())
		cleanG.add_nodes_from(fGraph)
		# was formerly : positions = nx.graphviz_layout(cleanG, prog='neato') but this threw an error
		# positions = nx.nx_agraph.graphviz_layout(cleanG, prog='neato')
		positions = nx.kamada_kawai_layout(cleanG)
		positions = {k:(1000 * positions[k][0],1000 * positions[k][1]) for k in positions} # get out of array notation
	else:
		rawPositions = {n:fGraph.nodes[n].get('pos',(0,0)) for n in fGraph}
		#HACK: the import code reverses the y coords.
		def yFlip(pair):
			try: return (pair[0], -1.0*pair[1])
			except: return (0,0)
		positions = {k:yFlip(rawPositions[k]) for k in rawPositions}
	stamps = _mapTimestamps(rawOut)
	nodeVolts = _mapVoltages(tree, rawOut)
	# Draw animation.
	voltChart = plt.figure(figsize=(15,15))
	plt.axes(frameon = 0)
	plt.axis('off')
	#set axes step equal
	voltChart.gca().set_aspect('equal')
	custom_cm = matplotlib.colors.LinearSegmentedColormap.from_list('custColMap',[(0.0,'blue'),(0.25,'darkgray'),(0.75,'darkgray'),(1.0,'yellow')])
	custom_cm.set_under(color='black')
	edgeIm = nx.draw_networkx_edges(fGraph, positions, edge_color=_lineColors(fGraph, rawOut, 0))
	nodeIm = nx.draw_networkx_nodes(fGraph,
		pos = positions,
		node_color = [nodeVolts[0].get(n.strip("'\""), 0) for n in fGraph.nodes()],
		linewidths = 0,
		node_size = 30,
		cmap = custom_cm)
	plt.sci(nodeIm)
	plt.clim(110,130)
	plt.colorbar()
	plt.title(stamps[0])
	plt.tight_layout()
	def update(step):
		nodeColors = np.array([nodeVolts[step].get(n.strip("'\""), 0) for n in fGraph.nodes()])
		if fGraph.number_of_edges():
			edgeIm.set_color(_lineColors(fGraph, rawOut, step))
		plt.title(stamps[step])
		nodeIm.set_array(nodeColors)
		return nodeColors,
	mapTimestamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
	anim = FuncAnimation(voltChart, update, frames=len(stamps), interval=200, blit=False)
	try:
		import imageio_ffmpeg
		matplotlib.rcParams['animation.ffmpeg_path'] = imageio_ffmpeg.get_ffmpeg_exe()
	except ImportError:
		pass
	ffmpegwriter = animation.FFMpegWriter(codec='h264', extra_args=['-pix_fmt', 'yuv420p'])
	anim.save(pJoin(modelDir,'voltageChart_'+ mapTimestamp +'.mp4'), writer=ffmpegwriter)
	# Reclaim memory by closing, deleting and garbage collecting the last chart.
	voltChart.clf()
	plt.close()
	del voltChart
	gc.collect()
	return genTime, mapTimestamp

def _compareFeeders(modelDir, inputDict):
	"""Run each active feeder in isolation and report only this run's results."""
	modelPath = Path(modelDir)
	available = {p.name[:-4] for p in modelPath.glob('*.omd') if p.is_file() and not p.is_symlink()}
	if not available or available.intersection({'', '.', '..'}):
		raise ValueError("Expected named .omd feeder files in the model folder.")
	# The first study is the default cost baseline. Preserve configured order across reruns.
	feederNames = []
	keys = [key for key in inputDict if key.startswith('feederName') and key[10:].isdigit()]
	for key in sorted(keys, key=lambda item: int(item[10:])):
		name = inputDict.pop(key)
		if name in available:
			feederNames.append(name)
			available.remove(name)
	feederNames.extend(sorted(available))
	output = {'failures': {}, 'numOfFeeders': 0}
	for i, name in enumerate(feederNames, 1):
		inputDict[f'feederName{i}'] = output[f'feederName{i}'] = name
	inputDict["climateName"] = weather.zipCodeToClimateName(inputDict["zipCode"])
	for feederName in feederNames:
		folder = modelPath / feederName
		prepared = False
		try:
			# Never clear unrelated folders or include their saved results in this comparison.
			if folder.exists():
				if folder.is_symlink() or not (folder / "feeder.omd").is_file():
					raise FileExistsError(f"Cannot overwrite existing path {feederName}")
				shutil.rmtree(folder)
			folder.mkdir()
			shutil.copy(modelPath / (feederName + ".omd"), folder / "feeder.omd")
			prepared = True
			shutil.copy(Path(__neoMetaModel__._omfDir, "data", "Climate", inputDict["climateName"] + ".tmy2"),
				folder / "climate.tmy2")
			startTime = datetime.datetime.now()
			with open(pJoin(modelDir, feederName, "feeder.omd")) as f:
				feederJson = json.load(f)
			if not isinstance(feederJson, dict) or not isinstance(feederJson.get('tree'), dict):
				raise ValueError('Expected an OMD file with a feeder tree.')
			engine = feederFormat(feederJson)
			if engine is not None and engine != feederEngine:
				raise ValueError(f'This feeder uses {engine}. Import it in {feederEngine} format for this comparison.')
			tree = feederJson["tree"]
			_attachStudyRecorders(tree)
			meterCount = sum(obj.get('object') == 'triplex_meter' for obj in tree.values())
			feeder.adjustTime(tree=tree, simLength=float(inputDict["simLength"]),
				simLengthUnits=inputDict["simLengthUnits"], simStartDate=inputDict["simStartDate"])
			# RUN GRIDLABD IN FILESYSTEM (EXPENSIVE!)
			rawOut = gridlabd.runInFilesystem(tree, attachments=feederJson.get("attachments", {}),
				keepFiles=True, workDir=pJoin(modelDir, feederName))
			stderr = rawOut.get('stderr', '')
			if any(marker in stderr for marker in ('ERROR', 'FATAL', 'Traceback')):
				raise RuntimeError(stderr)
			cleanOut = {'stderr': stderr, 'stdout': rawOut.get('stdout', '')}
			# Collectors can start one interval later than climate and inverter recorders.
			stamps = alignRecorders(rawOut)
			cleanOut['timeStamps'] = stamps
			level = inputDict.get('simLengthUnits', 'hours')
			# Tariffs use real watts at the recorder interval, including the hourly peaks of a Days run.
			power = _consumption(rawOut, len(stamps))
			cleanOut['billing'] = {'watts': power['Power'], 'stamps': stamps, 'hours': 1/60 if level == 'minutes' else 1}
			# Climate
			for key in rawOut:
				if key.startswith('Climate_') and key.endswith('.csv'):
					cleanOut['climate'] = {}
					cleanOut['climate']['Rain Fall (in/h)'] = hdmAgg(rawOut[key].get('rainfall'), avg, level, stamps)
					cleanOut['climate']['Wind Speed (m/s)'] = hdmAgg([mph * 0.44704 for mph in rawOut[key]['wind_speed']], avg, level, stamps)
					cleanOut['climate']['Temperature (F)'] = hdmAgg(rawOut[key].get('temperature'), max, level, stamps)
					cleanOut['climate']['Snow Depth (in)'] = hdmAgg(rawOut[key].get('snowdepth'), max, level, stamps)
					cleanOut['climate']['Direct Insolation (W/ft^2)'] = hdmAgg(rawOut[key].get('solar_direct'), avg, level, stamps)
			# A feeder can have power readings without a triplex voltage collector.
			voltage = cleanOut['allMeterVoltages'] = {'triplexMeterCount': meterCount}
			if 'VoltageJiggle.csv' in rawOut:
				voltage['Min'] = hdmAgg([(i / 2) for i in rawOut['VoltageJiggle.csv']['min(voltage_12.mag)']], min, level, stamps)
				voltage['Mean'] = hdmAgg([(i / 2) for i in rawOut['VoltageJiggle.csv']['mean(voltage_12.mag)']], avg, level, stamps)
				voltage['StdDev'] = hdmAgg(gridlabd.meterVoltageStdDev(rawOut['VoltageJiggle.csv']), avg, level, stamps)
				voltage['Max'] = hdmAgg([(i / 2) for i in rawOut['VoltageJiggle.csv']['max(voltage_12.mag)']], max, level, stamps)
				# Both the mean and the standard deviation are already on the 120 V base.
				voltage['stdDevPos'] = [x + y for x, y in zip(voltage['Mean'], voltage['StdDev'])]
				voltage['stdDevNeg'] = [x - y for x, y in zip(voltage['Mean'], voltage['StdDev'])]
			consumption = cleanOut['Consumption'] = {
				key: hdmAgg(power[key], avg, level, stamps) for key in ('Power', 'DG', 'Losses')}
			if level in ('days', 'months'):
				consumption['sampleHours'] = hdmAgg(stamps, len, level, stamps)
			# Aggregate up the timestamps:
			if level=='days':
				cleanOut['timeStamps'] = aggSeries(stamps, stamps, lambda x:x[0][0:10], 'days')
			elif level=='months':
				cleanOut['timeStamps'] = aggSeries(stamps, stamps, lambda x:x[0][0:7], 'months')
			# Write the output.
			with open(pJoin(modelDir, feederName, "allOutputData.json"),"w") as outFile:
				json.dump(cleanOut, outFile, indent=4)
			# Update the runTime in the input file.
			endTime = datetime.datetime.now()
			inputDict["runTime"] = str(datetime.timedelta(seconds=int((endTime - startTime).total_seconds())))
			with open(pJoin(modelDir, feederName, "allInputData.json"),"w") as inFile:
				json.dump(inputDict, inFile, indent=4)
			output['feeder_' + feederName] = {key: cleanOut[key] for key in
				('Consumption', 'billing', 'allMeterVoltages', 'stderr', 'stdout')}
			# FBS and Newton-Raphson collectors may start one interval apart.
			output['feeder_' + feederName]['chartStart'] = cleanOut['timeStamps'][0]
			output['numOfFeeders'] += 1
			output['timeStamps'] = cleanOut['timeStamps']
			if cleanOut.get('climate'):
				output['climate'] = cleanOut['climate']
				output['climateStart'] = cleanOut['timeStamps'][0]
		except Exception:
			error = traceback.format_exc()
			output['failures']['feeder_' + feederName] = {'stderr': error}
			if prepared:
				(folder / 'stderr.txt').write_text(error)
	if not output['numOfFeeders']:
		errors = "\n".join(f"{key[7:]}: {report['stderr']}" for key, report in output['failures'].items())
		raise RuntimeError("No feeders completed.\n" + errors)
	output.setdefault('climate', {})
	return output


def alignRecorders(raw):
	"""Align model series to the instants at which the swing collectors measured power."""
	def stampKey(data):
		return '# timestamp' if '# timestamp' in data else '# property.. timestamp'
	swing = next((data for name, data in raw.items() if name.startswith('SwingKids_') and name.endswith('.csv')), {})
	stamps = swing.get(stampKey(swing), [])
	if not stamps:
		raise ValueError('No substation power samples were recorded. Try a longer simulation.')
	for name, data in raw.items():
		if not name.endswith('.csv') or not (name.startswith(('Climate_', 'Inverter_', 'Windmill_', 'SwingKids_')) or name.endswith('Losses.csv') or name == 'VoltageJiggle.csv'):
			continue
		times = data[stampKey(data)]
		if times != stamps:
			index = {stamp: i for i, stamp in enumerate(times)}
			if any(stamp not in index for stamp in stamps):
				raise ValueError(f'{name} is missing samples recorded at the substation.')
			positions = [index[stamp] for stamp in stamps]
			raw[name] = {key: [values[i] for i in positions] for key, values in data.items()}
	return stamps


def avg(inList):
	''' Average a list. Really wish this was built-in. '''
	return sum(inList)/len(inList)

def hdmAgg(series, func, level, stamps=None):
	''' Simple hour/day/month aggregation for Gridlab. '''
	if level in ['days','months']:
		return aggSeries(stamps, series, func, level)
	else:
		return series

def aggSeries(timeStamps, timeSeries, func, level):
	''' Aggregate a list + timeStamps up to the required time level. '''
	# Different substring depending on what level we aggregate to:
	if level=='months': endPos = 7
	elif level=='days': endPos = 10
	combo = list(zip(timeStamps, timeSeries))
	# Group by level:
	groupedCombo = _groupBy(combo, lambda x1,x2: x1[0][0:endPos]==x2[0][0:endPos])
	# Get rid of the timestamps:
	groupedRaw = [[pair[1] for pair in group] for group in groupedCombo]
	return list(map(func, groupedRaw))

def _pyth(x,y):
	''' Compute the third side of a triangle--BUT KEEP SIGNS THE SAME FOR DG. '''
	sign = lambda z:(-1 if z<0 else 1)
	fullSign = sign(sign(x)*x*x + sign(y)*y*y)
	return fullSign*math.sqrt(x*x + y*y)

def vecPyth(vx,vy):
	''' Pythagorean theorem for pairwise elements from two vectors. '''
	rows = zip(vx,vy)
	return [_pyth(*x) for x in rows]

def vecSum(*args):
	''' Add n vectors. '''
	return list(map(sum,zip(*args)))

def _prod(inList):
	''' Product of all values in a list. '''
	return reduce(lambda x,y:x*y, inList, 1)

def vecProd(*args):
	''' Multiply n vectors. '''
	return list(map(_prod, zip(*args)))

def threePhasePowFac(ra,rb,rc,ia,ib,ic):
	''' Get power factor for a row of threephase volts and amps. Gridlab-specific. '''
	pfRow = lambda row:math.cos(math.atan((row[0]+row[1]+row[2])/(row[3]+row[4]+row[5])))
	rows = zip(ra,rb,rc,ia,ib,ic)
	return list(map(pfRow, rows))

def roundSeries(ser):
	''' Round everything in a vector to 4 sig figs. '''
	return [roundSig(x,4) for x in ser]

def _groupBy(inL, func):
	''' Take a list and func, and group items in place comparing with func. Make sure the func is an equivalence relation, or your brain will hurt. '''
	if inL == []: return inL
	if len(inL) == 1: return [inL]
	newL = [[inL[0]]]
	for item in inL[1:]:
		if func(item, newL[-1][0]):
			newL[-1].append(item)
		else:
			newL.append([item])
	return newL

def stringToMag(s):
	"""GridLAB-D returns real numbers, rectangular phasors or magnitude-angle pairs."""
	value = str(s).strip()
	if value.endswith(('d', 'r')):
		return abs(complex(value[:-1] + 'j').real)
	return abs(complex(value.replace('i', 'j')))


def newComparison(modelDir):
	"""Preserve the original gridlabMulti example for scripts and the legacy creation route."""
	inputs = dict(simStartDate='2012-04-01', simLengthUnits='hours', zipCode='64735',
		feederName1='Simple Market System', feederName2='Simple Market System Indy Solar',
		modelType=modelName, mode='comparison', simLength='24', runTime='')
	if Path(modelDir).exists() or not __neoMetaModel__.new(modelDir, inputs):
		return False
	for key in ('feederName1', 'feederName2'):
		name = inputs[key] + '.omd'
		shutil.copyfile(Path(__neoMetaModel__._omfDir, 'static', 'publicFeeders', name), Path(modelDir, name))
	return True


def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultInputs = {
		"mode": "detail",
		"powerFlowEngine": "GridLAB-D",
		"simStartDate": "2012-04-02",
		"simLengthUnits": "hours",
		"feederName1": "Olin Barre GH EOL Solar AVolts CapReg",
		"modelType": modelName,
		"zipCode": "59001",
		"simLength": "24"
	}
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs)
	try:
		shutil.copyfile(pJoin(__neoMetaModel__._omfDir, "static", "publicFeeders", defaultInputs["feederName1"]+'.omd'), pJoin(modelDir, defaultInputs["feederName1"]+'.omd'))
	except:
		return False
	return creationCode

def _testComparison():
	"""Check the original comparison example against each feeder's raw GridLAB-D collector."""
	from tempfile import TemporaryDirectory
	with TemporaryDirectory() as tmp:
		study = Path(tmp, 'comparison')
		assert newComparison(study)
		runForeground(study, test_mode=True)
		out = json.loads((study / 'allOutputData.json').read_text())
		assert not out['failures'], out['failures']
		assert out['numOfFeeders'] == 2
		for i in (1, 2):
			name = out['feederName' + str(i)]
			case = out['feeder_' + name]
			raw = gridlabd.anaDataTree(str(study / name), lambda key: key.startswith('SwingKids_'))
			stamps = next(iter(raw.values()))['# property.. timestamp']
			assert case['billing']['stamps'] == stamps
			assert case['chartStart'] == stamps[0]
			assert case['billing']['watts'] == vecSum(*(gridlabd.swingPower(series) for series in raw.values()))
		assert 'Cost Benefit Analysis' in renderTemplate(str(study))


@neoMetaModel_test_setup
def _tests():
	"""Check both the two-feeder comparison and the detailed engineering report."""
	_testComparison()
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
	__neoMetaModel__.renderAndShow(modelLoc)
	# Run the model.
	__neoMetaModel__.runForeground(modelLoc)
	# Show the output.
	__neoMetaModel__.renderAndShow(modelLoc)

if __name__ == '__main__':
	_tests()
