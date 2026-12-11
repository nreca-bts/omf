import tempfile
import unittest
from pathlib import Path

from omf.solvers.opendss import dssConvert as convert


def round_trip(text):
    original = convert.dssToTree(text, is_path=False)
    return convert.evilGldTreeToDssTree(convert.evilDssTreeToGldTree(original))


class DssConversionTests(unittest.TestCase):
    def test_implicit_phases_and_explicit_nodes_round_trip_together(self):
        text = """new object=line.a bus1=source bus2=primary.1.2.3
new object=transformer.t windings=3 buses=[primary,secondary,tertiary.3.0]
new object=regcontrol.reg transformer=t bus=secondary
new object=load.a bus1=secondary
"""
        self.assertEqual(round_trip(text), convert.dssToTree(text, is_path=False))

    def test_edit_and_switch_commands_keep_their_targets_and_order(self):
        text = """new object=circuit.test bus1=a
edit object=vsource.source pu=1.04
new object=line.a bus1=a bus2=b
open object=line.a term=1
close object=line.a term=1
edit object=line.a normamps=50
open object=line.a term=1
"""
        self.assertEqual(round_trip(text), convert.dssToTree(text, is_path=False))

    def test_shunts_and_two_terminal_sources_keep_their_bus_connections(self):
        text = """new object=reactor.shunt bus1=customer kvar=150
new object=capacitor.bank.2 bus1=customer.1.2.3 bus2=customer.0.0.0 kvar=150
new object=vsource.aux bus1=customer bus2=customer.0.0.0 pu=1.01
"""
        self.assertEqual(round_trip(text), convert.dssToTree(text, is_path=False))

    def test_meter_coordinates_follow_its_terminal_with_reused_equipment_names(self):
        text = """new object=line.service bus1=source bus2=town
setbusxy bus=source x=0 y=0
setbusxy bus=town x=10 y=5
new object=load.town bus1=town kw=40
new object=energymeter.service element=line.service terminal=2
"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'model.dss')
            path.write_text(text)
            rows = convert.dssToOmd(path, None, write_out=False).values()
        for row in rows:
            if row['object'] in ('load', 'energymeter'):
                self.assertAlmostEqual(float(row['longitude']), 10, delta=.0002)
                self.assertAlmostEqual(float(row['latitude']), 5, delta=.0002)

    def test_native_targets_and_per_winding_edits_survive_import(self):
        text = """New Transformer.Service Phases=3 Windings=2 XHL=2
~ Wdg=1 Bus="North Side.1.2.3" kV=12.47 kVA=250 %R=.5
~ Wdg=2 Bus="South Side.1.2.3" kV=.48 kVA=250 %R=.75
New Loadshape.day npts=3 mult=(0.25 0.75 1.0)
Open Line.tie 2
"""
        rows = round_trip(text)
        self.assertEqual(rows[0]['buses'], '["north side.1.2.3","south side.1.2.3"]')
        self.assertEqual([(r['wdg'], r['kv'], r['%r']) for r in rows if r['!CMD'] == 'edit'],
                         [('1', '12.47', '.5'), ('2', '.48', '.75')])
        self.assertEqual(rows[3]['mult'], '(0.25 0.75 1.0)')
        self.assertEqual(rows[4], {'!CMD': 'open', 'object': 'line.tie', 'term': '2'})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'case.dss')
            convert.treeToDss(rows, path)
            self.assertEqual(convert.dssToTree(path), rows)
