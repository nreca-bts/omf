import math
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from omf.models import derInterconnection
from omf.solvers import opendss
from omf.solvers.opendss import gldToDss


class ConvertedDemandTests(unittest.TestCase):
    def solve(self, site, values=None):
        tree = {'1': dict(object='meter', name='source', phases='ABCN',
                          nominal_voltage=7200, bustype='SWING'), '2': site}
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'demand.dss'
            gldToDss.gldTreeToDss(tree, path, values=values)
            cwd = os.getcwd()
            try:
                opendss.runDSS(str(path), strict=True)
                return complex(*opendss.dss.Circuit.TotalPower()) * -1000
            finally:
                opendss.dss.Basic.DataPath(cwd)
                os.chdir(cwd)

    def test_scalar_components_and_snapshot_values_follow_assignment_order(self):
        site = dict(object='load', name='site', phases='ABCN', parent='source',
                    constant_power_A='120+40j', constant_power_A_real='2 kW',
                    constant_power_B_reac='1.5 kvar', constant_power_B_real='scale*10000')
        self.assertAlmostEqual(self.solve(site, {'scale': 1}), 12000 + 1540j, delta=.01)
        override = {'scale': 1, 'site.constant_power_A': 900 + 55j, 'site.constant_power_B_real': 300}
        self.assertAlmostEqual(self.solve(site, override), 1200 + 1555j, delta=.01)
        self.assertEqual(site['constant_power_A_real'], '2 kW')

    def test_mixed_connections_are_additional_to_the_phase_zip_load(self):
        site = dict(object='load', name='site', phases='ABCN', parent='source',
                    base_power_A=5000, power_fraction_A=1, power_pf_A=1,
                    constant_power_A='700+100j', constant_power_AN='1000+0j',
                    constant_power_AB='500+100j')
        self.assertAlmostEqual(self.solve(site), 6500 + 100j, delta=.01)
        with patch.object(derInterconnection.random, 'triangular', return_value=0) as draw:
            minimum = derInterconnection._minimumLoadValues({'2': site})
        draw.assert_called_once()
        self.assertAlmostEqual(self.solve(site, minimum), (6500 + 100j) / 3, delta=.01)

    def test_explicit_delta_and_default_delta_both_contribute(self):
        site = dict(object='load', name='site', phases='ABCD', parent='source',
                    constant_power_A='400+70j', constant_power_AB='900+30j',
                    constant_power_BC='700+15j')
        self.assertAlmostEqual(self.solve(site), 2000 + 115j, delta=.01)
        # A constant-power solve can still agree when the exported kV is
        # wrong. Check nominal magnitudes for both delta and wye terminals.
        mixed = dict(site, phases='ABCN', constant_current_CA='1+0j', constant_impedance_BC='5184+0j')
        for load in (site, mixed):
            parts = gldToDss._loads(load, load, 7200, 0)
            self.assertIn('AB', {part[1] for part in parts})
            for _, terminal, model, power, kv in parts:
                with self.subTest(terminal=terminal, model=model):
                    self.assertAlmostEqual(kv, 7.2 if len(terminal) == 1 else 7.2 * math.sqrt(3))
                    if model == 5:
                        self.assertAlmostEqual(abs(power), 7200 * math.sqrt(3))
                    elif model == 2:
                        self.assertAlmostEqual(power, 30000)

    def test_minimum_load_scales_current_and_inverse_impedance_components(self):
        site = dict(object='load', name='site', phases='ABCN', parent='source',
                    constant_current_A_real=1, constant_impedance_B_real=5184)
        # 1 A at 7200 V plus 7200^2 / 5184 W.
        self.assertAlmostEqual(self.solve(site), 17200, delta=.01)
        with patch.object(derInterconnection.random, 'triangular', return_value=0):
            minimum = derInterconnection._minimumLoadValues({'2': site})
        self.assertAlmostEqual(self.solve(site, minimum), 17200 / 3, delta=.01)

    def test_triplex_override_replaces_both_components_without_changing_leg_load(self):
        for kind, prop in [('triplex_node', 'power_'), ('triplex_load', 'constant_power_')]:
            with self.subTest(kind=kind):
                site = dict(object=kind, name='split', phases='AS', nominal_voltage=120)
                site.update({prop + '12_real': 6000, prop + '12_reac': 300, prop + '1_real': 1200})
                tree = {'1': site}

                def demand():
                    prepared = gldToDss._prepare(tree, {})['split']
                    return sum(row[3] for row in gldToDss._loads(prepared, prepared, 120, 0))

                self.assertEqual(demand(), 7200 + 300j)
                derInterconnection._applyLoadFile(tree, '1,3000+50j')
                self.assertEqual(demand(), 4200 + 50j)
