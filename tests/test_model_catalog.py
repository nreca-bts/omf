"""Check registered studies and keep the public catalog in sync with the New Model menu."""
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf import models, web


class ModelCatalogTests(unittest.TestCase):
    def setUp(self):
        self.client = web.app.test_client()
        self.login = self.client.get('/login_page').get_data(as_text=True)
        self.catalog, self.featured = self.login.split('<footer>')
        self.available = {name for name, module in models.MODELS.items() if not getattr(module, 'hidden', False)}

    @staticmethod
    def guides(html):
        return re.findall(r'href="/docs/Models-~-(\w+)\.md"', html)

    def test_readme_overview_precedes_the_model_tables(self):
        introduction, tables = self.catalog.split('<table>', 1)
        self.assertIn('/static/images/gridAbstract.png', introduction)
        self.assertIn('<h2>Overview</h2>', introduction)
        screenshots = re.findall(r'<a href="(/docs/images/[^"]+)">(<img [^>]+>)</a>', introduction)
        self.assertEqual(len({url for url, _ in screenshots}), 4)
        self.assertNotIn('<img ', tables)
        for url, image in screenshots:
            with self.subTest(url=url):
                self.assertIn(f'src="{url}"', image)
                self.assertRegex(image, r'alt="[^"]+"')
                self.assertIn('loading="lazy"', image)

    def test_public_catalog_lists_every_available_model_and_its_guide(self):
        tables = re.findall(r'<tbody>(.*?)</tbody>', self.catalog, re.S)
        self.assertCountEqual(self.guides(''.join(tables)), self.available)
        self.assertTrue({'disaggregation', 'outageResilience', 'smartSwitching', 'feederFlexibility',
                         'feederQuality', 'resourcePlanning'} <= self.available)
        self.assertNotIn('gridlabMulti', self.available)
        for url in set(re.findall(r'(?:href|src)="(/docs/[^"]+)"', self.login)):
            with self.subTest(url=url), self.client.get(url) as response:
                self.assertEqual(response.status_code, 200)

    def member(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        manager = patch.object(web, 'path_manager', web.PathManager(folder.name))
        manager.start()
        self.addCleanup(manager.stop)
        account = Path(folder.name, 'data/User/member.json')
        account.parent.mkdir(parents=True)
        account.write_text('{"username":"member"}')
        with self.client.session_transaction() as session:
            session['_user_id'] = 'member'
            session['_csrf_token'] = 'catalog-test'
        return Path(folder.name, 'data/Model/member')

    def test_registered_models_expose_web_actions(self):
        for name, model in models.MODELS.items():
            for action in ('renderTemplate', 'run', 'cancel'):
                with self.subTest(model=name, action=action):
                    self.assertTrue(callable(getattr(model, action, None)))

    def test_create_and_open_every_registered_study(self):
        studies = self.member()
        readonly_names = {'resourcePlanning', 'feederQuality', 'feederFlexibility', 'disaggregation'}
        # Hidden studies are omitted from the menu but still have working routes.
        for name in sorted(models.MODELS):
            with self.subTest(model=name):
                created = self.client.post(f'/newModel/{name}/{name}Example',
                    headers={'Origin': 'http://localhost:5001', 'X-CSRFToken': 'catalog-test'})
                self.assertEqual(created.status_code, 302)
                self.assertEqual(created.location, f'/model/member/{name}Example')
                folder = studies / f'{name}Example'
                inputs = json.loads((folder / 'allInputData.json').read_text())
                self.assertEqual(inputs['modelType'], name)
                for key, value in inputs.items():
                    if value and re.fullmatch(r'(feeder|network)Name[0-9]+', key):
                        suffix = '.omd' if key.startswith('feeder') else '.omt'
                        self.assertTrue((folder / (value + suffix)).is_file(), key)
                response = self.client.get(created.location)
                self.assertEqual(response.status_code, 200)
                html = response.get_data(as_text=True)
                field = re.search(r'<input[^>]*name="modelName"[^>]*>', html)
                self.assertIsNotNone(field)
                self.assertIn(f'value="{name}Example"', field.group())
                if name in readonly_names:
                    self.assertIn('readonly', field.group())
                self.assertNotIn('disabled', field.group())
                self.assertIn('id="runButton"', html)
                if name == 'smartSwitching':
                    self.assertIn('smartSwitching is deprecated', html)
                    self.assertIn('href="/docs/Models-~-outageResilience.md"', html)

    def test_retired_outage_studies_still_open_and_run_but_cannot_be_created(self):
        studies = self.member()
        headers = {'Origin': 'http://localhost:5001', 'X-CSRFToken': 'catalog-test'}
        for model in (models.newResDist, models.outageCost):
            name = model.modelName
            with self.subTest(name=name):
                self.assertNotIn(name, models.MODELS)
                self.assertIsNone(models.get_constructor(name))
                self.assertIs(models.get_model(name), model)
                guide = self.client.get(f'/docs/Models-~-{name}.md')
                self.assertEqual(guide.status_code, 200)
                self.assertIn(b'Saved studies only', guide.data)
                response = self.client.post(f'/newModel/{name}/{name}', headers=headers)
                self.assertEqual(response.status_code, 410)
                self.assertIn(b'outageResilience', response.data)
                folder = studies / name
                self.assertFalse(folder.exists())

                # Seed a study saved before retirement, including the original feeder and CSV.
                self.assertTrue(model.new(str(folder)))
                path = folder / 'allInputData.json'
                inputs = json.loads(path.read_text())
                page = self.client.get(f'/model/member/{name}')
                self.assertEqual(page.status_code, 200)
                self.assertIn(f'{name} is retired', page.get_data(as_text=True))
                self.assertIn(b'href="/docs/Models-~-outageResilience.md"', page.data)
                self.assertIn(b'id="runButton"', page.data)
                self.assertEqual(json.loads(path.read_text()), inputs)
                form = dict(inputs, user='member', modelName=name)
                with patch.object(model, 'run') as run, patch.object(web.time, 'sleep'):
                    self.assertEqual(self.client.post('/runModel/', data=form, headers=headers).status_code, 302)
                    run.assert_called_once_with(str(folder))
                self.assertEqual(json.loads(path.read_text())['modelType'], name)

    def test_run_cannot_change_a_study_to_or_from_a_retired_type(self):
        folder = self.member() / 'saved'
        folder.mkdir(parents=True)
        path = folder / 'allInputData.json'
        headers = {'Origin': 'http://localhost:5001', 'X-CSRFToken': 'catalog-test'}
        for saved, submitted in [('outageResilience', 'outageCost'), ('newResDist', 'outageResilience')]:
            with self.subTest(saved=saved), patch.object(models.get_model(submitted), 'run') as run:
                original = json.dumps({'modelType': saved})
                path.write_text(original)
                form = dict(user='member', modelName='saved', modelType=submitted)
                response = self.client.post('/runModel/', data=form, headers=headers)
                self.assertEqual(response.status_code, 409)
                run.assert_not_called()
                self.assertEqual(path.read_text(), original)

    def test_saved_models_come_first_and_shortcuts_open_for_new_users(self):
        studies = self.member()
        empty = self.client.get('/').get_data(as_text=True)
        self.assertIn('<details class="featuredStudies" open>', empty)
        example = studies / 'Example'
        example.mkdir(parents=True)
        (example / 'allInputData.json').write_text('{"modelType":"workPlan","created":"2026-06-01 08:55:00"}')
        home = self.client.get('/').get_data(as_text=True)
        self.assertLess(home.index('/model/member/Example'), home.index('<details class="featuredStudies">'))

    def test_featured_guides_match_the_studies_members_can_start(self):
        self.member()
        home = self.client.get('/').get_data(as_text=True)
        featured = self.guides(self.featured)
        self.assertIn(len(set(featured)), range(6, 9))
        self.assertIn('outageResilience', featured)
        self.assertNotIn('smartSwitching', featured)
        self.assertEqual(self.guides(home), featured)
        self.assertTrue(set(featured) <= self.available)
        self.assertEqual(re.findall(r'>(\w+)</a> · Deprecated', self.catalog), ['smartSwitching'])
        self.assertEqual(re.findall(r'>(\w+) <small>Deprecated</small>', home), ['smartSwitching'])
        beta = self.available - set(featured) - {'smartSwitching'}
        self.assertCountEqual(re.findall(r'>(\w+)</a> · Beta', self.catalog), beta)
        self.assertCountEqual(re.findall(r'>(\w+) <small>Beta</small>', home), beta)
        # Each featured model has two entry points. The rest must remain available in New Model.
        self.assertCountEqual(re.findall(r'createModelName\("(\w+)"\)', home), [*self.available, *featured])
