import io
import json
import os
import shutil
import tempfile
import threading
import time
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


def lock_is_held(directory):
    '''Whether someone else holds the model's submission lock, as a second request would see it.'''
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        web.fcntl.flock(fd, web.fcntl.LOCK_EX | web.fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    else:
        web.fcntl.flock(fd, web.fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


class StudyTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / 'data/User').mkdir(parents=True)
        (self.root / 'data/User/owner.json').write_text('{"username":"owner"}')
        (self.root / 'data/User/viewer.json').write_text('{"username":"viewer"}')
        self.model = self.root / 'data/Model/owner/tx'
        self.model.mkdir(parents=True)
        self.inputs = self.model / 'allInputData.json'
        self.inputs.write_text('{"modelType":"transmission","networkName1":"case9"}')
        shutil.copy(Path(omfDir) / 'static/examples/transmission/case9.omt', self.model / 'case9.omt')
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


@unittest.skipIf(os.name == 'nt', 'The submission lock is a lock file on Windows.')
class SubmissionLockTests(StudyTestCase):
    def test_guarded_saves_hold_the_lock_until_they_have_written(self):
        seen = []
        write = web._write_to_input
        def record(*args):
            seen.append(lock_is_held(self.model))
            return write(*args)
        with patch.object(web, '_write_to_input', record):
            response = self.post('/saveNetwork/owner/tx/case9/1', {'networkObjectJson': '{"bus":{}}'})
        self.assertEqual(response.data, b'Success')
        self.assertEqual(seen, [True])
        self.assertFalse(lock_is_held(self.model))

    def test_share_holds_the_lock_while_it_saves_the_viewers(self):
        seen = []
        grant = web._grant_viewership
        def record(*args):
            seen.append((lock_is_held(self.model), json.loads(self.inputs.read_text()).get('viewers')))
            return grant(*args)
        with patch.object(web, '_grant_viewership', record):
            response = self.post('/shareModel', {'user': 'owner', 'modelName': 'tx', 'email': 'viewer'})
        self.assertEqual(response.get_json(), ['viewer'])
        self.assertEqual(seen, [(True, ['viewer'])])

    def test_import_reserves_its_marker_under_the_lock(self):
        seen = []
        touch = Path.touch
        def record(path, *args, **kwargs):
            if path.name == 'ZPID.txt':
                seen.append(lock_is_held(self.model))
            return touch(path, *args, **kwargs)
        with patch.object(Path, 'touch', record), patch.object(web, 'Process'):
            response = self.post('/matpowerImport/owner', {'modelName': 'tx', 'networkNameM': 'west',
                'matFile': (io.BytesIO(b'case data'), 'west.m')})
        self.assertEqual(response.data, b'Success')
        self.assertEqual(seen, [True])
        # The route releases the lock once the marker exists. The marker keeps the reservation.
        self.assertFalse(lock_is_held(self.model))
        self.assertTrue((self.model / 'ZPID.txt').exists())

    def test_delete_removes_the_model_under_the_lock(self):
        seen = []
        remove = shutil.rmtree
        def record(path, *args, **kwargs):
            seen.append(lock_is_held(path))
            return remove(path, *args, **kwargs)
        with patch.object(web.shutil, 'rmtree', record):
            self.assertEqual(self.post('/delete/Model/owner/tx', {}).status_code, 302)
        self.assertEqual(seen, [True])
        self.assertFalse(self.model.exists())

    def test_a_save_waits_for_a_brief_hold_instead_of_failing(self):
        holding, release = threading.Event(), threading.Event()
        def hold():
            with web._submission_lock(self.model) as available:
                self.assertTrue(available)
                holding.set()
                release.wait(10)
        thread = threading.Thread(target=hold)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(release.set)
        holding.wait(10)
        threading.Timer(0.3, release.set).start()
        started = time.monotonic()
        response = self.post('/saveNetwork/owner/tx/case9/1', {'networkObjectJson': '{"bus":{}}'})
        self.assertEqual(response.data, b'Success')
        self.assertGreaterEqual(time.monotonic() - started, 0.25)

    def test_a_second_run_submission_is_refused_at_once(self):
        with web._submission_lock(self.model) as available:
            self.assertTrue(available)
            with patch.object(web.models.transmission, 'run') as start, patch.object(web.time, 'sleep'):
                started = time.monotonic()
                response = self.post('/runModel/', {'user': 'owner', 'modelName': 'tx', 'modelType': 'transmission'})
            self.assertEqual(response.status_code, 409)
            self.assertLess(time.monotonic() - started, 5)
            start.assert_not_called()

    def test_the_lock_is_reentrant_only_for_its_holder(self):
        with web._submission_lock(self.model) as first:
            with web._submission_lock(self.model) as again:
                self.assertTrue(first and again)
            # Leaving the inner block does not release the outer hold.
            self.assertTrue(lock_is_held(self.model))
            other = []
            thread = threading.Thread(target=lambda: other.append(web._model_inputs_in_use(self.model)))
            thread.start()
            thread.join()
            self.assertEqual(other, [True])
        self.assertFalse(lock_is_held(self.model))
        self.assertFalse(web._model_inputs_in_use(self.model))


if __name__ == '__main__':
    unittest.main()
