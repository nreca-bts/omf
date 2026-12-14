"""
Prepare OMF feeder data for the distribution-network viewer, including coordinate
insertion, component extraction, and local visualization launch helpers.
"""

import tempfile, os, json, webbrowser, sys, math
import networkx as nx
from omf._viewer import render_viewer
import omf
from omf.solvers.gridlabd import feeder
from omf.solvers import opendss
from omf.solvers.opendss import dssConvert

def _tests():
	'''Render example OMD and GLM feeders with both layout options.'''
	for example in ('static/publicFeeders/Simple Market System.omd', 'static/examples/feeders/ieee-13-triplex.glm'):
		path = os.path.join(omf.omfDir, example)
		for force_layout in (True, False):
			viz(path, forceLayout=force_layout, open_file=False)

def insert_coordinates(tree):
	# type: (dict) -> None
	"""Insert additional latitude and longitude data into the dictionary."""
	_prepare_coordinates(tree)
	print("Force laying out the graph...")
	# Use graphviz to lay out the graph.
	inGraph = feeder.treeToNxGraph(tree)
	# HACK: work on a new graph without attributes because graphViz tries to read attrs.
	cleanG = nx.Graph(inGraph.edges())
	# HACK2: might miss nodes without edges without the following.
	cleanG.add_nodes_from(inGraph)
	# pos = nx.nx_agraph.graphviz_layout(cleanG, prog='neato')
	pos = nx.kamada_kawai_layout(cleanG)
	pos = {k:(1000 * pos[k][0],1000 * pos[k][1]) for k in pos} # get out of array notation
	# # Charting the feeder in matplotlib:
	# feeder.latLonNxGraph(inGraph, labels=False, neatoLayout=True, showPlot=True)
	# Insert the latlons.
	for key in tree:
		obName = tree[key].get('name','')
		thisPos = pos.get(obName, None)
		if thisPos != None:
			tree[key]['longitude'] = thisPos[0]
			tree[key]['latitude'] = thisPos[1]

def _valid_coordinates(item):
	"""A usable point needs two finite values on the same object."""
	try:
		return all(not isinstance(item[key], bool) and math.isfinite(float(item[key]))
			for key in ('latitude', 'longitude'))
	except (KeyError, ValueError, TypeError, OverflowError):
		return False


def _prepare_coordinates(tree):
	# The viewer places missing points near existing ones. Drop both parts of
	# malformed pairs before either the layout helper or JavaScript reads them.
	for item in tree.values():
		if _valid_coordinates(item):
			item['latitude'] = float(item['latitude'])
			item['longitude'] = float(item['longitude'])
		else:
			item.pop('latitude', None)
			item.pop('longitude', None)


def contains_valid_coordinates(tree):
	"""Return whether the viewer can use any existing point as a layout anchor."""
	return any(_valid_coordinates(item) for item in tree.values())


# - TODO: move this into geo.py once the old editor is deprecated so that this whole file is easier to deprecate. Some imports will need to be changed
def get_components(dss_schema=False):
	"""Load the Add menu templates for the feeder's solver."""
	directory = os.path.join(omf.omfDir, "data", "ComponentDss" if dss_schema else "Component")
	components = {}
	for dirpath, dirnames, file_names in os.walk(directory):
		for name in file_names:
			if name.endswith(".json"):
				path = os.path.join(dirpath, name)
				with open(path) as f:
					components[name[0:-5]] = json.load(f) # Load the file as a regular object into the dictionary
	return components

def viz_mem(feederTreeObj, forceLayout=False, outputPath=None, outputName='viewer.html', open_file=True):
	''' Visualize a distribution system that's already in memory. '''
	tempdir = tempfile.mkdtemp()
	feeder.dump(feederTreeObj, tempdir + '/temp.glm')
	viz(tempdir + '/temp.glm', forceLayout=forceLayout, outputPath=outputPath, outputName=outputName, open_file=open_file)

def viz(pathToOmdOrGlm, forceLayout=False, outputPath=None, outputName='viewer.html', open_file=True):
	''' Vizualize a distribution system.'''
	# HACK: make sure we have our homebrew binaries available.
	os.environ['PATH'] += os.pathsep + '/usr/local/bin'
	# Load in the feeder.
	with open(pathToOmdOrGlm,'r') as feedFile:
		if pathToOmdOrGlm.endswith('.omd'):
			omd = json.load(feedFile)
			thisFeed = {'tree':omd['tree']} # TODO: later bring back attachments.
			dss_schema = True if omd.get('syntax','') == 'DSS' else False
		elif pathToOmdOrGlm.endswith('.glm'):
			thisFeed = {'tree':feeder.parse(pathToOmdOrGlm, filePath=True)}
			dss_schema = False
		elif pathToOmdOrGlm.endswith('.dss'):
			thisTree = dssConvert.dssToTree(pathToOmdOrGlm)
			thisFeed = {'tree':dssConvert.evilDssTreeToGldTree(thisTree)}
			dss_schema = True
		if dss_schema:
			thisFeed['syntax'] = 'DSS'
		tree = thisFeed['tree']
	## Force layout of feeders with no lat/lon information so we can actually see what's there.
	if forceLayout:
		print('forceLayout was set to True, so force layout is applied regardless of coordinate detection.')
		insert_coordinates(tree)
	elif not contains_valid_coordinates(tree):
		print('Warning: no lat/lon coordinates detected, so force layout required.')
		insert_coordinates(tree)
	else:
		_prepare_coordinates(tree)
	# Set up temp directory and copy the feeder and viewer in to it.
	if outputPath is None:
		tempDir = tempfile.mkdtemp()
	else:
		tempDir = os.path.abspath(outputPath)
	html = render_viewer('distNetViz.html', thisFeederData=thisFeed, thisFeederName=pathToOmdOrGlm, thisFeederNum=1,
		thisModelName='Local Filesystem', thisOwner='NONE', components=get_components(dss_schema), runEditorTests=False,
		publicFeeders=[], userFeeders=[], showFileMenu=False, currentUser=None, dssSchema=dss_schema)
	with open(os.path.join(tempDir, outputName), 'w', encoding='utf-8') as outFile:
		outFile.write(html)
	if open_file:
		open_browser(tempDir, outputName)

def open_browser(tempDir, outputName):
	"""
	Perform open browser processing for OMF helper-library workflows.
	"""
	webbrowser.open_new("file://" + tempDir + '/' + outputName)

if __name__ == '__main__':
	if len(sys.argv) == 1:
		_tests()
	else:
		import argparse

		parser = argparse.ArgumentParser(description='Open a distribution feeder in the viewer.')
		parser.add_argument('-f', dest='force_layout', action='store_true', help='Force a new feeder layout.')
		parser.add_argument('feeder', help='Path to a .glm, .omd, or .dss feeder.')
		args = parser.parse_args()
		viz(args.feeder, forceLayout=args.force_layout)
