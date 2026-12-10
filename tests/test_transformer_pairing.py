import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from omf.models import transformerPairing
from omf.solvers.sdsmc.MeterTransformerPairing import M2TFuncs, M2TUtils


class TransformerPairingTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.ids = self.path / 'ids.csv'
        self.ids.write_text('001\n002\n')
        self.labels = self.path / 'current.csv'
        self.ami = self.path / 'measurements.csv'
        self.ami.write_text('120,121\n' * 385)

    def test_custom_data_never_inherits_demo_scores(self):
        inputs = dict(transformerLabelsDataFileName=self.labels.name)
        files = [(self.ids, 'CustomerIDs_AMI.csv')]
        with self.assertRaisesRegex(ValueError, 'current transformer labels'):
            transformerPairing._labelFiles(self.path, inputs, files)
        self.labels.write_text('8,8\n')
        self.assertEqual(transformerPairing._labelFiles(self.path, inputs, files),
                         (self.labels, None, False))

    def test_customer_alignment(self):
        def read():
            return M2TUtils.ReadPairingInputs(self.ami, self.ami, self.ids, self.labels,
                                             None, reactivePath=self.ami)
        self.labels.write_text('8,8\n')
        self.assertEqual(read()[3], ['001', '002'])
        self.labels.write_text('8,8,9\n')
        with self.assertRaisesRegex(ValueError, 'one integer per customer'):
            read()
        self.ids.write_text('001\n001\n')
        with self.assertRaisesRegex(ValueError, 'unique'):
            read()

    def test_zero_initial_errors(self):
        labels = np.array([[8, 8]])
        M2TUtils.ImprovementAnalysis(self.path, labels, labels, labels, ['001', '002'])
        stats = pd.read_csv(self.path / 'outputs_ImprovementStats.csv', keep_default_na=False)
        self.assertEqual(stats.iloc[0].tolist(), [0, 0, 0, 'N/A'])

    def test_constant_meter_and_recovery_in_a_later_window(self):
        ids = ['001', '002']
        changes = np.zeros((384, 2))
        with self.assertRaisesRegex(ValueError, 'varying voltage changes'):
            M2TUtils.PairingCorrelation(changes, ids)
        changes[:, 0] = np.arange(384)
        with self.assertRaisesRegex(ValueError, 'varying voltage changes'):
            M2TUtils.PairingCorrelation(changes, ids)
        valid = np.column_stack([np.arange(384), -np.arange(384)])
        matrix = M2TUtils.PairingCorrelation(np.vstack([changes, valid]), ids)
        np.testing.assert_allclose(matrix, [[1, -1], [-1, 1]])

    def test_split_one_transformer_into_two_correlated_groups(self):
        labels = np.array([[8, 8, 8, 8]])
        correlations = np.kron(np.eye(2), np.ones((2, 2)))
        predicted, *_ = M2TFuncs.CorrectFlaggedTransErrors(
            [8], labels, ['001', '002', '003', '004'], correlations, 0.7,
            np.zeros((4, 4)), 1 - np.eye(4))
        np.testing.assert_array_equal(predicted, [[-1, -1, -2, -2]])
