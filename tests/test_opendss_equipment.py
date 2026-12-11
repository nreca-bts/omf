"""Compare electrical results before and after DSS → OMD → DSS conversion."""
from pathlib import Path
import tempfile
import unittest

import opendssdirect as dss

from omf.solvers.opendss import dssConvert


class EquipmentTests(unittest.TestCase):
    def solve(self, path):
        circuit = dss.NewContext()
        circuit.Basic.AllowChangeDir(False)
        circuit.Text.Commands(f'redirect "{path}"\ncalcvoltagebases\nsolve')
        self.assertTrue(circuit.Solution.Converged())
        circuit.Circuit.SetActiveBus('secondary')
        return (*circuit.Circuit.TotalPower(), *circuit.Bus.puVmagAngle()[::2])

    def check_round_trip(self, equipment):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, 'source.dss')
            omd = Path(folder, 'feeder.omd')
            result = Path(folder, 'export.dss')
            source.write_text(f"""clear
new circuit.case basekv=4.16 bus1=source
new line.main bus1=source bus2=primary length=.1 units=mi
{equipment}
new load.house phases=1 bus1=secondary.2 kw=50 kv=.277 pf=1
set voltagebases=[4.16,.48]
""")
            before = self.solve(source)
            self.assertAlmostEqual(-before[0], 50, delta=1)
            topology = dssConvert.dssToOmd(source, omd)
            graph = dssConvert.dss_to_networkx(None, omd=topology)
            self.assertTrue(graph.has_edge('primary', 'secondary'))
            dssConvert.treeToDss(dssConvert.omdToTree(omd), result)
            after = self.solve(result)
            self.assertEqual(len(before), len(after))
            for actual, expected in zip(after, before):
                self.assertAlmostEqual(actual, expected, places=5)

    def test_fourth_winding_keeps_its_load(self):
        self.check_round_trip("""new transformer.t phases=3 windings=4
~ buses=[primary,aux1,aux2,secondary] kvs=[4.16,.48,.48,.48]
~ kvas=[500,500,500,500] xscarray=[7,7,7,7,7,7]""")

    def test_winding_settings_in_reusable_transformer_code(self):
        self.check_round_trip("""new xfmrcode.design phases=3 windings=2
~ wdg=1 kv=4.16 kva=500 %r=.35
~ wdg=2 kv=.48 kva=500 %r=.1
new transformer.t xfmrcode=design buses=[primary,secondary]""")

    def test_autotransformer_windings(self):
        self.check_round_trip("""new autotrans.t phases=3 windings=2
~ wdg=1 bus=primary kv=4.16 kva=500
~ wdg=2 bus=secondary kv=.48 kva=500""")

    def test_sensor_and_controllers_keep_their_monitored_element(self):
        self.check_round_trip("""new transformer.t buses=[primary,secondary] kvs=[4.16,.48] kvas=[500,500]
new sensor.s element=line.main terminal=1 kvbase=4.16
new generator.gen bus1=primary kv=4.16 kw=.1 pf=1
new gendispatcher.dispatch element=line.main terminal=1
new storage.a bus1=primary kv=4.16 kwrated=20 kwhrated=50
new storagecontroller.ds element=line.main terminal=1""")
