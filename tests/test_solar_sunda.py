import json
import unittest
from unittest.mock import patch

import pandas as pd

from omf.models import solarFinancial as solar


class UtilityScaleSolarTests(unittest.TestCase):
    def run_plant(self, watts=200000, unclipped=None, **overrides):
        # Keep the web form's financing defaults and use a deterministic year of generation.
        with patch.object(solar.__neoMetaModel__, 'new', side_effect=lambda path, data: data):
            inputs = solar.new(None, mode='sunda', systemSize='1500.5', inverterSize='1000',
                               nonInverterEfficiency='80')
        inputs.update(overrides)
        if inputs['modelType'] == 'solarSunda':
            del inputs['mode'], inputs['systemSize']
        hourly = pd.DataFrame(0.0, index=range(8760), columns=['gh', 'poa', 'tamb', 'tcell', 'wspd'])
        hourly['ac'] = watts
        if unclipped is not None:
            hourly['ac_unclipped'] = unclipped
        with patch.object(solar, '_pvwatts', return_value=({}, hourly)) as pv:
            result = solar.work(None, inputs)
        self.design = pv.call_args.args[1]
        json.dumps(result, allow_nan=False)
        return result

    def test_array_size_and_losses_reach_generation_and_installed_cost(self):
        out = self.run_plant()
        self.assertEqual(self.design['systemSize'], 1500.5)
        self.assertEqual(self.design['losses'], 20)
        self.assertEqual(out['arraySizeDC'], 1500.5)
        costs = dict(out['costsPieChart'])
        self.assertAlmostEqual(costs['PV Modules'], 1500500 * 0.70 * 1.02)
        self.assertAlmostEqual(sum(costs.values()), out['totalCost'])
        self.assertAlmostEqual(out['costWdc'], out['totalCost'] / 1500500)
        self.assertAlmostEqual(out['capFactor'], 20)

    def test_legacy_sunda_without_size_keeps_previous_array(self):
        out = self.run_plant(modelType='solarSunda')
        self.assertEqual(out['arraySizeDC'], 750)
        self.assertEqual(self.design['systemSize'], 750)

    def test_generation_uses_inverter_output(self):
        out = self.run_plant(watts=1000000, unclipped=1250000)
        self.assertAlmostEqual(out['percentClipped'], 20)
        self.assertEqual(out['oneYearGenerationWh'], 1000000 * 8760)
        self.assertAlmostEqual(out['capFactor'], 100)

    def test_community_solar_cost_discounts_the_first_payment_once(self):
        out = self.run_plant(discRate='5', degradation='0')
        discounted_mwh = sum(1752 / 1.05**year for year in range(1, 26))
        panels = 1500500 / 305
        self.assertAlmostEqual(out['costPanelDirect'] * panels, out['levelCostDirect'] * discounted_mwh)

    def test_distribution_and_land_are_costs(self):
        base = self.run_plant()
        adder = self.run_plant(distAdder='10')
        lease = self.run_plant(landOwnership='Leased')
        for key in ('Direct', 'NCREB', 'TaxLease', 'TaxEquity', 'PPA'):
            name = 'levelCost' + key
            with self.subTest(option=key):
                self.assertAlmostEqual(adder[name] - base[name], 10)
                expected = 0 if key == 'PPA' else lease['levelCostDirect'] - base['levelCostDirect']
                self.assertAlmostEqual(lease[name] - base[name], expected)
        self.assertGreater(lease['levelCostDirect'], base['levelCostDirect'])

    def test_zero_rates_and_bounded_investor_return(self):
        at_zero = self.run_plant(taxEquityReturn='0', taxLeaseRate='0')
        higher = self.run_plant(taxLeaseRate='2.61')
        self.assertGreater(at_zero['taxEquityPpaRate'], 0)
        self.assertGreater(higher['taxEquityPpaRate'], at_zero['taxEquityPpaRate'])
        self.assertGreater(higher['levelCostTaxLease'], at_zero['levelCostTaxLease'])
        unavailable = self.run_plant(watts=10)
        for key in ('taxEquityPpaRate', 'levelCostTaxEquity', 'costPanelTaxEquity', 'cost10WPanelTaxEquity'):
            self.assertIsNone(unavailable[key])
        self.assertIn(['Tax Equity Flip', None], unavailable['LevelizedCosts'])
        self.assertGreater(unavailable['levelCostDirect'], 0)

    def test_no_generation_has_no_meaningful_levelized_cost(self):
        with self.assertRaisesRegex(ValueError, 'generation'):
            self.run_plant(watts=0)

    def test_invalid_inputs_fail_with_the_field_name(self):
        for key, value, label in [('systemSize', '0', 'System Size'), ('taxLeaseRate', '-97.39', 'Lease Buyback'),
                                  ('nonInverterEfficiency', '101', 'Non-Inverter Efficiency')]:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, label):
                self.run_plant(**{key: value})

    def test_ncreb_reimbursement_follows_the_actual_bond_balance(self):
        # Without discounting the lifetime credit is 70% of the loan's
        # interest scaled from the borrowing rate to the Treasury rate.
        inputs = dict(discRate='0', loanRate='0', degradation='0')
        base = self.run_plant(NCREBRate='0', **inputs)
        self.assertAlmostEqual(base['levelCostNCREB'], base['levelCostDirect'])
        out = self.run_plant(NCREBRate='4.06', **inputs)
        principal = out['totalCost']
        r = 1.1 * .0406 / 2
        payment = principal * r / (1 - (1 + r)**-44)
        interest = 44 * payment - principal
        net_interest = interest * (1 - .70 / 1.1)
        self.assertAlmostEqual((out['levelCostNCREB'] - out['levelCostDirect']) * 25 * 1752,
                               net_interest)
