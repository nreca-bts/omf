import json
import multiprocessing
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from omf import web
from omf.models import __neoMetaModel__ as lifecycle, modelSkeleton, smartSwitching, solarEngineering, voltageDrop


def sleeping_process(test):
    '''Start a process that stays alive during the test, so a run marker can name a live PID.'''
    process = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])
    test.addCleanup(process.wait)
    test.addCleanup(process.kill)
    return process.pid


def exited_pid():
    '''The PID of a process that has exited, as a killed worker leaves in its marker.'''
    process = subprocess.Popen([sys.executable, '-c', 'pass'])
    process.wait()
    return process.pid


class ModelLifecycleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.model = Path(temporary.name)
        self.inputs = self.model / 'allInputData.json'
        self.outputs = self.model / 'allOutputData.json'
        self.stderr = self.model / 'stderr.txt'
        self.ppid = self.model / 'PPID.txt'
        self.inputs.write_text('{"modelType":"modelSkeleton","input1":"2","input2":"3"}')

    def test_development_server_starts_a_fresh_opendss_worker(self):
        folder = self.model / 'study'
        self.assertTrue(voltageDrop.new(str(folder), rezSqIn='25'))
        self.assertEqual(lifecycle._workerContext(), multiprocessing.get_context())
        with web.app.test_request_context(environ_overrides={'werkzeug.socket': object()}):
            self.assertEqual(lifecycle._workerContext().get_start_method(), 'spawn')
            process = lifecycle.run(str(folder))
        process.join(timeout=90)
        if process.is_alive():
            process.terminate()
            process.join()
            self.fail('OpenDSS worker did not finish')
        self.assertEqual(process.exitcode, 0)
        self.assertFalse((folder / 'PPID.txt').exists())
        self.assertTrue(json.loads((folder / 'allOutputData.json').read_text())['voltageDrop'])

    def test_failed_marker_write_stops_the_worker(self):
        with patch.object(web, 'locked_open', side_effect=PermissionError), \
                patch.object(lifecycle._workerContext(), 'Process') as factory:
            with self.assertRaises(PermissionError):
                lifecycle.run(self.model)
        worker = factory.return_value
        worker.terminate.assert_called_once()
        worker.join.assert_called_once()

    def test_worker_start_failure_only_cleans_up_its_own_marker(self):
        ctx = lifecycle._workerContext()
        with patch.object(ctx, 'Pipe') as pipe, patch.object(ctx, 'Process') as factory:
            ready, signal = MagicMock(), MagicMock()
            signal.send_bytes.side_effect = BrokenPipeError
            pipe.return_value = ready, signal
            with self.assertRaises(BrokenPipeError):
                lifecycle.run(self.model)
            self.assertFalse(self.ppid.exists())
            self.ppid.write_text('123')
            with self.assertRaises(FileExistsError):
                lifecycle.run(self.model)
            self.assertEqual(self.ppid.read_text(), '123')
            self.assertEqual(factory.return_value.terminate.call_count, 2)
            self.assertEqual(factory.return_value.join.call_count, 2)

    def test_fast_comparison_cannot_leave_a_running_marker_after_finishing(self):
        # Simulate a worker that finishes at the earliest permitted moment,
        # before the parent returns from start() or from the start signal.
        ctx = lifecycle._workerContext()
        def finish():
            self.ppid.unlink(missing_ok=True)
        with patch.object(ctx, 'Process') as process, patch.object(ctx, 'Pipe') as pipe, \
                patch.object(multiprocessing, 'Process') as direct:
            ready, signal = MagicMock(), MagicMock()
            pipe.return_value = ready, signal
            direct.return_value.start.side_effect = finish
            signal.send_bytes.side_effect = lambda _: finish()
            solarEngineering.run(self.model)
            self.assertFalse(self.ppid.exists())
            process.return_value.start.assert_called_once()
            signal.send_bytes.assert_called_once()

    def test_output_list_contains_only_downloadable_results(self):
        (self.model / 'study.csv').touch()
        lifecycle.runForeground(self.model)
        output = json.loads(self.outputs.read_text())
        self.assertEqual(set(output['fileNames']), {path.name for path in self.model.iterdir()})
        output['fileNames'].append('PPID.txt')  # Previously saved result
        self.outputs.write_text(json.dumps(output))
        html = lifecycle.renderTemplate(self.model)
        self.assertNotIn('/PPID.txt"', html)
        self.assertIn('/study.csv"', html)

    def test_damaged_output_still_allows_rerunning_with_the_saved_inputs(self):
        for data in ('{"partial":', 'null', '[]'):
            with self.subTest(data=data):
                self.outputs.write_text(data)
                html = lifecycle.renderTemplate(self.model, datastoreNames={'currentUser': self.model.parent.name})
                self.assertIn('id="runButton"', html)
                self.assertIn('Saved results could not be read', html)
                self.assertIn('name="input1" value="2"', html)
                self.assertEqual(self.outputs.read_text(), data)
                self.assertNotIn('stderr', json.loads(self.inputs.read_text()))

    def test_pending_run_hides_prior_results_and_handles_old_runtime_metadata(self):
        self.outputs.write_text('{"output":"previous calculation"}')
        self.ppid.write_text('-999')
        for extra in ({}, {'runStartTime': '2020-05-01T00:00:00+00:00', 'runtimeEst_min': None}):
            with self.subTest(extra=extra):
                self.inputs.write_text(json.dumps(dict(modelType='modelSkeleton', **extra)))
                html = lifecycle.renderTemplate(self.model)
                self.assertIn('id ="runIndicator"', html)
                self.assertNotIn('previous calculation', html)
                self.assertIn('allOutputData=null', html)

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
        # A solver marker without a run marker is cleaned up, but its exited process is not signalled.
        (self.model / 'PID.txt').write_text(str(exited_pid()))
        lifecycle.cancel(self.model)
        self.assertFalse((self.model / 'PID.txt').exists())
        # A foreground run in another process is never signalled and keeps its marker.
        self.ppid.write_text(str(-sleeping_process(self)))
        lifecycle.cancel(self.model)
        self.assertTrue(self.ppid.exists())
        # Older versions wrote -999 for every foreground run. It names no process, so cancel removes it.
        for pid in ('-999', '0', '1', '-1', 'bad', ''):
            self.ppid.write_text(pid)
            lifecycle.cancel(self.model)
            self.assertEqual(lifecycle.getStatus(self.model), 'finished')
        kill.assert_not_called()
        self.assertEqual(self.outputs.read_text(), '{}')

    @patch('os.kill', side_effect=ProcessLookupError)
    def test_stale_run_marker_does_not_erase_results(self, kill):
        self.outputs.write_text('{}')
        self.ppid.write_text(str(exited_pid()))
        (self.model / 'PID.txt').write_text(str(exited_pid()))
        lifecycle.cancel(self.model)
        kill.assert_not_called()
        self.assertEqual(set(self.model.iterdir()), {self.inputs, self.outputs})
        # The worker can also exit between the check and the signal.
        pid = sleeping_process(self)
        self.ppid.write_text(str(pid))
        lifecycle.cancel(self.model)
        kill.assert_called_once_with(pid, 15)
        self.assertEqual(lifecycle.getStatus(self.model), 'finished')

    @patch('os.kill', side_effect=PermissionError)
    def test_refused_cancellation_keeps_the_run_marker(self, kill):
        pid = sleeping_process(self)
        self.ppid.write_text(str(pid))
        lifecycle.cancel(self.model)
        kill.assert_called_once_with(pid, 15)
        self.assertEqual(lifecycle.getStatus(self.model), 'running')

    @patch('os.kill')
    def test_cancel_running_model_ignores_invalid_solver_pid(self, kill):
        pid = sleeping_process(self)
        self.ppid.write_text(str(pid))
        (self.model / 'PID.txt').write_text('-1')
        lifecycle.cancel(self.model)
        kill.assert_called_once_with(pid, 15)
        self.assertEqual(set(self.model.iterdir()), {self.inputs})

    def test_csv_surplus_fields_cannot_shift_measurements_into_the_index(self):
        path = self.model / 'measurements.csv'
        for rows in ('1,5\n2,7', '1,5,9\n2,7,10', '1\n2,7'):
            path.write_text('kW\n' + rows)
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                lifecycle.csvValidateAndLoad(path, nrows=2)
        path.write_text('meter,kW\n"South, East",7\n')
        self.assertEqual(lifecycle.csvValidateAndLoad(path, nrows=1, ncols=None,
                         dtypes=[str, float], return_type='dict'), [{'meter': 'South, East', 'kW': 7.0}])
        with self.assertRaisesRegex(AssertionError, 'dtypes'):
            lifecycle.csvValidateAndLoad(path, nrows=1, ncols=None, dtypes=[str])
