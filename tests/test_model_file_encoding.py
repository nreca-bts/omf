'''Model pages are UTF-8, and OMF must load and render them whatever the system's locale encoding is.'''
import os
import subprocess
import sys
import unittest
from pathlib import Path

import omf

MODELS_DIR = Path(omf.__file__).resolve().parent / 'models'

# Python's open() uses the locale's encoding unless it is given one. With the C locale, and UTF-8 mode and locale
# coercion turned off, that encoding is ASCII on Linux. Windows uses its ANSI code page, often cp1252. Either way a
# UTF-8 model page read without an explicit encoding fails or comes out garbled, and `import omf` reads every page.
NON_UTF8_LOCALE = dict(os.environ, LC_ALL='C', LANG='C', PYTHONUTF8='0', PYTHONCOERCECLOCALE='0')

SCRIPT = r'''
import locale, os, shutil, sys, tempfile, webbrowser
opened = []
webbrowser.open = lambda url, *args, **kwargs: opened.append(url[len('file://'):]) or True  # No browser in tests.
import omf  # Importing omf imports every model, and each model reads its page.
from omf.models import __neoMetaModel__, measurementVerification
work_dir = tempfile.mkdtemp()
model_dir = os.path.join(work_dir, 'admin', 'encoding-check')
measurementVerification.new(model_dir)
page = __neoMetaModel__.renderTemplate(model_dir, absolutePaths=True)  # Also reads the page and module to hash them.
assert any(ord(c) > 127 for c in page), 'the rendered page should contain non-ASCII text'
__neoMetaModel__.renderAndShow(model_dir)  # Writes the page to a temporary file.
with open(opened[0], encoding='utf-8') as f:
	shown = f.read()
os.remove(opened[0])
__neoMetaModel__.renderTemplateToFile(model_dir)  # Writes the page, with assets inlined, to the model folder.
with open(os.path.join(model_dir, 'inlineTemplate.html'), encoding='utf-8') as f:
	inlined = f.read()
shutil.rmtree(work_dir)
print('\nENCODING:' + locale.getpreferredencoding(False))
print('RENDERED:' + str(shown == page and 'measurementVerification' in inlined))
'''


MAP_SCRIPT = r'''
import os, shutil, sys, tempfile
import omf
from omf.solvers import geo
out_dir = tempfile.mkdtemp()
geo.map_omd(os.path.join(omf.omfDir, 'static', 'publicFeeders', '13 Node Ref Feeder Flat.omd'), out_dir)
with open(os.path.join(out_dir, 'geoJson_offline.html'), 'rb') as f:
	page = f.read().decode('utf-8')  # The page declares <meta charset="utf-8">.
shutil.rmtree(out_dir)
print('\nMAPPED:' + str('\u21b6' in page))  # The undo button's arrow, from geoJsonMap/v3/undoControl.js.
'''


class ModelFileEncodingTests(unittest.TestCase):
	def test_every_model_page_is_utf8(self):
		pages = sorted(MODELS_DIR.glob('*.html'))
		self.assertTrue(pages)
		for page in pages:
			with self.subTest(page=page.name):
				page.read_bytes().decode('utf-8')

	def test_model_pages_load_and_render_without_a_utf8_locale(self):
		result = subprocess.run([sys.executable, '-c', SCRIPT], env=NON_UTF8_LOCALE, capture_output=True,
			encoding='utf-8', errors='replace', timeout=600)
		self.assertEqual(result.returncode, 0, result.stderr[-3000:])
		self.assertIn('RENDERED:True', result.stdout)

	def test_feeder_map_pages_are_utf8_without_a_utf8_locale(self):
		result = subprocess.run([sys.executable, '-c', MAP_SCRIPT], env=NON_UTF8_LOCALE, capture_output=True,
			encoding='utf-8', errors='replace', timeout=600)
		self.assertEqual(result.returncode, 0, result.stderr[-3000:])
		self.assertIn('MAPPED:True', result.stdout)


if __name__ == '__main__':
	unittest.main()
