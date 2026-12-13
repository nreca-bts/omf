"""Electrical equivalent, device interpolation and an actual IEEE 37 study."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np

from omf.models import feederQuality as model


class QualityTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name, 'sample')
        self.assertTrue(model.new(self.folder))
        self.params = json.loads((self.folder/'allInputData.json').read_text())

    def test_thevenin_faults_include_mutual_impedance(self):
        volts = 2400*np.exp(1j*np.deg2rad([0, -120, 120]))
        # One ohm of source impedance per phase plus a common half-ohm return.
        z = np.identity(3) + .5
        fault = model._faults([1,2,3], volts, np.linalg.solve(z, volts), z.ravel())
        self.assertAlmostEqual(fault['1–ground'], 1600)
        self.assertAlmostEqual(fault['1–2'], 2400*math.sqrt(3)/2)
        self.assertAlmostEqual(fault['Three-phase to ground (max)'], 2400)
        single = model._faults([3], np.array([120]), np.array([1200]), np.array([.1]))
        self.assertEqual(single, {'3–ground':1200})

    def test_curves_use_log_interpolation_and_never_extrapolate(self):
        curve = np.array([[100., .2, .4, .5, .8], [400., .05, .1, .125, .2]])
        out = model._coordinate(200, curve, 110)
        self.assertAlmostEqual(out['fastGap'], 100)
        self.assertAlmostEqual(out['slowGap'], 150)
        self.assertEqual(out['saving'], 'Review')
        self.assertEqual(out['backup'], 'Meets margin')
        for a in (99., 401.):
            self.assertIsNone(model._coordinate(a, curve, 0)['fastGap'])

    def test_ieee37_harmonic_volts_fault_duty_and_report(self):
        original = (self.folder/'ieee37.dss.omd').read_bytes()
        model.meta.heavyProcessing(str(self.folder), test_mode=True)
        out = json.loads((self.folder/'allOutputData.json').read_text())
        self.assertEqual(len(out['voltages']), 6)
        phase = out['voltages'][0]
        self.assertAlmostEqual(phase['thd'], math.sqrt(sum(v*v for v in phase['components'])) / phase['volts'] * 100)
        self.assertGreater(phase['thd'], 1)
        self.assertAlmostEqual(out['faults'][-1]['amps'], 1814.88, delta=1)
        self.assertGreater(out['maxDuty'], 36)
        self.assertLess(out['maxDuty'], 37)
        html = model.meta.renderTemplate(str(self.folder))
        self.assertIn('Device time-current characteristics', html)
        self.assertIn('Outside curve', html)
        self.assertEqual(original, (self.folder/'ieee37.dss.omd').read_bytes())
        self.assertFalse(list(self.folder.glob('*.dbl')))

    def test_zero_injection_and_device_overload(self):
        args = dict(self.params, dutyKA='.25', **{f'h{k}': '0' for k in model.ORDERS})
        out = model.work(self.folder, args)
        self.assertGreater(out['maxDuty'], 100)
        self.assertLess(max(r['thd'] for r in out['voltages']), .001)

    def test_bad_bus_curve_and_ratings(self):
        for key, value in [('bus','not_a_bus'),('dutyKA',0),('curveDataFileName','../input_curves.csv'),
                           ('h7','nan'),('h3','-2'),('margin','inf')]:
            with self.subTest(key), self.assertRaises(ValueError):
                model.work(self.folder, dict(self.params, **{key:value}))
        path = self.folder/self.params['curveDataFileName']
        for vals in ['10,1,2,3,4\n10,1,2,3,4', '10,0,1,2,3\n20,1,2,3,4', '10,1,3,2,4\n20,1,2,3,4']:
            path.write_text(','.join(model.CURVE)+'\n'+vals)
            with self.assertRaises(ValueError):
                model.work(self.folder, self.params)
