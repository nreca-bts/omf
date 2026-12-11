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

    def test_tuning_excludes_known_aggregate_load_without_losing_its_truth(self):
        from omf.solvers.CSSS.SolarDisagg import SolarDisagg_IndvHome

        # Supply the regression data directly so no optimization package is needed.
        home = SolarDisagg_IndvHome.__new__(SolarDisagg_IndvHome)
        home.solarRegressors = np.array([[0.], [1.], [2.], [0.]])
        home.loadRegressors = home.tuningRegressors = np.ones((4, 1))
        home.models = {'PV': {'regressor': home.solarRegressors}, 'AggregateLoad': {}}
        home.trueValues = {'PV': np.array([0., -2., -4., 0.]), 'AggregateLoad': np.full(4, 5.)}
        home.aggregateSignal = sum(home.trueValues.values())
        home.netloads = {'PV': home.aggregateSignal}
        home.fitTuneModels()
        np.testing.assert_allclose(home.Solar_var_norm.predict(home.tuningRegressors), 0., atol=1e-12)
        self.assertIn('AggregateLoad', home.trueValues)
        del home.trueValues['PV']
        for tune in (home.fitTuneModels, home.tuneAlphas_v1):
            with self.assertRaisesRegex(ValueError, 'measured solar'):
                tune()


class PerformanceTests(unittest.TestCase):
    def reports(self, measured, estimated, **options):
        from types import SimpleNamespace
        from omf.solvers.CSSS.SolarDisagg import SolarDisagg_IndvHome, SolarDisagg_IndvHome_Realtime

        for estimator in (SolarDisagg_IndvHome, SolarDisagg_IndvHome_Realtime):
            home = estimator.__new__(estimator)
            home.models = {'PV': {'source': SimpleNamespace(value=np.asarray(estimated)[:, None])}}
            home.trueValues = {'PV': np.asarray(measured)}
            home.calcPerformanceMetrics(**options)
            yield home.performanceMetrics.loc['PV']

    def test_normalized_errors_of_negative_generation_are_unsigned(self):
        for pv in self.reports([0, -2, -4], [0, -1, -2]):
            self.assertAlmostEqual(pv['cv'], np.sqrt(5 / 3) / 2)
            self.assertAlmostEqual(pv['cv_pos'], np.sqrt(5 / 2) / 3)
            self.assertEqual(pv['pmae'], .5)
            self.assertEqual(pv['pmae_pos'], .5)
            self.assertEqual(pv['mbe'], -1)
            self.assertEqual(pv['mean'], -2)

    def test_dropzeros_removes_matching_nighttime_estimates(self):
        for pv in self.reports([0, -2, 0, -4], [-5, -2, -7, -4], dropzeros=True):
            self.assertEqual(pv['rmse'], 0)
            self.assertEqual(pv['mean'], -3)
        for pv in self.reports([0, 0], [-1, -2], dropzeros=True):
            self.assertTrue(pv.isna().all())
        for pv in self.reports([0, -2, 0, -4], [-5, -2, -7, -4]):
            self.assertAlmostEqual(pv['rmse'], np.sqrt(74 / 4))
