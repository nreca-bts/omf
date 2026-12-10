import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from omf.models import transformerPairing
from omf.solvers.sdsmc.MeterTransformerPairing import M2TUtils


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
