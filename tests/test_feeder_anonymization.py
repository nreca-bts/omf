import json
import unittest
from unittest.mock import patch

from omf import anonymization


class FeederAnonymizationTests(unittest.TestCase):
    def test_ami_attachment_does_not_disclose_old_meter_name(self):
        for rename in (anonymization.distPseudomizeNames, anonymization.distRandomizeNames):
            name = 'player_customer_347_A.csv'
            feeder = {
                'tree': {'1': dict(name='customer_347', object='load'),
                         '2': dict(object='player', parent='customer_347', file=name)},
                'attachments': {name: 'reading', 'schedules.glm': 'schedule'},
            }
            rename(feeder)
            self.assertNotIn('customer_347', json.dumps(feeder))
            meter, player = feeder['tree'].values()
            self.assertEqual(player['parent'], meter['name'])
            self.assertEqual(player['file'], f"player_{meter['name']}_A.csv")
            self.assertEqual(feeder['attachments'], {player['file']: 'reading', 'schedules.glm': 'schedule'})

    def test_shuffled_numeric_ids_swap_files_without_losing_readings(self):
        feeder = {
            'tree': {'0': dict(object='load', name='1'), '1': dict(object='load', name='0'),
                     '2': dict(object='player', parent='1', file='player_1_A.csv'),
                     '3': dict(object='player', parent='0', file='player_0_A.csv')},
            'attachments': {'player_1_A.csv': 'first', 'player_0_A.csv': 'second'},
        }
        with patch.object(anonymization.random, 'shuffle'):
            anonymization.distRandomizeNames(feeder)
        self.assertEqual(feeder['attachments'], {'player_0_A.csv': 'first', 'player_1_A.csv': 'second'})
