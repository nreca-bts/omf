"""Check solver imports, discovery and installed package resources."""
import ast
import importlib
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import omf
from omf import web
from omf.solvers import distNetViz, transmission, weather
from omf.solvers.gridlabd import feeder


GRIDLABD = ('feeder', 'milToGridlab', 'cymeToGridlab', 'loadModeling',
            'loadModelingAmi', 'loadModelingScada', 'cosim', 'cyberAttack')
SOLVERS = ('anomalyDetection', 'anonymization', 'comms', 'distNetViz', 'flisr',
           'forecast', 'geo', 'transmission', 'weather')


class SolverPackageTests(unittest.TestCase):
    def test_solvers_have_canonical_imports(self):
        for name in GRIDLABD + SOLVERS:
            with self.subTest(name=name):
                package = 'omf.solvers.gridlabd' if name in GRIDLABD else 'omf.solvers'
                canonical = f'{package}.{name}'
                self.assertEqual(importlib.import_module(canonical).__name__, canonical)
                # omf.<name> is a deprecated alias of the same module. tests/test_import_aliases.py checks it.
                self.assertEqual(omf._aliases.MOVED[f'omf.{name}'], canonical)
        self.assertIsNot(omf.models.transmission, transmission)

    def test_active_callers_use_solver_packages(self):
        root = Path(omf.__file__).parent
        moved = set(GRIDLABD + SOLVERS)
        legacy = {'omf.' + name for name in moved}
        sources = [*root.glob('*.py'), *(root / 'models').glob('*.py'),
                   *(root / 'solvers').glob('*.py'), *(root / 'solvers').glob('*/*.py'),
                   *Path(__file__).parent.glob('*.py')]
        for path in sources:
            for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
                if isinstance(node, ast.ImportFrom):
                    self.assertNotIn(node.module, legacy, path)
                    if node.module == 'omf':
                        self.assertFalse(moved.intersection(item.name for item in node.names), path)
                elif isinstance(node, ast.Import):
                    self.assertFalse(legacy.intersection(item.name for item in node.names), path)
                elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'omf':
                    self.assertNotIn(node.attr, moved, f'{path}:{node.lineno}')

    def test_discovery_lists_each_solver_once(self):
        modules, _, _ = omf.runAllTests.get_all_testable_modules()
        for name in SOLVERS:
            canonical = f'omf.solvers.{name}'
            # anomalyDetection has no _tests entrypoint. Some platforms skip selected solvers.
            expected = 0 if name == 'anomalyDetection' or canonical in omf.runAllTests.IGNORE_FILES else 1
            self.assertEqual(modules.count(canonical), expected, canonical)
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

    def test_schematic_layout_keeps_isolated_nodes_in_both_viewers(self):
        tree = {name: dict(object='node', name=name) for name in ('a', 'b', 'island')}
        tree['link'] = {'name': 'link', 'object': 'overhead_line', 'from': 'a', 'to': 'b',
                        'length': 120}
        graph = feeder.treeToNxGraph(tree)
        network = {'bus': {name: {'bus_i': name} for name in graph}}
        distNetViz.insert_coordinates(tree)
        transmission.latlonToNet(graph, network)
        # Distribution uses a length-aware tree layout in feet; transmission
        # retains the unweighted schematic layout. Both must keep every bus.
        for rows in (tree, network['bus']):
            points = [(rows[name]['longitude'], rows[name]['latitude'])
                      for name in ('a', 'b', 'island')]
            self.assertTrue(all(math.isfinite(coord) for point in points for coord in point))
            self.assertEqual(len(set(points)), 3)
        self.assertAlmostEqual(
            math.dist((tree['a']['longitude'], tree['a']['latitude']),
                      (tree['b']['longitude'], tree['b']['latitude'])), 120)

    def test_web_components_use_the_host_directory_and_locked_reads(self):
        with tempfile.TemporaryDirectory() as folder:
            component = Path(folder, 'data', 'ComponentDss', 'load.json')
            component.parent.mkdir(parents=True)
            component.write_text('{"kw": 12}')
            with patch.object(web, 'path_manager', web.PathManager(folder)), \
                    patch.object(web, 'locked_open', wraps=web.locked_open) as read:
                self.assertEqual(web.get_components('dss'), {'load': {'kw': 12}})
                read.assert_called_once_with(str(component))

    def test_distribution_viewer_embeds_scripts_before_using_jquery(self):
        with tempfile.TemporaryDirectory() as folder:
            feeder = Path(folder, 'sample.omd')
            feeder.write_text('{"tree":{"1":{"object":"node","name":"N","longitude":1,"latitude":2}}}')
            distNetViz.viz(str(feeder), outputPath=folder, open_file=False)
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
                    distNetViz.viz(str(feeder), outputPath=folder, open_file=False)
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
                    distNetViz.viz(str(saved), outputPath=folder, open_file=False)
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
