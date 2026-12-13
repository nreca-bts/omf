"""Check solver imports, discovery and installed package resources."""
import ast
import importlib
import tempfile
import unittest
from pathlib import Path

import omf
from omf.solvers import transmission, weather


GRIDLABD = ('feeder', 'milToGridlab', 'cymeToGridlab', 'loadModeling',
            'loadModelingAmi', 'loadModelingScada', 'cosim', 'cyberAttack')
SOLVERS = ('comms', 'forecast', 'transmission', 'weather')


class SolverPackageTests(unittest.TestCase):
    def test_solvers_have_only_canonical_imports(self):
        for name in GRIDLABD + SOLVERS:
            with self.subTest(name=name):
                package = 'omf.solvers.gridlabd' if name in GRIDLABD else 'omf.solvers'
                canonical = f'{package}.{name}'
                self.assertEqual(importlib.import_module(canonical).__name__, canonical)
                self.assertFalse(hasattr(omf, name))
                with self.assertRaises(ModuleNotFoundError) as exc:
                    importlib.import_module(f'omf.{name}')
                self.assertEqual(exc.exception.name, f'omf.{name}')
        self.assertIsNot(omf.models.transmission, transmission)

    def test_active_callers_use_solver_packages(self):
        root = Path(omf.__file__).parent
        moved = set(GRIDLABD + SOLVERS)
        legacy = {'omf.' + name for name in moved}
        sources = [*root.glob('*.py'), *(root / 'models').glob('*.py'), *(root / 'solvers').glob('*/*.py')]
        for path in sources:
            for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
                if isinstance(node, ast.ImportFrom):
                    self.assertNotIn(node.module, legacy, path)
                    if node.module == 'omf':
                        self.assertFalse(moved.intersection(item.name for item in node.names), path)
                elif isinstance(node, ast.Import):
                    self.assertFalse(legacy.intersection(item.name for item in node.names), path)

    def test_discovery_lists_each_solver_once(self):
        modules, _, _ = omf.runAllTests.get_all_testable_modules()
        for name in SOLVERS:
            self.assertEqual(modules.count(f'omf.solvers.{name}'), 1)
            self.assertNotIn(f'omf.{name}', modules)

    def test_weather_reads_shared_climate_data(self):
        self.assertEqual(weather.zipCodeToClimateName('64735'), 'MO-KANSAS_CITY')

    def test_transmission_viewer_reads_shared_template_and_assets(self):
        with tempfile.TemporaryDirectory() as folder:
            network = Path(folder, 'sample.omt')
            network.write_text('{"baseMVA": 100}')
            transmission.viz(str(network), output_path=folder, open_file=False)
            html = Path(folder, 'viewer.html').read_text()
        self.assertIn('<script>networkData={"baseMVA": 100}</script>', html)
        self.assertNotIn('src="/static/omf.js"', html)
        self.assertNotIn('href="/static/omf.css"', html)
