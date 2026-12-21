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

    def test_incomplete_second_site_stops_before_solving_the_first(self):
        for field, bad_reading in [('loadShape', ''), ('criticalLoadShape', 'inf')]:
            with self.subTest(field=field):
                inputs = dict(self.options, loadShape='2,2\n' * 8760, criticalLoadShape='1,1\n' * 8760)
                inputs[field] = '1,1\n' * 8759 + '1,' + bad_reading + '\n'
                with patch.object(microgrid.reopt_jl, 'run_reopt_jl', side_effect=StopIteration) as solver:
                    with self.assertRaisesRegex(ValueError, 'finite hourly'):
                        microgrid.work(self.path, inputs)
                    solver.assert_not_called()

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

    def test_failed_solve_reports_the_reopt_error(self):
        # REoptSolver writes only the status and the messages of a failed solve, and no outage results.
        failure = {'status': 'error', 'Messages': {'warnings': [], 'has_stacktrace': False, 'errors': [
            ['REoptSolver', ['REopt reached the time limit without a feasible solution for the proposed design.']]]}}
        def solve(*args, **kwargs):
            (self.path / 'results.json').write_text(json.dumps(failure))
            (self.path / 'REoptInputs.json').write_text('{}')
        for start in (500, 0):
            with self.subTest(outage_start_hour=start), patch.object(microgrid.reopt_jl, 'run_reopt_jl', side_effect=solve):
                with self.assertRaisesRegex(RuntimeError, 'time limit without a feasible solution for the proposed design'):
                    microgrid.work(self.path, dict(self.options, outage_start_hour=start))

    def test_solutions_not_proven_optimal_are_recorded_and_flagged(self):
        report, _ = self.report([-100, -845, -839.50], .1, 1, status='suboptimal', relative_gap=.0312,
                                status_bau='timed-out')
        self.assertEqual(report['solverStatus1'], 'suboptimal')
        self.assertEqual(report['solverStatusBAU1'], 'timed-out')
        self.assertIn('The microgrid solve of the single-site scenario stopped at a solver limit with a relative gap of 3.12%.',
                      report['solverWarning'])
        self.assertIn('The business as usual solve of the single-site scenario stopped at the time limit.', report['solverWarning'])
        optimal, _ = self.report([-100, -845, -839.50], .1, 1, status_bau='optimal')
        self.assertEqual(optimal['solverStatusBAU1'], 'optimal')
        self.assertNotIn('solverWarning', optimal)

    def report(self, flows, irr, payback, baseline_credit=100, *, equipment=False, **status):
        """Replay the tariff and pro forma records from a two-year, single-owner study. Keywords in status replace the solver status fields."""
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
            **status,
        }
        financial = dict(elec_cost_escalation_rate_fraction=0, offtaker_tax_rate_fraction=0,
                         macrs_five_year=[], macrs_seven_year=[])

        scenario = dict(self.options, analysisYears=2, outage_start_hour=0)
        settings = {'financial': financial}
        if equipment:
            scenario.update(outage_start_hour=1, wind=True, windExisting=10, batteryKwExisting=5,
                            batteryKwhExisting=4, batteryCapacityCost=100)
            incentives = dict.fromkeys(('macrs_bonus_fraction', 'state_ibi_fraction', 'state_ibi_max',
                'utility_ibi_fraction', 'utility_ibi_max', 'federal_rebate_per_kw', 'state_rebate_per_kw',
                'state_rebate_max', 'utility_rebate_per_kw', 'utility_rebate_max', 'production_incentive_per_kwh',
                'production_incentive_max_benefit', 'production_incentive_years', 'production_incentive_max_kw',
                'om_cost_per_kw'), 0)
            storage = dict(macrs_bonus_fraction=0, total_itc_fraction=0, total_rebate_per_kw=0, total_rebate_per_kwh=0)
            settings.update(pvs=[dict(incentives, degradation_fraction=.02)], wind=incentives,
                            storage={'attr': {'ElectricStorage': storage}})
            production = dict(electric_to_load_series_kw=[1], electric_to_grid_series_kw=[0],
                              electric_to_storage_series_kw=[0], electric_curtailed_series_kw=[0], lcoe_per_kwh=.12)
            results['PV'] = dict(production, size_kw=10, year_one_energy_produced_kwh=10000,
                                 annual_energy_produced_kwh=9900)
            results['Wind'] = dict(production, size_kw=4, annual_energy_produced_kwh=8000)
            results['ElectricStorage'] = dict(size_kw=2, size_kwh=6, soc_series_fraction=[1], storage_to_load_series_kw=[0])
            results['ElectricUtility']['annual_emissions_tonnes_CO2'] = .42
            results['Site'].update(annual_emissions_tonnes_CO2=.42, onsite_and_grid_renewable_energy_fraction_of_total_load=.9951)

        def solve(*args, **kwargs):
            if kwargs['outages']:
                resilience = dict(resilience_by_time_step=[1, 3], resilience_hours_min=1, resilience_hours_max=3,
                                  resilience_hours_avg=2, outage_durations=[1, 2, 3], probs_of_surviving=[1, .5, .5])
                (self.path / 'resultsResilience.json').write_text(json.dumps(resilience))
            (self.path / 'results.json').write_text(json.dumps(results))
            (self.path / 'REoptInputs.json').write_text(json.dumps({'s': settings}))

        with patch.object(microgrid.reopt_jl, 'run_reopt_jl', side_effect=solve):
            report = microgrid.work(self.path, scenario)
        sheet = load_workbook(self.path / 'ProForma.xlsx', data_only=True).active
        rows = {row[0]: row[1:4] for row in sheet.values}
        rows.update({row[3]: row[4] for row in sheet.values if row[3] in ('IRR, %', 'Simple Payback Period, years')})
        return report, rows

    def test_reused_inverter_does_not_cancel_cell_additions_or_earn_a_wind_credit(self):
        report, rows = self.report([-100, -845, -839.50], .1, 1, equipment=True)
        self.assertEqual(rows['Wind Installed Cost ($)'][0], 0)
        self.assertEqual(rows['Battery Installed Cost ($)'][0], 200)
        self.assertEqual(report['windPurchased1'], 0)

    def test_annual_generation_emissions_and_outage_hours_match_the_solver(self):
        report, rows = self.report([-100, -845, -839.50], .1, 1, equipment=True)
        self.assertEqual(report['totalElectricityProduced1'], 9900 + 8000)
        self.assertEqual(rows['Average annual optimal electricity produced (kWh/year)'][0], 17900)
        self.assertEqual(rows['PV Annual electricity (kWh)'], (0, 10000, 9800))
        self.assertEqual(rows['Year one total site carbon dioxide emissions (metric tonnes CO2)'][0], .42)
        self.assertAlmostEqual(report['yearOnePercentRenewable1'], 99.51)
        self.assertEqual(json.loads(report['resilienceData1'])[0]['x'], [1, 2])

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
