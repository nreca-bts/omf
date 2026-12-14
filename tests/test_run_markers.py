import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from omf import omfDir, web
from omf.models import __neoMetaModel__ as lifecycle


class InlineProcess:
    '''Run a background job in the test process, so the test can check the files it leaves.'''
    def __init__(self, target, args=()):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


def sleeping_process(test):
    '''Start a process that stays alive during the test, so a marker can name a live PID.'''
    process = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])
    test.addCleanup(process.wait)
    test.addCleanup(process.kill)
    return process


def exited_pid():
    '''The PID of a process that has exited, as a killed worker leaves in its marker.'''
    process = subprocess.Popen([sys.executable, '-c', 'pass'])
    process.wait()
    return process.pid


def age(path, seconds):
    '''Make a file look as if it was written some seconds ago.'''
    then = time.time() - seconds
    os.utime(path, (then, then))


PROC = sys.platform.startswith('linux') and os.path.isdir('/proc/self')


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


class MarkerStateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.model = Path(temporary.name)
        self.marker = self.model / 'ZPID.txt'

    def state(self):
        return web._marker_state(self.marker).state

    def test_a_live_pid_is_active_until_its_process_exits(self):
        worker = sleeping_process(self)
        self.marker.write_text(str(worker.pid))
        self.assertEqual(web._marker_state(self.marker)[:2], ('live', worker.pid))
        self.assertTrue(web._conversion_pending(self.model))
        worker.kill()
        worker.wait()
        self.assertEqual(self.state(), 'stale')
        self.assertFalse(web._conversion_pending(self.model))

    @unittest.skipUnless(PROC, 'Only Linux /proc shows unreaped processes here.')
    def test_a_killed_worker_that_is_not_yet_reaped_is_stale(self):
        worker = sleeping_process(self)
        self.marker.write_text(str(worker.pid))
        worker.kill()
        # The server reaps its workers late, so a killed one stays a zombie for a while.
        for _ in range(100):
            if Path(f'/proc/{worker.pid}/stat').read_bytes().split(b') ')[1][:1] == b'Z':
                break
            time.sleep(0.05)
        self.assertEqual(self.state(), 'stale')

    def test_an_empty_or_unparseable_marker_is_starting_only_during_the_grace_period(self):
        for token in ('', 'WORKING', '-999'):
            with self.subTest(token=token):
                self.marker.write_text(token)
                self.assertEqual(self.state(), 'starting')
                self.assertTrue(web._conversion_pending(self.model))
                age(self.marker, web._MARKER_GRACE_SECONDS + 1)
                self.assertEqual(self.state(), 'stale')
                self.assertFalse(web._conversion_pending(self.model))

    def test_invalid_and_exited_pids_are_stale(self):
        for token in ('0', '1', '-1', str(exited_pid())):
            with self.subTest(token=token):
                self.marker.write_text(token)
                self.assertEqual(self.state(), 'stale')

    def test_a_number_beyond_the_pid_range_is_stale_without_proc(self):
        self.marker.write_text('9999999999')
        # Elsewhere than Linux the check falls back to os.kill(pid, 0), which cannot take this number.
        for platform in (sys.platform, 'darwin'):
            with self.subTest(platform=platform), patch.object(web.sys, 'platform', platform), \
                    patch.object(web, 'psutil', None):
                self.assertEqual(self.state(), 'stale')

    @unittest.skipUnless(PROC or web.psutil, 'Process start times need /proc or psutil.')
    def test_a_pid_reused_by_a_later_process_is_stale(self):
        worker = sleeping_process(self)
        self.marker.write_text(str(worker.pid))
        # The marker predates the process, so this PID now belongs to a different process.
        age(self.marker, 3600)
        self.assertEqual(self.state(), 'stale')
        # Within the tolerance for coarse file times the process still counts.
        age(self.marker, 1)
        self.assertEqual(self.state(), 'live')

    def test_psutil_is_used_when_installed(self):
        class NoSuchProcess(Exception):
            pass
        processes = {101: ('sleeping', 1000.0), 102: ('zombie', 1000.0)}
        class Process:
            def __init__(self, pid):
                if pid not in processes:
                    raise NoSuchProcess(pid)
                self.pid = pid
            def status(self):
                return processes[self.pid][0]
            def create_time(self):
                return processes[self.pid][1]
        fake = types.SimpleNamespace(Process=Process, NoSuchProcess=NoSuchProcess, Error=Exception, STATUS_ZOMBIE='zombie')
        with patch.object(web, 'psutil', fake):
            for token, mtime, state in [('101', 1500.0, 'live'), ('-101', 1500.0, 'foreground'),
                    ('101', 900.0, 'stale'), ('102', 1500.0, 'stale'), ('103', 1500.0, 'stale')]:
                with self.subTest(token=token, mtime=mtime):
                    self.marker.write_text(token)
                    os.utime(self.marker, (mtime, mtime))
                    self.assertEqual(self.state(), state)

    def test_only_checked_processes_are_signalled(self):
        worker = sleeping_process(self)
        with patch.object(web.os, 'kill') as kill:
            for token in ('', str(exited_pid()), str(-worker.pid), str(os.getpid())):
                self.marker.write_text(token)
                marker = web._marker_state(self.marker)
                if marker.state in ('live', 'foreground'):
                    self.assertEqual(web._signal_marker(marker), 'running')
            kill.assert_not_called()
            self.marker.write_text(str(worker.pid))
            age(self.marker, 3600)
            self.assertEqual(web._cancel_pid_processes(self.model), True)
            kill.assert_not_called()
            self.assertFalse(self.marker.exists())

    def test_cancel_clears_a_marker_that_windows_reports_as_gone(self):
        # Windows without psutil counts every numeric marker as live, and os.kill then reports a missing process
        # as ERROR_INVALID_PARAMETER. Any other refusal keeps the marker.
        worker = sleeping_process(self)
        marker = self.model / 'PPID.txt'
        for winerror, kept in [(5, True), (87, False)]:
            with self.subTest(winerror=winerror):
                marker.write_text(str(worker.pid))
                error = OSError(22, 'Windows error')
                error.winerror = winerror
                with patch.object(web.os, 'kill', side_effect=error) as kill:
                    lifecycle.cancel(self.model)
                kill.assert_called_once_with(worker.pid, web.signal.SIGTERM)
                self.assertEqual(marker.exists(), kept)

    def test_a_marker_rewritten_after_it_was_read_is_kept(self):
        self.marker.write_text('')
        age(self.marker, web._MARKER_GRACE_SECONDS + 1)
        stale = web._marker_state(self.marker)
        self.marker.write_text(str(os.getpid()))
        web._remove_marker(self.marker, stale)
        self.assertTrue(self.marker.exists())


class StaleMarkerRouteTests(StudyTestCase):
    def test_a_dead_run_and_solver_no_longer_lock_the_study(self):
        for name in ('PPID.txt', 'PID.txt'):
            (self.model / name).write_text(str(exited_pid()))
        self.assertEqual(lifecycle.getStatus(self.model), 'stopped')
        response = self.post('/saveNetwork/owner/tx/case9/1', {'networkObjectJson': '{"bus":{}}'})
        self.assertEqual(response.data, b'Success')
        self.assertFalse((self.model / 'PPID.txt').exists())
        self.assertFalse((self.model / 'PID.txt').exists())
        for name in ('PPID.txt', 'PID.txt'):
            (self.model / name).write_text(str(exited_pid()))
        with patch.object(web.models.transmission, 'run') as start, patch.object(web.time, 'sleep'):
            response = self.post('/runModel/', {'user': 'owner', 'modelName': 'tx', 'modelType': 'transmission'})
        self.assertEqual(response.status_code, 302)
        start.assert_called_once()
        self.assertFalse((self.model / 'PID.txt').exists())

    def test_a_live_run_still_locks_the_study(self):
        worker = sleeping_process(self)
        (self.model / 'PID.txt').write_text(str(worker.pid))
        response = self.post('/saveNetwork/owner/tx/case9/1', {'networkObjectJson': '{"bus":{}}'})
        self.assertEqual(response.status_code, 409)
        self.assertTrue((self.model / 'PID.txt').exists())

    def test_a_killed_import_no_longer_blocks_saves_runs_imports_or_deletes(self):
        marker = self.model / 'ZPID.txt'
        marker.touch()
        response = self.post('/saveNetwork/owner/tx/case9/1', {'networkObjectJson': '{"bus":{}}'})
        self.assertEqual(response.status_code, 423)
        self.assertEqual(self.client.get('/checkConversion/tx/owner').get_json(), {'exists': True})
        # An empty marker from a killed import becomes stale after the grace period.
        age(marker, web._MARKER_GRACE_SECONDS + 1)
        self.assertEqual(self.client.get('/checkConversion/tx/owner').get_json(), {'exists': False})
        response = self.post('/saveNetwork/owner/tx/case9/1', {'networkObjectJson': '{"bus":{}}'})
        self.assertEqual(response.data, b'Success')
        self.assertFalse(marker.exists())
        # One that names an exited worker is stale at once.
        marker.write_text(str(exited_pid()))
        with patch.object(web, 'Process'):
            response = self.post('/matpowerImport/owner', {'modelName': 'tx', 'networkNameM': 'west',
                'matFile': (io.BytesIO(b'case data'), 'west.m')})
        self.assertEqual(response.data, b'Success')
        self.assertEqual(marker.read_text(), '')
        marker.write_text(str(exited_pid()))
        self.assertEqual(self.post('/delete/Model/owner/tx', {}).status_code, 302)
        self.assertFalse(self.model.exists())

    def test_synthetic_houses_stop_waiting_for_a_killed_worker(self):
        marker = self.model / 'ZPID.txt'
        form = {'user': 'owner', 'modelName': 'tx'}
        worker = sleeping_process(self)
        for token in ('', str(worker.pid)):
            with self.subTest(token=token):
                marker.write_text(token)
                self.assertEqual(self.post('/checkZillowHouses', form).status_code, 202)
        # A killed worker left its PID and no houses: report the failure instead of waiting for good.
        marker.write_text(str(exited_pid()))
        self.assertEqual(self.post('/checkZillowHouses', form).status_code, 404)

    def test_matpower_and_cim_imports_record_their_worker(self):
        seen = []
        def parse(*args, **kwargs):
            seen.append((self.model / 'ZPID.txt').read_text())
            return {'bus': {}}
        with patch.object(web.transmission, 'parse', parse), patch.object(web.transmission, 'parseCim', parse), \
                patch.object(web.transmission, 'layout'):
            self.post('/matpowerImport/owner', {'modelName': 'tx', 'networkNameM': 'west',
                'matFile': (io.BytesIO(b'case data'), 'west.m')})
            self.post('/cimImport/owner', {'modelName': 'tx', 'networkNameC': 'east',
                'cimFiles': (io.BytesIO(b'<a/>'), 'in.xml')})
        self.assertEqual(seen, [str(os.getpid())] * 2)
        self.assertFalse((self.model / 'ZPID.txt').exists())

    def test_cancel_cleans_up_every_marker_of_a_dead_run(self):
        (self.model / 'allOutputData.json').write_text('{}')
        for name in ('PPID.txt', 'PID.txt', 'ZPID.txt'):
            (self.model / name).write_text(str(exited_pid()))
        with patch.object(web.os, 'kill') as kill:
            lifecycle.cancel(self.model)
        kill.assert_not_called()
        self.assertEqual(sorted(p.name for p in self.model.iterdir()),
                         ['allInputData.json', 'allOutputData.json', 'case9.omt'])

    def test_cancelling_a_deleted_study_does_nothing(self):
        shutil.rmtree(self.model)
        lifecycle.cancel(self.model)
        response = self.post('/cancelModel/', {'user': 'owner', 'modelName': 'tx', 'modelType': 'transmission'})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.model.exists())

    def test_cancel_with_a_dead_worker_still_stops_its_solver(self):
        solver = sleeping_process(self)
        (self.model / 'PPID.txt').write_text(str(exited_pid()))
        (self.model / 'PID.txt').write_text(str(solver.pid))
        lifecycle.cancel(self.model)
        self.assertEqual(solver.wait(10), -15)
        self.assertFalse((self.model / 'PPID.txt').exists())
        self.assertFalse((self.model / 'PID.txt').exists())

    def test_status_pages_ignore_a_dead_run(self):
        marker = self.model / 'PPID.txt'
        worker = sleeping_process(self)
        for token, status in [(str(worker.pid), 'running'), (str(-worker.pid), 'running'), ('', 'running'),
                              (str(exited_pid()), 'stopped')]:
            with self.subTest(token=token):
                marker.write_text(token)
                self.assertEqual(lifecycle.getStatus(self.model), status)
                self.assertEqual(web._model_status_from_filenames(os.listdir(self.model), self.model), status)

    def test_status_pages_show_a_solver_that_outlived_its_worker(self):
        solver = sleeping_process(self)
        (self.model / 'PPID.txt').write_text(str(exited_pid()))
        (self.model / 'PID.txt').write_text(str(solver.pid))
        # The guards refuse a run while the solver lives, so the page offers Cancel rather than Run.
        self.assertEqual(lifecycle.getStatus(self.model), 'running')
        self.assertEqual(web._model_status_from_filenames(os.listdir(self.model), self.model), 'running')
        self.assertIn(b'id="cancelButton"', self.client.get('/model/owner/tx').data)
        solver.kill()
        solver.wait()
        self.assertEqual(lifecycle.getStatus(self.model), 'stopped')
        self.assertEqual(web._model_status_from_filenames(os.listdir(self.model), self.model), 'stopped')

    def test_foreground_runs_record_their_own_process(self):
        seen = []
        with patch.object(web.models.transmission, 'work', side_effect=lambda d, i: seen.append(
                web._marker_state(Path(d, 'PPID.txt'))[:2]) or {}):
            lifecycle.runForeground(self.model)
        self.assertEqual(seen, [('foreground', os.getpid())])
        self.assertFalse((self.model / 'PPID.txt').exists())


class CircuitSlotTests(StudyTestCase):
    def import_network(self, name='west'):
        return self.post('/matpowerImport/owner', {'modelName': 'tx', 'networkNameM': name,
            'matFile': (io.BytesIO(b'case data'), name + '.m')})

    def test_unsharing_during_an_import_keeps_the_new_viewers(self):
        self.assertEqual(self.post('/shareModel', {'user': 'owner', 'modelName': 'tx', 'email': 'viewer'}).status_code, 200)
        network = json.loads((self.model / 'case9.omt').read_text())
        dump, unshared = json.dump, []
        def unshare_while_writing(data, *args, **kwargs):
            # The owner removes the viewer while the import is writing the converted network.
            if data is network and not unshared:
                unshared.append(self.post('/shareModel', {'user': 'owner', 'modelName': 'tx'}).status_code)
            return dump(data, *args, **kwargs)
        with patch.object(web.transmission, 'parse', return_value=network), patch.object(web.transmission, 'layout'), \
                patch.object(web.json, 'dump', unshare_while_writing):
            self.assertEqual(self.import_network().data, b'Success')
        self.assertEqual(unshared, [200])
        inputs = json.loads(self.inputs.read_text())
        self.assertNotIn('viewers', inputs)
        self.assertEqual(inputs['networkName1'], 'west')
        self.assertTrue((self.model / 'west.omt').exists())
        self.assertNotIn('readonly_models', json.loads((self.root / 'data/User/viewer.json').read_text()))

    def test_slot_changes_reread_the_inputs_under_the_lock(self):
        seen = []
        read = web._get_model_metadata
        def record(*args):
            seen.append(os.name == 'nt' or lock_is_held(self.model))
            return read(*args)
        with patch.object(web, '_get_model_metadata', record), \
                patch.object(web.transmission, 'parse', return_value={'bus': {'1': {}}}), \
                patch.object(web.transmission, 'layout'):
            self.assertEqual(self.import_network().data, b'Success')
        self.assertEqual(seen, [True])

    def test_a_failed_hard_link_falls_back_to_a_copy(self):
        network = (self.model / 'case9.omt').read_text()
        with patch.object(web.os, 'link', side_effect=OSError(18, 'Invalid cross-device link')) as link, \
                patch.object(web.transmission, 'parse', return_value=json.loads(network)), \
                patch.object(web.transmission, 'layout'):
            self.assertEqual(self.import_network().data, b'Success')
            self.assertEqual(json.loads((self.model / 'west.omt').read_text()), json.loads(network))
            self.assertEqual(json.loads(self.inputs.read_text())['networkName1'], 'west')
            # A rename moves the file the same way.
            self.assertEqual(self.post('/renameNetwork/owner/tx/west/east/1', {}).data, b'Success')
            self.assertEqual(link.call_count, 2)
        self.assertFalse((self.model / 'west.omt').exists())
        self.assertEqual(json.loads((self.model / 'east.omt').read_text()), json.loads(network))
        self.assertEqual(json.loads(self.inputs.read_text())['networkName1'], 'east')
        self.assertEqual(list(self.model.glob('tmp*')), [])

    def test_the_copy_never_replaces_a_file_saved_meanwhile(self):
        source, destination = self.model / 'source.omt', self.model / 'west.omt'
        source.write_text('converted')
        destination.write_text('saved in another tab')
        with patch.object(web.os, 'link', side_effect=PermissionError):
            with self.assertRaises(FileExistsError):
                web._link_or_copy(source, destination)
        self.assertEqual(destination.read_text(), 'saved in another tab')


if __name__ == '__main__':
    unittest.main()
