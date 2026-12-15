import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd
import pulp

from omf.models import vbatDispatch as vbat


class DispatchTests(unittest.TestCase):
    def test_infeasible_dispatch_does_not_return_variable_values(self):
        inputs = dict(capacitance=2, resistance=2, set_random_numbers='Yes', random_seed_PuLP='1')
        with patch.object(pulp.LpProblem, 'solve', return_value=pulp.LpStatusInfeasible):
            with self.assertRaisesRegex(RuntimeError, 'Infeasible'):
                vbat.pulpFunc(inputs, [10] * 8760, [1] * 8760, [1] * 8760, [2] * 8760, [(0, 8760)])

    def test_rounded_first_solution_does_not_make_the_tie_break_infeasible(self):
        model = pulp.LpProblem("rounded_peak", pulp.LpMinimize)
        power = {0: pulp.LpVariable("power", lowBound=-20000 / 3, upBound=0)}
        peak = pulp.LpVariable("peak", lowBound=0)
        model += peak >= 10000 + power[0]
        model += peak
        # CBC can round the hourly reduction slightly beyond the exact bound.
        power[0].varValue = -6666.6667
        vbat.VB.minimize_activity(model, power, peak, [10000], [[0]], solver=pulp.PULP_CBC_CMD(msg=False))
        self.assertAlmostEqual(power[0].varValue, -20000 / 3, delta=.0004)

    def test_idle_hours_do_not_generate_energy_savings_between_peaks(self):
        # Every month starts at a fixed 20 kW. Only February's first
        # hour can be shaved. It requires precharging across the boundary.
        inputs = dict(capacitance=1 / np.log(2), resistance=1,
                      set_random_numbers='Yes', random_seed_PuLP='42')
        days = vbat.VB.month_boundaries(2001)
        months = [(a * 24, b * 24) for a, b in zip(days, days[1:])]
        load, limit = np.full(8760, 10.), np.full(8760, 5.)
        for start, _ in months:
            load[start], limit[start] = 20, 0
        shed = limit.copy()
        shed[744] = 5
        power, energy, _ = vbat.pulpFunc(inputs, load, shed, limit, limit, months)
        expected = np.zeros(8760)
        expected[743:745] = [5, -2.5]
        np.testing.assert_allclose(power, expected, atol=1e-6)
        np.testing.assert_allclose(energy, np.r_[0, energy[:-1]] * .5 + expected, atol=1e-6)

    def dispatch(self, load, power, limits=(2, 2), **options):
        inputs = dict(load_type='1', number_devices='1', unitDeviceCost='0', unitUpkeepCost='0',
                      projectionLength='1', discountRate='0', demandCurveDataFileName='load.csv',
                      temperatureCurveDataFileName='temp.csv', energyRateCurveDataFileName='energy.csv',
                      monthlyDemandChargesDataFileName='charges.csv')
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'load.csv').write_text('\n'.join(map(str, load)))
            Path(folder, 'temp.csv').write_text('25\n' * 8760)
            Path(folder, 'energy.csv').write_text('0\n' * 8760)
            Path(folder, 'charges.csv').write_text('5\n' * 12)
            with patch.object(vbat, 'pyVbat', return_value=([limits[0]] * 8760, [limits[1]] * 8760, [5] * 8760)), \
                    patch.object(vbat, 'pulpFunc', return_value=(power, [0] * 8760, '1')) as solve:
                out = vbat.work(folder, dict(inputs, **options))
                return out, solve.call_args.args[-1]

    def test_leap_year_keeps_february_29_in_february_for_der_dispatch(self):
        load, power = [1] * 8760, [0] * 8760
        load[1439], power[1439] = 9, -2
        out, months = self.dispatch(load, power, year='2024')
        self.assertEqual(months[1], (744, 1440))
        self.assertEqual(months[-1], (8040, 8760))
        self.assertEqual(out['savings'][1:3], [10, 0])
        self.assertEqual(out['dispatch_number'][1:3], [1, 0])

    def test_monthly_limits_use_the_reported_dispatch_sign(self):
        out, _ = self.dispatch([10] * 8760, [-4, 1] + [0] * 8758, limits=(4, 1))
        self.assertEqual(out['VBpower'][:2], [4, -1])
        self.assertEqual(out['minPowerSeries'][:2], [-1, -1])
        self.assertEqual(out['maxPowerSeries'][:2], [4, 4])

    def test_saved_reserved_charge_hours_no_longer_block_charging(self):
        # Fleet inputs saved by earlier derUtilityCost runs list reservedChargeHours. They still run, without the limit.
        out, _ = self.dispatch([10] * 8760, [0] * 8760, limits=(4, 1), reservedChargeHours=[0, 1])
        self.assertEqual(out['minPowerSeries'][:3], [-1, -1, -1])

    def test_no_negative_demand_charge_for_net_exports(self):
        load = [-2] * 8760
        load[744] = 3
        out, _ = self.dispatch(load, [1] + [0] * 8759)
        self.assertEqual(out['energyMonthly'][0], -1488)
        self.assertEqual(out['demandCharge'][:2], [0, 15])
        self.assertEqual(out['demandChargeAdjusted'][:2], [0, 15])


class StackedDispatchTests(unittest.TestCase):
    def test_unavoidable_overload_does_not_round_away_paid_reserve(self):
        inputs = dict(capacitance=2, resistance=2, userHourLimit=2, use_arbitrage='off',
                      use_deferral='on', use_regulation='on', transformerThreshold=100,
                      annual_peak_charge=0, avg_demand_charge=0, fuel_charge=.1,
                      peakPercentile=.9, peakMultiplier=5, electricityCost=.1)
        # The unavoidable first-hour penalty dwarfs the $0.01 reserve payment.
        data = pd.DataFrame({'Load (kW)': [1000.000003, 50], 'VB Power lower (kW)': [0, -10],
                             'VB Power upper (kW)': [0, 10], 'VB Energy lower (kWh)': [0, -10],
                             'VB Energy upper (kWh)': [0, 10], 'Reg-up Price ($/MW)': [0, 1],
                             'Reg-dn Price ($/MW)': 0.}, index=[1, 2])
        for solver, args in [(vbat.VB.run_okec, ()), (vbat.VB.run_fhec, ([2, 1],))]:
            with self.subTest(solver=solver.__name__):
                result = solver(inputs, *args, data)
                self.assertEqual(list(result['Regulation (kW)']), [0, 10])
                self.assertEqual(list(result['VB power (kW)']), [0, 0])

    def test_offering_regulation_does_not_create_unrelated_energy_savings(self):
        inputs = dict(capacitance=2, resistance=2, userHourLimit=3, use_arbitrage='off',
                      use_deferral='off', use_regulation='on', transformerThreshold=100,
                      annual_peak_charge=0, avg_demand_charge=0, fuel_charge=.10,
                      peakPercentile=.9, peakMultiplier=5, electricityCost=.10)
        # Only the middle hour pays for reserve. All 10 kW can be offered
        # without shifting load or changing the utility's energy bill.
        data = pd.DataFrame({'Load (kW)': 90, 'VB Power lower (kW)': -10.,
                             'VB Power upper (kW)': 10., 'VB Energy lower (kWh)': -10.,
                             'VB Energy upper (kWh)': 10., 'Reg-up Price ($/MW)': [0, 100, 0],
                             'Reg-dn Price ($/MW)': 0.}, index=[1, 2, 3])
        for solver, args in [(vbat.VB.run_okec, ()), (vbat.VB.run_fhec, ([2, 1, 1],))]:
            for deferral in ('on', 'off'):
                with self.subTest(solver=solver.__name__, deferral=deferral):
                    result = solver(dict(inputs, use_deferral=deferral), *args, data)
                    self.assertEqual(list(result['Regulation (kW)']), [0, 10, 0])
                    self.assertEqual(list(result['VB power (kW)']), [0, 0, 0])
                    self.assertEqual(list(result['Hour used']), [0, 1, 0])
            idle = solver(inputs, *args, data.assign(**{'Reg-up Price ($/MW)': 0.}))
            self.assertEqual(list(idle['Hour used']), [0, 0, 0])

    def test_dispatch_limit_uses_deliverable_kw_even_with_a_wider_energy_band(self):
        inputs = dict(capacitance=2, resistance=1, userHourLimit=1, use_arbitrage='on',
                      use_deferral='off', use_regulation='off', annual_peak_charge=0,
                      avg_demand_charge=0, fuel_charge=.10, peakPercentile=.9,
                      peakMultiplier=2, electricityCost=.10)
        # The high-price hour can shed just 1 kW. A 5 kW reduction
        # at the ordinary rate is worth more, even with a smaller band.
        data = pd.DataFrame({'Load (kW)': [1., 10.], 'VB Power lower (kW)': -5.,
                             'VB Power upper (kW)': 5., 'VB Energy lower (kWh)': [-20., -5.],
                             'VB Energy upper (kWh)': [20., 5.]}, index=[1, 2])
        for solver, args in [(vbat.VB.run_okec, ()), (vbat.VB.run_fhec, ([2, 1],))]:
            with self.subTest(solver=solver.__name__):
                result = solver(inputs, *args, data)
                self.assertEqual(list(result['Net load (kW)']), [1, 5])

    def test_deferral_keeps_safe_regulation_headroom_below_the_threshold(self):
        inputs = dict(capacitance=2, resistance=1, userHourLimit=1, use_arbitrage='off',
                      use_deferral='on', use_regulation='on', transformerThreshold=100,
                      annual_peak_charge=0, avg_demand_charge=0, fuel_charge=0,
                      peakPercentile=.9, peakMultiplier=5, electricityCost=.04)
        data = pd.DataFrame({'Load (kW)': [95., 90.], 'Reg-up Price ($/MW)': 100,
                             'Reg-dn Price ($/MW)': 100, 'VB Power lower (kW)': -10,
                             'VB Power upper (kW)': 10, 'VB Energy lower (kWh)': -10,
                             'VB Energy upper (kWh)': 10}, index=[1, 2])
        for solver, args in [(vbat.VB.run_okec, ()), (vbat.VB.run_fhec, ([2, 1],))]:
            with self.subTest(solver=solver.__name__):
                best = solver(inputs, *args, data)
                self.assertEqual(list(best['Regulation (kW)']), [0, 10])
                # Favor hour 1 even though it has less transformer headroom.
                prices = data.copy()
                prices.loc[2, 'Reg-up Price ($/MW)'] = 0
                result = solver(inputs, *args, prices)
                # The two extremes at hour 1 are 85 kW and the 100 kW threshold.
                self.assertEqual(list(result['Net load (kW)']), [92.5, 90])
                self.assertEqual(list(result['Regulation (kW)']), [7.5, 0])
                idle = solver(dict(inputs, use_regulation='off'), *args, data)
                self.assertEqual(list(idle['Hour used']), [0, 0])

    def test_deferral_only_stops_shedding_once_the_overload_is_removed(self):
        inputs = dict(capacitance=2, resistance=1, userHourLimit=5, use_arbitrage='off',
                      use_deferral='on', use_regulation='off', transformerThreshold=100,
                      annual_peak_charge=0, avg_demand_charge=0, fuel_charge=.04,
                      peakPercentile=.9, peakMultiplier=5, electricityCost=.04)
        data = pd.DataFrame({'Load (kW)': [105., 95., 95., 95., 95.], 'VB Power lower (kW)': -10,
                             'VB Power upper (kW)': 10, 'VB Energy lower (kWh)': -10,
                             'VB Energy upper (kWh)': 10}, index=range(1, 6))
        for solver, args in [(vbat.VB.run_okec, ()), (vbat.VB.run_fhec, ([5, 1, 1, 1, 1],))]:
            with self.subTest(solver=solver.__name__):
                result = solver(inputs, *args, data)
                self.assertEqual(list(result['VB power (kW)']), [-5, 0, 0, 0, 0])

    def test_hour_limit_does_not_screen_out_the_only_overload(self):
        inputs = dict(capacitance=2, resistance=2, userHourLimit=1, use_arbitrage='off',
                      use_deferral='on', use_regulation='off', transformerThreshold=100,
                      annual_peak_charge=0, avg_demand_charge=0, fuel_charge=0,
                      peakPercentile=0.9, peakMultiplier=5, electricityCost=0.1)
        data = pd.DataFrame({'Load (kW)': [90., 105.], 'VB Power lower (kW)': -5.,
                             'VB Power upper (kW)': 5., 'VB Energy lower (kWh)': -5.,
                             'VB Energy upper (kWh)': 5.}, index=[1, 2])
        for solver, args in [(vbat.VB.run_okec, ()), (vbat.VB.run_fhec, ([5, 1],))]:
            with self.subTest(solver=solver.__name__):
                result = solver(inputs, *args, data)
                self.assertEqual(list(result['Net load (kW)']), [90, 100])
                self.assertEqual(list(result['Hour used']), [0, 1])

    def test_deferral_uses_a_scarce_dispatch_hour_at_the_largest_overload(self):
        inputs = dict(capacitance=2, resistance=2, userHourLimit=1, use_arbitrage='off',
                      use_deferral='on', use_regulation='off', transformerThreshold=100,
                      annual_peak_charge=0, avg_demand_charge=0, fuel_charge=0,
                      peakPercentile=.9, peakMultiplier=5, electricityCost=.1)
        # With only one eligible hour the best attainable peak is 101 kW.
        data = pd.DataFrame({'Load (kW)': [101., 110.], 'VB Power lower (kW)': -10.,
                             'VB Power upper (kW)': 10., 'VB Energy lower (kWh)': -10.,
                             'VB Energy upper (kWh)': 10.}, index=[1, 2])
        for solver, args in [(vbat.VB.run_okec, ()), (vbat.VB.run_fhec, ([5, 1],))]:
            with self.subTest(solver=solver.__name__):
                result = solver(inputs, *args, data)
                self.assertEqual(list(result['Net load (kW)']), [101, 101])

    def test_regulation_call_preserves_transformer_deferral(self):
        inputs = dict(capacitance=2, resistance=2, userHourLimit=1, use_arbitrage='off',
                      use_deferral='on', use_regulation='on', transformerThreshold=100,
                      annual_peak_charge=0, avg_demand_charge=0, fuel_charge=0,
                      peakPercentile=.9, peakMultiplier=5, electricityCost=.1)
        # At 105 kW the fleet must shed at least 5 kW even during a down call.
        # Its 10 kW shed limit leaves 5 kW to split between up and down bids.
        data = pd.DataFrame({'Load (kW)': [105., 100.], 'Reg-up Price ($/MW)': 100,
                             'Reg-dn Price ($/MW)': 100, 'VB Power lower (kW)': -10,
                             'VB Power upper (kW)': 10, 'VB Energy lower (kWh)': -10,
                             'VB Energy upper (kWh)': 10}, index=[1, 2])
        for solver, args in [(vbat.VB.run_okec, ()), (vbat.VB.run_fhec, ([1, 2],))]:
            with self.subTest(solver=solver.__name__):
                result = solver(inputs, *args, data)
                self.assertEqual(list(result['Regulation (kW)']), [2.5, 0])
                self.assertEqual(list(result['Net load (kW)']), [97.5, 100])

    def test_regulation_limit_picks_the_larger_symmetric_offer(self):
        inputs = dict(capacitance=2, resistance=1, userHourLimit=1, use_arbitrage='off',
                      use_deferral='off', use_regulation='on', annual_peak_charge=0,
                      avg_demand_charge=0, fuel_charge=0, peakPercentile=.9,
                      peakMultiplier=5, electricityCost=.04)
        # In hour 1 the fleet is at full draw. The nominal 100 kWh band permits
        # only 25 kW symmetric reserve. Hour 2 can offer the full 45 kW.
        data = pd.DataFrame({'Load (kW)': 1000, 'Reg-up Price ($/MW)': 100,
                             'Reg-dn Price ($/MW)': 100, 'VB Power lower (kW)': -100,
                             'VB Power upper (kW)': [0, 100], 'VB Energy lower (kWh)': [-50, -45],
                             'VB Energy upper (kWh)': [50, 45]}, index=[1, 2])
        for solver, args in [(vbat.VB.run_okec, ()), (vbat.VB.run_fhec, ([1000, 1000],))]:
            with self.subTest(solver=solver.__name__):
                result = solver(inputs, *args, data)
                self.assertEqual(list(result['Regulation (kW)']), [0, 45])

    def test_peak_only_tariff_uses_the_limited_hour_at_the_peak(self):
        inputs = dict(capacitance=2, resistance=2, userHourLimit=1, use_arbitrage='on',
                      use_deferral='off', use_regulation='off', annual_peak_charge=100,
                      avg_demand_charge=0, fuel_charge=0)
        data = pd.DataFrame({'Load (kW)': [90., 105.], 'VB Power lower (kW)': -5.,
                             'VB Power upper (kW)': 5., 'VB Energy lower (kWh)': -5.,
                             'VB Energy upper (kWh)': 5.}, index=[1, 2])
        self.assertEqual(list(vbat.VB.run_okec(inputs, data)['Net load (kW)']), [90, 100])
        inputs.update(use_arbitrage='off')
        self.assertEqual(list(vbat.VB.run_okec(inputs, data)['Hour used']), [0, 0])


class WaterHeaterTests(unittest.TestCase):
    def test_user_draws_cannot_wrap_or_truncate_to_other_profiles(self):
        def fleet(draws):
            return vbat.VB.WH(None, .4, 120, 4.5, 2, 3, 48.5, 1000, None,
                              np.zeros((1, 19)), random_numbers=draws)

        valid = [[18., -14., 1.]] * 49 + [[0., 0., 0.]]
        np.testing.assert_array_equal(fleet(valid).random_numbers, valid)
        for row in ([-1, 0, .5], [18.5, 0, .5], [1, -.5, .5], [1, 0, np.nan]):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, 'Water heater'):
                fleet(valid[:-1] + [row])
        with self.assertRaisesRegex(ValueError, 'Water heater'):
            fleet(valid + valid[:1])

    def test_unavailable_tanks_do_not_reappear_in_the_last_hour(self):
        fleet = vbat.VB.WH(None, .4, 120, 4.5, 2, 3, 48.5, 1000, None, None)
        theta = np.full((50, 120), 48.5)
        theta[0, 59::60], theta[1, 59::60] = 41, 53
        # 48 of 50 tanks available, each with 0.4 * 3 / (2 * COP) kWh.
        np.testing.assert_allclose(fleet._hourly_energy(theta), [288, 288])
