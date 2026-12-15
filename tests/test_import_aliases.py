"""Old module paths give the current module, with one DeprecationWarning, until they are removed."""
import importlib
import json
import pkgutil
import subprocess
import sys
import unittest
import warnings
from pathlib import Path
from unittest.mock import patch

import omf
from omf import _aliases, models, runAllTests

ALIASES = sorted(_aliases.MOVED.items())
# Compiled under a file name of its own, so each warning can be traced to the line that used the old name.
PROBE = str(Path(__file__).with_name('aliasProbe.py'))


def forget(old):
    '''Undo an earlier use of the old name, so the next use goes through the import system again.'''
    sys.modules.pop(old, None)
    package, _, name = old.rpartition('.')
    vars(sys.modules[package]).pop(name, None)


def run_probe(source):
    '''Run source as a separate file and return what it bound to "module".'''
    namespace = {'__name__': 'aliasProbe'}
    exec(compile(source, PROBE, 'exec'), namespace)
    return namespace['module']


class ImportAliasTests(unittest.TestCase):
    def setUp(self):
        for old, _ in ALIASES:
            forget(old)

    tearDown = setUp

    def use(self, old, use_name):
        '''Return the module that use_name() gives, after checking that it warned once about old.'''
        forget(old)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            module = use_name()
        self.assertEqual([w.category for w in caught], [DeprecationWarning], [str(w.message) for w in caught])
        self.assertEqual(str(caught[0].message), _aliases.message(old))
        return module, caught[0]

    def test_each_old_name_gives_the_current_module_and_warns_once_at_the_caller(self):
        for old, new in ALIASES:
            package, _, name = old.rpartition('.')
            current = importlib.import_module(new)
            spec = current.__spec__
            forms = {
                'import statement': (f'import {old} as module\n', 1),
                'from import': (f'x = 1\nfrom {package} import {name} as module\n', 2),
            }
            for form, (source, line) in forms.items():
                with self.subTest(old=old, form=form):
                    module, warning = self.use(old, lambda: run_probe(source))
                    self.assertIs(module, current)
                    self.assertEqual((warning.filename, warning.lineno), (PROBE, line))
            with self.subTest(old=old, form='attribute'):
                module, warning = self.use(old, lambda: getattr(sys.modules[package], name))
                self.assertIs(module, current)
                self.assertEqual(warning.filename, __file__)
            with self.subTest(old=old, form='importlib'):
                module, warning = self.use(old, lambda: importlib.import_module(old))
                self.assertIs(module, current)
                self.assertEqual(warning.filename, __file__)
                # The module keeps its own name and spec, and later uses of the old name do not warn again.
                self.assertIs(sys.modules[old], current)
                self.assertEqual((current.__name__, current.__spec__), (new, spec))
                with warnings.catch_warnings(record=True) as again:
                    warnings.simplefilter('always')
                    self.assertIs(importlib.import_module(old), current)
                    self.assertIs(getattr(sys.modules[package], name), current)
                self.assertEqual(again, [])

    def test_two_old_names_of_one_module_imported_at_once_keep_its_spec(self):
        # Two threads can each import an old name of storagePeakShave. Both can read its spec before the
        # import system sets either alias's spec on it, and both restore a spec afterwards.
        finder = next(f for f in sys.meta_path if isinstance(f, _aliases._AliasFinder))
        current = importlib.import_module('omf.models.storagePeakShave')
        spec = current.__spec__
        self.addCleanup(setattr, current, '__spec__', spec)
        aliases = [finder.find_spec(f'omf.models.{name}') for name in ('storageArbitrage', 'storageDeferral')]
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', DeprecationWarning)
            modules = [finder.create_module(alias) for alias in aliases]
        for module, alias in zip(modules, aliases):
            module.__spec__ = alias  # The import system does this after create_module().
        for module in modules:
            finder.exec_module(module)
        self.assertIs(current.__spec__, spec)

    def test_aliases_share_attributes_and_patches(self):
        forget('omf.feeder')
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', DeprecationWarning)
            old = importlib.import_module('omf.feeder')
        from omf.solvers.gridlabd import feeder
        with patch.object(old, 'treeToNxGraph', return_value='patched'):
            self.assertEqual(feeder.treeToNxGraph({}), 'patched')
        self.assertNotEqual(feeder.treeToNxGraph({}), 'patched')

    def test_warnings_can_be_errors(self):
        forget('omf.weather')
        with warnings.catch_warnings():
            warnings.simplefilter('error', DeprecationWarning)
            with self.assertRaisesRegex(DeprecationWarning, 'omf.solvers.weather'):
                importlib.import_module('omf.weather')
        self.assertNotIn('omf.weather', sys.modules)

    def test_only_listed_names_are_aliases(self):
        for package, name in ((omf, 'missing'), (omf, 'MOVED'), (models, 'voltageDrop2'), (models, 'feeder')):
            with self.subTest(name=name), self.assertRaises(AttributeError):
                getattr(package, name)
        with self.assertRaises(ModuleNotFoundError):
            importlib.import_module('omf.models.weather')

    def test_running_an_old_name_points_to_the_new_one(self):
        result = subprocess.run([sys.executable, '-m', 'omf.weather'], capture_output=True, text=True,
                                cwd=Path(omf.__file__).parents[1])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('python -m omf.solvers.weather', result.stderr)
        self.assertNotIn('Traceback', result.stderr)

    def test_discovery_and_model_list_leave_aliases_out(self):
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', DeprecationWarning)
            for old, _ in ALIASES:
                importlib.import_module(old)
        found = {name for _, name, _ in pkgutil.walk_packages(omf.__path__, 'omf.')}
        self.assertIn('omf.solvers.gridlabd.feeder', found)
        self.assertFalse(found.intersection(_aliases.MOVED))
        testable, untested, failures = runAllTests.get_all_testable_modules()
        self.assertFalse(set(testable + untested).intersection(_aliases.MOVED))
        self.assertFalse([failure for failure in failures if failure.split()[0] in _aliases.MOVED])
        model_aliases = {old.rpartition('.')[2] for old in _aliases.MOVED if old.startswith('omf.models.')}
        self.assertFalse(model_aliases.intersection(models.MODELS))
        for name, module in models.MODELS.items():
            self.assertEqual(module.modelName, name)

    def test_import_omf_emits_no_warning(self):
        probe = ('import json, sys, warnings\n'
                 'with warnings.catch_warnings(record=True) as caught:\n'
                 '    warnings.simplefilter("always")\n'
                 '    import omf\n'
                 'print(json.dumps({"warnings": [f"{w.filename}:{w.lineno}: {w.message}" for w in caught],\n'
                 '                  "aliases": sorted(set(sys.modules) & set(omf._aliases.MOVED))}))\n')
        result = subprocess.run([sys.executable, '-c', probe], capture_output=True, text=True, check=True,
                                cwd=Path(omf.__file__).parents[1])
        report = json.loads(result.stdout.splitlines()[-1])
        self.assertEqual(report, {'warnings': [], 'aliases': []})


if __name__ == '__main__':
    unittest.main()
