"""A checkout can display its own release, never one from an earlier commit."""
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from omf import web


class ReleaseLabels(TestCase):
    def setUp(self):
        self.addCleanup(web._release_label.cache_clear)
        web._release_label.cache_clear()

    def test_exact_tag_on_checkout(self):
        with TemporaryDirectory() as tmp, patch.object(web, '_omfDir', str(Path(tmp, 'omf'))):
            def git(*args):
                subprocess.run(['git', '-C', tmp, '-c', 'user.email=test@example.invalid',
                                '-c', 'user.name=Test', *args], check=True, capture_output=True)
            git('init', '-q')
            git('commit', '-q', '--allow-empty', '-m', 'first')
            for tag in ['v1.2.3', 'v1.10.2', 'v2.0.0-preview']:
                git('tag', tag)
            self.assertEqual(web._release_label(), 'Release v1.10.2')
            git('commit', '-q', '--allow-empty', '-m', 'second')
            web._release_label.cache_clear()
            self.assertEqual(web._release_label(), 'Development build')

    def test_login_and_home_display_the_same_version(self):
        with TemporaryDirectory() as tmp, patch.object(web, 'path_manager', web.PathManager(tmp)), \
                patch.object(web, '_release_label', return_value='Release v1.2.3'):
            owner = Path(tmp, 'data/User/owner.json')
            owner.parent.mkdir(parents=True)
            owner.write_text('{"username":"owner"}')
            client = web.app.test_client()
            self.assertIn(b'Release v1.2.3', client.get('/login_page').data)
            with client.session_transaction() as session:
                session['_user_id'] = 'owner'
            self.assertIn(b'Release v1.2.3', client.get('/').data)
