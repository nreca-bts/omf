import unittest

import numpy as np
import pandas as pd

from omf.solvers.mohca_cl import sandia_TCHC as thermal


class ThermalCapacityTests(unittest.TestCase):
    def setUp(self):
        self.mapping = pd.DataFrame({'busname': ['a', 'b'], 'Transformer Index': [1, 1]})
        rng = np.random.default_rng(10)
        self.currents = rng.uniform(1, 20, (2, 2, 24))
        self.impedances = [.1 + .2j, .2 + .1j]
        self.readings = []
        for bus, z, (ip, iq) in zip('ab', self.impedances, self.currents):
            volts = 120 - z.real * ip - z.imag * iq
            self.readings.append(pd.DataFrame(dict(
                busname=bus, datetime=pd.date_range('2024-01-01', periods=24, freq='h'),
                v_reading=volts, kw_reading=volts * ip / 1000, kvar_reading=volts * iq / 1000)))

    def test_customer_sums_follow_timestamps_not_csv_row_order(self):
        a, b = self.readings
        results = thermal.get_est_xfmr_measurements(pd.concat([a, b.iloc[::-1]]), self.mapping)
        for quantity in ['kw_reading', 'kvar_reading']:
            np.testing.assert_allclose(results[quantity], a[quantity] + b[quantity])
        # A missing and duplicated reading can leave the same row count.
        with self.assertRaisesRegex(ValueError, 'timestamp'):
            thermal.get_est_xfmr_measurements(pd.concat([a, b.iloc[1:], b.tail(1)]), self.mapping)

    def test_inductive_load_voltage_drop_is_added_back_at_the_transformer(self):
        results = thermal.get_est_xfmr_measurements(pd.concat(self.readings), self.mapping)
        # The linear fit recovers the impedances simulated in setUp.
        # The reconstructed upstream voltage has a 120 V real component.
        estimates = [np.hypot(120, z.imag * ip - z.real * iq)
                     for z, (ip, iq) in zip(self.impedances, self.currents)]
        np.testing.assert_allclose(results.v_reading, np.mean(estimates, axis=0))

    def test_exact_fit_votes_do_not_default_to_first_catalog_entry(self):
        info = pd.DataFrame({'Transformer Index': [1, 2], 'nearby_idx': [[2], [1]]})
        # A zero measured drop estimates zero impedance at both sites.
        data = pd.concat([part.assign(v_reading=120, **{'Transformer Index': i})
                          for i, part in enumerate(self.readings, 1)])
        lookup = pd.DataFrame({'kVA': [5, 100], 'R_ohms_LV': [.5, .01], 'X_ohms_LV': [.5, .01]})
        estimates = thermal.get_xfmr_sizes(info, data, lookup)
        self.assertEqual(estimates.kVA_estimated.tolist(), [100, 100])
        self.assertEqual(estimates.conf_score.tolist(), [1, 1])

    def test_no_usable_peer_does_not_imply_first_catalog_rating(self):
        data = self.readings[0].assign(**{'Transformer Index': 1})
        peer = self.readings[1].assign(**{'Transformer Index': 2, 'kw_reading': -1})
        for neighbors in [[], [2]]:
            info = pd.DataFrame({'Transformer Index': [1], 'nearby_idx': [neighbors]})
            estimates = thermal.get_xfmr_sizes(info, pd.concat([data, peer]), thermal.init_xf_lookup())
            result = thermal.get_customer_tchc(self.mapping, data, info.join(estimates), 1.2, False, .9)
            self.assertTrue(result[['Transformer kVA', 'TCHC (kW)']].isna().all().all())

    def test_no_forward_flow_marks_the_group_unknown_but_keeps_its_neighbors(self):
        a, b = self.readings
        reverse = pd.concat([a, b]).assign(kw_reading=-1)
        other = a.assign(busname='c')
        mapping = pd.DataFrame({'busname': ['a', 'b', 'c'], 'Transformer Index': [1, 1, 2]})
        data = thermal.get_est_xfmr_measurements(pd.concat([reverse, other]), mapping)
        self.assertTrue(data.loc[data['Transformer Index'] == 1, 'v_reading'].isna().all())
        np.testing.assert_allclose(data.loc[data['Transformer Index'] == 2, 'v_reading'], a.v_reading)
        info = pd.DataFrame({'Transformer Index': [1, 2], 'nearby_idx': [[2], [1]]})
        ratings = thermal.get_xfmr_sizes(info, data, thermal.init_xf_lookup())
        self.assertTrue(ratings.kVA_estimated.isna().all())

    def test_thermal_limit_distinguishes_missing_readings_from_actual_overloads(self):
        info = pd.DataFrame({'Transformer Index': [1], 'kVA_estimated': [10], 'conf_score': [1]})
        for pf in (1, .8, -.8):
            data = self.readings[0].assign(**{'Transformer Index': 1, 'kw_reading': 2., 'kvar_reading': 3.})
            output = thermal.get_customer_tchc(self.mapping, data, info, 1, False, pf)
            kw = output['TCHC (kW)'].iloc[0]
            kvar = kw * np.tan(np.arccos(pf))
            self.assertAlmostEqual(np.hypot(2 - kw, 3 - kvar), 10)
            data.loc[10, 'kvar_reading'] = np.nan
            output = thermal.get_customer_tchc(self.mapping, data, info, 1, False, pf)
            self.assertTrue(output['TCHC (kW)'].isna().all())
            data.loc[10, 'kvar_reading'] = 30
            output = thermal.get_customer_tchc(self.mapping, data, info, 1, False, pf)
            self.assertTrue(output['TCHC (kW)'].eq(0).all())

    def test_voltage_dropouts_are_excluded_from_both_impedance_fits(self):
        a, b = self.readings
        a.loc[3, 'v_reading'] = 0
        b.loc[4, 'v_reading'] = np.nan
        data = thermal.get_est_xfmr_measurements(pd.concat([a, b]), self.mapping)
        self.assertEqual(data.index[data.v_reading.isna()].tolist(), [3, 4])
        data = pd.concat([data, b.assign(**{'Transformer Index': 2})])
        info = pd.DataFrame({'Transformer Index': [1, 2], 'nearby_idx': [[2], [1]]})
        ratings = thermal.get_xfmr_sizes(info, data, thermal.init_xf_lookup())
        self.assertTrue(ratings.kVA_estimated.notna().all())
