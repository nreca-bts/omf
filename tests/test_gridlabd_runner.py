"""Run the GridLAB-D file wrapper in isolated model folders."""
import contextlib
import importlib.metadata
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import omf
from omf.solvers import gridlabd
from omf.solvers.gridlabd import feeder, packageRunner

RUNNER = str(Path(gridlabd.__file__).with_name('packageRunner.py'))
IEEE13 = Path(omf.omfDir, 'static', 'examples', 'feeders', 'ieee-13-loaded.glm')


def _choose(environ='', on_path=None, package=None):
    """The command gridlabd chooses for one setting, PATH and package version."""
    with patch.dict(os.environ, {'OMF_GRIDLABD': environ}), \
            patch.object(gridlabd.shutil, 'which', return_value=on_path), \
            patch.object(gridlabd, '_packageVersion', return_value=package):
        return gridlabd.gridlabdCommand()


def _snapshot_tree():
    """IEEE 13 for two seconds, with a voltage dump and the regulator taps."""
    tree = feeder.parse(str(IEEE13))
    for key, obj in list(tree.items()):
        if obj.get('object') in ('recorder', 'voltdump', 'currdump'):
            del tree[key]
        elif 'clock' in obj:
            obj.update(starttime="'2000-01-01 00:00:00'", stoptime="'2000-01-01 00:00:02'")
    feeder.insert(tree, {'object': 'voltdump', 'filename': 'volts.csv'})
    feeder.insert(tree, {'object': 'recorder', 'parent': 'Reg1', 'property': 'tap_A,tap_B,tap_C',
                         'interval': '1', 'file': 'taps.csv'})
    return tree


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


class GridlabCommandTests(unittest.TestCase):
    """Which GridLAB-D runs, and how the gridlabd Python package runs a model."""

    def test_precedence_keeps_an_existing_command(self):
        package = [sys.executable, RUNNER]
        self.assertEqual(_choose(on_path='/usr/bin/gridlabd', package='6.0.0')[0], ['gridlabd'])
        self.assertEqual(_choose(package='6.0.0'), (package, 'GridLAB-D 6.0.0 (gridlabd Python package)'))
        self.assertEqual(_choose(environ='pip', on_path='/usr/bin/gridlabd', package='6.0.0')[0], package)
        self.assertEqual(_choose(environ='/opt/gld/bin/gridlabd', package='6.0.0')[0], ['/opt/gld/bin/gridlabd'])
        self.assertEqual(_choose()[0], ['gridlabd'])
        with self.assertRaisesRegex(RuntimeError, 'pip install'):
            _choose(environ='pip', on_path='/usr/bin/gridlabd')

    def test_package_version_needs_the_6_library(self):
        for installed, expected in (('6.0.0', '6.0.0'), ('6.1.2', '6.1.2'), ('1.0.18a1', None)):
            with patch.object(gridlabd.importlib.metadata, 'version', return_value=installed):
                self.assertEqual(gridlabd._packageVersion(), expected)
        missing = importlib.metadata.PackageNotFoundError('gridlabd')
        with patch.object(gridlabd.importlib.metadata, 'version', side_effect=missing):
            self.assertIsNone(gridlabd._packageVersion())

    def test_run_starts_the_chosen_command(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict(os.environ, {'OMF_GRIDLABD': 'pip'}), \
                patch.object(gridlabd, '_packageVersion', return_value='6.0.0'), \
                patch.object(gridlabd.subprocess, 'Popen') as launch:
            launch.return_value.wait.return_value = 0
            gridlabd.runInFilesystem({}, workDir=folder, glmName='main.glm', mac_check=True)
            self.assertEqual(launch.call_args.args[0], [sys.executable, RUNNER, '-w', 'main.glm'])
            gridlabd.runInFilesystem({}, workDir=folder, glmName='main.glm', gldBinary='/opt/gridlabd', mac_check=True)
            self.assertEqual(launch.call_args.args[0], ['/opt/gridlabd', '-w', 'main.glm'])
        with patch.dict(os.environ, {'OMF_GRIDLABD': 'pip'}), \
                patch.object(gridlabd, '_packageVersion', return_value=None), \
                patch.object(gridlabd.subprocess, 'Popen') as launch:
            result = gridlabd.runInFilesystem({}, mac_check=True)
            launch.assert_not_called()
            self.assertIn('gridlabd Python package', result['stderr'])

    def test_package_or_choice_skips_the_bundled_installer(self):
        for environ, package, installs in (('', '6.0.0', False), ('/opt/gridlabd', None, False), ('', None, True)):
            with self.subTest(environ=environ, package=package), \
                    patch.dict(os.environ, {'OMF_GRIDLABD': environ, 'OMF_GRIDLABD_AUTO_INSTALL': '1'}), \
                    patch.object(gridlabd, '_gridlabd_install_checked', False), \
                    patch.object(gridlabd.shutil, 'which', return_value=None), \
                    patch.object(gridlabd, '_packageVersion', return_value=package), \
                    patch.object(gridlabd.os.path, 'exists', return_value=False), \
                    patch.object(gridlabd, '_run_gridlabd_installer') as installer, \
                    contextlib.redirect_stdout(io.StringIO()) as log:
                gridlabd._install_gridlabd_if_missing()
                installer.assert_not_called()  # The installers are not in the source tree.
                self.assertEqual('attempting bundled GridLAB-D install' in log.getvalue(), installs)

    def test_runner_arguments(self):
        with patch.object(importlib.metadata, 'version', return_value='6.0.0'), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(packageRunner.main(['--version']), 0)
        self.assertEqual(out.getvalue(), 'GridLAB-D 6.0.0 (gridlabd Python package)\n')
        for arguments in ([], ['-w'], ['a.glm', 'b.glm']):
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(packageRunner.main(arguments), 1)
            self.assertIn('one .glm model', err.getvalue())


@unittest.skipUnless(gridlabd._packageVersion(), 'Requires the gridlabd Python package (GridLAB-D 6)')
class GridlabPackageRunTests(unittest.TestCase):
    """Real runs with the gridlabd Python package."""

    def setUp(self):
        environ = patch.dict(os.environ, {'OMF_GRIDLABD': 'pip'})
        environ.start()
        self.addCleanup(environ.stop)

    def test_snapshot_writes_outputs_and_no_checkpoint(self):
        with tempfile.TemporaryDirectory() as folder:
            # A gridlabd.py in the model's folder must not answer the runner's import.
            Path(folder, 'gridlabd.py').write_text('open("shadowed", "w").close()\n')
            out = gridlabd.runInFilesystem(_snapshot_tree(), workDir=folder, glmName='main.glm')
            self.assertNotIn('ERROR', out['stderr'])
            self.assertEqual(out['taps.csv']['tap_A'][0], 6)
            self.assertTrue(Path(folder, 'volts.csv').is_file())
            self.assertFalse(Path(folder, 'shadowed').exists())
            self.assertFalse(Path(folder, '_checkpoint.json').exists())
            self.assertFalse(Path(folder, 'main_checkpoint.json').exists())

    def test_runner_folder_cannot_shadow_the_package(self):
        """Python puts a script's own folder first on sys.path, so a gridlabd.py beside the runner would answer its
        import unless the runner takes that folder off. (A model folder is not on the path of a script run by name.)"""
        with tempfile.TemporaryDirectory() as folder:
            runner = Path(folder, 'packageRunner.py')
            shutil.copy(RUNNER, runner)
            Path(folder, 'gridlabd.py').write_text('raise SystemExit("shadowed")\n')
            Path(folder, 'main.glm').write_text(feeder.sortedWrite(_snapshot_tree()))
            run = subprocess.run([sys.executable, str(runner), 'main.glm', '-w'], cwd=folder, capture_output=True,
                                 text=True, timeout=300)
            self.assertEqual(run.returncode, 0, run.stderr[-2000:])
            self.assertNotIn('shadowed', run.stderr)
            self.assertTrue(Path(folder, 'volts.csv').is_file())

    def test_failed_solve_is_an_error(self):
        tree = _snapshot_tree()
        for obj in tree.values():
            if obj.get('name') == 'Load634':
                obj['constant_power_A'] = '1e9'  # Far past the feeder's capacity.
            elif obj.get('argument', '').startswith('iteration_limit='):
                obj['argument'] = 'iteration_limit=10'
        with tempfile.TemporaryDirectory() as folder:
            out = gridlabd.runInFilesystem(tree, workDir=folder)
        self.assertIn('ERROR: GridLAB-D exited with status 2', out['stderr'])
        self.assertNotIn('taps.csv', out)

    def test_bad_model_is_an_error(self):
        tree = {'1': {'module': 'powerflow'}, '2': {'object': 'node', 'name': 'n1', 'not_a_property': '1'}}
        with tempfile.TemporaryDirectory() as folder:
            out = gridlabd.runInFilesystem(tree, workDir=folder)
        self.assertIn('not_a_property', out['stderr'])
        self.assertRegex(out['stderr'], 'exited with status [1-9]')

    @unittest.skipUnless(shutil.which('gridlabd'), 'Requires a gridlabd command to compare with')
    def test_ieee13_matches_the_gridlabd_command(self):
        """The package and the command agree within 0.5% (see the 4.0-6.0 comparison in the commit)."""
        results = {}
        for choice in ('pip', shutil.which('gridlabd')):
            with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'OMF_GRIDLABD': choice}):
                out = gridlabd.runInFilesystem(_snapshot_tree(), workDir=folder)
                self.assertNotIn('ERROR', out['stderr'])
                with open(Path(folder, 'volts.csv')) as dump:
                    rows = [line.split(',') for line in dump.read().splitlines()[2:]]
                results[choice] = {(row[0], phase): abs(complex(float(row[1 + 2 * phase]), float(row[2 + 2 * phase])))
                                   for row in rows for phase in range(3)}, [out['taps.csv']['tap_' + p][0] for p in 'ABC']
        (package, packageTaps), (command, commandTaps) = results.values()
        self.assertEqual(packageTaps, commandTaps)
        self.assertEqual(set(package), set(command))
        for point, volts in command.items():
            self.assertAlmostEqual(package[point], volts, delta=0.005 * volts, msg=point)
