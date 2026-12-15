import json
import unittest
from unittest.mock import patch

import pandas as pd

from omf.models import solarFinancial as solar


class SolarCashFlowTests(unittest.TestCase):
    def setUp(self):
        # A 2 kW available peak is clipped to 1 kW for one hour each day.
        index = pd.date_range('2019-01-01 00:30', periods=8760, freq='h')
        self.hourly = pd.DataFrame({'ac': (index.hour == 23) * 2000.0}, index=index)
        self.inputs = dict(modelType='solarFinancial', inverterSize='1', acWiring='100', simStartDate='2024-12-31',
                           simLength='1', simLengthUnits='days', lifeSpan='2', degradation='10',
                           retailCost='1', installCost='500', omCost='10', discountRate='5',
                           srecCashFlow='100, 25.50, 999')

    def simulate(self, **options):
        with patch.object(solar, '_pvwatts', return_value=({}, self.hourly)) as pv:
            result = solar.work(None, dict(self.inputs, **options))
        self.design = pv.call_args.args[1]
        json.dumps(result, allow_nan=False)
        return result

    def test_annual_results_use_delivered_energy_independent_of_chart_window(self):
        daily = self.simulate()
        self.assertEqual(daily['InvClipped'], [1000 / 24])
        self.assertEqual(daily['percentClipped'], 50)
        self.assertEqual(daily['oneYearGenerationWh'], 365000)
        self.assertEqual(daily['monthlyGeneration'][1], ['Feb', 28000])
        self.assertEqual(sum(value for month, value in daily['monthlyGeneration']), 365000)
        self.assertIn([23, 11, 1000], daily['seasonalPerformance'])
        self.assertIn([0, 11, 0], daily['seasonalPerformance'])
        minutes = self.simulate(simLengthUnits='minutes', simLength='1441')
        self.assertEqual(minutes['InvClipped'][-61:], [1000] * 60 + [0])
        self.assertEqual(minutes['timeStamps'][-1], '2025-01-01 00:00:00 UTC')
        self.assertEqual(minutes['netCashFlow'], daily['netCashFlow'])

    def test_purchase_precedes_operating_cash_and_degradation(self):
        result = self.simulate()
        self.assertEqual(result['lifeGenerationWh'], 365000 + 328500)
        self.assertEqual(result['lifeGenerationDollars'], [0, 365, 328.5])
        self.assertEqual(result['srecCashFlow'], [0, 100, 25.5])
        self.assertEqual(result['netCashFlow'], [-500, 455, 344])
        self.assertEqual(result['cumCashFlow'], [-500, -45, 299])
        self.assertAlmostEqual(result['ROI'], 299 / 520)
        self.assertAlmostEqual(result['NPV'], -500 + 455 / 1.05 + 344 / 1.05**2)
        factor = 1 + result['IRR']
        self.assertAlmostEqual(-500 + 455 / factor + 344 / factor**2, 0)

    def test_wiring_and_downtime_reduce_even_clipped_output(self):
        result = self.simulate(acWiring='90', sysAvail='80', simLengthUnits='hours', simLength='24')
        self.assertAlmostEqual(self.design['losses'], 100 * (1 - .98 * .995 * .98 * .95))
        self.assertAlmostEqual(result['InvClipped'][23], 720)
        self.assertAlmostEqual(result['powerOutputAc'][23], 1440)
        self.assertAlmostEqual(result['percentClipped'], 50)
        self.assertAlmostEqual(result['oneYearGenerationWh'], 365 * 720)
        self.assertAlmostEqual(result['lifeGenerationDollars'][1], 365 * .72)
        self.assertEqual(self.simulate(sysAvail='0')['oneYearGenerationWh'], 0)

    def test_no_cost_or_no_return_is_json_safe(self):
        result = self.simulate(installCost='0', omCost='0', srecCashFlow='')
        self.assertEqual(result['srecCashFlow'], [0, 0, 0])
        self.assertIsNone(result['ROI'])
        self.assertIsNone(result['IRR'])
        self.hourly['ac'] = 0.0
        dark = self.simulate(srecCashFlow='')
        self.assertEqual(dark['percentClipped'], 0)
        self.assertEqual(dark['ROI'], -1)
        self.assertIsNone(dark['IRR'])

    def test_nonuniform_credits_can_produce_multiple_returns(self):
        result = self.simulate(retailCost='0', installCost='100', omCost='132', srecCashFlow='362')
        self.assertEqual(result['netCashFlow'], [-100, 230, -132])
        self.assertAlmostEqual(result['IRR'], .1)  # legacy single-rate output
        self.assertEqual(len(result['irrRates']), 2)
        for actual, expected in zip(result['irrRates'], [.1, .2]):
            self.assertAlmostEqual(actual, expected)
            self.assertAlmostEqual(-100 + 230 / (1 + actual) - 132 / (1 + actual)**2, 0)

    def test_repeated_irr_is_one_rate(self):
        result = self.simulate(retailCost='0', installCost='100', omCost='121', srecCashFlow='341')
        self.assertEqual(result['netCashFlow'], [-100, 220, -121])
        self.assertEqual(len(result['irrRates']), 1)
        self.assertAlmostEqual(result['IRR'], .1)

    def test_irregular_credits_with_a_single_break_even_rate(self):
        # NPV = -100 * (1 - 1/(1+r))**4 touches zero only at r = 0.
        result = self.simulate(lifeSpan='4', retailCost='0', installCost='100', omCost='600',
                               srecCashFlow='1000,0,1000,500')
        self.assertEqual(result['netCashFlow'], [-100, 400, -600, 400, -100])
        self.assertEqual(result['irrRates'], [0])
        self.assertEqual(result['IRR'], 0)

    def test_tiny_final_revenues_do_not_overflow_negative_irr(self):
        # First year pays half the purchase and remaining sales decay geometrically.
        result = self.simulate(lifeSpan='99', installCost='730', omCost='0',
                               degradation='99.99', srecCashFlow='')
        self.assertEqual(len(result['irrRates']), 1)
        self.assertAlmostEqual(result['IRR'], -.4999)

    def test_negative_and_positive_returns_are_both_reported(self):
        result = self.simulate(retailCost='0', installCost='100', omCost='60', srecCashFlow='230')
        self.assertEqual(result['netCashFlow'], [-100, 170, -60])
        self.assertEqual(len(result['irrRates']), 2)
        self.assertAlmostEqual(result['irrRates'][0], -.5)
        self.assertAlmostEqual(result['IRR'], .2)
