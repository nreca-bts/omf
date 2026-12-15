'''
Check a feeder against a cooperative's design criteria at projected peak load for every year of its
Construction Work Plan (CWP) and long-range plan, and list first-pass projects with RUS codes and costs.
'''
import shutil, datetime, math, tempfile, csv, io, re
from collections import Counter, defaultdict
from pathlib import Path
import networkx as nx

# OMF imports
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers import geo, opendss

# Model metadata:
tooltip = 'Check a feeder against RUS design criteria at projected peak load for each work plan year, and list coded, costed projects.'
modelName, template = __neoMetaModel__.metadata(__file__)
# Simulation engine whose feeder format this model needs; checked before each run and shown in the feeder map.
feederEngine = 'OpenDSS'
hidden = False

# Miles per OpenDSS LineUnits code (mi, kft, km, m, ft, in, cm, mm). Code 0 means the feeder gave no unit.
MILES_PER_UNIT = {1: 1.0, 2: 1000 / 5280, 3: 0.621371, 4: 0.000621371, 5: 1 / 5280, 6: 1 / 63360, 7: 6.21371e-6, 8: 6.21371e-7}
# Suggested RUS construction codes: 300 and 500 from Bulletin 1724D-101B Exhibit B, 604 as co-op CWPs filed with the Kentucky PSC use it.
RUS_CODES = {300: 'Conversions and line changes', 500: 'Substation changes', 604: 'Voltage regulators'}
# Growth classes of existing loads, each with its own rate on the page. A load with no class is in the default class,
# which grows at Load Growth. A large load with its own rate in the load classes file is a class of its own.
LOAD_CLASSES = {'residential': 'Residential', 'commercial': 'Commercial', 'industrial': 'Industrial', 'other': 'Other'}
DEFAULT_CLASS = 'Unclassified'
# OpenDSS does not use a load's class= number itself (its default is 1). The model reads a class= the feeder states
# with the load_class numbering of GridLAB-D's powerflow loads, {U=0, R=1, C=2, I=3, A=4}
# (omf/scratch/gridlabClassReference.py), counting A (agricultural) as other. EPRI's ckt5
# test circuit numbers its loads this way: class=1 loads use its residential load shape, class=2 its commercial ones. OMF's
# GridLAB-D-to-OpenDSS converter (omf/solvers/opendss/gldToDss.py) writes a GridLAB-D load_class this way too.
DSS_CLASS_NUMBERS = {1: 'Residential', 2: 'Commercial', 3: 'Industrial', 4: 'Other'}
# A large-load class name appears in tables, a CSV and the map legend. The map's growth class coloring labels a bus with loads in
# different classes Mixed, so no class may take that name.
LARGE_LOAD_CLASS = re.compile(r'\w[\w .&()/-]{0,39}')
MIXED_CLASS = 'Mixed'

def isPrimary(baseVolts):
	''' True for a distribution primary bus (1 kV to 35 kV class), given its line-to-neutral base in volts. '''
	return 600 <= baseVolts <= 21000

def solveYear(dssPath, loadMult, newLoads, voltageBuses=None, loadMults=None):
	''' Compile the circuit fresh, so regulator taps never carry over from another year, then scale every load, add the new loads in service, and solve.
	loadMults maps an existing load's lowercase name to a multiplier of its own, applied on top of loadMult, for growth by class. '''
	dss = opendss.dss
	# A failed redirect can leave a smaller circuit that still converges.
	# Stop at the offending command before using that circuit for any projections.
	path = Path(dssPath).resolve()
	# Year 0 disables the feeder's own annual growth factors, including those
	# applied to fixed loads. Only the projection below should grow the peak.
	for command in ('clear', f'set datapath="{path.parent}"', f'redirect "{path}"',
			'set mode=snapshot', 'set year=0'):
		opendss.runDssCommand(command, strict=True)
	opendss.fill_voltage_bases(strict=True)
	opendss.runDssCommand('solve', strict=True)
	opendss.runDssCommand(f'set loadmult={loadMult}', strict=True)
	loadNames = {name.lower() for name in dss.Loads.AllNames()}
	# The study growth rate applies to every existing load. Fixed and exempt
	# loads would otherwise ignore the global multiplier during a snapshot.
	if loadMult != 1:
		for name in loadNames:
			dss.Loads.Name(name)
			dss.Loads.Status(0)  # Variable
	if loadMults:
		# Scale the base kW, then the base kvar, so each load keeps its power factor. This also scales fixed loads.
		for load in dss.Loads:
			factor = loadMults.get(load.Name().lower(), 1)
			if factor != 1:
				kvar = load.kvar()
				load.kW(load.kW() * factor)
				load.kvar(kvar * factor)
	serviceBuses = set()
	for i, (bus, kw, pf) in enumerate(newLoads):
		if dss.Circuit.SetActiveBus(str(bus)) < 0:
			raise Exception(f'New load bus "{bus}" is not in the feeder.')
		nodes = [n for n in dss.Bus.Nodes() if 1 <= n <= 3]
		base = dss.Bus.kVBase()
		if not nodes or base <= 0:
			raise ValueError(f'New load bus "{bus}" needs an energized phase and a voltage base.')
		kv = base * (math.sqrt(3) if len(nodes) > 1 else 1)
		serviceBuses.add(dss.Bus.Name())
		# A new primary customer may be the first service point at this bus.
		if voltageBuses is not None and isPrimary(base * 1000):
			voltageBuses.add(dss.Bus.Name().lower())
		name = f'newload{i}'
		while name in loadNames:
			name += '_'
		loadNames.add(name)
		# status=fixed holds a known new load at its stated kW instead of growing it with loadmult.
		terminal = opendss.dssConvert._dss_name(dss.Bus.Name() + '.' + '.'.join(map(str, nodes)))
		opendss.runDssCommand(f'new load.{name} bus1={terminal} phases={len(nodes)} kv={kv} kw={kw} pf={pf} status=fixed', strict=True)
	opendss.runDssCommand('solve', strict=True)
	if not dss.Solution.Converged() or not dss.Circuit.NumBuses():
		return False
	# Open terminals retain their bus nodes and nominal voltage. Check after
	# applying the load because an unloaded open conductor can float above 0.1 pu.
	for bus in sorted(serviceBuses):
		dss.Circuit.SetActiveBus(bus)
		for node, pu in zip(dss.Bus.Nodes(), dss.Bus.puVmagAngle()[::2]):
			if 1 <= node <= 3 and (not math.isfinite(pu) or pu <= 0.1):
				raise ValueError(f'New load bus "{bus}" has a de-energized phase ({node}). Check the service connection.')
	return True

def readCircuit(tree):
	''' Facts that do not change with load: bus base volts, rated primary lines, and the power transformers and regulators. '''
	dss = opendss.dss
	baseVolts = {n.split('.')[0].lower(): v / p for n, p, v in zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusMagPu(), dss.Circuit.AllBusVMag()) if p > 0.1}
	rated = {x.get('object', '').lower() for x in tree if 'normamps' in x} # lines and linecodes that state an ampacity
	lines, unrated = {}, 0
	for _, r in dss.utils.lines_to_dataframe().iterrows():
		if r.IsSwitch or not isPrimary(baseVolts.get(r.Bus1.split('.')[0].lower(), 0)):
			continue
		if 'line.' + r.Name.lower() in rated or 'linecode.' + r.LineCode.lower() in rated:
			lines[r.Name.lower()] = (r.NormAmps, r.Length * MILES_PER_UNIT[r.Units] if r.Units in MILES_PER_UNIT else None, r.Bus1.split('.')[0].lower(), r.Bus2.split('.')[0].lower())
		else:
			unrated += 1
	# First/Next iteration skips disabled objects. AllNames also lists out-of-service
	# equipment, which can create voltage projects for buses with no active service.
	regulated = {control.Transformer().lower() for control in dss.RegControls}
	equipment, distribution, voltageBuses = {}, 0, set()
	for transformer in dss.Transformers:
		name = transformer.Name()
		buses = [b.split('.')[0].lower() for b in dss.CktElement.BusNames()]
		kvs = []
		for w in range(1, transformer.NumWindings() + 1):
			transformer.Wdg(w)
			kvs.append(transformer.kV())
		if min(kvs) < 1:
			distribution += 1 # distribution transformers are non-site-specific 601 work, estimated from history
			voltageBuses.update(bus for bus, kv in zip(buses, kvs) if kv >= 1)
			continue
		# A regulator is a 1:1 transformer that a regcontrol drives. A substation transformer with an LTC stays a power transformer.
		kind = 'Regulator' if name in regulated and max(kvs) < 1.01 * min(kvs) else 'Power transformer'
		transformer.Wdg(1)
		equipment[name] = (kind, transformer.kVA(), set(buses))
	for load in dss.Loads: # loads served at primary voltage
		if load.kV() >= 1:
			voltageBuses.add(dss.CktElement.BusNames()[0].split('.')[0].lower())
	return lines, unrated, equipment, distribution, voltageBuses

def checkYear(voltageBuses, lines, equipment, limits):
	''' Read one solved year: every failed check as {(check, element): value}, plus primary voltages and equipment loading. '''
	dss = opendss.dss
	low, high = {}, {}
	for node, p in zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusMagPu()):
		bus = node.split('.')[0].lower()
		if p > 0.1 and bus in voltageBuses: # skip dead phases
			low[bus], high[bus] = min(120 * p, low.get(bus, 999)), max(120 * p, high.get(bus, 0))
	loading = {('Line', name): percent for name, percent in opendss.line_loading_percent().items() if name in lines}
	for name, (kind, kva, _) in equipment.items():
		dss.Circuit.SetActiveElement('transformer.' + name)
		p = dss.CktElement.Powers()[:2 * dss.CktElement.NumConductors()] # terminal 1
		loading[(kind, name)] = 100 * math.hypot(sum(p[0::2]), sum(p[1::2])) / kva # percent of nameplate, not of OpenDSS's normhkva (110%)
	found = {('Low voltage', b): v for b, v in low.items() if v < limits['Low voltage']}
	found.update({('High voltage', b): v for b, v in high.items() if v > limits['High voltage']})
	found.update({k: v for k, v in loading.items() if v > limits[k[0]]})
	return found, low, high, loading

def planProjects(first, worst, lines, equipment, limits, costs):
	''' One first-pass project per failing element, sized for its worst study year so the CWP item also serves the long-range load. '''
	subBuses = set().union(*[buses for kind, _, buses in equipment.values() if kind == 'Power transformer'])
	rows = []
	# Overloaded line sections that touch and first fail in the same year make one reconductoring project.
	for year in sorted({y for (check, _), (y, _) in first.items() if check == 'Line'}):
		G = nx.MultiGraph([(lines[n][2], lines[n][3], {'name': n}) for (check, n), (y, _) in first.items() if check == 'Line' and y == year])
		for buses in nx.connected_components(G):
			names = sorted(d['name'] for _, _, d in G.subgraph(buses).edges(data=True))
			miles = [lines[n][1] for n in names]
			amps = max(math.ceil(lines[n][0] * worst[('Line', n)] / limits['Line']) for n in names)
			cost = '' if None in miles else round(sum(miles) * costs['Line'])
			rows.append([year, 300, names[0] + (f' and {len(names) - 1} more' if len(names) > 1 else ''), f'Reconductor {len(names)} section(s) to at least {amps} A',
				'' if None in miles else round(sum(miles), 2), 'mi', cost, f'Line loading up to {max(worst[("Line", n)] for n in names):.0f}% (limit {limits["Line"]:g}%)'])
	for (check, name), (year, _) in first.items():
		need = worst[(check, name)] / limits[check]
		why = f'{check} {worst[(check, name)]:.0f}% (limit {limits[check]:g}%)'
		if check == 'Power transformer':
			kva, size = equipment[name][1], math.ceil(equipment[name][1] * need)
			rows.append([year, 500, name, f'Replace {kva:g} kVA transformer with at least {size} kVA', size, 'kVA', round(size * costs['Transformer']), why])
		elif check == 'Regulator':
			kva, buses = equipment[name][1:]
			rows.append([year, 500 if buses & subBuses else 604, name, f'Replace {kva:g} kVA regulator with at least {math.ceil(kva * need)} kVA', 1, 'each', round(costs['Regulator']), why])
	lows = sorted((y, v, k[1]) for k, (y, v) in first.items() if k[0] == 'Low voltage')
	if lows:
		year, volts, bus = lows[0]
		rows.append([year, 604, bus, f'Voltage regulation near {bus}; the engineer chooses a regulator, capacitors, conversion or reconductoring', 1, 'each', round(costs['Regulator']),
			f'{len(lows)} primary service buses below {limits["Low voltage"]:g} V; {bus} {volts:.1f} V'])
	return sorted(rows, key=lambda x: (x[0], x[1], x[2]))

def _totalCost(amounts):
	'''Keep an estimate incomplete when any of its projects cannot be priced.'''
	total = 0
	for amount in amounts:
		if amount == '':
			return ''
		total += amount
	return total

def _constructionPlan(projects, baseYear, cwpYears, endYear, duration, escalation, discount, budget):
	"""Spread base-year project costs across construction years and price each year's payments."""
	# A base-year failure still needs work next year, even if only the base year solved.
	endYear = max([endYear] + [row[0] for row in projects])
	payments = {year: [] for year in range(baseYear + 1, endYear + 1)}
	scheduled = []
	for project in projects:
		due, cost = project[0], project[7]
		start = max(baseYear + 1, due - duration + 1)
		if cost != '':
			share, remainder = divmod(cost, due - start + 1)
		spending, worth = [], []
		for year in range(start, due + 1):
			base = nominal = present = ''
			if cost != '':
				# Assign leftover dollars to the last installments so base costs reconcile.
				base = share + int(due - year < remainder)
				years = year - baseYear
				nominal = round(base * (1 + escalation) ** years)
				present = round(nominal / (1 + discount) ** years)
			payments[year].append((year == start, year == due, base, nominal, present))
			spending.append(nominal)
			worth.append(present)
		scheduled.append(project + [start, _totalCost(spending), _totalCost(worth)])
	annual = []
	for year, items in payments.items():
		base, nominal, present = [_totalCost(p[i] for p in items) for i in (2, 3, 4)]
		gap = max(0, nominal - budget) if budget != '' and nominal != '' else ''
		annual.append([year, 'CWP' if year <= baseYear + cwpYears else 'Long-range',
			sum(p[0] for p in items), len(items), sum(p[1] for p in items),
			base, nominal, present, budget, gap, sum(p[2] == '' for p in items)])
	return scheduled, annual

def _listNames(names, limit=10):
	''' Names for a message: at most limit of them, each cut to 40 characters. '''
	names = [name if len(name) <= 40 else name[:39] + '…' for name in names]
	return ', '.join(names[:limit]) + (f' and {len(names) - limit} more' if len(names) > limit else '')

def feederLoadClasses(tree):
	''' {lowercase load name: (the name as the circuit writes it, the class= number it states or None)} for every load in the circuit. '''
	loads = {}
	for ob in tree:
		kind, _, name = str(ob.get('object', '')).partition('.')
		if kind.lower() != 'load' or not name:
			continue
		name = name.strip('"\'')
		number = next((str(v).strip() for k, v in ob.items() if k.lower() == 'class'), None)
		first, stated = loads.get(name.lower(), (name, None))
		loads[name.lower()] = (first, stated if number is None else number) # an edit command can set the class later
	return loads

def readLoadClasses(text, feederLoads):
	''' Check a load classes file, a CSV with the columns load and class and an optional growth column in %/yr. Return
	{lowercase load name: class} and the rate of each large-load class, one with its own growth rate. '''
	try:
		rows = list(csv.reader(io.StringIO(text)))
	except csv.Error as e:
		raise ValueError(f'The load classes file is not a readable CSV file ({e}).')
	header = [cell.strip().lower() for cell in rows[0]] if rows else []
	if not {'load', 'class'} <= set(header):
		raise ValueError('The load classes file needs a header row with the columns load and class. A growth column is optional.')
	width = max(map(len, rows))
	columns = [header.index(name) if name in header else width for name in ('load', 'class', 'growth')]
	table = [[row[i].strip() if i < len(row) else '' for i in columns] for row in rows[1:] if any(cell.strip() for cell in row)]
	names = [name for name, _, _ in table]
	if '' in names:
		raise ValueError('Every row of the load classes file needs a load name.')
	unknown = [name for name in names if name.lower() not in feederLoads]
	if unknown:
		raise ValueError(f'The load classes file names loads that are not in the circuit: {_listNames(unknown)}. Use the load names the circuit editor shows.')
	repeated = [feederLoads[key][0] for key, count in Counter(name.lower() for name in names).items() if count > 1]
	if repeated:
		raise ValueError(f'The load classes file lists these loads more than once: {_listNames(repeated)}.')
	standard = {**LOAD_CLASSES, DEFAULT_CLASS.lower(): DEFAULT_CLASS}
	classes, rates, spelling = {}, {}, {}
	for name, label, growth in table:
		load = _listNames([name])
		if not label:
			raise ValueError(f'Load {load} needs a class in the load classes file.')
		if growth == '':
			if label.lower() not in standard:
				raise ValueError(f'Load {load} has the class {_listNames([label])}. Use residential, commercial, industrial, other or unclassified, '
					'or give a large load its own rate in the growth column.')
			classes[name.lower()] = standard[label.lower()]
			continue
		try:
			rate = float(growth) / 100
		except ValueError:
			rate = math.nan
		if not math.isfinite(rate) or rate < -1:
			raise ValueError(f'Load {load}: growth must be a number of at least -100 (%/yr).')
		if label.lower() in standard or label.lower() == MIXED_CLASS.lower() or not LARGE_LOAD_CLASS.fullmatch(label):
			raise ValueError(f'Load {load} has its own growth rate, so its class needs a name of its own: up to 40 letters, digits, spaces and '
				'- _ . & ( ) / characters, other than residential, commercial, industrial, other, unclassified or mixed.')
		label = spelling.setdefault(label.lower(), label)
		if rates.setdefault(label, rate) != rate:
			raise ValueError(f'The large-load class {label} has more than one growth rate. Give each rate its own class name.')
		classes[name.lower()] = label
	return classes, rates

def assignLoadClasses(tree, text=None):
	''' Give every load in the circuit a growth class: the one the load classes file (text) gives it, else the one its
	OpenDSS class= number names, else the default class. Return {lowercase load name: class}, the large-load rates,
	{lowercase load name: 'file', 'feeder', 'unmapped' (a class= number the model does not read) or None} and the loads
	as feederLoadClasses gives them. '''
	loads = feederLoadClasses(tree)
	classes, sources = {}, {}
	for key, (_, number) in loads.items():
		try:
			value = float(number) if number is not None else math.nan
		except ValueError:
			value = math.nan
		classes[key] = DSS_CLASS_NUMBERS.get(int(value)) if value.is_integer() else None
		sources[key] = None if number is None else 'feeder' if classes[key] else 'unmapped'
		classes[key] = classes[key] or DEFAULT_CLASS
	rates = {}
	if text is not None:
		fromFile, rates = readLoadClasses(text, loads)
		classes.update(fromFile)
		sources.update(dict.fromkeys(fromFile, 'file'))
	return classes, rates, sources, loads

def _classMultiplier(rate, longRate, year, cwpYears):
	''' Compound growth through the CWP at rate, then at longRate. '''
	return (1 + rate) ** year if year <= cwpYears or rate == longRate else (1 + rate) ** cwpYears * (1 + longRate) ** (year - cwpYears)

def classColoring(omdTree, loadClasses):
	''' Map coloring rows of name, growth class and CWP growth: each load's row, then a row for each bus with loads. A
	feeder can draw a load on top of its bus, so the bus takes its loads' class, or Mixed with no rate when they differ. '''
	parents = {ob['name'].lower(): ob['parent'] for ob in omdTree.values() if ob.get('object') == 'load' and 'name' in ob and 'parent' in ob}
	buses = defaultdict(set)
	for name, cls, rate in loadClasses:
		if name.lower() in parents:
			buses[parents[name.lower()]].add((cls, rate))
	return [list(row) for row in loadClasses] + [[bus, *next(iter(found))] if len(found) == 1 else [bus, MIXED_CLASS, ''] for bus, found in buses.items()]

def violationMap(modelDir, omdName, first, loadClasses=None):
	''' Feeder map colored by the year each bus, line or transformer first fails. Built in a temporary folder so the model folder gets no extra files.
	loadClasses, rows of load name, class and CWP growth, adds a coloring by growth class that the map's color menu offers. '''
	with open(Path(modelDir, omdName)) as f:
		omd = json.load(f)
	years = {}
	for (_, name), (year, _) in first.items():
		years[name] = min(year, years.get(name, year))
	omd['attachments'] = {'coloringFiles': {'firstYearFailing.csv': {'csv': 'name,first year failing\n' + ''.join(f'{k},{v}\n' for k, v in years.items()), 'colorOnLoadColumnIndex': '1'}}}
	if loadClasses:
		table = io.StringIO()
		csv.writer(table, lineterminator='\n').writerows([['name', 'growth class', 'CWP growth (%/yr)']] + classColoring(omd['tree'], loadClasses))
		omd['attachments']['coloringFiles']['loadGrowthClass.csv'] = {'csv': table.getvalue()}
	with tempfile.TemporaryDirectory() as tempDir:
		with open(Path(tempDir, 'color.omd'), 'w') as f:
			json.dump(omd, f)
		geo.map_omd(Path(tempDir, 'color.omd'), tempDir, open_browser=False)
		return Path(tempDir, 'geoJson_offline.html').read_text(encoding='utf-8')

def work(modelDir, inputDict):
	''' Run the model in its directory. '''
	modelDir, cwd = os.path.abspath(modelDir), os.getcwd() # runDSS changes the working directory, so every path must be absolute.
	baseYear, cwpYears, lastYear = int(inputDict['baseYear']), int(inputDict['cwpYears']), int(inputDict['projectionLength'])
	growth = float(inputDict['loadGrowth']) / 100
	longGrowth = inputDict.get('longRangeGrowth', '')
	longRate = None if longGrowth == '' else float(longGrowth) / 100 # blank: each class keeps its own rate after the CWP
	longGrowth = growth if longRate is None else longRate
	# A blank class rate, and every class in a study saved before growth by class, uses Load Growth.
	enteredRates = {label: str(inputDict.get(key + 'Growth', '')).strip() for key, label in LOAD_CLASSES.items()}
	rates = {label: growth if value == '' else float(value) / 100 for label, value in enteredRates.items()}
	rates[DEFAULT_CLASS] = growth
	duration = float(inputDict.get('constructionYears', 1))
	escalation = float(inputDict.get('costEscalation', 0)) / 100
	discount = float(inputDict.get('discountRate', 0)) / 100
	budget = inputDict.get('annualBudget', '')
	if lastYear < 0 or cwpYears < 0:
		raise ValueError('Planning periods must be nonnegative.')
	if any(not math.isfinite(rate) or rate < -1 for rate in (growth, longGrowth, *rates.values())):
		raise ValueError('Annual load growth must be finite and at least -100%.')
	if not duration.is_integer() or duration < 1:
		raise ValueError('Construction years must be a positive whole number.')
	duration = int(duration)
	if any(not math.isfinite(rate) or rate <= -1 for rate in (escalation, discount)):
		raise ValueError('Cost escalation and discount rates must be finite and greater than -100%.')
	if budget != '':
		budget = float(budget)
		if not budget.is_integer() or budget < 0:
			raise ValueError('Enter an annual budget in nonnegative whole dollars or leave it blank.')
		budget = int(budget)
	limits = {'Low voltage': float(inputDict['lowVoltsThreshold']), 'High voltage': float(inputDict['highVoltsThreshold']), 'Line': float(inputDict['lineThreshold']),
		'Power transformer': float(inputDict['transformerThreshold']), 'Regulator': float(inputDict['regulatorThreshold'])}
	if any(not math.isfinite(limit) or limit <= 0 for limit in limits.values()):
		raise ValueError('Voltage and equipment loading limits must be positive finite numbers.')
	if limits['Low voltage'] >= limits['High voltage']:
		raise ValueError('The low voltage limit must be below the high voltage limit.')
	costs = {'Line': float(inputDict['reconductorCost']), 'Transformer': float(inputDict['transformerCost']), 'Regulator': float(inputDict['regulatorCost'])}
	if any(not math.isfinite(cost) or cost < 0 for cost in costs.values()):
		raise ValueError('Unit costs must be finite and nonnegative.')
	# Feeder to OpenDSS. The editor can rename the feeder, so find it by listing the folder. Drop the feeder's export, show and plot
	# commands, which would add report files to the model folder or open a viewer. This does not make a hostile feeder safe:
	# OpenDSS also takes abbreviated commands and has others that write files.
	feeders = [x for x in os.listdir(modelDir) if x.endswith('.omd')]
	omdName = inputDict.get('feederName1', '') + '.omd'
	if omdName not in feeders:
		if len(feeders) != 1:
			raise ValueError('Select a single feeder for the work plan.')
		omdName = feeders[0]
	inputDict['feederName1'] = omdName[:-4]
	tree = [x for x in opendss.dssConvert.omdToTree(Path(modelDir, omdName)) if str(x.get('!CMD')).lower() not in ('export', 'show', 'plot')]
	dssPath = str(Path(modelDir, 'circuit.dss'))
	opendss.dssConvert.treeToDss(tree, dssPath)
	# Known new loads, uploaded with the file chooser. Clearing the file deletes it, which means no new loads.
	newLoadsPath = inputPath(modelDir, inputDict, 'newLoadsDataFileName')
	newLoads = pd.read_csv(newLoadsPath, dtype={'bus': str}, keep_default_na=False) if newLoadsPath else pd.DataFrame(columns=['year', 'bus', 'kw', 'pf'])
	if not {'year', 'bus', 'kw', 'pf'} <= set(newLoads.columns):
		raise Exception('The new loads file needs the columns year, bus, kw and pf.')
	# Preserve identifiers like 0012 and NA. Converting to a number can connect a load to a different bus.
	newLoads['bus'] = newLoads['bus'].str.strip()
	if (newLoads['bus'] == '').any():
		raise ValueError('Every new load needs a bus name.')
	# kw and pf go into an OpenDSS command, where a line break in a cell would start another command. solveYear writes OpenDSS's own name for each bus.
	newLoads[['year', 'kw', 'pf']] = newLoads[['year', 'kw', 'pf']].apply(pd.to_numeric, errors='coerce')
	if not all(math.isfinite(value) for value in newLoads[['year', 'kw', 'pf']].to_numpy().flat):
		raise Exception('The new loads file needs a number in every year, kw and pf cell.')
	if (newLoads['year'] % 1 != 0).any():
		raise ValueError('New load years must be whole calendar years.')
	if ((newLoads['pf'].abs() > 1) | (newLoads['pf'] == 0)).any():
		raise ValueError('New load power factors must have a magnitude greater than zero and at most one.')
	# Growth class of each existing load, from the optional load classes file, then the circuit's class= numbers. Clearing the file deletes it.
	classText = inputText(modelDir, inputDict, 'loadClassesDataFileName') if inputPath(modelDir, inputDict, 'loadClassesDataFileName') else None
	loadClass, largeRates, classSource, feederLoads = assignLoadClasses(tree, classText)
	rates.update(largeRates)
	laterRates = {cls: rate if longRate is None else longRate for cls, rate in rates.items()}
	first, worst, yearRows, equipmentLoading, notes, classMults, classRows = {}, {}, [], [], [], [], []
	try:
		if not solveYear(dssPath, 1.0, []):
			raise Exception('The feeder did not solve in OpenDSS. Open it in the circuit editor and check it.')
		lines, unrated, equipment, distribution, voltageBuses = readCircuit(tree)
		# Base-year kW of each class. Disabled loads are not in the study.
		baseKw, classKw = {}, defaultdict(float)
		for load in opendss.dss.Loads:
			baseKw[load.Name().lower()] = load.kW()
			classKw[loadClass.get(load.Name().lower(), DEFAULT_CLASS)] += load.kW()
		order = [*LOAD_CLASSES.values(), *sorted(largeRates, key=str.lower), DEFAULT_CLASS]
		classes = [cls for cls in order if cls in classKw] or [DEFAULT_CLASS]
		# Solve each year's peak. Keep the first year and the worst value of every failed check.
		for year in range(lastYear + 1):
			mults = {cls: _classMultiplier(rates[cls], laterRates[cls], year, cwpYears) for cls in classes}
			# When every class has the same multiplier, OpenDSS's loadmult scales the circuit as it did before classes.
			uniform = len(set(mults.values())) == 1
			mult = mults[classes[0]] if uniform else 1.0
			perLoad = None if uniform else {name: mults[loadClass.get(name, DEFAULT_CLASS)] for name in baseKw}
			due = newLoads[newLoads['year'] <= baseYear + year]
			yearBuses = voltageBuses.copy()
			if not solveYear(dssPath, mult, due[['bus', 'kw', 'pf']].values.tolist(), yearBuses, perLoad):
				if year == 0:
					raise Exception('The feeder did not solve with the base-year new loads.')
				notes.append(f'The power flow did not converge in {baseYear + year}, so the study stops at {baseYear + year - 1}.')
				break
			found, low, high, loading = checkYear(yearBuses, lines, equipment, limits)
			for k, v in found.items():
				first.setdefault(k, (year, v))
				worst[k] = min(v, worst.get(k, v)) if k[0] == 'Low voltage' else max(v, worst.get(k, v))
			kw, kvar = [-x for x in opendss.dss.Circuit.TotalPower()] # negative kW means the circuit exports
			lowBus, highBus = min(low, key=low.get, default=''), max(high, key=high.get, default='')
			mostLine = max((k for k in loading if k[0] == 'Line'), key=loading.get, default=('', ''))
			# The load multiplier is the existing load's forecast over its base-year kW.
			existingKw = sum(classKw[cls] * mults[cls] for cls in classes)
			if not uniform:
				mult = existingKw / sum(classKw.values()) if sum(classKw.values()) else 1.0
			classMults.append(mults)
			newKw = float(due['kw'].sum())
			classRows.append([baseYear + year, 'Base' if year == 0 else 'CWP' if year <= cwpYears else 'Long-range'] + [round(classKw[cls] * mults[cls], 1) for cls in classes]
				+ [round(newKw, 1), round(existingKw + newKw, 1)])
			yearRows.append([baseYear + year, 'Base' if year == 0 else 'CWP' if year <= cwpYears else 'Long-range', round(mult, 3), round(due['kw'].sum()), round(kw),
				round(abs(kw) / (math.hypot(kw, kvar) or 1), 3), round(opendss.dss.Circuit.Losses()[0] / 1000, 1), round(low.get(lowBus, 0), 1), lowBus,
				round(high.get(highBus, 0), 1), round(loading.get(mostLine, 0)), mostLine[1], len(found)])
			equipmentLoading.append({name: round(v) for (kind, name), v in loading.items() if kind != 'Line'})
	finally:
		os.chdir(cwd)
	# Projects. A deficiency already present at the base-year peak is scheduled in the first CWP year.
	projects = planProjects({k: (max(y, 1), v) for k, (y, v) in first.items()}, worst, lines, equipment, limits, costs)
	for row in projects:
		row[0] += baseYear
		row.insert(1, 'CWP' if row[0] <= baseYear + cwpYears else 'Long-range')
	projects, annual = _constructionPlan(projects, baseYear, cwpYears, yearRows[-1][0], duration, escalation, discount, budget)
	# One pair of rates describes the forecast when every class in the study grows alike. An entered long-range rate applies to every class.
	pairs = {(rates[cls], laterRates[cls]) for cls in classes}
	byClass = len(pairs) > 1
	cwpRate, laterRate = (None, longRate) if byClass else pairs.pop()
	growthText = 'at their class rates (see Load Growth by Class)' if byClass else f'{cwpRate * 100:g}%/yr'
	if laterRate is not None and laterRate != cwpRate and lastYear > cwpYears:
		growthText += f' through {baseYear + cwpYears}, then {laterRate * 100:g}%/yr'
	sources = Counter(classSource.get(name) for name in baseKw)
	classCounts = Counter(loadClass.get(name, DEFAULT_CLASS) for name in baseKw)
	unused = [key for key, label in LOAD_CLASSES.items() if enteredRates[label] != '' and label not in classCounts]
	notes += [text for test, text in [
		(True, f'Existing loads grow {growthText} from the {baseYear} peak. The CWP ends in {baseYear + cwpYears}. The last peak studied is {yearRows[-1][0]}. '
			'Unit costs are placeholders until you enter your historical averages, and a licensed PE must review the study (7 CFR 1710.250(i)).'),
		(sources['file'] or sources['feeder'] or sources['unmapped'], f"{sources['file']} loads take their class from the load classes file and {sources['feeder']} from the "
			f"circuit's OpenDSS class numbers. {classCounts[DEFAULT_CLASS]} loads are in the default class, {DEFAULT_CLASS}, which grows at Load Growth."
			+ (f" {sources['unmapped']} of the default-class loads state an OpenDSS class number other than 1 to 4." if sources['unmapped'] else '')),
		(unused, f"No load in the study is in the {' or '.join(unused)} class, so {'that rate is' if len(unused) == 1 else 'those rates are'} not used."),
		(True, f'Summary costs use {baseYear} dollars and the year each project is needed. Annual spending uses the payment year, {escalation * 100:g}% annual escalation and a {discount * 100:g}% discount rate for present worth.'),
		(any(p[0] - baseYear < duration for p in projects), f'Some projects have fewer than {duration} construction years available. Their costs are spread over the remaining years. Check the proposed start dates.'),
		(not first, f'No check fails through {yearRows[-1][0]}.'),
		(unrated, f'{unrated} primary lines state no ampacity in the feeder, so their loading was not checked.'),
		(distribution, f'{distribution} distribution transformers and the secondaries are not checked: RUS treats that work as non-site-specific (codes 601 and 602), estimated from historical averages.'),
		(any(x[1] is None for x in lines.values()), 'Some lines have no length units, so their reconductoring cost is blank.'),
		(any(k[0] == 'High voltage' for k in first), 'High primary voltage at peak is listed but not priced. Check regulator settings and generation first.'),
		(any(0 < r[7] < 114 for r in yearRows), 'Some primary voltages fall below 114 V (0.95 pu), where OpenDSS loads switch to constant impedance, so those values understate the drop.'),
		(yearRows[0][4] < 0, 'The circuit exports power at the base-year peak. Load growth scales loads only, not generation.')] if test]
	for plan in ('CWP', 'Long-range'):
		amounts = [row[7] for row in projects if row[1] == plan]
		if '' in amounts:
			known = sum(amount for amount in amounts if amount != '')
			notes.append(f'{plan} includes unpriced work. The priced subtotal is ${known:,}. Affected totals are blank.')
	gaps = [row for row in annual if row[9]]
	if gaps:
		notes.append(f'Among fully priced years, spending first exceeds the budget in {gaps[0][0]}. The schedule assumes no carryover or deferrals.')
	# Compare funding by payment year. A long-range project can draw on the CWP budget.
	funding = []
	if duration > 1 or escalation or discount or budget != '':
		for period in ('CWP', 'Long-range', 'Total'):
			rows = [row for row in annual if period == 'Total' or row[1] == period]
			if rows:
				funding.append([period] + [_totalCost(row[i] for row in rows) for i in range(5, 10)])
	# Tables and download files.
	limitText = {'Low voltage': f'{limits["Low voltage"]:g} V min', 'High voltage': f'{limits["High voltage"]:g} V max', **{k: f'{v:g}%' for k, v in limits.items() if 'voltage' not in k}}
	codeRows = [[c, RUS_CODES[c]] + [_totalCost(p[7] for p in projects if p[2] == c and p[1] == plan) for plan in ('CWP', 'Long-range')] for c in sorted({p[2] for p in projects})]
	shown = sorted({0, len(yearRows) - 1} | set(range(1, min(cwpYears, len(yearRows) - 1) + 1))) # loading table: base year, each CWP year and the last year solved
	outData = {
		'notes': notes,
		'summaryHeadings': ['Feeder', 'Base year', 'Circuit kW at base', 'CWP growth (%/yr)', 'CWP projects', 'CWP cost ($)', 'Long-range projects', 'Long-range cost ($)', 'Long-range growth (%/yr)'],
		'summaryValues': [[omdName[:-4], baseYear, yearRows[0][4], 'By class' if byClass else cwpRate * 100, sum(p[1] == 'CWP' for p in projects), _totalCost(r[2] for r in codeRows),
			sum(p[1] == 'Long-range' for p in projects), _totalCost(r[3] for r in codeRows), 'By class' if laterRate is None else laterRate * 100]],
		'classHeadings': ['Class', 'Loads', f'{baseYear} kW', 'CWP growth (%/yr)', 'Long-range growth (%/yr)', f'{yearRows[-1][0]} kW', f'Change by {yearRows[-1][0]} (kW)'],
		'classValues': [[cls, classCounts[cls], round(classKw[cls], 1), round(rates[cls] * 100, 6), round(laterRates[cls] * 100, 6),
			round(classKw[cls] * classMults[-1][cls], 1), round(classKw[cls] * classMults[-1][cls] - classKw[cls], 1)] for cls in classes],
		'classForecastHeadings': ['Year', 'Period'] + [f'{cls} (kW)' for cls in classes] + ['New loads (kW)', 'Total load (kW)'],
		'classForecastValues': classRows,
		'projectHeadings': ['Year needed', 'Plan', 'RUS code', 'Element', 'Action', 'Quantity', 'Unit', 'Cost ($)', 'Justification', 'Start year', 'Spending ($)', 'Present worth ($)'],
		'projectValues': projects,
		'fundingHeadings': ['Payment period', 'Base cost ($)', 'Spending ($)', 'Present worth ($)', 'Budget ($)', 'Sum of annual shortfalls ($)'],
		'fundingValues': funding,
		'constructionHeadings': ['Year', 'Period', 'Starts', 'Active', 'Due', 'Base cost ($)', 'Spending ($)', 'Present worth ($)', 'Budget ($)', 'Shortfall ($)', 'Unpriced'],
		'constructionValues': annual,
		'codeHeadings': ['RUS code', 'Description', 'CWP cost ($)', 'Long-range cost ($)'],
		'codeValues': codeRows,
		'violationHeadings': ['Check', 'Element', 'Limit', 'First year failing', 'Value that year', 'Worst value'],
		'violationValues': [[k[0], k[1], limitText[k[0]], baseYear + y, round(v, 1), round(worst[k], 1)] for k, (y, v) in sorted(first.items(), key=lambda x: (x[1][0], x[0]))],
		'equipmentHeadings': ['Equipment', 'Type', 'Nameplate kVA', 'Limit (%)'] + [str(baseYear + y) for y in shown],
		'equipmentValues': [[n, e[0], e[1], limits[e[0]]] + [equipmentLoading[y][n] for y in shown] for n, e in equipment.items()],
		'yearHeadings': ['Year', 'Period', 'Load multiplier', 'New loads (kW)', 'Circuit kW', 'Circuit PF', 'Losses (kW)', 'Lowest primary V', 'at', 'Highest primary V', 'Most loaded line (%)', 'line', 'Failed checks'],
		'yearValues': yearRows}
	for key in ('project', 'violation'):
		pd.DataFrame(outData[key + 'Values'], columns=outData[key + 'Headings']).to_csv(Path(modelDir, f'output_{key}s.csv'), index=False)
	pd.DataFrame(annual, columns=outData['constructionHeadings']).to_csv(Path(modelDir, 'output_construction.csv'), index=False)
	pd.DataFrame(classRows, columns=outData['classForecastHeadings']).to_csv(Path(modelDir, 'output_load_forecast.csv'), index=False)
	# The map's color menu also offers each load's growth class when any load has one.
	mapClasses = [[feederLoads.get(name, (name,))[0], loadClass.get(name, DEFAULT_CLASS), round(rates[loadClass.get(name, DEFAULT_CLASS)] * 100, 6)]
		for name in baseKw] if classes != [DEFAULT_CLASS] else None
	outData['violationMap'] = violationMap(modelDir, omdName, {k: (baseYear + y, v) for k, (y, v) in first.items()}, mapClasses) if first else ''
	outData['mapClassColoring'] = bool(first and mapClasses)
	outData['stdout'] = 'Success'
	outData['stderr'] = ''
	return outData

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultInputs = {
		'user': 'admin',
		'modelType': modelName,
		'created': str(datetime.datetime.now()),
		'feederName1': 'iowa240.clean.dss',
		'newLoadsDataFileName': 'input_newLoads.csv',
		'newLoadsUIDisplay': 'planned-load-additions-2027-2034.csv',
		'baseYear': '2026',
		'loadGrowth': '2',
		'longRangeGrowth': '',
		'residentialGrowth': '',
		'commercialGrowth': '',
		'industrialGrowth': '',
		'otherGrowth': '',
		'loadClassesDataFileName': 'input_loadClasses.csv',
		'loadClassesUIDisplay': '',
		'constructionYears': '1',
		'costEscalation': '0',
		'discountRate': '0',
		'annualBudget': '',
		'cwpYears': '4',
		'projectionLength': '20',
		'lowVoltsThreshold': '118',
		'highVoltsThreshold': '126',
		'lineThreshold': '80',
		'transformerThreshold': '105',
		'regulatorThreshold': '100',
		'reconductorCost': '200000',
		'transformerCost': '50',
		'regulatorCost': '70000',
	}
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs, files={'newLoadsDataFileName': 'work-plan/planned-load-additions-2027-2034.csv'})
	try:
		shutil.copyfile(Path(__neoMetaModel__._omfDir, 'static', 'publicFeeders', 'iowa240.clean.dss.omd'), Path(modelDir, 'iowa240.clean.dss.omd'))
	except:
		return False
	return creationCode

@neoMetaModel_test_setup
def _tests():
	''' Run the example, check the projects its new loads and 2%/yr growth call for, run it with growth by class, then run it again with the new loads cleared. '''
	# Both overloaded circuits between the same buses need work.
	lines = {'a': (100, 1, 'source', 'end'), 'b': (200, 2, 'source', 'end')}
	rows = planProjects({('Line', n): (1, 90) for n in lines}, {('Line', 'a'): 96, ('Line', 'b'): 120},
		lines, {}, {'Line': 80}, {'Line': 1000})
	assert rows[0][3:7] == ['Reconductor 2 section(s) to at least 300 A', 3, 'mi', 3000], rows
	assert _totalCost([3000, '']) == '' and _totalCost([3000, 0]) == 3000
	modelLoc = Path(__neoMetaModel__._omfDir, 'data', 'Model', 'admin', 'Automated Testing of ' + modelName)
	try:
		shutil.rmtree(modelLoc)
	except:
		pass # No previous test results.
	new(modelLoc)
	__neoMetaModel__.renderAndShow(modelLoc)
	cwd = os.getcwd()
	__neoMetaModel__.runForeground(modelLoc)
	__neoMetaModel__.renderAndShow(modelLoc)
	assert os.getcwd() == cwd, 'work() must restore the working directory that runDSS changes.'
	with open(Path(modelLoc, 'allOutputData.json')) as f:
		out = json.load(f)
	assert {tuple(p[:3]) for p in out['projectValues']} == {(2028, 'CWP', 300), (2028, 'CWP', 604), (2034, 'Long-range', 500)}, out['projectValues']
	assert out['summaryValues'][0][4:7] == [3, 521098, 4], 'Two reconductoring runs (2.26 mi) and one voltage project in the CWP; substation work in the long-range plan.'
	assert 125 < max(r[5] for r in out['violationValues'] if r[1] == 'sub_xfmr') < 135, 'sub_xfmr loading is % of nameplate kVA (about 119% on OpenDSS normhkva).'
	assert any(r[:2] == ['Low voltage', 'bus3118'] and r[3] == 2028 for r in out['violationValues']), 'Check the new data center at bus3118 from its first year in service.'
	assert out['yearValues'][1][8] == 'bus3131', 'The 250 kW single-phase load on bus3131 (node 2 only) should set the 2027 lowest voltage.'
	assert out['yearValues'][-1][4] < 13000, 'New loads are status=fixed, so load growth must not scale them.'
	assert sum(row[6] for row in out['constructionValues'] if row[1] == 'CWP') == 521098
	assert out['summaryValues'][0][7] == 835150 and sum(r[0] == 'Low voltage' for r in out['violationValues']) == 110
	assert set(out['fileNames']) == {'allInputData.json', 'allOutputData.json', 'circuit.dss', 'input_newLoads.csv', 'iowa240.clean.dss.omd', 'output_projects.csv', 'output_violations.csv', 'output_construction.csv', 'output_load_forecast.csv'}, out['fileNames']
	assert out['classValues'] == [['Unclassified', 194, 1176.5, 2.0, 2.0, 1748.2, 571.7]] and not out['mapClassColoring'], 'With no classes every load grows at Load Growth.'
	# Growth by class: the illustrative classes file puts 8 large loads in faster-growing classes, which enlarges the substation transformer.
	inputsFile = Path(modelLoc, 'allInputData.json')
	shutil.copyfile(Path(__neoMetaModel__._omfDir, 'static', 'examples', 'work-plan', 'load-classes-illustrative.csv'), Path(modelLoc, 'input_loadClasses.csv'))
	inputsFile.write_text(json.dumps(json.loads(inputsFile.read_text()) | {'loadClassesUIDisplay': 'load-classes-illustrative.csv', 'commercialGrowth': '3', 'industrialGrowth': '4'}, indent=4))
	__neoMetaModel__.runForeground(modelLoc)
	__neoMetaModel__.renderAndShow(modelLoc)
	with open(Path(modelLoc, 'allOutputData.json')) as f:
		out = json.load(f)
	assert [row[:2] for row in out['classValues']] == [['Commercial', 6], ['Industrial', 1], ['Grain dryer', 1], ['Unclassified', 186]], out['classValues']
	assert out['classForecastValues'][-1][2:] == [312.2, 43.0, 262.2, 1340.7, 9250.0, 11208.2], out['classForecastValues'][-1]
	assert [p[5] for p in out['projectValues'] if p[3] == 'sub_xfmr'] == [12740], 'At least 12,740 kVA, up from 12,503 kVA with uniform growth.'
	# The guide's walkthrough quotes these: the same CWP projects, a $847,000 long-range plan (from $835,150) and 112 low-voltage buses (from 110).
	assert out['summaryValues'][0][4:8] == [3, 521098, 4, 847000], out['summaryValues']
	assert sum(r[0] == 'Low voltage' for r in out['violationValues']) == 112
	assert out['mapClassColoring'] and 'loadGrowthClass.csv' in out['violationMap']
	# The file chooser's Clear blanks the file's name and deletes the stored copy; the model then runs with no new loads.
	inputsFile.write_text(json.dumps(json.loads(inputsFile.read_text()) | {'newLoadsUIDisplay': '', 'loadClassesUIDisplay': '', 'commercialGrowth': '', 'industrialGrowth': ''}, indent=4))
	os.remove(Path(modelLoc, 'input_newLoads.csv'))
	os.remove(Path(modelLoc, 'input_loadClasses.csv'))
	__neoMetaModel__.runForeground(modelLoc)
	with open(Path(modelLoc, 'allOutputData.json')) as f:
		out = json.load(f)
	assert out['projectValues'] == [] and 'No check fails through 2046.' in out['notes'], 'Growth alone breaks nothing on iowa240 by 2046.'

if __name__ == '__main__':
	_tests()
