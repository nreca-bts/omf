import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf import weather
from omf.models import pvWatts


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
