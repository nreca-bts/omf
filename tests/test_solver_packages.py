"""Check solver imports, discovery and installed package resources."""
import ast
import importlib
import json
import tempfile
import unittest
from pathlib import Path

import omf
from omf import web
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
        self.assertIn('var lastNetworkName = "sample";', html)
        self.assertIn('Download .omt File', html)
        self.assertNotIn('javascript:saveNetwork()', html)
        self.assert_inlined_assets(html, '1.9.1')

    def test_distribution_viewer_embeds_scripts_before_using_jquery(self):
        with tempfile.TemporaryDirectory() as folder:
            feeder = Path(folder, 'sample.omd')
            feeder.write_text('{"tree":{"1":{"object":"node","name":"N","longitude":1,"latitude":2}}}')
            omf.distNetViz.viz(str(feeder), outputPath=folder, open_file=False)
            html = Path(folder, 'viewer.html').read_text(encoding='utf-8')
        self.assert_inlined_assets(html, '1.12.4')
        self.assertLess(html.index('jQuery JavaScript Library'), html.index('$.ajaxSetup('))
        self.assertIn('Papa Parse', html)
        self.assertIn('chroma.js - JavaScript library', html)
        self.assertNotIn('feeder-editor.spec.js', html)

    def test_distribution_viewer_matches_web_components_by_schema(self):
        static = Path(omf.omfDir, 'static')
        with tempfile.TemporaryDirectory() as folder:
            dss = Path(folder, 'sample.dss')
            dss.write_text('setbusxy bus=source x=1 y=2\n')
            for feeder, schema in [
                (static / 'examples/hosting-capacity/nreca-secondary-feeder.omd', 'dss'),
                (static / 'publicFeeders/ieee37.dss.omd', 'dss'),
                (dss, 'dss'),
                (static / 'publicFeeders/ieee37nodeFaultTester.omd', 'gld'),
                (static / 'examples/feeders/ieee-13-triplex.glm', 'gld'),
            ]:
                with self.subTest(feeder=feeder.name):
                    omf.distNetViz.viz(str(feeder), outputPath=folder, open_file=False)
                    html = Path(folder, 'viewer.html').read_text(encoding='utf-8')
                    components, _ = json.JSONDecoder().raw_decode(html.split('const components = ', 1)[1])
                    # Both menus offer a load, but Add copies different properties into the feeder.
                    self.assertIn('kw' if schema == 'dss' else 'constant_power_A', components['load'])
                    self.assertEqual(components, web.get_components(schema))
                    # View raw data serializes a working copy of this feeder. Reopening it as
                    # an OMD must keep the same solver's Add menu.
                    data, _ = json.JSONDecoder().raw_decode(html.split('let gReadFeeder = ', 1)[1])
                    saved = Path(folder, 'saved.omd')
                    saved.write_text(json.dumps(data))
                    omf.distNetViz.viz(str(saved), outputPath=folder, open_file=False)
                    reopened = Path(folder, 'viewer.html').read_text(encoding='utf-8')
                    menu, _ = json.JSONDecoder().raw_decode(reopened.split('const components = ', 1)[1])
                    self.assertEqual(menu['load'], components['load'])

    def assert_inlined_assets(self, html, jquery_version):
        self.assertIn('jQuery JavaScript Library v' + jquery_version, html)
        self.assertIn('jQuery UI - v1.12.1', html)
        self.assertIn('svg-pan-zoom v3.2.6', html)
        self.assertIn('data:image/x-icon;base64,', html)
        self.assertIn('data:image/gif;base64,', html)
        self.assertNotIn('src="/static/', html)
        self.assertNotIn('href="/static/', html)
