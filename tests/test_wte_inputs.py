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

    def scenario(self, **options):
        with patch.object(wte.reopt_jl, 'run_reopt_jl', side_effect=StopIteration):
            with self.assertRaises(StopIteration):
                wte.work(self.path, dict(self.options, **options))
        return json.loads((self.path / 'reopt_input_scenario.json').read_text())

    def test_dispatch_conserves_fuel_energy_and_annual_gas_cost(self):
        # Two separated production intervals supply 1,000 cubic feet total.
        gas = self.path / self.options['gasProductionCurveDataFileName']
        gas.write_text('400\n' + '0\n' * 8758 + '600\n')
        for heating_value in (600, 150):
            with self.subTest(btu_per_ft3=heating_value):
                gen = self.scenario(gasHeatingValue=heating_value, gasProductionCost=.02)['Generator']
                gallons = gen['fuel_avail_gal']
                self.assertAlmostEqual(gallons * gen['fuel_cost_per_gallon'], 20)
                self.assertAlmostEqual(gallons * gen['fuel_higher_heating_value_kwh_per_gal'],
                                       1000 * heating_value / 3412)

    def test_zero_gas_year_cannot_supply_any_load(self):
        (self.path / self.options['gasProductionCurveDataFileName']).write_text('0\n' * 8760)
        self.assertNotIn('Generator', self.scenario())

    def test_reject_unusable_heating_value_before_dispatch(self):
        for value in (0, -1, 'NaN', 'inf'):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'heating value'):
                self.scenario(gasHeatingValue=value)
