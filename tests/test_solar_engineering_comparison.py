"""Checks for the comparison mode, legacy studies and copying saved designs."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from omf import web
from omf.models import solarEngineering


class SolarComparisonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        users = root / 'data/User'
        users.mkdir(parents=True)
        (users / 'owner.json').write_text('{"username":"owner"}')
        self.model = root / 'data/Model/owner/designs'
        self.assertTrue(solarEngineering.newComparison(self.model))
        self.inputs = self.model / 'allInputData.json'
        self.saved = json.loads(self.inputs.read_text())
        self.circuit = self.model / (self.saved['feederName1'] + '.omd')
        patcher = patch.object(web, 'path_manager', web.PathManager(tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client = web.app.test_client()
        with self.client.session_transaction() as session:
            session.update(_user_id='owner', _csrf_token='token')

    def copy(self):
        return self.client.post('/copyBaselineFeeder/owner/designs',
                                headers={'Origin': 'http://localhost:5001', 'X-CSRFToken': 'token'})

    def test_new_comparison_does_not_reinitialize_saved_designs(self):
        self.circuit.write_text('edited baseline')
        before = self.inputs.read_bytes()
        self.assertFalse(solarEngineering.newComparison(self.model))
        self.assertEqual(self.inputs.read_bytes(), before)
        self.assertEqual(self.circuit.read_text(), 'edited baseline')

    def test_copy_does_not_replace_existing_designs(self):
        before = self.circuit.read_bytes()
        (self.model / 'Design 3.omd').write_text('unrelated')
        one = self.copy().get_json()
        self.assertEqual(one, {'number': 3, 'name': 'Design 4'})
        copy = self.model / 'Design 4.omd'
        self.assertEqual(json.loads(copy.read_text()), json.loads(before))
        copy.write_text('edited')
        two = self.copy().get_json()
        self.assertEqual(two, {'number': 4, 'name': 'Design 5'})
        self.assertEqual(self.circuit.read_bytes(), before)
        self.assertEqual(copy.read_text(), 'edited')
        self.assertEqual((self.model / 'Design 3.omd').read_text(), 'unrelated')
        self.assertEqual(json.loads(self.inputs.read_text()), {
            **self.saved, 'feederName3': 'Design 4', 'feederName4': 'Design 5'})

    def test_reject_busy_stale_and_unrelated_studies(self):
        before = self.inputs.read_bytes()
        worker = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])
        self.addCleanup(worker.wait)
        self.addCleanup(worker.kill)
        for marker, status in [('PPID.txt', 409), ('PID.txt', 409), ('ZPID.txt', 423)]:
            path = self.model / marker
            path.write_text(str(worker.pid))
            self.assertEqual(self.copy().status_code, status)
            path.unlink()
        self.circuit.rename(self.model / 'changed.omd')
        self.assertEqual(self.copy().status_code, 400)
        self.assertEqual(self.inputs.read_bytes(), before)
        self.inputs.write_text(json.dumps(dict(self.saved, modelType='modelSkeleton')))
        self.assertEqual(self.copy().status_code, 400)
        self.assertFalse((self.model / 'Design 3.omd').exists())

    def test_legacy_comparison_and_detail_render_separately(self):
        legacy = dict(self.saved, modelType='gridlabMulti')
        del legacy['mode']
        self.inputs.write_text(json.dumps(legacy))
        page = solarEngineering.renderTemplate(str(self.model), datastoreNames={'currentUser': 'owner'})
        self.assertIn('value="comparison" selected', page)
        self.assertIn('name="modelType" value="solarEngineering"', page)
        self.assertIn('id="copyBaseline"', page)
        self.assertIn('/static/js/gridlabMultiCosts.js', page)
        self.assertNotIn('id="copyBaseline"', solarEngineering.renderTemplate(str(self.model)))
        with patch.object(solarEngineering, '_compareFeeders', return_value='compared'):
            self.assertEqual(solarEngineering.work(self.model, legacy), 'compared')
        legacy['mode'] = 'detail'
        with patch.object(solarEngineering, '_detail', return_value='detail'):
            self.assertEqual(solarEngineering.work(self.model, legacy), 'detail')
        self.inputs.write_text(json.dumps(legacy))
        page = solarEngineering.renderTemplate(str(self.model))
        self.assertIn('value="detail" selected', page)
        self.assertNotIn('/static/js/gridlabMultiCosts.js', page)

    @unittest.skipUnless(shutil.which('gridlabd'), 'Requires GridLAB-D')
    def test_original_comparison_with_real_recorders(self):
        legacy = dict(self.saved, modelType='gridlabMulti')
        del legacy['mode']
        self.inputs.write_text(json.dumps(legacy))
        solarEngineering.runForeground(self.model, test_mode=True)
        report = json.loads((self.model / 'allOutputData.json').read_text())
        self.assertEqual(report['numOfFeeders'], 2)
        self.assertEqual(report['failures'], {})
        for name in (legacy['feederName1'], legacy['feederName2']):
            result = report['feeder_' + name]
            self.assertEqual(result['billing']['watts'], result['Consumption']['Power'])
            self.assertEqual(result['billing']['stamps'], report['timeStamps'])
        self.assertGreater(max(report['feeder_' + legacy['feederName2']]['Consumption']['DG']), 0)
        self.assertIn('Cost Benefit Analysis', solarEngineering.renderTemplate(str(self.model)))
