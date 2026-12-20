"""Exercise the REopt installer without needing a Julia runtime or network."""
import os
import re
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from omf.solvers import reopt_jl


class REoptInstallTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='reopt build ')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.image = self.root / 'reopt_jl.so'
        self.marker = self.root / 'instantiated.txt'
        location = patch.object(reopt_jl, 'thisDir', temporary.name)
        location.start()
        self.addCleanup(location.stop)

    def build(self, args, *, check):
        self.assertTrue(check)
        self.assertIn('--pkgimages=no', args)
        script = args[args.index('-e') + 1]
        self.assertIn('allow_autoprecomp=false', script)
        self.assertNotIn('import REoptSolver', script)
        self.assertIn('cpu_target="generic"', script)
        self.assertEqual(args[-2:], [str(self.image), str(self.root / 'precompile_reopt.jl')])
        self.image.write_bytes(b'new image')

    @patch.object(reopt_jl, '_ensure_julia_on_path', return_value=True)
    def test_replaces_old_image_once_and_restores_only_with_matching_runtime(self, _):
        self.image.write_bytes(b'old image')
        self.marker.touch()  # Julia 1.9.4 left an empty marker.
        with patch.object(subprocess, 'run', side_effect=self.build) as run:
            self.assertIs(reopt_jl.install_reopt_jl(), True)
            self.assertEqual(self.image.read_bytes(), b'new image')
            self.assertIs(reopt_jl.install_reopt_jl(), True)
            self.assertIs(reopt_jl.install_reopt_jl(build_sysimage=False), False)
            run.assert_called_once()
            self.marker.write_text('1.9.4 sysimage')
            self.assertIs(reopt_jl.install_reopt_jl(), True)
            self.assertEqual(run.call_count, 2)

    @patch.object(reopt_jl, '_ensure_julia_on_path', return_value=True)
    def test_package_only_install_does_not_skip_future_image_build(self, _):
        self.image.write_bytes(b'unrelated image')
        with patch.object(subprocess, 'run') as run:
            self.assertIs(reopt_jl.install_reopt_jl(build_sysimage=False), False)
            self.assertNotIn('--pkgimages=no', run.call_args.args[0])
            run.side_effect = self.build
            self.assertIs(reopt_jl.install_reopt_jl(), True)
            self.assertEqual(self.image.read_bytes(), b'new image')

    @patch.object(reopt_jl, '_ensure_julia_on_path', return_value=True)
    def test_failed_build_does_not_mark_image_installed(self, _):
        with patch.object(subprocess, 'run', side_effect=subprocess.CalledProcessError(1, 'julia')):
            self.assertIsNone(reopt_jl.install_reopt_jl())
        # The marker records the failure and never names an installed image.
        self.assertEqual(self.marker.read_text().splitlines()[0], f'{reopt_jl.JULIA_VERSION} sysimage failed')

    @patch.object(reopt_jl, '_ensure_julia_on_path', return_value=True)
    def test_failed_build_is_not_repeated_until_the_marker_is_deleted(self, _):
        with patch.object(subprocess, 'run', side_effect=subprocess.CalledProcessError(1, 'julia')) as run:
            self.assertIsNone(reopt_jl.install_reopt_jl())
            self.assertIsNone(reopt_jl.install_reopt_jl())
            run.assert_called_once()
            # Deleting the marker tries the build again.
            self.marker.unlink()
            run.side_effect = self.build
            self.assertIs(reopt_jl.install_reopt_jl(), True)
            self.assertEqual(run.call_count, 2)

    @patch.object(reopt_jl, '_ensure_julia_on_path', return_value=True)
    def test_image_is_built_again_when_its_sources_change(self, _):
        source = self.root / 'REoptSolver' / 'src' / 'REoptSolver.jl'
        source.parent.mkdir(parents=True)
        source.write_text('module REoptSolver end')
        self.image.write_bytes(b'old image')
        # Older releases wrote a marker without the sources of its image.
        self.marker.write_text(f'{reopt_jl.JULIA_VERSION} sysimage')
        with patch.object(subprocess, 'run', side_effect=self.build) as run:
            self.assertIs(reopt_jl.install_reopt_jl(), True)
            self.assertIs(reopt_jl.install_reopt_jl(), True)
            run.assert_called_once()
            source.write_text('module REoptSolver run() = nothing end')
            self.assertIs(reopt_jl.install_reopt_jl(), True)
            self.assertEqual(run.call_count, 2)
        # CI looks for this exact line in the marker of a complete image.
        self.assertEqual(self.marker.read_text().splitlines()[0], f'{reopt_jl.JULIA_VERSION} sysimage')

    @patch.object(reopt_jl, '_ensure_julia_on_path', return_value=True)
    def test_installs_that_start_together_build_the_image_once(self, _):
        # MicrogridUP starts one REopt process for each microgrid. The others wait for the first build and then use its image.
        def slow_build(args, *, check):
            time.sleep(0.5)
            self.build(args, check=check)
        with patch.object(subprocess, 'run', side_effect=slow_build) as run:
            with ThreadPoolExecutor(3) as pool:
                installed = list(pool.map(lambda _: reopt_jl.install_reopt_jl(), range(3)))
        self.assertEqual(installed, [True, True, True])
        run.assert_called_once()

    @unittest.skipIf(os.name == 'nt', 'The stand-in Julia is a shell script.')
    @patch.object(reopt_jl, '_ensure_julia_on_path', return_value=False)
    @patch.object(reopt_jl, '_prepend_to_path')
    def test_never_unpacks_over_another_julia(self, *_):
        julia = self.root / 'bin' / 'julia'
        julia.parent.mkdir()
        julia.write_text('#!/bin/sh\necho "julia version 1.9.4"\n')
        julia.chmod(0o755)
        version = subprocess.run
        def no_download(args, **kwargs):
            # Only the version check of the Julia already in the folder may run.
            self.assertEqual(args, [str(julia), '--version'])
            return version(args, **kwargs)
        for system in ('Linux', 'Darwin'):
            with self.subTest(system=system), patch.object(reopt_jl, 'JULIA_CACHE_HOME', str(self.root)), \
                    patch.object(reopt_jl, '_run_install_commands') as commands, \
                    patch.object(subprocess, 'run', side_effect=no_download):
                with self.assertRaisesRegex(RuntimeError, re.escape(f'{self.root} because that folder holds julia version 1.9.4')):
                    reopt_jl._prepare_julia(system)
                commands.assert_not_called()

    def test_install_lock_lets_a_folder_that_cannot_be_written_go_on(self):
        import errno
        # A read-only file system refuses to create the lock file, and no lock file is there to open
        for error in (OSError(errno.EROFS, 'Read-only file system'), PermissionError(errno.EACCES, 'Permission denied')):
            with self.subTest(error=error), patch.object(reopt_jl.os, 'open', side_effect=error):
                with reopt_jl._install_lock(self.root):
                    entered = True
                self.assertTrue(entered)
        # A lock file that the installing user left is locked read only
        (self.root / 'install.lock').touch()
        real_open = os.open
        def read_only(path, flags, *args):
            if flags & os.O_CREAT:
                raise OSError(errno.EROFS, 'Read-only file system')
            return real_open(path, flags, *args)
        with patch.object(reopt_jl.os, 'open', side_effect=read_only) as opened:
            with reopt_jl._install_lock(self.root):
                pass
        self.assertEqual([call.args[1] for call in opened.call_args_list], [os.O_RDWR | os.O_CREAT, os.O_RDONLY])

    def test_downloads_match_pinned_runtime(self):
        for system, path, suffix in [('Linux', 'linux', 'linux-x86_64.tar.gz'),
                                     ('Windows', 'winnt', 'win64.zip')]:
            with self.subTest(system=system), \
                    patch.object(reopt_jl, '_ensure_julia_on_path', return_value=False), \
                    patch.object(reopt_jl, '_julia_on_path', return_value=True), \
                    patch.object(reopt_jl, '_prepend_to_path'), \
                    patch.object(reopt_jl, '_run_install_commands') as commands:
                version = reopt_jl._prepare_julia(system)
                series = version.rsplit('.', 1)[0]
                self.assertIn(f'/{path}/x64/{series}/julia-{version}-{suffix}',
                              ' '.join(commands.call_args.args[0]))

    @patch.object(reopt_jl, '_ensure_julia_on_path', return_value=False)
    @patch.object(reopt_jl, '_julia_on_path', return_value=True)
    @patch.object(reopt_jl, '_prepend_to_path')
    def test_macos_install_matches_runtime_and_architecture(self, prepend, *_):
        for machine, arch, suffix in [('arm64', 'aarch64', 'macaarch64'), ('x86_64', 'x64', 'mac64')]:
            with self.subTest(machine=machine), patch.object(reopt_jl.platform, 'machine', return_value=machine), \
                    patch.object(reopt_jl, 'JULIA_CACHE_HOME', str(self.root)), patch.object(subprocess, 'run') as run:
                version = reopt_jl._prepare_julia('Darwin')
                series = version.rsplit('.', 1)[0]
                download, unpack = run.call_args_list
                self.assertTrue(download.args[0][-1].endswith(f'/mac/{arch}/{series}/julia-{version}-{suffix}.tar.gz'))
                self.assertIn(str(self.root), unpack.args[0])
                prepend.assert_called_with(str(self.root / 'bin'))
