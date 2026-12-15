"""Exercise the complete offline study as well as the CSV and inference boundaries."""

import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from omf.models import __neoMetaModel__ as meta, disaggregation as model


class DisaggregationTests(unittest.TestCase):
    def test_offline_study_with_both_algorithms(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(model, 'DataSet', None):
            for algorithm in ('combOpt', 'fhmm'):
                with self.subTest(algorithm=algorithm):
                    folder = Path(tmp, algorithm)
                    self.assertTrue(model.new(str(folder)))
                    path = folder / 'allInputData.json'
                    inputs = json.loads(path.read_text())
                    self.assertEqual(inputs['trainSet'], 'CSV')
                    self.assertEqual(inputs['testSet'], 'CSV')
                    inputs['disaggAlgo'] = algorithm
                    path.write_text(json.dumps(inputs))
                    meta.heavyProcessing(str(folder), test_mode=True)
                    self.assertEqual(meta.getStatus(str(folder)), 'finished')
                    output = json.loads((folder / 'allOutputData.json').read_text())
                    self.assertAlmostEqual(output['measuredKwh'], 5.126)
                    self.assertAlmostEqual(output['estimatedKwh'], 5.09)
                    self.assertAlmostEqual(output['meanAbsoluteErrorW'], 1.5)
                    self.assertEqual(output['applianceEnergy'][0]['name'], 'Water heater')
                    self.assertAlmostEqual(sum(row['percent'] for row in output['applianceEnergy']), 100)
                    page = meta.renderTemplate(str(folder))
                    self.assertIn('Water heater', page)
                    self.assertIn('disaggregation.csv', page)
                    estimates = pd.read_csv(folder / 'disaggregation.csv')
                    self.assertEqual(len(estimates), 24)
                    np.testing.assert_allclose(estimates['Measured W'] - estimates['Estimated W'], estimates['Residual W'])
                    np.testing.assert_allclose(estimates.filter(regex='^Appliance W').sum(axis=1), estimates['Estimated W'])
                    for key in ('testPlot', 'trainPlot', 'disaggPlot', 'disaggPie'):
                        image = base64.b64decode(output[key])
                        self.assertTrue(image.startswith(b'\x89PNG'))
                        self.assertEqual(image, (folder / (key + '.png')).read_bytes())

    def test_user_uploads_and_zero_consumption(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp, 'study')
            model.new(str(folder))
            (folder / 'input_training.csv').write_text(
                '60\n2024-01-01 00:01:00,40,meter\n2024-01-01 00:01:00,40,<lamp>\n'
                '2024-01-01 00:00:00,0,meter\n')
            (folder / 'input_testing.csv').write_text('120\n2024-02-02 00:00:00,0\n')
            meta.heavyProcessing(str(folder), test_mode=True)
            output = json.loads((folder / 'allOutputData.json').read_text())
            self.assertEqual(output['samplePeriod'], 120)
            self.assertEqual(output['applianceEnergy'], [{'name': '<lamp>', 'kwh': 0, 'percent': 0}])
            self.assertIn('&lt;lamp&gt;', meta.renderTemplate(str(folder)))

    def test_average_complete_intervals_and_fill_missing_appliances(self):
        period, frame = model._read_csv(
            '60\n2024-01-01 00:01:00,40,meter\n2024-01-01 00:01:00,40,lamp\n'
            '2024-01-01 00:00:00,0,meter\n', True)
        self.assertEqual(frame.lamp.tolist(), [0, 40])
        self.assertEqual(model._resample(frame, period, 120).lamp.tolist(), [20])
        for target in (90, 180):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, 'complete intervals'):
                model._resample(frame, period, target)

    def test_bad_input_is_rejected_before_inference(self):
        reading = '2024-01-01 00:00:00,30,meter\n'
        for data, expected in [
            ('', 'sample period'), ('0\n' + reading, 'sample period'),
            ('60\n' + reading, 'appliance'), ('60\n' + reading * 2, 'unique timestamp'),
            ('60\n' + reading.replace('meter', 'lamp'), 'meter reading'),
            ('60\n' + reading.replace('30', 'NaN'), 'nonnegative watts'),
            ('60\n' + reading + '2024-01-01 00:05:00,10,meter\n2024-01-01 00:05:00,10,lamp\n', 'spaced'),
        ]:
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, expected):
                model._read_csv(data, True)
        with patch.object(model, 'DataSet', None), self.assertRaisesRegex(RuntimeError, 'REDD needs NILMTK'):
            model.work('', {'disaggAlgo': 'combOpt', 'trainSet': 'REDD', 'testSet': 'REDD'})

    def test_fhmm_uses_transition_history_to_resolve_equal_power(self):
        train = pd.DataFrame({'Lamp': [100, 0] * 6, 'Pump': [100] * 12})
        measured = np.array([200, 100, 200, 100])
        result = model._infer(train, measured, 'fhmm')
        np.testing.assert_array_equal(result[:, 0], [100, 0, 100, 0])
        np.testing.assert_array_equal(result[:, 1], [100] * 4)

    def test_state_growth_is_bounded(self):
        train = pd.DataFrame([[10] * 12])
        with self.assertRaisesRegex(ValueError, 'fewer appliances'):
            model._infer(train, np.array([10]), 'fhmm')
        with self.assertRaisesRegex(ValueError, 'fewer appliances'):
            model._infer(pd.DataFrame([[10] * 12, [20] * 12]), np.array([10]), 'combOpt')
