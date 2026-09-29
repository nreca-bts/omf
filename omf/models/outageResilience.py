"""
Outage resilience planning: price candidate capital investments against a feeder's outages (guess and check).

The question this model answers: given a feeder, which capital investments (hardening, undergrounding, vegetation work,
reclosers and fuses, switches and their automation, tie lines, backup generation, storage and solar) keep customers,
especially critical loads, energized through outages, and at what cost? The user states what fails (an outage history,
declared scenarios, or failure rates) and what could change where (candidate fixes with unit costs). For every candidate the
model works out which customers each outage would still interrupt and for how long, prices those interruptions, weights them
by how often the outages happen, and compares the avoided outage cost with the candidate's annualized cost. Pipeline (see
docs/Models-~-outageResilience.md):

	Feeder + Customers + EventSet + candidate Portfolios -> Evaluator(ExtentEngine, CostModel) -> Results -> ranked report
	                                                      ^                                    |
	                                                      +------------ Optimizer -------------+

Swappable parts, each a small class family below:
	EventSource    where outage events come from: HistoryRecord, DeclaredScenario, RateModel
	Mitigation     what a candidate changes: LineWork, ProtectiveDevice, Automation, TieSwitch, BackupDER
	ExtentEngine   who loses power and for how long: ZoneExtent, DownstreamExtent, PowerFlowExtent, RecordExtent
	CostModel      what an interruption costs: DamageFunction, LostLoadValue, UtilityCost, CriticalLoadValue
	Optimizer      which portfolios to evaluate: ManualChoice, GreedySearch, REoptMultiOutage, MILPSearch (export only)

Usage:
	python -m omf.models.outageResilience                                          # run _tests(): unit tests, the three user stories, parity with the older models, full model runs
	python -c "from omf.models import outageResilience as m; m._writeTestData()"   # regenerate the bundled test data
Defaults: _tests() takes no arguments and runs the REopt sizing test only where omf's REopt sysimage is already installed.
_writeTestData() uses seed 7 and writes static/testFiles/outageResilience/{outage_history.csv, customers.csv}.
"""

import bisect, collections, copy, datetime, html, io, itertools, json, math, os, random, re, shutil, tempfile
from pathlib import Path
import networkx as nx
import numpy as np
import pandas as pd
from jinja2 import Template
from scipy import stats as scipyStats
import omf
from omf import geo
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers import opendss
from omf.solvers.opendss import dssConvert

# Model metadata. The page template is rebuilt further down (see _buildTemplate): its input form is generated from INPUTS.
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = 'Price candidate hardening, undergrounding, vegetation, protection, switching, tie-line and backup-power investments against a feeder\'s outages.'
hidden = False


# ----------------------------------------------------------------------------------------------------------------------
# Input registry: every model input, with its type, default, bounds and help text, in one place.
# ----------------------------------------------------------------------------------------------------------------------

# Names of the bundled default inputs (static/testFiles/outageResilience/, and the public feeder).
DEFAULT_FEEDER = 'iowa240.clean.dss'
DEFAULT_HISTORY = 'outage_history.csv'
DEFAULT_CUSTOMERS = 'customers.csv'
DEFAULT_LOAD_DATA = 'load_data.csv'

# How much each kind of line work cuts the failure rate of the spans it covers, by outage cause (0 = no effect, 1 = those
# failures no longer happen). These are editable assumptions, not measurements; the model form carries a copy the user can
# change, and a candidate row can override its own value with params effectiveness=<x>.
DEFAULT_EFFECTIVENESS_CSV = (
	'mitigation,vegetation,wildlife,weather,flood,equipment,vehicle,scheduled,unknown\n'
	'underground,1.0,1.0,1.0,0.0,0.0,0.9,0.0,0.5\n'
	'vegetation,0.8,0.0,0.3,0.0,0.0,0.0,0.0,0.1\n'
	'harden,0.5,0.8,0.5,0.0,0.3,0.2,0.0,0.3\n')

# Unit costs used when a candidate row leaves its cost cells blank, and for the candidates the model suggests. They sit
# inside the ranges of the restructure deck (vegetation $3-5/ft, undergrounding $350-990/ft for primary lines, recloser
# $5,000-30,000) and are placeholders for the utility's own numbers. Line work is per foot, devices and ties' switches are
# fixed costs, generation and solar per kW, storage per kWh.
DEFAULT_COSTS_CSV = (
	'mitigation,unit_cost,fixed_cost,life_years\n'
	'vegetation,5,0,4\n'
	'underground,350,0,40\n'
	'harden,40,0,30\n'
	'recloser,0,30000,20\n'
	'fuse,0,3000,20\n'
	'sectionalizer,0,15000,20\n'
	'switch,0,8000,20\n'
	'automation,15000,0,15\n'
	'tie,100,40000,30\n'
	'generator,1000,30000,20\n'
	'battery,500,0,12\n'
	'solar,1600,0,25\n'
	'wind,2500,0,20\n'
	'reopt,0,30000,20\n')

# Illustrative protection for iowa240, which has no protective devices of its own: a reclosing breaker at each feeder head
# and fuses on some laterals. The circuit's own switches (cb_202, cb_203, cb_302, ...) are found automatically.
DEFAULT_DEVICES = (
	'device,element\n'
	'breaker,cb_101\n'
	'breaker,cb_201\n'
	'breaker,cb_301\n'
	'fuse,l_1008_1009\n'
	'fuse,l_2044_2053\n'
	'fuse,l_3082_3092\n'
	'fuse,l_3107_3140\n'
	'fuse,l_3118_3132\n')

DEFAULT_DECLARED = (
	'element,cause,duration_hours,events_per_year\n'
	'l_3005_3008,wind storm,24,0.05\n')

# No failure rates by default: the bundled history drives the default run. The commented rows show the format.
DEFAULT_RATES = (
	'component_type,cause,failures_per_year,per,repair_hours,repair_hours_sd,temporary_share\n'
	'#overhead_line,weather,0.10,mile,4,2,0.5\n'
	'#underground_line,equipment,0.05,mile,8,4,0\n'
	'#transformer,equipment,0.005,unit,6,3,0\n')

# Illustrative candidates for the design deck's user stories. Blank cost cells take the Default Unit Costs table's values.
DEFAULT_CANDIDATES = (
	'candidate,mitigation,element,params,unit_cost,fixed_cost,life_years\n'
	'Trim feeder 3 branch,vegetation,l_3030_3035 l_3035_3036 l_3036_3037 l_3037_3038 l_3038_3039,,5,0,4\n'
	'Underground l_2026_2027,underground,l_2026_2027,,350,0,40\n'
	'Recloser on l_3030_3040,recloser,l_3030_3040,,0,30000,20\n'
	'Automate feeder switches,automation,cb_202 cb_203 cb_302,switch_minutes=2,15000,0,15\n'
	'Feeder 2 to 3 tie,tie,bus2026 bus3001,switch_minutes=5,100,40000,30\n'
	'Civic lateral microgrid,generator,l_3118_3132,kw=60 fuel_gal=400,1000,30000,20\n'
	'Civic lateral microgrid,battery,l_3118_3132,kw=30 kwh=60,500,0,12\n'
	'#Civic lateral microgrid sized by REopt,reopt,l_3118_3132,serves=critical fuel_gal=400,0,30000,20\n')

SECTIONS = ['Circuit and Protection', 'Outages', 'Customers', 'Candidate Investments', 'Outage Costs and Economics', 'Backup Power', 'Targets and Report']

def _input(key, kind, default, section, label, tip, lo=None, hi=None, optional=False, choices=None, rows=4):
	''' One registry entry. kind is number, choice, text, table (CSV typed into a text box), file (an uploaded CSV), feeder
	(the circuit editor button), picker (the critical load picker) or hidden. lo and hi bound a number (both inclusive);
	optional means the box may be left blank; choices is [(value, label), ...]; rows is a table's height. '''
	return {'key': key, 'kind': kind, 'default': default, 'section': section, 'label': label, 'tip': tip, 'lo': lo, 'hi': hi,
		'optional': optional, 'choices': choices or [], 'rows': rows}

YES_NO = [('yes', 'Yes'), ('no', 'No')]

INPUTS = [
	# Circuit and protection.
	_input('feederName1', 'feeder', DEFAULT_FEEDER, SECTIONS[0], 'Circuit',
		'Open the circuit editor. OpenDSS circuits get every feature; GridLAB-D circuits are read for their topology, protective devices and loads, without power-flow checks. Outage history, scenarios and candidates refer to the circuit\'s element, bus and load names.'),
	_input('extentMethod', 'choice', 'zones', SECTIONS[0], 'Outage Extent',
		'Who loses power in an outage. Protection zones: the nearest protective device above the fault trips its whole zone, then switching shrinks the outage to the faulted section. Downstream only: just the loads below the failed element (the MicrogridUP and newResDist assumption).',
		choices=[('zones', 'Protection zones'), ('downstream', 'Downstream only')]),
	_input('manualSwitchingMinutes', 'number', '60', SECTIONS[0], 'Manual Switching Time (min)',
		'Minutes for a crew to open a switch that isolates the faulted section, or to close an existing tie, so loads outside the faulted section come back before the repair. Leave blank for no manual switching.', lo=0, hi=1440, optional=True),
	_input('powerFlowCheck', 'choice', 'yes', SECTIONS[0], 'Check Restorations with Power Flow',
		'Yes: confirm every tie restoration with an OpenDSS power flow. A tie restores a branch only when every one of its loads is energized at or above the minimum voltage and no line or transformer on the way is loaded past the limit. No: trust the topology.', choices=YES_NO),
	_input('minRestoredPu', 'number', '0.9', SECTIONS[0], 'Minimum Restored Voltage (pu)',
		'Lowest per-unit voltage a restored load may see in the power-flow check.', lo=0.5, hi=1.0),
	_input('maxLoadingPct', 'number', '100', SECTIONS[0], 'Maximum Loading (% of normal amps)',
		'Highest loading a line or transformer may carry after a restoration, in percent of its normal rating. Elements already above it before the outage are not counted.', lo=50, hi=300),
	_input('serviceTransformerKv', 'number', '1.0', SECTIONS[0], 'Service Transformer Voltage (kV)',
		'Transformers with a winding below this voltage are service transformers and are assumed to have a fuse cutout on their primary. 0 turns the assumption off.', lo=0, hi=35),
	_input('undergroundKeywords', 'text', 'ug,underground,cable', SECTIONS[0], 'Underground Line Keywords',
		'Comma-separated words that mark a line as underground when they appear in its line code or name. GridLAB-D underground lines and components the outage history calls underground_line are always underground.'),
	_input('protectiveDevices', 'table', DEFAULT_DEVICES, SECTIONS[0], 'Protective Devices',
		'One row per device: device (breaker, recloser, fuse, sectionalizer, switch, or none to remove one) and element (the line or transformer it sits at the upstream end of). Switches in the circuit, its Fuse, Recloser and Relay objects, and fuse cutouts on every service transformer are found automatically; rows here add to or override them.', rows=10),
	# Outages.
	_input('outageHistory', 'file', DEFAULT_HISTORY, SECTIONS[1], 'Outage History',
		'A .csv of past outages, one row per outage: component_name (one or more elements or loads that failed together), time_of_outage_start, time_of_outage_end, cause_of_outage, and optionally meters_affected (load names, or a count of customers), protective_device (the device that operated), component_type, component_age, last_vegetation_trim, category and events_per_year. MicrogridUP and outageCost files also work. Upload a file with only a header row for none.'),
	_input('recordYears', 'number', '3', SECTIONS[1], 'Years of Record',
		'How many years the outage history covers; each recorded outage counts as 1/years events a year. Leave blank to take it from the first and last outage dates.', lo=0.1, hi=100, optional=True),
	_input('useRecordedMeters', 'choice', 'no', SECTIONS[1], 'Use Recorded Meters',
		'Yes: for outages that list meters_affected, the baseline is the record itself (every recorded customer out for the recorded duration), and each candidate shortens a recorded load\'s outage by the minutes the extent model says it saves that load. No: the extent model decides who was out.', choices=YES_NO[::-1]),
	_input('momentaryMinutes', 'number', '5', SECTIONS[1], 'Momentary Threshold (min)',
		'Interruptions this long or shorter are momentary (MAIFI); longer ones are sustained (SAIFI, SAIDI). IEEE 1366 uses 5 minutes.', lo=0, hi=60),
	_input('failureRates', 'table', DEFAULT_RATES, SECTIONS[1], 'Failure Rates',
		'Outages that are not in the history, as rates: component_type (overhead_line, underground_line, transformer, switch), cause, failures_per_year, per (mile or unit), repair_hours (mean), repair_hours_sd (spread; 0 for one fixed duration) and temporary_share (fraction of faults that clear by reclosing). Every matching element gets its share. Rows starting with # are ignored.', rows=5),
	_input('declaredScenarios', 'table', DEFAULT_DECLARED, SECTIONS[1], 'Declared Scenarios',
		'Risks that are not in the history, one row each: element, cause, duration_hours, events_per_year. Elements separated by spaces are separate events; elements joined with + fail together in one event; below:<element> names every line below an element and bbox:lon1,lat1,lon2,lat2 every line in an area. events_per_year may be nri:<hazard> (FEMA National Risk Index frequency for the circuit\'s census tract), optionally times a share, e.g. nri:SWND*0.05.', rows=4),
	_input('censusTract', 'text', '', SECTIONS[1], 'Census Tract (for nri: rates)',
		'11-digit census tract FIPS code used for nri: rates. Leave blank to look it up from the circuit\'s coordinates (needs an internet connection).'),
	# Customers.
	_input('customers', 'file', DEFAULT_CUSTOMERS, SECTIONS[2], 'Customer File',
		'A .csv with load_name, customers (count behind the load), customer_class (residential, or a business type: manufacturing, construction, finance, public, retail, utilities, mining, services, agriculture) and optionally critical (yes/no, or a weight). The restoration model\'s customer file also works. Loads not in the file are residential.'),
	_input('avgCustomerKw', 'number', '1.0', SECTIONS[2], 'Average kW per Residential Customer',
		'For loads without a customer count: customers = the load\'s average kW / this value, at least 1.', lo=0.01, hi=1000),
	_input('loadData', 'file', DEFAULT_LOAD_DATA, SECTIONS[2], 'Load Data (optional)',
		'A .csv of hourly kW for a year: 8760 rows, one column per load named after the load (the MicrogridUP format; a column of hour numbers is ignored). Listed loads use it instead of the circuit\'s load shapes. Upload an empty file for none.'),
	_input('criticalLoads', 'picker', 'load_3132,load_3134,load_3135,load_3137', SECTIONS[2], 'Critical Loads',
		'Loads whose outages are tracked separately (critical customer-hours). Comma-separated names, each optionally followed by a colon and a weight, e.g. hospital:10,school:2. Tick loads in the list or type the names.'),
	_input('loadNames', 'hidden', '', SECTIONS[2], 'Load names', 'The circuit\'s load names as of the last run, for the critical load list.'),
	# Candidates.
	_input('candidates', 'table', DEFAULT_CANDIDATES, SECTIONS[3], 'Candidates',
		'One row per mitigation: candidate (rows with the same name are evaluated together), mitigation (underground, vegetation, harden, recloser, fuse, sectionalizer, switch, automation, tie, generator, battery, solar, wind, reopt), element (space-separated names; below:<element> and bbox: work for line work), params (key=value pairs), unit_cost, fixed_cost, life_years. Blank costs take the Default Unit Costs. Rows starting with # are ignored. See the Help page for what each mitigation does and how it is priced.', rows=10),
	_input('defaultCosts', 'table', DEFAULT_COSTS_CSV, SECTIONS[3], 'Default Unit Costs',
		'Costs and service lives used when a candidate row leaves them blank, and for suggested candidates: line work and ties per foot, generation and solar per kW, storage per kWh, devices as a fixed cost each.', rows=8),
	_input('effectiveness', 'table', DEFAULT_EFFECTIVENESS_CSV, SECTIONS[3], 'Line Work Effectiveness',
		'Fraction of failures prevented on the spans a mitigation covers, by outage cause (0 = no effect, 1 = those failures stop). Causes in the history are folded into these categories by keyword.', rows=4),
	_input('suggestCandidates', 'choice', 'list', SECTIONS[3], 'Suggest Candidates',
		'The model proposes candidates from the outages and the eligibility rules (which mitigation suits which component and cause). List: show them as rows to copy. Evaluate: also evaluate them. None: skip.',
		choices=[('list', 'List'), ('evaluate', 'Evaluate'), ('none', 'None')]),
	_input('searchMode', 'choice', 'greedy', SECTIONS[3], 'Search',
		'None: evaluate each candidate as written. Greedy: also build one portfolio by repeatedly adding the candidate with the best benefit/cost ratio while that ratio is at least 1.', choices=[('none', 'None'), ('greedy', 'Greedy')]),
	_input('budget', 'number', '', SECTIONS[3], 'Budget ($)', 'Capital limit for the greedy search. Leave blank for no limit.', lo=0, hi=1e12, optional=True),
	_input('exportLpnorm', 'choice', 'no', SECTIONS[3], 'Export for MILP Solvers',
		'Yes: also write lpnorm_export.json, the circuit, scenarios and candidates in the LPNORM format that RDT and PowerModelsDistributionRDT read. The model does not run those solvers.', choices=YES_NO[::-1]),
	# Costs and economics.
	_input('costModel', 'choice', 'damage', SECTIONS[4], 'Customer Cost Model',
		'Damage function: interruption cost per customer by class, size, season and duration (Lawton et al. survey curves). Value of lost load: a flat $/kWh on the energy not served.',
		choices=[('damage', 'Damage function'), ('voll', 'Value of lost load')]),
	_input('valueOfLostLoad', 'number', '10', SECTIONS[4], 'Value of Lost Load ($/kWh)', 'Used by the value-of-lost-load cost model and by REopt sizing.', lo=0, hi=1000),
	_input('damageDollarMultiplier', 'number', '1.78', SECTIONS[4], 'Damage Function Dollar Multiplier',
		'Scales the damage function from the survey\'s 2003 dollars to today\'s. 1.78 is the consumer price index ratio for October 2025.', lo=0.1, hi=10),
	_input('largeCustomerKw', 'number', '10', SECTIONS[4], 'Large Customer Threshold (kW)',
		'Business customers with an average demand above this use the survey\'s large-customer season and business-type ratios; the others use the small-customer ones.', lo=0.1, hi=100000),
	_input('summerMonths', 'text', '5,6,7,8,9', SECTIONS[4], 'Summer Months',
		'Month numbers the damage function treats as summer; the other months are winter.'),
	_input('criticalHourValue', 'number', '0', SECTIONS[4], 'Value of a Critical Customer-Hour ($)',
		'Extra outage cost per weighted customer-hour without power at a critical load, so that critical loads count in the ranking. 0 leaves them out of the dollars.', lo=0, hi=1e6),
	_input('utilityMarginPerKwh', 'number', '0.03', SECTIONS[4], 'Utility Margin ($/kWh)', 'Revenue the utility loses on each kWh not served.', lo=0, hi=10),
	_input('crewCostPerHour', 'number', '200', SECTIONS[4], 'Crew Cost ($/hour)', 'Restoration crew cost per hour of each sustained outage.', lo=0, hi=1e5),
	_input('partsCostPerEvent', 'number', '0', SECTIONS[4], 'Parts Cost per Outage ($)', 'Materials per sustained outage.', lo=0, hi=1e7),
	_input('discountRate', 'number', '0.07', SECTIONS[4], 'Discount Rate',
		'Annual rate for annualizing capital over each mitigation\'s life and for net present value, e.g. 0.07.', lo=0, hi=0.5),
	_input('analysisYears', 'number', '20', SECTIONS[4], 'Analysis Period (years)', 'Years of net benefit counted in the net present value.', lo=1, hi=100),
	# Backup power.
	_input('generatorGalPerKwh', 'number', '0.0763', SECTIONS[5], 'Generator Fuel Use (gal/kWh)',
		'Fuel a backup generator burns per kWh. 0.0763 is REopt\'s diesel default (32.2% efficiency, 40.7 kWh per gallon). A candidate row can override it with params gal_per_kwh=<x>.', lo=0.01, hi=1),
	_input('batteryEfficiency', 'number', '0.9', SECTIONS[5], 'Battery Round-Trip Efficiency',
		'Fraction of the energy put into a battery that comes back out. A candidate row can override it with params efficiency=<x>.', lo=0.1, hi=1),
	_input('generatorFailToStart', 'number', '0.0094', SECTIONS[5], 'Generator Failure to Start (probability)',
		'Chance that a backup generator does not start when the outage begins. 0.0094 is REopt\'s default. A candidate row can override it with params fail_to_start=<x>.', lo=0, hi=1),
	_input('generatorMttfHours', 'number', '1100', SECTIONS[5], 'Generator Mean Time to Failure (hours)',
		'Average running hours before a backup generator fails. 1100 is REopt\'s default. Leave blank for a generator that never fails while running.', lo=1, hi=1e6, optional=True),
	_input('existingFuelHours', 'number', '24', SECTIONS[5], 'Fuel on Hand at Existing Generators (hours)',
		'Generators already in the circuit are assumed to hold fuel for this many hours at full output when a candidate island uses them.', lo=0, hi=8760),
	# Targets and report.
	_input('targetCriticalServedPct', 'number', '', SECTIONS[6], 'Target: Critical Load Served per Outage (%)',
		'A portfolio meets this target when, in every outage, at least this share of the critical load\'s energy is served. Leave blank for no target.', lo=0, hi=100, optional=True),
	_input('targetLoadServedPct', 'number', '', SECTIONS[6], 'Target: Load Served per Outage (%)',
		'As above for all load. Leave blank for no target.', lo=0, hi=100, optional=True),
	_input('targetSaidi', 'number', '', SECTIONS[6], 'Target: SAIDI (min/year)', 'A portfolio meets this target when its SAIDI is at or below it. Leave blank for no target.', lo=0, hi=1e6, optional=True),
	_input('targetSaifi', 'number', '', SECTIONS[6], 'Target: SAIFI (interruptions/year)', 'A portfolio meets this target when its SAIFI is at or below it. Leave blank for no target.', lo=0, hi=1e4, optional=True),
	_input('rankBy', 'choice', 'benefit_cost_ratio', SECTIONS[6], 'Rank Portfolios By',
		'Order of the portfolio table and charts, best first.', choices=[('benefit_cost_ratio', 'Benefit/cost ratio'), ('net_benefit', 'Net benefit'), ('avoided_cost', 'Outage cost avoided')]),
	_input('mapEventLimit', 'number', '30', SECTIONS[6], 'Outages on the Map',
		'The map gets one color column per outage and portfolio for this many outages, the ones with the most customer-minutes. 0 leaves them off.', lo=0, hi=500),
]
INPUT_BY_KEY = {entry['key']: entry for entry in INPUTS}

def defaultInputs():
	''' The registry's defaults as the dict omf stores in allInputData.json. A file input named x is stored as xFileName
	(the name the upload is saved under in the model directory) and xDisplay (the name shown on the page). '''
	defaults = {'modelType': modelName}
	for entry in INPUTS:
		if entry['kind'] == 'file':
			defaults[entry['key'] + 'FileName'] = entry['default']
			defaults[entry['key'] + 'Display'] = entry['default']
		else:
			defaults[entry['key']] = entry['default']
	return defaults

def readInputs(inputDict):
	''' Turn the strings omf posts into typed values: numbers become floats (None when an optional box is blank), choices
	are checked against their list, everything else stays text. A number outside its bounds, or text where a number
	belongs, raises an exception that names the input and its bounds. Inputs missing from the dict take their defaults. '''
	values = {}
	for entry in INPUTS:
		key, kind = entry['key'], entry['kind']
		if kind == 'file':
			values[key + 'FileName'] = str(inputDict.get(key + 'FileName', entry['default']) or entry['default'])
			continue
		raw = inputDict.get(key, entry['default'])
		raw = '' if raw is None else str(raw)
		if kind == 'number':
			if not raw.strip():
				if not entry['optional']:
					raise Exception(f'"{entry["label"]}" needs a number between {entry["lo"]:g} and {entry["hi"]:g}.')
				values[key] = None
				continue
			number = _float(raw)
			if number is None or not (entry['lo'] <= number <= entry['hi']):
				raise Exception(f'"{entry["label"]}" must be a number between {entry["lo"]:g} and {entry["hi"]:g}; got "{raw}".')
			values[key] = number
		elif kind == 'choice':
			allowed = [value for value, _ in entry['choices']]
			if raw.strip().lower() not in allowed:
				raise Exception(f'"{entry["label"]}" must be one of {", ".join(allowed)}; got "{raw}".')
			values[key] = raw.strip().lower()
		else:
			values[key] = raw
	return values

def _formHtml():
	''' The input form's fields as HTML, generated from INPUTS so that labels, help text, defaults and bounds live in one
	place. Values are Jinja expressions that omf fills from allInputData.json when it renders the page. '''
	def attr(text):
		return html.escape(str(text), quote=True)
	parts = []
	for section in SECTIONS:
		parts.append(f'<div class="wideInput"><p class="inputSectionHeader">{attr(section)}</p></div>\n<hr>')
		for entry in [e for e in INPUTS if e['section'] == section]:
			key, kind = entry['key'], entry['kind']
			label = f'<label class="tooltip">{attr(entry["label"])}<span class="classic">{attr(entry["tip"])}</span></label>'
			value = '{{ allInputDataDict.' + key + ' | e }}'
			if kind == 'hidden':
				parts.append(f'<input type="hidden" id="{key}" name="{key}" value="{value}">')
			elif kind == 'feeder':
				parts.append(f'<div class="shortInput">{label}<button id="feederButton" type="button" onclick="javascript:editFeeder(allInputData.modelName,1);" style="display:block;width:125px;">Open Editor</button>'
					f'<input type="hidden" id="{key}" name="{key}" value="{value}"></div>')
			elif kind == 'number':
				# Blank is allowed only for optional numbers; bounds are checked in the browser (orValidate) and again in readInputs.
				pattern = r'^(\d*\.?\d+([eE][-+]?\d+)?)?$' if entry['optional'] else r'^\d*\.?\d+([eE][-+]?\d+)?$'
				parts.append(f'<div class="shortInput">{label}<input type="text" id="{key}" name="{key}" value="{value}" pattern="{pattern}" data-min="{entry["lo"]:g}" data-max="{entry["hi"]:g}"></div>')
			elif kind == 'choice':
				options = ''.join(f'<option value="{attr(v)}" {{% if allInputDataDict.{key} == \'{v}\' %}}selected{{% endif %}}>{attr(text)}</option>' for v, text in entry['choices'])
				parts.append(f'<div class="shortInput">{label}<select id="{key}" name="{key}">{options}</select></div>')
			elif kind == 'text':
				parts.append(f'<div class="shortInput">{label}<input type="text" id="{key}" name="{key}" value="{value}"></div>')
			elif kind == 'table':
				parts.append(f'<div class="wideInput">{label}<textarea id="{key}" name="{key}" rows="{entry["rows"]}">{value}</textarea></div>')
			elif kind == 'file':
				parts.append(f'<div class="shortInput">{label}<div>{{{{ file_upload(\'{key}File\', \'{key}Display\', \'{key}FileName\') }}}}</div></div>')
			elif kind == 'picker':
				parts.append(f'<div class="wideInput">{label}<input type="text" id="{key}" name="{key}" value="{value}" style="width:960px" '
					r'pattern="^(|[\w\d_\.-]+(:\d*\.?\d+)?(\s*,\s*[\w\d_\.-]+(:\d*\.?\d+)?)*)$" onchange="orPickerFromText()">'
					'<div id="criticalPicker" class="orPicker"></div></div>')
	return '\n'.join(parts)

def _buildTemplate():
	''' The model page: outageResilience.html with its <!-- REGISTRY INPUTS --> marker replaced by the generated form. '''
	with open(Path(__neoMetaModel__._myDir, modelName + '.html')) as f:
		page = f.read()
	return Template(page.replace('<!-- REGISTRY INPUTS -->', _formHtml()))

template = _buildTemplate()


# ----------------------------------------------------------------------------------------------------------------------
# Constants: definitions, not assumptions. Assumptions a user may want to change are inputs (see INPUTS).
# ----------------------------------------------------------------------------------------------------------------------

# OpenDSS length units -> feet. A line with no units takes its linecode's units, else feet.
UNITS_TO_FEET = {'ft': 1.0, 'none': 1.0, 'm': 3.28084, 'km': 3280.84, 'kft': 1000.0, 'mi': 5280.0, 'in': 1.0 / 12.0, 'cm': 0.0328084}
FEET_PER_MILE = 5280.0
MINUTES_PER_YEAR = 525600.0

# Free-text outage causes are folded into these categories by keyword: a cause belongs to the first category one of whose
# keywords is a whole word of it (plural s/es allowed), so "winding" is not "wind" and "street" is not "tree". The categories
# are the columns of the mitigation effectiveness table. A history file's own category column wins over the keywords.
CAUSE_KEYWORDS = [
	('vegetation', ('vegetation', 'tree', 'branch', 'limb', 'vine', 'brush')),
	('wildlife', ('wildlife', 'animal', 'squirrel', 'bird', 'snake', 'raccoon', 'rodent')),
	('flood', ('flood', 'flooding', 'flooded', 'earthquake', 'landslide', 'water')),
	('weather', ('weather', 'wind', 'windy', 'ice', 'icing', 'lightning', 'hail', 'tornado', 'hurricane', 'storm', 'snow', 'heat', 'fire', 'wildfire')),
	('equipment', ('equipment', 'failure', 'failed', 'overload', 'overloaded', 'overheating', 'overheated', 'aging', 'cable', 'insulator', 'deterioration', 'corrosion')),
	('vehicle', ('vehicle', 'car', 'truck', 'accident', 'dig', 'contractor', 'excavation')),
	('scheduled', ('scheduled', 'planned', 'maintenance')),
]
CATEGORIES = ['vegetation', 'wildlife', 'weather', 'flood', 'equipment', 'vehicle', 'scheduled', 'unknown']

# Protective devices clear faults; every device, plus every switch, can be opened to sectionalize the feeder.
# Breakers (with relays) and reclosers reclose, so they turn temporary faults below them into momentary interruptions.
# 'none' in the device table removes a device found in the circuit.
PROTECTIVE_DEVICES = ('breaker', 'recloser', 'fuse', 'sectionalizer')
RECLOSING_DEVICES = ('breaker', 'recloser')
DEVICE_TYPES = PROTECTIVE_DEVICES + ('switch', 'none')

# Mitigation kinds. Names the older models and the restructure deck use are accepted as aliases.
LINE_WORK = ('underground', 'vegetation', 'harden')
BACKUP_KINDS = ('generator', 'battery', 'solar', 'wind', 'reopt')
MITIGATION_ALIASES = {'undergrounding': 'underground', 'vegetation_clearance': 'vegetation', 'vegetation_management': 'vegetation', 'trim': 'vegetation',
	'hardening': 'harden', 'backup_generation': 'generator', 'storage': 'battery', 'pv': 'solar', 'microgrid': 'reopt'}
COMPONENT_TYPES = ('overhead_line', 'underground_line', 'transformer', 'switch', 'load')

# Eligibility rules, after the restructure deck's mitigation table: which component types a mitigation can be applied
# to, and which outage causes it is suggested for. Candidate rows on ineligible components are left out with a note; the
# suggestions (suggestCandidates) come from the causes.
ELIGIBILITY = {
	'underground': {'components': ('overhead_line',), 'causes': ('vegetation', 'wildlife', 'weather', 'vehicle')},
	'vegetation': {'components': ('overhead_line',), 'causes': ('vegetation', 'weather')},
	'harden': {'components': ('overhead_line', 'underground_line', 'transformer', 'switch'), 'causes': ('wildlife', 'equipment', 'vehicle')},
	'recloser': {'components': ('overhead_line', 'underground_line', 'transformer', 'switch'), 'causes': ('vegetation', 'wildlife', 'weather')},
	'fuse': {'components': ('overhead_line', 'underground_line', 'transformer', 'switch'), 'causes': ()},
	'sectionalizer': {'components': ('overhead_line', 'underground_line', 'switch'), 'causes': ()},
	'switch': {'components': ('overhead_line', 'underground_line', 'switch'), 'causes': ()},
	'automation': {'components': ('overhead_line', 'underground_line', 'switch'), 'causes': ()},
}

# Map colors. The circuit map colors a column with 20 or fewer distinct values by category, in sorted order, from a fixed
# palette (blue, red, green, olive, purple, orange), so the leading digits pin each label's color.
EXTENT_LABELS = {'ok': '1 on', 'out': '2 out', 'restored': '3 restored early', 'momentary': '4 momentary', 'saved': '5 saved', 'failed': '6 failed'}
LOAD_COLORING_FILE = 'outage_minutes_by_load.csv'
ELEMENT_COLORING_FILE = 'fault_impact_by_element.csv'
SITE_COLORING_FILE = 'candidate_sites.csv'

# FEMA National Risk Index hazards with annualized frequencies (events a year per census tract), for nri: rates.
NRI_HAZARDS = {'AVLN': 'avalanche', 'CFLD': 'coastal flooding', 'CWAV': 'cold wave', 'DRGT': 'drought', 'ERQK': 'earthquake', 'HAIL': 'hail',
	'HWAV': 'heat wave', 'HRCN': 'hurricane', 'ISTM': 'ice storm', 'LNDS': 'landslide', 'LTNG': 'lightning', 'RFLD': 'riverine flooding',
	'SWND': 'strong wind', 'TRND': 'tornado', 'TSUN': 'tsunami', 'VLCN': 'volcanic activity', 'WFIR': 'wildfire', 'WNTW': 'winter weather'}
NRI_FILE = Path(omf.omfDir, 'static', 'testFiles', 'resilientCommunity', 'census_and_NRI_database_properties_by_tractFIPS.json')

# Backup survival is simulated in 15-minute steps, from up to this many start hours when an outage has no start time.
SURVIVAL_STEPS_PER_HOUR = 4
SURVIVAL_STARTS = 24
# The survival sweep reported for each backup system looks this far ahead from every start hour.
SURVIVAL_HORIZON_HOURS = 72

# Customer interruption costs: the Lawton et al. (LBNL, 2003) curves that omf's microgridControl and restoration models carry
# in customerCost1, in 2003 $ per customer per interruption for outages of 0..25 hours, by the customer's average demand
# (kW). The damageDollarMultiplier input scales them to today's dollars. One typo fixed: the 5000 kW commercial curve read
# 16000 at 3 hours, between 120000 and 200000; it is 160000 here.
DAMAGE_CURVES = {
	'commercial': {
		5000.0: [50000, 70000, 120000, 160000, 200000, 260000, 300000, 320000, 350000, 378072, 410955, 445306, 483282, 524087, 568559, 616684, 668947, 725604, 787078, 853750, 926075, 1004524, 1089620, 1181923, 1282046, 1390650],
		2500.0: [20000, 35000, 58000, 75000, 95000, 117000, 133000, 142000, 145000, 151437, 156398, 162431, 168224, 174468, 180817, 187462, 194317, 201440, 208815, 216464, 224391, 232609, 241127, 249957, 259110, 268598],
		500.0: [10000, 18000, 23000, 38000, 48000, 60000, 68000, 77000, 78000, 83668, 87251, 92289, 96929, 102164, 107491, 113196, 119151, 125447, 132061, 139031, 146365, 154087, 162215, 170772, 179780, 189263],
		100.0: [4000, 7000, 13000, 19000, 23000, 31000, 37000, 40000, 41000, 43174, 44858, 46922, 48916, 51080, 53295, 55629, 58053, 60588, 63230, 65989, 68867, 71871, 75005, 78276, 81689, 85251],
		20.0: [1500, 4000, 6000, 10000, 14000, 18000, 19500, 20500, 21000, 21794, 22471, 23244, 24004, 24809, 25630, 26483, 27361, 28269, 29206, 30174, 31174, 32207, 33274, 34376, 35514, 36689],
		5.0: [500, 900, 1400, 2050, 2800, 3600, 4200, 4850, 5300, 5955, 6599, 7363, 8187, 9119, 10148, 11298, 12575, 13998, 15581, 17343, 19304, 21486, 23915, 26618, 29626, 32974],
		3.0: [500, 900, 1400, 2050, 2700, 3500, 3900, 4600, 5000, 5666, 6289, 7053, 7869, 8802, 9832, 10990, 12280, 13723, 15334, 17134, 19145, 21392, 23902, 26706, 29839, 33339],
		1.0: [400, 750, 1200, 1900, 2600, 3200, 3600, 4000, 4100, 4379, 4582, 4844, 5094, 5371, 5655, 5958, 6275, 6610, 6962, 7333, 7723, 8134, 8566, 9021, 9500, 10004],
		0.25: [350, 700, 1100, 1700, 2400, 3000, 3300, 3500, 3600, 3760, 3897, 4054, 4209, 4374, 4543, 4719, 4901, 5090, 5286, 5489, 5700, 5919, 6146, 6381, 6625, 6878],
		0.0: [0] * 26,
	},
	'residential': {
		100.0: [4, 6, 7, 9, 12, 14, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33],
		8.0: [4, 6, 7, 9, 12, 14, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33],
		4.0: [3, 5, 6, 8, 9, 11, 12, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13, 13],
		2.5: [3, 4, 6, 7, 8, 10, 11, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12, 12],
		1.0: [3, 4, 5, 6, 7, 8, 9, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10],
		0.25: [2, 3, 4, 5, 5, 6, 7, 7, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8, 8],
		0.0: [0] * 26,
	},
}
# Season and business-type tables from the same survey; only their ratios to the all-season / all-business average are used.
# 'large' applies to business customers above the largeCustomerKw input, 'small' to the rest.
DAMAGE_SEASONS = {
	'large': {'winter': [10000, 19000, 27000, 41000, 59000, 72000, 83000, 91000, 93000], 'summer': [11000, 20000, 31000, 43000, 60000, 73000, 84000, 92000, 94500]},
	'small': {'winter': [600, 1100, 2000, 3000, 4150, 5400, 6500, 7300, 7800], 'summer': [550, 900, 1350, 2000, 2800, 3450, 4000, 4550, 4800]},
	'residential': {'winter': [3, 4, 5, 6, 8, 9, 10, 11, 11], 'summer': [4, 5, 7, 8, 10, 11, 12, 13, 14]},
}
DAMAGE_BUSINESSES = {
	'large': {
		'manufacturing': [25000, 35000, 54000, 77000, 106000, 127000, 147000, 161000, 165000],
		'construction': [27000, 49000, 73000, 102000, 135000, 167000, 190000, 215000, 225000],
		'finance': [24000, 32000, 49000, 70000, 90000, 115000, 130000, 144000, 148000],
		'public': [7000, 17000, 26000, 40000, 50000, 65000, 75000, 77000, 80000],
		'retail': [6000, 14000, 23000, 35000, 40000, 47000, 52000, 55000, 57000],
		'utilities': [10000, 20000, 30000, 45000, 65000, 76000, 85000, 93000, 96000],
		'mining': [6000, 15000, 24000, 38000, 47000, 54000, 65000, 70000, 72000],
		'services': [6000, 15000, 24000, 38000, 47000, 54000, 65000, 70000, 72000],
		'agriculture': [5000, 10000, 17000, 22000, 26000, 30000, 37000, 40000, 42000]},
	'small': {
		'manufacturing': [850, 1100, 1900, 2600, 3600, 4500, 5400, 6000, 6300],
		'mining': [1000, 1800, 2750, 4000, 5600, 6800, 8000, 8900, 9300],
		'construction': [1100, 1900, 3000, 4300, 5900, 7400, 8600, 9500, 10100],
		'agriculture': [500, 650, 1300, 1800, 2400, 3300, 4000, 4600, 4800],
		'finance': [850, 1100, 1900, 2600, 3600, 4500, 5400, 6000, 6300],
		'retail': [500, 650, 1300, 1800, 2300, 3000, 3500, 3900, 4100],
		'services': [500, 600, 900, 1500, 2100, 2600, 3000, 3500, 3700],
		'utilities': [850, 1100, 1900, 2600, 3600, 4500, 5400, 6000, 6300],
		'public': [400, 500, 800, 1200, 1800, 2200, 2600, 3100, 3300]},
}


# ----------------------------------------------------------------------------------------------------------------------
# Small helpers.
# ----------------------------------------------------------------------------------------------------------------------

def _vertex(busField):
	''' 'bus1003.1.2.3' -> 'bus1003'. A bus's nodes 4 and up are a separate set of terminals, so 'bus1010.4.5.6' becomes
	'bus1010#4.5.6' (iowa240's cb_102 joins bus1010.1.2.3 to bus1010.4.5.6). Bus names are case-insensitive in OpenDSS. '''
	parts = str(busField).strip().lower().split('.')
	high = [p for p in parts[1:] if p.isdigit() and int(p) > 3]
	return parts[0] + ('#' + '.'.join(high) if high else '')

def _dssList(value):
	''' '[a, b]' or '(a b)' or 'a' -> ['a', 'b'] / ['a']; a list comes back as strings. '''
	if isinstance(value, (list, tuple)):
		return [str(x).strip() for x in value]
	text = str(value).strip().strip('[]()"\'')
	return [x.strip().strip('"\'') for x in text.replace('|', ' ').replace(' ', ',').split(',') if x.strip()]

def _truthy(value):
	return str(value).strip().lower() in ('1', 'true', 'yes', 'y', 't', 'x', 'critical')

def _falsy(value):
	return str(value).strip().lower() in ('0', 'false', 'no', 'n', 'f', 'off')

def _float(value, default=None):
	''' float(value), or default when it is blank, not a number, or NaN. '''
	try:
		number = float(value)
	except (TypeError, ValueError):
		return default
	return default if math.isnan(number) else number

def _words(text):
	''' Lower-cased words of a text: 'Tree-branch contact (wind)' -> ['tree', 'branch', 'contact', 'wind']. '''
	return re.findall(r'[a-z]+', str(text).lower())

def _causeCategory(cause, category=''):
	''' Fold a free-text outage cause into one of CATEGORIES. A category given outright (the history's category column, or
	a cause that is itself a category name) wins; otherwise the first category with a keyword among the cause's words. '''
	for given in (str(category).strip().lower(), str(cause).strip().lower()):
		if given in CATEGORIES:
			return given
	words = set(_words(cause))
	for name, keywords in CAUSE_KEYWORDS:
		if any(k in words or k + 's' in words or k + 'es' in words for k in keywords):
			return name
	return 'unknown'

def _parseCsvText(text):
	''' A CSV typed into a textarea -> DataFrame of stripped strings with lower-cased column names.
	Blank lines and lines starting with # are ignored; an empty text gives an empty DataFrame. '''
	lines = [ln for ln in str(text or '').splitlines() if ln.strip() and not ln.strip().startswith('#')]
	if not lines:
		return pd.DataFrame()
	df = pd.read_csv(io.StringIO('\n'.join(lines)), dtype=str, keep_default_na=False, skipinitialspace=True).fillna('')
	df.columns = [str(c).strip().lower() for c in df.columns]
	return df.apply(lambda col: col.str.strip())

def _parseParams(text):
	''' 'kw=80 fuel_gal=300; serves=critical' -> {'kw': '80', 'fuel_gal': '300', 'serves': 'critical'}. '''
	params = {}
	for token in str(text or '').replace(';', ' ').split():
		if '=' in token:
			key, value = token.split('=', 1)
			params[key.strip().lower()] = value.strip()
	return params

def _parseNames(text):
	''' Names from a list cell however it was written: 'a b', 'a, b', 'a;b', '[a, b]' and "['a', 'b']" all give ['a', 'b']. '''
	cleaned = re.sub(r'[\[\]\(\)\{\}"\']', ' ', str(text or ''))
	return [name.lower() for name in re.split(r'[\s,;|]+', cleaned) if name]

def _crf(rate, years):
	''' Capital recovery factor: the level annual payment per $ of capital over `years` at discount rate `rate`.
	Closest library function: numpy_financial.pmt, which omf does not install. '''
	years = max(float(years), 1e-9)
	if abs(rate) < 1e-12:
		return 1.0 / years
	return rate * (1 + rate) ** years / ((1 + rate) ** years - 1)

def _annuity(rate, years):
	''' Present value of $1 a year for `years` years (the inverse of _crf). '''
	return 1.0 / _crf(rate, years)

def _hourOfYear(timestamp):
	return (timestamp.dayofyear - 1) * 24 + timestamp.hour

def _slug(text, limit=40):
	''' A file-name-safe version of a name: 'Feeder 2 to 3 tie' -> 'feeder_2_to_3_tie'. '''
	return re.sub(r'[^a-z0-9]+', '_', str(text).lower()).strip('_')[:limit] or 'x'

def _addNote(notes, note):
	''' Append a note once. '''
	if note not in notes:
		notes.append(note)


# ----------------------------------------------------------------------------------------------------------------------
# Feeder: the circuit as a radial tree rooted at the source.
# ----------------------------------------------------------------------------------------------------------------------

# GridLAB-D object types: things that have a from and a to (edges), and things that sit at a point (vertices).
GLD_LINES = ('overhead_line', 'underground_line', 'triplex_line')
GLD_DEVICES = {'fuse': 'fuse', 'recloser': 'recloser', 'sectionalizer': 'sectionalizer', 'switch': 'switch'}
GLD_TRANSFORMERS = ('transformer', 'regulator')
GLD_NODES = ('node', 'meter', 'triplex_node', 'triplex_meter', 'load', 'triplex_load')
GLD_POWER_KEYS = re.compile(r'^(constant_power|base_power|power)_(a|b|c|1|2|12)$')

def _gldReal(value):
	''' The real part of a GridLAB-D number: '100+20j' -> 100, '1500 VA' -> 1500, '100+30d' (polar, degrees) -> 86.6. '''
	text = str(value).strip().lower().replace(' ', '')
	polar = re.match(r'^([-+]?\d*\.?\d+(?:e[-+]?\d+)?)([-+]\d*\.?\d+(?:e[-+]?\d+)?)([dr])', text)
	if polar:
		angle = float(polar.group(2)) if polar.group(3) == 'r' else math.radians(float(polar.group(2)))
		return float(polar.group(1)) * math.cos(angle)
	real = re.match(r'^([-+]?\d*\.?\d+(?:e[-+]?\d+)?)', text)
	return float(real.group(1)) if real else 0.0

class Feeder:
	''' The circuit as a graph oriented away from the source: which loads sit below which element, the protective devices and
	switches, line lengths, bus coordinates, load shapes and existing generation. Built from the list-of-dicts DSS tree that
	omf.solvers.opendss.dssConvert produces, or from a GridLAB-D feeder's tree (the dict inside an .omd), which is read for
	its topology, devices and loads only. Vertices are buses (see _vertex); edges are lines, transformers and reactors, keyed
	by a lower-case full name ('line.l_1001_1002'). Elements that are disabled or opened are normally open; normally open
	lines between two energized buses are existing ties. '''

	def __init__(self, tree, deviceText='', warnings=None, serviceTransformerKv=1.0, undergroundKeywords='ug,underground,cable', loadData=None):
		self.tree = tree
		self.warnings = warnings if warnings is not None else []
		self.kind = 'gridlabd' if isinstance(tree, dict) else 'dss'
		self.serviceTransformerKv = serviceTransformerKv
		self.undergroundKeywords = [k for k in _parseNames(undergroundKeywords) if k]
		self.elements = {}
		self.byName = collections.defaultdict(list)
		self.loads = {}
		self.shapes = {}
		self.normallyOpen = set()
		self.coords = {}
		self.labels = {}
		self.der = []
		self.undergroundMarked = set()
		autoDevices = self._readGridlabd(tree) if self.kind == 'gridlabd' else self._readDss(tree)
		self._orient()
		# Devices: fuse cutouts on service transformers, switches in the circuit, the circuit's own protective devices, then
		# the user's list, which wins.
		self.devices = {}
		for full, el in self.elements.items():
			if el['type'] == 'transformer' and el['kvs'] and 0 < min(el['kvs']) < self.serviceTransformerKv:
				self.devices[full] = 'fuse'
			elif el['switch'] and el['enabled']:
				self.devices[full] = 'switch'
		for monitored, typ in autoDevices.items():
			full = self.find(monitored)
			if full:
				self.devices[full] = typ
		devices = _parseCsvText(deviceText)
		if len(devices):
			for _, row in devices.iterrows():
				typ, name = str(row.get('device', '')).lower(), row.get('element', '')
				full = self.find(name)
				if typ not in DEVICE_TYPES:
					self.warnings.append(f'Protective devices: unknown device type "{typ}" for {name}; use one of {", ".join(DEVICE_TYPES)}.')
				elif not full:
					self.warnings.append(f'Protective devices: element "{name}" is not in the circuit and was ignored.')
				elif typ == 'none':
					self.devices.pop(full, None)
				else:
					self.devices[full] = typ
		self._shapeLoads(loadData)

	# Reading the circuit.

	def _addElement(self, typ, name, vertices, ob, enabled=True, switch=False, linecode='', kvs=(), lengthFt=0.0, underground=False, label=None):
		full = f'{typ}.{name}'
		self.elements[full] = {'full': full, 'name': name, 'type': typ, 'vertices': vertices, 'ob': ob, 'enabled': enabled, 'switch': switch,
			'linecode': linecode, 'kvs': list(kvs), 'length_ft': lengthFt, 'underground': underground}
		self.byName[name].append(full)
		self.labels[full] = label if label is not None else name
		if not enabled:
			self.normallyOpen.add(full)
		return full

	def _readDss(self, tree):
		''' Lines, transformers, reactors, loads, load shapes, coordinates, generation and the source from an OpenDSS tree.
		Returns {monitored element: device type} for the circuit's Fuse, Recloser and Relay objects. '''
		# Continuation lines ("~ key=value") belong to the object before them.
		objects = []
		for ob in tree:
			if ob.get('!CMD') == '~' and objects:
				objects[-1] = {**objects[-1], **{k: v for k, v in ob.items() if k != '!CMD'}}
			else:
				objects.append(dict(ob))
		linecodeUnits, autoDevices = {}, {}
		opened = {str(ob.get('object', '')).lower() for ob in objects if ob.get('!CMD') == 'open'}
		sourceBus, circuitBus = None, 'sourcebus'
		for ob in objects:
			cmd = ob.get('!CMD')
			full = str(ob.get('object', '')).lower().strip('"')
			if cmd == 'setbusxy':
				self.coords[_vertex(ob['bus'])] = (float(ob['x']), float(ob['y']))
				continue
			if '.' not in full:
				continue
			typ, name = full.split('.', 1)
			if typ == 'vsource' and name == 'source' and 'bus1' in ob:
				sourceBus = ob['bus1']
			if cmd != 'new':
				continue
			label = str(ob.get('object', '')).strip('"').split('.', 1)[1]
			if typ == 'circuit':
				circuitBus = ob.get('bus1', circuitBus)
			elif typ == 'linecode' and 'units' in ob:
				linecodeUnits[name] = str(ob['units']).lower()
			elif typ == 'loadshape':
				self.shapes[name] = self._shapeFrom(ob)
			elif typ == 'load':
				# OpenDSS accepts unambiguous abbreviations of property names, and "bus" for a load's bus1 is common.
				self.loads[name] = {'vertex': _vertex(ob.get('bus1', ob.get('bus', ''))), 'kw': _float(ob.get('kw'), 0.0), 'ob': ob,
					'shapeName': str(ob.get('yearly', ob.get('daily', 'default'))).lower()}
				self.labels[name] = label
			elif typ in ('fuse', 'recloser', 'relay') and ob.get('monitoredobj'):
				autoDevices[str(ob['monitoredobj']).lower()] = 'breaker' if typ == 'relay' else typ
			elif typ in ('generator', 'pvsystem', 'storage'):
				self._addDer(typ, name, ob)
			elif typ in ('line', 'transformer', 'reactor'):
				if typ == 'transformer':
					vertices = [_vertex(b) for b in _dssList(ob.get('buses', ''))]
				else:
					vertices = [_vertex(ob[b]) for b in ('bus1', 'bus2') if b in ob]
				enabled = not _falsy(ob.get('enabled', 'true')) and full not in opened
				kvs = [_float(x, 0.0) for x in _dssList(ob.get('kvs', ''))] if typ == 'transformer' else []
				linecode = str(ob.get('linecode', '')).lower()
				units = str(ob.get('units', linecodeUnits.get(linecode, 'ft'))).lower()
				length = _float(ob.get('length'), 0.0) * UNITS_TO_FEET.get(units, 1.0) if typ == 'line' else 0.0
				underground = typ == 'line' and any(k in linecode or k in name for k in self.undergroundKeywords)
				self._addElement(typ, name, vertices, ob, enabled, _truthy(ob.get('switch', 'no')), linecode, kvs, length, underground, label)
		self.source = _vertex(sourceBus or circuitBus)
		connected = {v for el in self.elements.values() for v in el['vertices']}
		if self.source not in connected and self.elements:
			# No usable source bus in the tree: take the high side of the transformer with the highest voltage.
			transformers = [el for el in self.elements.values() if el['type'] == 'transformer' and el['kvs'] and len(el['vertices']) >= 2]
			if transformers:
				top = max(transformers, key=lambda el: max(el['kvs']))
				guess = top['vertices'][int(np.argmax(top['kvs']))]
				self.warnings.append(f'The circuit names no source bus that is connected to anything ("{self.source}"); the high side of transformer {top["name"]}, '
					f'"{guess}", is used as the source. Power-flow checks may not work on this circuit.')
				self.source = guess
		return autoDevices

	def _addDer(self, typ, name, ob):
		''' Generation and storage already in the circuit, by object class: a candidate island that contains it can use it. '''
		vertex = _vertex(ob.get('bus1', ob.get('bus', '')))
		if typ == 'generator':
			self.der.append({'type': 'generator', 'name': name, 'vertex': vertex, 'kw': _float(ob.get('kw'), 0.0), 'kwh': 0.0, 'shapeName': ''})
		elif typ == 'pvsystem':
			kw = _float(ob.get('pmpp'), _float(ob.get('kva'), 0.0)) * _float(ob.get('irradiance'), 1.0)
			self.der.append({'type': 'solar', 'name': name, 'vertex': vertex, 'kw': kw, 'kwh': 0.0, 'shapeName': str(ob.get('yearly', ob.get('daily', ''))).lower()})
		else:
			self.der.append({'type': 'battery', 'name': name, 'vertex': vertex, 'kw': _float(ob.get('kwrated'), 0.0), 'kwh': _float(ob.get('kwhrated'), 0.0),
				'socInit': _float(ob.get('%stored'), 100.0) / 100.0, 'socMin': _float(ob.get('%reserve'), 20.0) / 100.0, 'shapeName': ''})

	def _readGridlabd(self, tree):
		''' Topology, devices and loads from a GridLAB-D feeder: objects with from and to are edges, nodes and meters are
		vertices (an object with a parent sits at its parent's vertex), and any node-like object with power is a load.
		Lengths are feet. Returns {} (devices are read here, straight onto the elements). '''
		objects = [ob for ob in tree.values() if isinstance(ob, dict) and ob.get('object') and ob.get('name') is not None]
		parents = {str(ob['name']).lower(): str(ob['parent']).lower() for ob in objects if ob.get('parent')}
		def vertexOf(name):
			name, seen = str(name).lower(), set()
			while name in parents and name not in seen:
				seen.add(name)
				name = parents[name]
			return name
		configurations = {str(ob['name']).lower(): ob for ob in objects if str(ob['object']).endswith('_configuration')}
		autoDevices, swing, tos = {}, None, set()
		for ob in objects:
			typ, name, label = str(ob['object']).lower(), str(ob['name']).lower(), str(ob['name'])
			if typ in GLD_NODES:
				vertex = vertexOf(name)
				if ob.get('bustype', '').upper() == 'SWING':
					swing = vertex
				x, y = _float(ob.get('longitude')), _float(ob.get('latitude'))
				if x is not None and y is not None and 'parent' not in ob:
					self.coords[vertex] = (x, y)
				watts = sum(_gldReal(v) for k, v in ob.items() if GLD_POWER_KEYS.match(str(k).lower()))
				if watts > 0 or typ in ('load', 'triplex_load'):
					self.loads[name] = {'vertex': vertex, 'kw': watts / 1000.0, 'ob': ob, 'shapeName': ''}
					self.labels[name] = label
				continue
			if 'from' not in ob or 'to' not in ob:
				continue
			vertices = [vertexOf(ob['from']), vertexOf(ob['to'])]
			tos.add(vertices[1])
			states = [str(v).upper() for k, v in ob.items() if str(k).lower() in ('status', 'phase_a_state', 'phase_b_state', 'phase_c_state', 'phase_a_status', 'phase_b_status', 'phase_c_status')]
			enabled = 'OPEN' not in states
			if typ in GLD_LINES:
				self._addElement('line', name, vertices, ob, enabled, False, str(ob.get('configuration', '')).lower(), (), _float(_gldReal(ob.get('length', 0)), 0.0), typ == 'underground_line', label)
			elif typ in GLD_DEVICES:
				full = self._addElement('line', name, vertices, ob, enabled, True, '', (), 0.0, False, label)
				if GLD_DEVICES[typ] != 'switch':
					autoDevices[full] = GLD_DEVICES[typ]
			elif typ in GLD_TRANSFORMERS:
				configuration = configurations.get(str(ob.get('configuration', '')).lower(), {})
				kvs = [_gldReal(configuration[k]) / 1000.0 for k in ('primary_voltage', 'secondary_voltage') if k in configuration]
				self._addElement('transformer', name, vertices, ob, enabled, False, '', kvs, 0.0, False, label)
		self.source = swing or next((v for el in self.elements.values() for v in el['vertices'][:1] if v not in tos), 'source')
		if swing is None:
			self.warnings.append(f'The GridLAB-D circuit has no SWING node; "{self.source}" is used as the source.')
		return autoDevices

	def _shapeFrom(self, ob):
		''' A loadshape's values and step length in hours. With useactual the values are kW, otherwise multipliers of the
		load's kW. interval is hours, minterval minutes, sinterval seconds. Unreadable shapes (e.g. mult=(file=...)) are flat. '''
		try:
			mult = np.array([float(x) for x in _dssList(ob.get('mult', ob.get('pmult', '')))])
		except ValueError:
			mult = np.array([])
		if len(mult) == 0:
			self.warnings.append(f"Loadshape {ob.get('object')} has no inline multipliers; it is treated as flat.")
			return {'mult': np.ones(24), 'hours': 1.0, 'actual': False}
		if _float(ob.get('sinterval')):
			hours = _float(ob.get('sinterval')) / 3600.0
		elif _float(ob.get('minterval')):
			hours = _float(ob.get('minterval')) / 60.0
		else:
			hours = _float(ob.get('interval'), 1.0) or 1.0
		return {'mult': mult, 'hours': hours, 'actual': _truthy(ob.get('useactual', 'no'))}

	def _shapeLoads(self, loadData):
		''' Give every load its shape and average demand: the Load Data file's column when there is one, else the load's own
		yearly or daily shape, else the circuit's 'default' loadshape (OpenDSS applies it to loads without their own), else flat. '''
		self.defaultShape = self.shapes.get('default', {'mult': np.ones(24), 'hours': 1.0, 'actual': False})
		if loadData is not None:
			unknown = [c for c in loadData.columns if c not in self.loads]
			if unknown:
				self.warnings.append(f'Load data: {len(unknown)} columns are not loads in the circuit and were ignored: {", ".join(unknown[:10])}.')
		for name, load in self.loads.items():
			if loadData is not None and name in loadData.columns:
				load['shape'] = {'mult': loadData[name].to_numpy(dtype=float), 'hours': 1.0, 'actual': True}
			else:
				load['shape'] = self.shapes.get(load.get('shapeName', ''), self.defaultShape)
			mean = float(np.mean(load['shape']['mult']))
			load['avg_kw'] = mean if load['shape']['actual'] else load['kw'] * mean
			load['peak_kw'] = float(np.max(load['shape']['mult'])) * (1.0 if load['shape']['actual'] else load['kw'])

	def _orient(self):
		''' Breadth-first search from the source: parent vertex and feeding element of every vertex, each element's upstream and
		downstream vertices, and an Euler tour (tin/tout) so that "is x below y" is two comparisons. Edges that would close a
		loop are treated as normally open. Closest library functions: networkx.bfs_tree and networkx.descendants; the tour
		is kept because "loads below an element" is asked once per event and per candidate, and a sorted index answers it
		without walking the tree again. '''
		G = nx.MultiGraph()
		for full, el in self.elements.items():
			if not el['enabled'] or len(el['vertices']) < 2:
				continue
			a = el['vertices'][0]
			for b in el['vertices'][1:]:
				if a != b:
					G.add_edge(a, b, key=full)
		self.parent, self.parentElement, self.children = {self.source: None}, {self.source: None}, collections.defaultdict(list)
		queue = collections.deque([self.source])
		while queue:
			u = queue.popleft()
			if u not in G:
				continue
			for _, v, key in G.edges(u, keys=True):
				if v not in self.parent:
					self.parent[v] = u
					self.parentElement[v] = key
					self.children[u].append(v)
					queue.append(v)
		self.up, self.down = {}, collections.defaultdict(list)
		loops = []
		for a, b, key in G.edges(keys=True):
			if self.parent.get(b) == a:
				self.up[key] = a
				self.down[key].append(b)
			elif self.parent.get(a) == b:
				self.up[key] = b
				self.down[key].append(a)
			elif a in self.parent and b in self.parent:
				loops.append(key)
		for key in loops:
			self.normallyOpen.add(key)
		if loops:
			self.warnings.append(f'The circuit has closed loops through {", ".join(sorted(loops)[:10])}; they are treated as normally open ties.')
		# Euler tour, iterative.
		self.tin, self.tout, clock = {}, {}, 0
		stack = [(self.source, 0)]
		while stack:
			v, i = stack.pop()
			if i == 0:
				self.tin[v] = clock
				clock += 1
			if i < len(self.children[v]):
				stack.append((v, i + 1))
				stack.append((self.children[v][i], 0))
			else:
				self.tout[v] = clock - 1
		self.depth = {}
		for v in sorted(self.tin, key=self.tin.get):
			self.depth[v] = 0 if self.parent[v] is None else self.depth[self.parent[v]] + 1
		unreachable = sorted(name for name, load in self.loads.items() if load['vertex'] not in self.tin)
		self.unreachable = unreachable
		if unreachable:
			self.warnings.append(f'{len(unreachable)} loads are not connected to the source and are left out: {", ".join(unreachable[:10])}.')
		for name in unreachable:
			del self.loads[name]
		self.loadOrder = sorted((self.tin[load['vertex']], name) for name, load in self.loads.items())
		self._loadTins = [t for t, _ in self.loadOrder]
		self.loadsAtVertex = collections.defaultdict(list)
		for name, load in self.loads.items():
			self.loadsAtVertex[load['vertex']].append(name)

	def validate(self):
		''' Stop with a clear message when the circuit cannot be evaluated: nothing connected to the source, or no loads. '''
		if not self.elements:
			raise Exception('The circuit has no lines or transformers the model can read. It needs an OpenDSS circuit (imported from a .dss file) or a GridLAB-D feeder.')
		if not self.up:
			raise Exception(f'Nothing in the circuit is connected to its source bus "{self.source}", so no outage can be traced. Check the circuit\'s source (Vsource) bus name.')
		if not self.loads:
			raise Exception(f'No loads are connected to the source bus "{self.source}" ({len(self.unreachable)} loads are in the circuit but cut off from it). '
				'Check for open switches or disabled lines at the feeder head.')

	# Lookups.

	def label(self, key):
		''' The name of an element or load as the circuit spells it (the map and the tables use it). '''
		return self.labels.get(key, key)

	def existingTies(self):
		''' Normally open lines between two energized buses: ties that close after the manual switching time, or an
		automation candidate's time. '''
		ties = []
		for full in sorted(self.normallyOpen):
			el = self.elements[full]
			vertices = el['vertices']
			if el['type'] == 'line' and len(vertices) == 2 and vertices[0] != vertices[1] and all(v in self.tin for v in vertices):
				ties.append({'name': el['name'], 'vertices': tuple(vertices), 'minutes': None, 'automateIsolation': False,
					'lengthFt': el['length_ft'], 'linecode': el['linecode'] or None, 'candidate': None, 'element': full})
		return ties

	def find(self, name):
		''' Full element name ('line.x') for a bare or full name, or None. Lines win over transformers when both exist. '''
		name = str(name).strip().lower()
		if not name:
			return None
		if name in self.elements:
			return name
		for full in sorted(self.byName.get(name, []), key=lambda f: ('line', 'transformer', 'reactor').index(self.elements[f]['type'])):
			return full
		return None

	def resolve(self, name):
		''' ('element', full) or ('load', name) or (None, None). '''
		full = self.find(name)
		if full:
			return 'element', full
		bare = str(name).strip().lower()
		bare = bare.split('.', 1)[1] if bare.startswith('load.') else bare
		if bare in self.loads:
			return 'load', bare
		return None, None

	def loadsNamed(self, name):
		''' Loads a meter name stands for: the load of that name, else the loads at the bus or meter of that name. '''
		name = str(name).strip().lower()
		name = name.split('.', 1)[1] if name.startswith('load.') else name
		if name in self.loads:
			return [name]
		return list(self.loadsAtVertex.get(_vertex(name), []))

	def select(self, token):
		''' Elements a name or selector stands for, as full names: a plain element name, below:<element> (every line at or
		below it) or bbox:lon1,lat1,lon2,lat2 (every energized line with an end inside the box). [] when nothing matches. '''
		token = str(token).strip()
		lower = token.lower()
		if lower.startswith('below:'):
			root = self.find(lower[6:])
			if root is None or root not in self.up:
				return []
			return [root] + [full for full, el in self.elements.items() if el['type'] == 'line' and full != root and full in self.up
				and any(self.isBelow(self.up[full], v) for v in self.down[root])]
		if lower.startswith('bbox:'):
			box = [_float(x) for x in lower[5:].split(',')]
			if len(box) != 4 or None in box:
				return []
			(x1, x2), (y1, y2) = sorted((box[0], box[2])), sorted((box[1], box[3]))
			def inside(vertex):
				xy = self.coords.get(vertex.split('#')[0])
				return xy is not None and x1 <= xy[0] <= x2 and y1 <= xy[1] <= y2
			return [full for full, el in sorted(self.elements.items()) if el['type'] == 'line' and full in self.up and any(inside(v) for v in el['vertices'])]
		full = self.find(token)
		return [full] if full else []

	def vertexOf(self, name):
		''' A bus name or a load name -> its vertex (or None). '''
		vertex = _vertex(name)
		if vertex in self.tin:
			return vertex
		kind, key = self.resolve(name)
		if kind == 'load':
			return self.loads[key]['vertex']
		return None

	def componentType(self, full):
		''' overhead_line / underground_line / switch / transformer / load, for reporting, eligibility and rate models. '''
		el = self.elements.get(full)
		if el is None:
			return 'load' if full in self.loads else 'unknown'
		if el['type'] == 'line':
			if el['switch']:
				return 'switch'
			return 'underground_line' if el['underground'] or full in self.undergroundMarked else 'overhead_line'
		return el['type']

	def isBelow(self, vertex, root):
		''' True when vertex is root or in root's subtree. '''
		return vertex in self.tin and root in self.tin and self.tin[root] <= self.tin[vertex] <= self.tout[root]

	def loadsBelow(self, vertex):
		''' Loads at or below a vertex. '''
		if vertex not in self.tin:
			return []
		lo = bisect.bisect_left(self._loadTins, self.tin[vertex])
		hi = bisect.bisect_right(self._loadTins, self.tout[vertex])
		return [name for _, name in self.loadOrder[lo:hi]]

	def loadsBelowElement(self, full):
		''' Loads fed through an element: below all of its downstream vertices. A load name gives itself. '''
		if full in self.loads:
			return [full]
		return [name for v in self.down.get(full, []) for name in self.loadsBelow(v)]

	def pathUp(self, full):
		''' Elements from `full` (inclusive) up to the source. A load starts at the element feeding its vertex. '''
		if full in self.loads:
			path, v = [], self.loads[full]['vertex']
		else:
			path, v = [full], self.up.get(full)
		while v is not None and self.parentElement.get(v) is not None:
			path.append(self.parentElement[v])
			v = self.parent[v]
		return path

	def clearingElement(self, full, devices, kinds):
		''' The first element at or above `full` (walking toward the source) that carries a device of one of `kinds`,
		or None when only the source (the substation) can clear it. '''
		for element in self.pathUp(full):
			if devices.get(element) in kinds:
				return element
		return None

	def commonElement(self, loads):
		''' The island finder: the element that feeds the smallest part of the tree holding all of the given loads (their
		lowest common ancestor's feeding element), or None when that part is the whole circuit. After MicrogridUP's
		load_grouping; closest library function: networkx.lowest_common_ancestor, for one pair at a time. '''
		vertices = [self.loads[name]['vertex'] for name in loads if name in self.loads]
		if not vertices:
			return None
		top = vertices[0]
		while not all(self.isBelow(v, top) for v in vertices):
			top = self.parent[top]
		return self.parentElement.get(top)

	def lengthFeet(self, full):
		return self.elements[full]['length_ft'] if full in self.elements else 0.0

	def distanceFeet(self, vertexA, vertexB):
		''' Great-circle distance between two buses from their coordinates, or None when either has no geographic coordinates.
		The haversine formula by hand; closest library function: sklearn.metrics.pairwise.haversine_distances, which omf
		does not require. '''
		a, b = self.coords.get(vertexA.split('#')[0]), self.coords.get(vertexB.split('#')[0])
		if a is None or b is None or max(abs(a[0]), abs(b[0])) > 180 or max(abs(a[1]), abs(b[1])) > 90:
			return None
		lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
		h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
		return 2 * 20902231.0 * math.asin(math.sqrt(h))

	def shapeKw(self, shape, kw, hourOfYear):
		''' A shape's kW in a given hour of the year (daily shapes repeat every day). '''
		index = int(hourOfYear / shape['hours']) % len(shape['mult'])
		return float(shape['mult'][index]) * (1.0 if shape['actual'] else kw)

	def loadKw(self, name, hourOfYear):
		''' A load's demand (kW) in a given hour of the year, from its load shape. '''
		load = self.loads[name]
		return self.shapeKw(load['shape'], load['kw'], hourOfYear)

	def loadTable(self):
		''' One row per load: bus, nominal, average and peak kW. '''
		return pd.DataFrame([{'load': self.label(name), 'bus': load['vertex'], 'kw': load['kw'], 'avg_kw': load['avg_kw'], 'peak_kw': load['peak_kw']}
			for name, load in sorted(self.loads.items())], columns=['load', 'bus', 'kw', 'avg_kw', 'peak_kw'])

	def zones(self, devices=None, customers=None):
		''' Protection zones: one row per protective device on a line, one for the source, and one for the fuses of all
		service transformers together. For each: the lines whose faults it clears (it is the first protective device above
		them) and their length, and the loads and customers that lose power when it operates (everything below it; for the
		service transformers, the most behind any one of them). '''
		devices = self.devices if devices is None else devices
		protected = collections.defaultdict(lambda: [0, 0.0])
		for full, el in self.elements.items():
			if el['type'] == 'line' and full in self.up:
				zone = protected[self.clearingElement(full, devices, PROTECTIVE_DEVICES)]
				zone[0] += 1
				zone[1] += el['length_ft']
		def count(loads):
			return sum(customers.count(l) for l in loads) if customers is not None else len(loads)
		def row(device, element, key, loads):
			return {'device': device, 'element': element, 'lines_protected': protected[key][0], 'feet_protected': round(protected[key][1], 1),
				'loads_interrupted': len(loads), 'customers_interrupted': count(loads)}
		rows = [row('source', self.source, None, list(self.loads))]
		service = []
		for full, typ in sorted(devices.items(), key=lambda item: self.tin.get(self.up.get(item[0]), 1e9)):
			if typ not in PROTECTIVE_DEVICES or full not in self.up:
				continue
			if self.elements[full]['type'] == 'transformer' and self.elements[full]['kvs'] and 0 < min(self.elements[full]['kvs']) < self.serviceTransformerKv:
				service.append(full)
			else:
				rows.append(row(typ, self.label(full), full, self.loadsBelowElement(full)))
		if service:
			largest = max(service, key=lambda full: count(self.loadsBelowElement(full)))
			rows.append({'device': 'fuse (service transformers)', 'element': f'{len(service)} transformers', 'lines_protected': sum(protected[f][0] for f in service),
				'feet_protected': round(sum(protected[f][1] for f in service), 1), 'loads_interrupted': len(self.loadsBelowElement(largest)), 'customers_interrupted': count(self.loadsBelowElement(largest))})
		return pd.DataFrame(rows)


def readLoadData(path):
	''' The optional hourly load file (MicrogridUP's loads.csv): 8760 rows, one kW column per load. Returns a DataFrame with
	lower-cased load names as columns, or None when there is no file. Columns of hour numbers are dropped, as MicrogridUP
	does (a column that sums to 1 + 2 + ... + 8760, or to 0 + 1 + ... + 8759); duplicate names and values that are not
	numbers stop the run. The Feeder reports columns that are not loads of the circuit. '''
	if not path or not Path(path).is_file() or Path(path).stat().st_size == 0:
		return None
	df = pd.read_csv(path)
	if len(df) == 0:
		return None
	df.columns = [str(c).strip().lower() for c in df.columns]
	duplicated = sorted(set(df.columns[df.columns.duplicated()]))
	if duplicated:
		raise Exception(f'Load data {Path(path).name} has more than one column named {", ".join(duplicated)}; load names must be unique.')
	if len(df) != 8760:
		raise Exception(f'Load data {Path(path).name} has {len(df)} rows; it needs 8760 (one per hour of a year).')
	df = df.apply(pd.to_numeric, errors='coerce')
	hourSums = (8760 * 8761 / 2, 8759 * 8760 / 2)
	df = df[[c for c in df.columns if df[c].sum() not in hourSums]]
	unreadable = [c for c in df.columns if df[c].isna().any()]
	if unreadable:
		raise Exception(f'Load data {Path(path).name} has values that are not numbers in the columns {", ".join(unreadable[:10])}.')
	return df.clip(lower=0)


# ----------------------------------------------------------------------------------------------------------------------
# Customers: counts, classes and criticality per load.
# ----------------------------------------------------------------------------------------------------------------------

class Customers:
	''' Customers behind each load. From an optional CSV (load_name, customers, customer_class, critical; the restoration
	model's "Customer Name, Season, Business Type, Load Name" file works too) and the critical load list ("name" or
	"name:weight"). A file with one row per customer and no count column is counted by rows. Loads missing from the file are
	residential with max(1, round(average kW / avgCustomerKw)) customers, a simple version of resilientCommunity's
	people-served estimate; non-residential loads without a count have one customer. A critical load's weight (default 1)
	multiplies its customer-hours in the critical-load measures. '''

	def __init__(self, feeder, csvPath=None, criticalText='', avgCustomerKw=1.0, warnings=None):
		self.warnings = warnings if warnings is not None else []
		self.feeder = feeder
		self.table = {}
		rows = {}
		if csvPath and Path(csvPath).is_file() and Path(csvPath).stat().st_size > 0:
			df = pd.read_csv(csvPath, dtype=str, keep_default_na=False)
			df.columns = [str(c).strip().lower().replace(' ', '_') for c in df.columns]
			nameCol = next((c for c in ('load_name', 'load', 'name') if c in df.columns), None)
			if nameCol is None:
				self.warnings.append(f'Customer file {Path(csvPath).name} has no load_name column and was ignored.')
			else:
				classCol = next((c for c in ('customer_class', 'business_type', 'class') if c in df.columns), None)
				df[nameCol] = df[nameCol].str.strip().str.lower()
				rowsPerLoad = df[nameCol].value_counts()
				for _, row in df.iterrows():
					name = row[nameCol]
					if name not in feeder.loads:
						continue
					count = _float(row.get('customers'), None)
					if count is None and 'customers' not in df.columns and rowsPerLoad[name] > 1:
						count = float(rowsPerLoad[name])
					critical = str(row.get('critical', '')).strip()
					rows[name] = {
						'customers': count,
						'class': str(row[classCol]).strip().lower() if classCol and str(row[classCol]).strip() else 'residential',
						'weight': _float(critical, 1.0 if _truthy(critical) else 0.0),
					}
				unknown = sorted({str(n) for n in df[nameCol] if n not in feeder.loads})
				if unknown:
					self.warnings.append(f'Customer file rows for {len(unknown)} loads not in the circuit were ignored: {", ".join(unknown[:10])}.')
		weights, missing = {}, []
		for item in str(criticalText or '').replace(';', ',').split(','):
			if not item.strip():
				continue
			name, _, weight = item.strip().lower().partition(':')
			if name in feeder.loads:
				weights[name] = _float(weight, 1.0)
			else:
				missing.append(name)
		if missing:
			self.warnings.append(f'Critical loads not found in the circuit and ignored: {", ".join(missing)}.')
		for name, load in feeder.loads.items():
			row = rows.get(name, {'customers': None, 'class': 'residential', 'weight': 0.0})
			count = row['customers']
			if count is None or count <= 0:
				count = max(1, round(load['avg_kw'] / avgCustomerKw)) if row['class'] == 'residential' and avgCustomerKw > 0 else 1
			weight = max(0.0, weights.get(name, row['weight']))
			self.table[name] = {
				'customers': float(count),
				'class': row['class'],
				'critical': weight > 0,
				'weight': weight,
				'avg_kw_per_customer': load['avg_kw'] / float(count),
			}
		self.total = sum(r['customers'] for r in self.table.values())

	def count(self, name):
		return self.table[name]['customers']

	def isCritical(self, name):
		return self.table[name]['critical']

	def weight(self, name):
		return self.table[name]['weight']

	def critical(self):
		return sorted(name for name, r in self.table.items() if r['critical'])

	def frame(self):
		''' One row per load: customers, class, critical weight. '''
		return pd.DataFrame([{'load': self.feeder.label(name), **row} for name, row in sorted(self.table.items())])


# ----------------------------------------------------------------------------------------------------------------------
# Outage events and where they come from (EventSource, EventSet).
# ----------------------------------------------------------------------------------------------------------------------

class OutageEvent:
	''' One outage: the element or elements that failed together, when (None for modeled events), how long, why, and how
	many times a year an event like it happens (weight). From a record, also what the utility wrote down: the loads or the
	number of customers interrupted, the protective device that operated, the component's age (months) and the date of its
	last vegetation trim. '''

	def __init__(self, eventId, element, minutes, cause, weight, source, start=None, componentType='', recordedLoads=None, recordedCustomers=None,
			protectiveDevice=None, category='', ageMonths=None, lastTrim=None, note=''):
		self.id = str(eventId)
		self.elements = [element] if isinstance(element, str) else list(element)
		self.minutes = float(minutes)
		self.cause = str(cause)
		self.category = _causeCategory(cause, category)
		self.weight = float(weight)
		self.source = source
		self.start = start
		self.componentType = componentType
		self.recordedLoads = recordedLoads
		self.recordedCustomers = recordedCustomers
		self.protectiveDevice = protectiveDevice
		self.ageMonths = ageMonths
		self.lastTrim = lastTrim
		self.note = note

	@property
	def element(self):
		''' The first failed element (the only one, for all but simultaneous failures). '''
		return self.elements[0]

	def isMomentary(self, momentaryMinutes):
		return self.minutes <= momentaryMinutes

	def season(self, summerMonths):
		if self.start is None:
			return None
		return 'summer' if self.start.month in summerMonths else 'winter'


class EventSource:
	''' Where outage events come from. Subclasses return OutageEvents for a feeder. '''
	name = 'events'

	def events(self, feeder, warnings):
		raise NotImplementedError


class EventSet:
	''' Every outage event of a run, from all sources, each with its yearly rate. Event ids are unique. '''

	def __init__(self, events):
		self.events = list(events)
		seen = collections.Counter()
		for event in self.events:
			seen[event.id] += 1
			if seen[event.id] > 1:
				event.id = f'{event.id}#{seen[event.id]}'

	@classmethod
	def fromSources(cls, sources, feeder, warnings):
		return cls([event for source in sources for event in source.events(feeder, warnings)])

	def __iter__(self):
		return iter(self.events)

	def __len__(self):
		return len(self.events)

	def perYear(self):
		''' Expected number of outages a year. '''
		return sum(event.weight for event in self.events)

	def table(self, feeder):
		''' One row per event: what failed, why, for how long, how often. '''
		return pd.DataFrame([{
			'event': e.id, 'source': e.source, 'element': ' + '.join(feeder.label(x) for x in e.elements), 'component_type': e.componentType, 'cause': e.cause,
			'category': e.category, 'start': str(e.start) if e.start is not None else '', 'minutes': round(e.minutes, 1), 'events_per_year': round(e.weight, 4),
			'recorded_customers': e.recordedCustomers, 'recorded_loads': len(e.recordedLoads) if e.recordedLoads is not None else None,
			'protective_device': feeder.label(e.protectiveDevice) if e.protectiveDevice else '', 'component_age_months': e.ageMonths,
			'last_vegetation_trim': str(e.lastTrim.date()) if e.lastTrim is not None else ''} for e in self.events])


class HistoryRecord(EventSource):
	''' Past outages from a CSV. Accepts the design deck's columns (outage_id, component_name, component_type,
	time_of_outage_start, time_of_outage_end, cause_of_outage, meters_affected, component_age, last_vegetation_trim),
	MicrogridUP's (ComponentAff, Start, Finish, Duration_min, Meters Affected) and outageCost's GridLAB-D log (Object Name,
	Start, Finish, Cause, Meters Affected), plus three optional columns: protective_device (the device that operated),
	category (the cause category, when the keywords would get it wrong) and events_per_year (a rate for this row alone).
	Without its own rate each event represents 1 / recordYears events a year. Several components in one row failed together.
	meters_affected may list load, meter or bus names in any list format, or give a number of customers. '''
	name = 'history'
	COLUMN_ALIASES = {
		'id': ('outage_id', 'annual_event_#', 'index', 'id'),
		'component': ('component_name', 'componentaff', 'object_name', 'component', 'element'),
		'type': ('component_type', 'object_type'),
		'start': ('time_of_outage_start', 'start', 'start_time'),
		'end': ('time_of_outage_end', 'finish', 'end', 'end_time'),
		'minutes': ('duration_min', 'duration_minutes', 'minutes'),
		'cause': ('cause_of_outage', 'cause'),
		'category': ('category', 'cause_category'),
		'meters': ('meters_affected', 'consumers_affected', 'customers_affected'),
		'device': ('protective_device', 'isolating_device', 'device'),
		'weight': ('events_per_year', 'weight'),
		'age': ('component_age', 'age_months'),
		'trim': ('last_vegetation_trim', 'last_trim'),
	}

	def __init__(self, path, recordYears=None):
		self.path = path
		self.recordYears = recordYears

	def events(self, feeder, warnings):
		if not self.path or not Path(self.path).is_file() or Path(self.path).stat().st_size == 0:
			return []
		df = pd.read_csv(self.path, dtype=str, keep_default_na=False)
		if len(df) == 0:
			return []
		df.columns = [str(c).strip().lower().replace(' ', '_') for c in df.columns]
		col = {key: next((a for a in aliases if a in df.columns), None) for key, aliases in self.COLUMN_ALIASES.items()}
		if col['component'] is None or (col['start'] is None and col['minutes'] is None):
			raise Exception(f'Outage history {Path(self.path).name} needs a component column ({", ".join(self.COLUMN_ALIASES["component"])}) and start/end times or a duration column.')
		starts = pd.to_datetime(df[col['start']], errors='coerce', format='mixed') if col['start'] else pd.Series([pd.NaT] * len(df))
		ends = pd.to_datetime(df[col['end']], errors='coerce', format='mixed') if col['end'] else pd.Series([pd.NaT] * len(df))
		trims = pd.to_datetime(df[col['trim']], errors='coerce', format='mixed') if col['trim'] else pd.Series([pd.NaT] * len(df))
		minutes = (ends - starts).dt.total_seconds() / 60.0
		if col['minutes']:
			minutes = minutes.fillna(pd.to_numeric(df[col['minutes']], errors='coerce'))
		years = self.recordYears
		if not years:
			span = (ends.max() - starts.min()).days / 365.25 if starts.notna().any() and ends.notna().any() else 1.0
			years = max(1.0, math.ceil(span - 1e-9))
			warnings.append(f'Outage history covers about {span:.1f} years; each outage counts as 1/{years:g} events a year. Set "Years of Record" to change that.')
		unknownElements, badDurations, badDevices, unknownMeters, events = [], [], [], 0, []
		for i in range(len(df)):
			row = df.iloc[i]
			eventId = (row[col['id']] if col['id'] else '') or str(i + 1)
			# What failed: every name in the cell must be in the circuit.
			names = [n for n in re.split(r'[\s,;+|]+', str(row[col['component']]).strip()) if n]
			resolved = [feeder.resolve(n) for n in names]
			if not names or any(kind is None for kind, _ in resolved):
				unknownElements.append(f"{eventId} ({row[col['component']]})")
				continue
			failed = [key for _, key in resolved]
			duration = minutes.iloc[i]
			if pd.isna(duration) or duration < 0:
				badDurations.append(str(eventId))
				continue
			componentType = (str(row[col['type']]).strip().lower() if col['type'] else '')
			if componentType == 'underground_line':
				feeder.undergroundMarked.update(f for f in failed if f in feeder.elements)
			# Who was out, as recorded: names of loads, meters or buses, or a number of customers.
			recordedLoads, recordedCustomers = None, None
			if col['meters'] and str(row[col['meters']]).strip():
				cell = _parseNames(row[col['meters']])
				if len(cell) == 1 and _float(cell[0]) is not None and not feeder.loadsNamed(cell[0]):
					recordedCustomers = _float(cell[0])
				else:
					found = [feeder.loadsNamed(m) for m in cell]
					recordedLoads = sorted({load for loads in found for load in loads})
					unknownMeters += sum(1 for loads in found if not loads)
			# The device that operated must sit between the failed element and the source.
			device = None
			if col['device'] and str(row[col['device']]).strip():
				device = feeder.find(row[col['device']])
				if device is None or device not in feeder.pathUp(failed[0]):
					badDevices.append(f"{eventId} ({row[col['device']]})")
					device = None
			weight = _float(row[col['weight']]) if col['weight'] else None
			events.append(OutageEvent(eventId, failed, duration, row[col['cause']] if col['cause'] else 'unknown', weight if weight is not None else 1.0 / years, self.name,
				start=starts.iloc[i] if pd.notna(starts.iloc[i]) else None, componentType=componentType or feeder.componentType(failed[0]),
				recordedLoads=recordedLoads, recordedCustomers=recordedCustomers, protectiveDevice=device, category=row[col['category']] if col['category'] else '',
				ageMonths=_float(row[col['age']]) if col['age'] else None, lastTrim=trims.iloc[i] if pd.notna(trims.iloc[i]) else None))
		if unknownElements:
			warnings.append(f'Outage history: {len(unknownElements)} outages name components that are not in the circuit and were skipped: {", ".join(unknownElements[:10])}.')
		if badDurations:
			warnings.append(f'Outage history: outages {", ".join(badDurations[:10])} have unreadable start/end times and were skipped.')
		if badDevices:
			warnings.append(f'Outage history: the protective device of outages {", ".join(badDevices[:10])} is not in the circuit between the failed component and the source; the model picked the device instead.')
		if unknownMeters:
			warnings.append(f'Outage history: {unknownMeters} recorded meters are not loads, meters or buses of the circuit and were ignored.')
		return events


class NriRates:
	''' FEMA National Risk Index annualized hazard frequencies (events a year) for the circuit's census tract, from the file
	resilientCommunity carries. The tract is the censusTract input, else it is looked up from the circuit's coordinates with
	the FCC's census block service. '''

	def __init__(self, tract='', feeder=None):
		self.tract = re.sub(r'\D', '', str(tract or ''))
		self.feeder = feeder
		self.frequencies = None

	def lookupTract(self):
		import requests
		coords = [xy for xy in self.feeder.coords.values() if abs(xy[0]) <= 180 and abs(xy[1]) <= 90]
		if not coords:
			raise Exception('the circuit has no geographic coordinates; give the Census Tract input')
		lon, lat = np.mean([xy[0] for xy in coords]), np.mean([xy[1] for xy in coords])
		response = requests.get('https://geo.fcc.gov/api/census/block/find', params={'latitude': lat, 'longitude': lon, 'censusYear': 2020, 'format': 'json'}, timeout=30)
		fips = (response.json().get('Block') or {}).get('FIPS')
		if not fips:
			raise Exception(f'the FCC census service found no block at latitude {lat:.4f}, longitude {lon:.4f}')
		return str(fips)[:11]

	def frequency(self, hazard):
		''' Events a year of a hazard (an NRI_HAZARDS code) in the tract. '''
		hazard = str(hazard).strip().upper()
		if hazard not in NRI_HAZARDS:
			raise Exception(f'"{hazard}" is not a National Risk Index hazard; use one of {", ".join(sorted(NRI_HAZARDS))}')
		if self.frequencies is None:
			if not self.tract:
				self.tract = self.lookupTract()
			with open(NRI_FILE) as f:
				self.frequencies = json.load(f).get(self.tract.zfill(11))
			if self.frequencies is None:
				raise Exception(f'census tract {self.tract} is not in the National Risk Index file')
		value = self.frequencies.get(hazard + '_AFREQ', -9999.0)
		if value is None or value < 0:
			raise Exception(f'the National Risk Index has no {NRI_HAZARDS[hazard]} frequency for census tract {self.tract}')
		return float(value)


class DeclaredScenario(EventSource):
	''' User-declared risks, one CSV row each: element, cause, duration_hours, events_per_year. Elements separated by spaces
	are separate events with the same rate, e.g. "every span on this lateral fails once in 20 years"; below:<element> and
	bbox:lon1,lat1,lon2,lat2 name every line below an element or inside an area; elements joined with + fail together in one
	event (a storm that drops three spans at once). events_per_year is a number, or nri:<hazard> for the census tract's
	National Risk Index frequency, optionally times the share of those hazards that cause this failure (nri:SWND*0.05). '''
	name = 'declared'

	def __init__(self, text, nri=None):
		self.text = text
		self.nri = nri

	def rate(self, text):
		text = str(text).strip()
		if not text.lower().startswith('nri:'):
			return _float(text)
		hazard, _, share = text[4:].partition('*')
		share = _float(share, 1.0) if share.strip() else 1.0
		return (self.nri or NriRates()).frequency(hazard) * share

	def events(self, feeder, warnings):
		df = _parseCsvText(self.text)
		events = []
		for i, row in enumerate(df.to_dict('records') if len(df) else []):
			hours = _float(row.get('duration_hours'))
			try:
				rate = self.rate(row.get('events_per_year', ''))
			except Exception as e:
				warnings.append(f'Declared scenario row {i + 1}: {e}; it was skipped.')
				continue
			if hours is None or rate is None:
				warnings.append(f'Declared scenario row {i + 1} needs numeric duration_hours and events_per_year; it was skipped.')
				continue
			for token in str(row.get('element', '')).split():
				if '+' in token and not token.lower().startswith('bbox:'):
					# Simultaneous failure: one event, every name must be in the circuit.
					resolved = [feeder.resolve(name) for name in token.split('+') if name]
					if any(kind is None for kind, _ in resolved):
						warnings.append(f'Declared scenario row {i + 1}: "{token}" names elements that are not in the circuit and was skipped.')
						continue
					groups = [[key for _, key in resolved]]
				else:
					kind, key = feeder.resolve(token)
					groups = [[key]] if kind else [[full] for full in feeder.select(token)]
					if not groups:
						warnings.append(f'Declared scenario row {i + 1}: element "{token}" is not in the circuit and was skipped.')
						continue
				for group in groups:
					label = '+'.join(feeder.label(key) for key in group)
					events.append(OutageEvent(f'D{i + 1}-{label}', group, hours * 60.0, row.get('cause', 'unknown') or 'unknown', rate, self.name,
						componentType=feeder.componentType(group[0])))
		return events


class RateModel(EventSource):
	''' Failure rates instead of history, after smartSwitching's failure and repair distributions: a table of rates by
	component type and cause. Every matching element fails failures_per_year x (its miles, or 1 per unit) times a year. The
	temporary_share of those faults clears by reclosing (a one-minute interruption); the rest last the repair time, which
	is lognormal with the given mean and standard deviation and enters as three expected-value events at its 10th, 50th and
	90th percentiles (30%, 40% and 30% of the rate: Swanson's rule) because outage costs do not
	grow in proportion to duration. No random draws. '''
	name = 'rates'
	POINTS = ((0.1, 0.3), (0.5, 0.4), (0.9, 0.3))

	def __init__(self, text):
		self.text = text

	@staticmethod
	def repairMinutes(mean, sd):
		''' [(minutes, share of the failures), ...] for a lognormal repair time with this mean and standard deviation (hours). '''
		if not sd or sd <= 0 or mean <= 0:
			return [(mean * 60.0, 1.0)]
		sigma = math.sqrt(math.log(1 + (sd / mean) ** 2))
		mu = math.log(mean) - sigma ** 2 / 2
		return [(float(scipyStats.lognorm.ppf(q, sigma, scale=math.exp(mu))) * 60.0, share) for q, share in RateModel.POINTS]

	def events(self, feeder, warnings):
		df = _parseCsvText(self.text)
		events = []
		for i, row in enumerate(df.to_dict('records') if len(df) else []):
			typ, per = str(row.get('component_type', '')).lower(), str(row.get('per', 'unit')).lower()
			rate, mean = _float(row.get('failures_per_year')), _float(row.get('repair_hours'))
			if typ not in COMPONENT_TYPES or rate is None or mean is None or per not in ('mile', 'unit'):
				warnings.append(f'Failure rates row {i + 1} needs a component_type ({", ".join(COMPONENT_TYPES[:4])}), failures_per_year, per (mile or unit) and repair_hours; it was skipped.')
				continue
			temporary = min(1.0, max(0.0, _float(row.get('temporary_share'), 0.0)))
			cause = row.get('cause', 'unknown') or 'unknown'
			durations = self.repairMinutes(mean, _float(row.get('repair_hours_sd'), 0.0))
			for full, el in sorted(feeder.elements.items()):
				if full not in feeder.up or feeder.componentType(full) != typ:
					continue
				yearly = rate * (el['length_ft'] / FEET_PER_MILE if per == 'mile' else 1.0)
				if yearly <= 0:
					continue
				base = f'R{i + 1}-{feeder.label(full)}'
				if temporary > 0:
					events.append(OutageEvent(base + '-temporary', full, 1.0, cause, yearly * temporary, self.name, componentType=typ))
				for k, (minutes, share) in enumerate(durations):
					if temporary < 1:
						events.append(OutageEvent(f'{base}-{k + 1}' if len(durations) > 1 else base, full, minutes, cause, yearly * (1 - temporary) * share, self.name, componentType=typ))
		return events


# ----------------------------------------------------------------------------------------------------------------------
# Mitigations: what a candidate changes, and what it costs.
# ----------------------------------------------------------------------------------------------------------------------

class BackupSystem:
	''' Generation and storage that work together behind one switch: the transfer switch of each listed load, or the
	switch that islands part of the feeder. Sizes add up over the candidate's rows; generation and storage already in the
	island join it at no cost. '''

	def __init__(self, key, candidate, island):
		self.key = key
		self.candidate = candidate
		self.island = island
		self.mitigations = []
		self.existing = []
		self.genKw, self.fuelGal, self.minTurndown, self.galPerKwh = 0.0, 0.0, 0.0, None
		self.battKw, self.battKwh, self.socInit, self.socMin, self.efficiency = 0.0, 0.0, 1.0, 0.2, None
		# Solar and wind: [(kW, shape)], the shape in per unit of the kW.
		self.renewables = []
		self.failToStart, self.mttfHours = None, None

	def renewableKw(self, feeder, hourOfYear):
		''' Solar and wind output (kW) in an hour of the year. '''
		return sum(feeder.shapeKw(shape, kw, hourOfYear) for kw, shape in self.renewables)

	def describe(self):
		parts = []
		if self.genKw:
			parts.append(f'{self.genKw:g} kW generator with {self.fuelGal:g} gal')
		if self.battKwh:
			parts.append(f'{self.battKw:g} kW / {self.battKwh:g} kWh battery')
		for kw, shape in self.renewables:
			parts.append(f'{kw:g} kW {shape.get("label", "renewable")}')
		return ', '.join(parts) or 'nothing'


class NetworkState:
	''' The feeder as a portfolio leaves it: devices (element -> device type, existing and added), automated switches
	(element -> minutes to operate), ties (existing and added), backup systems, and the line work that cuts failure rates.
	The Feeder itself never changes, so any number of portfolios can be tried against it. cache holds the extent engine's
	restoration plans for this state. '''

	def __init__(self, feeder):
		self.feeder = feeder
		self.devices = dict(feeder.devices)
		self.automated = {}
		self.ties = feeder.existingTies()
		self.backups = []
		self.lineWork = []
		self.cache = {}

	def backup(self, key, candidate, island):
		''' The backup system with this key, created on first use. '''
		system = next((s for s in self.backups if s.key == key), None)
		if system is None:
			system = BackupSystem(key, candidate, island)
			self.backups.append(system)
		return system

	def circuitTree(self):
		''' The OpenDSS circuit with this state's changes written in: new reclosers and fuses as Recloser and Fuse objects
		(set to trip well above load current), new switches and remote-controlled switches as SwtControl objects, new ties as
		normally open lines, and backup generation, storage and solar as disabled Generator, Storage and PVSystem objects
		(they run only in outages). Line work changes failure rates, not the circuit, so it is not in the file. '''
		feeder = self.feeder
		if feeder.kind != 'dss':
			raise Exception('Only OpenDSS circuits can be written with their changes.')
		tree = copy.deepcopy(feeder.tree)
		new = []
		for full, kind in sorted(self.devices.items()):
			if feeder.devices.get(full) == kind or full not in feeder.elements:
				continue
			name, amps = feeder.elements[full]['name'], _float(feeder.elements[full]['ob'].get('normamps'), 400.0)
			if kind == 'recloser':
				new.append({'!CMD': 'new', 'object': f'recloser.or_{name}', 'monitoredobj': full, 'monitoredterm': '1', 'switchedobj': full, 'switchedterm': '1',
					'phasetrip': f'{2 * amps:g}', 'groundtrip': f'{2 * amps:g}'})
			elif kind == 'fuse':
				new.append({'!CMD': 'new', 'object': f'fuse.or_{name}', 'monitoredobj': full, 'monitoredterm': '1', 'switchedobj': full, 'switchedterm': '1', 'ratedcurrent': f'{amps:g}'})
			elif feeder.elements[full]['type'] == 'line':
				new.append({'!CMD': 'new', 'object': f'swtcontrol.or_{name}', 'switchedobj': full, 'switchedterm': '1', 'action': 'close', 'lock': 'yes'})
		# Switches that become remote controlled get a controller too, unless one was just written for them.
		controlled = {str(ob['switchedobj']) for ob in new if str(ob['object']).startswith('swtcontrol.')}
		for full in sorted(self.automated):
			if full in feeder.elements and feeder.elements[full]['type'] == 'line' and full not in controlled:
				new.append({'!CMD': 'new', 'object': f'swtcontrol.or_{feeder.elements[full]["name"]}', 'switchedobj': full, 'switchedterm': '1',
					'action': 'open' if full in feeder.normallyOpen else 'close', 'lock': 'yes'})
		for tie in self.ties:
			if tie['element'] is None:
				new.append(self.tieLine(tie, enabled=False))
		for n, system in enumerate(self.backups):
			vertex = self.backupVertex(system)
			bus, kv, phases = self.connection(vertex)
			tag = f'{_slug(system.candidate, 20)}_{n + 1}'
			if system.genKw:
				new.append({'!CMD': 'new', 'object': f'generator.or_gen_{tag}', 'bus1': bus, 'phases': phases, 'kv': kv, 'kw': f'{system.genKw:g}', 'pf': '1', 'enabled': 'false'})
			if system.battKwh:
				new.append({'!CMD': 'new', 'object': f'storage.or_batt_{tag}', 'bus1': bus, 'phases': phases, 'kv': kv, 'kwrated': f'{system.battKw:g}', 'kwhrated': f'{system.battKwh:g}',
					'%stored': f'{100 * system.socInit:g}', '%reserve': f'{100 * system.socMin:g}', 'enabled': 'false'})
			for k, (kw, shape) in enumerate(system.renewables):
				if not shape.get('existing'):
					new.append({'!CMD': 'new', 'object': f'generator.or_{_slug(shape.get("label", "renewable"), 8)}_{tag}_{k + 1}', 'bus1': bus, 'phases': phases, 'kv': kv, 'kw': f'{kw:g}', 'pf': '1', 'enabled': 'false'})
		last = max(i for i, ob in enumerate(tree) if ob.get('!CMD') == 'new')
		return tree[:last + 1] + new + tree[last + 1:]

	def tieLine(self, tie, enabled=True):
		''' A new three-phase tie as an OpenDSS line. '''
		line = {'!CMD': 'new', 'object': f'line.{tie["name"]}', 'bus1': tie['vertices'][0].split('#')[0] + '.1.2.3', 'bus2': tie['vertices'][1].split('#')[0] + '.1.2.3',
			'phases': '3', 'length': str(round(tie['lengthFt'], 1)), 'units': 'ft'}
		linecode = tie['linecode'] or self.defaultLinecode()
		if linecode:
			line['linecode'] = linecode
		if not enabled:
			line['enabled'] = 'false'
		return line

	def defaultLinecode(self):
		''' The most common three-phase overhead linecode, else the most common linecode. '''
		codes = collections.Counter(el['linecode'] for full, el in self.feeder.elements.items() if el['linecode'] and self.feeder.componentType(full) == 'overhead_line')
		codes = codes or collections.Counter(el['linecode'] for el in self.feeder.elements.values() if el['linecode'])
		threePhase = [c for c, _ in codes.most_common() if '3' in c]
		return threePhase[0] if threePhase else (codes.most_common(1)[0][0] if codes else None)

	def backupVertex(self, system):
		''' Where a backup system connects: the bus named by params bus=, else the bus of its largest load. '''
		feeder = self.feeder
		named = next((m.params['bus'] for m in system.mitigations if m.params.get('bus')), None)
		vertex = feeder.vertexOf(named) if named else None
		if vertex is None:
			loads = sorted({l for m in system.mitigations for l in m.served}, key=lambda l: -feeder.loads[l]['peak_kw'])
			vertex = feeder.loads[loads[0]]['vertex'] if loads else feeder.source
		return vertex

	def connection(self, vertex):
		''' (bus with nodes, kV, phases) for equipment at a vertex: copied from a load there, else three-phase at the voltage of
		the nearest transformer above it. '''
		feeder = self.feeder
		for name in feeder.loadsAtVertex.get(vertex, []):
			ob = feeder.loads[name]['ob']
			return str(ob.get('bus1', ob.get('bus', vertex))), str(ob.get('kv', '0.208')), str(ob.get('phases', '3'))
		kv, v = None, vertex
		while kv is None and v is not None and feeder.parentElement.get(v) is not None:
			el = feeder.elements[feeder.parentElement[v]]
			if el['type'] == 'transformer' and el['kvs']:
				kv = el['kvs'][-1]
			v = feeder.parent[v]
		return vertex.split('#')[0] + '.1.2.3', f'{kv or 12.47:g}', '3'


class Mitigation:
	''' One candidate row. Its cost is unit_cost x quantity + fixed_cost, annualized over its life at the discount rate plus
	any yearly O&M. Subclasses define the quantity and how the mitigation changes the NetworkState. '''
	unit = 'each'

	def __init__(self, candidate, kind, elements, params, unitCost, fixedCost, lifeYears, feeder, warnings, settings=None):
		self.candidate = candidate
		self.kind = kind
		self.names = elements
		self.params = params
		self.unitCost = unitCost
		self.fixedCost = fixedCost
		self.lifeYears = lifeYears if lifeYears else 20
		self.omPerYear = _float(params.get('om_per_year'), 0.0)
		self.feeder = feeder
		self.settings = settings or {}
		self.notes = []
		self.valid = True
		self.served = []
		self.elements = self.resolveElements(feeder, warnings)

	def resolveElements(self, feeder, warnings):
		''' Default: every name must be a circuit element (line, transformer) or a selector (below:, bbox:) that finds some,
		and the element must be of a type the mitigation applies to (ELIGIBILITY). '''
		resolved = []
		for name in self.names:
			found = feeder.select(name)
			if not found:
				warnings.append(f'Candidate "{self.candidate}" ({self.kind}): element "{name}" is not in the circuit.')
				self.valid = False
			resolved += [full for full in found if full not in resolved]
		allowed = ELIGIBILITY.get(self.kind, {}).get('components')
		if allowed:
			ineligible = [full for full in resolved if feeder.componentType(full) not in allowed]
			if ineligible:
				_addNote(self.notes, f'Left out, {self.kind} does not apply to: ' + ', '.join(f'{feeder.label(f)} ({feeder.componentType(f)})' for f in ineligible[:10]) + '.')
				resolved = [full for full in resolved if full not in ineligible]
				if not resolved:
					warnings.append(f'Candidate "{self.candidate}" ({self.kind}): none of its elements is a component {self.kind} applies to ({", ".join(allowed)}).')
		if not resolved:
			self.valid = False
		return resolved

	def quantity(self):
		return float(len(self.elements))

	def capex(self):
		return self.unitCost * self.quantity() + self.fixedCost

	def annualized(self, rate):
		return self.capex() * _crf(rate, self.lifeYears) + self.omPerYear

	def apply(self, state):
		raise NotImplementedError

	def sites(self):
		''' Names to mark on the map. '''
		return [self.feeder.label(full) for full in self.elements]

	def row(self, rate):
		''' The bill-of-materials line: quantity, unit cost and totals. '''
		return {
			'candidate': self.candidate, 'mitigation': self.kind, 'elements': ' '.join(self.names), 'quantity': round(self.quantity(), 2),
			'unit': self.unit, 'unit_cost': self.unitCost, 'fixed_cost': self.fixedCost, 'capex': round(self.capex(), 2),
			'life_years': self.lifeYears, 'om_per_year': self.omPerYear, 'annualized_cost': round(self.annualized(rate), 2), 'notes': ' '.join(self.notes)}


class LineWork(Mitigation):
	''' Undergrounding, vegetation management or hardening of spans: cuts the rate of the listed elements' failures by the
	effectiveness for each outage cause (priced per foot of the elements). '''
	unit = 'ft'

	def __init__(self, *args, effectiveness=None, **kwargs):
		super().__init__(*args, **kwargs)
		table = dict((effectiveness or {}).get(self.kind, {}))
		override = _float(self.params.get('effectiveness'))
		if override is not None:
			table = {cat: (override if value > 0 else 0.0) for cat, value in table.items()} or {cat: override for cat in CATEGORIES}
		self.effectiveness = table
		self.covered = set(self.elements)
		zero = [self.feeder.label(e) for e in self.elements if self.feeder.lengthFeet(e) == 0]
		if zero:
			_addNote(self.notes, f'No length (cost 0): {", ".join(zero[:10])}.')

	def quantity(self):
		return sum(self.feeder.lengthFeet(e) for e in self.elements)

	def factor(self, event):
		''' Multiplier on this event's rate: 1 - effectiveness when a failed element is covered. For elements that fail
		together the event is avoided only in proportion to the share of them that is covered. '''
		covered = sum(1 for e in event.elements if e in self.covered)
		if not covered:
			return 1.0
		effect = min(1.0, max(0.0, self.effectiveness.get(event.category, 0.0)))
		return 1.0 - effect * covered / len(event.elements)

	def apply(self, state):
		state.lineWork.append(self)


class ProtectiveDevice(Mitigation):
	''' A new recloser, fuse, sectionalizer or manual switch at the upstream end of each listed element. '''

	def apply(self, state):
		for full in self.elements:
			state.devices[full] = self.kind


class Automation(Mitigation):
	''' Remote control of existing switches and ties (or of new switches at the listed elements): operating them takes
	switch_minutes (default 2) instead of the manual switching time. '''

	def apply(self, state):
		minutes = _float(self.params.get('switch_minutes'), 2.0)
		ties = {tie['element'] for tie in state.ties}
		for full in self.elements:
			state.automated[full] = minutes
			if full not in ties:
				state.devices.setdefault(full, 'switch')


class TieSwitch(Mitigation):
	''' A new normally-open tie line between two buses (element "busA busB") with an automated tie switch. After a fault,
	loads cut off beyond an opened switch are picked up through the tie when its far end is still energized, after
	switch_minutes (default 5). Priced per foot of tie (length_ft, or the distance between the buses) plus fixed_cost.
	automate_isolation=no makes the isolating switch manual. '''
	unit = 'ft'

	def resolveElements(self, feeder, warnings):
		vertices = [feeder.vertexOf(name) for name in self.names]
		if len(self.names) != 2 or None in vertices:
			warnings.append(f'Candidate "{self.candidate}" (tie): element must name two buses of the circuit, e.g. "bus2013 bus3021"; got "{" ".join(self.names)}".')
			self.valid = False
			return []
		self.vertices = vertices
		length = _float(self.params.get('length_ft'))
		if length is None:
			length = feeder.distanceFeet(*vertices)
			if length is None:
				warnings.append(f'Candidate "{self.candidate}" (tie): the buses have no geographic coordinates, so give params length_ft=<feet>.')
				self.valid = False
				return []
			_addNote(self.notes, f'Tie length {length:,.0f} ft from bus coordinates.')
		self.lengthFt = length
		return list(self.names)

	def quantity(self):
		return self.lengthFt if self.valid else 0.0

	def sites(self):
		return [v.split('#')[0] for v in self.vertices]

	def apply(self, state):
		state.ties.append({
			'name': f'tie_{self.vertices[0]}_{self.vertices[1]}'.replace('#', '_'),
			'vertices': tuple(self.vertices),
			'minutes': _float(self.params.get('switch_minutes'), 5.0),
			'automateIsolation': not _falsy(self.params.get('automate_isolation', 'yes')),
			'lengthFt': self.lengthFt,
			'linecode': self.params.get('linecode'),
			'candidate': self.candidate,
			'element': None,
		})


class BackupDER(Mitigation):
	''' Backup generation (generator: kw, fuel_gal), storage (battery: kw, kwh), solar or wind (kw, and shape=<a loadshape of
	the circuit, in per unit> or capacity_factor) for either the listed loads (element = load names, a transfer switch at
	each) or an island. An island is named by the line or switch that isolates it, or found from the loads it must hold
	(island=yes: the smallest part of the feeder that contains them); it carries every load below its switch, or only the
	critical ones with serves=critical. Rows of the same candidate and element form one system, together with generation and
	storage already inside the island (use_existing=no leaves those out). Generators, solar and wind are priced per kW,
	batteries per kWh. '''

	def resolveElements(self, feeder, warnings):
		resolved, self.islandElement, loads = [], None, []
		for name in self.names:
			kind, key = feeder.resolve(name)
			if kind == 'load':
				loads.append(key)
			elif kind == 'element' and len(self.names) == 1:
				self.islandElement = key
			else:
				warnings.append(f'Candidate "{self.candidate}" ({self.kind}): "{name}" must be load names or one island element.')
				self.valid = False
		if loads and _truthy(self.params.get('island', 'no')):
			# The island finder: the switch point above the smallest part of the feeder that holds the listed loads.
			self.islandElement = feeder.commonElement(loads)
			if self.islandElement is None:
				warnings.append(f'Candidate "{self.candidate}" ({self.kind}): the loads {", ".join(loads[:5])} have only the whole circuit in common, so no island was made.')
				self.valid = False
			else:
				_addNote(self.notes, f'Island below {feeder.label(self.islandElement)}: {len(feeder.loadsBelowElement(self.islandElement))} loads.')
		if self.islandElement is not None and self.islandElement not in feeder.up:
			warnings.append(f'Candidate "{self.candidate}" ({self.kind}): {feeder.label(self.islandElement)} is not energized, so it cannot bound an island.')
			self.valid = False
		if self.islandElement is not None:
			resolved = [self.islandElement]
			self.served = feeder.loadsBelowElement(self.islandElement) if self.valid else []
		else:
			resolved = loads
			self.served = list(loads)
		if not resolved:
			self.valid = False
		return resolved

	@property
	def unit(self):
		return 'kWh' if self.kind == 'battery' else 'kW'

	def quantity(self):
		return _float(self.params.get('kwh' if self.kind == 'battery' else 'kw'), 0.0)

	def sites(self):
		return [self.feeder.label(key) for key in self.elements]

	def servedLoads(self, customers):
		''' Loads the system carries: the listed loads, or the island's loads (only the critical ones with serves=critical). '''
		if self.islandElement is None or str(self.params.get('serves', 'all')).lower() != 'critical':
			return set(self.served)
		critical = {l for l in self.served if customers.isCritical(l)}
		if not critical:
			_addNote(self.notes, 'No critical loads below the island element, so it serves nothing.')
		return critical

	def shape(self, label):
		''' A solar or wind row's output shape in per unit of its kW: params shape=<loadshape name>, else a fixed share of
		its rating (capacity_factor) spread over the daylight hours for solar (a half sine from 6:00 to 18:00) and over
		every hour for wind. '''
		named = str(self.params.get('shape', '')).lower()
		if named and named in self.feeder.shapes:
			return {**self.feeder.shapes[named], 'actual': False, 'label': label}
		if named:
			_addNote(self.notes, f'Loadshape "{named}" is not in the circuit; a standard {label} shape was used.')
		factor = min(1.0, max(0.0, _float(self.params.get('capacity_factor'), 0.2 if label == 'solar' else 0.3)))
		if label == 'solar':
			daylight = np.array([max(0.0, math.sin(math.pi * (h + 0.5 - 6) / 12)) if 6 <= h < 18 else 0.0 for h in range(24)])
			mult = np.minimum(1.0, daylight * factor * 24 / daylight.sum())
		else:
			mult = np.full(24, factor)
		return {'mult': mult, 'hours': 1.0, 'actual': False, 'label': label}

	def apply(self, state):
		system = state.backup((self.candidate, ' '.join(sorted(self.elements))), self.candidate, self.islandElement)
		system.mitigations.append(self)
		p = self.params
		if self.kind == 'generator':
			system.genKw += _float(p.get('kw'), 0.0)
			system.fuelGal += _float(p.get('fuel_gal'), 0.0)
			system.minTurndown = _float(p.get('min_turndown'), system.minTurndown)
			system.galPerKwh = _float(p.get('gal_per_kwh'), system.galPerKwh)
			system.failToStart = _float(p.get('fail_to_start'), system.failToStart)
			system.mttfHours = _float(p.get('mttf_hours'), system.mttfHours)
		elif self.kind == 'battery':
			system.battKw += _float(p.get('kw'), 0.0)
			system.battKwh += _float(p.get('kwh'), 0.0)
			system.socInit = _float(p.get('soc_init'), system.socInit)
			system.socMin = _float(p.get('soc_min'), system.socMin)
			system.efficiency = _float(p.get('efficiency'), system.efficiency)
		else:
			system.renewables.append((_float(p.get('kw'), 0.0), self.shape(self.kind)))
		# Generation and storage already inside the island join the system once.
		if self.islandElement is not None and not _falsy(p.get('use_existing', 'yes')) and not system.existing:
			feeder = state.feeder
			hours = self.settings.get('existingFuelHours', 24.0)
			for der in feeder.der:
				if not any(feeder.isBelow(der['vertex'], v) for v in feeder.down[self.islandElement]) or der['kw'] <= 0:
					continue
				system.existing.append(der['name'])
				if der['type'] == 'generator':
					system.genKw += der['kw']
					system.fuelGal += der['kw'] * hours * self.settings.get('generatorGalPerKwh', 0.0763)
				elif der['type'] == 'battery':
					system.battKw += der['kw']
					system.battKwh += der['kwh']
				else:
					shape = feeder.shapes.get(der['shapeName'])
					shape = {**shape, 'label': 'solar', 'existing': True} if shape else {**self.shape('solar'), 'existing': True}
					system.renewables.append((der['kw'], shape))
			if system.existing:
				_addNote(self.notes, f'Uses existing {", ".join(system.existing[:10])}.')


class SizedDER(BackupDER):
	''' A backup system whose sizes REopt chooses (mitigation "reopt"): see REoptMultiOutage. Until it is sized it has no
	equipment; sizing replaces it with generator, battery and solar rows. params: max_gen_kw, max_batt_kw, max_batt_kwh,
	max_solar_kw (0 leaves a technology out), fuel_gal, gen_cost_per_kw, batt_cost_per_kwh, batt_cost_per_kw,
	solar_cost_per_kw, voll (value of lost load, $/kWh), and the island and serves options of any backup row. '''
	unit = 'system'
	# What the sizing found, when it ran and chose to build nothing.
	sized = None

	def quantity(self):
		return 1.0

	def capex(self):
		return self.fixedCost

	def apply(self, state):
		system = state.backup((self.candidate, ' '.join(sorted(self.elements))), self.candidate, self.islandElement)
		system.mitigations.append(self)
		_addNote(self.notes, self.sized or 'Not sized: REopt did not run for this row, so it has no equipment.')


MITIGATION_CLASSES = {
	'underground': LineWork, 'vegetation': LineWork, 'harden': LineWork,
	'recloser': ProtectiveDevice, 'fuse': ProtectiveDevice, 'sectionalizer': ProtectiveDevice, 'switch': ProtectiveDevice,
	'automation': Automation, 'tie': TieSwitch, 'generator': BackupDER, 'battery': BackupDER, 'solar': BackupDER, 'wind': BackupDER, 'reopt': SizedDER}


class Portfolio:
	''' A set of mitigations evaluated together (one candidate, a combination, or nothing: the baseline). trial marks the
	portfolios an optimizer tries on its way to a result; they are evaluated but not reported. '''

	def __init__(self, name, mitigations=(), trial=False, origin='candidate'):
		self.name = name
		self.mitigations = list(mitigations)
		self.trial = trial
		self.origin = origin

	def capex(self):
		return sum(m.capex() for m in self.mitigations)

	def annualized(self, rate):
		return sum(m.annualized(rate) for m in self.mitigations)

	def omPerYear(self):
		return sum(m.omPerYear for m in self.mitigations)

	def state(self, feeder):
		state = NetworkState(feeder)
		for m in self.mitigations:
			m.apply(state)
		return state


def parseEffectiveness(text, warnings):
	''' The effectiveness table (mitigation, then one column per cause category) -> {kind: {category: fraction}}. '''
	table = {}
	df = _parseCsvText(text if str(text or '').strip() else DEFAULT_EFFECTIVENESS_CSV)
	for row in df.to_dict('records'):
		kind = MITIGATION_ALIASES.get(str(row.get('mitigation', '')).lower(), str(row.get('mitigation', '')).lower())
		if kind not in LINE_WORK:
			warnings.append(f'Effectiveness table: unknown mitigation "{kind}" ignored; rows are {", ".join(LINE_WORK)}.')
			continue
		table[kind] = {cat: min(1.0, max(0.0, _float(row.get(cat), 0.0))) for cat in CATEGORIES}
	for kind in LINE_WORK:
		if kind not in table:
			table[kind] = parseEffectiveness(DEFAULT_EFFECTIVENESS_CSV, [])[kind]
	return table

def parseCosts(text, warnings):
	''' The default unit cost table -> {kind: {'unit_cost', 'fixed_cost', 'life_years'}}, with the built-in defaults for
	kinds the table leaves out. '''
	costs = {}
	for source in (DEFAULT_COSTS_CSV, text):
		for row in _parseCsvText(source).to_dict('records'):
			kind = MITIGATION_ALIASES.get(str(row.get('mitigation', '')).lower(), str(row.get('mitigation', '')).lower())
			if kind not in MITIGATION_CLASSES:
				warnings.append(f'Default unit costs: unknown mitigation "{kind}" ignored.')
				continue
			previous = costs.get(kind, {})
			costs[kind] = {key: _float(row.get(key), previous.get(key, 0.0)) for key in ('unit_cost', 'fixed_cost', 'life_years')}
	return costs

def parseCandidates(text, feeder, effectiveness, warnings, costs=None, settings=None, origin='candidate'):
	''' The candidate table -> [Portfolio], one per candidate name, in order of first appearance. Columns: candidate,
	mitigation, element, params, unit_cost, fixed_cost, life_years. Blank costs and lives take the default cost table's. A
	candidate with a row that cannot be read is left out whole, with a warning, so that no candidate is evaluated with part
	of its equipment. '''
	df = _parseCsvText(text)
	if len(df) == 0:
		return []
	missing = [c for c in ('candidate', 'mitigation', 'element') if c not in df.columns]
	if missing:
		raise Exception(f'Candidate table is missing the columns {missing}. Columns: candidate, mitigation, element, params, unit_cost, fixed_cost, life_years.')
	costs = costs if costs is not None else parseCosts('', [])
	portfolios, broken = collections.OrderedDict(), set()
	for i, row in enumerate(df.to_dict('records')):
		kind = str(row.get('mitigation', '')).lower()
		kind = MITIGATION_ALIASES.get(kind, kind)
		name = row.get('candidate') or f'Candidate {i + 1}'
		# Names the report uses for its own rows are taken.
		if name.lower().startswith(('baseline', 'greedy search')):
			name = name + ' (candidate)'
		if kind not in MITIGATION_CLASSES:
			warnings.append(f'Candidate "{name}": unknown mitigation "{kind}"; use one of {", ".join(MITIGATION_CLASSES)}.')
			broken.add(name)
			continue
		default = costs.get(kind, {})
		cls = MITIGATION_CLASSES[kind]
		args = (name, kind, str(row.get('element', '')).split(), _parseParams(row.get('params')), _float(row.get('unit_cost'), default.get('unit_cost', 0.0)),
			_float(row.get('fixed_cost'), default.get('fixed_cost', 0.0)), _float(row.get('life_years'), default.get('life_years')), feeder, warnings)
		mitigation = cls(*args, settings=settings, effectiveness=effectiveness) if cls is LineWork else cls(*args, settings=settings)
		if mitigation.valid:
			portfolios.setdefault(name, Portfolio(name, origin=origin)).mitigations.append(mitigation)
		else:
			broken.add(name)
	for name in broken:
		portfolios.pop(name, None)
		warnings.append(f'Candidate "{name}" was left out because one of its rows could not be read.')
	return list(portfolios.values())


# ----------------------------------------------------------------------------------------------------------------------
# Extent engines: who loses power in an event, and for how long.
# ----------------------------------------------------------------------------------------------------------------------

class LoadStatus:
	''' The contract between extent engines and everything after them: the interruptions of one event, one row per load and
	interruption with its start and end in minutes from the event's start. Loads without a row are not interrupted. A table
	of interruptions rather than the restoration model's loads x time steps matrix, because a matrix of hours cannot hold a
	two-minute blink or a five-minute switching time; toMatrix() and fromMatrix() convert to and from the matrix form at any
	step, so an engine that works in time steps (PowerModelsONM) can feed the same indices and costs. customerScale scales
	every load's customer count for the event (a record that gives a number of customers instead of their names). '''

	def __init__(self, interruptions=None, notes=None, device='', customerScale=1.0):
		self.rows = [(load, float(start), float(end)) for load, start, end in (interruptions or []) if end > start]
		self.notes = list(notes or [])
		self.device = device
		self.customerScale = customerScale

	@classmethod
	def fromMinutes(cls, minutes, **kwargs):
		''' Every load out from the event's start for its minutes: {load: minutes}. '''
		return cls([(load, 0.0, m) for load, m in minutes.items()], **kwargs)

	@property
	def minutes(self):
		''' {load: total minutes without power}. '''
		total = collections.defaultdict(float)
		for load, start, end in self.rows:
			total[load] += end - start
		return dict(total)

	def table(self):
		''' One row per interruption: load, start, end, minutes. '''
		df = pd.DataFrame(self.rows, columns=['load', 'start', 'end'])
		df['minutes'] = df['end'] - df['start']
		return df

	def toMatrix(self, stepMinutes=60.0, horizonMinutes=None, loads=None):
		''' Loads x time steps, 1 = on and 0 = off, as the restoration model's status map: rows are step start times in
		minutes, columns are loads. A load is off in a step when it is without power for at least half of it. '''
		df = self.table()
		horizon = horizonMinutes if horizonMinutes is not None else (df['end'].max() if len(df) else stepMinutes)
		steps = np.arange(0.0, max(horizon, stepMinutes), stepMinutes)
		loads = list(loads) if loads is not None else sorted(df['load'].unique())
		matrix = pd.DataFrame(1, index=pd.Index(steps, name='minute'), columns=loads, dtype=int)
		for load, group in df.groupby('load'):
			if load in matrix.columns:
				# Minutes of each step covered by this load's interruptions: overlap of [step, step + stepMinutes) with [start, end).
				overlap = sum(np.clip(np.minimum(steps + stepMinutes, end) - np.maximum(steps, start), 0.0, None) for start, end in zip(group['start'], group['end']))
				matrix.loc[overlap >= stepMinutes / 2.0, load] = 0
		return matrix

	@classmethod
	def fromMatrix(cls, matrix, stepMinutes=60.0, **kwargs):
		''' The interruptions in a loads x time steps matrix (1 = on, 0 = off): each run of off steps is one interruption. '''
		rows = []
		for load in matrix.columns:
			off = (matrix[load].to_numpy() == 0).astype(int)
			edges = np.diff(np.concatenate(([0], off, [0])))
			rows += [(load, start * stepMinutes, end * stepMinutes) for start, end in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1))]
		return cls(rows, **kwargs)


class ExtentEngine:
	''' Decides who loses power in an event under a NetworkState. '''
	name = 'extent'
	# Every engine gets a number of its own, so that what it keeps on a NetworkState is never read by another engine.
	_serials = itertools.count()

	def __init__(self):
		self.serial = next(ExtentEngine._serials)

	def status(self, event, state):
		raise NotImplementedError


class ZoneExtent(ExtentEngine):
	''' Protection-zone extent with sectionalizing and tie restoration, on the radial tree.

	A permanent fault is cleared by the nearest protective device above the failed element (the substation when there is
	none), so every load in that device's zone goes out. The faulted section is everything still connected to the failed
	element once the switches and devices around it open. Then:
	- the faulted section stays out for the whole event (the repair),
	- loads between the clearing device and the faulted section come back when the section's upstream switch is opened and
	  the device recloses: after the manual switching time, or the automated time if that switch is automated,
	- loads cut off beyond the faulted section come back only through a tie whose other end is energized, after the tie's
	  switching time (and the isolating switch's, when that one is manual).
	A momentary fault (no longer than the momentary threshold) is cleared by the nearest reclosing device above it: its whole
	zone sees a momentary interruption and nothing else happens. A failed load or fused service transformer affects only what
	is below it. When a record names the device that operated, that device clears the fault, unless the portfolio adds a
	device between it and the fault. Elements that fail together are planned one by one, and a tie restores a branch only once
	its far end is back from the other failures. '''
	name = 'zones'

	def __init__(self, feeder, manualMinutes=60.0, useProtection=True, momentaryMinutes=5.0):
		super().__init__()
		self.feeder = feeder
		self.manualMinutes = manualMinutes
		self.useProtection = useProtection
		self.momentaryMinutes = momentaryMinutes
		self.name = 'zones' if useProtection else 'downstream'

	def switchMinutes(self, element, state):
		''' Minutes to open an element: automated time, else manual time (None = nobody opens it). '''
		if element in state.automated:
			return state.automated[element]
		return self.manualMinutes

	def tieMinutes(self, tie, state):
		''' Minutes to close a tie: a new tie's own switching time, else as switchMinutes for an existing one. '''
		if tie['minutes'] is not None:
			return tie['minutes']
		return self.switchMinutes(tie['element'], state)

	def clearingFor(self, failed, state, recorded, kinds):
		''' The device that clears a fault on `failed`: the nearest device of one of `kinds` at or above it. With a recorded
		device, the circuit's own devices below the recorded one are passed over (the record says they did not operate), but
		devices the portfolio adds or changes are not. None = the source. '''
		feeder = self.feeder
		path = feeder.pathUp(failed)
		if recorded is None or recorded not in path:
			return feeder.clearingElement(failed, state.devices, kinds)
		for element in path:
			if element == recorded:
				return element
			if state.devices.get(element) in kinds and feeder.devices.get(element) != state.devices.get(element):
				return element
		return recorded

	def status(self, event, state):
		feeder = self.feeder
		duration = event.minutes
		minutes, notes, devices = {}, [], []
		# Failed loads are out themselves; failed elements that carry no power interrupt nobody.
		for failed in event.elements:
			if failed in feeder.loads:
				minutes[failed] = duration
		live = [failed for failed in event.elements if failed in feeder.up]
		for failed in event.elements:
			if failed not in feeder.loads and failed not in feeder.up:
				notes.append(f'{feeder.label(failed)} is not energized in the base circuit, so its failure interrupts nobody.')
		# Momentary: the nearest reclosing device's zone blinks.
		if event.isMomentary(self.momentaryMinutes):
			for failed in live:
				if self.useProtection:
					device = self.clearingFor(failed, state, event.protectiveDevice, RECLOSING_DEVICES)
					loads = feeder.loadsBelowElement(device) if device else list(feeder.loads)
				else:
					device, loads = failed, feeder.loadsBelowElement(failed)
				devices.append(feeder.label(device) if device else 'source')
				minutes.update({load: duration for load in loads})
			return LoadStatus.fromMinutes(minutes, notes=notes, device=', '.join(dict.fromkeys(devices)))
		# Sustained: one restoration plan per failed element; with several, a second pass in which each plan knows how long
		# the others keep its ties' far ends out.
		plans = [self.plan(failed, state, event.protectiveDevice) for failed in live]
		if len(live) > 1:
			first, plans = plans, []
			for i, failed in enumerate(live):
				blocked = collections.defaultdict(float)
				for j, other in enumerate(first):
					if j != i:
						for vertex, restore in other['restore'].items():
							blocked[vertex] = max(blocked[vertex], restore)
				plans.append(self.plan(failed, state, event.protectiveDevice, blocked=blocked))
		vertexMinutes = collections.defaultdict(float)
		for plan in plans:
			for vertex, restore in plan['restore'].items():
				vertexMinutes[vertex] = max(vertexMinutes[vertex], min(duration, restore))
			notes += plan['notes']
			devices.append(plan['device'])
		for vertex, out in vertexMinutes.items():
			for load in feeder.loadsAtVertex.get(vertex, ()):
				minutes[load] = max(minutes.get(load, 0.0), out)
		return LoadStatus.fromMinutes(minutes, notes=notes, device=', '.join(dict.fromkeys(devices)))

	def plan(self, failed, state, recorded=None, blocked=None):
		''' The restoration plan for a permanent fault on one element: {'restore': {vertex: minutes until it has power again,
		infinite = not before the repair}, 'device': the clearing device, 'notes': [...]} for every vertex that loses power.
		Plans do not depend on the outage's length, so they are kept on the state and reused by every event on the element. '''
		feeder = self.feeder
		key = (self.serial, failed, recorded)
		if blocked is None and key in state.cache:
			return state.cache[key]
		sps = state.devices
		if self.useProtection:
			device = self.clearingFor(failed, state, recorded, PROTECTIVE_DEVICES)
			roots = feeder.down[device] if device else [feeder.source]
			if device is not None and device not in sps:
				# A recorded device the circuit does not list: it is there, since it operated.
				sps = {**sps, device: 'fuse'}
		else:
			device, roots = failed, list(feeder.down[failed])
		section = self.faultedSection(failed, sps, roots, extendUp=self.useProtection and failed not in sps)
		top = min(section, key=lambda v: feeder.depth[v])
		boundary = feeder.parentElement.get(top)
		upMinutes = None
		if boundary is not None and boundary != device and boundary in sps:
			upMinutes = self.switchMinutes(boundary, state)
		# Walk the zone from its roots. Every vertex is in the faulted section, upstream of it, or in a branch that hangs
		# off it beyond a switch; a branch is named by its first vertex.
		restore, notes, branchMinutes = {}, [], {}
		stack = [(root, 'section' if root in section else 'upstream') for root in roots]
		while stack:
			vertex, where = stack.pop()
			if where == 'section':
				restore[vertex] = math.inf
			elif where == 'upstream':
				restore[vertex] = math.inf if upMinutes is None else upMinutes
			else:
				restore[vertex] = branchMinutes[where]
			for child in feeder.children[vertex]:
				if child in section:
					stack.append((child, 'section'))
				elif where == 'section':
					tied = self.tieRestoreMinutes(failed, state, child, section, roots, upMinutes, notes, blocked)
					branchMinutes[('branch', child)] = math.inf if tied is None else tied
					stack.append((child, ('branch', child)))
				else:
					stack.append((child, where))
		plan = {'restore': restore, 'device': feeder.label(device) if device else 'source', 'notes': notes}
		if blocked is None:
			state.cache[key] = plan
		return plan

	def faultedSection(self, failed, sps, roots, extendUp):
		''' Vertices still connected to the failed element once every switch and device other than it is open: the part
		below it down to the next switches and, when extendUp (no switch or device on the failed element itself), the part
		above it up to the nearest switch or the zone root. '''
		feeder = self.feeder
		section = set()
		def grow(start):
			stack = [start]
			while stack:
				v = stack.pop()
				if v not in section:
					section.add(v)
					stack.extend(c for c in feeder.children[v] if feeder.parentElement[c] not in sps)
		for v in feeder.down[failed]:
			grow(v)
		v = feeder.up[failed]
		while extendUp:
			grow(v)
			if v in roots or feeder.parentElement.get(v) is None or feeder.parentElement[v] in sps:
				break
			v = feeder.parent[v]
		return section

	def branchRoot(self, vertex, section, roots):
		''' Walk up from a zone vertex outside the faulted section: the vertex just below the section when the walk reaches
		it (the vertex hangs off the faulted section), None when it reaches the zone root first (it is upstream of it). '''
		feeder = self.feeder
		below, v = vertex, feeder.parent.get(vertex)
		while v is not None:
			if v in section:
				return below
			if below in roots:
				return None
			below, v = v, feeder.parent.get(v)
		return None

	def tieRestoreMinutes(self, failed, state, branchRoot, section, roots, upMinutes, notes, blocked=None):
		''' Earliest restoration of a cut-off branch through a tie, or None. The tie needs one end in the branch and the
		other energized: outside the zone, or upstream of the faulted section once that part is restored, and back from any
		other failure of the same event (blocked: {vertex: minutes it is out for those}). '''
		feeder = self.feeder
		isolator = feeder.parentElement[branchRoot]
		best = None
		for tie in state.ties:
			for near, far in (tie['vertices'], tie['vertices'][::-1]):
				if not feeder.isBelow(near, branchRoot):
					continue
				close = self.tieMinutes(tie, state)
				isolate = close if tie['automateIsolation'] else self.switchMinutes(isolator, state)
				if close is None or isolate is None:
					continue
				restore = max(close, isolate)
				if any(feeder.isBelow(far, root) for root in roots):
					if far in section or self.branchRoot(far, section, roots) is not None or upMinutes is None:
						continue
					restore = max(restore, upMinutes)
				if blocked and blocked.get(far, 0.0) > 0:
					if math.isinf(blocked[far]):
						continue
					restore = max(restore, blocked[far])
				if not self.tieWorks(failed, state, tie, branchRoot, isolator, notes):
					continue
				best = restore if best is None else min(best, restore)
		return best

	def tieWorks(self, failed, state, tie, branchRoot, isolator, notes):
		''' Topology alone says yes; PowerFlowExtent checks voltages and loading. '''
		return True


class DownstreamExtent(ZoneExtent):
	''' The Gen 2 / MicrogridUP assumption: only the loads below the failed element go out (no protective devices), with the
	same tie restoration. '''

	def __init__(self, feeder, manualMinutes=60.0, momentaryMinutes=5.0):
		super().__init__(feeder, manualMinutes, useProtection=False, momentaryMinutes=momentaryMinutes)


class PowerFlowExtent(ZoneExtent):
	''' ZoneExtent (or, with useProtection=False, DownstreamExtent) whose tie restorations are confirmed with an OpenDSS
	snapshot, after newResDist's critical-load power-flow review: the failed element and the branch's isolating element
	open, the tie closed. The tie restores the branch only when
	- every one of the branch's load buses is energized (above 0.05 per unit, or above 1 V where the bus has no voltage
	  base: newResDist's test) and its worst phase sits at or above minRestoredPu, and
	- no line or transformer is loaded above maxLoadingPct of its normal rating that was not already so before the outage.
	Results are cached per (failed element, tie, branch). OpenDSS circuits only. '''

	def __init__(self, feeder, workDir, manualMinutes=60.0, useProtection=True, momentaryMinutes=5.0, minRestoredPu=0.9, maxLoadingPct=100.0):
		super().__init__(feeder, manualMinutes, useProtection, momentaryMinutes)
		self.name += '+powerflow'
		self.workDir = Path(workDir)
		self.minRestoredPu = minRestoredPu
		self.maxLoadingPct = maxLoadingPct
		self.cache = {}
		self.runs = 0
		self.baseLoading = None

	def tieWorks(self, failed, state, tie, branchRoot, isolator, notes):
		key = (failed, tie['name'], branchRoot)
		if key not in self.cache:
			ok, detail = self.solve(failed, tie, branchRoot, isolator, state)
			self.cache[key] = (ok, detail)
		ok, detail = self.cache[key]
		if not ok:
			_addNote(notes, f'Tie {tie["name"]} cannot pick up the loads below {self.feeder.label(isolator)}: {detail}')
		return ok

	def run(self, tree, tag):
		''' Solve a circuit; returns (voltages by bus, loading by element) as DataFrames. '''
		dssPath = self.workDir / f'{tag}.dss'
		dssConvert.treeToDss(tree, str(dssPath))
		opendss.runDSS(str(dssPath))
		frames = []
		for export in ('voltages', 'capacity'):
			path = self.workDir / f'{tag}_{export}.csv'
			opendss.runDssCommand(f'export {export} "{path}"')
			df = pd.read_csv(path)
			df.columns = [c.strip() for c in df.columns]
			frames.append(df)
		return frames

	def loading(self, capacity):
		''' {element: percent of normal rating} from an OpenDSS capacity export. '''
		return dict(zip(capacity['Name'].astype(str).str.strip().str.lower(), pd.to_numeric(capacity['%normal'], errors='coerce').fillna(0.0)))

	def solve(self, failed, tie, branchRoot, isolator, state):
		''' Snapshot power flow with the failed and isolating elements out and the tie in: (restores the branch?, why not). '''
		feeder = self.feeder
		try:
			if self.baseLoading is None:
				self.baseLoading = self.loading(self.run(copy.deepcopy(feeder.tree), 'tiecheck_base')[1])
			tree = [ob for ob in copy.deepcopy(feeder.tree) if not (ob.get('!CMD') == 'open' and str(ob.get('object', '')).lower() == tie['element'])]
			if tie['element']:
				next(ob for ob in tree if ob.get('!CMD') == 'new' and str(ob.get('object', '')).lower() == tie['element'])['enabled'] = 'true'
			else:
				# A new three-phase tie goes in with the other lines.
				index = max(i for i, ob in enumerate(tree) if str(ob.get('object', '')).lower().startswith('line.'))
				tree.insert(index + 1, state.tieLine(tie))
			# The failed and the isolating element are opened rather than disabled, so that their buses stay in the circuit.
			tree += [{'!CMD': 'open', 'object': full, 'term': '1'} for full in (failed, isolator)]
			run = self.runs
			self.runs += 1
			volts, capacity = self.run(tree, f'tiecheck_{run}')
		except Exception as e:
			return False, f'the power flow failed ({e}).'
		# Each bus's worst phase; the export pads unused node slots with node number 0. Missing buses are out.
		slots = sum(1 for c in volts.columns if c.startswith('Node'))
		used = [pd.to_numeric(volts[f'Node{k}'], errors='coerce') > 0 for k in range(1, slots + 1)]
		pu = pd.concat([pd.to_numeric(volts[f'pu{k}'], errors='coerce').where(used[k - 1]) for k in range(1, slots + 1)], axis=1).min(axis=1)
		magnitude = pd.concat([pd.to_numeric(volts[f'Magnitude{k}'], errors='coerce').where(used[k - 1]) for k in range(1, slots + 1)], axis=1).min(axis=1)
		buses = pd.DataFrame({'pu': pu.fillna(0.0).to_numpy(), 'volts': magnitude.fillna(0.0).to_numpy(), 'base': pd.to_numeric(volts['BasekV'], errors='coerce').fillna(0.0).to_numpy()},
			index=volts['Bus'].astype(str).str.strip().str.lower())
		branch = sorted({feeder.loads[l]['vertex'].split('#')[0] for l in feeder.loadsBelow(branchRoot)})
		for bus in branch:
			if bus not in buses.index:
				return False, f'bus {bus} is not in the solution.'
			row = buses.loc[bus]
			if row['base'] <= 0:
				if row['volts'] <= 1.0:
					return False, f'bus {bus} is not energized.'
			elif row['pu'] < 0.05:
				return False, f'bus {bus} is not energized.'
			elif row['pu'] < self.minRestoredPu:
				return False, f'bus {bus} would sit at {row["pu"]:.3f} pu (minimum {self.minRestoredPu:g}).'
		loading = self.loading(capacity)
		overloaded = sorted(((pct, name) for name, pct in loading.items() if pct > self.maxLoadingPct and pct > self.baseLoading.get(name, 0.0) + 1.0), reverse=True)
		if overloaded:
			return False, f'{overloaded[0][1]} would carry {overloaded[0][0]:.0f}% of its normal rating (maximum {self.maxLoadingPct:g}%).'
		return True, ''


class RecordExtent(ExtentEngine):
	''' For outages whose history says who was interrupted: the baseline is the record itself (every recorded load out for
	the recorded duration), and a portfolio shortens a recorded load's outage by the minutes the wrapped engine says the
	portfolio saves that load, so a candidate is never credited with the difference between the record and the model. When
	the record gives a number of customers instead of their names, the wrapped engine's loads stand in for them, scaled to
	that number. Other events use the wrapped engine directly. '''

	def __init__(self, inner, customers):
		super().__init__()
		self.inner = inner
		self.feeder = inner.feeder
		self.customers = customers
		self.name = 'record+' + inner.name
		self.baselineState = NetworkState(inner.feeder)

	def status(self, event, state):
		if not event.recordedLoads and not event.recordedCustomers:
			return self.inner.status(event, state)
		base = self.inner.status(event, self.baselineState).minutes
		current = self.inner.status(event, state)
		here = current.minutes
		if event.recordedLoads:
			loads, scale = event.recordedLoads, 1.0
		else:
			loads = sorted(base)
			modelled = sum(self.customers.count(load) for load in loads)
			if modelled <= 0:
				return LoadStatus(notes=[f'Outage {event.id} records {event.recordedCustomers:g} customers, but no load is below {self.feeder.label(event.element)}; it interrupts nobody here.'], device=current.device)
			scale = event.recordedCustomers / modelled
		minutes = {load: max(0.0, event.minutes - max(0.0, base.get(load, 0.0) - here.get(load, 0.0))) for load in loads}
		return LoadStatus.fromMinutes(minutes, notes=current.notes, device=current.device, customerScale=scale)


# ----------------------------------------------------------------------------------------------------------------------
# Backup power: how long generation and storage carry their loads.
# ----------------------------------------------------------------------------------------------------------------------

def survivalHours(loadKw, stepsPerHour, genKw, fuelGal, battKw, battKwh, socInitKwh, socMinKwh, minTurndown=0.0,
		galPerKwh=0.0763, galPerHour=0.0, efficiency=0.9, genSteps=None):
	''' Hours a generator and battery carry a load profile (kW per step, net of solar and wind; negative = surplus that
	charges the battery) with load following: the generator first, the battery for the rest. Port of REopt.jl's
	simulate_outage (outagesim/outage_simulator.jl, v0.59.2), with two additions: the battery never goes below socMinKwh,
	and the generator is available only for the first genSteps steps (None = always), which is how a generator that fails
	to start (0) or fails while running enters. Returns the time of the first step whose load is not met, or the whole
	profile's length. '''
	soc, fuel = socInitKwh, fuelGal
	for i, load in enumerate(loadKw):
		gen = genKw if genSteps is None or i < genSteps else 0.0
		if load < 0:
			if soc < battKwh:
				soc += min(battKwh - soc, battKw / stepsPerHour * efficiency, -load / stepsPerHour * efficiency)
		else:
			fuelNeeded = (galPerKwh * max(load, minTurndown * gen) + galPerHour) / stepsPerHour
			if load <= gen and fuelNeeded <= fuel:
				fuel -= fuelNeeded
				if load < minTurndown * gen and soc < battKwh:
					soc += min(battKwh - soc, battKw / stepsPerHour * efficiency, (minTurndown * gen - load) / stepsPerHour * efficiency)
				load = 0
			else:
				if gen <= 0:
					pass
				elif fuelNeeded > fuel and load <= gen:
					load -= max(0, (fuel * stepsPerHour - galPerHour) / galPerKwh)
					fuel = 0
				elif fuelNeeded <= fuel and load > gen:
					load -= gen
					fuel = max(0, fuel - (gen * galPerKwh + galPerHour) / stepsPerHour)
				else:
					load -= min(gen, max(0, (fuel * stepsPerHour - galPerHour) / galPerKwh))
					fuel = 0
				if min(battKw, (soc - socMinKwh) * stepsPerHour) >= load:
					soc = max(socMinKwh, soc - load / stepsPerHour)
					load = 0
		if round(load, 5) > 0:
			return i / stepsPerHour
	return len(loadKw) / stepsPerHour


class BackupSimulator:
	''' Runs backup systems against the loads they serve: how much of an outage a system covers (coverage), and how long it
	lasts from any start hour (sweep). settings carries the backup inputs: generatorGalPerKwh, batteryEfficiency,
	generatorFailToStart, generatorMttfHours. '''

	def __init__(self, feeder, settings=None):
		self.feeder = feeder
		self.settings = {'generatorGalPerKwh': 0.0763, 'batteryEfficiency': 0.9, 'generatorFailToStart': 0.0, 'generatorMttfHours': None, **(settings or {})}

	def startHours(self, system, loads):
		''' Start hours to try for an outage with no start time: every hour of the day when all shapes are daily, else
		SURVIVAL_STARTS hours spread over the year (365 hours apart, so that they fall on different hours of the day). '''
		shapes = [self.feeder.loads[l]['shape'] for l in loads] + [shape for _, shape in system.renewables]
		yearly = any(len(shape['mult']) * shape['hours'] > 24 for shape in shapes)
		return [k * 365 for k in range(SURVIVAL_STARTS)] if yearly else list(range(24))

	def profile(self, system, loads, startHour, hours):
		''' Net load of the served loads (kW per 15-minute step): demand less solar and wind. '''
		steps = max(1, int(math.ceil(hours * SURVIVAL_STEPS_PER_HOUR)))
		feeder = self.feeder
		return [sum(feeder.loadKw(l, startHour + i / SURVIVAL_STEPS_PER_HOUR) for l in loads) - system.renewableKw(feeder, startHour + i / SURVIVAL_STEPS_PER_HOUR)
			for i in range(steps)]

	def hours(self, system, profile, genSteps=None):
		s = self.settings
		return survivalHours(profile, SURVIVAL_STEPS_PER_HOUR, system.genKw, system.fuelGal, system.battKw, system.battKwh, system.socInit * system.battKwh,
			system.socMin * system.battKwh, system.minTurndown, system.galPerKwh if system.galPerKwh is not None else s['generatorGalPerKwh'], 0.0,
			system.efficiency if system.efficiency is not None else s['batteryEfficiency'], genSteps)

	def coverage(self, system, loads, outMinutes, startHour=None):
		''' How much of an outage of outMinutes the system carries the loads: [(probability, minutes covered), ...]. The
		outcomes differ by start hour (when the outage has none of its own) and by whether the generator starts and keeps
		running: it fails to start with probability failToStart, and fails while running with probability
		1 - exp(-hours / mean time to failure), taken to happen halfway through the outage. Equal outcomes are merged. '''
		hours = outMinutes / 60.0
		starts = [startHour] if startHour is not None else self.startHours(system, loads)
		failStart = system.failToStart if system.failToStart is not None else self.settings['generatorFailToStart']
		mttf = system.mttfHours if system.mttfHours is not None else self.settings['generatorMttfHours']
		failRun = (1.0 - math.exp(-hours / mttf)) if mttf else 0.0
		if system.genKw <= 0:
			branches = [(1.0, None)]
		else:
			steps = max(1, int(math.ceil(hours * SURVIVAL_STEPS_PER_HOUR)))
			branches = [((1 - failStart) * (1 - failRun), None), (failStart, 0), ((1 - failStart) * failRun, steps // 2)]
		outcomes = collections.defaultdict(float)
		for start in starts:
			profile = self.profile(system, loads, start, hours)
			for probability, genSteps in branches:
				if probability > 0:
					covered = min(outMinutes, self.hours(system, profile, genSteps) * 60.0)
					outcomes[round(covered, 2)] += probability / len(starts)
		total = sum(outcomes.values())
		return sorted(((p / total, covered) for covered, p in outcomes.items()), key=lambda item: -item[0])

	def sweep(self, system, loads):
		''' The survival sweep of one system, after REopt's simulate_outages: hours survived from each start hour (looking
		SURVIVAL_HORIZON_HOURS ahead, generator working), and the share of start hours that survive each outage length. Also
		the feasibility bounds MicrogridUP checks: the loads' peak against the system's power, and the fuel and stored energy
		against the loads' average demand. '''
		feeder = self.feeder
		loads = sorted(loads)
		peak = sum(feeder.loads[l]['peak_kw'] for l in loads)
		average = sum(feeder.loads[l]['avg_kw'] for l in loads)
		s = self.settings
		galPerKwh = system.galPerKwh if system.galPerKwh is not None else s['generatorGalPerKwh']
		renewableKw = sum(kw for kw, _ in system.renewables)
		survived = [self.hours(system, self.profile(system, loads, start, SURVIVAL_HORIZON_HOURS)) for start in self.startHours(system, loads)] if loads else [0.0]
		durations = list(range(1, SURVIVAL_HORIZON_HOURS + 1))
		notes = []
		if peak > system.genKw + system.battKw + 1e-9 and renewableKw <= 0:
			notes.append(f'Cannot carry the peak of its loads ({peak:,.1f} kW against {system.genKw + system.battKw:,.1f} kW of generator and battery power).')
		if not loads:
			notes.append('Serves no loads.')
		return {
			'candidate': system.candidate, 'island': feeder.label(system.island) if system.island else '', 'loads': len(loads), 'peak_kw': round(peak, 2), 'average_kw': round(average, 2),
			'generator_kw': system.genKw, 'fuel_gal': round(system.fuelGal, 1), 'battery_kw': system.battKw, 'battery_kwh': system.battKwh, 'renewable_kw': renewableKw,
			'existing': ', '.join(system.existing),
			'fuel_hours_at_average_load': round(system.fuelGal / (galPerKwh * average), 1) if average > 0 and system.genKw > 0 else None,
			'battery_hours_at_average_load': round(system.battKwh * (system.socInit - system.socMin) / average, 1) if average > 0 and system.battKwh > 0 else None,
			'survival_hours_min': round(min(survived), 2), 'survival_hours_mean': round(float(np.mean(survived)), 2), 'survival_hours_max': round(max(survived), 2),
			'horizon_hours': SURVIVAL_HORIZON_HOURS, 'durations': durations, 'survival_probability': [round(float(np.mean([h >= d for h in survived])), 4) for d in durations],
			'notes': ' '.join(notes)}


# ----------------------------------------------------------------------------------------------------------------------
# Cost models: what an interruption costs.
# ----------------------------------------------------------------------------------------------------------------------

def unservedKwh(status, feeder):
	''' Energy not served in one event at the loads' average demand. '''
	return status.customerScale * sum(feeder.loads[load]['avg_kw'] * (end - start) / 60.0 for load, start, end in status.rows)


class CostModel:
	''' Prices one event's LoadStatus. '''
	name = 'cost'

	def price(self, status, event):
		raise NotImplementedError


class DamageFunction(CostModel):
	''' Customer interruption cost per customer and interruption, by customer class, average demand, season and duration
	(DAMAGE_CURVES), for every interrupted customer, momentary ones included, and once for each interruption rather than for
	a customer's summed hours. Outages past 25 hours extend the last hour's slope instead of stopping at 25 hours. Follows
	restoration's customerCost1 with three changes besides those: business types outside the survey's nine use the
	all-business average (customerCost1 uses the public sector's), residential customers always use the residential season
	ratios (customerCost1 switches to the large-business ones above 10 kW), and sizes between the survey's are interpolated
	in one step with numpy.interp (customerCost1 halves the interval 20 times). '''
	name = 'damage'

	def __init__(self, customers, dollarMultiplier=1.78, largeCustomerKw=10.0, summerMonths=(5, 6, 7, 8, 9)):
		self.customers = customers
		self.dollarMultiplier = dollarMultiplier
		self.largeCustomerKw = largeCustomerKw
		self.summerMonths = tuple(summerMonths)
		self.curves = {load: self.curveFor(info['class'], info['avg_kw_per_customer']) for load, info in customers.table.items()}

	def curveFor(self, customerClass, avgKw):
		''' $ per interruption at 0..25 hours for one customer, with the business and dollar multipliers applied; the season
		multipliers are applied per event in price(). '''
		residential = customerClass == 'residential'
		curves = pd.DataFrame(DAMAGE_CURVES['residential' if residential else 'commercial']).sort_index(axis=1)
		sizes = curves.columns.to_numpy(dtype=float)
		curve = np.array([np.interp(avgKw, sizes, curves.loc[hour].to_numpy(dtype=float)) for hour in curves.index])
		size = 'residential' if residential else ('large' if avgKw > self.largeCustomerKw else 'small')
		if not residential:
			table = DAMAGE_BUSINESSES[size]
			average = np.mean([np.mean(v) for v in table.values()])
			curve = curve * (np.mean(table[customerClass]) / average if customerClass in table else 1.0)
		seasons = DAMAGE_SEASONS[size]
		both = np.mean([np.mean(seasons['winter']), np.mean(seasons['summer'])])
		return {'curve': curve * self.dollarMultiplier, 'summer': np.mean(seasons['summer']) / both, 'winter': np.mean(seasons['winter']) / both}

	@staticmethod
	def valueAt(curve, hours):
		if hours <= 0:
			return 0.0
		if hours <= 25:
			return float(np.interp(hours, np.arange(26), curve))
		return float(curve[25] + (curve[25] - curve[24]) * (hours - 25))

	def price(self, status, event):
		season = event.season(self.summerMonths)
		total = 0.0
		for load, start, end in status.rows:
			entry = self.curves[load]
			multiplier = entry[season] if season else 1.0
			total += self.customers.count(load) * multiplier * self.valueAt(entry['curve'], (end - start) / 60.0)
		return total * status.customerScale


class LostLoadValue(CostModel):
	''' Value of lost load: $/kWh times the energy not served. '''
	name = 'voll'

	def __init__(self, dollarsPerKwh, feeder):
		self.dollarsPerKwh = dollarsPerKwh
		self.feeder = feeder

	def price(self, status, event):
		return self.dollarsPerKwh * unservedKwh(status, self.feeder)


class UtilityCost(CostModel):
	''' The utility's side, after smartSwitching's cost table with the units put right: margin on energy not sold (kWh, not
	volts), and crew time for the length of each sustained failure plus parts, which the repair needs whoever is out. '''
	name = 'utility'

	def __init__(self, feeder, marginPerKwh=0.0, crewPerHour=0.0, partsPerEvent=0.0, momentaryMinutes=5.0):
		self.feeder = feeder
		self.marginPerKwh = marginPerKwh
		self.crewPerHour = crewPerHour
		self.partsPerEvent = partsPerEvent
		self.momentaryMinutes = momentaryMinutes

	def price(self, status, event):
		repair = 0.0 if event.isMomentary(self.momentaryMinutes) else self.crewPerHour * event.minutes / 60.0 + self.partsPerEvent
		return self.marginPerKwh * unservedKwh(status, self.feeder) + repair


class CriticalLoadValue(CostModel):
	''' A price on critical loads' time without power: $ per customer-hour, times each critical load's weight. It lets the
	ranking value critical loads beyond what their customer class costs. '''
	name = 'critical'

	def __init__(self, customers, dollarsPerHour):
		self.customers = customers
		self.dollarsPerHour = dollarsPerHour

	def price(self, status, event):
		hours = sum(self.customers.weight(load) * self.customers.count(load) * (end - start) / 60.0 for load, start, end in status.rows)
		return self.dollarsPerHour * hours * status.customerScale


class CombinedCost(CostModel):
	''' The sum of several cost models. '''

	def __init__(self, models):
		self.models = [m for m in models if m is not None]
		self.name = '+'.join(m.name for m in self.models)

	def price(self, status, event):
		return sum(m.price(status, event) for m in self.models)


# ----------------------------------------------------------------------------------------------------------------------
# Reliability indices.
# ----------------------------------------------------------------------------------------------------------------------

def reliabilityIndices(interruptions, customersServed, momentaryMinutes=5.0):
	''' IEEE 1366 indices from a table of interruptions, one row per interrupted load and interruption:
	- minutes: how long the interruption lasted,
	- customers: how many customers it interrupted,
	- events_per_year: how many times a year it happens (1 / years of record for a recorded outage).
	An interruption longer than momentaryMinutes is sustained and counts in SAIFI, SAIDI and CAIDI; a shorter one counts in
	MAIFI. Built from outageCost.stats, with the threshold and the customers per load explicit and everything in minutes.
	Returns a Series: saifi (interruptions per customer-year), saidi (minutes per customer-year), caidi (minutes per
	interruption), maifi, asai (share of customer-minutes served) and customer_minutes (a year). '''
	if len(interruptions) == 0:
		return pd.Series({'saifi': 0.0, 'saidi': 0.0, 'caidi': 0.0, 'maifi': 0.0, 'asai': 1.0, 'customer_minutes': 0.0})
	df = interruptions
	yearly = df['customers'] * df['events_per_year']
	sustained = df['minutes'] > momentaryMinutes
	interrupted = float(yearly[sustained].sum())
	customerMinutes = float((yearly * df['minutes'])[sustained].sum())
	momentary = float(yearly[~sustained].sum())
	served = customersServed or 1.0
	return pd.Series({
		'saifi': interrupted / served,
		'saidi': customerMinutes / served,
		'caidi': customerMinutes / interrupted if interrupted > 0 else 0.0,
		'maifi': momentary / served,
		'asai': 1.0 - customerMinutes / (served * MINUTES_PER_YEAR),
		'customer_minutes': customerMinutes})

def majorEventDays(daily):
	''' IEEE 1366's 2.5 beta method: the days whose SAIDI is above T_MED = exp(alpha + 2.5 beta), where alpha and beta are
	the mean and standard deviation of the natural logarithm of the daily SAIDI values (days without interruptions left
	out). daily: Series of SAIDI by day. Returns (the major event days, T_MED); no days when there are too few to have a
	spread. '''
	values = daily[daily > 0]
	if len(values) < 3:
		return [], None
	logs = np.log(values)
	beta = float(logs.std(ddof=1))
	if not beta > 0:
		return [], None
	threshold = float(np.exp(logs.mean() + 2.5 * beta))
	return list(values[values > threshold].index), threshold


# ----------------------------------------------------------------------------------------------------------------------
# Evaluator: one portfolio against every event.
# ----------------------------------------------------------------------------------------------------------------------

class Result:
	''' A portfolio's expected-annual outcome: totals (indices, dollars, economics, target flags), one row per event
	(eventRows), the interruptions behind them (a table, one row per event, outcome and load), expected outage minutes a
	year per load, and customer-minutes a year by failed element. '''

	def __init__(self, portfolio):
		self.portfolio = portfolio
		self.name = portfolio.name
		self.eventRows = {}
		self.interruptions = pd.DataFrame()
		self.loadMinutes = {}
		self.elementCmi = collections.defaultdict(float)
		self.extent = {}
		self.notes = []
		self.totals = {}


class Evaluator:
	''' Runs a portfolio: for each event, the line work's rate cut, the extent engine's LoadStatus, the backup systems' ride
	through, then indices and dollars weighted by events a year; then the portfolio's cost against the baseline's outage
	cost. settings: momentaryMinutes, the backup inputs (see BackupSimulator) and the targets (targetCriticalServedPct,
	targetLoadServedPct, targetSaidi, targetSaifi). '''
	# Backup outcomes multiply when several systems serve one event; past this many the systems' expected cover is used.
	MAX_OUTCOMES = 64

	def __init__(self, feeder, customers, events, engine, costModel, discountRate=0.07, analysisYears=20, settings=None):
		self.feeder = feeder
		self.customers = customers
		self.events = events if isinstance(events, EventSet) else EventSet(events)
		self.engine = engine
		self.costModel = costModel
		self.discountRate = discountRate
		self.analysisYears = analysisYears
		self.settings = settings or {}
		self.momentaryMinutes = self.settings.get('momentaryMinutes', getattr(engine, 'momentaryMinutes', 5.0))
		self.backup = BackupSimulator(feeder, self.settings)
		self._majorEvents = {}
		self._baseline = None

	@property
	def majorEvents(self):
		''' The major event days of the evaluator's own events: {'days': [...], 'threshold': minutes, 'events': {ids}}. '''
		self.baseline()
		return self._majorEvents[id(self.events)]

	def baseline(self):
		''' The portfolio of no changes; every other result is compared with it. '''
		if self._baseline is None:
			self._baseline = self._evaluate(Portfolio('Baseline (no changes)', origin='baseline'), self.events)
			self.addEconomics(self._baseline, self._baseline)
		return self._baseline

	def evaluate(self, portfolio, events=None):
		''' A portfolio's Result against the evaluator's events, or against the events given (their economics then compare
		with a baseline over the same events). '''
		if events is None:
			baseline = self.baseline()
			result = self._evaluate(portfolio, self.events)
		else:
			events = events if isinstance(events, EventSet) else EventSet(events)
			baseline = self._evaluate(Portfolio('Baseline (no changes)', origin='baseline'), events)
			result = self._evaluate(portfolio, events)
		self.addEconomics(result, baseline)
		return result

	def _evaluate(self, portfolio, events):
		feeder, customers = self.feeder, self.customers
		state = portfolio.state(feeder)
		served = [(system, self.servedLoads(system)) for system in state.backups]
		result = Result(portfolio)
		rows = []
		criticalKw = sum(feeder.loads[l]['avg_kw'] for l in customers.critical())
		totalKw = sum(load['avg_kw'] for load in feeder.loads.values())
		for event in events:
			factor = 1.0
			for work in state.lineWork:
				factor *= work.factor(event)
			weight = event.weight * factor
			status = self.engine.status(event, state)
			expected = collections.defaultdict(float)
			loadMinutes = collections.defaultdict(float)
			for probability, outcome in self.outcomes(status, event, served):
				scale = outcome.customerScale
				for load, start, end in outcome.rows:
					minutes, count = end - start, customers.count(load) * scale
					rows.append((event.id, load, minutes, count, weight * probability))
					loadMinutes[load] += probability * minutes
					if minutes > self.momentaryMinutes:
						expected['customers'] += probability * count
						expected['customer_minutes'] += probability * count * minutes
					else:
						expected['momentary_customers'] += probability * count
					if customers.isCritical(load):
						expected['critical_customer_hours'] += probability * customers.weight(load) * count * minutes / 60.0
						expected['critical_kw_minutes'] += probability * feeder.loads[load]['avg_kw'] * scale * minutes
					expected['kw_minutes'] += probability * feeder.loads[load]['avg_kw'] * scale * minutes
				expected['unserved_kwh'] += probability * unservedKwh(outcome, feeder)
				expected['cost'] += probability * self.costModel.price(outcome, event)
			critical = {feeder.label(l): round(m, 2) for l, m in sorted(loadMinutes.items()) if customers.isCritical(l)}
			result.eventRows[event.id] = {
				'weight': weight, 'device': status.device, 'customers': expected['customers'], 'customer_minutes': expected['customer_minutes'],
				'momentary_customers': expected['momentary_customers'], 'critical_customer_hours': expected['critical_customer_hours'],
				'critical_loads_out': len(critical), 'critical_minutes': critical, 'unserved_kwh': expected['unserved_kwh'], 'cost': expected['cost'],
				# Share of the load's energy that stays served through the event, for the targets.
				'critical_served': 1.0 - expected['critical_kw_minutes'] / (criticalKw * event.minutes) if criticalKw > 0 and event.minutes > 0 else 1.0,
				'load_served': 1.0 - expected['kw_minutes'] / (totalKw * event.minutes) if totalKw > 0 and event.minutes > 0 else 1.0}
			result.extent[event.id] = dict(loadMinutes)
			result.notes.extend(status.notes)
			result.elementCmi[event.element] += weight * expected['customer_minutes']
		table = pd.DataFrame(rows, columns=['event', 'load', 'minutes', 'customers', 'events_per_year'])
		result.interruptions = table
		totals = reliabilityIndices(table, customers.total, self.momentaryMinutes).to_dict()
		perEvent = pd.DataFrame.from_dict(result.eventRows, orient='index') if result.eventRows else pd.DataFrame(columns=['weight', 'critical_customer_hours', 'unserved_kwh', 'cost'])
		for key in ('critical_customer_hours', 'unserved_kwh', 'cost'):
			totals['outage_cost' if key == 'cost' else key] = float((perEvent['weight'] * perEvent[key]).sum())
		sustained = table[table['minutes'] > self.momentaryMinutes]
		result.loadMinutes = (sustained['minutes'] * sustained['events_per_year']).groupby(sustained['load']).sum().to_dict()
		result.totals = totals
		self.addMajorEventDays(result, events)
		self.addTargets(result, events)
		return result

	def servedLoads(self, system):
		loads = set()
		for m in system.mitigations:
			loads |= m.servedLoads(self.customers)
		return loads

	def rides(self, system, event):
		''' Whether a backup system can run through an event. An island cannot when the fault is inside it: on the element
		whose switch bounds it (the switch is at that element's upstream end) or anywhere below. '''
		feeder = self.feeder
		if system.island is None:
			return True
		for failed in event.elements:
			if failed == system.island:
				return False
			if failed in feeder.up and any(feeder.isBelow(v, root) for v in feeder.down.get(failed, []) for root in feeder.down[system.island]):
				return False
			if failed in feeder.loads and any(feeder.isBelow(feeder.loads[failed]['vertex'], root) for root in feeder.down[system.island]):
				return False
		return True

	def outcomes(self, status, event, served):
		''' [(probability, LoadStatus)] for one event: the extent engine's status, with the loads that backup systems serve
		back on for as long as each system lasts. A system's cover depends on the hour the outage starts and on whether
		its generator starts and keeps running, so an event without a start time has several outcomes. '''
		covers = []
		for system, loads in served:
			out = {l: m for l, m in status.minutes.items() if l in loads and l not in event.elements and m > self.momentaryMinutes}
			if out and self.rides(system, event):
				start = _hourOfYear(event.start) if event.start is not None else None
				covers.append((out, self.backup.coverage(system, sorted(out), max(out.values()), start)))
		if not covers:
			return [(1.0, status)]
		if np.prod([len(cover) for _, cover in covers]) > self.MAX_OUTCOMES:
			covers = [(out, [(1.0, sum(p * c for p, c in cover))]) for out, cover in covers]
		outcomes = []
		for combination in itertools.product(*[cover for _, cover in covers]):
			probability = float(np.prod([p for p, _ in combination]))
			covered = {}
			for (out, _), (_, minutes) in zip(covers, combination):
				for load in out:
					covered[load] = max(covered.get(load, 0.0), minutes)
			# A covered load's interruption starts when its backup runs out.
			rows = [(load, min(end, start + covered.get(load, 0.0)), end) for load, start, end in status.rows]
			outcomes.append((probability, LoadStatus(rows, notes=status.notes, device=status.device, customerScale=status.customerScale)))
		return outcomes

	def addMajorEventDays(self, result, events):
		''' SAIDI and SAIFI without the major event days. The days are found once for a set of events, in its baseline (the
		first result evaluated against it), from the recorded outages that have a start date; modeled events have no day
		and always count. '''
		if id(events) not in self._majorEvents:
			dated = pd.DataFrame([{'day': e.start.normalize(), 'event': e.id, 'minutes': result.eventRows[e.id]['customer_minutes']} for e in events if e.start is not None and e.source == HistoryRecord.name])
			if len(dated) == 0:
				self._majorEvents[id(events)] = {'days': [], 'threshold': None, 'events': set()}
			else:
				daily = dated.groupby('day')['minutes'].sum() / (self.customers.total or 1.0)
				days, threshold = majorEventDays(daily)
				self._majorEvents[id(events)] = {'days': [str(d.date()) for d in days], 'threshold': threshold, 'events': set(dated[dated['day'].isin(days)]['event'])}
		major = self._majorEvents[id(events)]
		kept = result.interruptions[~result.interruptions['event'].isin(major['events'])]
		without = reliabilityIndices(kept, self.customers.total, self.momentaryMinutes)
		result.totals['saidi_without_major_event_days'] = float(without['saidi'])
		result.totals['saifi_without_major_event_days'] = float(without['saifi'])

	def addTargets(self, result, events):
		''' Pass/fail flags, not constraints: a portfolio that misses a target is still evaluated and ranked. '''
		s, t = self.settings, result.totals
		rows = list(result.eventRows.values())
		for key, column in (('targetCriticalServedPct', 'critical_served'), ('targetLoadServedPct', 'load_served')):
			target = s.get(key)
			flag = key.replace('target', 'meets').replace('Pct', '')
			if target is None:
				t[flag], t[flag + 'Misses'] = None, None
			else:
				misses = sum(1 for row in rows if row['weight'] > 0 and 100.0 * row[column] < target - 1e-9)
				t[flag], t[flag + 'Misses'] = misses == 0, misses
		for key, index in (('targetSaidi', 'saidi'), ('targetSaifi', 'saifi')):
			target = s.get(key)
			t[key.replace('target', 'meets')] = None if target is None else bool(t[index] <= target + 1e-9)

	def addEconomics(self, result, baseline):
		''' Cost side: capital, annualized cost, and the comparison with the baseline's outage cost. '''
		portfolio, rate = result.portfolio, self.discountRate
		t = result.totals
		t['capex'] = portfolio.capex()
		t['annualized_cost'] = portfolio.annualized(rate)
		t['avoided_cost'] = baseline.totals['outage_cost'] - t['outage_cost']
		t['critical_customer_hours_avoided'] = baseline.totals['critical_customer_hours'] - t['critical_customer_hours']
		t['net_benefit'] = t['avoided_cost'] - t['annualized_cost']
		t['benefit_cost_ratio'] = t['avoided_cost'] / t['annualized_cost'] if t['annualized_cost'] > 0 else None
		t['npv'] = t['net_benefit'] * _annuity(rate, self.analysisYears)
		yearly = t['avoided_cost'] - portfolio.omPerYear()
		t['payback_years'] = t['capex'] / yearly if yearly > 0 and t['capex'] > 0 else None


# ----------------------------------------------------------------------------------------------------------------------
# Optimizers: which portfolios to evaluate.
# ----------------------------------------------------------------------------------------------------------------------

class Optimizer:
	''' Proposes the portfolios the Evaluator runs. propose() is called again and again with every Result so far, keyed by
	portfolio name, and returns the portfolios to evaluate next; an empty list ends the search. '''
	name = 'optimizer'
	steps = ()

	def begin(self, evaluator):
		''' Called once before the first proposal, with the evaluator whose results the optimizer will read. '''
		pass

	def propose(self, candidates, results):
		raise NotImplementedError


def search(optimizer, evaluator, candidates):
	''' Drive an optimizer: evaluate what it proposes until it proposes nothing. Returns the Results to report (the
	optimizer's trial portfolios are left out) and the optimizer's step log. '''
	results = collections.OrderedDict()
	evaluator.baseline()
	optimizer.begin(evaluator)
	while True:
		proposed = [p for p in optimizer.propose(candidates, results) if p.name not in results]
		if not proposed:
			break
		for portfolio in proposed:
			results[portfolio.name] = evaluator.evaluate(portfolio)
	return [r for r in results.values() if not r.portfolio.trial], list(optimizer.steps)


class ManualChoice(Optimizer):
	''' Guess and check: evaluate each candidate the user wrote down, as written. '''
	name = 'manual'

	def propose(self, candidates, results):
		return list(candidates)


class GreedySearch(Optimizer):
	''' Build one portfolio from the candidates: repeatedly add the candidate with the best marginal benefit/cost ratio
	(avoided outage cost / annualized cost; infinite for a free candidate that avoids anything) while that ratio is at least 1
	and the capital stays within the budget. Each round it proposes the portfolio so far plus one more candidate, for every
	candidate left, and reads the winner off the results. '''
	name = 'greedy'

	def __init__(self, budget=None):
		self.budget = budget
		self.discountRate = 0.07
		self.current = None
		self.chosen = []
		self.remaining = None
		self.trials = {}
		self.steps = []
		self.done = False

	def begin(self, evaluator):
		self.discountRate = evaluator.discountRate
		self.current = evaluator.baseline().totals['outage_cost']

	def propose(self, candidates, results):
		if self.done:
			return []
		if self.remaining is None:
			self.remaining = list(candidates)
		# Read the last round: the best trial joins the portfolio when it pays for itself.
		if self.trials:
			best = None
			for name, candidate in self.trials.items():
				gain = self.current - results[name].totals['outage_cost']
				cost = candidate.annualized(self.discountRate)
				ratio = gain / cost if cost > 0 else (math.inf if gain > 0 else 0.0)
				if best is None or ratio > best[0]:
					best = (ratio, candidate, results[name], gain)
			self.trials = {}
			if best is None or best[0] < 1.0:
				return self.finish()
			ratio, candidate, result, gain = best
			self.chosen.append(candidate)
			self.remaining.remove(candidate)
			self.current = result.totals['outage_cost']
			self.steps.append({'step': len(self.steps) + 1, 'added': candidate.name, 'marginal_avoided_cost': round(gain, 2),
				'marginal_annualized_cost': round(candidate.annualized(self.discountRate), 2), 'marginal_benefit_cost_ratio': round(ratio, 3) if math.isfinite(ratio) else None,
				'portfolio_capex': round(sum(c.capex() for c in self.chosen), 2), 'portfolio_outage_cost': round(self.current, 2)})
		# Next round: one trial per candidate that still fits the budget.
		mitigations = [m for c in self.chosen for m in c.mitigations]
		for candidate in self.remaining:
			trial = Portfolio(f'Greedy trial {len(self.steps) + 1}: {candidate.name}', mitigations + candidate.mitigations, trial=True, origin='greedy')
			if self.budget is None or trial.capex() <= self.budget:
				self.trials[trial.name] = candidate
		if not self.trials:
			return self.finish()
		return [Portfolio(name, mitigations + candidate.mitigations, trial=True, origin='greedy') for name, candidate in self.trials.items()]

	def finish(self):
		self.done = True
		if not self.chosen:
			return []
		return [Portfolio('Greedy search: ' + ' + '.join(c.name for c in self.chosen), [m for c in self.chosen for m in c.mitigations], origin='greedy')]


class REoptMultiOutage(Optimizer):
	''' Sizes backup systems with REopt.jl's multiple-outage mode, for candidates that ask for it (mitigation "reopt").
	REopt gets the served loads' hourly demand for a year, the outages that interrupt them in the baseline (their lengths in
	whole hours, in at most four groups, with each group's share of the outages, each tried around the loads' peak in every
	quarter of the year), the technologies' costs and size limits,
	and a value of lost load multiplied by the number of those outages a year (REopt prices one outage a year). It returns
	the generator, battery and solar sizes with the lowest lifecycle cost including the expected outage cost, and the row
	is replaced by generator, battery and solar rows of those sizes, which the Evaluator then scores like any other
	candidate. Unless the row gives its own (voll=), the value of lost load is the one that makes REopt weigh outages as
	the Evaluator's cost model does. Runs only where omf's REopt is installed (omf.solvers.reopt_jl); solar needs an
	internet connection. '''
	name = 'reopt'
	MAX_DURATIONS = 4

	def __init__(self, evaluator, workDir, costs, valueOfLostLoad, warnings, maxRuntimeSeconds=600):
		self.evaluator = evaluator
		self.workDir = Path(workDir)
		self.costs = costs
		self.valueOfLostLoad = valueOfLostLoad
		self.warnings = warnings
		self.maxRuntimeSeconds = maxRuntimeSeconds
		self.proposed = False

	@staticmethod
	def installed():
		''' True when omf's REopt sysimage or Julia project has been set up (the model never starts that installation). '''
		try:
			from omf.solvers import reopt_jl
			return Path(reopt_jl.thisDir, 'instantiated.txt').is_file()
		except Exception:
			return False

	def propose(self, candidates, results):
		if self.proposed:
			return []
		self.proposed = True
		return [self.size(p) for p in candidates if any(isinstance(m, SizedDER) for m in p.mitigations)]

	def size(self, portfolio):
		''' The portfolio with its "reopt" rows replaced by sized equipment (or unchanged, with a warning, when REopt cannot run). '''
		sized = []
		for m in portfolio.mitigations:
			if not isinstance(m, SizedDER):
				sized.append(m)
				continue
			try:
				sized += self.sizeRow(m)
			except Exception as e:
				self.warnings.append(f'Candidate "{m.candidate}": REopt sizing did not run ({e}); the row has no equipment.')
				sized.append(m)
		return Portfolio(portfolio.name, sized, origin=portfolio.origin)

	def interruptions(self, mitigation, loads):
		''' The baseline's sustained interruptions of the served loads in outages that the system could ride through. '''
		evaluator = self.evaluator
		system = BackupSystem(None, mitigation.candidate, mitigation.islandElement)
		rideable = {e.id for e in evaluator.events if evaluator.rides(system, e)}
		table = evaluator.baseline().interruptions
		return table[table['load'].isin(loads) & table['event'].isin(rideable) & (table['minutes'] > evaluator.momentaryMinutes)]

	def impliedValue(self, mitigation, loads):
		''' What the evaluator's cost model charges per kWh these loads lose, on average over those interruptions ($/kWh): the
		value of lost load that makes REopt weigh outages as the evaluator does. Costs that do not depend on who is out
		(crews, parts) are left out. '''
		evaluator = self.evaluator
		table = self.interruptions(mitigation, loads)
		events = {e.id: e for e in evaluator.events}
		dollars, energy = 0.0, 0.0
		for eventId, group in table.groupby('event'):
			status = LoadStatus([(load, 0.0, minutes) for load, minutes in zip(group['load'], group['minutes'])])
			rate = float(group['events_per_year'].max())
			dollars += rate * (evaluator.costModel.price(status, events[eventId]) - evaluator.costModel.price(LoadStatus(), events[eventId]))
			energy += rate * unservedKwh(status, evaluator.feeder)
		return dollars / energy if energy > 0 else 0.0

	def outages(self, mitigation, loads):
		''' The baseline's sustained outages of the served loads that the system could ride through: (hours [..], shares [..],
		outages a year). Lengths are rounded up to whole hours and grouped into at most MAX_DURATIONS groups, each taking its
		longest member's length. '''
		table = self.interruptions(mitigation, loads)
		if len(table) == 0:
			return [], [], 0.0
		perEvent = table.groupby('event').agg(minutes=('minutes', 'max'), rate=('events_per_year', 'max'))
		perEvent['hours'] = np.ceil(perEvent['minutes'] / 60.0).clip(lower=1).astype(int)
		if perEvent['hours'].nunique() > self.MAX_DURATIONS:
			groups = pd.qcut(perEvent['hours'], self.MAX_DURATIONS, duplicates='drop')
			perEvent['hours'] = perEvent.groupby(groups, observed=True)['hours'].transform('max')
		byLength = perEvent.groupby('hours')['rate'].sum()
		total = float(byLength.sum())
		return [int(h) for h in byLength.index], [float(r / total) for r in byLength], total

	def sizeRow(self, m):
		if not self.installed():
			raise Exception('REopt is not installed; run omf.solvers.reopt_jl.install_reopt_jl() once')
		from omf.solvers import reopt_jl
		feeder, p = self.evaluator.feeder, m.params
		loads = sorted(m.servedLoads(self.evaluator.customers))
		hours, shares, perYear = self.outages(m, loads)
		if not loads or not hours:
			raise Exception('no sustained outage interrupts its loads in the baseline')
		demand = pd.Series([sum(feeder.loadKw(l, h) for l in loads) for h in range(8760)])
		peak, average = float(demand.max()), float(demand.mean())
		# REopt tries every outage length from each start: the hour of the loads' peak in each quarter of the year, moved
		# back by half the longest outage so that the outage straddles the peak (as MicrogridUP places its outage).
		quarters = demand.groupby(demand.index // 2190).idxmax()
		starts = sorted({int(min(max(1, hour + 1 - max(hours) // 2), 8760 - max(hours))) for hour in quarters})
		coords = [xy for xy in feeder.coords.values() if abs(xy[0]) <= 180 and abs(xy[1]) <= 90]
		def cost(kind, key):
			return self.costs.get(kind, {}).get(key, 0.0)
		limits = {'gen': _float(p.get('max_gen_kw'), 1.5 * peak), 'battKw': _float(p.get('max_batt_kw'), 1.5 * peak), 'battKwh': _float(p.get('max_batt_kwh'), 24 * average),
			'solar': _float(p.get('max_solar_kw'), 0.0)}
		prices = {'gen': _float(p.get('gen_cost_per_kw'), cost('generator', 'unit_cost')), 'battKwh': _float(p.get('batt_cost_per_kwh'), cost('battery', 'unit_cost')),
			'battKw': _float(p.get('batt_cost_per_kw'), 0.0), 'solar': _float(p.get('solar_cost_per_kw'), cost('solar', 'unit_cost'))}
		fuel = _float(p.get('fuel_gal'), 24 * peak * self.evaluator.backup.settings['generatorGalPerKwh'])
		# The value of lost load: the row's own, else the Value of Lost Load input when that is the cost model in use, else
		# what the cost model in use charges these loads per kWh on average.
		implied = 'voll' not in str(self.evaluator.costModel.name).split('+')
		voll = _float(p.get('voll'), self.impliedValue(m, loads) if implied else self.valueOfLostLoad)
		scenario = {
			'Site': {'latitude': float(np.mean([xy[1] for xy in coords])) if coords else 39.78, 'longitude': float(np.mean([xy[0] for xy in coords])) if coords else -89.65},
			'ElectricLoad': {'loads_kw': demand.round(4).tolist(), 'critical_load_fraction': 1.0, 'year': 2017},
			'ElectricTariff': {'blended_annual_energy_rate': _float(p.get('energy_rate'), 0.1), 'blended_annual_demand_rate': _float(p.get('demand_rate'), 0.0)},
			'ElectricUtility': {'outage_start_time_steps': starts, 'outage_durations': hours, 'outage_probabilities': shares},
			'Financial': {'value_of_lost_load_per_kwh': voll * perYear, 'analysis_years': int(round(self.evaluator.analysisYears)), 'offtaker_discount_rate_fraction': self.evaluator.discountRate,
				'owner_discount_rate_fraction': self.evaluator.discountRate, 'offtaker_tax_rate_fraction': 0.0, 'owner_tax_rate_fraction': 0.0, 'microgrid_upgrade_cost_fraction': 0.0},
		}
		if limits['gen'] > 0:
			scenario['Generator'] = {'installed_cost_per_kw': prices['gen'], 'only_runs_during_grid_outage': True, 'fuel_avail_gal': fuel, 'max_kw': limits['gen'],
				'min_turn_down_fraction': _float(p.get('min_turndown'), 0.0), 'macrs_option_years': 0, 'federal_itc_fraction': 0.0}
		if limits['battKw'] > 0 and limits['battKwh'] > 0:
			scenario['ElectricStorage'] = {'installed_cost_per_kw': prices['battKw'], 'installed_cost_per_kwh': prices['battKwh'], 'max_kw': limits['battKw'], 'max_kwh': limits['battKwh'],
				'total_itc_fraction': 0.0, 'macrs_option_years': 0, 'soc_min_fraction': _float(p.get('soc_min'), 0.2)}
		if limits['solar'] > 0:
			scenario['PV'] = {'installed_cost_per_kw': prices['solar'], 'max_kw': limits['solar'], 'federal_itc_fraction': 0.0, 'macrs_option_years': 0}
		runDir = self.workDir / f'reopt_{_slug(m.candidate)}'
		shutil.rmtree(runDir, ignore_errors=True)
		runDir.mkdir(parents=True)
		with open(runDir / 'reopt_inputs.json', 'w') as f:
			json.dump(scenario, f)
		reopt_jl.run_reopt_jl(str(runDir), inputFile='reopt_inputs.json', max_runtime_s=self.maxRuntimeSeconds)
		if not (runDir / 'results.json').is_file():
			raise Exception(f'REopt wrote no results; see {runDir.name}')
		with open(runDir / 'results.json') as f:
			solved = json.load(f)
		def size(section, key):
			return max(0.0, round(_float(solved.get(section, {}).get(key), 0.0), 2))
		rows, common = [], {k: v for k, v in p.items() if k in ('serves', 'island', 'use_existing', 'bus', 'fail_to_start', 'mttf_hours')}
		note = (f'Sized by REopt for {perYear:.2f} outages a year of {", ".join(f"{h} h ({s:.0%})" for h, s in zip(hours, shares))} at ${voll:,.2f}/kWh'
			f'{" (what the cost model charges these loads on average)" if implied and "voll" not in p else ""}; loads peak {peak:,.1f} kW, average {average:,.1f} kW.')
		def add(kind, params, unitCost, life):
			row = BackupDER(m.candidate, kind, m.names, {**common, **{k: f'{v:g}' for k, v in params.items()}}, unitCost, m.fixedCost if not rows else 0.0,
				life, feeder, self.warnings, settings=m.settings)
			row.notes.append(note)
			rows.append(row)
			return row
		if size('Generator', 'size_kw') > 0:
			add('generator', {'kw': size('Generator', 'size_kw'), 'fuel_gal': fuel, 'min_turndown': _float(p.get('min_turndown'), 0.0)}, prices['gen'], self.costs.get('generator', {}).get('life_years', 20))
		if size('ElectricStorage', 'size_kwh') > 0 and size('ElectricStorage', 'size_kw') > 0:
			battery = add('battery', {'kw': size('ElectricStorage', 'size_kw'), 'kwh': size('ElectricStorage', 'size_kwh'), 'soc_min': _float(p.get('soc_min'), 0.2)}, prices['battKwh'],
				self.costs.get('battery', {}).get('life_years', 12))
			battery.fixedCost += prices['battKw'] * size('ElectricStorage', 'size_kw')
		if size('PV', 'size_kw') > 0:
			solar = add('solar', {'kw': size('PV', 'size_kw')}, prices['solar'], self.costs.get('solar', {}).get('life_years', 25))
			factors = solved.get('PV', {}).get('production_factor_series') or []
			if len(factors) == 8760:
				solar.shape = lambda label, factors=factors: {'mult': np.array(factors, dtype=float), 'hours': 1.0, 'actual': False, 'label': label}
		if not rows:
			m.sized = 'REopt sized nothing: no backup system is worth its cost at this value of lost load. ' + note
			m.fixedCost = 0.0
			return [m]
		return rows


class MILPSearch(Optimizer):
	''' The hook for a mixed-integer solver: writes the circuit, the outage scenarios and the candidates as an LPNORM file,
	the format LANL's RDT and PowerModelsDistributionRDT read, and proposes nothing. Solving it is left to those tools; a
	design they return can be typed in as a candidate and scored here. Quantities are in the units RDT expects (MW, and line
	lengths in the units of their line codes); PowerModelsDistributionRDT needs them per-unitized first. The scenarios carry
	two keys RDT ignores, weight (outages a year) and duration (hours). OpenDSS circuits only. '''
	name = 'milp export'

	def __init__(self, evaluator, path, settings=None):
		self.evaluator = evaluator
		self.path = Path(path)
		self.settings = settings or {}
		self.written = False

	def propose(self, candidates, results):
		if not self.written:
			with open(self.path, 'w') as f:
				json.dump(self.export(candidates), f, indent=1)
			self.written = True
		return []

	@staticmethod
	def phases(busField, count=None):
		''' [has phase A, B, C] from a bus with nodes ('bus.1.3' -> [True, False, True]); all of the first `count` when none are named. '''
		nodes = [int(n) for n in str(busField).split('.')[1:] if n.isdigit() and 1 <= int(n) <= 3]
		if not nodes:
			nodes = list(range(1, int(_float(count, 3)) + 1))
		return [k in nodes for k in (1, 2, 3)]

	@staticmethod
	def matrix(text, size):
		''' An OpenDSS matrix '[a,b|c,d]' as a 3 x 3 list, padded with zeros; lower-triangle input is mirrored. '''
		rows = [[_float(x, 0.0) for x in re.split(r'[\s,]+', row.strip()) if x] for row in str(text).strip('[]()"\' ').split('|')]
		full = np.zeros((3, 3))
		for i, row in enumerate(rows[:3]):
			for j, value in enumerate(row[:3]):
				full[i, j] = value
				if j < i and len(rows[j]) <= i:
					full[j, i] = value
		return full.round(8).tolist()

	def export(self, candidates):
		evaluator = self.evaluator
		feeder, customers = evaluator.feeder, evaluator.customers
		if feeder.kind != 'dss':
			raise Exception('The LPNORM export needs an OpenDSS circuit.')
		s = self.settings
		lineCodes, codeIndex = [], {}
		for ob in feeder.tree:
			full = str(ob.get('object', '')).lower()
			if ob.get('!CMD') == 'new' and full.startswith('linecode.') and 'rmatrix' in ob:
				codeIndex[full.split('.', 1)[1]] = len(lineCodes)
				lineCodes.append({'line_code': len(lineCodes), 'num_phases': int(_float(ob.get('nphases'), 3)), 'rmatrix': self.matrix(ob['rmatrix'], 3),
					'xmatrix': self.matrix(ob.get('xmatrix', ''), 3), 'units': str(ob.get('units', 'none')).lower()})
		# Transformers and lines without a line code get a small impedance so that they carry power without a voltage drop.
		codeIndex[''] = len(lineCodes)
		lineCodes.append({'line_code': len(lineCodes), 'num_phases': 3, 'rmatrix': (np.eye(3) * 1e-4).tolist(), 'xmatrix': (np.eye(3) * 1e-4).tolist(), 'units': 'none'})
		hardenable, switchable, newLines, newGenerators = {}, {}, [], []
		for portfolio in candidates:
			for m in portfolio.mitigations:
				if isinstance(m, LineWork):
					for full in m.elements:
						hardenable[full] = hardenable.get(full, 0.0) + m.unitCost * feeder.lengthFeet(full) + m.fixedCost / max(1, len(m.elements))
				elif isinstance(m, (ProtectiveDevice, Automation)):
					for full in m.elements:
						switchable[full] = m.capex() / max(1, len(m.elements))
				elif isinstance(m, TieSwitch):
					newLines.append(m)
				elif isinstance(m, BackupDER) and m.kind == 'generator':
					newGenerators.append(m)
		lines = []
		for full, el in sorted(feeder.elements.items()):
			if len(el['vertices']) < 2:
				continue
			code = lineCodes[codeIndex.get(el['linecode'], codeIndex[''])]
			hasPhase = self.phases(el['ob'].get('bus1', _dssList(el['ob'].get('buses', ''))[0] if el['type'] == 'transformer' else ''), el['ob'].get('phases'))
			lines.append({'id': el['name'], 'node1_id': el['vertices'][0], 'node2_id': el['vertices'][1], 'has_phase': hasPhase, 'num_phases': sum(hasPhase),
				'length': round(el['length_ft'] / UNITS_TO_FEET.get(code['units'], 1.0), 6) if el['type'] == 'line' else 1.0, 'line_code': code['line_code'],
				'is_transformer': el['type'] == 'transformer', 'capacity': round(_float(el['ob'].get('normamps'), 400.0) * 12.47 * math.sqrt(3) / 1000.0, 3),
				'has_switch': full in feeder.devices, 'is_new': False, 'enabled': full in feeder.up,
				'can_harden': full in hardenable, 'harden_cost': round(hardenable.get(full, 0.0), 2),
				'can_add_switch': full in switchable, 'switch_cost': round(switchable.get(full, 0.0), 2)})
		for m in newLines:
			lines.append({'id': f'tie_{m.vertices[0]}_{m.vertices[1]}', 'node1_id': m.vertices[0], 'node2_id': m.vertices[1], 'has_phase': [True, True, True], 'num_phases': 3,
				'length': round(m.lengthFt / UNITS_TO_FEET.get(lineCodes[0]['units'], 1.0), 6), 'line_code': 0, 'is_transformer': False, 'capacity': 8.6, 'has_switch': True, 'is_new': True,
				'enabled': False, 'can_harden': False, 'harden_cost': 0.0, 'can_add_switch': False, 'switch_cost': 0.0, 'construction_cost': round(m.capex(), 2)})
		vertices = sorted({v for line in lines for v in (line['node1_id'], line['node2_id'])})
		buses = [{'id': v, 'x': feeder.coords.get(v.split('#')[0], (0.0, 0.0))[0], 'y': feeder.coords.get(v.split('#')[0], (0.0, 0.0))[1], 'has_phase': [True, True, True],
			'min_voltage': 0.9, 'max_voltage': 1.1, 'ref_voltage': 1.0} for v in vertices]
		loads = []
		for name, load in sorted(feeder.loads.items()):
			hasPhase = self.phases(load['ob'].get('bus1', load['ob'].get('bus', '')), load['ob'].get('phases'))
			share = 1.0 / max(1, sum(hasPhase))
			loads.append({'id': name, 'node_id': load['vertex'], 'is_critical': customers.isCritical(name), 'has_phase': hasPhase,
				'max_real_phase': [round(load['kw'] / 1000.0 * share, 6) if on else 0.0 for on in hasPhase],
				'max_reactive_phase': [round(_float(load['ob'].get('kvar'), 0.0) / 1000.0 * share, 6) if on else 0.0 for on in hasPhase]})
		generators = [{'id': 'source', 'node_id': feeder.source, 'is_new': False, 'has_phase': [True, True, True], 'max_real_phase': [1e6] * 3, 'max_reactive_phase': [1e6] * 3,
			'microgrid_cost': 0.0, 'microgrid_fixed_cost': 0.0, 'max_microgrid': 0.0}]
		for m in newGenerators:
			vertex = NetworkState(feeder).connection(feeder.loads[sorted(m.served)[0]]['vertex'])[0].split('.')[0] if m.served else feeder.source
			generators.append({'id': f'{_slug(m.candidate)}_gen', 'node_id': _vertex(vertex), 'is_new': True, 'has_phase': [True, True, True], 'max_real_phase': [0.0] * 3, 'max_reactive_phase': [0.0] * 3,
				'microgrid_cost': round(m.unitCost * 1000.0, 2), 'microgrid_fixed_cost': round(m.fixedCost, 2), 'max_microgrid': round(m.quantity() / 1000.0 / 3.0, 6)})
		scenarios = [{'id': str(n + 1), 'event': e.id, 'disable_lines': [feeder.elements[x]['name'] for x in e.elements if x in feeder.elements], 'hardened_disabled_lines': [],
			'weight': round(e.weight, 6), 'duration': round(e.minutes / 60.0, 4)} for n, e in enumerate(ev for ev in evaluator.events if not ev.isMomentary(evaluator.momentaryMinutes))]
		scenarios = [sc for sc in scenarios if sc['disable_lines']]
		return {'buses': buses, 'loads': loads, 'generators': generators, 'line_codes': lineCodes, 'lines': lines, 'scenarios': scenarios,
			'critical_load_met': (s.get('targetCriticalServedPct') or 98.0) / 100.0, 'total_load_met': (s.get('targetLoadServedPct') or 50.0) / 100.0,
			'chance_constraint': 1.0, 'phase_variation': 0.15, 'value_of_lost_load': s.get('valueOfLostLoad', 0.0)}


# ----------------------------------------------------------------------------------------------------------------------
# Suggested candidates, from the outages and the eligibility rules.
# ----------------------------------------------------------------------------------------------------------------------

def suggestCandidates(feeder, customers, events, baseline, effectiveness, costs, discountRate, momentaryMinutes=5.0, limit=12):
	''' Candidate rows worth trying, as a table: for every element that failed, the line work the eligibility rules allow
	for its type and causes, with a first estimate of what it avoids (the baseline cost of that element's outages times the
	effectiveness for each cause); a recloser where two or more momentary faults hit one element; and a backup generator at
	each critical load that loses power, sized 25% above the load's peak with fuel for a day at its average demand. The
	estimates leave out what only the Evaluator can tell (switching, ties, overlaps), so the rows are a starting point: copy
	them into Candidates, or set Suggest Candidates to Evaluate. At most `limit` rows of line work, best estimate first, and
	`limit` of reclosers and generators. '''
	perElement = collections.defaultdict(lambda: collections.defaultdict(float))
	blinks = collections.Counter()
	for event in events:
		if len(event.elements) != 1 or event.element not in feeder.elements:
			continue
		row = baseline.eventRows[event.id]
		perElement[event.element][event.category] += row['weight'] * row['cost']
		if event.isMomentary(momentaryMinutes):
			blinks[event.element] += 1
	rows = []
	def add(kind, element, params, quantityLabel, capex, estimate, reason):
		cost = costs.get(kind, {})
		annual = capex * _crf(discountRate, cost.get('life_years') or 20)
		rows.append({'candidate': f'Suggested: {kind} {feeder.label(element)}', 'mitigation': kind, 'element': feeder.label(element), 'params': params,
			'unit_cost': cost.get('unit_cost', 0.0), 'fixed_cost': cost.get('fixed_cost', 0.0), 'life_years': cost.get('life_years') or 20, 'quantity': quantityLabel,
			'capex': round(capex, 2), 'annualized_cost': round(annual, 2), 'estimated_avoided_cost': None if estimate is None else round(estimate, 2),
			'estimated_net_benefit': None if estimate is None else round(estimate - annual, 2), 'reason': reason})
	for element, byCategory in perElement.items():
		typ, length = feeder.componentType(element), feeder.lengthFeet(element)
		for kind in LINE_WORK:
			rule = ELIGIBILITY[kind]
			causes = [c for c in byCategory if c in rule['causes'] and byCategory[c] > 0]
			if typ not in rule['components'] or not causes or length <= 0:
				continue
			estimate = sum(byCategory[c] * effectiveness[kind].get(c, 0.0) for c in byCategory)
			cost = costs.get(kind, {})
			add(kind, element, '', f'{length:,.0f} ft', cost.get('unit_cost', 0.0) * length + cost.get('fixed_cost', 0.0), estimate, f'{typ} with {", ".join(sorted(causes))} outages')
		if blinks[element] >= 2 and typ in ELIGIBILITY['recloser']['components']:
			cost = costs.get('recloser', {})
			add('recloser', element, '', '1', cost.get('unit_cost', 0.0) + cost.get('fixed_cost', 0.0), None, f'{blinks[element]} momentary faults')
	for load in customers.critical():
		minutes = baseline.loadMinutes.get(load, 0.0)
		if minutes > 0:
			kw = max(1.0, math.ceil(1.25 * feeder.loads[load]['peak_kw']))
			fuel = math.ceil(24 * feeder.loads[load]['avg_kw'] * 0.0763)
			cost = costs.get('generator', {})
			add('generator', load, f'kw={kw:g} fuel_gal={fuel:g}', f'{kw:g} kW', cost.get('unit_cost', 0.0) * kw + cost.get('fixed_cost', 0.0), None, f'critical load, {minutes:,.0f} minutes a year without power')
	table = pd.DataFrame(rows, columns=['candidate', 'mitigation', 'element', 'params', 'unit_cost', 'fixed_cost', 'life_years', 'quantity', 'capex', 'annualized_cost',
		'estimated_avoided_cost', 'estimated_net_benefit', 'reason'])
	# The best line work by its estimate, then the reclosers and generators, which have none.
	estimated = table[table['estimated_net_benefit'].notna()].sort_values('estimated_net_benefit', ascending=False, kind='stable').head(limit)
	table = pd.concat([estimated, table[table['estimated_net_benefit'].isna()].head(limit)]).reset_index(drop=True)
	# The same rows as candidate table text; pandas quotes any name that holds a comma.
	text = table[['candidate', 'mitigation', 'element', 'params', 'unit_cost', 'fixed_cost', 'life_years']].to_csv(index=False, float_format='%g')
	return table, text


# ----------------------------------------------------------------------------------------------------------------------
# Report: ranking, tables, statistics and the map.
# ----------------------------------------------------------------------------------------------------------------------

RANK_KEYS = ('benefit_cost_ratio', 'net_benefit', 'avoided_cost')

def rankResults(results, by='benefit_cost_ratio'):
	''' The baseline first, then every other Result best first by `by` (benefit/cost ratio, net benefit or avoided cost);
	portfolios without a value (no cost, so no ratio) come last. Returns [(rank, Result)], the baseline with rank 0. '''
	baseline = [r for r in results if r.portfolio.origin == 'baseline']
	others = [r for r in results if r.portfolio.origin != 'baseline']
	table = pd.DataFrame({'value': [r.totals.get(by) for r in others]}, dtype=float)
	order = table.sort_values('value', ascending=False, na_position='last', kind='stable').index
	return [(0, r) for r in baseline] + [(n + 1, others[i]) for n, i in enumerate(order)]

def _summaryRow(rank, result):
	t = result.totals
	row = {'rank': rank, 'portfolio': result.name, 'origin': result.portfolio.origin}
	for key in ('capex', 'annualized_cost', 'outage_cost', 'avoided_cost', 'net_benefit', 'npv'):
		row[key] = round(t[key], 2)
	row['benefit_cost_ratio'] = None if t['benefit_cost_ratio'] is None else round(t['benefit_cost_ratio'], 3)
	row['payback_years'] = None if t['payback_years'] is None else round(t['payback_years'], 1)
	for key in ('saifi', 'saidi', 'caidi', 'maifi', 'saifi_without_major_event_days', 'saidi_without_major_event_days'):
		row[key] = round(t[key], 4)
	row['asai'] = round(t['asai'], 6)
	row['customer_minutes'] = round(t['customer_minutes'], 1)
	row['critical_customer_hours'] = round(t['critical_customer_hours'], 2)
	row['critical_customer_hours_avoided'] = round(t['critical_customer_hours_avoided'], 2)
	row['unserved_kwh'] = round(t['unserved_kwh'], 1)
	for key in ('meetsCriticalServed', 'meetsCriticalServedMisses', 'meetsLoadServed', 'meetsLoadServedMisses', 'meetsSaidi', 'meetsSaifi'):
		row[key] = t.get(key)
	return row

def statistics(events, results, feeder, customers, majorEvents):
	''' Descriptive views of the outages: the baseline's events, customer-minutes and outage cost a year by cause category
	and by component type (with the recorded components' mean age and, for each cause, the mean time since the last
	vegetation trim), a monthly timeline of customer-minutes for every portfolio (recorded outages with a start date; a
	portfolio's line work scales an outage by the share of such outages it leaves), and the major event days. '''
	baseline = results[0]
	table = events.table(feeder)
	rows = pd.DataFrame.from_dict(baseline.eventRows, orient='index')
	table['customer_minutes_per_year'] = (rows['weight'] * rows['customer_minutes']).to_numpy()
	table['outage_cost_per_year'] = (rows['weight'] * rows['cost']).to_numpy()
	table['months_since_trim'] = [(e.start - e.lastTrim).days / 30.44 if e.start is not None and e.lastTrim is not None else np.nan for e in events]
	def breakdown(column):
		grouped = table.groupby(column).agg(events=('event', 'count'), events_per_year=('events_per_year', 'sum'), customer_minutes_per_year=('customer_minutes_per_year', 'sum'),
			outage_cost_per_year=('outage_cost_per_year', 'sum'), mean_component_age_months=('component_age_months', 'mean'), mean_months_since_trim=('months_since_trim', 'mean'))
		grouped = grouped.sort_values('outage_cost_per_year', ascending=False).round(2).reset_index()
		return json.loads(grouped.to_json(orient='records'))
	dated = [e for e in events if e.start is not None]
	timeline = {'months': [], 'series': {}}
	if dated:
		months = pd.period_range(min(e.start for e in dated), max(e.start for e in dated), freq='M')
		timeline['months'] = [str(m) for m in months]
		for result in results:
			perMonth = pd.Series(0.0, index=months)
			for e in dated:
				row = result.eventRows[e.id]
				perMonth[pd.Period(e.start, freq='M')] += row['customer_minutes'] * (row['weight'] / e.weight if e.weight > 0 else 1.0)
			timeline['series'][result.name] = perMonth.round(1).tolist()
	return {'byCause': breakdown('category'), 'byComponent': breakdown('component_type'), 'timeline': timeline,
		'majorEventDays': majorEvents['days'], 'majorEventThreshold': majorEvents['threshold']}

def criticalLoadTable(results, feeder, customers):
	''' One row per critical load: its weight and customers, and the minutes a year it is expected to be without power
	(momentary interruptions included) in every portfolio. '''
	rows = []
	for load in customers.critical():
		row = {'load': feeder.label(load), 'weight': customers.weight(load), 'customers': customers.count(load), 'class': customers.table[load]['class']}
		for result in results:
			mine = result.interruptions[result.interruptions['load'] == load]
			row[result.name] = round(float((mine['minutes'] * mine['events_per_year']).sum()), 2)
		rows.append(row)
	return rows

def extentLabels(event, result, baseline, feeder, customers, momentaryMinutes):
	''' {map object: EXTENT_LABELS value} for one event in one portfolio: every load and its bus, and the failed elements. '''
	base, here = baseline.extent.get(event.id, {}), result.extent.get(event.id, {})
	def label(load):
		before, after = base.get(load, 0.0), here.get(load, 0.0)
		if result is not baseline and before > 0 and after < before - 1e-6:
			return EXTENT_LABELS['saved']
		if after <= 0:
			return EXTENT_LABELS['ok']
		if after <= momentaryMinutes:
			return EXTENT_LABELS['momentary']
		return EXTENT_LABELS['out'] if after >= event.minutes - 1e-6 else EXTENT_LABELS['restored']
	labels = {}
	for vertex, loads in feeder.loadsAtVertex.items():
		# The map draws a bus on top of its loads, so the bus takes the label of its load with the most minutes.
		worst = max(loads, key=lambda l: (here.get(l, 0.0), base.get(l, 0.0)))
		labels[vertex.split('#')[0]] = label(worst)
		for load in loads:
			labels[feeder.label(load)] = label(load)
	for failed in event.elements:
		labels[feeder.label(failed)] = EXTENT_LABELS['failed']
	return labels

def writeMap(modelDir, omdPath, feeder, customers, events, results, portfolios, momentaryMinutes=5.0, eventLimit=30):
	''' The circuit map with its coloring files; the map's "Color circuit" menu switches files and columns.
	- LOAD_COLORING_FILE (colored on load): expected outage minutes per customer-year at every load in the baseline, then the
	  minutes each portfolio avoids; each load's bus carries the customer-weighted average of its loads, because the map
	  draws a load on top of its bus,
	- ELEMENT_COLORING_FILE: customer-minutes a year that faults on each failed element cause in the baseline,
	- SITE_COLORING_FILE: the elements, buses and loads each candidate changes,
	- one extent file per portfolio (extent_<n>_<portfolio>.csv) with one column per outage, for the eventLimit outages with
	  the most customer-minutes: who is on, out (until the repair), restored early (by switching or a tie), momentary, or
	  saved (the portfolio shortens or prevents the interruption), and which element failed. The labels are short because
	  there is one for every load, outage and portfolio.
	Every cell has a value because the map cannot color a column with blank cells. Returns the map page and
	{coloring file: [columns]}. '''
	baseline = results[0]
	loads = sorted(feeder.loads)
	buses = collections.defaultdict(list)
	for load in loads:
		buses[feeder.loads[load]['vertex'].split('#')[0]].append(load)
	names = [feeder.label(l) for l in loads] + sorted(buses)
	def perName(values):
		busValues = [sum(values[l] * customers.count(l) for l in buses[b]) / sum(customers.count(l) for l in buses[b]) for b in sorted(buses)]
		return [round(values[l], 3) for l in loads] + [round(v, 3) for v in busValues]
	base = {l: baseline.loadMinutes.get(l, 0.0) for l in loads}
	byLoad = pd.DataFrame({'name': names, 'Baseline: outage minutes per customer-year': perName(base)})
	for result in results[1:]:
		byLoad[f'{result.name}: minutes avoided per customer-year'] = perName({l: base[l] - result.loadMinutes.get(l, 0.0) for l in loads})
	byElement = pd.DataFrame([{'name': feeder.label(e), 'Baseline: customer-minutes a year from faults here': round(v, 3)}
		for e, v in sorted(baseline.elementCmi.items())], columns=['name', 'Baseline: customer-minutes a year from faults here'])
	sites = collections.defaultdict(list)
	for portfolio in portfolios:
		for m in portfolio.mitigations:
			for name in m.sites():
				_addNote(sites[name], f'{m.kind}: {portfolio.name}')
	bySite = pd.DataFrame([{'name': name, 'Candidate': '; '.join(labels)} for name, labels in sorted(sites.items())], columns=['name', 'Candidate'])
	frames = [(LOAD_COLORING_FILE, byLoad), (ELEMENT_COLORING_FILE, byElement), (SITE_COLORING_FILE, bySite)]
	# Extent files: the outages with the most customer-minutes in the baseline, in that order.
	shown = sorted(events, key=lambda e: -baseline.eventRows[e.id]['customer_minutes'] - baseline.eventRows[e.id]['momentary_customers'] * 1e-6)[:int(eventLimit)]
	if shown:
		legend = {f'legend {label}': label for label in EXTENT_LABELS.values()}
		for n, result in enumerate(results):
			columns = {}
			for event in shown:
				labels = extentLabels(event, result, baseline, feeder, customers, momentaryMinutes)
				title = f'{event.id}: {" + ".join(feeder.label(x) for x in event.elements)} ({event.cause}, {event.minutes:,.0f} min)'
				columns[title] = {**legend, **labels}
			frame = pd.DataFrame(columns).fillna(EXTENT_LABELS['ok']).rename_axis('name').reset_index()
			frames.append((f'extent_{n:02d}_{_slug(result.name)}.csv', frame))
	with open(omdPath) as f:
		omd = json.load(f)
	coloring, columns = {}, {}
	for filename, df in frames:
		if len(df) == 0:
			continue
		df.to_csv(Path(modelDir, filename), index=False)
		coloring[filename] = {'csv': df.to_csv(index=False)}
		columns[filename] = list(df.columns[1:])
	if LOAD_COLORING_FILE in coloring:
		coloring[LOAD_COLORING_FILE]['colorOnLoadColumnIndex'] = '1'
	omd.setdefault('attachments', {})['coloringFiles'] = coloring
	colorOmdPath = Path(modelDir, 'color.omd')
	with open(colorOmdPath, 'w') as f:
		json.dump(omd, f)
	geo.map_omd(str(colorOmdPath), modelDir, open_browser=False, showAddNewObjectsButton=False, showAttachmentsButton=False, showAddGeojsonButton=False)
	return Path(modelDir, 'geoJson_offline.html').read_text(), columns


# ----------------------------------------------------------------------------------------------------------------------
# Model run.
# ----------------------------------------------------------------------------------------------------------------------

def readCircuit(omdPath):
	''' The circuit in an .omd as (tree, kind): an OpenDSS tree (a list) for circuits that came from OpenDSS, else the
	GridLAB-D tree (a dict) as the file holds it. '''
	with open(omdPath) as f:
		raw = json.load(f).get('tree', {})
	fromDss = any(str(ob.get('object', '')) in ('!CMD', 'circuit') or str(ob.get('object', '')).startswith('!') for ob in raw.values() if isinstance(ob, dict))
	if fromDss:
		return dssConvert.omdToTree(str(omdPath)), 'dss'
	return raw, 'gridlabd'

def buildEngine(p, feeder, customers, modelDir, warnings):
	''' The extent engine the inputs ask for: protection zones or downstream only, with or without the power-flow check
	(OpenDSS circuits only), wrapped in the record engine when recorded meters are to be used. '''
	manual, momentary = p['manualSwitchingMinutes'], p['momentaryMinutes']
	useProtection = p['extentMethod'] == 'zones'
	powerFlow = p['powerFlowCheck'] == 'yes'
	if powerFlow and feeder.kind != 'dss':
		warnings.append('Restorations are not checked with power flow: that needs an OpenDSS circuit, and this one is GridLAB-D.')
		powerFlow = False
	if powerFlow:
		engine = PowerFlowExtent(feeder, modelDir, manual, useProtection, momentary, p['minRestoredPu'], p['maxLoadingPct'])
	else:
		engine = ZoneExtent(feeder, manual, useProtection, momentary)
	if p['useRecordedMeters'] == 'yes':
		engine = RecordExtent(engine, customers)
	return engine

def buildCostModel(p, customers, feeder):
	''' The customers' cost (damage function or value of lost load) plus the utility's, plus the price on critical loads'
	time when there is one. '''
	summer = [int(m) for m in _parseNames(p['summerMonths']) if m.isdigit() and 1 <= int(m) <= 12]
	customer = LostLoadValue(p['valueOfLostLoad'], feeder) if p['costModel'] == 'voll' else DamageFunction(customers, p['damageDollarMultiplier'], p['largeCustomerKw'], summer)
	utility = UtilityCost(feeder, p['utilityMarginPerKwh'], p['crewCostPerHour'], p['partsCostPerEvent'], p['momentaryMinutes'])
	critical = CriticalLoadValue(customers, p['criticalHourValue']) if p['criticalHourValue'] > 0 else None
	return CombinedCost([customer, utility, critical])

def work(modelDir, inputDict):
	''' Run the model in its directory. '''
	modelDir = str(modelDir)
	warnings = []
	# Inputs first: typed, within their bounds.
	p = readInputs(inputDict)
	# Circuit: the OMD from the feeder editor. OpenDSS circuits are also flattened to circuit.dss.
	feederName = [x for x in os.listdir(modelDir) if x.endswith('.omd') and x != 'color.omd'][0][:-4]
	inputDict['feederName1'] = feederName
	omdPath = Path(modelDir, feederName + '.omd')
	try:
		tree, kind = readCircuit(omdPath)
	except Exception as e:
		raise Exception(f'The circuit could not be read as an OpenDSS or GridLAB-D circuit. ({e})')
	feeder = Feeder(tree, p['protectiveDevices'], warnings, p['serviceTransformerKv'], p['undergroundKeywords'], readLoadData(Path(modelDir, p['loadDataFileName'])))
	feeder.validate()
	if kind == 'dss':
		dssConvert.treeToDss(tree, str(Path(modelDir, 'circuit.dss')))
	inputDict['loadNames'] = ','.join(feeder.label(name) for name in sorted(feeder.loads))
	# Customers and events.
	customers = Customers(feeder, Path(modelDir, p['customersFileName']), p['criticalLoads'], p['avgCustomerKw'], warnings)
	sources = [HistoryRecord(Path(modelDir, p['outageHistoryFileName']), p['recordYears']), DeclaredScenario(p['declaredScenarios'], NriRates(p['censusTract'], feeder)), RateModel(p['failureRates'])]
	events = EventSet.fromSources(sources, feeder, warnings)
	if len(events) == 0:
		raise Exception('No outage events: upload an outage history, declare scenarios, or set failure rates. ' + ' '.join(warnings))
	bySource = collections.Counter(e.source for e in events)
	if bySource[HistoryRecord.name] and bySource[RateModel.name]:
		warnings.append('The outage history and the failure rates are added together; the rates should cover only outages that the history leaves out.')
	# Candidates, engine, costs.
	settings = {key: p[key] for key in ('momentaryMinutes', 'generatorGalPerKwh', 'batteryEfficiency', 'generatorFailToStart', 'generatorMttfHours', 'existingFuelHours',
		'targetCriticalServedPct', 'targetLoadServedPct', 'targetSaidi', 'targetSaifi', 'valueOfLostLoad')}
	effectiveness = parseEffectiveness(p['effectiveness'], warnings)
	costs = parseCosts(p['defaultCosts'], warnings)
	candidates = parseCandidates(p['candidates'], feeder, effectiveness, warnings, costs, settings)
	engine = buildEngine(p, feeder, customers, modelDir, warnings)
	costModel = buildCostModel(p, customers, feeder)
	evaluator = Evaluator(feeder, customers, events, engine, costModel, p['discountRate'], p['analysisYears'], settings)
	baseline = evaluator.baseline()
	if p['extentMethod'] == 'zones':
		atSource = [e.id for e in events if baseline.eventRows[e.id]['device'] == 'source' and any(x in feeder.elements for x in e.elements)]
		if atSource:
			warnings.append(f'{len(atSource)} of {len(events)} outages are cleared at the source because no protective device sits between the failed element and the source, so each '
				f'interrupts every load ({", ".join(atSource[:5])}{", ..." if len(atSource) > 5 else ""}). List the circuit\'s breakers, reclosers and fuses under Protective Devices.')
	# Sizing, suggestions, then the search.
	sizer = REoptMultiOutage(evaluator, modelDir, costs, p['valueOfLostLoad'], warnings)
	candidates = [sizer.size(c) if any(isinstance(m, SizedDER) for m in c.mitigations) else c for c in candidates]
	suggestions = {'rows': [], 'text': ''}
	if p['suggestCandidates'] != 'none':
		table, text = suggestCandidates(feeder, customers, events, baseline, effectiveness, costs, p['discountRate'], p['momentaryMinutes'])
		suggestions = {'rows': json.loads(table.to_json(orient='records')), 'text': text}
		if p['suggestCandidates'] == 'evaluate':
			taken = {c.name for c in candidates}
			candidates += [c for c in parseCandidates(text, feeder, effectiveness, warnings, costs, settings, origin='suggested') if c.name not in taken]
	results, _ = search(ManualChoice(), evaluator, candidates)
	greedySteps = []
	if p['searchMode'] == 'greedy' and candidates:
		greedyResults, greedySteps = search(GreedySearch(p['budget']), evaluator, candidates)
		results += greedyResults
	if p['exportLpnorm'] == 'yes':
		try:
			search(MILPSearch(evaluator, Path(modelDir, 'lpnorm_export.json'), settings), evaluator, candidates)
		except Exception as e:
			warnings.append(f'The LPNORM export was not written: {e}')
	ranked = rankResults([baseline] + results, p['rankBy'])
	allResults = [result for _, result in ranked]
	for result in allResults:
		for note in dict.fromkeys(result.notes):
			_addNote(warnings, f'{result.name}: {note}')
	# Tables.
	summary = [_summaryRow(rank, result) for rank, result in ranked]
	mitigationRows = [m.row(evaluator.discountRate) for c in candidates for m in c.mitigations]
	eventTable = json.loads(events.table(feeder).to_json(orient='records'))
	eventRows = []
	for row, event in zip(eventTable, events):
		row['results'] = {result.name: {k: (round(v, 4) if isinstance(v, float) else v) for k, v in result.eventRows[event.id].items()} for result in allResults}
		eventRows.append(row)
	backups, seen = [], set()
	for candidate in candidates:
		for system in candidate.state(feeder).backups:
			if system.key not in seen:
				seen.add(system.key)
				backups.append(evaluator.backup.sweep(system, evaluator.servedLoads(system)))
	for sweep in backups:
		if sweep['notes']:
			_addNote(warnings, f'{sweep["candidate"]}: {sweep["notes"]}')
	zones = feeder.zones(feeder.devices, customers)
	stats = statistics(events, allResults, feeder, customers, evaluator.majorEvents)
	if stats['majorEventDays'] and (p['recordYears'] or 0) < 5:
		warnings.append('Major event days are found with IEEE 1366\'s 2.5 beta method, which is meant for five years of daily SAIDI; this record is shorter, so treat them as indicative.')
	criticalLoads = criticalLoadTable(allResults, feeder, customers)
	# Files.
	pd.DataFrame(summary).to_csv(Path(modelDir, 'results_portfolios.csv'), index=False)
	pd.DataFrame(mitigationRows).to_csv(Path(modelDir, 'results_mitigations.csv'), index=False)
	flat = []
	for row in eventRows:
		base = {k: v for k, v in row.items() if k != 'results'}
		for name, values in row['results'].items():
			flat.append({**base, 'portfolio': name, **{k: (json.dumps(v) if isinstance(v, dict) else v) for k, v in values.items()}})
	pd.DataFrame(flat).to_csv(Path(modelDir, 'results_events.csv'), index=False)
	pd.DataFrame(criticalLoads).to_csv(Path(modelDir, 'results_critical_loads.csv'), index=False)
	zones.to_csv(Path(modelDir, 'results_zones.csv'), index=False)
	baseline.interruptions.assign(load=baseline.interruptions['load'].map(feeder.label)).to_csv(Path(modelDir, 'results_interruptions_baseline.csv'), index=False)
	if kind == 'dss':
		for n, candidate in enumerate(candidates):
			try:
				dssConvert.treeToDss(candidate.state(feeder).circuitTree(), str(Path(modelDir, f'circuit_{n + 1:02d}_{_slug(candidate.name)}.dss')))
			except Exception as e:
				warnings.append(f'{candidate.name}: its circuit was not written ({e}).')
	mapHtml, mapColumns = writeMap(modelDir, omdPath, feeder, customers, events, allResults, candidates, p['momentaryMinutes'], p['mapEventLimit'])
	return {
		'summary': summary,
		'mitigations': mitigationRows,
		'events': eventRows,
		'portfolioNames': [r.name for r in allResults],
		'greedySteps': greedySteps,
		'zones': json.loads(zones.to_json(orient='records')),
		'criticalLoadTable': criticalLoads,
		'backups': backups,
		'statistics': stats,
		'suggestions': suggestions,
		'warnings': warnings,
		'mapHtml': mapHtml,
		'mapColumns': mapColumns,
		'settings': {'circuit': kind, 'extentEngine': engine.name, 'costModel': costModel.name, 'customers': customers.total, 'loads': len(feeder.loads),
			'criticalLoads': [feeder.label(l) for l in customers.critical()], 'events': len(events), 'eventsPerYear': round(events.perYear(), 3),
			'damageDollarMultiplier': p['damageDollarMultiplier'], 'momentaryMinutes': p['momentaryMinutes'], 'rankBy': p['rankBy'],
			'targets': {key: p[key] for key in ('targetCriticalServedPct', 'targetLoadServedPct', 'targetSaidi', 'targetSaifi')}},
	}

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs())
	try:
		testDir = Path(omf.omfDir, 'static', 'testFiles', 'outageResilience')
		shutil.copyfile(Path(omf.omfDir, 'static', 'publicFeeders', DEFAULT_FEEDER + '.omd'), Path(modelDir, DEFAULT_FEEDER + '.omd'))
		shutil.copyfile(testDir / DEFAULT_HISTORY, Path(modelDir, DEFAULT_HISTORY))
		shutil.copyfile(testDir / DEFAULT_CUSTOMERS, Path(modelDir, DEFAULT_CUSTOMERS))
		# No hourly load data by default: an empty file stands for none.
		Path(modelDir, DEFAULT_LOAD_DATA).write_text('')
		# The circuit's load names, for the critical load list on the page; every run refreshes them.
		inputs = defaultInputs()
		tree, _ = readCircuit(Path(modelDir, DEFAULT_FEEDER + '.omd'))
		feeder = Feeder(tree, '')
		inputs['loadNames'] = ','.join(feeder.label(name) for name in sorted(feeder.loads))
		with open(Path(modelDir, 'allInputData.json')) as f:
			inputs['created'] = json.load(f).get('created', '')
		with open(Path(modelDir, 'allInputData.json'), 'w') as f:
			json.dump(inputs, f, indent=4)
	except Exception:
		return False
	return creationCode


# ----------------------------------------------------------------------------------------------------------------------
# Test data.
# ----------------------------------------------------------------------------------------------------------------------

def _deadLoads(feeder, runner, elementsOut):
	''' Loads that OpenDSS leaves without voltage when the given elements are switched out: the circuit is solved with
	them open, and a load is dead when every phase of its bus is below 0.05 per unit (or its bus is not in the
	solution). This is newResDist's power-flow review, used here to check the topology code against the solver. '''
	tree = copy.deepcopy(feeder.tree) + [{'!CMD': 'open', 'object': full, 'term': '1'} for full in elementsOut]
	volts, _ = runner.run(tree, 'deadcheck_' + _slug('_'.join(elementsOut)))
	slots = sum(1 for c in volts.columns if c.startswith('Node'))
	live = pd.concat([pd.to_numeric(volts[f'pu{k}'], errors='coerce').where(pd.to_numeric(volts[f'Node{k}'], errors='coerce') > 0) for k in range(1, slots + 1)], axis=1).max(axis=1)
	energized = set(volts['Bus'].astype(str).str.strip().str.lower()[(live.fillna(0.0) >= 0.05).to_numpy()])
	return sorted(name for name, load in feeder.loads.items() if load['vertex'].split('#')[0] not in energized)

def _writeTestData(seed=7):
	''' Regenerate static/testFiles/outageResilience/{outage_history.csv, customers.csv} for the bundled iowa240 feeder.
	Usage: python -c "from omf.models import outageResilience; outageResilience._writeTestData()"
	Defaults: seed 7. The history is synthetic, three years (2023-2025) shaped to exercise the design deck's user stories:
	tree contacts on feeder 3's overhead branch l_3030_3035 to l_3038_3039, three weather outages on l_2026_2027, short faults
	on l_3030_3040, feeder 2 trunk faults upstream of cb_202, plus animal, equipment, vehicle and unknown outages elsewhere.
	The record is made without the model's extent engine, so that tests against it mean something: the device that
	operated is the last protective device of DEFAULT_DEVICES on networkx's shortest path from the source to the failed
	element (the last reclosing one for faults of five minutes or less), and the meters affected are the loads OpenDSS
	leaves without voltage when that device opens, less about one in twenty, which a real record would also miss. '''
	rng = random.Random(seed)
	unreported = random.Random(seed + 1)
	testDir = Path(omf.omfDir, 'static', 'testFiles', 'outageResilience')
	testDir.mkdir(parents=True, exist_ok=True)
	workDir = Path(tempfile.mkdtemp(prefix='outageResilience_data_'))
	tree = dssConvert.omdToTree(str(Path(omf.omfDir, 'static', 'publicFeeders', DEFAULT_FEEDER + '.omd')))
	feeder = Feeder(tree, DEFAULT_DEVICES)
	runner = PowerFlowExtent(feeder, workDir)
	graph = nx.MultiGraph()
	for full, el in feeder.elements.items():
		if el['enabled'] and len(el['vertices']) >= 2:
			graph.add_edge(el['vertices'][0], el['vertices'][1], key=full)
	def operated(failed, kinds):
		path = nx.shortest_path(graph, feeder.source, feeder.elements[failed]['vertices'][0])
		if feeder.elements[failed]['vertices'][1] not in path:
			path = path + [feeder.elements[failed]['vertices'][1]]
		edges = [key for a, b in zip(path, path[1:]) for key in graph[a][b]]
		devices = [key for key in edges if feeder.devices.get(key) in kinds]
		return devices[-1] if devices else None
	transformers = sorted(f for f, el in feeder.elements.items() if el['type'] == 'transformer' and feeder.loadsBelowElement(f) and 'sub' not in f and 'reg' not in f)
	ugLines = sorted(f for f in feeder.elements if feeder.componentType(f) == 'underground_line' and f in feeder.up and feeder.loadsBelowElement(f))
	ohLines = sorted(f for f in feeder.elements if feeder.componentType(f) == 'overhead_line' and f in feeder.up and feeder.loadsBelowElement(f))
	plan = [('line.l_3030_3035', 'tree contact', (90, 240)), ('line.l_3035_3036', 'tree branch on line', (90, 240)),
		('line.l_3036_3037', 'tree contact', (90, 240)), ('line.l_3037_3038', 'vegetation', (60, 180)), ('line.l_3038_3039', 'tree fell on line', (120, 300)),
		('line.l_2026_2027', 'wind', (180, 600)), ('line.l_2026_2027', 'ice storm', (240, 720)), ('line.l_2026_2027', 'wind', (180, 480)),
		('line.l_3030_3040', 'tree branch contact', (1, 4)), ('line.l_3030_3040', 'wind gust', (1, 4)), ('line.l_3030_3040', 'tree branch contact', (1, 4)),
		('line.l_3030_3040', 'wind gust', (1, 4)), ('line.l_3030_3040', 'lightning', (1, 4)),
		('line.l_2003_2004', 'lightning', (120, 360)), ('line.l_2004_2005', 'wind', (120, 300)),
		(rng.choice(transformers), 'squirrel', (45, 120)), (rng.choice(transformers), 'squirrel', (45, 120)),
		(rng.choice(transformers), 'bird', (45, 120)), (rng.choice(transformers), 'animal contact', (45, 120)),
		(rng.choice(ugLines), 'cable failure', (240, 720)), (rng.choice(ugLines), 'equipment failure', (240, 600)),
		(rng.choice(transformers), 'equipment failure', (180, 360)),
		('line.l_1005_1006', 'vehicle hit pole', (120, 300)),
		(rng.choice(ohLines), 'unknown', (60, 120)), (rng.choice(ohLines), 'unknown', (60, 120))]
	rows, dead = [], {}
	for i, (element, cause, (lo, hi)) in enumerate(plan):
		start = datetime.datetime(2023, 1, 1) + datetime.timedelta(minutes=rng.randint(0, 3 * 365 * 24 * 60 - 1))
		minutes = rng.uniform(lo, hi)
		device = operated(element, RECLOSING_DEVICES if minutes <= 5 else PROTECTIVE_DEVICES)
		if device not in dead:
			dead[device] = _deadLoads(feeder, runner, [device]) if device else sorted(feeder.loads)
		interrupted = [load for load in dead[device] if minutes <= 5 or unreported.random() >= 0.05]
		up = feeder.up.get(element)
		lon, lat = feeder.coords.get(up.split('#')[0], ('', '')) if up else ('', '')
		rows.append({
			'outage_id': i + 1,
			'component_name': feeder.elements[element]['name'],
			'component_type': feeder.componentType(element),
			'component_location': f'{lat} {lon}'.strip(),
			'component_age': rng.randint(24, 540),
			'last_vegetation_trim': (start - datetime.timedelta(days=rng.randint(60, 2200))).strftime('%Y-%m-%d'),
			'protective_device': feeder.elements[device]['name'] if device else '',
			'meters_affected': ' '.join(interrupted),
			'time_of_outage_start': start.strftime('%Y-%m-%d %H:%M:%S'),
			'time_of_outage_end': (start + datetime.timedelta(minutes=minutes)).strftime('%Y-%m-%d %H:%M:%S'),
			'cause_of_outage': cause,
		})
	history = pd.DataFrame(rows).sort_values('time_of_outage_start')
	history['outage_id'] = range(1, len(history) + 1)
	history.to_csv(testDir / DEFAULT_HISTORY, index=False)
	# Customers: business types from the restoration model's iowa240 customer file (loads it lacks are residential), one
	# customer per non-residential load, and residential customers in proportion to average demand so that the feeder has
	# about the 1,120 customers published for this test system.
	info = pd.read_csv(Path(omf.omfDir, 'static', 'testFiles', 'restoration', 'customerInfoExample.csv'), dtype=str)
	classes = {str(r['Load Name']).lower(): str(r['Business Type']).lower() for _, r in info.iterrows()}
	residential = [name for name in feeder.loads if classes.get(name, 'residential') == 'residential']
	kwPerCustomer = sum(feeder.loads[name]['avg_kw'] for name in residential) / (1120 - (len(feeder.loads) - len(residential)))
	customerRows = []
	for name in sorted(feeder.loads):
		cls = classes.get(name, 'residential')
		count = max(1, round(feeder.loads[name]['avg_kw'] / kwPerCustomer)) if cls == 'residential' else 1
		customerRows.append({'load_name': name, 'customers': count, 'customer_class': cls})
	pd.DataFrame(customerRows).to_csv(testDir / DEFAULT_CUSTOMERS, index=False)
	shutil.rmtree(workDir, ignore_errors=True)
	return testDir


# ----------------------------------------------------------------------------------------------------------------------
# Tests.
# ----------------------------------------------------------------------------------------------------------------------

def _testInputs():
	''' The input registry: defaults read back as typed values, bounds and choices are enforced, the form has every input. '''
	p = readInputs(defaultInputs())
	assert p['manualSwitchingMinutes'] == 60.0 and p['budget'] is None and p['momentaryMinutes'] == 5.0 and p['extentMethod'] == 'zones'
	assert p['outageHistoryFileName'] == DEFAULT_HISTORY and p['targetSaidi'] is None
	for key, value in (('discountRate', '0.9'), ('discountRate', 'seven'), ('momentaryMinutes', ''), ('extentMethod', 'magic'), ('minRestoredPu', '1.2')):
		try:
			readInputs({**defaultInputs(), key: value})
		except Exception as e:
			assert INPUT_BY_KEY[key]['label'] in str(e), e
		else:
			raise AssertionError(f'{key}={value} should have been refused')
	assert readInputs({**defaultInputs(), 'manualSwitchingMinutes': ''})['manualSwitchingMinutes'] is None
	form = _formHtml()
	for entry in INPUTS:
		name = entry['key'] + ('FileName' if entry['kind'] == 'file' else '')
		assert f"'{name}'" in form or f'name="{name}"' in form, name
	assert '<!-- REGISTRY INPUTS -->' not in template.render(allInputDataDict=defaultInputs(), allOutputDataDict=None, modelStatus='stopped', modelName=modelName)

def _testHelpers():
	''' Cause folding by whole words, and meter lists in any format. '''
	expected = {'Tree fell on line': 'vegetation', 'ice storm': 'weather', 'cable failure': 'equipment', 'vehicle hit pole on Elm Street': 'vehicle',
		'transformer winding failure': 'equipment', 'device failure': 'equipment', 'service drop failure': 'equipment', 'animal climbing': 'wildlife',
		'underwater cable fault': 'equipment', 'tree branches': 'vegetation', 'high winds': 'weather', 'squirrels': 'wildlife', 'earthquake': 'flood',
		'planned maintenance': 'scheduled', 'car accident': 'vehicle', 'human error': 'unknown', 'Weather': 'weather'}
	for cause, category in expected.items():
		assert _causeCategory(cause) == category, (cause, _causeCategory(cause))
	assert _causeCategory('device failure', 'Wildlife') == 'wildlife'
	for text in ('a b c', 'a, b, c', 'a;b;c', '[a, b, c]', "['a', 'b', 'c']", '("A" "B" "C")'):
		assert _parseNames(text) == ['a', 'b', 'c'], text
	assert _dssList(['13.8', '0.208']) == ['13.8', '0.208'] and _dssList('[7.9677,0.12,0.12]') == ['7.9677', '0.12', '0.12']
	assert _gldReal('100+20j') == 100 and _gldReal('1500 VA') == 1500 and abs(_gldReal('100+60d') - 50) < 1e-9

def _testFeeder(tree, feeder, customers, workDir):
	''' The circuit reader: topology, devices, zones, selectors, the island finder, load shapes, hourly load data, circuits
	the model cannot use, and generation already in the circuit. '''
	# Every load reachable, three feeders below their breakers, split-bus terminals kept apart.
	assert len(feeder.loads) == 194 and feeder.kind == 'dss', len(feeder.loads)
	assert feeder.source == 'eq_source_bus'
	assert len(feeder.loadsBelowElement('line.cb_101')) == 15 and len(feeder.loadsBelowElement('line.cb_201')) == 44 and len(feeder.loadsBelowElement('line.cb_301')) == 135
	assert feeder.loadsBelowElement('line.cb_102') == []
	assert feeder.devices['line.cb_202'] == 'switch' and feeder.devices['line.cb_301'] == 'breaker' and feeder.devices['line.l_3107_3140'] == 'fuse'
	assert feeder.componentType('line.l_2026_2027') == 'overhead_line' and feeder.componentType('line.l_1001_1002') == 'underground_line'
	assert abs(feeder.lengthFeet('line.l_1001_1002') - 2967) < 1e-6
	assert feeder.clearingElement('line.l_3030_3035', feeder.devices, PROTECTIVE_DEVICES) == 'line.cb_301'
	assert feeder.clearingElement('line.l_3140_3148', feeder.devices, PROTECTIVE_DEVICES) == 'line.l_3107_3140'
	feeder.validate()
	# Zones: the three breakers take out their feeders; every energized line is protected by exactly one device.
	zones = feeder.zones(feeder.devices, customers).set_index('element')
	assert zones.loc['cb_301', 'loads_interrupted'] == 135 and zones.loc['cb_201', 'loads_interrupted'] == 44 and zones.loc['l_3107_3140', 'device'] == 'fuse'
	assert zones['lines_protected'].sum() == sum(1 for full, el in feeder.elements.items() if el['type'] == 'line' and full in feeder.up)
	assert (zones['device'] == 'fuse (service transformers)').sum() == 1 and len(zones) < 15
	# Selectors: everything below a lateral's first span; a box around one bus.
	below = feeder.select('below:l_3107_3140')
	assert below[0] == 'line.l_3107_3140' and 'line.l_3140_3148' in below and 'line.l_3030_3035' not in below
	x, y = feeder.coords['bus3140']
	assert 'line.l_3107_3140' in feeder.select(f'bbox:{x - 1e-6},{y - 1e-6},{x + 1e-6},{y + 1e-6}') and feeder.select('below:nope') == []
	assert feeder.loadsNamed('load_3132') == ['load_3132'] and feeder.loadsNamed(feeder.loads['load_3132']['vertex']) == ['load_3132']
	# The island finder: the smallest part of the tree that holds the civic lateral's critical loads is below one element,
	# and no branch below that element holds them all.
	critical = ['load_3132', 'load_3134', 'load_3135', 'load_3137']
	island = feeder.commonElement(critical)
	assert island is not None and set(critical) <= set(feeder.loadsBelowElement(island)) and set(feeder.loadsBelowElement(island)) <= set(feeder.loadsBelowElement('line.l_3118_3132'))
	assert not any(set(critical) <= set(feeder.loadsBelow(c)) for v in feeder.down[island] for c in feeder.children[v])
	assert feeder.commonElement(['load_1003', 'load_3132']) is None or 'load_2028' in feeder.loadsBelowElement(feeder.commonElement(['load_1003', 'load_3132']))
	# Load shapes: multipliers, actual kW (useactual), minute steps, pmult; nominal kW is 15.29, 6.892 and 4.916.
	shaped = copy.deepcopy(tree)
	shaped[5:5] = [
		{'!CMD': 'new', 'object': 'loadshape.actual', 'npts': '24', 'interval': '1', 'useactual': 'yes', 'mult': '[' + ','.join(['50'] * 24) + ']'},
		{'!CMD': 'new', 'object': 'loadshape.quarter', 'npts': '96', 'minterval': '15', 'mult': '[' + ','.join(['0.5'] * 48 + ['1.0'] * 48) + ']'},
		{'!CMD': 'new', 'object': 'loadshape.pq', 'npts': '24', 'interval': '1', 'pmult': '[' + ','.join(['0.5'] * 24) + ']'}]
	for ob in shaped:
		shape = {'load.load_1003': ('yearly', 'actual'), 'load.load_1004': ('daily', 'quarter'), 'load.load_1005': ('yearly', 'pq')}.get(str(ob.get('object', '')).lower())
		if shape:
			ob[shape[0]] = shape[1]
	shapes = Feeder(shaped, DEFAULT_DEVICES)
	assert shapes.loads['load_1003']['avg_kw'] == 50 and shapes.loadKw('load_1003', 13) == 50
	assert abs(shapes.loads['load_1004']['avg_kw'] - 0.75 * 6.892) < 1e-9 and abs(shapes.loadKw('load_1004', 13) - 6.892) < 1e-9 and abs(shapes.loadKw('load_1004', 3) - 3.446) < 1e-9
	assert abs(shapes.loads['load_1005']['avg_kw'] - 0.5 * 4.916) < 1e-9
	# Hourly load data: the hour column is dropped, unknown loads are reported, listed loads use their column.
	hours = pd.DataFrame({'hour': range(1, 8761), 'LOAD_1003': 20.0, 'load_1004': np.where(np.arange(8760) % 24 < 12, 2.0, 4.0), 'not_a_load': 1.0})
	hours.to_csv(workDir / 'loads.csv', index=False)
	data = readLoadData(workDir / 'loads.csv')
	assert list(data.columns) == ['load_1003', 'load_1004', 'not_a_load'] and readLoadData(workDir / 'missing.csv') is None
	loadWarnings = []
	hourly = Feeder(tree, DEFAULT_DEVICES, loadWarnings, loadData=data)
	assert hourly.loads['load_1003']['avg_kw'] == 20 and hourly.loadKw('load_1004', 13) == 4 and hourly.loads['load_1004']['peak_kw'] == 4 and any('not_a_load' in w for w in loadWarnings)
	assert abs(hourly.loads['load_1005']['avg_kw'] - feeder.loads['load_1005']['avg_kw']) < 1e-12
	hours.iloc[:100].to_csv(workDir / 'short.csv', index=False)
	for bad in ('short.csv',):
		try:
			readLoadData(workDir / bad)
		except Exception as e:
			assert '8760' in str(e)
		else:
			raise AssertionError('a load file with 100 rows should have been refused')
	# Circuits the model cannot trace stop with a message that says why; a load's bus may be spelled "bus"; a tree without
	# a source bus falls back to the high side of the biggest transformer; continuation lines belong to the object above.
	cut = [ob for ob in copy.deepcopy(tree)]
	for ob in cut:
		if str(ob.get('object', '')).lower() in ('line.cb_101', 'line.cb_201', 'line.cb_301'):
			ob['enabled'] = 'false'
	for broken, words in ((Feeder(cut, ''), 'No loads are connected'), (Feeder([ob for ob in tree if not str(ob.get('object', '')).lower().startswith(('line.', 'transformer.'))], ''), 'no lines or transformers')):
		try:
			broken.validate()
		except Exception as e:
			assert words in str(e), e
		else:
			raise AssertionError('a circuit without connected loads should have been refused')
	spelled = copy.deepcopy(tree)
	for ob in spelled:
		if str(ob.get('object', '')).lower() == 'load.load_1003':
			ob['bus'] = ob.pop('bus1')
	assert 'load_1003' in Feeder(spelled, '').loads
	sourceWarnings = []
	headless = Feeder([ob for ob in tree if 'vsource' not in str(ob.get('object', '')).lower() and not str(ob.get('object', '')).lower().startswith('circuit.')], '', sourceWarnings)
	assert headless.source == 'eq_source_bus' and len(headless.loads) == 194 and any('used as the source' in w for w in sourceWarnings)
	continued = []
	for ob in copy.deepcopy(tree):
		if str(ob.get('object', '')).lower() == 'load.load_1003':
			continued += [{k: v for k, v in ob.items() if k != 'kw'}, {'!CMD': '~', 'kw': ob['kw']}]
		else:
			continued.append(ob)
	assert Feeder(continued, '').loads['load_1003']['kw'] == feeder.loads['load_1003']['kw']
	# Generation, solar and storage already in the circuit are read by object class.
	bus = feeder.loads['load_3134']['ob']['bus1']
	existing = copy.deepcopy(tree)
	last = max(i for i, ob in enumerate(existing) if ob.get('!CMD') == 'new')
	existing[last + 1:last + 1] = [
		{'!CMD': 'new', 'object': 'generator.old_diesel', 'bus1': bus, 'kw': '25', 'kv': '0.208', 'phases': '3'},
		{'!CMD': 'new', 'object': 'pvsystem.roof', 'bus1': bus, 'pmpp': '10', 'kva': '12', 'kv': '0.208', 'phases': '3'},
		{'!CMD': 'new', 'object': 'storage.pack', 'bus1': bus, 'kwrated': '5', 'kwhrated': '20', 'kv': '0.208', 'phases': '3', '%stored': '80'}]
	withDer = Feeder(existing, DEFAULT_DEVICES)
	assert sorted((d['type'], d['kw']) for d in withDer.der) == [('battery', 5.0), ('generator', 25.0), ('solar', 10.0)]
	return withDer

def _testGridlabd():
	''' A GridLAB-D feeder with fuses, a recloser and a sectionalizer is read straight from its tree: a fault below a line
	fuse takes out that fuse's loads and nobody else. '''
	path = Path(omf.omfDir, 'static', 'publicFeeders', 'Olin Barre Fault.omd')
	tree, kind = readCircuit(path)
	warnings = []
	feeder = Feeder(tree, '', warnings)
	feeder.validate()
	kinds = collections.Counter(feeder.devices[full] for full in feeder.devices if feeder.elements[full]['type'] == 'line')
	assert kind == 'gridlabd' and feeder.kind == 'gridlabd' and feeder.source == 'burlington' and len(feeder.loads) == 333 and not feeder.unreachable
	assert kinds == {'fuse': 44, 'recloser': 1, 'sectionalizer': 1, 'switch': 10}, kinds
	assert sum(1 for full in feeder.elements if feeder.componentType(full) == 'underground_line') == 93
	assert feeder.label('line.r1203') == 'R1203' and feeder.clearingElement('line.17106', feeder.devices, PROTECTIVE_DEVICES) == 'line.r1203'
	status = ZoneExtent(feeder, 60.0).status(OutageEvent('g', 'line.17106', 120, 'tree', 1.0, 'test'), NetworkState(feeder))
	assert set(status.minutes) == set(feeder.loadsBelowElement('line.r1203')) and len(status.minutes) == 51 and status.device == 'R1203'
	# Meters are named in outage records; a meter stands for the loads that hang on it.
	meter = feeder.loads['62463020586']['vertex']
	assert feeder.loadsNamed(meter) and '62463020586' in feeder.loadsNamed(meter)
	return feeder

def _testProtectedDss():
	''' IEEE 8500 with fuses: the circuit's own Fuse and Relay objects become devices, and a fault below a fuse stays in its
	zone. '''
	tree = dssConvert.dssToTree(str(Path(omf.omfDir, 'solvers', 'opendss', 'ieee8500-unbal_with_fuses.clean.dss')))
	fuses = [str(ob['monitoredobj']).lower() for ob in tree if str(ob.get('object', '')).lower().startswith('fuse.')]
	feeder = Feeder(tree, '')
	feeder.validate()
	assert len(fuses) == 30 and all(feeder.devices.get(f) == 'fuse' for f in fuses) and 'breaker' in feeder.devices.values()
	fuse = max(fuses, key=lambda f: len(feeder.loadsBelowElement(f)))
	inside = next(full for full, el in feeder.elements.items() if el['type'] == 'line' and full in feeder.up and full != fuse and feeder.devices.get(full) is None
		and feeder.clearingElement(full, feeder.devices, PROTECTIVE_DEVICES) == fuse)
	status = ZoneExtent(feeder, None).status(OutageEvent('f', inside, 120, 'tree', 1.0, 'test'), NetworkState(feeder))
	assert set(status.minutes) == set(feeder.loadsBelowElement(fuse)) and 0 < len(status.minutes) < len(feeder.loads)

def _testEvents(feeder, testDir, workDir):
	''' Event sources: the bundled history, the older models' layouts, meters in any format, customer counts, failures that
	happen together, declared scenarios with selectors and National Risk Index rates, and the failure rate table. '''
	warnings = []
	history = HistoryRecord(testDir / DEFAULT_HISTORY, 3.0).events(feeder, warnings)
	assert len(history) == 25 and all(abs(e.weight - 1 / 3) < 1e-12 for e in history) and not warnings, warnings
	assert sum(1 for e in history if e.element == 'line.l_3030_3040' and e.isMomentary(5.0)) == 5
	assert all(e.protectiveDevice in (None, 'line.cb_101', 'line.cb_201', 'line.cb_301') or e.protectiveDevice.startswith('transformer.') for e in history)
	assert all(e.ageMonths is not None and e.lastTrim is not None and e.lastTrim < e.start for e in history)
	pd.DataFrame([{'ComponentAff': 'l_2026_2027', 'Start': '2020-1-1 1:0:0', 'Finish': '2020-1-1 3:0:0', 'Duration_min': '120', 'Meters Affected': 'load_2028 x'}]).to_csv(workDir / 'mgu.csv', index=False)
	mgu = HistoryRecord(workDir / 'mgu.csv', 1.0).events(feeder, warnings)
	assert len(mgu) == 1 and mgu[0].minutes == 120 and mgu[0].recordedLoads == ['load_2028'] and any('1 recorded meters' in w for w in warnings)
	pd.DataFrame([{'Object Name': 'l_2026_2027', 'Start': '2000-01-01 00:00:00', 'Finish': '2000-01-01 00:03:00', 'Cause': 'squirrel', 'Meters Affected': ''}]).to_csv(workDir / 'gld.csv', index=False)
	gld = HistoryRecord(workDir / 'gld.csv', 1.0).events(feeder, warnings)
	assert len(gld) == 1 and gld[0].isMomentary(5.0) and not gld[0].isMomentary(2.0) and gld[0].category == 'wildlife'
	rows = [
		{'outage_id': 'a', 'component_name': 'l_2026_2027', 'meters_affected': '[load_2028, load_2029, load_2030]', 'cause_of_outage': 'tree'},
		{'outage_id': 'b', 'component_name': 'l_2026_2027', 'meters_affected': "['load_2028', 'load_2029']", 'cause_of_outage': 'tree'},
		{'outage_id': 'c', 'component_name': 'l_2026_2027', 'meters_affected': '12', 'cause_of_outage': 'tree', 'events_per_year': '0.25'},
		{'outage_id': 'd', 'component_name': 'l_2026_2027 l_2003_2004', 'meters_affected': '', 'cause_of_outage': 'winding failure', 'category': 'weather'},
		{'outage_id': 'e', 'component_name': 'l_2026_2027', 'meters_affected': feeder.loads['load_2028']['vertex'], 'cause_of_outage': 'tree', 'protective_device': 'cb_203'},
		{'outage_id': 'f', 'component_name': 'l_2026_2027', 'meters_affected': '', 'cause_of_outage': 'tree', 'protective_device': 'cb_301', 'component_type': 'underground_line'},
		{'outage_id': 'g', 'component_name': 'bus2026', 'meters_affected': '', 'cause_of_outage': 'tree'}]
	pd.DataFrame([{**row, 'time_of_outage_start': '2020-01-01T01:00', 'time_of_outage_end': '2020-01-01T03:00'} for row in rows]).to_csv(workDir / 'formats.csv', index=False)
	warnings = []
	marked = Feeder(feeder.tree, DEFAULT_DEVICES)
	formats = {e.id: e for e in HistoryRecord(workDir / 'formats.csv', 2.0).events(marked, warnings)}
	assert formats['a'].recordedLoads == ['load_2028', 'load_2029', 'load_2030'] and formats['b'].recordedLoads == ['load_2028', 'load_2029']
	assert formats['c'].recordedCustomers == 12 and formats['c'].recordedLoads is None and formats['c'].weight == 0.25 and formats['a'].weight == 0.5
	assert formats['d'].elements == ['line.l_2026_2027', 'line.l_2003_2004'] and formats['d'].category == 'weather'
	assert formats['e'].recordedLoads == ['load_2028'] and formats['e'].protectiveDevice == 'line.cb_203'
	assert formats['f'].protectiveDevice is None and marked.componentType('line.l_2026_2027') == 'underground_line' and any('f (cb_301)' in w for w in warnings)
	assert 'g' not in formats and any('g (bus2026)' in w for w in warnings)
	# Declared scenarios: separate events, events that happen together, selectors, and a hazard frequency from the National
	# Risk Index file for a census tract in Story County, Iowa, times a share.
	nri = NriRates('19169000200')
	text = ('element,cause,duration_hours,events_per_year\nl_3005_3008 l_2003_2004,storm,24,0.05\nl_3030_3035+l_2026_2027,ice storm,12,0.1\nbelow:l_3107_3140,wind,6,0.02\n'
		'l_3005_3008,strong wind,8,nri:SWND*0.05\nl_3005_3008,volcano,8,nri:nope\nnope,wind,1,1')
	warnings = []
	declared = DeclaredScenario(text, nri).events(feeder, warnings)
	together = [e for e in declared if len(e.elements) == 2]
	assert len(together) == 1 and together[0].minutes == 720 and together[0].category == 'weather'
	assert sum(1 for e in declared if e.weight == 0.05) == 2 and sum(1 for e in declared if e.weight == 0.02) == len(feeder.select('below:l_3107_3140'))
	windy = [e for e in declared if e.cause == 'strong wind']
	assert len(windy) == 1 and abs(windy[0].weight - 0.05 * nri.frequency('SWND')) < 1e-12 and 0 < nri.frequency('SWND') < 100
	assert any('nope' in w for w in warnings) and any('National Risk Index hazard' in w for w in warnings)
	# Failure rates: every overhead line gets its miles' share, split into a temporary part and three repair times whose
	# shares add up to the permanent part and whose mean is close to the mean asked for.
	rates = RateModel('component_type,cause,failures_per_year,per,repair_hours,repair_hours_sd,temporary_share\noverhead_line,weather,0.1,mile,4,2,0.5\n'
		'underground_line,equipment,0.05,mile,8,0,0\ntransformer,equipment,0.005,unit,6,3,0\nbusbar,x,1,unit,1,0,0').events(feeder, warnings)
	mine = [e for e in rates if e.element == 'line.l_2026_2027']
	assert len(mine) == 4 and abs(sum(e.weight for e in mine) - 0.1 * 369 / 5280) < 1e-12 and sum(1 for e in mine if e.isMomentary(5.0)) == 1
	permanent = [e for e in mine if not e.isMomentary(5.0)]
	assert abs(sum(e.weight * e.minutes for e in permanent) / sum(e.weight for e in permanent) / 60 - 4) < 0.15
	assert [e.minutes for e in rates if e.element == 'line.l_1001_1002'] == [480.0] and any('busbar' in w or 'row 4' in w for w in warnings)
	events = EventSet(history + [OutageEvent('1', 'load_1003', 10, 'x', 1.0, 'test')])
	assert len(events) == 26 and len({e.id for e in events}) == 26 and abs(events.perYear() - (25 / 3 + 1)) < 1e-9 and len(events.table(feeder)) == 26
	return history

def _testExtent(feeder, customers, history, candidates, workDir):
	''' Extent engines: zones, downstream, ties, automation, the power-flow check, recorded devices, failures that happen
	together, the record engine, and the status table's two forms. '''
	zones = ZoneExtent(feeder, 60.0)
	down = DownstreamExtent(feeder, 60.0)
	base = NetworkState(feeder)
	# A trunk fault takes out the breaker's zone; a fused lateral only its fuse zone; downstream mode only what is below it.
	trunk = OutageEvent('t', 'line.l_3030_3035', 240, 'tree', 1.0, 'test')
	status = zones.status(trunk, base)
	assert set(status.minutes) == set(feeder.loadsBelowElement('line.cb_301')) and status.device == 'cb_301'
	assert set(down.status(trunk, base).minutes) == set(feeder.loadsBelowElement('line.l_3030_3035'))
	lateral = OutageEvent('f', 'line.l_3140_3148', 240, 'tree', 1.0, 'test')
	assert set(zones.status(lateral, base).minutes) == set(feeder.loadsBelowElement('line.l_3107_3140'))
	tie2 = OutageEvent('t2', 'line.l_2003_2004', 300, 'lightning', 1.0, 'test')
	status = zones.status(tie2, base)
	assert set(status.minutes) == set(feeder.loadsBelowElement('line.cb_201'))
	beyond = set(feeder.loadsBelowElement('line.cb_202'))
	assert beyond and all(status.minutes[l] == 300 for l in beyond)
	# The topology against the solver: the loads OpenDSS leaves dead when the clearing device opens are the zone.
	runner = PowerFlowExtent(feeder, workDir, 60.0)
	for event, device in ((trunk, 'line.cb_301'), (lateral, 'line.l_3107_3140'), (tie2, 'line.cb_201')):
		assert set(_deadLoads(feeder, runner, [device])) == set(zones.status(event, base).minutes), device
	assert set(_deadLoads(feeder, runner, ['line.l_3030_3035'])) == set(down.status(trunk, base).minutes)
	# Ties and automation: after a trunk fault above cb_202 the loads beyond it come back through the tie in 5 minutes
	# (momentary), and automation brings the loads above the faulted section back in 2 minutes instead of 60.
	tieState = candidates['Feeder 2 to 3 tie'].state(feeder)
	status = zones.status(tie2, tieState)
	assert all(status.minutes[l] == 5 for l in beyond), {l: status.minutes[l] for l in beyond}
	autoStatus = zones.status(OutageEvent('a', 'line.l_2026_2027', 300, 'wind', 1.0, 'test'), candidates['Automate feeder switches'].state(feeder))
	upstreamLoads = set(feeder.loadsBelowElement('line.cb_201')) - set(feeder.loadsBelowElement('line.cb_203'))
	assert upstreamLoads and all(autoStatus.minutes[l] == 2 for l in upstreamLoads)
	# The power-flow check passes this tie, in zone and in downstream mode. It refuses a tie 100 miles long when the
	# restored loads must stay at 1 per unit (the short tie leaves them at 1.015), and any tie when no line may be loaded
	# past 1% of its rating.
	powerflow = PowerFlowExtent(feeder, workDir, 60.0)
	assert all(powerflow.status(tie2, tieState).minutes[l] == 5 for l in beyond) and powerflow.runs == 1 and powerflow.name == 'zones+powerflow'
	downflow = PowerFlowExtent(feeder, workDir, 60.0, useProtection=False)
	downStatus = downflow.status(tie2, tieState)
	assert downflow.name == 'downstream+powerflow' and downflow.runs == 1 and all(downStatus.minutes[l] == 5 for l in beyond)
	effectiveness = parseEffectiveness('', [])
	strict = PowerFlowExtent(feeder, workDir, 60.0, minRestoredPu=1.0)
	assert all(strict.status(tie2, tieState).minutes[l] == 5 for l in beyond)
	longTie = parseCandidates('candidate,mitigation,element,params,unit_cost\nlong,tie,bus2026 bus3001,length_ft=528000,1', feeder, effectiveness, [])[0].state(feeder)
	refused = PowerFlowExtent(feeder, workDir, 60.0, minRestoredPu=1.0).status(tie2, longTie)
	assert all(refused.minutes[l] == 300 for l in beyond) and any('pu (minimum 1)' in note for note in refused.notes), refused.notes
	tight = PowerFlowExtent(feeder, workDir, 60.0, maxLoadingPct=1.0).status(tie2, tieState)
	assert all(tight.minutes[l] == 300 for l in beyond) and any('normal rating' in note for note in tight.notes), tight.notes
	# An existing normally open tie closes after the manual switching time, or the automated time once automated.
	tiedTree = feeder.tree + [{'!CMD': 'new', 'object': 'line.tie_2026_3001', 'bus1': 'bus2026.1.2.3', 'bus2': 'bus3001.1.2.3', 'phases': '3',
		'length': '1596', 'units': 'ft', 'linecode': 'oh_3p_type1', 'enabled': 'false'}]
	tied = Feeder(tiedTree, DEFAULT_DEVICES)
	assert [t['element'] for t in NetworkState(tied).ties] == ['line.tie_2026_3001']
	assert all(ZoneExtent(tied, 60.0).status(tie2, NetworkState(tied)).minutes[l] == 60 for l in beyond)
	assert all(ZoneExtent(tied, None).status(tie2, NetworkState(tied)).minutes[l] == 300 for l in beyond)
	automated = Portfolio('a', parseCandidates('candidate,mitigation,element,params\na,automation,cb_202 tie_2026_3001,switch_minutes=2', tied, effectiveness, [])[0].mitigations)
	assert all(ZoneExtent(tied, 60.0).status(tie2, automated.state(tied)).minutes[l] == 2 for l in beyond)
	tiedFlow = PowerFlowExtent(tied, workDir, 60.0)
	assert all(tiedFlow.status(tie2, automated.state(tied)).minutes[l] == 2 for l in beyond) and tiedFlow.runs == 1
	# A recorded device: the record says the feeder breaker cleared a fault below the lateral fuse, so the whole feeder was
	# out; a recloser the portfolio adds between the two takes over.
	recorded = OutageEvent('r', 'line.l_3140_3148', 240, 'tree', 1.0, 'test', protectiveDevice='line.cb_301')
	assert set(zones.status(recorded, base).minutes) == set(feeder.loadsBelowElement('line.cb_301'))
	added = parseCandidates('candidate,mitigation,element\nr,recloser,l_3107_3140', feeder, effectiveness, [])[0].state(feeder)
	assert set(zones.status(recorded, added).minutes) == set(feeder.loadsBelowElement('line.l_3107_3140'))
	# Failures that happen together: both feeders are out, and the tie from feeder 2 to feeder 3 cannot restore the loads
	# beyond cb_202 while its far end, on feeder 3's trunk, is in the other fault's section.
	both = OutageEvent('b', ['line.l_2003_2004', 'line.l_3030_3035'], 300, 'storm', 1.0, 'test')
	status = zones.status(both, tieState)
	assert set(status.minutes) == set(feeder.loadsBelowElement('line.cb_201')) | set(feeder.loadsBelowElement('line.cb_301'))
	assert all(status.minutes[l] == 300 for l in beyond) and 'cb_201' in status.device and 'cb_301' in status.device
	# The record engine: the record is the baseline; a candidate takes off the minutes the model says it saves, no more.
	record = RecordExtent(zones, customers)
	outage = next(e for e in history if e.element == 'line.l_2003_2004')
	assert record.status(outage, base).minutes == {l: outage.minutes for l in outage.recordedLoads} and len(outage.recordedLoads) < 44
	status = record.status(outage, tieState)
	assert all(status.minutes[l] == 5 for l in beyond & set(outage.recordedLoads)) and all(status.minutes[l] == outage.minutes for l in set(outage.recordedLoads) - beyond)
	wind = next(e for e in history if e.element == 'line.l_2026_2027')
	switched = record.status(wind, candidates['Automate feeder switches'].state(feeder)).minutes
	assert all(abs(switched[l] - (wind.minutes - 58)) < 1e-9 for l in upstreamLoads & set(wind.recordedLoads)) and upstreamLoads & set(wind.recordedLoads)
	counted = OutageEvent('c', 'line.l_2026_2027', 240, 'wind', 1.0, 'test', recordedCustomers=107)
	status = record.status(counted, base)
	assert abs(status.customerScale * sum(customers.count(l) for l in status.minutes) - 107) < 1e-9 and set(status.minutes.values()) == {240.0}
	# The status table and its matrix form.
	status = LoadStatus([('a', 0, 90), ('b', 30, 45), ('b', 120, 240), ('c', 0, 0)])
	assert status.minutes == {'a': 90.0, 'b': 135.0} and list(status.table()['minutes']) == [90.0, 15.0, 120.0]
	matrix = status.toMatrix(60.0, 240.0, ['a', 'b', 'c'])
	assert matrix['a'].tolist() == [0, 0, 1, 1] and matrix['b'].tolist() == [1, 1, 0, 0] and matrix['c'].tolist() == [1, 1, 1, 1]
	assert LoadStatus.fromMatrix(matrix, 60.0).minutes == {'a': 120.0, 'b': 120.0}
	assert LoadStatus.fromMatrix(status.toMatrix(15.0, 240.0), 15.0).rows == [('a', 0.0, 90.0), ('b', 30.0, 45.0), ('b', 120.0, 240.0)]
	return zones, tieState, tie2, beyond

def _testIndicesAndCosts(feeder, customers, history, testDir):
	''' Indices against outageCost.stats, the damage function against restoration.customerCost1, and the other cost models
	by hand. '''
	from omf.models import outageCost, restoration
	# The same record through both: one customer per load, five-minute threshold, three calendar years.
	one = Customers(feeder, None, '', 0.0)
	record = pd.read_csv(testDir / DEFAULT_HISTORY).rename(columns={'time_of_outage_start': 'Start', 'time_of_outage_end': 'Finish', 'meters_affected': 'Meters Affected'})
	saidi, saifi, caidi, asai, maifi = outageCost.stats(record, 300, int(one.total))
	# outageCost leaves out the outages that list no meters; the model would fall back on its own extent for them.
	listed = [e for e in history if e.recordedLoads]
	evaluator = Evaluator(feeder, one, listed, RecordExtent(ZoneExtent(feeder, 60.0), one), CombinedCost([LostLoadValue(1.0, feeder)]), 0.07, 20)
	t = evaluator.baseline().totals
	assert abs(t['saidi'] - saidi) < 1e-4 and abs(t['saifi'] - saifi) < 1e-4 and abs(t['maifi'] - maifi) < 1e-4 and abs(t['caidi'] - caidi) < 1e-3 and abs(t['asai'] - asai) < 1e-5, (t, saidi, saifi, caidi, asai, maifi)
	# The index function by hand: 10 customers out 100 minutes twice a year, 5 customers blinking once a year, 50 served.
	table = pd.DataFrame({'minutes': [100.0, 2.0], 'customers': [10.0, 5.0], 'events_per_year': [2.0, 1.0]})
	index = reliabilityIndices(table, 50.0, 5.0)
	assert index['saifi'] == 0.4 and index['saidi'] == 40 and index['caidi'] == 100 and index['maifi'] == 0.1 and abs(index['asai'] - (1 - 40 / 525600)) < 1e-15
	assert reliabilityIndices(table, 50.0, 1.0)['saifi'] == 0.5 and reliabilityIndices(table.iloc[:0], 50.0)['asai'] == 1.0
	# Major event days: 200 ordinary days, a day without outages, and one day far above the rest. By hand, the logarithms
	# of the 201 days with outages have mean alpha and standard deviation beta, and the threshold is exp(alpha + 2.5 beta).
	days = pd.Series(np.concatenate([1 + 0.1 * np.sin(np.arange(200)), [0.0, 400.0]]), index=pd.date_range('2024-01-01', periods=202))
	major, threshold = majorEventDays(days)
	logs = np.log(days[days > 0])
	assert [str(d.date()) for d in major] == ['2024-07-20'] and abs(threshold - math.exp(logs.mean() + 2.5 * logs.std(ddof=1))) < 1e-9 and 1.2 < threshold < 400
	assert majorEventDays(days.iloc[:2]) == ([], None) and majorEventDays(pd.Series([2.0] * 10)) == ([], None)
	# The damage function: the source's numbers wherever both follow the survey (sizes up to 2500 kW, the nine business
	# types, residential customers up to 10 kW), with the source's dollar multiplier.
	damage = DamageFunction(customers, 1.78, 10.0, (5, 6, 7, 8, 9))
	for cls, kw, hours, season in itertools.product(['residential', 'retail', 'manufacturing', 'public'], [0.1, 0.8, 3.7, 9.0, 60.0, 900.0], [0.03, 0.5, 3.5, 8.0, 24.9], ['summer', 'winter']):
		if cls == 'residential' and kw > 10:
			continue
		source = float(restoration.customerCost1(hours, season, kw, cls)[0])
		curve = damage.curveFor(cls, kw)
		assert abs(curve[season] * damage.valueAt(curve['curve'], hours) - source) <= 1e-3 * source, (cls, kw, hours, season, source)
	curve = damage.curveFor('residential', 1.0)['curve']
	assert damage.valueAt(curve, 0) == 0 and damage.valueAt(curve, 1) < damage.valueAt(curve, 4) < damage.valueAt(curve, 30)
	assert damage.curveFor('retail', 20)['curve'][4] > curve[4] * 100 and abs(DamageFunction(customers, 1.0).curveFor('residential', 1.0)['curve'][4] - 7) < 1e-12
	assert damage.curveFor('commercial', 5000)['curve'][3] == 160000 * 1.78
	# Priced per interruption: two interruptions of an hour cost more than one of two hours (the curves start above zero).
	event = OutageEvent('p', 'line.l_1001_1002', 120, 'x', 1.0, 'test', start=pd.Timestamp('2024-07-01 12:00'))
	assert damage.price(LoadStatus([('load_1003', 0, 60), ('load_1003', 90, 150)]), event) > damage.price(LoadStatus([('load_1003', 0, 120)]), event)
	assert damage.price(LoadStatus([('load_1003', 0, 60)], customerScale=0.5), event) == 0.5 * damage.price(LoadStatus([('load_1003', 0, 60)]), event)
	# Value of lost load, the utility's costs and the price on critical loads are linear.
	one = LoadStatus([('load_1003', 0, 60)])
	trunk = OutageEvent('t', 'line.l_3030_3035', 240, 'tree', 1.0, 'test')
	assert abs(LostLoadValue(10, feeder).price(one, trunk) - 10 * feeder.loads['load_1003']['avg_kw']) < 1e-9
	assert abs(UtilityCost(feeder, 0, 100, 50).price(one, trunk) - (100 * 4 + 50)) < 1e-9
	assert UtilityCost(feeder, 0, 100, 50).price(one, OutageEvent('m', 'line.l_3030_3035', 3, 'x', 1.0, 'test')) == 0
	weighted = Customers(feeder, testDir / DEFAULT_CUSTOMERS, 'load_3132:5,load_3134', 1.0)
	status = LoadStatus([('load_3132', 0, 120), ('load_3134', 0, 60), ('load_1003', 0, 600)])
	assert abs(CriticalLoadValue(weighted, 100.0).price(status, trunk) - 100.0 * (5 * 2 + 1 * 1)) < 1e-9
	assert CombinedCost([LostLoadValue(10, feeder), None]).name == 'voll'

def _testCandidates(feeder, effectiveness):
	''' The candidate table: aliases, default costs, eligibility, names the report keeps for itself, and rows that cannot be
	read. '''
	costs = parseCosts('mitigation,unit_cost,fixed_cost,life_years\nvegetation,4,0,5\nnope,1,1,1', [])
	assert costs['vegetation'] == {'unit_cost': 4.0, 'fixed_cost': 0.0, 'life_years': 5.0} and costs['underground']['unit_cost'] == 350 and costs['recloser']['fixed_cost'] == 30000
	warnings = []
	text = ('candidate,mitigation,element,params,unit_cost,fixed_cost,life_years\n'
		'a,vegetation_clearance,l_3030_3035,,,,\n'
		'b,undergrounding,l_3030_3035 l_1001_1002,,,,\n'
		'c,vegetation,l_1001_1002,,,,\n'
		'Baseline (no changes),recloser,l_3030_3040,,,,\n'
		'typo,vegetation,l_3030_3035 l_nope,,5,0,4\n'
		'typo,recloser,l_3030_3040,,0,30000,20\n'
		'd,laser,l_3030_3035,,,,\n'
		'e,harden,below:l_3107_3140,effectiveness=0.9,,,\n'
		'f,backup_generation,load_3132 load_3134,kw=10 fuel_gal=50 island=yes,,,\n'
		'#g,recloser,l_3030_3040,,,,\n')
	found = {p.name: p for p in parseCandidates(text, feeder, effectiveness, warnings, costs)}
	assert sorted(found) == ['Baseline (no changes) (candidate)', 'a', 'b', 'e', 'f'], sorted(found)
	a = found['a'].mitigations[0]
	assert a.kind == 'vegetation' and a.unitCost == 4 and a.lifeYears == 5 and abs(a.capex() - 4 * feeder.lengthFeet('line.l_3030_3035')) < 1e-9
	b = found['b'].mitigations[0]
	assert b.elements == ['line.l_3030_3035'] and 'l_1001_1002 (underground_line)' in b.row(0.07)['notes'] and b.unitCost == 350
	assert any('"c"' in w and 'left out' in w for w in warnings) and any('"typo"' in w and 'left out' in w for w in warnings) and any('laser' in w for w in warnings)
	e = found['e'].mitigations[0]
	assert len(e.elements) == len(feeder.select('below:l_3107_3140')) and e.effectiveness['wildlife'] == 0.9 and e.effectiveness['flood'] == 0 and e.unitCost == 40
	f = found['f'].mitigations[0]
	assert f.kind == 'generator' and f.islandElement == feeder.commonElement(['load_3132', 'load_3134']) and set(f.served) == set(feeder.loadsBelowElement(f.islandElement))
	assert found['Baseline (no changes) (candidate)'].mitigations[0].fixedCost == 30000
	together = OutageEvent('x', ['line.l_3030_3035', 'line.l_2026_2027'], 60, 'tree', 1.0, 'test')
	assert abs(a.factor(together) - (1 - 0.8 / 2)) < 1e-12 and a.factor(OutageEvent('y', 'line.l_2026_2027', 60, 'tree', 1.0, 'test')) == 1.0

def _testBackup(feeder, withDer, customers, candidates, zones, effectiveness):
	''' Backup power: survival by hand, the ride-through with a generator that may fail, islands and faults inside them,
	solar, equipment already in the circuit, and the survival sweep. '''
	assert survivalHours([10.0] * 40, 4, 20.0, 8.0, 0, 0, 0, 0) == 10.0
	assert survivalHours([10.0] * 40, 4, 20.0, 3.9, 0, 0, 0, 0) == 5.0
	assert survivalHours([10.0] * 40, 4, 0, 0, 10.0, 20.0, 20.0, 0) == 2.0
	assert survivalHours([30.0] * 8, 4, 20.0, 100.0, 10.0, 10.0, 10.0, 0) == 1.0
	assert survivalHours([10.0] * 40, 4, 20.0, 8.0, 0, 0, 0, 0, genSteps=0) == 0.0 and survivalHours([10.0] * 40, 4, 20.0, 8.0, 0, 0, 0, 0, genSteps=20) == 5.0
	assert survivalHours([10.0] * 40, 4, 20.0, 8.0, 10.0, 20.0, 20.0, 0, genSteps=20) == 7.0
	assert survivalHours([-5.0] * 4 + [10.0] * 8, 4, 0, 0, 10.0, 20.0, 0.0, 0, efficiency=1.0) == 1.5
	micro = candidates['Civic lateral microgrid']
	cost = CombinedCost([DamageFunction(customers)])
	trunk = OutageEvent('m', 'line.l_3030_3035', 240, 'tree', 1.0, 'test')
	# A generator that always works carries its critical loads through; evaluate() needs no baseline() call first.
	sure = Evaluator(feeder, customers, [trunk], zones, cost, 0.07, 20, {'generatorFailToStart': 0.0, 'generatorMttfHours': None})
	result = sure.evaluate(micro)
	assert result.totals['critical_customer_hours'] == 0 and sure.baseline().totals['critical_customer_hours'] == 16 and result.totals['avoided_cost'] > 0
	assert result.eventRows['m']['critical_minutes'] == {} and sure.baseline().eventRows['m']['critical_minutes'] == {f'load_{n}': 240.0 for n in (3132, 3134, 3135, 3137)}
	# One that fails to start one time in ten leaves a tenth of the hours: the 30 kW battery cannot carry the island's
	# 55 kW alone. One that fails while running is taken to stop halfway.
	system = micro.state(feeder).backups[0]
	simulator = BackupSimulator(feeder, {'generatorFailToStart': 0.1, 'generatorMttfHours': None})
	served = sorted(sure.servedLoads(system))
	assert len(served) == 7 and simulator.coverage(system, served, 240.0, 12) == [(0.9, 240.0), (0.1, 0.0)]
	unsure = Evaluator(feeder, customers, [trunk], zones, cost, 0.07, 20, {'generatorFailToStart': 0.1, 'generatorMttfHours': None})
	assert abs(unsure.evaluate(micro).totals['critical_customer_hours'] - 0.1 * 16) < 1e-9
	failing = BackupSimulator(feeder, {'generatorFailToStart': 0.0, 'generatorMttfHours': 100.0}).coverage(system, served, 240.0, 12)
	assert abs(failing[1][0] - (1 - math.exp(-4 / 100))) < 1e-12 and failing[0][1] == 240.0 and failing[1][1] == 120.0
	assert len(simulator.coverage(system, served, 240.0)) >= 2 and abs(sum(p for p, _ in simulator.coverage(system, served, 240.0)) - 1) < 1e-9
	# An island does not ride through a fault inside it: on the line whose switch bounds it, below it, or at a load in it.
	for inside in ('line.l_3118_3132', 'line.l_3132_3133', 'load_3134'):
		event = OutageEvent('i', inside, 240, 'tree', 1.0, 'test')
		evaluator = Evaluator(feeder, customers, [event], zones, cost, 0.07, 20, {'generatorFailToStart': 0.0, 'generatorMttfHours': None})
		assert evaluator.evaluate(micro).totals['customer_minutes'] == evaluator.baseline().totals['customer_minutes'] > 0, inside
	# A generator at listed loads (a transfer switch at each) carries them and only them; one that is too small carries nothing.
	text = 'candidate,mitigation,element,params,unit_cost\nbig,generator,load_3132 load_3134,kw=50 fuel_gal=100,1000\nsmall,generator,load_3132 load_3134,kw=1 fuel_gal=100,1000'
	sized = {p.name: p for p in parseCandidates(text, feeder, effectiveness, [])}
	assert sure.evaluate(sized['big']).eventRows['m']['critical_minutes'] == {'load_3135': 240.0, 'load_3137': 240.0}
	assert sure.evaluate(sized['small']).totals['critical_customer_hours'] == 16
	sweep = sure.backup.sweep(sized['small'].state(feeder).backups[0], ['load_3132', 'load_3134'])
	assert 'Cannot carry the peak' in sweep['notes'] and sweep['survival_hours_max'] == 0 and sweep['survival_probability'][0] == 0
	sweep = sure.backup.sweep(system, served)
	assert sweep['loads'] == 7 and sweep['survival_hours_min'] == SURVIVAL_HORIZON_HOURS and sweep['survival_probability'][-1] == 1 and abs(sweep['fuel_hours_at_average_load'] - 400 / (0.0763 * sweep['average_kw'])) < 0.06
	# Solar by day: a battery that lasts two hours on its own lasts longer from 10:00 with solar beside it, and no longer at night.
	text = 'candidate,mitigation,element,params,unit_cost\nsun,battery,load_3132,kw=50 kwh=%g soc_min=0,500\nsun,solar,load_3132,kw=40 capacity_factor=0.25,1600\ndark,battery,load_3132,kw=50 kwh=%g soc_min=0,500'
	energy = 2 * feeder.loads['load_3132']['kw']
	solar = {p.name: p.state(feeder).backups[0] for p in parseCandidates(text % (energy, energy), feeder, effectiveness, [])}
	noon = [BackupSimulator(feeder).coverage(solar[name], ['load_3132'], 600.0, 10)[0][1] for name in ('sun', 'dark')]
	night = [BackupSimulator(feeder).coverage(solar[name], ['load_3132'], 600.0, 22)[0][1] for name in ('sun', 'dark')]
	assert noon[0] > noon[1] and night[0] == night[1] and 120 <= noon[1] < 200, (noon, night)
	assert abs(solar['sun'].renewables[0][1]['mult'].mean() - 0.25) < 1e-9 and solar['sun'].renewableKw(feeder, 0) == 0
	# Equipment already inside an island joins its system at no cost, unless the row says otherwise.
	text = 'candidate,mitigation,element,params,unit_cost\nisland,battery,l_3118_3132,kw=10 kwh=10,500\nalone,battery,l_3118_3132,kw=10 kwh=10 use_existing=no,500'
	joined = {p.name: p for p in parseCandidates(text, withDer, effectiveness, [], settings={'existingFuelHours': 24.0, 'generatorGalPerKwh': 0.0763})}
	system = joined['island'].state(withDer).backups[0]
	assert system.genKw == 25 and abs(system.fuelGal - 25 * 24 * 0.0763) < 1e-9 and system.battKw == 15 and system.battKwh == 30 and len(system.renewables) == 1 and joined['island'].capex() == 5000
	assert sorted(system.existing) == ['old_diesel', 'pack', 'roof'] and joined['alone'].state(withDer).backups[0].genKw == 0

def _testEvaluator(feeder, customers, history, candidates, zones, effectiveness, workDir):
	''' User stories, indices and economics by hand, targets, the searches and the ranking. '''
	cost = CombinedCost([DamageFunction(customers)])
	trunk = OutageEvent('t', 'line.l_3030_3035', 240, 'tree', 1.0, 'test')
	# User story A (vegetation clearance): trimming the spans cuts the tree-caused event's rate by 80%.
	trim = candidates['Trim feeder 3 branch']
	assert abs(trim.capex() - 5 * sum(feeder.lengthFeet(f'line.{n}') for n in ('l_3030_3035', 'l_3035_3036', 'l_3036_3037', 'l_3037_3038', 'l_3038_3039'))) < 1e-6
	evaluator = Evaluator(feeder, customers, [trunk], zones, cost, 0.07, 20)
	before = evaluator.baseline().totals['customer_minutes']
	after = evaluator.evaluate(trim).totals['customer_minutes']
	assert abs(after - 0.2 * before) < 1e-6 * before, (before, after)
	# User story B (undergrounding): the three weather outages on l_2026_2027 no longer happen.
	storms = [e for e in history if e.element == 'line.l_2026_2027']
	assert len(storms) == 3 and all(e.category == 'weather' for e in storms)
	evaluator = Evaluator(feeder, customers, storms, zones, cost, 0.07, 20)
	assert evaluator.baseline().totals['customer_minutes'] > 0
	assert evaluator.evaluate(candidates['Underground l_2026_2027']).totals['customer_minutes'] == 0
	# User story C (recloser for repeated short faults): the momentaries shrink from the feeder breaker's zone to the
	# recloser's, although the record names the breaker as the device that operated.
	blinks = [e for e in history if e.element == 'line.l_3030_3040' and e.isMomentary(5.0)]
	assert all(e.protectiveDevice == 'line.cb_301' for e in blinks)
	evaluator = Evaluator(feeder, customers, blinks, zones, cost, 0.07, 20)
	baseMaifi = evaluator.baseline().totals['maifi']
	result = evaluator.evaluate(candidates['Recloser on l_3030_3040'])
	zoneCustomers = sum(customers.count(l) for l in feeder.loadsBelowElement('line.l_3030_3040'))
	assert abs(result.totals['maifi'] - 5 / 3 * zoneCustomers / customers.total) < 1e-9 and result.totals['maifi'] < baseMaifi / 5
	assert result.totals['saifi'] == 0 and result.totals['avoided_cost'] > 0 and result.eventRows[blinks[0].id]['device'] == 'l_3030_3040'
	# Indices and economics by hand on one event, and against events given to evaluate().
	one = OutageEvent('h', 'load_1003', 120, 'x', 0.5, 'test')
	evaluator = Evaluator(feeder, customers, [one], zones, CombinedCost([LostLoadValue(10, feeder)]), 0.07, 20)
	t = evaluator.baseline().totals
	n = customers.count('load_1003')
	assert abs(t['saifi'] - 0.5 * n / customers.total) < 1e-12 and abs(t['saidi'] - 0.5 * n * 120 / customers.total) < 1e-9 and abs(t['caidi'] - 120) < 1e-9
	assert abs(t['outage_cost'] - 0.5 * 10 * 2 * feeder.loads['load_1003']['avg_kw']) < 1e-9 and t['avoided_cost'] == 0 and t['capex'] == 0
	assert abs(_crf(0.07, 20) - 0.0943929) < 1e-6 and abs(_annuity(0.07, 20) * _crf(0.07, 20) - 1) < 1e-12
	other = evaluator.evaluate(trim, [trunk])
	assert abs(other.totals['avoided_cost'] - 0.8 * Evaluator(feeder, customers, [trunk], zones, CombinedCost([LostLoadValue(10, feeder)])).baseline().totals['outage_cost']) < 1e-6
	assert abs(other.totals['benefit_cost_ratio'] - other.totals['avoided_cost'] / (trim.capex() * _crf(0.07, 4))) < 1e-9
	# Targets are flags: the trunk fault leaves no critical load served, the microgrid serves all of it.
	settings = {'targetCriticalServedPct': 98.0, 'targetLoadServedPct': 50.0, 'targetSaidi': 1.0, 'targetSaifi': 10.0, 'generatorFailToStart': 0.0, 'generatorMttfHours': None}
	evaluator = Evaluator(feeder, customers, [trunk], zones, cost, 0.07, 20, settings)
	t = evaluator.baseline().totals
	assert t['meetsCriticalServed'] is False and t['meetsCriticalServedMisses'] == 1 and t['meetsLoadServed'] is False and t['meetsSaidi'] is False and t['meetsSaifi'] is True
	t = evaluator.evaluate(candidates['Civic lateral microgrid']).totals
	assert t['meetsCriticalServed'] is True and t['meetsCriticalServedMisses'] == 0 and t['meetsLoadServed'] is False
	assert Evaluator(feeder, customers, [trunk], zones, cost).baseline().totals['meetsSaidi'] is None
	# Greedy search keeps only candidates that pay for themselves, in order of their ratios, and stays within a budget.
	evaluator = Evaluator(feeder, customers, history, zones, cost, 0.07, 20)
	everything = list(candidates.values())
	manual, _ = search(ManualChoice(), evaluator, everything)
	assert [r.name for r in manual] == [c.name for c in everything]
	greedy, steps = search(GreedySearch(), evaluator, everything)
	assert steps and all(s['marginal_benefit_cost_ratio'] is None or s['marginal_benefit_cost_ratio'] >= 1 for s in steps)
	assert len(greedy) == 1 and greedy[0].name == 'Greedy search: ' + ' + '.join(s['added'] for s in steps) and not greedy[0].portfolio.trial
	assert abs(greedy[0].totals['outage_cost'] - steps[-1]['portfolio_outage_cost']) < 0.01 and abs(greedy[0].totals['capex'] - steps[-1]['portfolio_capex']) < 0.01
	ratios = {r.name: r.totals['benefit_cost_ratio'] for r in manual}
	assert steps[0]['added'] == max(ratios, key=ratios.get) and abs(steps[0]['marginal_benefit_cost_ratio'] - max(ratios.values())) < 1e-3
	greedy, steps = search(GreedySearch(budget=40000), evaluator, everything)
	assert [s['added'] for s in steps] == ['Trim feeder 3 branch', 'Recloser on l_3030_3040'] and greedy[0].totals['capex'] <= 40000
	assert search(GreedySearch(budget=1), evaluator, everything) == ([], [])
	# Ranking: the baseline first, then best first; a portfolio without a ratio comes last.
	free = Portfolio('free', [])
	ranked = rankResults([evaluator.baseline()] + manual + [evaluator.evaluate(free)], 'benefit_cost_ratio')
	values = [r.totals['benefit_cost_ratio'] for _, r in ranked[1:-1]]
	assert ranked[0][1].name.startswith('Baseline') and [rank for rank, _ in ranked] == list(range(len(ranked))) and values == sorted(values, reverse=True) and ranked[-1][1].name == 'free'
	byNet = [r.totals['net_benefit'] for _, r in rankResults([evaluator.baseline()] + manual, 'net_benefit')[1:]]
	assert byNet == sorted(byNet, reverse=True)
	# Suggestions: line work for the spans with tree outages, a recloser where the blinks are, a generator at each critical load.
	table, text = suggestCandidates(feeder, customers, evaluator.events, evaluator.baseline(), effectiveness, parseCosts('', []), 0.07)
	kinds = set(zip(table['mitigation'], table['element']))
	assert ('vegetation', 'l_3038_3039') in kinds and ('recloser', 'l_3030_3040') in kinds and ('generator', 'load_3132') in kinds and ('vegetation', 'l_2016_2017') not in kinds
	estimates = table['estimated_net_benefit'].dropna().tolist()
	assert estimates == sorted(estimates, reverse=True) and len(parseCandidates(text, feeder, effectiveness, [])) == len(table)
	# Major event days: the history has none (its worst day is no outlier among 20 days with outages); a record with one
	# very bad day among many ordinary ones has that day, and the indices without it are lower.
	assert evaluator.majorEvents['days'] == [] and evaluator.baseline().totals['saidi_without_major_event_days'] == evaluator.baseline().totals['saidi']
	ordinary = [OutageEvent(f'o{n}', 'load_1003', 30 + n % 7, 'x', 1.0, HistoryRecord.name, start=pd.Timestamp('2024-01-01') + pd.Timedelta(days=n)) for n in range(60)]
	storm = OutageEvent('storm', 'line.l_3005_3008', 1440, 'wind', 1.0, HistoryRecord.name, start=pd.Timestamp('2024-06-01 08:00'))
	stormy = Evaluator(feeder, customers, ordinary + [storm], zones, cost, 0.07, 20)
	assert stormy.majorEvents['days'] == ['2024-06-01'] and stormy.majorEvents['events'] == {'storm'}
	without = Evaluator(feeder, customers, ordinary, zones, cost, 0.07, 20).baseline().totals
	assert abs(stormy.baseline().totals['saidi_without_major_event_days'] - without['saidi']) < 1e-9 and stormy.baseline().totals['saidi'] > 10 * without['saidi']
	# The circuit with a portfolio's changes written in still solves, and holds the new equipment.
	for name in ('Recloser on l_3030_3040', 'Feeder 2 to 3 tie', 'Civic lateral microgrid', 'Automate feeder switches'):
		changed = candidates[name].state(feeder).circuitTree()
		added = [str(ob['object']) for ob in changed if str(ob.get('object', '')).split('.')[-1].startswith(('or_', 'tie_'))]
		assert added, name
		dssConvert.treeToDss(changed, str(workDir / 'changed.dss'))
		opendss.runDSS(str(workDir / 'changed.dss'))
		assert len(dssConvert.dssToTree(str(workDir / 'changed.dss'))) == len(changed)
	# The LPNORM file: every energized line, the candidates' flags and costs, one scenario per sustained outage.
	exporter = MILPSearch(evaluator, workDir / 'lpnorm.json', {'valueOfLostLoad': 10.0})
	assert search(exporter, evaluator, everything) == ([], [])
	with open(workDir / 'lpnorm.json') as f:
		lpnorm = json.load(f)
	lines = {line['id']: line for line in lpnorm['lines']}
	assert set(lpnorm) >= {'buses', 'loads', 'generators', 'line_codes', 'lines', 'scenarios', 'critical_load_met', 'total_load_met', 'phase_variation'}
	assert lines['l_3030_3035']['can_harden'] and abs(lines['l_3030_3035']['harden_cost'] - 5 * feeder.lengthFeet('line.l_3030_3035')) < 0.01 and not lines['l_1001_1002']['can_harden']
	assert lines['l_3030_3040']['can_add_switch'] and lines['cb_202']['has_switch'] and lines['tie_bus2026_bus3001']['is_new'] and lines['tie_bus2026_bus3001']['construction_cost'] > 0
	assert len(lpnorm['scenarios']) == 20 and lpnorm['scenarios'][0]['disable_lines'] and abs(sum(sc['weight'] for sc in lpnorm['scenarios']) - 20 / 3) < 1e-4
	assert len(lpnorm['loads']) == 194 and sum(load['is_critical'] for load in lpnorm['loads']) == 4 and abs(sum(sum(load['max_real_phase']) for load in lpnorm['loads']) - sum(l['kw'] for l in feeder.loads.values()) / 1000) < 1e-3
	assert any(g['is_new'] and abs(g['max_microgrid'] - 0.02) < 1e-9 for g in lpnorm['generators']) and len(lpnorm['line_codes'][0]['rmatrix']) == 3
	return evaluator

def _testReopt(feeder, customers, history, zones, effectiveness, workDir):
	''' REopt sizing, where omf's REopt is installed: the row is replaced by equipment that REopt sized for the outages of its
	loads, and the evaluator scores it like any other candidate. '''
	evaluator = Evaluator(feeder, customers, history, zones, CombinedCost([DamageFunction(customers)]), 0.07, 20, {'generatorFailToStart': 0.0, 'generatorMttfHours': None})
	warnings = []
	row = parseCandidates('candidate,mitigation,element,params,unit_cost,fixed_cost\nsized,reopt,l_3118_3132,serves=critical fuel_gal=400,0,30000', feeder, effectiveness, warnings)[0]
	sizer = REoptMultiOutage(evaluator, workDir, parseCosts('', []), 10.0, warnings)
	# Six recorded outages of three years interrupt the island's critical loads from outside it: five tree contacts on
	# feeder 3's branch and one of unknown cause, of 2, 2, 3, 3, 3 and 5 hours when rounded up. The failed transformer of
	# load_3132 is inside the island and does not count.
	hours, shares, perYear = sizer.outages(row.mitigations[0], sorted(row.mitigations[0].servedLoads(customers)))
	assert hours == [2, 3, 5] and np.allclose(shares, [1 / 3, 1 / 2, 1 / 6]) and abs(perYear - 2.0) < 1e-9
	# The implied value of lost load by hand: those outages' damage to the four critical customers over the energy they lose.
	served = sorted(row.mitigations[0].servedLoads(customers))
	table = sizer.interruptions(row.mitigations[0], served)
	events = {e.id: e for e in evaluator.events}
	dollars = sum(evaluator.costModel.price(LoadStatus([(l, 0, m)]), events[e]) / 3 for e, l, m in zip(table['event'], table['load'], table['minutes']))
	energy = sum(feeder.loads[l]['avg_kw'] * m / 60 / 3 for l, m in zip(table['load'], table['minutes']))
	assert served == ['load_3132', 'load_3134', 'load_3135', 'load_3137'] and abs(sizer.impliedValue(row.mitigations[0], served) - dollars / energy) < 1e-6 * dollars / energy and dollars / energy > 10
	if not REoptMultiOutage.installed():
		unsized = sizer.size(row)
		assert isinstance(unsized.mitigations[0], SizedDER) and any('REopt is not installed' in w for w in warnings)
		return
	sized = search(sizer, evaluator, [row])[0][0]
	kinds = [m.kind for m in sized.portfolio.mitigations]
	assert 'generator' in kinds or 'battery' in kinds, (kinds, warnings)
	assert sized.totals['critical_customer_hours'] < evaluator.baseline().totals['critical_customer_hours'] and sized.totals['capex'] > 30000
	assert all('Sized by REopt' in m.row(0.07)['notes'] for m in sized.portfolio.mitigations)
	# At a value of lost load of nearly nothing, REopt builds nothing, and the row says so.
	cheap = parseCandidates('candidate,mitigation,element,params,unit_cost,fixed_cost\ncheap,reopt,l_3118_3132,serves=critical voll=0.01,0,30000', feeder, effectiveness, warnings)[0]
	nothing = sizer.size(cheap)
	assert [m.kind for m in nothing.mitigations] == ['reopt'] and nothing.capex() == 0 and 'REopt sized nothing' in nothing.mitigations[0].row(0.07)['notes'] + ''.join(nothing.state(feeder).backups[0].mitigations[0].notes)

def _testRuns(workDir):
	''' Full model runs through the framework: the defaults, the other options, a GridLAB-D circuit, and the page. '''
	modelLoc = pJoin(__neoMetaModel__._omfDir, 'data', 'Model', 'admin', 'Automated Testing of ' + modelName)
	shutil.rmtree(modelLoc, ignore_errors=True)
	new(modelLoc)
	__neoMetaModel__.runForeground(modelLoc)
	assert not os.path.isfile(pJoin(modelLoc, 'stderr.txt')), open(pJoin(modelLoc, 'stderr.txt')).read()
	with open(pJoin(modelLoc, 'allOutputData.json')) as f:
		outData = json.load(f)
	with open(pJoin(modelLoc, 'allInputData.json')) as f:
		inputs = json.load(f)
	summary = outData['summary']
	assert summary[0]['portfolio'].startswith('Baseline') and len(summary) == 8 and [row['rank'] for row in summary] == list(range(8))
	ratios = [row['benefit_cost_ratio'] for row in summary[1:]]
	assert ratios == sorted(ratios, reverse=True) and sum(row['origin'] == 'greedy' for row in summary) == 1
	assert len(outData['events']) == 26 and all(set(e['results']) == set(outData['portfolioNames']) for e in outData['events'])
	assert LOAD_COLORING_FILE in outData['mapHtml'] and sum(1 for name in outData['mapColumns'] if name.startswith('extent_')) == 8
	assert len(outData['suggestions']['rows']) > 3 and len(outData['backups']) == 1 and len(outData['criticalLoadTable']) == 4 and len(outData['zones']) == 10
	assert {row['category'] for row in outData['statistics']['byCause']} == {'vegetation', 'weather', 'unknown', 'equipment', 'wildlife', 'vehicle'}
	assert len(outData['statistics']['timeline']['months']) == 34 and set(outData['statistics']['timeline']['series']) == set(outData['portfolioNames'])
	assert inputs['loadNames'].count(',') == 193 and outData['settings']['extentEngine'] == 'zones+powerflow' and not outData['warnings'], outData['warnings']
	assert len([name for name in os.listdir(modelLoc) if name.startswith('circuit_')]) == 6
	# The other extent, event and cost options through the framework too, with names that could collide with the report's.
	altLoc = modelLoc + ' with alternative options'
	shutil.rmtree(altLoc, ignore_errors=True)
	new(altLoc)
	with open(pJoin(altLoc, 'allInputData.json')) as f:
		inputs = json.load(f)
	inputs.update({'extentMethod': 'downstream', 'useRecordedMeters': 'yes', 'powerFlowCheck': 'yes', 'recordYears': '', 'costModel': 'voll', 'searchMode': 'none', 'suggestCandidates': 'evaluate',
		'failureRates': 'component_type,cause,failures_per_year,per,repair_hours,repair_hours_sd,temporary_share\noverhead_line,weather,0.1,mile,4,2,0.5\nunderground_line,equipment,0.05,mile,8,0,0',
		'candidates': DEFAULT_CANDIDATES + 'element,vegetation,l_3030_3035,,5,0,4\nBaseline (no changes),recloser,l_3030_3040,,0,30000,20\n',
		'criticalLoads': 'load_3132:5,load_3134,load_3135,load_3137', 'criticalHourValue': '100', 'targetCriticalServedPct': '90', 'targetSaidi': '300', 'rankBy': 'net_benefit', 'exportLpnorm': 'yes',
		'momentaryMinutes': '1', 'mapEventLimit': '5', 'declaredScenarios': DEFAULT_DECLARED + 'l_3005_3008,strong wind,8,nri:SWND*0.05\n', 'censusTract': '19169000200'})
	with open(pJoin(altLoc, 'allInputData.json'), 'w') as f:
		json.dump(inputs, f, indent=4)
	__neoMetaModel__.runForeground(altLoc)
	assert not os.path.isfile(pJoin(altLoc, 'stderr.txt')), open(pJoin(altLoc, 'stderr.txt')).read()
	with open(pJoin(altLoc, 'allOutputData.json')) as f:
		altData = json.load(f)
	assert altData['settings']['extentEngine'] == 'record+downstream+powerflow' and altData['settings']['costModel'] == 'voll+utility+critical'
	assert len(altData['events']) > 200 and not altData['greedySteps'] and os.path.isfile(pJoin(altLoc, 'lpnorm_export.json'))
	names = altData['portfolioNames']
	assert 'element' in names and 'Baseline (no changes) (candidate)' in names and names.count('Baseline (no changes)') == 1 and any(n.startswith('Suggested: ') for n in names)
	assert all(isinstance(e['element'], str) and set(e['results']) == set(names) for e in altData['events'])
	nets = [row['net_benefit'] for row in altData['summary'][1:]]
	assert nets == sorted(nets, reverse=True) and all(row['meetsSaidi'] in (True, False) and row['meetsCriticalServed'] in (True, False) for row in altData['summary'])
	assert all(len(columns) == 5 for name, columns in altData['mapColumns'].items() if name.startswith('extent_'))
	assert any('added together' in w for w in altData['warnings'])
	# A GridLAB-D circuit: the co-op feeder with fuses, declared risks on a lateral, a recloser and line work as candidates.
	gldLoc = modelLoc + ' on a GridLAB-D circuit'
	shutil.rmtree(gldLoc, ignore_errors=True)
	new(gldLoc)
	os.remove(pJoin(gldLoc, DEFAULT_FEEDER + '.omd'))
	shutil.copyfile(Path(omf.omfDir, 'static', 'publicFeeders', 'Olin Barre Fault.omd'), pJoin(gldLoc, 'Olin Barre Fault.omd'))
	with open(pJoin(gldLoc, 'allInputData.json')) as f:
		inputs = json.load(f)
	inputs.update({'feederName1': 'Olin Barre Fault', 'protectiveDevices': 'device,element\n', 'criticalLoads': '62463020586', 'outageHistoryFileName': 'none.csv', 'customersFileName': 'none.csv',
		'declaredScenarios': 'element,cause,duration_hours,events_per_year\n17106 19501,tree contact,3,0.5\n17106,wind gust,0.03,2\n',
		'candidates': 'candidate,mitigation,element,params,unit_cost,fixed_cost,life_years\nTrim,vegetation,17106 19501,,5,0,4\nRecloser,recloser,17106,,0,30000,20\nBury,underground,below:R1203,,,,\n'})
	with open(pJoin(gldLoc, 'allInputData.json'), 'w') as f:
		json.dump(inputs, f, indent=4)
	__neoMetaModel__.runForeground(gldLoc)
	assert not os.path.isfile(pJoin(gldLoc, 'stderr.txt')), open(pJoin(gldLoc, 'stderr.txt')).read()
	with open(pJoin(gldLoc, 'allOutputData.json')) as f:
		gldData = json.load(f)
	assert gldData['settings']['circuit'] == 'gridlabd' and gldData['settings']['extentEngine'] == 'zones' and gldData['settings']['loads'] == 333
	assert any('GridLAB-D' in w for w in gldData['warnings']) and len(gldData['summary']) >= 4 and gldData['summary'][0]['saifi'] > 0
	# Fuses clear the permanent faults (the lateral's, and the feeder head's); nothing above the blink recloses, so the
	# source clears it.
	assert [e['results']['Baseline (no changes)']['device'] for e in gldData['events']] == ['R1203', 'R1182', 'source'] and gldData['events'][0]['element'] == '17106'
	assert any('does not apply to' in row['notes'] for row in gldData['mitigations'])
	# A circuit with nothing connected stops with the reason (run directly, so that the framework does not log an error).
	badLoc = modelLoc + ' on a broken circuit'
	shutil.rmtree(badLoc, ignore_errors=True)
	new(badLoc)
	os.remove(pJoin(badLoc, DEFAULT_FEEDER + '.omd'))
	shutil.copyfile(Path(omf.omfDir, 'static', 'publicFeeders', 'greensboro_NC_rural.omd'), pJoin(badLoc, 'greensboro_NC_rural.omd'))
	try:
		work(badLoc, defaultInputs())
	except Exception as e:
		assert 'No loads are connected to the source bus' in str(e), e
	else:
		raise AssertionError('a circuit without connected loads should have stopped the run')
	for loc in (altLoc, gldLoc, badLoc):
		shutil.rmtree(loc, ignore_errors=True)
	__neoMetaModel__.renderAndShow(modelLoc)

def _tests():
	''' Unit tests of each part, the design deck's three user stories, parity with the older models, and full model runs.
	Usage: python -m omf.models.outageResilience (omf.runAllTests picks this up for CI). Defaults: no arguments; the REopt
	sizing test runs REopt only where omf's REopt is already installed. '''
	omdPath = Path(omf.omfDir, 'static', 'publicFeeders', DEFAULT_FEEDER + '.omd')
	testDir = Path(omf.omfDir, 'static', 'testFiles', 'outageResilience')
	workDir = Path(tempfile.mkdtemp(prefix='outageResilience_test_'))
	_testInputs()
	_testHelpers()
	tree = dssConvert.omdToTree(str(omdPath))
	warnings = []
	feeder = Feeder(tree, DEFAULT_DEVICES, warnings)
	# Customers: file counts and classes, fallbacks, critical flags and weights.
	customers = Customers(feeder, testDir / DEFAULT_CUSTOMERS, 'load_3132,load_3134,load_3135,load_3137,not_a_load', 1.0, warnings)
	assert any('not_a_load' in w for w in warnings)
	assert customers.table['load_3132']['class'] == 'public' and customers.count('load_3132') == 1
	assert customers.isCritical('load_3137') and not customers.isCritical('load_1003') and customers.weight('load_3137') == 1 and customers.weight('load_1003') == 0
	assert 1000 < customers.total < 1300, customers.total
	assert Customers(feeder, testDir / DEFAULT_CUSTOMERS, 'load_3132:2.5', 1.0).weight('load_3132') == 2.5
	info = Customers(feeder, Path(omf.omfDir, 'static', 'testFiles', 'restoration', 'customerInfoExample.csv'), '', 2.0)
	assert info.table['load_3132']['class'] == 'public' and info.count('load_1003') == max(1, round(feeder.loads['load_1003']['avg_kw'] / 2.0))
	effectiveness = parseEffectiveness(DEFAULT_EFFECTIVENESS_CSV, warnings)
	candidates = {p.name: p for p in parseCandidates(DEFAULT_CANDIDATES, feeder, effectiveness, warnings, parseCosts(DEFAULT_COSTS_CSV, warnings))}
	assert len(candidates) == 6, list(candidates)
	withDer = _testFeeder(tree, feeder, customers, workDir)
	_testGridlabd()
	_testProtectedDss()
	history = _testEvents(feeder, testDir, workDir)
	zones, tieState, tie2, beyond = _testExtent(feeder, customers, history, candidates, workDir)
	_testIndicesAndCosts(feeder, customers, history, testDir)
	_testCandidates(feeder, effectiveness)
	_testBackup(feeder, withDer, customers, candidates, zones, effectiveness)
	_testEvaluator(feeder, customers, history, candidates, zones, effectiveness, workDir)
	_testReopt(feeder, customers, history, zones, effectiveness, workDir)
	shutil.rmtree(workDir, ignore_errors=True)
	_testRuns(workDir)

if __name__ == '__main__':
	_tests()
