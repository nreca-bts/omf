"""Iowa PINN meter alignment and selector validation before training."""
import csv
import tempfile
import unittest
from pathlib import Path

import numpy as np

from omf.solvers.mohca_cl import ISU_PINNbasedHCA as isu, iastate


class IowaMeterTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.source = Path(folder.name, 'caller input.csv')
        self.output = Path(folder.name, 'caller output.csv')
        self.rows = [
            ['001', '2019-01-01 01:00:00+00:00', 124, 4, 0.4],
            ['1', '2019-01-01 00:00:00+00:00', 121, 1, 0.1],
            ['NA', '2019-01-01 00:00:00+00:00', 122, 2, 0.2],
            ['001', '2019-01-01 00:00:00+00:00', 123, 3, 0.3],
            ['1', '2019-01-01 01:00:00+00:00', 125, 5, 0.5],
            ['NA', '2019-01-01 01:00:00+00:00', 126, 6, 0.6],
        ]

    def write(self, rows):
        with self.source.open('w', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['busname', 'datetime', 'v_reading', 'kw_reading', 'kvar_reading'])
            writer.writerows(rows)

    def test_permutations_keep_literal_names_and_aligned_measurements(self):
        for rows in (self.rows, self.rows[::-1]):
            with self.subTest(first=rows[0]):
                self.write(rows)
                original, names, pq, v = isu._meter_panel(str(self.source))
                self.assertEqual(names, ['1', 'NA', '001'])
                np.testing.assert_array_equal(pq, [[1, 2, 3, .1, .2, .3], [5, 6, 4, .5, .6, .4]])
                np.testing.assert_array_equal(v, [[121, 122, 123], [125, 126, 124]])
                self.assertEqual(list(isu._selected_columns(0, original, names)), [0, 1, 2])
                self.assertEqual(isu._selected_columns(['001', '1'], original, names), [2, 0])
                self.assertEqual(isu._selected_columns([0], original, names), [names.index(rows[0][0])])

    def test_invalid_panel_fails_before_writing(self):
        duplicate = ['001', '2019-01-01 02:00:00+01:00', 124, 4, 0.4]
        for rows, reason in ((self.rows + [duplicate], 'Duplicate'), (self.rows[1:], 'Incomplete')):
            with self.subTest(reason=reason):
                self.write(rows)
                with self.assertRaisesRegex(ValueError, reason):
                    iastate(self.source, self.output)
                self.assertFalse(self.output.exists())
        for column, value in ((0, ' '), (1, 'invalid'), (2, 'inf'), (3, ''), (4, 'NaN')):
            with self.subTest(column=column):
                row = self.rows[0].copy()
                row[column] = value
                self.write([row, *self.rows[1:]])
                with self.assertRaises(ValueError):
                    iastate(str(self.source), str(self.output))
                self.assertFalse(self.output.exists())

    def test_invalid_or_repeated_selector_fails_before_writing(self):
        self.write(self.rows)
        for selection in ([], [-1], [3], [True], ['01'], [1, 1], [0, '001'], False, '001'):
            with self.subTest(selection=selection):
                with self.assertRaises(ValueError):
                    isu.PINN_HC(self.source, self.output, selection)
                self.assertFalse(self.output.exists())
