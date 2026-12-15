import unittest

import pandas as pd

from omf.models import anomalyDetector


class SaxPatternTests(unittest.TestCase):
    def chart(self, readings, window=3, alphabet=3):
        data = pd.DataFrame({'load': readings, 'temperature': 0})
        options = {'windowSize': str(window), 'alphabetSize': str(alphabet)}
        return anomalyDetector.workSAX('.', options, data)[0]

    def test_complete_windows_include_the_last_start(self):
        bar = self.chart([1, 2, 3])
        self.assertEqual(list(bar.marker.color), [1])
        bar = self.chart([9, 8, 7, 8, 9, 8, 7])
        self.assertEqual(list(bar.x), [0, 1, 2, 3, 4])
        self.assertEqual(list(bar.y), [9, 8, 7, 8, 9])
        self.assertEqual(list(bar.marker.color), [2, 1, 1, 1, 2])

    def test_count_whole_words_and_overlapping_patterns(self):
        counts = anomalyDetector._saxRepeatCounts(['abc', 'acb', 'bac'])
        self.assertEqual(list(counts), [1, 1, 1])
        # Five identical words form four occurrences of the repeated pair.
        bar = self.chart([0] * 7)
        self.assertEqual(list(bar.marker.color), [9, 9, 9, 9, 5])

    def test_invalid_window_or_alphabet(self):
        for window, alphabet in [(0, 3), (4, 3), (3, 2), (3, 21)]:
            with self.assertRaisesRegex(ValueError, 'SAX'):
                self.chart([1, 2, 3], window, alphabet)
