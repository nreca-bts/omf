import contextlib
import errno
import importlib.util
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    'omf_prod_cli', Path(__file__).resolve().parents[1] / 'omf' / '__main__.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)
run_command = subprocess.run
rename_directory = Path.rename


@unittest.skipUnless(os.name == 'posix' and shutil.which('git'),
                     'The production updater requires POSIX and Git.')
class ProductionUpdateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.upstream = self.root / 'upstream'
        self.repo = self.root / 'deployment'
        self.upstream.mkdir()
        self.git(self.upstream, 'init', '-q', '-b', 'master')
        self.git(self.upstream, 'config', 'user.email', 'test@example.invalid')
        self.git(self.upstream, 'config', 'user.name', 'Update regression test')
        for name in ('admin', 'public', 'test'):
            self.write(self.upstream, f'omf/data/User/{name}.json', f'fixture-{name}')
        self.write(self.upstream, 'omf/data/Model/public/demo/input.json', 'fixture-model')
        self.write(self.upstream, 'omf/data/Climate/reference.csv', 'old-reference')
        self.write(self.upstream, 'application.py', 'old-code')
        self.git(self.upstream, 'add', '.')
        self.git(self.upstream, 'commit', '-qm', 'Initial fixtures')
        self.git(self.root, 'clone', '-q', str(self.upstream), str(self.repo))
        self.data = self.repo / 'omf' / 'data'

        self.write(self.data, 'User/admin.json', '{"username":"admin","custom":"keep"}\n')
        self.write(self.data, 'User/alice.json', '{"username":"alice","sharing":["model"]}')
        self.write(self.data, 'User/.metadata', 'hidden account metadata')
        (self.data / 'User' / 'test.json').unlink()
        self.write(self.data, 'Model/public/demo/input.json', 'customized-public-model')
        self.write(self.data, 'Model/alice/my study/.metadata', 'hidden model metadata')
        self.write(self.data, 'Model/alice/my study/results.bin', b'\x00\xff\x01results\r\n')
        self.write(self.data, 'Feeder/alice/legacy.omd', 'legacy feeder')
        self.write(self.data, 'Network/alice/legacy.omt', 'legacy network')
        self.write(self.repo, 'build/lib/omf/data/User/alice.json', 'stale private build data')
        self.write(self.repo, 'omf.egg-info/SOURCES.txt', 'stale manifest')

        (self.upstream / 'omf' / 'data' / 'User' / 'admin.json').unlink()
        self.write(self.upstream, 'omf/data/Model/public/demo/input.json', 'new-fixture-model')
        self.write(self.upstream, 'omf/data/Climate/reference.csv', 'new-reference')
        self.write(self.upstream, 'application.py', 'new-code')
        self.git(self.upstream, 'add', '-A')
        self.git(self.upstream, 'commit', '-qm', 'Update code and remove admin fixture')
        self.commands = []
        self.failure = None

    @staticmethod
    def write(root, relative, contents):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents if isinstance(contents, bytes) else contents.encode())

    @staticmethod
    def git(root, *arguments):
        return run_command(['git', '-C', str(root), *arguments], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    @staticmethod
    def user_data(root):
        result = {}
        for name in ('User', 'Model', 'Feeder', 'Network'):
            directory = root / name
            for path in [directory, *directory.rglob('*')]:
                if path.is_symlink():
                    value = ('link', os.readlink(path))
                elif path.is_file():
                    value = ('file', path.read_bytes())
                elif path.is_dir():
                    value = ('directory',)
                else:
                    continue
                result[str(path.relative_to(root))] = value
        return result

    def command(self, arguments, **kwargs):
        command = [os.fspath(argument) for argument in arguments]
        self.commands.append(command)
        self.assertTrue(kwargs.get('check'), command)
        if command[0] == 'systemctl':
            action = command[1]
        else:
            action = 'chown' if command[0] == 'chown' else command[3]
        if action == self.failure:
            raise subprocess.CalledProcessError(1, command)
        if command[0] == 'git':
            self.assertEqual(command[2], str(self.repo))
            return run_command(command, **kwargs, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if command[:4] == ['python3', '-m', 'pip', 'install']:
            self.assertFalse((self.data / 'User' / 'alice.json').exists())
            self.assertFalse((self.data / 'Model' / 'alice').exists())
            self.assertFalse((self.data / 'Feeder').exists())
            self.assertFalse((self.data / 'Network').exists())
            self.assertFalse((self.repo / 'build').exists())
            self.assertFalse((self.repo / 'omf.egg-info').exists())
        elif command == ['systemctl', 'start', 'omf']:
            self.assertEqual(self.user_data(self.data), self.expected)
        elif command != ['systemctl', 'stop', 'omf'] and command[:3] != ['chown', '-R', 'omf:omf']:
            self.fail(f'Unexpected update command: {command}')
        return subprocess.CompletedProcess(command, 0)

    def update(self, **options):
        self.expected = self.user_data(self.data)
        with patch.object(cli, 'PROD_ROOT', self.repo), \
                patch.object(cli, '_is_root', return_value=True), \
                patch.object(cli.subprocess, 'run', side_effect=self.command), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return cli.prod_update(**options)

    def assert_not_started(self):
        self.assertNotIn(['systemctl', 'start', 'omf'], self.commands)

    def test_manual_deployment_is_pinned_to_the_verified_commit(self):
        sha = self.git(self.upstream, 'rev-parse', 'HEAD').stdout.decode().strip()
        def read_git(args, **kwargs):
            if args[3] == 'remote':
                return 'https://github.com/example/omf.git'
            return self.git(self.repo, *args[3:]).stdout.decode()
        with patch.object(cli.subprocess, 'check_output', side_effect=read_git):
            self.assertEqual(self.update(repository='example/omf', revision=sha), 0)
        self.assertIn(['git', '-C', str(self.repo), 'fetch', '--tags', 'origin', 'refs/heads/master'], self.commands)
        self.assertIn(['git', '-C', str(self.repo), 'merge', '--ff-only', sha], self.commands)
        self.assertEqual(self.user_data(self.data), self.expected)
        self.assertEqual(self.git(self.repo, 'rev-parse', 'HEAD').stdout.decode().strip(), sha)

    def test_manual_deployment_rejects_bad_origin_or_changed_tip_before_stop(self):
        sha = self.git(self.upstream, 'rev-parse', 'HEAD').stdout.decode().strip()
        for repo, revision, values, error in [
            ('example/omf', '-m', [], ValueError),
            ('example/omf', sha, ['https://github.com/wrong/omf'], RuntimeError),
            ('example/omf', sha, ['git@github.com:example/omf.git', 'dev'], RuntimeError),
            ('example/omf', sha, ['https://github.com/example/omf.git', 'master', '1' * 40], RuntimeError),
        ]:
            self.commands.clear()
            with patch.object(cli.subprocess, 'check_output', side_effect=values), self.assertRaises(error):
                self.update(repository=repo, revision=revision)
            self.assertFalse(any(command[0] == 'systemctl' for command in self.commands))
            self.assertEqual(self.user_data(self.data), self.expected)

    def test_preserves_all_user_data_while_updating_code_and_reference_data(self):
        self.assertEqual(self.update(), 0)
        self.assertEqual(self.user_data(self.data), self.expected)
        self.assertFalse((self.data / 'User' / 'test.json').exists())
        self.assertEqual((self.repo / 'application.py').read_text(), 'new-code')
        self.assertEqual((self.data / 'Climate' / 'reference.csv').read_text(), 'new-reference')
        self.assertIn(['git', '-C', str(self.repo), 'pull', '--ff-only'], self.commands)
        self.assertEqual(list((self.repo / '.git').glob('omf-user-data-*')), [])

    def test_preserves_missing_account_directory(self):
        shutil.rmtree(self.data / 'User')
        self.assertEqual(self.update(), 0)
        self.assertFalse((self.data / 'User').exists())

    def test_preserves_symlinked_data(self):
        external = self.root / 'external-network'
        (self.data / 'Network').rename(external)
        try:
            (self.data / 'Network').symlink_to(external, target_is_directory=True)
            (self.data / 'Model' / 'external-network').symlink_to(external, target_is_directory=True)
        except OSError as error:
            self.skipTest(f'Symlinks unavailable: {error}')
        self.assertEqual(self.update(), 0)
        self.assertEqual(os.readlink(self.data / 'Network'), str(external))
        self.assertEqual((external / 'alice' / 'legacy.omt').read_text(), 'legacy network')

    def test_command_failure_restores_data_and_does_not_start(self):
        for action in ('stop', 'reset', 'pull', 'install', 'chown'):
            with self.subTest(action=action):
                self.commands.clear()
                self.failure = action
                with self.assertRaises(subprocess.CalledProcessError):
                    self.update()
                self.assertEqual(self.user_data(self.data), self.expected)
                self.assert_not_started()

    def test_cross_device_staging_failure_preserves_every_directory(self):
        def fail_staging(source, destination):
            if Path(source) == self.data / 'Model':
                raise OSError(errno.EXDEV, 'simulated staging failure')
            return rename_directory(source, destination)

        with patch.object(Path, 'rename', autospec=True, side_effect=fail_staging), \
                self.assertRaisesRegex(OSError, 'staging failure'):
            self.update()
        self.assertEqual(self.user_data(self.data), self.expected)
        self.assertFalse(any(command[0] in ('git', 'python3') for command in self.commands))
        self.assert_not_started()

    def test_failed_restore_retains_original_data_and_blocks_retry(self):
        def fail_restore(source, destination):
            if Path(source).parent.name.startswith('omf-user-data-'):
                raise OSError('simulated restore failure')
            return rename_directory(source, destination)

        with patch.object(Path, 'rename', autospec=True, side_effect=fail_restore), \
                self.assertRaisesRegex(OSError, 'restore failure'):
            self.update()
        backups = list((self.repo / '.git').glob('omf-user-data-*'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(self.user_data(backups[0]), self.expected)
        self.assert_not_started()
        original = self.expected
        self.commands.clear()
        with self.assertRaises(RuntimeError):
            self.update()
        self.assertEqual(self.commands, [])
        self.assertEqual(self.user_data(backups[0]), original)

    def test_concurrent_update_fails_before_any_commands(self):
        import fcntl

        with (self.repo / '.git' / 'omf-update.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(RuntimeError, 'already running'):
                self.update()
        self.assertEqual(self.commands, [])
        self.assertEqual(self.user_data(self.data), self.expected)


if __name__ == '__main__':
    unittest.main()
