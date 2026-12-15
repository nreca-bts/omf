"""
This model generates a communications network on top of a feeder. It calculates the cost
of the communications network equipment and if the bandwidth is sufficient to handle
each meter sending a packet simultaneously.
"""

import os, datetime, shutil, math, json, re
from os.path import join as pJoin
from omf.solvers import comms
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *


# Model metadata:
tooltip = "Calculate the bandwidth requirements for a communications system on a feeder"
modelName, template = __neoMetaModel__.metadata(__file__)
feederEngine = 'GridLAB-D'
hidden = False

def _nonnegative(value, name):
	number = float(value)
	if not math.isfinite(number) or number < 0:
		raise ValueError(f'{name} must be a finite, nonnegative number.')
	return number


def _overloaded(data):
	use, capacity = data['bandwidthUse'], data['bandwidthCapacity']
	# Summing decimal rates can exceed an exactly matched limit by a few ulps.
	return use > capacity and not math.isclose(use, capacity, rel_tol=1e-12)


def _lengthFeet(value):
	"""Normalize explicit line units to feet. Unqualified GridLAB-D lengths are already feet."""
	match = re.fullmatch(r'([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)\s*([a-z]*)',
		str(value).strip().lower())
	factors = {'': 1, 'ft': 1, 'feet': 1, 'in': 1 / 12, 'mi': 5280,
		'm': 1 / 0.3048, 'km': 1000 / 0.3048, 'cm': 0.01 / 0.3048}
	if not match or match[2] not in factors:
		raise ValueError(f'Invalid feeder line length {value!r}. Use feet, in, mi, m, km or cm.')
	return _nonnegative(float(match[1]) * factors[match[2]], 'Feeder line length')


def _bandwidthGraph(path):
	"""Normalize lengths before graph conversion without rewriting the source OMD."""
	with open(path) as source:
		tree = json.load(source)['tree']
	for item in tree.values():
		if 'from' in item and 'to' in item and 'length' in item:
			item['length'] = _lengthFeet(item['length'])
	return comms.graphValidator(path, comms.treeToCommsDiNxGraph(tree))


def work(modelDir, inputDict):
	"""
	Run the comms bandwidth model analysis and return the output data used by the OMF
	interface.
	"""
	outData = {}
	feeders = [x[:-4] for x in os.listdir(modelDir) if x.endswith('.omd')]
	feederName = inputDict.get('feederName1')
	if feederName not in feeders:
		if len(feeders) != 1:
			raise ValueError('Select a feeder for the communications analysis.')
		feederName = feeders[0]
	inputDict['feederName1'] = feederName
	feederPath = pJoin(modelDir, feederName + '.omd')
	feeder = _bandwidthGraph(feederPath)

	#set the omc objects
	comms.setSmartMeters(feeder)
	if not any(data.get('smartMeter') for _, data in feeder.nodes(data=True)):
		raise ValueError('The communications analysis requires at least one meter or triplex_meter.')
	comms.setRFCollectors(feeder)
	comms.setFiber(feeder)
	comms.setRF(feeder)

	#Calculate the bandwidth capacities
	comms.setSmartMeterBandwidth(feeder, packetSize=_nonnegative(inputDict['meterPacket'], 'meterPacket'))
	comms.setRFCollectorCapacity(feeder, rfBandwidthCap=_nonnegative(inputDict['rfCapacity'], 'rfCapacity'))
	comms.setFiberCapacity(feeder, fiberBandwidthCap=_nonnegative(inputDict['fiberCapacity'], 'fiberCapacity'), setSubstationBandwidth=True)
	comms.setRFEdgeCapacity(feeder)

	#calculate the bandwidth use
	comms.calcBandwidth(feeder)

	fiber = {(u, v): edge for u, v, edge in feeder.edges(data=True) if edge.get('fiber')}
	collectors = {n: data for n, data in feeder.nodes(data=True) if data.get('rfCollector')}
	outData['overloadedFiber'] = [link for link, data in fiber.items() if _overloaded(data)]
	outData['overloadedCollectors'] = [n for n, data in collectors.items() if _overloaded(data)]
	outData['fiberStatus'] = 'insufficient' if outData['overloadedFiber'] else 'passed'
	outData['collectorStatus'] = 'insufficient' if outData['overloadedCollectors'] else 'passed'
	outData['totalBandwidth'] = math.fsum(data['bandwidthUse'] for data in collectors.values())
	outData['peakFiberBandwidth'] = max((data['bandwidthUse'] for data in fiber.values()), default=0)
	outData['peakCollectorBandwidth'] = max((data['bandwidthUse'] for data in collectors.values()), default=0)

	#cost calculations

	outData['fiber_cost'] = comms.getFiberCost(feeder, _nonnegative(inputDict.get('fiber_cost', 0), 'fiber_cost'))
	outData['rf_collector_cost'] = comms.getrfCollectorsCost(feeder, _nonnegative(inputDict.get('rf_collector_cost', 0), 'rf_collector_cost'))
	outData['smart_meter_cost'] = comms.getsmartMetersCost(feeder, _nonnegative(inputDict.get('smart_meter_cost', 0), 'smart_meter_cost'))

	outData['total_cost'] = outData['fiber_cost'] + outData['rf_collector_cost'] + outData['smart_meter_cost']

	comms.saveOmc(comms.graphGeoJson(feeder), modelDir, feederName)
	outData["stdout"] = "Success"
	outData["stderr"] = ""
	return outData

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultInputs = {
		"modelType": modelName,
		"fiberCapacity": 10**6,
		"rfCapacity": 10**3*5,
		"meterPacket": 10,
		"feederName1":"Olin Barre LatLon",
		"fiber_cost": 3,
		"rf_collector_cost": 30000,
		"smart_meter_cost": 1000,
		"created":str(datetime.datetime.now())
	}
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs)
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
