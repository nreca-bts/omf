import unittest
from io import StringIO

import pandas as pd

from omf.models import hostingExpansion as model


class HostingExpansionTests(unittest.TestCase):
    def test_half_hour_power_matches_meter_hours_in_time_order(self):
        load = model._hourlyLoad(StringIO("hour,a,b\n2,5,7\n1,1,2\n"), 2024)
        self.assertEqual(load.tolist(), [3000, 12000])
        times = pd.date_range("2024-01-01", periods=4, freq="30min")
        solar = pd.DataFrame({"ac": [10, 30, 60, 80]}, index=times)
        self.assertEqual(model._hourlySolar(solar, load.index).tolist(), [20, 70])
        with self.assertRaises(ValueError):
            model._hourlySolar(solar.iloc[:-1], load.index)

    def test_meter_calendar_omits_leap_day(self):
        load = model._hourlyLoad(StringIO("hour,a\n1416,1\n1417,2\n8760,3\n"), 2024)
        times = pd.to_datetime(["2024-02-28 23:00", "2024-03-01 00:00", "2024-12-31 23:00"])
        self.assertTrue(load.index.equals(times))
        dated = model._hourlyLoad(StringIO("time,a\n2024-02-29T19:00:00-05:00,2\n"), 2024)
        self.assertEqual(dated.index[0], load.index[1])

    def test_invalid_readings_and_hours(self):
        for rows in ("1,2\n1,2", "1,", "1,8,20\n2,9,21", "2024-01-01T01:30,2", "2024-02-29T00:00,1"):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                model._hourlyLoad(StringIO("hour,a\n" + rows), 2024)

    def test_storage_excludes_pv_and_dispatch(self):
        tree = [
            {"object": "pvsystem.a", "kw": "500"},
            {"object": "storage.b", "kwrated": "12", "kw": "-2"},
            {"object": "storage.c", "kw": "2"},
            {"object": "storage.off", "kwrated": "22", "enabled": "NO"},
            {"object": "battery.d", "kw": "5"},
        ]
        self.assertEqual(model._storageRating(tree), 17)

    def test_storage_uses_the_final_connected_ratings_once(self):
        from omf.solvers.opendss import dssConvert

        tree = dssConvert.dssToTree("""new storage.a bus1=b kwrated=5
edit storage.a kwrated=12
new storage.b bus1=b kwrated=30
disable storage.b
new storage.c bus1=b kwrated=8 enabled=no
enable storage.c
new storage.d bus1=b kwrated=45
open storage.d 1
""", is_path=False)
        self.assertEqual(model._storageRating(tree), 20)
