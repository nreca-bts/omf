import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf.models import restoration
from omf.solvers import PowerModelsONM as onm


class RestorationSolverTests(unittest.TestCase):
    @unittest.skipIf(os.name == 'nt', 'uses a POSIX test executable')
    def test_failed_julia_process_aborts_both_wrappers(self):
        with tempfile.TemporaryDirectory() as tmp:
            julia = Path(tmp, 'julia')
            julia.write_text('#!/bin/sh\nexit 9\n')
            julia.chmod(0o755)
            with patch.dict(os.environ, PATH=tmp + os.pathsep + os.environ['PATH']):
                for run in (onm.run_julia_script, onm._run_julia_script_toBeTested):
                    with self.subTest(run=run), self.assertRaises(subprocess.CalledProcessError) as error:
                        run('println(1)')
                    self.assertEqual(error.exception.returncode, 9)
                    self.assertFalse(Path(error.exception.cmd[1]).exists())

    def test_missing_requested_replay_files_do_not_start_a_live_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'feeder.omd').write_text(json.dumps({'tree': {}}))
            Path(tmp, 'events.json').write_text('[]')
            for options, missing in [({'genSettings': 'False'}, 'settings'),
                                     ({'useCache': 'True'}, 'output')]:
                with self.subTest(options=options), patch.object(restoration, 'simplifyFeeder'), \
                        patch.object(restoration, 'runMicrogridControlSim') as run:
                    with self.assertRaisesRegex(ValueError, missing):
                        restoration.work(tmp, dict(eventDataFileName='events.json', useLci='No',
                                                   solFidelity='0.05', lciImpact='0', **options))
                    run.assert_not_called()

    def test_replay_needs_no_event_filename(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp, 'input.json')
            source.write_text('{}')
            restoration.runMicrogridControlSim(tmp, '0.05', None, None, None, source, source)
            self.assertEqual(Path(tmp, 'output.json').read_text(), '{}')
