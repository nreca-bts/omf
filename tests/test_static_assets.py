"""Keep public assets usable from both a checkout and an installed OMF package."""
import ast
import json
from pathlib import Path
import re
import sys
import unittest
from unittest.mock import Mock, patch
from urllib.parse import unquote

from jinja2 import Environment, meta

from omf import omfDir
from omf.solvers import weather


ROOT = Path(omfDir)
STATIC = ROOT / 'static'
TEMPLATES = ROOT / 'templates'


class StaticAssetTests(unittest.TestCase):
    def test_public_tree_separates_assets_from_server_files(self):
        for folder in ('js', 'css', 'images', 'vendor', 'data', 'templates', 'examples', 'publicFeeders'):
            self.assertTrue((STATIC / folder).is_dir(), folder)
        # Inspect file names only. Public samples can include data archives and trained models.
        private = {'.env', '.netrc', '.cdsapirc', 'credentials', 'credentials.json', 'id_rsa', 'id_ed25519'}
        server_files = {'.pem', '.key', '.p12', '.pfx', '.py', '.pyc', '.sh', '.bat', '.ps1',
                        '.service', '.whl', '.deb', '.rpm', '.exe', '.msi', '.dmg'}
        for path in STATIC.rglob('*'):
            if not path.is_file():
                continue
            relative = path.relative_to(STATIC)
            self.assertNotEqual(relative.parts[0], 'testFiles', relative)
            self.assertNotIn(path.name.lower(), private, relative)
            self.assertFalse(path.name.lower().startswith('.env.'), relative)
            self.assertNotIn(path.suffix.lower(), server_files, relative)
            if path.parent == STATIC:
                self.assertNotIn(path.suffix.lower(), {'.js', '.css', '.csv', '.json', '.png', '.gif'}, relative)

    def test_example_names_are_grouped_and_url_friendly(self):
        examples = STATIC / 'examples'
        for path in examples.rglob('*'):
            relative = path.relative_to(examples)
            self.assertRegex(path.name, r'^[a-z0-9]+(?:[-.][a-z0-9]+)*$', relative)
            if path.is_file():
                self.assertGreater(len(relative.parts), 1, relative)

    def test_starter_templates(self):
        for filename, keys in [('default-feeder.json', ('tree',)), ('default-network.json', ('bus', 'branch', 'gen'))]:
            template = json.loads((STATIC / 'templates' / filename).read_text(encoding='utf-8'))
            for key in keys:
                self.assertIsInstance(template[key], dict, (filename, key))

    def test_literal_frontend_asset_paths(self):
        # Model headers also embed HTML using {{pathPrefix}}/static/... .
        sources = [ROOT / 'models' / '__neoMetaModel__.py']
        sources += [p for folder in (TEMPLATES, ROOT / 'models') for p in folder.rglob('*.html')]
        sources += [p for folder in ('js', 'css', 'geoJsonMap') for p in (STATIC / folder).rglob('*')
                    if p.suffix in ('.html', '.js', '.css')]
        urls = re.compile(r"""(?:["'`(]|}})/static/([^"'`<>?#{}\s)]+)(?=["'`)#?])""")
        literals = re.compile(
            r"""(?:assets\.(?:script|stylesheet|image)\(\s*"""
            r"""|url_for\(\s*['"]static['"]\s*,\s*filename\s*=\s*)['"]([^'"]+)['"]"""
        )
        for source in sources:
            text = source.read_text(encoding='utf-8')
            for name in urls.findall(text) + literals.findall(text):
                target = STATIC / unquote(name)
                self.assertTrue(target.resolve().is_relative_to(STATIC.resolve()), (source, name))
                # Literal directory prefixes are used for generated download links.
                self.assertTrue(target.is_dir() if name.endswith('/') else target.is_file(), (source, name))

    def test_web_and_model_templates_can_find_their_dependencies(self):
        env = Environment()
        for folder in (ROOT / 'models', TEMPLATES):
            for source in folder.rglob('*.html'):
                tree = env.parse(source.read_text(encoding='utf-8'), filename=str(source))
                for name in meta.find_referenced_templates(tree):
                    if name is not None:
                        self.assertTrue((TEMPLATES / name).is_file(), (source, name))
        web = ast.parse((ROOT / 'web.py').read_bytes())
        for call in ast.walk(web):
            if (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                    and call.func.id == 'render_template' and call.args and isinstance(call.args[0], ast.Constant)):
                self.assertTrue((TEMPLATES / call.args[0].value).is_file(), call.args[0].value)


class WeatherClientTests(unittest.TestCase):
    def test_era5_request_uses_operator_cds_settings(self):
        cdsapi = Mock()
        request = {'variable': ['2m_temperature'], 'year': ['2023']}
        with patch.dict(sys.modules, {'cdsapi': cdsapi}):
            weather.api_request(request, 'temperature.zip')
        cdsapi.Client.assert_called_once_with()
        cdsapi.Client.return_value.retrieve.assert_called_once_with(
            'reanalysis-era5-single-levels', request=request, target='temperature.zip')
