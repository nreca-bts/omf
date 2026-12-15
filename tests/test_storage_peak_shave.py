import json
import tempfile
import unittest
from pathlib import Path

from omf.models import storagePeakShave as storage


class DeferralSizingTests(unittest.TestCase):
    def size(self, loads, capacity=10, charge=10, discharge=10, dod=1):
        hours = [{'power': load} for load in loads]
        count = storage._deferralUnits(hours, 100, capacity, dod, charge, discharge)
        for load, hour in zip(loads, hours):
            self.assertEqual(hour['power'], load)
            self.assertLessEqual(abs(hour['netpower']), 100 + 1e-8)
            self.assertTrue(0 <= hour['battSoC'] <= count * capacity * dod)
        return count, hours

    def test_discharge_rating_limits_short_peaks(self):
        count, _ = self.size([100, 110, 80, 80], discharge=1)
        self.assertEqual(count, 10)

    def test_sizing_accounts_for_limited_recharge_and_usable_energy(self):
        # Two units would have 10 kWh usable, but can recover just 2 kWh between peaks.
        count, hours = self.size([108, 80, 108], charge=1, dod=0.5)
        self.assertEqual(count, 3)
        self.assertEqual([h['battSoC'] for h in hours], [7, 10, 2])
        self.assertEqual(self.size([105] * 6)[0], 3)

    def test_backfeed_requires_charge_power_and_room_to_store_energy(self):
        count, hours = self.size([100, -110, 105], charge=2)
        self.assertEqual(count, 5)
        self.assertEqual([h['netpower'] for h in hours], [90, -100, 100])
        self.assertEqual([h['battSoC'] for h in hours], [40, 50, 45])
        self.assertEqual(self.size([-110])[0], 1)

    def test_fractional_loads_at_exact_energy_capacity(self):
        for power in (110.1, -110.1):
            with self.subTest(power=power):
                count, _ = self.size([power] * 8760, capacity=1)
                self.assertEqual(count, 88476)

    def test_no_overload_and_invalid_ratings_have_actionable_errors(self):
        with self.assertRaisesRegex(ValueError, 'does not exceed'):
            self.size([100, -100])
        with self.assertRaisesRegex(ValueError, 'positive'):
            self.size([110], discharge=0)


class StorageResultsTests(unittest.TestCase):
    def run_storage(self, loads, **inputs):
        options = dict(modelType='storagePeakShave', mode='deferral', cellQuantity='1',
                       transformerThreshold='1', cellCapacity='10', chargeRate='10', dischargeRate='10',
                       dodFactor='100', batteryCycleLife='5000', cellCost='1000', retailCost='0.10',
                       batteryEfficiency='100', inverterEfficiency='100', demandCurveDataFileName='load.csv',
                       avoidedCost='100000', carryingCost='7', yearsToReplace='1',
                       demandCharge='20', projYears='10', discountRate='2.5')
        options.update(inputs)
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'load.csv').write_text('\n'.join(map(str, loads)))
            if options.get("dispatchStrategy") == "customDispatch":
                Path(folder, "dispatch.csv").write_text(options.get("commands", ("1\n" + "0\n" * 23) * 365))
                options.update(customDispatchStrategyDataFileName="dispatch.csv")
            if options['mode'] == 'arbitrage':
                Path(folder, 'price.csv').write_text(options.get('prices', '0.10\n' * 8760))
                options.update(priceCurveDataFileName='price.csv', chargePriceThreshold='0.07',
                               dischargePriceThreshold='0.15')
            result = storage.work(folder, options)
            json.dumps(result, allow_nan=False)
            return result

    def test_first_and_last_hour_overloads_count_toward_costs_and_cycles(self):
        for peak in (0, 1, 8759):
            with self.subTest(peak=peak):
                loads = [980] * 8760
                loads[peak] = 1020
                out = self.run_storage(loads)
                self.assertEqual(out['numOfBatteries'], 2)
                self.assertEqual(out['cycleEquivalents'], 1)
                self.assertEqual(out['batteryCost'], 2002)
                self.assertAlmostEqual(out['netAvoidedCost'], 4998)
                self.assertAlmostEqual(out['LCOE'], 0.12)
                self.assertEqual(out['batteryDischargekW'][peak], 20000)  # Chart data stays in W.

    def test_recharge_cost_covers_the_deferral_period(self):
        out = self.run_storage([1020] + [980] * 8759, batteryEfficiency='80',
                               yearsToReplace='2.5', avoidedCost='100000.50')
        self.assertEqual(out['batteryCost'], 2000 + 20 / 0.8 * 0.10 * 2.5)
        self.assertAlmostEqual(out['netAvoidedCost'], 100000.5 * 0.07 * 2.5 - out['batteryCost'])

    def test_deferral_sizes_for_charging_losses_between_peaks(self):
        # Both peaks require 10 kWh, but the intervening 10 kW of headroom restores only 8 kWh.
        out = self.run_storage([1010, 990, 1010] + [1000] * 8757, batteryEfficiency='80')
        self.assertEqual(out['numOfBatteries'], 2)
        self.assertEqual(out['batterySoc'][:3], [50, 90, 40])

    def test_reverse_only_overload_is_charging(self):
        out = self.run_storage([-1010] * 8760)
        self.assertEqual(out['numOfBatteries'], 8760)
        self.assertEqual(out['batteryDischargekWMax'], 0)
        self.assertEqual(out['batteryDischargekW'][0], -10000)
        self.assertEqual(out['demandAfterBattery'][-1], -1000000)
        self.assertEqual(out['batterySoc'][-1], 100)
        self.assertIsNone(out['batteryLife'])

    def test_monthly_comparison_uses_peaks_in_kw(self):
        loads = [100] * 8760
        loads[7] = 120
        out = self.run_storage(loads, mode='peakShave', dispatchStrategy='daily',
                               startPeakHour='7', endPeakHour='7')
        self.assertEqual(out['monthlyDemand'], [120] + [100] * 11)
        self.assertEqual(out['monthlyDemandRed'], [110] * 12)
        self.assertEqual(out['ps'], [10] + [-10] * 11)
        self.assertIsNone(out['SPP'])

    def test_idle_fleet_reports_no_life_or_payback(self):
        for mode in ('peakShave', 'arbitrage'):
            with self.subTest(mode=mode):
                out = self.run_storage([100] * 8760, mode=mode, dispatchStrategy='optimal')
                self.assertEqual(out['cycleEquivalents'], 0)
                self.assertIsNone(out['batteryLife'])
                self.assertIsNone(out['LCOE'])
                self.assertIsNone(out['SPP'])

    def test_export_only_feeder_has_no_import_peak_to_shave(self):
        loads = ([-5] + [-15] * 23) * 365
        out = self.run_storage(loads, mode='peakShave', dispatchStrategy='optimal')
        self.assertEqual(out['benefitMonthly'], [0] * 12)
        self.assertEqual(out['monthlyDemand'], [0] * 12)
        self.assertEqual(out['monthlyDemandRed'], [0] * 12)
        self.assertEqual(out['cycleEquivalents'], 0)

    def test_optimal_dispatch_shaves_only_the_fractional_peak(self):
        loads = [100] * 8760
        loads[1] = 100.5
        out = self.run_storage(loads, mode='peakShave', dispatchStrategy='optimal')
        self.assertEqual(out['ps'], [0.5] + [0] * 11)
        self.assertEqual(out['cycleEquivalents'], 0.05)
        self.assertEqual(out['batterySoc'][-1], 95)

    def test_optimal_dispatch_can_use_the_last_kwh(self):
        loads = [100] * 8760
        loads[1] = 110
        out = self.run_storage(loads, mode='peakShave', dispatchStrategy='optimal')
        self.assertEqual(out['monthlyDemandRed'][0], 100)
        self.assertEqual(out['batterySoc'][1], 0)
        self.assertAlmostEqual(out['LCOE'], 0.12)

    def test_each_efficiency_must_be_physical_even_when_the_product_looks_valid(self):
        for battery, inverter in [(120, 90), (80, 110), (100, -90)]:
            with self.subTest(battery=battery, inverter=inverter), self.assertRaisesRegex(ValueError, 'efficien'):
                self.run_storage([100] * 8760, mode='arbitrage',
                                 batteryEfficiency=battery, inverterEfficiency=inverter)

    def test_a_missing_hour_cannot_shift_demand_or_price_to_another_hour(self):
        missing = [100, ''] + [100] * 8759
        with self.assertRaisesRegex(ValueError, 'Demand'):
            self.run_storage(missing, mode='arbitrage')
        with self.assertRaisesRegex(ValueError, 'Price'):
            self.run_storage([100] * 8760, mode='arbitrage', prices='.10\n\n' + '.20\n' * 8759)

    def test_invalid_command_does_not_turn_all_ones_into_charging_hours(self):
        with self.assertRaisesRegex(ValueError, 'Dispatch'):
            self.run_storage([100] * 8760, mode='peakShave', dispatchStrategy='customDispatch',
                             commands='1\nbad\n' + '0\n' * 8758)

    def test_invalid_charge_rate_is_rejected_before_dispatch(self):
        with self.assertRaisesRegex(ValueError, 'ratings'):
            self.run_storage([100] * 8760, mode='peakShave', dispatchStrategy='optimal', chargeRate='-1')

    def test_daily_and_custom_recharge_store_only_the_efficient_fraction(self):
        for strategy in ('daily', 'customDispatch'):
            with self.subTest(strategy=strategy):
                out = self.run_storage([100] * 8760, mode='peakShave', dispatchStrategy=strategy,
                                       startPeakHour='0', endPeakHour='0', batteryEfficiency='80')
                self.assertEqual(out['batterySoc'][:3], [0, 80, 100])
                self.assertEqual(out['demandAfterBattery'][:3], [90000, 110000, 102500])
                self.assertAlmostEqual(out['LCOE'], 0.10 / 0.8 + 0.02)

    def test_optimal_reserves_energy_for_a_larger_peak_across_months(self):
        # Spending 10 kWh on January's final ten hours shaves only 1 kW.
        # Saving them for February's opening hour shaves 10 kW instead.
        loads = [100] * 734 + [101] * 10 + [110] + [100] * 8015
        out = self.run_storage(loads, mode='peakShave', dispatchStrategy='optimal')
        self.assertEqual(out['monthlyDemandRed'][:2], [101, 100])
        self.assertEqual(out['batterySoc'][743:745], [100, 0])
        self.assertEqual(sum(out['benefitMonthly']), 200)
        self.assertEqual(out['SPP'], 5)

    def test_optimal_reserves_only_energy_that_cannot_be_recharged(self):
        # A 5 kW valley restores 4 kWh between the two peaks. Spend 4 kWh
        # shaving the two January hours and 10 kWh on the February peak.
        loads = [100] * 741 + [105, 105, 98, 110] + [100] * 8015
        out = self.run_storage(loads, mode='peakShave', dispatchStrategy='optimal', batteryEfficiency='80')
        self.assertEqual(out['monthlyDemandRed'][:2], [103, 100])
        self.assertEqual(out['batterySoc'][741:745], [80, 60, 100, 0])
        self.assertEqual(sum(out['benefitMonthly']), 240)

    def test_optimal_target_requires_enough_recharge_between_peaks(self):
        out = self.run_storage([110, 90, 110] + [100] * 8757, mode='peakShave',
                               dispatchStrategy='optimal', batteryEfficiency='80')
        # At target 101, 10 kWh initial plus 8 stored between peaks covers 2 x 9.
        self.assertAlmostEqual(out['monthlyDemandRed'][0], 101, delta=.001)
        self.assertAlmostEqual(out['batterySoc'][1], 90, delta=.01)
