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
import locale, os, sys, tempfile
import omf  # Importing omf imports every model, and each model reads its page.
from omf.models import __neoMetaModel__, measurementVerification
model_dir = os.path.join(tempfile.mkdtemp(), 'admin', 'encoding-check')
measurementVerification.new(model_dir)
page = __neoMetaModel__.renderTemplate(model_dir)  # Also reads the page and module to hash them.
print('\nENCODING:' + locale.getpreferredencoding(False))
print('RENDERED:' + str('measurementVerification' in page))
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


if __name__ == '__main__':
	unittest.main()
