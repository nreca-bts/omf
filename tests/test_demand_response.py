import json
import tempfile
import unittest
from pathlib import Path

from omf.models import demandResponse as dr


class DemandResponseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'program'
        dr.new(self.path)
        self.inputs = json.loads((self.path / 'allInputData.json').read_text())
        self.curve = self.path / self.inputs['demandCurveDataFileName']
        self.curve.write_text('100\n' * 8760)
        self.inputs.update(startMonth='11', stopMonth='2', startHour='0', stopHour='0',
                           numCPPDays='2', LoadunderManagement='50', OffPeakRate='0.1',
                           PeakRate='0.2', rateCPP='1', SubstitutionPriceElasticity='0',
                           DailyPriceElasticity='0', ScalingAnnual='100', lifeSpan='2',
                           AnnualDROperationCost='5', DrPurchInstallCost='500', DiscountRate='10')

    def simulate(self, **options):
        out = dr.work(self.path, dict(self.inputs, **options))
        json.dumps(out, allow_nan=False)
        return out

    def test_zero_participation_and_costs(self):
        out = self.simulate(LoadunderManagement='0', DrPurchInstallCost='0', AnnualDROperationCost='0')
        self.assertEqual(out['DRCase'], out['BaseCase'])
        self.assertEqual(out['npv'], 0)
        self.assertIsNone(out['SimplePaybackPeriod'])
        self.assertIsNone(out['BenefittoCostRatio'])

    def test_monthly_peaks_include_first_hours_and_distinct_fall_months(self):
        load = [100] * 8760
        for hour in (744, 7296, 8016):  # February, November and December
            load[hour] = 200
        self.curve.write_text(''.join(f'{kw}\n' for kw in load))
        out = self.simulate()
        self.assertEqual(out['BaseCase'][3], 15000)
        self.assertEqual(out['DRCase'][3], 15000)
        self.assertEqual(out['eventHours'], [[744, 744], [7296, 7296]])

    def test_midnight_cpp_prices_and_year_zero_in_a_wrapped_season(self):
        out = self.simulate()
        # 50 kW participates on 118 ordinary and 2 critical days, one hour each.
        change = 50 * (118 * 0.10 + 2 * 0.90)
        self.assertAlmostEqual(out['DRCase'][1], 87600 + change)
        self.assertEqual(out['lifePurchaseCosts'], [-500, 0, 0])
        self.assertAlmostEqual(out['SimplePaybackPeriod'], 500 / (change - 5))
        self.assertAlmostEqual(out['npv'], -500 + (change - 5) / 1.1 + (change - 5) / 1.1**2)

    def test_hourly_rates_only_apply_in_season(self):
        rates = ','.join(['0.25'] + ['0.10'] * 23)
        out = self.simulate(rateStruct='24hourly', rate24hourly=rates, numCPPDays='', PeakRate='')
        self.assertAlmostEqual(out['DRCase'][1], 87600 + 50 * 0.15 * 120)
        self.assertEqual(out['eventHours'], [])

    def test_break_even_program_has_no_simple_payback(self):
        # 120 days at 50 kW managed times a $0.04/kWh increase covers exactly $5,760 of O&M.
        out = self.simulate(rateStruct='24hourly', rate24hourly=','.join(['0.14'] * 24),
                            AnnualDROperationCost='5760')
        self.assertAlmostEqual(out['npv'], -500)
        self.assertIsNone(out['SimplePaybackPeriod'])

        # Doubling all prices with unit daily elasticity halves consumption.
        # With no wholesale or demand costs the margin is again unchanged.
        out = self.simulate(rateStruct='24hourly', rate24hourly=','.join(['0.2'] * 24),
                            DailyPriceElasticity='-1', SubstitutionPriceElasticity='-0.09522',
                            WholesaleEnergyCost='0', demandCharge='0', AnnualDROperationCost='0')
        self.assertAlmostEqual(out['DRCase'][1], out['BaseCase'][1])
        self.assertIsNone(out['SimplePaybackPeriod'])

    def test_rebate_applies_only_to_participating_load_reductions(self):
        out = self.simulate(rateStruct='PTR', PeakRate='0.1', ratePTR='0.10',
                            SubstitutionPriceElasticity='-1', numCPPDays='1', rateCPP='')
        # A doubled marginal price halves the peak/off-peak ratio on one day.
        rebate = 0.10 * 0.5 * (100 - 2400 / 47)
        self.assertAlmostEqual(out['rebateCost'], rebate)
        self.assertAlmostEqual(out['DRCase'][1], 87600 - rebate)
        self.assertAlmostEqual(out['DRCase'][0], 876000)

    def test_substitution_stays_within_each_day_including_event_days(self):
        load = [0] * 8760
        load[:2], load[24:26] = [40, 60], [60, 40]
        self.curve.write_text(''.join(f'{kw}\n' for kw in load))
        for program in ('2tierCPP', 'PTR', '24hourly'):
            with self.subTest(program=program):
                out = self.simulate(rateStruct=program, LoadunderManagement='100',
                                    rateCPP='0.2', ratePTR='0.1', SubstitutionPriceElasticity='-1',
                                    rate24hourly=','.join(['0.2'] + ['0.1'] * 23))
                # Doubling the peak price halves the peak/off-peak ratio.
                # Each day's original 100 kWh still has to fit within that day.
                kw = out['modifiedLoad']
                self.assertAlmostEqual(kw[0], 25)
                self.assertAlmostEqual(kw[24], 300 / 7)
                self.assertAlmostEqual(sum(kw[:24]), 100)
                self.assertAlmostEqual(sum(kw[24:48]), 100)
                self.assertEqual(sum(kw[48:]), 0)
                self.assertAlmostEqual(out['DRCase'][3], 75 * 10)
                peak = 25 + 300 / 7
                if program == 'PTR':
                    self.assertAlmostEqual(out['rebateCost'], (100 - peak) * .1)
                    self.assertAlmostEqual(out['DRCase'][1], 20 - out['rebateCost'])
                else:
                    self.assertAlmostEqual(out['DRCase'][1], 20 + .1 * peak)

    def test_each_ordinary_day_uses_its_own_load_weighted_price(self):
        load = [0] * 8760
        load[0], load[25], load[48] = 100, 100, 200
        self.curve.write_text(''.join(f'{kw}\n' for kw in load))
        out = self.simulate(numCPPDays='1', DailyPriceElasticity='-1', LoadunderManagement='100')
        # Peak price doubles on the first day, off-peak price is unchanged
        # on the second, and the third is a tenfold-price CPP event.
        self.assertEqual(out['eventHours'], [[48, 48]])
        self.assertAlmostEqual(out['modifiedLoad'][0], 50)
        self.assertAlmostEqual(out['modifiedLoad'][25], 100)
        self.assertAlmostEqual(out['modifiedLoad'][48], 20)
        self.assertAlmostEqual(out['DRCase'][0], 170)

    def test_all_event_days_and_empty_groups(self):
        february = dict(startMonth='2', stopMonth='2')
        out = self.simulate(**february, numCPPDays='28', stopHour='23',
                            DailyPriceElasticity='-1', LoadunderManagement='100')
        self.assertAlmostEqual(out['WholesaleEnergySavings'][1], 28 * 24 * 90 * 0.07)
        self.assertEqual(out['modifiedLoad'][1416], 100)
        for invalid in ('0', '29'):
            with self.assertRaisesRegex(ValueError, 'Event Days'):
                self.simulate(**february, numCPPDays=invalid)
        self.curve.write_text('0\n' * 8760)
        zero = self.simulate(**february)
        self.assertEqual(zero['eventHours'], [[744, 744], [768, 768]])
        self.assertEqual(zero['TotalBenefit'], 0)


class DirectLoadControlTests(unittest.TestCase):
    def test_coincident_controls_reduce_both_loads_up_to_available_demand(self):
        inputs = dict(origLoad=[10, 10, 10, 3, 10], residenceCount=10,
                      whPercentage=0.5, whRatingkW=2, whDutyCycle=0.2, whControlHours=[0, 2, 3],
                      hvacPercentage=0.5, hvacRatingkW=4, hvacDutyCycle=0.2, hvacControlHours=[1, 2, 3])
        self.assertEqual(dr.DLC(inputs)['modLoad'], [8, 6, 4, 0, 10])
        self.assertEqual(inputs['origLoad'], [10, 10, 10, 3, 10])
