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
    def test_default_feeder_simplifies_and_solves_without_opendsscmd(self):
        with tempfile.TemporaryDirectory(prefix='omf restore ') as tmp:
            folder = Path(tmp, 'model')
            self.assertTrue(restoration.new(folder))
            inputs = json.loads((folder / 'allInputData.json').read_text())
            # Stop immediately before calling the external optimization solver.
            with patch.object(restoration, 'runMicrogridControlSim', side_effect=StopIteration):
                with self.assertRaises(StopIteration):
                    restoration.work(str(folder), inputs)
            circuit = folder / 'circuit_simplified.dss'
            context = restoration.dss.NewContext()
            context.Text.Command(f'redirect "{circuit}"')
            context.Solution.Solve()
            self.assertTrue(context.Solution.Converged())
            self.assertEqual(context.Loads.Count(), 192)
            self.assertEqual(context.Storages.Count(), 3)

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

    def test_simplification_removes_commands_and_defaults_without_deleting_customer_loads(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp, 'feeder.dss')
            destination = Path(tmp, 'simplified.dss')
            circuit = ('new object=circuit.shop\n'
                       'new object=loadshape.default.day npts=3 interval=1 mult=[0.5,0.75,1]\n'
                       'new object=load.showroom kw=10\n'
                       'new object=load.shop kw=40 daily=default.day\n'
                       'new object=load.office kw=5\n')
            source.write_text(circuit + 'new object=fuse.f monitoredobj=line.x\nshow voltage\n')

            def saved_circuit(raw, clean):
                self.assertEqual(Path(raw).read_text(), circuit)
                Path(clean).write_text('set defaultbasefreq=50\n'
                                       'new object=loadshape.default npts=24 interval=1\n'
                                       'new object=spectrum.defaultload numharm=7\n'
                                       + circuit + 'set voltagebases=(12.47)\ncalcv\nsolve\nshow quantity=voltage\n')

            with patch.object(restoration, 'dss_to_clean_via_save', side_effect=saved_circuit):
                restoration.simplifyFeeder(source, destination)
            self.assertEqual(destination.read_text(), 'set defaultbasefreq=50\n' + circuit)
