"""Run the GridLAB-D file wrapper in isolated model folders."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from omf.solvers import gridlabd
from omf.solvers.gridlabd import feeder


class GridlabRunnerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.run_dir = self.root / "study"
        self.run_dir.mkdir()

    def test_attachment_writes_stay_in_output_folder(self):
        outside = self.root / 'original.txt'
        outside.write_text('original')
        omd = self.root / 'source.omd'
        for path in ('../original.txt', str(outside)):
            attachments = {'ok.txt': 'data', path: 'replacement'}
            omd.write_text(json.dumps({'tree': {}, 'attachments': attachments}))
            with self.assertRaisesRegex(ValueError, 'attachment path'):
                feeder.omdToGlm(omd, self.run_dir)
            with patch.object(gridlabd.subprocess, 'Popen') as launch:
                result = gridlabd.runInFilesystem({}, attachments, workDir=self.run_dir)
                launch.assert_not_called()
            self.assertIn('attachment path', result['stderr'])
            self.assertFalse((self.run_dir / 'ok.txt').exists())
            self.assertEqual(outside.read_text(), 'original')
        omd.write_text(json.dumps({'tree': {}, 'attachments': {'ok.txt': 'data'}}))
        feeder.omdToGlm(omd, self.run_dir)
        self.assertEqual((self.run_dir / 'ok.txt').read_text(), 'data')
