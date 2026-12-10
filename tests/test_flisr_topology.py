import unittest

import pandas as pd

from omf import flisr


def link(name, start, end, kind='switch', **attributes):
    return {'name': name, 'from': start, 'to': end, 'object': kind, **attributes}


class FlisrTopologyTests(unittest.TestCase):
    def setUp(self):
        self.tree = {
            '1': dict(object='node', name='s', bustype='SWING'),
            '2': link('up', 's', 'a'),
            '3': link('fault', 'a', 'b', 'overhead_line'),
            '4': link('down', 'b', 'c'),
            '5': link('stub', 'c', 'd', 'triplex_line'),
        }
        self.ties = pd.DataFrame([link('tie', 's', 'c')])

    def test_parented_meter_follows_its_restored_bus(self):
        self.tree.update({
            '6': dict(object='triplex_meter', name='m', parent='d'),
            '7': dict(object='triplex_load', name='child', parent='m'),
            '8': dict(object='meter', name='faulted', parent='a'),
            '9': dict(object='recorder', name='non_electrical', parent='d'),
        })
        plan = flisr.switchingPlan(self.tree, self.ties, 'fault')
        self.assertTrue(plan['isolated'])
        self.assertEqual(plan['powered'], {'s', 'c', 'd', 'm', 'child'})
