"""
Convert feeder models between OpenDSS, GridLAB-D, and OMF tree representations.

import_circuit() imports an OpenDSS circuit as a user uploads it, a .dss file or a zipped folder. OpenDSS itself reads the upload and saves
the circuit, and the saved files become one clean .dss file in omf's strict form, which dssToTree() and dssToOmd() accept. The import
solves the original and the clean file and compares them, and it writes what it found into importWarning.txt beside the clean file.
OpenDSS runs in helper processes, each of which starts this file with "--worker". So this file imports only the standard library and
networkx at its top, and its main block runs the helper before anything else.

Usage:
	python dssConvert.py    # run the tests, _testsFull(), which also imports omf's IEEE 13 and IEEE 37 files and one file of each kind of issue
"""

# cyme_to_dss and dss_to_gld need NREL's ditto: `pip install 'git+https://github.com/NatLabRockies/ditto.git@master#egg=ditto[all]'`
import os
import re
import sys
import json
import math
import stat
import shutil
import random
import inspect
import zipfile
import warnings
import tempfile
import subprocess
import networkx as nx
from collections import defaultdict

# Wireframe for new OMD objects:
newFeederWireframe = {
	"links":[],
	"hiddenLinks":[],
	"nodes":[],
	"hiddenNodes":[],
	"layoutVars":{"theta":"0.8","gravity":"0.01","friction":"0.9","linkStrength":"5","linkDistance":"5","charge":"-5"},
	"tree": {},
	"attachments":{}
}

def cyme_to_dss(cyme_dir, out_path, inter_dir=None):
	''' Converts cyme txt files into an opendss file with nrel/ditto.
	Need equipment.txt, load.txt, and network.txt in cyme_dir '''
	if inter_dir:
		tdir = inter_dir
	else:
		tdir = tempfile.mkdtemp()
	print('Ditto Conversion Dir:', tdir)
	root = os.path.abspath(cyme_dir)
	cmd = f'ditto-cli convert --from cyme --input "{root}" --to opendss --output {tdir}'
	os.system(cmd)
	dss_to_clean_via_save(f'{tdir}/Master.dss', out_path)

def gld_to_dss(glm_path, out_path, inter_dir=None):
	''' Convert a GridLAB-D .glm to an OpenDSS file with gldToDss.gldTreeToDss and return its {gridlabdNodeName:
	dssBusName} map. inter_dir is unused. '''
	from omf.solvers.gridlabd import feeder # Imported here because feeder imports this module.
	from omf.solvers.opendss.gldToDss import gldTreeToDss
	return gldTreeToDss(feeder.load(glm_path)['tree'], out_path)

def dss_to_gld(opendss_path, out_path, inter_dir=None):
	''' Converts opendss files to GridLAB-D with nrel/ditto'''
	#TODO: test.
	if inter_dir:
		tdir = inter_dir
	else:
		tdir = tempfile.mkdtemp()
	print('Ditto Conversion Dir:', tdir)
	root = os.path.abspath(opendss_path)
	cmd = f'ditto-cli convert --from opendss --input "{root}" --to glm --output {tdir}'
	os.system(cmd)
	dss_to_clean_via_save(f'{tdir}/Master.dss', out_path)

def fix_repeated_keys(line_str):
	''' Take a DSS transformer line and merge the repeated keys.'''
	line = line_str.split(' ')
	verb = line[0]
	pairs = line[1:]
	pair_pairs = [p.split('=') for p in pairs]
	d = defaultdict(list)
	for k, v in pair_pairs:
		d[k].append(v)
	out_str = f'{verb} '
	for k,v in d.items():
		if len(v) == 1:
			out_str = out_str + f'{k}={v[0]} '
		elif len(v)	> 1:
			if k == 'wdg':
				continue #drop wdg keys
			if k == '%r':
				k = '%rs'
			out_str = out_str + f'{k}=[{",".join(v)}] '
	return out_str

def dss_to_clean_via_save(dss_file, clean_out_path, add_pf_syntax=True, clean_up=False, fix_rptd_keys=True):
	'''Updated function for OpenDSS v1.7.4 which does everything differently from earlier versions...
	Converts raw OpenDSS circuit definition files to the *.clean.dss syntax required by OMF.
	This version uses the opendss save functionality to better preserve dss syntax.'''
	# Execute opendss's save command reliably on a circuit. opendssdirect fails at this.
	import os, re, shutil, subprocess
	dirname = os.path.dirname(dss_file)
	shutil.rmtree(f'{dirname}/SAVED_DSS', ignore_errors=True)
	# Make a dss file that can reliably save a dang circuit.
	contents = open(dss_file,'r').read()
	contents += '\nsave circuit dir=SAVED_DSS'
	with open(f'{dirname}/saver.dss','w') as saver_file:
		saver_file.write(contents)
	# Run that saver file.
	subprocess.run(['opendsscmd', 'saver.dss'], cwd=dirname)
	dss_folder_path = f'{dirname}/SAVED_DSS'
	# Get the object file paths
	ob_files = os.listdir(f'{dss_folder_path}')
	oops_folders = [x for x in ob_files if os.path.isdir(f'{dss_folder_path}/{x}')]
	# HACK: Handle subfolders
	for folder in oops_folders:
		ob_files.extend([f'{folder}/{x}' for x in os.listdir(f'{dss_folder_path}/{folder}')])
		ob_files.remove(folder)
	# Generate clean each of the object files.
	clean_copies = {}
	print('All files detected:', ob_files)
	for fname in ob_files:
		with open(f'{dss_folder_path}/{fname}', 'r') as ob_file:
			ob_data = ob_file.read().lower() # lowercase everything
			ob_data = ob_data.replace('"', '') # remove quote characters
			ob_data = ob_data.replace('\t', ' ') # tabs to spaces
			ob_data = re.sub(r' +', r' ', ob_data) # remove consecutive spaces
			ob_data = re.sub(r'(^ +| +$)', r'', ob_data) # remove leading and trailing whitespace
			ob_data = ob_data.replace('\n~', '') # remove tildes
			ob_data = re.sub(r' *, *', r',', ob_data) # remove spaces around commas
			ob_data = re.sub(r', *(\]|\))', r'\1', ob_data) # remove empty final list items
			ob_data = re.sub(r' +\| +', '|', ob_data) # remove spaces around bar characters
			ob_data = re.sub(r'(\[|\() *', r'\1', ob_data) # remove spaces after list start
			ob_data = re.sub(r' *(\]|\))', r'\1', ob_data) # remove spaces before list end
			ob_data = re.sub(r'(new|edit) ', r'\1 object=', ob_data) # add object= key
			ob_data = re.sub(r'(\d) +(\d|\-)', r'\1,\2', ob_data) # replace space-separated lists with comma-separated
			ob_data = re.sub(r'(\d) +(\d|\-)', r'\1,\2', ob_data) # HACK: second space-sep replacement to make sure it works
			ob_data = re.sub(r'zipv=([\d\.\-,]+)', r'zipv=(\1)', ob_data) # HACK: fix zipv with missing parens
			ob_data = re.sub(r'(redirect |buscoords |giscoords |makebuslist)', r'! \1', ob_data) # remove troublesome Master.dss redirects.
			clean_copies[fname.lower()] = ob_data
	# Move subfolder data into main folder content list
	# Need to loop through list(clean_copies.keys()), not clean_copies because otherwise you may change dict keys while iterating through that dict, causing an error
	for fname in list(clean_copies.keys()):
		if '/' in fname:
			folder, sub_fname = fname.split('/')
			if sub_fname in clean_copies:
				print(f'WARNING! Combining {sub_fname} with other subfolder data')
				clean_copies[sub_fname] += '\n\n\n' + clean_copies[fname]
			else:
				clean_copies[sub_fname] = clean_copies[fname]
			del clean_copies[fname]
	print('CLEAN COPIES AFTER MERGE:', clean_copies.keys())
	# Special handling for buscoords
	if 'buscoords.dss' in clean_copies:
		bus_data = clean_copies['buscoords.dss']
		nice_buses = re.sub(r'([\w_\-\.]+),([\w_\-\.]+),([\w_\-\.]+)', r'setbusxy bus=\1 x=\2 y=\3', bus_data)
		clean_copies['buscoords.dss'] = 'makebuslist\n' + nice_buses
	#HACK: This is the order in which things need to be inserted or opendss errors out. Lame! Also note that pluralized things are from subfolders.
	CANONICAL_DSS_ORDER = ['master.dss', 'loadshape.dss', 'vsource.dss', 'transformer.dss', 'transformers.dss', 'reactor.dss', 'regcontrol.dss', 'cndata.dss', 'wiredata.dss', 'linegeometry.dss', 'linecode.dss', 'spectrum.dss', 'swtcontrol.dss', 'tcc_curve.dss', 'capacitor.dss', 'capacitors.dss', 'growthshape.dss', 'line.dss', 'branches.dss', 'capcontrol.dss', 'generator.dss', 'pvsystem.dss', 'load.dss', 'loads.dss', 'energymeter.dss', 'fault.dss', 'relay.dss', 'recloser.dss', 'fuse.dss', 'indmach012.dss', 'monitor.dss', 'buscoords.dss', 'busvoltagebases.dss']
	# Note files we got that aren't in canonical files:
	for fname in clean_copies:
		if fname not in CANONICAL_DSS_ORDER:
			print(f'File available but ignored: {fname}')
	# Construct output from files, ignoring master, which is bugged in opendss as of 2023-01-17
	clean_out = ''
	for fname in CANONICAL_DSS_ORDER:
		if fname not in clean_copies:
			print(f'Missing file: {fname}')
		else:
			clean_out += f'\n\n!!!{fname}\n'
			clean_out += clean_copies[fname]
	clean_out = clean_out.lower()
	# Optional: include a slug of code to run powerflow
	if add_pf_syntax:
		powerflow_slug = '\n\n!powerflow code\nset maxiterations=1000\nset maxcontroliter=1000\ncalcv\nsolve\nshow quantity=voltage'
		clean_out = clean_out + powerflow_slug
	# Optional: Fix repeated wdg=X keys, where x=2
	if fix_rptd_keys:
		cleaner_out = ''
		for line in clean_out.split('\n'):
			if '\"transformer' in line:
				line = fix_repeated_keys(line)
			cleaner_out += line + '\n'
		clean_out = cleaner_out
	# Optional: remove intermediate files and write a single clean file.
	if clean_up:
		shutil.rmtree(dss_folder_path, ignore_errors=True)
		try:
			os.remove(f'{dirname}/saver.dss')
		except:
			pass
	with open(clean_out_path, 'w') as out_file:
		out_file.write(clean_out)

def _dss_to_clean_via_save_toBeTested(dss_file, clean_out_path, add_pf_syntax=True, clean_up=False, fix_rptd_keys=True):
	''' Contains clearly marked additions that have not been rigorously tested yet.
	
	Updated function for OpenDSS v1.7.4 which does everything differently from earlier versions...
	Converts raw OpenDSS circuit definition files to the *.clean.dss syntax required by OMF.
	This version uses the opendss save functionality to better preserve dss syntax.'''
	import shutil, subprocess, sys
	dirname = os.path.dirname(os.path.abspath(dss_file))
	shutil.rmtree(f'{dirname}/SAVED_DSS', ignore_errors=True)
	with open(dss_file) as source:
		contents = source.read()
	with open(f'{dirname}/saver.dss','w') as saver_file:
		saver_file.write(contents + '\nsave circuit dir=SAVED_DSS\n')
	# Keep the active circuit and working directory isolated from the rest of OMF.
	# OpenDSSDirect is installed with OMF, whereas opendsscmd requires a separate install.
	# Import the solver outside the study directory, which can contain uploaded files.
	subprocess.run([sys.executable, '-c',
		'import os, sys, opendssdirect as dss\n'
		'os.chdir(sys.argv[1])\n'
		'dss.Basic.AllowDOScmd(False)\n'
		'dss.Basic.AllowEditor(False)\n'
		'dss.Text.Command("redirect saver.dss")', dirname],
		cwd=os.path.dirname(__file__), check=True)
	dss_folder_path = f'{dirname}/SAVED_DSS'
	# Get the object file paths
	ob_files = os.listdir(f'{dss_folder_path}')
	oops_folders = [x for x in ob_files if os.path.isdir(f'{dss_folder_path}/{x}')]
	# HACK: Handle subfolders
	for folder in oops_folders:
		ob_files.extend([f'{folder}/{x}' for x in os.listdir(f'{dss_folder_path}/{folder}')])
		ob_files.remove(folder)
	# Generate clean each of the object files.
	clean_copies = {}
	print('All files detected:', ob_files)
	for fname in ob_files:
		with open(f'{dss_folder_path}/{fname}', 'r') as ob_file:
			ob_data = ob_file.read().lower() # lowercase everything
			ob_data = ob_data.replace('"', '') # remove quote characters
			ob_data = ob_data.replace('\t', ' ') # tabs to spaces
			ob_data = re.sub(r' +', r' ', ob_data) # remove consecutive spaces
			ob_data = re.sub(r'(^ +| +$)', r'', ob_data) # remove leading and trailing whitespace
			ob_data = ob_data.replace('\n~', '') # remove tildes
			ob_data = re.sub(r' *, *', r',', ob_data) # remove spaces around commas
			ob_data = re.sub(r', *(\]|\))', r'\1', ob_data) # remove empty final list items

			##########
			# - Austin
			##########
			#ob_data = re.sub(r' +\| +', '|', ob_data) # remove spaces around bar characters
			ob_data = re.sub(r'\s*\|\s*', '|', ob_data) # remove spaces around bar characters
			##########
			# - Austin
			##########

			ob_data = re.sub(r'(\[|\() *', r'\1', ob_data) # remove spaces after list start
			ob_data = re.sub(r' *(\]|\))', r'\1', ob_data) # remove spaces before list end
			ob_data = re.sub(r'(new|edit) ', r'\1 object=', ob_data) # add object= key
			ob_data = re.sub(r'(\d) +(\d|\-)', r'\1,\2', ob_data) # replace space-separated lists with comma-separated
			ob_data = re.sub(r'(\d) +(\d|\-)', r'\1,\2', ob_data) # HACK: second space-sep replacement to make sure it works
			ob_data = re.sub(r'zipv=([\d\.\-,]+)', r'zipv=(\1)', ob_data) # HACK: fix zipv with missing parens
			ob_data = re.sub(r'(redirect |buscoords |giscoords |makebuslist)', r'! \1', ob_data) # remove troublesome Master.dss redirects.
			clean_copies[fname.lower()] = ob_data
	# Move subfolder data into main folder content list
	# Need to loop through list(clean_copies.keys()), not clean_copies because otherwise you may change dict keys while iterating through that dict, causing an error
	for fname in list(clean_copies.keys()):
		if '/' in fname:
			folder, sub_fname = fname.split('/')
			if sub_fname in clean_copies:
				print(f'WARNING! Combining {sub_fname} with other subfolder data')
				clean_copies[sub_fname] += '\n\n\n' + clean_copies[fname]
			else:
				clean_copies[sub_fname] = clean_copies[fname]
			del clean_copies[fname]
	print('CLEAN COPIES AFTER MERGE:', clean_copies.keys())
	# Special handling for buscoords
	if 'buscoords.dss' in clean_copies:
		bus_data = clean_copies['buscoords.dss']
		nice_buses = re.sub(r'([\w_\-\.]+),([\w_\-\.]+),([\w_\-\.]+)', r'setbusxy bus=\1 x=\2 y=\3', bus_data)
		clean_copies['buscoords.dss'] = 'makebuslist\n' + nice_buses
	#HACK: This is the order in which things need to be inserted or opendss errors out. Lame! Also note that pluralized things are from subfolders.
	##########
	# - Saeed
	##########
	# Added 'xycurve.dss', 'invcontrol.dss', 'storage.dss' to  CANONICAL_DSS_ORDER after 'pvsystem.dss' and before 'load.dss'
	# CANONICAL_DSS_ORDER = ['master.dss', 'loadshape.dss', 'vsource.dss', 'transformer.dss', 'transformers.dss', 'reactor.dss', 'regcontrol.dss', 'cndata.dss', 'wiredata.dss', 'linegeometry.dss', 'linecode.dss', 'spectrum.dss', 'swtcontrol.dss', 'tcc_curve.dss', 'capacitor.dss', 'capacitors.dss', 'growthshape.dss', 'line.dss', 'branches.dss', 'capcontrol.dss', 'generator.dss', 'pvsystem.dss', 'load.dss', 'loads.dss', 'energymeter.dss', 'fault.dss', 'relay.dss', 'recloser.dss', 'fuse.dss', 'indmach012.dss', 'monitor.dss', 'buscoords.dss', 'busvoltagebases.dss']
	CANONICAL_DSS_ORDER = ['master.dss', 'loadshape.dss', 'vsource.dss', 'transformer.dss', 'transformers.dss', 'reactor.dss', 'regcontrol.dss', 'cndata.dss', 'wiredata.dss', 'linegeometry.dss', 'linecode.dss', 'spectrum.dss', 'swtcontrol.dss', 'tcc_curve.dss', 'capacitor.dss', 'capacitors.dss', 'growthshape.dss', 'line.dss', 'branches.dss', 'capcontrol.dss', 'generator.dss', 'pvsystem.dss', 'xycurve.dss', 'invcontrol.dss', 'storage.dss', 'load.dss', 'loads.dss', 'energymeter.dss', 'fault.dss', 'relay.dss', 'recloser.dss', 'fuse.dss', 'indmach012.dss', 'monitor.dss', 'buscoords.dss', 'busvoltagebases.dss']
	##########
	# - Saeed
	##########
	# Note files we got that aren't in canonical files:
	for fname in clean_copies:
		if fname not in CANONICAL_DSS_ORDER:
			print(f'File available but ignored: {fname}')
	# Construct output from files, ignoring master, which is bugged in opendss as of 2023-01-17
	clean_out = ''
	for fname in CANONICAL_DSS_ORDER:
		if fname not in clean_copies:
			print(f'Missing file: {fname}')
		else:
			clean_out += f'\n\n!!!{fname}\n'
			clean_out += clean_copies[fname]
	clean_out = clean_out.lower()
	# Optional: include a slug of code to run powerflow
	if add_pf_syntax:
		powerflow_slug = '\n\n!powerflow code\nset maxiterations=1000\nset maxcontroliter=1000\ncalcv\nsolve\nshow quantity=voltage'
		clean_out = clean_out + powerflow_slug
	# Optional: Fix repeated wdg=X keys, where x=2
	if fix_rptd_keys:
		cleaner_out = ''
		for line in clean_out.split('\n'):
			if '\"transformer' in line:
				line = fix_repeated_keys(line)
			cleaner_out += line + '\n'
		clean_out = cleaner_out
	# Optional: remove intermediate files and write a single clean file.
	if clean_up:
		shutil.rmtree(dss_folder_path, ignore_errors=True)
		try:
			os.remove(f'{dirname}/saver.dss')
		except:
			pass
	with open(clean_out_path, 'w') as out_file:
		out_file.write(clean_out)

_DSS_ARGUMENT = re.compile(r"""(?:([^\s=]+?)\s*=\s*)?(\[[^\]]*\]|\([^)]*\)|"[^"]*"|'[^']*'|[^\s]+)""")
_DSS_COMMENT = re.compile(r"""("[^"]*"|'[^']*')|!.*|(?<!\S)//.*""")

def _dss_name(value):
	"""Quote an object or terminal name as one DSS token."""
	if any(ch.isspace() or ch == ',' for ch in value) and value[:1] not in ('"', "'"):
		return f'"{value}"'
	return value

def _dss_command_rows(line):
	"""Read the named parameters used by OMF, including native positional object targets."""
	parts = line.split(None, 1)
	command = parts[0].lower()
	base = {'!CMD': command}
	row = base
	windings = []
	positional = {
		'new': ('object',), 'edit': ('object',), 'open': ('object', 'term', 'cond'),
		'close': ('object', 'term', 'cond'), 'enable': ('object',), 'disable': ('object',)
	}.get(command, ())
	for index, match in enumerate(_DSS_ARGUMENT.finditer(parts[1] if len(parts) > 1 else '')):
		key, value = match.groups()
		if key is None:
			if index >= len(positional):
				raise ValueError(f'Expected a named OpenDSS parameter at {value!r}.')
			key = positional[index]
		key = key.lower()
		# DSS identifiers are case-insensitive. Paths used by shape data can be case-sensitive.
		if not key.endswith('file') and '=' not in value:
			value = value.lower()
		if key in ('object', 'bus', 'bus1', 'bus2', 'element'):
			value = value.strip('"\'')
		# A conductor of a line geometry repeats its property names as a winding does, so each one is kept as an edit row in the same way.
		target = base.get('object', '')
		starts_winding = key == 'wdg' and target.startswith(('transformer.', 'autotrans.', 'xfmrcode.'))
		starts_conductor = key == 'cond' and target.startswith('linegeometry.')
		if (starts_winding or starts_conductor) and command in ('new', 'edit'):
			row = {'!CMD': 'edit', 'object': base['object']}
			windings.append(row)
		row[key] = value

	if windings and command == 'new' and 'buses' not in base:
		# Lift the winding bus names into the editable transformer's topology.
		# Keep the other winding assignments in their original order as DSS edits.
		buses = {int(row['wdg']): row['bus'] for row in windings if 'bus' in row}
		count = int(base.get('windings', 2))
		if len(buses) == count and all(i in buses for i in range(1, count + 1)):
			base['buses'] = '[' + ','.join(_dss_name(buses[i]) for i in range(1, count + 1)) + ']'
			for row in windings:
				row.pop('bus', None)
	if windings and command == 'edit' and len(base) == 2:
		return windings
	return [base, *windings]


def dssToTree(pathToDssOrString, is_path=True):
	"""Convert a single DSS file or string to an ordered list of circuit commands."""
	if is_path:
		with open(pathToDssOrString, encoding='utf-8-sig') as dss_file:
			lines = dss_file.readlines()
	else:
		lines = pathToDssOrString.splitlines()
	commands = {}
	previous = None
	for number, raw in enumerate(lines, 1):
		line = _DSS_COMMENT.sub(lambda match: match.group(1) or '', raw).strip()
		if not line:
			continue
		if line.startswith('~'):
			if previous is None:
				raise ValueError(f'OpenDSS continuation on line {number} has no preceding command.')
			commands[previous] += ' ' + line[1:].lstrip()
		else:
			commands[number] = line
			previous = number
	tree = []
	for number, line in commands.items():
		try:
			tree.extend(_dss_command_rows(line))
		except ValueError as err:
			raise ValueError(f'OpenDSS line {number}: {err}') from err
	return tree


def dssLines(treeObject):
	"""
	Yield circuit commands in execution order, quoting object names that contain spaces.
	Every row is checked before the first line is given, since OpenDSS runs whatever the lines say. A command or value with a line break
	would start a command of its own, and raises ValueError. So does a word that names a path leaving the folder that the circuit is written
	to, whatever folder that is, by the rule of import_circuit() (_leaves_upload()). The words are taken as OpenDSS's parser reads them
	(_parser_items()), each with its parts split on white space, commas and "=", since OpenDSS reads a group such as "(file=x.csv)" again
	as a list. So a name such as "line.l(r:a-b)" stays one word, as OpenDSS reads it. A path built from a variable that a "var" row defines
	is judged as OpenDSS reads it (_expand()). Each error names the object, or the command, and the property. A field that cannot name a
	variable or a leaving path (_MAY_LEAVE_RE) is not split, which keeps the writing of long load shapes fast.
	"""
	rows = []
	for ob in treeObject:
		fields = [ob['!CMD']]
		names = ['command']
		for key, value in ob.items():
			if key == '!TEST':
				fields.append(value)
				names.append('value')
			elif not key.startswith('!'):
				if key in ('object', 'bus', 'bus1', 'bus2', 'element'):
					value = _dss_name(value)
				fields.append(f'{key}={value}')
				names.append(key)
		where = ob.get('object') or ' '.join(str(ob[k]) for k in ('!CMD', 'bus') if k in ob)
		# - A line break would make the rest of the value a command. That is a line feed or a carriage return for OpenDSS, and for
		#   dssToTree(), which splits a text with str.splitlines(), also a vertical tab, a form feed, a file, group or record separator,
		#   a next line character and the two Unicode separators of lines and paragraphs
		for name, field in zip(names, fields):
			if re.search('[\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029]', field):
				raise ValueError(f'The {name} of {where} holds a line break, which OpenDSS would read as a command of its own.')
		rows.append((where, names, fields))
	# - The variables of the rows' own "var" commands, and then every word of every field as OpenDSS can read it
	variables = _variable_values([' '.join(fields) for _, _, fields in rows])
	for where, names, fields in rows:
		for name, field in zip(names, fields):
			# - Most fields are plain names and numbers, and the 8,760 numbers of a load shape are one field. Only a field that holds one of
			#   the characters a variable or a leaving path needs is split into words (_MAY_LEAVE_RE)
			if not _MAY_LEAVE_RE.search(field):
				continue
			# - Each item and its parts. A part that is only "/" in a group of several parts is the division of a formula.
			words = []
			for item, _ in _parser_items(field):
				parts = _PART_RE.findall(item)
				words += [item] + (parts if len(parts) == 1 else [p for p in parts if p != '/'])
			for word in words:
				if not word or word == '~':
					continue
				if variables is None and len(word) > 1 and word[0] == '@':
					raise ValueError(f'The {name} of {where} names "{word}", a variable whose values cannot be followed, and it counts as a path '
						'that leaves the folder of the circuit.')
				for value in [word] + sorted(_expand(word, variables or {}) - {word}):
					if value != '~' and _leaves_upload(value):
						raise ValueError(f'The {name} of {where} names the path "{value}"' + ('' if value == word else f', as OpenDSS reads "{word}"')
							+ ', which leaves the folder that the circuit is written to.')
	for _, _, fields in rows:
		yield ' '.join(fields) + '\n'


def treeToDss(treeObject, outputPath):
	"""Write a circuit to a native OpenDSS file."""
	with open(outputPath, 'w') as outFile:
		outFile.writelines(dssLines(treeObject))


def _treeToDss_toBeTested(treeObject, outputPath):
	''' Contains clearly marked additions that have not been rigorously tested yet.'''
	outFile = open(outputPath, 'w')
	for ob in treeObject:
		line = ob['!CMD']
		for key in ob:
			if not key.startswith('!'):
				##########
				# - Saeed
				##########
				if key == 'element' and '.' not in ob.get('element'):
					ob['element'] = f"line.{ob['element']}"
				if key == 'monitoredobj' and '.' not in ob.get('monitoredobj'):
					ob['monitoredobj'] = f"line.{ob['monitoredobj']}"
				##########
				# - Saeed
				##########
				line = f"{line} {key}={ob[key]}"
			if key.startswith('!TEST'):
				line = f"{line} {ob['!TEST']}"
		outFile.write(line + '\n')
	outFile.close()

def _extend_with_exc(from_d, to_d, exclude_list):
	''' Add all items in from_d to to_d that aren't in exclude_list. '''
	good_items = {k: from_d[k] for k in from_d if k not in exclude_list}
	to_d.update(good_items)

def _busConnections(value):
	"""Read a DSS bus array without splitting quoted bus names at spaces or commas."""
	return re.findall(r""""[^"]*"|'[^']*'|[^,\s]+""", value.strip('[]() '))


def _splitBus(connection):
	"""Keep the optional node suffix intact, including an explicit grounded neutral."""
	bus, dot, nodes = connection.strip('"\'').partition('.')
	return bus, dot + nodes


def evilDssTreeToGldTree(dssTree):
	''' World's worst and ugliest converter. Hence evil. 
	We built this to do quick-and-dirty viz of openDSS files. '''
	gldTree = {}
	g_id = 1
	# Build bad gld representation of each object
	bus_names = []
	bus_with_coords = []
	# Handle all the components.
	for ob in dssTree:
		try:
			if ob['!CMD'] == 'setbusxy':
				gldTree[str(g_id)] = {
					'object': 'bus',
					'name': ob['bus'],
					'latitude': ob['y'],
					'longitude': ob['x']
				}
				bus_with_coords.append(ob['bus'])
			elif ob['!CMD'] == 'new':
				obtype, name = ob['object'].split('.', 1)
				if 'bus1' in ob and 'bus2' in ob:
					# line-like object. includes reactors.
					fro, froCode = _splitBus(ob['bus1'])
					to, toCode = _splitBus(ob['bus2'])
					gldTree[str(g_id)] = {
						'object': obtype,
						'name': name,
						'from': fro,
						'to': to,
						'!FROCODE': froCode,
						'!TOCODE': toCode
					}
					bus_names.extend([fro, to])
					stuff = gldTree[str(g_id)]
					_extend_with_exc(ob, stuff, ['object','bus1','bus2','!CMD'])
				elif 'buses' in ob:
					#transformer-like object.
					bb = _busConnections(ob['buses'])
					b1 = bb[0]
					fro, froCode = _splitBus(b1)
					b2 = bb[1]
					to, toCode = _splitBus(b2)
					gldobj = {
						'object': obtype,
						'name': name,
						'from': fro,
						'to': to,
						'!FROCODE': froCode, '!TOCODE': toCode
					}
					bus_names.extend([fro, to])
					# Each additional winding has its own terminal and node suffix.
					for i, terminal in enumerate(bb[2:], 2):
						bus, nodes = _splitBus(terminal)
						gldobj[f'to{i}'] = bus
						gldobj[f'!TO{i}CODE'] = nodes
						bus_names.append(bus)
					gldTree[str(g_id)] = gldobj
					_extend_with_exc(ob, gldTree[str(g_id)], ['object','buses','!CMD'])
				elif 'bus' in ob:
					#load-like object.
					bus_root, connCode = _splitBus(ob['bus'])
					gldTree[str(g_id)] = {
						'object': obtype,
						'name': name,
						'parent': bus_root,
						'!CONNCODE': connCode
					}
					bus_names.append(bus_root)
					_extend_with_exc(ob, gldTree[str(g_id)], ['object','bus','!CMD'])
				elif 'bus1' in ob and 'bus2' not in ob:
					#load-like object, alternate syntax
					bus_root, connCode = _splitBus(ob['bus1'])
					gldTree[str(g_id)] = {
						'object': obtype,
						'name': name,
						'parent': bus_root,
						'!CONNCODE': connCode
					}
					bus_names.append(bus_root)
					_extend_with_exc(ob, gldTree[str(g_id)], ['object','bus1','!CMD'])
				elif 'element' in ob:
					#control object (connected to another object instead of a bus)
					#cobtype, cobname, connCode = ob['element'].split('.', maxsplit=2)
					cobtype, cobname = ob['element'].split('.', maxsplit=1)
					# if obtype == 'capcontrol':
					# 	obparent = ob['capacitor']
					# else:
					# 	obparent = cobtype + '.' + cobname
					obparent = cobtype + '.' + cobname
					gldTree[str(g_id)] = {
						'object': obtype,
						'name': name,
						'parent': obparent,
					}
					_extend_with_exc(ob, gldTree[str(g_id)], ['object','element','!CMD'])
				else:
					#config-like object
					gldTree[str(g_id)] = {
						'object': obtype,
						'name': name
					}
					_extend_with_exc(ob, gldTree[str(g_id)], ['object','!CMD'])
			elif ob.get('object','').split('.')[0]=='vsource' and 'bus1' in ob:
				obtype, name = ob['object'].split('.', 1)
				conn, connCode = _splitBus(ob.get('bus1'))
				gldTree[str(g_id)] = {
					'object': obtype,
					'name': name,
					'parent': conn,
					'!CONNCODE': connCode
				}
				_extend_with_exc(ob, gldTree[str(g_id)], ['object','bus1'])
			else:
				#command-like objects.
				gldTree[str(g_id)] = {
					'object': '!CMD',
					'name': ob['!CMD']
				}
				# 'object' identifies the OMD row type. Keep the command's DSS
				# target separately so edits and switch operations retain their order.
				if 'object' in ob:
					gldTree[str(g_id)]['!TARGET'] = ob['object']
				_extend_with_exc(ob, gldTree[str(g_id)], ['!CMD', 'object', 'name'])
			g_id += 1
		except Exception as err:
			# A ValueError carries its text to the caller, which a web page can then show to the user.
			raise ValueError(f"Error encountered on parsing object {ob}") from err
	# Warn on buses with no coords.
	#no_coord_buses = set(bus_names) - set(bus_with_coords)
	#if len(no_coord_buses) != 0:
		#warnings.warn(f"Buses without coordinates:{no_coord_buses}")
	return gldTree

def _evilDssTreeToGldTree_toBeTested(dssTree):
	''' Contains clearly marked additions that have not been rigorously tested yet.
	
	World's worst and ugliest converter. Hence evil. 
	We built this to do quick-and-dirty viz of openDSS files. '''
	gldTree = {}
	g_id = 1
	# Build bad gld representation of each object
	bus_names = []
	bus_with_coords = []
	# Handle all the components.
	for ob in dssTree:
		try:
			if ob['!CMD'] == 'setbusxy':
				gldTree[str(g_id)] = {
					'object': 'bus',
					'name': ob['bus'],
					'latitude': ob['y'],
					'longitude': ob['x']
				}
				bus_with_coords.append(ob['bus'])
			elif ob['!CMD'] == 'new':
				obtype, name = ob['object'].split('.')
				if 'bus1' in ob and 'bus2' in ob:
					# line-like object. includes reactors.
					fro, froCode = ob['bus1'].split('.', maxsplit=1)
					to, toCode = ob['bus2'].split('.', maxsplit=1)
					gldTree[str(g_id)] = {
						'object': obtype,
						'name': name,
						'from': fro,
						'to': to,
						'!FROCODE': '.' + froCode,
						'!TOCODE': '.' + toCode
					}
					bus_names.extend([fro, to])
					stuff = gldTree[str(g_id)]
					_extend_with_exc(ob, stuff, ['object','bus1','bus2','!CMD'])
				elif 'buses' in ob:
					#transformer-like object.
					bb = ob['buses']
					bb = bb.replace(']','').replace('[','').split(',')
					##########
					# - Austin
					##########
					# - TODO: how do we handle delta-connected transformer windings? We don't currently
					b1 = bb[0]
					if '.' not in b1:
						if int(ob.get('phases')) == 1:
							b1 += '.1'
						elif int(ob.get('phases')) == 2:
							b1 += '.1.2'
						elif int(ob.get('phases')) == 3:
							b1 += '.1.2.3'
					fro, froCode = b1.split('.', maxsplit=1)
					ob['!FROCODE'] = '.' + froCode
					b2 = bb[1]
					if '.' not in b2:
						if int(ob.get('phases')) == 1:
							b2 += '.1'
						elif int(ob.get('phases')) == 2:
							b2 += '.1.2'
						elif int(ob.get('phases')) == 3:
							b2 += '.1.2.3'
					##########
					# - Austin
					##########
					to, toCode = b2.split('.', maxsplit=1)
					ob['!TOCODE'] = '.' + toCode
					gldobj = {
						'object': obtype,
						'name': name,
						'from': fro,
						'to': to
					}
					bus_names.extend([fro, to])
					if len(bb)==3:
						b3 = bb[2]
						to2, to2Code = b3.split('.', maxsplit=1)
						ob['!TO2CODE'] = '.' + to2Code
						gldobj['to2'] = to2
						bus_names.append(to2)
					gldTree[str(g_id)] = gldobj
					_extend_with_exc(ob, gldTree[str(g_id)], ['object','buses','!CMD'])
				elif 'bus' in ob:
					#load-like object.
					bus_root, connCode = ob['bus'].split('.', maxsplit=1)
					gldTree[str(g_id)] = {
						'object': obtype,
						'name': name,
						'parent': bus_root,
						'!CONNCODE': '.' + connCode
					}
					bus_names.append(bus_root)
					_extend_with_exc(ob, gldTree[str(g_id)], ['object','bus','!CMD'])
				elif 'bus1' in ob and 'bus2' not in ob:
					#load-like object, alternate syntax
					try:
						bus_root, connCode = ob['bus1'].split('.', maxsplit=1)
						ob['!CONNCODE'] = '.' + connCode
					except:
						bus_root = ob['bus1'] # this shoudln't happen if the .clean syntax guide is followed.
					gldTree[str(g_id)] = {
						'object': obtype,
						'name': name,
						'parent': bus_root,
					}
					bus_names.append(bus_root)
					_extend_with_exc(ob, gldTree[str(g_id)], ['object','bus1','!CMD'])
				elif 'element' in ob:
					#control object (connected to another object instead of a bus)
					#cobtype, cobname, connCode = ob['element'].split('.', maxsplit=2)
					cobtype, cobname = ob['element'].split('.', maxsplit=1)
					# if obtype == 'capcontrol':
					# 	obparent = ob['capacitor']
					# else:
					# 	obparent = cobtype + '.' + cobname
					gldTree[str(g_id)] = {
						'object': obtype,
						'name': name,
				##########
				# - Saeed
				##########
				# TODO: Scrutinize this change extra -Saeed
						'parent': cobname,
					}
					_extend_with_exc(ob, gldTree[str(g_id)], ['object','element','!CMD'])
				elif 'monitoredobj' in ob:
					cobtype, cobname = ob['monitoredobj'].split('.', maxsplit=1)
					gldTree[str(g_id)] = {
						'object': obtype,
						'name': name,
						'monitoredobj': cobname,
					}
					_extend_with_exc(ob, gldTree[str(g_id)], ['object','monitoredobj','!CMD'])
				##########
				# - Saeed
				##########
				else:
					#config-like object
					gldTree[str(g_id)] = {
						'object': obtype,
						'name': name
					}
					_extend_with_exc(ob, gldTree[str(g_id)], ['object','!CMD'])
			elif ob.get('object','').split('.')[0]=='vsource':
				obtype, name = ob['object'].split('.')
				##########
				# - Austin
				##########
				if '.' not in ob['bus1']:
					ob['bus1'] += '.1.2.3'
				##########
				# - Austin
				##########
				conn, connCode = ob.get('bus1').split('.', maxsplit=1)
				gldTree[str(g_id)] = {
					'object': obtype,
					'name': name,
					'parent': conn,
					'!CONNCODE': '.' + connCode
				}
				_extend_with_exc(ob, gldTree[str(g_id)], ['object','bus1'])
			elif ob['!CMD'] in ['edit','open','close']:
				#TODO: handle edited objects? maybe just extend the 'new' block (excluding vsource) because the functionality is basically the same.
				warnings.warn(f"Ignored 'edit' command: {ob}")
			elif ob['!CMD'] not in ['new', 'setbusxy', 'edit']:
				#command-like objects.
				gldTree[str(g_id)] = {
					'object': '!CMD',
					'name': ob['!CMD']
				}
				_extend_with_exc(ob, gldTree[str(g_id)], ['!CMD', 'object', 'name'])
			else:
				warnings.warn(f"Ignored {ob}")
			g_id += 1
		except:
			raise Exception(f"\n\nError encountered on parsing object {ob}\n")
	# Warn on buses with no coords.
	#no_coord_buses = set(bus_names) - set(bus_with_coords)
	#if len(no_coord_buses) != 0:
		#warnings.warn(f"Buses without coordinates:{no_coord_buses}")
	return gldTree

_ELEMENT_CONTROLS = ('capcontrol', 'energymeter', 'monitor', 'sensor', 'storagecontroller', 'gendispatcher')


def _windingEnds(ob):
	"""OMD terminal names and their optional DSS node suffixes in winding order."""
	ends = [('from', '!FROCODE'), ('to', '!TOCODE')]
	i = 2
	while ob.get(f'to{i}'):
		ends.append((f'to{i}', f'!TO{i}CODE'))
		i += 1
	return ends


def evilGldTreeToDssTree(evil_gld_tree):
	''' Inverse frontend to DSS converter. Still evil. '''
	dssTree = []
	# Put objects in order.
	all_objs = evil_gld_tree.items()
	objs_in_order = [y[1] for y in sorted(all_objs, key=lambda x:int(x[0]))]
	# Process each object.
	for ob in objs_in_order:
		try:
			if ob.get('object') == 'bus':
				new_ob = {
					'!CMD':'setbusxy',
					'bus':ob['name'],
					'x': ob['longitude'],
					'y': ob['latitude']
				}
				dssTree.append(new_ob)
			elif 'from' in ob and 'to' in ob and ob.get('object') not in ('transformer', 'autotrans'):
				new_ob = {
					'!CMD': 'new',
					'object': ob['object'] + '.' + ob['name'],
					'bus1': ob['from'] + ob.get('!FROCODE',''),
					'bus2': ob['to']+ ob.get('!TOCODE',''),
				}
				_extend_with_exc(ob, new_ob, ['!CMD','from','to','name','object','latitude','longitude','!FROCODE', '!TOCODE'])
				dssTree.append(new_ob)
			elif ob.get('object') in ('transformer', 'autotrans') and 'from' in ob:
				ends = _windingEnds(ob)
				buses = '[' + ','.join(_dss_name(ob[bus] + ob.get(code, '')) for bus, code in ends) + ']'
				exclist = ['!CMD','name','object','latitude','longitude','windings']
				exclist.extend(field for end in ends for field in end)
				new_ob = {
					'!CMD': 'new',
					'object': ob['object'] + '.' + ob['name'],
				}
				if ob.get('windings','NWP')!='NWP':
					new_ob['windings'] = ob['windings'] # This is required to ensure correct order (because the 'windings' property triggers memory allocation and resets everything to default values)
				if 'xfmrcode' in ob:
					new_ob['xfmrcode'] = ob['xfmrcode'] # A transformer code sets the number of windings too, so OpenDSS drops the buses of the windings it has not made yet.
				new_ob['buses'] = buses # 'buses' must come after 'windings' and 'xfmrcode', if existing.
				_extend_with_exc(ob, new_ob, exclist)
				dssTree.append(new_ob)
			elif ob.get('object') == 'regcontrol':
				new_ob = {
					'!CMD': 'new',
					'object': ob['object'] + '.' + ob.get('name',''),
				}
				if ob.get('parent','NP')!='NP':
					new_ob['bus'] = ob['parent'] + ob.get('!CONNCODE', '')
				_extend_with_exc(ob, new_ob, ['parent','name','object','latitude','longitude','!CONNCODE'])
				dssTree.append(new_ob)
			elif ob.get('object') in _ELEMENT_CONTROLS and 'parent' in ob:
				# These devices reference a circuit element, not a bus.
				new_ob = {
					'!CMD': 'new',
					'object': ob['object'] + '.' + ob.get('name',''),
					'element': ob['parent'] + ob.get('!CONNCODE', '')
				}
				_extend_with_exc(ob, new_ob, ['parent','name','object','latitude','longitude','!CONNCODE'])
				dssTree.append(new_ob)
			elif 'parent' in ob:
				new_ob = {
					'!CMD': 'new',
					'object': ob['object'] + '.' + ob.get('name',''),
					'bus1': ob['parent'] + ob.get('!CONNCODE', '')
				}
				_extend_with_exc(ob, new_ob, ['parent','name','object','latitude','longitude','!CONNCODE'])
				dssTree.append(new_ob)
			elif 'bus' not in ob and 'bus1' not in ob and 'bus2' not in ob and 'buses' not in ob and ob.get('object') != '!CMD':
				# floating config type object.
				new_ob = {
					'!CMD': 'new',
					'object': ob['object'] + '.' + ob['name'],
				}
				_extend_with_exc(ob, new_ob, ['!CMD','name','object','latitude','longitude'])
				dssTree.append(new_ob)
			elif ob.get('object') == '!CMD':
				new_ob = {
					'!CMD': ob['name'],
				}
				if '!TARGET' in ob:
					new_ob['object'] = ob['!TARGET']
				_extend_with_exc(ob, new_ob, ['!CMD', '!TARGET', 'name', 'object','latitude','longitude'])
				dssTree.append(new_ob)
			else:
				print(f"Unprocessed object: {ob}")
				# warnings.warn(f"Unprocessed object: {ob}")
		except Exception as err:
			# A ValueError carries its text to the caller, which a web page can then show to the user.
			raise ValueError(f"Error encountered on parsing object {ob}") from err
	return dssTree

def evilToOmd(evilTree, outPath):
	"""
	Perform evil to omd processing for the wrapped solver workflow.
	"""
	omdStruct = dict(newFeederWireframe)
	omdStruct['syntax'] = 'DSS'
	omdStruct['tree'] = evilTree
	with open(outPath, 'w') as outFile:
		json.dump(omdStruct, outFile, indent=4)

def _name_to_key(glm):
	''' Make fast lookup map by name in a glm.
	WARNING: if the glm changes, the map will no longer be valid.'''
	mapping = {}
	for key, val in glm.items():
		if 'name' in val:
			mapping[val['name']] = key
	return mapping

def dssToOmd(dssFilePath, omdFilePath, RADIUS=0.0002, write_out=True):
	''' Converts the dss file to an OMD, returns the omd tree
	SIDE-EFFECTS: creates the OMD file'''
	# Injecting additional coordinates.
	#TODO: derive sensible RADIUS from lat/lon numbers.
	tree = dssToTree(dssFilePath)
	evil_glm = evilDssTreeToGldTree(tree)
	# A bus, a line, and a meter may all have the same DSS name.
	objects = {(row['object'], row['name']): row for row in evil_glm.values()}
	for ob in evil_glm.values():
		if RADIUS <= 0 or 'parent' not in ob:
			continue
		parent = ob['parent']
		if ob['object'] == 'capcontrol':
			capacitor = objects.get(('capacitor', ob['capacitor']), {})
			parent = capacitor.get('parent', capacitor.get('from'))
		elif ob['object'] in _ELEMENT_CONTROLS:
			target = objects.get(tuple(parent.split('.', 1)), {})
			terminal = str(ob.get('terminal', '1'))
			endpoint = {'1': 'from', '2': 'to'}.get(terminal)
			if terminal.isdigit() and int(terminal) >= 3:
				endpoint = f'to{int(terminal) - 1}'
			parent = target.get(endpoint, target.get('parent'))
		bus = objects.get(('bus', parent))
		if bus is not None:
			angle = random.random() * 2 * math.pi
			ob['latitude'] = str(float(bus['latitude']) + math.cos(angle) * RADIUS)
			ob['longitude'] = str(float(bus['longitude']) + math.sin(angle) * RADIUS)
	if write_out:
		evilToOmd(evil_glm, omdFilePath)
	return evil_glm

def _dssToOmd_toBeTested(dssFilePath, omdFilePath, RADIUS=0.0002, write_out=True):
	''' Contains clearly marked additions that have not been rigorously tested yet.
	
	Converts the dss file to an OMD, returns the omd tree
	SIDE-EFFECTS: creates the OMD file'''
	# Injecting additional coordinates.
	#TODO: derive sensible RADIUS from lat/lon numbers.
	tree = dssToTree(dssFilePath)
	##########
	# - Saeed
	##########
	evil_glm = _evilDssTreeToGldTree_toBeTested(tree)
	##########
	# - Saeed
	##########
	name_map = _name_to_key(evil_glm)
	# print(name_map)
	for ob in evil_glm.values():
		ob_name = ob.get('name','')
		ob_type = ob.get('object','')
		if 'parent' in ob:
			parent_name = ob['parent']
			if ob_type == 'capcontrol':
				cap_name = ob['capacitor']
				cap_id = name_map[cap_name]
				if 'parent' in evil_glm[cap_id]:
					parent_name = evil_glm[cap_id]['parent']
				else:
					parent_name = ob['parent']
			if ob_type == 'energymeter':
				##########
				# - Saeed
				##########
				# TODO: This is here to catch issues that have arrived in round-trip-conversions (dss->omd->dss->omd). Investigate if this should be reverted when other problems are taken care of.  
				short_parent_name = parent_name.split('.')[1] if len(parent_name.split('.')) == 2 else parent_name
				##########
				# - Saeed
				##########
				parent_id = name_map[short_parent_name]
				if 'parent' in evil_glm[parent_id]:
					parent_name = evil_glm[parent_id]['parent']
				elif evil_glm[parent_id].get('object','') == 'line':
					from_name = evil_glm[parent_id].get('from', None)
					to_name = evil_glm[parent_id].get('from', None)
					if from_name is not None:
						parent_name = from_name
					elif to_name is not None:
						parent_name = to_name
					else:
						parent_name = ob['parent']
			# Only do child movement if RADIUS > 0.
			if RADIUS > 0:
				if name_map.get(parent_name): # Dss files without explicity set bus coords will break on this function without this line.
					# get location of parent object.
					parent_loc = name_map[parent_name]
					parent_ob = evil_glm[parent_loc]
					parent_lat = parent_ob.get('latitude', None)
					parent_lon = parent_ob.get('longitude', None)
					# place randomly on circle around parent.
					angle = random.random()*3.14159265*2;
					x = math.cos(angle)*RADIUS;
					y = math.sin(angle)*RADIUS;
					try:
						ob['latitude'] = str(float(parent_lat) + x)
					except Exception as e:
						raise(e)
					ob['longitude'] = str(float(parent_lon) + y)
	if write_out:
		evilToOmd(evil_glm, omdFilePath)
	return evil_glm

def omdToTree(omdFilePath):
	''' Get a nice opendss tree in memory from an OMD. '''
	with open(omdFilePath) as file:
		omd = json.load(file)
	evil_tree = omd.get('tree',{})
	dss_tree = evilGldTreeToDssTree(evil_tree)
	return dss_tree

def dss_to_networkx(dssFilePath, tree=None, omd=None):
	''' Return a networkx directed graph from a dss file. If tree is provided, build graph from that instead of the file. '''
	if omd is None and tree is None:
		tree = dssToTree(dssFilePath)
	if omd is None:
		omd = evilDssTreeToGldTree(tree)
	# Gather edges, leave out source and circuit objects
	edges = [(ob['from'], ob[end]) for ob in omd.values() if 'from' in ob and 'to' in ob
		for end, _ in _windingEnds(ob)[1:]]
	edges_sub = [
		(ob['parent'],ob['name']) for ob in omd.values()
		if 'name' in ob and 'parent' in ob and ob.get('object') not in ['circuit', 'vsource']
	]
	full_edges = edges + edges_sub
	G = nx.DiGraph(full_edges)
	for ob in omd.values():
		if 'latitude' in ob and 'longitude' in ob:
			G.add_node(ob['name'], pos=(float(ob['longitude']), float(ob['latitude'])))
		else:
			G.add_node(ob['name'])
	return G

def getDssCoordinates(omdFilePath, outFilePath):
	''' Gets a list of location assignments for loads and buses given an omd with valid coordinates '''
	omd = json.load(open(omdFilePath))
	evil_tree = omd.get('tree',{})
	coordinateDict = {}
	for ob in evil_tree.values():
		obType = ob['object']
		obName = ob['name']
		if obType == 'bus' and obName not in coordinateDict.keys():
			print(obType + " --- " + obName)
			latitude = ob['latitude']
			longitude = ob['longitude']
			coordinateDict[obName] = (latitude, longitude)
	with open(outFilePath, "w") as coordinateListFile:
		for bus in coordinateDict.keys():
			busLat = coordinateDict[bus][0]
			busLon = coordinateDict[bus][1]
			# Coordinates are text when they come from a DSS file and numbers when geo.py wrote them.
			lineStr = f"setbusxy bus={bus} x={busLon} y={busLat}\n"
			coordinateListFile.write(lineStr)

def _transformerDssWdgToArrayFormat_toBeTested(opendss_path, out_path):
	''' Takes a dss file formatted with windings defined one at a time using the wdg property for transformers and converts it to the accepted format that sets winding values all at once with arrays of values, saved to the out_path. 
		
		Example with most properties stripped out for conciseness:

		Old: New object=Transformer.t1 windings=2 wdg=1 conn=wye kv=3 wdg=2 conn=wye kv=4

		New: New object=Transformer.t1 windings=2 conns=[wye,wye] kvs=[3,4]
	'''
	listToStr = lambda lst: str(lst).replace("'","").replace(', ',',')
	with open(opendss_path, 'r') as infile:
		inputLines = infile.readlines()
	outStr = ''
	for line in inputLines:
		if 'wdg=' not in line.lower():
			outStr += line
		else:
			propertyList = line.replace('\n','').split(' ')
			propertyDict = {}
			for prop in propertyList:
				try:
					propName,propVal = prop.split('=')
					propertyDict[propName] = propertyDict.get(propName,[])+[propVal]
				except:
					continue
			# wdg = Integer representing the winding which will become the active winding for subsequent data. Not applicable to new format 
			del propertyDict['wdg']
			outLine = propertyList[0]
			for propName,propValList in propertyDict.items():
				if len(propValList) == 1 or propName.lower() == 'emerghkva':
					outLine += f' {propName}={propValList[0]}'
				elif propName == 'bus':
					outLine += f' buses={listToStr(propValList)}'
				else:
					outLine += f' {propName}s={listToStr(propValList)}'
			outStr += f'{outLine}\n'	
	with open(out_path,'w') as outfile:
		outfile.write(outStr)

# Limits for an upload to import_circuit(). A zip over any of them is refused before anything is unpacked.
UPLOAD_LIMITS = {'max_files': 2000, 'max_bytes': 200 * 1024 * 1024, 'max_ratio': 200}

# When two solutions match. Total kW and kvar within 1, every node voltage within 0.001 per unit of its base voltage (0.1 %).
SOLUTION_TOLERANCE = {'kw': 1.0, 'kvar': 1.0, 'voltage_pu': 0.001}

# The kinds of issue that import_circuit() writes into importWarning.txt. A caller makes a kind an error by naming it in strict.
# - reference. The upload names a file outside itself, by a command or property that the import knows or by any word that is a path
#   leaving the upload, or it names a program, or the clean file still names a file. When the kind is named, a text of OpenDSS that names
#   a file outside the import's folder also stops the import.
# - warning. OpenDSS reported a message that did not stop it.
# - difference. The clean file solves differently from the original, or differently after omf's reader writes it back, or could not be
#   compared with it.
# - study. The file runs a study of its own (dynamics, a fault study or harmonics), which the clean file leaves out.
# - convergence. A solve needed higher iteration limits, which is only a sentence, or gives no solution even with them, which is an error
#   when the kind is named.
# - location. Coordinates were filled in, and the circuit has no real place and no center was given.
# - coordinates. The buses without coordinates, or the buses that were placed when coordinates were filled in, by name.
# - opened_load. A load has an opened terminal, which makes OpenDSS's power flow solve to another result, or fail, from one run to the next.
#   The sentence names the loads and their lines. When a solve then does not converge, cannot be compared or differs, the error of
#   convergence or difference ends with the same sentence.
ISSUE_KINDS = ('reference', 'warning', 'difference', 'study', 'convergence', 'location', 'coordinates', 'opened_load')

# The words that OpenDSS reads as its command "open". It takes a command from its first letters, and "open" is the first of its commands
# that starts with "o" (measured on DSS C-API 0.14.5).
_OPEN_WORDS = ('o', 'op', 'ope', 'open')

# A load named in an open command, as "load.x", "object=load.x" or "\"load.x\"". OpenDSS takes no shorter class name for an element.
_OPENED_LOAD_RE = re.compile(r'(?:^|[\s=,"\'])load\.([^\s,="\'\)\]]+)', re.I)

# The log file that import_circuit() writes beside the clean file, one sentence on each line, only when there is an issue.
IMPORT_WARNING_FILE = 'importWarning.txt'

# The iteration limits of a second solve when the first does not converge. maxiterations and maxcontroliter are each raised to this
# value, and a limit that the file set higher keeps its value. OpenDSS's own defaults are 15 and 10.
RAISED_ITERATIONS = 100

# Where a circuit's coordinates count as a real place. South, north, west and east in degrees, the box around the USA that
# omf.solvers.geo.insert_wgs84_coordinates() uses for valid latitude and longitude.
USA_BOUNDS = (18, 72, -172, -66)

# Solver settings that the save leaves out and that are written back as "set" lines when the file changed them, in this order.
# - mode goes first, because "set mode" resets number, stepsize, controlmode, loadmodel and the clock to the mode's defaults
SETTINGS_WRITTEN = (
	'mode', 'controlmode', 'number', 'stepsize', 'year', 'loadmodel', 'loadmult', 'genmult', 'algorithm', 'tolerance', 'maxiterations',
	'miniterations', 'maxcontroliter', 'trapezoidal', 'cktmodel', 'basefrequency', 'longlinecorrection', 'neglectloady', 'random', '%mean',
	'%stddev', 'ldcurve', '%growth', 'defaultdaily', 'defaultyearly', 'loadshapeclass', 'harmonics', 'normvminpu', 'normvmaxpu',
	'emergvminpu', 'emergvmaxpu', 'addtype', 'genkw', 'genpf', 'capkvar', 'autobuslist', 'allowduplicates', 'zonelock', 'ueweight',
	'lossweight', 'ueregs', 'lossregs', 'pricesignal', 'pricecurve', 'sampleenergymeters', 'numallociterations', 'seasonrating',
	'seasonsignal', 'linetypes')

# Modes that OpenDSS enters only from a solved circuit. They are the modes of a study, which a file runs with its own commands, and not
# settings. Setting one in a circuit that was never solved changes the circuit (harmonic mode recomputes the line matrices of lines with a
# geometry, measured on the NEV test feeder). Such a mode is left out of the clean file, and so are the settings that "set mode" resets,
# since they belong to the study.
RUN_MODES = ('dynamic', 'harmonic', 'harmonict', 'faultstudy')
MODE_SETTINGS = ('mode', 'controlmode', 'loadmodel', 'number', 'stepsize')

# The study that each run mode stands for, in the words of a sentence in importWarning.txt
_STUDY_NAMES = {'dynamic': 'dynamics', 'harmonic': 'harmonics', 'harmonict': 'harmonics', 'faultstudy': 'fault'}

# Options that are left out, each with the reason.
SETTINGS_LEFT_OUT = {
	'type': 'points to the active object', 'element': 'points to the active object', 'class': 'points to the active object',
	'object': 'points to the active object', 'circuit': 'points to the active circuit', 'bus': 'points to the active bus',
	'terminal': 'points to the active terminal',
	'hour': 'the clock that the file\'s own solve commands advance', 'sec': 'the clock that the file\'s own solve commands advance',
	'time': 'the clock that the file\'s own solve commands advance',
	'h': 'the same value as stepsize, which is written',
	'frequency': 'the frequency of the last solution, which a harmonic solve changes, while basefrequency is written',
	'voltagebases': 'written by the save', 'defaultbasefrequency': 'written by the save', 'earthmodel': 'written by the save',
	'editor': 'a program on the server', 'datapath': 'a folder on the server', 'casename': 'names the output folder',
	'demandinterval': 'writes output files', 'diverbose': 'writes output files', 'log': 'writes output files', 'recorder': 'writes output files',
	'overloadreport': 'writes output files', 'voltexceptionreport': 'writes output files', 'querylog': 'writes output files',
	'eventlogdefault': 'a log setting', 'tracecontrol': 'writes output files', 'showexport': 'a report setting', 'showreports': 'a report setting',
	'concatenatereports': 'a report setting', 'registryupdate': 'a Windows registry setting', 'dssvisualizationtool': 'a plot setting',
	'keeplist': 'an input to circuit reduction, an action', 'reduceoption': 'an input to circuit reduction, an action',
	'zmag': 'an input to circuit reduction, an action', 'keepload': 'an input to circuit reduction, an action',
	'%normal': 'an action on line ratings, whose result the saved lines keep',
	'allocationfactors': 'an action on loads, whose result the saved loads keep, and get cannot read it',
	'cfactors': 'an action on loads, whose result the saved loads keep, and get cannot read it',
	'processtime': 'a timer', 'totaltime': 'a timer', 'steptime': 'a timer',
	'numcpus': 'parallel machinery', 'numcores': 'parallel machinery', 'numactors': 'parallel machinery', 'activeactor': 'parallel machinery',
	'cpu': 'parallel machinery', 'actorprogress': 'parallel machinery', 'parallel': 'parallel machinery', 'numanodes': 'parallel machinery',
	'markercode': 'a plot setting', 'nodewidth': 'a plot setting', 'markswitches': 'a plot setting', 'switchmarkercode': 'a plot setting',
	'daisysize': 'a plot setting', 'marktransformers': 'a plot setting', 'transmarkercode': 'a plot setting', 'transmarkersize': 'a plot setting',
	'markcapacitors': 'a plot setting', 'markregulators': 'a plot setting', 'markpvsystems': 'a plot setting', 'markstorage': 'a plot setting',
	'capmarkercode': 'a plot setting', 'regmarkercode': 'a plot setting', 'pvmarkercode': 'a plot setting', 'storemarkercode': 'a plot setting',
	'capmarkersize': 'a plot setting', 'regmarkersize': 'a plot setting', 'pvmarkersize': 'a plot setting', 'storemarkersize': 'a plot setting',
	'markfuses': 'a plot setting', 'fusemarkercode': 'a plot setting', 'fusemarkersize': 'a plot setting', 'markreclosers': 'a plot setting',
	'reclosermarkercode': 'a plot setting', 'reclosermarkersize': 'a plot setting', 'markrelays': 'a plot setting',
	'relaymarkercode': 'a plot setting', 'relaymarkersize': 'a plot setting'}

# Commands whose first word after the command is a file, and properties whose value is a file or a program.
_PATH_COMMANDS = ('redirect', 'compile', 'buscoords', 'latlongcoords', 'giscoords', 'uuids', 'cd', 'fileedit', 'alignfile')
_PATH_PROPERTIES = ('file', 'csvfile', 'sngfile', 'dblfile', 'pqcsvfile', 'datapath', 'dir', 'filename', 'scriptfilename')
_PROGRAM_PROPERTIES = ('usermodel', 'dllname', 'editor', 'shaftmodel', 'dynadll')
_PROPERTY_RE = re.compile(r'(?<![\w%])(' + '|'.join(_PATH_PROPERTIES + _PROGRAM_PROPERTIES) + r')\s*=\s*("[^"]*"|\'[^\']*\'|[^\s,\)\]\}]+)', re.I)

# The mode property of a set or solve command, such as "mode=dynamics" in "set mode=dynamics number=1"
_MODE_RE = re.compile(r'(?<![\w%])mode\s*=\s*("[^"]*"|\'[^\']*\'|[^\s,\)\]\}]+)', re.I)

# A setbusxy line of a clean file, which the save writes for every bus with coordinates
_SETBUSXY_RE = re.compile(r'^setbusxy\s+bus=(\S+)\s+x=(\S+)\s+y=(\S+)\s*$', re.M)

class DssImportError(ValueError):
	'''A circuit that cannot be imported. A ValueError, so that a web route can show its text to the user.'''

def safe_extract(zip_path, dest, limits=UPLOAD_LIMITS):
	'''
	Unpack a zip into a folder, and refuse a zip that is too large or holds a member that would land outside the folder.
	Every member is checked before anything is written. Links are refused, because they can point outside the folder.
	:param zip_path: the uploaded zip file
	:type zip_path: str
	:param dest: the folder to unpack into
	:type dest: str
	:param limits: the most files, the most unpacked bytes and the largest ratio of unpacked to packed size
	:type limits: dict
	:return: the paths of the unpacked files
	:rtype: list
	'''
	try:
		zf = zipfile.ZipFile(zip_path)
	except zipfile.BadZipFile as e:
		raise DssImportError(f'The upload is not a readable zip file ({e}).')
	members = [m for m in zf.infolist() if not m.is_dir()]
	if len(members) > limits['max_files']:
		raise DssImportError(f'The zip holds {len(members)} files. The limit is {limits["max_files"]}.')
	total = sum(m.file_size for m in members)
	if total > limits['max_bytes']:
		raise DssImportError(f'The zip unpacks to {total / 1e6:.0f} MB. The limit is {limits["max_bytes"] / 1e6:.0f} MB.')
	packed = sum(m.compress_size for m in members) or 1
	if total / packed > limits['max_ratio']:
		raise DssImportError(f'The zip unpacks to {total / packed:.0f} times its size, which looks like a zip bomb.')
	root = os.path.realpath(dest)
	for m in members:
		if stat.S_ISLNK(m.external_attr >> 16):
			raise DssImportError(f'The zip member "{m.filename}" is a link. Links are not accepted.')
		target = os.path.realpath(os.path.join(root, m.filename.replace('\\', '/')))
		if os.path.isabs(m.filename) or not target.startswith(root + os.sep):
			raise DssImportError(f'The zip member "{m.filename}" would be written outside the upload folder.')
	out = []
	for m in members:
		target = os.path.join(root, m.filename.replace('\\', '/'))
		os.makedirs(os.path.dirname(target), exist_ok=True)
		with zf.open(m) as src, open(target, 'wb') as dst:
			shutil.copyfileobj(src, dst)
		out.append(target)
	return out

def find_master(files, master_name=None):
	'''
	Pick the master file among the unpacked files.
	The master is the file named master_name, else the one file named master.dss in any letter case, else the only .dss file.
	:param files: the unpacked file paths
	:type files: list
	:param master_name: the master's file name, or None for master.dss
	:type master_name: str
	:return: the master's path
	:rtype: str
	'''
	want = (master_name or 'master.dss').lower()
	hits = [f for f in files if os.path.basename(f).lower() == want]
	if len(hits) == 1:
		return hits[0]
	if len(hits) > 1:
		common = os.path.commonpath(files)
		raise DssImportError(f'The zip has {len(hits)} files named {want}, which are ' + ', '.join(sorted(os.path.relpath(h, common) for h in hits)) + '. Keep one.')
	dss_files = [f for f in files if f.lower().endswith('.dss')]
	if master_name is None and len(dss_files) == 1:
		return dss_files[0]
	raise DssImportError(f'The zip has no file named {want}. Its .dss files are ' + ', '.join(sorted(os.path.basename(f) for f in dss_files)[:20]) + '.')

def _resolve(target, folder):
	'''Turn a file name as OpenDSS reads it into a full path. Backslashes become slashes, and a Windows drive path counts as absolute.'''
	path = target.strip('"\'').replace('\\', '/')
	if re.match(r'^[A-Za-z]:/', path) or path.startswith('//'):
		return path
	return os.path.realpath(os.path.join(folder, path))

# The characters that open a quoted string or a group in OpenDSS's parser, each with the character that closes it
_QUOTE_PAIRS = {'"': '"', "'": "'", '(': ')', '[': ']', '{': '}'}

def _comment_start(line):
	'''
	Find where the comment of a command line starts, as OpenDSS's parser finds it, so that the text before it is what OpenDSS reads.
	OpenDSS reads a line as items that white space, commas and "=" separate. An item that starts with a quote or an opening bracket runs to
	the character that closes it, or to the end of the line when nothing closes it, and "!" and "//" inside it are plain text. So
	redirect "d//../x.dss" names the path d//../x.dss. Anywhere else, at the start of an item or inside one, "!" or "//" starts the comment,
	and a quote or bracket inside an item that did not start with one opens nothing.
	:param line: a line of an OpenDSS file
	:type line: str
	:return: the index of the first character of the comment, or the length of the line when it has no comment
	:rtype: int
	'''
	i, end = 0, len(line)
	while i < end:
		char = line[i]
		if char in ' \t,=':
			i += 1
		elif char == '!' or line.startswith('//', i):
			return i
		elif char in _QUOTE_PAIRS:
			# - A quoted string or a group. Its comment marks are text, and without its closing character it takes the rest of the line
			close = line.find(_QUOTE_PAIRS[char], i + 1)
			if close < 0:
				return end
			i = close + 1
		else:
			# - A plain item runs to the next separator, and a comment mark inside it ends the line there
			while i < end and line[i] not in ' \t,=':
				if line[i] == '!' or line.startswith('//', i):
					return i
				i += 1
	return end

def _code_lines(path):
	'''
	Yield each line of an OpenDSS file that holds a command, as its line number and its text without the comment.
	Comments are dropped the way OpenDSS drops them, "!" and "//" to the end of the line where they are not inside a quoted string or a
	group (_comment_start()), and "/* */" blocks that open a line.
	A block comment opens only at the very first character of a line, as in OpenDSS, which reads " /*" after a space or tab as an unknown
	command and goes on to read the lines after it.
	'''
	with open(path, encoding='utf-8', errors='replace') as f:
		lines = f.read().replace('\r', '').split('\n')
	in_block = False
	for number, raw in enumerate(lines, 1):
		line = raw.strip()
		if in_block:
			in_block = '*/' not in line
			continue
		if raw.startswith('/*'):
			in_block = '*/' not in line
			continue
		line = line[:_comment_start(line)].strip()
		if line:
			yield number, line

def find_references(master_path, root):
	'''
	Find every file and program that a circuit file names, following redirect and compile into the files they name.
	The search reads the text, as OpenDSS would, and follows OpenDSS's folder rules. A redirected file reads its names from its own folder and
	returns to the caller's folder afterwards. compile, cd and "set datapath" change the folder for the lines after them.
	:param master_path: the master file
	:type master_path: str
	:param root: the upload folder. A file outside it counts as outside.
	:type root: str
	:return: one dict per reference with the holding file, the line, the command or property, the name as written, the resolved path,
		whether it is outside the folder, whether it exists, and its kind ("file", or "program" for a user model, DLL or editor)
	:rtype: list
	'''
	root = os.path.realpath(root)
	found, seen = [], set()
	def inside(path):
		return os.path.isabs(path) and os.path.commonpath([path, root]) == root
	def show(path):
		return os.path.relpath(path, root) if inside(path) else path
	def read(path, folder):
		# - Each file is read once, which also stops a loop of redirects
		if path in seen:
			return folder
		seen.add(path)
		for number, line in _code_lines(path):
			words = line.split(None, 1)
			word = words[0].lower()
			rest = words[1].strip() if len(words) > 1 else ''
			# - A command whose first argument is a file
			if word in _PATH_COMMANDS and rest and '=' not in rest.split(None, 1)[0]:
				target = re.match(r'("[^"]*"|\'[^\']*\'|\S+)', rest).group(1)
				resolved = _resolve(target, folder)
				if not os.path.exists(resolved) and os.path.exists(resolved + '.dss'):
					resolved += '.dss'
				found.append({'file': show(path), 'line': number, 'word': word, 'target': target.strip('"\''), 'path': show(resolved),
					'outside': not inside(resolved), 'exists': os.path.exists(resolved), 'kind': 'file'})
				if word in ('redirect', 'compile') and inside(resolved) and os.path.isfile(resolved):
					child_folder = read(resolved, os.path.dirname(resolved))
					if word == 'compile':
						folder = child_folder
				elif word == 'cd':
					folder = resolved
			# - export writes to the file named by its optional second word
			if word == 'export' and len(rest.split()) > 1 and '=' not in rest.split()[1]:
				target = rest.split()[1]
				resolved = _resolve(target, folder)
				found.append({'file': show(path), 'line': number, 'word': word, 'target': target.strip('"\''), 'path': show(resolved),
					'outside': not inside(resolved), 'exists': os.path.exists(resolved), 'kind': 'file'})
			# - Properties whose value is a file or a program, also inside lists such as mult=(file=x.csv)
			for m in _PROPERTY_RE.finditer(line):
				name, target = m.group(1).lower(), m.group(2)
				kind = 'program' if name in _PROGRAM_PROPERTIES else 'file'
				resolved = _resolve(target, folder)
				found.append({'file': show(path), 'line': number, 'word': name, 'target': target.strip('"\''), 'path': show(resolved),
					'outside': kind == 'program' or not inside(resolved), 'exists': os.path.exists(resolved), 'kind': kind})
				if name == 'datapath' and word == 'set':
					folder = resolved
		return folder
	master = os.path.realpath(master_path)
	# - A chain of files that redirect the next one goes as deep as Python's own limit allows, and a deeper chain is refused
	try:
		read(master, os.path.dirname(master))
	except RecursionError:
		raise DssImportError(f'{show(master)} redirects or compiles files that redirect further files in a chain deeper than the import can '
			'follow. Redirect the files one after the other from the master in place of each file redirecting the next.')
	return found

def _as_uploaded(text, folder, references):
	'''
	Name the files in a text of OpenDSS as the upload names them, so that no path of the server reaches the user.
	OpenDSS names every file that it reads by its full path. A file inside the upload keeps its path inside the upload. A file outside the upload
	gets the name that the upload gives it, as the import's own sentence names it. Only a full path is replaced, since find_references() gives a
	program inside the upload by its path inside the upload. The upload's own folder is taken out first, so that a folder outside the upload
	that holds it, such as "..", does not take part of an upload file's path. Then the longest paths are replaced first, so that a folder
	outside the upload does not take part of the path of a file in it.
	:param text: a text of OpenDSS, such as an error or a warning
	:type text: str
	:param folder: the folder that holds the upload's files, or a copy of them
	:type folder: str
	:param references: what find_references() gives for the upload
	:type references: list
	:return: the text with every such path replaced
	:rtype: str
	'''
	text = text.replace(folder + os.sep, '')
	for r in sorted((r for r in references if r['outside'] and os.path.isabs(r['path'])), key=lambda r: len(r['path']), reverse=True):
		text = text.replace(r['path'], r['target'])
	return text

# One item of a command line for the check of paths. A quoted string, a group in parentheses, brackets or braces, or a run of characters
# without white space, comma, "=", quote or bracket. OpenDSS reads a group in parentheses, brackets or braces as a quoted value, or as a
# formula in reverse Polish notation.
_ITEM_RE = re.compile(r'"[^"]*"|\'[^\']*\'|\([^)]*\)|\[[^\]]*\]|\{[^}]*\}|[^\s,="\'()\[\]{}]+')

# The parts inside a group, split on white space, commas and "="
_PART_RE = re.compile(r'[^\s,=]+')

def _leaves_upload(token):
	'''
	Whether a path, as an upload writes it, leaves the upload whatever folder it is read from. It does when it is absolute (it starts with "/",
	"~", a backslash, or a drive letter and a colon) or when one of its segments, between either kind of slash, is "..".
	:param token: a word of a command line, without its quotes
	:type token: str
	:return: whether it leaves the upload
	:rtype: bool
	'''
	if token.startswith(('/', '\\', '~')) or re.match(r'^[A-Za-z]:', token):
		return True
	return '..' in re.split(r'[\\/]', token)

# What a text must hold for one of its words to leave the upload (_leaves_upload()) or to be replaced by a variable (_expand()). That is a
# slash of either kind, "~", the ":" of a drive letter, the ".." of a parent folder, or the "@" of a variable. A text without any of them
# needs no split into words.
_MAY_LEAVE_RE = re.compile(r'[@/\\~:]|\.\.')

def _line_words(line):
	'''
	The words of a command line that the check of paths judges, as find_outside_tokens() describes them. A line is split into items
	(_ITEM_RE). A quoted item is one word without its quotes. A group is split into its parts, and a part that is only "/" in a group of
	several parts is the division of a formula. The items of OpenDSS's own parser (_PARSER_ITEM_RE) are added, without their quotes, so that a
	word that OpenDSS reads whole, such as "evil(1).inc" or "@p.(x)", is judged whole as well.
	:param line: a command line without its comment, as _code_lines() gives it
	:type line: str
	:return: the words
	:rtype: list
	'''
	words = []
	for item in _ITEM_RE.findall(line):
		if item[0] in '"\'':
			words.append(item[1:-1])
		elif item[0] in '([{':
			parts = _PART_RE.findall(item[1:-1])
			words += parts if len(parts) == 1 else [p for p in parts if p != '/']
		else:
			words.append(item)
	seen = set(words)
	return words + [w for w, _ in _parser_items(line) if w not in seen]

# One item of a command line as OpenDSS's parser reads it, and the "=" that follows it when it is a property name. A quoted string or a
# group in parentheses, brackets or braces, else a run of characters up to white space, a comma or "=".
_PARSER_ITEM_RE = re.compile(r'("[^"]*"|\'[^\']*\'|\([^)]*\)|\[[^\]]*\]|\{[^}]*\}|[^\s,=]+)\s*(=?)')

# The most values that the variables of an upload may hold together before the import gives up following them (_variable_values())
_VARIABLE_LIMIT = 1000

def _parser_items(line):
	'''The items of a command line as OpenDSS's parser reads them, each without its quotes or brackets and with whether "=" follows it.'''
	return [(m.group(1)[1:-1] if m.group(1)[0] in '"\'([{' else m.group(1), m.group(2) == '=') for m in _PARSER_ITEM_RE.finditer(line)]

def _expand(word, variables):
	'''
	Every word that OpenDSS can read in place of a word of a file, through the variables that the file's "var" commands define.
	OpenDSS replaces a word that starts with "@" and holds more than that one character. The variable's name is the word up to its first "^",
	else up to its first ".", else the whole word, in any letter case. The variable's value takes the place of the name, and the rest of the
	word, from that "^" or "." on, stays. A value that OpenDSS stored in braces, since it holds a space, loses its braces. So with
	"var @p=.", the word "@p." becomes "..". The word itself is kept too, since a word used before its variable is defined stays as it is.
	:param word: a word of a command line, without its quotes
	:type word: str
	:param variables: what _variable_values() gives, the values that each variable name in lower case can hold
	:type variables: dict
	:return: the word and every word it can become
	:rtype: set
	'''
	words = {word}
	if len(word) > 1 and word[0] == '@':
		cut = word.find('^') if '^' in word else word.find('.')
		name, rest = (word, '') if cut < 0 else (word[:cut], word[cut:])
		for value in variables.get(name.lower(), ()):
			words.add((value[1:-1] if value.startswith('{') else value) + rest)
	return words

def _variable_values(lines):
	'''
	Find every value that each OpenDSS variable can hold, from the "var" commands of the given lines, whatever file and order they come in.
	A line defines variables when its command, as OpenDSS reads it through the variables (_expand()), is "var" in any letter case. Each
	"@name=value" of the line then adds the value, with the variables in it replaced, to every name that the variable name can stand for.
	OpenDSS stores a value that holds a space in braces. Since a value can hold another variable, the search repeats until no value is added.
	:param lines: command lines without their comments, as _code_lines() gives them
	:type lines: list
	:return: the values that each variable name in lower case can hold, or None when they are more than _VARIABLE_LIMIT, as a variable
		defined through itself makes them, so that the import cannot know them
	:rtype: dict
	'''
	# - Only a line whose first item is "var" or starts with "@" can define a variable, so the other lines are left out first
	rows = [_parser_items(line) for line in lines if re.match(r'\s*["\'(\[{]?\s*(var\b|@)', line, re.I)]
	variables = {}
	while True:
		found = {}
		for items in rows:
			if not items or items[0][1] or 'var' not in {w.lower() for w in _expand(items[0][0], variables)}:
				continue
			for (name, is_name), (value, _) in zip(items[1:], items[2:]):
				if not is_name:
					continue
				for target in _expand(name, variables):
					if target.startswith('@'):
						found.setdefault(target.lower(), set()).update('{' + v + '}' if ' ' in v else v for v in _expand(value, variables))
		if found == variables:
			return variables
		if sum(len(v) for v in found.values()) > _VARIABLE_LIMIT:
			return None
		variables = found

def find_outside_tokens(master_path, root):
	'''
	Find every word of the upload's text that is a path leaving the upload, whatever command or property it belongs to, so that an
	abbreviated command, an abbreviated property, a property given by its position, a "set datapath", a "cd" or a variable are all found.
	The files read are the master, every .dss and .txt file in the upload folder, and every file that find_references() follows from the
	master. Each line is taken as _code_lines() gives it, without its comments ("!" and "//" to the end of the line, and "/* */" blocks).
	A line is split into items (_ITEM_RE), quoted strings and groups in parentheses, brackets or braces each one item, and other words split
	on white space, commas and "=". A quoted item is one word without its quotes. A group is split on white space, commas and "=" into its
	parts. A group of several parts is a formula or a list, and a part that is only "/" is the division of a formula, not a path. Any other
	word or part that leaves the upload (_leaves_upload()) is found, and so is a "/" that stands alone. "~" alone is OpenDSS's continuation
	command and is not a path. The items of OpenDSS's own parser are judged as well (_line_words()).
	OpenDSS replaces a word that starts with "@" by the value of a variable that a "var" command defines, so each word is judged as every
	word that OpenDSS can read in its place (_expand()), with the values that the variables of all the files read can hold
	(_variable_values()). Where those values cannot be known, every word that starts with "@" and holds more than that counts as leaving.
	OpenDSS runs any file as commands that a redirect or compile names, whatever its extension and however the command is spelled. So every
	file of the upload whose name a word ends with, after its variables are replaced, is read as well, until no more files are named.
	:param master_path: the master file
	:type master_path: str
	:param root: the upload folder
	:type root: str
	:return: one dict per word, with the file relative to the upload folder, the line, the word as written without quotes, and whether it
		comes back inside the upload when it is read from its file's folder. A word that leaves only through a variable also has "reads",
		the path that OpenDSS reads in its place, or None when the values of the variables cannot be known.
	:rtype: list
	'''
	root = os.path.realpath(root)
	master = os.path.realpath(master_path)
	files = [master]
	for folder, _, names in os.walk(root):
		files += [os.path.join(folder, n) for n in sorted(names) if n.lower().endswith(('.dss', '.txt'))]
	files += [os.path.join(root, r['path']) for r in find_references(master, root)
		if r['word'] in ('redirect', 'compile') and not r['outside'] and os.path.isfile(os.path.join(root, r['path']))]
	# - Every file of the upload by its name in lower case, to find the files that a word names
	by_name = {}
	for folder, _, names in os.walk(root):
		for n in names:
			by_name.setdefault(n.lower(), []).append(os.path.realpath(os.path.join(folder, n)))
	# - Read the files and the files their words name, until no more are named. The variables are found again each time, since a file
	#   that is added can define a variable that names another file.
	rows = {}
	pending = list(dict.fromkeys(os.path.realpath(f) for f in files))
	while pending:
		for path in pending:
			rows[path] = [(number, line, _line_words(line)) for number, line in _code_lines(path)]
		variables = _variable_values([line for lines in rows.values() for _, line, _ in lines])
		named = []
		for word in {word for lines in rows.values() for _, _, words in lines for word in words}:
			for value in (_expand(word, variables) if variables is not None else {word}):
				named += by_name.get(re.split(r'[\\/]', value)[-1].lower(), [])
		pending = sorted(p for p in set(named) if p not in rows)
	found = []
	for path, lines in rows.items():
		for number, line, words in lines:
			for word in words:
				if not word or word == '~':
					continue
				entry = {'file': os.path.relpath(path, root), 'line': number, 'token': word}
				# - A word that OpenDSS may replace by a value that cannot be known
				if variables is None and len(word) > 1 and word[0] == '@':
					found.append(dict(entry, inside=False, reads=None))
					continue
				# - The word as written first, then each word that OpenDSS can read in its place. One entry for each word as written.
				for value in [word] + sorted(_expand(word, variables) - {word}):
					if value != '~' and _leaves_upload(value):
						inside = not value.startswith(('/', '\\', '~')) and not re.match(r'^[A-Za-z]:', value) and '\0' not in value and \
							os.path.commonpath([os.path.realpath(os.path.join(os.path.dirname(path), value.replace('\\', '/'))), root]) == root
						found.append(dict(entry, inside=inside, **({} if value == word else {'reads': value})))
						break
	return found

def _outside_message_file(result, inside, folder):
	'''
	Find a file outside the import's folder that a result of _worker_main() names in one of OpenDSS's texts, its error or its messages.
	A text names a file in its "[file: "...", line: n]" parts, and in any quoted string that is an absolute path. A relative path is read from
	the folder of the file the worker compiled.
	:param result: what _worker_main() wrote
	:type result: dict
	:param inside: the import's folder. A file in it is not outside
	:type inside: str
	:param folder: the folder of the file that the worker compiled
	:type folder: str
	:return: None, or the path outside as OpenDSS names it and where the upload names it, as "file line n" or None
	:rtype: tuple
	'''
	inside = os.path.realpath(inside)
	texts = []
	def collect(value, key=''):
		if isinstance(value, dict):
			for k, v in value.items():
				if k in ('error', 'messages', 'solution'):
					collect(v, k)
		elif isinstance(value, list) and key == 'messages':
			texts.extend(str(v) for v in value)
		elif isinstance(value, str) and key in ('error', 'messages'):
			texts.append(value)
	collect(result)
	def outside(path):
		full = os.path.realpath(os.path.join(folder, path.replace('\\', '/')))
		return os.path.commonpath([full, inside]) != inside
	for text in texts:
		files = re.findall(r'\[file: "([^"]*)", line: (\d+)\]', text)
		quoted = [q for q in re.findall(r'"([^"]*)"', text) if q.startswith(('/', '\\', '~')) or re.match(r'^[A-Za-z]:', q)]
		for path in [f for f, _ in files] + quoted:
			if path and outside(path):
				# - Where the upload names it, the first "[file: ...]" part after it that is inside the import's folder
				names = [f for f, _ in files]
				rest = files[names.index(path) + 1:] if path in names else files
				later = [(f, n) for f, n in rest if not outside(f)]
				where = None
				if later:
					shown = os.path.realpath(os.path.join(folder, later[0][0]))
					for sub in ('upload', 'nostudy', ''):
						base = os.path.join(inside, sub) if sub else inside
						if os.path.commonpath([shown, base]) == base:
							where = f'{os.path.relpath(shown, base)} line {later[0][1]}'
							break
				return path, where
	return None

def _study_mode(value):
	'''
	Return the run mode that the value of a "mode=" property names, or None for a mode that is not a study.
	OpenDSS reads a mode from its first letters. Measured on DSS C-API 0.14.5, "dy" and longer words are dynamic, "f" and longer words are
	faultstudy, "h" up to "harmonic" and words that start with "harmonic" are harmonic, and only the whole word "harmonict" is harmonict.
	'''
	v = value.strip('"\'').lower()
	if v == 'harmonict':
		return 'harmonict'
	if v.startswith('dy'):
		return 'dynamic'
	if v.startswith('f'):
		return 'faultstudy'
	if v.startswith('h') and ('harmonic'.startswith(v) or v.startswith('harmonic')):
		return 'harmonic'
	return None

def find_studies(master_path, root):
	'''
	Find the lines of a circuit file that start a study, a set or solve command whose mode is dynamics, a fault study or harmonics.
	The master is read, and so is every file inside the upload folder that it redirects or compiles, as find_references() finds them.
	:param master_path: the master file
	:type master_path: str
	:param root: the upload folder
	:type root: str
	:return: one dict per line, with the file relative to the upload folder, the line number, the run mode and the command as written
	:rtype: list
	'''
	root = os.path.realpath(root)
	master = os.path.realpath(master_path)
	files = [master] + [os.path.join(root, r['path']) for r in find_references(master, root)
		if r['word'] in ('redirect', 'compile') and not r['outside'] and os.path.isfile(os.path.join(root, r['path']))]
	found = []
	for path in dict.fromkeys(files):
		for number, line in _code_lines(path):
			words = line.split(None, 1)
			if words[0].lower() not in ('set', 'solve') or len(words) < 2:
				continue
			for m in _MODE_RE.finditer(words[1]):
				mode = _study_mode(m.group(1))
				if mode is not None:
					found.append({'file': os.path.relpath(path, root), 'line': number, 'mode': mode, 'text': line})
	return found

def _opened_load_lines(master_path, root, loads):
	'''
	Find the lines that open a terminal of the given loads, in the master and in every file inside the upload folder that it redirects or
	compiles, as find_studies() reads them.
	A line counts when its first word is one that OpenDSS reads as "open" (_OPEN_WORDS) and it names one of the loads as "load.x". Which loads
	have an opened terminal comes from OpenDSS's own state after the compile, so a load is named even when no line is found for it.
	:param master_path: the master file
	:type master_path: str
	:param root: the upload folder
	:type root: str
	:param loads: the names of the loads with an opened terminal, in lower case and without "load."
	:type loads: list
	:return: for each load, the places of its open lines as "file line n", in the order of the files and lines
	:rtype: dict
	'''
	root = os.path.realpath(root)
	master = os.path.realpath(master_path)
	files = [master] + [os.path.join(root, r['path']) for r in find_references(master, root)
		if r['word'] in ('redirect', 'compile') and not r['outside'] and os.path.isfile(os.path.join(root, r['path']))]
	places = {name: [] for name in loads}
	for path in dict.fromkeys(files):
		for number, line in _code_lines(path):
			words = line.split(None, 1)
			if words[0].lower() not in _OPEN_WORDS or len(words) < 2:
				continue
			for m in _OPENED_LOAD_RE.finditer(words[1]):
				name = m.group(1).lower()
				if name in places:
					places[name].append(f'{os.path.relpath(path, root)} line {number}')
	return places

def _opened_load_text(places):
	'''
	The sentence of importWarning.txt for loads with an opened terminal. It names each load and where the file opens it, says why it matters
	and what to do, and gives no numbers.
	:param places: what _opened_load_lines() gives, the places of the open lines of each load
	:type places: dict
	:return: the sentence
	:rtype: str
	'''
	named = [f'"{name}"' + (f' ({", ".join(where)})' if where else '') for name, where in places.items()]
	why = ('OpenDSS\'s power flow is not reliable for a load with an opened terminal. The same file can solve to another result, or fail to '
		'converge, from one run to the next.')
	if len(named) == 1:
		return (f'The circuit opens a terminal of the load {named[0]}. {why} Disable the load in the file, with enabled=no, in place of opening '
			'its terminal.')
	return (f'The circuit opens a terminal of the loads {", ".join(named[:-1])} and {named[-1]}. {why} Disable these loads in the file, with '
		'enabled=no, in place of opening their terminals.')

def _without_studies(folder, master, studies, dest):
	'''
	Copy an upload folder and leave its studies out of the copy. In each file that starts a study, the line of its first study and every line
	after it become comments, since what follows a study is the study's own solves and output. Line numbers stay as they are, so that
	OpenDSS's messages still name the lines of the upload.
	:param folder: the upload folder
	:type folder: str
	:param master: the master file inside the upload folder
	:type master: str
	:param studies: the lines of the studies, as find_studies() returns them
	:type studies: list
	:param dest: the folder for the copy, which must not exist yet
	:type dest: str
	:return: the master's path in the copy, and for each file the first and the last line that were left out
	:rtype: tuple
	'''
	shutil.copytree(folder, dest)
	firsts = {}
	for s in studies:
		firsts[s['file']] = min(firsts.get(s['file'], s['line']), s['line'])
	spans = {}
	for name, first in firsts.items():
		path = os.path.join(dest, name)
		last = max(number for number, _ in _code_lines(path))
		with open(path, encoding='utf-8', errors='replace') as f:
			lines = f.read().replace('\r', '').split('\n')
		with open(path, 'w', encoding='utf-8') as f:
			f.write('\n'.join(lines[:first - 1] + ['! ' + line for line in lines[first - 1:]]))
		spans[name] = (first, last)
	return os.path.join(dest, os.path.relpath(master, folder)), spans

def _worker_main(task_path):
	'''
	Run one OpenDSS job in this process and write its result as JSON next to the task file.
	The job "import" compiles the master, asks OpenDSS what its save leaves out and saves the circuit.
	The job "solve" compiles a file and solves it once as a plain power flow. Each job runs in its own process, so that OpenDSS's one active
	circuit and its working folder never touch the caller, and so that the original and the clean file are solved by the same code with
	nothing asked before.
	:param task_path: a JSON file with the job, the file to compile, for "import" the folder to save into, and for "solve" the iteration
		limits to raise or None
	:type task_path: str
	:return: nothing. The result goes to the task path with ".result.json" added.
	:rtype: None
	'''
	import opendssdirect as dss
	with open(task_path) as f:
		task = json.load(f)
	# - Send OpenDSS's messages to a list as well, so that a message that does not stop the compile is still seen. Forms are allowed only so that
	#   messages reach the callback, and the editor is off, so that show and export commands open nothing.
	api = dss.Basic._api_util
	messages = []
	kinds = (api.lib_unpatched.DSSMessageType_Error, api.lib_unpatched.DSSMessageType_General)
	def on_message(ctx, text, kind, size, subkind):
		if kind in kinds:
			# - The callback writes "(266) OpenDSS Warning ...". Write it as OpenDSS's errors do, "(#266) Warning ...".
			text = ' '.join(api.ffi.string(text).decode('utf-8', 'replace').split())
			messages.append(re.sub(r'^\((\d+)\) OpenDSS ', r'(#\1) ', text))
		return 0
	callback = api.ffi.callback('int32_t(void*, char*, int32_t, int64_t, int32_t)', on_message)
	api.lib_unpatched.DSS_RegisterMessageCallback(callback)
	dss.Basic.AllowForms(True)
	dss.Basic.AllowEditor(False)
	def get(name):
		try:
			dss.Text.Command('get ' + name)
			return dss.Text.Result()
		except Exception as e:
			return None
	def options():
		return {dss.Executive.Option(i).lower(): get(dss.Executive.Option(i)) for i in range(1, dss.Executive.NumOptions() + 1)}
	def finish(result):
		with open(task_path + '.result.json', 'w') as f:
			json.dump(result, f)
	result = {}
	if task['job'] == 'import':
		# - The values of a blank circuit, to tell which options the file changed
		dss.Text.Command('clear')
		dss.Text.Command('new circuit.blank')
		result['defaults'] = options()
	# - Compile as OpenDSS does by default, stopping at the first error, which OpenDSS raises with its file and line.
	# - A message that OpenDSS raises and calls a warning also stops the compile. Then compile again with EarlyAbort off, so that OpenDSS reads
	#   past warnings, and count a numbered message without the word "warning" as an error, since EarlyAbort off would read past it too.
	# - A message that reaches the callback without stopping the compile is a warning, since OpenDSS's default reads past it.
	def compile_once(early):
		dss.Error.EarlyAbort(early)
		dss.Text.Command('clear')
		messages.clear()
		try:
			dss.Text.Command('compile "%s"' % task['path'])
			return None
		except Exception as e:
			return ' '.join(str(e).split())
	stop = compile_once(True)
	if stop is not None and 'warning' not in stop.lower():
		result['error'] = stop
	elif stop is not None:
		fatal = compile_once(False)
		errors = [m for m in messages if re.match(r'^\(#\d+\)', m) and 'warning' not in m.lower()]
		if fatal is not None or errors:
			result['error'] = fatal or errors[0]
		result['messages'] = [stop] + [m for m in messages if m.split(' [file:')[0] != stop.split(' [file:')[0]]
	else:
		result['messages'] = list(messages)
	if 'error' not in result and (dss.Basic.NumCircuits() == 0 or dss.Circuit.NumBuses() == 0):
		result['error'] = 'The file defines no circuit.'
	if 'error' not in result and dss.Basic.NumCircuits() > 1:
		result['error'] = f'The file defines {dss.Basic.NumCircuits()} circuits. Keep one.'
	if 'error' in result:
		finish(result)
		return
	# - Count every object by class, general objects such as loadshapes included
	names = []
	for cls in dss.Basic.Classes():
		dss.Basic.SetActiveClass(cls)
		if dss.ActiveClass.Count() > 0:
			names += [cls.lower() + '.' + n.lower() for n in dss.ActiveClass.AllNames()]
	result['names'] = names
	# - Each load's kW and kvar, as OpenDSS computed them from the properties in the order the file set them
	result['loads'] = {}
	i = dss.Loads.First()
	while i > 0:
		result['loads'][dss.Loads.Name().lower()] = [dss.Loads.kW(), dss.Loads.kvar()]
		i = dss.Loads.Next()
	if task['job'] == 'import':
		# - Ask what the save leaves out. The options, the disabled elements and the open conductors of each terminal.
		result['options'] = options()
		disabled, opened = [], []
		for name in dss.Circuit.AllElementNames():
			dss.Circuit.SetActiveElement(name)
			if not dss.CktElement.Enabled():
				disabled.append(name)
				continue
			conductors = dss.CktElement.NumConductors()
			for t in range(1, dss.CktElement.NumTerminals() + 1):
				shut = [c for c in range(1, conductors + 1) if dss.CktElement.IsOpen(t, c)]
				if shut:
					opened.append([name, t, [] if len(shut) == conductors else shut])
		result['disabled'], result['opened'] = disabled, opened
		# - OpenDSS does not save a disabled element. Enable each one for the save. The process ends after the save.
		for name in disabled:
			dss.Text.Command('edit %s enabled=yes' % name)
		dss.Text.Command('save circuit dir="%s"' % task['save_dir'])
		finish(result)
		return
	# - Solve once as a plain power flow and note the result. A solve that does not converge is a result, not an error.
	# - A file whose own commands leave OpenDSS in another mode (a study, or a daily or yearly run) is set to snapshot first. "set mode"
	#   reverts controlmode and loadmodel to the last values the file set, and it starts the solution afresh.
	# - The iteration limits of the task are a floor. A limit that the file set higher keeps its value.
	messages.clear()
	solution = {'error': None, 'mode': get('mode')}
	if (solution['mode'] or '').lower() not in ('snap', 'snapshot'):
		dss.Text.Command('set mode=snapshot')
	if task.get('limits'):
		for name in ('maxiterations', 'maxcontroliter'):
			if int(get(name)) < task['limits']:
				dss.Text.Command('set %s=%d' % (name, task['limits']))
	solution['limits'] = [int(get('maxiterations')), int(get('maxcontroliter'))]
	try:
		dss.Text.Command('solve')
	except Exception as e:
		solution['error'] = ' '.join(str(e).split())
	solution['messages'] = list(messages)
	solution['converged'] = bool(dss.Solution.Converged())
	solution['iterations'] = dss.Solution.Iterations()
	solution['control_iterations'] = dss.Solution.ControlIterations()
	power, losses = dss.Circuit.TotalPower(), dss.Circuit.Losses()
	solution['kw'], solution['kvar'] = -power[0], -power[1]
	solution['loss_kw'], solution['loss_kvar'] = losses[0] / 1000, losses[1] / 1000
	solution['buses'] = [b.lower() for b in dss.Circuit.AllBusNames()]
	volts = dss.Circuit.AllBusVolts()
	solution['voltages'] = {n.lower(): abs(complex(volts[2 * i], volts[2 * i + 1])) for i, n in enumerate(dss.Circuit.AllNodeNames())}
	# - Each node's base voltage in volts line to neutral, from its bus's kV base, 0 where the file set none
	bases = {}
	for b in solution['buses']:
		dss.Circuit.SetActiveBus(b)
		bases[b] = dss.Bus.kVBase() * 1000
	solution['bases'] = {n: bases.get(n.rsplit('.', 1)[0], 0.0) for n in solution['voltages']}
	result['solution'] = solution
	finish(result)

def _run_worker(job, path, work, timeout, save_dir=None, limits=None, guard=None):
	'''
	Run _worker_main in a new Python process and return its result. A process that stops without a result raises DssImportError.
	The process is started as "python -I dssConvert.py --worker <task file>", isolated from the caller's environment, with the folder of the
	file to compile as its working folder.
	:param job: "import" or "solve"
	:type job: str
	:param path: the file to compile
	:type path: str
	:param work: the folder for the task file and its result
	:type work: str
	:param timeout: the most seconds the process may take
	:type timeout: float
	:param save_dir: for "import", the folder that OpenDSS saves the circuit into
	:type save_dir: str
	:param limits: for "solve", the iteration limits to raise, or None to keep the file's own
	:type limits: int
	:param guard: None, or the import's folder. When it is given and one of OpenDSS's texts in the result names a file outside it
		(_outside_message_file()), the run raises DssImportError with the sentence of a file outside the upload, and none of OpenDSS's text
		is passed on, so that nothing of a file of the server reaches the caller through an error
	:type guard: str
	:return: the result that _worker_main() wrote
	:rtype: dict
	'''
	# - A new task file for each run, so that a result from an earlier run is never read
	handle, task_path = tempfile.mkstemp(prefix=job + '_', suffix='.json', dir=work)
	with os.fdopen(handle, 'w') as f:
		json.dump({'job': job, 'path': path, 'save_dir': save_dir, 'limits': limits}, f)
	# - A process that runs past the time limit is stopped, and the user is told what usually causes it
	try:
		r = subprocess.run([sys.executable, '-I', os.path.abspath(__file__), '--worker', task_path], capture_output=True, text=True,
			timeout=timeout, cwd=os.path.dirname(path))
	except subprocess.TimeoutExpired:
		raise DssImportError(f'OpenDSS did not finish reading and solving the circuit within {timeout:g} seconds, and it was stopped. Look in the '
			'file for a redirect or compile that runs a file again, or for a long study such as a yearly or duty run with many steps.')
	if not os.path.exists(task_path + '.result.json'):
		raise DssImportError('OpenDSS stopped while reading the circuit. ' + ' '.join((r.stderr.strip().splitlines() or ['No message.'])[-1:]))
	with open(task_path + '.result.json') as f:
		result = json.load(f)
	if guard is not None:
		found = _outside_message_file(result, guard, os.path.dirname(path))
		if found is not None:
			path_outside, where = found
			raise DssImportError(f'{where or "The circuit"} names the file "{path_outside}" outside the upload.')
	return result

def _solve(path, work, timeout, guard=None):
	'''
	Solve a file in a new process as a plain power flow, and once more with higher iteration limits when the first solve does not converge.
	The second solve is made only when one of the two limits is below RAISED_ITERATIONS.
	:param path: the file to compile and solve
	:type path: str
	:param work: the folder for the task files
	:type work: str
	:param timeout: the most seconds each OpenDSS process may take
	:type timeout: float
	:param guard: None, or the import's folder, as _run_worker() takes it
	:type guard: str
	:return: the result of the solve that counts, and the result of the first solve when a second one was made, else None
	:rtype: tuple
	'''
	first = _run_worker('solve', path, work, timeout, guard=guard)
	if 'error' in first or first['solution']['converged'] or min(first['solution']['limits']) >= RAISED_ITERATIONS:
		return first, None
	return _run_worker('solve', path, work, timeout, limits=RAISED_ITERATIONS, guard=guard), first

def _inline(path, seen):
	'''Return the text of a saved file with each Redirect replaced by the file it names and each BusCoords by setbusxy lines.'''
	out = []
	with open(path, encoding='utf-8', errors='replace') as f:
		lines = f.readlines()
	for line in lines:
		m = re.match(r'\s*redirect\s+(.+?)\s*(!.*)?$', line, re.I)
		b = re.match(r'\s*buscoords\s+(.+?)\s*(!.*)?$', line, re.I)
		if m:
			child = os.path.join(os.path.dirname(path), m.group(1).strip('"\''))
			if child in seen:
				raise DssImportError(f'The saved circuit redirects {os.path.basename(child)} twice.')
			seen.add(child)
			out.append(_inline(child, seen))
		elif b:
			coords = os.path.join(os.path.dirname(path), b.group(1).strip('"\''))
			with open(coords) as f:
				for row in f:
					parts = [p.strip() for p in row.split(',')]
					if len(parts) >= 3 and parts[0]:
						out.append(f'setbusxy bus={parts[0]} x={parts[1]} y={parts[2]}\n')
		else:
			out.append(line)
	return ''.join(out)

def strict_form(text):
	'''
	Rewrite OpenDSS text into the strict form of omf's readers.
	Lower case, no comments, no quotes, "new object=type.name", and lists in brackets or parentheses with commas and no spaces.
	:param text: OpenDSS text, as the save writes it
	:type text: str
	:return: the text in the strict form, one command per line
	:rtype: str
	'''
	out = []
	for line in text.replace('\r', '').split('\n'):
		code = line.split('!', 1)[0].strip()
		if not code:
			continue
		low = code.lower().replace('"', '')
		if low.split(None, 1)[0] in ('show', 'plot', 'export', 'visualize'):
			continue
		# - Lists. "[a, b, ]" and "(a b)" become "[a,b]" and "(a,b)".
		low = re.sub(r'([\[\(])([^\]\)]*)([\]\)])', lambda m: m.group(1) + ','.join(p for p in re.split(r'[\s,]+', m.group(2)) if p) + m.group(3), low)
		low = re.sub(r'^(new|edit)\s+(?!object=)', r'\1 object=', low)
		# - The save writes "----" for some properties of a switch line, which OpenDSS itself cannot read back
		low = re.sub(r'\s+\S+=-{4}(?=\s|$)', '', low)
		out.append(low)
	return '\n'.join(out) + '\n'

def merge_saved(save_dir):
	'''
	Merge the files of OpenDSS's "save circuit" into one text in the strict form, in the order the saved master gives.
	:param save_dir: the folder that "save circuit" wrote
	:type save_dir: str
	:return: the merged text
	:rtype: str
	'''
	masters = [f for f in os.listdir(save_dir) if f.lower() == 'master.dss']
	if len(masters) != 1:
		raise DssImportError(f'OpenDSS saved {len(masters)} master files.')
	return strict_form(_inline(os.path.join(save_dir, masters[0]), set()))

def _value(text):
	'''Write an option's value in the strict form, a list with commas and no spaces.'''
	text = text.strip()
	if ' ' in text and not text.startswith(('[', '(')):
		text = '[' + text + ']'
	return strict_form('x ' + text)[2:].strip()

def write_back(info):
	'''
	Write the lines that put back what OpenDSS's save leaves out.
	A calcvoltagebases line, the disabled elements, the open terminals and conductors, and the changed solver settings.
	:param info: the result of the "import" job, with its options, defaults, disabled and opened lists
	:type info: dict
	:return: the lines, the settings written as a dict of name to value, and the changed settings left out as a dict of name to value and reason
	:rtype: tuple
	'''
	lines = ['calcvoltagebases']
	lines += [f'edit object={n.lower()} enabled=no' for n in info['disabled']]
	for name, terminal, conductors in info['opened']:
		if conductors:
			lines += [f'open object={name.lower()} term={terminal} cond={c}' for c in conductors]
		else:
			lines.append(f'open object={name.lower()} term={terminal}')
	changed = {k: v for k, v in info['options'].items() if v != info['defaults'].get(k)}
	run_mode = (info['options'].get('mode') or '').lower() in RUN_MODES
	written = {k: changed[k] for k in SETTINGS_WRITTEN if k in changed and changed[k] is not None and not (run_mode and k in MODE_SETTINGS)}
	def reason(k):
		if run_mode and k in MODE_SETTINGS:
			return 'belongs to the run mode ' + info['options']['mode'] + ', which OpenDSS enters only from a solved circuit'
		return SETTINGS_LEFT_OUT.get(k, 'not a setting this function knows')
	left_out = {k: [v, reason(k)] for k, v in changed.items() if k not in written}
	lines += [f'set {k}={_value(v)}' for k, v in written.items()]
	return '\n'.join(lines) + '\n', written, left_out

def compare_solutions(before, after, tolerance=SOLUTION_TOLERANCE):
	'''
	Compare two solutions of the "solve" result form.
	:param before: the solution of the original
	:type before: dict
	:param after: the solution of the clean file
	:type after: dict
	:param tolerance: the largest differences in kW, kvar and per unit node voltage that still match
	:type tolerance: dict
	:return: the differences, the node with the largest voltage difference, the nodes on one side only, and "matches"
	:rtype: dict
	'''
	# - A node's voltage difference is measured in per unit of its base, so that a neutral near 0 V does not count a few millivolts as a large
	#   share. The base is the original's, else the clean file's, else the node's own voltage and at least 1 V.
	def number(x):
		return x if isinstance(x, (int, float)) and not math.isnan(x) else None
	out = {'converged': [before['converged'], after['converged']], 'errors': [before['error'], after['error']],
		'kw': [before['kw'], after['kw']], 'kvar': [before['kvar'], after['kvar']], 'loss_kw': [before['loss_kw'], after['loss_kw']],
		'iterations': [before['iterations'], after['iterations']], 'control_iterations': [before['control_iterations'], after['control_iterations']]}
	vb, va = before['voltages'], after['voltages']
	out['nodes_only_before'] = sorted(set(vb) - set(va))[:20]
	out['nodes_only_after'] = sorted(set(va) - set(vb))[:20]
	worst, node = 0.0, None
	for n in set(vb) & set(va):
		if number(vb[n]) is None or number(va[n]) is None:
			worst, node = float('nan'), n
			break
		base = before['bases'].get(n) or after['bases'].get(n) or max(vb[n], 1.0)
		d = abs(va[n] - vb[n]) / base
		if d > worst:
			worst, node = d, n
	out['voltage_pu'], out['voltage_node'] = worst, node
	kw = [number(before['kw']), number(after['kw'])]
	kvar = [number(before['kvar']), number(after['kvar'])]
	out['matches'] = (before['converged'] and after['converged'] and None not in kw + kvar and abs(kw[0] - kw[1]) <= tolerance['kw']
		and abs(kvar[0] - kvar[1]) <= tolerance['kvar'] and number(worst) is not None and worst <= tolerance['voltage_pu']
		and not out['nodes_only_before'] and not out['nodes_only_after'])
	return out

def _judge(c, tolerance=SOLUTION_TOLERANCE):
	'''
	Turn a comparison of compare_solutions() into "same", "differs" or "not compared".
	Two solutions that both converge are the same when they match. Two that both stop without converging are still compared by their numbers,
	since both files stop after the same iterations. A side without numbers (NaN) cannot be compared.
	'''
	if c['matches']:
		return 'same'
	numbers = [x for pair in (c['kw'], c['kvar']) for x in pair] + [c['voltage_pu']]
	if any(not isinstance(x, (int, float)) or math.isnan(x) for x in numbers):
		return 'not compared'
	stopped_alike = (not any(c['converged']) and abs(c['kw'][0] - c['kw'][1]) <= tolerance['kw'] and abs(c['kvar'][0] - c['kvar'][1]) <= tolerance['kvar']
		and c['voltage_pu'] <= tolerance['voltage_pu'] and not c['nodes_only_before'] and not c['nodes_only_after'])
	return 'same' if stopped_alike else 'differs'

def _number_text(x, decimals):
	'''
	A number as a sentence in importWarning.txt writes it, with the given decimals. A number of a billion or more, which only a solve that
	diverged gives, is written with three significant digits and its power of ten, such as "-7.21e+228", in place of all its digits.
	:param x: the number
	:type x: float
	:param decimals: the decimals of a number below a billion
	:type decimals: int
	:return: the number as text
	:rtype: str
	'''
	return f'{x:.3g}' if abs(x) >= 1e9 else f'{x:.{decimals}f}'

def _kw_text(x):
	'''A total power as a sentence in importWarning.txt writes it, one decimal and the unit, or a phrase for a value that is not a number.'''
	return f'{_number_text(x, 1)} kW' if isinstance(x, (int, float)) and not math.isnan(x) else 'no number for the power'

def _difference_text(c, first, second):
	'''
	The sentence for importWarning.txt about two solutions that differ, with both kW and kvar figures and the node with the largest voltage
	difference.
	:param c: the comparison of compare_solutions()
	:type c: dict
	:param first: the name of the first file in the sentence, such as "the original"
	:type first: str
	:param second: the name of the second file in the sentence, such as "the clean file"
	:type second: str
	:return: the sentence
	:rtype: str
	'''
	# - Why, where convergence tells it
	why = ''
	if c['converged'][0] and not c['converged'][1]:
		why = f', since {second} does not converge'
	elif c['converged'][1] and not c['converged'][0]:
		why = f', since {first} does not converge'
	elif not any(c['converged']):
		why = ', since neither converges and they stop at different values'
	def power(i):
		kvar = c['kvar'][i]
		return _kw_text(c['kw'][i]) + (f' and {_number_text(kvar, 1)} kvar' if isinstance(kvar, (int, float)) and not math.isnan(kvar) else '')
	text = f'{second[0].upper() + second[1:]} solves differently from {first}{why}. {first[0].upper() + first[1:]} gives {power(0)}, {second} {power(1)}'
	pu = c['voltage_pu']
	if c['voltage_node'] is not None and isinstance(pu, (int, float)) and not math.isnan(pu):
		text += f', and the largest voltage difference is {_number_text(pu, 5)} per unit at node {c["voltage_node"]}.'
	elif c['voltage_node'] is not None:
		text += f', and the voltage at node {c["voltage_node"]} is not a number.'
	else:
		text += '.'
	only = len(c['nodes_only_before']) + len(c['nodes_only_after'])
	if only:
		text += f' Some nodes are in only one of them, for example {(c["nodes_only_before"] + c["nodes_only_after"])[0]}.'
	return text

def _convergence_text(name, result, first):
	'''
	The sentence for importWarning.txt about a solve that did not converge at first, or None when it converged at once.
	:param name: the file in the sentence, such as "ieee30.dss" or "The clean file"
	:type name: str
	:param result: the result of the solve that counts, from _solve()
	:type result: dict
	:param first: the result of the first solve when a second one was made, else None
	:type first: dict
	:return: the sentence and whether it says that there is no solution, or None
	:rtype: tuple
	'''
	s = result['solution']
	if first is None and s['converged']:
		return None
	def limits(x):
		return f'maxiterations={x["solution"]["limits"][0]} and maxcontroliter={x["solution"]["limits"][1]}'
	if first is None:
		return f'{name} does not converge with {limits(result)}, and OpenDSS stops at {_kw_text(s["kw"])}.', True
	if s['converged']:
		return (f'{name} does not converge with {limits(first)}. It converges with {limits(result)} after {_count_text(s["iterations"], "iteration")} '
			f'and {_count_text(s["control_iterations"], "control iteration")}, so the clean file sets both limits.'), False
	return f'{name} does not converge with {limits(first)} nor with {limits(result)}, and OpenDSS stops at {_kw_text(s["kw"])}.', True

def _values_that_differ(before, after):
	'''
	Return the names whose values differ between two dicts of name to a list of numbers, by more than one part in a million.
	A name whose original value is not a number (NaN) is left out, since there is nothing to write back.
	'''
	def differ(a, b):
		return len(a) != len(b) or any(math.isnan(y) or abs(x - y) > 1e-6 * max(abs(x), abs(y), 1.0) for x, y in zip(a, b))
	return sorted(n for n, v in before.items() if n in after and not any(map(math.isnan, v)) and differ(v, after[n]))

def _strict_kinds(strict):
	'''Turn the strict argument into the set of kinds of issue that raise. True means all of ISSUE_KINDS.'''
	if strict is True:
		return set(ISSUE_KINDS)
	if not strict:
		return set()
	kinds = set(strict)
	unknown = kinds - set(ISSUE_KINDS)
	if unknown:
		raise ValueError(f'Unknown kinds of issue {sorted(unknown)}. The kinds are {list(ISSUE_KINDS)}.')
	return kinds

def set_load_powers(text, powers):
	'''
	Write each named load's kW and kvar into the load's own command in a clean file's text.
	The earlier kw and kvar words of the command are taken out and both values are written at its end, where no other property of the
	load can change them. The load stays one command, so a reader that lists loads sees each load once.
	:param text: the text of a clean file in the strict form
	:type text: str
	:param powers: load name to [kW, kvar]
	:type powers: dict
	:return: the text with the values written, and the names of the loads that were found
	:rtype: tuple
	'''
	lines = text.split('\n')
	found = []
	i = 0
	while i < len(lines):
		words = lines[i].split()
		name = words[1][len('object=load.'):] if len(words) > 1 and words[0] == 'new' and words[1].startswith('object=load.') else None
		if name not in powers:
			i += 1
			continue
		# - The command is this line and the continuation lines that follow it
		last = i
		while last + 1 < len(lines) and lines[last + 1].startswith('~'):
			last += 1
		command = [re.sub(r'\s(?:kw|kvar)=\S+', '', line) for line in lines[i:last + 1]]
		command = [line for line in command if line.strip() != '~']
		command[-1] += f' kw={repr(powers[name][0])} kvar={repr(powers[name][1])}'
		lines[i:last + 1] = command
		found.append(name)
		i += len(command)
	return '\n'.join(lines), found

def _coordinates_in(text):
	'''Return the coordinates that the setbusxy lines of a clean file give, as bus name to (x, y). The last line for a bus counts, as in OpenDSS.'''
	return {m.group(1): (float(m.group(2)), float(m.group(3))) for m in _SETBUSXY_RE.finditer(text)}

def _names_text(names):
	'''A list of bus names as a sentence in importWarning.txt writes it, with commas.'''
	return ', '.join(names)

def _count_text(n, word):
	'''A count and its noun as a sentence in importWarning.txt writes them, such as "1 bus" or "3 buses".'''
	plural = {'bus': 'buses', 'iteration': 'iterations', 'control iteration': 'control iterations'}[word]
	return f'{n} {word if n == 1 else plural}'

def add_coordinates(clean_path, buses, center=None):
	'''
	Give every bus of a clean file coordinates, so that every later reader of the file finds a place for every bus.
	omf's own two functions do the work, geo.insert_missing_nodes() and geo.insert_wgs84_coordinates(). A bus without coordinates is placed
	at its line's length from the bus it hangs from.
	- A file has a real place when it has coordinates and all of them lie inside USA_BOUNDS. Its coordinates stay as they are, only the buses
	  without coordinates get a setbusxy line, and center is not used. A bus at exactly (0, 0) counts as a bus without coordinates.
	- Any other file, one without coordinates or one whose coordinates are a drawing, is placed around center, and every setbusxy line of
	  the file is replaced. A drawing keeps its shape and gets the size of the circuit's own lines.
	:param clean_path: the clean .dss file, which is changed in place
	:type clean_path: str
	:param buses: the names of the buses that OpenDSS lists for the file
	:type buses: list
	:param center: (latitude, longitude) in degrees for a file without a real place. None means the default center of geo.insert_wgs84_coordinates().
	:type center: tuple
	:return: the count of buses, the names of the buses that had no coordinates, where the place comes from ('file', 'center' or 'default'),
		the center used, and the names of the buses that got a setbusxy line
	:rtype: dict
	'''
	from omf.solvers import geo
	if center is not None and not (-90 <= float(center[0]) <= 90 and -180 <= float(center[1]) <= 180):
		raise DssImportError(f'The center {tuple(center)} is not a latitude and a longitude in degrees.')
	with open(clean_path) as f:
		text = f.read()
	# - A bus at exactly (0, 0) was never placed by the file, so it counts as a bus without coordinates, as geo.py counts it
	have = {name: xy for name, xy in _coordinates_in(text).items() if xy != (0.0, 0.0)}
	south, north, west, east = USA_BOUNDS
	real_place = bool(have) and all(south <= y <= north and west <= x <= east for x, y in have.values())
	without = [b for b in buses if b not in have]
	if real_place and not without:
		return {'buses': len(buses), 'without': [], 'place': 'file', 'center': None, 'written': []}
	place = 'file' if real_place else ('center' if center is not None else 'default')
	default = inspect.signature(geo.insert_wgs84_coordinates).parameters['center'].default
	used = (float(center[0]), float(center[1])) if center is not None else default
	# - RADIUS=0 keeps dssToOmd() from scattering the loads around their buses, which only a map needs
	omd = {'syntax': 'DSS', 'tree': dssToOmd(clean_path, '', RADIUS=0, write_out=False)}
	geo.insert_missing_nodes(omd)
	geo.insert_wgs84_coordinates(omd, center=used)
	rows = {o['name']: o for o in omd['tree'].values() if o.get('object') == 'bus'}
	left = [b for b in buses if b not in rows or 'latitude' not in rows[b] or 'longitude' not in rows[b]]
	if left:
		raise DssImportError(f'{len(left)} buses got no coordinates, for example {left[0]}.')
	# - Every setbusxy line of a bus that gets a new line is taken out, which for a file with a real place is only a line that says (0, 0)
	named = without if real_place else list(buses)
	replaced = set(named)
	def bus_of(line):
		found = re.match(r'setbusxy\s+bus=(\S+)', line)
		return found.group(1) if found else None
	text = ''.join(line for line in text.splitlines(True) if not (line.startswith('setbusxy ') and (not real_place or bus_of(line) in replaced)))
	lines = [f'setbusxy bus={b} x={float(rows[b]["longitude"]):.8f} y={float(rows[b]["latitude"]):.8f}\n' for b in named]
	with open(clean_path, 'w') as f:
		f.write(text + ('' if text.endswith('\n') else '\n') + ''.join(lines))
	return {'buses': len(buses), 'without': without, 'place': place, 'center': None if real_place else used, 'written': named}

def check_tree_step(clean_path, solution, work, timeout, tolerance=SOLUTION_TOLERANCE, guard=None):
	'''
	Solve the clean file as omf's reader writes it back, and compare that with the clean file's own solution.
	A caller such as MicrogridUP never runs the clean file as OpenDSS reads it. It reads the file with dssToTree(), edits the rows and writes
	them with treeToDss(), so a property that omf's reader drops shows only in that file.
	:param clean_path: the clean .dss file
	:type clean_path: str
	:param solution: the solution of the clean file, in the "solve" result form
	:type solution: dict
	:param work: the folder for the temporary files
	:type work: str
	:param timeout: the most seconds the OpenDSS process may take
	:type timeout: float
	:param tolerance: the largest differences in kW, kvar and per unit node voltage that still count as the same
	:type tolerance: dict
	:param guard: None, or the import's folder, as _run_worker() takes it
	:type guard: str
	:return: the result ('same', 'differs' or 'not compared') and a sentence that says why
	:rtype: dict
	'''
	tree_path = os.path.join(work, 'tree_step.dss')
	try:
		treeToDss(dssToTree(clean_path), tree_path)
	except Exception as e:
		return {'result': 'differs', 'text': 'omf\'s reader could not read the clean file. ' + ' '.join(str(e).split())}
	third, _ = _solve(tree_path, work, timeout, guard)
	if 'error' in third:
		return {'result': 'differs', 'text': 'OpenDSS could not read the clean file as omf\'s reader writes it. ' + third['error'].replace(work + os.sep, '')}
	c = compare_solutions(solution, third['solution'], tolerance)
	result = _judge(c, tolerance)
	if result == 'same':
		return {'result': 'same', 'text': 'The clean file solves the same after omf\'s reader.'}
	if result == 'not compared':
		return {'result': 'not compared', 'text': 'The clean file gives no numbers to compare with the file that omf\'s reader writes back.'}
	return {'result': 'differs', 'text': _difference_text(c, 'the clean file', 'the clean file as omf\'s reader writes it back')}

def import_circuit(upload_path, out_path, master_name=None, strict=False, work_dir=None, timeout=600, fill_coordinates=False, center=None):
	'''
	Import an OpenDSS circuit, a .dss file or a zipped folder, into one clean .dss file in omf's strict form.
	OpenDSS reads the upload in a separate process and saves it. A study that the file runs with its own commands is left out of the clean
	file. The original and the clean file are each solved in a process of their own as a plain power flow and compared. A solve that does not
	converge is repeated with higher iteration limits. With fill_coordinates, every bus gets coordinates (add_coordinates()). Last, the clean
	file is solved once more as omf's reader writes it back (check_tree_step()).
	The issues the import finds go into importWarning.txt beside the clean file, one sentence on each line, in the order they were found. The
	file is written only when there is an issue, and an old one is removed when the import starts. An issue of a kind that strict names
	raises DssImportError with its sentences instead, and then no clean file and no importWarning.txt are written.
	:param upload_path: the uploaded .dss or .zip file. It is copied and never changed.
	:type upload_path: str
	:param out_path: where the clean .dss file goes
	:type out_path: str
	:param master_name: the master's file name inside a zip. None means master.dss, else the only .dss file.
	:type master_name: str
	:param strict: True to raise on every kind of issue, or a list of the kinds that raise, from ISSUE_KINDS. False raises on none.
	:type strict: bool or list
	:param work_dir: the folder for the temporary files. None means the system's temporary folder.
	:type work_dir: str
	:param timeout: the most seconds each OpenDSS process may take
	:type timeout: float
	:param fill_coordinates: True to give every bus coordinates with add_coordinates(). False leaves every setbusxy line as it came.
	:type fill_coordinates: bool
	:param center: (latitude, longitude) in degrees, where a circuit without a real place is put when coordinates are filled in. None means
		omf's default center, with a "location" issue. A circuit whose coordinates are a real place never uses it.
	:type center: tuple
	:return: nothing
	:rtype: None
	'''
	raising = _strict_kinds(strict)
	if center is not None and not fill_coordinates:
		raise ValueError('A center is used only to fill in coordinates. Pass fill_coordinates=True with it.')
	log_path = os.path.join(os.path.dirname(os.path.abspath(out_path)), IMPORT_WARNING_FILE)
	if os.path.exists(log_path):
		os.remove(log_path)
	# - Each issue is a kind and a sentence. "error" is False only for a sentence that never raises, the iteration limits that were raised
	#   and gave a solution.
	issues = []
	def note(kind, text, error=True):
		issues.append({'kind': kind, 'text': text, 'error': error})
	def check(kind):
		texts = [i['text'] for i in issues if i['kind'] == kind and i['error']]
		if kind in raising and texts:
			# - A solve that fails on a circuit with an opened load terminal ends with the sentence about it, the likely cause, so that the
			#   user does not just try again
			if kind in ('convergence', 'difference'):
				texts += [i['text'] for i in issues if i['kind'] == 'opened_load']
			raise DssImportError(' '.join(texts))
	work = tempfile.mkdtemp(prefix='dss_import_', dir=work_dir)
	try:
		# - Step 1. Copy or unpack the upload, find the master and check the file names it uses before OpenDSS sees it.
		folder = os.path.join(work, 'upload')
		if upload_path.lower().endswith('.zip'):
			master = find_master(safe_extract(upload_path, folder), master_name)
		elif upload_path.lower().endswith('.dss'):
			if os.path.getsize(upload_path) > UPLOAD_LIMITS['max_bytes']:
				raise DssImportError(f'The file has {os.path.getsize(upload_path) / 1e6:.0f} MB. The limit is {UPLOAD_LIMITS["max_bytes"] / 1e6:.0f} MB.')
			os.makedirs(folder)
			master = os.path.join(folder, os.path.basename(upload_path))
			shutil.copy(upload_path, master)
		else:
			raise DssImportError('The upload must be a .dss file or a .zip file.')
		master_shown = os.path.relpath(master, folder)
		references = find_references(master, folder)
		for r in references:
			if r['outside'] and r['kind'] == 'program':
				note('reference', f'{r["file"]} line {r["line"]} names the program "{r["target"]}" ({r["word"]}).')
			elif r['outside']:
				note('reference', f'{r["file"]} line {r["line"]} names the file "{r["target"]}" outside the upload ({r["word"]}).')
		# - Any word of the text that is a path leaving the upload, whatever command or property it belongs to (find_outside_tokens()). A word
		#   that the check above named already, on the same line, keeps that sentence with its command. A path with a ".." segment counts as
		#   leaving the upload even where it comes back inside, and its sentence says so
		named = {(r['file'], r['line'], r['target']) for r in references if r['outside']}
		for t in find_outside_tokens(master, folder):
			if (t['file'], t['line'], t['token']) in named:
				continue
			# - A word that leaves the upload only through a variable. The sentence names the word as written and what OpenDSS reads
			if 'reads' in t and t['reads'] is None:
				note('reference', f'{t["file"]} line {t["line"]} names "{t["token"]}", a variable whose values the import cannot follow, and it '
					'counts as a path outside the upload.')
			elif 'reads' in t:
				note('reference', f'{t["file"]} line {t["line"]} names "{t["token"]}", which OpenDSS reads through a variable as the path '
					f'"{t["reads"]}" outside the upload.')
			elif t['inside']:
				note('reference', f'{t["file"]} line {t["line"]} names the path "{t["token"]}", and a path with a ".." segment counts as outside '
					'the upload.')
			else:
				note('reference', f'{t["file"]} line {t["line"]} names the file "{t["token"]}" outside the upload.')
		check('reference')
		# - With reference strict, every OpenDSS run below is guarded. A text of OpenDSS that names a file outside the import's folder stops
		#   the import with the sentence of a file outside the upload, and none of OpenDSS's text is passed on (_run_worker())
		guard = work if 'reference' in raising else None
		# - Step 2. Compile, ask and save in one OpenDSS process.
		save_dir = os.path.join(work, 'saved')
		info = _run_worker('import', master, work, timeout, save_dir, guard=guard)
		if 'error' in info:
			# - Name the file references outside the upload first, since OpenDSS may have stopped in one of them
			prefix = ''.join(i['text'] + ' ' for i in issues if i['kind'] == 'reference')
			raise DssImportError(prefix + 'OpenDSS could not read the circuit. ' + _as_uploaded(info['error'], folder, references))
		# - OpenDSS's messages name files by their full path. Name them as the upload does (_as_uploaded()).
		for m in info['messages']:
			note('warning', f'OpenDSS reported "{_as_uploaded(m, folder, references)}".')
		check('warning')
		# - A load with an opened terminal makes OpenDSS's power flow solve to another result, or fail, from one run to the next. OpenDSS's own
		#   state after the compile tells which loads have one, whatever the spelling of the command, and the text tells where the file opens
		#   them. The solve is not changed and no load is disabled. check() puts the sentence at the end of an error of convergence or
		#   difference too.
		opened_loads = sorted({name.split('.', 1)[1].lower() for name, terminal, conductors in info['opened'] if name.lower().startswith('load.')})
		if opened_loads:
			note('opened_load', _opened_load_text(_opened_load_lines(master, folder, opened_loads)))
		check('opened_load')
		# - Step 3. A study of the file's own. The mode that the file's commands leave OpenDSS in tells that one ran, and the lines that set
		#   that kind of mode are found in the text. The circuit is then compiled, asked and saved once more from a copy of the upload
		#   without the study (_without_studies()), so that the clean file holds neither the study nor what it did to the circuit, such as a
		#   line that a relay opened during a dynamics study. The original is still solved as uploaded. Where no line is found, write_back()
		#   still writes no run mode.
		mode = (info['options'].get('mode') or '').lower()
		if mode in RUN_MODES:
			studies = find_studies(master, folder)
			if studies:
				cut_master, spans = _without_studies(folder, master, studies, os.path.join(work, 'nostudy'))
				for name, (first, last) in spans.items():
					runs = ', and '.join(f'line {s["line"]} runs a {_STUDY_NAMES[s["mode"]]} study ({s["text"]})' for s in studies if s['file'] == name)
					note('study', f'{name} {runs}. The clean file is made without lines {first} to {last} of that file, and both files are compared '
						'as a snapshot power flow.')
				check('study')
				save_dir = os.path.join(work, 'saved_nostudy')
				info = _run_worker('import', cut_master, work, timeout, save_dir, guard=guard)
				if 'error' in info:
					raise DssImportError('OpenDSS could not read the circuit without its study. ' + _as_uploaded(info['error'], os.path.join(work, 'nostudy'), references))
			else:
				note('study', f'The commands of {master_shown} leave OpenDSS in {mode} mode, a study that the clean file leaves out, '
					'and both files are compared as a snapshot power flow.')
		check('study')
		# - Step 4. Solve the original in a process of its own, the same way step 6 solves the clean file, with higher limits when needed.
		original, original_first = _solve(master, work, timeout, guard)
		if 'error' in original:
			raise DssImportError('OpenDSS could not read the circuit a second time. ' + _as_uploaded(original['error'], folder, references))
		said = _convergence_text(master_shown, original, original_first)
		if said:
			note('convergence', said[0], said[1])
		check('convergence')
		# - Step 5. Merge the saved files and write back what the save leaves out. Iteration limits that gave the original a solution are
		#   written last, so that the clean file converges the same way.
		extra, written, left_out = write_back(info)
		if original_first is not None and original['solution']['converged']:
			extra += 'set maxiterations=%d\nset maxcontroliter=%d\n' % tuple(original['solution']['limits'])
		clean_path = os.path.join(work, 'clean.dss')
		with open(clean_path, 'w') as f:
			f.write(merge_saved(save_dir) + extra)
		# - The clean file must stand alone. A file name left in it is an issue.
		for r in find_references(clean_path, work):
			note('reference', f'The clean file still names the file "{r["target"]}" ({r["word"]}).')
		check('reference')
		# - Step 6. Solve the clean file in a new process.
		again, again_first = _solve(clean_path, work, timeout, guard)
		# - The save writes a load's properties in its own order, and a load's kW or kvar can depend on that order (xfkva, allocationfactor
		#   and pf) or be lost (kvar with pf=0). Where the clean file gives a load another kW or kvar than the original, write the original's
		#   values at the end of the load's own command and solve again.
		rewritten = _values_that_differ(info['loads'], again.get('loads', {}))
		if rewritten:
			with open(clean_path) as f:
				text, found = set_load_powers(f.read(), {n: info['loads'][n] for n in rewritten})
			# - A load whose command is not found in the text still gets its values, as an edit line
			text += ''.join(f'edit object=load.{n} kw={repr(info["loads"][n][0])} kvar={repr(info["loads"][n][1])}\n' for n in rewritten if n not in found)
			with open(clean_path, 'w') as f:
				f.write(text)
			again, again_first = _solve(clean_path, work, timeout, guard)
			still = _values_that_differ(info['loads'], again.get('loads', {}))
			if still:
				n = still[0]
				note('difference', f'{len(still)} loads of the clean file still have another kW or kvar than in the original, for example load.{n} '
					f'with {again["loads"][n][0]:.3f} kW and {again["loads"][n][1]:.3f} kvar against {info["loads"][n][0]:.3f} kW and {info["loads"][n][1]:.3f} kvar.')
		# - The clean file needed higher limits where the original did not. They are written into it, and the sentence says so.
		if 'error' not in again and again_first is not None and again['solution']['converged'] and not (original_first is not None and original['solution']['converged']):
			with open(clean_path, 'a') as f:
				f.write('set maxiterations=%d\nset maxcontroliter=%d\n' % tuple(again['solution']['limits']))
			note('convergence', _convergence_text('The clean file', again, again_first)[0], False)
		# - Step 7. Compare the two solutions.
		if 'error' in again:
			note('difference', 'OpenDSS could not read the clean file. ' + again['error'].replace(work + os.sep, ''))
		else:
			comparison = compare_solutions(original['solution'], again['solution'])
			result = _judge(comparison)
			if result == 'differs':
				note('difference', _difference_text(comparison, 'the original', 'the clean file'))
			elif result == 'not compared':
				note('difference', 'The clean file could not be compared with the original, since their solutions give no numbers.')
		check('difference')
		if 'error' not in again:
			# - Step 8. Coordinates. Filled in for every bus when the caller asks, else only the buses without coordinates are named.
			buses = again['solution']['buses']
			if fill_coordinates:
				placed = add_coordinates(clean_path, buses, center)
				if placed['place'] == 'default':
					# - The second sentence is for the log only, since a caller that makes this kind an error gets no clean file
					note('location', 'The circuit has no coordinates in a real place, and no center was given.')
					note('location', f'It was placed around omf\'s default center, latitude {placed["center"][0]} and longitude {placed["center"][1]}.', False)
				if placed['written'] and placed['place'] == 'file':
					note('coordinates', f'The import placed {len(placed["written"])} of the {_count_text(len(buses), "bus")} at their line\'s length from the bus '
						f'they hang from, since the file gives them no coordinates. They are {_names_text(placed["written"])}.')
				elif placed['written']:
					note('coordinates', f'The file has no coordinates in a real place, so the import placed all {len(buses)} buses around latitude '
						f'{placed["center"][0]} and longitude {placed["center"][1]}, {len(placed["without"])} of them without coordinates in the file. '
						f'They are {_names_text(placed["written"])}.')
			else:
				with open(clean_path) as f:
					given = _coordinates_in(f.read())
				without = [b for b in buses if given.get(b, (0.0, 0.0)) == (0.0, 0.0)]
				zero = [b for b in without if b in given]
				if without:
					note('coordinates', f'The file gives no coordinates for {len(without)} of the {_count_text(len(buses), "bus")}'
						+ (f', {len(zero)} of them because the file places them at (0, 0)' if zero else '') + f'. They are {_names_text(without)}.')
			check('location')
			check('coordinates')
			# - Step 9. Solve the clean file as omf's reader writes it back.
			tree_step = check_tree_step(clean_path, again['solution'], work, timeout, guard=guard)
			if tree_step['result'] != 'same':
				note('difference', tree_step['text'])
			check('difference')
		shutil.copy(clean_path, out_path)
		if issues:
			with open(log_path, 'w') as f:
				f.write(''.join(i['text'] + '\n' for i in issues))
	finally:
		shutil.rmtree(work, ignore_errors=True)

def _testsImport():
	"""
	Import omf's own IEEE 13 and IEEE 37 files and one small circuit for each kind of issue, and check the clean file and importWarning.txt.
	Each kind is imported once as a sentence in importWarning.txt and once with the kind named in strict, which must raise DssImportError.
	"""
	import omf
	folder = tempfile.mkdtemp(prefix='dss_import_test_')
	# - A small circuit of a source, a line and a load, which each case below changes
	base = ('clear\nnew circuit.test basekv=12.47 bus1=src\n'
		'new line.l1 bus1=src bus2=b1 r1=0.1 x1=0.2 r0=0.3 x0=0.6 c1=0 c0=0 length=1 units=km\n'
		'new line.l2 bus1=b1 bus2=b2 r1=0.1 x1=0.2 r0=0.3 x0=0.6 c1=0 c0=0 length=1 units=km\n'
		'new load.ld bus1=b2 kv=12.47 kw=1000 kvar=300\nset voltagebases=[12.47]\ncalcvoltagebases\n')
	located = 'setbusxy bus=src x=-106.14 y=32.40\nsetbusxy bus=b1 x=-106.13 y=32.40\nsetbusxy bus=b2 x=-106.12 y=32.40\n'
	outside = os.path.join(folder, 'outside.dss')
	with open(outside, 'w') as f:
		f.write('new load.extra bus1=b1 kv=12.47 kw=10\n')
	cases = {
		# - No issue at all
		'none': base + located + 'solve\n',
		# - A file outside the upload, which OpenDSS still reads
		'reference': base + located + f'redirect {outside}\nsolve\n',
		# - A second load of the same name, which OpenDSS reports and reads past
		'warning': base + located + 'new load.ld bus1=b2 kv=12.47 kw=500\nsolve\n',
		# - A fault study, run by the file's own commands
		'study': base + located + 'solve\nsolve mode=faultstudy\n',
		# - Iteration limits too low for a solution, which the import raises
		'convergence': base + located + 'set maxiterations=1\nsolve\n',
		# - A circuit without coordinates, filled in without a center
		'location': base + 'solve\n',
		# - A circuit with one bus left out of its coordinates
		'coordinates': base + located.replace('setbusxy bus=b2 x=-106.12 y=32.40\n', '') + 'solve\n',
		# - A load of constant power far beyond what the lines can carry, which gives no solution even with higher limits
		'nosolution': base.replace('kw=1000 kvar=300', 'kw=300000 kvar=100000 model=1 vminpu=0.0001') + located + 'solve\n'}
	def run(name, **kwargs):
		upload = os.path.join(folder, name + '.dss')
		with open(upload, 'w') as f:
			f.write(cases[name])
		out = os.path.join(folder, name, 'clean.dss')
		os.makedirs(os.path.dirname(out), exist_ok=True)
		import_circuit(upload, out, **kwargs)
		log = os.path.join(os.path.dirname(out), IMPORT_WARNING_FILE)
		with open(log) if os.path.exists(log) else open(os.devnull) as f:
			return out, f.read().splitlines()
	try:
		# - omf's own IEEE 13 and IEEE 37 import, and their clean files solve the same as the originals, since difference raises
		for name in ('ieee13.clean.dss', 'ieee37.clean.dss'):
			out = os.path.join(folder, name.split('.')[0], 'clean.dss')
			os.makedirs(os.path.dirname(out))
			import_circuit(os.path.join(omf.omfDir, 'solvers', 'opendss', name), out, strict=['reference', 'warning', 'difference', 'study', 'convergence'])
			assert len(dssToTree(out)) > 0, f'The clean file of {name} is empty.'
		# - No issue, no importWarning.txt, and the coordinates kept as they came
		out, lines = run('none', strict=True)
		assert lines == [], f'A circuit without issues wrote {lines}.'
		with open(out) as f:
			assert len(_coordinates_in(f.read())) == 3, 'The clean file lost a setbusxy line.'
		# - Each kind gives its sentence, and an error when strict names it
		expected = {'reference': 'outside the upload', 'warning': 'OpenDSS reported', 'study': 'runs a fault study',
			'convergence': 'converges with maxiterations=100', 'location': 'no center was given', 'coordinates': 'They are b2.'}
		for kind, words in expected.items():
			kwargs = {'fill_coordinates': True} if kind == 'location' else {}
			out, lines = run(kind, **kwargs)
			assert any(words in line for line in lines), f'The {kind} case wrote {lines}.'
			if kind == 'convergence':
				with open(out) as f:
					assert 'set maxiterations=100\nset maxcontroliter=100\n' in f.read(), 'The clean file lacks the raised limits.'
				# - Limits that gave a solution are only a sentence, even when strict names convergence
				run(kind, strict=['convergence'])
				continue
			try:
				run(kind, strict=[kind], **kwargs)
				raise AssertionError(f'strict=[{repr(kind)}] did not raise.')
			except DssImportError as e:
				assert words in str(e), f'The {kind} error says {e}.'
		# - A circuit without a solution is a sentence, and an error when strict names convergence
		out, lines = run('nosolution')
		assert any('nor with maxiterations=100' in line for line in lines), f'The case without a solution wrote {lines}.'
		try:
			run('nosolution', strict=['convergence'])
			raise AssertionError('strict=[\'convergence\'] did not raise for a circuit without a solution.')
		except DssImportError as e:
			assert 'does not converge' in str(e)
		# - Filling coordinates names the placed bus, and a center with filling off is refused
		out, lines = run('coordinates', fill_coordinates=True)
		assert any('placed 1 of the 3 buses' in line for line in lines), f'Filling wrote {lines}.'
		try:
			run('coordinates', center=(32.4, -106.1))
			raise AssertionError('A center without fill_coordinates was accepted.')
		except ValueError as e:
			assert not isinstance(e, DssImportError)
		# - A file outside the upload, named by a path relative to the upload, that OpenDSS warns about. The import works in the test's folder,
		#   so the file is two folders above the import's copy of the upload. OpenDSS names the file by its full path, and the sentence names it
		#   as the upload does, with no path of the server
		with open(os.path.join(folder, 'warned.dss'), 'w') as f:
			f.write('new load.ld bus1=b2 kv=12.47 kw=500\n')
		cases['outside_warning'] = base + located + 'redirect ../../warned.dss\nsolve\n'
		out, lines = run('outside_warning', work_dir=folder)
		assert any('[file: "../../warned.dss", line: 1]' in line for line in lines), f'The outside warning case wrote {lines}.'
		assert not any(folder in line for line in lines), f'The outside warning case names a path of the server in {lines}.'
		# - The rule on words. An abbreviated command that OpenDSS reads as redirect names a file outside the upload. It is a sentence of its own,
		#   without a command, and an error when strict names reference
		cases['token'] = base + located + f'redir {outside}\nsolve\n'
		said = f'token.dss line {cases["token"].splitlines().index("redir " + outside) + 1} names the file "{outside}" outside the upload.'
		out, lines = run('token')
		assert said in lines, f'The token case wrote {lines}.'
		try:
			run('token', strict=['reference'])
			raise AssertionError('strict=[\'reference\'] did not raise for an abbreviated redirect.')
		except DssImportError as e:
			assert str(e) == said, f'The token case says {e}.'
		# - The second guard. A file inside a folder is solved with that folder as the guard, and it redirects to a file outside the folder.
		#   The run stops with the sentence of a file outside the upload, and nothing of the outside file is in it
		guarded = os.path.join(folder, 'guarded')
		os.makedirs(guarded)
		secret = os.path.join(folder, 'secret.dss')
		with open(secret, 'w') as f:
			f.write('secretword\n')
		inner_text = base + f'redirect {secret}\n'
		with open(os.path.join(guarded, 'inner.dss'), 'w') as f:
			f.write(inner_text)
		try:
			_solve(os.path.join(guarded, 'inner.dss'), guarded, 60, guard=guarded)
			raise AssertionError('The guard let OpenDSS read a file outside its folder.')
		except DssImportError as e:
			assert str(e) == f'inner.dss line {inner_text.splitlines().index("redirect " + secret) + 1} names the file "{secret}" outside the upload.', \
				f'The guard says {e}.'
		# - A generator's shaft model is a library that OpenDSS loads, so naming one is a reference to a program, refused before OpenDSS reads
		#   the circuit when strict names reference
		cases['program'] = base + located + 'new generator.g1 bus1=b1 kv=12.47 kw=10 shaftmodel=shaft.so\nsolve\n'
		try:
			run('program', strict=['reference'])
			raise AssertionError('A shaft model was not refused.')
		except DssImportError as e:
			assert 'names the program "shaft.so" (shaftmodel)' in str(e), f'The shaft model case says {e}.'
		# - Two loads with an opened terminal, opened in two spellings that OpenDSS accepts, on a line without impedance of its own. OpenDSS's
		#   solve of such a circuit is random, so the import either goes through with the sentence in importWarning.txt, or fails on
		#   convergence or difference with an error that ends with the same sentence. Both outcomes are checked, and both occur from one run
		#   to the next. With the kind named in strict, the import fails at the sentence itself
		cases['opened_load'] = ('clear\nnew circuit.test bus1=src basekv=12.47\nnew line.l1 bus1=src bus2=b1 phases=3\n'
			'new load.ld bus1=b1 phases=3 kv=12.47 kw=100\nnew load.spare bus1=b1 phases=3 kv=12.47 kw=5\nop load.spare 1\n'
			'new load.spare2 bus1=b1 phases=3 kv=12.47 kw=5\nopen object=Load.Spare2 term=1 cond=2\nmakebuslist\n'
			'setbusxy bus=src x=-106.14 y=32.40\nsetbusxy bus=b1 x=-106.13 y=32.40\n')
		rows = cases['opened_load'].splitlines()
		said = (f'The circuit opens a terminal of the loads "spare" (opened_load.dss line {rows.index("op load.spare 1") + 1}) and "spare2" '
			f'(opened_load.dss line {rows.index("open object=Load.Spare2 term=1 cond=2") + 1}). OpenDSS\'s power flow is not reliable for a load with '
			'an opened terminal. The same file can solve to another result, or fail to converge, from one run to the next. Disable these loads in '
			'the file, with enabled=no, in place of opening their terminals.')
		try:
			out, lines = run('opened_load', strict=['convergence', 'difference'])
			assert said in lines, f'The opened load case wrote {lines}.'
		except DssImportError as e:
			assert str(e).endswith(' ' + said), f'The opened load case failed with {e}.'
		try:
			run('opened_load', strict=['opened_load'])
			raise AssertionError('strict=[\'opened_load\'] did not raise.')
		except DssImportError as e:
			assert str(e) == said, f'The opened load error says {e}.'
		# - A clean file that solves differently. The file solves with a loose tolerance, so the original's comparison solve starts from
		#   the solution its own solve left and the clean file's from the start.
		cases['difference'] = base.replace('kw=1000 kvar=300', 'kw=8000 kvar=6000') + located + 'set tolerance=0.2\nsolve\n'
		out, lines = run('difference')
		assert any('solves differently from the original' in line for line in lines), f'The difference case wrote {lines}.'
		try:
			run('difference', strict=['difference'])
			raise AssertionError('strict=[\'difference\'] did not raise.')
		except DssImportError as e:
			assert 'solves differently' in str(e)
	finally:
		shutil.rmtree(folder, ignore_errors=True)

def _testsFull():
	"""
	Internal helper for dss convert tests full processing.
	"""
	_testsImport()
	from omf.solvers.opendss import getVoltages, voltageCompare
	import pandas as pd
	from omf.solvers import distNetViz
	import omf
	rpt_key_lines = [
		'new object=transformer.t86066_a phases=1 windings=2 xhl=2 buses=[pc-59734.1.0,t86066.1.0] conns=[wye,wye] kvs=[7.2,0.12] kvas=[15,15] taps=[1,1] wdg=1 %r=0 rdcohms=0 wdg=2 %r=0 rdcohms=0',
		'new object=transformer.reg570190_c phases=1 windings=2 xhl=1e-6 buses=[rb133.3,reg570190.3] conns=[wye,wye] kvs=[7.2,7.2] kvas=[4723.2,4723.2] taps=[1,1] wdg=1 %r=1e-6 rdcohms=9.329269e-8 wdg=2 %r=1e-6 rdcohms=9.329269e-8 numtaps=1000 maxtap=1.1 mintap=0.9'
	]
	for line_str in rpt_key_lines:
		out_str = fix_repeated_keys(line_str)
	FNAMES =  ['ieee37.clean.dss', 'ieee123_solarRamp.clean.dss', 'iowa240.clean.dss', 'ieeeLVTestCase.clean.dss', 'ieee8500-unbal_no_fuses.clean.dss']
	for fname in FNAMES:
		fpath = omf.omfDir + '/solvers/opendss/' + fname
		print('!!!!!!!!!!!!!! dssConvert.py testing: ',fpath,' !!!!!!!!!!!!!!')
		# Roundtrip conversion test
		errorLimit = 0.01
		startvolts = getVoltages(fpath, keep_output=False)
		dsstreein = dssToTree(fpath)
		glmtree = evilDssTreeToGldTree(dsstreein)
		dsstreeout = evilGldTreeToDssTree(glmtree)
		outpath = fpath[:-4] + '_roundtrip_test.dss'
		treeToDss(dsstreeout, outpath)
		# Visualization test
		distNetViz.viz_mem(glmtree, open_file=False, forceLayout=False)
		# Voltage comparison after roundtrip test
		endvolts = getVoltages(outpath, keep_output=False)
		percSumm, diffSumm = voltageCompare(startvolts, endvolts, saveascsv=False, with_plots=False)
		maxPerrM = [percSumm.loc['RMSPE',c] for c in percSumm.columns if c.lower().startswith(' magnitude')]
		maxPerrM = pd.Series(maxPerrM).max()
		assert abs(maxPerrM) < errorLimit*100, 'The average percent error in voltage magnitude is %s, which exceeeds the threshold of %s%%.'%(maxPerrM,errorLimit*100)
		# Clean up
		os.remove(outpath)

if __name__ == '__main__':
	# - import_circuit() runs OpenDSS in a helper process that starts this file with "--worker <task file>". That branch comes first, so
	#   that the helper runs its one job and never the tests.
	if sys.argv[1:2] == ['--worker']:
		_worker_main(sys.argv[2])
		sys.exit(0)
	_testsFull()
