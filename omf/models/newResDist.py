"""
Screen historical outages and estimate candidate line mitigation costs.
"""

import csv, datetime, math, os, shutil, tempfile, zipfile
from pathlib import Path
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers import opendss

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
# Simulation engine whose feeder format this model needs; checked before each run and shown in the feeder map.
feederEngine = 'OpenDSS'
tooltip = "Screen line outages, identify interrupted critical loads and compare mitigation estimates with OpenDSS."
hidden = False

# Causes that may be included but not currently listed
# temporary_fault, permanent_break, overload, scheduled_maintenance, unknown

_CASE_FILES = ('outage_circuit.dss', 'voltages.csv')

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
	"""Match one outage against the component, cause and exclusion rules."""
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


def _energizedLoads():
	"""Use actual terminal voltages, counting an enabled load with at least one live leg."""
	dss = opendss.dss
	live = set()
	index = dss.Loads.First()
	while index:
		if dss.CktElement.Enabled() and any(v > 1 for v in dss.CktElement.VoltagesMagAng()[::2]):
			live.add(dss.Loads.Name().lower())
		index = dss.Loads.Next()
	return live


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
	opendss.runDSS(str(circuit), strict=True)
	dss = opendss.dss
	if dss.Circuit.SetActiveElement(line['object']) < 0 or dss.CktElement.Enabled():
		raise ValueError('OpenDSS did not disable the selected line.')
	opendss.runDssCommand(f'export voltages "{modelDir / "voltages.csv"}"', strict=True)
	return _energizedLoads()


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


def _readOutages(path):
	"""Validate every record before starting a potentially long series of solves."""
	required = ('component_name', 'component_type', 'cause_of_outage')
	with path.open(newline='', encoding='utf-8-sig') as stream:
		reader = csv.DictReader(stream)
		if not reader.fieldnames or not set(required).issubset(reader.fieldnames):
			raise ValueError('The outage CSV needs component_name, component_type and cause_of_outage.')
		rows = []
		for row in reader:
			if None in row or any(not (row[key] or '').strip() for key in required):
				raise ValueError(f'Check outage CSV row {reader.line_num} for extra fields or missing component_name, component_type or cause_of_outage.')
			rows.append(row)
	if not rows:
		raise ValueError('The outage CSV needs at least one outage.')
	return rows


def _runCases(modelDir, inputs, tree, base, rows, lines, bundle, tmp):
	"""Match every record and package the power flow for each distinct failed line."""
	critical = {s.strip().lower().removeprefix('load.') for s in inputs.get('criticalLoads', '').split(',') if s.strip()}
	results, cases = [], {}
	for number, row in enumerate(rows, 1):
		component = row['component_name'].strip()
		target = 'line.' + component.lower().removeprefix('line.')
		line = lines.get(target) if _componentType(row) == 'line' else None
		result = dict(event=number, outageId=row.get('outage_id', ''), component=component,
			componentType=row['component_type'], cause=row['cause_of_outage'], outageSolved=line is not None,
			mitigation_costs=mitigationAnalysis(identifyMitigationOptions(row), line, inputs))
		results.append(result)
		if line is None:
			continue
		if target not in cases:
			if not cases:
				opendss.runDSS(str(base), strict=True)
				normal = _energizedLoads()
			interrupted = normal - _solveOutage(tmp, tree, line)
			case = f'case_{number}'
			for filename in _CASE_FILES:
				bundle.write(tmp / filename, f'{case}/{filename}')
				if number == 1:
					shutil.copyfile(tmp / filename, modelDir / filename)
			cases[target] = dict(case=case, interruptedLoads=len(interrupted),
				interruptedCritical=sorted(critical & interrupted))
		result.update(cases[target])
	first = results[0]
	return dict(component=first['component'], outageSolved=first['outageSolved'], mitigation_costs=first['mitigation_costs'],
		outages=results, solvedEvents=sum(item['outageSolved'] for item in results), solvedLines=len(cases))


def work(modelDir, inputDict):
	"""Screen independent historical events. Reuse a solve only for the same line."""
	modelDir = Path(modelDir).resolve()
	outagePath = modelDir / (inputDict.get('outageDataFileName') or '')
	if not outagePath.is_file() or outagePath.parent != modelDir:
		raise ValueError('Select an outage CSV in the model folder.')
	archive = modelDir / 'outage_cases.zip'
	if outagePath.name.lower() in (*_CASE_FILES, 'circuit.dss', archive.name):
		raise ValueError('Rename the outage file to avoid overwriting it with model output.')
	rows = _readOutages(outagePath)
	name = __neoMetaModel__.selectedFeederName(modelDir, inputDict)
	tree = [x for x in opendss.dssConvert.omdToTree(modelDir / (name + '.omd'))
		if x.get('!CMD', '').lower() not in ('export', 'show', 'plot')]
	base = modelDir / 'circuit.dss'
	opendss.dssConvert.treeToDss(tree, base)
	for path in (archive, *(modelDir / f for f in _CASE_FILES)):
		path.unlink(missing_ok=True)

	# Keep explicit edits in command order without pricing implicit DSS defaults.
	lines = {}
	for row in tree:
		target = row.get('object', '').lower()
		if target.startswith('line.'):
			command = row.get('!CMD', '').lower()
			if command == 'new':
				lines[target] = row.copy()
			elif command == 'edit' and target in lines:
				lines[target].update(row)
	cwd, dataPath = os.getcwd(), opendss.dss.Basic.DataPath()
	with tempfile.TemporaryDirectory(dir=modelDir) as folder:
		tmp = Path(folder)
		try:
			with zipfile.ZipFile(tmp / archive.name, 'w', zipfile.ZIP_DEFLATED) as bundle:
				report = _runCases(modelDir, inputDict, tree, base, rows, lines, bundle, tmp)
		finally:
			opendss.dss.Basic.DataPath(dataPath if os.path.isdir(dataPath) else cwd)
			os.chdir(cwd)
		if report['solvedLines']:
			(tmp / archive.name).replace(archive)
	return report


def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultCircuit = "iowa240.clean.dss"
	outageExample = "iowa-240-line-outages.csv"
	
	defaultInputs = {
		"modelType": modelName,
		"modelName": Path(modelDir).name,
		"user": "admin",
		"created": str(datetime.datetime.now()),
		"feederName1": defaultCircuit,
		"outageDataFileName": "input_iowaOutage.csv",
		"outageUIDisplay": outageExample,
		"undergroundLineCost": "15",
		"recloserCost": "10000.0",
		"vegetationClearanceCost": "5",
		"dgUnitCost": "1000000.0",
		"maxDGPerGenerator": "1.0",
		"criticalLoads": "load_1004,load_1005",
	}

	creationCode = __neoMetaModel__.new(modelDir, defaultInputs, files={'outageDataFileName': 'distribution-resilience/' + outageExample})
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
		shutil.copyfile(Path(__neoMetaModel__._omfDir, 'static', 'examples', 'distribution-resilience', 'outage-history-unmatched-lines.csv'), folder / legacy)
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
