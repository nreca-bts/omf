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

    def test_radial_downline_follows_the_source_across_reversed_connections(self):
        result = downline("""new circuit.test bus1=source
new line.first bus1=mid bus2=source
new transformer.backwards windings=2 buses=[far,mid]
new load.local bus1=mid kw=5
new load.remote bus1=far kw=8
new generator.dg bus1=far kw=3
""")
        self.assertEqual(result, {'source': 10, 'mid': 10, 'far': 5})

    def test_source_edit_and_device_commands_control_the_final_topology(self):
        result = downline("""new circuit.test
edit vsource.source bus1=supply
new line.head bus1=mid bus2=supply
new line.drop bus1=mid bus2=far
new load.a bus1=mid kw=10
new load.b bus1=far kw=20
new generator.c bus1=mid kw=4
disable line.drop
disable load.a
enable load.a
disable generator.c
""")
        self.assertEqual(result, {'supply': 10, 'mid': 10, 'far': 20})

    def test_winding_bus_edits_and_quoted_bus_names(self):
        result = downline("""new circuit.case bus1=source
new transformer.t windings=3 buses=[source,old,"north side.1"]
edit transformer.t wdg=2 bus="south side.2"
new load.s bus1="south side.2" kw=6
new load.n bus1="north side.1" kw=3
""")
        self.assertEqual(result['source'], 9)
        self.assertFalse(any('"' in name for name in result))

    def test_open_tertiary_keeps_the_secondary_connected(self):
        result = downline("""new circuit.case bus1=source
new transformer.t windings=3 buses=[source,one,two]
open transformer.t 3
new load.a bus1=one kw=8
new load.b bus1=two kw=4
""")
        self.assertEqual(result, {'source': 8, 'one': 8, 'two': 4})

    def test_series_reactor_and_shunt_do_not_break_radial_orientation(self):
        result = downline("""new circuit.case bus1=source
new reactor.tie bus1=middle bus2=source x=1
new capacitor.shunt bus1=middle bus2=middle.0.0.0 kvar=5
new line.end bus1=far bus2=middle
new load.a bus1=far kw=7
""")
        self.assertEqual(result, {'source': 7, 'middle': 7, 'far': 7})

    def test_nominal_kw_respects_power_specification_and_edit_order(self):
        result = downline("""new circuit.case bus1=source
new load.a bus1=source kva=10 pf=-.8
new load.b bus1=source kw=3
edit load.b kva=20 pf=.75
new load.c bus1=source kva=50 pf=.8
edit load.c kw=2
new load.d bus1=source kwh=720 kwhdays=30 cfactor=4
""")
        self.assertAlmostEqual(result['source'], 8 + 15 + 2 + 4)

    def test_clear_discards_prior_devices_and_switch_positions(self):
        result = downline("""new circuit.first bus1=source
new line.main bus1=source bus2=discard
new load.old bus1=source kw=14
open line.main 1
clear
new circuit.second bus1=source
new line.main bus1=source bus2=customer
new load.new bus1=customer kw=7
""")
        self.assertEqual(result, {'source': 7, 'customer': 7})

    def test_load_template_and_edited_bus_alias(self):
        result = downline("""new circuit.test bus1=source
new line.service bus1=source bus2=customer
new load.base bus1=customer kw=24 pf=.8
new load.copy bus1=old like=base
edit load.copy bus=customer
disable load.base
""")
        self.assertEqual(result['source'], 24)
        self.assertEqual(result['customer'], 24)

    def test_class_qualified_device_name_collision_does_not_remove_a_load(self):
        result = downline("""new circuit.test bus1=source
new line.service bus1=source bus2=b
new load.load.b bus1=b kw=20
new load.b bus1=b kw=10
""")
        self.assertEqual(result['source'], 30)
