import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from omf.solvers import opendss


class MonitorTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        self.folder = Path(temporary.name)

    def simulate(self, devices):
        path = self.folder / 'input.dss'
        path.write_text("""clear
new object=circuit.test bus1=source basekv=12.47 pu=1 phases=3
new object=line.a bus1=source bus2=b phases=3 length=0.1 units=mi
""" + devices + """
set voltagebases=[12.47]
calcvoltagebases
solve
""")
        opendss.newQstsPlot(str(path), 15, 2)

    def test_device_names_are_not_globally_unique_or_dash_free(self):
        self.simulate("""new object=load.a bus1=b.3 phases=1 kv=7.2 kw=5 pf=0.9
new object=generator.gen-1 bus1=b.2 phases=1 kv=7.2 kw=3 pf=0.9""")
        load = pd.read_csv(self.folder / 'timeseries_load.csv')
        gen = pd.read_csv(self.folder / 'timeseries_gen.csv')
        self.assertAlmostEqual(load['V3(PU)'][0], 1, places=3)
        self.assertEqual(gen['P2(kW)'].tolist(), [-3, -3])
