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
