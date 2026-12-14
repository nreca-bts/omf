import os
import tempfile
import unittest
from pathlib import Path

from omf.models import workPlan


class WorkPlanTests(unittest.TestCase):
    def test_new_service_on_a_bus_without_a_transformer(self):
        with tempfile.TemporaryDirectory() as folder:
            circuit = Path(folder, "simple.dss")
            circuit.write_text("""clear
new circuit.fixture bus1=source basekv=12.47 pu=1 phases=3
new line.a bus1=source bus2=0012 phases=3 length=0.1 units=mi normamps=200
new load.newload0 bus1=source phases=3 kv=12.47 kw=30 pf=1 status=fixed
set voltagebases=[12.47]
calcvoltagebases
solve
""")
            buses = set()
            cwd = os.getcwd()
            try:
                self.assertTrue(workPlan.solveYear(str(circuit), 1.5, [("0012", 10, .95)], buses))
                self.assertEqual(buses, {"0012"})
                # Forecast growth raises the existing 30 kW load to 45 kW. New service adds its specified 10 kW.
                self.assertAlmostEqual(-workPlan.opendss.dss.Circuit.TotalPower()[0], 55, delta=.1)
            finally:
                os.chdir(cwd)

    def test_disabled_customers_do_not_trigger_a_voltage_project(self):
        with tempfile.TemporaryDirectory() as folder:
            circuit = Path(folder, "idle.dss")
            circuit.write_text("""clear
new circuit.fixture bus1=source basekv=12.47 pu=0.96 phases=3
new line.a bus1=source bus2="old site" phases=3 length=0.1 units=mi normamps=200
new transformer.spare windings=2 buses=[source,second] kvs=[12.47,4.16] kvas=[500,500] enabled=no
new transformer.service windings=2 buses=[source,secondary] kvs=[12.47,0.48] kvas=[100,100] enabled=no
new load.x bus1="old site" phases=3 kv=12.47 kw=30 pf=1 enabled=no
set voltagebases=[12.47]
calcvoltagebases
solve
""")
            cwd = os.getcwd()
            try:
                self.assertTrue(workPlan.solveYear(circuit, 1, []))
                tree = workPlan.opendss.dssConvert.dssToTree(circuit)
                lines, _, equipment, distribution, buses = workPlan.readCircuit(tree)
                self.assertEqual((equipment, distribution, buses), ({}, 0, set()))
                limits = {'Low voltage': 118, 'High voltage': 126, 'Line': 80, 'Power transformer': 105}
                self.assertEqual(workPlan.checkYear(buses, lines, equipment, limits)[0], {})

                # A new customer at the quoted terminal brings it back into the service checks.
                self.assertTrue(workPlan.solveYear(circuit, 1, [('old site', 10, 1)], buses))
                failed = workPlan.checkYear(buses, lines, equipment, limits)[0]
                self.assertEqual(set(failed), {('Low voltage', 'old site')})
                self.assertAlmostEqual(failed['Low voltage', 'old site'], 115.2, places=1)
                self.assertAlmostEqual(-workPlan.opendss.dss.Circuit.TotalPower()[0], 10, delta=.1)
            finally:
                os.chdir(cwd)

    def test_new_service_requires_each_connected_phase_to_be_live(self):
        # OpenDSS can converge and serve only 60 or 0 kW of the specified 90 kW.
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as folder:
            try:
                circuit = Path(folder, "service.dss")
                for opened in ("1", "1 1", "2 1"):
                    with self.subTest(opened=opened):
                        circuit.write_text(f"""clear
new circuit.fixture bus1=source basekv=12.47 pu=1 phases=3
new line.a bus1=source bus2=customer phases=3 length=0.1 units=mi normamps=200
open line.a {opened}
set voltagebases=[12.47]
calcvoltagebases
solve
""")
                        self.assertTrue(workPlan.solveYear(circuit, 1, []))
                        with self.assertRaisesRegex(ValueError, 'customer.*de-energized'):
                            workPlan.solveYear(circuit, 1, [('customer', 90, 1)])
            finally:
                os.chdir(cwd)

    def circuit(self, name):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        return Path(folder.name, name)

    def test_embedded_growth_cannot_scale_existing_or_new_loads_twice(self):
        circuit = self.circuit("growth.dss")
        circuit.write_text("""clear
new circuit.test bus1=source basekv=12.47
new growthshape.annual npts=2 year=(1 10) mult=(1.06 1.08)
new load.existing bus1=source kv=12.47 kw=300 pf=1 growth=annual
set year=9
solve
""")
        self.assertTrue(workPlan.solveYear(circuit, 1.5, [('source', 50, 1)]))
        self.assertAlmostEqual(-workPlan.opendss.dss.Circuit.TotalPower()[0], 500, delta=.1)

    def test_preserve_explicit_bus_voltage_while_calculating_others(self):
        circuit = self.circuit("bases.dss")
        circuit.write_text("""clear
new circuit.test bus1=source basekv=4.16
new line.a bus1=source bus2="new site" phases=3 length=0.1 units=mi normamps=200
makebuslist
setkvbase bus="new site" kvll=4.16
solve
""")
        # 4.16 kV is not in the OpenDSS default list. Recalculating this
        # service as 12.47 kV drops the actual new load to about 10 kW.
        buses = set()
        self.assertTrue(workPlan.solveYear(circuit, 1, [('new site', 90, 1)], buses))
        dss = workPlan.opendss.dss
        self.assertAlmostEqual(-dss.Circuit.TotalPower()[0], 90, delta=.1)
        found, low, _, _ = workPlan.checkYear(buses, {}, {}, {'Low voltage': 118, 'High voltage': 126})
        self.assertFalse(found)
        self.assertAlmostEqual(low['new site'], 120, delta=.1)
        dss.Circuit.SetActiveBus('source')
        self.assertGreater(dss.Bus.kVBase(), 0)

    def test_reversing_a_cable_does_not_hide_a_receiving_end_overload(self):
        circuit = self.circuit("cable.dss")
        for first, second in [('source', 'site'), ('site', 'source')]:
            with self.subTest(first=first):
                circuit.write_text(f"""clear
new circuit.test bus1=source basekv=12.47
new line.cable bus1={first} bus2={second} phases=3 length=5 units=mi normamps=100 c1=400 c0=180
new load.site bus1=site kv=12.47 kw=1350 pf=0.75
solve
""")
                self.assertTrue(workPlan.solveYear(circuit, 1, []))
                tree = workPlan.opendss.dssConvert.dssToTree(circuit)
                lines, _, equipment, _, buses = workPlan.readCircuit(tree)
                limits = {'Line': 82, 'Low voltage': 118, 'High voltage': 126}
                found = workPlan.checkYear(buses, lines, equipment, limits)[0]
                dss = workPlan.opendss.dss
                dss.Circuit.SetActiveElement('line.cable')
                amps = dss.CktElement.CurrentsMagAng()[::2]
                # Charging current partially offsets the load at the source.
                self.assertLess(min(amps), 82)
                self.assertGreater(max(amps), 82)
                self.assertAlmostEqual(found['Line', 'cable'], max(amps))
