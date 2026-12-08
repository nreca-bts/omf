import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf import omfDir, web


class InlineProcess:
    '''Run a background job in the test process, so the test can check the files it leaves.'''
    def __init__(self, target, args=()):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


class BackgroundJobTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / 'data/User').mkdir(parents=True)
        (self.root / 'data/User/owner.json').write_text('{"username":"owner"}')
        self.model = self.root / 'data/Model/owner/tx'
        self.model.mkdir(parents=True)
        (self.model / 'allInputData.json').write_text('{"modelType":"transmission","networkName1":"case9"}')
        shutil.copy(Path(omfDir) / 'static/testFiles/case9.omt', self.model / 'case9.omt')
        self.original = (self.model / 'case9.omt').read_bytes()
        for patcher in (patch.object(web, 'path_manager', web.PathManager(temporary.name)),
                patch.object(web, '_send_email'), patch.object(web, 'Process', InlineProcess)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = web.app.test_client()
        with self.client.session_transaction() as session:
            session['_user_id'] = 'owner'
            session['_csrf_token'] = 'test-token'

    def post(self, url, data):
        headers = {'Origin': 'http://localhost:5001', 'X-CSRFToken': 'test-token'}
        return self.client.post(url, data=data, headers=headers)

    def anonymize(self, **options):
        response = self.post('/anonymizeTran/owner/case9', dict(modelName='tx', **options))
        self.assertEqual(response.status_code, 200)
        return self.client.get('/checkAnonymizeTran/owner/tx').get_json()

    def test_failed_anonymization_reports_the_error_and_finishes(self):
        with self.assertLogs(web.app.logger, 'ERROR'):
            status = self.anonymize(addNoise='on', noisePerc='abc')
        self.assertEqual(status, {'error': 'anonymizeError'})
        self.assertFalse((self.model / 'TPPID.txt').exists())
        self.assertEqual((self.model / 'case9.omt').read_bytes(), self.original)

    def test_anonymization_clears_an_earlier_failure(self):
        (self.model / 'gridError.txt').write_text('anonymizeError')
        with patch.object(web.anonymization.random, 'randint', return_value=50):
            status = self.anonymize(anonymizeNameOption='pseudonymize')
        self.assertEqual(status, {'exists': False})
        network = json.loads((self.model / 'case9.omt').read_text())
        self.assertEqual(sorted(network['bus'], key=int), [str(n) for n in range(50, 59)])
        self.assertEqual(sorted(p.name for p in self.model.iterdir()), ['allInputData.json', 'case9.omt'])

    def test_leftover_anonymization_pid_does_not_block_the_editor(self):
        # Older versions left TPPID.txt behind after a failure, as does a killed process.
        (self.model / 'TPPID.txt').write_text('7380')
        self.assertEqual(self.client.get('/checkConversion/tx/owner').get_json(), {'exists': False})
        self.assertEqual(self.anonymize(anonymizeNameOption='pseudonymize'), {'exists': False})
        self.assertFalse((self.model / 'TPPID.txt').exists())

    def test_imports_refuse_to_start_while_one_runs(self):
        (self.model / 'ZPID.txt').write_text('WORKING')
        (self.model / 'running.m').write_text('')
        (self.model / 'cim_import_0_running.xml').write_text('')
        before = sorted(p.name for p in self.model.iterdir())
        with patch.object(web, 'Process') as process:
            for url, field in (('/matpowerImport/owner', 'matFile'), ('/cimImport/owner', 'cimFiles')):
                with self.subTest(url=url):
                    response = self.post(url, {'modelName': 'tx', field: (io.BytesIO(b''), 'new.m')})
                    self.assertEqual(response.status_code, 423)
        process.assert_not_called()
        self.assertEqual(sorted(p.name for p in self.model.iterdir()), before)

    def test_duplicate_does_not_copy_run_files(self):
        for name in ('PID.txt', 'PPID.txt', 'ZPID.txt', 'TPPID.txt', 'gridError.txt'):
            (self.model / name).write_text('1234')
        response = self.post('/duplicateModel/owner/tx/', {'newName': 'copy'})
        self.assertEqual(response.status_code, 302)
        copy = self.root / 'data/Model/owner/copy'
        self.assertEqual(sorted(p.name for p in copy.iterdir()), ['allInputData.json', 'case9.omt'])
        self.assertTrue((self.model / 'PID.txt').exists())


class ProductionAppTests(unittest.TestCase):
    def test_webprod_imports_from_the_package(self):
        from omf import webProd
        self.assertIs(webProd.web, web)


if __name__ == '__main__':
    unittest.main()
