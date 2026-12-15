"""Disaggregation input and weather regressions without network access or CVXPY."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf.models import solarDisagg as solar


class SolarInputTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.inputs = dict(year='2023-01-01', asosStation='CHO', meterDataFileName='meter.csv',
                           solarDataFileName='solar.csv', latLonDataFileName='coords.csv')
        (self.folder / 'meter.csv').write_text('Home\n' + '1\n' * 8640)
        (self.folder / 'solar.csv').write_text('0\n' * 8640)
        (self.folder / 'coords.csv').write_text('Home,38,-78\n')

    def test_invalid_meter_or_proxy_samples_stop_before_weather_download(self):
        for filename, csv in [('solar.csv', '1,2\n' * 8640), ('solar.csv', '1\n' * 8639),
                              ('meter.csv', 'Home\n' + '1\n' * 8639 + 'NaN\n')]:
            with self.subTest(filename=filename), patch.object(solar, 'pullAsosRevised') as weather:
                source = self.folder / filename
                original = source.read_text()
                source.write_text(csv)
                with self.assertRaisesRegex(ValueError, '8,640'):
                    solar.work(self.folder, self.inputs)
                weather.assert_not_called()
                source.write_text(original)

    def test_asos_interpolation_uses_elapsed_minutes_and_preserves_real_readings(self):
        weather = ('station,valid,tmpf\nCHO,2023-01-01 00:05,40\n'
                   'CHO,2023-01-01 01:05,60\nCHO,2023-01-01 01:15,58\n')
        with patch.object(solar, 'pullAsosRevised', return_value=weather), \
                patch.object(solar.SolarDisagg, 'SolarDisagg_IndvHome') as solver:
            output = solar.work(self.folder, self.inputs)
        values = json.loads(output['graphWeatherJSON'])[0]['y']
        self.assertEqual(len(values), 8640)
        self.assertAlmostEqual(values[1], 40 + 20 * 10 / 60)
        self.assertEqual(values[5], 58)
        self.assertEqual(values[-1], 58)
        self.assertAlmostEqual(solver.call_args.kwargs['loadregressors'][1, 0], 20 * 10 / 60)
        self.assertTrue((solver.call_args.kwargs['loadregressors'][:, -1] == 1).all())


class MeterNameTests(unittest.TestCase):
    def test_each_net_load_maps_to_one_distinct_csss_source(self):
        import numpy as np
        signal = np.ones((4, 1))
        homes = np.array([[1, 2], [3, 4], [0, 0], [1, 1]])
        for names in (['Home', 'Home'], ['Home'], ['Home', 'AggregateLoad'], ['all', 'Home'], ['', 'Home']):
            with self.subTest(names=names), self.assertRaisesRegex(ValueError, '(?i)meter name'):
                solar.SolarDisagg.SolarDisagg_IndvHome(homes, signal, signal, names=names)
