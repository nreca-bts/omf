"""Keep the public catalog and featured studies in sync with the New Model menu."""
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
        self.featured, self.catalog = self.login.split('</main>')
        self.available = set()
        for name in web._get_valid_model_types():
            module = getattr(models, name)
            if module.modelName == name and not getattr(module, 'hidden', False):
                self.available.add(name)

    @staticmethod
    def guides(html):
        return re.findall(r'href="/docs/Models-~-(\w+)\.md"', html)

    def test_public_catalog_lists_every_available_model_and_its_guide(self):
        tables = re.findall(r'<tbody>(.*?)</tbody>', self.catalog, re.S)
        self.assertCountEqual(self.guides(''.join(tables)), self.available)
        self.assertTrue({'disaggregation', 'newResDist', 'feederFlexibility', 'feederQuality', 'resourcePlanning'} <= self.available)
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

    def test_menu_models_expose_web_actions(self):
        for name in self.available:
            model = getattr(models, name)
            for action in ('renderTemplate', 'run', 'cancel'):
                with self.subTest(model=name, action=action):
                    self.assertTrue(callable(getattr(model, action, None)))

    def test_create_and_open_new_studies_from_the_menu(self):
        self.member()
        for name in ('resourcePlanning', 'feederQuality', 'feederFlexibility', 'disaggregation', 'newResDist'):
            with self.subTest(model=name):
                created = self.client.post(f'/newModel/{name}/{name}Example',
                    headers={'Origin': 'http://localhost:5001', 'X-CSRFToken': 'catalog-test'})
                self.assertEqual(created.status_code, 302)
                response = self.client.get(created.location)
                self.assertEqual(response.status_code, 200)
                html = response.get_data(as_text=True)
                field = re.search(r'<input[^>]*name="modelName"[^>]*>', html)
                self.assertIsNotNone(field)
                self.assertIn(f'value="{name}Example"', field.group())
                self.assertIn('readonly', field.group())
                self.assertNotIn('disabled', field.group())
                self.assertIn('id="runButton"', html)

    def test_featured_guides_match_the_studies_members_can_start(self):
        self.member()
        home = self.client.get('/').get_data(as_text=True)
        featured = self.guides(self.featured)
        self.assertIn(len(set(featured)), range(6, 9))
        self.assertEqual(self.guides(home), featured)
        self.assertTrue(set(featured) <= self.available)
        beta = self.available - set(featured)
        self.assertCountEqual(re.findall(r'>(\w+)</a> · Beta', self.catalog), beta)
        self.assertCountEqual(re.findall(r'>(\w+) <small>Beta</small>', home), beta)
        # Each featured model has two entry points. The rest must remain available in New Model.
        self.assertCountEqual(re.findall(r'createModelName\("(\w+)"\)', home), [*self.available, *featured])
