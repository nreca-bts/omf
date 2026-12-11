import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf.models import __neoMetaModel__ as lifecycle, modelSkeleton, smartSwitching


class ModelLifecycleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.model = Path(temporary.name)
        self.inputs = self.model / 'allInputData.json'
        self.outputs = self.model / 'allOutputData.json'
        self.stderr = self.model / 'stderr.txt'
        self.ppid = self.model / 'PPID.txt'
        self.pid = os.getpid() + 1
        self.inputs.write_text('{"modelType":"modelSkeleton","input1":"2","input2":"3"}')

    def test_single_feeder_study_validates_the_selected_circuit(self):
        (self.model / 'retired.omd').write_text('{"syntax":"DSS","tree":{}}')
        (self.model / 'active.omd').write_text('{"tree":{"1":{"object":"meter"}}}')
        settings = {'modelType': 'smartSwitching', 'feederName1': 'active'}
        self.inputs.write_text(json.dumps(settings))
        with patch.object(smartSwitching, 'work', side_effect=lambda d, i: {'used': lifecycle.selectedFeederName(d, i)}):
            lifecycle.heavyProcessing(self.model, test_mode=True)
        self.assertEqual(json.loads(self.outputs.read_text())['used'], 'active')
        with self.assertRaisesRegex(ValueError, 'Select an input feeder'):
            lifecycle.selectedFeederName(self.model, {})
        (self.model / 'retired.omd').unlink()
        self.assertEqual(lifecycle.selectedFeederName(self.model, {}), 'active')

    def test_unreadable_inputs_survive_a_failed_run(self):
        for original in ('{"broken":', '[]'):
            with self.subTest(original=original):
                self.inputs.write_text(original)
                self.ppid.write_text('-999')
                lifecycle.heavyProcessing(self.model, test_mode=False)
                self.assertEqual(self.inputs.read_text(), original)
                self.assertIn('Traceback', self.stderr.read_text())
                self.assertEqual(lifecycle.getStatus(self.model), 'stopped')

    def test_missing_inputs_do_not_replace_either_saved_file(self):
        self.inputs.unlink()
        self.outputs.write_text('{"previous":true}')
        self.ppid.write_text('-999')
        lifecycle.heavyProcessing(self.model, test_mode=False)
        self.assertFalse(self.inputs.exists())
        self.assertFalse(self.ppid.exists())
        self.assertEqual(self.outputs.read_text(), '{"previous":true}')
        self.assertIn('FileNotFoundError', self.stderr.read_text())

    def test_failed_output_is_never_published_and_retry_clears_errors(self):
        self.outputs.write_text('{"previous":true}')
        self.ppid.write_text('-999')
        with patch.object(modelSkeleton, 'work', return_value={'bad': object()}):
            lifecycle.heavyProcessing(self.model, test_mode=False)
        self.assertEqual(lifecycle.getStatus(self.model), 'stopped')
        self.assertEqual(set(self.model.iterdir()), {self.inputs, self.stderr})
        self.assertIn('TypeError', self.stderr.read_text())
        self.assertEqual(json.loads(self.inputs.read_text())['stderr'], self.stderr.read_text())

        lifecycle.runForeground(self.model)
        self.assertEqual(lifecycle.getStatus(self.model), 'finished')
        self.assertNotIn('stderr', json.loads(self.inputs.read_text()))
        self.assertFalse(self.stderr.exists())
        results = json.loads(self.outputs.read_text())
        self.assertEqual(results['output'], '5')
        self.assertNotIn('stderr.txt', results['fileNames'])

    def test_invalid_input_mutation_preserves_the_saved_value(self):
        def work(model_dir, inputs):
            inputs['input1'] = object()
            return {}

        with patch.object(modelSkeleton, 'work', work):
            lifecycle.heavyProcessing(self.model, test_mode=False)
        saved = json.loads(self.inputs.read_text())
        self.assertEqual(saved['input1'], '2')
        self.assertIn('TypeError', saved['stderr'])
        self.assertEqual(set(self.model.iterdir()), {self.inputs, self.stderr})

    def test_cleanup_precedes_raising_in_test_mode(self):
        self.ppid.write_text('-999')
        with patch.object(modelSkeleton, 'work', return_value={'bad': object()}):
            with self.assertRaises(TypeError):
                lifecycle.heavyProcessing(self.model, test_mode=True)
        self.assertEqual(set(self.model.iterdir()), {self.inputs})

    @patch('os.kill')
    def test_late_cancel_keeps_results_and_skips_invalid_pids(self, kill):
        self.outputs.write_text('{}')
        (self.model / 'PID.txt').write_text('12345')
        lifecycle.cancel(self.model)
        self.ppid.write_text('-999')
        lifecycle.cancel(self.model)
        self.assertTrue(self.ppid.exists())
        for pid in ('0', '1', '-1', 'bad', ''):
            self.ppid.write_text(pid)
            lifecycle.cancel(self.model)
            self.assertEqual(lifecycle.getStatus(self.model), 'finished')
        kill.assert_not_called()
        self.assertEqual(self.outputs.read_text(), '{}')

    @patch('os.kill', side_effect=ProcessLookupError)
    def test_stale_run_marker_does_not_erase_results(self, kill):
        self.outputs.write_text('{}')
        self.ppid.write_text(str(self.pid))
        (self.model / 'PID.txt').write_text('12345')
        lifecycle.cancel(self.model)
        kill.assert_called_once_with(self.pid, 15)
        self.assertEqual(lifecycle.getStatus(self.model), 'finished')

    @patch('os.kill', side_effect=PermissionError)
    def test_refused_cancellation_keeps_the_run_marker(self, kill):
        self.ppid.write_text(str(self.pid))
        lifecycle.cancel(self.model)
        kill.assert_called_once_with(self.pid, 15)
        self.assertEqual(lifecycle.getStatus(self.model), 'running')

    @patch('os.kill')
    def test_cancel_running_model_ignores_invalid_solver_pid(self, kill):
        self.ppid.write_text(str(self.pid))
        (self.model / 'PID.txt').write_text('-1')
        lifecycle.cancel(self.model)
        kill.assert_called_once_with(self.pid, 15)
        self.assertEqual(set(self.model.iterdir()), {self.inputs})
