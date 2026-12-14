"""Current modules serve historical study data without installing historical Python imports."""
from importlib.util import find_spec
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from werkzeug.exceptions import BadRequest

from omf import models, web
from omf.models import __neoMetaModel__ as lifecycle, solarEngineering


class ModelResolutionTests(unittest.TestCase):
    def test_saved_types_resolve_without_import_aliases(self):
        for saved, current in (
                ('faultAnalysis', 'voltageDrop'), ('cvrStatic', 'cvrDynamic'),
                ('solarSunda', 'solarFinancial'), ('storageArbitrage', 'storagePeakShave'),
                ('storageDeferral', 'storagePeakShave'), ('forecastTool', 'forecastLoad'),
                ('microgridControl', 'restoration'), ('derConsumer', 'derUtilityCost'),
                ('vbatStacked', 'vbatDispatch'), ('gridlabMulti', 'solarEngineering')):
            with self.subTest(saved=saved):
                self.assertIsNone(find_spec('omf.models.' + saved))
                self.assertFalse(hasattr(models, saved))
                self.assertNotIn(saved, models.MODELS)
                model = models.get_model(current)
                self.assertIs(model, models.MODELS[current])
                self.assertIs(models.get_model(saved), model)
                self.assertIs(web._get_model_module(saved), model)
                with tempfile.TemporaryDirectory() as tmp:
                    inputs = Path(tmp, 'allInputData.json')
                    data = {'modelType': saved}
                    inputs.write_text(json.dumps(data))
                    page = model.renderTemplate(tmp)
                    self.assertIn(f'name="modelType" value="{current}"', page)
                    self.assertEqual(json.loads(inputs.read_text()), data)
                guide = saved if saved == 'gridlabMulti' else current
                self.assertEqual(web._normalize_doc_path('Models-~-' + saved + '.md'),
                                 'Models-~-' + guide + '.md')

    def test_unknown_or_non_model_values_are_not_dispatched(self):
        for value in (None, {}, [], '', 'missing', 'MODELS', 'get_model', '__neoMetaModel__', 'omf.models.voltageDrop'):
            with self.subTest(value=value):
                self.assertIsNone(models.get_model(value))
                self.assertIsNone(models.get_constructor(value))
                with self.assertRaises(BadRequest):
                    web._get_model_module(value)

    def test_worker_uses_host_and_preserves_saved_mode_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, 'allInputData.json')
            path.write_text('{"modelType":"cvrStatic"}')
            with patch.object(models.cvrDynamic, 'work', return_value={'ok': True}) as solve:
                lifecycle.heavyProcessing(tmp, test_mode=True)
            self.assertEqual(solve.call_args.args[1]['modelType'], 'cvrStatic')
            self.assertEqual(json.loads(path.read_text())['modelType'], 'cvrStatic')
            output = json.loads(Path(tmp, 'allOutputData.json').read_text())
            self.assertTrue(output['ok'])
            self.assertIn('pythonHash', output)
            self.assertIn('htmlHash', output)

    def test_old_creation_run_and_cancel_forms_use_comparison_host(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(web, 'path_manager', web.PathManager(tmp)):
            account = Path(tmp, 'data/User/member.json')
            account.parent.mkdir(parents=True)
            account.write_text('{"username":"member"}')
            client = web.app.test_client()
            with client.session_transaction() as session:
                session.update(_user_id='member', _csrf_token='form-test')
            headers = {'Origin': 'http://localhost:5001', 'X-CSRFToken': 'form-test'}
            response = client.post('/newModel/gridlabMulti/variants', headers=headers)
            self.assertEqual(response.status_code, 302)
            study = Path(tmp, 'data/Model/member/variants')
            path = study / 'allInputData.json'
            created = json.loads(path.read_text())
            self.assertEqual((created['modelType'], created['mode']), ('solarEngineering', 'comparison'))
            self.assertIn('feederName2', created)
            # A saved study and an old browser tab have the former name and no explicit mode.
            created['modelType'] = 'gridlabMulti'
            del created['mode']
            path.write_text(json.dumps(created))
            page = client.get(response.location)
            self.assertEqual(page.status_code, 200)
            self.assertIn(b'name="modelType" value="solarEngineering"', page.data)
            self.assertIn(b'value="comparison" selected', page.data)
            form = dict(created, modelName='variants', user='member')
            with patch.object(solarEngineering, 'run') as run, patch.object(web.time, 'sleep'):
                self.assertEqual(client.post('/runModel/', data=form, headers=headers).status_code, 302)
                run.assert_called_once_with(str(study))
            with patch.object(solarEngineering, 'cancel') as cancel:
                self.assertEqual(client.post('/cancelModel/', data=form, headers=headers).status_code, 302)
                cancel.assert_called_once_with(str(study))
