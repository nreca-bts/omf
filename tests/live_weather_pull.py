"""Live NSRDB check for weatherPull's typical-year source. It sends one request, so it is not part of the default suite.

Run explicitly, with NSRDB_API_KEY set in the environment:
python -m unittest discover -s tests -p live_weather_pull.py
"""

import os
import tempfile
import unittest

from omf.models import weatherPull


class LiveWeatherPullTests(unittest.TestCase):
    def setUp(self):
        if not os.environ.get('NSRDB_API_KEY', '').strip():
            self.fail('Set NSRDB_API_KEY to request the NSRDB typical year.')

    def test_live_typical_year(self):
        with tempfile.TemporaryDirectory() as folder:
            out = weatherPull.work(folder, dict(source='tmy3', year='2019', LatInput='39.10', LonInput='-94.67',
                                                pullCDSCoperData='off', weatherParameterTmy3='Temperature'))
        self.assertEqual(len(out['rawData']), 8760)
        self.assertEqual(out['errorCount'], 0)
        self.assertTrue(all(-40 < value < 50 for value in out['rawData']))
