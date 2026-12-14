"""
The outageCost model takes in a feeder system and a .csv file containing outage data,
then computes the SAIDI/SAIFI/MAIFI metrics of the system and graphs an outage timeline
to better illustrate the fault data. It then can create a set of random faults from this
outage data and graph a leaflet map of the original data, the new data, or both.
"""
import random, re, datetime, json, os, tempfile, shutil, csv, math, html
from os.path import join as pJoin
import pandas as pd
import numpy as np
from scipy import spatial
import scipy.stats as st
import plotly as py
import plotly.graph_objs as go

# OMF imports
import omf
from omf.solvers import flisr, geo
from omf.solvers.opendss import reliability as dssReliability
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
tooltip = 'Compare recorded reliability and customer interruption costs with a switching estimate, screen for major-event days and map outages.'
modelName, template = __neoMetaModel__.metadata(__file__)
# Simulation engine whose feeder format this model needs; checked before each run and shown in the feeder map.
feederEngine = 'GridLAB-D'
hidden = False

def datetime_to_float(d):
	'helper function to convert a datetime object to a float'
	epoch = datetime.datetime.utcfromtimestamp(0)
	total_seconds = (d - epoch).total_seconds()
	return total_seconds

def coordsFromString(entry):
	"""Parse longitude and latitude from an outage location."""
	p = re.compile(r'[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?')
	coord = [float(i) for i in p.findall(str(entry))]  # Convert strings to float
	if len(coord) != 2:
		raise ValueError('Each location needs a longitude and latitude.')
	return coord[0], coord[1], coord

def _nearestSegment(location, lines):
	"""Return the nearest line, projected point and distance in map coordinates."""
	x, y, _ = coordsFromString(location)
	segments = ((line.line_name, coordsFromString(line.coords1)[2], coordsFromString(line.coords2)[2])
		for line in lines.itertuples(index=False))
	return _closestLine((x, y), segments)


def _closestLine(point, segments):
	"""Find the nearest point on the named feeder segments, including endpoints."""
	x, y = point
	best = None
	for name, (x1, y1), (x2, y2) in segments:
		dx, dy = x2 - x1, y2 - y1
		lengthSquared = dx * dx + dy * dy
		# The projection fraction is bounded by the endpoints of the segment.
		t = ((x - x1) * dx + (y - y1) * dy) / lengthSquared if lengthSquared else 0
		t = min(1, max(0, t))
		px, py = x1 + t * dx, y1 + t * dy
		distance = math.hypot(x - px, y - py)
		if best is None or distance < best[2]:
			best = name, (px, py), distance
	return best

def locationToName(location, lines):
	"""Match a recorded outage to the nearest line within the coordinate tolerance."""
	best = _nearestSegment(location, lines)
	return best[0] if best and best[2] <= 1e-4 else 'None'

def nodeToCoords(outageMap, nodeName):
	"""Get a feeder node's coordinates without matching similarly named lines or nodes."""
	for feature in outageMap['features']:
		if feature['geometry']['type'] == 'Point' and feature['properties'].get('name') == nodeName:
			x, y, _ = coordsFromString(feature['geometry']['coordinates'])
			return f'{x} {y}'
	return ''

def nearestLine(location, lines, component):
	"""Project a sampled location onto the nearest feeder line segment."""
	best = _nearestSegment(location, lines)
	if best is None:
		raise ValueError('The Lattice Method requires at least one feeder line.')
	x, y = best[1]
	return f'{x} {y}'

def generateDistribution(mc, test, faultsGenerated):
	"""Fit the observed outage durations in seconds and draw nonnegative durations."""
	seconds = (pd.to_datetime(mc['Finish']) - pd.to_datetime(mc['Start'])).dt.total_seconds().to_numpy()
	if not len(seconds) or not np.isfinite(seconds).all() or (seconds < 0).any():
		raise ValueError('Duration fitting needs outages with valid start and finish times.')
	count = int(faultsGenerated)
	if np.ptp(seconds) == 0:
		return [float(seconds[0])] * count

	best, bestScore = None, math.inf
	for dist in (st.norm, st.weibull_min, st.pareto, st.uniform, st.beta, st.gamma, st.expon, st.lognorm, st.triang, st.dweibull):
		try:
			fitted = dist(*dist.fit(seconds))
			if test == 'chi_square':
				# Equal-probability bins under each candidate give equal expected counts.
				probabilities = fitted.cdf(seconds)
				if not np.isfinite(probabilities).all():
					continue
				bins = max(2, min(50, len(seconds) // 5))
				observed, _ = np.histogram(probabilities, bins=bins, range=(0, 1))
				score = st.chisquare(observed).statistic
			else:
				# Smaller KS distances rank first even when several p-values underflow.
				score = st.kstest(seconds, fitted.cdf).statistic
		except (ValueError, RuntimeError, FloatingPointError):
			continue
		if score < bestScore:
			best, bestScore = fitted, score
	if best is None:
		raise ValueError('No distribution could be fitted to the outage durations.')
	# Sample only the nonnegative part of the fitted distribution.
	probabilities = np.random.uniform(best.cdf(0), 1, size=count)
	return best.ppf(probabilities).tolist()

def faultData(mc, start, test, durTime, duration, row, compType, durCause, cause):
	"""
	Perform fault data processing for the outage cost model.
	"""
	if (test == 'dependent' and 'Finish' in mc.columns and 'Start' in mc.columns):
		thisDuration = datetime_to_float(datetime.datetime.strptime(mc.loc[row, 'Finish'], '%Y-%m-%d %H:%M:%S')) - datetime_to_float(datetime.datetime.strptime(mc.loc[row, 'Start'], '%Y-%m-%d %H:%M:%S'))
		# A negative mean with zero variance would never yield a nonnegative draw.
		if thisDuration < 0:
			raise ValueError('Each outage needs a start and a finish at or after the start.')
	else:
		thisDuration = None
	causefault = (mc.loc[row, 'Cause'], mc.loc[row, 'Fault Type'])
	# start and end times for faults (note: if start exists, assume finish also exists)
	if 'Start' in mc.columns:
		if mc.loc[row, 'Start'] in start.keys():
			start[mc.loc[row, 'Start']] += 1
			if (test == 'dependent' and 'Finish' in mc.columns):
				durTime[str(mc.loc[row, 'Start'])] += (' ' + str(thisDuration))
		else:
			start[mc.loc[row, 'Start']] = 1
			if (test == 'dependent' and 'Finish' in mc.columns):
				durTime[str(mc.loc[row, 'Start'])] = (str(thisDuration))
		if 'Finish' in mc.columns:
			if test != 'dependent':
				if datetime_to_float(datetime.datetime.strptime(mc.loc[row, 'Finish'], '%Y-%m-%d %H:%M:%S')) - datetime_to_float(datetime.datetime.strptime(mc.loc[row, 'Start'], '%Y-%m-%d %H:%M:%S')) in duration.keys():
					duration[datetime_to_float(datetime.datetime.strptime(mc.loc[row, 'Finish'], '%Y-%m-%d %H:%M:%S')) - datetime_to_float(datetime.datetime.strptime(mc.loc[row, 'Start'], '%Y-%m-%d %H:%M:%S'))] += 1
				else:
					duration[datetime_to_float(datetime.datetime.strptime(mc.loc[row, 'Finish'], '%Y-%m-%d %H:%M:%S')) - datetime_to_float(datetime.datetime.strptime(mc.loc[row, 'Start'], '%Y-%m-%d %H:%M:%S'))] = 1
	
	# Preserve the historical frequency of each pair on this component type.
	pairCounts = compType.setdefault(mc.loc[row, 'Component Type'], {}).setdefault('causes', {})
	pairCounts[causefault] = pairCounts.get(causefault, 0) + 1

	# Sample cause and fault type together, but condition duration on cause alone.
	cause[causefault] = cause.get(causefault, 0) + 1
	if thisDuration is not None:
		key = str(causefault[0])
		durCause[key] = (durCause[key] + ' ' if key in durCause else '') + str(thisDuration)
	
	return duration, durTime, compType, durCause, thisDuration, causefault

def createMap(cause, start, test, duration, compType):
	# find the total number of faults that occur in each dictionary
	# create a heat map by dividing the number of each individual item by the total number found
	"""
	Create the map structure used by this workflow.
	"""
	totalCause = sum(cause.values(), 0.0)
	cause = {k: v / totalCause for k, v in cause.items()}
	totalStart = sum(start.values(), 0.0)
	start = {k: v / totalStart for k, v in start.items()}
	if test != 'dependent':

	# Current
	#	totalDuration = sum(duration.values(), 0.0)
	#	duration = {k: v / totalDuration for k, v in duration.items()}
	#totalLocation = sum(location.values(), 0.0)
	#location = {k: v / totalLocation for k, v in location.items()}

		# Incoming
		totalDuration = sum(duration.values(), 0.0)
		duration = {k: v / totalDuration for k, v in duration.items()}

	# create a single dictionary to store heat map data
	heatMap = {}
	if bool(compType):
		heatMap['compType'] = compType
	else:
		print('"Component Type" is missing from input data.')
	if bool(cause):
		heatMap['cause'] = cause
	else:
		print('"Cause" is missing from input data.')
	if bool(start):
		heatMap['start'] = start
	else:
		print('"Start" is missing from input data.')
	if test != 'dependent':
		if bool(duration):
			heatMap['duration'] = duration
		else:
			print('"Finish" is missing from input data.')
	return heatMap

def dependentDurationDistribution(depDist, durCause, causefault, durTime, start, durLocation, location):
	'create dependent duration distributions'
	def _ss(data):
		"""Return sum of square deviations of sequence data."""
		c = sum(data) / len(data)
		ss = sum((x-c)**2 for x in data)
		return ss

	def variance(data):
		"""Compute the sample standard deviation."""
		n = len(data)
		if n < 2:
			return 0
		ss = _ss(data)
		pvar = ss/(n-1)
		return pvar

	# initialize the average and standard deviation
	avgDuration = 0.0
	stdDuration = 0.0
	s1 = 0.0
	s2 = 0.0

	def depDistData(durEntry, entry, avgDuration, stdDuration):
		'calculate the median duration and the standard deviation based on dependence of a given variable'
		durList = list(durEntry[str(entry)].split(' '))
		durList = [float(i) for i in durList]
		n = len(durList)
		s = sorted(durList)
		# HACK: use median because the data is skewed
		med = (sum(s[n//2-1:n//2+1])/2.0, s[n//2])[n % 2] if n else None
		# variance still gives an estimation we will later fit to our data
		var = variance(durList)
		avgDuration += med
		stdDuration = var**0.5
		return avgDuration, med, var, stdDuration

	# duration dependence on cause
	if (depDist == '0' or depDist == '1' or depDist == '2' or depDist == '4'):
		avgDuration, med1, var1, stdDuration = depDistData(durCause, causefault[0], avgDuration, stdDuration)
	else: med1, var1 = 0.0, 0.0
	# duration dependence on time
	if (depDist == '0' or depDist == '1' or depDist == '3' or depDist == '5'):
		avgDuration, med2, var2, stdDuration = depDistData(durTime, start, avgDuration, stdDuration)
	else: med2, var2 = 0.0, 0.0
	# duration dependence on location
	if (depDist == '0' or depDist == '2' or depDist == '3' or depDist == '6'):
		avgDuration, med3, var3, stdDuration = depDistData(durLocation, location, avgDuration, stdDuration)
	else: med3, var3 = 0.0, 0.0

	# find the 'total' the average and standard deviation based on how many variables are dependent
	if depDist == '0':
		avgDuration = avgDuration / 3
		s1 = var1 + var2 + var3
		s2 = (med1 - avgDuration)**2 + (med2 - avgDuration)**2 + (med3 - avgDuration)**2
		var = (s1 + s2) / 3
		stdDuration = var**0.5
	if (depDist == '1' or depDist == '2' or depDist == '3'):
		avgDuration = avgDuration / 2
		s1 = var1 + var2 + var3
		s2 = (med1 - avgDuration)**2 + (med2 - avgDuration)**2 + (med3 - avgDuration)**2 - avgDuration**2
		var = (s1 + s2) / 2
		stdDuration = var**0.5

	# only use positive durations
	duration = -1
	while duration < 0:
		duration = np.random.normal(loc=avgDuration, scale=stdDuration/100)
	finish = str(datetime.datetime.strptime(start, "%Y-%m-%d %H:%M:%S") + datetime.timedelta(seconds=math.ceil(duration)))	
	return finish

def heatMap(mc, test):
	'create a heat map based on input DataFrame with location, component type, fault type, and cause'
	compType = {}
	location = {}
	cause = {}
	start = {}
	duration = {}
	durCause = {}
	durTime = {}
	durLocation = {}
	row_count_mc = mc.shape[0]
	row = 0
	while row < row_count_mc:
		if mc.loc[row, 'Fault Type'] != 'None':
			
			# add fault data
			duration, durTime, compType, durCause, thisDuration, causefault = faultData(mc, start, test, durTime, duration, row, compType, durCause, cause)
			
			# location of the faults as well as the component type and meters affected, since the latter two are completely dependent on the former (if we have no locations for the components)
			locationKey = (mc.loc[row, 'Location'], mc.loc[row, 'Component Type'], mc.loc[row, 'Meters Affected'])
			location[locationKey] = location.get(locationKey, 0) + 1
			if 'Finish' in mc.columns and test == 'dependent':
				# Location duration statistics span every meter group at this location.
				key = str(tuple(coordsFromString(mc.loc[row, 'Location'])[2]))
				durLocation[key] = (durLocation[key] + ' ' if key in durLocation else '') + str(thisDuration)
		row += 1
	# create the heatmap
	heatMap = createMap(cause, start, test, duration, compType)
	
	# add location data to the heatmap
	totalLocation = sum(location.values(), 0.0)
	location = {k: v / totalLocation for k, v in location.items()}
	if bool(location):
		heatMap['location'] = location
	else:
		print('"Location" is missing from input data.')

	return heatMap, durCause, durTime, durLocation

class _NoMatchingOutages(ValueError):
	"""No outage history is available for the requested fault generation."""


def _generationRows(pathToCsv):
	"""Preserve meter IDs and cause codes through synthetic sampling and duration fitting."""
	mc = pd.read_csv(pathToCsv, dtype=str, keep_default_na=False)
	required = {'Start', 'Finish', 'Location', 'Component Type', 'Fault Type'}
	if missing := required.difference(mc.columns):
		raise ValueError('Missing columns for fault generation: ' + ', '.join(sorted(missing)))
	for key in ('Cause', 'Meters Affected'):
		if key not in mc:
			mc[key] = ''
	usable = (~mc['Fault Type'].str.strip().isin(('', 'None')) &
		mc['Location'].str.strip().ne('') & mc['Component Type'].str.strip().ne(''))
	mc = mc.loc[usable].reset_index(drop=True)
	if mc.empty:
		raise _NoMatchingOutages('Fault generation requires a row with a location, component type and fault type.')
	_outageTimes(mc)
	return mc

def randomFault(pathToCsv, faultsGenerated, test, depDist):
	'using an input csv file with outage data, create a heat map object and generate a random fault'
	mc = _generationRows(pathToCsv)
	heatmap, durCause, durTime, durLocation = heatMap(mc, test)
	component_types = []
	locations = []
	metersaffected = []
	causes = []
	fault_types = []
	starts = []
	finishes = []
	faultNumber = 0
	if (test == 'chi_square' or test == 'p_value'):
		newDurations = generateDistribution(mc, test, faultsGenerated)
	while faultNumber < faultsGenerated:
		# choose a random location
		location, compType, metersaff = random.choices(
			list(heatmap['location']), weights=list(heatmap['location'].values()))[0]
		if heatmap['start']:
			start = np.random.choice(list(heatmap['start'].keys()), replace=True, p=list(heatmap['start'].values()))
			if test != 'dependent':
				if heatmap['duration']:
					if (test == 'chi_square' or test == 'p_value'):
						duration = np.float64(math.ceil(newDurations[faultNumber]))
						start = str(start)
						finish = str(datetime.datetime.strptime(start, "%Y-%m-%d %H:%M:%S") + datetime.timedelta(seconds=duration))
					else:
						duration = np.random.choice(list(heatmap['duration'].keys()), replace=True, p=list(heatmap['duration'].values()))
						start = str(start)
						finish = str(datetime.datetime.strptime(start, "%Y-%m-%d %H:%M:%S") + datetime.timedelta(seconds=duration))
		pairCounts = heatmap['compType'][compType]['causes']
		causefault = random.choices(list(pairCounts), weights=list(pairCounts.values()))[0]
		# If we want to generate durations assuming dependency of variables		
		if test == 'dependent':
			site = tuple(coordsFromString(location)[2])
			finish = dependentDurationDistribution(depDist, durCause, causefault, durTime, start, durLocation, site)
		
		locations.append(location)
		component_types.append(compType)
		causes.append(causefault[0])
		starts.append(start)
		finishes.append(finish)
		metersaffected.append(metersaff)
		fault_types.append(causefault[1])
		faultNumber += 1

	data = {'Start': starts, 'Finish': finishes, 'Component Type': component_types, 'Location': locations, 'Cause': causes, 'Fault Type': fault_types, 'Meters Affected': metersaffected}
	
	faults = pd.DataFrame(data)
	return faults

def locationMap(mc, gridLines, lines, test):
	'Create a location heatmap, where the 2D space is partitioned into a lattice. The function for the heat map is inversely proportional to the distance of the nth neighbor from each point in the lattice.'
	# lists to hold the latitudes, longitudes, and coordinate pairs of each fault location
	longitudes = []
	latitudes = []
	coords = []
	lineNameMeters = {}
	durLocation = {}
	durationsBySite = {}
	linesByType = {kind: subset for kind, subset in lines.groupby('component_type')} if 'component_type' in lines else {}
	
	eligibleNames = {kind: set(subset['line_name']) for kind, subset in linesByType.items()}
	# populate the lists
	row = 0
	row_count_mc = mc.shape[0]
	while row < row_count_mc:
		locString = mc.loc[row, 'Location']
		metersAffected = mc.loc[row, 'Meters Affected'] if 'Meters Affected' in mc.columns else ''
		tempDuration = datetime_to_float(datetime.datetime.strptime(mc.loc[row, 'Finish'], '%Y-%m-%d %H:%M:%S')) - datetime_to_float(datetime.datetime.strptime(mc.loc[row, 'Start'], '%Y-%m-%d %H:%M:%S'))
		latitude, longitude, coord = coordsFromString(locString)
		latitudes.append(latitude)
		longitudes.append(longitude)
		coords.append(coord)
		if test == 'dependent':
			durationsBySite.setdefault(tuple(coord), []).append(str(tempDuration))
		# Crossing lines can share a location but serve different meters.
		eligible = linesByType.get(mc.loc[row, 'Component Type']) if linesByType else lines
		lineName = 'None'
		if eligible is not None and not eligible.empty:
			recorded = str(mc.loc[row, 'Object Name']).strip() if 'Object Name' in mc else ''
			lineName = recorded if recorded in eligibleNames.get(mc.loc[row, 'Component Type'], ()) else locationToName(locString, eligible)
		if lineName != 'None' and str(lineName) not in lineNameMeters:
			lineNameMeters[str(lineName)] = metersAffected
		row += 1

	# Pull out the minimum and maximum latitudes/longitudes of each fault.
	min_lat = min(latitudes)
	max_lat = max(latitudes)
	min_lon = min(longitudes)
	max_lon = max(longitudes)

	# Divide the 2D space where the feeder system sits into a lattice, allowing 5% wiggle room on each side.
	xv = np.linspace(min_lat - (max_lat - min_lat) / 20, max_lat + (max_lat - min_lat) / 20, gridLines)
	yv = np.linspace(min_lon - (max_lon - min_lon) / 20, max_lon + (max_lon - min_lon) / 20, gridLines)

	if gridLines < 1:
		raise ValueError('Number of grid lines must be positive.')
	# Use the farthest available neighbor for histories shorter than four events.
	# Flatten in row order so the sampler's quotient and remainder recover y and x.
	points = np.stack(np.meshgrid(xv, yv), axis=-1).reshape(-1, 2)
	distances, indices = spatial.KDTree(coords).query(points, k=[1, min(4, len(coords))])
	radii = distances[:, 1]
	if (radii == 0).any():
		# In the inverse-distance limit, coincident cells share all the mass.
		weights = (radii == 0).astype(float)
	else:
		weights = 1 / radii
	nth_distance = (weights / weights.sum()).tolist()
	if test == 'dependent':
		siteSamples = {site: ' '.join(samples) for site, samples in durationsBySite.items()}
		for (x, y), index in zip(points, indices[:, 0]):
			durLocation[f'{x} {y}'] = siteSamples[tuple(coords[index])]

	return nth_distance, xv, yv, lineNameMeters, durLocation

def heatMapRefined(mc, test):
	'create a heat map based on input DataFrame with component type, fault type, and cause'
	componentType = {}
	compType = {}
	cause = {}
	start = {}
	duration = {}
	durCause = {}
	durTime = {}
	row_count_mc = mc.shape[0]
	row = 0
	while row < row_count_mc:
		
		# add fault data
		duration, durTime, compType, durCause, thisDuration, causefault = faultData(mc, start, test, durTime, duration, row, compType, durCause, cause)
		
		# component types for faults
		if mc.loc[row, 'Component Type'] in componentType.keys():
			componentType[mc.loc[row, 'Component Type']] += 1
		else:
			componentType[mc.loc[row, 'Component Type']] = 1
		row += 1
	# Curent
	## find the total number of faults that occur in each dictionary
	## create a heat map by dividing the number of each individual item by the total number found
	#totalCause = sum(cause.values(), 0.0)
	#cause = {k: v / totalCause for k, v in cause.items()}
	#totalComponentType = sum(componentType.values(), 0.0)
	#componentType = {k: v / totalComponentType for k, v in componentType.items()}
	#totalStart = sum(start.values(), 0.0)
	#start = {k: v / totalStart for k, v in start.items()}
	#if test != 'dependent':
	#	totalDuration = sum(duration.values(), 0.0)
	#	duration = {k: v / totalDuration for k, v in duration.items()}

	## create a single dictionary to store heat map data
	#heatMap = {}

	# Incoming
	# create the heatmap
	heatMap = createMap(cause, start, test, duration, compType)	
	# add component type information
	totalComponentType = sum(componentType.values(), 0.0)
	componentType = {k: v / totalComponentType for k, v in componentType.items()}
	if bool(componentType):
		heatMap['componentType'] = componentType
	else:
		print('"Component Type" is missing from input data.')

	return heatMap, durCause, durTime

def randomFaultsRefined(pathToCsv, pathToOmd, workDir, gridLines, faultsGenerated, test, component, depDist):
	'Function that generates a DataFrame with a set of faults based on an original set of data and which selects the location using the lattice method'
	# Create heatmaps for location and the other three parameters
	mc = _generationRows(pathToCsv)
	# All Components permits any feeder line with matching outage history.
	observed = set(mc['Component Type'])
	if component != 'All' and component not in observed:
		raise _NoMatchingOutages(f'No recorded outages for component type {component}.')
	# create a DataFrame with the line name and the coordinates of its edges
	with open(pathToOmd) as inFile:
		tree = json.load(inFile)['tree']
	outageMap = geo.omdGeoJson(pathToOmd, conversion = False)
	lineTypes = {}
	with open(workDir + '/lines.csv', mode='w', newline='') as lines:

		fieldnames = ['line_name', 'coords1', 'coords2']
		writer = csv.DictWriter(lines, fieldnames)

		writer.writeheader()

		for key in tree.keys():
			obtype = tree[key].get('object','')
			if (obtype in ('underground_line', 'overhead_line', 'triplex_line') and
					obtype in observed and component in ('All', obtype)):
				lineTypes[str(tree[key]['name'])] = obtype
				writer.writerow({'line_name': str(tree[key]['name']), 'coords1': nodeToCoords(outageMap, str(tree[key]['from'])), 'coords2': nodeToCoords(outageMap, str(tree[key]['to']))})

	lines.close()
	if not lineTypes:
		raise _NoMatchingOutages('No feeder lines match the selected component type and outage history.')
	lines = pd.read_csv(workDir + '/lines.csv', dtype=str, keep_default_na=False)

	lines['component_type'] = lines['line_name'].map(lineTypes)
	nth_distance, xv, yv, lineNameMeters, durLocation = locationMap(mc, gridLines, lines, test)

	with open(workDir + '/faultLines.csv', mode='w', newline='') as faultLines:

		fieldnames = ['line_name', 'coords1', 'coords2']
		writer = csv.DictWriter(faultLines, fieldnames)

		writer.writeheader()

		for key in tree.keys():
			obtype = tree[key].get('object','')
			if obtype == 'underground_line' or obtype == 'overhead_line' or obtype == 'triplex_line':
				if str(tree[key]['name']) in lineNameMeters.keys():
					writer.writerow({'line_name': tree[key]['name'], 'coords1': nodeToCoords(outageMap, tree[key]['from']), 'coords2': nodeToCoords(outageMap, tree[key]['to'])})

	faultLines.close()

	faultLines = pd.read_csv(workDir + '/faultLines.csv', dtype=str, keep_default_na=False)
	faultLinesByType = {kind: subset for kind, subset in faultLines.groupby(faultLines['line_name'].map(lineTypes))}
	heatMap, durCause, durTime = heatMapRefined(mc, test)
	# Create lists to store the new outage data.
	component_types = []
	locations = []
	causes = []
	fault_types = []
	starts = []
	finishes = []
	metersData = []
	if (test == 'chi_square' or test == 'p_value'):
		newDurations = generateDistribution(mc, test, faultsGenerated)
	# Generate a set number of new faults.
	faultNumber = 0
	while faultNumber < faultsGenerated:
		if heatMap['start']:
			start = np.random.choice(list(heatMap['start'].keys()), replace=True, p=(list(heatMap['start'].values())))
			if (test == 'chi_square' or test == 'p_value'):
				duration = np.float64(math.ceil(newDurations[faultNumber]))
				start = str(start)
				finish = str(datetime.datetime.strptime(start, "%Y-%m-%d %H:%M:%S") + datetime.timedelta(seconds=duration))
			else:
				if test != 'dependent':
					duration = np.random.choice(list(heatMap['duration'].keys()), replace=True, p=(list(heatMap['duration'].values())))
					start = str(start)
					finish = str(datetime.datetime.strptime(start, "%Y-%m-%d %H:%M:%S") + datetime.timedelta(seconds=duration))

		# Randomly select a lattice location based on location heatmap data.
		entry = random.choices(range(len(nth_distance)), weights=nth_distance)[0]
		# Get latitude and longitude by converting the 1D index to a 2D index.
		latitudeChosen = xv[entry % gridLines]
		longitudeChosen = yv[entry // gridLines]
		location = str(latitudeChosen) + ' ' + str(longitudeChosen)

		# get a location that lies on a line, based on the location heat map generated, then estimate the meters affected based on nearby lines
		# Note: if the line in question has meters affected data, just use that. Otherwise, approximation is necessary
		lineName, (x, y), _ = _nearestSegment(location, lines)
		lineType = lineTypes[lineName]
		trueLocation = f'{x} {y}'
		# Keep the line identity. Projecting again can select the wrong line at a shared endpoint.
		if lineName in lineNameMeters:
			metersAffected = lineNameMeters[lineName]
		elif lineType in faultLinesByType:
			nearest = _nearestSegment(trueLocation, faultLinesByType[lineType])
			metersAffected = lineNameMeters[nearest[0]]
		else:
			metersAffected = ''
		pairCounts = heatMap['compType'][lineType]['causes']
		causefault = random.choices(list(pairCounts), weights=list(pairCounts.values()))[0]

		# If we want to generate durations assuming dependency of variables		
		if test == 'dependent':
			finish = dependentDurationDistribution(depDist, durCause, causefault, durTime, start, durLocation, location)
		
		# Add this fault to the set of faults.
		locations.append(trueLocation)
		component_types.append(lineType)
		causes.append(causefault[0])
		metersData.append(metersAffected)
		starts.append(start)
		finishes.append(finish)
		fault_types.append(causefault[1])
		faultNumber += 1
	
	data = {'Start': starts, 'Finish': finishes, 'Component Type': component_types, 'Location': locations, 'Cause': causes, 'Fault Type': fault_types, 'Meters Affected': metersData}

	faults = pd.DataFrame(data)
	return faults

def _meters(value):
	"""Count each customer once per event and preserve the original order."""
	return [] if pd.isna(value) else list(dict.fromkeys(str(value).split()))


def _outageTimes(mc):
	"""Validate event times even in files without meter data. Times written with a UTC
	offset keep their clock time, so their dates and years compare with the study period."""
	start = pd.to_datetime(mc['Start'])
	finish = pd.to_datetime(mc['Finish'])
	seconds = (finish - start).dt.total_seconds()
	if seconds.isna().any() or (seconds < 0).any():
		raise ValueError('Each outage needs a start and a finish at or after the start.')
	if start.dt.tz is not None:
		start, finish = start.dt.tz_localize(None), finish.dt.tz_localize(None)
	return start, finish, seconds


def _threshold(seconds):
	threshold = float(seconds)
	if not math.isfinite(threshold) or threshold < 0:
		raise ValueError('The sustained outage threshold must be nonnegative and finite.')
	return threshold


def _dailyOutages(mc, threshold, ice=None):
	"""Assign each interruption and its entire duration to its start date.
	With ICE settings, also total each day's estimated customer cost."""
	start, _, seconds = _outageTimes(mc)
	counts = mc['Meters Affected'].map(lambda value: len(_meters(value))).astype(int)
	sustained = counts.where(seconds > threshold, 0)
	# Sum customer-seconds first so equivalent days do not depend on the number of rows.
	columns = {'interruptions': sustained, 'momentary': counts - sustained, 'seconds': seconds * sustained}
	if ice is not None:
		columns['cost'] = counts * _icePerCustomer(ice, seconds, seconds > threshold)
		columns['longEvents'] = ((seconds > _ICE_HOURS[-1] * 3600) & (sustained > 0)).astype(int)
	daily = pd.DataFrame(columns).groupby(start.dt.normalize()).sum()
	daily['minutes'] = daily.pop('seconds') / 60
	return daily


def _customers(numberOfCustomers):
	customers = float(numberOfCustomers)
	if not customers.is_integer() or customers <= 0:
		raise ValueError('Number of customers must be a positive integer.')
	return customers


def _dateInput(inputs, key, label):
	raw = str(inputs.get(key) or '').strip()
	if not raw:
		return None
	try:
		if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', raw):
			raise ValueError
		return pd.Timestamp(datetime.date.fromisoformat(raw))
	except (ValueError, OverflowError):
		raise ValueError(f'{label} must be a calendar date written YYYY-MM-DD, or blank.') from None


def _wholeYears(firstYear, lastYear):
	return pd.Timestamp(firstYear, 1, 1), pd.Timestamp(lastYear + 1, 1, 1)


def _studyPeriod(starts, inputs):
	"""Return the study period as a half-open [start, end) pair of timestamps.
	The end date input is inclusive. A blank start or end defaults to January 1 of the
	first outage start year or December 31 of the last, so the default covers whole
	calendar years and counts a year without outages as a year without interruptions."""
	first = _dateInput(inputs, 'studyStart', 'Study period start')
	last = _dateInput(inputs, 'studyEnd', 'Study period end')
	default = _wholeYears(starts.min().year, starts.max().year)
	first = default[0] if first is None else first
	end = default[1] if last is None else last + pd.Timedelta(days=1)
	if end <= first:
		raise ValueError('The study period must end on or after the day it starts.')
	return first, end


def _years(period):
	"""Length of a period in years, counting each calendar year by its own length."""
	start, end = period
	total = 0.0
	for year in range(start.year, end.year + 1):
		yearStart, yearEnd = _wholeYears(year, year)
		overlap = min(end, yearEnd) - max(start, yearStart)
		if overlap > pd.Timedelta(0):
			total += overlap / (yearEnd - yearStart)
	return total


def _periodSummary(period, isDefault, included, excluded):
	start, end = period
	return {'start': start.date().isoformat(), 'end': (end - pd.Timedelta(days=1)).date().isoformat(),
		'days': (end - start).days, 'years': _years(period), 'default': isDefault,
		'included': int(included), 'excluded': int(excluded)}


def _periodHtml(summary):
	"""Describe the study period. Every value is escaped."""
	years = f"{summary['years']:.4g} year" + ('' if summary['years'] == 1 else 's')
	source = ('Default: whole calendar years from the first to the last outage start in the file.'
		if summary['default'] else 'You set this period.')
	return (f"<p>Study period {html.escape(summary['start'])} to {html.escape(summary['end'])} "
		f"({summary['days']} days, {html.escape(years)}). {source} "
		f"Outages that start in the period: {summary['included']}. "
		f"Outages excluded from the metrics and costs because they start outside it: {summary['excluded']}. "
		"The timeline and map still show every row.</p>")


def _indices(daily, customers, period):
	"""Annualize over the study period, even when every interruption is excluded."""
	customerYears = customers * _years(period)
	customerMinutes = customers * (period[1] - period[0]).total_seconds() / 60
	interruptions = daily.interruptions.sum()
	minutes = daily.minutes.sum()
	# Derive CAIDI before rounding. Even a nonzero SAIFI can round to zero.
	metrics = (minutes / customerYears, interruptions / customerYears,
		minutes / interruptions if interruptions else 0, 1 - minutes / customerMinutes,
		daily.momentary.sum() / customerYears)
	return tuple(round(float(value), 5) for value in metrics)


def stats(mc, sustainedOutageThresholdSeconds, numberOfCustomers, period=None):
	"""Calculate SAIDI, SAIFI, CAIDI, ASAI and MAIFI per year of the study period.
	Without a period, use whole calendar years from the first to the last outage start."""
	customers = _customers(numberOfCustomers)
	threshold = _threshold(sustainedOutageThresholdSeconds)
	if mc.empty:
		return 0, 0, 0, 0, 0
	starts = _outageTimes(mc)[0]
	period = period or _studyPeriod(starts, {})
	inside = mc[(starts >= period[0]).to_numpy() & (starts < period[1]).to_numpy()]
	return _indices(_dailyOutages(inside, threshold), customers, period)


def _rate(inputs, key, label):
	raw = str(inputs.get(key, '')).strip()
	if not raw:
		return None
	try:
		value = float(raw)
	except ValueError:
		value = math.nan
	if not math.isfinite(value) or value < 0:
		raise ValueError(f'{label} must be a finite, nonnegative number.')
	return value


# Customer interruption cost per event in 2013 US dollars, from Table ES-1 (page xii) of
# "Updated Value of Service Reliability Estimates for Electric Utility Customers in the
# United States", Lawrence Berkeley National Laboratory report LBNL-6941E, January 2015
# (https://www.osti.gov/servlets/purl/1172643). These are the averages weighted by season and
# time of day. The report sizes a momentary interruption as 5 minutes when it normalizes by
# unserved kWh, and truncates its estimates at 16 hours.
_ICE_HOURS = (5 / 60, 0.5, 1, 4, 8, 16)
_ICE_CLASSES = {
	'Residential': ('Residential', (3.9, 4.5, 5.1, 9.5, 17.2, 32.4)),
	'SmallCI': ('Small C&I (under 50,000 kWh/year)', (412, 520, 647, 1880, 4690, 9055)),
	'LargeCI': ('Medium and large C&I (over 50,000 kWh/year)', (12952, 15241, 17804, 39458, 84083, 165482)),
}


def _iceTable(inputs, key, label, default):
	"""Use the LBNL costs unless the user supplies six nonnegative costs for this class."""
	raw = str(inputs.get('iceCosts' + key) or '').strip()
	if not raw:
		return list(default), False
	try:
		values = [float(value) for value in re.split(r'[\s,]+', raw) if value]
	except ValueError:
		values = []
	if len(values) != len(_ICE_HOURS) or not all(math.isfinite(v) and v >= 0 for v in values):
		raise ValueError(f'{label} costs need six nonnegative dollar values: momentary, 30 minutes, 1, 4, 8 and 16 hours.')
	return values, True


def _iceSettings(inputs):
	"""Return None for flat rates, or the validated ICE settings. Saved studies without
	a cost method use flat rates."""
	method = str(inputs.get('costMethod') or 'flat').strip()
	if method == 'flat':
		return None
	if method != 'ice':
		raise ValueError('Choose flat rates or ICE / LBNL estimates for interruption costs.')
	shares, tables, custom = {}, {}, []
	for key, (label, default) in _ICE_CLASSES.items():
		shares[key] = _rate(inputs, 'iceShare' + key, f'{label} share')
		tables[key], changed = _iceTable(inputs, key, label, default)
		if changed:
			custom.append(label)
	if all(share is None for share in shares.values()):
		# Without class information, treat every customer as residential.
		shares['Residential'] = 100
	shares = {key: share or 0.0 for key, share in shares.items()}
	# Allow rounded entries such as three shares of 33.33%. The weights use the shares'
	# own total, so they always add up to one.
	if not math.isclose(sum(shares.values()), 100, abs_tol=0.1):
		raise ValueError('The customer class shares must add up to 100%.')
	multiplier = _rate(inputs, 'iceDollarMultiplier', 'Dollar-year multiplier')
	multiplier = 1.0 if multiplier is None else multiplier
	if multiplier <= 0:
		raise ValueError('Dollar-year multiplier must be positive.')
	return {'shares': shares, 'tables': tables, 'custom': custom, 'multiplier': multiplier,
		'hours': list(_ICE_HOURS)}


def _icePerCustomer(ice, seconds, sustained):
	"""Estimated cost of one customer interruption. Momentary interruptions, and sustained ones
	of 5 minutes or less, take the momentary cost. Longer ones interpolate linearly in hours
	between the table's durations, and those over 16 hours keep the 16-hour cost."""
	hours = np.where(sustained, np.asarray(seconds, dtype=float) / 3600, 0)
	total = sum(ice['shares'].values())
	perCustomer = sum(ice['shares'][key] / total * np.interp(hours, _ICE_HOURS, ice['tables'][key])
		for key in _ICE_CLASSES)
	return perCustomer * ice['multiplier']


def _annualReport(recorded, switched, customers, inputs, period=None):
	"""Screen one year against prior years, using the same dates in both cases.
	Every rate and threshold uses the parts of the years inside the study period."""
	if period is None:
		period = _wholeYears(int(recorded.index.year.min()), int(recorded.index.year.max()))
	first, end = period
	years = range(first.year, (end - pd.Timedelta(days=1)).year + 1)
	yearText = str(inputs.get('reportYear', '')).strip()
	if not yearText:
		year = years[-1]
	elif len(yearText) == 4 and yearText.isdecimal() and int(yearText) in years:
		year = int(yearText)
	else:
		raise ValueError(f'Report year must be a year in the study period, {years[0]} to {years[-1]}.')
	threshold = _rate(inputs, 'majorDayThreshold', 'Major-event threshold')
	if threshold == 0:
		raise ValueError('Major-event threshold must be positive or blank.')
	manual = threshold is not None
	# The five calendar years before the report year, clipped to the study period.
	historyStart = max(first, _wholeYears(year - 5, year)[0])
	yearStart, yearEnd = _wholeYears(year, year)
	history = recorded[(recorded.index >= historyStart) & (recorded.index < yearStart)]
	positive = history.minutes[history.minutes > 0] / customers
	if not manual and len(positive) >= 2:
		# IEEE 1366 2.5 beta method. A constant history needs no log/exp round trip.
		logs = np.log(positive)
		threshold = float(positive.iloc[0]) if positive.nunique() == 1 else math.exp(logs.mean() + 2.5 * logs.std(ddof=1))
	reportPeriod = (max(first, yearStart), min(end, yearEnd))
	current = recorded[(recorded.index >= reportPeriod[0]) & (recorded.index < reportPeriod[1])]
	dailySaidi = current.minutes / customers
	# A tie after converting seconds to minutes or exponentiating logs is not a major event.
	major = None
	if threshold is not None:
		tied = np.isclose(dailySaidi, threshold, rtol=1e-14, atol=0)
		major = dailySaidi[(dailySaidi > threshold) & ~tied]
	ice = _iceSettings(inputs)
	if ice is not None and ('cost' not in recorded or 'cost' not in switched):
		raise ValueError('ICE costs need daily outages computed with the ICE settings.')
	rates = [_rate(inputs, key, label) for key, label in (
		('sustainedCost', 'Sustained interruption cost'), ('hourlyCost', 'Customer-hour cost'),
		('momentaryCost', 'Momentary interruption cost'))]
	priced = ice is not None or any(rate is not None for rate in rates)
	fixed, hourly, momentary = (rate or 0 for rate in rates)

	def case(days):
		out = dict(zip(_METRIC_UNITS, _indices(days, customers, reportPeriod)))
		out.update(sustained=int(days.interruptions.sum()), customerHours=float(days.minutes.sum() / 60),
			momentary=int(days.momentary.sum()))
		if ice is not None:
			cost = float(days['cost'].sum())
			out['longEvents'] = int(days['longEvents'].sum())
		elif priced:
			cost = out['sustained'] * fixed + out['customerHours'] * hourly + out['momentary'] * momentary
		if priced:
			if not math.isfinite(cost):
				raise ValueError('Reduce the interruption rates. The total cost is too large.')
			out['cost'] = cost
		return out

	def compare(days):
		base, flisr = case(days), case(switched.loc[days.index])
		result = {'recorded': base, 'flisr': flisr}
		if priced:
			result['avoidedCost'] = base['cost'] - flisr['cost']
		return result

	historyYears = [y for y in range(year - 5, year) if y in years]
	report = dict(year=year, threshold=threshold, manual=manual, priced=priced,
		historyYears=historyYears, positiveDays=len(positive),
		# Fewer than five full years of history in the study period.
		provisional=yearStart - historyStart < yearStart - _wholeYears(year - 5, year)[0],
		reportDays=(reportPeriod[1] - reportPeriod[0]).days, yearDays=(yearEnd - yearStart).days,
		costMethod='flat' if ice is None else 'ice', allDays=compare(current))
	if ice is not None:
		report['ice'] = ice
	if major is not None:
		report['majorDays'] = {date.date().isoformat(): float(value) for date, value in major.items()}
		report['excludingMajorDays'] = compare(current.drop(major.index))
	return report


def _afterFlisr(mc, pathToOmd, pathToTieLines, checkVoltages=False):
	"""Retain every event and remove only meters powered after a successful isolation."""
	with open(pathToOmd) as feeder:
		tree = json.load(feeder)['tree']
	ties = flisr._readTies(pathToTieLines)
	coverage = dict(isolated=0, unmatched=0, notIsolated=0, noMeters=0)
	cache = {}
	states = {}
	if checkVoltages:
		# The OMD is a GridLAB-D feeder. Only the optional post-switch check
		# runs a power flow, using the same converter as voltageDrop.
		normal = dssReliability.energized(tree)
	remaining = []
	# Only cache the subset of energized nodes mentioned in this outage file.
	meterLists = mc['Meters Affected'].map(_meters)
	meterNames = {meter for meters in meterLists for meter in meters}
	for name, meters in zip(mc.get('Object Name', [''] * len(mc)), meterLists):
		if not meters:
			coverage['noMeters'] += 1
			remaining.append('')
			continue
		line = '' if pd.isna(name) else str(name).strip()
		if line not in cache:
			plan = flisr.switchingPlan(tree, ties, line) if line else None
			if plan is None:
				cache[line] = ('unmatched', set())
			elif not plan['isolated']:
				cache[line] = ('notIsolated', set())
			else:
				live = plan['powered']
				if checkVoltages:
					# Many faults leave exactly the same breakers and ties closed.
					state = tuple(tuple(sorted(obj['name'] for obj in plan[key]))
						for key in ('bestReclosers', 'bestTies'))
					if state not in states:
						states[state] = normal & dssReliability.energized(plan['tree'])
					live = live & states[state]
				powered = meterNames & live
				powered.update(alias for alias, name in plan['aliases'].items() if name in live)
				cache[line] = ('isolated', powered)
		status, powered = cache[line]
		coverage[status] += 1
		remaining.append(' '.join(meter for meter in meters if meter not in powered))
	if checkVoltages:
		coverage['openDssStates'] = len(states)
	adjusted = mc.copy()
	adjusted['Meters Affected'] = remaining
	return adjusted, coverage


_METRIC_UNITS = {
	'SAIDI': 'min/customer/year', 'SAIFI': 'interruptions/customer/year',
	'CAIDI': 'min/interruption', 'ASAI': 'fraction', 'MAIFI': 'interruptions/customer/year'
}


def _metricsHtml(metrics):
	headings = ''.join(f'<th>{name}<br><small>{unit}</small></th>' for name, unit in _METRIC_UNITS.items())
	values = ''.join(f'<td>{metrics[name]}</td>' for name in _METRIC_UNITS)
	return f'<table><thead><tr>{headings}</tr></thead><tbody><tr>{values}</tr></tbody></table>'


def outageCostAnalysis(pathToOmd, pathToCsv, workDir, generateRandom, graphData, numberOfCustomers, sustainedOutageThreshold, causeFilter, componentTypeFilter, faultTypeFilter, timeMinFilter, timeMaxFilter, meterMinFilter, meterMaxFilter, durationMinFilter, durationMaxFilter, gridLinesStr, faultsGeneratedStr, test, depDist, pathToTieLines, reportInputs=None):
	"""Calculate reliability metrics and plot the faults and timeline."""
	if not workDir:
		workDir = tempfile.mkdtemp()
	os.makedirs(workDir, exist_ok=True)
	# Line and meter names are identifiers. Preserve leading zeroes and blank cells.
	mc = pd.read_csv(pathToCsv, dtype=str, keep_default_na=False)
	reliability = {}
	metrics = flisrMetrics = 'Reliability metrics require outage rows with Start, Finish and Meters Affected.'
	if {'Start', 'Finish', 'Meters Affected'}.issubset(mc.columns) and not mc.empty:
		inputs = reportInputs or {}
		customers = _customers(numberOfCustomers)
		threshold = _threshold(sustainedOutageThreshold)
		ice = _iceSettings(inputs)
		# Validate every row, then keep the outages that start in the study period.
		starts = _outageTimes(mc)[0]
		period = _studyPeriod(starts, inputs)
		inside = ((starts >= period[0]) & (starts < period[1])).to_numpy()
		events = mc[inside].reset_index(drop=True)
		isDefault = not any(str(inputs.get(key) or '').strip() for key in ('studyStart', 'studyEnd'))
		recorded = _dailyOutages(events, threshold, ice)
		before = _indices(recorded, customers, period)
		checkVoltages = inputs.get('flisrEngine') == 'OpenDSS'
		adjusted, coverage = _afterFlisr(events, pathToOmd, pathToTieLines, checkVoltages)
		switched = _dailyOutages(adjusted, threshold, ice)
		after = _indices(switched, customers, period)
		reliability = {'baseline': dict(zip(_METRIC_UNITS, before)),
			'flisr': dict(zip(_METRIC_UNITS, after)), 'flisrCoverage': coverage,
			'period': _periodSummary(period, isDefault, inside.sum(), len(mc) - inside.sum()),
			'annual': _annualReport(recorded, switched, customers, inputs, period)}
		metrics = _periodHtml(reliability['period']) + _metricsHtml(reliability['baseline'])
		flisrMetrics = _metricsHtml(reliability['flisr']) + (
			f"<p>FLISR isolated {coverage['isolated']} faults. "
			f"No restoration credit for {coverage['unmatched']} unmatched lines or "
			f"{coverage['notIsolated']} faults that could not be isolated. "
			f"{coverage['noMeters']} events listed no meters.</p>")
		if checkVoltages:
			flisrMetrics += (f"<p>OpenDSS checked the original feeder and {coverage['openDssStates']} distinct switching states. "
				"Restored meters must have voltage on all required phases. This assumes immediate switching and does not check thermal limits.</p>")
		else:
			flisrMetrics += "<p>This estimate assumes immediate switching and uses feeder connectivity only.</p>"
	for filename, report in [('statsCalc.html', metrics), ('flisrStatsCalc.html', flisrMetrics)]:
		with open(pJoin(workDir, filename), 'w') as statsFile:
			statsFile.write(report)

	outageMap = geo.omdGeoJson(pathToOmd, conversion=False)

	def pullFaultForGraph(mc, meterMinFilter, meterMaxFilter, durationMinFilter, durationMaxFilter):
		entry = mc.loc[row, 'Location']
		coord1, coord2, coords = coordsFromString(entry)
		if 'Cause' in mc.columns:
			cause = mc.loc[row, 'Cause']
		else:
			cause = 'None'
		if 'Meters Affected' in mc.columns:
			meters = _meters(mc.loc[row, 'Meters Affected'])
			lis = ' '.join(meters)
			meterCount = len(meters)
		else:
			lis = ''
			meters = []
			meterCount = 0
			meterMinFilter = -10e10
			meterMaxFilter = 10e10
		if 'Start' in mc.columns and 'Finish' in mc.columns:
			duration = datetime_to_float(datetime.datetime.strptime(mc.loc[row, 'Finish'], '%Y-%m-%d %H:%M:%S')) - datetime_to_float(datetime.datetime.strptime(mc.loc[row, 'Start'], '%Y-%m-%d %H:%M:%S'))
			time = datetime_to_float(datetime.datetime.strptime(mc.loc[row, 'Finish'], '%Y-%m-%d %H:%M:%S'))
			timeMin = datetime_to_float(datetime.datetime.strptime(timeMinFilter, '%Y-%m-%d %H:%M:%S'))
			timeMax = datetime_to_float(datetime.datetime.strptime(timeMaxFilter, '%Y-%m-%d %H:%M:%S'))
			start = str(mc.loc[row, 'Start'])
		else:
			duration = 0.0
			time = 0.0
			timeMin = -10e10
			timeMax = 10e10
			durationMinFilter = -10e10
			durationMaxFilter = 10e10
			start = ''

		if 'Component Type' in mc.columns:
			componentType = mc.loc[row, 'Component Type']
		else:
			componentType = 'None'
		if 'Fault Type' in mc.columns:
			faultType = mc.loc[row, 'Fault Type']
		else:
			faultType = 'None'
		return coords, coord1, coord2, duration, time, timeMin, timeMax, durationMinFilter, durationMaxFilter, start, cause, lis, meters, meterCount, meterMinFilter, meterMaxFilter, componentType, faultType

	# Graph input fault data if the user requests
	if graphData in ('0', '1') and 'Location' in mc:
		row = 0
		row_count_mc = mc.shape[0]
		while row < row_count_mc:
			if not mc.loc[row, 'Location'].strip():
				row += 1
				continue
			coords, coord1, coord2, duration, time, timeMin, timeMax, durationMinFilter, durationMaxFilter, start, cause, lis, meters, meterCount, meterMinFilter, meterMaxFilter, componentType, faultType = pullFaultForGraph(mc, meterMinFilter, meterMaxFilter, durationMinFilter, durationMaxFilter)

			Dict = {}
			Dict['geometry'] = {'type': 'Point', 'coordinates': [coord1, coord2]}
			Dict['type'] = 'Feature'
			Dict['properties'] = {'name': 'Old_Fault_' + str(row+1), 
								  'meterCount': int(meterCount), 
								  'time': time, 
								  'timeMin':timeMin, 
								  'timeMax':timeMax, 
								  'meterMinFilter': int(meterMinFilter), 
								  'meterMaxFilter': int(meterMaxFilter), 
								  'cause': str(cause), 
								  'componentType': str(componentType), 
								  'faultType': str(faultType), 
								  'componentFilter':str(componentTypeFilter), 
								  'faultFilter': str(faultTypeFilter), 
								  'causeFilter': causeFilter, 
								  'duration': int(duration), 
								  'durationMinFilter': int(durationMinFilter), 
								  'durationMaxFilter': int(durationMaxFilter), 
								  'meters': lis,
								  'pointColor': 'blue', 
								  'popupContent': '<br><br>Fault start time: <b>' + str(start) + '</b><br> Fault duration: <b>' + str(duration) + ' seconds</b><br>Location: <b>' + str(coords) + '</b><br>Cause: <b>' + html.escape(str(cause)) + '</b><br>Meters Affected: <b><br>' + html.escape(lis) + '</b><br>Count of Meters Affected: <b>' + str(len(meters)) + '</b><br>Line Type: <b>' + html.escape(str(componentType)) + '</b><br>Fault Type: <b>' + html.escape(str(faultType)) + '</b>.'}
			outageMap['features'].append(Dict)
			row += 1

	# generate new fault data if the user requests
	mc1 = None
	generationNote = ''
	if generateRandom == '2':
		gridLines = int(gridLinesStr)
		faultsGenerated = int(faultsGeneratedStr)
		try:
			mc1 = randomFaultsRefined(pathToCsv, pathToOmd, workDir, gridLines, faultsGenerated, test, componentTypeFilter, depDist)
		except _NoMatchingOutages as exc:
			generationNote = f'Skipped the Lattice Method. {exc}'
	elif generateRandom == '1':
		faultsGenerated = int(faultsGeneratedStr)
		mc1 = randomFault(pathToCsv, faultsGenerated, test, depDist)
	# graph the generated faults if the user requests
	if mc1 is not None and graphData in ('0', '2'):
		row = 0
		row_count_mc1 = mc1.shape[0]
		while row < row_count_mc1:
			
			coords, coord1, coord2, duration, time, timeMin, timeMax, durationMinFilter, durationMaxFilter, start, cause, lis, meters, meterCount, meterMinFilter, meterMaxFilter, componentType, faultType = pullFaultForGraph(mc1, meterMinFilter, meterMaxFilter, durationMinFilter, durationMaxFilter)

			Dict = {}
			Dict['geometry'] = {'type': 'Point', 'coordinates': [coord1, coord2]}
			Dict['type'] = 'Feature'
			Dict['properties'] = {'name': 'New_Fault_' + str(row+1), 
								  'meterCount': int(meterCount), 
								  'time': time, 
								  'timeMin':timeMin, 
								  'timeMax':timeMax, 
								  'meterMinFilter': int(meterMinFilter), 
								  'meterMaxFilter': int(meterMaxFilter), 
								  'cause': str(cause), 
								  'componentType': str(componentType), 
								  'faultType': str(faultType), 
								  'componentFilter':str(componentTypeFilter), 
								  'faultFilter': str(faultTypeFilter), 
								  'causeFilter': causeFilter, 
								  'duration': int(duration), 
								  'durationMinFilter': int(durationMinFilter), 
								  'durationMaxFilter': int(durationMaxFilter), 
								  'meters': lis, 
								  'pointColor': 'red', 
								  'popupContent': '<br><br>Fault start time: <b>' + str(start) + '</b><br> Fault duration: <b>' + str(duration) + ' seconds</b><br>Location: <b>' + str(coords) + '</b><br>Cause: <b>' + html.escape(str(cause)) + '</b><br>Meters Affected: <b><br>' + html.escape(lis) + '</b><br>Count of Meters Affected: <b>' + str(len(meters)) + '</b><br>Line Type: <b>' + html.escape(str(componentType)) + '</b><br>Fault Type: <b>' + html.escape(str(faultType)) + '</b>.'}
			outageMap['features'].append(Dict)
			row += 1

		# stacked bar chart to show outage timeline for generated random faults
		if 'Start' in mc1.columns:
			if 'Meters Affected' in mc1.columns:
				SAIDI1, SAIFI1, CAIDI1, ASAI1, MAIFI1 = stats(mc1, sustainedOutageThreshold, numberOfCustomers)
				print('Reliability Metrics for the new outages:\nSAIDI: ' + str(SAIDI1) + '\nSAIFI: ' + str(SAIFI1) + '\nCAIDI: ' + str(CAIDI1) + '\nASAI: ' + str(ASAI1) + '\nMAIFI: ' + str(MAIFI1))
			else:
				print('There is no data on number of meters affected for the new outages.')
			timeline1 = _timeline(mc1)
		else: timeline1 = None
	else: timeline1 = None

	shutil.copy(omf.omfDir + '/templates/geoJsonMap.html', workDir)
	with open(pJoin(workDir,'geoJsonFeatures.js'),'w') as outFile:
		outFile.write('var geojson =')
		json.dump(outageMap, outFile, indent=4)

	#Save geojson dict to then read into outdata in work function below
	with open(pJoin(workDir,'geoDict.js'),'w') as outFile:
		json.dump(outageMap, outFile, indent=4)

	return {'timeline': _timeline(mc), 'timeline1': timeline1, 'reliability': reliability, 'generationNote': generationNote}


def _timeline(outages):
	"""Stack outage durations in seconds by the one-based day of the finish time."""
	from itertools import zip_longest

	if 'Start' not in outages or 'Finish' not in outages:
		return None
	_, finish, seconds = _outageTimes(outages)
	days = range(1, 367 if finish.dt.is_leap_year.any() else 366)
	durations = [[] for _ in days]
	for day, duration in zip(finish.dt.dayofyear, seconds):
		durations[day - 1].append(duration)

	# Each layer contributes at most one segment per day. Preserve the order in the file.
	traces = [go.Bar(name=f'Fault {i}', x=list(days), y=layer)
		for i, layer in enumerate(zip_longest(*durations, fillvalue=0), 1)]
	return go.Figure(data=traces, layout=dict(barmode='stack', showlegend=False,
		xaxis_title='Day of the year', yaxis_title='Outage time (seconds)'))


def work(modelDir, inputDict):
	"""Run the outage cost model and return the report data used by the OMF interface."""
	outData = {}

	# Write in the feeder
	feederName = __neoMetaModel__.selectedFeederName(modelDir, inputDict)
	# Run the main functions of the program
	pathToData = pJoin(modelDir, inputDict['outageDataFileName'])
	pathToData1 = pJoin(modelDir, inputDict['tieDataFileName'])
	plotOuts = outageCostAnalysis(
		modelDir + '/' + feederName + '.omd', #OMD Path
		pathToData,
		modelDir, #Work directory.
		inputDict['generateRandom'],
		inputDict['graphData'],
		inputDict['numberOfCustomers'],
		inputDict['sustainedOutageThreshold'],
		inputDict['causeFilter'],
		inputDict['componentTypeFilter'],
		inputDict['faultTypeFilter'],
		inputDict['timeMinFilter'],
		inputDict['timeMaxFilter'],
		inputDict['meterMinFilter'],
		inputDict['meterMaxFilter'],
		inputDict['durationMinFilter'],
		inputDict['durationMaxFilter'],
		inputDict['gridLinesStr'],
		inputDict['faultsGeneratedStr'],
		inputDict['test'],
		inputDict['depDist'],
		pathToData1, reportInputs=inputDict)
	
	outData['reliability'] = plotOuts['reliability']
	outData['generationNote'] = plotOuts['generationNote']
	with open(pJoin(modelDir,'statsCalc.html'),'rb') as inFile:
		outData['statsHtml'] = inFile.read().decode()
	with open(pJoin(modelDir,'flisrStatsCalc.html'),'rb') as inFile:
		outData['flisrStatsHtml'] = inFile.read().decode()

	#The geojson dictionary to load into the outageCost.py template
	with open(pJoin(modelDir,'geoDict.js'),'rb') as inFile:
		outData['geoDict'] = inFile.read().decode()

	# Plotly outputs
	layoutOb = go.Layout()
	outData['timelineData'] = plotlyJson(plotOuts.get('timeline',{}))
	outData['timelineLayout'] = json.dumps(layoutOb, cls=py.utils.PlotlyJSONEncoder)
	outData['timeline1Data'] = plotlyJson(plotOuts.get('timeline1',{}))
	outData['timeline1Layout'] = json.dumps(layoutOb, cls=py.utils.PlotlyJSONEncoder)

	# Stdout/stderr.
	outData['stdout'] = 'Success'
	outData['stderr'] = ''
	return outData

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultInputs = {
		'modelType': modelName,
		'feederName1': 'Olin Barre Fault Test 2',
		'flisrEngine': 'Connectivity',
		'generateRandom': '0',
		'graphData': '1',
		'numberOfCustomers': '192',
		'sustainedOutageThreshold': '200',
		'studyStart': '',
		'studyEnd': '',
		'reportYear': '',
		'majorDayThreshold': '',
		'costMethod': 'flat',
		'sustainedCost': '',
		'hourlyCost': '',
		'momentaryCost': '',
		'iceShareResidential': '100',
		'iceShareSmallCI': '0',
		'iceShareLargeCI': '0',
		'iceCostsResidential': '',
		'iceCostsSmallCI': '',
		'iceCostsLargeCI': '',
		'iceDollarMultiplier': '1',
		'causeFilter': '0',
		'componentTypeFilter': 'overhead_line',
		'faultTypeFilter': 'All',
		'timeMinFilter': '2000-01-01 00:00:01',
		'timeMaxFilter': '2000-12-15 00:00:30',
		'meterMinFilter': '0',
		'meterMaxFilter': '100',
		'durationMinFilter': '120',
		'durationMaxFilter': '1000000',
		'outageFileName': 'olin-barre-outages-named-meters.csv',
		'gridLinesStr': '100',
		'faultsGeneratedStr': '1000',
		'test': 'dependent',
		'depDist': '0',
		'outageDataFileName': 'input_outage.csv',
		'tieFileName': 'olin-barre-tie-switches.csv',
		'tieDataFileName': 'input_tie.csv',
	}
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs, files={'outageDataFileName': 'reliability/olin-barre-outages-named-meters.csv', 'tieDataFileName': 'reliability/olin-barre-tie-switches.csv'})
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
	# Create New, then generate faults with the Simple Method and map them with the input's faults.
	new(modelLoc)
	with open(pJoin(modelLoc, 'allInputData.json')) as f:
		inputDict = json.load(f)
	with open(pJoin(modelLoc, 'allInputData.json'), 'w') as f:
		json.dump(inputDict | {'generateRandom': '1', 'graphData': '0'}, f, indent=4)
	# Pre-run.
	# renderAndShow(modelLoc)
	# Run the model.
	__neoMetaModel__.runForeground(modelLoc)
	# Show the output.
	__neoMetaModel__.renderAndShow(modelLoc)
	with open(pJoin(modelLoc, 'allOutputData.json')) as f:
		outData = json.load(f)
	newFaults = [feature for feature in json.loads(outData['geoDict'])['features'] if feature['properties'].get('pointColor') == 'red']
	assert len(newFaults) == int(inputDict['faultsGeneratedStr']), 'The map shows every generated fault.'
	assert json.loads(outData['timeline1Data'])['data'], 'The generated faults have a timeline.'
	# The Lattice Method spends about 15 s matching the default file's outages to feeder lines, so check it on the first 100.
	pd.read_csv(pJoin(modelLoc, inputDict['outageDataFileName']), nrows=100).to_csv(pJoin(modelLoc, 'latticeTest.csv'), index=False)
	latticeFaults = randomFaultsRefined(pJoin(modelLoc, 'latticeTest.csv'), pJoin(modelLoc, inputDict['feederName1'] + '.omd'), modelLoc, 10, 10, inputDict['test'], inputDict['componentTypeFilter'], inputDict['depDist'])
	assert len(latticeFaults) == 10, 'The Lattice Method generates every fault.'

if __name__ == '__main__':
	_tests()
