import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from omf import web
from omf.solvers import geo
from omf.solvers.gridlabd import feeder
from omf.solvers.opendss import dssConvert


HEADERS = {'Origin': 'http://localhost:5001', 'X-CSRFToken': 'token'}


class FeederExportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name, 'data')
        (data / 'User').mkdir(parents=True)
        for user in ('owner', 'viewer', 'other'):
            (data / 'User' / (user + '.json')).write_text(json.dumps({'username': user}))
        self.folder = data / 'Model/owner/study'
        self.folder.mkdir(parents=True)
        (self.folder / 'allInputData.json').write_text(json.dumps({
            'feederName1': 'ieee3', 'feederName2': 'Simple Market System', 'viewers': ['viewer']}))
        (self.folder / 'ZPID.txt').write_text('WORKING')
        (self.folder / 'private.txt').write_text('unrelated data')
        paths = patch.object(web, 'path_manager', web.PathManager(tmp.name))
        paths.start()
        self.addCleanup(paths.stop)
        self.owner = self.login('owner')

    def login(self, user):
        client = web.app.test_client()
        with client.session_transaction() as session:
            session['_user_id'] = user
            session['_csrf_token'] = 'token'
        return client

    def load(self, name='ieee3'):
        data = Path(web._omfDir, 'static', 'publicFeeders', name + '.omd').read_bytes()
        (self.folder / (name + '.omd')).write_bytes(data)
        omd = json.loads(data)
        geo.insert_missing_nodes(omd)
        geo.insert_wgs84_coordinates(omd)
        return geo.convert_omd_to_featurecollection(omd)

    def post(self, payload, name='ieee3', client=None, headers=HEADERS):
        return (client or self.owner).post('/exportFeeder/owner/study/' + name,
            data={'feederObjectJson': json.dumps(payload)}, headers=headers)

    def test_opendss_viewer_can_export_edits_without_saving_or_cancelling_import(self):
        data = self.load()
        before = {p.name: p.read_bytes() for p in self.folder.iterdir()}
        load = next(f['properties']['treeProps'] for f in data['features']
                    if f['properties'].get('treeProps', {}).get('object') == 'load')
        load['kw'] = '321.5'
        data['features'][0]['properties']['attachments'] = {'profiles/day.csv': '1,2\n', 'coloringFiles': {}}
        response = self.post(data, client=self.login('viewer'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, 'application/zip')
        self.assertIn('filename=feeder.zip', response.headers['Content-Disposition'])
        with zipfile.ZipFile(io.BytesIO(response.data)) as bundle:
            self.assertEqual(set(bundle.namelist()), {'feeder.dss', 'profiles/day.csv'})
            self.assertEqual(bundle.read('profiles/day.csv'), b'1,2\n')
            text = bundle.read('feeder.dss').decode()
            self.assertIn('kw=321.5', text)
            self.assertNotIn('geo_py_validation_status', text)
            native = geo.convert_featurecollection_to_omd(data)['tree']
            for item in native.values():
                item.pop('geo_py_validation_status', None)
            tree = dssConvert.evilGldTreeToDssTree(native)
            path = self.folder.parent / 'expected.dss'
            dssConvert.treeToDss(tree, path)
            self.assertEqual(text, path.read_text())
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.folder.iterdir()})

    def test_gridlabd_simulator_files_and_map_edits(self):
        name = 'Simple Market System'
        data = self.load(name)
        node = next(f for f in data['features'] if f['properties'].get('treeProps', {}).get('object') == 'node')
        node['properties']['treeProps']['nominal_voltage'] = '7201'
        response = self.post(data, name)
        self.assertEqual(response.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(response.data)) as bundle:
            self.assertEqual(set(bundle.namelist()), {'feeder.glm', 'schedules.glm'})
            self.assertEqual(bundle.read('schedules.glm').decode(), data['features'][0]['properties']['attachments']['schedules.glm'])
            objects = feeder.parse(bundle.read('feeder.glm').decode(), filePath=False).values()
            self.assertTrue(any(o.get('nominal_voltage') == '7201' for o in objects))

    def test_read_access_csrf_and_feeder_membership_required(self):
        data = self.load()
        self.assertEqual(self.post(data, client=self.login('other')).status_code, 302)
        self.assertEqual(self.post(data, headers={'Origin': HEADERS['Origin']}).status_code, 403)
        (self.folder / 'unused.omd').write_text('{}')
        for name in ('unused', 'Simple Market System'):
            self.assertEqual(self.post(data, name).status_code, 404)

    def test_reject_invalid_documents_and_unsafe_zip_members(self):
        data = self.load()
        for payload in ({}, {'type': 'FeatureCollection', 'features': []}, {'tree': {}},
                        {'type': 'FeatureCollection', 'features': [None]}):
            with self.subTest(payload=payload):
                response = self.post(payload)
                self.assertEqual((response.status_code, response.mimetype), (400, 'text/plain'))
        for names in (['../input.csv'], ['/input.csv'], ['C:\\input.csv'], ['feeder.DSS'], ['a.csv', 'A.csv'],
                      ['a' * 255 + '.csv'], ['file.exe'],
                      ['a.csv', 'a.csv/data.csv'], ['a.csv/data.csv', 'A.csv'], ['bad\x00path.csv'], ['aux.csv']):
            with self.subTest(names=names):
                data['features'][0]['properties']['attachments'] = dict.fromkeys(names, 'text')
                response = self.post(data)
                self.assertEqual((response.status_code, response.mimetype), (400, 'text/plain'))

    def test_unknown_engine_and_duplicate_tree_keys_do_not_produce_partial_downloads(self):
        self.load()
        data = geo.convert_omd_to_featurecollection({'tree': {
            '1': dict(object='load', name='small', latitude=10, longitude=20)}})
        response = self.post(data)
        self.assertEqual(response.status_code, 400)
        self.assertIn(b'Cannot determine', response.data)
        data['features'][0]['properties']['syntax'] = 'DSS'
        data['features'].append(data['features'][1])
        self.assertEqual(self.post(data).status_code, 400)
