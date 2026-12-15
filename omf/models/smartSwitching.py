"""
The smartSwitching model takes in a feeder system and the line location for a new
recloser to be added, then compares the expected outage costs and SAIDI/SAIFI/MAIFI
metrics of the system without the recloser to the system with the recloser. It is
possible to randomly generate fault data, or to use pre-existing fault data for the
model. smartSwitching uses GridLAB-D reliability or OpenDSS fault snapshots and bases the
outage cost calculation on customer cost, restoration cost, and hardware cost.
"""
import json, os, tempfile, shutil, csv, math, base64, re
from os.path import join as pJoin
import pandas as pd
import numpy as np
import scipy.stats as stats
import plotly as py
import plotly.graph_objs as go
from plotly.subplots import make_subplots
import networkx as nx
import matplotlib
from matplotlib import pyplot as plt

# dateutil imports
from dateutil import parser
from dateutil.relativedelta import *

# OMF imports
import omf
from omf.solvers import geo
from omf.solvers.gridlabd import feeder
from omf.solvers.opendss import reliability as dssReliability
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
tooltip = 'smartSwitching gives the expected reliability improvement from adding reclosers to a circuit.'
modelName, template = __neoMetaModel__.metadata(__file__)
# Simulation engine whose feeder format this model needs; checked before each run and shown in the feeder map.
feederEngine = 'GridLAB-D'
hidden = False

# Failure and restoration distributions, named as GridLAB-D eventgen names them.
_DISTRIBUTIONS = ('UNIFORM', 'NORMAL', 'LOGNORMAL', 'PARETO', 'EXPONENTIAL', 'WEIBULL', 'GAMMA', 'TRIANGLE')
# Bernoulli and Beta draw values between 0 and 1. As failure times in seconds they start a fault
# every second: OpenDSS stops at 100,000 events, and GridLAB-D runs away. As restoration times
# every outage lasts one second. Saved studies that chose them run with the default
# distribution and parameters of the same input instead.
_RETIRED_DISTRIBUTIONS = {'BERNOULLI': 'Bernoulli', 'BETA': 'Beta'}
_DEFAULT_DISTRIBUTIONS = {
	'failureDistribution': {'failureDistribution': 'EXPONENTIAL', 'failureDistParam1': '3.858e-7', 'failureDistParam2': '0.0'},
	'restorationDistribution': {'restorationDistribution': 'PARETO', 'restorationDistParam1': '1.0', 'restorationDistParam2': '1.0002778'},
}

def _annualEvents(report):
	"""Read completed faults starting in the study year across GridLAB-D's 365-day report blocks."""
	customers = studyStart = header = None
	events = []
	with open(report, newline='') as source:
		for row in csv.reader(source):
			if not row:
				continue
			first = row[0].strip()
			if first.startswith('Number of customers ='):
				customers = float(first.split('=', 1)[1])
			elif first.startswith('Events for year starting at ') and studyStart is None:
				studyStart = pd.Timestamp(first.removeprefix('Events for year starting at '))
			elif first == 'Annual Event #':
				header = row
			elif header is not None and first.isdigit():
				events.append(row)
	if customers is None or studyStart is None or header is None:
		raise ValueError('GridLAB-D reliability report is missing the customer count, study date or event header.')
	frame = pd.DataFrame(events, columns=header).rename(columns={
		'Metric Interval Event #': 'Task', 'Starting DateTime (YYYY-MM-DD hh:mm:ss)': 'Start',
		'Ending DateTime (YYYY-MM-DD hh:mm:ss)': 'Finish'})
	return customers, _studyYear(frame, studyStart)


def _studyYear(events, studyStart):
	"""Select by start time without silently dropping outages with missing dates."""
	starts = pd.to_datetime(events['Start'])
	if starts.isna().any():
		raise ValueError('Each outage needs a valid start time.')
	return events.loc[(starts >= studyStart) & (starts < studyStart + pd.DateOffset(years=1))]


def _meteringTree(tree):
	"""Measure delta loads on their supply conductors without changing the load.

	GridLAB-D 4.0 can leave a child meter's customer_interrupted flag set after
	the voltages of a two-wire delta load have recovered. A child inherits
	the parent's delta connection even if the meter lists only conductors.
	Put synthetic delta meters on separate, unloaded sensing branches instead.
	"""
	simulation = tree.copy()
	names = {obj.get('name') for obj in tree.values()}
	loads = {obj.get('name') for obj in tree.values() if obj.get('object') == 'load' and 'parent' not in obj}
	for key, meter in tree.items():
		parent = meter.get('parent')
		if (meter.get('object') != 'meter' or meter.get('groupid') != 'METERTEST' or parent not in loads
				or meter.get('name') != f'{parent}_meter' or 'D' not in meter.get('phases', '')):
			continue
		phases = ''.join(p for p in 'ABC' if p in meter['phases'])
		if len(phases) != 2:
			continue
		simulation[key] = dict(meter, phases=phases)
		del simulation[key]['parent']
		probe = f'omf_meter_probe_{key}'
		while probe in names:
			probe += '_'
		feeder.insert(simulation, {'object': 'switch', 'phases': phases, 'operating_mode': 'INDIVIDUAL',
			'name': probe, 'from': parent, 'to': meter['name']})
	return simulation


def pullOutValuesSmart(tree, workDir, sustainedOutageThreshold, lineNameForRecloser):
	'helper function which pulls out reliability metric data (SAIDI/SAIFI).'
	attachments = []
	# Run Gridlab.
	if not workDir:
		workDir = tempfile.mkdtemp()
		print('@@@@@@', workDir)
	# Both scenarios write the same report. Never read the previous scenario after a failed solve.
	report = pJoin(workDir, 'Metrics_Output.csv')
	if os.path.isfile(report):
		os.remove(report)
	gridlabOut = omf.solvers.gridlabd.runInFilesystem(_meteringTree(tree), attachments=attachments, workDir=workDir)
	errors = gridlabOut.get('stderr', '')
	if any(marker in errors for marker in ('ERROR', 'FATAL', 'Traceback')) or not os.path.isfile(report):
		raise RuntimeError('GridLAB-D did not produce a valid reliability report. ' + errors)

	numberOfCustomers, mc = _annualEvents(report)

	# find SAIDI/SAIFI/MAIFI measures by calculating manually based on a given sustained outage threshold
	SAIDI_returned, SAIFI_returned, MAIFI_returned = manualOutageStatsSmart(numberOfCustomers, mc, sustainedOutageThreshold, lineNameForRecloser)

	return numberOfCustomers, SAIFI_returned, SAIDI_returned, MAIFI_returned, mc

def _nonnegative(value, name):
	value = float(value)
	if not math.isfinite(value) or value < 0:
		raise ValueError(f'{name} must be finite and nonnegative.')
	return value


def _events(mc, exclude_line=None):
	"""Keep the same faults for reliability, cost and timeline comparisons."""
	if mc.empty:
		return pd.DataFrame(columns=['Start', 'Finish', 'Number customers affected', 'seconds'])
	if exclude_line is not None:
		mc = mc.loc[mc['Object Name'].astype(str) != str(exclude_line)]
	seconds = (pd.to_datetime(mc['Finish']) - pd.to_datetime(mc['Start'])).dt.total_seconds()
	if seconds.isna().any() or (seconds < 0).any():
		raise ValueError('Each outage needs a valid start and a finish at or after its start.')
	return mc.assign(seconds=seconds)


def _outageStats(numberOfCustomers, mc, threshold, exclude_line=None):
	"""Return SAIDI in hours, SAIFI and MAIFI. Equality counts as momentary."""
	customers = float(numberOfCustomers)
	if not math.isfinite(customers) or customers <= 0:
		raise ValueError('GridLAB-D must report a positive customer count.')
	threshold = _nonnegative(threshold, 'Sustained outage threshold')
	events = _events(mc, exclude_line)
	if events.empty:
		return 0.0, 0.0, 0.0
	affected = pd.to_numeric(events['Number customers affected'])
	if not np.isfinite(affected).all() or (affected < 0).any() or (affected % 1 != 0).any():
		raise ValueError('Affected customer counts must be nonnegative integers.')
	sustained = events.seconds > threshold
	hours = (events.seconds[sustained] * affected[sustained]).sum() / 3600
	return float(hours / customers), float(affected[sustained].sum() / customers), float(affected[~sustained].sum() / customers)


def manualOutageStatsSmart(numberOfCustomers, mc_orig, sustainedOutageThreshold, lineNameForRecloser):
	return _outageStats(numberOfCustomers, mc_orig, sustainedOutageThreshold, lineNameForRecloser)


def setupSystemSmart(seed, pathToGlm, workDir):
	'helper function to set-up reliability module on a glm given its path'
	tree = feeder.parse(pathToGlm)
	#add fault object to tree
	nodeLabs='Name'
	edgeLabs=None

	def safeInt(x):
		try: return int(x)
		except: return 0

	biggestKey = max([safeInt(x) for x in tree.keys()])
	smallestKey = min(tree, key=lambda k: str(tree.get(k)))
	currentKey = smallestKey
	while tree.get(str(currentKey)) != None:
		currentKey += 1
	tree[str(currentKey)] = {'omftype': '#set', 'argument': 'randomseed=' + str(seed)}
	
	return tree, workDir, biggestKey

def _studyClock(tree, start, stop):
	"""Use the same uniform time scale as the offset-free CSV and reliability report."""
	# DST transitions otherwise move manual faults by an hour, and a generated
	# fault replayed at its reported time can have a different duration.
	clock = next((obj for obj in tree.values() if 'clock' in obj), None)
	if clock is None:
		clock = {'clock': 'clock'}
		tree[min(map(int, tree)) - 1] = clock
	clock.update(timezone='UTC0', starttime=f"'{start}'", stoptime=f"'{stop}'")


def protectionSmart(tree, index, biggestKey, CLOCK_START, CLOCK_END):
	'create dictionary of protective devices'
	
	tree2 = tree.copy()

	#add meters to the tree
	index = index + 4
	for key in tree2:
		if tree2[key].get('object','') in ['load']:
			if 'parent' not in tree2[key]:
				tree[str(biggestKey*10 + index)] = {'object':'meter','groupid':'METERTEST','phases':tree2[key]['phases'],'name':tree2[key]['name'] + '_meter' ,'nominal_voltage':tree2[key]['nominal_voltage'],'parent':tree2[key]['name']}
				index += 1

	# HACK: set groupid for all meters so outage stats are collected.
	noMeters = True
	for key in tree:
		if tree[key].get('object','') in ['meter', 'triplex_meter']:
			tree[key]['groupid'] = 'METERTEST'
			noMeters = False
	if noMeters:
		raise Exception('No meters detected on the circuit. Please add at least one meter to allow for collection of outage statistics.')
	_studyClock(tree, CLOCK_START, CLOCK_END)
	
	# dictionary to hold info on lines present in glm
	edge_bools = dict.fromkeys(['underground_line','overhead_line','triplex_line','transformer','regulator', 'fuse', 'switch'], False)
	# Map to speed up name lookups.
	nameToIndex = {tree[key].get('name',''):key for key in tree.keys()}
	# Get rid of schedules and climate and check for all edge types:
	for key in list(tree.keys()):
		obtype = tree[key].get('object','')
		if obtype == 'underground_line':
			edge_bools['underground_line'] = True
		elif obtype == 'overhead_line':
			edge_bools['overhead_line'] = True
		elif obtype == 'triplex_line':
			edge_bools['triplex_line'] = True
		elif obtype == 'transformer':
			edge_bools['transformer'] = True
		elif obtype == 'regulator':
			edge_bools['regulator'] = True
		elif obtype == 'fuse':
			edge_bools['fuse'] = True
		elif obtype == 'switch':
			edge_bools['switch'] = True
		if tree[key].get('argument','') == '"schedules.glm"' or tree[key].get('tmyfile','') != '':
			del tree[key]
	
	# create volt and current line dumps for debugging purposes
	tree[str(biggestKey*10 + index + 1)] = {'object':'voltdump','filename':'voltDump.csv'}
	tree[str(biggestKey*10 + index + 2)] = {'object':'currdump','filename':'currDump.csv'}
	
	# Line rating dumps
	tree[feeder.getMaxKey(tree) + 1] = {
		'module': 'tape'
	}
	for key in edge_bools.keys():
		if edge_bools[key]:
			tree[feeder.getMaxKey(tree) + 1] = {
				'object':'group_recorder', 
				'group':'"class='+key+'"',
				'property':'continuous_rating',
				'file':key+'_cont_rating.csv'
			}

	#Record initial status readout of each fuse/recloser/switch/sectionalizer before running
	# Reminder: fuse objects have 'phase_X_status' instead of 'phase_X_state'
	protDevices = dict.fromkeys(['fuse', 'recloser', 'switch', 'sectionalizer'], False)
	#dictionary of protective device initial states for each phase
	protDevInitStatus = {}
	#dictionary of protective devices final states for each phase after running Gridlab-D
	protDevFinalStatus = {}
	#dictionary of protective device types to help the testing and debugging process
	protDevTypes = {}
	protDevOpModes = {}
	for key in tree:
		obj = tree[key]
		obType = obj.get('object')
		if obType in protDevices.keys():
			obName = obj.get('name', '')
			protDevTypes[obName] = obType
			if obType != 'fuse':
				protDevOpModes[obName] = obj.get('operating_mode', 'INDIVIDUAL')
			protDevices[obType] = True
			protDevInitStatus[obName] = {}
			protDevFinalStatus[obName] = {}
			for phase in ['A', 'B', 'C']:
				if obType != 'fuse':
					phaseState = obj.get('phase_' + phase + '_state','CLOSED')
				else:
					phaseState = obj.get('phase_' + phase + '_status','GOOD')
				if phase in obj.get('phases', ''):
					protDevInitStatus[obName][phase] = phaseState

	#Create a recorder for protective device states
	for key in protDevices.keys():
		if protDevices[key]:
			for phase in ['A', 'B', 'C']:
				if key != 'fuse':
					tree[feeder.getMaxKey(tree) + 1] = {
						'object':'group_recorder', 
						'group':'"class='+key+'"',
						'property':'phase_' + phase + '_state',
						'file':key + '_phase_' + phase + '_state.csv'
					}
				else:
					tree[feeder.getMaxKey(tree) + 1] = {
						'object':'group_recorder', 
						'group':'"class='+key+'"',
						'property':'phase_' + phase + '_status',
						'file':key + '_phase_' + phase + '_state.csv'
					}

	# Record initial status readout of each fuse/recloser/switch/sectionalizer before running
	# Reminder: fuse objects have 'phase_X_status' instead of 'phase_X_state'
	protDevices = dict.fromkeys(['fuse', 'recloser', 'switch', 'sectionalizer'], False)
	#dictionary of protective device initial states for each phase
	protDevInitStatus = {}
	#dictionary of protective devices final states for each phase after running Gridlab-D
	protDevFinalStatus = {}
	#dictionary of protective device types to help the testing and debugging process
	protDevTypes = {}
	protDevOpModes = {}
	for key in tree:
		obj = tree[key]
		obType = obj.get('object')
		if obType in protDevices.keys():
			obName = obj.get('name', '')
			protDevTypes[obName] = obType
			if obType != 'fuse':
				protDevOpModes[obName] = obj.get('operating_mode', 'INDIVIDUAL')
	
			protDevices[obType] = True
			protDevInitStatus[obName] = {}
			protDevFinalStatus[obName] = {}
			for phase in ['A', 'B', 'C']:
				if obType != 'fuse':
					phaseState = obj.get('phase_' + phase + '_state','CLOSED')
				else:
					phaseState = obj.get('phase_' + phase + '_status','GOOD')
				if phase in obj.get('phases', ''):
					protDevInitStatus[obName][phase] = phaseState
	
	#Create a recorder for protective device states
	for key in protDevices.keys():
		if protDevices[key]:
			for phase in ['A', 'B', 'C']:
				if key != 'fuse':
					tree[feeder.getMaxKey(tree) + 1] = {
									'object':'group_recorder', 
									'group':'"class='+key+'"',
									'property':'phase_' + phase + '_state',
									'file':key + '_phase_' + phase + '_state.csv'
								}
				else:
					tree[feeder.getMaxKey(tree) + 1] = {
									'object':'group_recorder', 
									'group':'"class='+key+'"',
									'property':'phase_' + phase + '_status',
									'file':key + '_phase_' + phase + '_state.csv'
								}
	return tree

def pullOutValuesOutage(tree, workDir, sustainedOutageThreshold):
	# In CSV mode setupSystemOutage has already excluded the replaced line.
	return pullOutValuesSmart(tree, workDir, sustainedOutageThreshold, None)


def manualOutageStatsOutage(numberOfCustomers, mc_orig, sustainedOutageThreshold):
	return _outageStats(numberOfCustomers, mc_orig, sustainedOutageThreshold)


def manualOutageObject(pathToOmd, pathToCsv, workDir):
	'helper function which takes in a feeder system and set of manual outages, and returns a set of GridLab-D manual outage objects'
	from omf.models.outageCost import _closestLine

	with open(pathToOmd) as inFile:
		tree = json.load(inFile)['tree']
	outages = pd.read_csv(pathToCsv, dtype=str, keep_default_na=False)
	if not {'Start', 'Finish'} <= set(outages.columns):
		raise ValueError('Supply Start and Finish for each outage.')
	if 'Location' not in outages:
		# Explicit names also work for feeders with no geographic coordinates.
		names = {item['name'] for item in tree.values() if 'name' in item
			and item.get('object') in ('underground_line', 'overhead_line', 'triplex_line')}
		if 'Object Name' not in outages or not outages['Object Name'].isin(names).all():
			raise ValueError('Supply Location coordinates or an exact feeder line in Object Name for each event.')
		return outages[['Start', 'Finish', 'Object Name']].copy()
	outageMap = geo.omdGeoJson(pathToOmd, conversion=False)
	points = {feature['properties']['name']: tuple(feature['geometry']['coordinates'])
		for feature in outageMap['features'] if feature['geometry']['type'] == 'Point'}
	segments = []
	with open(pJoin(workDir, 'lines.csv'), 'w', newline='') as lines:
		writer = csv.writer(lines)
		writer.writerow(['line_name', 'coords1', 'coords2'])
		for line in tree.values():
			if line.get('object') not in ('underground_line', 'overhead_line', 'triplex_line'):
				continue
			start, end = points[line['from']], points[line['to']]
			segments.append((line['name'], start, end))
			writer.writerow([line['name'], ' '.join(map(str, start)), ' '.join(map(str, end))])

	def lineAt(location):
		try:
			lon, lat = map(float, re.split(r'[,\s]+', str(location).strip(' ()[]')))
		except ValueError as exc:
			raise ValueError(f'Expected longitude and latitude for outage location {location!r}.') from exc
		best = _closestLine((lon, lat), segments)
		if best is not None and best[2] <= 1e-9:
			return best[0]
		raise ValueError(f'Outage location {location!r} does not match a feeder line.')

	events = outages[['Start', 'Finish']].copy()
	events['Object Name'] = outages['Location'].map(lineAt)
	events.to_csv(pJoin(workDir, 'gridlabd.csv'), index=False)
	return events

def _addManualEvents(tree, biggestKey, index, mc, exclude_line, faultType):
	"""Number the included events consecutively so the first matches fault_check."""
	included = mc.loc[mc['Object Name'].astype(str) != str(exclude_line), ['Object Name', 'Start', 'Finish']]
	for number, (line, start, finish) in enumerate(included.itertuples(index=False, name=None), 1):
		tree[str(biggestKey * 10 + index)] = {
			'object': 'eventgen', 'name': f'ManualEventGen_{number}', 'parent': 'RelMetrics',
			'fault_type': faultType, 'manual_outages': f'"{line}, {start}, {finish}"'}
		index += 1
	return index


def setupSystemOutage(pathToGlm, pathToCsv, workDir, lineNameForRecloser, simTime, faultType):
	'helper function to set-up reliability module on a glm given its path'
	tree = feeder.parse(pathToGlm)
	pathToOmd = pathToGlm[:-4] + '.omd'
	mc = manualOutageObject(pathToOmd, pathToCsv, workDir)
	
	#add fault object to tree
	nodeLabs='Name'
	edgeLabs=None

	def safeInt(x):
		try: return int(x)
		except: return 0
	biggestKey = max([safeInt(x) for x in tree.keys()])
	smallestKey = min(tree, key=lambda k: str(tree.get(k)))
	currentKey = smallestKey
	while tree.get(str(currentKey)) != None:
		currentKey += 1
	seed = np.random.randint(1,1000)
	tree[str(currentKey)] = {'omftype': '#set', 'argument': 'randomseed=' + str(seed)}

	# Add Reliability module
	tree[str(biggestKey*10)] = {'module':'reliability','maximum_event_length':'18000','report_event_log':'true'}
	
	# Only starts in this study year should create faults. GridLAB-D logs
	# completed events, so run past the final restoration even after a long outage.
	CLOCK_START = simTime
	studyStart = pd.Timestamp(simTime)
	anniversary = studyStart + pd.DateOffset(years=1)
	mc = _events(_studyYear(mc, studyStart), lineNameForRecloser)
	if mc.empty:
		raise ValueError('The outage file needs at least one event in the study year outside the replaced line.')
	lastFinish = pd.to_datetime(mc['Finish']).max()
	CLOCK_END = str(max(anniversary + pd.Timedelta(weeks=1), lastFinish + pd.Timedelta(seconds=1)))
	index = 1
	if faultType is not None:
		index = _addManualEvents(tree, biggestKey, index, mc, lineNameForRecloser, faultType)

		# Add fault_check object
		tree[str(biggestKey*10 + index + 1)] = {'object':'fault_check','name':'test_fault','check_mode':'ONCHANGE', 'eventgen_object':'ManualEventGen_1', 'output_filename':'Fault_check_out.txt', 'strictly_radial': 'true'}
		# Add reliabilty metrics object
		tree[str(biggestKey*10 + index + 2)] = {'object':'metrics', 'name':'RelMetrics', 'report_file':'Metrics_Output.csv', 'module_metrics_object':'PwrMetrics', 'metrics_of_interest':'"SAIFI,SAIDI,CAIDI,ASAI,MAIFI"', 'customer_group':'"groupid=METERTEST"', 'metric_interval':'0 s', 'report_interval':'1 yr'}
		# Add power_metrics object
		tree[str(biggestKey*10 + index + 3)] = {'object':'power_metrics','name':'PwrMetrics','base_time_value':'1 h'}
		tree2 = tree.copy()

		#add meters to the tree
		index = 7 + index
		for key in tree2:
			if tree2[key].get('object','') in ['load']:
				if 'parent' not in tree2[key]:
					tree[str(biggestKey*10 + index)] = {'object':'meter','groupid':'METERTEST','phases':tree2[key]['phases'],'name':tree2[key]['name'] + '_meter' ,'nominal_voltage':tree2[key]['nominal_voltage'],'parent':tree2[key]['name']}
					index = index + 1

		# HACK: set groupid for all meters so outage stats are collected.
		noMeters = True
		for key in tree:
			if tree[key].get('object','') in ['meter', 'triplex_meter']:
				tree[key]['groupid'] = 'METERTEST'
				noMeters = False
		if noMeters:
			raise Exception('No meters detected on the circuit. Please add at least one meter to allow for collection of outage statistics.')
	_studyClock(tree, CLOCK_START, CLOCK_END)
	
	# dictionary to hold info on lines present in glm
	edge_bools = dict.fromkeys(['underground_line','overhead_line','triplex_line','transformer','regulator', 'fuse', 'switch'], False)
	# Map to speed up name lookups.
	nameToIndex = {tree[key].get('name',''):key for key in tree.keys()}
	# Get rid of schedules and climate and check for all edge types:
	for key in list(tree.keys()):
		obtype = tree[key].get('object','')
		if obtype == 'underground_line':
			edge_bools['underground_line'] = True
		elif obtype == 'overhead_line':
			edge_bools['overhead_line'] = True
		elif obtype == 'triplex_line':
			edge_bools['triplex_line'] = True
		elif obtype == 'transformer':
			edge_bools['transformer'] = True
		elif obtype == 'regulator':
			edge_bools['regulator'] = True
		elif obtype == 'fuse':
			edge_bools['fuse'] = True
		elif obtype == 'switch':
			edge_bools['switch'] = True
		if tree[key].get('argument','') == '"schedules.glm"' or tree[key].get('tmyfile','') != '':
			del tree[key]
	
	# create volt and current line dumps for debugging purposes
	tree[str(biggestKey*10 + index + 1)] = {'object':'voltdump','filename':'voltDump.csv'}
	tree[str(biggestKey*10 + index + 2)] = {'object':'currdump','filename':'currDump.csv'}
	
	# Line rating dumps
	tree[feeder.getMaxKey(tree) + 1] = {
		'module': 'tape'
	}
	for key in edge_bools.keys():
		if edge_bools[key]:
			tree[feeder.getMaxKey(tree) + 1] = {
				'object':'group_recorder', 
				'group':'"class='+key+'"',
				'property':'continuous_rating',
				'file':key+'_cont_rating.csv'
			}

	#Record initial status readout of each fuse/recloser/switch/sectionalizer before running
	# Reminder: fuse objects have 'phase_X_status' instead of 'phase_X_state'
	protDevices = dict.fromkeys(['fuse', 'recloser', 'switch', 'sectionalizer'], False)
	#dictionary of protective device initial states for each phase
	protDevInitStatus = {}
	#dictionary of protective devices final states for each phase after running Gridlab-D
	protDevFinalStatus = {}
	#dictionary of protective device types to help the testing and debugging process
	protDevTypes = {}
	protDevOpModes = {}
	for key in tree:
		obj = tree[key]
		obType = obj.get('object')
		if obType in protDevices.keys():
			obName = obj.get('name', '')
			protDevTypes[obName] = obType
			if obType != 'fuse':
				protDevOpModes[obName] = obj.get('operating_mode', 'INDIVIDUAL')
			protDevices[obType] = True
			protDevInitStatus[obName] = {}
			protDevFinalStatus[obName] = {}
			for phase in ['A', 'B', 'C']:
				if obType != 'fuse':
					phaseState = obj.get('phase_' + phase + '_state','CLOSED')
				else:
					phaseState = obj.get('phase_' + phase + '_status','GOOD')
				if phase in obj.get('phases', ''):
					protDevInitStatus[obName][phase] = phaseState

	#Create a recorder for protective device states
	for key in protDevices.keys():
		if protDevices[key]:
			for phase in ['A', 'B', 'C']:
				if key != 'fuse':
					tree[feeder.getMaxKey(tree) + 1] = {
						'object':'group_recorder', 
						'group':'"class='+key+'"',
						'property':'phase_' + phase + '_state',
						'file':key + '_phase_' + phase + '_state.csv'
					}
				else:
					tree[feeder.getMaxKey(tree) + 1] = {
						'object':'group_recorder', 
						'group':'"class='+key+'"',
						'property':'phase_' + phase + '_status',
						'file':key + '_phase_' + phase + '_state.csv'
					}

	
	return tree, workDir, biggestKey, index

def protectionOutage(tree):
	'create dictionary of protective devices'
	# Record initial status readout of each fuse/recloser/switch/sectionalizer before running
	# Reminder: fuse objects have 'phase_X_status' instead of 'phase_X_state'
	protDevices = dict.fromkeys(['fuse', 'recloser', 'switch', 'sectionalizer'], False)
	#dictionary of protective device initial states for each phase
	protDevInitStatus = {}
	#dictionary of protective devices final states for each phase after running Gridlab-D
	protDevFinalStatus = {}
	#dictionary of protective device types to help the testing and debugging process
	protDevTypes = {}
	protDevOpModes = {}
	for key in tree:
		obj = tree[key]
		obType = obj.get('object')
		if obType in protDevices.keys():
			obName = obj.get('name', '')
			protDevTypes[obName] = obType
			if obType != 'fuse':
				protDevOpModes[obName] = obj.get('operating_mode', 'INDIVIDUAL')
	
			protDevices[obType] = True
			protDevInitStatus[obName] = {}
			protDevFinalStatus[obName] = {}
			for phase in ['A', 'B', 'C']:
				if obType != 'fuse':
					phaseState = obj.get('phase_' + phase + '_state','CLOSED')
				else:
					phaseState = obj.get('phase_' + phase + '_status','GOOD')
				if phase in obj.get('phases', ''):
					protDevInitStatus[obName][phase] = phaseState
	
	#Create a recorder for protective device states
	for key in protDevices.keys():
		if protDevices[key]:
			for phase in ['A', 'B', 'C']:
				if key != 'fuse':
					tree[feeder.getMaxKey(tree) + 1] = {
									'object':'group_recorder', 
									'group':'"class='+key+'"',
									'property':'phase_' + phase + '_state',
									'file':key + '_phase_' + phase + '_state.csv'
								}
				else:
					tree[feeder.getMaxKey(tree) + 1] = {
									'object':'group_recorder', 
									'group':'"class='+key+'"',
									'property':'phase_' + phase + '_status',
									'file':key + '_phase_' + phase + '_state.csv'
								}
	return tree

def _randomEvents(lines, start, failure, restoration, maximum):
	"""Draw a renewal sequence per line with the same laws as the input plots."""
	limit = _nonnegative(maximum, 'Maximum fault length')
	if limit < 1:
		raise ValueError('Maximum fault length must be at least one second.')
	if not lines:
		raise ValueError('The feeder contains no lines of the selected class.')
	rng = np.random.default_rng()
	year = (start + pd.DateOffset(years=1) - start).total_seconds()
	events = []
	for line in lines:
		seconds = 0
		while seconds < year:
			wait = failure.rvs(random_state=rng)
			if not math.isfinite(wait):
				raise ValueError('Check the failure distribution parameters.')
			seconds += max(1, round(wait))
			if seconds >= year:
				break
			when = start + pd.Timedelta(seconds=seconds)
			seconds += min(limit, max(1, round(restoration.rvs(random_state=rng))))
			events.append((line, when, start + pd.Timedelta(seconds=seconds)))
			if len(events) > 100000:
				raise ValueError('Over 100,000 events in one year. Increase the time between failures.')
	return pd.DataFrame(events, columns=['Object Name', 'Start', 'Finish']).sort_values('Start')


def _dssAnalysis(pathToOmd, pathToCsv, workDir, generateRandomFaults, lineFaultType, candidate,
		failureDistribution, failure_1, failure_2, restorationDistribution, rest_1, rest_2,
		maxOutageLength, simTime, faultType, threshold):
	"""Use identical independent events for the unmodified feeder and the candidate."""
	from omf.models import voltageDrop

	with open(pathToOmd) as source:
		tree = voltageDrop._gridlabNames(json.load(source)['tree'])
	if not re.fullmatch(r'TLG|OC3|(?:SLG|OC|OC1)-[ABCX]|(?:LL|DLG|OC2)-(?:AB|BC|AC|CA|X)', faultType or ''):
		raise ValueError('Choose a supported OpenDSS reliability fault, e.g. TLG, SLG-A, DLG-AB, LL-BC or OC-A.')
	location = next((key for key, obj in tree.items() if obj.get('name') == candidate
		and obj.get('object') in ('overhead_line', 'underground_line', 'triplex_line')), None)
	if location is None:
		raise ValueError(f'Recloser Location must name a feeder line. No line named {candidate!r} was found.')
	start = pd.Timestamp(simTime)
	if generateRandomFaults == 'True':
		lines = [obj['name'] for obj in tree.values() if obj.get('object') == lineFaultType]
		if lineFaultType not in ('overhead_line', 'underground_line'):
			raise ValueError('Use GridLAB-D for faults on triplex lines.')
		events = _randomEvents(lines, start, _distribution(failureDistribution, failure_1, failure_2),
			_distribution(restorationDistribution, rest_1, rest_2), maxOutageLength)
	else:
		events = manualOutageObject(pathToOmd, pathToCsv, workDir)
	events = _studyYear(events, start)
	events = events.loc[events['Object Name'] != candidate].copy()
	for field in ('Start', 'Finish'):
		events[field] = pd.to_datetime(events[field], errors='raise')
	if events.empty and generateRandomFaults != 'True':
		raise ValueError('The outage file needs at least one event in the study year outside the replaced line.')
	_events(events)  # Validate durations before applying any fuse replacement delays.
	customers, before = dssReliability.replay(tree, events, faultType)
	line = tree[location]
	tree[location] = {'object': 'recloser', 'name': candidate + '_addedRecloser',
		'from': line['from'], 'to': line['to'], 'phases': line['phases']}
	_, after = dssReliability.replay(tree, events, faultType)
	sustained, momentary = {}, {}
	for label, history in (('noRecl', before), ('recl', after)):
		history.to_csv(pJoin(workDir, f'{label}_events.csv'), index=False)
		sustained[label+'-SAIDI'], sustained[label+'-SAIFI'], momentary[label+'-MAIFI'] = _outageStats(
			customers, history, threshold)
	return customers, before, after, tree, sustained, momentary


def recloserAnalysis(pathToGlm, pathToCsv, workDir, generateRandomFaults, lineFaultType, lineNameForRecloser, failureDistribution, failure_1, failure_2, restorationDistribution, rest_1, rest_2, maxOutageLength, simTime, faultType, sustainedOutageThreshold):
	'function that returns a .csv of the random faults generated and the SAIDI/SAIFI values for a given glm, line for recloser, and distribution data'
	
	def checkRecloserLine(tree):
		if not lineNameForRecloser or not any(
			obj.get('name') == lineNameForRecloser and obj.get('object') in ('overhead_line', 'underground_line', 'triplex_line')
			for obj in tree.values()
		):
			raise ValueError(f'Recloser Location must name a feeder line. No line named {lineNameForRecloser!r} was found.')

	seed = np.random.randint(1,1000)

	if generateRandomFaults == 'True':
	
		tree1, workDir, biggestKey = setupSystemSmart(seed, pathToGlm, workDir)
		checkRecloserLine(tree1)

		# GridLAB-D caps eventgen durations at the reliability module's limit.
		# Keep the module at least as permissive as the selected fault length.
		limit = math.ceil(_nonnegative(maxOutageLength, 'Maximum fault length'))
		reliability = {'module': 'reliability', 'maximum_event_length': str(max(18000, limit)), 'report_event_log': 'true'}
		tree1[str(biggestKey*10)] = reliability.copy()
		index = 1
		# The report contains only completed events. Allow the last study-year
		# fault to finish, even when the selected limit is longer than a week.
		CLOCK_START = simTime
		CLOCK_END = str(parser.parse(simTime) + relativedelta(years=1, seconds=max(7 * 86400, limit)))
		if faultType != None:
			# Add eventgen object (the fault)
			tree1[str(biggestKey*10 + index)] = {'object':'eventgen','name':'RandEvent','parent':'RelMetrics', 'target_group':'class=' + lineFaultType,'fault_type':faultType, 'failure_dist':failureDistribution, 'restoration_dist':restorationDistribution, 'failure_dist_param_1':failure_1, 'failure_dist_param_2':failure_2, 'restoration_dist_param_1':rest_1, 'restoration_dist_param_2':rest_2, 'max_outage_length':f'{maxOutageLength} s'}
			# Add fault_check object
			tree1[str(biggestKey*10 + index + 1)] = {'object':'fault_check','name':'test_fault','check_mode':'ONCHANGE', 'eventgen_object':'RandEvent', 'output_filename':'Fault_check_out.txt', 'strictly_radial': 'true'}
			# Add reliabilty metrics object
			tree1[str(biggestKey*10 + index + 2)] = {'object':'metrics', 'name':'RelMetrics', 'report_file':'Metrics_Output.csv', 'module_metrics_object':'PwrMetrics', 'metrics_of_interest':'"SAIFI,SAIDI,CAIDI,ASAI,MAIFI"', 'customer_group':'"groupid=METERTEST"', 'metric_interval':'0 s', 'report_interval':'1 yr'}
			# Add power_metrics object
			tree1[str(biggestKey*10 + index + 3)] = {'object':'power_metrics','name':'PwrMetrics','base_time_value':'1 h'}

		tree1 = protectionSmart(tree1, index, biggestKey, CLOCK_START, CLOCK_END)

		numberOfCustomers, noReclSAIFI, noReclSAIDI, noReclMAIFI, mc1 = pullOutValuesSmart(tree1, workDir, sustainedOutageThreshold, lineNameForRecloser)

		tree, workDir, biggestKey = setupSystemSmart(seed, pathToGlm, workDir)

		index = 1

		tree2 = tree.copy()
		#add a recloser
		for key in tree2:
			if tree2[key].get('name', '') == lineNameForRecloser:
				tree[str(biggestKey*10 + index)] = {'object':'recloser','phases':tree[key]['phases'],'name':tree[key]['name'] + '_addedRecloser' , 'from':tree[key]['from'], 'to':tree[key]['to'], 'retry_time': '1 s', 'max_number_of_tries': '3'}
				del tree[key]
				index = index + 1

		tree[str(biggestKey*10)] = reliability.copy()
		replay_start = index
		has_replay = False
		if faultType is not None:
			index = _addManualEvents(tree, biggestKey, index, mc1, lineNameForRecloser, faultType)
			has_replay = index > replay_start

			# Add fault_check object
			tree[str(biggestKey*10 + index + 1)] = {'object':'fault_check','name':'test_fault','check_mode':'ONCHANGE', 'eventgen_object':'ManualEventGen_1', 'output_filename':'Fault_check_out.txt', 'strictly_radial': 'true'}
			# Add reliabilty metrics object
			tree[str(biggestKey*10 + index + 2)] = {'object':'metrics', 'name':'RelMetrics', 'report_file':'Metrics_Output.csv', 'module_metrics_object':'PwrMetrics', 'metrics_of_interest':'"SAIFI,SAIDI,CAIDI,ASAI,MAIFI"', 'customer_group':'"groupid=METERTEST"', 'metric_interval':'0 s', 'report_interval':'1 yr'}
			# Add power_metrics object
			tree[str(biggestKey*10 + index + 3)] = {'object':'power_metrics','name':'PwrMetrics','base_time_value':'1 h'}

		tree = protectionSmart(tree, index, biggestKey, CLOCK_START, CLOCK_END)

		# HACK: add a recloser to the first tree and graph to avoid extra data from manual outages
		tree2 = tree1.copy()
		#add a recloser
		for key in tree2:
			if tree2[key].get('name', '') == lineNameForRecloser:
				tree1[str(biggestKey*10 + 999)] = {'object':'recloser','phases':tree1[key]['phases'],'name':tree1[key]['name'] + '_addedRecloser' , 'from':tree1[key]['from'], 'to':tree1[key]['to'], 'retry_time': '1 s', 'max_number_of_tries': '3'}
				del tree1[key]

		if has_replay:
			numberOfCustomers, reclSAIFI, reclSAIDI, reclMAIFI, mc2 = pullOutValuesSmart(tree, workDir, sustainedOutageThreshold, lineNameForRecloser)
		else:
			# No faults remain to replay. A second simulation would reference a missing eventgen.
			reclSAIFI = reclSAIDI = reclMAIFI = 0.0
			mc2 = mc1.iloc[:0]

	else:
		tree, workDir, biggestKey, index = setupSystemOutage(pathToGlm, pathToCsv, workDir, lineNameForRecloser, simTime, faultType)
		checkRecloserLine(tree)

		# Reuse the same seed, event order and clock in both solves. A new
		# seed would select different phases for random-phase faults like SLG-X.
		baseline = protectionOutage(tree.copy())
		numberOfCustomers, noReclSAIFI, noReclSAIDI, noReclMAIFI, mc1 = pullOutValuesOutage(baseline, workDir, sustainedOutageThreshold)

		#add a recloser
		for key in list(tree.keys()):
			if tree[key].get('name', '') == lineNameForRecloser:
				tree[str(biggestKey*10 + index)] = {'object':'recloser','phases':tree[key]['phases'],'name':tree[key]['name'] + '_addedRecloser' , 'from':tree[key]['from'], 'to':tree[key]['to'], 'retry_time': '1 s', 'max_number_of_tries': '3'}
				del tree[key]
				index = index + 1
	
		tree = protectionOutage(tree)
	
		numberOfCustomers, reclSAIFI, reclSAIDI, reclMAIFI, mc2 = pullOutValuesOutage(tree, workDir, sustainedOutageThreshold)

		# The map needs the actual recloser and meters, without a node for each event.
		tree1 = {key: obj for key, obj in tree.items()
			if obj.get('object') not in ('eventgen', 'fault_check', 'metrics', 'power_metrics')}

	return numberOfCustomers, mc1, mc2, tree1, {
		'noRecl-SAIDI':noReclSAIDI,
		'noRecl-SAIFI':noReclSAIFI,
		'recl-SAIDI':reclSAIDI,
		'recl-SAIFI':reclSAIFI
		
	}, {
		'noRecl-MAIFI':noReclMAIFI,
		'recl-MAIFI':reclMAIFI
	}

def _outageCosts(events, customer_hours, rate, load_kw, labor_per_second, hardware_per_event):
	"""Price sustained lost sales and the restoration of all included events."""
	sales = None if load_kw is None else customer_hours * load_kw * rate
	if customer_hours == 0 or rate == 0:
		sales = 0.0
	labor = float(events.seconds.sum()) * labor_per_second
	hardware = len(events) * hardware_per_event
	total = None if sales is None else sales + labor + hardware
	return sales, labor, hardware, total


def _costTable(before, after):
	def dollars(amount):
		return 'N/A' if amount is None else f'${amount:,.2f}'

	rows = ['Lost kWh Sales', 'Restoration Labor Cost', 'Restoration Hardware Cost', 'Outage Cost']
	table = '<table><thead><tr><th></th><th>No-Recloser</th><th>Recloser</th></tr></thead><tbody>'
	for label, left, right in zip(rows, before, after):
		table += f'<tr><td><b>{label}</b></td><td>{dollars(left)}</td><td>{dollars(right)}</td></tr>'
	table += '</tbody></table>'
	if None in before or None in after:
		table += '<p>Enter average customer load in kW to estimate lost sales and total outage cost.</p>'
	return table


def valueOfAdditionalRecloser(pathToGlm, pathToCsv, workDir, generateRandomFaults, lineFaultType, lineNameForRecloser, failureDistribution, failure_1, failure_2, restorationDistribution, rest_1, rest_2, maxOutageLength, kwh_cost, restoration_cost, average_hardware_cost, simTime, faultType, sustainedOutageThreshold, average_load_kw=None, engine='GridLAB-D'):
	'analyzes the value of adding an additional recloser to a feeder system'
	
	from omf.models.outageCost import _timeline

	rate = _nonnegative(kwh_cost, 'Energy price')
	labor = _nonnegative(restoration_cost, 'Restoration cost')
	hardware = _nonnegative(average_hardware_cost, 'Average hardware cost')
	load_kw = None if average_load_kw in (None, '') else _nonnegative(average_load_kw, 'Average customer load')
	sustainedOutageThreshold = _nonnegative(sustainedOutageThreshold, 'Sustained outage threshold')
	# Check both laws before GridLAB-D can generate events from them.
	dataFail = distributiongraph(failureDistribution, failure_1, failure_2, 'Failure Distribution')
	dataRest = distributiongraph(restorationDistribution, rest_1, rest_2, 'Restoration Distribution')

	analysis = _dssAnalysis if engine == 'OpenDSS' else recloserAnalysis
	numberOfCustomers, mc1, mc2, tree1, test1, test2 = analysis(pathToGlm, pathToCsv, workDir, generateRandomFaults, lineFaultType, lineNameForRecloser, failureDistribution, failure_1, failure_2, restorationDistribution, rest_1, rest_2, maxOutageLength, simTime, faultType, sustainedOutageThreshold)

	# check to see if work directory is specified
	if not workDir:
		workDir = tempfile.mkdtemp()
		print('@@@@@@', workDir)

	exclude_line = lineNameForRecloser if generateRandomFaults == 'True' else None
	before = _events(mc1, exclude_line)
	after = _events(mc2, exclude_line)
	costStatsHtml = _costTable(
		_outageCosts(before, test1['noRecl-SAIDI'] * numberOfCustomers, rate, load_kw, labor, hardware),
		_outageCosts(after, test1['recl-SAIDI'] * numberOfCustomers, rate, load_kw, labor, hardware))
	with open(pJoin(workDir, 'costStatsCalc.html'), 'w') as costFile:
		costFile.write(costStatsHtml)

	# bar chart to show change in SAIDI/SAIFI values
	row1 = sorted(test1)
	col1 = [value for (key, value) in sorted(test1.items())]
	dataSaidi = go.Bar(x = row1, y = col1, name = 'SAIDI SAIFI Recloser Analysis')

	# bar chart to show change in MAIFI values
	row2 = sorted(test2)
	col2 = [value for (key, value) in sorted(test2.items())]
	dataMaifi = go.Bar(x = row2, y = col2, name = 'MAIFI Recloser Analysis')

	fig1 = make_subplots(rows=1, cols=2)

	fig1.add_trace(dataSaidi, row=1, col=1)
	fig1.add_trace(dataMaifi, row=1, col=2)
	fig1.layout.update(showlegend=False)
	
	fig3 = _timeline(after)

	# graph distribution data
	fig2 = make_subplots(rows=1, cols=2, subplot_titles=('Failure Distribution', 'Restoration Distribution'))
	
	fig2.add_trace(dataFail, row=1, col=1)
	fig2.add_trace(dataRest,row=1, col=2)
	fig2['layout']['xaxis1'].update(title='Time to failure (seconds)')
	fig2['layout']['xaxis2'].update(title='Time to restoration (seconds)')
	fig2.update_yaxes(title='Probability density (1/s)')
	fig2.layout.update(showlegend=False)
	# feeder chart with recloser
	plt.close('all')
	outGraph = nx.Graph()
	for key in tree1:
		item = tree1[key]
		if 'name' in item.keys():
			obType = item.get('object')
			reclDevices = dict.fromkeys(['recloser'], False)
			if (obType in reclDevices.keys() and item['name'] == lineNameForRecloser + '_addedRecloser'):
				# HACK: set the recloser as a swingNode in order to make it hot pink
				outGraph.add_edge(item['from'],item['to'], type='swingNode')
			elif obType in reclDevices:
				outGraph.add_edge(item['from'],item['to'])
			elif 'parent' in item.keys() and obType not in reclDevices:
				outGraph.add_edge(item['name'],item['parent'], type='parentChild', phases=1)
				outGraph.nodes[item['name']]['type']=item['object']
				# Note that houses attached without coordinates won't have lat/lon values, so this try is a workaround.
				try: outGraph.nodes[item['name']]['pos']=(float(item.get('latitude',0)),float(item.get('longitude',0)))
				except: outGraph.nodes[item['name']]['pos']=(0.0,0.0)
			elif 'from' in item.keys():
				myPhase = feeder._phaseCount(item.get('phases','AN'))
				outGraph.add_edge(item['from'],item['to'],name=item.get('name', ''), type=item['object'], phases=myPhase)
			elif item['name'] in outGraph:
				# Edge already led to node's addition, so just set the attributes:
				outGraph.nodes[item['name']]['type']=item['object']
			else:
				outGraph.add_node(item['name'],type=item['object'])
			if 'latitude' in item.keys() and 'longitude' in item.keys():
				try: outGraph.nodes.get(item['name'],{})['pos']=(float(item['latitude']),float(item['longitude']))
				except: outGraph.nodes.get(item['name'],{})['pos']=(0.0,0.0)
	feeder.latLonNxGraph(outGraph, labels=True, neatoLayout=True, showPlot=False)
	plt.savefig(pJoin(workDir, 'feeder_chart'))
	plt.close()
	return {'costStatsHtml': costStatsHtml, 'fig1': fig1, 'fig2': fig2, 'fig3': fig3,
		'reliability': {'engine': engine, 'customers': numberOfCustomers, 'events': len(before), **test1, **test2}}

def _replaceRetiredDistributions(inputDict):
	"""Run a saved study that chose a retired distribution with the default one, and say so."""
	warnings = []
	for key, defaults in _DEFAULT_DISTRIBUTIONS.items():
		# The page sends the saved retired choice as retiredFailureDistribution or retiredRestorationDistribution,
		# because its form already shows the default. Drop it so later runs do not repeat the warning.
		formRetired = _RETIRED_DISTRIBUTIONS.get(inputDict.pop('retired' + key[0].upper() + key[1:], None))
		retired = _RETIRED_DISTRIBUTIONS.get(inputDict.get(key))
		kind, effect = (('failure', 'a new fault would start every second') if key == 'failureDistribution'
			else ('restoration', 'every outage would last one second'))
		if retired is not None:
			first, second = [defaults[name] for name in defaults if name != key]
			warnings.append(f'This study used the {retired} {kind} distribution, which smartSwitching no longer offers. '
				f'It draws times of 0 to 1 second, so {effect}. '
				f'This run used the default {defaults[key].title()} {kind} distribution with parameters {first} and {second}.')
			inputDict.update(defaults)
		elif formRetired is not None:
			first, second = [inputDict.get(name) for name in defaults if name != key]
			warnings.append(f'This study used the {formRetired} {kind} distribution, which smartSwitching no longer offers. '
				f'It draws times of 0 to 1 second, so {effect}. '
				f'This run used the {str(inputDict.get(key)).title()} {kind} distribution from the form with parameters {first} and {second}.')
	return warnings


def _distribution(dist, param_1, param_2):
	"""Use GridLAB-D eventgen parameter order for generation and plotting."""
	if dist not in _DISTRIBUTIONS:
		raise ValueError(f'Unknown event distribution {dist}. Choose one of: {", ".join(_DISTRIBUTIONS)}.')
	a = float(param_1)
	if dist == 'EXPONENTIAL':
		if not a > 0:
			raise ValueError('Exponential rate must be positive.')
		rv = stats.expon(scale=1 / a)
	else:
		b = float(param_2)
		# GridLAB-D gldcore/random.cpp takes the Pareto minimum and Weibull
		# scale first. Gamma takes shape then scale, and lognormal takes log-space parameters.
		if dist == 'UNIFORM':
			rv = stats.uniform(loc=a, scale=b-a)
		elif dist == 'NORMAL':
			rv = stats.norm(loc=a, scale=b)
		elif dist == 'LOGNORMAL':
			rv = stats.lognorm(s=b, scale=math.exp(a))
		elif dist == 'PARETO':
			rv = stats.pareto(b, scale=a)
		elif dist == 'WEIBULL':
			rv = stats.weibull_min(b, scale=a)
		elif dist == 'GAMMA':
			rv = stats.gamma(a, scale=b)
		else:
			rv = stats.triang(0.5, loc=a, scale=b-a)

	return rv


def distributiongraph(dist, param_1, param_2, nameOfGraph):
	rv = _distribution(dist, param_1, param_2)
	# Quantile spacing resolves narrow peaks. Avoid singular endpoints and
	# keep the default long Pareto tail from flattening the body of the curve.
	upper = .95 if dist == 'PARETO' else .999
	x = rv.ppf(np.linspace(.001, upper, 501))
	y = rv.pdf(x)
	if not (np.isfinite(x).all() and np.isfinite(y).all()):
		raise ValueError(f'Invalid parameters for {dist} distribution.')
	return go.Scatter(x=x, y=y, mode='lines', name=nameOfGraph)

def work(modelDir, inputDict):
	# Copy specific climate data into model directory
	"""
	Run the smart switching model analysis and return the output data used by the OMF
	interface.
	"""
	outData = {}
	# heavyProcessing saves inputDict after the run, so the form then shows the distributions that ran.
	outData['distributionWarnings'] = _replaceRetiredDistributions(inputDict)
	# Write the feeder
	feederName = __neoMetaModel__.selectedFeederName(modelDir, inputDict)
	engine = inputDict.get('reliabilityEngine', 'GridLAB-D')
	path = pJoin(modelDir, feederName + '.omd')
	if engine == 'GridLAB-D':
		feeder.omdToGlm(path, modelDir)
		path = pJoin(modelDir, feederName + '.glm')
	elif engine != 'OpenDSS':
		raise ValueError('Select GridLAB-D or OpenDSS for outage replay.')
	#test the main functions of the program
	pathToData = pJoin(modelDir, inputDict['outageDataFileName'])
	plotOuts = valueOfAdditionalRecloser(
		path,
		pathToData,
		modelDir, #Work directory.
		inputDict['generateRandomFaults'], #'True'
		inputDict['lineTypeForFaults'],
		inputDict['recloserLocation'],
		inputDict['failureDistribution'], #'EXPONENTIAL',
		inputDict['failureDistParam1'], #'3.858e-7',
		inputDict['failureDistParam2'],#'0.0'
		inputDict['restorationDistribution'], #'PARETO',
		inputDict['restorationDistParam1'], #'1.0',
		inputDict['restorationDistParam2'], #'1.0002778',
		inputDict['maxFaultLength'], #'432000 s',
		inputDict['kwh_cost'], #'1'
		inputDict['restoration_cost'], #'1',
		inputDict['average_hardware_cost'], #'1',
		inputDict['simTime'], #'2000-01-01 0:00:00',
		inputDict['faultType'], #'TLG',
		inputDict['sustainedOutageThreshold'],
		inputDict.get('average_load_kw'), engine)
	outData['reliability'] = plotOuts['reliability']
	#bestLocationForRecloser(omf.omfDir + '/scratch/CIGAR/test_ieee37nodeFaultTester.glm', None, 'underground_line', 'node709-708', 'EXPONENTIAL', '3.858e-7', '0.0', 'PARETO', '1.0', '1.0002778', '432000 s', '2000-01-01 0:00:00', 'TLG', '300')
	
	# Textual outputs of cost statistic
	with open(pJoin(modelDir,'costStatsCalc.html')) as inFile:
		outData['costStatsHtml'] = inFile.read()
	
	# Image outputs.
	with open(pJoin(modelDir,'feeder_chart.png'),'rb') as inFile:
		outData['feeder_chart.png'] = base64.standard_b64encode(inFile.read()).decode()
	
	# Plotly outputs.
	layoutOb = go.Layout()
	outData['fig1Data'] = plotlyJson(plotOuts.get('fig1',{}))
	outData['fig1Layout'] = json.dumps(layoutOb, cls=py.utils.PlotlyJSONEncoder)
	outData['fig2Data'] = plotlyJson(plotOuts.get('fig2',{}))
	outData['fig2Layout'] = json.dumps(layoutOb, cls=py.utils.PlotlyJSONEncoder)
	outData['fig3Data'] = plotlyJson(plotOuts.get('fig3',{}))
	outData['fig3Layout'] = json.dumps(layoutOb, cls=py.utils.PlotlyJSONEncoder)

	# Stdout/stderr.
	outData['stdout'] = 'Success'
	outData['stderr'] = ''
	return outData

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultInputs = {
		'modelType': modelName,
		'feederName1': 'ieee37nodeFaultTester',
		'reliabilityEngine': 'GridLAB-D',
		'generateRandomFaults': 'True',
		'lineTypeForFaults': 'underground_line',
		'recloserLocation': 'node709-708',
		**_DEFAULT_DISTRIBUTIONS['failureDistribution'],
		**_DEFAULT_DISTRIBUTIONS['restorationDistribution'],
		'maxFaultLength': '10000',
		'kwh_cost': '1',
		'average_load_kw': '',
		'restoration_cost': '1',
		'average_hardware_cost': '1',
		'simTime': '2000-01-01 0:00:00',
		'faultType': 'TLG',
		'sustainedOutageThreshold': '60',
		'outageFileName': 'ieee-37-outages.csv',
		'outageDataFileName': 'input_outage.csv',
	}
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs, files={'outageDataFileName': 'reliability/ieee-37-outages.csv'})
	try:
		shutil.copyfile(pJoin(__neoMetaModel__._omfDir, 'static', 'publicFeeders', defaultInputs['feederName1']+'.omd'), pJoin(modelDir, defaultInputs['feederName1']+'.omd'))
	except:
		return False
	return creationCode

@neoMetaModel_test_setup
def _tests():
	# Location
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	modelLoc = pJoin(__neoMetaModel__._omfDir,'data','Model','admin','Automated Testing of ' + modelName)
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
	# Run the model.
	__neoMetaModel__.runForeground(modelLoc)
	# Show the output.
	__neoMetaModel__.renderAndShow(modelLoc)
	# Run again with the outage file instead of random faults.
	with open(pJoin(modelLoc, 'allInputData.json')) as f:
		inputDict = json.load(f)
	with open(pJoin(modelLoc, 'allInputData.json'), 'w') as f:
		json.dump(inputDict | {'generateRandomFaults': 'False'}, f, indent=4)
	__neoMetaModel__.runForeground(modelLoc)

if __name__ == '__main__':
	_tests()
