import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf.solvers import weather
from omf.models import pvWatts, solarFinancial


class PVWattsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.model = Path(temporary.name) / 'pv'
        pvWatts.new(self.model)
        self.inputs = self.model / 'allInputData.json'
        self.settings = json.loads(self.inputs.read_text())

    def simulate(self, **options):
        # Use the real PVWatts solver and fixed 20 C, 3 m/s weather without a network request.
        self.settings.update(options)
        self.inputs.write_text(json.dumps(self.settings))
        with patch.object(weather, 'nlr_get_nsrdb_data', side_effect=weather._write_nsrdb_test_response):
            return pvWatts.work(self.model, self.settings)

    def test_inverter_limits_hourly_output_across_new_year(self):
        result = self.simulate(simStartDate='2023-12-31', simLength='25',
                               systemSize='7.5', inverterSize='2', tilt='-', trackingMode='0')
        self.assertEqual(result['timeStamps'][-1], '2024-01-01 00:00:00 UTC')
        for series in [*result['Consumption'].values(), *result['climate'].values()]:
            self.assertEqual(len(series), 25)
        self.assertAlmostEqual(max(result['Consumption']['Power']), 2000)

    def test_one_day_reports_mean_power_and_weather_and_renders(self):
        hourly = self.simulate(simLength='24')
        daily = self.simulate(simLengthUnits='days', simLength='1')
        self.assertEqual(daily['timeStamps'], ['2013-04-01 00:00:00 UTC'])
        self.assertEqual(len(daily['Consumption']['Power']), 1)
        self.assertAlmostEqual(daily['Consumption']['Power'][0], sum(hourly['Consumption']['Power']) / 24)
        self.assertEqual(daily['climate']['Ambient Temperature (F)'], [68])
        self.assertEqual(daily['climate']['Wind Speed (m/s)'], [3])
        (self.model / 'allOutputData.json').write_text(json.dumps(daily))
        self.assertIn('Daily Average Solar Generation', pvWatts.renderTemplate(str(self.model)))

    def test_leap_day_repeats_february_28(self):
        result = self.simulate(simStartDate='2024-02-28', simLength='3', simLengthUnits='days')
        self.assertEqual(result['timeStamps'][-1], '2024-03-01 00:00:00 UTC')
        power = result['Consumption']['Power']
        self.assertGreater(power[0], 0)
        self.assertEqual(power[0], power[1])

    def test_tracking_choices_keep_their_pvwatts_codes(self):
        for code, name in [('2', '1 Axis Tracking'), ('3', '1 Axis Back Tracking'), ('4', '2 Axis Tracking')]:
            with self.subTest(code=code):
                self.inputs.write_text(json.dumps(dict(self.settings, trackingMode=code)))
                page = pvWatts.renderTemplate(str(self.model))
                self.assertIn(f'<option value="{code}" selected>{name}</option>', page)

    def test_tracker_limit_matches_the_solver_before_weather_download(self):
        self.assertGreater(max(self.simulate(rotlim='90')['Consumption']['Power']), 0)
        with patch.object(weather, 'nlr_get_nsrdb_data') as download:
            for tracking in ('0', '2', '3'):
                with self.assertRaisesRegex(ValueError, 'rotlim.*90'):
                    pvWatts.work(self.model, dict(self.settings, trackingMode=tracking, rotlim='90.01'))
            download.assert_not_called()

    def test_nsrdb_site_and_weather_tables_can_have_different_widths(self):
        expected = self.simulate()
        data = self.model / 'output_tmy_data.csv'
        rows = data.read_text().splitlines(keepends=True)
        # Omit the optional Version field from both metadata rows. Keep all ten weather fields.
        for i in (0, 1):
            rows[i] = rows[i].rsplit(',', 1)[0] + '\n'
        data.write_text(''.join(rows))
        with patch.object(weather, 'nlr_get_nsrdb_data', **{'return_value.status_code': 200}):
            actual = pvWatts.work(self.model, self.settings)
        self.assertEqual(actual['elev'], 200)
        self.assertEqual(actual['Consumption']['Power'], expected['Consumption']['Power'])

    def test_weather_gap_or_blank_irradiance_cannot_pass_as_zero_generation(self):
        self.simulate()
        data = self.model / 'output_tmy_data.csv'
        rows = data.read_text().splitlines(keepends=True)
        noon = 3 + 18  # 18:30 UTC near noon at the test site
        fields = rows[noon].split(',')
        fields[5] = ''
        for replacement, message in [(rows[noon - 1], 'typical year'), (','.join(fields), 'DNI')]:
            with self.subTest(message=message):
                rows[noon] = replacement
                data.write_text(''.join(rows))
                with patch.object(weather, 'nlr_get_nsrdb_data', **{'return_value.status_code': 200}):
                    with self.assertRaisesRegex(ValueError, message):
                        pvWatts.work(self.model, self.settings)

    def test_missing_value_codes_cannot_drive_solar_generation(self):
        self.simulate()
        data = self.model / 'output_tmy_data.csv'
        rows = data.read_text().splitlines(keepends=True)
        for column, field, value in [(7, 'GHI', '-999'), (8, 'Wind Speed', '-99'),
                                     (9, 'Temperature', '-9999')]:
            with self.subTest(field=field):
                fields = rows[21].strip().split(',')
                fields[column] = value
                data.write_text(''.join(rows[:21] + [','.join(fields) + '\n'] + rows[22:]))
                with patch.object(weather, 'nlr_get_nsrdb_data', **{'return_value.status_code': 200}):
                    with self.assertRaisesRegex(ValueError, field):
                        pvWatts.work(self.model, self.settings)

    def test_solver_and_tmy_validation_must_see_the_same_sample_times(self):
        self.simulate()
        data = self.model / 'output_tmy_data.csv'
        rows = data.read_text().splitlines(keepends=True)
        # pandas normalizes these to 18:30 or 18:30:30. The solver receives
        # the original fields after integer conversion.
        for hour, minute in [(17, 90), (18, 30.5)]:
            with self.subTest(hour=hour, minute=minute):
                fields = rows[21].strip().split(',')
                fields[3:5] = str(hour), str(minute)
                data.write_text(''.join(rows[:21] + [','.join(fields) + '\n'] + rows[22:]))
                with patch.object(weather, 'nlr_get_nsrdb_data', **{'return_value.status_code': 200}):
                    with self.assertRaisesRegex(ValueError, 'hour|minute'):
                        pvWatts.work(self.model, self.settings)

    def test_invalid_source_dates_cannot_be_hidden_by_relabeling(self):
        self.simulate()
        data = self.model / 'output_tmy_data.csv'
        rows = data.read_text().splitlines(keepends=True)
        noon = 3 + 31 * 24 + 18  # February 1
        # pandas assembles Y*10000 + M*100 + D. 1.99 * 100 + 2
        # looks like Feb 1, but integer truncation gives the solver Jan 2.
        for date in [('2019', '1.99', '2'), ('2019.5', '2', '1'), ('0', '2', '1')]:
            with self.subTest(date=date):
                fields = rows[noon].split(',')
                fields[:3] = date
                data.write_text(''.join(rows[:noon] + [','.join(fields)] + rows[noon + 1:]))
                with patch.object(weather, 'nlr_get_nsrdb_data', **{'return_value.status_code': 200}):
                    with self.assertRaisesRegex(ValueError, 'month|year'):
                        pvWatts.work(self.model, self.settings)

    def test_missing_elevation_does_not_fall_back_to_sea_level(self):
        self.simulate()
        data = self.model / 'output_tmy_data.csv'
        rows = data.read_text().splitlines(keepends=True)
        fields = rows[1].split(',')
        fields[8] = ''
        rows[1] = ','.join(fields)
        data.write_text(''.join(rows))
        with patch.object(weather, 'nlr_get_nsrdb_data', **{'return_value.status_code': 200}):
            with self.assertRaisesRegex(ValueError, 'Elevation'):
                pvWatts.work(self.model, self.settings)

    def test_half_hour_output_matches_solver_energy_and_hourly_receipts(self):
        self.simulate()
        data = self.model / 'output_tmy_data.csv'
        rows = data.read_text().splitlines(keepends=True)
        with data.open('w') as stream:
            stream.writelines(rows[:3])
            for row in rows[3:]:
                fields = row.split(',')
                # TMY months can come from different source years.
                if fields[1] == '2':
                    fields[0] = '2016'
                for minute in ('0', '30'):
                    # A UTC hour straddling a source-year boundary is still one hour.
                    if fields[1:4] == ['2', '1', '18'] and minute == '30':
                        fields[0] = '2019'
                    fields[4] = minute
                    stream.write(','.join(fields))
        inputs = dict(self.settings, modelType='solarFinancial', simStartDate='2023-01-01',
                      simLength='8760', retailCost='0.15', inverterSize='2', acWiring='100')
        # Compare billed generation with PVWatts' own integrated annual AC output.
        model = pvWatts.pysam.pvwatts.new()
        with patch.object(weather, 'nlr_get_nsrdb_data', **{'return_value.status_code': 200}), \
                patch.object(pvWatts.pysam.pvwatts, 'new', return_value=model):
            out = solarFinancial.work(self.model, inputs)
        self.assertAlmostEqual(sum(out['InvClipped']) / 1000, model.Outputs.ac_annual)
        self.assertAlmostEqual(out['oneYearGenerationWh'] / 1000, model.Outputs.ac_annual)
        self.assertAlmostEqual(out['lifeGenerationDollars'][1], model.Outputs.ac_annual * .15)
