import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf.models import workPlan
from omf.solvers.opendss import dssConvert, gldToDss

# workPlan outputs from master before growth by class (34c3d7320), with violationMap patched out.
BEFORE_CLASSES = Path(__file__).parent / 'fixtures' / 'work-plan-before-classes.json'
CLASS_INPUTS = ('residentialGrowth', 'commercialGrowth', 'industrialGrowth', 'otherGrowth',
                'loadClassesDataFileName', 'loadClassesUIDisplay')

# A 300 kW circuit: home states OpenDSS class=1 (residential); shop states no class.
TWO_LOADS = """clear
new circuit.fixture bus1=source basekv=12.47 pu=1 phases=3
new line.a bus1=source bus2=site phases=3 length=0.01 units=mi normamps=400
new load.home bus1=site phases=3 kv=12.47 kw=100 pf=1 class=1
new load.shop bus1=site phases=3 kv=12.47 kw=200 kvar=50
set voltagebases=[12.47]
calcvoltagebases
solve
"""


class StudyFolder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())  # runDSS changes the working directory
        self.folder = Path(tmp.name, 'workPlan')
        self.assertTrue(workPlan.new(self.folder))
        self.inputs = json.loads((self.folder / 'allInputData.json').read_text())

    def run_study(self, classes=None, **inputs):
        ''' Run work() on the folder with an optional load classes file. The map is patched out. '''
        if classes is not None:
            (self.folder / 'input_loadClasses.csv').write_text(classes)
            inputs.setdefault('loadClassesUIDisplay', 'classes.csv')
        self.inputs.update(inputs)
        with patch.object(workPlan, 'violationMap', return_value='') as drawMap:
            result = workPlan.work(self.folder, self.inputs)
        self.drawMap = drawMap
        return json.loads(json.dumps(result))

    def use_two_loads(self):
        ''' Replace the example circuit and new loads with TWO_LOADS. '''
        (self.folder / 'iowa240.clean.dss.omd').unlink()
        (self.folder / 'input_newLoads.csv').unlink()
        circuit = Path(self.folder.parent, 'two.dss')
        circuit.write_text(TWO_LOADS)
        dssConvert.dssToOmd(str(circuit), str(self.folder / 'two.omd'), RADIUS=0)
        self.inputs.update(feederName1='two', newLoadsUIDisplay='', baseYear='2026', cwpYears='1', projectionLength='2')


class GrowthByClassTests(StudyFolder):
    def test_two_classes_grow_at_their_own_rates(self):
        self.use_two_loads()
        result = self.run_study('load,class\nshop,commercial\n', loadGrowth='0', residentialGrowth='10', commercialGrowth='-5')
        # home is residential by its class=1 and shop commercial by the file.
        self.assertEqual([row[:5] for row in result['classValues']],
                         [['Residential', 1, 100.0, 10.0, 10.0], ['Commercial', 1, 200.0, -5.0, -5.0]])
        self.assertEqual(result['classForecastHeadings'],
                         ['Year', 'Period', 'Residential (kW)', 'Commercial (kW)', 'New loads (kW)', 'Total load (kW)'])
        # Hand-computed: 100 kW at +10%/yr and 200 kW at -5%/yr give 110 + 190 = 300 kW, then 121 + 180.5 = 301.5 kW.
        self.assertEqual(result['classForecastValues'], [
            [2026, 'Base', 100.0, 200.0, 0.0, 300.0],
            [2027, 'CWP', 110.0, 190.0, 0.0, 300.0],
            [2028, 'Long-range', 121.0, 180.5, 0.0, 301.5]])
        self.assertEqual([row[2] for row in result['yearValues']], [1, 1.0, 1.005])
        self.assertEqual(result['classValues'][1][5:], [180.5, -19.5])
        # The power flow serves each load at its class's kW, and shop keeps its power factor.
        dss = workPlan.opendss.dss
        for name, kw, kvar in [('home', 121, 0), ('shop', 180.5, 45.125)]:
            dss.Circuit.SetActiveElement('load.' + name)
            powers = dss.CktElement.Powers()
            self.assertAlmostEqual(sum(powers[0::2]), kw, delta=.01)
            self.assertAlmostEqual(sum(powers[1::2]), kvar, delta=.01)
        for forecast, year in zip(result['classForecastValues'], result['yearValues']):
            self.assertAlmostEqual(year[4], forecast[-1], delta=.6)  # rounded circuit kW, with tiny line losses
        self.assertEqual(result['summaryValues'][0][3], 'By class')
        self.assertIn('Existing loads grow at their class rates (see Load Growth by Class) from the 2026 peak.', result['notes'][0])
        self.assertIn("1 loads take their class from the load classes file and 1 from the circuit's OpenDSS class numbers. "
                      "0 loads are in the default class, Unclassified", result['notes'][1])
        with (self.folder / 'output_load_forecast.csv').open() as f:
            self.assertEqual(f.read().splitlines()[1:], ['2026,Base,100.0,200.0,0.0,300.0', '2027,CWP,110.0,190.0,0.0,300.0',
                                                         '2028,Long-range,121.0,180.5,0.0,301.5'])

    def test_long_range_rate_applies_to_every_class(self):
        self.use_two_loads()
        result = self.run_study('load,class\nshop,commercial\n', loadGrowth='0', residentialGrowth='10',
                                commercialGrowth='-5', longRangeGrowth='0')
        self.assertEqual(result['classForecastValues'][-1], [2028, 'Long-range', 110.0, 190.0, 0.0, 300.0])
        self.assertEqual([row[4] for row in result['classValues']], [0.0, 0.0])
        self.assertIn('class rates (see Load Growth by Class) through 2027, then 0%/yr', result['notes'][0])
        # The CWP rates differ by class, but one entered long-range rate applies to every class.
        self.assertEqual([result['summaryValues'][0][i] for i in (3, 8)], ['By class', 0.0])

    def test_file_overrides_feeder_class_and_large_loads_get_their_own_rate(self):
        self.use_two_loads()
        result = self.run_study('load,class,growth\nHOME,industrial,\nshop,Feed mill,8\n', loadGrowth='1', industrialGrowth='3')
        self.assertEqual([row[:4] for row in result['classValues']], [['Industrial', 1, 100.0, 3.0], ['Feed mill', 1, 200.0, 8.0]])
        # 100 * 1.03^2 = 106.09 and 200 * 1.08^2 = 233.28.
        self.assertEqual(result['classForecastValues'][-1], [2028, 'Long-range', 106.1, 233.3, 0.0, 339.4])
        self.assertIn('2 loads take their class from the load classes file and 0 from', ' '.join(result['notes']))

    def test_gridlabd_load_class_survives_conversion_to_opendss(self):
        # GridLAB-D's load_class letters reach workPlan through the GridLAB-D-to-OpenDSS converter as class= numbers.
        tree = {'1': dict(object='meter', name='source', phases='ABCN', nominal_voltage='7200', bustype='SWING'),
                '2': dict(object='load', name='farm', parent='source', phases='ABCN', constant_power_A='10000',
                          constant_power_B='10000', load_class='A'),
                '3': dict(object='load', name='store', parent='source', phases='AN', constant_power_A='50000+10000j', load_class='c'),
                '4': dict(object='load', name='odd', parent='source', phases='BN', constant_power_B='5000', load_class='U'),
                '5': dict(object='load', name='plain', parent='source', phases='CN', constant_power_C='5000')}
        (self.folder / 'iowa240.clean.dss.omd').unlink()
        (self.folder / 'input_newLoads.csv').unlink()
        circuit = Path(self.folder.parent, 'converted.dss')
        gldToDss.gldTreeToDss(tree, str(circuit))
        self.assertIn('load.store_A', circuit.read_text())
        dssConvert.dssToOmd(str(circuit), str(self.folder / 'converted.omd'), RADIUS=0)
        result = self.run_study(feederName1='converted', newLoadsUIDisplay='', baseYear='2026', cwpYears='1', projectionLength='2',
                                commercialGrowth='3', otherGrowth='5')
        # A (agricultural) counts as other. U (unknown) and a load with no load_class are in the default class.
        self.assertEqual([row[:3] for row in result['classValues']], [['Commercial', 1, 50.0], ['Other', 2, 20.0], ['Unclassified', 2, 10.0]])
        self.assertIn("0 loads take their class from the load classes file and 3 from the circuit's OpenDSS class numbers.",
                      ' '.join(result['notes']))

    def test_loads_without_class_information_share_one_default_class(self):
        result = self.run_study(residentialGrowth='5')
        self.assertEqual([row[:5] for row in result['classValues']], [['Unclassified', 194, 1176.5, 2.0, 2.0]])
        self.assertIn('No load in the study is in the residential class, so that rate is not used.', result['notes'])
        self.assertEqual(result['projectValues'], json.loads(BEFORE_CLASSES.read_text())['default']['outputs']['projectValues'])

    def test_map_offers_a_growth_class_coloring(self):
        self.run_study('load,class\nload_1003,commercial\n', commercialGrowth='4')
        mapClasses = self.drawMap.call_args.args[3]
        self.assertEqual(len(mapClasses), 194)
        self.assertIn(['load_1003', 'Commercial', 4.0], mapClasses)
        self.assertIn(['load_1004', 'Unclassified', 2.0], mapClasses)
        html = workPlan.violationMap(self.folder, 'iowa240.clean.dss.omd', {('Low voltage', 'bus3118'): (2028, 113.8)},
                                     [['load_1003', 'Commercial', 4.0], ['load_1004', 'Mill & Co (A/B)', 6.0]])
        self.assertIn('loadGrowthClass.csv', html)
        # The map embeds the omd as JSON with & written as \u0026. Each load's bus takes its class.
        self.assertIn(r'\nload_1003,Commercial,4.0\nload_1004,Mill \u0026 Co (A/B),6.0\nt_bus1003_l,Commercial,4.0\n'
                      r't_bus1004_l,Mill \u0026 Co (A/B),6.0\n', html)

    def test_a_bus_whose_loads_differ_is_mixed(self):
        tree = {'1': {'object': 'bus', 'name': 'b1'}, '2': {'object': 'load', 'name': 'House', 'parent': 'b1'},
                '3': {'object': 'load', 'name': 'shop', 'parent': 'b1'}, '4': {'object': 'load', 'name': 'barn', 'parent': 'b2'}}
        rows = workPlan.classColoring(tree, [['house', 'Residential', 1.0], ['shop', 'Commercial', 3.0], ['barn', 'Other', 2.0]])
        self.assertEqual(rows[3:], [['b1', 'Mixed', ''], ['b2', 'Other', 2.0]])


class SavedStudyTests(StudyFolder):
    def test_uniform_growth_reproduces_results_from_before_classes(self):
        for name, case in json.loads(BEFORE_CLASSES.read_text()).items():
            with self.subTest(name):
                self.setUp()
                # A study saved before classes has none of the new inputs.
                for key in CLASS_INPUTS:
                    self.inputs.pop(key)
                (self.folder / 'allInputData.json').write_text(json.dumps(self.inputs))
                result = self.run_study(**case['inputs'])
                for key, value in case['outputs'].items():
                    self.assertEqual(result[key], value, key)
                self.assertFalse(self.drawMap.call_args.args[3])  # the map is unchanged too

    def test_equal_class_rates_reproduce_results_from_before_classes(self):
        classes = 'load,class,growth\nload_1003,residential,\nload_1004,commercial,\nload_2040,industrial,\nload_3077,other,\nload_2052,Feed mill,{rate}\n'
        for name, case in json.loads(BEFORE_CLASSES.read_text()).items():
            with self.subTest(name):
                self.setUp()
                rate = case['inputs'].get('loadGrowth', self.inputs['loadGrowth'])
                rates = {key: rate for key in CLASS_INPUTS[:4]}
                result = self.run_study(classes.format(rate=rate), **case['inputs'], **rates)
                for key, value in case['outputs'].items():
                    if key != 'notes':
                        self.assertEqual(result[key], value, key)
                self.assertEqual(result['notes'][:1] + result['notes'][2:], case['outputs']['notes'])
                self.assertEqual(len(result['classValues']), 6)

    def test_saved_study_page_renders_without_class_inputs_or_outputs(self):
        for key in CLASS_INPUTS:
            self.inputs.pop(key)
        (self.folder / 'allInputData.json').write_text(json.dumps(self.inputs))
        result = self.run_study()
        for key in ('classHeadings', 'classValues', 'classForecastHeadings', 'classForecastValues', 'mapClassColoring'):
            result.pop(key)
        (self.folder / 'allOutputData.json').write_text(json.dumps(result))
        html = workPlan.__neoMetaModel__.renderTemplate(self.folder)
        self.assertIn('name="residentialGrowth" value=""', html)
        self.assertIn('name="input_loadClasses.csv"', html)
        self.assertNotIn('Load Forecast by Class', html)

    def test_class_tables_render_escaped(self):
        result = self.run_study('load,class,growth\nload_1003,Mill & Co,5\n')
        (self.folder / 'allOutputData.json').write_text(json.dumps(result))
        html = workPlan.__neoMetaModel__.renderTemplate(self.folder)
        self.assertIn('<td>Mill &amp; Co</td>', html)
        self.assertIn('<th>Mill &amp; Co (kW)</th>', html)


class BadInputTests(StudyFolder):
    def assertStops(self, classes, message, **inputs):
        with self.assertRaisesRegex(ValueError, message):
            self.run_study(classes, **inputs)

    def test_unknown_loads_are_listed(self):
        self.assertStops('load,class\nload_1003,commercial\nnot_a_load,commercial\nalso missing,other\n',
                         r'names loads that are not in the circuit: not_a_load, also missing\. Use the load names')
        many = ''.join(f'gone{i},other\n' for i in range(12))
        self.assertStops('load,class\n' + many, r'not in the circuit: gone0, .*gone9 and 2 more\.')

    def test_bad_files_say_what_is_wrong(self):
        for classes, message in [
                ('', 'needs a header row with the columns load and class'),
                ('name,type\nload_1003,commercial\n', 'needs a header row with the columns load and class'),
                ('load,class\n,commercial\n', 'Every row of the load classes file needs a load name'),
                ('load,class\nload_1003,commercial\nLOAD_1003,other\n', 'lists these loads more than once: load_1003'),
                ('load,class\nload_1003,\n', 'Load load_1003 needs a class'),
                ('load,class\nload_1003,farm\n', 'Load load_1003 has the class farm. Use residential, commercial'),
                ('load,class,growth\nload_1003,commercial,5\n', 'its own growth rate, so its class needs a name of its own'),
                ('load,class,growth\nload_1003,<b>Mill</b>,5\n', 'its own growth rate, so its class needs a name of its own'),
                ('load,class,growth\nload_1003,MIXED,5\n', 'its own growth rate, so its class needs a name of its own'),
                ('load,class,growth\nload_1003,Mill,fast\n', 'growth must be a number of at least -100'),
                ('load,class,growth\nload_1003,Mill,-101\n', 'growth must be a number of at least -100'),
                ('load,class,growth\nload_1003,Mill,5\nload_1004,mill,6\n', 'The large-load class Mill has more than one growth rate')]:
            with self.subTest(classes):
                self.assertStops(classes, message)

    def test_invalid_class_rates_stop_before_solving(self):
        for value in ('nan', '-101', 'inf'):
            with self.subTest(value), self.assertRaisesRegex(ValueError, 'Annual load growth'):
                workPlan.work(self.folder, dict(self.inputs, commercialGrowth=value))


class PerLoadScalingTests(unittest.TestCase):
    def test_per_load_multipliers_match_loadmult(self):
        # Loads stated by kW and pf, kW and kvar, kVA and pf, and a fixed load.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        circuit = Path(tmp.name, 'mixed.dss')
        circuit.write_text("""clear
new circuit.test bus1=source basekv=12.47
new line.a bus1=source bus2=site phases=3 length=2 units=mi normamps=400
new load.a bus1=site kv=12.47 kw=300 pf=0.9
new load.b bus1=site kv=12.47 kw=200 kvar=150
new load.c bus1=site kv=12.47 kva=250 pf=0.8 model=2
new load.d bus1=site kv=12.47 kw=100 pf=0.95 status=fixed
solve
""")
        dss = workPlan.opendss.dss
        self.assertTrue(workPlan.solveYear(circuit, 1.4, []))
        expected = dss.Circuit.TotalPower(), dss.Circuit.AllBusMagPu()
        self.assertTrue(workPlan.solveYear(circuit, 1, [], None, dict.fromkeys('abcd', 1.4)))
        for a, b in zip(expected[0] + expected[1], dss.Circuit.TotalPower() + dss.Circuit.AllBusMagPu()):
            self.assertAlmostEqual(a, b, places=6)


if __name__ == '__main__':
    unittest.main()
