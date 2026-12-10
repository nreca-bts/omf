import importlib.machinery
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import omf
from omf import runAllTests


class FindTestableModulesTests(unittest.TestCase):
    '''Installing REopt, or restoring CI's REopt cache, puts REopt's Julia system image, reopt_jl.so, in the package.'''

    def test_binaries_are_skipped_and_broken_entries_still_reported(self):
        suffix = importlib.machinery.EXTENSION_SUFFIXES[-1] # .so, or .pyd on Windows
        with tempfile.TemporaryDirectory() as package_dir:
            with open(os.path.join(package_dir, 'reopt_jl' + suffix), 'wb') as f:
                f.write(b'not a Python extension module')
            # Named like a module but not a file, as a dangling symlink would be, so it cannot be imported.
            os.mkdir(os.path.join(package_dir, 'stale' + suffix))
            with open(os.path.join(package_dir, 'runalltests_probe.py'), 'w') as f:
                f.write('def _tests():\n    pass\n')
            try:
                with patch.object(omf, '__path__', [package_dir]):
                    found = runAllTests.get_all_testable_modules()
            finally:
                sys.modules.pop('omf.runalltests_probe', None)
                vars(omf).pop('runalltests_probe', None)
        self.assertEqual(found, (['omf.runalltests_probe'], [], ["omf.stale (No module named 'omf.stale')"]))


if __name__ == '__main__':
    unittest.main()
