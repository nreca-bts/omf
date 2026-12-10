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
