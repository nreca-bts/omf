"""Production command line controls for the OMF."""

import argparse, os, re, subprocess, sys, pathlib, shutil, tempfile, time
from http.client import HTTPConnection, HTTPException

THIS_FILES_PATH = pathlib.Path(__file__).parent.absolute()
PROD_ROOT = pathlib.Path('/omf')
CERT_NAME = 'omf.coop'
CERT_DOMAINS = ['-d', CERT_NAME, '-d', 'www.omf.coop']
CERT_ROOT = pathlib.Path('/etc/letsencrypt')
CERT_RELOAD = 'systemctl restart omf.service'

def _is_root():
	""" Check if the current user is root. """
	if hasattr(os, 'geteuid') and os.geteuid() == 0:
		return True
	print('This command must be run as root', file=sys.stderr)
	return False

def _cert_access():
	"""Let the unprivileged Gunicorn service read the certificate, not other private keys."""
	subprocess.run(['chmod', '0755', CERT_ROOT / 'live', CERT_ROOT / 'archive'], check=True)
	key = CERT_ROOT / 'live' / CERT_NAME / 'privkey.pem'
	subprocess.run(['chgrp', 'omf', key], check=True)
	subprocess.run(['chmod', '0640', key], check=True)

def _cert_webroot():
	return ['--webroot', '-w', str(PROD_ROOT / 'omf')]

def _configure_cert_renewal():
	"""Persist webroot validation and reload Gunicorn after successful renewals."""
	subprocess.run(['certbot', 'reconfigure', '--cert-name', CERT_NAME,
		*_cert_webroot(), '--deploy-hook', CERT_RELOAD, '--non-interactive'], check=True)

def _wait_for_acme_http():
	"""Wait for the new HTTP redirector to serve ACME challenges before reconfiguring."""
	challenge_dir = PROD_ROOT / 'omf' / '.well-known' / 'acme-challenge'
	with tempfile.NamedTemporaryFile(dir=challenge_dir, prefix='omf-ready-') as probe:
		probe.write(b'omf-ready')
		probe.flush()
		os.chmod(probe.name, 0o644)
		path = '/.well-known/acme-challenge/' + pathlib.Path(probe.name).name
		deadline = time.monotonic() + 60
		while time.monotonic() < deadline:
			connection = HTTPConnection('127.0.0.1', 80, timeout=2)
			try:
				connection.request('GET', path, headers={'Host': CERT_NAME})
				response = connection.getresponse()
				if response.status == 200 and response.read() == b'omf-ready':
					return
			except (OSError, HTTPException):
				pass
			finally:
				connection.close()
			time.sleep(1)
	raise RuntimeError('OMF HTTP server did not become ready for ACME challenges.')

def prod_certs():
	"""Expand the live certificate and configure automatic renewal."""
	if not _is_root(): return 1
	subprocess.run(['certbot', 'certonly', *_cert_webroot(), '--cert-name', CERT_NAME,
		*CERT_DOMAINS, '--expand', '--keep-until-expiring', '--non-interactive'], check=True)
	_cert_access()
	_configure_cert_renewal()
	subprocess.run(['systemctl', 'restart', 'omf'], check=True)
	return 0

def prod_install():
	""" Install OMF for production use. WARNING: NOT TESTED. """
	if not _is_root(): return 1
	print('** Creating the omf user and group.')
	subprocess.run(['useradd', '-r', '-s', '/bin/false', 'omf'])
	subprocess.run(['groupadd', '-r', 'omf'])
	print('** Installing the source tree.')
	subprocess.run(['git', 'clone', 'https://github.com/nreca-bts/omf', '/omf'])
	subprocess.run(['python3', '-m', 'pip', 'install', '/omf/'])
	subprocess.run(['chown', '-R', 'omf:omf', '/omf'])
	print('** Setting up the systemd service.')
	service_content = pathlib.Path(f'{THIS_FILES_PATH}/deployment/omf.service').read_text()
	pathlib.Path('/etc/systemd/system/omf.service').write_text(service_content)
	subprocess.run(['systemctl', 'daemon-reload'])
	subprocess.run(['systemctl', 'enable', 'omf.service'])
	print('** Setting up certs.')
	subprocess.run(['mkdir', '-p', '/omf/omf/.well-known/acme-challenge'])
	subprocess.run(['snap', 'install', 'certbot', '--classic'], check=True)
	# No HTTP service is listening yet; bootstrap the certificate on port 80.
	subprocess.run(['certbot', 'certonly', '--standalone', '--cert-name', CERT_NAME,
		*CERT_DOMAINS, '--keep-until-expiring'], check=True)
	_cert_access()
	print('** Starting the service.')
	subprocess.run(['systemctl', 'start', 'omf'], check=True)
	_wait_for_acme_http()
	_configure_cert_renewal()
	return 0

def _validate_deployment(repository, revision):
	"""Pin a manual deployment to this checkout's tested master before touching live data."""
	if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository or '') or not re.fullmatch(r'[0-9a-f]{40}', revision or ''):
		raise ValueError('Supply a GitHub owner/repository and full revision.')
	git = ['git', '-C', PROD_ROOT]
	def value(*args):
		return subprocess.check_output(git + list(args), text=True).strip()
	origin = value('remote', 'get-url', 'origin').removesuffix('.git')
	if origin not in ('https://github.com/' + repository, 'git@github.com:' + repository):
		raise RuntimeError('Deployment repository does not match the production origin.')
	if value('symbolic-ref', '--short', 'HEAD') != 'master':
		raise RuntimeError('The production checkout is not on master.')
	subprocess.run(git + ['fetch', '--tags', 'origin', 'refs/heads/master'], check=True)
	if value('rev-parse', 'FETCH_HEAD') != revision:
		raise RuntimeError('Master has advanced. Dispatch again from the tested revision.')
	subprocess.run(git + ['merge-base', '--is-ancestor', 'HEAD', revision], check=True)


def prod_update(repository=None, revision=None):
	""" Update production code without replacing deployed user data. """
	if not _is_root(): return 1
	import fcntl
	with (PROD_ROOT / '.git' / 'omf-update.lock').open('a') as update_lock:
		try:
			fcntl.flock(update_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
		except BlockingIOError:
			raise RuntimeError('Another OMF update is already running.') from None
		for pending in (PROD_ROOT / '.git').glob('omf-user-data-*'):
			if pending.is_dir() and any(pending.iterdir()):
				raise RuntimeError(f'Restore user data from {pending} before updating again.')
		if repository is not None or revision is not None:
			_validate_deployment(repository, revision)
		print('** Stopping the service.')
		subprocess.run(['systemctl', 'stop', 'omf'], check=True)
		data_dir = PROD_ROOT / 'omf' / 'data'
		backup_dir = pathlib.Path(tempfile.mkdtemp(prefix='omf-user-data-', dir=PROD_ROOT / '.git'))
		preserved = []
		print(f'** Preserving user data in {backup_dir}.')
		try:
			try:
				# Tracked fixtures must not overwrite live data or package it during reinstall.
				for name in ('User', 'Model', 'Feeder', 'Network'):
					source = data_dir / name
					if source.exists() or source.is_symlink():
						source.rename(backup_dir / name)
					preserved.append(name)
				print('** Pulling the latest source from git.')
				subprocess.run(['git', '-C', PROD_ROOT, 'reset', '--hard'], check=True)
				if revision:
					subprocess.run(['git', '-C', PROD_ROOT, 'merge', '--ff-only', revision], check=True)
				else:
					subprocess.run(['git', '-C', PROD_ROOT, 'pull', '--ff-only'], check=True)
				# Old build output can contain user data from earlier package installs.
				for cache in (PROD_ROOT / 'build', PROD_ROOT / 'omf.egg-info'):
					if cache.exists():
						shutil.rmtree(cache)
				print('** Re-run install to handle any missing requirements.')
				subprocess.run(['python3', '-m', 'pip', 'install', PROD_ROOT], check=True)
			finally:
				print('** Restoring user data.')
				data_dir.mkdir(parents=True, exist_ok=True)
				for name in preserved:
					destination = data_dir / name
					if destination.is_symlink() or destination.is_file():
						destination.unlink()
					elif destination.exists():
						shutil.rmtree(destination)
					saved = backup_dir / name
					if saved.exists() or saved.is_symlink():
						saved.rename(destination)
			print('** Setting permissions.')
			subprocess.run(['chown', '-R', 'omf:omf', PROD_ROOT], check=True)
			print('** Restarting the service.')
			subprocess.run(['systemctl', 'start', 'omf'], check=True)
		except BaseException:
			print(f'** Update failed. Any unrestored user data remains in {backup_dir}.', file=sys.stderr)
			raise
		shutil.rmtree(backup_dir)
		return 0

def restart():
	""" Restart the OMF service. """
	if not _is_root(): return 1
	print('** Restarting the service.')
	return subprocess.run(['systemctl', 'restart', 'omf']).returncode

def logs():
	""" Tail the OMF logs. """
	if not _is_root(): return 1
	return subprocess.run(['journalctl', '-u', 'omf', '-f']).returncode

def check_geoip(path):
	"""Validate the selected City file without processing any visitor addresses."""
	from datetime import datetime, timezone
	if not path:
		raise ValueError('Set OMF_GEOIP_DATABASE or supply the City file path.')
	import maxminddb
	with maxminddb.open_database(path) as reader:
		info = reader.metadata()
		if info.database_type not in ('GeoLite2-City', 'GeoIP2-City'):
			raise ValueError('A GeoLite2 or GeoIP2 City database is required.')
		built = datetime.fromtimestamp(info.build_epoch, timezone.utc).date()
		age = (datetime.now(timezone.utc).date() - built).days
		if not 0 <= age <= 45:
			raise ValueError(f'Check the system clock and refresh the City database built {built}.')
		print(f'{info.database_type} built {built} ({age} days old)')
	return 0


def main(argv=None):
	parser = argparse.ArgumentParser(prog='python3 -m omf')
	subparsers = parser.add_subparsers(dest='command')
	city = subparsers.add_parser('check_geoip', help='Check a current City database before using it.')
	city.add_argument('path', nargs='?', default=os.getenv('OMF_GEOIP_DATABASE'))
	subparsers.add_parser('prod_install', help='Install OMF for production use.')
	subparsers.add_parser('prod_certs', help='Expand and configure production TLS certificates.')
	update = subparsers.add_parser('prod_update', help='Update a cloud OMF deployment.')
	update.add_argument('--repository')
	update.add_argument('--revision')
	subparsers.add_parser('restart', help='Restart the OMF service.')
	subparsers.add_parser('logs', help='Tail the OMF logs.')
	args = parser.parse_args(argv)
	if args.command == 'check_geoip':
		return check_geoip(args.path)
	if args.command == 'prod_install':
		return prod_install()
	if args.command == 'prod_certs':
		return prod_certs()
	if args.command == 'prod_update':
		return prod_update(args.repository, args.revision)
	if args.command == 'restart':
		return restart()
	if args.command == 'logs':
		return logs()
	parser.print_help()
	return 1

if __name__ == '__main__':
	sys.exit(main())
