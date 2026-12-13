"""Exercise outage screening with the actual OpenDSS solver and OMD conversion."""

import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from omf.models import newResDist
from omf.solvers import opendss


class OutageTests(unittest.TestCase):
    def screen(self, properties, edits):
        text = f"""clear
new circuit.example bus1=source basekv=4.16 pu=1
new line.branch bus1=source bus2=b phases=3 {properties}
new load.house bus1=b kv=4.16 kw=10 pf=.95
{edits}
makebuslist
setkvbase bus=source kvll=4.16
solve
"""
        converter = opendss.dssConvert
        tree = converter.dssToTree(text, is_path=False)
        feeder = json.dumps({'tree': converter.evilDssTreeToGldTree(tree)})
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'sample.omd').write_text(feeder)
            (folder / 'events.csv').write_text(
                'component_name,component_type,cause_of_outage\nLine.Branch,line,tree\n')
            result = newResDist.work(folder, dict(
                feederName1='sample', outageDataFileName='events.csv',
                undergroundLineCost=15, vegetationClearanceCost=5, recloserCost=10000))
            self.assertTrue(result['outageSolved'])
            self.assertEqual((folder / 'sample.omd').read_text(), feeder)
            self.assertNotIn('enabled=no', (folder / 'circuit.dss').read_text())
            self.assertGreater((folder / 'voltages.csv').stat().st_size, 0)
            dss = opendss.dss
            dss.Lines.Name('branch')
            self.assertFalse(dss.CktElement.Enabled())
            dss.Circuit.SetActiveBus('source')
            self.assertAlmostEqual(dss.Bus.puVmagAngle()[0], 1.0, places=5)
            costs = result['mitigation_costs']
            return costs['length_ft'], {item['mitigation_id']: item['cost'] for item in costs['items']}

    def test_overrides_in_command_order(self):
        for enable in ('edit line.branch enabled=yes', 'enable line.branch'):
            with self.subTest(enable=enable):
                length, costs = self.screen('length=100 units=ft',
                    'edit line.branch length=1 units=mi\nedit line.branch length=.5\n' + enable)
                self.assertEqual(length, 2640)
                self.assertEqual(costs, dict(undergrounding=39600, vegetation_clearance=13200, recloser=10000))

    def test_implicit_defaults_do_not_establish_a_physical_length(self):
        for properties in ('length=100', 'units=mi'):
            with self.subTest(properties=properties):
                length, costs = self.screen(properties, 'edit line.branch enabled=yes')
                self.assertIsNone(length)
                self.assertEqual(costs, dict(undergrounding=None, vegetation_clearance=None, recloser=10000))


class OutageExampleTests(unittest.TestCase):
    def test_default_outage_interrupts_the_downstream_bus_and_preserves_the_feeder(self):
        with TemporaryDirectory() as tmp:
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
        with TemporaryDirectory() as tmp:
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
