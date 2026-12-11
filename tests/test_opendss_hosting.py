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
