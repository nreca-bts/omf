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

    def test_new_and_restored_studies_keep_their_saved_name_on_rerun(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ('resourcePlanning', 'feederQuality', 'feederFlexibility', 'disaggregation', 'newResDist'):
                with self.subTest(model=name):
                    study = str(Path(folder, name))
                    self.assertTrue(getattr(models, name).new(study))
                    html = models.__neoMetaModel__.renderTemplate(study)
                    field = re.search(r'<input[^>]*name="modelName"[^>]*>', html)
                    self.assertIsNotNone(field)
                    self.assertIn('readonly', field.group())
                    self.assertNotIn('disabled', field.group())

    def test_featured_guides_match_the_studies_members_can_start(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(web, 'path_manager', web.PathManager(folder)):
            account = Path(folder, 'data/User/member.json')
            account.parent.mkdir(parents=True)
            account.write_text('{"username":"member"}')
            with self.client.session_transaction() as session:
                session['_user_id'] = 'member'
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
