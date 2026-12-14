import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd

from omf.models import smartSwitching as model
from omf.solvers import geo


class SmartSwitchingTests(unittest.TestCase):
    def setUp(self):
        self.outages = pd.DataFrame([
            ['01', '2024-02-29 00:00:00', '2024-02-29 02:00:00', 5],
            ['02', '2024-12-31 00:00:00', '2024-12-31 00:01:00', 3],
        ], columns=['Object Name', 'Start', 'Finish', 'Number customers affected'])

    def test_sustained_and_momentary(self):
        self.assertEqual(model.manualOutageStatsOutage(10, self.outages, '60.5'), (1, 0.5, 0.3))
        self.assertEqual(model.manualOutageStatsSmart(10, self.outages, '60', '01'), (0, 0, 0.3))
        self.assertEqual(model.manualOutageStatsOutage(10, self.outages.iloc[1:], 60), (0, 0, 0.3))
        self.assertEqual(model.manualOutageStatsOutage(10, self.outages.iloc[:0], 60), (0, 0, 0))
        self.assertNotIn('seconds', self.outages)

    def test_costs_use_customer_load_and_each_runs_events(self):
        before = model._events(self.outages)
        after = model._events(self.outages, '01')
        priced = model._outageCosts(before, 10, 0.25, 1.5, 0.01, 12.25)
        for actual, expected in zip(priced, (3.75, 72.60, 24.50, 100.85)):
            self.assertAlmostEqual(actual, expected)
        self.assertEqual(model._outageCosts(after, 0, 0.25, None, 0.01, 12.25), (0, 0.60, 12.25, 12.85))
        unpriced = model._outageCosts(before, 10, 0.25, None, 0.01, 12.25)
        self.assertIsNone(unpriced[0])
        self.assertEqual(unpriced[1:3], priced[1:3])
        self.assertIsNone(unpriced[3])

    def test_first_fault_on_replaced_line(self):
        tree = {}
        self.assertEqual(model._addManualEvents(tree, 10, 2, self.outages, '01', 'TLG'), 3)
        self.assertEqual(tree['102']['name'], 'ManualEventGen_1')
        self.assertTrue(tree['102']['manual_outages'].startswith('"02, '))

    def test_manual_fault_uses_distance_to_the_nearest_segment(self):
        # Two parallel lines are close enough that the detour via the other
        # line's midpoint adds less than 1e-9 to either segment's length.
        tree = {'1': {'object': 'overhead_line', 'from': 'a', 'to': 'b', 'name': '01'},
                '2': {'object': 'overhead_line', 'from': 'c', 'to': 'd', 'name': '02'}}
        features = [dict(properties=dict(name=name), geometry=dict(type='Point', coordinates=[x, y]))
                    for name, x, y in [('a', 0, 0), ('b', .01, 0), ('c', 0, 1e-6), ('d', .01, 1e-6)]]
        with TemporaryDirectory() as directory, \
                patch.object(geo, 'omdGeoJson', return_value={'features': features}):
            feeder = Path(directory, 'feeder.omd')
            feeder.write_text(json.dumps({'tree': tree}))
            csv = Path(directory, 'faults.csv')
            self.outages.assign(Location=['.005 1e-6', '.01 5e-10']).to_csv(csv, index=False)
            events = model.manualOutageObject(feeder, csv, directory)
            self.assertEqual(events['Object Name'].tolist(), ['02', '01'])
            self.outages.assign(Location='.005 5e-7').to_csv(csv, index=False)
            with self.assertRaisesRegex(ValueError, 'does not match'):
                model.manualOutageObject(feeder, csv, directory)

    def test_random_fault_limit_applies_to_both_solves_and_completion_window(self):
        # A fault at the end of the study year can run past the usual one-week grace period.
        events = pd.DataFrame([['02', '2024-12-31 18:00:00', '2025-01-08 18:00:00']],
                              columns=['Object Name', 'Start', 'Finish'])
        with TemporaryDirectory() as directory:
            glm = Path(directory) / 'test.glm'
            glm.write_text('''clock { timezone UTC0; }
object node { name source; phases AN; nominal_voltage 120; bustype SWING; }
object node { name service; phases AN; nominal_voltage 120; }
object overhead_line { name 01; from source; to service; phases AN; }
object overhead_line { name 02; from service; to house; phases AN; }
object meter { name house; phases AN; nominal_voltage 120; }
''')
            with patch.object(model, 'pullOutValuesSmart', return_value=(1, 1, 192, 0, events)) as solve:
                model.recloserAnalysis(str(glm), None, directory, 'True', 'overhead_line', '01',
                                       'EXPONENTIAL', '8e-9', '0', 'UNIFORM', '691200', '691201',
                                       '691200', '2024-01-01 12:00:00', 'TLG', 60)
        self.assertEqual(solve.call_count, 2)
        for call in solve.call_args_list:
            objects = call.args[0].values()
            module = next(obj for obj in objects if obj.get('module') == 'reliability')
            clock = next(obj for obj in objects if 'clock' in obj)
            self.assertEqual(module['maximum_event_length'], '691200')
            self.assertEqual(clock['stoptime'], "'2025-01-09 12:00:00'")
        generated, replayed = [next(obj for obj in call.args[0].values() if obj.get('object') == 'eventgen')
                               for call in solve.call_args_list]
        self.assertEqual(generated['max_outage_length'], '691200 s')
        self.assertEqual(replayed['manual_outages'], '"02, 2024-12-31 18:00:00, 2025-01-08 18:00:00"')

    def manualTrees(self, events):
        with TemporaryDirectory() as directory:
            glm = Path(directory) / 'test.glm'
            glm.write_text("""clock { timezone EST+5EDT; }
object node { name source; phases ABCN; nominal_voltage 120; bustype SWING; }
object node { name service; phases ABCN; nominal_voltage 120; }
object overhead_line { name 01; from source; to service; phases ABCN; }
object overhead_line { name 02; from service; to house; phases ABCN; }
object meter { name house; phases ABCN; nominal_voltage 120; }
""")
            report = (10, 0, 0, 0, events.iloc[:0])
            with patch.object(model, 'manualOutageObject', return_value=events), \
                    patch.object(model, 'pullOutValuesOutage', return_value=report) as solve, \
                    patch.object(model.np.random, 'randint', side_effect=range(1, 10)):
                model.recloserAnalysis(str(glm), None, directory, 'False', 'overhead_line', '01',
                                       'EXPONENTIAL', '8e-9', '0', 'UNIFORM', '60', '90',
                                       '90', '2024-01-01 12:00:00', 'SLG-X', 60)
            return [call.args[0] for call in solve.call_args_list]

    def test_manual_runs_replay_the_same_random_phase_choices(self):
        before, after = self.manualTrees(self.outages)
        def settings(tree):
            return [item['argument'] for item in tree.values() if item.get('omftype') == '#set']
        self.assertTrue(settings(before))
        self.assertEqual(settings(before), settings(after))
        self.assertIn('01', [obj.get('name') for obj in before.values()])
        self.assertIn('01_addedRecloser', [obj.get('name') for obj in after.values()])

    def test_manual_year_uses_start_time_and_allows_long_events_to_finish(self):
        events = pd.DataFrame([
            ['02', '2024-01-01 11:59:59', '2024-01-02 18:00:00'],
            ['02', '2025-01-01 11:59:59', '2025-01-10 18:00:00'],
            ['02', '2025-01-01 12:00:00', '2025-01-02 12:00:00'],
        ], columns=['Object Name', 'Start', 'Finish'])
        for tree in self.manualTrees(events):
            clock = next(obj for obj in tree.values() if 'clock' in obj)
            self.assertGreater(pd.Timestamp(clock['stoptime'].strip("'")), pd.Timestamp('2025-01-10 18:00:00'))
            manual = [obj['manual_outages'] for obj in tree.values() if obj.get('object') == 'eventgen']
            self.assertEqual(manual, ['"02, 2025-01-01 11:59:59, 2025-01-10 18:00:00"'])

    def test_replay_cannot_shift_an_outage_at_daylight_saving_time(self):
        # In GridLAB-D's EST+5EDT clock this three-hour fault finished
        # four hours after the reported start. Both CSV times have no offset.
        events = self.outages.iloc[1:].assign(Start='2024-11-03 05:00:00', Finish='2024-11-03 08:00:00')
        for tree in self.manualTrees(events):
            self.assertEqual(next(obj for obj in tree.values() if 'clock' in obj)['timezone'], 'UTC0')

    def test_no_manual_outages_in_the_study_period_is_not_a_zero_cost_year(self):
        with self.assertRaisesRegex(ValueError, 'study year'):
            self.manualTrees(self.outages.assign(Start='2020-01-01', Finish='2020-01-02'))

    def test_missing_start_is_not_silently_dropped_by_year_filter(self):
        with self.assertRaisesRegex(ValueError, 'start'):
            self.manualTrees(self.outages.assign(**{'Object Name': '02', 'Start': [None, '2024-12-31']}))

    def test_final_day_of_leap_year_counts_once_across_annual_report_blocks(self):
        with TemporaryDirectory() as directory:
            report = Path(directory) / 'Metrics_Output.csv'
            report.write_text("""Number of customers = 10
Events for year starting at 2024-01-01 00:00:00
Annual Event #,Metric Interval Event #,Starting DateTime (YYYY-MM-DD hh:mm:ss),Ending DateTime (YYYY-MM-DD hh:mm:ss),Object Name,Number customers affected
1,1,2024-12-30 01:00:00,2024-12-30 03:00:00,01,5

SAIFI = 0.5, SAIDI = 1.0
New Annual Interval started at 2024-12-31 00:00:00
1,2,2024-12-31 01:00:00,2024-12-31 03:00:00,02,5
2,3,2025-01-01 01:00:00,2025-01-01 03:00:00,03,5
""")
            customers, events = model._annualEvents(report)
            self.assertEqual(list(events['Object Name']), ['01', '02'])
            self.assertEqual(model.manualOutageStatsOutage(customers, events, 60), (2, 1, 0))

    def test_invalid_report(self):
        with self.assertRaises(ValueError):
            model.manualOutageStatsOutage(0, self.outages, 60)
        with self.assertRaises(ValueError):
            model.manualOutageStatsOutage(10, self.outages.assign(Finish='2024-01-01'), 60)

    def test_distribution_charts_follow_gridlabd_event_parameters(self):
        # Analytical medians for symmetric laws, the exponential rate, and known shape/scale pairs.
        cases = [('UNIFORM', 3, 7, 5), ('NORMAL', 10, 2, 10), ('LOGNORMAL', 1, 2, np.e),
                 ('BETA', 2, 2, .5), ('TRIANGLE', 3, 7, 5), ('GAMMA', 1, 5, 5*np.log(2)),
                 ('WEIBULL', 5, 2, 5*np.sqrt(np.log(2))), ('EXPONENTIAL', 3.858e-7, 0, np.log(2)/3.858e-7)]
        for dist, first, second, median in cases:
            with self.subTest(dist=dist):
                trace = model.distributiongraph(dist, str(first), str(second), 'Failure')
                self.assertEqual(len(trace.x), len(trace.y))
                self.assertTrue(np.isfinite(trace.y).all())
                self.assertAlmostEqual(np.median(trace.x), median)
        pareto = model.distributiongraph('PARETO', 3, 2, 'Restoration')
        self.assertGreater(min(pareto.x), 3)
        np.testing.assert_allclose(pareto.y, 18 / np.asarray(pareto.x)**3)
        bernoulli = model.distributiongraph('BERNOULLI', .25, 0, 'Failure')
        self.assertEqual(list(bernoulli.x), [0, 1])
        self.assertEqual(list(bernoulli.y), [.75, .25])
