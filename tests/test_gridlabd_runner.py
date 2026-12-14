"""Run the GridLAB-D file wrapper in isolated model folders."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from omf.solvers import gridlabd
from omf.solvers.gridlabd import feeder


class GridlabRunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run_dir = self.root / "study"
        self.run_dir.mkdir()

    def test_attachment_writes_stay_in_output_folder(self):
        outside = self.root / 'original.txt'
        outside.write_text('original')
        omd = self.root / 'source.omd'
        for path in ('../original.txt', str(outside)):
            attachments = {'ok.txt': 'data', path: 'replacement'}
            omd.write_text(json.dumps({'tree': {}, 'attachments': attachments}))
            with self.assertRaisesRegex(ValueError, 'attachment path'):
                feeder.omdToGlm(omd, self.run_dir)
            with patch.object(gridlabd.subprocess, 'Popen') as launch:
                result = gridlabd.runInFilesystem({}, attachments, workDir=self.run_dir)
                launch.assert_not_called()
            self.assertIn('attachment path', result['stderr'])
            self.assertFalse((self.run_dir / 'ok.txt').exists())
            self.assertEqual(outside.read_text(), 'original')
        attachments = {'players/load.player': 'data', 'geojsonFiles': {'overlay': {'features': []}}}
        omd.write_text(json.dumps({'tree': {}, 'attachments': attachments}))
        feeder.omdToGlm(omd, self.run_dir)
        self.assertEqual((self.run_dir / 'players/load.player').read_text(), 'data')
        self.assertFalse((self.run_dir / 'geojsonFiles').exists())

    def test_nonzero_exit_excludes_old_results_and_keeps_diagnostics(self):
        (self.run_dir / 'stale.csv').write_text('\n' * 8 + 'timestamp,kW\nnow,100\n')

        def fail():
            (self.run_dir / 'stderr.txt').write_text('powerflow stopped')
            return 7

        with patch.object(gridlabd.subprocess, 'Popen') as launch:
            launch.return_value.wait.side_effect = fail
            result = gridlabd.runInFilesystem({}, workDir=str(self.run_dir), mac_check=True)
        self.assertNotIn('stale.csv', result)
        self.assertIn('powerflow stopped', result['stderr'])
        self.assertIn('ERROR: GridLAB-D exited with status 7', result['stderr'])
        self.assertEqual(result['stderr'], (self.run_dir / 'stderr.txt').read_text().strip())
        self.assertFalse((self.run_dir / 'PID.txt').exists())

    def test_solver_only_clears_its_own_pid_on_exit(self):
        marker = self.run_dir / 'PID.txt'
        with patch.object(gridlabd.subprocess, 'Popen') as launch:
            launch.return_value.pid = 1234
            def replace_marker():
                marker.write_text('5678')
                return 0
            launch.return_value.wait.side_effect = replace_marker
            gridlabd.runInFilesystem({}, workDir=self.run_dir, mac_check=True)
            self.assertEqual(marker.read_text(), '5678')
            gridlabd.runInFilesystem({}, workDir=self.run_dir, mac_check=True)
            launch.assert_called_once()
            self.assertEqual(marker.read_text(), '5678')

    def test_temporary_runs_are_cleaned_on_success_and_failure(self):
        with patch.object(gridlabd.tempfile, 'tempdir', str(self.root)), \
                patch.object(gridlabd.subprocess, 'Popen') as launch:
            launch.return_value.wait.return_value = 0
            gridlabd.runInFilesystem({}, mac_check=True)
            self.assertFalse(Path(launch.call_args.kwargs['cwd']).exists())
            gridlabd.runInFilesystem({}, keepFiles=True, mac_check=True)
            self.assertTrue(Path(launch.call_args.kwargs['cwd'], 'stdout.txt').exists())
            launch.side_effect = FileNotFoundError('missing binary')
            result = gridlabd.runInFilesystem({}, mac_check=True)
            self.assertIn('missing binary', result['stderr'])
            self.assertFalse(Path(launch.call_args.kwargs['cwd']).exists())
            gridlabd.runInFilesystem({}, workDir=self.run_dir, mac_check=True)
            self.assertTrue((self.run_dir / 'stderr.txt').exists())
            self.assertFalse((self.run_dir / 'PID.txt').exists())

    def test_collect_recorders_in_pathlib_model_folder(self):
        marker = self.run_dir / 'PID.txt'
        observed = []
        def finish():
            observed.append(marker.read_text())
            (self.run_dir / 'meter.csv').write_text('\n' * 8 + '# timestamp,W\nnoon,125.5\n')
            return 0

        with patch.object(gridlabd.subprocess, 'Popen') as launch:
            launch.return_value.pid = 1234
            launch.return_value.wait.side_effect = finish
            result = gridlabd.runInFilesystem({}, workDir=self.run_dir, mac_check=True)
        self.assertEqual(observed, ['1234'])
        self.assertFalse(marker.exists())
        self.assertEqual(result['stderr'], '')
        self.assertEqual(result['meter.csv']['W'], [125.5])
