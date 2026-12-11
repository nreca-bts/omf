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
