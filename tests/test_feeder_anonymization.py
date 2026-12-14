import json
import unittest
from unittest.mock import patch

from omf.solvers import anonymization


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

    def test_smoothing_repairs_legacy_meter_and_orders_repeated_hours(self):
        name = 'player_site_S.csv'
        feeder = {
            'tree': {'1': dict(object='triplex_node', name='site'),
                     '2': dict(object='player', parent='site', file=name)},
            'attachments': {
                name + '.player': ('2020-11-01 01:15:00 EST,400+50j\n'
                                   '2020-11-01 01:15:00 EDT,100+-20j\n'
                                   '2020-11-01 01:45:00 EDT,300+10j'),
                'subScadaCalibrated2.player': '2020-11-01 01:15:00 EDT,1\n2020-11-01 01:45:00 EDT,0.25',
                'phaseAVoltage.player': 'other',
            },
        }
        anonymization.distSmoothLoads(feeder)
        self.assertEqual(feeder['attachments'], {
            name: '2020-11-01 01:00:00 EDT,200-5j\n2020-11-01 01:00:00 EST,400+50j',
            'subScadaCalibrated2.player': '2020-11-01 01:00:00 EDT,0.625',
            'phaseAVoltage.player': 'other',
        })

    def test_smoothing_preserves_all_attachments_on_invalid_input(self):
        for bad in ('', '2020-01-01 00:00:00 GMT,nan', 'invalid'):
            attachments = {'player_645_B.csv': '2020-01-01 00:15:00 GMT,13+7j\n',
                           'player_645_C.csv.player': bad}
            feeder = {'attachments': attachments.copy()}
            with self.assertRaises(ValueError):
                anonymization.distSmoothLoads(feeder)
            self.assertEqual(feeder['attachments'], attachments)

    def test_legacy_file_follows_anonymized_meter(self):
        name = 'player_customer_347_A.csv'
        feeder = {
            'tree': {'1': dict(object='load', name='customer_347'),
                     '2': dict(object='player', parent='customer_347', file=name)},
            'attachments': {name + '.player': '2020-01-01 00:30:00 GMT,5+-3j'},
        }
        anonymization.distPseudomizeNames(feeder)
        self.assertNotIn('customer_347', json.dumps(feeder))
        self.assertEqual(feeder['attachments'], {
            feeder['tree']['2']['file']: '2020-01-01 00:30:00 GMT,5-3j',
        })
