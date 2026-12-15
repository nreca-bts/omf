"""runDssCommand uses OpenDSSDirect's Text.Command and reports errors as the deprecated run_command() path did."""
import contextlib
import io
import os
import unittest
import warnings
from pathlib import Path
from tempfile import TemporaryDirectory

import opendssdirect

from omf.solvers import opendss

CIRCUIT = 'new circuit.probe basekv=12.47 bus1=source'


def reset():
    '''Start each case from an empty circuit, with no error left from the previous case.'''
    opendss.dss.Error.Description()
    opendss.dss.Error.Number()
    opendss.runDssCommand('clear', strict=True)


def outcome(run, command, **options):
    '''Return what a caller sees: the raised exception's arguments or None, the printed text, the loads built and the error log.'''
    reset()
    log = Path(options.get('logFilePath') or os.devnull)
    if log.is_file():
        log.unlink()
    printed = io.StringIO()
    raised = None
    with contextlib.redirect_stdout(printed):
        try:
            run(command, **options)
        except Exception as exc:
            raised = exc.args
    # run_command() left the error number set, which makes the next checked API call raise. Clear it to compare.
    opendss.dss.Error.Number()
    return raised, printed.getvalue(), opendss.dss.Loads.AllNames(), log.read_text() if log.is_file() else None


def deprecated_run(dsscmd, strict=False, logToFile=False, logFilePath=None):
    '''runDssCommand as it was with run_command(), the reference for identical behaviour.'''
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', DeprecationWarning)
        opendssdirect.run_command(dsscmd)
        if not logToFile or strict:
            latest_error = opendssdirect.Error.Description()
            if latest_error != '':
                if strict:
                    raise Exception('OpenDSS Error:', latest_error)
                else:
                    print('WARNING: OpenDSS Error:', latest_error)
        if logToFile:
            if logFilePath != None:
                opendssdirect.run_command(f'export errorlog "{logFilePath}"')
            else:
                opendssdirect.run_command(f'export errorlog')


class RunDssCommandTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        self.folder = Path(folder.name)
        self.addCleanup(reset)

    def test_commands_do_not_use_the_deprecated_api(self):
        with warnings.catch_warnings():
            warnings.simplefilter('error', DeprecationWarning)
            reset()
            for command in (CIRCUIT, 'new load.a bus1=source kv=12.47 kw=10', 'solve'):
                opendss.runDssCommand(command, strict=True)
            opendss.runDssCommand('bogus', logToFile=True, logFilePath=str(self.folder / 'errors.txt'))
        self.assertTrue(opendss.dss.Solution.Converged())

    @unittest.skipUnless(hasattr(opendssdirect, 'run_command'), 'OpenDSSDirect no longer has run_command() to compare with.')
    def test_results_and_errors_match_run_command(self):
        bad_script = self.folder / 'bad.dss'
        bad_script.write_text(f'clear\n{CIRCUIT}\nbogus line\nnew load.late bus1=source kv=12.47 kw=10\n')
        commands = [CIRCUIT, f'{CIRCUIT}\nnew load.a bus1=source kv=12.47 kw=10', 'bogus command',
                    f'{CIRCUIT}\nbogus one\nnew load.after bus1=source kv=12.47 kw=10', 'bogus one\nbogus two',
                    f'redirect "{bad_script}"', '']
        for command in commands:
            for options in ({}, {'strict': True}, {'logToFile': True}):
                with self.subTest(command=command, **options):
                    if options.get('logToFile'):
                        options['logFilePath'] = str(self.folder / 'errors.txt')
                    expected = outcome(deprecated_run, command, **options)
                    self.assertEqual(outcome(opendss.runDssCommand, command, **options), expected)
        # Spot-check the reference itself: an unknown command raises its engine message in strict mode.
        raised = outcome(deprecated_run, f'{CIRCUIT}\nbogus command', strict=True)[0]
        self.assertEqual(raised[0], 'OpenDSS Error:')
        self.assertIn('Unknown Command', raised[1])

    def test_logged_errors_are_written_but_not_raised(self):
        log = self.folder / 'errors.txt'
        raised, printed, _, logged = outcome(opendss.runDssCommand, f'{CIRCUIT}\nbogus', logToFile=True, logFilePath=str(log))
        self.assertEqual((raised, printed), (None, ''))
        self.assertIn('Unknown Command', logged)

    def test_a_failed_command_does_not_break_the_next_api_call(self):
        reset()
        opendss.runDssCommand(CIRCUIT, strict=True)
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            opendss.runDssCommand('bogus')
        self.assertIn('WARNING: OpenDSS Error:', printed.getvalue())
        # run_command() left the engine's error number set, so this call raised DSSException(302, '').
        self.assertEqual(opendss.dss.Circuit.Name(), 'probe')


if __name__ == '__main__':
    unittest.main()
