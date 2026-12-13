"""
The Solar Engineering model calculates the technical system impacts of solar on a feeder
including the amount of distributed power generated, regulator tap changes, capacitor
activation, current flows, and meter voltages. Solar Engineering uses GridLAB-D as the
engine to calculate these outputs.
"""

import json, os, csv, shutil, datetime, math, gc, platform
from os.path import join as pJoin
from functools import reduce
import numpy as np
import networkx as nx
import matplotlib
from matplotlib import pyplot as plt
from matplotlib import animation
from matplotlib.animation import FuncAnimation
from omf import weather
from omf.solvers.gridlabd import feeder
from omf.solvers import gridlabd
from omf.models import __neoMetaModel__, voltageDrop
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
# Simulation engine whose feeder format this model needs; checked before each run and shown in the feeder map.
feederEngine = 'GridLAB-D'
tooltip = "The solarEngineering model shows users the technical system impacts of solar on a feeder including DG power generated, regulator tap changes, capacitor activation, and meter voltages. "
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


def _lineColors(graph, rawOut, step):
	"""Compare the largest current magnitude with each line's continuous amp rating."""
	colors = []
	for _, _, line in graph.edges(data=True):
		prefix = {'overhead_line': 'OH', 'underground_line': 'UG'}.get(line.get('object'))
		color = 'lightgray'
		if prefix:
			name = line['name'].strip('"')
			ratings = rawOut.get(f'{prefix}_line_cont_rating.csv', {})
			# GridLAB-D's CSV reader converts numeric column headers to floats.
			if name not in ratings and name.isdigit():
				name = float(name)
			rating = ratings.get(name, [])
			currents = [rawOut.get(f'{prefix}_line_current_phase{p}.csv', {}).get(name, []) for p in 'ABC']
			amps = [stringToMag(values[step]) for values in currents if step < len(values)]
			if amps and step < len(rating) and float(rating[step]) > 0:
				color = 'red' if max(amps) >= float(rating[step]) else 'green'
		colors.append(color)
	return colors


def work(modelDir, inputDict):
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
	tree = feederJson["tree"]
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
	# Attach recorders for system voltage map:
	stub = {'object':'group_recorder', 'group':'"class=node"', 'interval':3600}
	for phase in ['A','B','C']:
		copyStub = dict(stub)
		copyStub['property'] = 'voltage_' + phase
		copyStub['file'] = phase.lower() + 'VoltDump.csv'
		tree[feeder.getMaxKey(tree) + 1] = copyStub
	# Attach recorders for system voltage map, triplex:
	stub = {'object':'group_recorder', 'group':'"class=triplex_node"', 'interval':3600}
	for phase in ['1','2']:
		copyStub = dict(stub)
		copyStub['property'] = 'voltage_' + phase
		copyStub['file'] = phase.lower() + 'nVoltDump.csv'
		tree[feeder.getMaxKey(tree) + 1] = copyStub
	# Attach current recorder for overhead_lines
	currentStub = {'object':'group_recorder', 'group':'"class=overhead_line"', 'interval':3600}
	for phase in ['A','B','C']:
		copyCurrentStub = dict(currentStub)
		copyCurrentStub['property'] = 'current_out_' + phase
		copyCurrentStub['file'] = 'OH_line_current_phase' + phase + '.csv'
		tree[feeder.getMaxKey(tree) + 1] = copyCurrentStub
	rating_stub = {'object':'group_recorder', 'group':'"class=overhead_line"', 'interval':3600}
	copyRatingStub = dict(rating_stub)
	copyRatingStub['property'] = 'continuous_rating'
	copyRatingStub['file'] = 'OH_line_cont_rating.csv'
	tree[feeder.getMaxKey(tree) + 1] = copyRatingStub
	flow_stub = {'object':'group_recorder', 'group':'"class=overhead_line"', 'interval':3600}
	copyFlowStub = dict(flow_stub)
	copyFlowStub['property'] = 'flow_direction'
	copyFlowStub['file'] = 'OH_line_flow_direc.csv'
	tree[feeder.getMaxKey(tree) + 1] = copyFlowStub
	# Attach current recorder for underground_lines
	currentStubOH = {'object':'group_recorder', 'group':'"class=underground_line"', 'interval':3600}
	for phase in ['A','B','C']:
		copyCurrentStubOH = dict(currentStubOH)
		copyCurrentStubOH['property'] = 'current_out_' + phase
		copyCurrentStubOH['file'] = 'UG_line_current_phase' + phase + '.csv'
		tree[feeder.getMaxKey(tree) + 1] = copyCurrentStubOH
	ug_rating_stub = {'object':'group_recorder', 'group':'"class=underground_line"', 'interval':3600}
	copyUGRatingStub = dict(ug_rating_stub)
	copyUGRatingStub['property'] = 'continuous_rating'
	copyUGRatingStub['file'] = 'UG_line_cont_rating.csv'
	tree[feeder.getMaxKey(tree) + 1] = copyUGRatingStub
	ug_flow_stub = {'object':'group_recorder', 'group':'"class=underground_line"', 'interval':3600}
	ugCopyFlowStub = dict(ug_flow_stub)
	ugCopyFlowStub['property'] = 'flow_direction'
	ugCopyFlowStub['file'] = 'UG_line_flow_direc.csv'
	tree[feeder.getMaxKey(tree) + 1] = ugCopyFlowStub
	# And get meters for system voltage map:
	stub = {'object':'group_recorder', 'group':'"class=triplex_meter"', 'interval':3600}
	for phase in ['1','2']:
		copyStub = dict(stub)
		copyStub['property'] = 'voltage_' + phase
		copyStub['file'] = phase.lower() + 'mVoltDump.csv'
		tree[feeder.getMaxKey(tree) + 1] = copyStub
	for key in tree:
		if 'bustype' in tree[key].keys():
			if tree[key]['bustype'] == 'SWING':
				tree[key]['object'] = 'meter'
				swingN = tree[key]['name']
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
	rawOut = gridlabd.runInFilesystem(tree, attachments=feederJson["attachments"], 
		keepFiles=True, workDir=pJoin(modelDir))
	for name, modified in previous.items():
		if name in rawOut and os.stat(pJoin(modelDir, name)).st_mtime_ns == modified:
			del rawOut[name]
	if not _timestamps(rawOut.get('aVoltDump.csv', {})):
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

def _mapVoltages(tree, rawOut):
	"""Average the recorded phase magnitudes on each node's own 120 V base."""
	dumps = [rawOut.get(phase + 'VoltDump.csv', {}) for phase in ('a', 'b', 'c', '1n', '2n', '1m', '2m')]
	names = set().union(*dumps) - {'# timestamp', '# property.. timestamp'}
	bases = voltageDrop._nominalVolts(tree, names)
	for obj in tree.values():
		if obj.get('object') in ('triplex_node', 'triplex_meter') and not obj.get('nominal_voltage'):
			bases[obj.get('name', '').strip("'\"")] = 120
	frames = []
	for step in range(len(_timestamps(dumps[0]))):
		frame = {}
		for name in names:
			magnitudes = [stringToMag(dump[name][step]) for dump in dumps if step < len(dump.get(name, []))]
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
	plt.title(rawOut['aVoltDump.csv']['# timestamp'][0])
	plt.tight_layout()
	def update(step):
		nodeColors = np.array([nodeVolts[step].get(n.strip("'\""), 0) for n in fGraph.nodes()])
		if fGraph.number_of_edges():
			edgeIm.set_color(_lineColors(fGraph, rawOut, step))
		plt.title(rawOut['aVoltDump.csv']['# timestamp'][step])
		nodeIm.set_array(nodeColors)
		return nodeColors,
	mapTimestamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
	anim = FuncAnimation(voltChart, update, frames=len(rawOut['aVoltDump.csv']['# timestamp']), interval=200, blit=False)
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

def avg(inList):
	''' Average a list. Really wish this was built-in. '''
	return sum(inList)/len(inList)

def hdmAgg(series, func, level):
	''' Simple hour/day/month aggregation for Gridlab. '''
	if level in ['days','months']:
		return aggSeries(series, func, level)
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


def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultInputs = {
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
	__neoMetaModel__.renderAndShow(modelLoc)
	# Run the model.
	__neoMetaModel__.runForeground(modelLoc)
	# Show the output.
	__neoMetaModel__.renderAndShow(modelLoc)

if __name__ == '__main__':
	_tests()
