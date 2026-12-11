import unittest

from omf.models import cvrDynamic


class CvrScadaTests(unittest.TestCase):
    def setUp(self):
        self.tree = {'1': dict(object='node', name='service'),
                     '2': dict(object='player', name='scadaLoads', file='"subScadaCalibrated2.player"')}
        self.attachments = {
            'subScadaCalibrated1.player': '2010-01-01 00:00:00 PST,1\n',
            'subScadaCalibrated2.player': '2011-12-31 22:00:00 CST,1\n2011-12-31 23:00:00 CST,0.9\n',
        }
        self.hours = ['2011-12-31 22:00:00', '2011-12-31 23:00:00']

    def test_last_scada_sample_covers_the_last_recorded_hour(self):
        self.assertEqual(cvrDynamic._scadaWarnings(self.tree, self.attachments, self.hours, 'service'), [])
        for missing in (['2011-12-31 21:00:00'] + self.hours, self.hours + ['2012-01-01 00:00:00']):
            warnings = cvrDynamic._scadaWarnings(self.tree, self.attachments, missing, 'service')
            self.assertEqual(len(warnings), 1)
            self.assertIn('SCADA', warnings[0])

    def test_only_active_calibration_reports_warnings(self):
        warnings = cvrDynamic._scadaWarnings(self.tree, self.attachments, self.hours, '<missing>')
        self.assertIn('&lt;missing&gt;', warnings[0])
        del self.tree['2']
        self.assertEqual(cvrDynamic._scadaWarnings(self.tree, self.attachments, self.hours, '<missing>'), [])
