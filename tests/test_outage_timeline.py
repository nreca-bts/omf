import json
import unittest

import pandas as pd

from omf.models import outageCost


class OutageTimelineTests(unittest.TestCase):
    def timeline(self, rows):
        outages = pd.DataFrame(rows, columns=['Start', 'Finish'])
        return json.loads(outageCost.plotlyJson(outageCost._timeline(outages)))

    def test_leap_year_stacks_both_outages_on_day_366(self):
        chart = self.timeline([
            ('2024-01-01 00:00:00', '2024-01-01 00:01:00'),
            ('2024-12-30 23:59:00', '2024-12-31 00:01:00'),
            ('2024-12-31 12:00:00', '2024-12-31 12:01:30'),
        ])
        self.assertEqual(chart['layout']['barmode'], 'stack')
        first, second = chart['data']
        self.assertEqual(first['x'], list(range(1, 367)))
        self.assertEqual([first['y'][0], second['y'][0]], [60, 0])
        self.assertEqual([first['y'][-1], second['y'][-1]], [120, 90])

    def test_non_leap_and_empty_timelines(self):
        chart = self.timeline([('2023-12-31 10:00:00', '2023-12-31 10:05:00')])
        self.assertEqual(chart['data'][0]['x'][-1], 365)
        self.assertEqual(sum(chart['data'][0]['y']), 300)
        self.assertEqual(self.timeline([])['data'], [])
        self.assertIsNone(outageCost._timeline(pd.DataFrame()))

    def test_bad_times_without_meter_data_cannot_make_negative_bars(self):
        for finish in ('', '2024-12-01 00:00:00'):
            with self.subTest(finish=finish), self.assertRaisesRegex(ValueError, 'finish at or after'):
                self.timeline([('2024-12-01 01:00:00', finish)])
