import importlib.util
import unittest

import numpy as np


@unittest.skipUnless(importlib.util.find_spec('cvxpy'), 'CSSS requires the optional CVXPY package')
class SourceWeightsTests(unittest.TestCase):
    def test_hourly_weights_apply_once_per_residual(self):
        from omf.solvers.CSSS.CSSS import CSSS

        separation = CSSS([2, 3, 4])
        separation.addSource([1, 1, 1], name='home')
        model = separation.models['home']
        model['source'].value = np.array([[2.], [3.], [4.]])
        model['theta'].value = np.array([[1.]])
        for weights in (np.array([1, 2, 3]), np.array([[1], [2], [3]])):
            model['alpha'] = weights
            for cost, expected in [('sse', 36), ('l1', 14), ('l2', np.sqrt(98))]:
                with self.subTest(cost=cost, shape=weights.shape):
                    model['costFunction'] = cost
                    separation.updateSourceObj('home')
                    self.assertAlmostEqual(model['obj'].value, expected)


class TuningTests(unittest.TestCase):
    def test_cyclic_variance_filter_preserves_one_weight_per_time(self):
        from omf.solvers.CSSS.SolarDisagg import convolve_cyc

        values = [1., 3., 5.]
        np.testing.assert_allclose(convolve_cyc(values, [1]), values)
        np.testing.assert_allclose(convolve_cyc(values, [.5, .5]), [3, 2, 4])
        np.testing.assert_allclose(convolve_cyc(values, [.5, .5], left=False), [2, 4, 3])
        np.testing.assert_allclose(convolve_cyc(values, np.ones(12) / 12), [3, 3, 3])
