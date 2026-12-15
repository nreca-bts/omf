import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from omf.models import outageCost
from omf.solvers import flisr


class OutageReliabilityTests(unittest.TestCase):
    def test_annual_indices_and_threshold(self):
        outages = pd.DataFrame([
            ('2023-01-01 00:00:00', '2023-01-01 01:00:00', 'a b'),
            ('2024-12-31 12:00:00', '2024-12-31 12:05:00', 'c'),
            ('2024-03-01 00:00:00', '2024-03-01 01:00:00', None),
        ], columns=['Start', 'Finish', 'Meters Affected'])
        self.assertEqual(outageCost.stats(outages, 300, 100), (0.6, 0.01, 60, 1, 0.005))
        self.assertEqual(outageCost.stats(outages, 299.9, 100), (0.625, 0.015, 41.66667, 1, 0))
        # Rounding SAIFI to zero must not change CAIDI.
        self.assertEqual(outageCost.stats(outages.iloc[:1], 300, 1_000_000), (0.00012, 0, 60, 1, 0))
        self.assertEqual(outageCost.stats(outages.iloc[1:], 300, 100), (0, 0, 0, 1, 0.01))

    def test_leap_year_availability_and_invalid_inputs(self):
        outages = pd.DataFrame([{'Start': '2024-01-01', 'Finish': '2024-07-02', 'Meters Affected': 3}])
        self.assertEqual(outageCost.stats(outages, 1, 1), (263520, 1, 263520, 0.5, 0))
        for threshold, customers in [(-1, 1), (1, 0), (1, 1.5)]:
            with self.assertRaises(ValueError):
                outageCost.stats(outages, threshold, customers)
        with self.assertRaises(ValueError):
            outageCost.stats(outages.assign(Finish='2023-07-02'), 1, 1)

    def test_restoration_requires_isolation_and_keeps_unknown_meters(self):
        tree = {
            '1': {'object': 'node', 'name': 'source', 'bustype': 'SWING'},
            '2': {'object': 'switch', 'name': 'r1', 'from': 'source', 'to': 'a'},
            '3': {'object': 'overhead_line', 'name': '001', 'from': 'a', 'to': 'b'},
            '4': {'object': 'recloser', 'name': 'r2', 'from': 'b', 'to': '002'},
            '5': {'object': 'overhead_line', 'name': 'stub', 'from': '002', 'to': 'load'},
            '6': {'object': 'overhead_line', 'name': 'direct', 'from': 'source', 'to': '003'},
            '7': {'object': 'switch', 'name': 'open', 'from': '003', 'to': 'b', 'status': 'OPEN'},
            '8': {'object': 'node', 'name': 'b', 'bustype': 'PQ'},
        }
        events = pd.DataFrame({
            'Object Name': ['001', '001', 'direct', 'missing', '001'],
            'Meters Affected': ['002 a unknown', 'load', '003', '002', None],
        })
        with tempfile.TemporaryDirectory() as directory:
            feeder = Path(directory) / 'feeder.omd'
            feeder.write_text(json.dumps({'tree': tree}))
            ties = Path(directory) / 'ties.csv'
            ties.write_text('name,phases,from,to,object\n000,ABC,003,a,switch\n001,ABC,003,002,switch\n')
            with patch.object(flisr, 'switchingPlan', wraps=flisr.switchingPlan) as plan:
                after, coverage = outageCost._afterFlisr(events, feeder, ties)
                self.assertEqual(plan.call_count, 3)
        self.assertEqual(after['Meters Affected'].tolist(), ['a unknown', '', '003', '002', ''])
        self.assertEqual(events.iloc[0]['Meters Affected'], '002 a unknown')
        self.assertEqual(coverage, dict(isolated=2, unmatched=1, notIsolated=1, noMeters=1))

    def test_restored_numbered_meter_can_be_reported_by_name_or_id(self):
        tree = {
            '1': {'object': 'node:1', 'name': 's', 'bustype': 'SWING'},
            '2': {'object': 'switch', 'name': 'cut', 'from': 'node:1', 'to': 'a'},
            '3': {'object': 'overhead_line:3', 'name': 'branch', 'from': 'a', 'to': 'b'},
            '4': {'object': 'switch', 'name': 'cut2', 'from': 'b', 'to': 'home'},
            '5': {'object': 'meter:5', 'name': 'customer', 'parent': 'home', 'phases': 'AN'},
            '6': {'object': 'meter:6', 'name': 'neighbor', 'parent': 'home', 'phases': 'BN'},
        }
        events = pd.DataFrame({'Object Name': ['branch', 'overhead_line:3'],
                               'Meters Affected': ['meter:5 meter:6', 'customer neighbor']})
        with tempfile.TemporaryDirectory() as directory:
            feeder = Path(directory, 'feeder.omd')
            feeder.write_text(json.dumps({'tree': tree}))
            ties = Path(directory, 'ties.csv')
            ties.write_text('name,phases,from,to,object\ntie,AN,node:1,home,switch\n')
            after, coverage = outageCost._afterFlisr(events, feeder, ties)
        self.assertEqual(after['Meters Affected'].tolist(), ['meter:6', 'neighbor'])
        self.assertEqual(coverage['isolated'], 2)
