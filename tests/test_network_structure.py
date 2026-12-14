"""Small feeders for connectivity inference, including zero-weight edges."""
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from omf.models import networkStructure as model


class NetworkStructureTests(unittest.TestCase):
    def test_saved_training_pair_points_to_current_voltage_example(self):
        previous = model._trainingFile('/static/testFiles/smartswitch_volt1.csv', '.csv')
        current = model._trainingFile('/static/examples/network-structure/ieee-37-node-voltages.csv', '.csv')
        self.assertEqual(previous, current)
        self.assertTrue(current.is_file())
        with self.assertRaises(ValueError):
            model._trainingFile('/../other.csv', '.csv')

    def test_shared_names_and_identical_readings(self):
        # m10 precedes m1 in the file. m1 and m2 have identical measurements.
        tree = {
            '1': dict(object='node', name='m10', latitude=0, longitude=9),
            '2': dict(object='node', name='m1', latitude=0, longitude=1),
            '3': dict(object='node', name='m2', latitude=0, longitude=1),
            '4': {'object': 'switch', 'from': 'm2', 'to': 'm1'},
            '5': {'object': 'overhead_line', 'from': 'm10', 'to': 'm1'},
        }
        with tempfile.TemporaryDirectory() as tmp:
            omd = Path(tmp) / 'feeder.omd'
            csv = Path(tmp) / 'voltage.csv'
            omd.write_text(json.dumps(dict(tree=tree)))
            csv.write_text('node_name,voltA_real,voltA_imag,voltB_real,voltB_imag,voltC_real,voltC_imag\n'
                           'm2,1,0,0,0,0,0\nm10,9,0,0,0,0,0\nm1,1,0,0,0,0,0\n')
            names, actual, inferred = model._network(omd, csv, None, 'True', 'True')
            self.assertEqual(names, ['m1', 'm10', 'm2'])
            self.assertEqual(model._coordinates(tree, names).coord1.tolist(), [1, 9, 1])
            self.assertEqual(actual, {(0, 1), (0, 2)})
            self.assertEqual(inferred, {'distance': actual, 'voltage': actual})
            self.assertEqual(model._samples(3, actual, inferred), ([[1, 1], [1, 1], [0, 0]], [1, 1, 0]))

            csv.write_text(csv.read_text().replace('m1,', 'other,'))
            with self.assertRaisesRegex(ValueError, 'missing.*m1'):
                model._network(omd, csv, None, 'False', 'True')
            self.assertEqual(model._network(omd, None, None, 'True', 'False')[2], {'distance': actual})

    def test_overlap_against_all_16_labeled_trees_on_four_nodes(self):
        path = {(0, 1), (1, 2), (2, 3)}
        np.testing.assert_allclose(model._overlapDistribution(4, path), np.array([1, 7, 7, 1]) / 16)

    def test_numbered_nodes_match_named_terminals_and_parallel_links_are_counted_once(self):
        tree = {
            '1': dict(object='node:1', name='start', latitude=1, longitude=1),
            '2': dict(object='node:2', name='mid', latitude=2, longitude=1),
            '3': dict(object='node', name='end', latitude=3, longitude=1),
            '4': {'object': 'switch:4', 'from': 'node:1', 'to': 'node:2'},
            '5': {'object': 'overhead_line', 'from': 'mid', 'to': 'start'},
            '6': {'object': 'sectionalizer', 'from': 'end', 'to': 'node:2'},
        }
        with tempfile.TemporaryDirectory() as tmp:
            omd = Path(tmp) / 'feeder.omd'
            omd.write_text(json.dumps({'tree': tree}))
            csv = Path(tmp) / 'voltages.csv'
            csv.write_text('node_name,voltA_real,voltA_imag,voltB_real,voltB_imag,voltC_real,voltC_imag\n'
                           'start,120,0,0,0,0,0\nnode:2,119,0,0,0,0,0\nend,118,0,0,0,0,0\n')
            names, actual, inferred = model._network(omd, csv, tmp, 'True', 'True')
            self.assertEqual(names, ['end', 'mid', 'start'])
            self.assertEqual(actual, {(0, 1), (1, 2)})
            self.assertEqual(inferred, {'distance': actual, 'voltage': actual})
            self.assertEqual(len((Path(tmp) / 'connectivity.csv').read_text().splitlines()), 3)

    def test_gridlabd_voltdump_preamble_does_not_hide_csv_header_or_change_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            csv = Path(tmp) / 'voltDump.csv'
            csv.write_text('# voltDump.csv run at 2000-01-01 00:00:00 UTC on 2 nodes\n'
                           'node_name,voltA_real,voltA_imag,voltB_real,voltB_imag,voltC_real,voltC_imag\n'
                           'load#2,110,0,0,0,0,0\n001,120,0,0,0,0,0\n')
            values = model._voltages(csv, ['001', 'load#2'])
            self.assertEqual(values.voltA_real.tolist(), [120, 110])
