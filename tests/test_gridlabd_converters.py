"""Check equipment conversions with small WindMil trees and CYME export tables."""
import unittest

from omf.solvers.gridlabd import milToGridlab as mil


class WindMilTests(unittest.TestCase):
    def test_only_reassign_single_phase_ratings(self):
        tree = {
            '0': dict(object='transformer_configuration', name='bank', power_rating='300'),
            '1': dict(object='transformer', configuration='bank', phases='ABCN'),
            '2': dict(object='transformer_configuration', name='pole', powerA_rating='25'),
            '3': dict(object='transformer', configuration='pole', phases='AS'),
            '4': dict(object='transformer', configuration='pole', phases='BS'),
            '5': dict(object='transformer', configuration='pole', phases='BS'),
        }
        mil.missingPowerFix(tree)
        self.assertEqual(len(tree), 7)
        self.assertEqual(tree['1']['configuration'], 'bank')
        self.assertEqual(tree['2']['powerA_rating'], '25')
        self.assertEqual(tree['3']['configuration'], 'pole')
        self.assertEqual(tree['4']['configuration'], tree['5']['configuration'])
        self.assertEqual(tree['6']['name'], tree['4']['configuration'])
        self.assertEqual(tree['6']['powerB_rating'], '25')
        self.assertNotIn('powerA_rating', tree['6'])
