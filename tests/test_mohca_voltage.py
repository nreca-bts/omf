from pathlib import Path
import tempfile
import unittest

import numpy as np
import pandas as pd

from omf.solvers.mohca_cl import sandia


class VoltageCapacityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.times = pd.date_range('2024-01-01', periods=100, freq='h')
        self.kw = np.random.default_rng(10).uniform(1, 4, len(self.times))
        self.day = (self.times.hour >= 9) & (self.times.hour < 15)

    def meter(self, name, kvar):
        # A known voltage response of 1 V/kW and 0.5 V/kvar.
        return pd.DataFrame(dict(busname=name, datetime=self.times, kw_reading=self.kw,
                                 kvar_reading=kvar, v_reading=120 - self.kw - .5 * np.nan_to_num(kvar)))

    def solve(self, frame, der_pf=1):
        source = self.folder / 'input.csv'
        frame.to_csv(source, index=False)
        result = sandia.hosting_cap(source, self.folder / 'out.csv', der_pf=der_pf, load_pf_est=1)
        return result.set_index('busname')['kw_hostable']

    def test_static_pf_does_not_change_the_next_meters_load_estimate(self):
        static = self.meter('static', .75 * self.kw)
        missing = self.meter('missing', np.nan)
        for order in ([static, missing], [missing, static]):
            capacity = self.solve(pd.concat(order))
            for meter in order:
                name = meter.busname.iloc[0]
                self.assertAlmostEqual(capacity[name], 126 - meter.v_reading[self.day].max())

    def test_runs_log_to_independent_model_directories(self):
        for _ in range(2):
            with tempfile.TemporaryDirectory() as model:
                self.folder = Path(model)
                self.solve(self.meter('test', np.nan))
                log = (self.folder / 'mohca_sandia.log').read_text()
                self.assertEqual(log.count('HC calculated for: 1'), 1)

    def test_der_reactive_output_affects_voltage_without_meter_kvar(self):
        frame = self.meter('a', np.nan)
        headroom = 126 - frame.v_reading[self.day].max()
        for pf, kvar_per_kw in ((.8, .75), (-.8, -.75)):
            self.assertAlmostEqual(self.solve(frame, pf)['a'], headroom / (1 + .5 * kvar_per_kw))

    def test_pq_fit_excludes_small_load_steps_even_when_pf_changes(self):
        kvar = np.random.default_rng(30).uniform(.2, 1, len(self.kw))
        frame = self.meter('a', kvar)
        steps = frame.kw_reading.diff().abs()
        # Introduce an unrelated voltage change only on small load steps.
        small = steps <= steps.quantile(.25)
        frame['v_reading'] += (small * frame.kvar_reading.diff().fillna(0)).cumsum()
        self.assertAlmostEqual(self.solve(frame)['a'], 126 - frame.v_reading[self.day].max())

    def test_repaired_integer_voltage_uses_its_correct_base_and_hour(self):
        frame = self.meter('a', np.nan)
        kw = np.random.default_rng(31).integers(3, 10, len(self.kw))
        kw[8:11] = [1, 0, 2]
        frame['kw_reading'] = kw
        frame['v_reading'] = 120 - kw
        # The corrupt reading would select a 240 V base. Its neighbors
        # interpolate to 118.5 V at the first daytime hour.
        frame.loc[9, 'v_reading'] = 181
        self.assertAlmostEqual(self.solve(frame)['a'], 126 - 118.5)

    def test_no_fit_or_daytime_rows_skips_only_the_affected_meter(self):
        unfit = self.meter('unfit', np.nan)
        unfit['kw_reading'] = np.tile([2., 3.], 50)
        unfit['v_reading'] = 120 - unfit.kw_reading
        night = self.meter('night', np.nan).iloc[:8]
        good = self.meter('good', np.nan)
        result = self.solve(pd.concat([unfit, night, good]))
        self.assertEqual(result['unfit'], 'E03')
        self.assertEqual(result['night'], 'E03')
        self.assertAlmostEqual(result['good'], 126 - good.v_reading[self.day].max())

    def test_unity_pf_meter_with_zero_kvar_can_still_fit_voltage(self):
        frame = self.meter('unity', 0)
        self.assertAlmostEqual(self.solve(frame)['unity'], 126 - frame.v_reading[self.day].max())

    def test_first_daytime_sample_can_be_the_limiting_voltage(self):
        # Voltage differences need two samples, but absolute headroom needs one.
        frame = self.meter('a', np.nan).iloc[9:].copy()
        frame.loc[9, ['kw_reading', 'v_reading']] = [0.25, 119.75]
        self.assertAlmostEqual(self.solve(frame)['a'], 126 - 119.75)
