"""Regression tests for OMF's production certificate lifecycle."""
import importlib.util
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    'omf_prod_cli', Path(__file__).resolve().parents[1] / 'omf' / '__main__.py')
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)


class ProductionCertificateTests(unittest.TestCase):
    def setUp(self):
        root = patch.object(cli, '_is_root', return_value=True)
        self.addCleanup(root.stop)
        root.start()
        run = patch.object(cli.subprocess, 'run')
        self.run = run.start()
        self.addCleanup(run.stop)

    def commands(self):
        return [call.args[0] for call in self.run.call_args_list]

    def test_live_migration_uses_existing_lineage_and_both_domains(self):
        self.assertEqual(cli.main(['prod_certs']), 0)
        commands = self.commands()
        self.assertEqual(commands[0], [
            'certbot', 'certonly', '--webroot', '-w', '/omf/omf',
            '--cert-name', 'omf.coop', '-d', 'omf.coop', '-d', 'www.omf.coop',
            '--expand', '--keep-until-expiring', '--non-interactive'])
        self.assertIn(['chgrp', 'omf', cli.CERT_ROOT / 'live/omf.coop/privkey.pem'], commands)
        self.assertIn(['chmod', '0640', cli.CERT_ROOT / 'live/omf.coop/privkey.pem'], commands)
        self.assertEqual(commands[-2], [
            'certbot', 'reconfigure', '--cert-name', 'omf.coop',
            '--webroot', '-w', '/omf/omf', '--deploy-hook',
            'systemctl restart omf.service', '--non-interactive'])
        self.assertEqual(commands[-1], ['systemctl', 'restart', 'omf'])
        self.assertTrue(all(call.kwargs.get('check') for call in self.run.call_args_list))

    def test_failed_issuance_does_not_restart_service(self):
        self.run.side_effect = subprocess.CalledProcessError(1, 'certbot')
        with self.assertRaises(subprocess.CalledProcessError):
            cli.prod_certs()
        self.assertEqual(len(self.commands()), 1)

    def test_fresh_install_bootstraps_before_start_and_reconfigures_after(self):
        with patch.object(Path, 'read_text', return_value='service'), \
                patch.object(Path, 'write_text'), \
                patch.object(cli, '_wait_for_acme_http') as wait:
            wait.side_effect = lambda: self.assertEqual(
                self.commands()[-1], ['systemctl', 'start', 'omf'])
            self.assertEqual(cli.prod_install(), 0)
            wait.assert_called_once_with()
        commands = self.commands()
        issue = ['certbot', 'certonly', '--standalone', '--cert-name', 'omf.coop',
                 '-d', 'omf.coop', '-d', 'www.omf.coop', '--keep-until-expiring']
        self.assertLess(commands.index(issue), commands.index(['systemctl', 'start', 'omf']))
        self.assertEqual(commands[-1], [
            'certbot', 'reconfigure', '--cert-name', 'omf.coop',
            '--webroot', '-w', '/omf/omf', '--deploy-hook',
            'systemctl restart omf.service', '--non-interactive'])

    def test_requires_root(self):
        with patch.object(cli, '_is_root', return_value=False):
            self.assertEqual(cli.prod_certs(), 1)
        self.run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
