import os
from pathlib import Path
import tempfile
import unittest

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
            with self.assertRaisesRegex(Exception, error):
                opendss.check_hosting_capacity_of_single_bus(self.path, '0012', 50)

    def test_partial_results_identify_unsolved_buses(self):
        self.path.write_text(CIRCUIT)
        failed = []
        rows = opendss.hosting_capacity_all(self.path, 1, ['missing', '0012'], failures=failed)
        self.assertEqual(failed, ['missing'])
        self.assertEqual([(r['bus'], r['max_kw']) for r in rows], [('0012', 1)])
