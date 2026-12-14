import json
import shutil
import unittest
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd

from omf.models import hostingExpansion as model
from omf.solvers import weather
from omf.solvers.decaf_cl.icnn_hc.data import load_runtime_data
from omf.solvers.opendss import dssConvert

FEEDERS = Path(model.__neoMetaModel__._omfDir, 'static', 'publicFeeders')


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


def _buses(feeder):
    return model._circuitBuses(dssConvert.omdToTree(FEEDERS / feeder))


# The planner fields processOptimalUpgrades reads, shaped like a DECAF result for one upgrade.
PLAN = {
    'success': True, 'site_id': 'bus3131', 'baseline_hc_mw': 0.5, 'target_hc_mw': 0.75,
    'post_upgrade_hc_mw': 0.8, 'released_hc_mw': 0.3, 'total_cost_usd': 72000.0, 'runtime_sec': 1.0,
    'upgrade_required': True, 'target_achieved': True, 'failure_reason': None,
    'upgrades': [{'iteration': 1, 'asset_id': 'cable_1', 'asset_type': 'line', 'action_type': 'replace_conductor',
                  'old_state': {'ampacity': 100}, 'new_state': {'ampacity': 200}, 'incremental_cost_usd': 72000.0,
                  'hc_before_mw': 0.5, 'hc_after_mw': 0.8, 'realized_hc_gain_mw': 0.3,
                  'binding_constraints_before': [{'family': 'thermal', 'hour': 12, 'constraint': 'cable_1 current'}]}],
}


class Iowa240DetectionTests(unittest.TestCase):
    """DECAF's planner only knows Iowa 240, so the model finds that circuit by its buses."""

    def test_iowa240_is_found_by_its_buses_not_its_name(self):
        self.assertEqual(model._iowa240Mismatch(_buses('iowa240.clean.dss.omd')), '')
        # ieee240.dss.omd is another copy of the same 240-bus system with the same buses.
        self.assertEqual(model._iowa240Mismatch(_buses('ieee240.dss.omd')), '')
        self.assertIn('2 of its buses are not in Iowa 240', model._iowa240Mismatch(_buses('iowa240_in_Florida.omd')))
        renamed = (set(model._iowa240Buses()) - {'bus3131'}) | {'bus3131x'}
        self.assertEqual(model._iowa240Mismatch(renamed), 'The circuit has 436 buses. 1 of the 436 Iowa 240 buses '
                         'are missing and 1 of its buses are not in Iowa 240.')
        self.assertIn('436 of the 436 Iowa 240 buses are missing', model._iowa240Mismatch(_buses('ieee37.dss.omd')))

    def test_decaf_sites_are_iowa240_buses(self):
        sites = set(load_runtime_data()['sites']['id'].astype(str))
        # DECAF's pv312tap site is not a bus in the feeder OMF ships.
        self.assertEqual(sites - model._iowa240Buses(), {'pv312tap'})

    def test_site_must_be_a_circuit_bus_and_a_decaf_site(self):
        buses = set(model._iowa240Buses())
        self.assertEqual(model._decafSite(buses, ' BUS3131 ', '1.2'), ('bus3131', 1.2))
        with self.assertRaisesRegex(ValueError, 'not a bus in this circuit'):
            model._decafSite(buses, 'bus9999', '1.2')
        with self.assertRaisesRegex(ValueError, 'not a bus in this circuit'):
            model._decafSite(buses, 'pv312tap', '1.2')
        for site in ('t_bus3131_l', 'eq_source_bus', 'bus1'):
            with self.subTest(site=site), self.assertRaisesRegex(ValueError, "DECAF's Iowa 240-bus study has no site"):
                model._decafSite(buses, site, '1.2')
        for target in ('0', '-1', 'nan', 'inf', 'abc', None):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, 'positive number of MW'):
                model._decafSite(buses, 'bus3131', target)

    def test_plan_file_is_named_from_the_inputs(self):
        self.assertEqual(model._upgradePlanFile('bus3131', 1.2), 'decaf-iowa240-bus3131-upgrade-plan-1200-kw.json')
        self.assertEqual(model._upgradePlanFile('bus1003', 0.75), 'decaf-iowa240-bus1003-upgrade-plan-750-kw.json')
        self.assertEqual(model._upgradePlanFile('bus1003', 1.2345), 'decaf-iowa240-bus1003-upgrade-plan-1234.5-kw.json')


class HostingExpansionRunTests(unittest.TestCase):
    """Run work() with synthetic NSRDB weather and without a network."""

    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.modelDir = Path(self.folder.name, 'test', 'hosting expansion')
        self.assertTrue(model.new(str(self.modelDir)))
        self.inputs = json.loads((self.modelDir / 'allInputData.json').read_text())
        weatherPatch = patch.object(weather, 'nlr_get_nsrdb_data', side_effect=weather._write_nsrdb_test_response)
        self.nsrdb = weatherPatch.start()
        self.addCleanup(weatherPatch.stop)

    def run_model(self, plan=PLAN):
        with patch.object(model.decaf_cl.ia_toplevel, 'optimal_upgrades', return_value=plan) as planner:
            out = model.work(str(self.modelDir), self.inputs)
        return out, planner

    def render(self, out):
        from omf.models import __neoMetaModel__
        (self.modelDir / 'allInputData.json').write_text(json.dumps(self.inputs))
        (self.modelDir / 'allOutputData.json').write_text(json.dumps(out))
        return __neoMetaModel__.renderTemplate(str(self.modelDir))

    def test_other_circuit_skips_planning_and_runs_the_rest(self):
        # Another circuit saved under the Iowa 240 name.
        shutil.copyfile(FEEDERS / 'ieee37.dss.omd', self.modelDir / 'iowa240.clean.dss.omd')
        self.inputs['siteID'] = 'not a bus'
        out, planner = self.run_model()
        planner.assert_not_called()
        self.assertTrue(out['optUpg_skipped'])
        self.assertIn('this circuit is not Iowa 240', out['optUpg_skipReason'])
        self.assertIn('uses this circuit only for the storage rating', out['optUpg_skipReason'])
        self.assertNotIn('optUpg_summaryValues', out)
        self.assertIn('scatterFigure', out)
        self.assertEqual(len(pd.read_csv(self.modelDir / 'output_LoadvsPySAM.csv')), 8760)
        self.assertEqual(list(self.modelDir.glob('*upgrade-plan*')), [])
        page = self.render(out)
        self.assertIn('id="optimalUpgradesSkipped"', page)
        self.assertIn('Upgrade planning did not run.', page)
        self.assertNotIn('id="optimalUpgradesStudy"', page)
        self.assertNotIn('id="optimalUpgradesSummary"', page)

    def test_iowa240_plans_and_saves_the_result_under_its_inputs(self):
        for stale in ('bus-3131-upgrade-plan-1200-kw.json', 'decaf-iowa240-bus1003-upgrade-plan-500-kw.json'):
            (self.modelDir / stale).write_text('{}')
        self.inputs.update(siteID=' BUS3131 ', targetHCMW='0.75')
        out, planner = self.run_model()
        planner.assert_called_once_with(site_id='bus3131', target_hc_mw=0.75)
        self.assertEqual([path.name for path in self.modelDir.glob('*upgrade-plan*')],
                         ['decaf-iowa240-bus3131-upgrade-plan-750-kw.json'])
        self.assertEqual(json.loads((self.modelDir / out['optUpg_file']).read_text()), PLAN)
        self.assertFalse(out['optUpg_skipped'])
        self.assertEqual(out['optUpg_study'], "DECAF's Iowa 240-bus study")
        self.assertEqual(out['optUpg_summaryValues'][0][:3], ['bus3131', '0.500', '0.750'])
        page = self.render(out)
        self.assertIn("The upgrade results below come from DECAF's Iowa 240-bus study.", page)
        self.assertIn("The planner's full result is in decaf-iowa240-bus3131-upgrade-plan-750-kw.json.", page)
        self.assertIn('id="optimalUpgradesSummary"', page)
        self.assertNotIn('id="optimalUpgradesSkipped"', page)

    def test_saved_output_from_before_the_check_still_shows_its_results(self):
        out, _ = self.run_model()
        for key in ('optUpg_skipped', 'optUpg_study', 'optUpg_file'):
            del out[key]
        page = self.render(out)
        self.assertIn('id="optimalUpgradesStudy"', page)
        self.assertNotIn('full result is in', page)
        self.assertIn('id="optimalUpgradesSummary"', page)
        self.assertIn('id="optimalUpgradesTable"', page)

    def test_bad_site_on_iowa240_stops_before_the_weather_requests(self):
        self.inputs['siteID'] = 't_bus3131_l'
        with self.assertRaisesRegex(ValueError, 'has no site at bus t_bus3131_l'):
            self.run_model()
        self.nsrdb.assert_not_called()
