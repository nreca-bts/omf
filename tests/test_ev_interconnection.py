import shutil
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from omf.models import evInterconnection as ev


class EVInterconnectionTests(unittest.TestCase):
    def test_only_the_site_demand_player_is_replaced_in_the_ev_snapshot(self):
        tree = {
            '1': dict(object='load', phases='AN', name='"office"'),
            '2': dict(object='player', parent='office', property='constant_power_A'),
            '3': dict(object='player', parent='house', property='constant_power_A'),
            '4': dict(object='player', parent='"office"', property='constant_power_A_reac'),
            '5': dict(object='player', parent='"office"', property='voltage_A'),
        }
        self.assertEqual(ev._applySitePeak(tree, 'office', 12000), '"office"')
        self.assertEqual(tree['1']['constant_power_A_real'], 12000)
        self.assertEqual(set(tree), {'1', '3', '4', '5'})

    @unittest.skipUnless(shutil.which('gridlabd'), 'Requires GridLAB-D')
    def test_meter_sees_the_ev_peak_instead_of_the_ami_reading(self):
        from omf.solvers import gridlabd

        tree = {
            '0': dict(clock='clock', timezone='EST+5EDT', starttime="'2000-01-01 00:00:00'",
                      stoptime="'2000-01-01 00:00:05'"),
            '1': dict(module='powerflow'), '2': dict(module='tape'),
            '3': dict(object='meter', name='source', bustype='SWING', phases='AN', nominal_voltage=7200),
            '4': dict(object='load', name='site', parent='source', phases='AN', nominal_voltage=7200),
            '5': dict(object='player', parent='site', property='constant_power_A', file='ami.csv'),
            '6': dict(object='recorder', parent='source', interval=1, file='power.csv',
                      property='measured_real_power'),
        }
        readings = {'ami.csv': '2000-01-01 00:00:00,6000+50j\n2000-01-01 00:30:00,6500+50j\n'}

        def measure():
            with tempfile.TemporaryDirectory() as folder:
                result = gridlabd.runInFilesystem(tree, attachments=readings, workDir=folder)
                self.assertIn('power.csv', result, result['stderr'])
                return result['power.csv']['measured_real_power'][-1]

        self.assertAlmostEqual(measure(), 6000)
        ev._applySitePeak(tree, 'site', 12000)
        self.assertAlmostEqual(measure(), 12000)

    def test_charge_after_midnight_counts_toward_the_daily_profile(self):
        uncontrolled, controlled = ev._chargingProfiles(1, 7, 10, 23, 23, 5, 0, 0)
        self.assertAlmostEqual(uncontrolled.sum() / 60, 10)
        hourly = controlled.sum(axis=0).reshape(24, 60).mean(axis=1)
        np.testing.assert_allclose(hourly, [5] + [0] * 22 + [5])

    def test_overnight_window_with_shared_limit_and_partial_minutes(self):
        with patch.object(ev, 'randint', side_effect=[23 * 60, 25 * 60]):
            uncontrolled, controlled = ev._chargingProfiles(2, 7, 12.05, 22, 2, 6, 0, 0)
        self.assertAlmostEqual(uncontrolled.sum() / 60, 24.1)
        np.testing.assert_allclose(controlled.sum(axis=1) / 60, [12.05, 12.05])
        self.assertLessEqual(controlled.sum(axis=0).max(), 6 + 1e-8)

    def test_charging_past_the_old_chart_window_and_infeasible_fleet(self):
        _, controlled = ev._chargingProfiles(5, 7, 10, 23, 23, 5, 0, 0)
        np.testing.assert_allclose(controlled.sum(axis=1) / 60, [10] * 5)
        self.assertAlmostEqual(controlled[:, 8 * 60].sum(), 5)
        with self.assertRaisesRegex(ValueError, 'capacity'):
            ev._chargingProfiles(1, 7, 25, 23, 23, 1, 0, 0)

    def test_consumption_only_load_rejects_exports_before_billing(self):
        self.assertEqual(ev._buildingLoad('0\n' * 8760), [0] * 8760)
        with self.assertRaisesRegex(ValueError, 'row 745.*nonnegative'):
            ev._buildingLoad('10\n' * 744 + '-1\n' * (8760 - 744))

    def test_monthly_peaks_follow_the_selected_calendar(self):
        load = [10] * 8760
        self.assertEqual(sum(ev._monthlyPeaks(load, 2001)) * 5, 600)
        load[59 * 24] = 100
        self.assertEqual(ev._monthlyPeaks(load, 2024)[1:3], [100, 10])
        self.assertEqual(ev._monthlyPeaks(load, 2023)[1:3], [10, 100])

    def test_failed_reopt_rerun_cannot_report_the_previous_bill(self):
        import json
        from pathlib import Path

        with tempfile.TemporaryDirectory() as folder:
            results = Path(folder, 'results.json')
            results.write_text(json.dumps({'status': 'optimal', 'ElectricTariff': {'year_one_bill_before_tax': 1}}))
            with patch.object(ev.reopt_jl, 'run_reopt_jl', return_value='solver failed'):
                with self.assertRaisesRegex(RuntimeError, 'new results.json'):
                    ev._runReopt(folder, {})
            fresh = {'status': 'optimal', 'ElectricTariff': {'year_one_bill_before_tax': 11000}}
            with patch.object(ev.reopt_jl, 'run_reopt_jl', side_effect=lambda *a, **kw: results.write_text(json.dumps(fresh))):
                self.assertEqual(ev._runReopt(folder, {}), fresh)

    def test_ambiguous_feeders_cannot_silently_change_the_study(self):
        files = ['network.omd', ev.EV_LOAD_FEEDER, 'archive.omd']
        with patch.object(ev.os, 'listdir', return_value=files):
            with self.assertRaisesRegex(ValueError, 'input feeder'):
                ev.work('.', {'feederName1': 'missing'})
