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
