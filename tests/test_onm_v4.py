"""PowerModelsONM project setup, Julia data boundary and solver options."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf.solvers import PowerModelsONM as onm


class OnmTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='OMF ONM ')
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_installation_requires_successful_imports_and_current_project(self):
        with patch.dict(os.environ, OMF_ONM_PROJECT=str(self.folder)), \
                patch.object(onm, '_julia', return_value='julia'), patch.object(subprocess, 'run') as run:
            # An old marker or a partial package resolution cannot indicate success.
            (self.folder / 'instantiated.txt').touch()
            (self.folder / 'Manifest.toml').touch()
            run.side_effect = subprocess.CalledProcessError(1, 'julia')
            with self.assertRaises(subprocess.CalledProcessError):
                onm.install_onm()
            self.assertFalse(onm.check_instantiated())
            run.side_effect = None
            onm.install_onm()
            self.assertTrue(onm.check_instantiated())
            command = run.call_args.args[0]
            self.assertTrue(run.call_args.kwargs['check'])
            self.assertIn('--project=' + str(self.folder.resolve()), command)
            self.assertIn('Pkg.instantiate()', command[-1])
            self.assertIn('HiGHS', command[-1])
            project = self.folder / 'Project.toml'
            self.assertIn('PowerModelsONM = "~4.0"', project.read_text())
            self.assertIn('PowerModelsDistribution = "0.16"', project.read_text())
            self.assertNotIn('Gurobi', project.read_text())
            project.write_text('')
            self.assertFalse(onm.check_instantiated())

    def test_missing_runtime_has_actionable_diagnostic(self):
        with patch.object(onm, '_julia', return_value=None):
            with self.assertRaisesRegex(RuntimeError, 'OMF_JULIA_BINDIR'):
                onm.run_julia_script('println(1)')

    def test_julia_receives_only_script_and_json_filenames(self):
        network = self.folder / 'network $ Main.dss'
        priorities = self.folder / 'priorities.json'
        tags = self.folder / 'tags.json'
        output = self.folder / 'settings.json'
        name = 'quoted "load" $(shop)'
        priorities.write_text(json.dumps({name: 3}))
        tags.write_text(json.dumps({'bus': 'a "tag"'}))
        requests = []

        def run(script, request):
            self.assertEqual(Path(script).name, 'runner.jl')
            self.assertNotIn(name, Path(script).read_text())
            data = json.loads(Path(request).read_text())
            requests.append(data)
            Path(data['output']).write_text('{}')

        with patch.object(onm, '_run', side_effect=run):
            onm.build_settings_file(network, output, priorities, tags)
            onm.build_events_file(network, self.folder / 'events.json')
        settings, events = requests
        self.assertEqual(settings['network'], str(network))
        self.assertEqual(settings['custom']['load'][name]['priority'], 3)
        self.assertEqual(settings['custom']['bus']['bus']['microgrid_id'], 'a "tag"')
        self.assertIsNone(settings['line_limit_mult'])
        self.assertEqual((events['state'], events['dispatchable'], events['status']), ('OPEN', False, 1))

    def test_v4_options_and_legacy_aliases(self):
        with patch.object(onm, '_request') as request:
            onm._run_onm_toBeTested(optSwitchAlgorithm='iterative', mip_solver_gap=0.02, verbose=False)
        overrides = request.call_args.kwargs['overrides']
        self.assertFalse(overrides['solvers']['useGurobi'])
        self.assertFalse(overrides['solvers']['useKNITRO'])
        self.assertEqual(overrides['solvers']['HiGHS']['mip_rel_gap'], 0.02)
        problem = overrides['options']['problem']
        self.assertEqual(problem['operations-algorithm'], 'rolling-horizon')
        self.assertEqual(problem['skip'], ['faults', 'stability'])
        self.assertEqual(problem['operations-solver'], 'mip_solver')
        self.assertEqual(problem['dispatch-solver'], 'mip_solver')
        self.assertEqual(overrides['options']['outputs']['log-level'], 'warn')
        self.assertIs(onm._build_settings_file_toBeTested, onm.build_settings_file)
        self.assertIs(onm._run_julia_script_toBeTested, onm.run_julia_script)

    def test_invalid_options_and_missing_output_fail_immediately(self):
        with patch.object(onm, '_run') as run:
            with self.assertRaisesRegex(ValueError, 'MIP gap'):
                onm.run_onm(mip_solver_gap=float('nan'))
            with self.assertRaisesRegex(ValueError, 'HiGHS'):
                onm.run_onm(gurobi='true')
            run.assert_not_called()
            with self.assertRaisesRegex(RuntimeError, 'did not write'):
                onm.run_onm(outputPath=self.folder / 'missing.json')
