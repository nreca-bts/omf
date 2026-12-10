import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf.models import microgridDesign as microgrid


class MicrogridScenarioTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        microgrid.new(self.path)
        self.options = json.loads((self.path / 'allInputData.json').read_text())

    def scenario(self, **kwargs):
        # Stop at the Julia boundary and inspect the actual solver input.
        with patch.object(microgrid.reopt_jl, 'run_reopt_jl', side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                microgrid.work(self.path, dict(self.options, **kwargs))
        return json.loads((self.path / 'Scenario_test_POST.json').read_text())

    def test_one_based_inclusive_outage_window(self):
        for start, duration, end in [(8760, 1, 8760), (8758, 4, 8760), (0, 24, 0), (500, 24, 523)]:
            with self.subTest(start=start):
                grid = self.scenario(outage_start_hour=start, outageDuration=duration)['ElectricUtility']
                self.assertEqual(grid['outage_start_time_step'], start)
                self.assertEqual(grid['outage_end_time_step'], end)

    def test_missing_solver_output_cannot_reuse_a_previous_scenario(self):
        for filename in ('results.json', 'REoptInputs.json', 'resultsResilience.json'):
            (self.path / filename).write_text('{}')
        with patch.object(microgrid.reopt_jl, 'run_reopt_jl', return_value='solver exited'):
            with self.assertRaisesRegex(RuntimeError, 'solver exited'):
                microgrid.work(self.path, self.options)
        for filename in ('results.json', 'REoptInputs.json', 'resultsResilience.json'):
            self.assertFalse((self.path / filename).exists())
