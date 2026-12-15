import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf import web


class DeleteUserTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name, 'data')
        (self.data / 'User').mkdir(parents=True)
        for name in ('admin', 'public', 'alice@example.com', 'bob@example.com'):
            (self.data / 'User' / f'{name}.json').write_text(f'{{"username": "{name}"}}')
            (self.data / 'Model' / name / 'study').mkdir(parents=True)
            (self.data / 'Model' / name / 'study' / 'allInputData.json').write_text('{}')
        for patcher in (patch.object(web, 'path_manager', web.PathManager(tmp.name)), patch.object(web, '_send_email')):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.before = self.files()

    def files(self):
        return sorted(str(p.relative_to(self.data)) for p in self.data.rglob('*'))

    def delete(self, caller='admin', **form):
        client = web.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = caller
            session['_csrf_token'] = 'test-token'
        return client.post('/deleteUser', data=form, headers={'Origin': 'http://localhost:5001', 'X-CSRFToken': 'test-token'})

    def test_deletes_the_user_file_and_models(self):
        response = self.delete(username='alice@example.com')
        self.assertEqual((response.status_code, response.data), (200, b'Success'))
        self.assertEqual(self.files(), [f for f in self.before if 'alice@example.com' not in f])

    def test_failed_model_cleanup_keeps_the_account_for_retry(self):
        with patch.object(web.shutil, 'rmtree', side_effect=PermissionError('read only')), \
                self.assertLogs(web.app.logger, 'ERROR'):
            response = self.delete(username='alice@example.com')
        self.assertEqual(response.status_code, 500)
        self.assertEqual(self.files(), self.before)
        self.assertEqual(self.delete(username='alice@example.com').data, b'Success')

    def test_failed_account_removal_can_be_retried(self):
        with patch.object(web.os, 'remove', side_effect=PermissionError('read only')), \
                self.assertLogs(web.app.logger, 'ERROR'):
            response = self.delete(username='alice@example.com')
        self.assertEqual(response.status_code, 500)
        self.assertIn(b'account could not be deleted', response.data)
        self.assertTrue((self.data / 'User/alice@example.com.json').is_file())
        self.assertFalse((self.data / 'Model/alice@example.com').exists())
        self.assertEqual(self.delete(username='alice@example.com').data, b'Success')

    def test_trailing_dot_is_invalid_even_for_an_existing_user_file(self):
        (self.data / 'User/alice@example.com..json').write_text('{}')
        before = self.files()
        self.assertEqual(self.delete(username='alice@example.com.').status_code, 400)
        self.assertIsNone(web._account_name('alice@example.com.'))
        self.assertEqual(self.files(), before)

    def test_refuses_a_name_stored_as_another_account(self):
        # The file layer drops characters it cannot store and trims whitespace, so each name would reach another account.
        for name in (' admin', 'admin\n', 'adm|in', 'admin\x00', 'adminé', 'alice@example.com '):
            with self.subTest(name=name):
                self.assertEqual(self.delete(username=name).status_code, 400)
                self.assertEqual(self.files(), self.before)

    def test_refuses_protected_accounts_in_any_case(self):
        # Case-insensitive filesystems store Admin as admin.
        for name in ('admin', 'Admin', 'PUBLIC'):
            with self.subTest(name=name):
                self.assertEqual(self.delete(username=name).status_code, 400)
                self.assertEqual(self.files(), self.before)

    def test_missing_name_deletes_nothing(self):
        for form in ({}, {'username': ''}):
            with self.subTest(form=form):
                self.assertEqual(self.delete(**form).status_code, 400)
                self.assertEqual(self.files(), self.before)

    def test_unknown_user_deletes_nothing(self):
        (self.data / 'Model' / 'carol@example.com').mkdir()
        before = self.files()
        self.assertEqual(self.delete(username='carol@example.com').status_code, 404)
        self.assertEqual(self.files(), before)

    def test_only_the_admin_may_delete_users(self):
        response = self.delete(caller='alice@example.com', username='bob@example.com')
        self.assertEqual(response.status_code, 403)
        self.assertNotEqual(response.data, b'Success')
        self.assertEqual(self.files(), self.before)
