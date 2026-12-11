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

    def test_existing_pv_uses_gross_site_load_and_respects_no_export(self):
        for build_pv in (False, True):
            scenario = self.scenario(solarExisting=20, solar=build_pv, solarCanExport='false')
            self.assertFalse(scenario['ElectricLoad']['loads_kw_is_net'])
            self.assertEqual(scenario['PV']['existing_kw'], 20)
            for tech in ('PV', 'Wind'):
                for route in ('can_net_meter', 'can_wholesale', 'can_export_beyond_nem_limit'):
                    self.assertFalse(scenario[tech][route])

    def test_missing_solver_output_cannot_reuse_a_previous_scenario(self):
        for filename in ('results.json', 'REoptInputs.json', 'resultsResilience.json'):
            (self.path / filename).write_text('{}')
        with patch.object(microgrid.reopt_jl, 'run_reopt_jl', return_value='solver exited'):
            with self.assertRaisesRegex(RuntimeError, 'solver exited'):
                microgrid.work(self.path, self.options)
        for filename in ('results.json', 'REoptInputs.json', 'resultsResilience.json'):
            self.assertFalse((self.path / filename).exists())
