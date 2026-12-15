import json
import tempfile
import unittest
from pathlib import Path

import networkx as nx

from omf.solvers import comms, geo
from omf.models import commsBandwidth


class CommsBandwidthTests(unittest.TestCase):
    def test_only_radio_clients_share_capacity_and_fiber_ignores_radio_shortcuts(self):
        graph = nx.DiGraph()
        for name, x in [('s', 0), ('a', .01), ('b', .02), ('m', .03), ('c', .2), ('n', .22)]:
            graph.add_node(name, pos=(60, x), substation=name == 's',
                           rfCollector=name in ('s', 'c'), smartMeter=name in ('m', 'n'))
        graph.add_edges_from([('s', 'a'), ('a', 'b'), ('b', 'm'), ('m', 'c')])
        comms.setFiber(graph)
        comms.setRF(graph)
        comms.setSmartMeterBandwidth(graph, 5)
        comms.setRFCollectorCapacity(graph, 7)
        comms.setFiberCapacity(graph, 8, setSubstationBandwidth=True)
        comms.setRFEdgeCapacity(graph)
        for _ in range(2):
            comms.calcBandwidth(graph)
            self.assertEqual(graph['s']['m']['bandwidthCapacity'], 7)
            self.assertEqual(graph['s']['m']['bandwidthUse'], 5)
            self.assertEqual(graph['s']['a']['bandwidthUse'], 5)
            self.assertEqual(graph.nodes['s']['substationUse'], 10)
            self.assertEqual(graph.nodes['s']['bandwidthUse'], 5)

    def test_shared_endpoints_keep_both_links_after_redisplay(self):
        tree = {
            '1': dict(name='load', object='node', bustype='PQ', latitude=60, longitude=1),
            '2': dict(name='s', object='node', bustype='SWING', latitude=60, longitude=0),
            '3': dict(name='m', object='meter', latitude=60, longitude=.01),
            '4': dict(name='c', object='node', latitude=60, longitude=.4),
            '5': dict(name='n', object='triplex_meter', latitude=60, longitude=.39),
            '6': {'object': 'switch', 'from': 's', 'to': 'm', 'length': 10},
            '7': {'object': 'overhead_line', 'from': 'm', 'to': 'c', 'length': 10},
            '8': {'object': 'switch', 'from': 'c', 'to': 'load'},
            '9': {'object': 'overhead_line', 'from': 'load', 'to': 'n'},
        }
        inputs = dict(meterPacket='0.1', rfCapacity='0.1', fiberCapacity='0.1', fiber_cost=1)
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / 'test.omd').write_text(json.dumps({'tree': tree}))
            result = commsBandwidth.work(directory, inputs)
            self.assertEqual(result['totalBandwidth'], .2)
            self.assertEqual(result['fiber_cost'], 20)
            self.assertEqual(result['collectorStatus'], 'passed')
            self.assertEqual(result['fiberStatus'], 'passed')
            graph = comms.omcToNxg(Path(directory) / 'test.omc', fromFile=True)
            before = comms.graphGeoJson(graph)
            comms.clearFiber(graph)
            comms.clearRFEdges(graph)
            self.assertEqual(graph['s']['m']['type'], 'switch')
            comms.setFiber(graph)
            comms.setRF(graph)
            comms.setFiberCapacity(graph)
            comms.setRFEdgeCapacity(graph)
            comms.calcBandwidth(graph)
            self.assertEqual(comms.graphGeoJson(graph), before)
            result = commsBandwidth.work(directory, inputs | {'rfCapacity': '0.09'})
            self.assertCountEqual(result['overloadedCollectors'], ['c', 's'])
            self.assertEqual(result['overloadedFiber'], [])

    def test_fiber_routing_and_collectors_are_independent_of_line_direction(self):
        points = [('source', 0), ('trunk', .1), ('collector', .2), ('meter', .21)]
        tree = {n: dict(name=n, object='meter' if n == 'meter' else 'node',
                        bustype='SWING' if n == 'source' else 'PQ', latitude=38, longitude=-95+x)
                for n, x in points}
        links = [('source', 'trunk', 'overhead_line', 100),
                 ('trunk', 'collector', 'overhead_line', 200), ('collector', 'meter', 'switch', 0)]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'feeder.omd'
            for reverse in (False, True):
                with self.subTest(reverse=reverse):
                    for a, b, kind, feet in links:
                        tree[a+b] = {'from': b if reverse else a, 'to': a if reverse else b,
                                     'object': kind, 'length': feet}
                    path.write_text(json.dumps({'tree': tree}))
                    result = commsBandwidth.work(directory, dict(meterPacket=8, fiber_cost=2,
                                                                 rfCapacity=10, fiberCapacity=7))
                    self.assertEqual(result['fiber_cost'], 600)
                    self.assertEqual(result['peakFiberBandwidth'], 8)
                    self.assertEqual(len(result['overloadedFiber']), 2)
                    graph = comms.omcToNxg(Path(directory) / 'feeder.omc', fromFile=True)
                    self.assertTrue(graph.nodes['collector']['rfCollector'])
                    comms.setFiber(graph)
                    comms.calcBandwidth(graph)
                    self.assertEqual(graph.nodes['source']['bandwidthUse'], 8)

    def test_ground_distance_at_high_latitude(self):
        graph = nx.DiGraph()
        graph.add_node('meter', pos=(60, 0))
        graph.add_node('east', pos=(60, 1))
        graph.add_node('north', pos=(60.75, 0))
        self.assertEqual(comms.findNearestPoint(graph, 'meter', ['north', 'east']), 'east')

    def test_individually_switched_phases_keep_the_energized_route(self):
        switch = {'from': 'source', 'to': 'line', 'object': 'switch', 'phases': 'ABN',
                  'operating_mode': 'INDIVIDUAL', 'phase_A_state': 'OPEN'}
        self.assertTrue(comms.treeToCommsDiNxGraph({'1': switch}).has_edge('source', 'line'))
        for opened in ({'phase_B_state': 'OPEN'}, {'status': 'OPEN'}):
            self.assertFalse(comms.treeToCommsDiNxGraph({'1': switch | opened}).has_edge('source', 'line'))

    def test_nested_attachments_inherit_coordinates_in_any_order(self):
        graph = comms.treeToCommsDiNxGraph({
            '1': dict(name='house', object='house', parent='meter'),
            '2': dict(name='meter', object='meter', parent='bus'),
            '3': dict(name='bus', object='node', latitude=35, longitude=-104),
            '4': dict(name='other', object='meter', parent='bus', latitude=36, longitude=-104),
        })
        self.assertEqual(graph.nodes['house']['pos'], (35, -104))
        self.assertEqual(graph.nodes['other']['pos'], (36, -104))

    def test_promoting_a_meter_to_collector_preserves_its_own_rate(self):
        graph = nx.DiGraph()
        graph.add_node('s', pos=(60, 0), substation=True, rfCollector=True)
        graph.add_node('a', pos=(60, .01), smartMeter=True)
        graph.add_node('b', pos=(60, .011), smartMeter=True)
        graph.add_edges_from([('s', 'a'), ('a', 'b')])
        comms.setSmartMeterBandwidth(graph, 10)
        comms.setRFCollectorCapacity(graph, 20)
        comms.setFiberCapacity(graph, 40, setSubstationBandwidth=True)
        graph.nodes['a'].update(rfCollector=True, bandwidthCapacity=40)
        for _ in range(3):
            graph = comms.omcToNxg(comms.graphGeoJson(graph))
            comms.setFiber(graph)
            comms.setRF(graph)
            comms.setFiberCapacity(graph)
            comms.setRFEdgeCapacity(graph)
            comms.calcBandwidth(graph)
            self.assertEqual(graph.nodes['a']['bandwidthUse'], 20)
            self.assertEqual(graph.nodes['a']['meterUse'], 10)
            self.assertEqual(graph.nodes['s']['substationUse'], 20)

    def test_numbered_devices_and_parent_references_count_once_without_mutating_tree(self):
        tree = {
            '1': dict(object='node:1', name='source', bustype='SWING', latitude=40, longitude=-98),
            '2': dict(object='node:2', name='bus', latitude=40, longitude=-98.01),
            '3': dict(object='meter:3', name='primary', latitude=40, longitude=-98.02),
            '4': dict(object='triplex_meter:4', parent='meter:3'),
            '5': {'object': 'overhead_line:5', 'from': 'node:1', 'to': 'node:2', 'length': '0.25 mi'},
            '6': {'object': 'switch:6', 'from': 'bus', 'to': 'meter:3'},
        }
        inputs = dict(meterPacket=10, rfCapacity=15, fiberCapacity=15, fiber_cost=2,
                      smart_meter_cost=1000, rf_collector_cost=30000)
        with tempfile.TemporaryDirectory() as directory:
            omd = Path(directory) / 'numbered.omd'
            omd.write_text(json.dumps({'tree': tree}))
            result = commsBandwidth.work(directory, inputs)
            self.assertEqual(result['totalBandwidth'], 20)
            self.assertEqual(result['total_cost'], 34640)
            self.assertEqual(result['overloadedFiber'], [('source', 'bus')])
            self.assertEqual(result['overloadedCollectors'], ['bus'])
            self.assertEqual(json.loads(omd.read_text())['tree'], tree)

    def test_banked_switch_majority_and_fully_open_protective_devices(self):
        link = {'from': 's', 'to': 'm', 'phases': 'ABCN', 'phase_A_state': 'OPEN'}
        for kind in ('switch', 'recloser', 'sectionalizer'):
            with self.subTest(kind=kind):
                device = link | {'object': kind}
                self.assertTrue(comms.treeToCommsDiNxGraph({'1': device}).has_edge('s', 'm'))
                for states in ({'phase_B_state': 'OPEN'}, {'status': 'OPEN'}):
                    self.assertFalse(comms.treeToCommsDiNxGraph({'1': device | states}).has_edge('s', 'm'))
        fuse = {'object': 'fuse', 'from': 's', 'to': 'm', 'phases': 'AN', 'phase_A_status': 'BLOWN'}
        self.assertFalse(comms.treeToCommsDiNxGraph({'1': fuse}).has_edge('s', 'm'))

    def test_no_meters_or_invalid_positions_cannot_return_a_passing_report(self):
        tree = {
            '1': dict(object='node', name='source', bustype='SWING', latitude=40, longitude=-98),
            '2': dict(object='node', name='bus', latitude=40, longitude=-98.01),
            '3': {'object': 'switch', 'from': 'source', 'to': 'bus'},
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'feeder.omd'
            for node, message in [({}, 'meter'), ({'object': 'meter', 'latitude': 'NaN'}, 'coordinates')]:
                path.write_text(json.dumps({'tree': tree | {'2': tree['2'] | node}}))
                with self.assertRaisesRegex(ValueError, message):
                    commsBandwidth.work(directory, dict(meterPacket=1, fiberCapacity=1, rfCapacity=1))

    def test_communications_require_coordinates_at_both_ends_of_a_link(self):
        graph = nx.DiGraph()
        graph.add_edge('source', 'meter')
        graph.nodes['source']['pos'] = (39, -99)
        with self.assertRaisesRegex(Exception, 'Network coordinates'):
            comms.graphValidator(None, graph)

    def test_projected_feeder_uses_easting_as_longitude_and_northing_as_latitude(self):
        graph = nx.DiGraph()
        # EPSG:26978 false origin is 36 degrees 40 minutes N, 98 degrees 30 minutes W.
        graph.add_node('origin', pos=(400000, 400000))
        graph.add_node('east', pos=(400000, 400100))
        comms.latLonValidation(graph)
        lat, lon = graph.nodes['origin']['pos']
        self.assertAlmostEqual(lat, 36 + 40 / 60)
        self.assertAlmostEqual(lon, -98.5)
        self.assertGreater(graph.nodes['east']['pos'][1], lon)
        self.assertEqual(graph.nodes['east']['pos'], geo.statePlaneToLatLon(400100, 400000, '26978'))
