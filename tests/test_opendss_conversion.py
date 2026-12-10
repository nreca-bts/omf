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
