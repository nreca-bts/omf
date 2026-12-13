"""
The hostingCapacity model calculates hosting capacity for DERs.
"""
import shutil
from tempfile import TemporaryDirectory
import plotly.express as px
import pandas as pd
import numpy as np
from pathlib import Path
import time
import networkx as nx

# OMF imports
import omf
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers import opendss
from omf.solvers.opendss import inverterControls
from omf.solvers import mohca_cl

# Model metadata:
tooltip = "Calculate hosting capacity using AMI-based or model-based methods."
modelName, template = __neoMetaModel__.metadata(__file__)
# Simulation engine whose feeder format this model needs; checked before each run and shown in the feeder map.
feederEngine = 'OpenDSS'
hidden = False


def convertTime(seconds: float) -> str:
	"""
	Convert time data between solver or OMF representations.
	"""
	milliseconds = seconds * 1000
	# toCalculate hours, minutes, seconds, and milliseconds
	hours, remainder = divmod(milliseconds, 3600000)
	minutes, remainder = divmod(remainder, 60000)
	seconds, milliseconds = divmod(remainder, 1000)
	return "{:02d}:{:02d}:{:02d}.{:03d}".format(int(hours), int(minutes), int(seconds), int(milliseconds))


def _feederOmd(modelDir, inputDict):
	"""Use the selected circuit, never an unrelated feeder or an old map."""
	excluded = () if inputDict.get('feederName1') == 'color' else ('color.omd',)
	name = __neoMetaModel__.selectedFeederName(modelDir, inputDict, excluded=excluded)
	return Path(modelDir, name + '.omd')


_MAP_REPORTS = {
	'runAmiAlgorithm': 'output_modelFreeFull.csv',
	'runModelBasedAlgorithm': 'colorByModelBased.csv',
	'runDownlineAlgorithm': 'output_downlineLoad.csv',
}


def _generatedMap(path):
	"""Recognize earlier result files without overwriting an unrelated circuit."""
	try:
		attachments = json.loads(path.read_text())['attachments']
		files = attachments['coloringFiles']
		return bool(files) and set(files).issubset(_MAP_REPORTS.values())
	except (OSError, ValueError, TypeError, KeyError):
		return False


def hostingCapacityMap(modelDir, inputDict: dict, outData: dict):
	"""Build a single map from only the reports produced by this run."""
	source = _feederOmd(modelDir, inputDict)
	feeder = json.loads(source.read_text())
	color = Path(modelDir, 'color.omd')
	# A user may have imported a circuit named color.omd.
	reserved = color == source or (color.exists() and not _generatedMap(color))
	files = {}
	outData['mapWarningFlag'] = False
	for option, filename in _MAP_REPORTS.items():
		if inputDict.get(option) != 'on':
			continue
		report = Path(modelDir, filename)
		if option == 'runAmiAlgorithm':
			buses = {v['name'] for v in feeder['tree'].values() if v.get('object') == 'bus'}
			meters = pd.read_csv(report, converters={'busname': str})['busname']
			if buses.isdisjoint(meters):
				outData['mapWarningFlag'] = True
				outData['mapWarningInfo'] = 'No AMI bus names match the circuit. AMI results cannot color the map.'
				continue
		files[filename] = {'csv': report.read_text()}
		# Column zero holds bus IDs. The first available result colors the map.
		if len(files) == 1:
			files[filename]['colorOnLoadColumnIndex'] = '1'

	outData['hideMap'] = not files
	if not files:
		if not reserved:
			color.unlink(missing_ok=True)
		return
	feeder['attachments'] = {'coloringFiles': files}
	with TemporaryDirectory(dir=modelDir) as temp:
		mapPath = Path(temp, 'color.omd') if reserved else color
		mapPath.write_text(json.dumps(feeder, indent=4))
		omf.geo.map_omd(mapPath, modelDir, open_browser=False)
	outData['hostingCapacityMap'] = Path(modelDir, 'geoJson_offline.html').read_text()


def _orientDownline(graph):
	"""Orient radial branches away from the source, regardless of DSS terminal order."""
	undirected = graph.to_undirected(as_view=True)
	reverse = []
	for component in nx.connected_components(undirected):
		sources = component & graph.graph['sources']
		# Retain explicit directions where there is no unique upstream path.
		if len(sources) != 1 or not nx.is_tree(undirected.subgraph(component)):
			continue
		for parent, child in nx.bfs_edges(undirected, sources.pop()):
			if graph.has_edge(child, parent):
				reverse.append((child, parent))
	for child, parent in reverse:
		graph.add_edge(parent, child, **graph[child][parent])
		graph.remove_edge(child, parent)


def run_downlineLoadAlgorithm(modelDir, inputDict: dict, outData: dict) -> pd.DataFrame:
	"""
	Run the downline load algorithm workflow and return its results.
	"""
	pathToOmd = _feederOmd(modelDir, inputDict)
	tree = opendss.dssConvert.omdToTree(pathToOmd)
	opendss.dssConvert.treeToDss(tree, Path(modelDir, 'downlineLoad.dss'))
	downline_start_time = time.time()
	nx_data = opendss.dss_to_nx_fulldata( os.path.join( modelDir, 'downlineLoad.dss') )
	graph = nx_data[0]
	_orientDownline(graph)
	buses = [name for name, data in graph.nodes(data=True) if data.get('object') == 'bus']
	buses_output = {}
	objectTypesFromGraph = nx.get_node_attributes(graph, 'object')

	kwFromGraph = nx.get_node_attributes(graph, 'kw') #Load, generator attribute have kw
	kwRatedFromGraph = nx.get_node_attributes( graph, 'kwrated') # Storage attribute have kwrated
	# Check if they are buses
	for bus in buses:
		if bus in graph.nodes:
			kwSum = 0
			get_dependents = sorted(nx.descendants(graph, bus))
			for dependent in get_dependents:
				if dependent in kwFromGraph.keys() and objectTypesFromGraph[dependent] == 'load':
					kwSum += float( kwFromGraph[dependent] )
				elif dependent in kwFromGraph.keys() and objectTypesFromGraph[dependent] == 'generator':
					kwSum -= float( kwFromGraph[dependent] )
				elif dependent in kwRatedFromGraph.keys() and objectTypesFromGraph[dependent] == 'storage':
					kwSum -= float( kwRatedFromGraph[dependent] )
				elif objectTypesFromGraph.get(dependent) == 'pvsystem':
					# Static estimate at the specified irradiance, before conversion losses.
					pv = graph.nodes[dependent]
					if 'pmpp' in pv:
						kw = float(pv['pmpp']) * float(pv.get('irradiance', 1))
						if 'kva' in pv:
							kw = min(kw, float(pv['kva']) * abs(float(pv.get('pf', 1))))
						kwSum -= kw
			buses_output[bus] = kwSum
	downline_output = pd.DataFrame(list(buses_output.items()), columns=['bus', 'kw'] )
	downline_end_time = time.time()
	sorted_downlineDF = downline_output.sort_values(by='bus')
	buses_to_remove = ['eq_source_bus', 'bus_xfmr']
	indexes = []
	for bus in buses_to_remove:
		indexes.append( sorted_downlineDF[sorted_downlineDF['bus'] == bus].index )
	for i in indexes:
		sorted_downlineDF = sorted_downlineDF.drop(i)
	sorted_downlineDF.to_csv(Path(modelDir, 'output_downlineLoad.csv'), index=False)

	outData['downline_tableHeadings'] = downline_output.columns.values.tolist()
	outData['downline_tableValues'] = (list(sorted_downlineDF.itertuples(index=False, name=None)))
	outData['downline_runtime'] = convertTime( downline_end_time - downline_start_time )
	return sorted_downlineDF


def checkKvar( inputPathAMIData )-> bool:
	''' Uses sandia's get_has_input_q function from mohca_cl.sandia to check presence of reactive power'''
	data = pd.read_csv(inputPathAMIData)
	# First check of the column is there
	if 'kvar_reading' in data:
		# Returns False if no q
		return mohca_cl.sandia.get_has_input_q(data)
	else:
		return False
	

def getBool( string ) -> bool:
	''' Converts string of boolean word to python bool type'''
	retVal = False
	if string.lower() == "true":
		retVal = True
	elif string.lower() == 'false':
		retVal = False
	return retVal


def _busCapacity(path, column):
	"""Read one capacity per exact bus ID. An unusable capacity is unknown."""
	frame = pd.read_csv(path, converters={'busname': str})
	if frame['busname'].str.strip().eq('').any():
		raise ValueError(f'Missing bus ID in {path.name}')
	duplicates = frame.loc[frame['busname'].duplicated(), 'busname']
	if not duplicates.empty:
		raise ValueError(f'Duplicate bus ID {duplicates.iloc[0]!r} in {path.name}')
	if column == 'kw_hostable' and column not in frame:
		column = 'kW_hostable'  # Iowa State's voltage output header
	values = pd.to_numeric(frame.set_index('busname')[column], errors='coerce')
	return values.where(np.isfinite(values) & values.ge(0))


def run_AMIAlgorithm( modelDir, inputDict: dict, outData: dict ):
	''' mohca data-driven hosting capacity

	parameters:
	- modelDir
	- inputDict (dict): Contains all the inputs from the user interface. See the wiki for more details on what inputs are expected and their formats.
		- required for this function
			- "AmiDataFileName": The name of the AMI data file that the user uploaded. This file should be in the correct format specified in the wiki. It is expected to be found in the model directory.

	- outData (dict):

	returns:
	- nothing. Writes results to outData and to files in the model directory.
		- Warnings if
			- Reactive power (kvar) is not present in the AMI data. Warning is given and only voltage-constrained hosting capacity results are calculated.
			- No Customer Pairing info is provided. This is needed for thermal hosting capacity, so if it's not provided, a warning is given and thermal hosting capacity results are not calculated.
			- Transformer Num if its set to 0
	
	'''

	# Only these invocation-local files can supply limits for this report.
	with TemporaryDirectory(dir=modelDir) as resultDir:
		_runAmiWithOutputs(modelDir, inputDict, outData, Path(resultDir))


def _runAmiWithOutputs(modelDir, inputDict, outData, resultDir):
	inputPathAMIData = Path(modelDir, inputDict['AmiDataFileName'])
	try:
		csvValidateAndLoad(inputPathAMIData, header=0, nrows=None, ncols=None, dtypes=[], return_type='df', ignore_nans=True, ignore_errors=False )
	except FileNotFoundError:
		raise
	except:
		errorMessage = "AMI-Data CSV file is incorrect format. Please see valid format definition at https://github.com/dpinney/omf/wiki/Models-~-hostingCapacity#meter-data-input-csv-file-format"
		raise Exception(errorMessage)
	custTransPairing = inputDict["custTransPairingPresent"]
	hasKvar = checkKvar( inputPathAMIData )
	processThermal = inputDict['algorithm'] == 'sandia1'
	if hasKvar == False:
		outData["reactivePowerWarningFlag"] = True
		outData["reactivePowerWarningInfo"] = f"Reactive power not present in Meter Data Input File. Model-free voltage-constrained results will be estimated. No model-free thermal-constrained results available."
		processThermal = False
		# Thermal Hosting Capacity Variables
	if inputDict["custTransPairingPresent"] == "off":
		outData["custTransPairingWarningFlag"] = True
		outData["custTransPairingWarningInfo"] = f"Customer to Transformer Pairing either was not computed or provided. No model-free thermal contrained results available"
		processThermal = False
	if processThermal == True: # Process all the inputs for Thermal-Constrained Hosting Capacity
		busCoords = None
		xfLookup = None
		completed_xfmrCustFlag = False
		xfLookupPath = Path(modelDir, inputDict['xfLookupDataFileName']) 
		xfLookupDF = pd.read_csv( xfLookupPath )
		if xfLookupDF.empty:
			xfLookup = None
		else:
			xfLookup = xfLookupDF
		if custTransPairing == "compute":
			busCoords = Path(modelDir, inputDict['busCoordsDataFileName'])
			numOfXfmr = int( inputDict['numOfXfmrs'])
			exactXfmrs = getBool( inputDict['exactXfmrs'] )
			# If numOfXfmrs = 0, the input for mohca_cl.isu_transformerCustMapping must be None, False, None
			if numOfXfmr == 0:
				numOfXfmr = None
				exactXfmrs = False
				busCoords = None
				inputDict['exactXfmr'] = False
				inputDict['busCoords'] = None
				outData["xfmrWarningFlag"] = True
				outData["xfmrWarningInfo"] = f"If the number of transformers ( numOfXFmrs ) is set to False ( or 0 ), Exact Transformers ( exactXfmrs ) is set to False and no buscoords are used ( set to None )."
				completed_xfmrCustFlag = False
		elif custTransPairing == "completed":
			completed_xfmrCustPath = Path(modelDir, inputDict['completed_xfmrCustDataFileName'])
			completed_xfmrCustDF = pd.read_csv(completed_xfmrCustPath, converters={'busname': str})
			completed_xfmrCustFlag = False # We assume it has not been calculated
			if completed_xfmrCustDF.empty == False:
				# If it's not empty, then it has been completed and we do not need to calculate it
				completed_xfmrCustFlag = True
			else:
				processThermal = False
				outData["completedCustTransPairingWarningFlag"] = True
				outData["completedCustTransPairingWarningInfo"] = f"User selected 'completed' for customer transformer pairing but the file inputted was empty. Will compute voltage-constrained hosting capacity only"
	# end if processThermal
	outputPathVoltageHC = resultDir / 'outputMohcaVoltageHC.csv'
	outputPathThermalHC = resultDir / 'outputMohcaThermalHC.csv'
	amiStartTime = time.time()
	if inputDict[ "algorithm" ] == "sandia1":
		if inputDict["dgInverterSetting"] == 'constantPF':
			valueDerPF = float(inputDict['derPF'])
			if valueDerPF > 1.0 or valueDerPF < 0:
				errorMessage = "DG Power Factor must be between 0 and 1"
				raise Exception(errorMessage)
			# Calculate Voltage Hosting Capacity
			mohca_cl.sandia1( in_path=inputPathAMIData, out_path=outputPathVoltageHC, der_pf= float(inputDict['derPF']), vv_x=None, vv_y=None, load_pf_est=float(inputDict['load_pf_est'] ))
			# Temp warning and catching if statement until fixed
			if hasKvar and processThermal:
				# Calculate Thermal Hosting Capacity
				# Check if user inputted their own completed xfmr <-> customer mappings. If so, Calculate with theirs
				if completed_xfmrCustFlag == True:
					mohca_cl.sandiaTCHC( in_path=inputPathAMIData, out_path=outputPathThermalHC, final_results=completed_xfmrCustDF, der_pf=float(inputDict['derPF']), vv_x=None, vv_y=None, overload_constraint=float(inputDict['overloadConstraint']), xf_lookup=xfLookup )
				# If they did not include their own, calculate it as best as you can with ISU's function, then calculate thermal with the result gotten from ISU's algo
				else:
					outputPath_xfmrCustResults = Path(modelDir, 'output_IsuXfmrCustPairing.csv')
					xfmrCustMapResult = mohca_cl.isu_transformerCustMapping(input_meter_data_fp=inputPathAMIData, grouping_output_fp=outputPath_xfmrCustResults, minimum_xfmr_n=numOfXfmr, fmr_n_is_exact=exactXfmrs, bus_coords_fp=busCoords )
					mohca_cl.sandiaTCHC( in_path=inputPathAMIData, out_path=outputPathThermalHC, final_results=xfmrCustMapResult, der_pf=float(inputDict['derPF']), vv_x=None, vv_y=None, overload_constraint=float(inputDict['overloadConstraint']), xf_lookup=xfLookup )
				# end if completed_xfmrCustFlag
			# end if hasKvar & processThermal
		# end if constantPF
		elif inputDict["dgInverterSetting"] == 'voltVar':
			# Calculate Voltage Hosting Capacity
			vvPointsSplit = [float(x) for x in inputDict['vvPoints'].split(',')]
			vv_x = [v for i,v in enumerate(vvPointsSplit) if i%2==0]
			vv_y = [v for i,v in enumerate(vvPointsSplit) if i%2==1]
			mohca_cl.sandia1( in_path=inputPathAMIData, out_path=outputPathVoltageHC, der_pf= float(inputDict['derPF']), vv_x=vv_x, vv_y=vv_y, load_pf_est=float(inputDict['load_pf_est'] ))
			if hasKvar and processThermal:
				# Calculate Thermal Hosting Capacity
				if completed_xfmrCustFlag == True:
					mohca_cl.sandiaTCHC( in_path=inputPathAMIData, out_path=outputPathThermalHC, final_results=completed_xfmrCustDF, der_pf=float(inputDict['derPF']), vv_x=vv_x, vv_y=vv_y, overload_constraint=float(inputDict['overloadConstraint']), xf_lookup=xfLookup )
				else:
					outputPath_xfmrCustResults = Path(modelDir, 'output_IsuXfmrCustPairing.csv')
					xfmrCustMapResult = mohca_cl.isu_transformerCustMapping(input_meter_data_fp=inputPathAMIData, grouping_output_fp=outputPath_xfmrCustResults, minimum_xfmr_n=numOfXfmr, fmr_n_is_exact=exactXfmrs, bus_coords_fp=busCoords )
					mohca_cl.sandiaTCHC( in_path=inputPathAMIData, out_path=outputPathThermalHC, final_results=xfmrCustMapResult, der_pf=float(inputDict['derPF']), vv_x=vv_x, vv_y=vv_y, overload_constraint=float(inputDict['overloadConstraint']), xf_lookup=xfLookup )
				# end if completed_xfmrCustFlag
			# end if hasKvar & processThermal
		# end if voltVar
		else:
			errorMessage = "DG Error - Should not happen. dgInverterSetting is not either of the 2 options it is supposed to be."
			raise Exception(errorMessage)
	elif inputDict[ "algorithm" ] == "iastate":
		mohca_cl.iastate( inputPathAMIData, outputPathVoltageHC )
	else:
		errorMessage = "Algorithm name error"
		raise Exception(errorMessage)
	amiEndTime = time.time()
	limits = _busCapacity(outputPathVoltageHC, 'kw_hostable').to_frame('voltage_cap_kW')
	savedThermalPath = Path(modelDir, outputPathThermalHC.name)
	if processThermal and outputPathThermalHC.is_file():
		thermal = _busCapacity(outputPathThermalHC, 'TCHC (kW)').rename('thermal_cap_kW')
		limits = limits.join(thermal, how='outer')
		outputPathThermalHC.replace(savedThermalPath)
	else:
		savedThermalPath.unlink(missing_ok=True)
		if processThermal:
			limits['thermal_cap_kW'] = np.nan
	outputPathVoltageHC.replace(Path(modelDir, outputPathVoltageHC.name))
	modelFreeResultsSorted = limits.sort_index().reset_index()
	if processThermal:
		histogramFigure = px.histogram( modelFreeResultsSorted, x=['voltage_cap_kW', 'thermal_cap_kW'], template="simple_white", color_discrete_sequence=["lightblue", "MediumPurple"] )
		histogramFigure.update_layout(bargap=0.5)
		modelFreeResultsSorted['min_allowed_kW'] = np.minimum( modelFreeResultsSorted['voltage_cap_kW'], modelFreeResultsSorted['thermal_cap_kW'])
		modelFreeResultsSorted = modelFreeResultsSorted[['busname', 'min_allowed_kW', 'voltage_cap_kW', 'thermal_cap_kW']]
		barChartFigure = px.bar(modelFreeResultsSorted, x='busname', y=['min_allowed_kW','voltage_cap_kW', 'thermal_cap_kW'], barmode='group', color_discrete_sequence=["green", "lightblue", "MediumPurple"], template="simple_white" )
		barChartFigure.update_layout( legend=dict(
			orientation='h',
			yanchor='bottom',
			y=1.02,
			xanchor='right',
			x=1
		) )
	else:
		histogramFigure = px.histogram( modelFreeResultsSorted, x=['voltage_cap_kW'], template="simple_white", color_discrete_sequence=["lightblue"] )
		histogramFigure.update_layout(bargap=0.5)
		modelFreeResultsSorted['min_allowed_kW'] = modelFreeResultsSorted['voltage_cap_kW']
		modelFreeResultsSorted = modelFreeResultsSorted[['busname', 'min_allowed_kW', 'voltage_cap_kW']]
		barChartFigure = px.bar(modelFreeResultsSorted, x='busname', y=['min_allowed_kW','voltage_cap_kW'], barmode='group', color_discrete_sequence=["green", "lightblue"], template="simple_white" )
		barChartFigure.update_layout( legend=dict(
			orientation='h',
			yanchor='bottom',
			y=1.02,
			xanchor='right',
			x=1
		) )
	modelFreeResultsSorted.to_csv( Path(modelDir, "output_modelFreeFull.csv"), index=False )
	barChartFigure.update_xaxes(type='category')
	barChartFigure.add_traces( list(px.line(modelFreeResultsSorted, x='busname', y='min_allowed_kW', markers=True).select_traces()) )
	outData['histogramFigure'] = plotlyJson(histogramFigure)
	outData['barChartFigure'] = plotlyJson(barChartFigure)
	outData['AMI_tableHeadings'] = modelFreeResultsSorted.columns.values.tolist()
	table = modelFreeResultsSorted.astype(object).where(modelFreeResultsSorted.notna(), None)
	outData['AMI_tableValues'] = list(table.itertuples(index=False, name=None))
	outData['AMI_runtime'] = convertTime( amiEndTime - amiStartTime )

def run_modelBasedAlgorithm( modelDir, inputDict: dict, outData: dict ):
	"""
	Run the model based algorithm workflow and return its results.

	returns:
	- nothing. Writes results to outData and to files in the model directory.
		- "circuit.dss" file is created.
		- "output_tradHC.csv" file is created with the traditional hosting capacity results.
		- "modelBasedGraphData" key in outData is updated with the graph data for the model-based results.
	"""
	pathToOmd = _feederOmd(modelDir, inputDict)
	tree = opendss.dssConvert.omdToTree(pathToOmd)
	inputDict['feederName1'] = pathToOmd.stem
	opendss.dssConvert.treeToDss(tree, Path(modelDir, 'circuit.dss'))
	modelBasedStartTime = time.time()
	failed = []
	control = inverterControls.settings(inputDict)
	outData['modelBasedControl'] = control
	modelBasedHCResults = opendss.hosting_capacity_all(Path(modelDir, 'circuit.dss'),
		max_test_kw=int(inputDict["modelBasedHCMaxTestKw"]), failures=failed, control=control)
	outData['modelBasedFailedBuses'] = sorted(failed)
	if not modelBasedHCResults:
		raise ValueError('No load bus returned a valid hosting capacity. Check the OpenDSS circuit and convergence.')
	modelBasedEndTime = time.time()
	modelBasedHCDF = pd.DataFrame( modelBasedHCResults )
	sorted_modelBasedHCDF = modelBasedHCDF.sort_values(by='bus')
	sorted_modelBasedHCDF.to_csv(Path(modelDir, 'output_tradHC.csv'))
	modelBasedHCFigure = px.bar( sorted_modelBasedHCDF, x='bus', y='max_kw', barmode='group', template='simple_white', color_discrete_sequence=["green"] )
	modelBasedHCFigure.update_xaxes(categoryorder='array', categoryarray=sorted_modelBasedHCDF.bus.values)
	# These files need to be made for coloring the map.
	color_df = sorted_modelBasedHCDF[['bus','max_kw']]
	color_df.to_csv(Path(modelDir, 'colorByModelBased.csv'), index=False)
	outData['modelBasedGraphData'] = plotlyJson(modelBasedHCFigure)
	outData['modelBasedHCTableHeadings'] = sorted_modelBasedHCDF.columns.values.tolist()
	table = sorted_modelBasedHCDF.astype(object).where(sorted_modelBasedHCDF.notna(), None)
	outData['modelBasedHCTableValues'] = list(table.itertuples(index=False, name=None))
	outData['modelBasedRuntime'] = convertTime( modelBasedEndTime - modelBasedStartTime )
	outData['modelBasedHCResults'] = modelBasedHCResults

def runtimeEstimate(modelDir):
	''' Estimated runtime of model in minutes. '''
	return 1.0

def work(modelDir, inputDict):
	"""
	Run the hosting capacity model analysis and return the output data used by the OMF
	interface.
	"""
	outData = {}
	if inputDict['runAmiAlgorithm'] == 'on':
		run_AMIAlgorithm(modelDir, inputDict, outData)
	if inputDict.get('runModelBasedAlgorithm') == 'on':
		run_modelBasedAlgorithm(modelDir, inputDict, outData)
	if inputDict.get('runDownlineAlgorithm') == 'on':
		run_downlineLoadAlgorithm( modelDir, inputDict, outData)
	hostingCapacityMap(modelDir=modelDir, inputDict=inputDict, outData=outData)
	outData['stdout'] = "Success"
	outData['stderr'] = ""
	return outData

'''
meterFileName = input_mohca.csv
The name choice is a standard name. Every file that gets inputted will be changed into that name.
Reference : /omf/static/testfiles/hostingCapacity for all the testFiles and their standard names.
This file comes from a sample input from Sandia to match the secondaryTestCircuit
'''

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	meterFileName = 'input_mohcaData.csv'
	xfLookupFileName = "input_xfLookup.csv"
	completed_xfmrCustFileName = 'input_completed_xfmrCust.csv'
	busCoordsFileName = "input_busCoords.csv"

	defaultInputs = {
		"modelType": modelName,
		"feederName1": 'nreca_secondaryTestSet',
		"runAmiAlgorithm": 'on',
		"AmiDataFileName": meterFileName,
		"AmiUIDisplay": meterFileName,
		"algorithm": 'sandia1',
		"load_pf_est": 1.0,
		"dgInverterSetting": 'constantPF',
		"derPF": 1.00,
		"vvPoints": "0.8,0.44,0.92,0.44,0.98,0,1.02,0,1.08,-0.44,1.2,-0.44",
		"overloadConstraint": 1.2,
		"xfLookupDataFileName": xfLookupFileName,
		"xfLookupUIDisplay": xfLookupFileName,
		"numOfXfmrs": 12,
		"exactXfmrs": "False",
		"busCoordsDataFileName": busCoordsFileName,
		"busCoordsUIDisplay": busCoordsFileName,
		"completed_xfmrCustDataFileName": completed_xfmrCustFileName,
		"completed_xfmrCustUIDisplay": completed_xfmrCustFileName,
		"runModelBasedAlgorithm": 'on',
		"modelBasedHCMaxTestKw": 50000,
		"inverterControl": "fixed",
		"inverterKvaRatio": "1.1",
		"runDownlineAlgorithm": 'on',
		'custTransPairingPresent': 'compute'
	}
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs, files={
		'AmiDataFileName': 'hostingCapacity/' + meterFileName,
		'xfLookupDataFileName': 'hostingCapacity/' + xfLookupFileName,
		'busCoordsDataFileName': 'hostingCapacity/' + busCoordsFileName,
		'completed_xfmrCustDataFileName': 'hostingCapacity/' + completed_xfmrCustFileName})
	try:
		shutil.copyfile(
			Path(__neoMetaModel__._omfDir, "static", "testFiles", 'hostingCapacity', defaultInputs["feederName1"]+'.omd'),
			Path(modelDir, defaultInputs["feederName1"]+'.omd'))
	except:
		return False
	return creationCode

@neoMetaModel_test_setup
def _tests():
	# Location
	"""
	Internal helper for hosting capacity disabled tests processing.
	"""
	modelLoc = Path(__neoMetaModel__._omfDir,"data","Model","admin","Automated Testing of " + modelName)
	# Blow away old test results if necessary.
	try:
		shutil.rmtree(modelLoc)
	except:
		pass # No previous test results.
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
