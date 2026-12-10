"""Production command line controls for the OMF."""

import argparse, os, subprocess, sys, pathlib, shutil, tempfile

THIS_FILES_PATH = pathlib.Path(__file__).parent.absolute()
PROD_ROOT = pathlib.Path('/omf')

def _is_root():
	""" Check if the current user is root. """
	if hasattr(os, 'geteuid') and os.geteuid() == 0:
		return True
	print('This command must be run as root', file=sys.stderr)
	return False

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
	service_content = pathlib.Path(f'{THIS_FILES_PATH}/static/omf.service').read_text()
	pathlib.Path('/etc/systemd/system/omf.service').write_text(service_content)
	subprocess.run(['systemctl', 'daemon-reload'])
	subprocess.run(['systemctl', 'enable', 'omf.service'])
	print('** Setting up certs.')
	subprocess.run(['mkdir', '-p', '/omf/omf/.well-known/acme-challenge'])
	subprocess.run(['snap', 'install', 'certbot', '--classic'])
	subprocess.run(['certbot', 'certonly', '--webroot', '-w', '/omf/omf', '-d', 'omf.coop', '-v'])
	print('** Starting the service.')
	subprocess.run(['systemctl', 'start', 'omf'])
	return 0

def prod_update():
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
	subprocess.run(['systemctl', 'restart', 'omf'])
	return 0

def logs():
	""" Tail the OMF logs. """
	if not _is_root(): return 1
	return subprocess.run(['journalctl', '-u', 'omf', '-f']).returncode

def main(argv=None):
	parser = argparse.ArgumentParser(prog='python3 -m omf')
	subparsers = parser.add_subparsers(dest='command')
	subparsers.add_parser('prod_install', help='Install OMF for production use.')
	subparsers.add_parser('prod_update', help='Update a cloud OMF deployment.')
	subparsers.add_parser('restart', help='Restart the OMF service.')
	subparsers.add_parser('logs', help='Tail the OMF logs.')
	args = parser.parse_args(argv)
	if args.command == 'prod_install':
		return prod_install()
	if args.command == 'prod_update':
		return prod_update()
	if args.command == 'restart':
		return restart()
	if args.command == 'logs':
		return logs()
	parser.print_help()
	return 1

if __name__ == '__main__':
	sys.exit(main())
