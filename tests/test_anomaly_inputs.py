import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from omf.models import anomalyDetector as model
from omf.solvers import anomalyDetection


class MeterInputTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / 'hourly.csv'
        self.options = dict(fileDataFileName=self.path.name, startDate='2024-02-29',
                            confidence='0.95', norm_confidence='0.9', demandTempBool='False',
                            neighbors='3', samples='0.5', estimators='10', contaminationLof='0',
                            contaminationIso='0', windowSize='4', alphabetSize='5')

    def test_all_detectors_keep_the_same_readings(self):
        for header in ['', 'meter,temp\n']:
            with self.subTest(header=header):
                self.path.write_text(header + ''.join(f'{-i},0\n' for i in range(17)))
                with patch.object(model, 'importlib') as packages:
                    packages.util.find_spec.return_value = None
                    result = model.work(self.folder, self.options)
                values = [-i for i in range(17)]
                self.assertEqual(result['y'], values)
                self.assertNotIn('katrina_outlier', result)
                for chart in ['plotLof', 'plotIso']:
                    data, flags = json.loads(result[chart])
                    self.assertEqual(data['y'], values)
                    self.assertEqual(flags['y'], [values[i] for i in flags['x']])
                self.assertEqual(json.loads(result['plotSax'])[0]['y'], values[:14])

    def test_bad_readings_do_not_shift_the_series(self):
        for text in ['1,2\n\n3,4\n', '1,2\n3,nan\n', '1,\n2,3\n', 'a,a\n1,2\n3,4\n']:
            self.path.write_text(text)
            with self.assertRaises(ValueError):
                model._readData(self.folder, self.options)
        np.testing.assert_allclose(model._normalized(pd.DataFrame([[-4, 0], [-2, 0]])), [[-1, 0], [-0.5, 0]])

    def test_prophet_cache_only_tracks_successful_fits(self):
        def fit(series, folder, confidence):
            result = series.assign(yhat=series.y, yhat_lower=series.y - 1, yhat_upper=series.y + 1)
            result.to_csv(folder / f'forecasted_{confidence}.csv', index=False)
            return result

        self.path.write_text('y,custom\n1,20\n2,30\n3,40\n')
        with patch.object(model, 'importlib') as packages, \
                patch.object(anomalyDetection, 'train_prophet', side_effect=fit) as train:
            packages.util.find_spec.return_value = True
            model.workProphet(self.folder, self.options)
            model.workProphet(self.folder, self.options)
            self.assertEqual(train.call_count, 1)
            options = self.options | {'startDate': '2024-03-01'}
            model.workProphet(self.folder, options)
            self.assertEqual(train.call_count, 2)
            train.side_effect = RuntimeError('fit failed')
            options['yLabel'] = 'custom'
            with self.assertRaises(RuntimeError):
                model.workProphet(self.folder, options)
            train.side_effect = fit
            out = model.workProphet(self.folder, options)
            self.assertEqual(out['yhat'], [20, 30, 40])
            self.assertEqual(train.call_count, 4)
