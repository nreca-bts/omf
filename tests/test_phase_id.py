import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import numpy as np
import pandas as pd

from omf.models import phaseId
from omf.solvers.sdsmc.PhaseIdentification import CA_Ensemble_Funcs as ensemble, PhaseIdent_Utils as utils


class PhaseIdTests(unittest.TestCase):
    def test_unclassified_meter_is_not_a_change(self):
        report = phaseId._phaseReport(pd.DataFrame({
            'customer ID': ['001', '002', '003'],
            'Original Phase Labels (with errors)': [1, 1, 3],
            'Predicted Phase Labels': [1, 2, -99],
            'Confidence Score': [0.9, 0.5, -99],
            'Final Cluster Label': [0, 1, -99],
        }))
        self.assertEqual(report['phasingResults'][-1], ('003', 3, 'N/A', 'N/A', 'N/A'))
        self.assertEqual(report['changedCount'], 1)
        self.assertEqual(report['classifiedCount'], 2)
        self.assertEqual(report['unclassifiedCount'], 1)
        self.assertEqual(report['warningData'], {3: 0.0})

    def test_concurrent_warnings_use_only_classified_meters(self):
        for predictions, expected in (
            ([1] * 95 + [2] * 3 + [3] * 2 + [-99] * 25, [True, {1: 95, 2: 3, 3: 2}]),
            ([1, 2, 3, -99], [False]),
            ([-99], [False]),
        ):
            frame = pd.DataFrame({'Predicted Phase Labels': predictions})
            self.assertEqual(phaseId.predicted_phase_labels_warning(frame), expected)

    def test_duplicate_ids_and_invalid_phase_are_rejected_before_clustering(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'ami.csv'
            inputs = dict(amiMeterDataFileName=path.name, kFinal='2', windowSize='default')
            for data, error in [('x,x\n1,2\n', 'unique'), ('x,y\n1,2.5\n', 'row 2'),
                                ('x,y\n1,2\n120,120\n', 'Window size')]:
                path.write_text(data)
                with self.assertRaisesRegex(ValueError, error):
                    phaseId.work(folder, inputs)

    def test_unobserved_pairs_cannot_establish_phase_separation(self):
        # The two groups never overlap. A third window has too few meters for a vote.
        ids = list('abcdef')
        deltas = np.full((6, 6), np.nan)
        deltas[:2, :3] = deltas[2:4, 3:] = deltas[4:, :2] = 1
        phases = np.array([[1, 1, 1, 2, 2, 2]])
        clusters = np.array([0, 0, 0, 1, 1, 1])
        with patch.object(ensemble, 'SPClustering', return_value=np.array([0, 0, 1])), \
             patch.object(ensemble, 'SPClustering_Precomp', return_value=clusters) as final:
            _, _, _, _, matrix, counts = ensemble.CAEnsemble(
                deltas, [2], 2, ids, 2, numPhases=np.ones((1, 6)), printLowWinWarningFlag=False)
        self.assertTrue(np.isfinite(final.call_args.args[0]).all())
        scores = utils.Calculate_ModifiedSilhouetteCoefficients(matrix, ids, clusters, phases, 2)
        np.testing.assert_array_equal(scores, np.zeros(6))
        np.testing.assert_array_equal(counts, np.ones(6))

    def test_confidence_compares_only_observed_neighbors_in_each_cluster(self):
        matrix = np.array([[1, .8, np.nan, .6, np.nan]] * 5)
        scores = utils.Calculate_ModifiedSilhouetteCoefficients(
            matrix, list('abcde'), [0, 0, 0, 1, 1], np.array([[1, 1, 1, 2, 2]]), 2)
        self.assertAlmostEqual(scores[0], (.4 - .2) / .4)

    def test_outage_readings_and_ties_do_not_create_spurious_phase_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'ami.csv'
            # A 240 V meter's half-year outage must not make its live 240 V
            # readings look like 2 pu. The last meter is out for the whole run.
            data = np.vstack([np.tile([240, 241, 240, 241, 240], (8, 1)).T,
                              np.zeros((5, 8))])
            data[:, -1] = 0
            np.savetxt(path, data, delimiter=',', header='001,b,c,d,e,f,g,h\n1,2,3,3,3,3,3,1', comments='')
            labels = np.array([0, 0, 1, 1, 1, 1, 1])
            with patch.object(ensemble, 'SPClustering', return_value=np.arange(7) % 6), \
                 patch.object(ensemble, 'SPClustering_Precomp', return_value=labels):
                report = phaseId.work(folder, dict(amiMeterDataFileName=path.name, kFinal='2', windowSize='4'))
            self.assertEqual(report['changedCount'], 0)
            self.assertEqual(report['classifiedCount'], 5)
            unavailable = {row[0] for row in report['phasingResults'] if row[2] == 'N/A'}
            self.assertEqual(unavailable, {'001', 'b', 'h'})

    def test_requested_clusters_cannot_exceed_analyzable_meters(self):
        deltas = np.ones((3, 9))
        deltas[:, 7:] = np.nan
        with patch.object(ensemble, 'SPClustering', return_value=np.arange(7) % 6):
            with self.assertRaisesRegex(ValueError, '7 meters'):
                ensemble.CAEnsemble(deltas, [6], 8, list('abcdefghi'), 3, numPhases=np.ones((1, 9)))
