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

    def test_line_to_line_load_uses_phase_base_for_node_voltages(self):
        self.simulate('new load.alley phases=1 bus1=b.2.3 conn=delta kw=15 kv=12.47 pf=1')
        load = pd.read_csv(self.folder / 'timeseries_load.csv')
        self.assertAlmostEqual(load['V2(PU)'][0], 1, places=3)
        self.assertAlmostEqual(load['V3(PU)'][0], 1, places=3)
        self.assertTrue(load['V1(PU)'].isna().all())

    def test_monitors_follow_edits_and_the_implicit_source_once(self):
        self.simulate("""new load.home phases=1 bus1=b.2 kw=15 kv=7.2 pf=1
edit load.home kw=30
new load.shed bus1=b.1 phases=1 kw=10 kv=7.2
disable load.shed""")
        load = pd.read_csv(self.folder / 'timeseries_load.csv')
        self.assertEqual(load['Name'].tolist(), ['monload-home'] * 2)
        source = pd.read_csv(self.folder / 'timeseries_source.csv')
        self.assertEqual(source['Name'].tolist(), ['monvsource-source'] * 2)
        self.assertAlmostEqual(source['P2(kW)'][0], 30, places=2)

    def test_quoted_load_and_single_phase_source_use_the_correct_channel(self):
        self.simulate("""new "load.my house" phases=1 bus1=b.3 kw=6 kv=7.2 pf=1
new vsource.second phases=1 bus1=other.2 basekv=7.2 pu=1
new load.garage phases=1 bus1=other.2 kw=4 kv=7.2 pf=1""")
        load = pd.read_csv(self.folder / 'timeseries_load.csv')
        self.assertIn('monload-my house', set(load['Name']))
        source = pd.read_csv(self.folder / 'timeseries_source.csv')
        second = source[source['Name'] == 'monvsource-second']
        self.assertAlmostEqual(second['P2(kW)'].iloc[0], 4, places=3)
        self.assertTrue(second['P1(kW)'].isna().all())

    def test_capacitor_state_appears_in_the_shared_control_column(self):
        self.simulate('new capacitor.bank bus1=b phases=3 kv=12.47 kvar=50')
        control = pd.read_csv(self.folder / 'timeseries_control.csv')
        self.assertEqual(control['Tap(pu)'].tolist(), [1, 1])

    def test_declared_load_ratings_without_a_voltage_base_list(self):
        path = self.folder / 'feeder.dss'
        path.write_text("""clear
new circuit.test bus1=source basekv=4.16
new load.shop phases=3 bus1=source kv=4.16 kw=3 pf=1
new load.office phases=1 bus1=source.1 kv=2.4 kw=1 pf=1
new load.pump phases=1 bus1=source.2.3 conn=delta kv=4.16 kw=2 pf=1
""")
        opendss.newQstsPlot(path, 15, 1)
        load = pd.read_csv(self.folder / 'timeseries_load.csv').set_index('Name')
        self.assertAlmostEqual(load.loc['monload-shop', 'V1(PU)'], 1, places=4)
        self.assertAlmostEqual(load.loc['monload-office', 'V1(PU)'], 4.16 / 3**.5 / 2.4, places=4)
        self.assertAlmostEqual(load.loc['monload-pump', 'V2(PU)'], 1, places=4)

    def test_split_phase_load_reports_both_120_volt_legs(self):
        self.simulate("""new transformer.service phases=1 windings=3
~ buses=[b.1.0,secondary.1.0,secondary.0.2] kvs=[7.2,.12,.12] kvas=[25,25,25]
new load.dryer phases=1 bus1=secondary.1.2 kv=.24 kw=3 pf=1""")
        load = pd.read_csv(self.folder / 'timeseries_load.csv')
        for phase in (1, 2):
            self.assertAlmostEqual(load[f'V{phase}(PU)'][0], load[f'V{phase}'][0] / 120)
