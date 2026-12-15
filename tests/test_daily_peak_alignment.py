import tempfile
import unittest
from unittest.mock import patch

from omf.solvers.forecast import nextDayPeakKatrinaForecast


class DailyPeakAlignmentTests(unittest.TestCase):
    def test_forecast_size_and_actual_refer_to_the_same_day(self):
        rows = [[100 + day - abs(hour - 16), day] for day in range(6) for hour in range(24)]
        # A perfect size predictor should have no residual on any day.
        with tempfile.TemporaryDirectory() as folder, patch(
            "sklearn.model_selection.cross_val_predict", side_effect=lambda model, X, y, cv: y.to_numpy()
        ):
            times, sizes, actual_times, actual = nextDayPeakKatrinaForecast(
                rows, "2024-02-28", folder, {}, returnActuals=True
            )
        self.assertEqual(sizes, [101, 102, 103, 104, 105])
        self.assertEqual(actual, sizes)
        self.assertEqual(times, actual_times)
        self.assertEqual(times[0], "2024-02-29T16:00:00")
        self.assertEqual(times[-1], "2024-03-04T16:00:00")
