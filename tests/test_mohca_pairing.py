import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from omf.solvers.mohca_cl import transformer_customer_mapping_isu as pairing


class MeterGroupingTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.meter = self.folder / 'meter.csv'
        self.coords = self.folder / 'coords.csv'
        self.times = pd.date_range('2024-01-02', periods=72, freq='h')

    def frame(self, bus, scale):
        kw = np.arange(len(self.times)) ** 2 * scale / 1000
        return pd.DataFrame(dict(busname=bus, datetime=self.times, kw_reading=kw,
                                 v_reading=240 - kw))

    def test_grouping_aligns_meter_steps_and_coordinates_by_id(self):
        a, b, c = (self.frame(bus, i) for i, bus in enumerate(['001', '1', 'C'], 1))
        pd.concat([a, b.iloc[::-1], c]).to_csv(self.meter, index=False)
        power, voltage, *_ = pairing.transform_input_to_matrices(self.meter, 3)
        np.testing.assert_allclose(power[:, 1], b.kw_reading)
        np.testing.assert_allclose(voltage[:, 1], b.v_reading / 240)
        self.coords.write_text('busname,X,Y\n1,3,4\nC,3,0\n001,0,0\n')
        with patch.object(pairing, 'generate_connection_results_exact',
                          return_value=[[1, 3], [2]]) as cluster:
            result = pairing.get_groupings(self.meter, self.folder / 'out.csv', 2, True, self.coords)
        np.testing.assert_allclose(cluster.call_args.args[4], [[0, 5, 3], [5, 0, 4], [3, 4, 0]])
        self.assertEqual(result.values.tolist(), [['001', 1, 0, 0], ['1', 2, 3, 4], ['C', 1, 3, 0]])

    def test_misaligned_timestamps_do_not_produce_correlations(self):
        a, b = self.frame('a', 1), self.frame('b', 2)
        b.loc[1, 'datetime'] = b.loc[0, 'datetime']
        pd.concat([a, b]).to_csv(self.meter, index=False)
        with self.assertRaisesRegex(ValueError, 'timestamp'):
            pairing.transform_input_to_matrices(self.meter, 2)

    def test_full_leap_february_counts_toward_four_subhourly_months(self):
        self.times = pd.date_range('2024-01-01', '2024-04-30 23:30', freq='30min')
        self.frame('a', 1).to_csv(self.meter, index=False)
        power, *_ = pairing.transform_input_to_matrices(self.meter, 1)
        # As with hourly data, drop Jan 1 and Feb 29 before correlation.
        self.assertEqual(power.shape, ((31 + 29 + 31 + 30 - 2) * 48, 1))

    def test_ties_keep_each_meter_in_its_own_candidate_list(self):
        # The grouping loops consume the first remaining meter via this
        # list. Omitting it can prevent the loops from making progress.
        deltas = np.tile(np.arange(48)[:, None], (1, 5))
        _, groups = pairing.correlation_calculation(deltas, deltas, 5, 60)
        for meter, peers in enumerate(groups):
            self.assertIn(meter, peers)
            self.assertLessEqual(len(peers), 3)

    def test_cluster_metrics_use_the_same_order_as_meter_labels(self):
        # Merge meters 1 and 3, which are the only highly correlated pair.
        correlations = np.eye(4)
        correlations[1, 3] = correlations[3, 1] = .95
        values = np.array([[0., 1., 2., 1.01], [0., 1., 2., 1.02]])
        with patch.object(pairing, 'silhouette_score', wraps=pairing.silhouette_score) as score:
            pairing.Connection_adjustment_est([0, 1, 2, 3], [[i] for i in range(4)], 4,
                                              correlations, 3, None, values)
        readings, labels = score.call_args.args
        np.testing.assert_array_equal(readings[labels == labels[1]], values[:, [1, 3]].T)

    def test_a_constant_metric_does_not_mask_other_scores(self):
        groups = {
            2: dict(silhouette=0., davies_bouldin=1., calinski_harabasz=1., cluster_set='a'),
            3: dict(silhouette=0., davies_bouldin=.5, calinski_harabasz=2., cluster_set='b')}
        self.assertEqual(pairing.select_best_cluster(groups), (3, 'b'))

    def test_flat_day_is_skipped_and_missing_variation_is_reported(self):
        deltas = np.tile(np.arange(48)[:, None], (1, 3))
        deltas[:24, 1] = 0
        correlations, _ = pairing.correlation_calculation(deltas, deltas, 3, 60)
        np.testing.assert_allclose(correlations, np.ones((3, 3)))
        deltas[:, 1] = 0
        with self.assertRaisesRegex(ValueError, 'varying'):
            pairing.correlation_calculation(deltas, deltas, 3, 60)

    def test_requested_minimum_can_be_met_without_merging(self):
        clusters = pairing.generate_connection_results_estimate(
            3, 3, [[0], [1], [2]], np.eye(3), None, np.ones((3, 3)), num_iterations=1)
        self.assertEqual(clusters, [[1], [2], [3]])

    def test_uncorrelated_groups_merge_with_a_distinct_neighbor(self):
        clusters = pairing.generate_connection_results_exact(
            3, 2, [[0], [1], [2]], np.eye(3), np.zeros((3, 3)), num_iterations=1)
        self.assertEqual(len(clusters), 2)
        self.assertEqual(sorted(sum(clusters, [])), [1, 2, 3])
