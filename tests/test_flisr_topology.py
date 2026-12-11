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

    def test_fully_open_phases_do_not_energize_an_outage_branch(self):
        self.tree['6'] = link('single', 's', 'm', phases='AN', phase_A_state='OPEN')
        self.tree['7'] = link('partial', 's', 'n', phases='ABN', phase_A_state='OPEN', phase_B_state='CLOSED')
        self.tree['8'] = link('all', 's', 'x', 'recloser', phases='ABN', phase_A_state='OPEN', phase_B_state='OPEN')
        plan = flisr.switchingPlan(self.tree, self.ties, 'fault')
        self.assertEqual(plan['powered'], {'s', 'c', 'd', 'n'})
        self.tree['3'].update(phases='C', phase_C_state='OPEN')
        self.assertFalse(flisr.switchingPlan(self.tree, self.ties, 'fault')['isolated'])

    def test_tie_with_parallel_fault_path_is_rejected_without_trial_cuts(self):
        self.tree['6'] = link('parallel', 'b', 'c', 'line')
        for radial in ('True', 'False'):
            plan = flisr.switchingPlan(self.tree, self.ties, 'fault', radial)
            self.assertTrue(plan['isolated'])
            self.assertEqual(plan['powered'], {'s'})
            self.assertEqual(plan['bestTies'], [])
            self.assertEqual(plan['bestReclosers'], [self.tree['2']])
            self.assertIn('4', plan['tree'])
            self.assertEqual(len(plan['tieLines']), 1)
