import json
import os
from pathlib import Path
import tempfile
import unittest

from omf.models import hostingCapacity
from omf.solvers import opendss


CIRCUIT = """clear
new object=circuit.test bus1=source basekv=12.47 phases=3
new object=line.main bus1=source bus2=0012 phases=3 length=.1 units=mi normamps=200
new object=load.a bus1=0012.3 phases=1 kv=7.2 kw=5 pf=.9
set voltagebases=[12.47]
"""


class HostingSolveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        self.path = Path(temp.name) / 'test.dss'

    def test_failed_solves_are_not_feasible_trials(self):
        for command, error in (('set maxiterations=1', 'converge'),
                               ('new object=load.bad bus1=source unknown=1', 'unknown')):
            self.path.write_text(CIRCUIT + command + '\n')
            original = os.getcwd()
            with self.assertRaisesRegex(Exception, error):
                opendss.check_hosting_capacity_of_single_bus(self.path, '0012', 50)
            self.assertEqual(os.getcwd(), original)

    def test_partial_results_identify_unsolved_buses(self):
        self.path.write_text(CIRCUIT)
        failed = []
        rows = opendss.hosting_capacity_all(self.path, 1, ['missing', '0012'], failures=failed)
        self.assertEqual(failed, ['missing'])
        self.assertEqual([(r['bus'], r['max_kw']) for r in rows], [('0012', 1)])

    def test_relative_model_directory_survives_repeated_trials(self):
        os.chdir(self.path.parent)
        model = Path('relative')
        model.mkdir()
        convert = opendss.dssConvert
        tree = convert.evilDssTreeToGldTree(convert.dssToTree(CIRCUIT, is_path=False))
        (model / 'case.omd').write_text(json.dumps({'tree': tree}))
        hostingCapacity.run_modelBasedAlgorithm(model, {'modelBasedHCMaxTestKw': 4}, {})
        self.assertEqual(Path.cwd(), self.path.parent)
        for report in ('output_tradHC.csv', 'colorByModelBased.csv'):
            self.assertIn('0012,4', (model / report).read_text())

    def test_trial_output_is_fixed_but_existing_generation_still_scales(self):
        import opendssdirect as dss

        # 10 A of reverse flow on a 12.47 kV three-phase line is about 216 kW.
        self.path.write_text("""clear
new circuit.test bus1=source basekv=12.47
new line.main bus1=source bus2=b length=.1 units=mi normamps=10
new load.house bus1=b kv=12.47 kw=15 pf=1
new generator.existing bus1=b kv=12.47 kw=20 pf=1
set voltagebases=[12.47]
set genmult=.5
""")
        result = opendss.get_hosting_capacity_of_single_bus(str(self.path), 'b', 500)
        self.assertTrue(result['thermally_limited'])
        self.assertAlmostEqual(result['max_kw'], 3**.5 * 12.47 * 10 + 15 - 10, delta=.25)
        dss.Circuit.SetActiveElement('generator.existing')
        self.assertAlmostEqual(sum(dss.CktElement.Powers()[::2]), -10, places=3)

    def test_load_buses_come_from_the_compiled_circuit(self):
        (self.path.parent / 'customers.dss').write_text("""new load.a bus=0012.1 phases=1 kv=7.2 kw=5
new load.b bus1=source enabled=no
""")
        self.path.write_text(CIRCUIT.split('new object=load')[0] +
                             'redirect customers.dss\nset voltagebases=[12.47]\n')
        original = os.getcwd()
        rows = opendss.hosting_capacity_all(self.path, 1)
        self.assertEqual([(r['bus'], r['max_kw']) for r in rows], [('0012', 1)])
        self.assertEqual(os.getcwd(), original)

    def test_trial_uses_the_bus_voltage_base_before_evaluating_thermal_limits(self):
        import opendssdirect as dss

        # Nearly lossless three-phase line with 1 kW of local consumption.
        # At the rating, 10 A flows back to the source on every phase.
        for kv in (.48, 24.9):
            with self.subTest(kv=kv):
                self.path.write_text(f"""clear
new circuit.test bus1=source basekv={kv}
new line.main bus1=source bus2=b length=.001 units=km normamps=10
new load.house bus1=b kv={kv} kw=1 pf=1
set voltagebases=[{kv}]
""")
                opendss.check_hosting_capacity_of_single_bus(self.path, 'b', 10)
                dss.Circuit.SetActiveElement('generator.omf_hostcap')
                self.assertAlmostEqual(-sum(dss.CktElement.Powers()[::2]), 10, places=3)
                result = opendss.get_hosting_capacity_of_single_bus(self.path, 'b', 500)
                self.assertTrue(result['thermally_limited'])
                self.assertAlmostEqual(result['max_kw'], 3**.5 * kv * 10 + 1, delta=.2)

    def test_explicit_bus_base_survives_a_trial_when_other_bases_are_missing(self):
        # The default list would map this bus to 12.47 kV, hiding the overvoltage.
        self.path.write_text("""clear
new circuit.test bus1=source basekv=4.16 pu=1.06
new line.a bus1=source bus2="new site" length=.1 units=mi normamps=200
makebuslist
setkvbase bus="new site" kvll=4.16
""")
        trial = opendss.check_hosting_capacity_of_single_bus(self.path, 'new site', 10)
        self.assertTrue(trial['voltage_limited'])

    def test_cable_limit_is_independent_of_terminal_order(self):
        # At 2,560 kW the source end carries 80.46 A and the site end 83.01 A.
        limits = []
        for first, second in [('source', 'site'), ('site', 'source')]:
            self.path.write_text(f"""clear
new circuit.test bus1=source basekv=12.47
new line.cable bus1={first} bus2={second} length=5 units=mi normamps=82 c1=400 c0=180
new load.site bus1=site kv=12.47 kw=1000 pf=.75
set voltagebases=[12.47]
""")
            result = opendss.get_hosting_capacity_of_single_bus(self.path, 'site', 2560)
            self.assertTrue(result['thermally_limited'])
            self.assertGreater(result['max_kw'], 2500)
            self.assertLess(result['max_kw'], 2550)
            limits.append(result['max_kw'])
        self.assertEqual(*limits)

    def test_voltage_limit_uses_unrounded_phase_readings(self):
        for pu, violated in ((1.049999, False), (1.050001, True)):
            with self.subTest(pu=pu):
                self.path.write_text(f"""clear
new circuit.test bus1=source basekv=12.47 pu={pu}
set voltagebases=[12.47]
""")
                trial = opendss.check_hosting_capacity_of_single_bus(self.path, 'source', 0)
                self.assertEqual(trial['voltage_limited'], violated)

    def test_delta_load_bus_does_not_gain_a_grounded_neutral(self):
        import opendssdirect as dss

        self.path.write_text("""clear
new circuit.test bus1=source basekv=12.47
new transformer.sub phases=3 buses=[source,b] conns=[delta,delta] kvs=[12.47,4.8] kvas=[500,500]
new load.house bus1=b kv=4.8 kw=30 conn=delta
set voltagebases=[12.47,4.8]
""")
        opendss.check_hosting_capacity_of_single_bus(self.path, 'b', 10)
        dss.Circuit.SetActiveElement('generator.omf_hostcap')
        self.assertEqual(dss.CktElement.NumConductors(), 3)
        self.assertAlmostEqual(-sum(dss.CktElement.Powers()[::2]), 10, places=3)

    def test_two_wire_delta_service_has_no_ground_return(self):
        import opendssdirect as dss

        # A single line-to-line service can export V_ll * I, plus local use.
        self.path.write_text("""clear
new circuit.test bus1=source basekv=12.47
new line.pair bus1=source.1.3 bus2=site.1.3 phases=2 length=.001 units=km normamps=10
new load.site bus1=site.1.3 phases=1 conn=delta kv=12.47 kw=5 pf=1
new load.unused bus1=site.1 phases=1 conn=wye kv=7.2 kw=5 enabled=no
set voltagebases=[12.47]
""")
        result = opendss.get_hosting_capacity_of_single_bus(self.path, 'site', 200)
        self.assertTrue(result['thermally_limited'])
        self.assertAlmostEqual(result['max_kw'], 12.47 * 10 + 5, delta=.2)
        dss.Circuit.SetActiveElement('generator.omf_hostcap')
        self.assertEqual(dss.CktElement.NumPhases(), 1)
        self.assertEqual(set(dss.CktElement.NodeOrder()), {1, 3})
