"""Check the CalTRACK daily and hourly M&V model against synthetic data with known answers."""
import json
import math
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd
from scipy import stats

from omf.models import __neoMetaModel__, measurementVerification as mv
from omf.solvers import weather


MU, BETA_H, HEAT_F, BETA_C, COOL_F = 300.0, 6.0, 54, 10.0, 69
SAVINGS = 0.15


def daily_temperature(days, seed=1):
    rng = np.random.default_rng(seed)
    d = np.arange(days)
    return 52 + 25 * np.sin(2 * np.pi * (d - 110) / 365.25) + rng.normal(0, 6, days)


def daily_usage(T, noise, seed=2):
    rng = np.random.default_rng(seed)
    signal = MU + BETA_H * np.maximum(HEAT_F - T, 0) + BETA_C * np.maximum(T - COOL_F, 0)
    return signal + rng.normal(0, noise, len(T))


def write_series(path, index, values, header='timestamp,value', fmt='%Y-%m-%d'):
    lines = [header] + [f'{t.strftime(fmt)},{"" if v is None or (isinstance(v, float) and math.isnan(v)) else v}'
                        for t, v in zip(index, values)]
    Path(path).write_text('\n'.join(lines) + '\n')


class StudyFolder:
    """A model folder with meter and temperature files and the form's inputs."""

    def __init__(self, test):
        self.folder = tempfile.TemporaryDirectory()
        test.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)
        self.inputs = {'modelType': mv.modelName, 'meterDataFileName': 'input_meter.csv',
                       'temperatureDataFileName': 'input_temperature.csv', 'temperatureSource': 'csv',
                       'temperatureUnits': 'F', 'timeZone': 'America/Chicago', 'method': 'caltrackDaily',
                       'baselineStart': '2022-01-01', 'baselineEnd': '2022-12-31',
                       'reportingStart': '2023-01-01', 'reportingEnd': '2023-12-31', 'confidenceLevel': '90'}

    def daily(self, noise=4.0, missing=(), savings=SAVINGS):
        days = pd.date_range('2022-01-01', '2023-12-31', freq='D')
        T = daily_temperature(len(days))
        counterfactual = daily_usage(T, noise)
        actual = np.where(days >= pd.Timestamp('2023-01-01'), (1 - savings) * counterfactual, counterfactual)
        actual = [math.nan if i in missing else round(v, 4) for i, v in enumerate(actual)]
        write_series(self.path / 'input_meter.csv', days, actual, 'date,kWh')
        write_series(self.path / 'input_temperature.csv', days, np.round(T, 3), 'date,temperature_F')
        reporting = days >= pd.Timestamp('2023-01-01')
        return counterfactual[reporting], np.asarray(actual)[reporting]

    def run(self, **changes):
        return mv.work(str(self.path), dict(self.inputs, **changes))


def hourly_data(start='2022-01-01', end='2023-12-31 23:00', savings=0.10, seed=3):
    """Noise-free hourly use that a TOWT model can represent: a time-of-week profile and temperature slopes
    with kinks at the 55 F and 65 F bin endpoints, steeper when the building is occupied."""
    hours = pd.date_range(start, end, freq='h')
    rng = np.random.default_rng(seed)
    day = (hours - hours[0]) / pd.Timedelta(days=1)
    T = np.asarray(52 + 25 * np.sin(2 * np.pi * (day - 110) / 365.25) + 8 * np.sin(2 * np.pi * (hours.hour - 9) / 24)
                   + rng.normal(0, 2, len(hours)))
    occupied = (hours.dayofweek < 5) & (hours.hour >= 8) & (hours.hour < 18)
    use = np.where(occupied, 20.0, 8.0) + np.where(occupied, 0.4, 0.2) * np.maximum(55 - T, 0) \
        + np.where(occupied, 0.6, 0.3) * np.maximum(T - 65, 0)
    actual = np.where(hours >= pd.Timestamp('2023-01-01'), (1 - savings) * use, use)
    return hours, T, use, actual


class DailyMethodTests(unittest.TestCase):
    def test_fit_recovers_known_coefficients_and_balance_points(self):
        T = daily_temperature(365)
        model = mv.fitDaily(T, daily_usage(T, noise=4.0))
        self.assertEqual(model['type'], 'hdd_cdd')
        self.assertEqual((model['heatingBalancePointF'], model['coolingBalancePointF']), (HEAT_F, COOL_F))
        mu, beta_h, beta_c = model['beta']
        self.assertAlmostEqual(mu, MU, delta=0.02 * MU)
        self.assertAlmostEqual(beta_h, BETA_H, delta=0.05 * BETA_H)
        self.assertAlmostEqual(beta_c, BETA_C, delta=0.05 * BETA_C)
        self.assertGreater(model['candidates']['qualified'], 100)

    def test_savings_match_a_known_savings_step(self):
        study = StudyFolder(self)
        counterfactual, actual = study.daily()
        out = study.run()
        truth = counterfactual.sum() - actual.sum()
        reporting = out['reporting']
        self.assertEqual(out['model']['type'], 'hdd_cdd')
        self.assertEqual(reporting['intervals'], 365)
        self.assertAlmostEqual(reporting['avoided'], truth, delta=0.01 * truth)
        self.assertAlmostEqual(reporting['fraction'], SAVINGS, delta=0.005)
        self.assertLess(abs(reporting['avoided'] - truth), reporting['band'])
        self.assertAlmostEqual(sum(row['avoided'] for row in out['monthly']), reporting['avoided'], places=6)
        self.assertEqual(len(out['monthly']), 12)
        self.assertTrue(all(t['pass'] for t in out['thresholds']))
        self.assertAlmostEqual(out['fit']['nmbe'], 0, places=9)
        rows = (study.path / 'output_reporting.csv').read_text().splitlines()
        self.assertEqual(rows[0], 'date,metered_kWh,temperature_F,counterfactual_kWh,avoided_kWh')
        self.assertEqual(len(rows), 366)

    def test_simpler_models_win_when_weather_does_not_explain_use(self):
        T = daily_temperature(365)
        rng = np.random.default_rng(5)
        heating = MU + BETA_H * np.maximum(HEAT_F - T, 0) + rng.normal(0, 4, len(T))
        model = mv.fitDaily(T, heating)
        self.assertEqual((model['type'], model['heatingBalancePointF']), ('hdd_only', HEAT_F))
        flat = mv.fitDaily(T, MU + rng.normal(0, 4, len(T)))
        self.assertLess(flat['r2adj'], 0.05)
        # Constant use: every qualified candidate ties at adjusted R-squared 0, and the tie keeps the intercept-only model.
        constant = mv.fitDaily(T, np.full(len(T), MU))
        self.assertEqual((constant['type'], constant['r2adj']), ('intercept_only', 0.0))
        self.assertGreater(constant['candidates']['qualified'], 1)

    def test_negative_coefficients_disqualify_a_candidate(self):
        T = daily_temperature(365)
        rng = np.random.default_rng(6)
        # Use falls as it gets hotter: every cooling candidate has a negative slope.
        model = mv.fitDaily(T, MU - 4 * np.maximum(T - 65, 0) + rng.normal(0, 3, len(T)))
        self.assertNotIn('beta_cdd', model['names'])
        self.assertTrue((model['beta'] >= 0).all())
        self.assertGreater(model['candidates']['disqualified'], 0)
        # A negative intercept disqualifies too (CalTRACK 3.4.3.2.3): the true 51 F cooling model has intercept -30.
        model = mv.fitDaily(T, -30 + 5 * np.maximum(T - 51, 0) + rng.normal(0, 1, len(T)))
        self.assertNotEqual(model['coolingBalancePointF'], 51)
        self.assertGreaterEqual(model['beta'][0], 0)

    def test_p_value_screen_is_off_by_default_but_available(self):
        T = daily_temperature(365)
        rng = np.random.default_rng(7)
        weak = MU + 0.3 * np.maximum(HEAT_F - T, 0) + rng.normal(0, 30, len(T))
        # Without a screen the weak heating slope (p about 0.006) is kept; a 0.001 screen leaves only the intercept.
        default = mv.fitDaily(T, weak)
        self.assertEqual(default['type'], 'hdd_only')
        self.assertGreater(default['p'][1], 0.001)
        self.assertEqual(mv.fitDaily(T, weak, maxPValue=0.001)['type'], 'intercept_only')

    def test_hourly_meter_days_need_half_their_hours(self):
        hours = pd.date_range('2022-01-01', periods=48, freq='h')
        values = pd.Series(2.0, index=hours)
        values.iloc[12:24] = np.nan  # Day one keeps 12 of 24 hours.
        values.iloc[24 + 11:48] = np.nan  # Day two keeps 11.
        daily = mv._dailyFromHourly(values, total=True)
        self.assertEqual(daily.iloc[0], 48.0)
        self.assertTrue(math.isnan(daily.iloc[1]))

    def test_short_baseline_is_refused(self):
        study = StudyFolder(self)
        study.daily()
        with self.assertRaisesRegex(ValueError, r'300 days.*365 days.*CalTRACK 2\.2\.1\.1'):
            study.run(baselineStart='2022-03-07')

    def test_baseline_may_miss_37_days_but_not_38(self):
        study = StudyFolder(self)
        study.daily(missing=set(range(100, 137)))
        self.assertEqual(study.run()['sufficiency']['missing'], 37)
        study.daily(missing=set(range(100, 138)))
        with self.assertRaisesRegex(ValueError, r'missing 38 of 365 days \(38 without meter data.*no more than 37'):
            study.run()

    def test_zero_readings_count_as_missing(self):
        study = StudyFolder(self)
        study.daily()
        lines = (study.path / 'input_meter.csv').read_text().splitlines()
        lines[10] = lines[10].split(',')[0] + ',0'
        (study.path / 'input_meter.csv').write_text('\n'.join(lines))
        self.assertEqual(study.run()['sufficiency']['missingMeter'], 1)

    def test_reporting_period_ends_with_the_meter_data(self):
        study = StudyFolder(self)
        study.daily()
        full = study.run()
        # A far-off end date stops at the last reading instead of sizing every series to it.
        clipped = study.run(reportingEnd='9999-12-31')
        self.assertEqual((clipped['reporting']['end'], clipped['reporting']['days']), ('2023-12-31', 365))
        self.assertEqual(len(clipped['chart']['dates']), len(full['chart']['dates']))
        self.assertAlmostEqual(clipped['reporting']['avoided'], full['reporting']['avoided'], places=6)
        self.assertTrue(any('end on 2023-12-31' in warning for warning in clipped['warnings']))
        with self.assertRaisesRegex(ValueError, 'no readings on or after the reporting start, 2024-01-01'):
            study.run(reportingStart='2024-01-01', reportingEnd='2024-06-30')

    def test_longer_baseline_uses_the_last_365_days(self):
        study = StudyFolder(self)
        study.daily()
        out = study.run(baselineEnd='2023-03-31', reportingStart='2023-04-01', baselineStart='2022-01-01')
        self.assertEqual(out['sufficiency']['start'], '2022-04-01')
        self.assertTrue(any('last 365' in warning for warning in out['warnings']))


class UncertaintyTests(unittest.TestCase):
    def test_daily_and_hourly_formulas(self):
        fit = {'cvrmse': 0.2, 'n': 365, 'nPrime': 200.0}
        months, q, counterfactual, avoided = 12.0, 365, 100000.0, 15000.0
        t = stats.t.ppf(0.95, 363)
        factor = -0.00024 * months ** 2 + 0.03535 * months + 1.00286
        expected = t * factor * 0.2 * math.sqrt(365 / 200 * (1 + 2 / 200) / q) * counterfactual
        band, fsu = mv.savingsUncertainty(fit, 363, counterfactual, avoided, q, months, 0.9, 'caltrackDaily')
        self.assertAlmostEqual(band, expected, places=6)
        self.assertAlmostEqual(fsu, expected / avoided, places=12)
        band, _ = mv.savingsUncertainty(fit, 363, counterfactual, avoided, q, months, 0.9, 'caltrackHourly')
        self.assertAlmostEqual(band, expected / factor * 1.26, places=6)

    def test_effective_sample_size_ignores_negative_autocorrelation(self):
        alternating = np.array([1.0, -1.0] * 50)
        fit = mv.fitStatistics(alternating + 10, np.full(100, 10.0), 0, alternating)
        self.assertLess(fit['rho'], -0.9)
        self.assertEqual(fit['nPrime'], 100)


class HourlyMethodTests(unittest.TestCase):
    def test_towt_features_match_the_caltrack_table(self):
        # CalTRACK 3.9.2.
        table = {20: [20, 0, 0, 0, 0, 0, 0], 40: [30, 10, 0, 0, 0, 0, 0], 50: [30, 15, 5, 0, 0, 0, 0],
                 60: [30, 15, 10, 5, 0, 0, 0], 70: [30, 15, 10, 10, 5, 0, 0], 80: [30, 15, 10, 10, 10, 5, 0],
                 100: [30, 15, 10, 10, 10, 15, 10]}
        features = mv._towtFeatures(np.array(list(table), dtype=float), mv.TOWT_BIN_ENDPOINTS_F)
        np.testing.assert_allclose(features, np.array(list(table.values()), dtype=float))

    def test_sparse_temperature_bins_merge_from_the_outside_in(self):
        T = np.linspace(50, 70, 500)
        self.assertEqual(mv._towtBins(T), [55, 65])
        self.assertEqual(mv._towtBins(np.linspace(0, 100, 5000)), list(mv.TOWT_BIN_ENDPOINTS_F))

    def run_hourly(self, hours, T, actual, **changes):
        study = StudyFolder(self)
        write_series(study.path / 'input_meter.csv', hours, np.round(actual, 5), 'timestamp,kWh', '%Y-%m-%d %H:%M')
        write_series(study.path / 'input_temperature.csv', hours, np.round(T, 4), 'timestamp,temperature_F', '%Y-%m-%d %H:%M')
        return study, study.run(method='caltrackHourly', **changes)

    def test_towt_recovers_known_savings(self):
        hours, T, use, actual = hourly_data()
        _, out = self.run_hourly(hours, T, actual)
        reporting = hours >= pd.Timestamp('2023-01-01')
        truth = use[reporting].sum() - actual[reporting].sum()
        self.assertEqual(out['reporting']['intervals'], int(reporting.sum()))
        self.assertAlmostEqual(out['reporting']['avoided'], truth, delta=0.01 * truth)
        self.assertGreater(out['fit']['r2'], 0.99)
        self.assertEqual(len(out['model']['months']), 12)
        # 50 hours a week are occupied. A few more can be marked occupied when the degree-hour model underpredicts them.
        self.assertTrue(all(50 <= month['occupiedHours'] <= 56 for month in out['model']['months']))

    def test_temperature_gaps_up_to_six_hours_are_interpolated(self):
        hours, T, _, actual = hourly_data()
        T = T.copy()
        T[1000:1005] = np.nan  # 5 hours: interpolated.
        T[2000:2008] = np.nan  # 8 hours: left missing.
        _, out = self.run_hourly(hours, T, actual)
        self.assertEqual(out['sufficiency']['missingTemperature'], 8)

    def test_months_without_enough_baseline_hours_are_refused(self):
        hours, T, _, actual = hourly_data()
        actual = actual.copy()
        actual[(hours.month == 4) & (hours.year == 2022) & (hours.day <= 4)] = np.nan
        with self.assertRaisesRegex(ValueError, r'90% or fewer of the hours in April.*CalTRACK 2\.2\.1\.2'):
            self.run_hourly(hours, T, actual)
        # A reporting period that needs no April model still runs.
        _, out = self.run_hourly(hours, T, actual, reportingStart='2023-07-01', reportingEnd='2023-08-31')
        self.assertEqual([m['month'] for m in out['model']['months']], ['Jul', 'Aug'])

    def test_extreme_hourly_readings_are_flagged(self):
        hours, T, _, actual = hourly_data()
        _, out = self.run_hourly(hours, T, actual)
        self.assertFalse(any('interquartile' in warning for warning in out['warnings']))
        actual = actual.copy()
        actual[[100, 2000, 5000]] = 500.0  # Baseline hours far above the rest: CalTRACK 2.3.6.
        actual[9000] = 500.0  # A reporting hour is not part of the baseline check.
        _, out = self.run_hourly(hours, T, actual)
        self.assertIn('3 baseline hours use more than the median plus three interquartile ranges. Review them (CalTRACK 2.3.6).',
                      out['warnings'])

    def test_reporting_temperatures_beyond_the_baseline_range_are_flagged(self):
        hours, T, _, actual = hourly_data()
        _, out = self.run_hourly(hours, T, actual)
        self.assertFalse(any('3.7.5.2' in warning for warning in out['warnings']))
        T = T.copy()
        baseline = hours < pd.Timestamp('2023-01-01')
        span = T[baseline].max() - T[baseline].min()
        T[hours == pd.Timestamp('2023-07-20 15:00')] = T[baseline].max() + 0.11 * span
        _, out = self.run_hourly(hours, T, actual)
        self.assertTrue(any('CalTRACK 3.7.5.2' in warning for warning in out['warnings']))

    def test_hourly_method_needs_hourly_data(self):
        study = StudyFolder(self)
        study.daily()
        with self.assertRaisesRegex(ValueError, 'needs hourly meter and temperature data'):
            study.run(method='caltrackHourly')


class InputTests(unittest.TestCase):
    def test_file_names_must_be_plain_csv_files_in_the_folder(self):
        study = StudyFolder(self)
        study.daily()
        for name in ('../input_meter.csv', 'input_meter.txt', 'output_reporting.csv', 'missing.csv', ''):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'meter CSV'):
                study.run(meterDataFileName=name)
        (study.path / 'link.csv').symlink_to(study.path / 'input_meter.csv')
        with self.assertRaisesRegex(ValueError, 'meter CSV'):
            study.run(meterDataFileName='link.csv')

    def test_file_contents_are_checked(self):
        study = StudyFolder(self)
        study.daily()
        meter = study.path / 'input_meter.csv'
        good = meter.read_text().splitlines()
        cases = [
            (good[:3] + ['2022-01-03,lots'] + good[4:], r'meter file, line 4: "lots" is not a number'),
            (good[:3] + ['2022-02-30,5'] + good[4:], r'meter file, line 4: "2022-02-30" is not a date'),
            (good[:1], 'needs a row for each timestamp'),
            (['timestamp,kWh'] + [f'2022-01-01 00:{m:02d},1' for m in range(0, 60, 15)], 'less than an hour apart'),
            (['timestamp,kWh'] + [f'2022-01-01 {h:02d}:00,1' for h in range(0, 24, 3)], '3 hours apart'),
            (good[:3] + ['2022-01-03,' + '1' * 200000] + good[4:], 'meter file is not a readable CSV file: field larger than field limit'),
        ]
        for lines, message in cases:
            with self.subTest(message=message):
                meter.write_text('\n'.join(lines) + '\n')
                with self.assertRaisesRegex(ValueError, message):
                    study.run()

    def test_inputs_are_checked(self):
        study = StudyFolder(self)
        study.daily()
        for changes, message in [({'method': 'other'}, 'daily or hourly'), ({'timeZone': 'Mars/Base'}, 'time zone'),
                                 ({'confidenceLevel': '100'}, 'Confidence level'), ({'baselineEnd': '2022-13-01'}, 'Baseline end'),
                                 ({'reportingStart': '2022-12-01'}, 'run in order'), ({'temperatureUnits': 'K'}, 'Fahrenheit'),
                                 ({'temperatureSource': 'asos', 'asosStation': 'D$M'}, 'ASOS station identifier')]:
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, message):
                study.run(**changes)

    def test_celsius_temperatures_and_utc_offsets(self):
        study = StudyFolder(self)
        study.daily()
        fahrenheit = study.run()
        temperature = study.path / 'input_temperature.csv'
        rows = [line.split(',') for line in temperature.read_text().splitlines()]
        temperature.write_text('\n'.join(['date,temperature_C'] + [f'{d},{(float(t) - 32) * 5 / 9}' for d, t in rows[1:]]))
        celsius = study.run(temperatureUnits='C')
        self.assertAlmostEqual(celsius['reporting']['avoided'], fahrenheit['reporting']['avoided'], places=4)
        # Midnight in Chicago written with its UTC offset is the same day.
        meter = study.path / 'input_meter.csv'
        rows = [line.split(',') for line in meter.read_text().splitlines()]
        meter.write_text('\n'.join(['timestamp,kWh'] + [f'{d}T06:00:00Z,{v}' for d, v in rows[1:]]))
        offset = study.run(temperatureUnits='C')
        self.assertAlmostEqual(offset['reporting']['avoided'], fahrenheit['reporting']['avoided'], places=4)

    def test_saved_study_without_optional_inputs_uses_defaults(self):
        study = StudyFolder(self)
        study.daily()
        required = {key: study.inputs[key] for key in ('meterDataFileName', 'temperatureDataFileName', 'baselineStart',
                                                       'baselineEnd', 'reportingStart', 'reportingEnd')}
        out = mv.work(str(study.path), required)
        self.assertEqual((out['method'], out['confidenceLevel']), ('caltrackDaily', 0.9))

    def test_asos_temperatures_download_offline(self):
        study = StudyFolder(self)
        study.daily()
        days = pd.date_range('2022-01-01', '2023-12-31', freq='D')
        T = pd.Series(np.round(daily_temperature(len(days)), 3), index=days)

        def asos(url, params, timeout):
            self.assertEqual(timeout, weather.ASOS_TIMEOUT_SECONDS)
            year = params['year1']
            hours = pd.date_range(f'{year}-01-01', f'{year}-12-31 23:00', freq='h', tz='UTC')
            local = hours.tz_convert('America/Chicago').tz_localize(None).normalize()
            values = T.reindex(local).to_numpy()
            rows = [f'{params["station"]},{h:%Y-%m-%d %H:%M},{"M" if math.isnan(v) else v}' for h, v in zip(hours, values)]
            return SimpleNamespace(status_code=200, text='station,valid,tmpf\n' + '\n'.join(rows))

        with patch.object(weather.requests, 'get', side_effect=asos) as get:
            out = study.run(temperatureSource='asos', asosStation='dsm')
        self.assertEqual(sorted(call.kwargs['params']['year1'] for call in get.call_args_list), [2022, 2023])
        self.assertEqual({call.kwargs['params']['station'] for call in get.call_args_list}, {'DSM'})
        self.assertEqual(out['temperatureSource'], 'ASOS station DSM')
        self.assertEqual((out['model']['heatingBalancePointF'], out['model']['coolingBalancePointF']), (HEAT_F, COOL_F))
        self.assertAlmostEqual(out['reporting']['fraction'], SAVINGS, delta=0.005)
        # The download stops with the meter data, not at a far-off reporting end.
        with patch.object(weather.requests, 'get', side_effect=asos) as get:
            study.run(temperatureSource='asos', asosStation='DSM', reportingEnd='2999-12-31')
        self.assertEqual(sorted(call.kwargs['params']['year1'] for call in get.call_args_list), [2022, 2023])

    def test_asos_timeout_stops_the_run_with_a_clear_error(self):
        # Before requests.get had a timeout, a Mesonet server that accepted the connection and then stalled hung the run.
        study = StudyFolder(self)
        study.daily()
        inputs = dict(study.inputs, temperatureSource='asos', asosStation='DSM')
        (study.path / 'allInputData.json').write_text(json.dumps(inputs))
        timeout = weather.requests.ReadTimeout("HTTPSConnectionPool(host='mesonet.agron.iastate.edu', port=443): Read timed out.")
        with patch.object(weather.requests, 'get', side_effect=timeout) as get:
            # test_mode=False, as in a real run: save the error instead of raising it. Some model tests make test_mode=True
            # the default for the rest of the process.
            __neoMetaModel__.heavyProcessing(str(study.path), test_mode=False)
        self.assertFalse((study.path / 'allOutputData.json').exists())
        error = json.loads((study.path / 'allInputData.json').read_text())['stderr']
        self.assertEqual(error.strip().splitlines()[-1], 'RuntimeError: The Iowa Environmental Mesonet did not send ASOS data for '
                         'station DSM, 2022, within 60 seconds. Try again later. To run without the download, choose '
                         'Temperature file as the temperature source and upload temperatures.')
        self.assertNotIn('ReadTimeout', error)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(get.call_args.kwargs['timeout'], 60)


class PageTests(unittest.TestCase):
    def test_example_runs_and_page_escapes_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            study = Path(folder, 'admin', 'example')
            mv.new(study)
            inputs = json.loads((study / 'allInputData.json').read_text())
            inputs['meterFileName'] = '<script>alert(1)</script>.csv'
            (study / 'allInputData.json').write_text(json.dumps(inputs))
            with patch.object(__neoMetaModel__.heavyProcessing, '__defaults__', (True,)):
                __neoMetaModel__.runForeground(str(study))
            page = __neoMetaModel__.renderTemplate(str(study))
        self.assertNotIn('<script>alert(1)', page)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;.csv', page)
        self.assertIn('Screening M&amp;V estimate', page)
        self.assertIn('no non-routine adjustments', page)
        self.assertIn('id="savingsChart"', page)
        self.assertIn('ASHRAE Guideline 14', page)
        # The 25% CV(RMSE) limit is the Guideline's limit without uncertainty analysis for a 12-month reporting period.
        self.assertIn('ASHRAE Guideline 14, without uncertainty analysis, for 12 months of reporting data', page)


if __name__ == '__main__':
    unittest.main()
