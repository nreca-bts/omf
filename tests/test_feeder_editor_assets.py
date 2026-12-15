"""Check the public feeder picker and administrator-only test assets in the editors."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from omf import web


class FeederEditorAssetTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        data = Path(temp.name, 'data')
        (data / 'User').mkdir(parents=True)
        for user in ('owner', 'admin'):
            (data / 'User' / (user + '.json')).write_text(json.dumps({'username': user}))
        study = data / 'Model' / 'owner' / 'study'
        study.mkdir(parents=True)
        (study / 'allInputData.json').write_text('{"feederName1":"sample"}')
        (study / 'sample.omd').write_text('{"tree":{}}')
        path_manager = patch.object(web, 'path_manager', web.PathManager(temp.name))
        path_manager.start()
        self.addCleanup(path_manager.stop)
        self.client = web.app.test_client()

    def test_public_pickers_and_loading_into_an_older_study(self):
        with self.client.session_transaction() as session:
            session['_user_id'] = 'owner'
            session['_csrf_token'] = 'token'
        study = Path(web.path_manager.join('data', 'Model', 'owner', 'study'))
        old_name = 'Simple Market System BROKEN'
        saved = study / (old_name + '.omd')
        fixture = Path(__file__).parent / 'fixtures/feeders/simple-market-system-renamed-source.omd'
        saved.write_bytes(fixture.read_bytes())
        (study / 'allInputData.json').write_text(json.dumps({'feederName1': old_name}))

        solar = 'Taxonomic Feeder Rooftop Solar 212 Inverters Online'
        for page in ('feeder', 'displayMap'):
            with self.subTest(page=page):
                response = self.client.get(f'/{page}/owner/study/1')
                self.assertEqual(response.status_code, 200)
                html = response.get_data(as_text=True)
                self.assertIn('n650BROKEN', html)
                options, _ = json.JSONDecoder().raw_decode(html.split('const gPublicFeeders = ', 1)[1])
                names = {entry['name'] for entry in options}
                self.assertTrue({'Olin Barre GH', 'ieee37.dss', 'Taxonomic Feeder Rooftop Solar', solar} <= names)
                self.assertFalse(names & {old_name, '13 Node Embedded DO NOT SAVE', 'New Blank Feeder', 'ieee37', 'tax_a'})

        public = Path(web.path_manager.join('static', 'publicFeeders'))
        public.mkdir(parents=True)
        source = Path(web._omfDir, 'static/publicFeeders', solar + '.omd')
        (public / source.name).write_bytes(source.read_bytes())
        response = self.client.post(f'/loadFeeder/{solar}/publicFeeders/study/1/public/owner',
                                    headers={'Origin': 'http://localhost:5001', 'X-CSRFToken': 'token'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(saved.read_text(), source.read_text())
        self.assertEqual(json.loads((study / 'allInputData.json').read_text())['feederName1'], old_name)

    def test_jasmine_and_spec_load_only_for_admin_test_pages(self):
        vendor = '/static/vendor/jasmine/3.5.0/'
        assets = [vendor + filename for filename in ('jasmine_favicon.png', 'jasmine.css', 'jasmine.js',
                                                      'jasmine-html.js', 'boot.js')]
        specs = {
            '/feeder/owner/study/1': '/static/js/tests/feeder-editor.spec.js',
            '/rawTextEdit/owner/study/sample.omd': '/static/js/tests/raw-text-editor.spec.js',
        }
        for asset in assets + list(specs.values()):
            with self.client.get(asset) as response:
                self.assertEqual(response.status_code, 200, asset)
        for user in ('admin', 'owner'):
            with self.client.session_transaction() as session:
                session['_user_id'] = user
            for page, spec in specs.items():
                for route in (page, page + '/test'):
                    with self.subTest(user=user, route=route):
                        response = self.client.get(route)
                        self.assertEqual(response.status_code, 200)
                        html = response.get_data(as_text=True)
                        if user == 'admin' and route.endswith('/test'):
                            self.assertEqual(html.count('/static/js/tests/'), 1)
                            indices = [html.index(asset) for asset in assets + [spec]]
                            self.assertEqual(indices, sorted(indices))
                            self.assertLess(indices[-2], html.index('</head>'))
                            self.assertGreater(indices[-1], html.index('</body>'))
                        else:
                            self.assertNotIn(vendor, html)
                            self.assertNotIn('/static/js/tests/', html)
