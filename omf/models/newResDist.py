"""
Screen the first historical outage and estimate candidate line mitigation costs.
"""

import datetime, math, os, shutil
from pathlib import Path
import pandas as pd
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers import opendss

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
# Simulation engine whose feeder format this model needs; checked before each run and shown in the feeder map.
feederEngine = 'OpenDSS'
tooltip = "Outage and Mitigation Modeling"
hidden = True  # Prototype for first-outage screening.

# Causes that may be included but not currently listed
# temporary_fault, permanent_break, overload, scheduled_maintenance, unknown

WEATHER_CATEGORIES = {
	"underground weather": {"flooding", "earthquakes"},
	"above-ground weather": {"wind", "ice", "lightning", "hail", "tornadoes", "hurricanes"}
}

MITIGATIONS = [
	{
		"id": "undergrounding",
		"component": "line",
		"causes": {"vegetation_contact", "wildlife", "above-ground weather", "equipment_failure"},
		"excluded_causes": {"underground weather"},
	},
	{
		"id": "vegetation_clearance",
		"component": "line",
		"causes": {"vegetation_contact", "equipment_failure"},
		"excluded_causes": set(),
	},
	{
		"id": "recloser",
		"component": {"line", "transformer"},
		"causes": {"above-ground weather", "wildlife", "vegetation_contact"},
		"excluded_causes": {"scheduled_maintenance"},
	},
	{
		"id": "backup_generation",
		"component": "load",
		"causes": {"equipment_failure", "underground weather", "wildlife", "vegetation_contact", "above-ground weather"},
		"excluded_causes": None,
	},
]


def _componentType(outage):
	component = str(outage['component_type']).strip().lower()
	return 'line' if component in ('overhead_line', 'underground_line', 'triplex_line') else component


def identifyMitigationOptions(outage):
	"""Match the first outage against the component, cause and exclusion rules."""
	component = _componentType(outage)
	cause = str(outage['cause_of_outage']).strip().lower()
	cause = {'squirrel': 'wildlife', 'tree': 'vegetation_contact', 'earthquake': 'earthquakes'}.get(cause, cause)
	for category, causes in WEATHER_CATEGORIES.items():
		if cause in causes:
			cause = category
			break
	matches = []
	for rule in MITIGATIONS:
		components = rule['component']
		if isinstance(components, str):
			components = {components}
		if (component in components and cause in rule['causes'] and
				cause not in (rule['excluded_causes'] or set())):
			matches.append(rule['id'])
	return matches


def _solveOutage(modelDir, tree, line):
	"""Disable the matched line and export the resulting bus voltages."""
	circuit = modelDir / 'outage_circuit.dss'
	# A feeder can re-enable the line after its definition. Apply the outage
	# after all edits, but before a trailing solve in the downloadable circuit.
	outage = list(tree)
	index = len(outage)
	while index and outage[index - 1].get('!CMD', '').lower() == 'solve':
		index -= 1
	outage.insert(index, {'!CMD': 'edit', 'object': line['object'], 'enabled': 'no'})
	opendss.dssConvert.treeToDss(outage, circuit)
	cwd = os.getcwd()
	dataPath = opendss.dss.Basic.DataPath()
	try:
		opendss.runDSS(str(circuit), strict=True)
		dss = opendss.dss
		if dss.Circuit.SetActiveElement(line['object']) < 0 or dss.CktElement.Enabled():
			raise ValueError('OpenDSS did not disable the selected line.')
		opendss.runDssCommand(f'export voltages "{modelDir / "voltages.csv"}"', strict=True)
	finally:
		# The engine retains its export directory independently of the process cwd.
		opendss.dss.Basic.DataPath(dataPath if os.path.isdir(dataPath) else cwd)
		os.chdir(cwd)


def mitigationAnalysis(options, line, inputs):
	"""Estimate each alternative separately. Leave unpriced alternatives blank."""
	feetPerUnit = {'ft': 1, 'kft': 1000, 'mi': 5280, 'in': 1 / 12, 'm': 1 / 0.3048,
		'km': 1000 / 0.3048, 'cm': 0.01 / 0.3048, 'mm': 0.001 / 0.3048}
	prices = {'undergrounding': 'undergroundLineCost', 'vegetation_clearance': 'vegetationClearanceCost',
		'recloser': 'recloserCost'}
	length = None
	if line is not None:
		factor = feetPerUnit.get(str(line.get('units', '')).lower())
		if factor and line.get('length') is not None:
			length = float(line['length']) * factor
			if not math.isfinite(length) or length < 0:
				raise ValueError('Line length must be finite and nonnegative.')
	items = []
	for option in options:
		cost = None
		if line is not None and (option == 'recloser' or length is not None):
			price = float(inputs[prices[option]])
			if not math.isfinite(price) or price < 0:
				raise ValueError('Mitigation prices must be finite and nonnegative.')
			cost = round(price if option == 'recloser' else length * price, 2)
		items.append({'mitigation_id': option, 'cost': cost})
	return {'items': items, 'length_ft': length}


def work(modelDir, inputDict):
	"""Screen the first historical outage. Only matched lines support an outage solve."""
	modelDir = Path(modelDir).resolve()
	outagePath = modelDir / (inputDict.get('outageDataFileName') or '')
	if not outagePath.is_file() or outagePath.parent != modelDir:
		raise ValueError('Select an outage CSV in the model folder.')
	if outagePath.name.lower() in ('voltages.csv', 'circuit.dss', 'outage_circuit.dss'):
		raise ValueError('Rename the outage file to avoid overwriting it with model output.')
	rows = pd.read_csv(outagePath, nrows=1, dtype=str, keep_default_na=False)
	required = ('component_name', 'component_type', 'cause_of_outage')
	if rows.empty or any(not rows.iloc[0].get(key, '').strip() for key in required):
		raise ValueError('The first outage needs component_name, component_type and cause_of_outage.')
	outage = rows.iloc[0]
	options = identifyMitigationOptions(outage)
	feeders = {p.stem: p for p in modelDir.glob('*.omd')}
	name = inputDict.get('feederName1')
	if name not in feeders:
		if len(feeders) != 1:
			raise ValueError('Select a feeder for outage analysis.')
		name = next(iter(feeders))
	inputDict['feederName1'] = name
	tree = [x for x in opendss.dssConvert.omdToTree(feeders[name])
		if x.get('!CMD', '').lower() not in ('export', 'show', 'plot')]
	opendss.dssConvert.treeToDss(tree, modelDir / 'circuit.dss')
	# Do not offer files from a previous matched outage on an unmatched rerun.
	for filename in ('outage_circuit.dss', 'voltages.csv'):
		(modelDir / filename).unlink(missing_ok=True)
	component = outage['component_name'].strip()
	line = None
	if _componentType(outage) == 'line':
		target = 'line.' + component.lower().removeprefix('line.')
		# Preserve missing length or units instead of pricing DSS defaults.
		for row in tree:
			if row.get('object', '').lower() != target:
				continue
			command = row.get('!CMD', '').lower()
			if command == 'new':
				line = row.copy()
			elif command == 'edit' and line is not None:
				line.update(row)
	if line is not None:
		_solveOutage(modelDir, tree, line)
	return {'component': component, 'outageSolved': line is not None,
		'mitigation_costs': mitigationAnalysis(options, line, inputDict)}


def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultCircuit = "iowa240.clean.dss"
	previousOutageData = "input_iowaOutage.csv"
	
	defaultInputs = {
		"modelType": modelName,
		"modelName": Path(modelDir).name,
		"user": "admin",
		"created": str(datetime.datetime.now()),
		"feederName1": defaultCircuit,
		"outageDataFileName": previousOutageData,
		"outageUIDisplay": previousOutageData,
		"undergroundLineCost": "15",
		"recloserCost": "10000.0",
		"vegetationClearanceCost": "5",
		"dgUnitCost": "1000000.0",
		"maxDGPerGenerator": "1.0",
		"criticalLoads": "load_1004,load_1005",
	}

	creationCode = __neoMetaModel__.new(modelDir, defaultInputs, files={'outageDataFileName': 'newResDist/' + previousOutageData})
	try:
		# Copy the feeder from one place to another
		shutil.copyfile(pJoin(__neoMetaModel__._omfDir, "static", "publicFeeders", defaultInputs["feederName1"]+'.omd'), pJoin(modelDir, defaultInputs["feederName1"]+'.omd'))
	except:
		return False
	return creationCode

def _tests():
	"""Run the Iowa example, then replay the older unmatched sample in the same folder."""
	with tempfile.TemporaryDirectory() as tmp:
		folder = Path(tmp) / modelName
		new(folder)
		inputs = json.loads((folder / 'allInputData.json').read_text())
		result = work(folder, inputs)
		assert Path(opendss.dss.Basic.DataPath()).resolve() != folder.resolve()
		assert result['outageSolved'] and (folder / 'voltages.csv').stat().st_size
		costs = {row['mitigation_id']: row['cost'] for row in result['mitigation_costs']['items']}
		assert costs == {'undergrounding': 638 * 15, 'vegetation_clearance': 638 * 5, 'recloser': 10000}
		legacy = 'input_previousOutageData.csv'
		shutil.copyfile(Path(__neoMetaModel__._omfDir, 'static', 'testFiles', modelName, legacy), folder / legacy)
		result = work(folder, dict(inputs, outageDataFileName=legacy))
		assert not result['outageSolved'] and all(row['cost'] is None for row in result['mitigation_costs']['items'])
		assert not (folder / 'voltages.csv').exists() and not (folder / 'outage_circuit.dss').exists()

def _runModel():
	"""
	Internal helper for resilient dist run model processing.
	"""
	# Location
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
	# Run the model.
	__neoMetaModel__.runForeground(modelLoc)
	# Show the output.
	__neoMetaModel__.renderAndShow(modelLoc)

if __name__ == '__main__':
	_runModel()
