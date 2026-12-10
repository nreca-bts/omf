import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from omf.models import rfCoverage


class RFCoverageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.inputs = dict(analysisType='lineOfSight', towerHeight=50, towerLatitude=36.5,
                           towerLongitude=103.5, frequency=900, polarization=0, elevation='seaLevel')

    def test_solver_failure_and_missing_output_cannot_reuse_old_map(self):
        for status in (9, 0):
            with self.subTest(status=status), patch.object(rfCoverage.splat_solver, 'run', return_value=status):
                Image.new('RGB', (1, 1)).save(self.folder / 'coverageMap.ppm')
                with self.assertRaisesRegex(RuntimeError, 'exit code' if status else 'did not produce'):
                    rfCoverage.work(self.folder, self.inputs)

    def test_fresh_bounds_and_only_scaled_modes_return_a_legend(self):
        def solver(args, cwd):
            for file in ['coverageMap.ppm', 'coverageMap-ck.ppm']:
                Image.new('RGB', (1, 1)).save(self.folder / file)
            (self.folder / 'coverageMap.kml').write_text(
                '<kml xmlns="http://www.opengis.net/kml/2.2"><GroundOverlay><LatLonBox>'
                '<north>37</north><south>36</south><east>-103</east><west>-104</west>'
                '</LatLonBox></GroundOverlay><north>99</north></kml>')
            return 0

        with patch.object(rfCoverage.splat_solver, 'run', side_effect=solver) as run:
            power = rfCoverage.work(self.folder, self.inputs | dict(analysisType='recievedPower', erp=30))
            self.assertIn('-dbm', run.call_args.args[0])
            self.assertIn('rfScale', power)
            sight = rfCoverage.work(self.folder, self.inputs)
            self.assertNotIn('rfScale', sight)
            self.assertEqual(sight['north'], 37)
            self.assertFalse((self.folder / 'rfScale.png').exists())
            self.assertFalse(Path(run.call_args.args[0][-1]).exists())

    def test_no_elevation_never_silently_uses_sea_level(self):
        with patch.object(rfCoverage.requests, 'get') as download:
            download.return_value.status_code = 404
            with self.assertRaisesRegex(RuntimeError, 'No digital elevation'):
                rfCoverage.work(self.folder, self.inputs | dict(elevation='digitalElevationModel'))
