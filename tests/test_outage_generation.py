import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from omf.models import outageCost


class OutageGenerationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = tmp.name
        self.csv = Path(tmp.name, 'outages.csv')

    def records(self, *rows):
        self.csv.write_text('Start,Finish,Component Type,Location,Cause,Fault Type,Meters Affected\n'
                            + ''.join(f'2024-01-01 00:00:00,2024-01-01 00:{minutes:02d}:00,{row}\n'
                                      for minutes, row in rows))

    def test_simple_uses_text_identifiers_and_excludes_absent_faults(self):
        self.records((10, 'overhead_line,-103 35,NA,TLG,0007'),
                     (50, 'overhead_line,-102 36,bird,None,0008'))
        with patch.object(outageCost, 'generateDistribution', return_value=[600]) as fit:
            result = outageCost.randomFault(self.csv, 1, 'p_value', '0')
        self.assertEqual(fit.call_args.args[0]['Fault Type'].tolist(), ['TLG'])
        self.assertEqual(result.loc[0, 'Meters Affected'], '0007')
        self.assertEqual(result.loc[0, 'Cause'], 'NA')

    def test_incomplete_rows_do_not_move_meters_into_the_component_field(self):
        self.records((5, 'overhead_line,,bird,TLG,001'),
                     (6, ',-103 35,bird,TLG,002'),
                     (7, 'overhead_line,-103   35,bird,TLG,003 004'))
        result = outageCost.randomFault(self.csv, 1, 'dependent', '6')
        self.assertEqual(result.loc[0, 'Meters Affected'], '003 004')
        self.assertEqual(result.loc[0, 'Finish'], '2024-01-01 00:07:00')
        self.records((5, 'overhead_line,,bird,TLG,001'))
        with self.assertRaisesRegex(ValueError, 'location'):
            outageCost.randomFault(self.csv, 1, '0', '0')

    def test_location_conditioning_uses_all_outages_at_the_same_site(self):
        self.records((10, 'overhead_line,-103 35,bird,TLG,001'),
                     (30, 'overhead_line,-103 35,bird,TLG,002'))
        with patch.object(outageCost.np.random, 'normal', side_effect=lambda loc, scale: loc):
            result = outageCost.randomFault(self.csv, 1, 'dependent', '6')
        self.assertEqual(result.loc[0, 'Finish'], '2024-01-01 00:20:00')

    def test_lattice_normalizes_short_histories_and_coincident_locations(self):
        self.records((10, 'overhead_line,-103 35,bird,TLG,001'),
                     (30, 'overhead_line,-102 35,bird,TLG,002'))
        rows = pd.read_csv(self.csv)
        weights, *_, durations = outageCost.locationMap(rows, 3, pd.DataFrame(), 'dependent')
        self.assertAlmostEqual(sum(weights), 1)
        self.assertGreater(weights[1], weights[0])
        self.assertEqual(durations['-103.05 35.0'], '600.0')
        for count in (1, 4):
            same = pd.concat([rows.iloc[:1]] * count, ignore_index=True)
            weights, *_ = outageCost.locationMap(same, 2, pd.DataFrame(), '0')
            self.assertEqual(weights, [.25] * 4)

    def test_lattice_assigns_the_type_of_the_eligible_feeder_line(self):
        self.records((10, 'overhead_line,-103 35,bird,TLG,001'),
                     (30, 'underground_line,-103 35,cable,SLG-A,002'))
        feeder = Path(self.folder, 'feeder.omd')
        tree = {'1': {'name': 'u', 'from': 'a', 'to': 'b', 'object': 'underground_line'},
                '2': {'name': 'o', 'from': 'c', 'to': 'd', 'object': 'overhead_line'}}
        feeder.write_text(json.dumps({'tree': tree}))
        features = [dict(geometry=dict(type='Point', coordinates=[lon, lat]), properties=dict(name=name))
                    for name, lon, lat in [('a', -104, 35), ('b', -102, 35), ('c', -104, 36), ('d', -102, 36)]]

        def sample(component):
            with patch.object(outageCost.geo, 'omdGeoJson', return_value={'features': features}):
                return outageCost.randomFaultsRefined(self.csv, feeder, self.folder, 3, 1, '0', component, '0').iloc[0]

        row = sample('All')
        self.assertEqual((row['Component Type'], row['Cause']), ('underground_line', 'cable'))
        row = sample('overhead_line')
        self.assertEqual((row['Location'], row['Cause']), ('-103.0 36.0', 'bird'))
        with self.assertRaisesRegex(ValueError, 'triplex_line'):
            sample('triplex_line')
