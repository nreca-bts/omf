"""Independent checks for the annual customer cost and major-event comparison."""
import json
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from omf.models import outageCost as model
from omf.solvers import geo


def daily(events):
    rows = [(pd.Timestamp(when), pd.Timestamp(when) + pd.Timedelta(minutes=minutes), meters)
            for when, minutes, meters in events]
    return model._dailyOutages(pd.DataFrame(rows, columns=['Start', 'Finish', 'Meters Affected']), 300)


class AnnualOutageTests(unittest.TestCase):
    def test_prior_five_years_only_and_start_day_attribution(self):
        readings = daily([
            ('2017-12-31', 9999, 'a'),  # Outside the window.
            ('2018-02-10', 10, 'a'), ('2018-02-10', 10, 'b'),
            ('2021-04-01', 5, 'b'),  # Exactly five minutes is momentary.
            ('2022-03-01', 40, 'b'), ('2022-03-02', 999, ''),
            ('2023-12-31 23:55', 120, 'a b'), ('2024-01-01', 600, 'b'),
        ])
        out = model._annualReport(readings, readings, 2, {'reportYear': '2023'})
        # Daily SAIDIs of 10 and 20, using sample standard deviation in log space.
        self.assertAlmostEqual(out['threshold'], math.sqrt(200) * 2 ** (2.5 / math.sqrt(2)))
        self.assertEqual(out['positiveDays'], 2)
        self.assertEqual(out['majorDays'], {'2023-12-31': 120})
        self.assertEqual(out['excludingMajorDays']['recorded']['SAIDI'], 0)
        self.assertEqual(out['excludingMajorDays']['recorded']['ASAI'], 1)
        self.assertNotIn('cost', out['allDays']['recorded'])
        json.dumps(out, allow_nan=False)

    def test_equal_threshold_stays_in_both_comparisons(self):
        original = daily([('2020-01-01', 10, 'a b'), ('2020-12-01', 10, 'b a'),
                          ('2021-03-02', 10, 'a b'), ('2021-04-03', 60, 'a b'),
                          ('2021-03-02', 5, 'a b')])
        switched = daily([('2020-01-01', 10, ''), ('2020-12-01', 10, ''),
                          ('2021-03-02', 10, 'a'), ('2021-04-03', 60, ''),
                          ('2021-03-02', 5, 'b')])
        out = model._annualReport(original, switched, 2,
                                  dict(sustainedCost='10', hourlyCost='6', momentaryCost='.50'))
        self.assertEqual(out['year'], 2021)
        self.assertEqual(out['majorDays'], {'2021-04-03': 60})
        self.assertEqual(out['allDays']['recorded']['cost'], 4 * 10 + 140 / 60 * 6 + 1)
        self.assertEqual(out['allDays']['flisr']['cost'], 11.5)
        self.assertEqual(out['allDays']['avoidedCost'], 43.5)
        normal = out['excludingMajorDays']
        self.assertEqual(normal['avoidedCost'], 11.5)
        self.assertEqual(normal['recorded']['SAIFI'], 1)
        self.assertEqual(normal['flisr']['SAIDI'], 5)

    def test_split_interruptions_exactly_at_fractional_threshold(self):
        # 201 + 207 seconds is exactly 6.8 minutes, as on each historical day.
        days = model._dailyOutages(pd.DataFrame({
            'Start': ['2023-01-01 00:00:00', '2023-01-02 00:00:00',
                      '2024-01-01 00:00:00', '2024-01-01 01:00:00'],
            'Finish': ['2023-01-01 00:06:48', '2023-01-02 00:06:48',
                       '2024-01-01 00:03:21', '2024-01-01 01:03:27'],
            'Meters Affected': ['a'] * 4}), 200)
        for cutoff in ('6.8', ''):
            report = model._annualReport(days, days, 1, dict(majorDayThreshold=cutoff, sustainedCost=10))
            self.assertEqual(report['majorDays'], {})
            self.assertEqual(report['excludingMajorDays']['recorded']['cost'], 20)

    def test_threshold_override_and_missing_history(self):
        d = daily([('2024-02-29', 30, 'a')])
        noHistory = model._annualReport(d, d, 1, {})
        self.assertIsNone(noHistory['threshold'])
        self.assertNotIn('excludingMajorDays', noHistory)
        out = model._annualReport(d, d, 1, dict(majorDayThreshold='30', hourlyCost='0'))
        self.assertTrue(out['manual'])
        self.assertEqual(out['majorDays'], {})
        self.assertEqual(out['allDays']['avoidedCost'], 0)
        self.assertEqual(out['allDays'], out['excludingMajorDays'])
        for opts in [dict(hourlyCost='NaN'), dict(sustainedCost='-1'), dict(momentaryCost='inf'),
                     dict(reportYear='2025'), dict(majorDayThreshold='0'), dict(majorDayThreshold='bad')]:
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                model._annualReport(d, d, 1, opts)

    def test_work_and_saved_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp, 'model')
            model.new(str(folder))
            inputs = json.loads((folder / 'allInputData.json').read_text())
            inputs.update(hourlyCost='8', sustainedCost='5', majorDayThreshold='15')
            (folder / inputs['outageDataFileName']).write_text(
                'Start,Finish,Meters Affected\n2024-04-01 00:00:00,2024-04-01 01:00:00,001 002\n')
            inputs['numberOfCustomers'] = '2'
            with patch.object(geo, 'omdGeoJson', return_value={'features': []}):
                result = model.work(str(folder), inputs)
        def render():
            return model.template.render(allInputDataDict=inputs, allOutputDataDict=result, modelStatus='finished')
        page = render()
        self.assertIn('$26.00', page)
        self.assertIn('2024-04-01', page)
        self.assertIn('Without major events', page)
        del result['reliability']['annual']
        self.assertNotIn('id="annualOutages"', render())
        result['reliability'] = None
        self.assertNotIn('id="annualOutages"', render())
