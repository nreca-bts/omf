"""Check comparison assembly with small, deterministic GridLAB-D recorder outputs."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from omf.models import gridlabMulti as multi


class GridlabMultiResultsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.model = Path(tmp.name) / "comparison"
        self.assertTrue(multi.new(str(self.model)))
        self.inputs = self.model / "allInputData.json"
        self.results = self.model / "allOutputData.json"
        self.first = "Simple Market System"
        self.second = "Simple Market System Indy Solar"

    def recorders(self, tree, attachments, keepFiles, workDir):
        stamp = ["2012-04-01 01:00:00 PDT"]
        raw = {"SwingKids_1.csv": {"# timestamp": stamp, "sum(power_in.real)": [1300],
                                    "sum(power_in.imag)": [0]}, "stderr": "", "stdout": "ok"}
        if Path(workDir).name == self.first:
            raw["VoltageJiggle.csv"] = {
                "# timestamp": stamp, "min(voltage_12.mag)": [220], "max(voltage_12.mag)": [260],
                "mean(voltage_12.mag)": [240], "std(voltage_12.mag)": [8]}
        return raw

    def test_voltage_statistics_and_optional_recorder(self):
        with patch.object(multi.gridlabd, "runInFilesystem", side_effect=self.recorders):
            multi.runForeground(self.model, test_mode=True)
        out = json.loads(self.results.read_text())
        self.assertEqual(out["numOfFeeders"], 2)
        v = out["feeder_" + self.first]["allMeterVoltages"]
        self.assertEqual(v["triplexMeterCount"], 3)
        self.assertEqual(v["stdDevPos"], [124])
        self.assertEqual(v["stdDevNeg"], [116])
        self.assertEqual(out["feeder_" + self.second]["billing"]["watts"], [1300])

    def test_only_current_results_survive_partial_failure_and_retry(self):
        archive = self.model / "archive"
        archive.mkdir()
        (archive / "allOutputData.json").write_text("{}")
        broken = self.model / "broken.omd"
        broken.write_text("invalid")
        with patch.object(multi.gridlabd, "runInFilesystem", side_effect=self.recorders):
            multi.runForeground(self.model)
            out = json.loads(self.results.read_text())
            self.assertEqual(out["numOfFeeders"], 2)
            self.assertIn("feeder_broken", out["failures"])
            self.assertTrue((archive / "allOutputData.json").exists())
            broken.unlink()
            with patch.object(multi.gridlabd, "runInFilesystem", return_value={"stderr": "FATAL failed solve"}):
                multi.runForeground(self.model)
            self.assertFalse(self.results.exists())
            self.assertIn("FATAL failed solve", json.loads(self.inputs.read_text())["stderr"])
            multi.runForeground(self.model)
            self.assertNotIn("stderr", json.loads(self.inputs.read_text()))
            self.assertEqual(json.loads(self.results.read_text())["failures"], {})

    def test_incompatible_and_malformed_feeders_do_not_stop_valid_studies(self):
        (self.model / "other.omd").write_text('{"syntax":"DSS","tree":{}}')
        (self.model / "invalid.omd").write_text('{"tree":null}')
        with patch.object(multi.gridlabd, "runInFilesystem", side_effect=self.recorders) as solver:
            multi.runForeground(self.model, test_mode=True)
        out = json.loads(self.results.read_text())
        self.assertEqual(solver.call_count, 2)
        self.assertEqual(out["numOfFeeders"], 2)
        self.assertIn("OpenDSS", out["failures"]["feeder_other"]["stderr"])
        self.assertIn("feeder tree", out["failures"]["feeder_invalid"]["stderr"])

    def test_notification_failure_preserves_results(self):
        with patch.object(multi.gridlabd, "runInFilesystem", side_effect=self.recorders), \
                patch.object(multi.web, "_send_email", side_effect=OSError("offline")) as notify:
            multi.runForeground(self.model, recipient="owner@example.invalid")
        notify.assert_called_once()
        self.assertEqual(json.loads(self.results.read_text())["numOfFeeders"], 2)
