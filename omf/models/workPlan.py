'''
Check a feeder against a cooperative's design criteria at projected peak load for every year of its
Construction Work Plan (CWP) and long-range plan, and list first-pass projects with RUS codes and costs.
'''
import shutil, datetime, math, tempfile
from pathlib import Path
import networkx as nx

# OMF imports
import omf
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers import opendss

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

def isPrimary(baseVolts):
	''' True for a distribution primary bus (1 kV to 35 kV class), given its line-to-neutral base in volts. '''
	return 600 <= baseVolts <= 21000

def solveYear(dssPath, loadMult, newLoads, voltageBuses=None):
	''' Compile the circuit fresh, so regulator taps never carry over from another year, then scale every load, add the new loads in service, and solve. '''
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

def violationMap(modelDir, omdName, first):
	''' Feeder map colored by the year each bus, line or transformer first fails. Built in a temporary folder so the model folder gets no extra files. '''
	with open(Path(modelDir, omdName)) as f:
		omd = json.load(f)
	years = {}
	for (_, name), (year, _) in first.items():
		years[name] = min(year, years.get(name, year))
	omd['attachments'] = {'coloringFiles': {'firstYearFailing.csv': {'csv': 'name,first year failing\n' + ''.join(f'{k},{v}\n' for k, v in years.items()), 'colorOnLoadColumnIndex': '1'}}}
	with tempfile.TemporaryDirectory() as tempDir:
		with open(Path(tempDir, 'color.omd'), 'w') as f:
			json.dump(omd, f)
		omf.geo.map_omd(Path(tempDir, 'color.omd'), tempDir, open_browser=False)
		return Path(tempDir, 'geoJson_offline.html').read_text()

def work(modelDir, inputDict):
	''' Run the model in its directory. '''
	modelDir, cwd = os.path.abspath(modelDir), os.getcwd() # runDSS changes the working directory, so every path must be absolute.
	baseYear, cwpYears, lastYear = int(inputDict['baseYear']), int(inputDict['cwpYears']), int(inputDict['projectionLength'])
	growth = float(inputDict['loadGrowth']) / 100
	longGrowth = inputDict.get('longRangeGrowth', '')
	longGrowth = growth if longGrowth == '' else float(longGrowth) / 100
	duration = float(inputDict.get('constructionYears', 1))
	escalation = float(inputDict.get('costEscalation', 0)) / 100
	discount = float(inputDict.get('discountRate', 0)) / 100
	budget = inputDict.get('annualBudget', '')
	if lastYear < 0 or cwpYears < 0:
		raise ValueError('Planning periods must be nonnegative.')
	if any(not math.isfinite(rate) or rate < -1 for rate in (growth, longGrowth)):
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
	first, worst, yearRows, equipmentLoading, notes = {}, {}, [], [], []
	try:
		if not solveYear(dssPath, 1.0, []):
			raise Exception('The feeder did not solve in OpenDSS. Open it in the circuit editor and check it.')
		lines, unrated, equipment, distribution, voltageBuses = readCircuit(tree)
		# Solve each year's peak. Keep the first year and the worst value of every failed check.
		for year in range(lastYear + 1):
			mult = (1 + growth) ** year if year <= cwpYears or growth == longGrowth else (
				(1 + growth) ** cwpYears * (1 + longGrowth) ** (year - cwpYears))
			due = newLoads[newLoads['year'] <= baseYear + year]
			yearBuses = voltageBuses.copy()
			if not solveYear(dssPath, mult, due[['bus', 'kw', 'pf']].values.tolist(), yearBuses):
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
	growthText = f'{growth * 100:g}%/yr'
	if longGrowth != growth and lastYear > cwpYears:
		growthText += f' through {baseYear + cwpYears}, then {longGrowth * 100:g}%/yr'
	notes += [text for test, text in [
		(True, f'Existing loads grow {growthText} from the {baseYear} peak. The CWP ends in {baseYear + cwpYears}. The last peak studied is {yearRows[-1][0]}. '
			'Unit costs are placeholders until you enter your historical averages, and a licensed PE must review the study (7 CFR 1710.250(i)).'),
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
		'summaryValues': [[omdName[:-4], baseYear, yearRows[0][4], growth * 100, sum(p[1] == 'CWP' for p in projects), _totalCost(r[2] for r in codeRows),
			sum(p[1] == 'Long-range' for p in projects), _totalCost(r[3] for r in codeRows), longGrowth * 100]],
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
	outData['violationMap'] = violationMap(modelDir, omdName, {k: (baseYear + y, v) for k, (y, v) in first.items()}) if first else ''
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
	''' Run the example, check the projects its new loads and 2%/yr growth call for, then run it again with the new loads cleared. '''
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
	assert set(out['fileNames']) == {'allInputData.json', 'allOutputData.json', 'circuit.dss', 'input_newLoads.csv', 'iowa240.clean.dss.omd', 'output_projects.csv', 'output_violations.csv', 'output_construction.csv'}, out['fileNames']
	# The file chooser's Clear blanks the file's name and deletes the stored copy; the model then runs with no new loads.
	inputsFile = Path(modelLoc, 'allInputData.json')
	inputsFile.write_text(json.dumps(json.loads(inputsFile.read_text()) | {'newLoadsUIDisplay': ''}, indent=4))
	os.remove(Path(modelLoc, 'input_newLoads.csv'))
	__neoMetaModel__.runForeground(modelLoc)
	with open(Path(modelLoc, 'allOutputData.json')) as f:
		out = json.load(f)
	assert out['projectValues'] == [] and 'No check fails through 2046.' in out['notes'], 'Growth alone breaks nothing on iowa240 by 2046.'

if __name__ == '__main__':
	_tests()
