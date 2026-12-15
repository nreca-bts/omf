import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf import web
from omf.models import restoration


class SavedModelMigrationTests(unittest.TestCase):
    def test_empty_json_upload_survives_first_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            user_dir = root / 'data/User'
            user_dir.mkdir(parents=True)
            (user_dir / 'owner.json').write_text('{"username":"owner"}')
            model = root / 'data/Model/owner/saved'
            model.mkdir(parents=True)
            (model / 'allInputData.json').write_text(json.dumps({
                'modelType': 'microgridControl', 'loadPriorityData': {},
            }))
            client = web.app.test_client()
            with client.session_transaction() as session:
                session['_user_id'] = 'owner'
                session['_csrf_token'] = 'test-token'
            with patch.object(web, 'path_manager', web.PathManager(tmp)), patch.object(restoration, 'run'):
                page = client.get('/model/owner/saved')
                self.assertEqual(page.status_code, 200)
                self.assertIn(b'name="loadPriorityFileName" value="input_loadPriority.json"', page.data)
                response = client.post('/runModel/', data={
                    'modelType': 'restoration', 'user': 'owner', 'modelName': 'saved',
                    'loadPriorityDataFileName': 'input_loadPriority.json',
                }, headers={'Origin': 'http://localhost:5001', 'X-CSRFToken': 'test-token'})
            self.assertEqual(response.status_code, 302)
            self.assertEqual(json.loads((model / 'input_loadPriority.json').read_text()), {})

    def test_replay_uses_uploaded_settings_and_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = root / 'input_settings.json'
            output = root / 'input_output.json'
            settings.write_text('{"settings":1}')
            output.write_text('{"output":2}')
            with patch.object(restoration.PowerModelsONM, 'check_instantiated', side_effect=AssertionError):
                restoration.runMicrogridControlSim(tmp, '0.05', 'input_event.json', None, None, settings, output)
            self.assertEqual((root / 'settings.json').read_bytes(), settings.read_bytes())
            self.assertEqual((root / 'output.json').read_bytes(), output.read_bytes())

    def test_rejects_cached_times_that_disagree_with_hourly_loadshapes(self):
        for hours in ([0], [0, 0.5, 1], [1, 2, 4], [2, 1]):
            with self.subTest(hours=hours), tempfile.TemporaryDirectory() as tmp:
                (Path(tmp) / 'output.json').write_text(json.dumps({
                    'Generator profiles': {}, 'Simulation time steps': hours,
                }))
                with self.assertRaisesRegex(ValueError, 'consecutive hourly'):
                    restoration.graphMicrogrid(tmp, None, None, None, None, {}, {}, {}, set(), {}, {}, {}, 'No')
