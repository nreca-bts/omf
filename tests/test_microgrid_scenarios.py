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

    def report(self, flows, irr, payback, baseline_credit=100):
        """Replay the tariff and pro forma records from a two-year, single-owner study."""
        from openpyxl import load_workbook

        base_bill = 1000 - baseline_credit
        results = {
            'status': 'optimal',
            'ElectricTariff': {
                'year_one_bill_before_tax_bau': 1000, 'year_one_export_benefit_before_tax_bau': baseline_credit,
                'year_one_bill_before_tax': 900, 'year_one_export_benefit_before_tax': 55,
                **{'lifecycle_' + item + '_cost_after_tax' + suffix: 0
                   for item in ('fixed', 'demand', 'energy') for suffix in ('', '_bau')},
            },
            'Financial': {
                'lcc': 1800, 'lcc_bau': 1800, 'npv': 0, 'year_one_om_costs_before_tax': 0,
                'initial_capital_costs': 100, 'initial_capital_costs_after_incentives': 100,
                'internal_rate_of_return': irr, 'simple_payback_years': payback,
                'offtaker_annual_free_cashflows': flows,
                'offtaker_annual_free_cashflows_bau': [0, -base_bill, -base_bill],
            },
            'ElectricUtility': {'electric_to_load_series_kw': [1], 'electric_to_storage_series_kw': [0],
                                'annual_emissions_tonnes_CO2': 1, 'annual_emissions_tonnes_CO2_bau': 1},
            'ElectricLoad': {'load_series_kw': [1]},
            'Site': {'annual_emissions_tonnes_CO2': 1, 'annual_emissions_tonnes_CO2_bau': 1,
                     'annual_emissions_from_fuelburn_tonnes_CO2': 0, 'annual_emissions_from_fuelburn_tonnes_CO2_bau': 0,
                     'annual_onsite_renewable_electricity_kwh': 0, 'onsite_and_grid_renewable_energy_fraction_of_total_load': 0},
        }
        financial = dict(elec_cost_escalation_rate_fraction=0, offtaker_tax_rate_fraction=0,
                         macrs_five_year=[], macrs_seven_year=[])

        def solve(*args, **kwargs):
            (self.path / 'results.json').write_text(json.dumps(results))
            (self.path / 'REoptInputs.json').write_text(json.dumps({'s': {'financial': financial}}))

        with patch.object(microgrid.reopt_jl, 'run_reopt_jl', side_effect=solve):
            report = microgrid.work(self.path, dict(self.options, analysisYears=2, outage_start_hour=0))
        sheet = load_workbook(self.path / 'ProForma.xlsx', data_only=True).active
        rows = {row[0]: row[1:4] for row in sheet.values}
        rows.update({row[3]: row[4] for row in sheet.values if row[3] in ('IRR, %', 'Simple Payback Period, years')})
        return report, rows

    def test_credit_adjusted_bills_and_incremental_cashflows_match_workbook(self):
        report, rows = self.report([-100, -845, -839.50], .10, 1)
        self.assertAlmostEqual(report['reductionElectricBillFraction1'], 100 * 55 / 900)
        self.assertAlmostEqual(rows['Year 1 utility bill reduction (%)'][0], 100 * 55 / 900)
        self.assertEqual(rows['IRR, %'], 10)
        self.assertEqual(rows['Project Free Cash Flow'], (-100, 55, 60.5))
        self.assertEqual(rows['Cumulative Project Free Cash Flow'], (-100, -45, 15.5))
        self.assertEqual(rows['Simple Payback Period, years'], 1.74)
        self.assertEqual(report['numScenarios'], 1)

    def test_unrecovered_investment_and_fully_credited_baseline(self):
        report, rows = self.report([-100, -845, -845], 0, 0, baseline_credit=1000)
        self.assertIsNone(report['reductionElectricBillFraction1'])
        self.assertEqual(rows['Year 1 utility bill reduction (%)'][0], 'N/A')
        self.assertEqual(rows['IRR, %'], 'N/A')
        self.assertEqual(rows['Simple Payback Period, years'], 'No payback')

    def test_exact_break_even_in_last_year_is_neither_missing_nor_immediate(self):
        report, rows = self.report([-100, -845, -855], 0, 1)
        self.assertEqual(report['paybackYears1'], 2)
        self.assertEqual(rows['IRR, %'], 0)
