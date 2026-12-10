import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import pulp

from omf.models import vbatDispatch as vbat


class DispatchTests(unittest.TestCase):
    def test_infeasible_dispatch_does_not_return_variable_values(self):
        inputs = dict(capacitance=2, resistance=2, set_random_numbers='Yes', random_seed_PuLP='1')
        with patch.object(pulp.LpProblem, 'solve', return_value=pulp.LpStatusInfeasible):
            with self.assertRaisesRegex(RuntimeError, 'Infeasible'):
                vbat.pulpFunc(inputs, [10] * 8760, [1] * 8760, [1] * 8760, [2] * 8760, [(0, 8760)])

    def dispatch(self, load, power, **options):
        inputs = dict(load_type='1', number_devices='1', unitDeviceCost='0', unitUpkeepCost='0',
                      projectionLength='1', discountRate='0', demandCurveDataFileName='load.csv',
                      temperatureCurveDataFileName='temp.csv', energyRateCurveDataFileName='energy.csv',
                      monthlyDemandChargesDataFileName='charges.csv')
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'load.csv').write_text('\n'.join(map(str, load)))
            Path(folder, 'temp.csv').write_text('25\n' * 8760)
            Path(folder, 'energy.csv').write_text('0\n' * 8760)
            Path(folder, 'charges.csv').write_text('5\n' * 12)
            with patch.object(vbat, 'pyVbat', return_value=([2] * 8760,) * 3), \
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

    def test_no_negative_demand_charge_for_net_exports(self):
        load = [-2] * 8760
        load[744] = 3
        out, _ = self.dispatch(load, [1] + [0] * 8759)
        self.assertEqual(out['energyMonthly'][0], -1488)
        self.assertEqual(out['demandCharge'][:2], [0, 15])
        self.assertEqual(out['demandChargeAdjusted'][:2], [0, 15])
