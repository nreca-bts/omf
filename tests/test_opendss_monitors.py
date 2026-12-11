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

    def test_voltage_current_and_reactive_power_follow_their_conductors(self):
        self.simulate("""new object=load.two bus1=b.3.1 phases=2 kv=12.47 kw=6 pf=1
new object=generator.g bus1=b.2 phases=1 kv=7.2 kw=3 pf=0.8""")
        load = pd.read_csv(self.folder / 'timeseries_load.csv')
        gen = pd.read_csv(self.folder / 'timeseries_gen.csv')
        self.assertAlmostEqual(load['VAngle3'][0], 120, places=1)
        self.assertAlmostEqual(load['VAngle1'][0], 0, places=1)
        self.assertTrue(load[['V2', 'I2', 'VAngle2', 'IAngle2']].isna().all().all())
        self.assertAlmostEqual(gen['Q2(kvar)'][0], -2.25, places=3)
        self.assertTrue(gen[['Q1(kvar)', 'Q3(kvar)']].isna().all().all())
