import csv
import json
import tempfile
import unittest
from pathlib import Path

from omf.models import newResDist


class OutageExampleTests(unittest.TestCase):
    def test_default_outage_interrupts_the_downstream_bus_and_preserves_the_feeder(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp, 'example')
            self.assertTrue(newResDist.new(folder))
            inputs = json.loads((folder / 'allInputData.json').read_text())
            feeder = folder / (inputs['feederName1'] + '.omd')
            original = feeder.read_bytes()
            result = newResDist.work(folder, inputs)
            self.assertTrue(result['outageSolved'])
            self.assertEqual(result['component'], 'l_1002_1004')
            self.assertEqual(result['mitigation_costs']['length_ft'], 638)
            with (folder / 'voltages.csv').open(newline='') as f:
                buses = {row['Bus'].lower(): row for row in csv.DictReader(f, skipinitialspace=True)}
            for phase in (1, 2, 3):
                self.assertGreater(float(buses['bus1002'][f'pu{phase}']), 0.9)
                self.assertAlmostEqual(float(buses['bus1004'][f'pu{phase}']), 0)
            self.assertEqual(feeder.read_bytes(), original)

    def test_saved_study_uses_its_own_first_row_even_when_the_example_is_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp, 'saved')
            self.assertTrue(newResDist.new(folder))
            inputs = json.loads((folder / 'allInputData.json').read_text())
            inputs['outageDataFileName'] = 'input_previousOutageData.csv'
            outage = folder / inputs['outageDataFileName']
            rows = ('component_name,component_type,cause_of_outage\n'
                    'line_20549,overhead_line,tree\nl_1002_1004,overhead_line,tree\n')
            outage.write_text(rows)
            result = newResDist.work(folder, inputs)
            self.assertEqual(result['component'], 'line_20549')
            self.assertFalse(result['outageSolved'])
            self.assertFalse((folder / 'voltages.csv').exists())
            self.assertEqual(outage.read_text(), rows)
