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

    def test_reversed_links_use_signed_terminal_power_and_split_phase_pv(self):
        raw = {
            'SwingKids_line.csv': {'sum(power_in.real)': [100, 0], 'sum(power_in.imag)': [50, 0]},
            'SwingKids_reverse_line.csv': {'sum(power_out.real)': [-200, 300], 'sum(power_out.imag)': [-350, 0]},
            'Inverter_site.csv': {'VA_Out.real': [5000, 0], 'power_A.real': [0, 0],
                                  'power_B.real': [0, 0], 'power_C.real': [0, 0]},
        }
        for data in raw.values():
            data['# timestamp'] = ['t1', 't2']
        result = model._consumption(raw, 2)
        self.assertEqual(result['Power'], [300, -300])
        self.assertEqual(result['DG'], [5000, 0])
        # The swing voltage recorder starts one step before the collectors.
        rows = [[t, 7200, 0, 0] for t in ('t0', 't1', 't2')]
        self.assertEqual(model._swingPowerFactors(rows, raw), [None, .6, 1.])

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

    def test_charging_current_overload_at_sending_end(self):
        graph = nx.Graph()
        graph.add_edge('x', 'y', object='underground_line', name='cable')
        graph.add_edge('y', 'z', object='underground_line')
        # GridLAB-D with line capacitance enabled, 5 miles of unloaded cable.
        records = {'UG_line_current_phaseA.csv': {'cable': ['+0+0j']},
                   'UG_line_current_in_phaseA.csv': {'cable': ['+0.000287879+4.07179j']},
                   'UG_line_cont_rating.csv': {'cable': [4]}}
        self.assertEqual(model._lineColors(graph, records, 0), ['red', 'lightgray'])

    def test_numeric_line_headers_and_missing_data(self):
        graph = nx.Graph()
        graph.add_edge('x', 'y', object='overhead_line', name='102')
        graph.add_edge('y', 'z', object='overhead_line', name='missing')
        records = {'OH_line_current_phaseA.csv': {102.0: [4.0]},
                   'OH_line_cont_rating.csv': {102.0: [10]}}
        self.assertEqual(model._lineColors(graph, records, 0), ['green', 'lightgray'])


class SolarReportTests(unittest.TestCase):
    def report(self, stale=(), **recorders):
        """Use the actual recorder setup and report code with a small synthetic GridLAB-D run."""
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        stamps = ['2023-01-01 00:00:00 UTC', '2023-01-01 01:00:00 UTC']
        records = {'aVoltDump.csv': {'# timestamp': stamps},
                   'SwingKids_switch.csv': {'# timestamp': stamps, 'sum(power_in.real)': [5, 6]},
                   'subVoltsA.csv': {}, 'stderr': '', 'stdout': '', **recorders}
        tree = {'1': dict(object='node', name='swing', bustype='SWING'),
                '2': {'object': 'switch', 'from': 'swing', 'to': 'node2'}}
        options = dict(feederName1='network', simLengthUnits='hours', zipCode='59001', simLength='2', simStartDate='2023-01-01')
        def simulate(tree, attachments, keepFiles, workDir):
            Path(workDir, 'aVoltDump.csv').touch()
            Path(workDir, 'subVoltsA.csv').write_text(''.join(f'{t},120,1,1\n' for t in stamps))
            return records

        with tempfile.TemporaryDirectory() as folder, \
                patch.object(model.os, 'listdir', return_value=['old.omd', 'network.omd']), \
                patch.object(model.weather, 'zipCodeToClimateName', return_value='station'), \
                patch.object(model.shutil, 'copy'), \
                patch.object(model.gridlabd, 'runInFilesystem', side_effect=simulate), \
                patch.object(model, 'generateVoltChart', return_value=('', '')):
            for filename in stale:
                Path(folder, filename).touch()
            Path(folder, 'old.omd').write_text('{}')
            Path(folder, 'network.omd').write_text(json.dumps(dict(tree=tree, attachments={})))
            return model.work(folder, options)

    def test_wind_speed_in_metres_per_second(self):
        climate = dict(wind_speed=[10, 20], temperature=[50, 60], solar_direct=[0, 0],
                       solar_global=[0, 0], snowdepth=[0, 0], rainfall=[0, 0])
        report = self.report(**{'Climate_station.csv': climate})
        self.assertEqual(report['climate']['Wind Speed (m/s)'], [4.4704, 8.9408])

    def test_capacitor_active_only_when_closed(self):
        switches = {'switch' + phase: list(map(model.gridlabd._strClean, states))
                    for phase, states in zip('ABC', [('CLOSED', 'OPEN'), ('OPEN', 'CLOSED'), ('OPEN', 'OPEN')])}
        result = self.report(**{'Capacitor_bank.csv': dict(switches, phases=['ABC'] * 2)})
        self.assertEqual(result['Capacitor_bank']['Cap1A'], [1, 0])
        self.assertEqual(result['Capacitor_bank']['Cap1B'], [0, 1])
        self.assertEqual(result['Capacitor_bank']['Cap1C'], [0, 0])

    def test_dotted_device_names_keep_separate_series(self):
        records = {}
        for n in (1, 2):
            records[f'Regulator_VR.{n}.csv'] = dict(phases=['ABC'], tap_A=[n], tap_B=[0], tap_C=[0])
            records[f'Capacitor_C.{n}.csv'] = dict(phases=['ABC'], switchA=[n - 1], switchB=[1], switchC=[1])
        report = self.report(**records)
        self.assertEqual([report[f'Regulator_VR.{n}']['RegTapA'] for n in (1, 2)], [[1], [2]])
        self.assertEqual([report[f'Capacitor_C.{n}']['Cap1A'] for n in (1, 2)], [[1], [0]])

    def test_swing_meter_and_load_map_without_plain_nodes(self):
        tree = {'1': dict(name='source', object='meter', bustype='SWING', nominal_voltage=7200),
                '2': dict(name='site', object='load', nominal_voltage=7200),
                '3': dict(name='home', object='triplex_load'),
                '4': dict(name='cable', object='underground_line')}
        model._attachMapRecorders(tree)
        props = {r['file']: (r['group'], r['property']) for r in tree.values() if 'file' in r}
        self.assertEqual(props['amVoltDump.csv'], ('"class=meter"', 'voltage_A'))
        self.assertEqual(props['alVoltDump.csv'], ('"class=load"', 'voltage_A'))
        self.assertEqual(props['1lVoltDump.csv'], ('"class=triplex_load"', 'voltage_1'))
        self.assertEqual(props['UG_line_current_in_phaseC.csv'], ('"class=underground_line"', 'current_in_C'))
        self.assertNotIn('aVoltDump.csv', props)
        records = {'amVoltDump.csv': {'# timestamp': ['t0', 't1', 'stop'], 'source': [7200]*3},
                   'alVoltDump.csv': {'site': [7080, 7020, 6960]},
                   '1lVoltDump.csv': {'home': [115, 116, 117]}}
        self.report(**{'aVoltDump.csv': {}, **records})
        records['subVoltsA.csv'] = {'# timestamp': ['t0', 't1']}
        self.assertEqual(model._mapTimestamps(records), ['t0', 't1'])
        self.assertEqual(model._mapVoltages(tree, records),
                         [{'source': 120, 'site': 118, 'home': 115},
                          {'source': 120, 'site': 117, 'home': 116}])

    def test_map_uses_each_voltage_level_as_its_own_base(self):
        tree = {'1': dict(name='grid', bustype='SWING', nominal_voltage='7.2 kV'),
                '2': dict(name='"secondary"', nominal_voltage='2400'),
                '3': dict(name='lv', nominal_voltage='277'),
                '4': dict(name='home', object='triplex_meter')}
        records = {'aVoltDump.csv': {'# timestamp': ['t1'], 'grid': [7200], 'secondary': [2280], 'lv': [0]},
                   'bVoltDump.csv': {'secondary': [2400], 'lv': [277]},
                   '1mVoltDump.csv': {'home': ['118+0i']}, '2mVoltDump.csv': {'home': [122]}}
        self.assertEqual(model._mapVoltages(tree, records),
                         [{'grid': 120, 'secondary': 117, 'lv': 120, 'home': 120}])

    def test_removed_inverter_does_not_carry_generation_into_a_rerun(self):
        # GridLAB-D's output loader reads every CSV left in the study folder.
        stamps = ['2023-01-01 00:00:00 UTC', '2023-01-01 01:00:00 UTC']
        def inverter(watts):
            return {'# timestamp': stamps, 'power_A.real': [watts] * 2,
                    'power_B.real': [0] * 2, 'power_C.real': [0] * 2}
        result = self.report(stale=['Inverter_old.csv'],
                             **{'Inverter_old.csv': inverter(4000), 'Inverter_new.csv': inverter(1500)})
        self.assertEqual(result['Consumption']['DG'], [1500, 1500])
