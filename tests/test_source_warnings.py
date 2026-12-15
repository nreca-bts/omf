"""OMF sources compile without warnings. Python 3.12 made invalid escapes such as "\\d" a SyntaxWarning, and a later release makes them errors."""
import unittest
import warnings
from pathlib import Path

import omf
from omf.solvers import gridlabd


class SourceWarningTests(unittest.TestCase):
    def test_package_sources_compile_without_warnings(self):
        # omf/scratch holds prototypes, one of which does not compile at all.
        root = Path(omf.omfDir)
        sources = [path for path in root.rglob('*.py') if 'scratch' not in path.relative_to(root).parts]
        self.assertGreater(len(sources), 100)
        for path in sources:
            with self.subTest(path=str(path.relative_to(root))), warnings.catch_warnings():
                # Python 3.11 reports invalid escapes as DeprecationWarning and 3.12 as SyntaxWarning.
                warnings.simplefilter('error', SyntaxWarning)
                warnings.simplefilter('error', DeprecationWarning)
                compile(path.read_bytes(), str(path), 'exec')

    def test_gridlabd_number_cleaning_keeps_its_patterns(self):
        for text, number in (('+954.877', 954.877), ('+2.18351e+006', 2183510.0), ('-32.4', -32.4),
                             ('1', 1.0), ('+7200+0d', 7200.0), ('+175020+003133', 0.0)):
            with self.subTest(text=text):
                self.assertEqual(gridlabd._strClean(text), number)
        self.assertEqual(gridlabd._strClean('node_12'), 'node_12')


if __name__ == '__main__':
    unittest.main()
