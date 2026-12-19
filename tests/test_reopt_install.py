"""Exercise the REopt installer without needing a Julia runtime or network."""
import subprocess
import tempfile
import unittest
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
        self.assertFalse(self.marker.exists())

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
