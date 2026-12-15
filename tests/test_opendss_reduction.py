import os
import tempfile
import unittest
from pathlib import Path

from omf.solvers import opendss
from omf.solvers.opendss import dssConvert


def tree(commands):
    return dssConvert.dssToTree(commands, is_path=False)


class ReductionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(folder.name)

    def powers(self, rows):
        path = Path('circuit.dss').resolve()
        dssConvert.treeToDss(rows, path)
        circuit = opendss._newContext()
        circuit.Text.Command(f'redirect "{path}"')
        circuit.Text.Command('solve')
        self.assertTrue(circuit.Solution.Converged())
        result = []
        index = circuit.Loads.First()
        while index:
            result.append((circuit.Loads.kW(), circuit.Loads.kvar()))
            index = circuit.Loads.Next()
        return result

    def test_transformer_loss_and_mixed_reactive_demand_in_both_modes(self):
        for combine in (False, True):
            with self.subTest(combine=combine):
                circuit = tree('''new circuit.test basekv=12.47 bus1=p
new transformer.service phases=1 windings=3 buses=[p.2.0,s.1.0,s.0.2] kvs=[7.2,.12,.12] conns=[wye,wye,wye] kvas=[50,25,25]
new load.a phases=1 bus1=s.1 kv=.12 kw=8 pf=.8
new load.b phases=1 bus1=s.2 kv=.12 kw=4 kvar=-1
''')
                self.assertEqual([round(p, 6) for p, q in self.powers(circuit)], [8, 4])
                reduced = opendss.rollUpLoadTransformer(circuit, combine)
                loads = [row for row in reduced if row['object'].startswith('load.')]
                self.assertEqual(len(loads), 1 if combine else 2)
                for load in loads:
                    self.assertEqual((load['bus1'], load['kv'], load['phases'], load['conn']), ('p.2.0', '7.2', '1', 'wye'))
                expected = [(12.3, 5)] if combine else [(8.2, 6), (4.1, -1)]
                actual = self.powers(reduced)
                for (p, q), (kw, kvar) in zip(actual, expected):
                    self.assertAlmostEqual(p, kw)
                    self.assertAlmostEqual(q, kvar)
                self.assertEqual(len(actual), len(expected))
                self.assertEqual([row['object'] for row in reduced], ['circuit.test'] + [row['object'] for row in loads])

    def test_three_phase_delta_and_unsuffixed_terminals(self):
        for primary in ('p', 'p.1.2.3'):
            with self.subTest(primary=primary):
                rows = tree(f'''new circuit.test basekv=12.47 bus1=p
new transformer.service phases=3 buses=[{primary} s] kvs=[12.47 .48] conns=[delta wye]
new load.a bus1=s phases=3 kv=.48 kw=40 kvar=5
''')
                reduced = opendss.rollUpLoadTransformer(rows)
                load = next(row for row in reduced if row.get('object') == 'load.a')
                self.assertEqual((load['bus1'], load['kv'], load['phases'], load['conn']), (primary, '12.47', '3', 'delta'))
                self.assertAlmostEqual(self.powers(reduced)[0][0], 41)

    def test_two_split_service_legs_share_one_primary_phase(self):
        rows = tree('''new transformer.service phases=1 windings=3 buses=[p.3.0,s.1.0,s.0.2] kvs=[7.2,.12,.12]
new load.a phases=2 bus1=s.1.2 kv=.208 kw=4 kvar=1
''')
        load, = opendss.rollUpLoadTransformer(rows)
        self.assertEqual((load['bus1'], load['phases'], load['kv']), ('p.3.0', '1', '7.2'))
        self.assertAlmostEqual(float(load['kw']), 4.1)

    def test_transformer_with_a_primary_load_or_other_secondary_device_is_not_removed(self):
        base = '''new circuit.test bus1=p
new transformer.service phases=1 buses=[p.1,s.1] conns=[wye,wye] kvs=[7.2,.12]
new load.a bus1=p.1 phases=1 kv=7.2 kw=10
new load.b bus1=s.1 phases=1 kv=.12 kw=3
new pvsystem.pv bus1=s.1 phases=1 kv=.12 pmpp=1
'''
        self.assertEqual(opendss.rollUpLoadTransformer(tree(base)), tree(base))

    def test_shape_and_kva_inputs_survive_reduction(self):
        rows = tree('''new circuit.test bus1=p basekv=12.47
new transformer.service phases=1 buses=[p.1.2,s.1] conns=[delta,wye] kvs=[12.47,.12]
new loadshape.day npts=2 interval=1 mult=(1,0)
new loadshape.night npts=2 interval=1 mult=(0,1)
new load.a phases=1 bus1=s.1 kv=.12 kva=10 pf=-.8 daily=day
new load.b phases=1 bus1=s.1 kv=.12 kw=10 kvar=4 daily=night
''')
        reduced = opendss.rollUpLoadTransformer(rows)
        loads = [row for row in reduced if row.get('object', '').startswith('load.')]
        self.assertEqual([(row['daily'], row['conn'], row['phases']) for row in loads],
                         [('day', 'delta', '1'), ('night', 'delta', '1')])
        for original, moved in zip(self.powers(rows), self.powers(reduced)):
            self.assertAlmostEqual(moved[0], original[0] * 1.025)
            self.assertAlmostEqual(moved[1], original[1])

    def test_reduction_preserves_attached_monitors_and_load_templates(self):
        base = '''new transformer.service phases=1 buses=[p.2,s.1] kvs=[7.2,.12]
new load.a phases=1 bus1=s.1 kv=.12 kw=4 pf=1
'''
        for extra in ('new monitor.m element=transformer.service terminal=2',
                      'new load.b like=a bus1=p.2 kv=7.2', 'new load.b like=a bus1=s.1'):
            with self.subTest(extra=extra):
                self.assertEqual(opendss.reduceCircuit(tree(base + extra)), tree(base + extra))

    def test_unbalanced_and_abbreviated_loads_keep_their_original_terminals(self):
        base = 'new transformer.service phases=3 buses=[p.1.2.3,s.1.2.3] kvs=[12.47,.48]\n'
        for extra in ('new load.a bus1=s.2 phases=1 kv=.277 kw=1',
                      'new load.a bus=s phases=3 kv=.48 kw=4',
                      'new line.l bus1=s bus2=t length=5\nnew load.a bus=t phases=3 kv=.48 kw=3'):
            with self.subTest(extra=extra):
                self.assertEqual(opendss.reduceCircuit(tree(base + extra)), tree(base + extra))

    def test_connection_annotations_round_trip_without_coordinates(self):
        commands = 'new line.a bus1=a.1 bus2=b.1 phases=1 length=1\nnew monitor.m element=line.a'
        annotated = opendss.applyCnxns(tree(commands))
        self.assertEqual(annotated[0]['!CNXNS'], '[monitor.m]')
        self.assertEqual(opendss.removeCnxns(annotated), tree(commands))

    def test_reduced_line_chain_is_independent_of_declaration_order_and_bus_coordinates(self):
        commands = '''new circuit.test bus1=p
new line.c bus1=b bus2=s length=3 units=km
new line.b bus1=a bus2=b length=2 units=km
new line.a bus1=p bus2=a length=1 units=km
new load.a bus1=s kv=12.47 kw=4
'''
        Path('removed_ids.txt').write_text('unrelated')
        reduced = opendss.reduceCircuit(tree(commands))
        lines = [row for row in reduced if row.get('object', '').startswith('line.')]
        self.assertEqual(len(lines), 1)
        self.assertEqual((lines[0]['bus1'], lines[0]['bus2'], float(lines[0]['length'])), ('p', 's', 6))
        self.assertAlmostEqual(self.powers(reduced)[0][0], 4)
        self.assertEqual(Path('removed_ids.txt').read_text(), 'unrelated')

    def test_line_merge_requires_matching_properties_direction_and_terminals(self):
        for end, options in [('bus1=b.1 bus2=c.1', 'units=ft'), ('bus1=c.1 bus2=b.1', ''),
                             ('bus1=b.2 bus2=c.2', ''), ('bus1=b.1 bus2=c.1', 'switch=y')]:
            with self.subTest(end=end, options=options):
                commands = f'''new line.a bus1=a.1 bus2=b.1 phases=1 length=1
new line.b {end} phases=1 length=1 {options}
setbusxy bus=a x=0 y=0
setbusxy bus=b x=1 y=1
setbusxy bus=c x=2 y=2
'''
                self.assertEqual(opendss.mergeContigLines(tree(commands)), tree(commands))

    def test_triplex_and_transformer_losses_apply_once_to_a_load_without_node_suffixes(self):
        rows = tree('''new circuit.test bus1=p basekv=12.47
new transformer.service phases=3 buses=[p,s] kvs=[12.47,.48]
new line.l bus1=s bus2=t length=1 units=m
new load.a bus1=t kv=.48 kw=100 pf=1
''')
        reduced = opendss.reduceCircuit(rows)
        self.assertEqual([row['object'] for row in reduced], ['circuit.test', 'load.a'])
        self.assertAlmostEqual(self.powers(reduced)[0][0], 100 * 1.0081 * 1.025)
