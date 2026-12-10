import unittest

import networkx as nx

from omf.models import solarEngineering as model


class SolarRecorderTests(unittest.TestCase):
    def test_reactive_power_cannot_reverse_real_power(self):
        records = {
            'SwingKids_line.csv': {'sum(power_in.real)': [-3000, 3000],
                                   'sum(power_in.imag)': [4000, 4000]},
            'Inverter_a.csv': {'power_A.real': [200, 100], 'power_B.real': [0, 0],
                               'power_C.real': [10, 0], 'power_A.imag': [-500, 400]},
            'UndergroundLosses.csv': {f'sum(power_losses_{p}.real)': [10, 20] for p in 'ABC'},
            'Windmill_b.csv': {f'{key}_{p}.{part}': [0, 0] for p in 'ABC'
                               for key in ('voltage', 'current') for part in ('real', 'imag')},
        }
        records['Windmill_b.csv'].update({'voltage_A.real': [3, 3], 'voltage_A.imag': [4, 4],
                                          'current_A.real': [4, 0], 'current_A.imag': [-3, -1]})
        for recorder in records.values():
            recorder['# timestamp'] = ['t1', 't2']
        self.assertEqual(model._consumption(records, 2), {
            'Power': [-3000, 3000], 'DG': [210, 104], 'Losses': [30, 60], 'timeStamps': ['t1', 't2']})

    def test_delayed_substation_collector(self):
        records = {
            'SwingKids_line.csv': {'# property.. timestamp': ['t1', 't2'], 'sum(power_in.real)': [600, 700]},
            'Inverter_a.csv': {'# timestamp': ['t0', 't1', 't2'], 'power_A.real': [0, 100, 200],
                               'power_B.real': [0, 0, 0], 'power_C.real': [0, 0, 0]},
        }
        result = model._consumption(records, 2)
        self.assertEqual(result['DG'], [100, 200])
        self.assertEqual(result['timeStamps'], ['t1', 't2'])
        records['Inverter_a.csv']['# timestamp'] = ['t0', 't1']
        with self.assertRaisesRegex(ValueError, 'Inverter_a.csv.*t2'):
            model._consumption(records, 2)

    def test_underground_only_and_reverse_flow(self):
        graph = nx.Graph()
        graph.add_edge('x', 'y', object='underground_line', name='cable_A')
        records = {'UG_line_current_phaseB.csv': {'cable_A': ['3+4i', -11, '+10-45d', 0]},
                   'UG_line_cont_rating.csv': {'cable_A': [10, 10, 10, 0]}}
        self.assertEqual([model._lineColors(graph, records, i)[0] for i in range(4)],
                         ['green', 'red', 'red', 'lightgray'])

    def test_numeric_line_headers_and_missing_data(self):
        graph = nx.Graph()
        graph.add_edge('x', 'y', object='overhead_line', name='102')
        graph.add_edge('y', 'z', object='overhead_line', name='missing')
        records = {'OH_line_current_phaseA.csv': {102.0: [4.0]},
                   'OH_line_cont_rating.csv': {102.0: [10]}}
        self.assertEqual(model._lineColors(graph, records, 0), ['green', 'lightgray'])
