import unittest

from omf.models import resilientCommunity


class ResilientCommunityPowerTests(unittest.TestCase):
    def test_power_factor_and_explicit_kvar_describe_the_same_load(self):
        for pf, kvar in ((0.8, 6), (-0.8, -6)):
            for load in (dict(kw=8, kvar=kvar), dict(kw=8, pf=pf), dict(kva=10, pf=pf)):
                with self.subTest(load=load):
                    self.assertEqual(resilientCommunity.getPowerMeasures(load), (8, kvar, 10))

    def test_leading_load_still_counts_toward_population_served(self):
        _, _, kva = resilientCommunity.getPowerMeasures(dict(kw='8', pf='-0.8'))
        loads = {'load.a': {'kva': kva, 'distance_from_source': 1}}
        census = {'block': {'avg_hh_occupants': 2, 'OIP Score': .5, 'OIP Index': 1}}
        resilientCommunity.addBgInfoToLoads(loads, census, {'load.a': 'block'}, 2)
        self.assertEqual(loads['load.a']['base crit score'], 10)
        self.assertEqual(loads['load.a']['locational crit score'], 5)
