"""Render the network editors as standalone HTML files with bundled assets."""

from base64 import b64encode
from pathlib import Path

from jinja2 import Environment, FileSystemLoader


def _inline_asset(name):
	"""Read a packaged script, stylesheet or image named by the viewer template."""
	root = Path(__file__).resolve().parent / 'static'
	path = (root / name).resolve()
	if not path.is_relative_to(root):
		raise ValueError('Expected a file under static')
	if path.suffix in ('.js', '.css'):
		return path.read_text(encoding='utf-8')
	media_type = {'.gif': 'image/gif', '.ico': 'image/x-icon'}[path.suffix]
	return f'data:{media_type};base64,' + b64encode(path.read_bytes()).decode('ascii')


def render_viewer(template_name, **context):
	"""Keep network data JSON-escaped and preserve the order of feeder keys."""
	templates = Path(__file__).resolve().parent / 'templates'
	env = Environment(loader=FileSystemLoader(templates), autoescape=True)
	env.policies['json.dumps_kwargs'] = {'sort_keys': False}
	return env.get_template(template_name).render(inline_asset=_inline_asset, csrf_token=lambda: '', **context)
