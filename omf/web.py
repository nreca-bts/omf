"""
Serve the OMF web application, including users, feeders, model runs, file management,
API routes, and deployment utilities.
"""

import json, os, hashlib, time, datetime as dt, shutil, csv, sys, platform, errno, io, signal, secrets, base64, hmac, binascii, gzip, codecs, threading
from contextlib import contextmanager, ExitStack
from multiprocessing import Process
from passlib.hash import pbkdf2_sha512
from functools import lru_cache, wraps
from importlib.metadata import PackageNotFoundError, metadata
from flask import (Flask, send_from_directory, request, redirect, render_template, session, abort, jsonify, url_for, g, has_request_context)
import boto3
from jinja2 import Template
import markdown
import dateutil
from subprocess import Popen
import re
from urllib.parse import quote, urlsplit
from werkzeug.exceptions import BadRequest, HTTPException
from werkzeug.local import LocalProxy
from werkzeug.utils import secure_filename
from pathlib import Path
try:
	import fcntl
except:
	#We're on windows, where we don't support file locking.
	fcntl = type('', (), {})()
	def flock(fd, op):
		return
	fcntl.flock = flock
	(fcntl.LOCK_EX, fcntl.LOCK_SH, fcntl.LOCK_UN, fcntl.LOCK_NB) = (0, 0, 0, 0)
try:
	# A dependency on Windows and macOS (pyproject.toml), where it gives the run markers process start times. Without it,
	# Linux reads /proc. Without either, a marker's process is never signalled (see _marker_state).
	import psutil
except ImportError:
	psutil = None
from collections import namedtuple
import omf
from omf import models, omfStats
from omf.solvers import anonymization, comms, distNetViz, geo, transmission, weather
from omf.solvers.gridlabd import feeder, milToGridlab, cymeToGridlab, loadModelingScada, loadModeling
from omf.solvers.gridlabd.loadModelingAmi import writeNewGlmAndPlayers
from omf.solvers.opendss import dssConvert

_omfDir = os.path.dirname(os.path.abspath(__file__))
app = Flask("web", template_folder=os.path.join(_omfDir, "templates"), static_folder=os.path.join(_omfDir, "static"))
URL = "https://omf.coop"

# Ensure HttpOnly flags on cookies (session + remember cookie)
# Explicit even if framework defaults cover session, to satisfy security review.
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['REMEMBER_COOKIE_HTTPONLY'] = True
app.config['REMEMBER_COOKIE_DURATION'] = dt.timedelta(days=7)  # Expire remember_token after 1 week
# The map editor saves a whole feeder as one form field, about 20 MB for the largest public feeder. Flask 3.1
# caps form fields at 500 KB by default, which made saves fail for most feeders. Werkzeug holds a field in memory,
# and the CSRF check reads the form before any login check, so keep the cap close to what the editor needs.
app.config['MAX_FORM_MEMORY_SIZE'] = 32 * 1024 * 1024
# Uploads are spooled to disk before any route runs, so bound the whole body too. The largest real upload, a
# transformerPairing run that sends its three AMI files, is about 120 MB. Visitors who are not logged in only send
# small forms (log in, sign up, password reset), so limit_request_size holds them to a much lower limit.
app.config['MAX_CONTENT_LENGTH'] = 512 * 1024 * 1024
ANONYMOUS_MAX_CONTENT_LENGTH = 1024 * 1024

STRICT_TRANSPORT_SECURITY_HEADER = 'max-age=31536000'

COMPRESS_MIN_SIZE = 500
COMPRESS_MIMETYPES = {
	'text/html',
	'text/css',
	'text/plain',
	'text/xml',
	'text/csv',
	'application/json',
	'application/javascript',
	'application/x-javascript',
	'application/xml',
	'image/svg+xml'
}

OMF_STATS_LOG_NAMES = ('omf.access.log', 'omf.error.log')
OMF_STATS_DEFAULT_LOG_LINES = 250
OMF_STATS_MAX_LOG_LINES = 1000
OMF_STATS_FILES = ('model_db_stats.png', 'traffic_log_stats.png', 'ipLoc.html')
OMF_STATS_LOCK_NAME = 'omfStats.lock'


def _add_vary_header(response, value):
	"""
	Internal helper for web add vary header processing.
	"""
	current_vary = response.headers.get('Vary')
	if not current_vary:
		response.headers['Vary'] = value
		return
	if value.lower() not in [x.strip().lower() for x in current_vary.split(',')]:
		response.headers['Vary'] = current_vary + ', ' + value


def _is_compressible_mimetype(mimetype):
	"""
	Internal helper for web is compressible mimetype processing.
	"""
	return (
		mimetype.startswith('text/') or
		mimetype in COMPRESS_MIMETYPES or
		mimetype.endswith('+json') or
		mimetype.endswith('+xml')
	)


def _bounded_log_line_count():
	"""
	Internal helper for web bounded log line count processing.
	"""
	try:
		line_count = int(request.args.get('lines', OMF_STATS_DEFAULT_LOG_LINES))
	except (TypeError, ValueError):
		line_count = OMF_STATS_DEFAULT_LOG_LINES
	return max(1, min(line_count, OMF_STATS_MAX_LOG_LINES))


def _read_last_lines(path, line_count):
	'''
	Return the last line_count lines of a file as reading it in text mode would give them (lines end at LF, CRLF or CR;
	UTF-8 with bad bytes replaced), but read backward from the end, so a large log costs no more than its tail.
	'''
	with open(path, 'rb') as f:
		end = f.seek(0, os.SEEK_END)
		block = 64 * 1024
		while True:
			start = max(0, end - block)
			f.seek(start)
			data = f.read(end - start)
			# More line breaks than lines wanted: the first, possibly partial, line can be dropped.
			if start == 0 or data.count(b'\n') + data.count(b'\r') - data.count(b'\r\n') > line_count:
				break
			block *= 2
	lines = data.decode('utf-8', errors='replace').replace('\r\n', '\n').replace('\r', '\n').split('\n')
	if lines[-1] == '':
		lines.pop()
	if start > 0:
		lines.pop(0)
	return lines[-line_count:]


def _tail_log_file(log_name, line_count):
	"""
	Internal helper for web tail log file processing.
	"""
	log_path = os.path.join(_omfDir, log_name)
	log_info = {
		'name': log_name,
		'path': log_path,
		'lines': [],
		'exists': os.path.exists(log_path),
		'size': 0,
		'modified': None,
		'error': None
	}
	if not log_info['exists']:
		log_info['error'] = 'Log file not found.'
		return log_info
	try:
		stat = os.stat(log_path)
		log_info['size'] = stat.st_size
		log_info['modified'] = dt.datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M:%S')
		log_info['lines'] = _read_last_lines(log_path, line_count)
	except OSError as e:
		log_info['error'] = str(e)
	return log_info


def _get_omf_stats_logs():
	"""
	Internal helper for web get omf stats logs processing.
	"""
	line_count = _bounded_log_line_count()
	return {
		'line_count': line_count,
		'max_line_count': OMF_STATS_MAX_LOG_LINES,
		'logs': [_tail_log_file(log_name, line_count) for log_name in OMF_STATS_LOG_NAMES]
	}


def _omf_stats_regen_started():
	'''
	Return when the running stats regeneration started, or None when none is running. The regeneration holds a lock on
	OMF_STATS_LOCK_NAME, which every gunicorn worker can test and which goes away with the process, even if it dies.
	'''
	lock_path = os.path.join(_omfDir, OMF_STATS_LOCK_NAME)
	try:
		with open(lock_path) as lock_file:
			fcntl.flock(lock_file, fcntl.LOCK_SH | fcntl.LOCK_NB)
	except BlockingIOError:
		return dt.datetime.fromtimestamp(os.path.getmtime(lock_path)).strftime('%Y-%m-%d %H:%M:%S')
	except OSError:
		pass
	return None


def _regen_omf_stats():
	'''Regenerate the stats files while holding the lock that shows every worker a regeneration is running.'''
	lock_path = os.path.join(_omfDir, OMF_STATS_LOCK_NAME)
	with open(lock_path, 'a') as lock_file:
		# A page load holds a shared lock for an instant to see whether a regeneration is running, so only a lock that
		# stays taken for a second means another regeneration holds it.
		for _ in range(100):
			try:
				fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
				break
			except BlockingIOError:
				time.sleep(0.01)
		else:
			return # Another worker started one first.
		os.utime(lock_path) # Record when it started.
		omfStats.genAllImages()


def _get_omf_stats_images():
	'''
	Return URLs for the generated stats files that exist, cache-busted by modification time, when the newest was
	written, and when a regeneration that is still running started.
	'''
	urls, generated = {}, None
	for name in OMF_STATS_FILES:
		try:
			mtime = os.path.getmtime(os.path.join(_omfDir, name))
		except OSError:
			continue
		urls[name] = url_for('omfStatsFile', name=name, v=int(mtime))
		generated = max(generated or mtime, mtime)
	return {
		'stats_urls': urls,
		'stats_generated': dt.datetime.fromtimestamp(generated).strftime('%Y-%m-%d %H:%M:%S') if generated else None,
		'stats_regen_started': _omf_stats_regen_started()
	}


@app.after_request
def add_security_headers(response):
	'''Add browser-enforced HTTPS policy for production TLS endpoints.'''
	response.headers.setdefault('Strict-Transport-Security', STRICT_TRANSPORT_SECURITY_HEADER)
	return response


@app.after_request
def gzip_response(response):
	'''Gzip eligible responses without depending on flask-compress.'''
	if response.status_code < 200 or response.status_code in (204, 206, 304):
		return response
	if response.direct_passthrough or response.is_streamed:
		return response
	if response.headers.get('Content-Encoding'):
		return response
	if not _is_compressible_mimetype(response.mimetype or ''):
		return response
	data = response.get_data()
	if len(data) < COMPRESS_MIN_SIZE:
		return response
	_add_vary_header(response, 'Accept-Encoding')
	if not request.accept_encodings['gzip']:
		return response
	compressed = gzip.compress(data)
	if len(compressed) >= len(data):
		return response
	response.set_data(compressed)
	response.headers['Content-Encoding'] = 'gzip'
	response.headers['Content-Length'] = str(len(compressed))
	return response


class _AnonymousUser:
	"""
	Represent  anonymous user data used by this OMF workflow.
	"""
	username = None
	is_authenticated = False
	is_active = False
	is_anonymous = True

	def get_id(self):
		"""
		Return the id needed by this workflow.
		"""
		return None


class _LoginManager:
	"""
	Represent  login manager data used by this OMF workflow.
	"""
	def __init__(self):
		"""
		Internal helper for web init processing.
		"""
		self.login_view = None
		self._user_callback = None

	def init_app(self, app):
		"""
		Implement init app behavior for _LoginManager instances.
		"""
		app.after_request(_update_remember_cookie)

	def user_loader(self, callback):
		"""
		Implement user loader behavior for _LoginManager instances.
		"""
		self._user_callback = callback
		return callback


def _login_cookie_secret():
	"""
	Internal helper for web login cookie secret processing.
	"""
	secret = app.secret_key or ''
	if isinstance(secret, bytes):
		return secret
	return str(secret).encode('utf-8')


def _encode_remember_cookie(user_id):
	"""
	Internal helper for web encode remember cookie processing.
	"""
	payload = base64.urlsafe_b64encode(str(user_id).encode('utf-8')).decode('ascii').rstrip('=')
	signature = hmac.new(_login_cookie_secret(), payload.encode('ascii'), hashlib.sha512).hexdigest()
	return payload + '|' + signature


def _decode_remember_cookie(cookie_value):
	"""
	Internal helper for web decode remember cookie processing.
	"""
	try:
		payload, signature = str(cookie_value).split('|', 1)
	except ValueError:
		return None
	expected = hmac.new(_login_cookie_secret(), payload.encode('ascii'), hashlib.sha512).hexdigest()
	if not secrets.compare_digest(signature, expected):
		return None
	try:
		padding = '=' * (-len(payload) % 4)
		return base64.urlsafe_b64decode((payload + padding).encode('ascii')).decode('utf-8')
	except (binascii.Error, UnicodeDecodeError):
		return None


def _remember_cookie_name():
	"""
	Internal helper for web remember cookie name processing.
	"""
	return app.config.get('REMEMBER_COOKIE_NAME', 'remember_token')


def _remember_cookie_duration_seconds():
	"""
	Internal helper for web remember cookie duration seconds processing.
	"""
	duration = app.config.get('REMEMBER_COOKIE_DURATION', dt.timedelta(days=365))
	if isinstance(duration, dt.timedelta):
		return int(duration.total_seconds())
	return int(duration)


def _update_remember_cookie(response):
	"""
	Internal helper for web update remember cookie processing.
	"""
	action = session.pop('_remember', None)
	cookie_name = _remember_cookie_name()
	cookie_path = app.config.get('REMEMBER_COOKIE_PATH', '/')
	if action == 'set':
		user_id = session.get('_user_id')
		if user_id:
			response.set_cookie(
				cookie_name,
				_encode_remember_cookie(user_id),
				max_age=_remember_cookie_duration_seconds(),
				path=cookie_path,
				secure=request.is_secure,
				httponly=app.config.get('REMEMBER_COOKIE_HTTPONLY', True),
				samesite=app.config.get('REMEMBER_COOKIE_SAMESITE', 'Lax')
			)
	elif action == 'clear':
		response.delete_cookie(cookie_name, path=cookie_path)
	return response


def _get_current_user():
	"""
	Internal helper for web get current user processing.
	"""
	if not has_request_context():
		return _AnonymousUser()
	if hasattr(g, '_login_user'):
		return g._login_user
	user = None
	user_id = session.get('_user_id')
	if not user_id:
		remember_cookie = request.cookies.get(_remember_cookie_name(), '')
		user_id = _decode_remember_cookie(remember_cookie)
		if user_id:
			session['_user_id'] = user_id
		elif remember_cookie:
			session['_remember'] = 'clear'
	if user_id and login_manager._user_callback is not None:
		user = login_manager._user_callback(user_id)
	if user is None:
		session.pop('_user_id', None)
		if user_id:
			session['_remember'] = 'clear'
		user = _AnonymousUser()
	g._login_user = user
	return user


def _is_authenticated(user):
	"""
	Internal helper for web is authenticated processing.
	"""
	is_authenticated = user.is_authenticated
	if callable(is_authenticated):
		return is_authenticated()
	return bool(is_authenticated)


def login_user(user, remember=False):
	"""
	Perform login user processing for OMF helper-library workflows.
	"""
	user_id = user.get_id()
	if user_id is None:
		return False
	session['_user_id'] = str(user_id)
	session['_fresh'] = True
	g._login_user = user
	session['_remember'] = 'set' if remember else 'clear'
	return True


def logout_user():
	"""
	Perform logout user processing for OMF helper-library workflows.
	"""
	session.pop('_user_id', None)
	session.pop('_fresh', None)
	session['_remember'] = 'clear'
	g._login_user = _AnonymousUser()


def login_required(func):
	"""
	Perform login required processing for OMF helper-library workflows.
	"""
	@wraps(func)
	def decorated_view(*args, **kwargs):
		if _is_authenticated(current_user):
			return func(*args, **kwargs)
		if login_manager.login_view:
			next_url = request.full_path if request.query_string else request.path
			return redirect(url_for(login_manager.login_view, next=next_url))
		abort(401)
	return decorated_view


current_user = LocalProxy(_get_current_user)

PASSWORD_DIGEST_SECRET_ENV = 'OMF_PASSWORD_DIGEST_KEY'
PASSWORD_DIGEST_PREFIX = 'omf_pwd_v1$'
PASSWORD_HASH_PBKDF2_ROUNDS = 210000
PASSWORD_DIGEST_PBKDF2_ROUNDS = 200000
PASSWORD_DIGEST_SALT_BYTES = 16
PASSWORD_DIGEST_NONCE_BYTES = 16
PASSWORD_DIGEST_TAG_BYTES = 32
_PASSWORD_HASHER = pbkdf2_sha512.using(rounds=PASSWORD_HASH_PBKDF2_ROUNDS)


###################################################
# HELPER FUNCTIONS
###################################################


def _safe_list_dir(path):
	''' Helper function that returns [] for dirs that don't exist. Otherwise new users can cause exceptions. '''
	try: return [x for x in os.listdir(path) if not x.startswith(".")]
	except:	return []


def _get_data_names():
	''' Query the OMF datastore to get names of all objects.'''
	try:
		currUser = User.cu()
	except:
		currUser = "public"
	climates = [x[:-5] for x in _safe_list_dir(os.path.join(_omfDir, 'data', 'Climate')) if x.endswith('.tmy2')]
	feeders = []
	circuitFiles = []
	for (dirpath, dirnames, filenames) in os.walk(os.path.join(_omfDir, "data", "Model", currUser)):
		for fname in filenames:
			if fname.endswith('.omd') and fname != 'feeder.omd':
				feeders.append({'name': fname[:-4], 'model': dirpath.split('/')[-1]})
			# TODO: possibly expand circuit file editor to include more than just openDSS files
			elif fname.endswith('.dss') and fname != 'feeder.dss':
				# circuitFiles.append({'name': fname[:-4], 'model': dirpath.split('/')[-1]})
				circuitFiles.append({'name': fname, 'model': dirpath.split('/')[-1]})
	networks = []
	for (dirpath, dirnames, filenames) in os.walk(os.path.join(_omfDir, "scratch", "transmission", "outData")):
		for fname in filenames:
			if fname.endswith('.omt') and fname != 'feeder.omt':
				networks.append({'name': fname[:-4], 'model': 'DRPOWER'})
	# Public feeders too.
	publicFeeders = []
	for (dirpath, dirnames, filenames) in os.walk(os.path.join(_omfDir, "static", "publicFeeders")):
		for fname in filenames:
			if fname.endswith('.omd') and fname != 'feeder.omd':
				publicFeeders.append({'name': fname[:-4], 'model': dirpath.split('/')[-1]})
	return {"climates":sorted(climates), "feeders":feeders, "networks":networks, "publicFeeders":publicFeeders, "currentUser":currUser}


ALLOWED_ORIGINS = {
	"https://omf.coop",
	"https://www.omf.coop",
	"http://localhost:5001",
	"http://127.0.0.1:5001"
}


def _is_same_origin():
	"""
	Internal helper for web is same origin processing.
	"""
	origin = request.headers.get("Origin")
	if origin:
		return origin in ALLOWED_ORIGINS
	# Fallback to Referer (some clients may omit Origin)
	referer = request.headers.get("Referer", "")
	return any(referer.startswith(o + "/") for o in ALLOWED_ORIGINS)


def _get_request_csrf_token():
	'''Return a CSRF token supplied via header, form body, or JSON body.'''
	token = request.headers.get('X-CSRFToken') or request.headers.get('X-CSRF-Token')
	if token:
		return token
	token = request.form.get('_csrf_token')
	if token:
		return token
	if request.is_json:
		payload = request.get_json(silent=True)
		if isinstance(payload, dict):
			return payload.get('_csrf_token')
	return None


def _csrf_failure_response():
	'''Return a JSON error for AJAX/API requests, otherwise abort with 403.'''
	if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
		return jsonify(error='CSRF validation failed.'), 403
	abort(403)


@app.before_request
def only_same_origin():
	"""
	Perform only same origin processing for OMF helper-library workflows.
	"""
	if request.method in ("POST", "PUT", "PATCH", "DELETE"):
		if not _is_same_origin():
			abort(403)


@app.before_request
def limit_request_size():
	'''Answer 413 to a body over its limit. Hooks run in the order they are defined, so this runs before
	protect_against_csrf reads the form, which spools uploads to disk. A chunked body declares no length, so a
	visitor's is refused (browsers never send one), and Werkzeug 2.3 and later read a logged-in user's no further
	than MAX_CONTENT_LENGTH.'''
	length = request.content_length or 0
	chunked = 'chunked' in request.headers.get('Transfer-Encoding', '').lower()
	if (length > ANONYMOUS_MAX_CONTENT_LENGTH or chunked) and not _current_user_is_authenticated():
		message = f'Upload too large. The limit is {ANONYMOUS_MAX_CONTENT_LENGTH // (1024 * 1024)} MB when you are not logged in.'
	elif length > app.config['MAX_CONTENT_LENGTH']:
		message = f'Upload too large. The limit is {app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)} MB.'
	else:
		return
	if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
		return jsonify(error=message), 413
	return message, 413, {'Content-Type': 'text/plain'}


class PathManager:
	'''Manages safe file paths and prevents CWE-22 Path Traversal.'''

	class PathTraversalError(Exception):
		pass

	def __init__(self, root):
		# Establish the absolute, resolved root jail
		"""
		Internal helper for web init processing.
		"""
		self._root = Path(root).resolve()

	_WINDOWS_RESERVED = frozenset(
		['CON', 'PRN', 'AUX', 'NUL'] +
		[f'COM{i}' for i in range(1, 10)] +
		[f'LPT{i}' for i in range(1, 10)]
	)
	_WINDOWS_ILLEGAL = set('<>:"|?*')

	def _sanitize_component(self, part):
		'''Sanitize a single path component: block traversal while preserving
		legitimate characters (spaces, _, @, parens, etc.).'''
		s = str(part) if part is not None else ""
		s = s.replace('\x00', '')
		s = ''.join(c for c in s if ord(c) < 128 and c not in self._WINDOWS_ILLEGAL)
		s = s.strip()
		if '/' in s or '\\' in s:
			raise self.PathTraversalError(f"Path separator in component: '{part}'")
		if s == '..' or s == '.':
			raise self.PathTraversalError(f"Traversal component: '{part}'")
		if s.startswith('.'):
			raise self.PathTraversalError(f"Leading dot in component: '{part}'")
		if s.split('.')[0].upper() in self._WINDOWS_RESERVED:
			raise self.PathTraversalError(f"Windows reserved name in component: '{part}'")
		return s

	def join(self, *parts):
		"""
		Implement join behavior for PathManager instances.
		"""
		full_path = self._root
		for p in parts:
			safe_p = self._sanitize_component(p)
			if not safe_p and (str(p) if p is not None else "").strip():
				raise self.PathTraversalError(f"Input '{p}' resulted in an empty or invalid filename.")
			if safe_p:
				full_path = full_path / safe_p
		# Normalize without following symlinks (resolve() breaks symlinked dirs)
		normalized = Path(os.path.normpath(str(full_path)))
		try:
			normalized.relative_to(self._root)
		except ValueError:
			raise self.PathTraversalError("Path traversal attempted: Final path escaped root directory.")
		return str(normalized)


@app.errorhandler(PathManager.PathTraversalError)
def _handle_pathtraversalerror(e):
	"""
	Internal helper for web handle pathtraversalerror processing.
	"""
	return 'Bad Request', 400


path_manager = PathManager(_omfDir)
docs_path_manager = PathManager(os.path.join(_omfDir, "docs"))


def _is_storable_username(name):
	'''Return True only when the file layer keeps this name exactly as given.

	The user file and model folder for a name are built with path_manager, which
	drops characters it cannot store (<>:"|?* , non-ASCII, NUL) and trims
	surrounding whitespace. When it does, a name an identity or collision check
	reads as new or distinct is written and read back under some other, existing
	name. Accepting a name only when it survives that step unchanged keeps the
	name the app checks and the name on disk the same, so one account's files
	cannot be reached or overwritten through a different spelling of its name.'''
	# Windows strips trailing dots from the model directory, but not from name + '.json'.
	if not isinstance(name, str) or not name or name.endswith('.'):
		return False
	try:
		return path_manager._sanitize_component(name) == name
	except PathManager.PathTraversalError:
		return False


DOC_PATH_ALIASES = {
	"Other-~-Walkthrough-of-a-Solar-Analysis": "Models-~-solarEngineering",
	"Models-~-modelSkeleton": "Dev-~-How-to-Create-Your-First-Model-Type",
}


def _normalize_doc_path(doc_path):
	'''Normalize old GitHub wiki page slugs to migrated markdown filenames.'''
	doc_path = (doc_path or "").strip("/")
	if doc_path == "":
		return "README"
	doc_path = doc_path.replace("Models:-~-", "Models-~-")
	doc_path = doc_path.replace("Models:-", "Models-~-")
	doc_path = doc_path.replace("Tools-~-", "Other-~-")
	if doc_path == "Home":
		return "README"
	# Doc links end in .md, so look old names up without their extension and keep it on the new name.
	root, ext = os.path.splitext(doc_path)
	if root in DOC_PATH_ALIASES:
		return DOC_PATH_ALIASES[root] + ext
	if root.startswith("Models-~-"):
		name = root.removeprefix("Models-~-")
		model = models.get_model(name)
		# Keep a dedicated comparison guide when it exists.
		if model and name != model.modelName and not Path(_omfDir, "docs", root + ".md").is_file():
			return "Models-~-" + model.modelName + ext
	return doc_path


def _safe_docs_path(doc_path):
	"""
	Internal helper for web safe docs path processing.
	"""
	path_pieces = [piece for piece in doc_path.split("/") if piece]
	return docs_path_manager.join(*path_pieces)


def _get_doc_candidates(doc_path):
	"""
	Internal helper for web get doc candidates processing.
	"""
	doc_path = _normalize_doc_path(doc_path)
	candidates = [doc_path]
	root, ext = os.path.splitext(doc_path)
	if ext == "":
		candidates.append(doc_path + ".md")
		if doc_path.endswith("2"):
			candidates.extend([doc_path[:-1], doc_path[:-1] + ".md"])
	candidates.append(os.path.join(doc_path, "README.md"))
	return candidates


def _resolve_doc_path(doc_path):
	"""
	Internal helper for web resolve doc path processing.
	"""
	for candidate in _get_doc_candidates(doc_path):
		try:
			full_path = _safe_docs_path(candidate)
		except PathManager.PathTraversalError:
			continue
		if os.path.isfile(full_path):
			return full_path
	return None


def _doc_title(markdown_text, source_path):
	"""
	Internal helper for web doc title processing.
	"""
	for line in markdown_text.splitlines():
		line = line.strip()
		if line.startswith("# "):
			return line[2:].strip()
	return os.path.splitext(os.path.basename(source_path))[0].replace("-~-", ": ").replace("-", " ")


def _render_markdown_doc(source_path):
	"""
	Internal helper for web render markdown doc processing.
	"""
	with open(source_path, "r", encoding="utf-8") as doc_file:
		markdown_text = doc_file.read()
	content = markdown.markdown(
		markdown_text,
		extensions=["extra", "sane_lists", "toc"],
		output_format="html5")
	return render_template("docs.html", title=_doc_title(markdown_text, source_path), content=content)


@lru_cache(maxsize=1)
def _release_label():
	"""Report only a tag on this checkout's exact revision, including lightweight releases."""
	import subprocess
	root = Path(_omfDir).parent
	if (root / '.git').exists():
		try:
			tags = subprocess.check_output(['git', '-C', str(root), 'tag', '--points-at', 'HEAD',
				'--sort=-version:refname'], stderr=subprocess.DEVNULL, text=True, timeout=3)
			for name in tags.splitlines():
				if re.fullmatch(r'v[0-9]+[.][0-9]+[.][0-9]+', name):
					return 'Release ' + name
		except (OSError, subprocess.SubprocessError, UnicodeError):
			pass
		return 'Development build'
	try:
		return 'Package ' + metadata('omf')['Version']
	except (PackageNotFoundError, KeyError, TypeError):
		return 'Development build'


def _render_login_catalog():
	'''Render the trusted README catalog from a checkout or installed package.'''
	readme = Path(_omfDir).parent / 'readme.md'
	if readme.is_file():
		readme_text = readme.read_text(encoding='utf-8')
	else:
		try:
			readme_text = metadata('omf').get('Description', '')
		except PackageNotFoundError:
			return ''

	_, start, remainder = readme_text.partition('<!-- omf-catalog:start -->')
	catalog, end, _ = remainder.partition('<!-- omf-catalog:end -->')
	if not start or not end:
		return ''

	# README links use checkout paths. The app serves the same files under /docs.
	catalog = re.sub(
		r'\]\(\./omf/docs/([^)\s]+)\)',
		lambda link: '](' + url_for('docs', doc_path=link[1]) + ')',
		catalog)
	html = markdown.markdown(catalog, extensions=['tables'], output_format='html5')
	return html.replace('<img ', '<img loading="lazy" ')


def _get_model_module(model_type):
	"""Only registered models can handle a request."""
	model = models.get_model(model_type)
	if model is None:
		abort(400)
	return model


def _get_model_metadata(owner, model_name):
	"""
	Internal helper for web get model metadata processing.
	"""
	filepath = path_manager.join("data", "Model", owner, model_name, "allInputData.json")
	with locked_open(filepath) as f:
		model_metadata = json.load(f)
	return model_metadata


###################################################
# AUTHENTICATION AND USER FUNCTIONS
###################################################


def _get_password_digest_secret():
	'''Return the password-digest encryption secret from runtime config, or None if encryption is disabled. '''
	configured_secret = os.environ.get(PASSWORD_DIGEST_SECRET_ENV) or globals().get('PASSWORD_DIGEST_KEY')
	if configured_secret:
		return str(configured_secret).encode('utf-8')
	return None


def _password_digest_encryption_enabled():
	"""
	Internal helper for web password digest encryption enabled processing.
	"""
	return _get_password_digest_secret() is not None


def _is_encrypted_password_digest(password_digest):
	"""
	Internal helper for web is encrypted password digest processing.
	"""
	return isinstance(password_digest, str) and password_digest.startswith(PASSWORD_DIGEST_PREFIX)


def _derive_password_digest_keys(salt):
	"""
	Internal helper for web derive password digest keys processing.
	"""
	secret = _get_password_digest_secret()
	if secret is None:
		raise ValueError('Password digest encryption secret is not configured.')
	key_material = hashlib.pbkdf2_hmac(
		'sha256',
		secret,
		salt,
		PASSWORD_DIGEST_PBKDF2_ROUNDS,
		dklen=64
	)
	return key_material[:32], key_material[32:]


def _password_digest_keystream(enc_key, nonce, length):
	"""
	Internal helper for web password digest keystream processing.
	"""
	stream = bytearray()
	counter = 0
	while len(stream) < length:
		stream.extend(hmac.new(enc_key, nonce + counter.to_bytes(8, 'big'), hashlib.sha256).digest())
		counter += 1
	return bytes(stream[:length])


def encrypt_password_digest(password_digest):
	'''
	Encrypt a stored password hash using an authenticated envelope built from PBKDF2-HMAC-SHA256 and HMAC-SHA256.
	If no encryption secret is configured, the plaintext digest is returned unchanged.
	'''
	if not password_digest or _is_encrypted_password_digest(password_digest) or not _password_digest_encryption_enabled():
		return password_digest
	plaintext = str(password_digest).encode('utf-8')
	salt = secrets.token_bytes(PASSWORD_DIGEST_SALT_BYTES)
	nonce = secrets.token_bytes(PASSWORD_DIGEST_NONCE_BYTES)
	enc_key, mac_key = _derive_password_digest_keys(salt)
	keystream = _password_digest_keystream(enc_key, nonce, len(plaintext))
	ciphertext = bytes(a ^ b for a, b in zip(plaintext, keystream))
	payload = salt + nonce + ciphertext
	tag = hmac.new(mac_key, payload, hashlib.sha256).digest()
	return PASSWORD_DIGEST_PREFIX + base64.urlsafe_b64encode(payload + tag).decode('ascii')


def decrypt_password_digest(password_digest):
	'''Return the plaintext password hash from either a legacy plaintext value or an encrypted value. '''
	if not password_digest or not _is_encrypted_password_digest(password_digest):
		return password_digest
	if not _password_digest_encryption_enabled():
		raise ValueError('Encrypted password digest requires {} to be configured.'.format(PASSWORD_DIGEST_SECRET_ENV))
	encoded_payload = password_digest[len(PASSWORD_DIGEST_PREFIX):].encode('ascii')
	raw_payload = base64.urlsafe_b64decode(encoded_payload)
	minimum_length = PASSWORD_DIGEST_SALT_BYTES + PASSWORD_DIGEST_NONCE_BYTES + PASSWORD_DIGEST_TAG_BYTES
	if len(raw_payload) < minimum_length:
		raise ValueError('Encrypted password digest is malformed.')
	salt_end = PASSWORD_DIGEST_SALT_BYTES
	nonce_end = salt_end + PASSWORD_DIGEST_NONCE_BYTES
	tag_start = len(raw_payload) - PASSWORD_DIGEST_TAG_BYTES
	salt = raw_payload[:salt_end]
	nonce = raw_payload[salt_end:nonce_end]
	ciphertext = raw_payload[nonce_end:tag_start]
	tag = raw_payload[tag_start:]
	enc_key, mac_key = _derive_password_digest_keys(salt)
	expected_tag = hmac.new(mac_key, salt + nonce + ciphertext, hashlib.sha256).digest()
	if not secrets.compare_digest(tag, expected_tag):
		raise ValueError('Encrypted password digest failed integrity validation.')
	keystream = _password_digest_keystream(enc_key, nonce, len(ciphertext))
	plaintext = bytes(a ^ b for a, b in zip(ciphertext, keystream))
	return plaintext.decode('utf-8')


def verify_user_password(password, user_json):
	'''Verify a login password against a legacy or encrypted stored password digest. '''
	stored_digest = user_json.get('password_digest')
	if not stored_digest:
		return False
	try:
		return pbkdf2_sha512.verify(password, decrypt_password_digest(stored_digest))
	except (TypeError, ValueError, UnicodeDecodeError, binascii.Error):
		return False


def set_user_password_digest(user_json, password):
	'''Hash a password and store the resulting digest in encrypted form. '''
	user_json['password_digest'] = encrypt_password_digest(_PASSWORD_HASHER.hash(password))


def migrate_legacy_user_password_digests(usernames=None):
	'''
	Encrypt legacy plaintext password digests in data/User/*.json.
	Pass a username string, an iterable of usernames, or leave usernames=None to migrate every user file.
	Returns a summary dict with migrated, skipped, and failed usernames. If no secret is configured,
	plaintext digests are left unchanged and reported as skipped.
	'''
	user_dir = path_manager.join('data', 'User')
	if usernames is None:
		target_usernames = [filename[:-5] for filename in _safe_list_dir(user_dir) if filename.endswith('.json')]
	elif isinstance(usernames, str):
		target_usernames = [usernames]
	else:
		target_usernames = list(usernames)
	results = {'migrated': [], 'skipped': [], 'failed': []}
	for username in target_usernames:
		user_filepath = os.path.join(user_dir, username + '.json')
		if not os.path.isfile(user_filepath):
			results['failed'].append(username)
			continue
		try:
			with locked_open(user_filepath) as f:
				user_json = json.load(f)
			stored_digest = user_json.get('password_digest')
			if not stored_digest or _is_encrypted_password_digest(stored_digest):
				results['skipped'].append(username)
				continue
			if not _password_digest_encryption_enabled():
				results['skipped'].append(username)
				continue
			user_json['password_digest'] = encrypt_password_digest(stored_digest)
			with locked_open(user_filepath, 'r+') as f:
				f.seek(0)
				f.truncate(0)
				json.dump(user_json, f, indent=4)
			results['migrated'].append(username)
		except Exception:
			results['failed'].append(username)
	return results


class User:
	"""
	Represent an authenticated OMF web user loaded from persisted user metadata.
	"""
	def __init__(self, jsonBlob):
		"""
		Initialize the user wrapper from a stored user JSON object.
		"""
		self.username = jsonBlob["username"]

	# Required login user functions.
	def is_admin(self):
		"""
		Return whether this user has OMF administrator privileges.
		"""
		return self.username == "admin"

	def get_id(self):
		"""
		Return the stable login identifier for this user.
		"""
		return self.username

	def is_authenticated(self):
		"""
		Return whether this user represents an authenticated session.
		"""
		return True

	def is_active(self):
		"""
		Return whether this user account is active for login purposes.
		"""
		return True

	def is_anonymous(self):
		"""
		Return whether this user is the anonymous-user placeholder.
		"""
		return False

	@classmethod
	def cu(self):
		"""Returns current user's username"""
		return current_user.username


def cryptoRandomString():
	''' Generate a cryptographically secure random string for signing/encrypting cookies. '''
	ck = globals().get('COOKIE_KEY')
	if ck:
		return ck
	return secrets.token_hex(32)


login_manager = _LoginManager()
login_manager.init_app(app)
login_manager.login_view = "login_page"
app.secret_key = cryptoRandomString()


def csrf_token():
	'''Return the current session CSRF token, creating it if needed.'''
	if '_csrf_token' not in session:
		session['_csrf_token'] = secrets.token_urlsafe(32)
	return session['_csrf_token']


app.jinja_env.globals['csrf_token'] = csrf_token
# Keep key order in tojson output. The map editor saves feeders back in the order it receives them, and OpenDSS property order can matter.
app.jinja_env.policies['json.dumps_kwargs'] = {'sort_keys': False}


@app.before_request
def protect_against_csrf():
	'''Require a valid CSRF token on all state-changing requests.'''
	if request.method not in ('POST', 'PUT', 'PATCH', 'DELETE'):
		return
	expected_token = session.get('_csrf_token')
	provided_token = _get_request_csrf_token()
	if not expected_token or not provided_token or not secrets.compare_digest(str(provided_token), str(expected_token)):
		return _csrf_failure_response()


@app.after_request
def set_csrf_cookie(response):
	'''Expose the CSRF token to same-origin JavaScript for AJAX/header submission.'''
	token = csrf_token()
	response.set_cookie(
		'_csrf_token',
		token,
		samesite='Lax',
		secure=request.is_secure,
		httponly=False,
		path='/'
	)
	return response


def _send_email(recipient, subject, message):
	"""
	Internal helper for web send email processing.
	"""
	c = boto3.client('ses', region_name='us-east-1')
	email_content = {
		'Source': 'admin@omf.coop',
		'Destination': {'ToAddresses': [recipient]},
		'Message': {
			'Subject': {'Data': subject, 'Charset': 'UTF-8'},
			'Body': {'Text': {'Data': message, 'Charset': 'UTF-8' }}
		}
	}
	c.send_email(**email_content)


def _send_link(email, message, u=None):
	'''Send message to email using Amazon SES.'''
	if u is None:
		u = {}
	try:
		reg_key = secrets.token_hex(32)
		_send_email(email, 'OMF Registration Link', message.replace('reg_link', URL + '/register/' + quote(email, safe='') + '/' + reg_key))
		u["reg_key"] = reg_key
		u["timestamp"] = dt.datetime.strftime(dt.datetime.now(), format="%c")
		u["registered"] = False
		u["email"] = email
		with locked_open(path_manager.join('data', 'User',email + '.json'), 'w') as f:
			json.dump(u, f, indent=4)
		return "Success"
	except:
		return "Failed"


@login_manager.user_loader
def load_user(username):
	'''Return the current user instance, or None if the account no longer exists.'''
	# A session identity must be a name the file layer keeps verbatim, so a cookie
	# carrying some other spelling cannot resolve onto another account's user file.
	if not _is_storable_username(username):
		return None
	try:
		with locked_open(path_manager.join('data', 'User', username + '.json')) as f:
			data = json.load(f)
		return User(data)
	except (FileNotFoundError, PathManager.PathTraversalError):
		return None


def _is_safe_url(target: str) -> bool:
	''' Return True only for redirects that stay inside this app. '''
	if not target:
		return True
	if not isinstance(target, str):
		return False
	target = target.strip()
	if not target:
		return True
	if any(ord(ch) < 32 or ord(ch) == 127 for ch in target): # reject URLs with control characters
		return False
	if '\\' in target:
		return False
	parts = urlsplit(target)
	if parts.scheme or parts.netloc:
		return False
	return target.startswith('/') and not target.startswith('//')


def _safe_redirect(target: str):
	"""Redirect to target if safe, else fallback to '/'."""
	if not _is_safe_url(target):
		target = '/'
	# Normalize empty
	if not target:
		target = '/'
	return redirect(target)


def _current_user_is_authenticated():
	'''Return whether the current request has an authenticated user.'''
	return _is_authenticated(current_user)


def _account_name(name):
	"""Resolve the spelling stored on disk, preferring an exact account match."""
	if not _is_storable_username(name):
		return None
	names = _safe_list_dir(path_manager.join('data', 'User'))
	matches = [f[:-5] for f in names if f.endswith('.json') and f[:-5].lower() == name.lower()]
	if name in matches:
		return name
	if len(matches) > 1:
		raise BadRequest('Please use the exact spelling of your account name.')
	return matches[0] if matches else None


@app.route("/login", methods = ["POST"])
def login():
	''' Authenticate a user and send them to the URL they requested. '''
	username, password, remember = map(request.form.get, ["username", "password", "remember"])
	account = _account_name(username)
	if account is not None:
		with locked_open(path_manager.join('data', 'User', account + '.json')) as f:
			userJson = json.load(f)
		if verify_user_password(password, userJson):
			login_user(User(userJson), remember=remember == 'on')
	nextUrl = str(request.form.get("next","/") or "/")
	return _safe_redirect(nextUrl)


@app.route("/login_page")
def login_page():
	"""
	Perform login page processing for OMF helper-library workflows.
	"""
	nextUrl = str(request.args.get("next","/") or "/")
	if not _is_safe_url(nextUrl):
		nextUrl = "/"
	if urlsplit(nextUrl).path == request.path:
		nextUrl = "/"
	if _current_user_is_authenticated():
		return redirect(nextUrl)
	return render_template("clusterLogin.html", next=nextUrl, model_catalog=_render_login_catalog(), releaseLabel=_release_label())


@app.route("/logout", methods=["POST"])
def logout():
	"""
	Perform logout processing for OMF helper-library workflows.
	"""
	logout_user()
	return redirect("/")


@app.route("/deleteUser", methods=["POST"])
@login_required
def deleteUser():
	"""Remove the account only after its model data has been removed."""
	def error(message, status):
		return message, status, {'Content-Type': 'text/plain; charset=utf-8'}

	if User.cu() != "admin":
		return error("You are not authorized to delete users", 403)
	username = request.form.get("username")
	# A name the file layer would change could reach another account's files, and an empty one every user's models.
	if not _is_storable_username(username):
		return error("Missing or invalid user name", 400)
	# Case-insensitive filesystems store Admin as admin.
	if username.lower() in ('admin', 'public'):
		return error("Cannot delete protected system account", 400)
	user_filepath = path_manager.join('data', 'User', f'{username}.json')
	if not os.path.isfile(user_filepath):
		return error("No such user", 404)
	# Keep the account available for a retry if its models cannot be removed.
	models_path = path_manager.join('data', 'Model', username)
	try:
		if os.path.lexists(models_path):
			shutil.rmtree(models_path)
	except OSError:
		app.logger.exception("Could not delete models for %r", username)
		return error("Could not delete the user's models", 500)
	try:
		os.remove(user_filepath)
	except OSError:
		app.logger.exception("Could not delete the account for %r", username)
		return error("The models were removed but the account could not be deleted. Retry Delete.", 500)
	return "Success"


@app.route("/new_user", methods=["POST"])
def new_user():
	"""
	Perform new user processing for OMF helper-library workflows.
	"""
	email = request.form.get("email")
	if email == "": return "EMPTY"
	if not _is_storable_username(email):
		return "Invalid email address."
	account = _account_name(email)
	u = None
	if account is not None:
		email = account
		with locked_open(path_manager.join('data', 'User', f'{email}.json')) as f:
			u = json.load(f)
		if u.get("password_digest") or not request.form.get("resend"):
			return "Already Exists"
	message = "Click the link below to register your account for the OMF.  This link will expire in 24 hours:\n\nreg_link"
	return _send_link(email, message, u)


@app.route("/forgotPassword/<email>", methods=["POST"])
def forgotpwd(email):
	"""
	Perform forgotpwd processing for OMF helper-library workflows.
	"""
	email = _account_name(email)
	if email is None:
		return "We do not have a record of a user with that email address. Please click back and create an account."
	try:
		with locked_open(path_manager.join('data', 'User', f'{email}.json')) as f:
			user = json.load(f)
		message = "Click the link below to reset your password for the OMF.  This link will expire in 24 hours.\n\nreg_link"
		code = _send_link(email, message, user)
		if code == "Success":
			return "We have sent a password reset link to " + email, 200, {'Content-Type': 'text/plain'}
		else:
			raise Exception
	except Exception as e:
		print("ERROR: failed to password reset user", email, "with exception", e)
		return "We do not have a record of a user with that email address. Please click back and create an account."


@app.route("/fastNewUser/<email>", methods=["POST"])
def fastNewUser(email):
	''' Create a new user, email them their password, and immediately create a new model for them.'''
	if not _is_storable_username(email):
		return "Please enter a valid email address, then go back and try again.", 200, {'Content-Type': 'text/plain'}
	if _account_name(email) is not None:
		return "User with email {} already exists. Please log in or go back and use the 'Forgot Password' link. Or use a different email address.".format(email), 200, {'Content-Type': 'text/plain'}
	else:
		randomPass = ''.join(secrets.choice('abcdefghijklmnopqrstuvwxyz') for x in range(15))
		user = {"username": email}
		set_user_password_digest(user, randomPass)
		user_path = path_manager.join('data', 'User', email + '.json')
		message = "Thank you for registering an account on OMF.coop.\n\nYour password is: " + randomPass + "\n\n You can change this password after logging in."
		try:
			with locked_open(user_path, 'x') as f:
				json.dump(user, f, indent=4)
		except FileExistsError:
			return 'This account already exists. Please log in.', 409
		try:
			_send_email(email, 'OMF.coop User Account', message)
		except Exception:
			Path(user_path).unlink(missing_ok=True)
			app.logger.exception('Could not create account')
			return 'Could not deliver the account email. Please try again.', 503
		login_user(User(user))
		nextUrl = str(request.args.get("next","/") or "/")
		return _safe_redirect(nextUrl)


@app.route("/register/<email>/<reg_key>", methods=["GET", "POST"])
def register(email, reg_key):
	"""
	Perform register processing for OMF helper-library workflows.
	"""
	if current_user.is_authenticated:
		return redirect("/")
	if not _is_storable_username(email):
		return "This page either expired, or you are not supposed to access it. It might not even exist"
	try:
		with locked_open(path_manager.join('data', 'User', f'{email}.json')) as f:
			user = json.load(f)
	except Exception:
		user = None
	if not (user and
			reg_key == user.get("reg_key") and
			user.get("timestamp") and
			dt.timedelta(1) > dt.datetime.now() - dateutil.parser.parse(user.get("timestamp"))):
		return "This page either expired, or you are not supposed to access it. It might not even exist"
	if request.method == "GET":
		return render_template("register.html", email=email)
	password, confirm_password = map(request.form.get, ["password", "confirm_password"])
	if password and password == confirm_password and request.form.get("legalAccepted","") == "on":
		user["username"] = email
		user["registered"] = True
		set_user_password_digest(user, password)
		user.pop("reg_key", None)
		user.pop("timestamp", None)
		login_user(User(user))
		with locked_open(path_manager.join('data', 'User', f'{user["username"]}.json'), 'w') as f: # Need 'w' mode to create new users? I would prefer r+ mode
			json.dump(user, f, indent=4)
	else:
		return "Passwords must be nonempty and match and you must accept the Terms of Use and Privacy Policy. Please go back and try again."
	return redirect("/")


@app.route("/changepwd", methods=["POST"])
@login_required
def changepwd():
	"""
	Perform changepwd processing for OMF helper-library workflows.
	"""
	old_pwd, new_pwd, conf_pwd = map(request.form.get, ['old_pwd', 'new_pwd', 'conf_pwd'])
	user_filepath = os.path.join(_omfDir, 'data', 'User', User.cu() + '.json')
	with locked_open(user_filepath) as f:
		user = json.load(f)
	if verify_user_password(old_pwd, user):
		if new_pwd and new_pwd == conf_pwd:
			set_user_password_digest(user, new_pwd)
			user.pop("reg_key", None)
			user.pop("timestamp", None)
			with locked_open(user_filepath, 'r+') as f:
				f.seek(0)
				f.truncate(0)
				json.dump(user, f, indent=4)
			return "Success"
		else:
			return "not_match"
	else:
		return "not_auth"


@app.route("/adminControls")
@login_required
def adminControls():
	''' Render admin controls. '''
	if User.cu() != "admin":
		return redirect("/")
	users = [{'username':f[0:-5]} for f in _safe_list_dir(os.path.join(_omfDir, 'data', 'User')) if f not in ['admin.json', 'public.json']]
	for user in users:
		with locked_open(os.path.join(_omfDir, 'data', 'User', f'{user["username"]}.json')) as f:
			userDict = json.load(f)
		tStamp = userDict.get("timestamp","")
		if userDict.get("password_digest"):
			user["status"] = "Registered"
		elif dt.timedelta(1) > dt.datetime.now() - dateutil.parser.parse(tStamp):
			user["status"] = "emailSent"
		else:
			user["status"] = "emailExpired"
	return render_template("adminControls.html", users = users)


@app.route("/omfStats")
@login_required
def omfStatsView():
	'''Render log visualizations.'''
	if User.cu() != "admin":
		return redirect("/")
	return render_template("omfStats.html", **_get_omf_stats_logs(), **_get_omf_stats_images())


@app.route("/omfStats/<name>")
@login_required
def omfStatsFile(name):
	'''Serve a generated stats file. They are for the admin only: the map shows where visitors are.'''
	if User.cu() != "admin":
		return redirect("/")
	if name not in OMF_STATS_FILES:
		abort(404)
	return send_from_directory(_omfDir, name)


@app.route("/regenOmfStats", methods=["POST"])
@login_required
def regenOmfStats():
	'''Regenerate the stats images in the background, unless that is already running.'''
	if User.cu() != "admin":
		return redirect("/")
	if not _omf_stats_regen_started():
		genImagesProc = Process(target=_regen_omf_stats, args=[])
		genImagesProc.start()
		# Give it a moment to take the lock, so the page we redirect to shows it running.
		deadline = time.time() + 5
		while genImagesProc.is_alive() and not _omf_stats_regen_started() and time.time() < deadline:
			time.sleep(0.05)
	return redirect("/omfStats")


@app.route("/myaccount")
@login_required
def myaccount():
	''' Render account info for any user. '''
	return render_template("myaccount.html", user=User.cu())


@app.route("/robots.txt")
def static_from_root():
	"""
	Perform static from root processing for OMF helper-library workflows.
	"""
	return send_from_directory(app.static_folder, request.path[1:])


@app.route("/docs/")
@app.route("/docs/<path:doc_path>")
def docs(doc_path=""):
	'''Render migrated wiki markdown docs and serve local doc assets.'''
	source_path = _resolve_doc_path(doc_path)
	if source_path is None:
		abort(404)
	if source_path.lower().endswith(".md"):
		return _render_markdown_doc(source_path)
	return send_from_directory(os.path.dirname(source_path), os.path.basename(source_path))


def read_permission_function(func):
	"""Run the route if the user has read permission for the model and the model exists, otherwise redirect to home page."""
	@wraps(func)
	def wrapper(*args, **kwargs):
		owner = kwargs.get('owner')
		if owner is None:
			owner = request.form.get('user')
		if owner is None:
			owner = request.form.get('owner')
		if owner is None:
			return redirect("/")
		model_name = kwargs.get('modelName') if kwargs.get('modelName') is not None else request.form.get('modelName')
		if model_name is None:
			return redirect("/")
		if model_name == 'publicFeeders' and owner == 'public':
			# Public feeders in the static/publicFeeders directory have no model associated with them, so they are a special case. Public feeders are
			# accessed from a variety of routes, including uniqObjName and loadFeeder. Any user can read from a public feeder.
			return func(*args, **kwargs)
		# Check for the existence of the model. This is not strictly the task of this function, but it is convenient to check here
		model_metadata_path = path_manager.join('data', 'Model', owner, model_name, 'allInputData.json')
		if not os.path.isfile(model_metadata_path):
			return redirect('/')
		if owner == 'public':
			# Any user can view a public model
			return func(*args, **kwargs)
		if owner == User.cu() or _is_authorized_model_viewer(owner, model_name) or "admin" == User.cu():
			# Only owners, authorized viewers, and the admin can view a user-owned model
			return func(*args, **kwargs)
		return redirect('/')
	return wrapper


def _is_authorized_model_viewer(owner, model_name):
	"""Return True if the current user is authorized to view the specified model, else False."""
	model_metadata = _get_model_metadata(owner, model_name)
	authorized_viewers = model_metadata.get("viewers")
	if authorized_viewers is not None and User.cu() in authorized_viewers:
		return True
	return False


def write_permission_function(func):
	"""Run the route if the user has write permission for the model, otherwise redirect to the home page."""
	@wraps(func)
	def wrapper(*args, **kwargs):
		owner = kwargs.get("owner")
		if owner is None:
			owner = request.form.get("user")
		if owner is None:
			owner = request.form.get("owner")
		if owner is None:
			return redirect("/")
		if owner == "public":
			if User.cu() == "admin":
				# Only the admin can run and edit public models
				return func(*args, **kwargs)
		else:
			if owner == User.cu() or User.cu() == "admin":
				# Only the model owner and admin can run and edit a user-owned model
				return func(*args, **kwargs)
		return redirect("/")
	return wrapper


###################################################
# MODEL FUNCTIONS
###################################################


@app.route("/model/<owner>/<modelName>")
@login_required
@read_permission_function
def showModel(owner, modelName):
	''' Render a model template with saved data. '''
	try:
		modelType = _get_model_metadata(owner, modelName).get('modelType', '')
		try:
			thisModel = _get_model_module(modelType)
		except BadRequest:
			return render_template('modelLoadError.html', modelName=modelName, unavailable=True), 400
		return thisModel.renderTemplate(
			path_manager.join('data', 'Model', owner, modelName),
			absolutePaths=False,
			datastoreNames=_get_data_names())
	except (HTTPException, PathManager.PathTraversalError):
		raise
	except Exception:
		app.logger.exception('Could not render saved model %r', modelName)
		return render_template('modelLoadError.html', modelName=modelName, unavailable=False), 500


@app.route("/newModel/<modelType>/<modelName>", methods=["POST"])
@login_required
# - Do not use @write_permission_function because the user is always writing to their own model directory
def newModel(modelType, modelName):
	''' Create a new model with given name. '''
	modelDir = path_manager.join("data", "Model", User.cu(), modelName)
	create = models.get_constructor(modelType)
	if create is None:
		if modelType in models.RETIRED:
			abort(410, description=f'{modelType} is retired. Choose {models.RETIRED[modelType]} in New Model.')
		abort(400)
	# A second tab can submit the same name after the browser's availability check.
	# Initialize out of sight so a failed setup cannot leave a partial model.
	import tempfile
	parent = os.path.dirname(modelDir)
	if not modelName.strip() or os.path.lexists(modelDir):
		return 'Model name already in use or empty', 409
	os.makedirs(parent, exist_ok=True)
	with tempfile.TemporaryDirectory(prefix='.new-', dir=parent) as staging:
		pending = os.path.join(staging, os.path.basename(modelDir))
		if create(pending) is False or not os.path.isfile(os.path.join(pending, 'allInputData.json')):
			return 'Unable to initialize this model', 500
		try:
			os.rename(pending, modelDir)
		except OSError:
			if os.path.lexists(modelDir):
				return 'Model name already in use', 409
			raise
	return redirect(url_for('showModel', owner=User.cu(), modelName=modelName))


# Seconds a save, share, delete, import, cancellation or background worker waits for another one to release the
# submission lock. Each holds it only while it checks and writes the model's files. A run submission does not wait:
# a second Run gets 409 at once.
_SUBMISSION_LOCK_WAIT = 30
_thread_submission_locks = threading.local()


def _held_submission_locks():
	"""The submission locks that this request, or this thread outside a request, holds. A request can call helpers
	that lock the same model again. A forked worker inherits a copy of the set, so it is keyed by process ID."""
	owner = request.environ if has_request_context() else _thread_submission_locks.__dict__
	held = owner.get('omf.submissionLocks')
	if held is None or held[0] != os.getpid():
		held = owner['omf.submissionLocks'] = (os.getpid(), set())
	return held[1]


@contextmanager
def _submission_lock(model_dir, wait=0):
	"""Lock the model through worker startup. Process exit releases the lock even after a crash.
	Yields whether the lock is held. A caller that already holds it gets it again; others wait up to wait seconds."""
	held = _held_submission_locks()
	deadline = time.monotonic() + wait
	if os.name == 'nt':
		path = Path(model_dir).resolve()
		key = str(path)
		if key in held:
			yield True
			return
		while True:
			try:
				fd = os.open(path.with_name('.start-' + path.name), os.O_CREAT | os.O_EXCL | os.O_TEMPORARY)
				break
			except FileExistsError:
				if time.monotonic() >= deadline:
					yield False
					return
				time.sleep(0.05)
	else:
		# The directory stays in place when allInputData.json is replaced.
		fd = os.open(model_dir, os.O_RDONLY | os.O_DIRECTORY)
		info = os.fstat(fd)
		key = (info.st_dev, info.st_ino)
		if key in held:
			os.close(fd)
			yield True
			return
	try:
		while True:
			try:
				fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
				break
			except BlockingIOError:
				if time.monotonic() >= deadline:
					yield False
					return
				time.sleep(0.05)
		held.add(key)
		try:
			yield True
		finally:
			held.discard(key)
			fcntl.flock(fd, fcntl.LOCK_UN)
	finally:
		os.close(fd)


@contextmanager
def _inputs_lock(model_dir, wait=_SUBMISSION_LOCK_WAIT):
	"""Hold the submission lock while the caller checks the model's inputs and then changes them, so a run cannot
	start in between. Yields whether a run, or a submission that kept the lock past wait, still uses the inputs."""
	with _submission_lock(model_dir, wait) as available:
		yield not available or _worker_active(model_dir)


def _model_inputs_in_use(model_dir):
	"""Protect the inputs from the start of a submission until the last solver exits.
	This only checks. A caller that then changes the inputs holds _inputs_lock instead."""
	with _inputs_lock(model_dir, wait=0) as busy:
		return busy


# A run or conversion marker (PPID.txt, PID.txt, ZPID.txt and the other conversion markers) holds the PID of the
# process that uses the model's inputs. It stays behind when the server restarts or the process is killed, so a marker
# counts only while its process is alive.
#
# A marker can exist for a moment before its PID is written: _conversion_job creates the marker before the route saves
# the upload and starts the worker, which writes its PID first; GridLAB-D's PID.txt is created before the .glm file is
# written and the solver started. The slowest case is a worker started with the spawn method (the default on macOS
# and Windows), which imports omf.web again before it writes its PID: about 4 s on a 4-core Linux machine. A marker
# with no PID counts as starting for a minute after it was written, a wide margin for a busy server, and is then stale.
_MARKER_GRACE_SECONDS = 60
# The marker's process must have started before the marker was written, or its PID belongs to a later process. Allow
# for file systems that keep modification times to the second (2 s on FAT) and for small clock adjustments.
_MARKER_START_TOLERANCE_SECONDS = 5
_Marker = namedtuple('_Marker', 'state pid identity')


def _process_start(pid):
	"""Return (alive, started): whether a process with this PID is running, and when it started, in seconds since the
	epoch, or None where the platform cannot tell. A zombie (exited but not yet reaped) is not alive."""
	if psutil is not None:
		try:
			process = psutil.Process(pid)
			if process.status() == psutil.STATUS_ZOMBIE:
				return False, None
			return True, process.create_time()
		except psutil.NoSuchProcess:
			return False, None
		except psutil.Error:
			return True, None
	stat = None
	if sys.platform.startswith('linux') and os.path.isdir('/proc/self'):
		try:
			with open(f'/proc/{pid}/stat', 'rb') as f:
				stat = f.read()
		except (FileNotFoundError, ProcessLookupError):
			return False, None
		except OSError:
			pass
	if stat:
		# The command name, in parentheses, can contain spaces. After it come the state, then 18 more fields, then
		# the start time in clock ticks after boot (proc(5)).
		fields = stat[stat.rfind(b')') + 2:].split() or [b'']
		if fields[0] in (b'Z', b'X', b'x'):
			return False, None
		try:
			with open('/proc/stat', 'rb') as f:
				boot = next(int(line.split()[1]) for line in f if line.startswith(b'btime '))
			return True, boot + int(fields[19]) / os.sysconf('SC_CLK_TCK')
		except (OSError, StopIteration, IndexError, ValueError):
			return True, None
	if sys.platform != 'win32':
		try:
			os.kill(pid, 0)
		except ProcessLookupError:
			return False, None
		except PermissionError:
			pass
		return True, None
	# On Windows os.kill(pid, 0) would end the process, so without psutil the process counts as alive.
	return True, None


def _marker_state(path):
	"""Read a run or conversion marker. state is 'missing'; 'live' when it names a running process that started before
	the marker was written or at most _MARKER_START_TOLERANCE_SECONDS after it; 'unverified' when it names a process
	that is running, or may be, whose start time cannot be read (no psutil outside Linux, or psutil or /proc could not
	read it), so the PID may now belong to a later process; 'foreground' for a running process that must not be
	signalled (runForeground writes its PID negated); 'starting' while a marker with no PID is younger than
	_MARKER_GRACE_SECONDS; or 'stale'. All but 'missing' and 'stale' keep the model reserved. A marker that cannot be
	read counts as live, with no PID to signal. identity lets _remove_marker keep a marker rewritten since."""
	try:
		with locked_open(path, 'rb') as f:
			token = f.read(32).strip()
			info = os.fstat(f.fileno())
	except FileNotFoundError:
		return _Marker('missing', None, None)
	except OSError:
		return _Marker('live', None, None)
	identity = (info.st_ino, info.st_mtime_ns, info.st_size)
	number = int(token) if re.fullmatch(rb'-?[0-9]{1,10}', token) else None
	# Older versions marked every foreground run with -999.
	if number is None or number == -999:
		fresh = time.time() - info.st_mtime < _MARKER_GRACE_SECONDS
		return _Marker('starting' if fresh else 'stale', None, identity)
	pid = abs(number)
	# 0 and 1 (init) never name a job, and process IDs are 32-bit signed numbers: os.kill and psutil raise
	# OverflowError for a larger one.
	if 1 < pid < 2 ** 31:
		alive, started = _process_start(pid)
		if alive and started is None:
			return _Marker('foreground' if number < 0 else 'unverified', pid, identity)
		if alive and started <= info.st_mtime + _MARKER_START_TOLERANCE_SECONDS:
			return _Marker('foreground' if number < 0 else 'live', pid, identity)
	return _Marker('stale', pid, identity)


def _marker_active(path, clean=False):
	"""Whether a marker still reserves the model. With clean, which needs the submission lock, remove a stale one."""
	marker = _marker_state(path)
	if clean and marker.state == 'stale':
		_remove_marker(path, marker)
	return marker.state in ('live', 'unverified', 'foreground', 'starting')


def _remove_marker(path, marker):
	"""Remove a marker unless it changed after it was read, as when a starting worker has just written its PID."""
	try:
		info = os.stat(path)
	except FileNotFoundError:
		return
	if marker.identity == (info.st_ino, info.st_mtime_ns, info.st_size):
		Path(path).unlink(missing_ok=True)


def _signal_marker(marker):
	"""Send SIGTERM to the process that a 'live' marker names: one that _marker_state found running, with a start
	time, read from psutil or Linux /proc, before the marker was written or at most _MARKER_START_TOLERANCE_SECONDS
	after it. Return 'signalled', 'exited' (it ended after the marker was read) or 'running' when it is not stopped
	from here: a marker in any other state (unverified or foreground), an unreadable marker (no PID), this process
	itself or a refused signal. No other process is ever signalled."""
	if marker.state != 'live' or marker.pid in (None, os.getpid()):
		return 'running'
	try:
		os.kill(marker.pid, signal.SIGTERM)
	except ProcessLookupError:
		return 'exited'
	except OSError as error:
		# Windows reports a process that exited after _marker_state checked it as ERROR_INVALID_PARAMETER (87), so
		# cancel can still clear the marker of a run that has just ended.
		return 'exited' if getattr(error, 'winerror', None) == 87 else 'running'
	return 'signalled'


def _worker_active(model_dir):
	"""Whether a run or its solver uses the inputs. Callers hold the submission lock, so stale markers are removed."""
	# Check both markers, so both are cleaned.
	return any([_marker_active(Path(model_dir, name), clean=True) for name in ('PPID.txt', 'PID.txt')])


def _require_idle_inputs(func=None, *, cancels_conversion=False):
	"""A save from another editor tab must not change a running simulation's files."""
	if func is None:
		return lambda route: _require_idle_inputs(route, cancels_conversion=cancels_conversion)
	@wraps(func)
	def wrapper(owner, **kwargs):
		model_name = kwargs.get('modelName') or request.form['modelName']
		directory = path_manager.join('data', 'Model', owner, model_name)
		with _inputs_lock(directory) as busy:
			if busy:
				return 'Wait for the model to finish before saving changes.', 409
			if not cancels_conversion and _conversion_pending(directory, clean=True):
				return 'Wait for the input conversion to finish before saving changes.', 423
			return func(owner=owner, **kwargs)
	return wrapper


# Conversion workers write the same model inputs and share the editor's error files.
_CONVERSION_MARKERS = ('ZPID.txt', 'APID.txt', 'WPID.txt', 'NPID.txt', 'CPID.txt')


def _conversion_pending(model_dir, clean=False):
	"""Whether a conversion worker reserves the inputs. With clean, which needs the submission lock, remove stale markers."""
	return any([_marker_active(Path(model_dir, marker), clean) for marker in _CONVERSION_MARKERS])


@app.route("/runModel/", methods=["POST"])
@login_required
@write_permission_function
def runModel():
	''' Start a model running and redirect to its running screen. '''
	pData = request.form.to_dict()
	modelModule = _get_model_module(pData["modelType"])
	form_user = pData.pop("user")
	user = form_user if (User.cu() == "admin" and form_user) else User.cu()
	modelName = pData.pop("modelName")
	# Remove internal keys that the form should never set
	pData.pop("_csrf_token", None)
	pData.pop("viewers", None)
	pData.pop("_omfDeleteFile", None)
	modelDir = path_manager.join("data", "Model", user, modelName)
	if not Path(modelDir, 'allInputData.json').is_file():
		abort(404)
	# Reserve the study before an upload, clear or second submission can change its inputs.
	with _inputs_lock(modelDir, wait=0) as busy:
		if busy:
			return 'The model is already running', 409
		if _conversion_pending(modelDir, clean=True):
			return 'Wait for the input conversion to finish before running the model.', 423
		savedInputs = _get_model_metadata(user, modelName)
		# A stale form must not switch a study into or out of a retired runner.
		savedType = savedInputs.get('modelType')
		if savedType != pData['modelType'] and (pData['modelType'] in models.RETIRED
				or isinstance(savedType, str) and savedType in models.RETIRED):
			return 'The model type has changed. Reopen the saved study before running it.', 409
		# Only the editor manages circuit slots. A stale form can refer to
		# renamed or deleted circuits and omit recently imported ones.
		slot = re.compile(r'(feeder|network)Name[0-9]+')
		pData = {k: v for k, v in pData.items() if not slot.fullmatch(k)}
		pData.update((k, v) for k, v in savedInputs.items() if slot.fullmatch(k))
		if savedInputs.get('viewers') is not None:
			pData['viewers'] = savedInputs['viewers']
		with _save_model_files(modelDir, pData, savedInputs):
			modelModule.run(modelDir)
	time.sleep(2)
	return redirect(url_for('showModel', owner=user, modelName=modelName))


@app.route("/cancelModel/", methods=["POST"])
@login_required
@write_permission_function
def cancelModel():
	''' Cancel an already running model. '''
	pData = request.form.to_dict()
	modelModule = _get_model_module(pData["modelType"])
	model_dir = path_manager.join("data", "Model", pData["user"], pData["modelName"])
	modelModule.cancel(model_dir)
	note = _unchecked_note(model_dir, ('PPID.txt', 'PID.txt', 'ZPID.txt'))
	if note:
		return 'Cancel is incomplete.' + note, 409
	return redirect(url_for('showModel', owner=pData["user"], modelName=pData["modelName"]))


@app.route("/duplicateModel/<owner>/<modelName>/", methods=["POST"])
@login_required
@read_permission_function
def duplicateModel(owner, modelName):
	"""
	Perform duplicate model processing for OMF helper-library workflows.
	"""
	newName = secure_filename(request.form.get("newName","")) or 'model'
	destination_path = path_manager.join('data', 'Model', User.cu(), newName)
	try:
		shutil.copytree(path_manager.join('data', 'Model', owner, modelName), destination_path)
	except FileExistsError:
		return 'Model name already in use', 409
	# Remove transient PID and error files so the duplicate doesn't appear
	# "running" and cancelling it won't kill the original model's process.
	for name in ['ZPID.txt', 'APID.txt', 'NPID.txt', 'CPID.txt', 'WPID.txt', 'TPPID.txt', 'PPID.txt', 'PID.txt',
			'gridError.txt', 'error.txt', 'weatherError.txt', 'matError.txt', 'cimError.txt']:
		p = os.path.join(destination_path, name)
		if os.path.isfile(p):
			os.remove(p)
	with locked_open(os.path.join(destination_path, 'allInputData.json')) as f:
		new_model_metadata = json.load(f)
	if new_model_metadata.get('viewers') is not None:
		del new_model_metadata['viewers']
	new_model_metadata['created'] = str(dt.datetime.now())
	with locked_open(os.path.join(destination_path, 'allInputData.json'), 'r+') as f:
		f.truncate(0)
		json.dump(new_model_metadata, f, indent=4)
	return redirect(url_for('showModel', owner=User.cu(), modelName=newName))


@app.route("/shareModel", methods=["POST"])
@login_required
@write_permission_function
def shareModel():
	''' Share a model with other users by granting them read-only access. '''
	owner = request.form.get("user")
	model_name = request.form.get("modelName")
	# Resolve the same account spelling as login before checking ownership or deduplicating.
	emails = []
	for address in request.form.getlist("email"):
		account = _account_name(address)
		if account is None or account in (owner, 'admin'):
			return 'One or more emails are invalid or not registered', 400
		if account not in emails:
			emails.append(account)
	emails = emails or None
	# Reject sharing while the model is running. Hold the lock until the viewers are saved, so a run or an import
	# that rewrites the inputs cannot start from the old list.
	with _inputs_lock(path_manager.join('data', 'Model', owner, model_name)) as busy:
		if busy:
			return ("The model cannot be shared while it is running. Please wait until the model finishes running.", 409)
		# Determine what changed
		model_metadata = _get_model_metadata(owner, model_name)
		old_viewers = model_metadata.get("viewers")
		if emails is None and old_viewers is None:
			return jsonify(emails), 200
		# Update the viewers list in metadata
		if emails is not None:
			model_metadata["viewers"] = emails
		else:
			del model_metadata["viewers"]
		filepath = path_manager.join('data', 'Model', owner, model_name, 'allInputData.json')
		serialized = json.dumps(model_metadata, indent=4)
		with locked_open(filepath, 'r+') as f:
			f.truncate(0)
			f.write(serialized)
		# Revoke access for viewers who were removed
		if old_viewers is not None:
			for v in old_viewers:
				if emails is None or v not in emails:
					_revoke_viewership(owner, model_name, v)
		# Grant access for new viewers
		if emails is not None:
			for e in emails:
				_grant_viewership(owner, model_name, e)
	return jsonify(emails), 200


def _revoke_viewership(owner, model_name, username):
	"""Revoke <username>'s read-only access to <owner>/<model_name>."""
	filepath = path_manager.join('data', 'User', username + ".json")
	if not os.path.isfile(filepath):
		return
	with locked_open(filepath) as f:
		viewer_metadata = json.load(f)
	readonly = viewer_metadata.get("readonly_models", {})
	models_for_owner = readonly.get(owner, [])
	if model_name not in models_for_owner:
		return
	models_for_owner.remove(model_name)
	# Clean up empty containers
	if not models_for_owner:
		del readonly[owner]
	if not readonly:
		viewer_metadata.pop("readonly_models", None)
	serialized = json.dumps(viewer_metadata, indent=4)
	with locked_open(filepath, 'r+') as f:
		f.truncate(0)
		f.write(serialized)


def _grant_viewership(owner, model_name, username):
	"""Grant <username> read-only access to <owner>/<model_name>."""
	filepath = path_manager.join('data', 'User', username + '.json')
	if not os.path.isfile(filepath):
		return
	with locked_open(filepath) as f:
		viewer_metadata = json.load(f)
	readonly = viewer_metadata.setdefault("readonly_models", {})
	models_for_owner = readonly.setdefault(owner, [])
	if model_name in models_for_owner:
		return
	models_for_owner.append(model_name)
	serialized = json.dumps(viewer_metadata, indent=4)
	with locked_open(filepath, 'r+') as f:
		f.truncate(0)
		f.write(serialized)


@contextmanager
def locked_open(filepath, mode='r', timeout=180, **io_open_args):
	'''
	Open a file and lock it depending on the file access mode. An IOError will be raised if the lock cannot be acquired within the timeout. If the
	filepath does not exist, this function should throw the exception upwards and not try to handle it.
	'''
	if 'r' in mode and '+' not in mode:
		lock_mode = fcntl.LOCK_SH
	else:
		lock_mode = fcntl.LOCK_EX
	# Avoid 'w' mode before locking: open(path, 'w') truncates the file
	# instantly, destroying contents for any concurrent reader/writer that
	# already holds the lock. Open in 'a' mode instead (creates the file if
	# missing, does not truncate), then truncate after the lock is acquired.
	deferred_truncate = False
	open_mode = mode
	if mode == 'w':
		open_mode = 'a'
		deferred_truncate = True
	f = open(filepath, open_mode, **io_open_args)
	try:
		start_time = time.time()
		while True:
			try:
				fcntl.flock(f, lock_mode | fcntl.LOCK_NB)
				break
			except IOError as e:
				if e.errno != errno.EACCES and e.errno != errno.EAGAIN:
					raise
			if time.time() >= start_time + timeout:
				raise IOError(f"{timeout}-second file lock timeout reached. Either a file-locking operation is taking more than {timeout} seconds "
					"or there was a programmer error that would have resulted in deadlock.")
			time.sleep(0.01)
		if deferred_truncate:
			f.seek(0)
			f.truncate(0)
		yield f
	finally:
		try:
			f.flush()
			fcntl.flock(f, fcntl.LOCK_UN)
		finally:
			f.close()


###################################################
# FEEDER FUNCTIONS
###################################################


def _write_to_input(workDir, entry, key):
	"""
	Internal helper for web write to input processing.
	"""
	try:
		with locked_open(os.path.join(workDir, 'allInputData.json'), 'r+') as f:
			allInput = json.load(f)
			allInput[key] = entry
			f.seek(0)
			f.truncate(0)
			json.dump(allInput, f, indent=4)
	except:
		return "Failed"


def _read_editor_file(path, *, as_text=False):
	"""A previously open editor can request a file that was removed or renamed."""
	try:
		with locked_open(path) as f:
			return f.read() if as_text else json.load(f)
	except FileNotFoundError:
		abort(404)


@app.route("/network/<owner>/<modelName>/<int:networkNum>")
@login_required
@read_permission_function
def networkGet(owner, modelName, networkNum):
	''' Editing interface for networks. '''
	allData = _get_data_names()
	yourNetworks = allData["networks"]
	publicNetworks = allData["networks"]
	networkName = _get_model_metadata(owner, modelName).get('networkName' + str(networkNum))
	if not networkName:
		abort(404)
	network_filepath = path_manager.join('data', 'Model', owner, modelName, networkName + '.omt')
	data = _read_editor_file(network_filepath)
	#Currently unused template variables: networks, publicNetworks, currUser, 
	return render_template("transEdit.html", networks=yourNetworks, publicNetworks=publicNetworks, modelName=modelName, networkData=data,
		networkName=networkName, networkNum=networkNum, is_admin=User.cu()=="admin", public=owner=="public",
		currUser=User.cu(), owner=owner)


def _run_editor_tests():
	"""Serve Jasmine only on an administrator's explicit editor test route."""
	return request.url_rule.rule.endswith('/test') and User.cu() == 'admin'


@app.route('/feeder/<owner>/<modelName>/<feeder_num>/test')
@app.route('/feeder/<owner>/<modelName>/<feeder_num>')
@login_required
@read_permission_function
def distribution_get(owner, modelName, feeder_num):
	'''Render the editing interface for distribution networks.'''
	feeder_dict = _get_model_metadata(owner, modelName)
	feeder_name = feeder_dict.get('feederName' + str(feeder_num))
	if not feeder_name:
		abort(404)
	feeder_filepath = path_manager.join('data', 'Model', owner, modelName, feeder_name + '.omd')
	data = _read_editor_file(feeder_filepath)
	all_data = _get_data_names()
	user_feeders = all_data['feeders']
	# Must get rid of the 'u' for unicode strings before passing the strings to JavaScript
	for dictionary in user_feeders:
		dictionary['model'] = str(dictionary['model'])
		dictionary['name'] = str(dictionary['name'])
	public_feeders = all_data['publicFeeders']
	show_file_menu = User.cu() == owner or User.cu() == 'admin'
	dssSchema = data.get('syntax') == 'DSS'
	components = get_components('dss' if dssSchema else 'gld')
	return render_template(
		'distNetViz.html', thisFeederData=data, thisFeederName=feeder_name, thisFeederNum=feeder_num,
		thisModelName=modelName, thisOwner=owner, components=components, runEditorTests=_run_editor_tests(),
		publicFeeders=public_feeders, userFeeders=user_feeders, showFileMenu=show_file_menu, currentUser=User.cu(), dssSchema=dssSchema)


@app.route('/rawTextEdit/<owner>/<modelName>/<fileName>/test')
@app.route('/rawTextEdit/<owner>/<modelName>/<fileName>')
@login_required
@read_permission_function
def distribution_text_get(owner, modelName, fileName):
	'''Render the raw text editing interface for distribution networks.'''
	file_filepath = path_manager.join('data', 'Model', owner, modelName, fileName)
	if not os.path.isfile(file_filepath):
		file_filepath = path_manager.join('solvers', 'opendss', fileName)
	if not os.path.isfile(file_filepath):
		return 'File not found', 404
	try:
		with locked_open(file_filepath) as f:
			data = f.read()
	except UnicodeDecodeError:
		return 'Not a UTF-8 text file', 400
	file = data
	show_file_menu = User.cu() == owner or User.cu() == 'admin'
	return render_template(
		'distText.html', thisFileData=file, thisFileName=fileName,
		thisModelName=modelName, thisOwner=owner, runEditorTests=_run_editor_tests(), showFileMenu=show_file_menu)


def get_components(schema='gld'):
	"""Load the same component templates as the standalone viewer, with locked reads."""
	return distNetViz.get_components(schema == 'dss', resolve=path_manager.join, opener=locked_open)


@app.route("/checkConversion/<modelName>/<owner>", methods=["GET"])
@login_required
@read_permission_function # Viewers can load a feeder, and all feeders check for ongoing conversions, so this route must have read permissions
def checkConversion(modelName, owner):
	"""
	If the path exists, then the conversion is ongoing and the client can't reload their browser yet. If the path does not exist, then either 1) the
	conversion hasn't started yet or 2) the conversion is finished because the ZPID.txt file is gone. If an error file exists, the the conversion
	failed and the client should be notified.
	"""
	print(modelName)
	# First check for error files
	for filename in ['gridError.txt', 'error.txt', 'weatherError.txt', 'matError.txt', 'cimError.txt']:
		filepath = path_manager.join('data', 'Model', owner, modelName, filename)
		if os.path.isfile(filepath):
			with locked_open(filepath) as f:
				errorString = f.read()
			return jsonify(error=errorString)
	# Check for process ID files AFTER checking for error files
	return jsonify(exists=_conversion_pending(path_manager.join('data', 'Model', owner, modelName)))


def _conversion_job(marker):
	'''Reserve the upload slot before touching source files or starting a worker.'''
	def decorate(func):
		@wraps(func)
		def wrapper(owner=None, **kwargs):
			if owner is None:
				owner = request.form['user']
			directory = path_manager.join('data', 'Model', owner, request.form['modelName'])
			if not os.path.isfile(os.path.join(directory, 'allInputData.json')):
				abort(404)
			path = Path(directory, marker)
			# The marker reserves the inputs once it exists. Hold the lock until then.
			with _inputs_lock(directory) as busy:
				if busy:
					return 'Wait for the model to finish before importing changes.', 409
				if _conversion_pending(directory, clean=True):
					return 'Another conversion is still running', 423
				try:
					path.touch(exist_ok=False)
				except FileExistsError:
					return 'Another conversion is still running', 423
			started = False
			try:
				_cleanup_error_files(directory)
				response = func(owner, **kwargs)
				started = response == 'Success'
				return response
			finally:
				# The worker owns the marker once the route acknowledges startup.
				if not started:
					path.unlink(missing_ok=True)
		return wrapper
	return decorate


@app.route("/milsoftImport/<owner>", methods=["POST"])
@login_required
@write_permission_function
@_conversion_job('ZPID.txt')
def milsoftImport(owner):
	''' API for importing a milsoft feeder. '''
	modelName = request.form.get("modelName","")
	feederName = secure_filename(str(request.form.get('feederNameM', 'feeder'))) or 'feeder'
	feederNum = secure_filename(str(request.form.get("feederNum", '1'))) or '1'
	if os.path.isfile(path_manager.join('data', 'Model', owner, modelName, feederName + '.omd')):
		return 'Name already exists', 409
	std_filepath, seq_filepath = [path_manager.join('data', 'Model', owner, modelName, filename) for filename in (feederName + '.std', feederName + '.seq')]
	standard, sequence = request.files['stdFile'], request.files['seqFile']
	standard.save(std_filepath)
	sequence.save(seq_filepath)
	importProc = Process(target=_mil_import_background, args=[owner, modelName, feederName, feederNum])
	importProc.start()
	return 'Success'


def _mil_import_background(owner, modelName, feederName, feederNum):
	''' Function to run in the background for Milsoft import. '''
	try:
		std_filepath, seq_filepath, pid_filepath, error_filepath = [
			path_manager.join('data', 'Model', owner, modelName, filename) for filename in
				[feederName + '.std',
				feederName + '.seq',
				'ZPID.txt', 'gridError.txt']
		]
		with locked_open(pid_filepath, 'w') as pid_file:
			pid_file.write(str(os.getpid()))
		with open(std_filepath) as f:
			stdString = f.read()
		with open(seq_filepath) as f:
			seqString = f.read()
		newFeeder = dict(**feeder.newFeederWireframe)
		newFeeder["tree"] = milToGridlab.convert(stdString, seqString)
		with locked_open(os.path.join(_omfDir, 'static', 'templates/schedules.glm')) as schedFile:
			newFeeder['attachments'] = {'schedules.glm':schedFile.read()}
		if len(newFeeder['tree']) < 12:
			raise ValueError('Incomplete WindMil conversion')
		_update_circuit_slot(owner, modelName, 'feeder', feederNum, feederName, newFeeder)
	except Exception: 
		with locked_open(error_filepath, 'w') as errorFile:
			errorFile.write("milError")
	os.remove(pid_filepath)


@app.route("/matpowerImport/<owner>", methods=["POST"])
@login_required
@write_permission_function
@_conversion_job('ZPID.txt')
def matpowerImport(owner):
	''' API for importing a MATPOWER network. '''
	modelName = request.form.get('modelName', '')
	networkName = secure_filename(str(request.form.get('networkNameM', 'network1'))) or 'network'
	networkNum = secure_filename(str(request.form.get("networkNum", '1'))) or '1'
	if os.path.isfile(path_manager.join('data', 'Model', owner, modelName, networkName + '.omt')):
		return 'Name already exists', 409
	network_filepath = path_manager.join('data', 'Model', owner, modelName, networkName + '.m')
	request.files['matFile'].save(network_filepath)
	try:
		importProc = Process(target=_mat_import_background, args=[owner, modelName, networkName, networkNum])
		importProc.start()
	except Exception:
		app.logger.exception('Could not start MATPOWER import')
		return 'Could not start MATPOWER import', 500
	return 'Success'


def _update_circuit_slot(owner, modelName, kind, number, name=None, circuit=None, *, rename_from=None):
	"""Publish a replacement, or clear the slot, before retiring any unreferenced file. The inputs are read again under
	the submission lock and only the circuit slots change, so a share or other edit saved during a conversion is kept."""
	import tempfile
	extension = {'network': '.omt', 'feeder': '.omd'}[kind]
	if name is not None and rename_from is None:
		# Both parsers can accept an empty file or one containing only commands.
		if kind == 'feeder' and not any(obj.get('object') not in (None, '', '!CMD')
				for obj in circuit['tree'].values()):
			raise ValueError('No feeder objects were imported.')
		if kind == 'network' and not circuit.get('bus'):
			raise ValueError('No network buses were imported.')
	model_dir = Path(path_manager.join('data', 'Model', owner, modelName))
	input_path = model_dir / 'allInputData.json'
	prefix = kind + 'Name'
	key = prefix + str(number)
	if name is not None:
		destination = Path(path_manager.join('data', 'Model', owner, modelName, name + extension))
	with tempfile.TemporaryDirectory(dir=model_dir) as staging:
		if name is not None:
			if rename_from is None:
				# Write a new circuit before taking the lock. A large one takes a while.
				converted = Path(staging, 'circuit' + extension)
				with converted.open('w', encoding='utf-8') as output:
					json.dump(circuit, output, indent=4)
			else:
				converted = Path(path_manager.join('data', 'Model', owner, modelName, rename_from + extension))
		# Routes that change a slot already hold the lock. Import workers wait for it.
		with _submission_lock(model_dir, wait=_SUBMISSION_LOCK_WAIT) as locked:
			if not locked:
				raise TimeoutError('The model inputs stayed locked.')
			metadata = _get_model_metadata(owner, modelName)
			previous = metadata.pop(key, None)
			if name is not None:
				if rename_from is not None:
					# The editor may refer to an old selection in a different tab.
					if previous not in (None, rename_from) or not converted.is_file() or destination.exists():
						return 'Failure'
					previous = rename_from
					for field, value in metadata.items():
						if field.startswith(prefix) and value == previous:
							metadata[field] = name
				metadata[key] = name
			pending = Path(staging, 'allInputData.json')
			pending.write_text(json.dumps(metadata, indent=4), encoding='utf-8')
			shutil.copymode(input_path, pending)
			if name is not None:
				# Don't overwrite a file saved in another tab while conversion was running.
				_link_or_copy(converted, destination)
			try:
				os.replace(pending, input_path)
			except OSError:
				if name is not None:
					destination.unlink()
				raise
			if previous and not any(value == previous for field, value in metadata.items() if field.startswith(prefix)):
				Path(path_manager.join('data', 'Model', owner, modelName, previous + extension)).unlink(missing_ok=True)
	return 'Success'


def _link_or_copy(source, destination):
	"""Hard-link source to destination. Where that fails (another file system, one without hard links, or a Windows
	permission error), copy the file and its metadata as shutil.copy2 does. Like os.link, never replace a destination."""
	try:
		os.link(source, destination)
		return
	except FileExistsError:
		raise
	except OSError:
		pass
	with open(source, 'rb') as reader, open(destination, 'xb') as writer:
		try:
			shutil.copyfileobj(reader, writer)
		except BaseException:
			writer.close()
			Path(destination).unlink(missing_ok=True)
			raise
	shutil.copystat(source, destination)


def _mat_import_background(owner, modelName, networkName, networkNum):
	"""Keep the import busy until either the new network or its error is visible."""
	model_dir = path_manager.join('data', 'Model', owner, modelName)
	network_filepath = path_manager.join('data', 'Model', owner, modelName, networkName + '.m')
	try:
		# A killed import then leaves a marker that names a dead process, which the guards remove.
		with locked_open(os.path.join(model_dir, 'ZPID.txt'), 'w') as pid_file:
			pid_file.write(str(os.getpid()))
		newNet = transmission.parse(network_filepath, filePath=True)
		transmission.layout(newNet)
		_update_circuit_slot(owner, modelName, 'network', networkNum, networkName, newNet)
		Path(network_filepath).unlink()
	except Exception:
		app.logger.exception('MATPOWER import failed')
		with locked_open(os.path.join(model_dir, 'matError.txt'), 'w') as errorFile:
			errorFile.write('matError')
	finally:
		Path(model_dir, 'ZPID.txt').unlink(missing_ok=True)


@app.route("/cimImport/<owner>", methods=["POST"])
@login_required
@write_permission_function
@_conversion_job('ZPID.txt')
def cimImport(owner):
	''' API for importing a CGMES/CIM network through pandapower. '''
	modelName = request.form.get('modelName', '')
	networkName = secure_filename(str(request.form.get('networkNameC', 'network1'))) or 'network'
	networkNum = secure_filename(str(request.form.get("networkNum", '1'))) or '1'
	cgmes_version = request.form.get('cgmesVersion', '2.4.15')
	if cgmes_version not in ['2.4.15', '3.0']:
		cgmes_version = '2.4.15'
	if os.path.isfile(path_manager.join('data', 'Model', owner, modelName, networkName + '.omt')):
		return 'Name already exists', 409
	cim_filepaths = []
	for i, cim_file in enumerate(request.files.getlist('cimFiles')):
		if cim_file is None or cim_file.filename == '':
			continue
		filename = secure_filename(cim_file.filename) or ('file' + str(i))
		filepath = path_manager.join('data', 'Model', owner, modelName, 'cim_import_' + str(i) + '_' + filename)
		cim_file.save(filepath)
		if not _is_safe_cim_upload(filepath):
			for saved_filepath in cim_filepaths + [filepath]:
				if os.path.isfile(saved_filepath):
					os.remove(saved_filepath)
			return 'Unsupported or unsafe file', 400
		cim_filepaths.append(filepath)
	if len(cim_filepaths) == 0:
		return 'No files provided', 400
	try:
		importProc = Process(target=_cim_import_background, args=[owner, modelName, networkName, networkNum, cgmes_version, cim_filepaths])
		importProc.start()
	except Exception:
		for path in cim_filepaths:
			Path(path).unlink(missing_ok=True)
		raise
	return 'Success'


def _is_safe_cim_upload(filepath):
	"""
	Internal helper for web is safe cim upload processing.
	"""
	extension = os.path.splitext(filepath)[1].lower()
	if extension not in ['.xml', '.rdf', '.zip']:
		return False
	if extension != '.zip':
		return True
	import zipfile
	try:
		with zipfile.ZipFile(filepath) as zip_file:
			for member in zip_file.namelist():
				member_path = Path(member)
				if member_path.is_absolute() or '..' in member_path.parts:
					return False
	except zipfile.BadZipFile:
		return False
	return True


def _cim_import_background(owner, modelName, networkName, networkNum, cgmes_version, cim_filepaths):
	''' Function to run in the background for CGMES/CIM import. '''
	model_dir = path_manager.join('data', 'Model', owner, modelName)
	pid_filepath = path_manager.join('data', 'Model', owner, modelName, 'ZPID.txt')
	error_filepath = path_manager.join('data', 'Model', owner, modelName, 'cimError.txt')
	try:
		# A killed import then leaves a marker that names a dead process, which the guards remove.
		with locked_open(pid_filepath, 'w') as pid_file:
			pid_file.write(str(os.getpid()))
		newNet = transmission.parseCim(cim_filepaths, cgmes_version=cgmes_version)
		if not any('latitude' in bus and 'longitude' in bus for bus in newNet.get('bus', {}).values()):
			transmission.layout(newNet)
		_update_circuit_slot(owner, modelName, 'network', networkNum, networkName, newNet)
	except ImportError:
		with locked_open(error_filepath, 'w') as errorFile:
			errorFile.write('pandapowerCimError')
	except Exception:
		with locked_open(error_filepath, 'w') as errorFile:
			errorFile.write('cimError')
	finally:
		if os.path.isfile(pid_filepath):
			os.remove(pid_filepath)
		for filepath in cim_filepaths:
			if os.path.isfile(filepath):
				os.remove(filepath)


@app.route("/gridlabdImport/<owner>", methods=["POST"])
@login_required
@write_permission_function
@_conversion_job('ZPID.txt')
def gridlabdImport(owner):
	'''This function is used for gridlabdImporting'''
	modelName = request.form.get("modelName","")
	# Handle request objects
	feederName = secure_filename(str(request.form.get("feederNameG",""))) or 'feeder'
	feederNum = secure_filename(str(request.form.get("feederNum", '1'))) or '1'
	if os.path.isfile(path_manager.join('data', 'Model', owner, modelName, feederName + '.omd')):
		return 'Name already exists', 409
	glm_path = path_manager.join('data', 'Model', owner, modelName, feederName + '.glm')
	request.files['glmFile'].save(glm_path)
	importProc = Process(target=_gridlab_import_background, args=[owner, modelName, feederName, feederNum])
	importProc.start()
	return 'Success'


def _gridlab_import_background(owner, modelName, feederName, feederNum):
	''' Function to run in the background for Gridlabd import. '''
	try:
		glm_path, pid_filepath = [
			path_manager.join('data', 'Model', owner, modelName, filename) for filename in [feederName + '.glm', 'ZPID.txt']
		]
		with locked_open(pid_filepath, 'w') as pid_file:
			pid_file.write(str(os.getpid()))
		# Save .glm file to model folder
		with locked_open(glm_path) as glmFile:
			glmString = glmFile.read()
		newFeeder = dict(**feeder.newFeederWireframe)
		newFeeder["tree"] = feeder.parse(glmString, False)
		# Refuse a GLM with statements that OMF would not write back out, such as macros that run commands.
		feeder.checkTree(newFeeder["tree"])
		if not distNetViz.contains_valid_coordinates(newFeeder["tree"]):
			distNetViz.insert_coordinates(newFeeder["tree"])
		with locked_open(os.path.join(_omfDir, 'static', 'templates/schedules.glm')) as schedFile:
			newFeeder["attachments"] = {"schedules.glm":schedFile.read()}
		_update_circuit_slot(owner, modelName, 'feeder', feederNum, feederName, newFeeder)
	except Exception: 
		filepath = path_manager.join('data', 'Model', owner, modelName, 'gridError.txt')
		with locked_open(filepath, 'w') as errorFile:
			errorFile.write('glmError')
	os.remove(pid_filepath)


@app.route("/opendssImport/<owner>", methods=["POST"])
@login_required
@write_permission_function
@_conversion_job('ZPID.txt')
def dssImport(owner):
	'''This function is used for opendss importing in distnetviz'''
	modelName = request.form.get("modelName","")
	feederName = secure_filename(str(request.form.get("feederNameOpendss",""))) or 'feeder'
	feederNum = secure_filename(str(request.form.get("feederNum", '1'))) or '1'
	if os.path.isfile(path_manager.join('data', 'Model', owner, modelName, feederName + '.omd')):
		return 'Name already exists', 409
	from omf.solvers.opendss import feederImport
	upload = request.files['dssFile']
	suffix = Path(upload.filename or '').suffix.lower()
	snapshot = None
	if suffix in feederImport.FORMATS:
		if not re.fullmatch(r'[1-9][0-9]{0,2}', request.form.get('feederNum', '1')) or not re.fullmatch(
				r'[a-zA-Z0-9][a-zA-Z0-9_ -]{0,119}', request.form.get('feederNameOpendss', '')):
			return 'Invalid feeder name or slot.', 400
		if 'feederName' + feederNum not in _get_model_metadata(owner, modelName):
			abort(404)
		payload = upload.stream.read(feederImport.MAX_UPLOAD + 1)
		if len(payload) > feederImport.MAX_UPLOAD:
			return 'Feeder upload exceeds 16 MiB.', 413
		snapshot = suffix, payload
	else:
		upload.save(path_manager.join('data', 'Model', owner, modelName, feederName + '.dss'))
	importProc = Process(target=_dss_import_background, args=[owner, modelName, feederName, feederNum, snapshot])
	importProc.start()
	return 'Success'


def _dss_import_background(owner, modelName, feederName, feederNum, snapshot=None):
	"""Parse an uploaded feeder and replace the chosen slot only after conversion succeeds."""
	from omf.solvers.opendss import feederImport
	directory = Path(path_manager.join('data', 'Model', owner, modelName))
	marker = directory / 'ZPID.txt'
	try:
		with locked_open(marker, 'w') as pid_file:
			pid_file.write(str(os.getpid()))
		if snapshot is not None:
			newFeeder = feederImport.convert(*snapshot)
		else:
			newFeeder = dict(**feeder.newFeederWireframe)
			newFeeder['syntax'] = 'DSS'
			# Let OpenDSS read the upload and write a clean file beside it in omf's strict form, which omf's reader accepts. A file or a
			# program outside the upload that the import finds in the text is an error ("reference"), so that the upload is refused with the
			# import's sentence before OpenDSS reads a file of the server. Every other kind of issue goes into importWarning.txt beside the
			# clean file, and no coordinates are filled in. A circuit that cannot be imported, such as one that OpenDSS cannot read, raises
			# DssImportError with its sentence.
			clean_path = directory / (feederName + '.clean.dss')
			dssConvert.import_circuit(str(directory / (feederName + '.dss')), str(clean_path), strict=['reference'], fill_coordinates=False)
			dss_tree = dssConvert.dssToTree(clean_path)
			newFeeder["tree"] = dssConvert.evilDssTreeToGldTree(dss_tree)
			if not distNetViz.contains_valid_coordinates(newFeeder["tree"]):
				distNetViz.insert_coordinates(newFeeder["tree"])
		_update_circuit_slot(owner, modelName, 'feeder', feederNum, feederName, newFeeder)
	except Exception as exc:
		with locked_open(directory / 'gridError.txt', 'w') as errorFile:
			errorFile.write(str(exc) if isinstance(exc, (feederImport.ImportProblem, dssConvert.DssImportError)) else 'dssError')
	finally:
		marker.unlink(missing_ok=True)


@app.route("/scadaLoadshape/<owner>/<feederName>", methods=["POST"])
@login_required
@write_permission_function
@_conversion_job('CPID.txt')
def scadaLoadshape(owner, feederName):
	#feederNum = request.form.get("feederNum", '1')
	"""
	Perform scada loadshape processing for OMF helper-library workflows.
	"""
	loadName = 'calibration'
	modelName = request.form.get("modelName","")
	# Do not discard an existing calibration on an incomplete request.
	upload = request.files['scadaFile']
	filepaths = [path_manager.join('data', 'Model', owner, modelName, filename) for filename in ('calibration.csv', 'calibration')]
	for fp in filepaths:
		if os.path.isfile(fp):
			os.remove(fp)
		elif os.path.isdir(fp):
			shutil.rmtree(fp)
	upload.save(path_manager.join('data', 'Model', owner, modelName, loadName + '.csv'))
	dirpath = path_manager.join('data', 'Model', owner, modelName, 'calibration', 'gridlabD')
	if not os.path.isdir(dirpath):
		os.makedirs(dirpath)
	# Run omf calibrate in background
	importProc = Process(target=_background_scada_loadshape, args=[owner, modelName, feederName, loadName])
	importProc.start()
	return 'Success'


def _background_scada_loadshape(owner, modelName, feederName, loadName):
	# heavy lifting background process/omfCalibrate and then deletes PID file
	"""
	Internal helper for web background scada loadshape processing.
	"""
	try:
		pid_filepath = path_manager.join('data', 'Model', owner, modelName, 'CPID.txt')
		with locked_open(pid_filepath, 'w') as pid_file:
			pid_file.write(str(os.getpid()))
		workDir, feederPath, scadaPath, modelDir = [
			path_manager.join('data', 'Model', owner, modelName, filename) for filename in ['calibration', feederName + '.omd', loadName + '.csv', '']
		]
		with locked_open(scadaPath, newline='') as csv_file:
			samples = loadModelingScada.readScadaSamples(csv_file)
		trim = 5
		if len(samples) <= trim:
			raise ValueError('SCADA calibration needs readings beyond the five warm-up steps.')
		step = samples[1][0] - samples[0][0]
		if step not in (dt.timedelta(hours=1), dt.timedelta(minutes=1)) or any(
				b[0] - a[0] != step for a, b in zip(samples, samples[1:])):
			raise ValueError('SCADA readings must be spaced one hour or one minute apart.')
		simLengthUnits = 'hours' if step == dt.timedelta(hours=1) else 'minutes'
		# The uploaded timestamps are local to the feeder clock. GridLAB-D resolves its time zone.
		simStartDate = {'Date': samples[0][0]}
		# omfCalibrate adds the warm-up steps back when setting the simulation clock.
		simLength = len(samples) - trim
		solver = 'FBS'
		calibrateError = (0.05, 5)
		loadModelingScada.omfCalibrate(workDir, feederPath, scadaPath, simStartDate, simLength, simLengthUnits, solver, calibrateError, trim)
		# Keep the original in place until the calibration output is ready.
		calibrated = os.path.join(workDir, 'calibratedFeeder.omd')
		if not os.path.isfile(calibrated):
			raise FileNotFoundError(calibrated)
		shutil.copy2(feederPath, feederPath + '.backup')
		os.replace(calibrated, feederPath)
	except Exception as error:
		with locked_open(os.path.join(modelDir, 'error.txt'), 'w') as errorFile:
			errorFile.write(str(error) if isinstance(error, ValueError) else 'SCADA calibration failed. Check the feeder and uploaded measurements.')
	os.remove(pid_filepath)


@app.route("/loadModelingAmi/<owner>/<feederName>", methods=["POST"])
@login_required
@write_permission_function
@_conversion_job('APID.txt')
def loadModelingAmi(owner, feederName):
	#feederNum = request.form.get('feederNum', '1')
	"""
	Load modeling ami data for OMF processing.
	"""
	loadName = 'ami'
	modelName = request.form.get('modelName', '')
	ami_filepath = path_manager.join('data', 'Model', owner, modelName, loadName + '.csv')
	request.files['amiFile'].save(ami_filepath)
	importProc = Process(target=_background_load_modeling_ami, args=[owner, modelName, feederName, loadName])
	importProc.start()
	return 'Success'


def _background_load_modeling_ami(owner, modelName, feederName, loadName):
	"""
	Internal helper for web background load modeling ami processing.
	"""
	try:
		pid_filepath, ami_filepath, omdPath, outDir, error_filepath = [path_manager.join('data', 'Model', owner, modelName, filename) for filename in 
			['APID.txt', loadName + '.csv', feederName + '.omd', 'amiOutput', 'error.txt']
		]
		with locked_open(pid_filepath, 'w') as pid_file:
			pid_file.write(str(os.getpid()))
		writeNewGlmAndPlayers(omdPath, ami_filepath, outDir)
	except Exception:
		with locked_open(error_filepath, 'w') as errorFile:
			errorFile.write('amiError')
	os.remove(pid_filepath)


# TODO: Check if rename mdb files worked
@app.route("/cymeImport/<owner>", methods=["POST"])
@login_required
@write_permission_function
@_conversion_job('ZPID.txt')
def cymeImport(owner):
	''' API for importing a cyme feeder. '''
	modelName = request.form.get("modelName","")
	feederNum = secure_filename(str(request.form.get("feederNum", '1'))) or '1'
	feederName = secure_filename(str(request.form.get("feederNameC",""))) or 'feeder'
	if os.path.isfile(path_manager.join('data', 'Model', owner, modelName, feederName + '.omd')):
		return 'Name already exists', 409
	mdbFileObject = request.files["mdbNetFile"]
	mdb_filepath = path_manager.join('data', 'Model', owner, modelName, feederName + '.mdb')
	mdbFileObject.save(mdb_filepath)
	print(mdbFileObject.filename)
	importProc = Process(target=_cyme_import_background, args=[owner, modelName, feederNum, feederName])
	importProc.start()
	return 'Success'


def _cyme_import_background(owner, modelName, feederNum, feederName):
	''' Function to run in the background for Milsoft import. '''
	try:
		pid_filepath, error_filepath, mdb_filepath, modelDir = [path_manager.join('data', 'Model', owner, modelName, filename) for filename in
			['ZPID.txt', 'gridError.txt', feederName + '.mdb', '']
		]
		with locked_open(pid_filepath, 'w') as pid_file:
			pid_file.write(str(os.getpid()))
		newFeeder = dict(**feeder.newFeederWireframe)
		newFeeder["tree"] = cymeToGridlab.convertCymeModel(mdb_filepath, modelDir)
		with locked_open(os.path.join(_omfDir, 'static', 'templates/schedules.glm')) as schedFile:
			newFeeder["attachments"] = {"schedules.glm": schedFile.read()}
		_update_circuit_slot(owner, modelName, 'feeder', feederNum, feederName, newFeeder)
	except Exception:
		with locked_open(error_filepath, 'w') as errorFile:
			errorFile.write('cymeError')
	os.remove(pid_filepath)


def _new_simple_feeder(owner, modelName, feederNum=1, writeInput=False, feederName='feeder1'):
	'''Create a simple feeder file in the model directory.'''
	modelDir = path_manager.join("data", "Model", owner, modelName)
	index = 1
	while os.path.exists(os.path.join(modelDir, feederName + '.omd')):
		index += 1
		feederName = 'feeder' + str(index)
	with open(os.path.join(_omfDir, 'static', 'templates/default-feeder.json')) as f:
		contents = f.read()
	with locked_open(path_manager.join('data', 'Model', owner, modelName, feederName + '.omd'), 'x') as f:
		f.write(contents)
	if writeInput:
		_write_to_input(modelDir, feederName, 'feederName' + str(feederNum))
	return 'Success'


@app.route("/copyBaselineFeeder/<owner>/<modelName>", methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs
def copyBaselineFeeder(owner, modelName):
	"""Copy a saved solar baseline to a new slot without exposing a blank design."""
	directory = path_manager.join('data', 'Model', owner, modelName)
	try:
		metadata = _get_model_metadata(owner, modelName)
		if models.get_model(metadata.get('modelType')) is not models.solarEngineering:
			abort(400)
		number, name, circuit = models.solarEngineering.baselineCopy(directory, metadata)
		_update_circuit_slot(owner, modelName, 'feeder', number, name, circuit)
	except (OSError, ValueError, TypeError, KeyError, AttributeError):
		return 'Could not copy the baseline. Check the saved feeder and reload the study.', 400
	return jsonify(number=number, name=name)


@app.route("/newSimpleFeeder/<owner>/<modelName>/<int:feederNum>/<writeInput>", methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs
def newSimpleFeederRequest(owner, modelName, feederNum=1, writeInput=False, feederName='feeder1'):
	'''Route handler for creating a simple feeder.'''
	return _new_simple_feeder(owner, modelName, feederNum, str(writeInput).lower() in ('true', '1'), feederName)


def _new_simple_network(owner, modelName, networkNum=1, writeInput=False, networkName='network1'):
	'''Create a simple network file in the model directory.'''
	modelDir = path_manager.join("data", "Model", owner, modelName)
	index = 1
	while os.path.exists(os.path.join(modelDir, networkName + '.omt')):
		index += 1
		networkName = 'network' + str(index)
	with open(os.path.join(_omfDir, 'static', 'templates/default-network.json')) as f:
		contents = f.read()
	with locked_open(path_manager.join('data', 'Model', owner, modelName, networkName + '.omt'), 'x') as f:
		f.write(contents)
	if writeInput:
		_write_to_input(modelDir, networkName, 'networkName' + str(networkNum))
	return 'Success'


@app.route("/newSimpleNetwork/<owner>/<modelName>/<int:networkNum>/<writeInput>", methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs
def newSimpleNetworkRequest(owner, modelName, networkNum=1, writeInput=False, networkName='network1'):
	'''Route handler for creating a simple network.'''
	return _new_simple_network(owner, modelName, networkNum, str(writeInput).lower() in ('true', '1'), networkName)


@app.route("/newBlankFeeder/<owner>", methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs
def newBlankFeeder(owner):
	'''This function is used for creating a new blank feeder.'''
	modelName = request.form.get("modelName","")
	feederName = secure_filename(str(request.form.get("feederNameNew",""))) or 'feeder'
	feederNum = secure_filename(str(request.form.get("feederNum", '1'))) or '1'
	modelDir = path_manager.join("data", "Model", owner, modelName)
	if os.path.exists(os.path.join(modelDir, feederName + '.omd')):
		return 'Name already exists', 409
	with open(os.path.join(_omfDir, 'static', 'templates/default-feeder.json')) as f:
		_update_circuit_slot(owner, modelName, 'feeder', feederNum, feederName, json.load(f))
	return redirect(url_for("distribution_get", owner=owner, modelName=modelName, feeder_num=feederNum))


@app.route("/newBlankNetwork/<owner>", methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs
def newBlankNetwork(owner):
	'''This function is used for creating a new blank network.'''
	modelName = request.form.get("modelName","")
	networkName = secure_filename(str(request.form.get("networkNameNew",""))) or 'network'
	networkNum = secure_filename(str(request.form.get("networkNum", '1'))) or '1'
	modelDir = path_manager.join("data","Model", owner, modelName)
	if os.path.exists(os.path.join(modelDir, networkName + '.omt')):
		return 'Name already exists', 409
	with open(os.path.join(_omfDir, 'static', 'templates/default-network.json')) as f:
		_update_circuit_slot(owner, modelName, 'network', networkNum, networkName, json.load(f))
	return redirect(url_for('networkGet', owner=owner, modelName=modelName, networkNum=networkNum))


@app.route("/networkData/<owner>/<modelName>/<networkName>/")
@login_required
@read_permission_function
def networkData(owner, modelName, networkName):
	"""
	Perform network data processing for OMF helper-library workflows.
	"""
	filepath = path_manager.join('data', 'Model', owner, modelName, networkName + '.omt')
	thisNet = _read_editor_file(filepath)
	return json.dumps(thisNet), 200, {'Content-Type': 'application/json'}


def _cleanup_error_files(model_dir):
	'''Remove leftover error files from previous runs.'''
	for name in ['gridError.txt', 'error.txt', 'weatherError.txt', 'matError.txt', 'cimError.txt']:
		try:
			os.remove(os.path.join(model_dir, name))
		except FileNotFoundError:
			pass


_RESERVED_FILENAMES = frozenset([
	'ZPID.txt', 'APID.txt', 'NPID.txt', 'CPID.txt', 'WPID.txt', 'TPPID.txt', 'PPID.txt', 'PID.txt',
	'allInputData.json', 'allOutputData.json', 'stderr.txt', 'gridError.txt', 'error.txt', 'weatherError.txt',
	'matError.txt', 'cimError.txt',
])
# Some filesystems ignore case, so compare reserved names without it.
_RESERVED_FILENAMES_FOLDED = frozenset(name.casefold() for name in _RESERVED_FILENAMES)


@contextmanager
def _save_model_files(model_dir, inputs, saved):
	"""Publish all inputs together and undo the submission if starting the worker fails."""
	import tempfile
	cleared = {_modelFileName(name) for name in request.form.getlist('_omfDeleteFile')} - {''}
	# Stage beside the physical model, including for symlinked studies. The solver
	# must never see backups as model inputs or include them in its results.
	with tempfile.TemporaryDirectory(prefix='.run-', dir=Path(model_dir).resolve().parent) as folder:
		staging = Path(folder)
		folder = staging / '.uploads'
		folder.mkdir()
		# A model from before the file chooser stored the text in x or xData.
		# Keep it on the first run unless the user explicitly cleared it.
		for key in [k for k in inputs if k.endswith('DataFileName')]:
			inputs[key] = name = _modelFileName(inputs[key])
			if not name or name in cleared or Path(model_dir, name).exists():
				continue
			legacy = saved.get(key[:-12], saved.get(key[:-8]))
			if legacy is None or legacy == '':
				continue
			legacy = legacy if isinstance(legacy, str) else json.dumps(legacy)
			try:
				data = base64.b64decode(legacy) if name.endswith('.h5') else legacy.encode()
			except ValueError:
				continue  # A binary file read by the browser as text cannot be recovered.
			Path(folder, name).write_bytes(data)
		# A new upload supersedes both a legacy value and a pending Clear.
		for field, upload in request.files.items():
			name = _modelFileName(field)
			if not upload.filename or not name:
				continue
			cleared.discard(name)
			path = Path(folder, name)
			if name.lower().endswith(('.csv', '.json', '.txt')):
				_saveTextUpload(upload, path)
			else:
				upload.save(path)
		metadata = Path(folder, 'allInputData.json')
		metadata.write_text(json.dumps(inputs, indent=4), encoding='utf-8')
		shutil.copymode(Path(model_dir, metadata.name), metadata)
		# Never show the previous result alongside the new inputs. Retain the
		# original files until startup succeeds, without copying large uploads.
		with ExitStack() as rollback:
			for name in cleared | {'allOutputData.json'}:
				path = Path(model_dir, name)
				if path.is_file():
					os.replace(path, staging / name)
					rollback.callback(os.replace, staging / name, path)
			for pending in Path(folder).iterdir():
				path = Path(model_dir, pending.name)
				replacing = path.is_file()
				if replacing:
					backup = staging / path.name
					try:
						os.link(path, backup)
					except OSError:
						shutil.copy2(path, backup)
					rollback.callback(os.replace, backup, path)
				os.replace(pending, path)
				if not replacing:
					rollback.callback(path.unlink, missing_ok=True)
			yield
			rollback.pop_all()


def _saveTextUpload(file, path):
	''' Store an uploaded .csv, .json or .txt file as UTF-8 without a byte order mark (a UTF-16 file, known by its byte
	order mark, re-encoded, other bytes that are not UTF-8 replaced), keeping its line ends. '''
	head = file.read(3)
	utf16 = head[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
	decoder = codecs.getincrementaldecoder('utf-16' if utf16 else 'utf-8')('replace')
	with open(path, 'w', encoding='utf-8', newline='') as f:
		f.write(decoder.decode(b'' if head == codecs.BOM_UTF8 else head))
		for chunk in iter(lambda: file.read(1 << 20), b''):
			f.write(decoder.decode(chunk))
		f.write(decoder.decode(b'', final=True))


def _modelFileName(name):
	''' Return name as a plain file name that a model's form may write or delete in its folder, or '' when it may not.
	Feeder and network files are managed by the editor routes, never by model forms. '''
	name = secure_filename(name)
	folded = name.casefold()
	return '' if folded in _RESERVED_FILENAMES_FOLDED or folded.endswith(('.omd', '.omt', '.omc')) else name


def _cancel_pid_processes(model_dir):
	"""Cancel known editor workers. Return False while an import still owns a reservation.
	Callers hold the submission lock. Only a 'live' marker's process is signalled (see _signal_marker). Markers of
	exited or reused PIDs are removed without a signal. A starting, unverified or foreground marker stays, and so does a
	live one whose signal was refused."""
	for name in _CONVERSION_MARKERS:
		pid_path = Path(model_dir, name)
		marker = _marker_state(pid_path)
		# An import can hold a reservation before its worker has written its PID.
		if marker.state in ('missing', 'starting'):
			continue
		if marker.state != 'stale' and _signal_marker(marker) == 'running':
			continue
		_remove_marker(pid_path, marker)
	return not _conversion_pending(model_dir)


def _unchecked_note(model_dir, names):
	"""Explain, for a refusal or a cancel, which of these markers' processes OMF left running because it cannot read
	their start times, so cannot tell them from later processes that reused their PIDs. '' when there are none."""
	markers = [_marker_state(Path(model_dir, name)) for name in names]
	pids = [str(marker.pid) for marker in markers if marker.state == 'unverified']
	if not pids:
		return ''
	note = (f' OMF did not stop process {", ".join(pids)}: it cannot check that the process belongs to this study and not'
		' to a later program that reused its ID. Stop it by hand if it belongs to this study.')
	if psutil is None:
		# psutil is imported when OMF starts.
		note += ' With psutil installed and OMF restarted, OMF can check.'
		if sys.platform == 'win32':
			# _process_start counts every PID as alive here, so stopping the process does not free the study.
			note += ' Until then the study stays locked: without psutil, OMF cannot tell that the process has stopped.'
	return note


def _editor_data(field):
	'''Reject incomplete saves before changing files, metadata or running jobs.'''
	try:
		data = json.loads(request.form[field])
	except ValueError:
		abort(400, 'Invalid editor JSON')
	if not isinstance(data, dict) or not data:
		abort(400, 'Expected an editor document')
	return data


def _feeder_archive(omd, main_name, source):
	"""Bundle only the submitted simulator text, never files from the model directory."""
	import zipfile

	attachments = omd.get('attachments', {})
	if not isinstance(attachments, dict):
		raise ValueError
	if main_name.endswith('.glm'):
		attachments = feeder.resolveAmiAttachments(omd['tree'], attachments)
	archive = io.BytesIO()
	files, directories = {main_name}, set()
	with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as output:
		output.writestr(main_name, source)
		for name, contents in attachments.items():
			# Coloring files and map layers are structured OMD metadata.
			if not isinstance(contents, str):
				continue
			if len(name) > 4096 or any(not part or len(part) > 255 or part.endswith('.')
					or path_manager._sanitize_component(part) != part or re.search(r'[\x00-\x1f\x7f]', part)
					for part in name.split('/')):
				raise ValueError
			# Preserve relative include paths without ambiguities on case-insensitive filesystems.
			key = name.casefold()
			parents = {key[:i] for i, c in enumerate(key) if c == '/'}
			if key in files or key in directories or files & parents:
				raise ValueError
			if not key.endswith(('.glm', '.dss', '.player', '.csv', '.txt', '.dat', '.inc', '.tmy', '.tmy2', '.tmy3', '.epw', '.json')):
				raise ValueError
			files.add(key)
			directories.update(parents)
			output.writestr(name, contents)
	archive.seek(0)
	return archive


@app.route("/exportFeeder/<owner>/<modelName>/<feederName>", methods=["POST"])
@login_required
@read_permission_function
def exportFeeder(owner, modelName, feederName):
	"""Export unsaved editor changes in the feeder's native format without saving or solving."""
	from flask import send_file

	def error(message, status=400):
		return app.response_class(message, status=status, mimetype='text/plain')

	try:
		if any(not part or part.endswith('.') or path_manager._sanitize_component(part) != part
				for part in (owner, modelName, feederName)):
			return error('Invalid model or feeder name.')
		metadata = _get_model_metadata(owner, modelName)
		path = Path(path_manager.join('data', 'Model', owner, modelName, feederName + '.omd'))
		if (not isinstance(metadata, dict) or not any(re.fullmatch(r'feederName\d+', k) and v == feederName for k, v in metadata.items())
				or path.is_symlink() or not path.is_file()):
			return error('This feeder is no longer part of the model. Reload the map.', 404)
	except (OSError, ValueError, PathManager.PathTraversalError):
		return error('Invalid model or feeder name.')
	try:
		payload = _editor_data('feederObjectJson')
		if payload.get('type') != 'FeatureCollection' or not isinstance(payload.get('features'), list):
			raise ValueError
		keys = set()
		for feature in payload['features']:
			props = feature['properties']
			key = str(props['treeKey'])
			if feature['type'] != 'Feature' or key in keys or 'tree' in props:
				raise ValueError
			if key != 'omd' and (not key.isdecimal() or feature['geometry']['type'] not in ('Point', 'LineString')
					or not isinstance(props['treeProps'], dict) or not props['treeProps']):
				raise ValueError
			keys.add(key)
		omd = geo.convert_featurecollection_to_omd(payload)
		if not omd['tree']:
			raise ValueError
		for obj in omd['tree'].values():
			obj.pop('geo_py_validation_status', None)
		engine = models.__neoMetaModel__.feederFormat(omd)
	except (BadRequest, ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError, OverflowError):
		return error('Expected a nonempty map with valid feeder features.')
	if not engine:
		return error('Cannot determine whether this feeder uses GridLAB-D or OpenDSS.')
	try:
		if engine == 'OpenDSS':
			main_name = 'feeder.dss'
			commands = dssConvert.evilGldTreeToDssTree(omd['tree'])
			if len(commands) != len(omd['tree']):
				raise ValueError
			source = ''.join(dssConvert.dssLines(commands))
		else:
			main_name = 'feeder.glm'
			source = feeder.sortedWrite(omd['tree'])
	except Exception:
		# Both legacy writers raise generic exceptions containing raw submitted object data.
		return error(f'Could not convert all map objects to {engine}. Check their names and connections.')
	try:
		archive = _feeder_archive(omd, main_name, source)
	except (ValueError, TypeError, PathManager.PathTraversalError):
		return error('Use unique relative attachment names and supported simulator text files.')
	return send_file(archive, mimetype='application/zip', as_attachment=True, download_name='feeder.zip')


@app.route("/saveFeeder/<owner>/<modelName>/<feederName>/<int:feederNum>", methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs(cancels_conversion=True)
def saveFeeder(owner, modelName, feederName, feederNum):
	"""Save feeder data. Also used for cancelling a file import, file conversion, or feeder-load overwrite."""
	model_dir = path_manager.join("data", "Model", owner, modelName)
	feeder_file = path_manager.join("data", "Model", owner, modelName, feederName + ".omd")
	payload = _editor_data('feederObjectJson')
	if _get_model_metadata(owner, modelName).get('feederName' + str(feederNum)) not in (None, feederName):
		return 'The selected feeder has changed. Reopen the editor.', 409
	if payload.get('type') == 'FeatureCollection':
		payload = geo.convert_featurecollection_to_omd(payload)
	# An OpenDSS bus name has no dot, since OpenDSS reads what follows a dot as the bus's nodes. The map adds a placeholder bus for an
	# element that a control watches (such as "line.l1"), which would be written into the .dss file as a setbusxy line that OpenDSS
	# refuses. Such a bus is dropped.
	if payload.get('syntax') == 'DSS':
		tree = payload.get('tree', {})
		for key in [k for k, v in tree.items() if v.get('object') == 'bus' and '.' in str(v.get('name', ''))]:
			del tree[key]
	serialized = json.dumps(payload, indent=4)
	if not _cancel_pid_processes(model_dir):
		note = _unchecked_note(model_dir, _CONVERSION_MARKERS)
		return 'Wait for the input conversion to finish before saving changes.' + note, 423
	_cleanup_error_files(model_dir)
	mode = 'r+' if os.path.isfile(feeder_file) else 'w'
	with locked_open(feeder_file, mode) as f:
		# The editor saves every time it opens; leave an unchanged feeder file alone.
		if mode != 'r+' or f.read() != serialized:
			f.seek(0)
			f.truncate(0)
			f.write(serialized)
	_write_to_input(model_dir, feederName, 'feederName' + str(feederNum))
	return 'Success'


@app.route("/saveFile/<owner>/<modelName>/<fileName>", methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs(cancels_conversion=True)
def saveFile(owner, modelName, fileName):
	"""Save file data. Also used for cancelling a file import, file conversion, or file-load overwrite."""
	# Validate the file path before changing anything. Check the name PathManager
	# writes, not the posted one: it drops characters such as '<' and NUL, so "PID.txt<" would be stored as PID.txt.
	file_file = path_manager.join("data", "Model", owner, modelName, fileName)
	if not _modelFileName(os.path.basename(file_file)):
		return 'Reserved filename', 400
	payload = request.form['fileContents']
	model_dir = path_manager.join("data", "Model", owner, modelName)
	if not _cancel_pid_processes(model_dir):
		note = _unchecked_note(model_dir, _CONVERSION_MARKERS)
		return 'Wait for the input conversion to finish before saving changes.' + note, 423
	_cleanup_error_files(model_dir)
	mode = 'r+' if os.path.isfile(file_file) else 'w'
	with locked_open(file_file, mode, newline='') as f:
		# The editor's form posts CRLF line breaks; a file that had none keeps LF ones.
		newline = '\r\n' if mode == 'r+' and b'\r\n' in f.buffer.read() else '\n'
		payload = payload.replace('\r\n', '\n').replace('\n', newline)
		f.seek(0)
		f.truncate(0)
		f.write(payload)
	return 'Success'


@app.route("/saveNetwork/<owner>/<modelName>/<networkName>/<int:networkNum>", methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs
def saveNetwork(owner, modelName, networkName, networkNum):
	''' Save network data. '''
	model_dir = path_manager.join('data', 'Model', owner, modelName)
	# Validate the network path BEFORE writing metadata to prevent second-order injection
	filepath = path_manager.join('data', 'Model', owner, modelName, networkName + '.omt')
	payload = _editor_data('networkObjectJson')
	if _get_model_metadata(owner, modelName).get('networkName' + str(networkNum)) not in (None, networkName):
		return 'The selected network has changed. Reopen the editor.', 409
	serialized = json.dumps(payload, indent=4)
	mode = 'r+' if os.path.isfile(filepath) else 'w'
	with locked_open(filepath, mode) as f:
		f.truncate(0)
		f.write(serialized)
	_write_to_input(model_dir, networkName, 'networkName' + str(networkNum))
	return 'Success'


@app.route("/renameFeeder/<owner>/<modelName>/<oldName>/<newName>/<int:feederNum>", methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs
def renameFeeder(owner, modelName, oldName, newName, feederNum):
	''' rename a feeder. '''
	newName = secure_filename(newName) or 'feeder'
	return _update_circuit_slot(owner, modelName, 'feeder', feederNum, newName, rename_from=oldName)


@app.route("/renameNetwork/<owner>/<modelName>/<oldName>/<networkName>/<int:networkNum>", methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs
def renameNetwork(owner, modelName, oldName, networkName, networkNum):
	''' rename a network. '''
	networkName = secure_filename(networkName) or 'network'
	return _update_circuit_slot(owner, modelName, 'network', networkNum, networkName, rename_from=oldName)


@app.route("/removeFeeder/<owner>/<modelName>/<int:feederNum>", methods=["POST"])
@app.route("/removeFeeder/<owner>/<modelName>/<int:feederNum>/<feederName>", methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs
def removeFeederRequest(owner, modelName, feederNum, feederName=None):
	''' Remove feeder from web.'''
	if feederName is not None and _get_model_metadata(owner, modelName).get('feederName' + str(feederNum)) != feederName:
		return 'The selected feeder has changed. Reopen the editor.', 409
	_update_circuit_slot(owner, modelName, 'feeder', feederNum)
	return 'Success', 200


@app.route("/loadFeeder/<frfeederName>/<frmodelName>/<modelName>/<int:feederNum>/<frUser>/<owner>", methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs
def loadFeeder(frfeederName, frmodelName, modelName, feederNum, frUser, owner):
	'''Load a feeder from one model to another.'''
	if frUser != "public":
		frUser = User.cu()
		frFeederPath = path_manager.join('data', 'Model', frUser, frmodelName, frfeederName + '.omd')
	else:
		frFeederPath = path_manager.join('static', 'publicFeeders', frfeederName + '.omd')
	feeder_string = _read_editor_file(frFeederPath, as_text=True)
	feederName = _get_model_metadata(owner, modelName).get('feederName' + str(feederNum))
	if not feederName:
		abort(404)
	destPath = path_manager.join('data', 'Model', owner, modelName, feederName + '.omd')
	mode = 'r+' if os.path.isfile(destPath) else 'w'
	with locked_open(destPath, mode) as outFile:
		outFile.truncate(0)
		outFile.write(feeder_string)
	return redirect(url_for("distribution_get", owner=owner, modelName=modelName, feeder_num=feederNum))


@app.route("/loadFile/<frfileName>/<frmodelName>/<modelName>/<int:fileNum>/<frUser>/<owner>", methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs
def loadFile(frfileName, frmodelName, modelName, fileNum, frUser, owner):
	'''Load a file from one model to another.'''
	if frUser != "public":
		frUser = User.cu()
		frFilePath = path_manager.join('data', 'Model', frUser, frmodelName, frfileName)
	else:
		frFilePath = path_manager.join('solvers', 'opendss', frfileName)
	file_string = _read_editor_file(frFilePath, as_text=True)
	fileName = _get_model_metadata(owner, modelName).get('fileName' + str(fileNum))
	if not fileName:
		return 'No file in this slot', 404
	destPath = path_manager.join('data', 'Model', owner, modelName, fileName)
	if not _modelFileName(os.path.basename(destPath)):
		return 'Reserved filename', 400
	mode = 'r+' if os.path.isfile(destPath) else 'w'
	with locked_open(destPath, mode) as outFile:
		outFile.truncate(0)
		outFile.write(file_string)
	return redirect(url_for('distribution_text_get', owner=owner, modelName=modelName, fileName=fileName))


@app.route("/cleanUpFeeders/<owner>/<modelName>", methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs
def cleanUpFeeders(owner, modelName):
	'''Go through allInputData and fix feeder Name keys'''
	allInput = _get_model_metadata(owner, modelName)
	feeders = {}
	feederKeys = ['feederName1', 'feederName2', 'feederName3', 'feederName4', 'feederName5']
	import pprint as pprint
	pprint.pprint(allInput)
	for key in feederKeys:
		feederName = allInput.get(key,'')
		if feederName != '':
			feeders[key] = feederName
		allInput.pop(key,None)
	for i,key in enumerate(sorted(feeders)):
		allInput['feederName'+str(i+1)] = feeders[key]
	pprint.pprint(allInput)
	modelDir = path_manager.join("data", "Model", owner, modelName)
	with locked_open(os.path.join(modelDir, "allInputData.json"), "r+") as f:
		f.truncate(0)
		json.dump(allInput, f, indent=4)
	return redirect(url_for('showModel', owner=owner, modelName=modelName))


@app.route("/removeNetwork/<owner>/<modelName>/<int:networkNum>", methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs
def removeNetworkRequest(owner, modelName, networkNum):
	'''Remove network from web.'''
	_update_circuit_slot(owner, modelName, 'network', networkNum)
	return 'Success', 200


@app.route("/climateChange/<owner>/<feederName>", methods=["POST"])
@login_required
@write_permission_function
@_conversion_job('WPID.txt')
def climateChange(owner, feederName):
	"""
	Perform climate change processing for OMF helper-library workflows.
	"""
	model_name = request.form.get('modelName')
	# Remove files that could be left over from a previous run
	filepaths = [
		path_manager.join('data', 'Model', owner, model_name, filename) for filename in ['weatherAirport.csv', 'uscrn-weather-data.csv']
	]
	for fp in filepaths:
		if os.path.isfile(fp):
			os.remove(fp)
	importOption = request.form.get('climateImportOption')
	zipCode = request.form.get('zipCode')
	station = request.form.get("uscrnStation")
	year_str = request.form.get("uscrnYear")
	importProc = Process(target=_background_climate_change, args=[owner, model_name, feederName, importOption, zipCode, station, year_str])
	importProc.start()
	return "Success"


def _background_climate_change(owner, modelName, feederName, importOption, zipCode, station, year_str):
	"""
	Internal helper for web background climate change processing.
	"""
	try:
		omdPath, pid_filepath, error_filepath = [
			path_manager.join('data', 'Model', owner, modelName, filename) for filename in [feederName + '.omd', 'WPID.txt', 'error.txt']
		]
		with locked_open(pid_filepath, 'w') as pid_file:
			pid_file.write(str(os.getpid()))
		if importOption not in ('USCRNImport', 'tmyImport'):
			raise ValueError("Invalid weather import option selected.")
		if importOption == "USCRNImport":
			try:
				year = int(year_str)
			except:
				raise Exception("Invalid year was submitted.")
			if station is None or len(station) == 0:
				raise Exception("Invalid station was submitted.")
			weather.attachHistoricalWeather(omdPath, year, station)
		elif importOption == 'tmyImport':
			# Old calibration logic. Preserve for the sake of the 'tmyImport' option
			with locked_open(omdPath) as inFile:
				feederJson = json.load(inFile)
			for key in list(feederJson['tree'].keys()):
				if (feederJson['tree'][key].get('object') == 'climate') or (feederJson['tree'][key].get('name') == 'weatherReader'):
					del feederJson['tree'][key]
			for key in list(feederJson['attachments'].keys()):
				if (key.endswith('.tmy2')) or (key == 'weatherAirport.csv'):
					del feederJson['attachments'][key]
			# Old tmy2 weather operation
			climateName = weather.zipCodeToClimateName(zipCode)
			tmyFilePath = os.path.join(_omfDir, 'data', 'Climate', climateName + '.tmy2')
			feederJson['tree'][feeder.getMaxKey(feederJson['tree'])+1] = {'object':'climate','name':'Climate','interpolate':'QUADRATIC', 'tmyfile':'climate.tmy2'}
			with locked_open(tmyFilePath) as tmyFile:
				feederJson['attachments']['climate.tmy2'] = tmyFile.read()
			with locked_open(omdPath, 'r+') as f:
				f.truncate(0)
				json.dump(feederJson, f, indent=4)
	except Exception as e:
		with locked_open(error_filepath, 'w') as errorFile:
			errorFile.write(str(e) or 'climateError')
	finally:
		Path(pid_filepath).unlink(missing_ok=True)


@app.route("/anonymize/<owner>/<feederName>", methods=["POST"])
@login_required
@write_permission_function
@_conversion_job('NPID.txt')
def anonymize(owner, feederName):
	"""
	Perform anonymize processing for OMF helper-library workflows.
	"""
	modelName = request.form.get('modelName')
	# Validate paths before spawning background process
	path_manager.join('data', 'Model', owner, modelName, feederName + '.omd')
	options = {
		'nameOption': request.form.get('anonymizeNameOption'),
		'locOption': request.form.get('anonymizeLocationOption'),
		'new_center_coords': request.form.get('new_center_coords'),
		'translationRight': request.form.get('translateRight'),
		'translationUp': request.form.get('translateUp'),
		'rotation': request.form.get('rotate'),
		'shufPerc': request.form.get('shufflePerc'),
		'noisePerc': request.form.get('noisePerc'),
		'modifyLengthSize': request.form.get('modifyLengthSize'),
		'smoothLoadGen': request.form.get('smoothLoadGen'),
		'shuffleLoadGen': request.form.get('shuffleLoadGen'),
		'addNoise': request.form.get('addNoise'),
		'scale': request.form.get('scale'),
	}
	importProc = Process(target=_background_anonymize, args=[owner, modelName, feederName, options])
	importProc.start()
	return 'Success'


def _owns_worker_marker(marker):
	try:
		return marker.read_text() == str(os.getpid())
	except FileNotFoundError:
		return False


def _save_anonymized_circuit(path, original, circuit, *, marker=None):
	"""Reject invalid output or a stale edit before overwriting a circuit."""
	serialized = json.dumps(circuit, indent=4, allow_nan=False)
	model_dir = Path(path).parent
	# Lock before opening the circuit: every caller takes the submission lock before any file lock.
	with _inputs_lock(model_dir) as busy, locked_open(path, 'r+') as f:
		if f.read() != original or busy:
			raise ValueError('Circuit changed or in use during anonymization.')
		if marker is not None:
			# A feeder edit can cancel this job and start another one.
			if not _owns_worker_marker(marker):
				return
		elif _conversion_pending(model_dir, clean=True):
			raise ValueError('Another circuit conversion is in progress.')
		f.seek(0)
		f.write(serialized)
		f.truncate()


def _background_anonymize(owner, modelName, feederName, options):
	"""Anonymize a feeder without overwriting a newer edit."""
	pid_filepath = Path(path_manager.join('data', 'Model', owner, modelName, 'NPID.txt'))
	try:
		omdPath = path_manager.join('data', 'Model', owner, modelName, feederName + '.omd')
		with locked_open(pid_filepath, 'w') as pid_file:
			pid_file.write(str(os.getpid()))
		with locked_open(omdPath, 'r') as inFile:
			original = inFile.read()
		inFeeder = json.loads(original)
		# Name option
		if options['nameOption'] == 'pseudonymize':
			anonymization.distPseudomizeNames(inFeeder)
		elif options['nameOption'] == 'randomize':
			anonymization.distRandomizeNames(inFeeder)
		# Location option
		if options['locOption'] == 'translation':
			geo.insert_missing_nodes(inFeeder)
			geo.insert_wgs84_coordinates(inFeeder)
			geo.transform_wgs84_coordinates(inFeeder, options['new_center_coords'], options['translationUp'], options['translationRight'], options['rotation'])
		elif options['locOption'] == 'randomize':
			anonymization.distRandomizeLocations(inFeeder)
		elif options['locOption'] == 'forceLayout':
			geo.insert_missing_nodes(inFeeder)
			geo.insert_wgs84_coordinates(inFeeder, force_layout=True, scale=options['scale'])
		# Electrical properties
		if options['modifyLengthSize'] == 'modifyLengthSize':
			anonymization.distModifyTriplexLengths(inFeeder)
			anonymization.distModifyConductorLengths(inFeeder)
		if options['smoothLoadGen'] == 'smoothLoadGen':
			anonymization.distSmoothLoads(inFeeder)
		if options['shuffleLoadGen'] == 'shuffleLoadGen':
			anonymization.distShuffleLoads(inFeeder, options['shufPerc'])
		if options['addNoise'] == 'addNoise':
			anonymization.distAddNoise(inFeeder, options['noisePerc'])
		_save_anonymized_circuit(omdPath, original, inFeeder, marker=pid_filepath)
	except Exception:
		if _owns_worker_marker(pid_filepath):
			error_path = path_manager.join('data', 'Model', owner, modelName, 'gridError.txt')
			with locked_open(error_path, 'w') as errorFile:
				errorFile.write('anonymizeError')
	finally:
		if _owns_worker_marker(pid_filepath):
			pid_filepath.unlink(missing_ok=True)


@app.route("/zillowHouses", methods=["POST"])
@login_required
@write_permission_function
@_conversion_job('ZPID.txt')
def zillow_houses(owner):
	"""Generate synthetic houses in the shared feeder conversion slot."""
	model_name = request.form['modelName']
	model_dir = path_manager.join("data", "Model", owner, model_name)
	try:
		triplex_objects = json.loads(request.form['triplexObjects'])
	except ValueError:
		abort(400)
	Path(model_dir, 'zillow_houses.json').unlink(missing_ok=True)
	importProc = Process(target=_background_zillow_houses, args=[model_dir, triplex_objects])
	importProc.start()
	return "Success"


def _background_zillow_houses(model_dir, triplex_objects):
	"""
	Internal helper for web background zillow houses processing.
	"""
	try:
		pid_filepath = os.path.join(model_dir, "ZPID.txt")
		with locked_open(pid_filepath, 'w') as pid_file:
			pid_file.write(str(os.getpid()))
		zillow_houses = {}
		for obj in triplex_objects:
			zillow_houses[obj['key']] = loadModeling.get_random_new_house()
		payload_filepath = os.path.join(model_dir, "zillow_houses.json")
		with locked_open(payload_filepath, 'w') as f:
			json.dump(zillow_houses, f)
	except Exception:
		with locked_open(os.path.join(model_dir, "error.txt"), 'w') as error_file:
			error_file.write('zillowError')
	finally:
		Path(pid_filepath).unlink(missing_ok=True)


@app.route("/checkZillowHouses", methods=["POST"])
@login_required
@read_permission_function
def check_zillow_houses():
	"""
	Perform check zillow houses processing for OMF helper-library workflows.
	"""
	owner = request.form.get("user")
	model_name = request.form.get("modelName")
	model_dir = path_manager.join("data", "Model", owner, model_name)
	error_filepath = os.path.join(model_dir, "error.txt")
	if os.path.isfile(error_filepath):
		with locked_open(error_filepath) as f:
			error_message = f.read()
		return jsonify(error=error_message), 500
	# A marker left by a killed worker does not count, so the page stops waiting and reports the failure.
	if _marker_active(os.path.join(model_dir, "ZPID.txt")):
		return ("", 202)
	payload_filepath = os.path.join(model_dir, "zillow_houses.json")
	if os.path.isfile(payload_filepath):
		with locked_open(payload_filepath) as f:
			data = json.load(f)
		return jsonify(data)
	abort(404)


@app.route("/anonymizeTran/<owner>/<networkName>", methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs
def anonymizeTran(owner, networkName):
	"""
	Perform anonymize tran processing for OMF helper-library workflows.
	"""
	modelName = request.form.get('modelName')
	# Validate path before spawning background process
	path_manager.join('data', 'Model', owner, modelName, networkName + '.omt')
	options = {
		'nameOption': request.form.get('anonymizeNameOption'),
		'locOption': request.form.get('anonymizeLocationOption'),
		'translationRight': request.form.get('translateRight'),
		'translationUp': request.form.get('translateUp'),
		'rotation': request.form.get('rotate'),
		'shufPerc': request.form.get('shufflePerc'),
		'noisePerc': request.form.get('noisePerc'),
		'shuffleLoadGen': request.form.get('shuffleLoadGen'),
		'addNoise': request.form.get('addNoise'),
	}
	# Clear an error left by an earlier run, so checkAnonymizeTran reports this one.
	error_path = path_manager.join('data', 'Model', owner, modelName, 'gridError.txt')
	if os.path.isfile(error_path):
		os.remove(error_path)
	# Create the PID file before the process starts, so the page's first check already sees this run and the process cannot remove the file before it exists.
	pid_path = path_manager.join('data', 'Model', owner, modelName, 'TPPID.txt')
	with locked_open(pid_path, 'w') as outFile:
		outFile.write('WORKING')
	try:
		importProc = Process(target=_background_anonymizeTran, args=[owner, modelName, networkName, options])
		importProc.start()
	except BaseException:
		Path(pid_path).unlink(missing_ok=True)
		raise
	return 'Success'


def _background_anonymizeTran(owner, modelName, networkName, options):
	"""
	Internal helper for web background anonymize tran processing.
	"""
	pid_path = path_manager.join('data', 'Model', owner, modelName, 'TPPID.txt')
	try:
		omtPath = path_manager.join('data', 'Model', owner, modelName, networkName + '.omt')
		with locked_open(omtPath, 'r') as inFile:
			original = inFile.read()
		inNetwork = json.loads(original)
		# Name options
		if options['nameOption'] == 'pseudonymize':
			anonymization.tranPseudomizeNames(inNetwork)
		elif options['nameOption'] == 'randomize':
			anonymization.tranRandomizeNames(inNetwork)
		# Location options
		if options['locOption'] == 'translation':
			anonymization.tranTranslateLocations(inNetwork, options['translationRight'], options['translationUp'], options['rotation'])
		elif options['locOption'] == 'randomize':
			anonymization.tranRandomizeLocations(inNetwork)
		# Electrical properties
		if options['shuffleLoadGen']:
			anonymization.tranShuffleLoadsAndGens(inNetwork, options['shufPerc'])
		if options['addNoise']:
			anonymization.tranAddNoise(inNetwork, options['noisePerc'])
		_save_anonymized_circuit(omtPath, original, inNetwork)
	except Exception:
		app.logger.exception('Could not anonymize network %r in model %r', networkName, modelName)
		error_path = path_manager.join('data', 'Model', owner, modelName, 'gridError.txt')
		with locked_open(error_path, 'w') as errorFile:
			errorFile.write('anonymizeError')
	finally:
		if os.path.isfile(pid_path):
			os.remove(pid_path)


@app.route("/checkAnonymizeTran/<owner>/<modelName>", methods=["GET"])
@login_required
@read_permission_function
def checkAnonymizeTran(owner, modelName):
	''' Report a failed or running network anonymization the way checkConversion reports imports. Only the editor's anonymize()
	polls this, so a TPPID.txt left behind by a killed process or an older version's failed run does not block the editor when it loads. '''
	error_path, pid_path = [path_manager.join('data', 'Model', owner, modelName, filename) for filename in ('gridError.txt', 'TPPID.txt')]
	if os.path.isfile(error_path):
		with locked_open(error_path) as f:
			return jsonify(error=f.read())
	return jsonify(exists=os.path.isfile(pid_path))


@app.route('/displayMap/<owner>/<modelName>/<int:feederNum>', methods=["GET"])
@login_required
@read_permission_function
def displayOmdMap(owner, modelName, feederNum):
	'''API to render omd on a leaflet map using a new template '''
	feeder_dict = _get_model_metadata(owner, modelName)
	feeder_name = feeder_dict.get('feederName' + str(feederNum))
	if not feeder_name:
		abort(404)
	feeder_filepath = path_manager.join('data', 'Model', owner, modelName, feeder_name + '.omd')
	omd = _read_editor_file(feeder_filepath)
	# Show which simulation engine the model runs, the feeder formats it takes, and the engine this feeder was built for.
	model = models.get_model(feeder_dict.get('modelType'))
	model_engine = getattr(model, 'feederEngine', None)
	model_formats = getattr(model, 'feederFormats', None)
	feeder_format = models.__neoMetaModel__.feederFormat(omd)
	geo.insert_missing_nodes(omd)
	geo.insert_wgs84_coordinates(omd)
	# - The csrf token is automatically passed to all template
	all_data = _get_data_names()
	# - The template writes each value into its script with tojson, which escapes quotes and HTML.
	return render_template(
		'geoJson.html',
		featureCollection=geo.convert_omd_to_featurecollection(omd),
		componentsCollection=geo.get_component_featurecollection(),
		thisOwner=owner,
		thisModelName=modelName,
		thisFeederName=feeder_name,
		thisFeederNum=feederNum,
		publicFeeders=all_data['publicFeeders'],
		userFeeders=all_data['feeders'],
		currentUser=User.cu(),
		showFileMenu=User.cu() == owner or User.cu() == 'admin',
		isOnline=True,
		showAddNewObjectsButton=True,
		showAttachmentsButton=True,
		showAddGeojsonButton=True,
		modelEngine=model_engine,
		modelFormats=model_formats,
		feederFormat=feeder_format)


# - (2026-04-13): This function currently isn't called from anywhere
#def omdToGeoJson(feederName, modelDir):
#	''' Function to run in the background for displaying omd on leaflet map, by converting omd to geojson. '''
#	try:
#		geojsonFile, feederFile, conFile = [os.path.join(modelDir, filename) for filename in (feederName + '.geojson', feederName + '.omd', 'ZPID.txt')]
#		geojson = geo.omdGeoJson(feederFile)
#		with locked_open(geojsonFile, 'w') as f:
#			json.dump(geojson, f, indent=4)
#		os.remove(conFile)
#	except Exception as e:
#		filepath = os.path.join(modelDir, 'error.txt')
#		with locked_open(filepath, 'w') as errorFile:
#			errorFile.write(e)
#		os.remove(conFile)


@app.route('/commsMap/<owner>/<modelName>/<int:feederNum>', methods=["GET"])
@login_required
@read_permission_function
def commsMap(owner, modelName, feederNum):
	'''Render omc on a leaflet map.'''
	feederDict = _get_model_metadata(owner, modelName)
	feederName = feederDict.get('feederName' + str(feederNum))
	if not feederName:
		abort(404)
	feederFile = path_manager.join('data', 'Model', owner, modelName, feederName + '.omc')
	geojson = _read_editor_file(feederFile)
	return render_template('commsNetViz.html', geojson=geojson, owner=owner, modelName=modelName, feederNum=feederNum, feederName=feederName)


@app.route('/redisplayGrid', methods=["POST"])
@login_required
def redisplayGrid():
	'''Redisplay comms grid on edits'''
	geoDict = request.get_json()
	nxG = comms.omcToNxg(geoDict)
	comms.clearFiber(nxG)
	comms.clearRFEdges(nxG)
	comms.setFiber(nxG)
	comms.setRF(nxG)
	comms.setFiberCapacity(nxG)
	comms.setRFEdgeCapacity(nxG)
	comms.calcBandwidth(nxG)
	#need to runs comms updates here
	geoJson = comms.graphGeoJson(nxG)
	return jsonify(newgeojson=geoJson)


@app.route('/saveCommsMap/<owner>/<modelName>/<feederName>/<int:feederNum>', methods=["POST"])
@login_required
@write_permission_function
@_require_idle_inputs
def saveCommsMap(owner, modelName, feederName, feederNum):
	# Validate feederName before passing to comms.saveOmc (which uses os.path.join)
	"""
	Save comms map data produced by this workflow.
	"""
	path_manager.join('data', 'Model', owner, modelName, feederName + '.omc')
	if not os.path.isfile(path_manager.join('data', 'Model', owner, modelName, 'allInputData.json')):
		return jsonify(savemessage='Error saving communications network'), 404
	try:
		geoDict = request.get_json()
		if not isinstance(geoDict, dict) or not isinstance(geoDict.get('features'), list):
			return jsonify(savemessage='Invalid communications network'), 400
		model_dir = path_manager.join('data', 'Model', owner, modelName)
		comms.saveOmc(geoDict, model_dir, feederName)
		return jsonify(savemessage='Communications network saved')
	except OSError:
		app.logger.exception('Could not save communications network')
		return jsonify(savemessage='Error saving communications network'), 500


###################################################
# OTHER FUNCTIONS
###################################################


_HOME_MODEL_METADATA_RE = re.compile(r'"(runTime|modelType|created)"\s*:\s*"([^"]*)"')

def _fast_input_scan(file_path):
	'''Quickly read only the home-page metadata from allInputData.json.'''
	keys = {'runTime':'', 'modelType':'', 'created':''}
	with open(file_path, 'r') as file_data:
		pending = set(keys)
		tail = ''
		while pending:
			chunk = file_data.read(8192)
			if not chunk:
				break
			text = tail + chunk
			for key, val in _HOME_MODEL_METADATA_RE.findall(text):
				if key in pending:
					keys[key] = val
					pending.remove(key)
			tail = text[-100:]
	return keys

def _model_status_from_filenames(file_names, model_dir):
	'''Return the same status used by the default model getStatus without an extra listdir.'''
	file_names = set(file_names)
	if any(name in file_names and _marker_active(os.path.join(model_dir, name)) for name in ('PPID.txt', 'PID.txt')):
		return 'running'
	elif "allOutputData.json" in file_names:
		return 'finished'
	else:
		return 'stopped'

def _admin_model_dirs():
	'''Yield all user-owned model directories with their already-listed files.'''
	model_root = path_manager.join('data', 'Model')
	try:
		owner_entries = os.scandir(model_root)
	except OSError:
		return
	with owner_entries:
		for owner_entry in owner_entries:
			if owner_entry.name.startswith('.') or not owner_entry.is_dir():
				continue
			try:
				model_entries = os.scandir(owner_entry.path)
			except OSError:
				continue
			with model_entries:
				for model_entry in model_entries:
					if model_entry.name.startswith('.') or not model_entry.is_dir():
						continue
					try:
						file_entries = os.scandir(model_entry.path)
					except OSError:
						continue
					with file_entries:
						file_names = [entry.name for entry in file_entries]
					yield {
						'owner': owner_entry.name,
						'name': model_entry.name,
						'path': model_entry.path,
						'file_names': file_names
					}


@app.route("/")
@login_required
def root():
	''' Render the home screen of the OMF. '''
	# Gather object names.
	publicModels = [{"owner":"public","name":x} for x in _safe_list_dir(path_manager.join('data', 'Model', 'public'))]
	userModels = [{"owner":User.cu(), "name":x} for x in _safe_list_dir(path_manager.join('data', 'Model', User.cu()))]
	allModels = publicModels + userModels
	# Get models that have been shared with this user
	filepath = path_manager.join("data", "User",User.cu() + ".json")
	with locked_open(filepath) as f:
		user_metadata = json.load(f)
	sharing_users = user_metadata.get("readonly_models")
	if sharing_users is not None:
		shared_models = []
		for email, model_list in sharing_users.items():
			shared_models.extend([{"owner": email, "name": model_name} for model_name in model_list])
		allModels.extend(shared_models)
	# Allow admin to see all model instances.
	isAdmin = User.cu() == "admin"
	# Grab metadata for model instances.
	safe_models = []
	if isAdmin:
		for mod_info in _admin_model_dirs():
			if 'allInputData.json' not in mod_info['file_names']:
				continue
			mod = {'owner': mod_info['owner'], 'name': mod_info['name']}
			key_vals = _fast_input_scan(os.path.join(mod_info['path'], 'allInputData.json'))
			mod["runTime"] = key_vals.get("runTime","")
			mod["modelType"] = key_vals.get("modelType","")
			creation = key_vals.get("created","")
			mod["created"] = creation.split('.', 1)[0]
			mod["status"] = _model_status_from_filenames(mod_info['file_names'], mod_info['path'])
			safe_models.append(mod)
	else:
		for mod in allModels:
			try:
				# In the event of a poisoned .json file, skip the poisoned model.
				modPath = path_manager.join('data', 'Model', mod['owner'], mod['name'])
			except PathManager.PathTraversalError:
				continue
			metadata_path = os.path.join(modPath, 'allInputData.json')
			if not os.path.isfile(metadata_path):
				continue
			safe_models.append(mod)
			key_vals = _fast_input_scan(metadata_path)
			mod["runTime"] = key_vals.get("runTime","")
			mod["modelType"] = key_vals.get("modelType","")
			creation = key_vals.get("created","")
			try:
				mod["status"] = models.get_model(mod["modelType"]).getStatus(modPath)
				mod["created"] = creation.split('.', 1)[0]
				# mod["editDate"] = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(os.stat(modPath).st_ctime))
			except (AttributeError, OSError, ValueError):  # Unknown or unreadable study.
				mod["created"] = creation
				mod["status"] = "stopped"
				mod["editDate"] = "N/A"
	safe_models.sort(key=lambda x:x.get('created',''), reverse=True)
	allModels = safe_models
	# Saved model types resolve to their hosts but do not add menu entries.
	modelNames = sorted(name for name, model in models.MODELS.items() if not getattr(model, 'hidden', False))
	modelTips = {name: getattr(models.MODELS[name], 'tooltip', '') for name in modelNames}
	for name, replacement in models.DEPRECATED.items():
		modelTips[name] = f'Use {replacement} for new studies. {modelTips[name]}'
	return render_template("home.html", models=allModels, current_user=User.cu(), is_admin=isAdmin,
		modelNames=modelNames, modelTips=modelTips, deprecated=models.DEPRECATED, releaseLabel=_release_label())


@app.route("/delete/<objectType>/<owner>/<objectName>", methods=["POST"])
@login_required
@write_permission_function
def delete(objectType, objectName, owner):
	''' Delete models or feeders. '''
	if objectType == "Feeder":
		feeder_filepath = path_manager.join('data', 'Model', owner, objectName, 'feeder.omd')
		if os.path.isfile(feeder_filepath):
			os.remove(feeder_filepath)
		return redirect("/#feeders")
	elif objectType == "Model":
		model_dir = path_manager.join("data", "Model", owner, objectName)
		filepath = os.path.join(model_dir, "allInputData.json")
		if os.path.isfile(filepath):
			with _inputs_lock(model_dir) as busy:
				if busy:
					return 'Cancel the run before deleting this model', 409
				if not _cancel_pid_processes(model_dir):
					note = _unchecked_note(model_dir, _CONVERSION_MARKERS)
					return 'Wait for the input conversion to finish before deleting this model.' + note, 423
				model_metadata = _get_model_metadata(owner, objectName)
				old_viewers = model_metadata.get("viewers")
				if old_viewers is not None:
					for v in old_viewers:
						_revoke_viewership(owner, objectName, v)
				shutil.rmtree(model_dir)
	return redirect("/")


@app.route("/downloadModelData/<owner>/<modelName>/<path:fullPath>")
@login_required
@read_permission_function
def downloadModelData(owner, modelName, fullPath):
	"""
	Perform download model data processing for OMF helper-library workflows.
	"""
	pathPieces = fullPath.split('/')
	fullValidatedPath = path_manager.join("data", "Model", owner, modelName, *pathPieces)
	# The model directory itself can be symlinked, but files below it must stay inside it.
	model_root = Path(path_manager.join("data", "Model", owner, modelName)).resolve()
	if not Path(fullValidatedPath).resolve().is_relative_to(model_root):
		abort(404)
	dirPath = os.path.dirname(fullValidatedPath)
	fileName = os.path.basename(fullValidatedPath)
	if os.path.isdir(fullValidatedPath):
		# Keep the archive private to this response. A sibling .zip may be user data.
		import tempfile
		import zipfile
		from flask import send_file

		archive = tempfile.TemporaryFile()
		try:
			with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as output:
				for root, dirs, files in os.walk(fullValidatedPath):
					for name in dirs + files:
						path = os.path.join(root, name)
						if not os.path.islink(path):
							output.write(path, os.path.relpath(path, fullValidatedPath))
			size = archive.tell()
			archive.seek(0)
			# The WSGI file wrapper closes the handle when the response finishes.
			response = send_file(archive, mimetype='application/zip', as_attachment=True, download_name=fileName + '.zip')
			response.content_length = size
			return response
		except BaseException:
			archive.close()
			raise
	return send_from_directory(dirPath, fileName, as_attachment=True)


@app.route("/uniqObjName/<objtype>/<owner>/<modelName>")
@app.route("/uniqObjName/<objtype>/<owner>/<modelName>/<name>")
@login_required
def uniqObjName(objtype, owner, modelName=None, name=None):
	"""Checks if a given object type/owner/name is unique. More like checks if a file exists on the server"""
	print("Entered uniqobjname", owner, modelName, name)
	# Inline authorization (replaces @read_permission_function).
	# Model checks only need ownership — the model may not exist yet.
	# Feeder/Network/circuitFile checks need the parent model to exist
	# and the user to have read access.
	if objtype == 'Model':
		if owner != User.cu() and User.cu() != 'admin':
			return redirect('/')
	else:
		if owner == 'public':
			pass  # Any authenticated user can check public resources
		else:
			model_metadata_path = path_manager.join('data', 'Model', owner, modelName, 'allInputData.json')
			if not os.path.isfile(model_metadata_path):
				return redirect('/')
			if owner != User.cu() and not _is_authorized_model_viewer(owner, modelName) and User.cu() != 'admin':
				return redirect('/')
	# For Model type, the 3-segment route puts the name-to-check in modelName.
	if objtype == 'Model':
		name = modelName
	original_name = name
	# Sanitize the name the same way creation routes do so the uniqueness
	# check matches the actual filename that would be written to disk.
	FALLBACKS = {'Model': 'model', 'Feeder': 'feeder', 'circuitFile': 'feeder', 'Network': 'network'}
	name = secure_filename(name) or FALLBACKS.get(objtype, 'file')
	# If the name collapsed to its reserved fallback, it always "exists" (reserved).
	if name == FALLBACKS.get(objtype):
		return jsonify(exists=True)
	def _build_path(n):
		if objtype == 'Model':
			return path_manager.join('data', 'Model', owner, n)
		if objtype == 'Feeder':
			if owner == 'public':
				return path_manager.join('static', 'publicFeeders', n + '.omd')
			return path_manager.join('data', 'Model', owner, modelName, n + '.omd')
		if objtype == 'Network':
			return path_manager.join('data', 'Model', owner, modelName, n + '.omt')
		if objtype == 'circuitFile':
			if owner == 'public':
				return path_manager.join('solvers', 'opendss', n)
			return path_manager.join('data', 'Model', owner, modelName, n)
	# Check sanitized path first, then fall back to original name for legacy files.
	exists = os.path.exists(_build_path(name))
	if not exists and original_name != name:
		try:
			exists = os.path.exists(_build_path(original_name))
		except path_manager.PathTraversalError:
			# - There shouldn't be any legacy filenames with malicious characters, but if there are, they're orphaned
			pass
	return jsonify(exists=exists)


if __name__ == "__main__":
	if platform.system() == "Darwin":  # MacOS
		os.environ['no_proxy'] = '*' # Workaround for macOS fork behavior with multiprocessing and urllib.
		os.environ['NO_PROXY'] = '*' # Workaround for above in python3.
		import multiprocessing
		multiprocessing.set_start_method('forkserver') # Workaround for new Catalina exec/fork behavior
	template_files = ["templates/"+ x  for x in _safe_list_dir("templates")]
	model_files = ["models/" + x for x in _safe_list_dir("models")]
	print('App starting with gunicorn. Errors are going to omf.error.log.')
	appProc = Popen(['gunicorn', '-w', '5', '-b', '0.0.0.0:5001', '--preload', 'web:app','--worker-class=sync', '--access-logfile', 'omf.access.log', '--error-logfile', 'omf.error.log', '--capture-output','--timeout=100'])
	appProc.wait()
	# app.run(debug=True, host="0.0.0.0", port=5001, extra_files=template_files + model_files)
