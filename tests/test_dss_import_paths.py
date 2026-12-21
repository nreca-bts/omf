"""dssConvert.import_circuit() refuses an upload that makes OpenDSS read or write a file outside the upload, however the path is spelled,
through OpenDSS's variables, quotes, brackets, line ends or files of any extension. Similar harmless uploads still import. Also the import's
time limit and deep chains of redirects, the writer of feeders (dssLines()), and geo's placement of a feeder without a node."""
import io
import os
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from omf.solvers import geo
from omf.solvers.opendss import dssConvert


# The kinds that MicrogridUP's upload passes as strict, and the kind that omf's own upload passes
MICROGRIDUP_STRICT = ['reference', 'warning', 'difference', 'convergence', 'location']

# A small circuit that each upload starts with
HEAD = ('clear\nnew circuit.probe basekv=12.47 bus1=src pu=1.0\nnew line.l1 bus1=src bus2=b2 length=0.1 units=km\n'
	'new load.ld1 bus1=b2 kw=10 kvar=2 kv=12.47\nset voltagebases=[12.47]\ncalcvoltagebases\n')

# The import unpacks an upload into <work_dir>/dss_import_<random>/upload, so three folders up from the upload is the test's own folder,
# where secret.dss and secret.csv are
UP = 'cd @p.\ncd @p.\ncd @p.\n'


def hostile(folder):
	"""Uploads that reach secret.dss or secret.csv in the given folder, or write into it. Each is a dict of files, master.dss first."""
	secret = os.path.join(folder, 'secret.dss')
	return {
		'var_cd': {'master.dss': HEAD + 'var @p=.\n' + UP + 'redirect secret.dss\n'},
		'var_upper_case': {'master.dss': HEAD + 'VAR @P=.\n' + UP.upper() + 'REDIRECT secret.dss\n'},
		'var_redirect_target': {'master.dss': HEAD + 'var @p=.\ncd @p.\ncd @p.\nredirect @p./secret.dss\n'},
		'var_double_quotes': {'master.dss': HEAD + 'var @p=.\ncd "@p."\ncd "@p."\nredirect "@p./secret.dss"\n'},
		'var_single_quotes': {'master.dss': HEAD + 'var @p=.\n' + "cd '@p.'\n" * 3 + 'redirect secret.dss\n'},
		'var_parentheses': {'master.dss': HEAD + 'var @p=.\n' + 'cd (@p.)\n' * 3 + 'redirect secret.dss\n'},
		'var_brackets': {'master.dss': HEAD + 'var @p=.\n' + 'cd [@p.]\n' * 3 + 'redirect secret.dss\n'},
		'var_braces': {'master.dss': HEAD + 'var @p=.\n' + 'cd {@p.}\n' * 3 + 'redirect secret.dss\n'},
		'var_nested': {'master.dss': HEAD + 'var @a=.\nvar @b=@a.\n' + 'cd @b\n' * 3 + 'redirect secret.dss\n'},
		'var_root': {'master.dss': HEAD + 'var @r=/\ncd @r\nredirect ' + secret.lstrip('/') + '\n'},
		'var_absolute_word': {'master.dss': HEAD + 'var @r=/\nredirect @r.' + secret + '\n'},
		'var_datapath': {'master.dss': HEAD + 'var @p=.\n' + 'set datapath=@p.\n' * 3 + 'redirect secret.dss\n'},
		'var_datapath_abbreviated': {'master.dss': HEAD + 'var @p=.\n' + 'set datap=@p.\n' * 3 + 'redirect secret.dss\n'},
		'var_compile': {'master.dss': HEAD + 'var @p=.\ncd @p.\ncd @p.\ncompile @p./secret.dss\n'},
		'var_export_writes': {'master.dss': HEAD + 'var @p=.\ncd @p.\ncd @p.\nsolve\nexport voltages @p./written.csv\n'},
		'var_loadshape_file': {'master.dss': HEAD + 'var @p=.\ncd @p.\ncd @p.\nnew loadshape.ls npts=3 interval=1 mult=(file=@p./secret.csv)\n'},
		'var_command_word': {'master.dss': HEAD + 'var @c=cd\nvar @p=.\n' + '@c @p.\n' * 3 + 'redirect secret.dss\n'},
		'var_quoted_var_command': {'master.dss': HEAD + '"var" @p=.\n' + UP + 'redirect secret.dss\n'},
		'var_two_on_a_line': {'master.dss': HEAD + 'var @x=1 @p=.\n' + UP + 'redirect secret.dss\n'},
		'var_comma': {'master.dss': HEAD + 'var @x=1, @p=.\n' + UP + 'redirect secret.dss\n'},
		'var_spaces_around_equals': {'master.dss': HEAD + 'var @p = .\n' + UP + 'redirect secret.dss\n'},
		'var_braced_value': {'master.dss': HEAD + 'var @p={.}\n' + UP + 'redirect secret.dss\n'},
		'var_tabs': {'master.dss': HEAD + 'var\t@p=.\n' + UP.replace(' ', '\t') + 'redirect secret.dss\n'},
		'var_redefined': {'master.dss': HEAD + 'var @p=x\nvar @p=.\n' + UP + 'redirect secret.dss\n'},
		'var_through_itself': {'master.dss': HEAD + 'var @a=.\nvar @a=@a.\n' + 'cd @a\n' * 3 + 'redirect secret.dss\n'},
		'var_continued_line': {'master.dss': HEAD + 'var @p=.\ncd @p.\ncd @p.\nnew loadshape.ls npts=3 interval=1\n~ mult=(file=@p./secret.csv)\n'},
		'var_in_other_file': {'master.dss': HEAD + 'redirect vars.dss\n' + UP + 'redirect secret.dss\n', 'vars.dss': 'var @p=.\n'},
		'var_in_file_of_other_extension': {'master.dss': HEAD + 'redir (vars.inc)\n' + UP + 'redirect secret.dss\n', 'vars.inc': 'var @p=.\n'},
		'var_in_subfolder_file': {'master.dss': HEAD + 'redirect sub/vars.dss\n' + UP + 'redirect secret.dss\n', 'sub/vars.dss': 'var @p=.\n'},
		'var_names_file': {'master.dss': HEAD + 'var @e=evil\nredirect @e.inc\n', 'evil.inc': 'redirect ../../../secret.dss\n'},
		'abbreviated_redirect_in_parentheses': {'master.dss': HEAD + 'redir (evil.inc)\n', 'evil.inc': 'redirect ../../../secret.dss\n'},
		'redirect_with_property_name': {'master.dss': HEAD + 'redirect file=evil.inc\n', 'evil.inc': 'redirect ../../../secret.dss\n'},
		'name_with_parentheses': {'master.dss': HEAD + 'redirect evil(1).inc\n', 'evil(1).inc': 'redirect ../../../secret.dss\n'},
		'carriage_return_after_comment': {'master.dss': HEAD + '! note\rredirect ../../../secret.dss\n'},
		'indented_block_comment': {'master.dss': HEAD + 'new load.ld1 bus1=b2 kw=5 kv=12.47\n /*\nredirect ../../../secret.dss\n*/\n'},
		'tilde': {'master.dss': HEAD + 'redirect ~/' + os.path.relpath(secret, os.path.expanduser('~')) + '\n'},
		# - A comment mark inside a quoted string or a group is part of the path for OpenDSS. "d" is a folder of the upload
		'slashes_in_double_quotes': {'master.dss': HEAD + 'redirect "d//../../../../secret.dss"\n', 'd/keep.txt': ''},
		'bang_in_single_quotes': {'master.dss': HEAD + "redirect 'd!/../../../../secret.dss'\n", 'd!/keep.txt': ''},
		'slashes_in_parentheses': {'master.dss': HEAD + 'redirect (d//../../../../secret.dss)\n', 'd/keep.txt': ''},
		'slashes_in_brackets': {'master.dss': HEAD + 'redirect [d//../../../../secret.dss]\n', 'd/keep.txt': ''},
		'bang_in_braces': {'master.dss': HEAD + 'redirect {d!/../../../../secret.dss}\n', 'd!/keep.txt': ''},
		'slashes_in_quoted_datapath': {'master.dss': HEAD + 'set datapath="d//../../../.."\nredirect secret.dss\n', 'd/keep.txt': ''},
		'slashes_in_unclosed_quote': {'master.dss': HEAD + 'redirect "d//../../../../secret.dss\n', 'd/keep.txt': ''},
		'slashes_in_quoted_file_property': {'master.dss': HEAD + 'redirect file="d//../../../../secret.dss"\n', 'd/keep.txt': ''},
	}


# Uploads that look like the ones above and stay inside the upload. Each must import.
HARMLESS = {
	'var_numbers': {'master.dss': HEAD + 'var @kw=25 @kv=12.47\nnew load.ld2 bus1=b2 kw=@kw kv=@kv\nsolve\n'},
	'var_number_with_dot': {'master.dss': HEAD + 'var @len=0.25\nnew line.l2 bus1=b2 bus2=b3 length=@len units=km\nsolve\n'},
	'var_in_brackets': {'master.dss': HEAD.replace('set voltagebases=[12.47]', 'var @v=12.47\nset voltagebases=[@v]') + 'solve\n'},
	'var_name_value': {'master.dss': HEAD + 'var @bus=b2\nnew load.ld2 bus1=@bus kw=5 kv=12.47\nsolve\n'},
	'var_inside_file': {'master.dss': HEAD + 'var @f=sub/more.dss\nredirect @f\nsolve\n',
		'sub/more.dss': 'new load.ld2 bus1=b2 kw=5 kv=12.47\n'},
	'redirect_subfolder': {'master.dss': HEAD + 'redirect sub/more.dss\nsolve\n', 'sub/more.dss': 'new load.ld2 bus1=b2 kw=5 kv=12.47\n'},
	'cd_inside': {'master.dss': HEAD + 'cd sub\nredirect more.dss\nsolve\n', 'sub/more.dss': 'new load.ld2 bus1=b2 kw=5 kv=12.47\n'},
	'loadshape_csv_inside': {'master.dss': HEAD + 'new loadshape.ls npts=3 interval=1 mult=(file=shape.csv)\nnew load.ld2 bus1=b2 kw=5 kv=12.47 '
		'yearly=ls\nsolve\n', 'shape.csv': '0.5\n1.0\n0.75\n'},
	'other_extension_inside': {'master.dss': HEAD + 'redir (more.inc)\nsolve\n', 'more.inc': 'new load.ld2 bus1=b2 kw=5 kv=12.47\n'},
	'windows_line_ends': {'master.dss': (HEAD + '! a comment\nsolve\n').replace('\n', '\r\n')},
	'block_comment': {'master.dss': HEAD + '/* a block\nredirect ../../../secret.dss\n*/\nsolve\n'},
	# - A path in a comment is not read, also after a quoted string or a group on the same line
	'comment_with_outside_path': {'master.dss': HEAD + 'new load.ld2 bus1=b2 kw=5 kv=12.47 ! from ../../old/loads.dss\n// see C:\\data\\x.csv\n'
		'set voltagebases=[12.47] ! was /home/me/bases.dss\nnew load.ld3 bus1="b2" kw=5 kv=12.47 // "../x.dss"\nsolve\n'},
	'double_slash_in_quotes_inside': {'master.dss': HEAD + 'redirect "sub//more.dss"\nsolve\n',
		'sub/more.dss': 'new load.ld2 bus1=b2 kw=5 kv=12.47\n'},
}


def write_upload(folder, name, files):
	"""Write an upload, a .dss file when it has one file, else a .zip, and return its path."""
	if len(files) == 1:
		path = os.path.join(folder, name + '.dss')
		with open(path, 'w', newline='') as f:
			f.write(files['master.dss'])
		return path
	path = os.path.join(folder, name + '.zip')
	with zipfile.ZipFile(path, 'w') as z:
		for member, text in files.items():
			z.writestr(member, text)
	return path


class HostileUploadTests(unittest.TestCase):
	def setUp(self):
		self.folder = tempfile.mkdtemp(prefix='dss_paths_')
		with open(os.path.join(self.folder, 'secret.dss'), 'w') as f:
			f.write('new loadshape.leakedsecret npts=3 interval=1 mult=(11 22 33)\n')
		with open(os.path.join(self.folder, 'secret.csv'), 'w') as f:
			f.write('11\n22\n33\n')
		self.work = os.path.join(self.folder, 'work')
		os.makedirs(self.work)

	def tearDown(self):
		import shutil
		shutil.rmtree(self.folder, ignore_errors=True)

	def test_hostile_uploads_are_refused_before_opendss_reads_them(self):
		cases = hostile(self.folder)
		self.assertGreaterEqual(len(cases), 25)
		for name, files in cases.items():
			upload = write_upload(self.folder, name, files)
			for strict in (['reference'], MICROGRIDUP_STRICT):
				with self.subTest(case=name, strict=strict), patch.object(dssConvert, '_run_worker') as worker:
					with self.assertRaises(dssConvert.DssImportError) as caught:
						dssConvert.import_circuit(upload, os.path.join(self.folder, 'clean.dss'), strict=strict, work_dir=self.work)
					self.assertRegex(str(caught.exception), 'outside the upload')
					worker.assert_not_called()

	def test_hostile_uploads_are_named_without_strict(self):
		# Without strict, each upload gets the sentence of a file outside the upload, as a literal path does
		for name, files in hostile(self.folder).items():
			upload = write_upload(self.folder, name, files)
			folder = os.path.join(self.folder, 'unpacked_' + name)
			master = os.path.join(folder, 'master.dss')
			if upload.endswith('.zip'):
				dssConvert.safe_extract(upload, folder)
			else:
				os.makedirs(folder)
				with open(upload) as src, open(master, 'w') as dst:
					dst.write(src.read())
			with self.subTest(case=name):
				self.assertTrue(dssConvert.find_outside_tokens(master, folder))
		upload = write_upload(self.folder, 'var_cd', hostile(self.folder)['var_cd'])
		out = os.path.join(self.folder, 'out', 'clean.dss')
		os.makedirs(os.path.dirname(out))
		try:
			dssConvert.import_circuit(upload, out, work_dir=self.work)
			with open(os.path.join(self.folder, 'out', dssConvert.IMPORT_WARNING_FILE)) as f:
				said = f.read()
		except dssConvert.DssImportError as e:
			said = str(e)
		self.assertIn('names "@p.", which OpenDSS reads through a variable as the path ".." outside the upload.', said)

	def test_harmless_uploads_still_import(self):
		for name, files in HARMLESS.items():
			upload = write_upload(self.folder, name, files)
			out = os.path.join(self.folder, name, 'clean.dss')
			os.makedirs(os.path.dirname(out))
			with self.subTest(case=name):
				dssConvert.import_circuit(upload, out, strict=['reference', 'warning', 'difference', 'convergence'], work_dir=self.work)
				with open(out) as f:
					self.assertNotIn('leakedsecret', f.read().lower())


class ImportLimitTests(unittest.TestCase):
	def test_a_solve_past_the_time_limit_is_an_import_error(self):
		with tempfile.TemporaryDirectory() as folder:
			upload = os.path.join(folder, 'long_solve.dss')
			with open(upload, 'w') as f:
				f.write(HEAD + 'set mode=duty number=100000000 stepsize=1s\nsolve\n')
			with self.assertRaises(dssConvert.DssImportError) as caught:
				dssConvert.import_circuit(upload, os.path.join(folder, 'clean.dss'), strict=['reference'], work_dir=folder, timeout=5)
			self.assertIn('within 5 seconds', str(caught.exception))

	def test_a_deep_chain_of_redirects_is_an_import_error(self):
		with tempfile.TemporaryDirectory() as folder:
			upload = os.path.join(folder, 'deep.zip')
			with zipfile.ZipFile(upload, 'w') as z:
				z.writestr('master.dss', 'clear\nnew circuit.probe basekv=12.47 bus1=src pu=1.0\nredirect f0.dss\n')
				for i in range(1100):
					z.writestr(f'f{i}.dss', f'new loadshape.s{i} npts=1 interval=1 mult=(1)\nredirect f{i + 1}.dss\n' if i < 1099 else '')
			with self.assertRaises(dssConvert.DssImportError) as caught:
				dssConvert.import_circuit(upload, os.path.join(folder, 'clean.dss'), strict=['reference'], work_dir=folder, timeout=60)
			self.assertIn('in a chain deeper than the import can follow', str(caught.exception))


class FeederWriterTests(unittest.TestCase):
	def rows(self, *extra):
		text = ('clear\nnew object=circuit.probe basekv=12.47 bus1=src pu=1.0\nnew object=line.l1 bus1=src bus2=b2 length=0.1 units=km\n'
			'new object=load.ld1 bus1=b2 kw=10 kvar=2 kv=12.47\nset voltagebases=[12.47]\ncalcvoltagebases\nsetbusxy bus=b2 x=1 y=2\n')
		tree = dssConvert.evilDssTreeToGldTree(dssConvert.dssToTree(text, is_path=False))
		for row in extra:
			tree[str(max(int(k) for k in tree) + 1)] = row
		return dssConvert.evilGldTreeToDssTree(tree)

	def test_a_value_with_a_line_break_is_refused(self):
		# - The last seven end a line for dssToTree(), which splits a text with str.splitlines()
		for brk in ('\n', '\r', '\r\n', '\v', '\f', '\x1c', '\x1e', '\x85', '\u2028', '\u2029'):
			with self.subTest(brk=repr(brk)):
				tree = self.rows()
				[row for row in tree if row.get('!CMD') == 'setbusxy'][0]['x'] = '1' + brk + 'export voltages /tmp/x.csv'
				with self.assertRaisesRegex(ValueError, 'The x of setbusxy b2 holds a line break'):
					''.join(dssConvert.dssLines(tree))

	def test_a_command_row_that_leaves_the_folder_is_refused(self):
		for row in ({'object': '!CMD', 'name': 'redirect', '!TEST': '/etc/secret.dss'},
				{'object': '!CMD', 'name': 'redirect', '!TEST': '../secret.dss'},
				{'object': '!CMD', 'name': 'export', '!TEST': 'voltages ../../written.csv'},
				{'object': '!CMD', 'name': 'cd', '!TEST': '..'}):
			with self.subTest(row=row), self.assertRaisesRegex(ValueError, 'leaves the folder that the circuit is written to'):
				''.join(dssConvert.dssLines(self.rows(row)))
		tree = self.rows() + [{'!CMD': 'var', '@p': '.'}, {'!CMD': 'cd', '!TEST': '@p.'}]
		with self.assertRaisesRegex(ValueError, 'names the path "..", as OpenDSS reads "@p."'):
			''.join(dssConvert.dssLines(tree))

	def test_ordinary_command_rows_are_written(self):
		lines = ''.join(dssConvert.dssLines(self.rows({'object': '!CMD', 'name': 'solve'}, {'object': '!CMD', 'name': 'set', 'maxiterations': '100'},
			{'object': '!CMD', 'name': 'redirect', '!TEST': 'sub/more.dss'}))).splitlines()
		self.assertIn('solve', lines)
		self.assertIn('set maxiterations=100', lines)
		self.assertIn('redirect sub/more.dss', lines)


class GeoEmptyFeederTests(unittest.TestCase):
	def test_a_feeder_without_a_node_is_placed_without_an_error(self):
		for tree in ({}, {'1': {'object': 'linecode', 'name': 'lc1', 'nphases': '3'}}):
			with self.subTest(tree=tree):
				omd = {'syntax': 'DSS', 'tree': dict(tree)}
				geo.insert_missing_nodes(omd)
				geo.insert_wgs84_coordinates(omd)
				self.assertEqual(omd['tree'], tree)


if __name__ == '__main__':
	unittest.main()
