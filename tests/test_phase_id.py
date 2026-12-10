import tempfile
import unittest
from pathlib import Path

import pandas as pd

from omf.models import phaseId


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
