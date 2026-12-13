"""
The networkStructure model takes in a feeder system and a .csv file containing voltage
data, then compares the actual connectivity of the system to connectivity arrived at by
minimizing distances and difference in voltages between nodes. It can also take in a
list of training data as a .csv file and train a machine learning model to determine
connectivity using support vector machines.
"""
import json, os, shutil, base64
from itertools import combinations, takewhile
from pathlib import Path
from os.path import join as pJoin
import pandas as pd
import networkx as nx
from sklearn import svm
from sklearn import metrics
import numpy as np
from scipy.spatial.distance import cdist
from matplotlib import pyplot as plt
import omf
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
tooltip = 'networkStructure determines whether connectivity information is correct, given voltage and/or distance information.'
modelName, template = __neoMetaModel__.metadata(__file__)
# Simulation engine whose feeder format this model needs; checked before each run and shown in the feeder map.
feederEngine = 'GridLAB-D'
hidden = True
	
def _coordinates(tree, names):
	"""Read measured positions by exact ID. Map rendering can invent missing positions."""
	objects = {str(obj.get('name', obj.get('object'))): obj for obj in tree.values()
		if 'name' in obj or ':' in obj.get('object', '')}
	rows = []
	for name in names:
		try:
			obj = objects[name]
			x, y = float(obj['longitude']), float(obj['latitude'])
		except (KeyError, ValueError, TypeError) as exc:
			raise ValueError(f'Distance analysis needs coordinates for node {name}.') from exc
		if not np.isfinite([x, y]).all():
			raise ValueError(f'Invalid coordinates for node {name}.')
		rows.append((name, x, y))
	return pd.DataFrame(rows, columns=['node_name', 'coord1', 'coord2'])


def _voltages(path, names, aliases=None):
	"""Align voltage rows to the same node IDs used for the feeder graph."""
	cols = [f'volt{phase}_{part}' for phase in 'ABC' for part in ('real', 'imag')]
	# A raw GridLAB-D voltdump starts with a timestamp line. Skipping only
	# leading metadata keeps '#' intact in node identifiers.
	with open(path, encoding='utf-8-sig') as source:
		skip = sum(1 for _ in takewhile(lambda line: line.startswith('#'), source))
	data = pd.read_csv(path, dtype=str, keep_default_na=False, usecols=['node_name'] + cols, skiprows=skip)
	if aliases:
		data['node_name'] = data['node_name'].replace(aliases)
	data = data[data.node_name.isin(names)].set_index('node_name')
	if data.index.has_duplicates:
		raise ValueError('Provide one voltage snapshot per feeder node. Duplicate node names found.')
	missing = set(names) - set(data.index)
	if missing:
		raise ValueError('Voltage data missing for feeder nodes: ' + ', '.join(sorted(missing)[:10]))
	data = data.loc[names, cols].astype(float)
	if not np.isfinite(data.to_numpy()).all():
		raise ValueError('Voltage data must contain finite readings for each phase.')
	return data.reset_index()


def _network(pathToOmd, pathToCsv, workDir, useDist, useVolt):
	"""Compute the observed edge set and each requested tree on one stable node order."""
	if useDist != 'True' and useVolt != 'True':
		raise ValueError('Either voltage or distance data must be used.')
	with open(pathToOmd) as f:
		tree = json.load(f)['tree']
	# A numbered terminal can be referenced by either its class:id or its
	# explicit name. A single endpoint must keep one identity across links.
	aliases = {obj['object']: str(obj['name']) for obj in tree.values()
		if ':' in obj.get('object', '') and 'name' in obj}
	links = {'underground_line', 'overhead_line', 'triplex_line', 'switch', 'recloser',
		'sectionalizer', 'transformer', 'fuse', 'regulator', 'series_reactor'}
	pairs = set()
	for obj in tree.values():
		if obj.get('object', '').partition(':')[0] in links and 'from' in obj and 'to' in obj:
			a, b = (aliases.get(str(obj[key]), str(obj[key])) for key in ('from', 'to'))
			if a != b:
				pairs.add(tuple(sorted((a, b))))
	if not pairs:
		raise ValueError('The feeder must have at least one connection between distinct nodes.')
	names = sorted({node for edge in pairs for node in edge})
	index = {name: i for i, name in enumerate(names)}
	actual = {tuple(sorted((index[a], index[b]))) for a, b in pairs}
	if workDir:
		pd.DataFrame(sorted(pairs), columns=['first_node', 'second_node']).to_csv(pJoin(workDir, 'connectivity.csv'), index=False)

	inferred = {}
	if useDist == 'True':
		nodes = _coordinates(tree, names)
		if workDir:
			nodes.to_csv(pJoin(workDir, 'nodes.csv'), index=False)
			nodes.to_csv(pJoin(workDir, 'nodes1.csv'), index=False)
		inferred['distance'] = prim(cdist(nodes[['coord1', 'coord2']], nodes[['coord1', 'coord2']]))
	if useVolt == 'True':
		volt = _voltages(pathToCsv, names, aliases)
		if workDir:
			volt.to_csv(pJoin(workDir, 'volt2.csv'), index=False)
		values = volt.drop(columns='node_name').to_numpy()
		# Sum the magnitudes of the three complex voltage differences.
		inferred['voltage'] = prim(sum(cdist(phase, phase) for phase in np.hsplit(values, 3)))
	return names, actual, inferred


def prim(graph):
	"""Prim's algorithm on a complete distance matrix, including equal readings."""
	weights = np.asarray(graph)
	if len(weights) < 2:
		return set()
	# A point's cheapest edge into the tree is updated only when a new point joins.
	cost = weights[0].astype(float)
	parent = np.zeros(len(weights), dtype=int)
	edges = set()
	visited = np.zeros(len(weights), dtype=bool)
	visited[0] = True
	for _ in range(len(weights) - 1):
		cost[visited] = np.inf
		node = int(cost.argmin())
		if not np.isfinite(cost[node]):
			raise ValueError('Cannot span a disconnected measurement graph.')
		edges.add(tuple(sorted((int(parent[node]), node))))
		visited[node] = True
		cheaper = weights[node] < cost
		cost[cheaper] = weights[node, cheaper]
		parent[cheaper] = node
	return edges


def _samples(size, actual, inferred):
	"""Each unordered pair contributes one example, without diagonal or reverse duplicates."""
	pairs = list(combinations(range(size), 2))
	return [[int(pair in tree) for tree in inferred.values()] for pair in pairs], [int(pair in actual) for pair in pairs]


def _overlapDistribution(size, actual):
	"""Distribution of shared edges under a uniformly random labeled spanning tree."""
	# Give observed edges weight z, the others weight 1. By the matrix-tree
	# theorem the normalized tree polynomial is the product of
	# 1 + (z - 1) * eigenvalue / size on the subspace orthogonal to the all-ones vector.
	laplacian = np.zeros((size, size))
	for i, j in actual:
		laplacian[i, i] += 1
		laplacian[j, j] += 1
		laplacian[i, j] = laplacian[j, i] = -1
	probabilities = np.array([1.0])
	for p in np.clip(np.linalg.eigvalsh(laplacian)[1:] / size, 0, 1):
		probabilities = np.convolve(probabilities, [1 - p, p])
	return probabilities


def _drawGraphs(workDir, names, actual, inferred):
	"""Use a shared layout so mismatched connections remain visible across panels."""
	graph = nx.Graph()
	graph.add_nodes_from(range(len(names)))
	graph.add_edges_from(sorted(actual))
	pos = nx.kamada_kawai_layout(graph)
	for method, edges in {'actual': actual, **inferred}.items():
		fig, ax = plt.subplots(figsize=(11, 8))
		try:
			for subset, color, style, label in [
				(actual & edges, '#344555', 'solid', 'Feeder' if method == 'actual' else 'Matched'),
				(actual - edges, '#ad5100', 'dashed', 'Feeder only'),
				(edges - actual, '#007489', 'solid', 'Inferred only')]:
				if subset:
					nx.draw_networkx_edges(graph, pos, edgelist=sorted(subset), edge_color=color,
						width=1.6, style=style, label=label, ax=ax)
			nx.draw_networkx_nodes(graph, pos, node_size=18, node_color='#344555', ax=ax)
			nx.draw_networkx_labels(graph, pos, labels=dict(enumerate(names)), font_size=8,
				bbox=dict(facecolor='white', alpha=.85, edgecolor='none', pad=1), ax=ax)
			ax.axis('off')
			ax.legend(loc='upper left')
			fig.tight_layout()
			fig.savefig(pJoin(workDir, method + '_graph.png'))
		finally:
			plt.close(fig)


def testingSimple(testPath, pathToCsv, workDir, useDist, useVolt, useSVM=True):
	"""Score only enabled methods against real feeder connections."""
	names, actual, inferred = _network(testPath, pathToCsv, workDir, useDist, useVolt)
	_drawGraphs(workDir, names, actual, inferred)
	distribution = _overlapDistribution(len(names), actual)
	stats = {}
	rows = []
	for method, edges in inferred.items():
		matches = len(actual & edges)
		similarity = matches / len(actual)
		probability = float(distribution[matches:].sum())
		passed = probability < 3e-7
		stats[method + 'Accuracy'] = similarity
		stats[method + 'Sigma'] = passed
		stats[method + 'Matches'] = matches
		stats[method + 'Probability'] = probability
		rows.append(f"<tr><td>{method.title()}</td><td>{matches} / {len(actual)}</td>"
			f"<td>{similarity:.2%}</td><td>{probability:.3g}</td><td>{'Passed' if passed else 'Failed'}</td></tr>")
	report = ('<table><thead><tr><th>Method</th><th>Matched edges</th><th>Similarity</th>'
		'<th>Random tree probability</th><th>Test</th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table>')
	with open(pJoin(workDir, 'statsCalc.html'), 'w') as f:
		f.write(report)
	if useSVM:
		return stats, *_samples(len(names), actual, inferred)
	return stats, None, None


def _trainingFile(value, suffix):
	"""Training CSV paths are relative to the OMF package directory."""
	root = Path(omf.omfDir).resolve()
	# Older studies copied the bundled training CSV with this literal voltage path.
	if value == '/static/testFiles/smartswitch_volt1.csv':
		value = '/static/examples/network-structure/ieee-37-node-voltages.csv'
	path = (root / value.lstrip('/')).resolve()
	if not path.is_relative_to(root) or path.suffix.lower() != suffix:
		raise ValueError(f'Expected a {suffix} training file inside the OMF directory.')
	return path


def work(modelDir, inputDict):
	"""Compare feeder connectivity against the requested measurements and optional SVM."""
	files = [x[:-4] for x in os.listdir(modelDir) if x.endswith('.omd')]
	feederName = inputDict.get('feederName1')
	if feederName not in files:
		if len(files) != 1:
			raise ValueError('Select a feeder for connectivity analysis.')
		feederName = files[0]
	inputDict['feederName1'] = feederName
	useDist, useVolt = inputDict['useDist'], inputDict['useVolt']
	pathToData = pJoin(modelDir, inputDict['voltageDataFileName']) if useVolt == 'True' else None
	stats, X_test, y_test = testingSimple(pJoin(modelDir, feederName + '.omd'), pathToData,
		modelDir, useDist, useVolt, inputDict['useSVM'] == 'True')
	outData = {'connectivity': stats, 'svmCalc': '', 'stdout': 'Success', 'stderr': ''}
	if inputDict['useSVM'] == 'True':
		cases = pd.read_csv(pJoin(modelDir, inputDict['trainingDataFileName']), dtype=str, keep_default_na=False)
		X_train, y_train = [], []
		for _, row in cases.iterrows():
			path = _trainingFile(row['omd_path'], '.omd')
			volt = _trainingFile(row['csv_path'], '.csv') if useVolt == 'True' else None
			names, actual, inferred = _network(path, volt, None, useDist, useVolt)
			features, labels = _samples(len(names), actual, inferred)
			X_train.extend(features)
			y_train.extend(labels)
		if len(set(y_train)) < 2:
			raise ValueError('SVM training requires both connected and unconnected node pairs.')
		predicted = svm.SVC(kernel='sigmoid').fit(X_train, y_train).predict(X_test)
		accuracy = metrics.accuracy_score(y_test, predicted)
		precision = metrics.precision_score(y_test, predicted, zero_division=0)
		recall = metrics.recall_score(y_test, predicted, zero_division=0)
		outData['svmCalc'] = (f'<p>Accuracy {accuracy:.3f} &nbsp; Precision {precision:.3f} '
			f'&nbsp; Recall {recall:.3f} &nbsp; ({len(y_test)} node pairs)</p>')
		with open(pJoin(modelDir, 'svmCalc.html'), 'w') as f:
			f.write(outData['svmCalc'])

	# The raw downloads panel lists the directory, including any previous run's files.
	for enabled, outputs in [
		(useDist, ['distance_graph.png', 'nodes.csv', 'nodes1.csv']),
		(useVolt, ['voltage_graph.png', 'volt2.csv']),
		(inputDict['useSVM'], ['svmCalc.html'])]:
		if enabled != 'True':
			for output in outputs:
				if output not in (inputDict.get('voltageDataFileName'), inputDict.get('trainingDataFileName')):
					(Path(modelDir) / output).unlink(missing_ok=True)

	for method in ['actual', 'distance', 'voltage']:
		if method != 'actual' and method + 'Accuracy' not in stats:
			continue
		name = method + '_graph.png'
		with open(pJoin(modelDir, name), 'rb') as f:
			outData[name] = base64.standard_b64encode(f.read()).decode('ascii')
	with open(pJoin(modelDir, 'statsCalc.html')) as f:
		outData['statsCalc'] = f.read()
	return outData


def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultInputs = {
		'modelType': modelName,
		'feederName1': 'ieee37nodeFaultTester',
		'useDist': 'True',
		'useVolt': 'True',
		'useSVM': 'True',
		'voltageFileName': 'ieee-37-node-voltages.csv',
		'voltageDataFileName': 'input_voltage.csv',
		'trainingFileName': 'ieee-37-training-pairs.csv',
		'trainingDataFileName': 'input_training.csv',
	}
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs, files={
		'voltageDataFileName': 'network-structure/ieee-37-node-voltages.csv',
		'trainingDataFileName': 'network-structure/ieee-37-training-pairs.csv'})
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

if __name__ == '__main__':
	_tests()
