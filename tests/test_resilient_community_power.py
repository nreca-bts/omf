import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd

from omf.models import resilientCommunity


class ResilientCommunityPowerTests(unittest.TestCase):
    def test_power_factor_and_explicit_kvar_describe_the_same_load(self):
        for pf, kvar in ((0.8, 6), (-0.8, -6)):
            for load in (dict(kw=8, kvar=kvar), dict(kw=8, pf=pf), dict(kva=10, pf=pf)):
                with self.subTest(load=load):
                    self.assertEqual(resilientCommunity.getPowerMeasures(load), (8, kvar, 10))

    def test_leading_load_still_counts_toward_population_served(self):
        _, _, kva = resilientCommunity.getPowerMeasures(dict(kw='8', pf='-0.8'))
        loads = {'load.a': {'kva': kva, 'distance_from_source': 1}}
        census = {'block': {'avg_hh_occupants': 2, 'OIP Score': .5, 'OIP Index': 1}}
        resilientCommunity.addBgInfoToLoads(loads, census, {'load.a': 'block'}, 2)
        self.assertEqual(loads['load.a']['base crit score'], 10)
        self.assertEqual(loads['load.a']['locational crit score'], 5)

    def test_reversed_switch_keeps_only_its_own_downstream_customers_and_fuse(self):
        tree = {
            '1': dict(object='vsource', name='source', parent='s'),
            '2': dict(object='bus', name='s'),
            '3': dict(object='bus', name='a'),
            '4': dict(object='bus', name='b'),
            '5': {'object': 'line', 'name': 'left.arm', 'from': 'a', 'to': 's', 'switch': 'yes'},
            '6': {'object': 'line', 'name': 'right', 'from': 's', 'to': 'b'},
            '7': dict(object='load', name='left', parent='a'),
            '8': dict(object='load', name='right', parent='b'),
            '9': dict(object='fuse', name='trip', monitoredobj='left.arm'),
            '10': dict(object='fuse', name='transfer', monitoredobj='left.arm', switchedobj='line.right'),
        }
        loads = {'load.left': {'base crit score': 2, 'locational crit score': 1},
                 'load.right': {'base crit score': 10, 'locational crit score': 3}}
        omd = {'tree': tree}
        sections, _, count = resilientCommunity.runSections(None, omd)
        equipment = resilientCommunity.makeEquipmentDict(None, omd, sections, loads, ['line', 'bus', 'fuse'])
        self.assertEqual(count, 2)
        for key in ('line.left.arm', 'bus.a', 'fuse.trip'):
            self.assertEqual(equipment[key]['section'], sections['a'])
            self.assertEqual(equipment[key]['downlineLoads'], {'load.left'})
            self.assertEqual(equipment[key]['base crit score'], 2)
        self.assertEqual(equipment['fuse.transfer']['downlineLoads'], {'load.right'})
        self.assertEqual(equipment['bus.s']['locational crit score'], 4)
        self.assertEqual(tree['5']['from'], 'a')

    def test_load_names_do_not_short_two_buses_or_hide_same_named_devices(self):
        tree = {
            '1': dict(object='bus', name='source'),
            '2': dict(object='bus', name='remote'),
            '3': {'object': 'line', 'name': 'wire', 'from': 'source', 'to': 'remote',
                  'length': 1250, 'switch': 'yes'},
            '4': dict(object='load', name='remote', parent='source'),
            '5': dict(object='load', name='shop', parent='remote'),
            '6': dict(object='generator', name='shop', parent='source'),
        }
        sections, distances, count = resilientCommunity.runSections(None, {'tree': tree})
        self.assertEqual(count, 2)
        self.assertEqual(distances['shop'], 1250)
        equipment = resilientCommunity.makeEquipmentDict(None, {'tree': tree}, sections, {}, ['line'])
        self.assertEqual(equipment['line.wire']['downlineLoads'], {'load.shop'})

    def test_only_enabled_customers_contribute_to_the_load_inventory(self):
        load = dict(object='load', name='001', parent='source', kw='5', kvar='0', longitude=0, latitude=0)
        omd = {'tree': {'1': dict(object='bus', name='source'), '2': load,
                        '3': dict(load, name='retired', enabled='no'), '4': dict(load, name='spare', enabled='0')}}
        customers = pd.DataFrame({'Load Name': ['001'], 'Business Type': ['Residential']})
        sections, distances, _ = resilientCommunity.runSections(None, omd)
        loads, coordinates = resilientCommunity.makeLoadDicts(omd, sections, distances, customers, True)
        self.assertEqual(list(loads), ['load.001'])
        self.assertEqual(list(coordinates), ['load.001'])

    def test_equipment_report_preserves_dotted_and_numeric_identifiers(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'life.csv'
            path.write_text('equipment name,% through planned usable lifetime,avg hrs to restore\n001,70,3\n')
            omd = {'tree': {'1': dict(object='line', name='001')}}
            resilientCommunity.addEquipLifeData(omd, path)
            self.assertEqual(omd['tree']['1']['avg hrs to restore'], 3)
            scores = {'base crit score': 3, 'locational crit score': 1, 'base crit index': 1,
                      'locational crit index': 1, 'section': 2}
            resilientCommunity.createColorCSVBlockGroup(folder, {}, {'line.branch.1': scores, 'line.branch.2': scores})
            table = pd.read_csv(Path(folder) / 'color_by.csv', index_col=0)
            self.assertEqual(list(table.index), ['branch.1', 'branch.2'])

    def test_multiwinding_transformer_serves_each_load_once(self):
        tree = {
            '1': dict(object='bus', name='source'),
            '2': dict(object='bus', name='a'),
            '3': dict(object='bus', name='b'),
            '4': {'object': 'transformer', 'name': 'bank', 'from': 'source', 'to': 'a', 'to2': 'a', 'to3': 'b'},
            '5': dict(object='load', name='one', parent='a'),
            '6': dict(object='load', name='two', parent='b'),
        }
        omd = {'tree': tree}
        sections, distances, _ = resilientCommunity.runSections(None, omd)
        self.assertEqual(distances['two'], 0)
        equipment = resilientCommunity.makeEquipmentDict(None, omd, sections, {}, ['bus', 'transformer'])
        for name in ('bus.source', 'transformer.bank'):
            self.assertEqual(equipment[name]['downlineLoads'], {'load.one', 'load.two'})

    def test_offline_smoke_test_is_the_only_entrypoint(self):
        # runAllTests calls _tests(). The online tests() that needed census services was never called.
        self.assertFalse(hasattr(resilientCommunity, 'tests'))
        with patch.object(resilientCommunity.requests, 'get', side_effect=AssertionError('online')):
            resilientCommunity._tests()
