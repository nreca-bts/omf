"""
Read, write, lay out, and convert OMF transmission-network models, including CIM and
pandapower representations.
"""

import os, json, re, tempfile, shutil, fileinput, webbrowser
import networkx as nx
import numpy as np
import omf

# The bus, gen and branch tables of a network, with each table's keys in MATPOWER column order.
_MATPOWER_COLUMNS = {
	'bus': ['bus_i', 'type', 'Pd', 'Qd', 'Gs', 'Bs', 'area', 'Vm', 'Va', 'baseKV', 'zone', 'Vmax', 'Vmin'],
	'gen': ['bus', 'Pg', 'Qg', 'Qmax', 'Qmin', 'Vg', 'mBase', 'status', 'Pmax', 'Pmin', 'Pc1', 'Pc2', 'Qc1min', 'Qc1max', 'Qc2min', 'Qc2max', 'ramp_agc', 'ramp_10', 'ramp_30', 'ramp_q', 'apf'],
	'branch': ['fbus', 'tbus', 'r', 'x', 'b', 'rateA', 'rateB', 'rateC', 'ratio', 'angle', 'status', 'angmin', 'angmax']}

def parse(inputStr, filePath=True):
	''' Parse a MAT into an omf.network json. This is so we can walk the json, change things in bulk, etc.
	Input can be a filepath or MAT string. Raises ValueError if the MAT file/string does not contain valid data.
	'''
	matDict = _dictConversion(inputStr, filePath)
	return matDict

def parseCim(inputFiles, cgmes_version='2.4.15'):
	''' Parse CGMES/CIM XML or ZIP files into an omf.network json using pandapower's CIM importer.

	Input can be a filepath or a list of filepaths. Raises ValueError if the files cannot be converted.
	'''
	if isinstance(inputFiles, str):
		file_list = [inputFiles]
	else:
		file_list = list(inputFiles or [])
	if not file_list:
		raise ValueError('No CGMES/CIM files were provided.')
	from_cim = _get_pandapower_from_cim()
	try:
		pp_net = from_cim(file_list=file_list, cgmes_version=cgmes_version)
		return _pandapower_net_to_omt(pp_net)
	except ValueError:
		raise
	except Exception as err:
		raise ValueError('CGMES/CIM files could not be converted by pandapower.') from err

def write(inNet):
	"""Return the MATPOWER power flow case as a single string."""
	return ''.join(netToMat(inNet, 'omf_case'))


def save(inNet, outPath):
	''' Write out an .omt for a inNet. '''
	with open(outPath, 'w') as outFile:
		json.dump(inNet, outFile, indent=4)

def layout(inNet):
	''' Add synthetic lat/lon data to a graph to give it a nice human-readable shape. '''
	nxG = netToNxGraph(inNet)
	inNet = latlonToNet(nxG, inNet)

def _dictConversion(inputStr, filePath=True):
	"""Read literal MATPOWER v2 assignments without executing MATLAB code."""
	if filePath:
		with open(inputStr, encoding='utf-8-sig', errors='replace') as source:
			text = source.read()
	elif isinstance(inputStr, str):
		text = inputStr
	else:
		text = '\n'.join(inputStr)
	# Remove line comments before looking for assignments or splitting rows.
	text = re.sub(r'%[^\r\n]*', '', text.lstrip('\ufeff'))
	text = re.sub(r'\.\.\.[ \t]*\r?\n', ' ', text)
	network = {'baseMVA': '100.0', 'mpcVersion': '2.0', 'bus': {}, 'gen': {}, 'branch': {}}
	for field in ('version', 'baseMVA', *_MATPOWER_COLUMNS, 'gencost'):
		assignment = re.search(rf'(?im)(?:^|;)\s*mpc\.{field}\s*=\s*', text)
		if not assignment:
			continue
		value = text[assignment.end():]
		if field in ('version', 'baseMVA'):
			literal = re.split(r'[;\r\n]', value, maxsplit=1)[0].strip().strip('"\'')
			number = float(literal)
			if field == 'version':
				if number != 2:
					raise ValueError('Only MATPOWER version 2 is supported.')
			elif not np.isfinite(number) or number <= 0:
				raise ValueError('MATPOWER baseMVA must be positive and finite.')
			else:
				network['baseMVA'] = literal
			continue

		matrix = re.match(r'\[([^\]]*)\][ \t]*(?:;|\r?\n|$)', value)
		if not matrix:
			raise ValueError(f'Expected a numeric matrix for mpc.{field}.')
		table = [re.split(r'\s*,\s*|\s+', line.strip())
			for line in re.split(r'[;\r\n]', matrix.group(1)) if line.strip()]
		if field == 'gencost':
			_attach_generator_costs(network, table)
			continue
		keys = _MATPOWER_COLUMNS[field]
		rows = network[field]
		for cells in table:
			# A generator may omit the trailing v2 capability and ramp columns.
			minimum = 10 if field == 'gen' else len(keys)
			if len(cells) < minimum or any(np.isnan(float(cell)) for cell in cells):
				raise ValueError(f'Invalid mpc.{field} row {len(rows) + 1}.')
			row = dict(zip(keys, cells + ['0'] * max(0, len(keys) - len(cells))))
			# Keep graph keys identical when the same bus is written as 1, 1.0 or 1e0.
			for key in ('bus_i', 'bus', 'fbus', 'tbus'):
				if key in row:
					bus = float(row[key])
					if not bus.is_integer() or bus < 0:
						raise ValueError(f'Invalid bus number in mpc.{field}.')
					row[key] = str(int(bus))
			rows[str(len(rows) + 1)] = row

	_validate_topology(network)
	return network


def _validate_topology(network):
	"""Check imported and edited network identities before PYPOWER renumbers buses."""
	buses = {float(bus['bus_i']) for bus in network['bus'].values()}
	if not buses or len(buses) != len(network['bus']) or any(not b.is_integer() or b < 0 for b in buses):
		raise ValueError('MATPOWER needs a nonempty bus table with unique nonnegative integer bus numbers.')
	for field, refs in [('gen', ('bus',)), ('branch', ('fbus', 'tbus'))]:
		if any(float(row[key]) not in buses for row in network[field].values() for key in refs):
			raise ValueError(f'Unknown bus number in mpc.{field}.')
	if any(float(row['type']) not in (1, 2, 3, 4) for row in network['bus'].values()):
		raise ValueError('MATPOWER bus type must be 1 (PQ), 2 (PV), 3 (slack) or 4 (isolated).')
	# PYPOWER multiplies the line admittance by status, so values other
	# than 0 and 1 silently change the physical power flow.
	if any(float(row['status']) not in (0, 1) for row in network['branch'].values()):
		raise ValueError('MATPOWER branch status must be 0 (offline) or 1 (online).')


def _attach_generator_costs(network, rows):
	"""MATPOWER orders all active cost rows first, then optionally all reactive cost rows."""
	if not len(rows):
		return
	generators = list(network['gen'].values())
	count = len(generators)
	if len(rows) not in (count, 2 * count):
		raise ValueError('MATPOWER gencost needs one active cost per generator and optionally one reactive cost per generator.')
	for index, row in enumerate(rows):
		values = [str(v) for v in row]
		if len(values) < 4:
			raise ValueError('Incomplete MATPOWER generator cost row.')
		if not all(np.isfinite(float(v)) for v in values):
			raise ValueError('MATPOWER generator cost coefficients must be finite.')
		field = 'gencost' if index < count else 'gencostQ'
		generators[index % count][field] = ' '.join(values)


def _get_pandapower_from_cim():
	''' Return pandapower's from_cim callable across supported pandapower package layouts. '''
	try:
		from pandapower.converter.cim.cim2pp.from_cim import from_cim
	except Exception as first_err:
		try:
			from pandapower.converter.cim import from_cim
			if not callable(from_cim) and hasattr(from_cim, 'from_cim'):
				from_cim = from_cim.from_cim
		except Exception as second_err:
			raise ImportError('The installed pandapower package does not include the CGMES/CIM converter.') from second_err
		if not callable(from_cim):
			raise ImportError('The installed pandapower package does not include the CGMES/CIM converter.') from first_err
	return from_cim

def _pandapower_net_to_omt(pp_net):
	''' Convert a pandapower net into the MATPOWER-shaped OMT dictionary used by transEdit.html. '''
	try:
		from pandapower.converter import to_mpc
	except Exception as err:
		raise ImportError('The installed pandapower package does not include MATPOWER conversion support.') from err
	if not pp_net.dcline.empty:
		# Unlike runpp, to_mpc skips the terminal injections and voltage
		# controls for HVDC links. Use the same equivalent circuit as runpp.
		from copy import deepcopy
		from pandapower.auxiliary import _add_dcline_gens
		pp_net = deepcopy(pp_net)
		_add_dcline_gens(pp_net)
	try:
		mpc_wrapper = to_mpc(pp_net, init='flat', calculate_voltage_angles=True, check_connectivity=False)
	except TypeError:
		mpc_wrapper = to_mpc(pp_net, init='flat')
	mpc = mpc_wrapper.get('mpc', mpc_wrapper)
	network = {
		"baseMVA": _matpower_value_to_string(mpc.get('baseMVA', 100)),
		"mpcVersion": str(mpc.get('version', '2')),
		"bus": {},
		"gen": {},
		"branch": {}
	}
	for table, keys in _MATPOWER_COLUMNS.items():
		for i, row in enumerate(mpc.get(table, [])):
			network[table][str(i + 1)] = _matpower_row_to_dict(row, keys)
	if not network['bus']:
		raise ValueError('CGMES/CIM files did not produce any buses.')
	_restore_external_grid_limits(pp_net, mpc, network)
	# Pandapower exports these pi-model shunts separately from its MATPOWER
	# rows. Keep them with the branch through edits, switching and deletion.
	for field in ('branch_g', 'branch_g_asym', 'branch_b_asym'):
		if field in mpc:
			for branch, value in zip(network['branch'].values(), mpc[field]):
				if value:
					branch[field] = _matpower_value_to_string(value)
	_attach_generator_costs(network, mpc.get('gencost', []))
	_add_pandapower_bus_coordinates(pp_net, network)
	return network

def _restore_external_grid_limits(pp_net, mpc, network):
	"""A power flow export gives external grids placeholder P limits and zero Q range."""
	from pandas import isna
	lookup = pp_net._pd2ppc_lookups.get('ext_grid')
	if lookup is None:
		return
	# Pandapower's lookup uses unfiltered generator rows. Only in-service
	# units at connected buses are in the MATPOWER table.
	rows = dict(zip(np.flatnonzero(mpc['internal']['gen_is']), network['gen'].values()))
	for index, source in pp_net.ext_grid.iterrows():
		gen = rows.get(lookup[index]) if index < len(lookup) else None
		if gen is None:
			continue
		for quantity, unit in [('p', 'mw'), ('q', 'mvar')]:
			# Use pandapower's ordinary generator defaults for unspecified limits.
			limit = pp_net._options[quantity + '_lim_default']
			for bound, default in [('min', -limit), ('max', limit)]:
				value = source.get(f'{bound}_{quantity}_{unit}')
				gen[quantity.upper() + bound] = _matpower_value_to_string(default if isna(value) else value)

def _matpower_row_to_dict(row, keys):
	"""
	Internal helper for transmission matpower row to dict processing.
	"""
	return {key: _matpower_value_to_string(row[i]) if i < len(row) else '0' for i, key in enumerate(keys)}

def _matpower_value_to_string(value):
	"""
	Internal helper for transmission matpower value to string processing.
	"""
	try:
		numeric_value = float(value)
	except (TypeError, ValueError):
		return str(value)
	if numeric_value != numeric_value:
		return '0'
	if numeric_value.is_integer():
		return str(int(numeric_value))
	return format(numeric_value, '.12g')

def _add_pandapower_bus_coordinates(pp_net, network):
	''' Preserve CGMES GL/DL coordinates from pandapower when the import provides them. '''
	if not hasattr(pp_net, 'bus') or pp_net.bus is None:
		return
	bus_lookup = getattr(pp_net, '_pd2ppc_lookups', {}).get('bus')
	bus_by_i = {bus.get('bus_i'): bus for bus in network['bus'].values()}
	for pp_bus_index, pp_bus in pp_net.bus.iterrows():
		coords = _extract_pandapower_point(pp_bus.get('geo'))
		if coords is None:
			coords = _extract_pandapower_point(pp_bus.get('diagram'))
		if coords is None:
			continue
		try:
			ppc_bus_index = int(bus_lookup[int(pp_bus_index)])
		except Exception:
			ppc_bus_index = int(pp_bus_index)
		# pandapower's lookup indexes PPC rows from zero. to_mpc adds one
		# to every bus number, including rows whose predecessor also exists.
		bus = bus_by_i.get(str(ppc_bus_index + 1))
		if bus is not None:
			bus['longitude'], bus['latitude'] = coords
	# A CIM diagram may omit buses, including auxiliary buses created during
	# conversion. Anchor its known points and lay out only the missing ones.
	points = {key: (bus['longitude'], bus['latitude']) for key, bus in bus_by_i.items()
		if 'longitude' in bus and 'latitude' in bus}
	if points and len(points) < len(bus_by_i):
		coordinates = np.array(list(points.values()))
		origin = coordinates.min(axis=0)
		scale = np.ptp(coordinates, axis=0).max() or 1.0
		anchors = {key: (point - origin) / scale for key, point in points.items()}
		positions = nx.spring_layout(netToNxGraph(network), pos=anchors, fixed=list(anchors), seed=0)
		for key in bus_by_i.keys() - points.keys():
			bus = bus_by_i[key]
			bus['longitude'], bus['latitude'] = map(float, origin + scale * positions[key])

def _extract_pandapower_point(raw_geo):
	"""
	Internal helper for transmission extract pandapower point processing.
	"""
	try:
		geo = json.loads(raw_geo) if isinstance(raw_geo, str) else raw_geo
		coords = geo.get('coordinates') if isinstance(geo, dict) else None
		if not isinstance(coords, list) or len(coords) < 2 or isinstance(coords[0], list):
			return None
		point = [float(coords[0]), float(coords[1])]
		return point if np.isfinite(point).all() else None
	except Exception:
		return None

def netToNxGraph(inNet):
	''' Convert network.omt to networkx graph. '''
	outGraph = nx.Graph()
	for compType in ['bus','gen','branch']:
		for idNum, item in inNet[compType].items():
			if 'fbus' in item.keys():
				outGraph.add_edge(item['fbus'],item['tbus'],attr_dict={'type':'branch'})
			elif compType=='bus':
				if item.get('bus_i',0) in outGraph:
					# Edge already led to node's addition, so just set the attributes:
					outGraph.node[item['bus_i']]['type']='bus'
				else:
					outGraph.add_node(item['bus_i'])
			elif compType=='gen':
				pass
	return outGraph

def latlonToNet(inGraph, inNet):
	''' Add lat/lon information to network json. '''
	cleanG = nx.Graph(inGraph.edges())
	cleanG.add_nodes_from(inGraph)
	# pos = nx.nx_agraph.graphviz_layout(cleanG, prog='neato')
	pos = nx.kamada_kawai_layout(cleanG)
	pos = {k:(1000 * pos[k][0],1000 * pos[k][1]) for k in pos} # get out of array notation
	for idnum, item in inNet['bus'].items():
		obName = item.get('bus_i')
		thisPos = pos.get(obName, None)
		if thisPos != None:
			inNet['bus'][idnum]['longitude'] = thisPos[0]
			inNet['bus'][idnum]['latitude'] = thisPos[1]
	return inNet

def _with_branch_shunts(network):
	"""Express extra pandapower branch admittances as MATPOWER bus shunts."""
	buses = {key: row.copy() for key, row in network['bus'].items()}
	by_number = {float(row['bus_i']): row for row in buses.values()}
	half_base = float(network.get('baseMVA', 100)) / 2
	for branch in network['branch'].values():
		g = float(branch.get('branch_g', 0))
		dg = float(branch.get('branch_g_asym', 0))
		db = float(branch.get('branch_b_asym', 0))
		if not (g or dg or db) or float(branch['status']) <= 0:
			continue
		start, end = (by_number[float(branch[key])] for key in ('fbus', 'tbus'))
		if float(start['type']) == 4 or float(end['type']) == 4:
			continue
		# The from-end shunt sees the voltage behind the ideal transformer.
		# MATPOWER already applies the symmetric part of b at both ends.
		tap = float(branch['ratio']) or 1
		start['Gs'] = float(start['Gs']) + half_base * g / tap**2
		end['Gs'] = float(end['Gs']) + half_base * (g + dg)
		end['Bs'] = float(end['Bs']) + half_base * db
	return dict(network, bus=buses)


def netToMat(inNet, networkName):
	'''Convert a network dict to .m string. '''
	_validate_topology(inNet)
	inNet = _with_branch_shunts(inNet)
	# Write header.
	matStr = []
	matStr.append('function mpc = '+networkName+'\n')
	matStr.append('%'+networkName+'\tThis is an OMF.network() generated .m file created from the transmission network saved in '+networkName+'.omt'+'\n')
	matStr.append('\n')
	if float(inNet.get('mpcVersion', 2)) != 2:
		raise ValueError('Only MATPOWER version 2 is supported.')
	matStr.append("%% MATPOWER Case Format : Version 2\n")
	matStr.append("mpc.version = '2';\n")
	matStr.append('\n')
	matStr.append('%%-----  Power Flow Data  -----%%\n')
	# Write bus voltage.
	matStr.append('%% system MVA base\n')
	matStr.append('mpc.baseMVA = '+str(inNet.get('baseMVA','100'))+';\n')
	matStr.append('\n')
	# Write bus/gen/branch data.
	for electrical, electricalKey in _MATPOWER_COLUMNS.items():
		matStr.append('%% '+electrical+' data\n')
		matStr.append('%\t'+'\t'.join(str(x) for x in electricalKey)+'\n')
		matStr.append('mpc.'+electrical+' = [\n')
		for valueDict in inNet[electrical].values():
			electricalValues = '\t'.join(str(valueDict[val]) for val in electricalKey)
			matStr.append('\t'+electricalValues+';\n')
		matStr.append('];\n')
		matStr.append('\n')
	# Keep costs on generator records so deleting or reordering a generator moves its costs with it.
	generators = inNet['gen'].values()
	cost_rows = []
	for field in ('gencost', 'gencostQ'):
		if any(field in gen for gen in generators):
			if any(field not in gen for gen in generators) or (field == 'gencostQ' and not cost_rows):
				raise ValueError(f'Add {field} to every generator before exporting its MATPOWER cost table.')
			cost_rows.extend(gen[field].split() for gen in generators)
	if cost_rows:
		width = max(len(row) for row in cost_rows)
		matStr.append('mpc.gencost = [\n')
		for row in cost_rows:
			matStr.append('\t' + '\t'.join(row + ['0'] * (width - len(row))) + ';\n')
		matStr.append('];\n')
	return matStr

def netToPpc(inNet):
	''' Convert a network dict to a PYPOWER case: baseMVA and the bus, gen and branch tables as arrays in MATPOWER column order. '''
	_validate_topology(inNet)
	inNet = _with_branch_shunts(inNet)
	ppc = {'baseMVA': float(inNet.get('baseMVA', '100'))}
	for table, keys in _MATPOWER_COLUMNS.items():
		ppc[table] = np.array([[float(row[key]) for key in keys] for row in inNet[table].values()]).reshape(-1, len(keys))
	return ppc

def get_file_contents(filepath):
	"""
	Return the file contents needed by this workflow.
	"""
	with open(filepath) as f:
		return f.read()

def get_abs_path(relative_path):
	"""
	Return the abs path needed by this workflow.
	"""
	return os.path.join(os.path.dirname(os.path.abspath(__file__)), relative_path)

def viz(omt_filepath, output_path=None, output_name="viewer.html", open_file=True):
	"""
	Get a path to an .omt file that was saved on the server after a grip API consumer POSTed their desired .omt file.
	Render the .omt file data using the transEdit.html template and injected library code.
	"""
	if output_path is None:
		viewer_path = os.path.join(tempfile.mkdtemp(), output_name)
	else:
		viewer_path = os.path.join(output_path, output_name)
	shutil.copy(os.path.join(os.path.dirname(__file__), "templates/transEdit.html"), viewer_path)
	for line in fileinput.input(viewer_path, inplace=1):
		if line.lstrip().startswith("<script>networkData="):
			print("<script>networkData={}</script>".format(get_file_contents(omt_filepath)))
		elif line.lstrip().startswith('<script type="text/javascript" src="/static/svg-pan-zoom.js">'):
			print('<script type="text/javascript">{}</script>'.format(get_file_contents(os.path.join(os.path.dirname(__file__), "static/svg-pan-zoom.js"))))
		elif line.lstrip().startswith('<script type="text/javascript" src="/static/omf.js">'):
			print('<script type="text/javascript">{}</script>'.format(get_file_contents(os.path.join(os.path.dirname(__file__), "static/omf.js"))))
		elif line.lstrip().startswith('<script type="text/javascript" src="/static/jquery-1.9.1.js">'):
			print('<script type="text/javascript">{}</script>'.format(get_file_contents(os.path.join(os.path.dirname(__file__), "static/jquery-1.9.1.js"))))
		elif line.lstrip().startswith('<link rel="stylesheet" href="/static/omf.css"/>'):
			print('<style>{}</style>'.format(get_file_contents(os.path.join(os.path.dirname(__file__), "static/omf.css"))))
		elif line.lstrip().startswith('<link rel="shortcut icon" href="/static/favicon.ico"/>'):
			print('<link rel="shortcut icon" href="data:image/x-icon;base64,AAABAAEAEBAQAAAAAAAoAQAAFgAAACgAAAAQAAAAIAAAAAEABAAAAAAAgAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAioqKAGlpaQDU1NQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAIiIiIiIiIAAgACAAIAAgACAzIzMjMyMwIDAgMCAwIDAiIiIiIiIgMCAwEDAgMCAwIDMTMyMzIzAgMBAwIDAgMCIiIiIiIiAwIDAQMCAwIDAgMxMzIzMjMCAwEDAgMCAwIiIiIiIiIDAAMAAwADAAMAAzMzMzMzMwAAAAAAAAAAAABwAAd3cAAEABAABVVQAAAAUAAFVVAABAAQAAVVUAAAAFAABVVQAAQAEAAFVVAAAABQAA3d0AAMABAAD//wAA"/>')
		elif line.lstrip().startswith('{%'):
			print("")
		else:
			print(line.rstrip())
	if open_file is True:
		webbrowser.open_new("file://" + viewer_path)


def _tests():
	# Parse mat to dictionary.
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	networkName = 'case9'
	netPath = os.path.join(omf.omfDir, 'static', 'testFiles', networkName + '.m')
	print('NETPATH', netPath)
	os.system(f'ls {os.path.dirname(netPath)}')
	networkJson = parse(netPath, filePath=True)
	keyLen = len(networkJson.keys())
	print('Parsed MAT file with %s buses, %s generators, and %s branches.'%(len(networkJson['bus']),len(networkJson['gen']),len(networkJson['branch'])))
	# Use python nxgraph to add lat/lon to .omt.json.
	nxG = netToNxGraph(networkJson)
	networkJson = latlonToNet(nxG, networkJson)
	import tempfile
	temp_dir = tempfile.mkdtemp()
	omt_path = os.path.join(temp_dir, networkName + '.omt')
	with open(omt_path,'w') as inFile:
	#with open(pJoin(os.getcwd(),'scratch','transmission','outData',networkName+'.omt'),'w') as inFile:
		json.dump(networkJson, inFile, indent=4)
	print('Wrote network to: %s' % (omt_path))
	#print('Wrote network to: %s'%(pJoin(os.getcwd(),'scratch','transmission','outData',networkName+'.omt')))
	# Convert back to .mat and run matpower.
	matStr = netToMat(networkJson, networkName)
	mat_path = os.path.join(temp_dir, networkName + '.m')
	with open(mat_path, 'w') as outMat:
	#with open(pJoin(os.getcwd(),'scratch','transmission','outData',networkName+'.m'),'w') as outMat:
		for row in matStr: outMat.write(row)
	print('Converted .omt back to .m at: %s' % (mat_path))
	# Draw it.
	# viz(omt_path)
	#print('Converted .omt back to .m at: %s'%(pJoin(os.getcwd(),'scratch','transmission','outData',networkName+'.m')))
	#inputDict = {
	#	'algorithm' : 'FDBX',
	#	'model' : 'DC',
	#	'iteration' : 10,
	#	'tolerance' : math.pow(10,-8),
	#	'genLimits' : 0,
	#	}
	#matpower.runSim(os.path.join(temp_dir, networkName), inputDict, debug=False)
	#matpower.runSim(pJoin(os.getcwd(),'scratch','transmission','outData',networkName), inputDict, debug=False)

if __name__ == '__main__':
	_tests()
