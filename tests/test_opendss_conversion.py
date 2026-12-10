import unittest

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
