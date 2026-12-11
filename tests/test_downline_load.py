import json
from pathlib import Path
import tempfile
import unittest

from omf.models import hostingCapacity
from omf.solvers.opendss import dssConvert


def downline(text):
    with tempfile.TemporaryDirectory() as directory:
        tree = dssConvert.evilDssTreeToGldTree(dssConvert.dssToTree(text, is_path=False))
        Path(directory, 'feeder.omd').write_text(json.dumps({'tree': tree}))
        result = hostingCapacity.run_downlineLoadAlgorithm(directory, {}, {})
        return result.set_index('bus')['kw'].to_dict()


class DownlineLoadTests(unittest.TestCase):
    def test_unmapped_bus_terminals_and_tertiaries(self):
        result = downline("""new object=line.l bus1=source.1.2.3 bus2=primary.1.2.3
new object=transformer.t windings=3 buses=[primary.2,001.1,002.1]
new object=load.x bus1=001.1 kw=5
new object=load.y bus1=002.1 kw=3
""")
        self.assertEqual(result, {'source': 8, 'primary': 8, '001': 5, '002': 3})

    def test_bus_load_and_generator_can_have_the_same_name(self):
        result = downline("""new object=line.l bus1=source bus2=b
new object=load.b bus1=b kw=5
new object=generator.b bus1=b kw=2
""")
        self.assertEqual(result, {'source': 3, 'b': 3})

    def test_disabled_equipment_and_open_ties_do_not_add_load(self):
        result = downline("""new object=line.l bus1=source bus2=b
new object=line.tie bus1=source bus2=c
new object=load.x bus1=b kw=5
new object=load.disabled bus1=b kw=25 enabled=no
new object=load.y bus1=c kw=30
edit object=load.x kw=7
open object=line.l term=1
close object=line.l term=1
open object=line.tie term=1
""")
        self.assertEqual(result, {'source': 7, 'b': 7, 'c': 30})

    def test_downline_load_includes_autotransformers_and_later_windings(self):
        result = downline("""new circuit.test bus1=source
new autotrans.a windings=2 buses=[source,primary]
new transformer.t windings=4 buses=[primary,north,south,east]
new load.a bus1=north kw=3
new load.b bus1=south kw=5
new load.c bus1=east kw=12
""")
        self.assertEqual(result['primary'], 20)
        self.assertEqual(result['source'], 20)
