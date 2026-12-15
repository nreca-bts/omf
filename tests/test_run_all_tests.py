import contextlib
import importlib.machinery
import io
import os
import subprocess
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


class SelectedModulesTests(unittest.TestCase):
    '''CI leaves REopt out of one full run and runs a named list of models on Windows.'''

    def run_suite(self, discovered, **options):
        ran = []
        output = io.StringIO()
        with patch.object(runAllTests, 'get_all_testable_modules', return_value=(discovered, [], [])), \
                patch.object(runAllTests, 'IGNORE_FILES', []), \
                patch.object(runAllTests, 'run_tests_on_module', side_effect=ran.append), \
                contextlib.redirect_stdout(output):
            runAllTests.run_all_tests(**options)
        return ran, output.getvalue()

    def test_excluded_modules_are_left_out_and_reported(self):
        ran, output = self.run_suite(['omf.a', 'omf.b', 'omf.c'], excluded_modules=['omf.b'])
        self.assertEqual(ran, ['omf.a', 'omf.c'])
        self.assertIn("Excluded with --exclude: ['omf.b']", output)
        self.assertIn('Number of untested modules: 1', output)

    def test_excluding_an_undiscovered_module_is_an_error(self):
        # A misspelled name must not quietly run the whole suite, REopt included.
        with self.assertRaisesRegex(ValueError, 'omf.missing'):
            self.run_suite(['omf.a'], excluded_modules=['omf.missing'])

    def test_named_modules_all_run_and_any_failure_fails_the_run(self):
        ran = []
        def run(mod):
            ran.append(mod)
            if mod == 'omf.first':
                raise AssertionError('first failed')
        output = io.StringIO()
        with patch.object(runAllTests, 'run_tests_on_module', side_effect=run), \
                contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()), \
                self.assertRaises(SystemExit) as stop:
            runAllTests.run_named_tests(['omf.first', 'omf.second', 'omf.first'])
        self.assertEqual(stop.exception.code, 1)
        self.assertEqual(ran, ['omf.first', 'omf.second'])
        self.assertIn('Number of tests failed: 1 of 2', output.getvalue())

    def test_command_line_runs_each_named_module(self):
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, (
            os.path.dirname(os.path.dirname(os.path.abspath(omf.__file__))), os.environ.get('PYTHONPATH')))))
        with tempfile.TemporaryDirectory() as work_dir:
            result = subprocess.run([sys.executable, '-m', 'omf.runAllTests', 'omf.runalltests_missing', 'omf.models.modelSkeleton'],
                cwd=work_dir, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn('omf.models.modelSkeleton took', result.stdout)
        self.assertIn("['omf.runalltests_missing']", result.stdout)
        refused = subprocess.run([sys.executable, '-m', 'omf.runAllTests', 'omf.models.modelSkeleton', '--exclude', 'omf.models.modelSkeleton'],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.assertEqual(refused.returncode, 2, refused.stdout)


if __name__ == '__main__':
    unittest.main()
