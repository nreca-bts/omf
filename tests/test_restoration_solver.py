import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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
