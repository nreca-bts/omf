"""Exercise file-wide outage screening in the Iowa example."""
import csv
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from omf.models import newResDist as model


class OutageHistoryTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name, "model")
        self.assertTrue(model.new(self.folder))
        self.inputs = json.loads((self.folder / "allInputData.json").read_text())
        self.history = self.folder / self.inputs["outageDataFileName"]
        self.archive = self.folder / "outage_cases.zip"

    def test_independent_cases_repeated_line_and_critical_loads(self):
        model.__neoMetaModel__.heavyProcessing(str(self.folder), test_mode=True)
        output = json.loads((self.folder / "allOutputData.json").read_text())
        self.assertEqual((output["solvedEvents"], output["solvedLines"]), (3, 2))
        first, second, repeat = output["outages"]
        self.assertEqual(first["interruptedCritical"], ["load_1004", "load_1005"])
        self.assertEqual(second["interruptedCritical"], ["load_1005"])
        self.assertEqual(repeat["case"], first["case"])
        self.assertEqual(first["interruptedLoads"], second["interruptedLoads"] + 1)
        self.assertNotEqual(first["mitigation_costs"]["items"], repeat["mitigation_costs"]["items"])
        with ZipFile(self.archive) as cases:
            self.assertEqual(len(cases.namelist()), 4)
            rows = csv.DictReader(io.StringIO(cases.read("case_2/voltages.csv").decode()), skipinitialspace=True)
            voltages = {row["Bus"].lower(): float(row["pu1"]) for row in rows}
            self.assertGreater(voltages["bus1004"], .9)
            self.assertEqual(voltages["bus1005"], 0)
        page = model.template.render(allInputDataDict=self.inputs, allOutputDataDict=output, modelStatus="finished")
        self.assertIn("case_2", page)
        self.assertIn("squirrel", page)

    def test_unmatched_first_row_retained_and_archive_replaced(self):
        header = "component_name,component_type,cause_of_outage\n"
        self.history.write_text(header + "other,transformer,tree\nLine.L_1004_1005,line,wind\n")
        output = model.work(self.folder, self.inputs)
        self.assertEqual(output["solvedEvents"], 1)
        self.assertFalse(output["outageSolved"])
        self.assertFalse((self.folder / "voltages.csv").exists())
        with ZipFile(self.archive) as cases:
            self.assertIn("case_2/voltages.csv", cases.namelist())
        self.history.write_text(header + "other,transformer,tree\n")
        self.assertEqual(model.work(self.folder, self.inputs)["solvedEvents"], 0)
        self.assertFalse(self.archive.exists())

    def test_invalid_later_row_identified(self):
        with self.history.open("a") as stream:
            stream.write("4,,line,tree\n")
        with self.assertRaisesRegex(ValueError, "row 5"):
            model.work(self.folder, self.inputs)
