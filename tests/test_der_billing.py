import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from omf.models import derUtilityCost as der, wteFeasibility as wte


class BillingTests(unittest.TestCase):
    def bill(self, model, load, generation, tariff, *, charge=None, **options):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            model.new(path)
            inputs = json.loads((path / 'allInputData.json').read_text())
            inputs.update(useWholesaleJSONBool=bool(tariff), enableBESS='Yes' if charge is not None else 'No',
                          fossilGenerator='Yes', load_type_ac='0', load_type_hp='0', load_type_wh='0')
            inputs.update(options)
            np.savetxt(path / inputs['demandCurveDataFileName'], load)
            (path / inputs['wholesaleRateStructureDataFileName']).write_text(json.dumps(tariff))
            result = {'Messages': {'errors': []},
                      'Generator': {'electric_to_load_series_kw': generation.tolist()},
                      'ElectricUtility': {'electric_to_load_series_kw': (load - generation).tolist()}}
            if charge is not None:
                result['ElectricStorage'] = {'storage_to_load_series_kw': [0] * 8760, 'soc_series_fraction': [0] * 8760}
                result['ElectricUtility']['electric_to_storage_series_kw'] = charge.tolist()

            def solve(*args, **kwargs):
                (path / 'results.json').write_text(json.dumps(result))

            with patch.object(model.reopt_jl, 'run_reopt_jl', side_effect=solve), \
                    patch.object(model.go.Figure, 'write_html'):
                return model.work(path, inputs)

    def test_rounded_generator_output_cannot_create_a_bill_credit_for_export(self):
        # REopt rounds series separately to 3 decimals. Covering a 1.0006 kW
        # load with a generator can result in a reported 1.001 kW to load.
        load = np.full(8760, 1.0006)
        bill = self.bill(der, load, np.full(8760, 1.001), None)
        self.assertEqual(bill['monthlyAdjustedPeakDemand'], [0] * 12)
        self.assertEqual(bill['monthlyAdjustedEnergyConsumptionCost'], [0] * 12)
        for plot in ('derOverviewData', 'ThermalDEROverviewData'):
            trace = next(t for t in json.loads(bill[plot]) if t['name'] == 'Grid Serving Load')
            self.assertEqual(trace['y'], [0.] * 8760)
        self.assertAlmostEqual(sum(bill['monthlyEnergyConsumptionCost']),
                               bill['savings_consumption_GEN_allyears'][0])

    def test_excess_discharge_and_negative_grid_charge_rejected(self):
        load = np.full(8760, 1.)
        for output, charge in [(2., 0.), (0., -1.)]:
            with self.subTest(output=output), self.assertRaisesRegex(RuntimeError, 'REopt'):
                self.bill(der, load, np.full(8760, output), None, charge=np.full(8760, charge))

    def test_hour_crossing_a_tier_boundary_is_split_and_february_resets(self):
        load = np.zeros(8760)
        load[[0, 1, 744]] = [9, 6, 9]
        schedule = [[0] * 24] * 12
        tariff = dict(energyweekdayschedule=schedule, energyweekendschedule=schedule,
                      energyratestructure=[[{'max': 10, 'rate': .10}, {'rate': .30}]])
        for model in (der, wte):
            with self.subTest(model=model.modelName):
                bill = self.bill(model, load, np.zeros(8760), tariff)
                self.assertAlmostEqual(bill['monthlyEnergyConsumptionCost'][0], 10 * .10 + 5 * .30)
                self.assertAlmostEqual(bill['monthlyEnergyConsumptionCost'][1], 9 * .10)

    def test_earlier_discharge_defers_a_later_tier_change(self):
        load, generator = np.zeros(8760), np.zeros(8760)
        load[:2], generator[0] = [9, 6], 3
        schedule = [[0] * 24] * 12
        tariff = dict(energyweekdayschedule=schedule, energyweekendschedule=schedule,
                      energyratestructure=[[{'max': 10, 'rate': .10}, {'rate': .30}]])
        for model in (der, wte):
            with self.subTest(model=model.modelName):
                bill = self.bill(model, load, generator, tariff)
                self.assertAlmostEqual(bill['monthlyAdjustedEnergyConsumptionCost'][0], 10 * .10 + 2 * .30)
                self.assertAlmostEqual(bill['monthlyEnergyConsumptionSavings'][0], .90)
                self.assertAlmostEqual(bill['savings_consumption_GEN_allyears'][0], .90)

    def test_tier_and_time_of_use_changes_reconcile_by_device(self):
        load, generator, charge = np.zeros(8760), np.zeros(8760), np.zeros(8760)
        load[:2], generator[0], charge[1] = [9, 6], 3, 1
        schedule = [[0] + [1] * 23] * 12
        tariff = dict(energyweekdayschedule=schedule, energyweekendschedule=schedule,
                      energyratestructure=[[{'max': 10, 'rate': .10}, {'rate': .30}],
                                           [{'max': 10, 'rate': .20}, {'rate': .40}]])
        bill = self.bill(der, load, generator, tariff, charge=charge)
        # Generation saves 3 kWh at 10 cents and moves 3 later kWh out of the 40-cent tier.
        self.assertAlmostEqual(bill['savings_consumption_GEN_allyears'][0], .90)
        self.assertAlmostEqual(bill['savings_consumption_BESS_allyears'][0], -.40)
        self.assertAlmostEqual(bill['monthlyEnergyConsumptionSavings'][0], .50)

    def test_battery_charging_sets_the_new_peak(self):
        load, charge = np.zeros(8760), np.zeros(8760)
        load[:2], charge[1] = [10, 9], 3
        schedule = [[0] * 24] * 12
        tariff = dict(energyweekdayschedule=schedule, energyweekendschedule=schedule,
                      energyratestructure=[[{'rate': .1}]], flatdemandmonths=[0] * 12,
                      flatdemandstructure=[[{'rate': 6}]])
        for rates, expected in [(None, -100), (tariff, -12)]:
            with self.subTest(json=bool(rates)):
                bill = self.bill(der, load, np.zeros(8760), rates, charge=charge)
                self.assertAlmostEqual(bill['monthlyPeakDemandSavings'][0], expected)
                self.assertAlmostEqual(bill['savings_peakDemand_BESS_allyears'][0], expected)

    def test_tiered_demand_savings_include_free_first_block(self):
        load, output = np.zeros(8760), np.zeros(8760)
        load[0], output[0] = 15, 7
        schedule = [[0] * 24] * 12
        tariff = dict(energyweekdayschedule=schedule, energyweekendschedule=schedule,
                      energyratestructure=[[{'rate': .1}]], flatdemandmonths=[0] * 12,
                      flatdemandstructure=[[{'max': 10, 'rate': 0}, {'rate': 3}]],
                      demandweekdayschedule=schedule, demandweekendschedule=schedule,
                      demandratestructure=[[{'max': 12, 'rate': 1}, {'rate': 2}]])
        for model in (wte, der):
            with self.subTest(model=model.modelName):
                bill = self.bill(model, load, output, tariff)
                self.assertAlmostEqual(bill['monthlyPeakDemandCost'][0], 5 * 3 + 12 * 1 + 3 * 2)
                self.assertAlmostEqual(bill['monthlyAdjustedPeakDemandCost'][0], 8)
                self.assertAlmostEqual(bill['savings_peakDemand_GEN_allyears'][0], 25)

    def test_december_generation_reduces_january_ratchet_but_not_tou(self):
        load, generation = np.full(8760, 10.), np.zeros(8760)
        load[0], load[-1], generation[-1] = 20, 50, 20
        schedule = [[0] * 24] * 12
        tariff = dict(energyweekdayschedule=schedule, energyweekendschedule=schedule,
                      energyratestructure=[[{'rate': 0}]], flatdemandmonths=[0] * 12,
                      flatdemandstructure=[[{'rate': 10}]], lookbackrange=1, lookbackpercent=.8,
                      demandweekdayschedule=schedule, demandweekendschedule=schedule,
                      demandratestructure=[[{'rate': 2}]])
        for model in (der, wte):
            with self.subTest(model=model.modelName):
                bill = self.bill(model, load, generation, tariff)
                # December sets January's facility minimum at 40 kW before, 24 kW after.
                self.assertEqual(bill['monthlyPeakDemand'][0], 20)
                self.assertEqual(bill['monthlyPeakDemandCost'][0], 40 * 10 + 20 * 2)
                self.assertEqual(bill['monthlyAdjustedPeakDemandCost'][0], 24 * 10 + 20 * 2)
                self.assertEqual(bill['monthlyPeakDemandSavings'], [160] + [0] * 10 + [240])
                self.assertEqual(bill['savings_peakDemand_GEN_allyears'][0], 400)
                self.assertEqual(bill['savingsAllYears'][0], 400)

    def test_device_attribution_uses_ratcheted_kw_when_peak_source_changes(self):
        load, generation, charge = np.zeros(8760), np.zeros(8760), np.zeros(8760)
        load[0], generation[0], load[-1], charge[-1] = 90, 20, 100, 10
        schedule = [[0] * 24] * 12
        tariff = dict(energyweekdayschedule=schedule, energyweekendschedule=schedule,
                      energyratestructure=[[{'rate': 0}]], flatdemandmonths=[0] * 12,
                      flatdemandstructure=[[{'rate': 10}]], lookbackrange=1, lookbackpercent=.8)
        bill = self.bill(der, load, generation, tariff, charge=charge)
        # January drops from 90 kW to 88 kW (80% of 110). The generator
        # also lowers February's ratchet from 72 to 56 kW.
        self.assertEqual(bill['monthlyPeakDemandSavings'], [20, 160] + [0] * 9 + [-100])
        self.assertEqual(bill['savings_peakDemand_GEN_allyears'][0], 180)
        self.assertEqual(bill['savings_peakDemand_BESS_allyears'][0], -100)

    def test_tariff_adjustments_apply_to_all_billed_components(self):
        load, output = np.zeros(8760), np.zeros(8760)
        load[0], output[0] = 10, 2
        schedule = [[0] * 24] * 12
        tariff = dict(energyweekdayschedule=schedule, energyweekendschedule=schedule,
                      energyratestructure=[[{'rate': .10, 'adj': .03}]],
                      demandweekdayschedule=schedule, demandweekendschedule=schedule,
                      demandratestructure=[[{'rate': 6, 'adj': -2}]],
                      flatdemandmonths=[0] * 12, flatdemandstructure=[[{'rate': 1, 'adj': .25}]])
        for model in (der, wte):
            with self.subTest(model=model.modelName):
                bill = self.bill(model, load, output, tariff)
                self.assertAlmostEqual(bill['monthlyEnergyConsumptionCost'][0], 1.30)
                self.assertAlmostEqual(bill['monthlyPeakDemandCost'][0], 52.50)
                self.assertAlmostEqual(bill['monthlyTotalSavingsAdjustedService'][0], 2 * (5.25 + .13))

    def test_bill_minimum_limits_generator_savings(self):
        load, generation = np.full(8760, 10.), np.full(8760, 5.)
        schedule = [[0] * 24] * 12
        tariff = dict(energyweekdayschedule=schedule, energyweekendschedule=schedule,
                      energyratestructure=[[{'rate': .10}]], fixedmonthlycharge=100)
        # The base bill totals $9,960. Dispatch puts every month below the $650 minimum.
        for minimums, annual_bill in [
                (dict(minmonthlycharge=650, annualmincharge=8500), 8500),
                (dict(mincharge=650, minchargeunits='$/month', annualmincharge=8500), 12 * 650)]:
            for model in (der, wte):
                with self.subTest(model=model.modelName, minimums=minimums):
                    bill = self.bill(model, load, generation, dict(tariff, **minimums))
                    self.assertAlmostEqual(bill['monthlyTotalCostService'][0], 844)
                    self.assertAlmostEqual(bill['monthlyTotalCostAdjustedService'][0], 650)
                    self.assertAlmostEqual(sum(bill['monthlyTotalCostAdjustedService']), annual_bill)
                    self.assertAlmostEqual(bill['savingsAllYears'][0], 9960 - annual_bill)

    def test_generator_dispatch_uses_available_fuel_energy_and_price(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'model'
            der.new(path, number_devices_GEN='1', fossilGenerator='Yes', fuel_avail='1000')
            inputs = json.loads((path / 'allInputData.json').read_text())
            # Stop at the solver boundary after writing the dispatch inputs.
            with patch.object(der.reopt_jl, 'run_reopt_jl', side_effect=StopIteration):
                for fuel, btu, efficiency, price in [('1', 1030, .30, .00386), ('2', 92000, .25, 2.70),
                                                     ('3', 138000, .35, 3.80), ('4', 120214, .25, 3.17)]:
                    with self.subTest(fuel=fuel):
                        with self.assertRaises(StopIteration):
                            der.work(path, dict(inputs, fuel_type=fuel, thermal_efficiency=100*efficiency, fuel_cost=price))
                        gen = json.loads((path / 'reopt_input_scenario.json').read_text())['Generator']
                        gallons = gen['fuel_avail_gal']
                        self.assertAlmostEqual(gallons * gen['fuel_cost_per_gallon'], 1000 * price)
                        self.assertAlmostEqual(gallons * gen['fuel_higher_heating_value_kwh_per_gal']
                                               * gen['electric_efficiency_full_load'], 1000 * btu / 3412 * efficiency)

    def test_thermal_fleets_can_only_shed_remaining_site_load(self):
        load, output, charge = np.zeros(8760), np.zeros(8760), np.zeros(8760)
        load[0], output[0], charge[1] = 10, 7, 2
        schedule = [[0] * 24] * 12
        tariff = dict(energyweekdayschedule=schedule, energyweekendschedule=schedule,
                      energyratestructure=[[{'rate': .20}]])
        demands = []

        def dispatch(inputs, demand, *args):
            # Each independent fleet can shed up to 4 kW in either hour.
            demands.append((inputs['load_type'], demand[:2]))
            power = [-min(4, kw) for kw in demand]
            return power, [0] * 8760, '1'

        with patch.object(der.vb, 'pulpFunc', side_effect=dispatch):
            bill = self.bill(der, load, output, tariff, charge=charge, load_type_ac='1', load_type_hp='2')
        self.assertEqual(demands, [('1', [3, 0]), ('2', [0, 0])])
        self.assertEqual(bill['adjustedDemand'][:2], [0, 2])
        self.assertAlmostEqual(bill['monthlyEnergyConsumptionSavings'][0], 1.60)
        self.assertAlmostEqual(bill['savings_consumption_TESS_allyears'][0], .60)
        self.assertAlmostEqual(bill['vbatResults_ac_consumption_savings_allyears'][0], .60)
        self.assertEqual(bill['vbatResults_hp_consumption_savings_allyears'][0], 0)

    def test_thermal_dispatch_sees_battery_charging_at_the_meter(self):
        # Both hours already import 10 kW. Adding a thermal charge in the
        # first hour to shed load in the second would raise the billed peak.
        load, charge = np.zeros(8760), np.zeros(8760)
        load[1], charge[0] = 10, 10
        with patch.object(der.vb, 'pyVbat', return_value=(load, charge, charge)):
            bill = self.bill(der, load, np.zeros(8760), None, charge=charge, load_type_ac='1',
                             set_random_numbers='Yes')
        self.assertEqual(bill['adjustedDemand'][:2], [10, 10])
        self.assertEqual(bill['monthlyPeakDemandSavings'][0], 0)

    def two_fleet_bill(self, hp_charge):
        # Each fleet stores up to 1 kWh in hours 0 and 1 and keeps 50% of it
        # per hour. Both must be empty in hour 2, when they shed part of a
        # 10 kW peak. AC can charge only in hour 1. Peak demand costs $50/kW.
        load, shed, store = np.zeros(8760), np.zeros(8760), np.zeros(8760)
        load[2], shed[2], store[:2] = 10, 1, 1
        ac_charge = store.copy()
        ac_charge[0] = 0
        capacity = 1 / np.log(2)  # 50% retention per hour with R = 1
        with patch.object(der.vb, 'pyVbat', side_effect=[(shed, ac_charge, store), (shed, hp_charge, store)]):
            return self.bill(der, load, np.zeros(8760), None, load_type_ac='1', load_type_hp='2',
                             capacitance_ac=capacity, capacitance_hp=capacity,
                             resistance_ac='1', resistance_hp='1', set_random_numbers='Yes')

    def test_lower_priority_fleet_can_charge_with_a_higher_priority_fleet(self):
        # AC charges 1 kW in hour 1 and sheds .50 kW in hour 2. HP sees that
        # charge in the metered load. Charging 1 kW in hour 1 too raises that
        # hour to 2 kW, far below the 9.5 kW peak, and lets HP shed .50 kW.
        store = np.zeros(8760)
        store[:2] = 1
        bill = self.two_fleet_bill(store)
        self.assertEqual(bill['adjustedDemand'][:3], [0, 2, 10 - .50 - .50])
        self.assertAlmostEqual(bill['vbatResults_ac_peakDemand_savings_allyears'][0], .50 * 50)
        self.assertAlmostEqual(bill['vbatResults_hp_peakDemand_savings_allyears'][0], .50 * 50)

    def test_lower_priority_fleet_can_charge_earlier_with_thermal_decay(self):
        # When HP itself can charge only in hour 0, half of its 1 kWh decays
        # before hour 1 and half again before hour 2, so it sheds .25 kW.
        hp_charge = np.zeros(8760)
        hp_charge[0] = 1
        bill = self.two_fleet_bill(hp_charge)
        self.assertEqual(bill['adjustedDemand'][:3], [1, 1, 10 - .50 - .25])
        self.assertAlmostEqual(bill['vbatResults_ac_peakDemand_savings_allyears'][0], .50 * 50)
        self.assertAlmostEqual(bill['vbatResults_hp_peakDemand_savings_allyears'][0], .25 * 50)

    def test_legacy_demand_attachment_survives_cleanup(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            der.new(path, demandCurveDataFileName='demand_input_derUtilityCost.csv')
            inputs = json.loads((path / 'allInputData.json').read_text())
            demand_file = path / inputs['demandCurveDataFileName']
            original = demand_file.read_bytes()
            with patch.object(der.reopt_jl, 'run_reopt_jl', side_effect=StopIteration):
                with self.assertRaises(StopIteration):
                    der.work(path, inputs)
            self.assertEqual(demand_file.read_bytes(), original)

    def test_later_fleets_preserve_water_draws_and_parent_attachments(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            der.new(path, enableBESS='No', load_type_hp='0', demandCurveDataFileName='demand.csv',
                    temperatureCurveDataFileName='vbat_temperature_degC.csv')
            inputs = json.loads((path / 'allInputData.json').read_text())
            originals = {name: (path / name).read_bytes() for name in ['demand.csv', 'vbat_temperature_degC.csv']}
            limits = ([0.] * 8760,) * 3
            draws = [[1, -2, .25]] * 50
            result = {'Messages': {'errors': []}, 'ElectricUtility': {'electric_to_load_series_kw': [0] * 8760}}

            def solve(*args, **kwargs):
                (path / 'results.json').write_text(json.dumps(result))

            with patch.object(der.reopt_jl, 'run_reopt_jl', side_effect=solve), \
                    patch.object(der.vb, 'pyVbat', side_effect=[(*limits, draws), limits, limits]), \
                    patch.object(der.vb, 'pulpFunc', return_value=([0] * 8760, [0] * 8760, '1')), \
                    patch.object(der.go.Figure, 'write_html'):
                der.work(path, inputs)
                random_file = path / 'water_heater_random_numbers.csv'
                np.testing.assert_allclose(np.loadtxt(random_file, delimiter=','), draws)
                for name, original in originals.items():
                    self.assertEqual((path / name).read_bytes(), original)
                der.work(path, dict(inputs, load_type_wh='0'))
                self.assertFalse(random_file.exists())

    def test_member_pays_thermal_upkeep_even_when_idle(self):
        with patch.object(der.vb, 'pulpFunc', return_value=([0] * 8760, [0] * 8760, '1')):
            bill = self.bill(der, np.full(8760, 4.), np.zeros(8760), None, perspective='member',
                             fossilGenerator='No', projectionLength='3', discountRate='0',
                             load_type_ac='1', unitDeviceCost_ac='36', unitUpkeepCost_ac='24',
                             TESS_subsidy_ongoing_ac='4', unitUpkeepCost_hp='120')
        self.assertEqual(bill['costs_year1_array'], [38] + [2] * 11)
        for key in ('costs_allyears_array', 'costs_allyears_TESS', 'costs_allyears_ac'):
            self.assertEqual(bill[key], [-60, -24, -24])
        self.assertEqual(bill['cumulativeCashflow_total'], [-12, 12, 36])
        self.assertAlmostEqual(bill['NPV'], 36)
        self.assertAlmostEqual(bill['SPP'], 1.5)


class DispatchValidationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        der.new(self.path, enableBESS='No', fossilGenerator='Yes', load_type_ac='0', load_type_wh='0',
                load_type_hp='0', projectionLength='2')
        self.inputs = json.loads((self.path / 'allInputData.json').read_text())
        self.result = {'status': 'optimal', 'Messages': {'errors': []},
                       'Generator': {'electric_to_load_series_kw': [0] * 8760},
                       'ElectricUtility': {'electric_to_load_series_kw': [1] * 8760}}

    def run_case(self, **changes):
        def solve(*args, **kwargs):
            (self.path / 'results.json').write_text(json.dumps(self.result))

        with patch.object(der.reopt_jl, 'run_reopt_jl', side_effect=solve), patch.object(der.go.Figure, 'write_html'):
            return der.work(self.path, dict(self.inputs, **changes))

    def test_failed_solve_cannot_publish_a_bill_from_partial_results(self):
        for status, errors in [('timed-out', []), ('optimal', ['infeasible'])]:
            with self.subTest(status=status), self.assertRaisesRegex(RuntimeError, 'REopt'):
                self.result.update(status=status, Messages={'errors': errors})
                self.run_case()

    def test_generator_series_cannot_broadcast_one_sample_across_the_year(self):
        for invalid in [[1], [0.] * 8759 + [float('nan')]]:
            self.result['Generator']['electric_to_load_series_kw'] = invalid
            with self.assertRaisesRegex(RuntimeError, 'Generator.electric_to_load_series_kw'):
                self.run_case()

    def test_invalid_battery_state_is_not_silently_reported(self):
        self.result['ElectricStorage'] = {'storage_to_load_series_kw': [0] * 8760, 'soc_series_fraction': [1]}
        self.result['ElectricUtility']['electric_to_storage_series_kw'] = [0] * 8760
        with self.assertRaisesRegex(RuntimeError, 'soc_series_fraction'):
            self.run_case(enableBESS='Yes')

    def test_missing_hour_and_nonfinite_values_stop_before_dispatch(self):
        for key, label in [('demandCurveDataFileName', 'Demand Curve'), ('temperatureCurveDataFileName', 'Temperature Curve'),
                           ('wholesaleRateCurveDataFileName', 'Energy Rate Curve'), ('monthlyDemandChargesDataFileName', 'Monthly Demand')]:
            curve = self.path / self.inputs[key]
            original = curve.read_text()
            for bad in ['1\n\n' + original.split('\n', 1)[1], 'inf\n' + original.split('\n', 1)[1]]:
                curve.write_text(bad)
                with self.subTest(key=key, first=bad[:4]), patch.object(der.reopt_jl, 'run_reopt_jl') as solve:
                    with self.assertRaisesRegex(ValueError, label):
                        der.work(self.path, self.inputs)
                    solve.assert_not_called()
            curve.write_text(original)
