import shutil
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from omf.models import evInterconnection as ev


class EVInterconnectionTests(unittest.TestCase):
    def test_numbered_site_replaces_zip_demand_and_its_players_only(self):
        site = dict(object='load:7', name='office', phases='BCN',
                    constant_power_B_real=150, constant_power_B='200+90j',
                    constant_power_CN_real=2000, constant_impedance_B='8+2j',
                    base_power_C='5000', current_fraction_C='0.2')
        tree = {
            '1': site,
            '2': dict(object='player', parent='load:7', property='base_power_C'),
            '3': dict(object='player', parent='load:8', property='base_power_C'),
        }
        ev._applySitePeak(tree, 'office', 90000)
        self.assertEqual(set(tree), {'1', '3'})
        self.assertNotIn('constant_power_A_real', site)
        self.assertEqual(site['constant_power_B_real'], 45000)
        self.assertGreater(list(site).index('constant_power_B_real'), list(site).index('constant_power_B'))
        self.assertEqual(site['constant_power_C_real'], 45000)
        self.assertEqual(site['constant_power_CN_real'], 0)
        self.assertNotIn('base_power_C', site)
        self.assertNotIn('constant_impedance_B', site)

    @unittest.skipUnless(shutil.which('gridlabd'), 'Requires GridLAB-D')
    def test_meter_sees_one_site_peak_with_fixed_reactive_power(self):
        from omf.solvers import gridlabd

        # Some classes accept inherited power properties but overwrite them at solve time.
        for kind, phases, fields, var in [
            ('triplex_node', 'AS', dict(power_1='900+50j', power_12='500+30j'), 80),
            ('triplex_load', 'AS', dict(base_power_12=3000, power_fraction_12=1, power_pf_12=1,
                                        constant_power_1='500+25j'), 25),
            ('load', 'AN', dict(base_power_A=3000, power_fraction_A=1, power_pf_A=1), 0),
            ('load', 'AN', dict(constant_power_AN='2000+100j', constant_current_A='1+0j'), 100),
            ('pqload', 'BCN', dict(Pp=900, Pq=100, Pp_T=10), 200),
        ]:
            with self.subTest(kind=kind, fields=fields), tempfile.TemporaryDirectory() as folder:
                split = kind.startswith('triplex')
                service = dict(phases=phases, nominal_voltage=120 if split else 7200)
                tree = {
                    '0': dict(clock='clock', timezone='EST+5EDT', starttime="'2000-01-01 00:00:00'",
                              stoptime="'2000-01-01 00:00:05'"),
                    '1': dict(module='powerflow'), '2': dict(module='tape'),
                    '3': dict(object='triplex_meter' if split else 'meter', name='source',
                              bustype='SWING', **service),
                    '4': dict(object=kind, name='site', parent='source', **service, **fields),
                    '5': dict(object='recorder', parent='source', interval=1, file='power.csv',
                              property='measured_real_power,measured_reactive_power'),
                }
                ev._applySitePeak(tree, 'site', 12000)
                result = gridlabd.runInFilesystem(tree, workDir=folder)
                self.assertIn('power.csv', result, result['stderr'])
                self.assertAlmostEqual(result['power.csv']['measured_real_power'][-1], 12000)
                self.assertAlmostEqual(result['power.csv']['measured_reactive_power'][-1], var)

    @unittest.skipUnless(shutil.which('gridlabd'), 'Requires GridLAB-D')
    def test_pqload_peak_only_draws_on_the_site_phases_of_a_three_phase_meter(self):
        from omf.solvers import gridlabd

        readings = [f'measured_power_{phase}.real' for phase in 'ABC']
        for phases, expected in [('AN', [12000, 0, 0]), ('BCN', [0, 6000, 6000]),
                                 ('ABCD', [4000, 4000, 4000])]:
            with self.subTest(phases=phases), tempfile.TemporaryDirectory() as folder:
                tree = {
                    '0': dict(clock='clock', timezone='EST+5EDT', starttime="'2000-01-01 00:00:00'",
                              stoptime="'2000-01-01 00:00:05'"),
                    '1': dict(module='powerflow'), '2': dict(module='tape'),
                    '3': dict(object='meter', name='source', bustype='SWING', phases='ABCN', nominal_voltage=7200),
                    '4': dict(object='pqload', name='site', parent='source', phases=phases,
                              nominal_voltage=7200, Pp=900, constant_power_AN='250+0j'),
                    '5': dict(object='recorder', parent='source', interval=1, file='power.csv',
                              property=','.join(readings)),
                }
                ev._applySitePeak(tree, 'site', 12000)
                result = gridlabd.runInFilesystem(tree, workDir=folder)
                self.assertIn('power.csv', result, result['stderr'])
                np.testing.assert_allclose([result['power.csv'][key][-1] for key in readings], expected, atol=1e-6)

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

    def test_saved_sectionalizer_phase_states_with_a_raw_ampersand(self):
        from pathlib import Path
        from omf.models import voltageDrop

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'snapshot.xml')
            path.write_text("""<sectionalizer>
                <name>east & west</name>
                <phase_A_state>CLOSED</phase_A_state>
                <phase_B_state>OPEN</phase_B_state>
            </sectionalizer>""")
            states = voltageDrop._solvedDeviceStates(path, {'east & west': 'AB'})
            self.assertEqual(states, {'east & west': {'A': 'CLOSED', 'B': 'OPEN'}})
            with self.assertRaisesRegex(RuntimeError, 'final phase states'):
                voltageDrop._solvedDeviceStates(path, {'east & west': 'ABC'})

    @unittest.skipUnless(shutil.which('gridlabd'), 'Requires GridLAB-D')
    def test_ev_table_shows_the_fuse_operation_from_the_current_solve(self):
        import json
        from pathlib import Path
        from omf.models import voltageDrop

        tree = {
            '0': dict(clock='clock', timezone='EST+5EDT'),
            '1': dict(module='powerflow'),
            '2': {'#set': 'minimum_timestep=60'},
            '3': dict(object='meter', name='source', bustype='SWING', phases='AN', nominal_voltage=7200),
            '4': {'object': 'fuse', 'from': 'source', 'to': 'site', 'name': 'site_fuse',
                  'phases': 'AN', 'current_limit': 1},
            '5': dict(object='load', name='site', phases='AN', nominal_voltage=7200),
        }
        with tempfile.TemporaryDirectory() as folder, patch.object(voltageDrop, 'drawMap'):
            path = Path(folder, 'site.omd')
            # A 1 A fuse at 7.2 kV blows under 12 kW and holds under 6 kW.
            for watts, expected in [(12000, 'GOOD -> BLOWN'), (6000, 'No Change')]:
                ev._applySitePeak(tree, 'site', watts)
                path.write_text(json.dumps({'tree': tree}))
                _, final = voltageDrop.drawPlot(str(path), workDir=folder, returnDeviceStates=True)
                self.assertIn(expected, voltageDrop.drawTable(str(path), final))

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
