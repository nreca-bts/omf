import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from omf import omfDir, web
from omf.solvers import anonymization, weather
from omf.solvers.gridlabd import loadModelingAmi


def sleeping_process(test):
    '''Start a process that stays alive during the test, so a run or conversion marker can name a live PID.'''
    process = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])
    test.addCleanup(process.wait)
    test.addCleanup(process.kill)
    return str(process.pid)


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
        shutil.copy(Path(omfDir) / 'static/examples/transmission/case9.omt', self.model / 'case9.omt')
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

    def test_feeder_anonymization_preserves_edits_and_rejects_nonfinite_results(self):
        feeder = self.model / 'line.omd'
        original = '{"tree":{}}'
        edited = '{"tree":{"1":{"object":"meter"}}}'
        for change, expected in [(lambda data: feeder.write_text(edited), edited),
                                 (lambda data: data.update(value=float('nan')), original),
                                 (lambda data: data.update(value=set()), original)]:
            feeder.write_text(original)
            with self.subTest(change=change), patch.object(anonymization, 'distPseudomizeNames', side_effect=change):
                response = self.post('/anonymize/owner/line', {'modelName': 'tx', 'anonymizeNameOption': 'pseudonymize'})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(feeder.read_text(), expected)
                self.assertFalse((self.model / 'NPID.txt').exists())
                self.assertEqual(self.client.get('/checkConversion/tx/owner').get_json(), {'error': 'anonymizeError'})

    def test_synthetic_houses_share_import_reservations_and_release_them_on_error(self):
        form = {'user': 'owner', 'modelName': 'tx', 'triplexObjects': '[{"key":"1"}]'}
        marker = self.model / 'ZPID.txt'
        worker = sleeping_process(self)
        marker.write_text(worker)
        with patch.object(web, 'Process') as process:
            self.assertEqual(self.post('/zillowHouses', form).status_code, 423)
            process.assert_not_called()
            self.assertEqual(marker.read_text(), worker)
            marker.unlink()
            with patch.dict(web.app.config, TESTING=True), self.assertRaisesRegex(OSError, 'cannot start'):
                process.return_value.start.side_effect = OSError('cannot start')
                self.post('/zillowHouses', form)
            self.assertFalse(marker.exists())
        with patch.object(web.loadModeling, 'get_random_new_house', side_effect=OSError(5, 'I/O error')):
            self.assertEqual(self.post('/zillowHouses', form).status_code, 200)
            self.assertFalse(marker.exists())
            self.assertEqual(self.post('/checkZillowHouses', form).status_code, 500)
        with patch.object(web.loadModeling, 'get_random_new_house', return_value={'rooms': 4}):
            self.assertEqual(self.post('/zillowHouses', form).status_code, 200)
            self.assertEqual(self.post('/checkZillowHouses', form).get_json(), {'1': {'rooms': 4}})

    def test_cancelled_feeder_anonymization_leaves_the_next_job_alone(self):
        marker = self.model / 'NPID.txt'
        feeder = self.model / 'line.omd'
        feeder.write_text('{"tree":{}}')
        worker = sleeping_process(self)
        with patch.object(anonymization, 'distPseudomizeNames', side_effect=lambda _: marker.write_text(worker)):
            response = self.post('/anonymize/owner/line', {'modelName': 'tx', 'anonymizeNameOption': 'pseudonymize'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(marker.read_text(), worker)
        self.assertEqual(feeder.read_text(), '{"tree":{}}')
        self.assertEqual(self.client.get('/checkConversion/tx/owner').get_json(), {'exists': True})

    def test_renamed_network_editor_and_saves_use_the_stored_name(self):
        self.assertEqual(self.post('/renameNetwork/owner/tx/case9/new%20name/1', {}).data, b'Success')
        page = self.client.get('/network/owner/tx/1')
        self.assertIn(b'var lastNetworkName = "new_name"', page.data)
        self.assertIn(b'/anonymizeTran/owner/new_name', page.data)
        self.assertEqual(self.post('/saveNetwork/owner/tx/new_name/1', {'networkObjectJson': '{"bus":{}}'}).data, b'Success')
        self.assertEqual(json.loads((self.model / 'new_name.omt').read_text()), {'bus': {}})

    def test_anonymization_cannot_overwrite_a_newer_network_edit(self):
        path = self.model / 'case9.omt'
        changed = json.loads(self.original)
        changed['name'] = 'edited while running'
        with patch.object(anonymization, 'tranPseudomizeNames',
                          side_effect=lambda network: path.write_text(json.dumps(changed))), self.assertLogs(web.app.logger, 'ERROR'):
            status = self.anonymize(anonymizeNameOption='pseudonymize')
        self.assertEqual(status, {'error': 'anonymizeError'})
        self.assertEqual(json.loads(path.read_text()), changed)

    def test_anonymization_serialization_failure_preserves_the_original(self):
        with patch.object(anonymization, 'tranPseudomizeNames',
                          side_effect=lambda network: network.update(extra=set())), self.assertLogs(web.app.logger, 'ERROR'):
            status = self.anonymize(anonymizeNameOption='pseudonymize')
        self.assertEqual(status, {'error': 'anonymizeError'})
        self.assertEqual((self.model / 'case9.omt').read_bytes(), self.original)

    def test_anonymization_does_not_change_inputs_after_simulation_starts(self):
        worker = sleeping_process(self)
        with patch.object(anonymization, 'tranPseudomizeNames',
                          side_effect=lambda network: (self.model / 'PPID.txt').write_text(worker)), self.assertLogs(web.app.logger, 'ERROR'):
            status = self.anonymize(anonymizeNameOption='pseudonymize')
        self.assertEqual(status, {'error': 'anonymizeError'})
        self.assertEqual((self.model / 'case9.omt').read_bytes(), self.original)

    def test_anonymization_start_failure_releases_the_pending_marker(self):
        with patch.object(web, 'Process') as process, patch.dict(web.app.config, TESTING=True):
            process.return_value.start.side_effect = OSError('cannot start')
            with self.assertRaisesRegex(OSError, 'cannot start'):
                self.post('/anonymizeTran/owner/case9', {'modelName': 'tx'})
        self.assertFalse((self.model / 'TPPID.txt').exists())

    def test_anonymization_clears_an_earlier_failure(self):
        (self.model / 'gridError.txt').write_text('anonymizeError')
        with patch.object(anonymization.random, 'randint', return_value=50):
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

    def test_network_editor_opens_requested_slot(self):
        inputs = self.model / 'allInputData.json'
        inputs.write_text(json.dumps(dict(json.loads(inputs.read_text()), networkName2='west')))
        (self.model / 'west.omt').write_text('{"bus": {}}')
        with patch.object(web, 'render_template', return_value='editor') as render:
            self.assertEqual(self.client.get('/network/owner/tx/2').status_code, 200)
            self.assertEqual(render.call_args.kwargs['networkName'], 'west')
            self.assertEqual(render.call_args.kwargs['networkData'], {'bus': {}})
        self.assertEqual(self.client.get('/network/owner/tx/3').status_code, 404)

    def test_old_editor_cannot_revert_a_replaced_or_renamed_circuit(self):
        inputs = self.model / 'allInputData.json'
        inputs.write_text('{"feederName1":"west","networkName1":"case9"}')
        (self.model / 'west.omd').write_text('{"tree":{}}')
        before = {path.name: path.read_bytes() for path in self.model.iterdir()}
        for route, data in [('saveFeeder/owner/tx/old/1', {'feederObjectJson': '{"tree":{}}'}),
                            ('saveNetwork/owner/tx/old/1', {'networkObjectJson': '{"bus":{}}'}),
                            ('removeFeeder/owner/tx/1/old', {})]:
            with self.subTest(route=route):
                self.assertEqual(self.post('/' + route, data).status_code, 409)
                self.assertEqual({path.name: path.read_bytes() for path in self.model.iterdir()}, before)

    def test_missing_circuit_slots_or_files_return_not_found(self):
        (self.model / 'allInputData.json').write_text('{"networkName1":"gone","feederName1":"gone"}')
        for slot in (1, 2):
            for editor in ('network', 'feeder', 'displayMap', 'commsMap'):
                with self.subTest(editor=editor, slot=slot):
                    self.assertEqual(self.client.get(f'/{editor}/owner/tx/{slot}').status_code, 404)
        self.assertEqual(self.post('/loadFeeder/missing/tx/tx/1/owner/owner', {}).status_code, 404)
        self.assertEqual(self.post('/loadFile/missing/tx/tx/1/owner/owner', {}).status_code, 404)

    def test_bad_editor_requests_leave_existing_files_and_slots_intact(self):
        inputs = self.model / 'allInputData.json'
        original = inputs.read_bytes()
        feeder = self.model / 'a.omd'
        feeder.write_text('{"tree": {}}')
        for route, field in (('saveNetwork/owner/tx/case9/2', 'networkObjectJson'),
                             ('saveFeeder/owner/tx/a/1', 'feederObjectJson')):
            for data in ({}, {field: '{'}, {field: 'null'}, {field: '{}'}):
                with self.subTest(route=route, data=data):
                    self.assertEqual(self.post('/' + route, data).status_code, 400)
                    self.assertEqual(inputs.read_bytes(), original)
                    self.assertEqual((self.model / 'case9.omt').read_bytes(), self.original)
                    self.assertEqual(feeder.read_text(), '{"tree": {}}')

    def test_text_editor_preserves_line_endings_and_requires_explicit_content(self):
        path = self.model / 'case.dss'
        url = '/saveFile/owner/tx/case.dss'
        for newline in ('\r\n', '\n'):
            path.write_bytes(('old' + newline).encode())
            self.assertEqual(self.post(url, {}).status_code, 400)
            self.assertEqual(path.read_bytes(), ('old' + newline).encode())
            self.assertEqual(self.post(url, {'fileContents': 'a\nb\r\n'}).status_code, 200)
            self.assertEqual(path.read_bytes(), ('a' + newline + 'b' + newline).encode())
        self.assertEqual(self.post(url, {'fileContents': ''}).status_code, 200)
        self.assertEqual(path.read_bytes(), b'')

    def test_duplicate_name_collision_does_not_replace_the_destination(self):
        response = self.post('/duplicateModel/owner/tx/', {'newName': 'tx'})
        self.assertEqual(response.status_code, 409)
        self.assertEqual((self.model / 'case9.omt').read_bytes(), self.original)

    def test_folder_downloads_are_independent_and_keep_the_users_zip(self):
        url = '/downloadModelData/owner/tx/results'
        (self.model / 'results.zip').write_bytes(b'user file')
        folder = self.model / 'results'
        (folder / 'empty').mkdir(parents=True)
        data = folder / 'output.csv'
        data.write_bytes(b'first')
        if os.name != 'nt':
            (folder / 'link').symlink_to(self.model / 'results.zip')
        before = set(self.model.iterdir())
        with self.client.get(url) as first:
            data.write_bytes(b'second')
            with self.client.get(url) as second:
                for response, expected in [(first, b'first'), (second, b'second')]:
                    self.assertEqual(response.mimetype, 'application/zip')
                    self.assertEqual(len(response.data), response.content_length)
                    with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
                        self.assertEqual(set(archive.namelist()), {'empty/', 'output.csv'})
                        self.assertEqual(archive.read('output.csv'), expected)
        self.assertEqual(set(self.model.iterdir()), before)
        with self.client.get(url + '.zip') as original:
            self.assertEqual(original.data, b'user file')

    def test_weather_file_failure_ends_polling_and_reports_the_error(self):
        (self.model / 'f.omd').write_text('{"tree": {}, "attachments": {}}')
        with patch.object(web.weather, 'zipCodeToClimateName', side_effect=FileNotFoundError(2, 'Missing station')):
            self.post('/climateChange/owner/f', {'modelName': 'tx', 'climateImportOption': 'tmyImport'})
        self.assertFalse((self.model / 'WPID.txt').exists())
        self.assertIn('Missing station', self.client.get('/checkConversion/tx/owner').get_json()['error'])

    def test_matpower_import_keeps_unrelated_scripts(self):
        other = self.model / 'analysis.m'
        other.write_text('results = 1;')
        response = self.post('/matpowerImport/owner', {'modelName': 'tx', 'networkNameM': 'case9',
            'matFile': (io.BytesIO(b'case data'), 'case9.m')})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(other.read_text(), 'results = 1;')

    def test_missing_scada_output_leaves_the_original_in_place(self):
        feeder = self.model / 'a.omd'
        feeder.write_text('{"tree": {}}')
        samples = [(web.dt.datetime(2024, 1, 1, hour), 20) for hour in range(6)]
        with patch.object(web.loadModelingScada, 'readScadaSamples', return_value=samples), \
                patch.object(web.loadModelingScada, 'omfCalibrate'):
            self.post('/scadaLoadshape/owner/a', {'modelName': 'tx', 'scadaFile': (io.BytesIO(b''), 'in.csv')})
        self.assertTrue((self.model / 'error.txt').exists())
        self.assertEqual(feeder.read_text(), '{"tree": {}}')

    @patch.object(web.os, 'kill')
    def test_cancel_conversion_only_signals_individual_workers(self, kill):
        marker = self.model / 'ZPID.txt'
        exited = subprocess.Popen([sys.executable, '-c', 'pass'])
        exited.wait()
        for pid in ('0', '-1', '1', str(exited.pid)):
            marker.write_text(pid)
            self.assertTrue(web._cancel_pid_processes(self.model))
            self.assertFalse(marker.exists())
        # A marker without a PID reserves the slot while its worker starts. This process cannot signal itself.
        for token in ('bad', str(os.getpid())):
            marker.write_text(token)
            self.assertFalse(web._cancel_pid_processes(self.model))
            self.assertEqual(marker.read_text(), token)
        kill.assert_not_called()
        worker = sleeping_process(self)
        marker.write_text(worker)
        self.assertTrue(web._cancel_pid_processes(self.model))
        kill.assert_called_once_with(int(worker), web.signal.SIGTERM)
        self.assertFalse(marker.exists())

    def test_feeder_upload_owns_its_slot_until_the_worker_finishes(self):
        (self.model / 'error.txt').write_text('old AMI failure')
        def upload(data):
            return self.post('/gridlabdImport/owner', {'modelName': 'tx', 'feederNameG': 'first',
                'glmFile': (io.BytesIO(data), 'first.glm')})
        with patch.object(web, 'Process') as worker:
            self.assertEqual(upload(b'original').status_code, 200)
            self.assertEqual(self.client.get('/checkConversion/tx/owner').get_json(), {'exists': True})
            # Another tab may save an edit before the worker has recorded its PID.
            self.post('/saveFile/owner/tx/notes.txt', {'fileContents': 'edit'})
            self.assertEqual(upload(b'second').status_code, 423)
            worker.return_value.start.assert_called_once()
        self.assertEqual((self.model / 'first.glm').read_bytes(), b'original')

    def test_empty_or_command_only_imports_keep_the_original_feeder(self):
        inputs = self.model / 'allInputData.json'
        prior = '{"modelType":"voltageDrop","feederName1":"existing"}'
        inputs.write_text(prior)
        old = self.model / 'existing.omd'
        old.write_text('original')
        for route, field, name, content, error in [
                ('gridlabdImport', 'glmFile', 'feederNameG', b'', 'glmError'),
                ('gridlabdImport', 'glmFile', 'feederNameG', b'module powerflow;', 'glmError'),
                ('opendssImport', 'dssFile', 'feederNameOpendss', b'', 'OpenDSS could not read the circuit.'),
                ('opendssImport', 'dssFile', 'feederNameOpendss', b'clear\nsolve\n', 'OpenDSS could not read the circuit.')]:
            with self.subTest(route=route, content=content):
                result = self.post('/' + route + '/owner', {'modelName': 'tx', name: 'new',
                    field: (io.BytesIO(content), 'export.txt')})
                self.assertEqual(result.status_code, 200)
                response = self.client.get('/checkConversion/tx/owner').get_json()
                if route == 'opendssImport':
                    # The importer now returns a user-facing diagnostic, not the legacy token.
                    self.assertEqual(set(response), {'error'})
                    self.assertTrue(response['error'].startswith(error + ' '), response)
                    self.assertTrue(response['error'][len(error):].strip(), response)
                else:
                    self.assertEqual(response, {'error': error})
                self.assertEqual(inputs.read_text(), prior)
                self.assertEqual(old.read_text(), 'original')
                self.assertFalse((self.model / 'new.omd').exists())
                self.assertFalse((self.model / 'ZPID.txt').exists())

    def test_import_refuses_a_glm_that_the_writer_would_refuse(self):
        # The import stores nothing that runs a command when a model writes the feeder back out for GridLAB-D.
        inputs = self.model / 'allInputData.json'
        prior = inputs.read_text()
        for content in (b'#system true;\nobject node {name a; phases ABC;}',
                        b'object node {name a; phases ABC; groupid ${HOME};}'):
            with self.subTest(content=content):
                result = self.post('/gridlabdImport/owner', {'modelName': 'tx', 'feederNameG': 'new',
                    'glmFile': (io.BytesIO(content), 'new.glm')})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(self.client.get('/checkConversion/tx/owner').get_json(), {'error': 'glmError'})
                self.assertEqual(inputs.read_text(), prior)
                self.assertFalse((self.model / 'new.omd').exists())

    def test_import_replaces_one_slot_and_keeps_shared_feeders(self):
        inputs = self.model / 'allInputData.json'
        inputs.write_text('{"modelType":"gridlabMulti","feederName1":"same","feederName2":"same"}')
        old = self.model / 'same.omd'
        old.write_text('shared')
        result = self.post('/gridlabdImport/owner', {'modelName': 'tx', 'feederNameG': 'west',
            'feederNum': '2', 'glmFile': (io.BytesIO(b'object node {name a; phases ABC;}'), 'node.glm')})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(json.loads(inputs.read_text()), {
            'modelType': 'gridlabMulti', 'feederName1': 'same', 'feederName2': 'west'})
        self.assertEqual(old.read_text(), 'shared')
        self.assertTrue(json.loads((self.model / 'west.omd').read_text())['tree'])

    def test_incomplete_windmil_pair_preserves_previous_upload(self):
        previous = self.model / 'test.std'
        previous.write_text('earlier')
        result = self.post('/milsoftImport/owner', {'modelName': 'tx', 'feederNameM': 'test',
            'stdFile': (io.BytesIO(b'new'), 'test.std')})
        self.assertEqual(result.status_code, 400)
        self.assertEqual(previous.read_text(), 'earlier')
        self.assertFalse((self.model / 'ZPID.txt').exists())

    def test_empty_network_conversion_does_not_replace_selected_buses(self):
        prior = (self.model / 'allInputData.json').read_bytes()
        with patch.object(web.transmission, 'parseCim', return_value={'bus': {}}), \
                patch.object(web.transmission, 'layout'):
            self.post('/cimImport/owner', {'modelName': 'tx', 'networkNameC': 'empty',
                'cimFiles': (io.BytesIO(b'<a/>'), 'in.xml')})
        self.assertEqual(self.client.get('/checkConversion/tx/owner').get_json(), {'error': 'cimError'})
        self.assertEqual((self.model / 'case9.omt').read_bytes(), self.original)
        self.assertEqual((self.model / 'allInputData.json').read_bytes(), prior)
        self.assertFalse((self.model / 'empty.omt').exists())

    def test_feeder_commit_failure_or_destination_conflict_preserves_both_edits(self):
        inputs = self.model / 'allInputData.json'
        inputs.write_text('{"modelType":"voltageDrop","feederName1":"east"}')
        prior = inputs.read_bytes()
        old, new = self.model / 'east.omd', self.model / 'west.omd'
        old.write_text('original')
        (self.model / 'west.glm').write_text('object node {name a; phases ABC;}')
        def finish():
            (self.model / 'ZPID.txt').touch()
            web._gridlab_import_background('owner', 'tx', 'west', '1')
            self.assertEqual(self.client.get('/checkConversion/tx/owner').get_json(), {'error': 'glmError'})
            self.assertEqual(inputs.read_bytes(), prior)
            self.assertEqual(old.read_text(), 'original')
            self.assertFalse((self.model / 'ZPID.txt').exists())
        with patch.object(web.os, 'replace', side_effect=OSError('cannot commit metadata')):
            finish()
        self.assertFalse(new.exists())
        new.write_text('created in another tab')
        finish()
        self.assertEqual(new.read_text(), 'created in another tab')

    def test_blank_and_remove_respect_other_slots_using_the_same_circuit(self):
        inputs = self.model / 'allInputData.json'
        for kind, extension in [('Feeder', '.omd'), ('Network', '.omt')]:
            with self.subTest(kind=kind):
                key = kind.lower() + 'Name'
                shared = self.model / ('shared' + extension)
                shared.write_text('original')
                inputs.write_text(json.dumps({key + str(i): 'shared' for i in range(1, 4)}))
                self.assertEqual(self.post('/newBlank' + kind + '/owner',
                    {'modelName': 'tx', key + 'New': 'new'}).status_code, 302)
                self.assertEqual(shared.read_text(), 'original')
                self.assertEqual(json.loads(inputs.read_text())[key + '1'], 'new')
                for slot in (2, 3):
                    self.assertEqual(self.post('/remove' + kind + '/owner/tx/' + str(slot), {}).status_code, 200)
                    self.assertEqual(shared.exists(), slot == 2)
                    self.assertNotIn(key + str(slot), json.loads(inputs.read_text()))

    def test_failed_conversion_start_releases_the_slot(self):
        self.assertEqual(self.post('/opendssImport/owner', {'modelName': 'tx'}).status_code, 400)
        self.assertFalse((self.model / 'ZPID.txt').exists())
        with patch.object(web, 'Process', side_effect=OSError('cannot start')), \
                patch.dict(web.app.config, TESTING=True), self.assertRaises(OSError):
            self.post('/cimImport/owner', {'modelName': 'tx', 'cimFiles': (io.BytesIO(b'<a/>'), 'in.xml')})
        self.assertFalse((self.model / 'ZPID.txt').exists())
        self.assertEqual(list(self.model.glob('cim_import_*')), [])

    def test_scada_retry_does_not_remove_active_calibration(self):
        calibration = self.model / 'calibration'
        calibration.mkdir()
        result = calibration / 'result.csv'
        result.write_text('original')
        with patch.object(web, 'Process') as worker:
            response = self.post('/scadaLoadshape/owner/f', {'modelName': 'tx'})
            self.assertEqual(response.status_code, 400)
            self.assertTrue(result.exists())
            (self.model / 'CPID.txt').write_text(sleeping_process(self))
            response = self.post('/scadaLoadshape/owner/f', {'modelName': 'tx',
                'scadaFile': (io.BytesIO(b'new'), 'in.csv')})
            self.assertEqual(response.status_code, 423)
            worker.assert_not_called()
        self.assertEqual(result.read_text(), 'original')

    def test_reruns_and_text_saves_leave_running_models_and_solvers_alone(self):
        (self.model / 'case.dss').write_text('original')
        (self.model / 'error.txt').write_text('diagnostic')
        worker = sleeping_process(self)
        (self.model / 'APID.txt').write_text(worker)
        def snapshot():
            return {path.name: path.read_bytes() for path in self.model.iterdir()}
        with patch.object(web.models.transmission, 'run') as start, patch.object(web.time, 'sleep'), \
                patch.object(web.os, 'kill') as kill:
            for marker in ('PPID.txt', 'PID.txt'):
                with self.subTest(marker=marker):
                    path = self.model / marker
                    path.write_text(worker)
                    before = snapshot()
                    response = self.post('/runModel/', {'user': 'owner', 'modelName': 'tx',
                        'modelType': 'transmission', '_omfDeleteFile': 'case.dss',
                        'new.csv': (io.BytesIO(b'data'), 'new.csv')})
                    self.assertEqual(response.status_code, 409)
                    response = self.post('/saveFile/owner/tx/case.dss', {'fileContents': 'edit'})
                    self.assertEqual(response.status_code, 409)
                    self.assertEqual(snapshot(), before)
                path.unlink()
            start.assert_not_called()
            kill.assert_not_called()

    def test_active_simulations_keep_edits_and_conversions_from_replacing_inputs(self):
        inputs = self.model / 'allInputData.json'
        inputs.write_text('{"networkName1":"case9","feederName1":"a","fileName1":"case.dss"}')
        (self.model / 'a.omd').write_text('{"tree":{}}')
        (self.model / 'source.dss').write_text('new')
        (self.model / 'case.dss').write_text('original')
        worker = sleeping_process(self)
        for marker in ['PPID.txt', 'PID.txt']:
            path = self.model / marker
            path.write_text(worker)
            before = {p.name: p.read_bytes() for p in self.model.iterdir()}
            for route, data in [
                    ('saveFeeder/owner/tx/a/1', {'feederObjectJson': '{"tree":{"1":{}}}'}),
                    ('saveNetwork/owner/tx/case9/1', {'networkObjectJson': '{"bus":{}}'}),
                    ('loadFile/source.dss/tx/tx/1/owner/owner', {}),
                    ('renameNetwork/owner/tx/case9/west/1', {}),
                    ('newBlankFeeder/owner', {'modelName': 'tx'}),
                    ('removeFeeder/owner/tx/1', {}),
                    ('gridlabdImport/owner', {'modelName': 'tx', 'glmFile': (io.BytesIO(b'new'), 'a.glm')}),
                    ('delete/Model/owner/tx', {})]:
                with self.subTest(marker=marker, route=route):
                    self.assertEqual(self.post('/' + route, data).status_code, 409)
                    self.assertEqual({p.name: p.read_bytes() for p in self.model.iterdir()}, before)
            path.unlink()

    def test_running_import_keeps_its_inputs_and_diagnostics_until_it_finishes(self):
        (self.model / 'APID.txt').write_text('WORKING')
        (self.model / 'error.txt').write_text('AMI conversion failure')
        before = (self.model / 'allInputData.json').read_bytes()
        with patch.object(web.models.transmission, 'run') as start, patch.object(web.time, 'sleep'), \
                patch.object(web, 'Process') as convert:
            response = self.post('/runModel/', {'user': 'owner', 'modelName': 'tx', 'modelType': 'transmission'})
            self.assertEqual(response.status_code, 423)
            result = self.post('/matpowerImport/owner',
                               {'modelName': 'tx', 'matFile': (io.BytesIO(b'input'), 'network.m')})
            self.assertEqual(result.status_code, 423)
            start.assert_not_called()
            convert.assert_not_called()
        self.assertEqual((self.model / 'allInputData.json').read_bytes(), before)
        self.assertEqual((self.model / 'error.txt').read_text(), 'AMI conversion failure')

    def test_incomplete_upload_keeps_previous_files_and_clears_pending_changes(self):
        from werkzeug.datastructures import FileStorage

        for name in ['a.csv', 'b.h5', 'c.txt']:
            (self.model / name).write_bytes(b'original')
        before = {path.name: path.read_bytes() for path in self.model.iterdir()}
        save = FileStorage.save
        def interrupted(file, destination, *args, **kwargs):
            save(file, destination, *args, **kwargs)
            if file.filename == 'updated.h5':
                raise OSError('incomplete upload')
        with patch.object(web.models.transmission, 'run') as start, \
                patch.object(FileStorage, 'save', interrupted), patch.dict(web.app.config, TESTING=True):
            with self.assertRaisesRegex(OSError, 'incomplete upload'):
                self.post('/runModel/', {'user': 'owner', 'modelName': 'tx', 'modelType': 'transmission',
                    'a.csv': (io.BytesIO(b'new'), 'updated.csv'), 'b.h5': (io.BytesIO(b'partial'), 'updated.h5'),
                    '_omfDeleteFile': 'c.txt'})
            start.assert_not_called()
        self.assertEqual({path.name: path.read_bytes() for path in self.model.iterdir()}, before)

    def test_failed_start_restores_previous_run_including_cleared_and_replaced_inputs(self):
        (self.model / 'allOutputData.json').write_text('{"result":"previous run"}')
        (self.model / 'old.txt').write_text('old')
        (self.model / 'input.csv').write_text('previous values')
        before = {path.name: path.read_bytes() for path in self.model.iterdir()}
        with patch.object(web.models.transmission, 'run', side_effect=OSError('cannot start worker')), \
                patch.dict(web.app.config, TESTING=True):
            with self.assertRaisesRegex(OSError, 'cannot start worker'):
                self.post('/runModel/', {'user': 'owner', 'modelName': 'tx', 'modelType': 'transmission',
                    'input.csv': (io.BytesIO(b'new'), 'new.csv'), 'extra.csv': (io.BytesIO(b'extra'), 'extra.csv'),
                    '_omfDeleteFile': 'old.txt'})
        self.assertEqual({path.name: path.read_bytes() for path in self.model.iterdir()}, before)
        self.assertEqual(list(self.model.parent.iterdir()), [self.model])

    def test_stale_run_form_retains_editor_selections_even_if_old_file_still_exists(self):
        inputs = self.model / 'allInputData.json'
        inputs.write_text('{"modelType":"transmission","networkName1":"west","networkName2":"case9"}')
        (self.model / 'west.omt').write_bytes(self.original)
        with patch.object(web.models.transmission, 'run'), patch.object(web.time, 'sleep'):
            response = self.post('/runModel/', {'user': 'owner', 'modelName': 'tx', 'modelType': 'transmission',
                                                'networkName1': 'case9', 'networkName3': 'removed', 'algorithm': 'NR'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(json.loads(inputs.read_text()), {'modelType': 'transmission', 'networkName1': 'west',
                                                         'networkName2': 'case9', 'algorithm': 'NR'})

    def test_submission_can_retry_without_hard_links_or_after_abandoned_staging(self):
        abandoned = self.model.parent / '.run-tx'
        abandoned.mkdir()
        backup = abandoned / 'allInputData.json'
        backup.write_text('old backup')
        with patch.object(web.models.transmission, 'run') as start, patch.object(web.time, 'sleep'), \
                patch.object(web.os, 'link', side_effect=PermissionError):
            response = self.post('/runModel/', {'user': 'owner', 'modelName': 'tx', 'modelType': 'transmission'})
            self.assertEqual(response.status_code, 302)
            start.assert_called_once()
        self.assertEqual(backup.read_text(), 'old backup')

    def test_second_submission_during_startup_cannot_change_the_first_run(self):
        form = {'user': 'owner', 'modelName': 'tx', 'modelType': 'transmission'}
        (self.model / 'allOutputData.json').write_text('{"result":"previous run"}')
        alias = self.model.parent / 'alias'
        alias.symlink_to(self.model, target_is_directory=True)
        def inspect(model):
            if start.call_count == 1:
                for name in ('tx', 'alias'):
                    second = self.post('/runModel/', dict(form, modelName=name, config='second', _omfDeleteFile='input.csv'))
                    self.assertEqual(second.status_code, 409)
                self.assertFalse((self.model / 'allOutputData.json').exists())
                self.assertEqual((self.model / 'input.csv').read_text(), 'first upload')
                self.assertEqual(json.loads((self.model / 'allInputData.json').read_text())['config'], 'first')
        with patch.object(web.models.transmission, 'run', side_effect=inspect) as start, \
                patch.object(web.time, 'sleep'), patch.dict(web.app.config, TESTING=True):
            response = self.post('/runModel/', {**form, 'config': 'first', 'input.csv': (io.BytesIO(b'first upload'), 'first.csv')})
            self.assertEqual(response.status_code, 302)
            start.assert_called_once()
        self.assertEqual(set(self.model.parent.iterdir()), {self.model, alias})

    def test_model_upload_publishes_only_complete_files_before_starting(self):
        (self.model / 'old.txt').write_text('old')
        (self.model / 'x.csv.uploading').write_text('unrelated')
        def inspect(model):
            self.assertEqual((self.model / 'x.csv').read_bytes(), b'one\r\ntwo')
            self.assertEqual((self.model / 'x.csv.uploading').read_text(), 'unrelated')
            self.assertEqual((self.model / 'y.h5').read_bytes(), bytes(range(256)))
            self.assertFalse((self.model / 'old.txt').exists())
            self.assertFalse(any(p.is_dir() for p in self.model.iterdir()))
        with patch.object(web.models.transmission, 'run', side_effect=inspect) as start, \
                patch.object(web.time, 'sleep'), patch.dict(web.app.config, TESTING=True):
            response = self.post('/runModel/', {'user': 'owner', 'modelName': 'tx', 'modelType': 'transmission',
                'x.csv': (io.BytesIO('one\r\ntwo'.encode('utf-16')), 'test.csv'),
                'y.h5': (io.BytesIO(bytes(range(256))), 'binary.h5'), '_omfDeleteFile': 'old.txt'})
            self.assertEqual(response.status_code, 302)
            start.assert_called_once()

    def test_editor_cannot_overwrite_or_delete_a_reserved_import_before_startup(self):
        marker = self.model / 'ZPID.txt'
        notes = self.model / 'case.dss'
        notes.write_text('before')
        with patch.object(web.os, 'kill') as kill:
            for token in ('', 'WORKING'):
                marker.write_text(token)
                for route, form in [('saveFeeder/owner/tx/new/1', {'feederObjectJson': '{"tree":{}}'}),
                                    ('saveFile/owner/tx/case.dss', {'fileContents': 'edit'}),
                                    ('delete/Model/owner/tx', {})]:
                    with self.subTest(route=route, token=token):
                        self.assertEqual(self.post('/' + route, form).status_code, 423)
                        self.assertEqual(marker.read_text(), token)
                        self.assertEqual(notes.read_text(), 'before')
                        self.assertFalse((self.model / 'new.omd').exists())
            kill.assert_not_called()
            # A worker that already recorded its PID can be cancelled normally.
            worker = sleeping_process(self)
            marker.write_text(worker)
            self.assertEqual(self.post('/saveFile/owner/tx/case.dss', {'fileContents': 'edit'}).status_code, 200)
            kill.assert_called_once_with(int(worker), web.signal.SIGTERM)
            self.assertFalse(marker.exists())
            self.assertEqual(notes.read_text(), 'edit')

    def test_pending_conversion_keeps_editor_changes_out_of_the_target_slot(self):
        (self.model / 'ZPID.txt').write_text('WORKING')
        inputs = self.model / 'allInputData.json'
        before = inputs.read_bytes()
        for route, form in [('saveNetwork/owner/tx/case9/1', {'networkObjectJson': '{"bus":{}}'}),
                            ('renameNetwork/owner/tx/case9/new/1', {}), ('removeNetwork/owner/tx/1', {})]:
            with self.subTest(route=route):
                self.assertEqual(self.post('/' + route, form).status_code, 423)
                self.assertEqual(inputs.read_bytes(), before)
                self.assertEqual((self.model / 'case9.omt').read_bytes(), self.original)

    def test_rename_updates_shared_circuit_references_and_preserves_other_slots(self):
        inputs = self.model / 'allInputData.json'
        for kind, ext in [('Feeder', '.omd'), ('Network', '.omt')]:
            with self.subTest(kind=kind):
                prefix = kind.lower() + 'Name'
                inputs.write_text(json.dumps({prefix + '1': 'a', prefix + '2': 'a', prefix + '3': 'b'}))
                (self.model / ('a' + ext)).write_bytes(b'opaque data')
                (self.model / ('b' + ext)).write_bytes(b'other')
                self.assertEqual(self.post('/rename' + kind + '/owner/tx/a/west/1', {}).data, b'Success')
                self.assertEqual(json.loads(inputs.read_text()),
                                 {prefix + '1': 'west', prefix + '2': 'west', prefix + '3': 'b'})
                self.assertEqual((self.model / ('west' + ext)).read_bytes(), b'opaque data')
                self.assertFalse((self.model / ('a' + ext)).exists())
                self.assertEqual(self.post('/rename' + kind + '/owner/tx/b/east/2', {}).data, b'Failure')
                self.assertEqual((self.model / ('b' + ext)).read_bytes(), b'other')

    def test_file_copy_cannot_overwrite_model_metadata_or_circuit_data(self):
        inputs = self.model / 'allInputData.json'
        (self.model / 'source.dss').write_text('new circuit')
        for name in ('allInputData.json', 'case9.omt', 'data.omd', 'comm.omc'):
            metadata = json.dumps({'fileName1': name})
            inputs.write_text(metadata)
            response = self.post('/loadFile/source.dss/tx/tx/1/owner/owner', {})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(inputs.read_text(), metadata)
            self.assertEqual((self.model / 'case9.omt').read_bytes(), self.original)

    def test_deleting_a_running_model_keeps_the_worker_and_its_files_together(self):
        marker = self.model / 'PPID.txt'
        marker.write_text('-999')
        self.assertEqual(self.post('/delete/Model/owner/tx', {}).status_code, 409)
        self.assertTrue(marker.exists())
        marker.unlink()
        self.assertEqual(self.post('/delete/Model/owner/tx', {}).status_code, 302)
        self.assertFalse(self.model.exists())

    def test_home_lists_owned_and_public_models_from_the_data_root(self):
        public = self.root / 'data/Model/public/demo'
        public.mkdir(parents=True)
        (public / 'allInputData.json').write_text('{"modelType":"transmission"}')
        with patch.object(web, 'render_template', return_value='home') as render:
            self.assertEqual(self.client.get('/').status_code, 200)
        models = render.call_args.kwargs['models']
        self.assertEqual({(item['owner'], item['name']) for item in models}, {('owner', 'tx'), ('public', 'demo')})

    def test_share_resolves_login_spelling_and_deduplicates_accounts(self):
        (self.root / 'data/User/Some.One@example.com.json').write_text('{"username":"Some.One@example.com"}')
        form = {'user': 'owner', 'modelName': 'tx',
                'email': ['Some.One@example.com', 'some.one@EXAMPLE.COM']}
        self.assertEqual(self.post('/shareModel', form).get_json(), ['Some.One@example.com'])
        form['email'] = 'OWNER'
        self.assertEqual(self.post('/shareModel', form).status_code, 400)

    def test_resending_an_invitation_preserves_shares_for_the_new_account(self):
        email = 'invited@example.com'
        path = self.root / 'data/User' / (email + '.json')
        shares = {'owner': ['tx']}
        path.write_text(json.dumps({'email': email, 'reg_key': 'old', 'readonly_models': shares}))
        self.assertEqual(self.post('/new_user', {'email': email, 'resend': '1'}).data, b'Success')
        new = json.loads(path.read_text())
        self.assertNotEqual(new['reg_key'], 'old')
        self.assertEqual(new['readonly_models'], shares)

    def test_response_encoding_respects_disabled_gzip_and_ranges(self):
        for header, status, encoding in [('br, gzip;q=0', 200, None), ('gzip', 200, 'gzip'), ('gzip', 206, None)]:
            with web.app.test_request_context(headers={'Accept-Encoding': header}):
                response = web.gzip_response(web.app.response_class('a' * 1000, status=status))
                self.assertEqual(response.headers.get('Content-Encoding'), encoding)
                if status == 200:
                    self.assertIn('Accept-Encoding', response.vary)

    def test_locked_updates_are_visible_when_the_lock_is_released(self):
        path = self.model / 'note.txt'
        path.write_text('old')
        visible = []
        def observe(file, mode):
            if mode == web.fcntl.LOCK_UN:
                visible.append(path.read_text())
        with patch.object(web.fcntl, 'flock', side_effect=observe):
            with web.locked_open(path, 'w') as file:
                file.write('new')
        visible.append(path.read_text())
        self.assertEqual(set(visible), {'new'})

    def test_blank_circuit_does_not_discard_a_running_import(self):
        marker = self.model / 'ZPID.txt'
        worker = sleeping_process(self)
        marker.write_text(worker)
        for route in ('newBlankNetwork', 'newBlankFeeder'):
            with self.subTest(route=route):
                response = self.post('/' + route + '/owner', {'modelName': 'tx'})
                self.assertEqual(response.status_code, 423)
                self.assertEqual(marker.read_text(), worker)
                self.assertEqual((self.model / 'case9.omt').read_bytes(), self.original)

    def test_comms_save_distinguishes_invalid_data_and_write_failures(self):
        path = self.model / 'map.omc'
        path.write_text('original')
        headers = {'Origin': 'http://localhost:5001', 'X-CSRFToken': 'test-token'}
        def save(data):
            return self.client.post('/saveCommsMap/owner/tx/map/1', headers=headers, json=data)
        self.assertEqual(save({}).status_code, 400)
        self.assertEqual(path.read_text(), 'original')
        network = {'type': 'FeatureCollection', 'features': []}
        with patch.object(web.comms, 'saveOmc', side_effect=OSError('no space')), \
                self.assertLogs(web.app.logger, 'ERROR'):
            self.assertEqual(save(network).status_code, 500)
        self.assertEqual(save(network).status_code, 200)
        self.assertEqual(json.loads(path.read_text()), network)

    def test_fast_registration_can_retry_a_failed_email(self):
        path = self.root / 'data/User/new@example.com.json'
        url = '/fastNewUser/new@example.com'
        with patch.object(web, '_send_email', side_effect=RuntimeError('mail unavailable')), \
                self.assertLogs(web.app.logger, 'ERROR'):
            self.assertEqual(self.post(url, {}).status_code, 503)
        self.assertFalse(path.exists())
        self.assertEqual(self.post(url, {}).status_code, 302)
        self.assertEqual(json.loads(path.read_text())['username'], 'new@example.com')

    def test_tmy_import_replaces_existing_weather(self):
        feeder = {'tree': {'1': {'object': 'climate', 'name': 'old', 'tmyfile': 'old.tmy2'},
                '2': {'object': 'csv_reader', 'name': 'weatherReader'}, '3': {'object': 'node', 'name': 'n1'}},
            'attachments': {'old.tmy2': 'x', 'weatherAirport.csv': 'x', 'schedules.glm': 'x'}}
        (self.model / 'f.omd').write_text(json.dumps(feeder))
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        response = self.post('/climateChange/owner/f', {'modelName': 'tx', 'climateImportOption': 'tmyImport', 'zipCode': '64735'})
        self.assertEqual(response.status_code, 200)
        self.assertFalse((self.model / 'error.txt').exists())
        tree = json.loads((self.model / 'f.omd').read_text())['tree']
        attachments = json.loads((self.model / 'f.omd').read_text())['attachments']
        self.assertEqual(sorted(o['name'] for o in tree.values()), ['Climate', 'n1'])
        self.assertEqual(sorted(attachments), ['climate.tmy2', 'schedules.glm'])
        self.assertTrue(attachments['climate.tmy2'].strip())


class FeederImportTests(unittest.TestCase):
    def test_uscrn_rows_get_gridlabd_times(self):
        rows = weather._merge_hourly_subhourly([[1, 2], [3, 4]], [[5], [6]], 1)
        self.assertEqual(rows[1:], [['1:1:0:0:0', 1, 5, 2], ['1:1:1:0:0', 3, 6, 4]])

    def test_ami_players_read_attachments_that_exist(self):
        examples = Path(omfDir) / 'static/examples'
        with tempfile.TemporaryDirectory() as folder:
            omd = Path(folder) / 'feeder.omd'
            shutil.copy(examples / 'feeders/ieee-13-ami-secondary.omd', omd)
            readings = examples / 'ami/ieee-13-meter-readings-2001.csv'
            loadModelingAmi.writeNewGlmAndPlayers(str(omd), str(readings), str(Path(folder) / 'amiOutput'))
            feeder = json.loads(omd.read_text())
        players = [o['file'] for o in feeder['tree'].values() if o.get('object') == 'player']
        self.assertTrue(players)
        self.assertEqual([p for p in players if p not in feeder['attachments']], [])

    def test_split_phase_ami_uses_interval_energy_and_replaces_the_existing_service_load(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            model, readings = root / 'service.omd', root / 'meter.csv'
            model.write_text(json.dumps({'tree': {'1': dict(object='triplex_load', name='site',
                phases='AS', base_power_12='500', constant_power_1='800+160j')}}))
            readings.write_text('meterName,phase,readDateTime,wh,var\n'
                                'site,S,2020-01-01 05:15:00Z,-50,-25\n'
                                'site,S,2020-01-01 00:00:00 EST,250,75\n')
            for _ in range(2):
                loadModelingAmi.writeNewGlmAndPlayers(model, readings, root / 'amiOutput')
            saved = json.loads(model.read_text())
            players = [o for o in saved['tree'].values() if o.get('object') == 'player']
            self.assertEqual([(p['property'], p['parent']) for p in players], [('constant_power_12', 'site')])
            self.assertNotIn('base_power_12', saved['tree']['1'])
            self.assertNotIn('constant_power_1', saved['tree']['1'])
            self.assertEqual(saved['attachments'][players[0]['file']].splitlines(),
                             ['2020-01-01 05:00:00 GMT,1000+300j', '2020-01-01 05:15:00 GMT,-200-100j'])


class ProductionAppTests(unittest.TestCase):
    def test_webprod_imports_from_the_package(self):
        from omf import webProd
        self.assertIs(webProd.web, web)


if __name__ == '__main__':
    unittest.main()
