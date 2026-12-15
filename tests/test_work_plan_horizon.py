import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf.models import workPlan


class ConstructionTests(unittest.TestCase):
    def test_long_range_project_can_require_cwp_funding(self):
        projects = [[2029, 'Long-range', 500, 'sub', 'Replace', 20, 'kVA', 2000, 'Overload']]
        scheduled, annual = workPlan._constructionPlan(projects, 2026, 2, 2030, 2, .10, .10, 1250)
        # The same escalation and discount rate leave present worth at base cost.
        self.assertEqual(scheduled[0][9:], [2028, 2541, 2000])
        self.assertEqual(annual, [
            [2027, 'CWP', 0, 0, 0, 0, 0, 0, 1250, 0, 0],
            [2028, 'CWP', 1, 1, 0, 1000, 1210, 1000, 1250, 0, 0],
            [2029, 'Long-range', 0, 1, 1, 1000, 1331, 1000, 1250, 81, 0],
            [2030, 'Long-range', 0, 0, 0, 0, 0, 0, 1250, 0, 0],
        ])

    def test_early_projects_overlap_and_reconcile_to_whole_dollars(self):
        projects = [[2027, 'CWP', 604, 'bus', 'Regulate', 1, 'each', 50, 'Low voltage'],
                    [2029, 'CWP', 300, 'line', 'Replace', 1, 'mi', 100, 'Overload']]
        scheduled, annual = workPlan._constructionPlan(projects, 2026, 4, 2029, 4, 0, 0, 0)
        self.assertEqual([p[9] for p in scheduled], [2027, 2027])
        self.assertEqual([row[5] for row in annual], [83, 33, 34])
        self.assertEqual([row[9] for row in annual], [83, 33, 34])
        self.assertEqual(sum(p[7] for p in scheduled), sum(row[6] for row in annual))

    def test_unknown_mileage_keeps_affected_years_and_gaps_unpriced(self):
        projects = [[2028, 'CWP', 300, 'line', 'Replace', '', 'mi', '', 'Overload'],
                    [2027, 'CWP', 604, 'bus', 'Regulate', 1, 'each', 100, 'Low voltage']]
        scheduled, annual = workPlan._constructionPlan(projects, 2026, 3, 2029, 2, .03, .05, 10)
        self.assertEqual(scheduled[0][9:], [2027, '', ''])
        self.assertEqual(scheduled[1][9:], [2027, 103, 98])
        for row in annual[:2]:
            self.assertEqual(row[5:], ['', '', '', 10, '', 1])
        self.assertEqual(annual[2][5:], [0, 0, 0, 10, 0, 0])


class WorkPlanHorizonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name, 'workPlan')
        self.assertTrue(workPlan.new(self.folder))
        self.inputPath = self.folder / 'allInputData.json'
        self.inputs = json.loads(self.inputPath.read_text())

    def test_long_range_rate_compounds_from_cwp_peak_and_preserves_fixed_loads(self):
        self.inputs.update(loadGrowth='10', cwpYears='1', projectionLength='3', longRangeGrowth='-5',
                           constructionYears='2', annualBudget='1000')
        with patch.object(workPlan, 'violationMap', return_value=''):
            result = workPlan.work(self.folder, self.inputs)
        self.assertEqual([row[2] for row in result['yearValues']], [1, 1.1, 1.045, .993])
        self.assertEqual([row[3] for row in result['yearValues']], [0, 250, 6250, 6250])
        self.assertTrue(result['projectValues'])
        self.assertIn('first exceeds the budget in 2027', ' '.join(result['notes']))
        cwp, later, total = result['fundingValues']
        self.assertEqual(cwp[1:], result['constructionValues'][0][5:10])
        self.assertEqual(later[4], 2000)
        self.assertEqual(total[1], sum(p[7] for p in result['projectValues']))
        self.assertEqual(total[5], cwp[5] + later[5])
        with (self.folder / 'output_construction.csv').open(newline='') as f:
            rows = list(csv.reader(f))
        self.assertEqual(rows[0], result['constructionHeadings'])
        self.assertEqual(rows[1:], [list(map(str, row)) for row in result['constructionValues']])
        (self.folder / 'allOutputData.json').write_text(json.dumps(result))
        self.assertIn('Annual Construction Spending', workPlan.__neoMetaModel__.renderTemplate(self.folder))

    def test_studies_saved_before_cost_scheduling_keep_the_original_forecast(self):
        for key in ('longRangeGrowth', 'constructionYears', 'costEscalation', 'discountRate', 'annualBudget'):
            self.inputs.pop(key)
        self.inputs.update(cwpYears='1', projectionLength='2')
        self.inputPath.write_text(json.dumps(self.inputs))
        with patch.object(workPlan, 'violationMap', return_value=''):
            result = workPlan.work(self.folder, self.inputs)
        self.assertEqual([row[2] for row in result['yearValues']], [1, 1.02, 1.04])
        for project in result['projectValues']:
            self.assertEqual(project[9:], [project[0], project[7], project[7]])
        for row in result['constructionValues']:
            self.assertEqual(row[8:10], ['', ''])
        del result['constructionHeadings'], result['constructionValues'], result['fundingValues'], result['fundingHeadings']
        (self.folder / 'allOutputData.json').write_text(json.dumps(result))
        html = workPlan.__neoMetaModel__.renderTemplate(self.folder)
        self.assertIn('name="constructionYears" value="1"', html)
        self.assertNotIn('Annual Construction Spending', html)

    def test_invalid_financial_and_growth_inputs_stop_before_solving(self):
        for key, value in [('longRangeGrowth', 'nan'), ('longRangeGrowth', '-101'),
                           ('constructionYears', '0'), ('constructionYears', '1.5'),
                           ('costEscalation', '-100'), ('discountRate', 'inf'),
                           ('annualBudget', '-1'), ('annualBudget', 'nan')]:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                workPlan.work(self.folder, dict(self.inputs, **{key: value}))
