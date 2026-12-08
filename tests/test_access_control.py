import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf import web
from omf.models import __neoMetaModel__, voltageDrop

HEADERS = {'Origin': 'http://localhost:5001', 'X-CSRFToken': 'test-token'}
VIEWERS = ['first-test-user', 'second-test-user']


class AccessControlTests(unittest.TestCase):
    '''Sharing a model read-only lists its viewers in the model and the model in each viewer's account.'''

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.data = Path(temporary.name) / 'data'
        (self.data / 'User').mkdir(parents=True)
        for name in ['admin', 'test', *VIEWERS]:
            (self.data / 'User' / f'{name}.json').write_text(json.dumps({'username': name}))
        for patcher in (patch.object(web, 'path_manager', web.PathManager(temporary.name)),
                        patch.object(web, '_send_email')):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.owner = self.login('test')
        for model_type, name in [('voltageDrop', 'test_voltageDrop'), ('cvrDynamic', 'test_cvrDyn')]:
            response = self.owner.post(f'/newModel/{model_type}/{name}', headers=HEADERS)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.headers['Location'], f'/model/test/{name}')

    @staticmethod
    def login(username):
        client = web.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = username
            session['_csrf_token'] = 'test-token'
        return client

    def share(self, model_name, emails, client=None, headers=HEADERS):
        return (client or self.owner).post('/shareModel', data={
            'user': 'test', 'modelName': model_name, 'email': emails,
        }, headers=headers)

    def read(self, path):
        return json.loads((self.data / path).read_text())

    def viewers(self, model_name, owner='test'):
        return self.read(f'Model/{owner}/{model_name}/allInputData.json').get('viewers')

    def assert_viewers_see(self, readonly_models):
        for name in VIEWERS:
            self.assertEqual(self.read(f'User/{name}.json').get('readonly_models'), readonly_models)

    def test_login_needs_the_right_password(self):
        user = {'username': 'first-test-user'}
        web.set_user_password_digest(user, 'right-password')
        (self.data / 'User/first-test-user.json').write_text(json.dumps(user))
        client = web.app.test_client()
        with client.session_transaction() as session:
            session['_csrf_token'] = 'test-token'
        # /login reads accounts from omf/data itself rather than through path_manager.
        with patch.object(web, '_omfDir', str(self.data.parent)):
            for password, user_id in [('wrong-password', None), ('right-password', 'first-test-user')]:
                response = client.post('/login', data={'username': 'first-test-user', 'password': password}, headers=HEADERS)
                self.assertEqual(response.headers['Location'], '/')
                with client.session_transaction() as session:
                    self.assertEqual(session.get('_user_id'), user_id)

    def test_sharing_twice_lists_each_viewer_once(self):
        for _ in range(2):
            self.assertEqual(self.share('test_voltageDrop', VIEWERS).status_code, 200)
            self.assertEqual(sorted(self.viewers('test_voltageDrop')), VIEWERS)
            self.assert_viewers_see({'test': ['test_voltageDrop']})

    def test_unsharing_one_model_keeps_the_other_shared(self):
        for model_name in ['test_voltageDrop', 'test_cvrDyn']:
            self.share(model_name, VIEWERS)
        self.assertEqual(self.share('test_cvrDyn', []).status_code, 200)
        self.assertEqual(sorted(self.viewers('test_voltageDrop')), VIEWERS)
        self.assertIsNone(self.viewers('test_cvrDyn'))
        self.assert_viewers_see({'test': ['test_voltageDrop']})

    def test_deleting_a_shared_model_removes_it_from_its_viewers(self):
        for model_name in ['test_voltageDrop', 'test_cvrDyn']:
            self.share(model_name, VIEWERS)
        self.owner.post('/delete/Model/test/test_voltageDrop', headers=HEADERS)
        self.assertFalse((self.data / 'Model/test/test_voltageDrop').exists())
        self.assert_viewers_see({'test': ['test_cvrDyn']})

    def test_refuses_unknown_users_the_admin_and_the_owner(self):
        for emails in (['nonexistent-user'], ['admin'], ['test'], [*VIEWERS, 'nonexistent-user']):
            with self.subTest(emails=emails):
                self.assertEqual(self.share('test_voltageDrop', emails).status_code, 400)
                self.assertIsNone(self.viewers('test_voltageDrop'))
                for name in ['admin', 'test', *VIEWERS]:
                    self.assertIsNone(self.read(f'User/{name}.json').get('readonly_models'))
                self.assertFalse((self.data / 'User/nonexistent-user.json').exists())

    def test_running_a_shared_model_keeps_its_viewers(self):
        self.share('test_voltageDrop', VIEWERS)
        form = self.read('Model/test/test_voltageDrop/allInputData.json')
        form.update(user='test', modelName='test_voltageDrop')
        # Run in this process and skip the simulation, so the run has rewritten allInputData.json by now.
        with patch.object(voltageDrop, 'run', __neoMetaModel__.runForeground), \
                patch.object(voltageDrop, 'work', return_value={}):
            response = self.owner.post('/runModel/', data=form, headers=HEADERS)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers['Location'], '/model/test/test_voltageDrop')
        self.assertEqual(__neoMetaModel__.getStatus(self.data / 'Model/test/test_voltageDrop'), 'finished')
        self.assertEqual(sorted(self.viewers('test_voltageDrop')), VIEWERS)
        self.assert_viewers_see({'test': ['test_voltageDrop']})

    def test_cannot_share_a_running_model(self):
        pid_file = self.data / 'Model/test/test_voltageDrop/PPID.txt'
        pid_file.write_text('-999')
        self.assertEqual(self.share('test_voltageDrop', VIEWERS).status_code, 409)
        self.assertTrue(pid_file.exists())
        self.assertIsNone(self.viewers('test_voltageDrop'))
        self.assert_viewers_see(None)

    def test_owner_can_remove_a_viewer_whose_account_was_deleted(self):
        self.share('test_voltageDrop', VIEWERS)
        (self.data / 'User/first-test-user.json').unlink()
        self.assertEqual(self.share('test_voltageDrop', ['second-test-user']).status_code, 200)
        self.assertEqual(self.viewers('test_voltageDrop'), ['second-test-user'])

    def test_only_the_models_viewers_can_open_or_duplicate_it(self):
        viewer, other = self.login('first-test-user'), self.login('second-test-user')
        self.share('test_voltageDrop', ['first-test-user'])
        self.assertEqual(viewer.get('/model/test/test_voltageDrop').status_code, 200)
        self.assertEqual(other.get('/model/test/test_voltageDrop').headers.get('Location'), '/')
        refused = other.post('/duplicateModel/test/test_voltageDrop/', data={'newName': 'copy'}, headers=HEADERS)
        self.assertEqual(refused.headers.get('Location'), '/')
        self.assertFalse((self.data / 'Model/second-test-user').exists())
        self.share('test_voltageDrop', [])
        self.assertEqual(viewer.get('/model/test/test_voltageDrop').headers.get('Location'), '/')

    def test_viewer_can_duplicate_but_not_share_the_model(self):
        self.share('test_voltageDrop', VIEWERS)
        viewer = self.login('first-test-user')
        response = viewer.post('/duplicateModel/test/test_voltageDrop/', data={'newName': 'copy'}, headers=HEADERS)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers['Location'], '/model/first-test-user/copy')
        self.assertIsNone(self.viewers('copy', owner='first-test-user'))
        refused = self.share('test_voltageDrop', ['second-test-user'], client=viewer)
        self.assertEqual(refused.headers['Location'], '/')
        self.assertEqual(sorted(self.viewers('test_voltageDrop')), VIEWERS)

    def test_sharing_needs_an_allowed_origin_and_the_csrf_token(self):
        for headers in ({'X-CSRFToken': 'test-token'}, {**HEADERS, 'Origin': 'https://example.com'},
                        {'Origin': 'http://localhost:5001'}, {**HEADERS, 'X-CSRFToken': 'wrong-token'}):
            with self.subTest(headers=headers):
                self.assertEqual(self.share('test_voltageDrop', VIEWERS, headers=headers).status_code, 403)
        self.assertIsNone(self.viewers('test_voltageDrop'))
        self.assert_viewers_see(None)
