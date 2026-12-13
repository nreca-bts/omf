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
        files = [(self.ids, 'ami-customer-ids.csv')]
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

    def test_disjoint_windows_do_not_trigger_a_transformer_split(self):
        readings = np.full((768, 3), np.nan)
        readings[:384, 0] = readings[384:, 1] = np.arange(384)
        readings[:, 2] = np.tile(np.arange(384), 2)
        matrix = M2TUtils.PairingCorrelation(readings, ['a', 'b', 'c'])
        # Both meters agree with a third meter, but never overlap each other.
        labels = np.array([[1, 1, 1]])
        self.assertEqual(len(M2TFuncs.CCTransErrIdent(labels, .7, matrix)), 0)
        matrix[0, 2] = matrix[2, 0] = 0.0
        np.testing.assert_array_equal(M2TFuncs.CCTransErrIdent(labels, .7, matrix), [1])

    def test_too_few_power_samples_cannot_win_by_exact_interpolation(self):
        rng = np.random.default_rng(7)
        voltage = 240 + rng.normal(size=(30, 3))
        power = rng.uniform(0, 1000, size=voltage.shape)
        reactive = rng.uniform(0, 300, size=voltage.shape)
        power[3:, 1] = np.nan
        mse = M2TUtils.ParamEst_LinearRegression_NoQ(voltage, power, savePath=self.path)[-1]
        self.assertTrue(np.isinf(mse[0, 1]))
        self.assertTrue(np.isfinite(mse[0, 2]))
        power[3:5, 1] = 200
        mse = M2TUtils.ParamEst_LinearRegression(voltage, power, reactive, saveFlag=False)[-1]
        self.assertTrue(np.isinf(mse[1, 0]))
        self.assertTrue(np.isfinite(mse[0, 2]))

    def test_zero_reactive_current_cannot_establish_zero_reactance(self):
        rng = np.random.default_rng(42)
        voltage = 240 + rng.normal(size=(30, 3))
        power = rng.uniform(0, 1000, size=voltage.shape)
        reactive = rng.uniform(0, 300, size=voltage.shape)
        reactive[:, 1] = 0
        mse = M2TUtils.ParamEst_LinearRegression(voltage, power, reactive, saveFlag=False)[-1]
        self.assertTrue(np.isinf(mse[0, 1]))
        self.assertTrue(np.isfinite(mse[0, 2]))

    def test_a_meter_cannot_follow_an_obsolete_assignment(self):
        # A selects B. B in turn selects C, an unflagged meter.
        mse = np.ones((5, 5)) - np.eye(5)
        mse[0, 1] = mse[1, 0] = .2
        mse[1, 2] = mse[2, 1] = .1
        correlations = np.eye(5)
        correlations[:3, :3] = 1
        labels = np.array([[8, 9, 10, 8, 9]])
        for order in ([8, 9], [9, 8]):
            predicted, _ = M2TFuncs.CorrectFlaggedTransformers_WithDist(
                mse, correlations, .7, order, list('abcde'), labels)
            np.testing.assert_array_equal(predicted, [[10, 10, 10, 8, 9]])

    def test_two_disjoint_mutual_matches_split_the_flagged_transformer(self):
        correlations = np.kron(np.eye(2), np.ones((2, 2)))
        predicted, _ = M2TFuncs.CorrectFlaggedTransformers_WithDist(
            1 - np.eye(4), correlations, .7, [8], list('abcd'), np.array([[8, 8, 8, 8]]))
        first, second, third, fourth = predicted[0]
        self.assertEqual(first, second)
        self.assertEqual(third, fourth)
        self.assertNotEqual(first, third)

    def test_unflagged_transformers_are_preserved_on_intersecting_matches(self):
        # A and B favor peers from their original transformer (C and D).
        # C and D each choose different, unflagged peers E and F.
        labels = np.array([[8, 8, 8, 8, 9, 10]])
        mse = np.ones((6, 6)) - np.eye(6)
        correlations = np.eye(6)
        for a, b, error in [(0, 1, .5), (0, 2, .2), (1, 3, .2), (2, 4, .1), (3, 5, .1)]:
            correlations[a, b] = correlations[b, a] = 1
            mse[a, b] = mse[b, a] = error
        predicted, _ = M2TFuncs.CorrectFlaggedTransformers_WithDist(
            mse, correlations, .7, [8], list('abcdef'), labels)
        np.testing.assert_array_equal(predicted, [[9, 10, 9, 10, 9, 10]])

    def test_unavailable_power_is_not_evidence_for_a_singleton(self):
        labels = np.array([[1, 1]])
        mse = np.array([[0., np.inf], [np.inf, 0.]])
        with self.assertRaisesRegex(ValueError, '001'):
            M2TFuncs.CorrectFlaggedTransformers_WithDist(mse, np.eye(2), .7, [1], ['001', '002'], labels)
        with self.assertRaisesRegex(ValueError, '002'):
            M2TFuncs.CorrectFlaggedTransErrors([1], labels, ['001', '002'], np.eye(2), .7, mse, mse)

    def test_ranking_uses_first_flagging_threshold_and_rerun_drops_reactance(self):
        # The pair on 20 has zero correlation. The pair on 10 has 0.5.
        t = np.arange(384) * np.pi / 4
        delta = np.column_stack([np.sin(t), np.sin(t + np.pi / 3), np.sin(t), np.cos(t)])
        voltage = 240 + np.vstack([np.zeros(4), delta.cumsum(axis=0)])
        rng = np.random.default_rng(13)
        self.ids.write_text('001\n002\n003\n004\n')
        self.labels.write_text('10,10,20,20\n')
        np.savetxt(self.ami, voltage, delimiter=',')
        for filename in ['real.csv', 'reactive.csv']:
            np.savetxt(self.path / filename, rng.random(voltage.shape) * 1000, delimiter=',')
        np.savetxt(self.path / 'coordinates.csv', np.zeros((4, 2)), delimiter=',')
        inputs = dict(customerIDDataFileName=self.ids.name, transformerLabelsDataFileName=self.labels.name,
                      voltageDataFileName=self.ami.name, realPowerDataFileName='real.csv',
                      reactivePowerDataFileName='reactive.csv', customerLatLongDataFileName='coordinates.csv')
        for algorithm in ['reactivePower', 'customerLatLong']:
            transformerPairing.work(self.path, dict(inputs, algorithm=algorithm))
            ranked = pd.read_csv(self.path / 'outputs_RankedFlaggedTransformers.csv')
            self.assertEqual(ranked['Ranked Flagged Transformers'].tolist(), [20, 10])
            self.assertEqual((self.path / 'regXDistMatrix.pkl').exists(), algorithm == 'reactivePower')
