"""Numerical DC planning checks against case9 and a pair of parallel circuits."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from omf.models import transmission as model


class TransmissionPlanningTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = str(Path(temp.name, 'case'))
        self.assertTrue(model.new(self.folder))
        self.file = Path(self.folder, 'case9.omt')
        self.case = json.loads(self.file.read_text())

    def solve(self, mode, **inputs):
        self.file.write_text(json.dumps(self.case))
        result = model.work(self.folder, dict(inputs, model=mode))
        self.assertEqual(json.loads(self.file.read_text()), self.case)
        json.dumps(result, allow_nan=False)
        return result

    def test_case9_economic_dispatch_and_screen(self):
        result = self.solve('DC-OPF-N1')
        dispatch = {unit['bus']: unit['mw'] for unit in result['opf']['generators']}
        # Equal marginal costs on all three units at 315 MW total demand.
        self.assertAlmostEqual(sum(dispatch.values()), 315, places=5)
        self.assertAlmostEqual(.22 * dispatch[1] + 5, .17 * dispatch[2] + 1.2, places=5)
        self.assertAlmostEqual(.22 * dispatch[1] + 5, .245 * dispatch[3] + 1, places=5)
        self.assertAlmostEqual(result['opf']['cost'], 5216.026608, places=4)
        self.assertAlmostEqual(result['tableData']['powerReal'][1][0], -dispatch[1])
        self.assertEqual(result['tableData']['powerReact'][1], [None] * 9)
        rows = {row['id']: row for row in result['contingencies']}
        self.assertEqual(len(rows), 9)
        self.assertEqual({key for key, row in rows.items() if row['status'] == 'Islanded'}, {'1', '4', '7'})
        self.assertAlmostEqual(rows['8']['loading'], 85.623668, places=5)
        page = model.template.render(modelStatus='finished', allInputDataDict={'model': 'DC-OPF-N1'},
                                     allOutputDataDict=result)
        self.assertIn('5216.03', page)
        self.assertIn('Islanded', page)
        self.assertIn('<td>bus4</td><td>5</td>', page)

    def test_opf_preserves_a_single_zero_angle_limit(self):
        # Generator 1 needs to export real power through its only connection.
        line = self.case['branch']['1']
        line.update(angmin='-30', angmax='0')
        with self.assertRaisesRegex(ValueError, 'feasible|angle limits'):
            self.solve('DC-OPF')
        line.update(angmin='0', angmax='0')
        self.assertAlmostEqual(self.solve('DC-OPF')['opf']['cost'], 5216.026608, places=4)
        line.update(angmin='0', angmax='2')
        solution = self.solve('DC-OPF')
        self.assertAlmostEqual(solution['branchFlows'][0]['mw'], 100 * math.radians(2) / .0576, places=3)


    def test_opf_honors_branch_limit_and_linear_costs(self):
        for gen in self.case['gen'].values():
            gen['gencost'] = '2 0 0 2 ' + gen['bus'] + ' 0'
        self.case['branch']['1']['rateA'] = '80'
        result = self.solve('DC-OPF')
        units = {unit['bus']: unit['mw'] for unit in result['opf']['generators']}
        # Cheapest unit is export-limited. Most expensive unit stays at its minimum.
        for bus, expected in [(1, 80), (2, 225), (3, 10)]:
            self.assertAlmostEqual(units[bus], expected, places=4)
        self.assertAlmostEqual(result['branchFlows'][0]['loading'], 100, places=4)
        self.assertNotIn('contingencies', result)

    def test_individual_parallel_outages_and_missing_ratings(self):
        case = self.case
        case['bus'] = {'1': case['bus']['1'], '4': dict(case['bus']['4'], Pd='75')}
        case['gen'] = {'1': case['gen']['1']}
        line = case['branch']['1']
        case['branch'] = {'left': dict(line, rateA=50), 'right': dict(line, rateA=0), 'open': dict(line, status=0)}
        result = self.solve('DC-N1')
        self.assertNotIn('opf', result)
        self.assertAlmostEqual(result['branchFlows'][0]['mw'], 37.5)
        rows = {row['id']: row for row in result['contingencies']}
        self.assertEqual(set(rows), {'left', 'right'})
        self.assertEqual(rows['left']['status'], 'No ratings')
        self.assertEqual(rows['right']['overloaded'], ['left'])
        self.assertAlmostEqual(rows['right']['loading'], 150)

    def test_infeasible_or_invalid_planning_inputs(self):
        with self.assertRaisesRegex(ValueError, 'infeasible'):
            self.case['bus']['5']['Pd'] = '1000'
            self.solve('DC-OPF')
        self.case['bus']['5']['Pd'] = '90'
        for cost in ('', '2 0 0 3 nan 1 2', '2 0 0 3 -1 0 0', '1 0 0 2 0 0 80 500'):
            self.case['gen']['3']['gencost'] = cost
            with self.subTest(cost=cost), self.assertRaisesRegex(ValueError, 'Generator 3'):
                self.solve('DC-OPF')
        self.case['branch']['1']['status'] = 0
        with self.assertRaisesRegex(ValueError, 'connected network'):
            self.solve('DC-N1')

    def test_old_studies_keep_the_original_power_flow(self):
        for unit in self.case['gen'].values():
            del unit['gencost']
        result = self.solve('DC')
        self.assertNotIn('opf', result)
        self.assertNotIn('contingencies', result)
        self.assertAlmostEqual(result['tableData']['powerReal'][1][0], -67)

    def test_project_compares_dispatch_and_headroom_without_editing_network(self):
        self.case['branch']['1']['rateA'] = '90'
        result = self.solve('DC-OPF-N1', projectBus='5', projectMW='50')
        project = result['project']
        self.assertAlmostEqual(project['baseCost'], 5216.026608, places=4)
        self.assertAlmostEqual(project['costChange'], result['opf']['cost'] - project['baseCost'])
        self.assertGreater(project['costChange'], 0)
        self.assertAlmostEqual(sum(u['mw'] for u in result['opf']['generators']), 365)
        self.assertEqual(project['binding'], ['1'])
        self.assertAlmostEqual(result['branchFlows'][0]['beforeMW'], 90 - 86.564498, places=4)
        self.assertAlmostEqual(result['branchFlows'][0]['afterMW'], 0, places=4)
        page = model.template.render(modelStatus='finished', allInputDataDict={}, allOutputDataDict=result)
        self.assertIn('Headroom after', page)
        self.assertIn('50.0 MW added at bus 5', page)

    def test_slack_load_and_outages_include_project(self):
        self.case['branch']['1']['rateA'] = 90
        self.case['branch']['3']['rateA'] = 100
        result = self.solve('DC-N1', projectBus=5, projectMW=50)
        self.assertIn('1', result['project']['overloaded'])
        self.assertAlmostEqual(result['branchFlows'][0]['afterMW'], -27)
        # Tripping 4–5 leaves 6–5 feeding the entire 90 + 50 MW.
        row = next(r for r in result['contingencies'] if r['id'] == '2')
        self.assertEqual(row['worst'], '3')
        self.assertAlmostEqual(row['loading'], 140)

    def test_zero_load_and_invalid_or_infeasible_projects(self):
        self.assertNotIn('project', self.solve('DC-N1', projectMW='0'))
        for bus, mw in [(55, 10), ('', 10), (1, -5), (1, 'inf')]:
            with self.subTest(bus=bus, mw=mw), self.assertRaises(ValueError):
                self.solve('DC-OPF', projectBus=bus, projectMW=mw)
        with self.assertRaisesRegex(ValueError, 'added at bus 5.*infeasible'):
            self.solve('DC-OPF', projectBus=5, projectMW=800)
