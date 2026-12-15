import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from werkzeug.datastructures import FileStorage
from werkzeug.test import encode_multipart

from omf import web
from omf.models import restoration

HEADERS = {'Origin': 'http://localhost:5001'}


class RequestSizeLimitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / 'data/User').mkdir(parents=True)
        owner = {'username': 'owner'}
        web.set_user_password_digest(owner, 'right password')
        (root / 'data/User/owner.json').write_text(json.dumps(owner))
        self.model = root / 'data/Model/owner/study'
        self.model.mkdir(parents=True)
        (self.model / 'allInputData.json').write_text('{"modelType": "restoration"}')
        patchers = (patch.object(web, 'path_manager', web.PathManager(tmp.name)), patch.object(web, '_omfDir', tmp.name),
            patch.object(web, '_send_email'))
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = web.app.test_client()
        with self.client.session_transaction() as session:
            session['_csrf_token'] = 'test-token'

    def log_in(self):
        with self.client.session_transaction() as session:
            session['_user_id'] = 'owner'

    def test_anonymous_request_over_its_limit_is_refused_before_the_form_is_read(self):
        form = {'_csrf_token': 'test-token', 'username': 'owner', 'password': 'x' * web.ANONYMOUS_MAX_CONTENT_LENGTH}
        with patch.object(web.app.request_class, '_load_form_data', side_effect=AssertionError('the form was read')):
            page = self.client.post('/login', data=form, headers=HEADERS)
            ajax = self.client.post('/login', data=form, headers={**HEADERS, 'X-Requested-With': 'XMLHttpRequest'})
        self.assertEqual((page.status_code, page.mimetype), (413, 'text/plain'))
        self.assertIn(b'too large', page.data)
        self.assertIn(b'1 MB', page.data)
        self.assertEqual(ajax.status_code, 413)
        self.assertIn('1 MB', ajax.get_json()['error'])

    def test_anonymous_chunked_request_is_refused_before_the_form_is_read(self):
        # A chunked body declares no length, so even a small one could be any size.
        form = {'_csrf_token': 'test-token', 'username': 'owner', 'password': 'right password'}
        chunked = {'wsgi.input_terminated': True, 'HTTP_TRANSFER_ENCODING': 'chunked'}
        with patch.object(web.app.request_class, '_load_form_data', side_effect=AssertionError('the form was read')):
            response = self.client.post('/login', data=form, headers=HEADERS, environ_overrides=chunked)
        self.assertEqual(response.status_code, 413)

    def test_login_still_works(self):
        form = {'_csrf_token': 'test-token', 'username': 'owner', 'password': 'right password'}
        self.assertEqual(self.client.post('/login', data=form, headers=HEADERS).status_code, 302)
        with self.client.session_transaction() as session:
            self.assertEqual(session.get('_user_id'), 'owner')

    def test_logged_in_upload_over_the_anonymous_limit_reaches_the_route(self):
        self.log_in()
        upload = b'{"loads": "' + b'x' * web.ANONYMOUS_MAX_CONTENT_LENGTH + b'"}'
        # Encode in memory: the test client spools a body this large to a temporary file it never closes.
        boundary, body = encode_multipart({
            '_csrf_token': 'test-token', 'modelType': 'restoration', 'user': 'owner', 'modelName': 'study',
            'loadPriorityDataFileName': 'input_loadPriority.json',
            'input_loadPriority.json': FileStorage(BytesIO(upload), 'priorities.json'),
        })
        with patch.object(restoration, 'run') as run:
            response = self.client.post('/runModel/', data=body, content_type=f'multipart/form-data; boundary={boundary}', headers=HEADERS)
        self.assertEqual(response.status_code, 302)
        run.assert_called_once()
        self.assertEqual((self.model / 'input_loadPriority.json').read_bytes(), upload)

    def test_request_over_the_total_limit_is_refused(self):
        self.log_in()
        limit = web.app.config['MAX_CONTENT_LENGTH']
        self.assertIsNotNone(limit)
        # Declare a body just over the limit; the refusal must come before anything reads it.
        with patch.object(restoration, 'run') as run:
            response = self.client.post('/runModel/', input_stream=BytesIO(), content_type='multipart/form-data; boundary=x',
                environ_overrides={'CONTENT_LENGTH': str(limit + 1)}, headers={**HEADERS, 'X-CSRFToken': 'test-token'})
        self.assertEqual(response.status_code, 413)
        self.assertIn(f'{limit // 2 ** 20} MB'.encode(), response.data)
        run.assert_not_called()
