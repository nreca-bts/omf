"""Check comparison assembly with small, deterministic GridLAB-D recorder outputs."""
import json
import shutil
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from omf.models import solarEngineering


class SolarComparisonResultsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.model = Path(tmp.name) / "comparison"
        self.assertTrue(solarEngineering.newComparison(str(self.model)))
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
        with patch.object(solarEngineering.gridlabd, "runInFilesystem", side_effect=self.recorders):
            solarEngineering.runForeground(self.model, test_mode=True)
        out = json.loads(self.results.read_text())
        self.assertEqual(out["numOfFeeders"], 2)
        v = out["feeder_" + self.first]["allMeterVoltages"]
        self.assertEqual(v["triplexMeterCount"], 3)
        self.assertEqual(v["stdDevPos"], [124])
        self.assertEqual(v["stdDevNeg"], [116])
        self.assertEqual(out["feeder_" + self.second]["billing"]["watts"], [1300])

    def test_charts_keep_each_feeders_actual_first_sample(self):
        def staggered(tree, attachments, keepFiles, workDir):
            raw = self.recorders(tree, attachments, keepFiles, workDir)
            stamp = raw['SwingKids_1.csv']['# timestamp']
            if Path(workDir).name == self.first:
                stamp[0] = '2012-04-01 00:00:00 PDT'
                raw['Climate_station.csv'] = {'# timestamp': stamp, 'rainfall': [0], 'wind_speed': [1],
                    'temperature': [40], 'snowdepth': [0], 'solar_direct': [0]}
            return raw

        with patch.object(solarEngineering.gridlabd, 'runInFilesystem', side_effect=staggered):
            result = solarEngineering.work(self.model, json.loads(self.inputs.read_text()))
        self.assertEqual(result['feeder_' + self.first]['chartStart'], '2012-04-01 00:00:00 PDT')
        self.assertEqual(result['feeder_' + self.second]['chartStart'], '2012-04-01 01:00:00 PDT')
        self.assertEqual(result['climateStart'], '2012-04-01 00:00:00 PDT')

    def test_single_meter_has_zero_voltage_spread(self):
        def one_meter(*args, **kwargs):
            raw = self.recorders(*args, **kwargs)
            raw['VoltageJiggle.csv'] = {'# timestamp': raw['SwingKids_1.csv']['# timestamp'],
                'min(voltage_12.mag)': [241], 'mean(voltage_12.mag)': [241],
                'max(voltage_12.mag)': [241], 'std(voltage_12.mag)': ['-nan']}
            return raw

        with patch.object(solarEngineering.gridlabd, 'runInFilesystem', side_effect=one_meter):
            report = solarEngineering.work(self.model, json.loads(self.inputs.read_text()))
        voltage = report['feeder_' + self.first]['allMeterVoltages']
        self.assertEqual(voltage['StdDev'], [0])
        self.assertEqual(voltage['stdDevNeg'], [120.5])

    @unittest.skipUnless(shutil.which('gridlabd'), 'Requires GridLAB-D')
    def test_reversing_a_numbered_line_preserves_import_and_losses(self):
        tree = {
            1: dict(clock='clock', timezone='PST+8PDT'), 2: dict(module='tape'),
            3: dict(module='powerflow', solver_method='NR'),
            4: dict(object='node:4', name='source', bustype='SWING', phases='ABCN', nominal_voltage='7200'),
            5: dict(object='node', name='site', phases='ABCN', nominal_voltage='7200'),
            6: dict(object='overhead_line:6', name='supply', phases='ABC', length='5280', configuration='cfg'),
            7: dict(object='line_configuration', name='cfg', z11='1+0j', z22='1+0j', z33='1+0j'),
            8: dict(object='load', name='work', parent='site', phases='ABCN',
                    nominal_voltage='7200', constant_power_A='100000+0j'),
        }
        for name, start, end in [(self.first, 'node:4', 'site'), (self.second, 'site', 'node:4')]:
            tree[6].update({'from': start, 'to': end})
            (self.model / (name + '.omd')).write_text(json.dumps({'tree': tree}))
        inputs = dict(json.loads(self.inputs.read_text()), simLength='3')
        result = solarEngineering.work(self.model, inputs)
        self.assertFalse(result['failures'])
        for name in (self.first, self.second):
            record = result['feeder_' + name]
            self.assertTrue(record['billing']['watts'])
            for power, loss in zip(record['billing']['watts'], record['Consumption']['Losses']):
                self.assertGreater(loss, 190)
                self.assertAlmostEqual(power - loss, 100000, delta=1)

    def test_only_current_results_survive_partial_failure_and_retry(self):
        archive = self.model / "archive"
        archive.mkdir()
        (archive / "allOutputData.json").write_text("{}")
        broken = self.model / "broken.omd"
        broken.write_text("invalid")
        with patch.object(solarEngineering.gridlabd, "runInFilesystem", side_effect=self.recorders):
            solarEngineering.runForeground(self.model)
            out = json.loads(self.results.read_text())
            self.assertEqual(out["numOfFeeders"], 2)
            self.assertIn("feeder_broken", out["failures"])
            self.assertTrue((archive / "allOutputData.json").exists())
            broken.unlink()
            with patch.object(solarEngineering.gridlabd, "runInFilesystem", return_value={"stderr": "FATAL failed solve"}):
                solarEngineering.runForeground(self.model)
            self.assertFalse(self.results.exists())
            self.assertIn("FATAL failed solve", json.loads(self.inputs.read_text())["stderr"])
            solarEngineering.runForeground(self.model)
            self.assertNotIn("stderr", json.loads(self.inputs.read_text()))
            self.assertEqual(json.loads(self.results.read_text())["failures"], {})

    def test_incompatible_and_malformed_feeders_do_not_stop_valid_studies(self):
        (self.model / "other.omd").write_text('{"syntax":"DSS","tree":{}}')
        (self.model / "invalid.omd").write_text('{"tree":null}')
        with patch.object(solarEngineering.gridlabd, "runInFilesystem", side_effect=self.recorders) as solver:
            solarEngineering.runForeground(self.model, test_mode=True)
        out = json.loads(self.results.read_text())
        self.assertEqual(solver.call_count, 2)
        self.assertEqual(out["numOfFeeders"], 2)
        self.assertIn("OpenDSS", out["failures"]["feeder_other"]["stderr"])
        self.assertIn("feeder tree", out["failures"]["feeder_invalid"]["stderr"])

    def test_notification_failure_preserves_results(self):
        with patch.object(solarEngineering.gridlabd, "runInFilesystem", side_effect=self.recorders), \
                patch.object(solarEngineering.web, "_send_email", side_effect=OSError("offline")) as notify:
            solarEngineering.runForeground(self.model, recipient="owner@example.invalid")
        notify.assert_called_once()
        self.assertEqual(json.loads(self.results.read_text())["numOfFeeders"], 2)
