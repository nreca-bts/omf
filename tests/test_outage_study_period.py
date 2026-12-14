"""outageCost study period: quiet years, partial-year files, excluded outages and saved studies."""
import json
import math
import statistics
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from omf.models import outageCost as model
from omf.solvers import geo


def outages(rows):
    """Rows of (start, minutes, meters) as the model reads them from a CSV file."""
    return pd.DataFrame([(str(pd.Timestamp(start)), str(pd.Timestamp(start) + pd.Timedelta(minutes=minutes)), meters)
        for start, minutes, meters in rows], columns=['Start', 'Finish', 'Meters Affected'])


def threshold(dailySaidi):
    """IEEE 1366 2.5 beta threshold, computed independently of the model."""
    logs = [math.log(value) for value in dailySaidi]
    return math.exp(statistics.mean(logs) + 2.5 * statistics.stdev(logs))


def run(rows, inputs, customers='2'):
    """Run work() on a small outage file in a fresh copy of the default study."""
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp, 'model')
        model.new(str(folder))
        saved = json.loads((folder / 'allInputData.json').read_text())
        saved.update(numberOfCustomers=customers, **inputs)
        outages(rows).to_csv(folder / saved['outageDataFileName'], index=False)
        with patch.object(geo, 'omdGeoJson', return_value={'features': []}):
            return saved, model.work(str(folder), saved)


class StudyPeriodTests(unittest.TestCase):
    def test_quiet_year_counts_in_the_default_period(self):
        # 2021 has no outages. The default period is 2020-01-01 through 2022-12-31.
        rows = [('2020-03-01 00:00:00', 60, 'a'), ('2022-03-01 00:00:00', 30, 'a b')]
        self.assertEqual(model.stats(outages(rows), 300, 2), (20, 0.5, 40, round(1 - 120 / (2 * 1096 * 1440), 5), 0))
        _, out = run(rows, {})
        period = out['reliability']['period']
        self.assertEqual((period['start'], period['end'], period['years'], period['default']),
            ('2020-01-01', '2022-12-31', 3, True))
        self.assertEqual(out['reliability']['baseline']['SAIDI'], 20)
        self.assertEqual(out['reliability']['annual']['historyYears'], [2020, 2021])
        self.assertIn('Study period 2020-01-01 to 2022-12-31 (1096 days, 3 years)', out['statsHtml'])

    def test_partial_year_file_with_an_explicit_period(self):
        rows = [('2024-02-01 00:00:00', 60, 'a'), ('2024-06-30 23:00:00', 30, 'a b')]
        _, default = run(rows, {})
        self.assertEqual(default['reliability']['baseline']['SAIDI'], 60)
        saved, out = run(rows, dict(studyStart='2024-01-01', studyEnd='2024-06-30', sustainedCost='10'))
        reliability = out['reliability']
        # January through June 2024 is 182 of the year's 366 days.
        self.assertAlmostEqual(reliability['period']['years'], 182 / 366)
        self.assertEqual(reliability['baseline']['SAIDI'], round(120 / 2 / (182 / 366), 5))
        self.assertEqual(reliability['baseline']['ASAI'], round(1 - 120 / (2 * 182 * 1440), 5))
        self.assertFalse(reliability['period']['default'])
        annual = reliability['annual']
        self.assertEqual((annual['year'], annual['reportDays'], annual['yearDays']), (2024, 182, 366))
        # The annual rates and the all-period rates use the same denominator.
        self.assertEqual(annual['allDays']['recorded']['SAIDI'], reliability['baseline']['SAIDI'])
        self.assertEqual(annual['allDays']['recorded']['cost'], 30)
        page = model.template.render(allInputDataDict=saved, allOutputDataDict=out, modelStatus='finished')
        self.assertIn('covers 182 of the 366 days in 2024', page)
        self.assertIn('value="2024-06-30"', page)

    def test_outages_outside_the_period_are_excluded_and_counted(self):
        rows = [('2023-12-31 23:00:00', 600, 'a b'), ('2024-01-02 00:00:00', 60, 'a'),
            ('2024-12-31 23:59:00', 60, 'b'), ('2025-01-01 00:00:00', 600, 'a')]
        _, out = run(rows, dict(studyStart='2024-01-01', studyEnd='2024-12-31'))
        reliability = out['reliability']
        self.assertEqual((reliability['period']['included'], reliability['period']['excluded']), (2, 2))
        # An outage that starts on the last day keeps all of its minutes.
        self.assertEqual(reliability['baseline']['SAIDI'], 60)
        self.assertIn('because they start outside it: 2.', out['statsHtml'])
        # With no outages inside the period, every index is zero.
        _, empty = run(rows, dict(studyStart='2022-01-01', studyEnd='2022-12-31'))
        self.assertEqual(empty['reliability']['baseline'], dict(SAIDI=0, SAIFI=0, CAIDI=0, ASAI=1, MAIFI=0))
        self.assertEqual(empty['reliability']['period']['excluded'], 4)

    def test_times_with_utc_offsets_use_their_clock_time(self):
        # The model accepted ISO times with offsets before the study period existed.
        rows = [('2023-12-31 23:30:00', 60, 'a'), ('2024-06-01 00:00:00', 30, 'a b')]
        plain = outages(rows)
        for offset in ('Z', '-05:00'):
            with self.subTest(offset=offset):
                zoned = plain.assign(Start=plain.Start.str.replace(' ', 'T') + offset,
                    Finish=plain.Finish.str.replace(' ', 'T') + offset)
                period = (pd.Timestamp('2024-01-01'), pd.Timestamp('2025-01-01'))
                self.assertEqual(model.stats(zoned, 300, 2, period), model.stats(plain, 300, 2, period))
                self.assertEqual(model.stats(zoned, 300, 2), model.stats(plain, 300, 2))
                days = model._dailyOutages(zoned, 300)
                self.assertEqual(list(days.index), [pd.Timestamp('2023-12-31'), pd.Timestamp('2024-06-01')])
                self.assertEqual(model._annualReport(days, days, 2, {})['allDays']['recorded']['sustained'], 2)
        _, out = run(rows, dict(studyStart='2024-01-01'))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp, 'model')
            model.new(str(folder))
            saved = json.loads((folder / 'allInputData.json').read_text())
            saved.update(numberOfCustomers='2', studyStart='2024-01-01')
            zoned = outages(rows)
            zoned = zoned.assign(Start=zoned.Start + '+00:00', Finish=zoned.Finish + '+00:00')
            zoned.to_csv(folder / saved['outageDataFileName'], index=False)
            with patch.object(geo, 'omdGeoJson', return_value={'features': []}):
                zonedOut = model.work(str(folder), saved)
        self.assertEqual(zonedOut['reliability'], out['reliability'])
        self.assertEqual(out['reliability']['period']['excluded'], 1)

    def test_invalid_periods(self):
        starts = pd.Series(pd.to_datetime(['2024-05-01']))
        self.assertEqual(model._studyPeriod(starts, dict(studyStart='2024-05-01', studyEnd='2024-05-01')),
            (pd.Timestamp('2024-05-01'), pd.Timestamp('2024-05-02')))
        for inputs in [dict(studyStart='2024-05-02', studyEnd='2024-05-01'), dict(studyStart='2025-01-01'),
                dict(studyEnd='2023-12-31'), dict(studyStart='2024-02-30'), dict(studyEnd='05/01/2024'),
                dict(studyStart='2024-1-1')]:
            with self.subTest(inputs=inputs), self.assertRaises(ValueError):
                model._studyPeriod(starts, inputs)
        days = model._dailyOutages(outages([('2024-05-01', 60, 'a')]), 300)
        period = model._studyPeriod(starts, dict(studyStart='2023-07-01'))
        self.assertEqual(model._annualReport(days, days, 1, {}, period)['year'], 2024)
        self.assertEqual(model._annualReport(days, days, 1, dict(reportYear='2023'), period)['year'], 2023)
        with self.assertRaisesRegex(ValueError, '2023 to 2024'):
            model._annualReport(days, days, 1, dict(reportYear='2022'), period)

    def test_major_event_history_uses_the_same_period(self):
        # Daily SAIDI of 10 (2018), 20 (2021) and 15 (2022) in the five years before 2023.
        rows = [('2018-02-10', 20, 'a'), ('2021-04-01', 40, 'a'), ('2022-03-01', 30, 'a'),
            ('2023-05-01', 10, 'a'), ('2023-12-31 23:55', 120, 'a b')]
        _, whole = run(rows, {})
        annual = whole['reliability']['annual']
        self.assertAlmostEqual(annual['threshold'], threshold([10, 20, 15]))
        self.assertEqual((annual['historyYears'], annual['provisional']), ([2018, 2019, 2020, 2021, 2022], False))
        # Starting the study in 2019 drops the 2018 day from the history as well as from the indices.
        _, later = run(rows, dict(studyStart='2019-01-01'))
        annual = later['reliability']['annual']
        self.assertAlmostEqual(annual['threshold'], threshold([20, 15]))
        self.assertEqual((annual['positiveDays'], annual['historyYears'], annual['provisional']),
            (2, [2019, 2020, 2021, 2022], True))
        self.assertEqual(annual['majorDays'], {'2023-12-31': 120})
        self.assertEqual(later['reliability']['period']['excluded'], 1)
        self.assertEqual(later['reliability']['baseline']['SAIDI'], round((40 + 30 + 10 + 240) / 2 / 5, 5))
        # A quiet history year inside the period counts as a represented year.
        days = model._dailyOutages(outages(rows[1:]), 300)
        starts = pd.Series(pd.to_datetime(['2018-01-01', '2023-12-31']))
        report = model._annualReport(days, days, 2, {}, model._studyPeriod(starts, {}))
        self.assertEqual((report['historyYears'], report['provisional']), ([2018, 2019, 2020, 2021, 2022], False))
        self.assertAlmostEqual(report['threshold'], threshold([20, 15]))

    def test_saved_study_without_the_new_inputs(self):
        rows = [('2020-03-01 00:00:00', 60, 'a'), ('2022-03-01 00:00:00', 30, 'a b')]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp, 'model')
            model.new(str(folder))
            saved = json.loads((folder / 'allInputData.json').read_text())
            for key in [key for key in saved if key.startswith(('study', 'ice')) or key == 'costMethod']:
                del saved[key]
            saved.update(numberOfCustomers='2', sustainedCost='5')
            outages(rows).to_csv(folder / saved['outageDataFileName'], index=False)
            with patch.object(geo, 'omdGeoJson', return_value={'features': []}):
                out = model.work(str(folder), saved)
        self.assertTrue(out['reliability']['period']['default'])
        self.assertEqual(out['reliability']['annual']['costMethod'], 'flat')
        self.assertEqual(out['reliability']['annual']['allDays']['recorded']['cost'], 10)
        page = model.template.render(allInputDataDict=saved, allOutputDataDict=out, modelStatus='finished')
        self.assertRegex(page, r'name="studyStart"[^>]*value=""')
        self.assertIn('<option value="flat">Flat rates</option>', page)
        self.assertNotIn('<option value="ice" selected', page)
        # Outputs saved before this change have no period, report days or cost method.
        for key in ('reportDays', 'yearDays', 'provisional', 'costMethod'):
            del out['reliability']['annual'][key]
        del out['reliability']['period']
        page = model.template.render(allInputDataDict=saved, allOutputDataDict=out, modelStatus='finished')
        self.assertIn('Estimated costs use your rates.', page)
        self.assertNotIn('of the 366 days', page)

    def test_default_example_numbers_are_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp, 'model')
            model.new(str(folder))
            saved = json.loads((folder / 'allInputData.json').read_text())
            with patch.object(geo, 'omdGeoJson', return_value={'features': []}):
                out = model.work(str(folder), saved)
        reliability = out['reliability']
        # The values in the model documentation, from the code before the study period existed.
        self.assertEqual(reliability['baseline'], dict(SAIDI=125.91146, SAIFI=1.89062, CAIDI=66.5978, ASAI=0.99976, MAIFI=106.45833))
        self.assertEqual(reliability['flisr'], dict(SAIDI=109.36458, SAIFI=1.32292, CAIDI=82.66929, ASAI=0.99979, MAIFI=51.18229))
        self.assertEqual(reliability['period'], dict(start='2000-01-01', end='2000-12-31', days=366, years=1,
            default=True, included=1073, excluded=0))
        annual = reliability['annual']
        self.assertEqual((annual['year'], annual['historyYears'], annual['threshold'], annual['priced']), (2000, [], None, False))
        self.assertEqual(annual['allDays']['recorded']['sustained'], 363)
        self.assertEqual(annual['allDays']['flisr']['customerHours'], 349.96666666666664)


if __name__ == '__main__':
    unittest.main()
