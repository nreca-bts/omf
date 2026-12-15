"""Check equipment conversions with small WindMil trees and CYME export tables."""
import csv
import io
from pathlib import Path
import warnings
import tempfile
import unittest
from unittest.mock import patch

from omf.solvers.gridlabd import cymeToGridlab as cyme
from omf.solvers.gridlabd import milToGridlab as mil

FEEDERS = Path(__file__).resolve().parents[1] / 'omf/static/examples/feeders'


class WindMilTests(unittest.TestCase):
    def test_only_reassign_single_phase_ratings(self):
        tree = {
            '0': dict(object='transformer_configuration', name='bank', power_rating='300'),
            '1': dict(object='transformer', configuration='bank', phases='ABCN'),
            '2': dict(object='transformer_configuration', name='pole', powerA_rating='25'),
            '3': dict(object='transformer', configuration='pole', phases='AS'),
            '4': dict(object='transformer', configuration='pole', phases='BS'),
            '5': dict(object='transformer', configuration='pole', phases='BS'),
        }
        mil.missingPowerFix(tree)
        self.assertEqual(len(tree), 7)
        self.assertEqual(tree['1']['configuration'], 'bank')
        self.assertEqual(tree['2']['powerA_rating'], '25')
        self.assertEqual(tree['3']['configuration'], 'pole')
        self.assertEqual(tree['4']['configuration'], tree['5']['configuration'])
        self.assertEqual(tree['6']['name'], tree['4']['configuration'])
        self.assertEqual(tree['6']['powerB_rating'], '25')
        self.assertNotIn('powerA_rating', tree['6'])

    def ieee13(self, edit):
        folder = FEEDERS / 'windmil'
        rows = list(csv.reader((folder / 'ieee-13.std').read_text().splitlines()))
        edit(rows)
        std = io.StringIO()
        csv.writer(std).writerows(rows)
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', UserWarning)
            tree = mil.convert(std.getvalue(), (folder / 'ieee-13.seq').read_text())
        return {obj['name']: obj for obj in tree.values() if 'name' in obj}

    def test_demand_on_junction_keeps_all_downstream_lines(self):
        def add_demand(rows):
            node = next(row for row in rows if row[0] == 'node632')
            node[15], node[18] = '10', '-2'

        objects = self.ieee13(add_demand)
        self.assertEqual(objects['node632']['object'], 'node')
        self.assertEqual({obj['name'] for obj in objects.values() if obj.get('from') == 'node632'},
                         {'ohline645', 'ohline632-633', 'oh632-671'})
        loads = [obj for obj in objects.values() if obj.get('parent') == 'node632']
        self.assertEqual([complex(obj['constant_power_A']) for obj in loads], [10000-2000j])

    def test_regulator_keeps_voltage_setpoint_regardless_of_source_row_order(self):
        def reverse_devices(rows):
            rows[1:] = reversed(rows[1:])

        for edit in (lambda rows: None, reverse_devices):
            reg = self.ieee13(edit)['reg650-CONFIG']
            self.assertAlmostEqual(reg['band_center'], 2401.78 * 1.01667)
            self.assertAlmostEqual(reg['band_width'], 2401.78 * 0.0166667)
            self.assertAlmostEqual(float(reg['power_transducer_ratio']), 2401.78 / 120)

    def test_headers_cannot_overwrite_first_devices_embedded_configuration(self):
        for device in ('reg650', 'ohl650-632'):
            def move_first(rows):
                index = next(i for i, row in enumerate(rows) if row[0] == device)
                rows.insert(1, rows.pop(index))

            objects = self.ieee13(move_first)
            config = objects[objects[device]['configuration']]
            if device == 'reg650':
                self.assertEqual(config['object'], 'regulator_configuration')
            else:
                self.assertEqual(objects[config['spacing']]['object'], 'line_spacing')
                for phase in 'ABCN':
                    self.assertIn(config['conductor_' + phase], objects)


class CymeTests(unittest.TestCase):
    def test_node_axes_use_their_own_spans(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'cymeCsvDump'
            folder.mkdir()
            for x in (1, 2):
                (folder / 'CYMNODE.csv').write_text(
                    f'NetworkId,NodeId,X,Y\nN,A,1,100\nN,B,{x},120\n')
                nodes, _, _ = cyme._readNode('N', tmp)
                self.assertEqual(float(nodes['A']['longitude']), 800)
                self.assertEqual(float(nodes['B']['longitude']), 0)
                self.assertEqual(float(nodes['B']['latitude']), 1200 if x == 2 else 0)

    def convert_sections(self, devices, *, database_name="ieee-13.mdb", **tables):
        """Exercise the importer on IEEE13 with selected section devices replaced."""
        db = FEEDERS / 'cyme/ieee-13.mdb'
        with tempfile.TemporaryDirectory() as tmp:
            cyme._csvDump(str(db), tmp)
            folder = Path(tmp) / 'cymeCsvDump'
            sections = folder / 'CYMSECTIONDEVICE.csv'
            with sections.open() as source:
                rows = list(csv.DictReader(source))
            for row in rows:
                if row['SectionId'] in devices:
                    row['DeviceType'] = devices[row['SectionId']]
            with sections.open('w', newline='') as output:
                writer = csv.DictWriter(output, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            for table, text in tables.items():
                (folder / (table + '.csv')).write_text(text)
            with patch.object(cyme, '_csvDump'), warnings.catch_warnings():
                warnings.simplefilter('ignore', RuntimeWarning)
                tree = cyme.convertCymeModel(str(db.with_name(database_name)), tmp)
            return {obj['name']: obj for obj in tree.values() if 'name' in obj}

    def test_oak_pass_uses_average_spacing_under_both_example_names(self):
        # Reuse the IEEE 13 section data so the test works without mdbtools.
        average = 'EquipmentId,GMDPhaseToPhase,GMDPhaseToNeutral\n500,1.8,2.4\n'
        for name in ('OakPass.mdb', 'oak-pass.mdb'):
            with self.subTest(name=name):
                objects = self.convert_sections({}, database_name=name, CYMEQAVERAGEGEOARRANGEMENT=average)
                spacing = objects['x500']
                self.assertAlmostEqual(float(spacing['distance_AB']) * 0.3048, 1.8, places=5)
                self.assertAlmostEqual(float(spacing['distance_AN']) * 0.3048, 2.4, places=5)

    def test_series_reactor_uses_equipment_reactance(self):
        objects = self.convert_sections(
            {'L632_645': 16},
            CYMSERIESREACTOR='DeviceNumber,NetworkId,EquipmentId\nL632_645,650,DEFAULT\n')
        reactor = objects['L632_645']
        self.assertEqual(reactor['object'], 'series_reactor')
        self.assertNotIn('phase_A_reactance', reactor)
        for phase in 'BC':
            self.assertAlmostEqual(float(reactor[f'phase_{phase}_reactance']), 0.1)

    def test_underground_lengths_are_per_line(self):
        objects = self.convert_sections(
            {'L632_633': 1, 'L671_680': 1},
            CYMUNDERGROUNDLINE='DeviceNumber,NetworkId,CableId,Length\n'
                               'L632_633,650,DEFAULT,45\nL671_680,650,DEFAULT,75\n')
        first, second = objects['L632_633'], objects['L671_680']
        self.assertEqual(first['configuration'], second['configuration'])
        self.assertAlmostEqual(float(first['length']) * 0.3048, 45, places=5)
        self.assertAlmostEqual(float(second['length']) * 0.3048, 75, places=5)

    def test_thermal_rating_survives_import(self):
        objects = self.convert_sections(
            {'L632_633': 1}, CYMUNDERGROUNDLINE='DeviceNumber,NetworkId,CableId,Length\n'
                                               'L632_633,650,DEFAULT,45\n')
        self.assertEqual(float(objects['DEFAULTcond']['rating.summer.continuous']), 100)
        self.assertEqual(float(objects['x4_0']['rating.summer.continuous']), 340)
