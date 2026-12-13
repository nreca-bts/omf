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

    def test_gaps_and_nonfinite_inputs_never_reach_dispatch(self):
        for field, count in [('demandCurveDataFileName', 8760), ('gasProductionCurveDataFileName', 8760),
                             ('wholesaleRateCurveDataFileName', 8760), ('monthlyDemandChargesDataFileName', 12)]:
            path = self.path / self.options[field]
            original = path.read_text()
            for bad in ['1\n\n' + '1\n' * (count - 1), 'nan\n' + '1\n' * (count - 1)]:
                with self.subTest(field=field, row=bad[:4]), patch.object(wte.reopt_jl, 'run_reopt_jl') as solve:
                    path.write_text(bad)
                    with self.assertRaises(ValueError):
                        wte.work(self.path, self.options)
                    solve.assert_not_called()
            path.write_text(original)

    def simulate(self, generation, grid, **fields):
        result = {'Messages': {'errors': []}, 'Generator': {'electric_to_load_series_kw': generation},
                  'ElectricUtility': {'electric_to_load_series_kw': grid}, **fields}

        def write_dispatch(*args, **kwargs):
            (self.path / 'results.json').write_text(json.dumps(result))

        with patch.object(wte.reopt_jl, 'run_reopt_jl', side_effect=write_dispatch), \
                patch.object(wte.go.Figure, 'write_html'):
            return wte.work(self.path, self.options)

    def test_invalid_solver_result_cannot_report_a_year_of_savings(self):
        (self.path / self.options['demandCurveDataFileName']).write_text('50\n' * 8760)
        for gen, grid, fields in [
                ([5], [45] * 8760, {}),
                ([5] * 8760, [45] * 8760, {'status': 'timed-out'}),
                ([5] * 8760, [45] * 8760, {'Messages': {'errors': ['infeasible']}}),
                ([21] * 8760, [29] * 8760, {}),
                ([5] * 8760, [50] * 8760, {}),
                ([5] * 8760, [float('nan')] * 8760, {})]:
            with self.subTest(first=gen[0], length=len(gen), grid=grid[0], fields=fields):
                with self.assertRaisesRegex(RuntimeError, 'REopt'):
                    self.simulate(gen, grid, **fields)

    def test_roundoff_at_full_service_does_not_create_exports(self):
        (self.path / self.options['demandCurveDataFileName']).write_text('1.9998\n' * 8760)
        self.options['compensation_rateEnergy'] = '1'
        report = self.simulate([2] * 8760, [0] * 8760, status='optimal')
        self.assertEqual(max(map(abs, report['adjustedDemand'])), 0)
        self.assertEqual(report['monthlyAdjustedPeakDemandCost'], [0] * 12)
        self.assertAlmostEqual(sum(report['totalCost_paidToConsumer']), 1.9998 * 8760)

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
