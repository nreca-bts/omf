"""Real runs with the gridlabd Python package (GridLAB-D 6). CI does not install the package, so these tests are not in
the default suite. Run them explicitly after python -m pip install gridlabd==6.0.0:
python -m unittest discover -s tests -p live_gridlabd_package.py
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from omf.solvers import gridlabd
from omf.solvers.gridlabd import feeder
from test_gridlabd_feeder import assertCommandsDoNotRun
from test_gridlabd_runner import RUNNER, _snapshot_tree


class GridlabPackageRunTests(unittest.TestCase):
    """Real runs with the gridlabd Python package."""

    def setUp(self):
        if not gridlabd._packageVersion():
            self.fail('Install the gridlabd Python package first: python -m pip install gridlabd==6.0.0')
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

    def test_commands_in_a_stored_feeder_do_not_run(self):
        """GridLAB-D 6 also runs #system and #start, so the GLM writer's refusals hold for this runner too."""
        assertCommandsDoNotRun(self)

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


if __name__ == '__main__':
    unittest.main()
