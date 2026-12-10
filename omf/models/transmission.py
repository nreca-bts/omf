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
from pypower.api import ppoption, runpf
from pypower.idx_brch import F_BUS, T_BUS, BR_STATUS
from pypower.idx_bus import BUS_I, BUS_TYPE, REF, NONE, PD, QD, GS, BS, VM, VA
from pypower.idx_gen import GEN_BUS, GEN_STATUS, PG, QG, QMAX, QMIN
from omf import transmission as network
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = "The transmission model imports, runs and visualizes MATPOWER transmission and generation simulations."
hidden = False

def work(modelDir, inputDict):
	''' Run the model in its directory.'''
	outData = {
		'tableData' : {'volts': [[],[]], 'powerReal' : [[],[]], 'powerReact' : [[],[]]},
		# 'charts' : {'volts' : '', 'powerReact' : '', 'powerReal' : ''},
		'voltsChart' : '', 'powerReactChart' : '', 'powerRealChart' : '',
		'stdout' : '', 'stderr' : ''
		}
	# Read the network.
	try:
		networkName = [x for x in os.listdir(modelDir) if x.endswith('.omt')][0][0:-4]
	except:
		networkName = 'case9'
	with open(pJoin(modelDir,networkName+".omt")) as f:
		networkJson = json.load(f)
	case = network.netToPpc(networkJson)
	bus, gen, branch = case['bus'], case['gen'], case['branch']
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
	# Reactive limits are not enforced. With equal limits PYPOWER splits a bus's reactive power evenly among its generators; an infinite limit would make it NaN.
	gen[:, [QMAX, QMIN]] = 0
	# Solve the AC power flow with PYPOWER's defaults: Newton-Raphson, 1e-8 per unit tolerance, at most 10 iterations.
	# Start from the stored bus voltages, as MATPOWER does (pandapower ignored them), and if that fails, once more from a flat start.
	options = ppoption(VERBOSE=0, OUT_ALL=0)
	results, success = runpf(case, options)
	if not success:
		bus[:, VM], bus[:, VA] = 1, 0
		results, success = runpf(case, options)
	if not success:
		raise ValueError('The power flow did not converge from the stored bus voltages or from a flat start. Check the network for loads it cannot carry and for bad branch data.')
	# Report the net power each bus draws (load plus shunt minus generation), and no voltage or power for a bus out of service.
	# Label the buses as pandapower did: bus0 is bus 1.
	bus, gen = results['bus'], results['gen']
	off = bus[:, BUS_TYPE] == NONE
	genAtBus = gen[:, GEN_BUS, None] == bus[:, BUS_I]
	bus_labels = [f'bus{int(x) - 1}' for x in bus[:, BUS_I]]
	volt_amounts = np.where(off, np.nan, bus[:, VM]).tolist()
	pow_amounts = np.where(off, 0, bus[:, PD] + bus[:, GS] * bus[:, VM]**2 - gen[:, PG] @ genAtBus).tolist()
	react_amounts = np.where(off, 0, bus[:, QD] - bus[:, BS] * bus[:, VM]**2 - gen[:, QG] @ genAtBus).tolist()
	outData['tableData'] = {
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
	# Create chart
	nodeVolts = outData["tableData"]["volts"][1]
	minNum = min(nodeVolts)
	maxNum = max(nodeVolts)
	norm = matplotlib.colors.Normalize(vmin=minNum, vmax=maxNum, clip=True)
	cmViridis = plt.get_cmap('viridis')
	mapper = cm.ScalarMappable(norm=norm, cmap=cmViridis)
	mapper._A = []
	fig, ax = plt.subplots(figsize=(10,10))
	plt.colorbar(mapper, ax=ax)
	ax.axis('off')
	plt.tight_layout()
	ax.invert_yaxis() # HACK: to make latitudes show up right. TODO: y-flip the transEdit.html and remove this.
	ax.set_aspect('equal')
	busLocations = {}
	i = 0
	for busName, busInfo in networkJson["bus"].items():
		y = float(busInfo["latitude"])
		x = float(busInfo["longitude"])
		plt.plot([x], [y], marker='o', markersize=12.0, color=mapper.to_rgba(nodeVolts[i]), zorder=5)  
		busLocations[busName] = [x, y]
		i = i + 1
	for genName, genInfo in networkJson["gen"].items():
		x,y =  busLocations[genInfo["bus"]]
		plt.plot([x], [y], 's', color='gray', zorder=10, markersize=6.0)
	for branchName, branchInfo in networkJson["branch"].items():
		x1, y1 = busLocations[branchInfo["fbus"]]
		x2, y2 = busLocations[branchInfo["tbus"]]
		plt.plot([x1, x2], [y1,y2], color='black', marker = '', zorder=0)
	plt.savefig(modelDir + '/output.png')
	with open(pJoin(modelDir,"output.png"),"rb") as inFile:
		outData["chart"] = base64.standard_b64encode(inFile.read()).decode('ascii')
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
		shutil.copy(pJoin(__neoMetaModel__._omfDir,"static","SimpleNetwork.json"),pJoin(modelDir,"case9.omt"))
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
