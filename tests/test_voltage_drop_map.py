import csv
import io
import json
from pathlib import Path
from unittest.mock import patch
import tempfile
import unittest

from matplotlib import pyplot as plt

from omf.models import voltageDrop as model


class VoltageMapTests(unittest.TestCase):
    def setUp(self):
        self.tree = {
            '1': dict(name='a', object='node', latitude=42, longitude=-71),
            '2': dict(name='b', object='node', latitude=43, longitude=-70),
            '3': {'object': 'overhead_line', 'from': 'a', 'to': 'b', 'name': 'line', 'phases': 'ABCN'},
            '4': dict(name='load', object='load', parent='b', latitude=43, longitude=-70),
        }

    def draw(self, **options):
        chart = model.drawMap(self.tree, {'a': [118, 120, 122], 'b': [120, 0, 0]},
                              {'a': 120, 'b': 120}, {'line': [8, 2, 1]}, {'line': 10}, {},
                              nodeLabs='Value', edgeLabs='Value', rezSqIn=36, **options)
        self.addCleanup(plt.close, chart)
        chart.canvas.draw()
        return chart.axes, sorted(text.get_text() for text in chart.axes[0].texts)

    def test_percentages_and_independent_colorbars(self):
        axes, labels = self.draw(nodeCol='VoltageImbalance', edgeCol='PercentOfRating',
                                 customColormap=True, scaleMin='0', scaleMax='10')
        self.assertEqual(labels, ['3.33', '80.00'])
        self.assertEqual(axes[1].get_ylim(), (0, 10))
        self.assertEqual(axes[2].get_ylabel(), 'Loading (%)')
        self.assertLess(axes[2].get_ylim()[0], 80)
        self.assertGreater(axes[2].get_ylim()[1], 80)

    def test_missing_measurements_do_not_change_scale(self):
        axes, labels = self.draw(edgeCol='Rating', scaleMin='', scaleMax='')
        self.assertEqual(labels, ['10.00'])
        self.assertEqual(len(axes), 2)
        self.assertLess(axes[1].get_ylim()[1], 11)
        _, labels = self.draw(edgeCol='Power')
        self.assertEqual(labels, ['1.31'])

    def test_labels_skip_removed_nodes_and_coincident_endpoints(self):
        del self.tree['1']['latitude']
        _, labels = self.draw(nodeCol='Voltage', edgeCol='Current')
        self.assertEqual(labels, ['120.00'])
        self.tree['1'].update(latitude=43, longitude=-70)
        _, labels = self.draw(edgeCol='Current')
        self.assertEqual(labels, ['11.00'])

    def test_transformer_kva_is_converted_to_primary_amps(self):
        self.tree['3'].update(object='transformer', configuration='config')
        _, labels = self.draw(edgeCol='Rating')
        self.assertEqual(labels, ['27.78'])  # 10 kVA / (3 x 120 V)
        _, labels = self.draw(edgeCol='PercentOfRating')
        self.assertEqual(labels, ['28.80'])

    def test_saved_study_without_image_resolution(self):
        self.tree['1'].update(phases='ABCN', bustype='SWING', nominal_voltage='7200')
        self.tree['2'].update(phases='ABCN', nominal_voltage='7200')
        self.tree['3'].update(object='switch')
        self.tree['4'].update(phases='ABCN', constant_power_A='7200')
        with tempfile.TemporaryDirectory() as folder, plt.rc_context({'savefig.dpi': 10}):
            Path(folder, 'circuit.omd').write_text(json.dumps({'tree': self.tree}))
            for settings, area, side in [({}, 400, 200), ({'rezSqIn': ''}, 400, 200),
                                         ({'rezSqIn': '225'}, 225, 150)]:
                with self.subTest(settings=settings):
                    inputs = dict(settings, modelType='voltageDrop', feederName1='circuit')
                    Path(folder, 'allInputData.json').write_text(json.dumps(inputs))
                    page = model.__neoMetaModel__.renderTemplate(folder)
                    self.assertIn(f'name="rezSqIn" value="{area}"', page)
                    model.work(folder, inputs)
                    self.assertEqual(plt.imread(Path(folder, 'output.png')).shape[:2], (side, side))

    def test_unnamed_switch_matches_solver_currents_and_map(self):
        self.tree['1'].update(phases='ABCN', bustype='SWING', nominal_voltage='7200')
        self.tree['2'].update(phases='ABCN', nominal_voltage='7200')
        del self.tree['3']['name']
        self.tree['3'].update(object='switch', continuous_rating='250 A')
        self.tree['4'].update(phases='ABCN', constant_power_A='7200')
        with tempfile.TemporaryDirectory() as folder:
            (volts, bases, currents, ratings, states), _ = model.solveOpenDss({'tree': self.tree}, folder)
        self.assertAlmostEqual(currents['switch_3'][0], 1, places=4)
        self.assertEqual(ratings['switch_3'], 250)
        chart = model.drawMap(self.tree, volts, bases, currents, ratings, states,
                              edgeCol='PercentOfRating', edgeLabs='Value', rezSqIn=36)
        self.addCleanup(plt.close, chart)
        self.assertEqual([t.get_text() for t in chart.axes[0].texts], ['0.40'])
        self.assertNotIn('name', self.tree['3'])

    def test_parallel_links_keep_individual_currents_when_drawn_in_opposite_directions(self):
        self.tree['1'].update(bustype='SWING', phases='ABCN', nominal_voltage='7200')
        self.tree['2'].update(phases='ABCN', nominal_voltage='7200')
        self.tree['3'].update(object='switch', name='first path')
        self.tree['5'] = dict(self.tree['3'], name='first_path', **{'from': 'b', 'to': 'a'})
        self.tree['4'].update(phases='ABCN', constant_power_A='144 kVA')
        with tempfile.TemporaryDirectory() as folder:
            (_, _, currents, _, _), _ = model.solveOpenDss({'tree': self.tree}, folder)
        self.assertEqual(set(currents), {'first path', 'first_path'})
        for amps in currents.values():
            self.assertAlmostEqual(amps[0], 10, places=4)

    def test_child_load_inherits_secondary_voltage_base(self):
        tree = {'1': dict(object='node', name='primary', nominal_voltage='7.2 kV', bustype='SWING'),
                '2': dict(object='meter', name='secondary', nominal_voltage='277 V'),
                '3': dict(object='load', name='store', parent='secondary')}
        self.assertEqual(model._nominalVolts(tree, ['primary', 'secondary', 'store']),
                         {'primary': 7200, 'secondary': 277, 'store': 277})

    def test_cyclic_parent_references_stop_before_loadflow(self):
        self.tree['1']['parent'] = 'b'
        self.tree['2']['parent'] = 'a'
        with tempfile.TemporaryDirectory() as folder, self.assertRaisesRegex(ValueError, 'parent cycle'):
            model.solveOpenDss({'tree': self.tree}, folder)

    def test_quoted_and_numbered_names_match_live_buses(self):
        self.tree['1'].update(name='"a"', phases='ABCN', bustype='SWING', nominal_voltage='7200')
        self.tree['2'].update(object='node:7', phases='ABCN', nominal_voltage='7200')
        del self.tree['2']['name']
        self.tree['3'].update(object='switch', name='"sw"', to='node:7')
        self.tree['4'].update(parent='node:7', phases='ABCN', constant_power_A='7200')
        omd = {'tree': self.tree}
        with tempfile.TemporaryDirectory() as folder:
            (volts, _, currents, _, states), _ = model.solveOpenDss(omd, folder)
        self.assertAlmostEqual(volts['node_7'][0], 7200, places=3)
        self.assertAlmostEqual(currents['sw'][0], 1, places=4)
        self.assertIn('sw', states)
        self.assertEqual(model._mapTree(omd)['3']['to'], 'node_7')
        self.assertEqual(self.tree['3']['to'], 'node:7')

    def test_failed_repeat_does_not_draw_the_previous_load_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'circuit.omd'
            source.write_text(json.dumps({'tree': self.tree}))
            for dump in ('voltDump.csv', 'currDump.csv'):
                (Path(tmp) / dump).write_text('# header\n# columns\na,120,0,0,0,0,0\n')
            with patch.object(model.gridlabd, 'runInFilesystem', return_value={'stderr': 'FATAL solve failed'}), \
                    patch.object(model, 'drawMap') as draw:
                with self.assertRaisesRegex(RuntimeError, 'FATAL solve failed'):
                    model.drawPlot(str(source), workDir=tmp)
                draw.assert_not_called()
            self.assertFalse((Path(tmp) / 'voltDump.csv').exists())
            self.assertFalse((Path(tmp) / 'currDump.csv').exists())

    def test_offline_or_zero_output_inverter_cannot_offset_the_load(self):
        self.tree['1'].update(phases='ABCN', bustype='SWING', nominal_voltage='7200')
        self.tree['2'].update(phases='ABCN', nominal_voltage='7200')
        self.tree['3'].update(object='switch')
        self.tree['4'].update(phases='AN', constant_power_A='14400')
        self.tree['5'] = dict(object='meter', name='site', parent='b', phases='AN', nominal_voltage='7200')
        self.tree['6'] = dict(object='inverter', name='pv', parent='site', phases='AN', P_Out='7200',
                              generator_status='ONLINE')
        with tempfile.TemporaryDirectory() as folder:
            for snapshot, expected in [({}, 1), ({'pv.generator_status': 'OFFLINE'}, 2),
                                       ({'pv.VA_Out': 0j}, 2), ({'pv.VA_Out': 3600}, 1.5)]:
                with self.subTest(snapshot=snapshot):
                    (_, _, currents, _, _), _ = model.solveOpenDss({'tree': self.tree}, folder, values=snapshot)
                    self.assertAlmostEqual(currents['line'][0], expected, places=4)

    def test_node_voltage_overlay_csv(self):
        text = model.nodeVoltageCsv({'a': [118, 120, 122], 'b': [120, 0, 0], 'c': [0, 0, 0], 'd': [100, 100, 100]},
                                    {'a': 120, 'b': 120, 'c': 7200})
        self.assertEqual(list(csv.reader(io.StringIO(text))), [
            ['name', 'voltage pu', 'lowest phase pu', 'highest phase pu'],
            ['a', '1.0', '0.98333', '1.01667'], ['b', '1.0', '1.0', '1.0'], ['c', '0.0', '0.0', '0.0']])

    def test_run_writes_the_voltage_overlay_map(self):
        self.tree['1'].update(phases='ABCN', bustype='SWING', nominal_voltage='7200')
        self.tree['2'].update(phases='ABCN', nominal_voltage='7200')
        self.tree['3'].update(object='switch')
        self.tree['4'].update(phases='ABCN', constant_power_A='7200')
        with tempfile.TemporaryDirectory() as folder, plt.rc_context({'savefig.dpi': 10}):
            Path(folder, 'circuit.omd').write_text(json.dumps({'tree': self.tree}))
            inputs = dict(modelType='voltageDrop', feederName1='circuit')
            Path(folder, 'allInputData.json').write_text(json.dumps(inputs))
            output = model.work(folder, inputs)
            rows = {row['name']: row for row in csv.DictReader(io.StringIO(Path(folder, 'voltageDropNodes.csv').read_text()))}
            self.assertEqual(set(rows), {'a', 'b', 'load'})
            self.assertAlmostEqual(float(rows['a']['voltage pu']), 1, places=4)
            for row in rows.values():
                self.assertLessEqual(float(row['lowest phase pu']), float(row['voltage pu']))
                self.assertLessEqual(float(row['voltage pu']), float(row['highest phase pu']))
            # The map embeds the feeder and the CSV, whose columns its Result overlay list offers.
            self.assertIn('voltageDropNodes.csv', output['voltageMap'])
            self.assertIn('lowest phase pu', output['voltageMap'])
            self.assertEqual(sorted(p.name for p in Path(folder).iterdir()),
                             ['allInputData.json', 'circuit.dss', 'circuit.omd', 'output.png', 'voltageDropNodes.csv'])
            Path(folder, 'allOutputData.json').write_text(json.dumps(output))
            page = model.__neoMetaModel__.renderTemplate(folder)
            self.assertIn('Voltage Map', page)
            self.assertIn('allOutputData.voltageMap', page)
