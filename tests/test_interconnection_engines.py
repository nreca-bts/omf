"""Offline regression cases for EV charging and distributed phase balancing."""
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from omf.models import evInterconnection as ev, phaseBalance, voltageDrop
from omf.solvers import opendss
from omf.solvers.gridlabd import feeder
from omf.solvers.opendss import phaseSnapshot
if __package__:
    from .engine_comparison import FEEDERS, assert_match, gridlabd_snapshot, load_feeder, measurements
else:
    from engine_comparison import FEEDERS, assert_match, gridlabd_snapshot, load_feeder, measurements


def with_pv(name, site):
    """Connect one separately metered, single-phase PV unit on each primary phase."""
    omd = load_feeder(name)
    tree = omd['tree']
    nominal = next(o['nominal_voltage'] for o in tree.values() if o.get('name') == site)
    if not any((o.get('module') or o.get('argument')) == 'generators' for o in tree.values()):
        feeder.insert(tree, dict(omftype='module', argument='generators'))
    for phase, watts in zip('ABC', (7500, 4000, 3000)):
        feeder.insert(tree, dict(object='meter', name='meter' + phase, parent=site,
                                 phases=phase + 'N', nominal_voltage=nominal))
        feeder.insert(tree, dict(object='inverter', name='pv' + phase, parent='meter' + phase,
                                 phases=phase + 'N', generator_status='ONLINE', inverter_type='FOUR_QUADRANT',
                                 generator_mode='SUPPLY_DRIVEN', four_quadrant_control_mode='CONSTANT_PQ',
                                 P_Out=str(watts), Q_Out='0', rated_power='20000'))
    return omd


class InterconnectionEngineTests(unittest.TestCase):
    def test_old_inputs_and_dynamic_loads(self):
        self.assertFalse(phaseSnapshot.useOpenDss({}))
        with self.assertRaisesRegex(ValueError, 'Select'):
            phaseSnapshot.useOpenDss({'powerFlowEngine': 'invalid'})
        for kind in ('player', 'house', 'pqload'):
            with self.assertRaisesRegex(ValueError, 'GridLAB-D'):
                phaseSnapshot.checkStatic({'1': {'object': kind}})

    def test_ev_fuse_and_island_do_not_persist_between_runs(self):
        tree = {
            '1': dict(object='meter', name='source', phases='AN', bustype='SWING', nominal_voltage=7200),
            '2': {'object': 'fuse', 'from': 'source', 'to': 'site', 'phases': 'AN',
                  'name': 'service', 'current_limit': '1.0 A'},
            '3': dict(object='load', name='site', phases='AN', nominal_voltage=7200),
        }
        with TemporaryDirectory() as directory:
            for watts, status, voltage in [(12000, 'BLOWN', 0), (6000, 'GOOD', 7200)]:
                ev._applySitePeak(tree, 'site', watts)
                volts, _, _, _, states = ev._openDssFlow({'tree': tree}, directory)
                self.assertEqual(states['service']['A'], status)
                self.assertAlmostEqual(volts['site'][0], voltage, delta=.01)
                self.assertNotIn('phase_A_status', tree['2'])

    def test_ev_work_uses_three_opendss_solves(self):
        # Only the external tariff optimizer is replaced. Exercise the charging
        # profiles, site replacement, OpenDSS solves, maps and protection tables.
        with TemporaryDirectory() as folder:
            path = Path(folder, 'ev')
            self.assertTrue(ev.new(str(path)))
            inputs = json.loads((path / 'allInputData.json').read_text())
            inputs.update(powerFlowEngine='OpenDSS', numVehicles='1', startHour='8', endHour='8',
                          minCharge='10', maxCharge='10', layoutAlgorithm='forceDirected', loadName='Load634')
            (path / (inputs['feederName1'] + '.omd')).write_text(json.dumps(load_feeder('ieee13')))
            tariff = {'ElectricTariff': {'year_one_bill_before_tax_bau': 200, 'year_one_bill_before_tax': 100},
                      'ElectricUtility': {'electric_to_load_series_kw': [250] * 8760}}
            with patch.object(ev, '_runReopt', return_value=tariff), \
                    patch.object(voltageDrop, 'drawPlot', side_effect=AssertionError('GridLAB-D was invoked')), \
                    patch.object(ev, '_openDssFlow', wraps=ev._openDssFlow) as solve:
                report = ev.work(str(path), inputs)
            self.assertEqual(solve.call_count, 3)
            self.assertEqual(report['powerFlowEngine'], 'OpenDSS')
            self.assertAlmostEqual(report['dailyChargingKWh'], 45)
            self.assertEqual(report['annualCosts']['optimized'], 100)
            for key in ('voltageDrop', 'loadVoltageDrop', 'REoptVoltageDrop'):
                self.assertTrue(report[key].startswith('iVBOR'))
            for key in ('protDevTableHtml', 'loadProtDevTableHtml', 'REoptProtDevTableHtml'):
                self.assertIn('switch1', report[key])

    def test_controller_current_points_into_the_critical_node_in_either_direction(self):
        with TemporaryDirectory() as directory:
            model = Path(directory, 'feeder.glm')
            for reverse in (False, True):
                ends = ('site', 'source') if reverse else ('source', 'site')
                model.write_text("""
object node { name source; bustype SWING; phases ABCN; nominal_voltage 7200; }
object load { name site; phases ABCN; nominal_voltage 7200; constant_power_A 7200+3600j; }
object switch { name link; phases ABCN; from %s; to %s; }
""" % ends)
                volts, amps = phaseSnapshot.measure(model, 'site', 'link', reverse)
                self.assertAlmostEqual(volts['A'] * amps['A'].conjugate(), 7200 + 3600j, delta=.01)

    @unittest.skipUnless(shutil.which('gridlabd'), 'Requires the local GridLAB-D executable')
    def test_ev_source_power_and_all_phase_voltages(self):
        # Unchanged, charging peak, optimized peak. The last site has 120 V legs.
        for name, site, peaks in zip(FEEDERS, ('Load634', 'ob801', '62463014628_A'),
                                    ((440, 380), (720, 550), (5, 3))):
            for kw in (None, *peaks):
                with self.subTest(feeder=name, site_kw=kw), TemporaryDirectory() as directory:
                    omd = load_feeder(name)
                    if kw is not None:
                        ev._applySitePeak(omd['tree'], site, kw * 1000)
                    expected = gridlabd_snapshot(omd)
                    volts = ev._openDssFlow(omd, directory)[0]
                    actual = measurements(-opendss.dss.Circuit.TotalPower()[0], volts)
                    assert_match(self, expected, actual)

    @unittest.skipUnless(shutil.which('gridlabd'), 'Requires the local GridLAB-D executable')
    def test_phase_balance_reports_and_all_phase_voltages(self):
        for name, site, connection in zip(FEEDERS, ('Node632', 'ob702', 'node20944R1182'), ('Wye', 'Delta', 'Wye')):
            with self.subTest(feeder=name), TemporaryDirectory() as folder:
                omd = with_pv(name, site)
                reports, snapshots = {}, {}
                for engine in ('GridLAB-D', 'OpenDSS'):
                    path = Path(folder, engine)
                    self.assertTrue(phaseBalance.new(str(path)))
                    inputs = json.loads((path / 'allInputData.json').read_text())
                    inputs.update(powerFlowEngine=engine, rezSqIn='12', criticalNode=site, pvConnection=connection,
                                  strategy='decentralized', iterations='2',
                                  layoutAlgorithm='forceDirected' if name == 'ieee13' else 'geospatial')
                    (path / 'phase_balance_test.omd').write_text(json.dumps(omd))
                    out = phaseBalance.work(str(path), inputs)
                    self.assertIn('pvA', out['inverter_table'])
                    reports[engine] = report = out['service_cost']
                    self.assertEqual(report['distributed_gen']['controlled'], '14,500.00')
                    self.assertNotEqual(report['VARs']['controlled'], report['VARs']['solar'])
                    for case in ('base', 'solar', 'controlled'):
                        volts = voltageDrop._readDump(path / ('voltDump_' + case + '.csv'))
                        kw = phaseBalance.floats(report['substation_watts'][case]) / 1000
                        snapshots[engine, case] = measurements(kw, volts)
                for case in ('base', 'solar', 'controlled'):
                    assert_match(self, snapshots['GridLAB-D', case], snapshots['OpenDSS', case])
                    for key, cases in reports['GridLAB-D'].items():
                        expected, actual = cases[case], reports['OpenDSS'][key][case]
                        if expected == 'N/A':
                            self.assertEqual(actual, expected)
                        else:
                            value = phaseBalance.floats(str(expected))
                            self.assertAlmostEqual(value, phaseBalance.floats(str(actual)), delta=.01 * abs(value),
                                                   msg=(name, case, key))
