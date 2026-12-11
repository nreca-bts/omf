import json
import tempfile
import unittest
from pathlib import Path

import networkx as nx

from omf import comms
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
