import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf.models import wteFeasibility as wte


class WasteToEnergyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        wte.new(self.path)
        self.options = json.loads((self.path / 'allInputData.json').read_text())

    def test_missing_hour_in_gas_curve_stops_before_solver(self):
        (self.path / self.options['gasProductionCurveDataFileName']).write_text('1\n' * 8759)
        with patch.object(wte.reopt_jl, 'run_reopt_jl') as solve:
            with self.assertRaisesRegex(ValueError, 'Gas Production Curve.*8759'):
                wte.work(self.path, self.options)
            solve.assert_not_called()

    def test_failed_rerun_cannot_use_old_dispatch(self):
        (self.path / 'results.json').write_text('{}')
        with patch.object(wte.reopt_jl, 'run_reopt_jl', return_value='failed'):
            with self.assertRaisesRegex(RuntimeError, 'REopt.*failed'):
                wte.work(self.path, self.options)
