"""Run explicitly with python -m unittest discover -s tests -p live_onm.py after Julia setup."""

import json
import tempfile
import unittest
from pathlib import Path

from omf.solvers import PowerModelsONM as onm


class LiveOnmTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='OMF ONM ')
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_live_open_and_restore(self):
        network = self.folder / 'network.dss'
        network.write_text(
            'clear\n'
            'new circuit.tiny basekv=12.47 pu=1.0 phases=3 bus1=source\n'
            'new line.feeder phases=3 bus1=source bus2=mid length=1 r1=0.05 x1=0.02 r0=0.2 x0=0.1 c1=0 c0=0\n'
            'new line.breaker phases=3 bus1=mid bus2=site switch=y r1=0.0001 x1=0 r0=0.0001 x0=0 c1=0 c0=0\n'
            'new loadshape.demand interval=1 npts=2 mult=(0.5,1)\n'
            'new load.shop phases=3 bus1=site conn=wye kv=12.47 kw=100 kvar=10 model=1 daily=demand\n')
        settings, events, output = (self.folder / name for name in ('settings.json', 'events.json', 'output.json'))
        priorities = self.folder / 'priorities.json'
        priorities.write_text('{"shop": 5}')
        onm.build_settings_file(network, settings, priorities)
        original = settings.read_bytes()
        generated = json.loads(original)
        self.assertEqual(generated['load']['shop']['priority'], 5)
        self.assertEqual(generated['options']['data']['switch-close-actions-ub'], [1, 1])
        events.write_text(json.dumps([
            {'timestep': step, 'event_type': 'switch', 'affected_asset': 'line.breaker',
             'event_data': {'state': state, 'dispatchable': False, 'status': 1}}
            for step, state in enumerate(('open', 'closed'), 1)]))
        onm.run_onm(network, settings, output, events)
        self.assertEqual(settings.read_bytes(), original)
        result = json.loads(output.read_text())
        self.assertEqual(len(result['Simulation time steps']), 2)
        self.assertEqual(len(result['Powerflow output']), 2)
        for phase in (result['Optimal switching metadata'][0], result['Optimal dispatch metadata']):
            self.assertEqual(phase['optimizer'], 'HiGHS')
            self.assertEqual(phase['termination_status'], 'OPTIMAL')
        states = [item['Switch configurations']['breaker'] for item in result['Device action timeline']]
        self.assertEqual(states, ['open', 'closed'])
        first, second = result['Load served']['Total load (%)']
        self.assertAlmostEqual(first, 0)
        self.assertAlmostEqual(second, 100)
