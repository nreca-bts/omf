"""Numerical checks for steady-state inverter and island operation. No external services."""
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from omf.models import derInterconnection as der, hostingCapacity as hosting
from omf.solvers import opendss
from omf.solvers.opendss import inverterControls as controls


CIRCUIT = """clear
new object=circuit.test bus1=source phases=3 basekv=4.16 pu=1.02
new object=line.main bus1=source bus2=b phases=3 r1=1 x1=1 r0=1 x0=1 c1=0 c0=0 normamps=999
new object=load.house bus1=b phases=3 kv=4.16 kw=15 pf=1
set voltagebases=[4.16]
"""


class InverterControls(unittest.TestCase):
    def test_category_b_points_and_priority(self):
        vv = controls.settings(dict(inverterControl='voltVar', inverterKvaRatio=1))
        for voltage, expected in [(.90, 44), (.92, 44), (.95, 22), (.98, 0), (1.02, 0),
                                  (1.05, -22), (1.08, -44), (1.11, -44)]:
            with self.subTest(voltage=voltage):
                power = controls.target(voltage, 100, vv)
                self.assertAlmostEqual(power.imag, expected)
                self.assertAlmostEqual(abs(power), 100)
        vw = controls.settings(dict(inverterControl='voltWatt'))
        for voltage, expected in [(1.06, 100), (1.08, 60), (1.10, 20), (1.12, 20)]:
            self.assertAlmostEqual(controls.target(voltage, 100, vw).real, expected)
        self.assertAlmostEqual(controls.target(1.08, 100, vw, .4).real, 40)

    def test_legacy_defaults_and_invalid_inputs(self):
        self.assertIsNone(controls.settings({}))
        self.assertIsNone(controls.settings(dict(inverterControl='fixed', inverterKvaRatio='')))
        for ratio in ('NaN', 'inf', '1.1\nsolve', 0, .9, 2.1):
            with self.subTest(ratio=ratio), self.assertRaises(ValueError):
                controls.settings(dict(inverterControl='voltVar', inverterKvaRatio=ratio))
        with self.assertRaises(ValueError):
            controls.settings(dict(inverterControl='bad'))
        control = controls.settings(dict(inverterControl='voltVar'))
        with self.assertRaisesRegex(ValueError, 'terminal voltage'):
            controls.terminalPu([.2, 1.4, 1.4])
        with self.assertRaisesRegex(ValueError, 'terminal voltage'):
            controls.settle(lambda power: [math.nan], 100, control)
        with self.assertRaisesRegex(ValueError, 'did not converge'):
            controls.settle(lambda power: [.90 if power.imag <= 0 else 1.10], 100, control)


class HostingInverters(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name, 'case.dss')
        self.path.write_text(CIRCUIT)

    def test_solved_voltage_limit_changes_and_selects_last_feasible_operating_point(self):
        fixed = opendss.get_hosting_capacity_of_single_bus(self.path, 'b', 2000)
        self.assertNotIn('kvar', fixed)
        self.assertAlmostEqual(fixed['max_kw'], 567.25, delta=.3)
        convert = opendss.dssConvert
        tree = convert.evilDssTreeToGldTree(convert.dssToTree(CIRCUIT, is_path=False))
        self.path.with_suffix('.omd').write_text(json.dumps(dict(tree=tree)))
        inputs = dict(runModelBasedAlgorithm='on', modelBasedHCMaxTestKw=2000, inverterControl='voltVar')
        output = {}
        hosting.run_modelBasedAlgorithm(self.path.parent, inputs, output)
        row, = output['modelBasedHCResults']
        self.assertTrue(row['voltage_limited'])
        self.assertAlmostEqual(row['max_kw'], 771, delta=.3)
        self.assertEqual(row['kw'], row['max_kw'])
        self.assertLessEqual(row['pu'], 1.05)
        self.assertAlmostEqual(row['pu'], 1.05, delta=.00002)
        self.assertAlmostEqual(row['kvar'], -row['kw'] * 1.1 * .22, delta=.15)
        self.assertIn('curtailed_kw', (self.path.parent/'output_tradHC.csv').read_text())
        self.assertIn('Volt–VAR uses', hosting.template.render(
            allInputDataDict=inputs, allOutputDataDict=output, modelStatus='finished'))

    def test_volt_watt_changes_open_dss_injection_but_still_exceeds_ansi_limit(self):
        control = controls.settings(dict(inverterControl='voltWatt'))
        trial = opendss.check_hosting_capacity_of_single_bus(self.path, 'b', 1300, control)
        self.assertTrue(trial['voltage_limited'])
        point = trial['operating']
        self.assertGreater(point['iterations'], 1)
        self.assertAlmostEqual(point['kw'], 1300 * (1 - 20 * (point['pu'] - 1.06)), delta=.02)
        self.assertAlmostEqual(point['curtailed_kw'], 302.75, delta=.3)
        opendss.dss.Circuit.SetActiveElement('generator.omf_hostcap')
        self.assertAlmostEqual(-sum(opendss.dss.CktElement.Powers()[::2]), point['kw'], delta=.05)

    def test_two_wire_delta_inverter_measures_across_the_wires(self):
        self.path.write_text("""clear
new circuit.test bus1=source basekv=4.16 pu=1.025
new line.pair bus1=source.1.3 bus2=site.1.3 phases=2 length=1 r1=5 r0=5 x1=2 x0=2 c1=0 c0=0
new load.site bus1=site.1.3 phases=1 conn=delta kv=4.16 kw=5 pf=1
new load.unused bus1=site.1 phases=1 conn=wye kv=2.4 kw=5 enabled=no
set voltagebases=[4.16]
""")
        control = controls.settings(dict(inverterControl='voltVar'))
        trial = opendss.check_hosting_capacity_of_single_bus(self.path, 'site', 50, control)
        point = trial['operating']
        opendss.dss.Circuit.SetActiveElement('generator.omf_hostcap')
        element = opendss.dss.CktElement
        self.assertEqual(element.NumPhases(), 1)
        self.assertEqual(set(element.NodeOrder()), {1, 3})
        v = element.Voltages()
        line_pu = abs(complex(*v[:2]) - complex(*v[2:4])) / 4160
        # The unequal phase-to-ground magnitudes average 1.042 pu, while the inverter sees 1.047 pu.
        self.assertAlmostEqual(point['pu'], line_pu, places=7)
        self.assertAlmostEqual(point['kvar'], -55 * .44 * (line_pu - 1.02) / .06, delta=.002)
        self.assertAlmostEqual(-sum(element.Powers()[1::2]), point['kvar'], delta=.002)

    def test_no_feasible_injection_does_not_report_the_last_violating_voltage(self):
        self.path.write_text(CIRCUIT.replace('pu=1.02', 'pu=1.08'))
        control = controls.settings(dict(inverterControl='voltVar'))
        result = opendss.get_hosting_capacity_of_single_bus(self.path, 'b', 1, control)
        self.assertEqual(result['max_kw'], 0)
        self.assertIsNone(result['pu'])
        self.assertEqual(result['iterations'], 0)


class IslandStudies(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.tree = {
            '1': dict(object='node', name='grid', phases='ABC', bustype='SWING', nominal_voltage='7200'),
            '2': dict(object='node', name='poi', phases='ABC', nominal_voltage='7200'),
            '3': dict(object='meter', name='meter', phases='ABC', nominal_voltage='7200'),
            '4': {'object': 'switch', 'name': 'tie', 'from': 'grid', 'to': 'poi', 'phases': 'ABC'},
            '5': {'object': 'switch', 'name': 'step', 'from': 'poi', 'to': 'meter', 'phases': 'ABC'},
            '6': dict(object='inverter', name='inv', parent='meter', phases='ABC'),
            '7': dict(object='solar', name='pv', parent='inv', area='20000 sf'),
            '8': dict(object='load', name='local', parent='poi', phases='ABC', nominal_voltage='7200',
                      constant_power_A='30+0j kVA', constant_power_B='30+0j kVA', constant_power_C='30+0j kVA'),
            '9': dict(object='load', name='outside', parent='grid', phases='ABC', nominal_voltage='7200',
                      constant_power_A='500+0j kVA')
        }
        self.inputs = dict(newGeneration='pv', newGenerationStepUp='step', newGenerationBreaker='tie',
                           newGenerationInsolation=30, thermalThreshold=100, tapThreshold=2, flickerThreshold=2,
                           faultCurrentThreshold=10, faultVoltsThreshold=110, sourceR1=1, sourceX1=1, sourceR0=2, sourceX0=2,
                           operatingMode='island', gridFormingBus='poi', islandBoundary='tie', gridFormingKva=100,
                           islandVoltagePu=1.08, islandFrequencyHz=59.9, inverterControl='voltVarWatt')

    def study(self):
        (self.folder/'case.omd').write_text(json.dumps(dict(tree=self.tree)))
        with patch.object(der, '_draw_plot') as plot:
            plot.return_value.savefig.side_effect = lambda path: Path(path).touch()
            return der.work(str(self.folder), self.inputs)

    def test_open_boundary_isolates_utility_but_load_remains_energized_on_trip(self):
        result = self.study()
        self.assertEqual(result['island']['excludedCount'], 2)
        on, off = result['islandSnapshots'][:2]
        self.assertAlmostEqual(off['kw'], 90, delta=.05)
        self.assertAlmostEqual(off['terminalPu'], 1.08, delta=.001)
        self.assertAlmostEqual(off['frequencyHz'], 59.9)
        self.assertFalse(off['overloaded'])
        point = result['inverterSnapshots'][0]
        self.assertLess(point['kvar'], -150)
        self.assertGreater(point['curtailed_kw'], 120)
        self.assertAlmostEqual(on['kw'], 90 - point['kw'], delta=.1)
        self.assertAlmostEqual(on['kvar'], -point['kvar'], delta=.1)
        self.assertTrue(on['overloaded'])
        self.assertEqual(len(result['faultBreaker']), 8)
        self.assertTrue(all(row[2:] == [0, 0, 0] for row in result['faultBreaker']))
        self.assertGreater(result['faultStepUp'][0][2], 0)
        self.assertAlmostEqual(result['faultStepUp'][0][3], 0, delta=.001)
        circuit = (self.folder/'circuit.dss').read_text()
        self.assertNotIn('grid', circuit)
        self.assertIn('set frequency=59.9', circuit)
        self.assertEqual(opendss.dss.Vsources.Count(), 1)
        self.assertAlmostEqual(opendss.dss.Vsources.PU(), 1.08)
        self.assertAlmostEqual(opendss.dss.Vsources.Frequency(), 59.9)
        html = der.template.render(allInputDataDict=self.inputs, allOutputDataDict=result, modelStatus='finished')
        self.assertIn('Grid-forming Island', html)
        self.assertIn('Overload', html)
        self.assertIn('Solar Dispatch · Volt–VAR and volt–watt', html)
        self.assertNotIn('substation stays connected', html)

    def test_full_feeder_replaces_swing_and_uses_correct_source_for_faults(self):
        self.inputs.update(gridFormingBus='', islandBoundary='', islandFrequencyHz=60, islandVoltagePu=.96,
                           inverterControl='voltVar')
        self.tree.pop('8')
        self.tree.pop('9')
        result = self.study()
        self.assertGreater(result['inverterSnapshots'][0]['kvar'], 0)
        for _, fault, _, off, _ in result['faultBreaker']:
            z = abs(1 + 1j) * (1 if fault == 'TLG' else 4/3)
            self.assertAlmostEqual(off, .96 * 7200 / z, delta=1)
        self.assertAlmostEqual(result['islandSnapshots'][1]['terminalPu'], .96, places=5)

    def test_single_phase_existing_open_link_and_fixed_power_factor_dispatch(self):
        self.inputs.update(islandBoundary='', inverterControl='fixed', dispatchPct=50)
        self.tree['4']['status'] = 'OPEN'
        self.tree.pop('8')
        for key in ('2', '3', '4', '5', '6'):
            self.tree[key]['phases'] = 'C'
        self.tree['6']['power_factor'] = '.9'
        result = self.study()
        point = result['inverterSnapshots'][0]
        self.assertAlmostEqual(point['kw'], point['availableKw'] / 2)
        self.assertAlmostEqual(point['kw'] / math.hypot(point['kw'], point['kvar']), .9)
        self.assertAlmostEqual(result['islandSnapshots'][0]['kw'], -point['kw'], delta=.05)
        self.assertTrue(all(row[5] is None for row in result['faultPOIVolts']))

    def test_inverter_control_operates_when_grid_connected(self):
        self.inputs.update(operatingMode='grid', sourceR1=18, sourceX1=4, sourceR0=18, sourceX0=4,
                           inverterControl='voltVar', dispatchPct=80)
        self.tree.pop('8')
        self.tree.pop('9')
        result = self.study()
        point = result['inverterSnapshots'][0]
        self.assertAlmostEqual(point['kw'], .8 * point['availableKw'])
        self.assertNotIn('island', result)
        # This operating point is near the knee. Absorption must follow the solved local voltage.
        self.assertLess(point['kvar'], 0)
        self.assertAlmostEqual(point['kvar'], -point['kva'] * .44 * (point['pu'] - 1.02) / .06, delta=.01)

    def test_unsolved_off_fault_omits_both_states_and_preserves_other_pairs(self):
        original = der._fault
        def failed_on_trip(poi, phases, *args):
            solve = original(poi, phases, *args)
            def after(buses, elements):
                if phases == 'B' and not opendss.dss.Generators.Count():
                    raise der._UnsolvedFault()
                solve(buses, elements)
            return after
        with patch.object(der, '_fault', side_effect=failed_on_trip):
            result = self.study()
        self.assertEqual(len(result['islandSnapshots']), 4)
        self.assertEqual(len(result['faultBreaker']), 6)
        self.assertEqual(len(result['faultStepUp']), 6)
        self.assertEqual(len(result['faultPOIVolts']), 12)
        self.assertFalse(any(row[2] == 'SLG-B' for row in result['faultPOIVolts']))
        self.assertTrue(any('DER Off, fault SLG-B' in note for note in result['notes']))
        self.assertEqual(result['omittedFaults'], ['Peak load, SLG-B', 'Min load, SLG-B'])

    def test_source_rating_is_checked_on_the_busiest_phase(self):
        self.tree['8'].update(constant_power_A='90+0j kVA', constant_power_B='0', constant_power_C='0')
        off = self.study()['islandSnapshots'][1]
        self.assertAlmostEqual(off['kw'], 90, delta=.05)
        self.assertAlmostEqual(off['requiredKva'], 270, delta=.1)
        self.assertTrue(off['overloaded'])

    def test_invalid_or_disconnected_island_rejected(self):
        for changes in [dict(gridFormingKva=0), dict(islandVoltagePu='nan'), dict(islandFrequencyHz=50),
                        dict(gridFormingBus='absent'), dict(islandBoundary='absent'), dict(operatingMode='bad'),
                        dict(gridFormingBus='grid'), dict(sourceX0=''), dict(dispatchPct=101), dict(dispatchPct=0),
                        dict(sourceR1='', sourceX1='', sourceR0='', sourceX0='')]:
            with self.subTest(changes=changes), patch.dict(self.inputs, changes), self.assertRaises(ValueError):
                self.study()
        self.tree['10'] = dict(self.tree['4'], name='bypass')
        with self.assertRaisesRegex(ValueError, 'alternate paths'):
            self.study()

    def test_grid_mode_old_study_and_saved_output(self):
        for field in ['operatingMode', 'gridFormingBus', 'islandBoundary', 'gridFormingKva',
                      'islandVoltagePu', 'islandFrequencyHz', 'inverterControl']:
            self.inputs.pop(field)
        result = self.study()
        self.assertNotIn('island', result)
        self.assertNotIn('inverterSnapshots', result)
        html = der.template.render(allInputDataDict=self.inputs, allOutputDataDict=result, modelStatus='finished')
        self.assertIn('substation stays connected', html)
        self.assertNotIn('Grid-forming Island', html)
        self.assertIn('value="fixed" selected', html)
