import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import pandas as pd

from omf.models import resilientCommunity as community


class CommunityIndicatorTests(unittest.TestCase):
    def test_census_placeholders_do_not_turn_into_ratios(self):
        def response(**fields):
            return io.StringIO(json.dumps([list(fields), list(fields.values())]))

        acs = response(B08014_002E='-666666666', B01001_001E='-666666666')
        pdb = response(pct_Prs_Blw_Pov_Lev_ACS_16_20='12', avg_Agg_HH_INC_ACS_16_20='$51,234',
                       pct_Not_HS_Grad_ACS_16_20='N', Pop_65plus_ACS_16_20='25', Tot_Population_ACS_16_20='100',
                       ENG_VW_ACS_16_20='0', Tot_Occp_Units_ACS_16_20='0', pct_MLT_U10p_ACS_16_20='0',
                       pct_Mobile_Homes_ACS_16_20='NaN', pct_Crowd_Occp_U_ACS_16_20=None, LAND_AREA='3',
                       avg_Tot_Prns_in_HHD_ACS_16_20='2')
        tract = response(pct_Civ_emp_16p_ACS_16_20=61, Civ_noninst_pop_U19_ACS_16_20=15,
                         Civ_Noninst_Pop_ACS_16_20=100, pct_Pop_Disabled_ACS_16_20=5)
        with patch.object(community.urllib.request, 'build_opener') as opener, patch.object(community.requests, 'get') as tiger:
            opener.return_value.open.side_effect = [acs, pdb, tract]
            tiger.return_value.json.return_value = {'features': [{'geometry': {}}]}
            area = community.buildBlockgroup('010010201001')
        for key in ('oip_no_vehicle', 'oip_lim_eng', 'oip_nongrad', 'oip_mobile', 'oip_crowding'):
            self.assertEqual(area[key], 'Not Applicable')
        self.assertEqual(area['oip_income'], 51234)
        self.assertEqual(area['oip_age65'], .25)
        self.assertEqual(area['oip_multi'], 0)

    def test_area_and_tract_gaps_only_remove_unavailable_hazards(self):
        areas = {'010010201001': {'LAND_AREA': 2}, '010010201002': {'LAND_AREA': 'Not Applicable'},
                 '010010202001': {'LAND_AREA': 3}, '010010203001': {'LAND_AREA': 4}}
        hazards = {'01001020100': {'AREA': 8, 'LTNG_AFREQ': 100, 'CWAV_AFREQ': 0, 'AVLN_AFREQ': -9999},
                   '01001020200': {'AREA': 0, 'LTNG_AFREQ': 10, 'CWAV_AFREQ': 2}}
        with patch.object(community.json, 'load', return_value=hazards):
            community.addWeatherToBlockgroups(areas)
        valid, no_area, zero_area, no_tract = areas.values()
        self.assertEqual(valid['oip_af_ltng'], 25)
        self.assertEqual(valid['oip_af_avln'], 'Not Applicable')
        for area in (no_area, zero_area, no_tract):
            self.assertEqual(area['oip_af_ltng'], 'Not Applicable')
        self.assertEqual(no_area['oip_af_cwav'], 0)
        self.assertEqual(zero_area['oip_af_cwav'], 2)
        self.assertEqual(no_tract['oip_af_cwav'], 'Not Applicable')

    def test_negative_census_codes_cannot_invert_rankings(self):
        areas = {'a': dict(blockgroupFIPS='a', oip_age65=.2, oip_income=-666666666),
                 'b': dict(blockgroupFIPS='b', oip_age65=.3, oip_income=45000)}
        messages = community.addOipToBlockgroups(areas, {'oip_income': 2, 'oip_age65': 1},
                                                'Average of Min-Max-Normalized')
        self.assertEqual(len(messages), 1)
        self.assertEqual([row['OIP Score'] for row in areas.values()], [0, 1])

    def test_cached_ratios_are_percentages_in_map_and_download_only(self):
        area = dict(blockgroupFIPS='a', avg_hh_occupants=2, oip_age65=.23, oip_below19=.16,
                    oip_lim_eng=.025, oip_no_vehicle='Not Applicable', oip_income=38500,
                    oip_poverty=12, oip_employed=65, oip_nongrad=3, oip_disabled=2, oip_multi=7,
                    oip_mobile=6, oip_crowding=1, LAND_AREA=2, geometry=[[0, 0], [0, 1], [1, 1], [0, 0]])
        areas = {'a': area}
        with patch.object(community.json, 'load', return_value={'a': dict.fromkeys(('AVLN_AFREQ', 'LNDS_AFREQ', 'LTNG_AFREQ', 'AREA'), 12)}):
            community.addWeatherToBlockgroups(areas)
        community.addOipToBlockgroups(areas, {'oip_age65': 1}, 'Average of Min-Max-Normalized')
        loads = {'load.x': dict(kva=2, section=1)}
        community.addBgInfoToLoads(loads, areas, {'load.x': 'a'}, 2)
        csv, geo, _ = community.organizeInfoIntoDFs(loads, areas, 1)
        for name, label, expected in [('age65', 'Age 65+', 23), ('below19', 'Non-Institutionalized Below Age 19', 16),
                                      ('lim_eng', 'Limited English Speaking Households', 2.5),
                                      ('no_vehicle', 'No Vehicle', 'Not Applicable'), ('poverty', 'Individuals Below Poverty Level', 12)]:
            self.assertEqual(csv.loc[0, 'oip_' + name], expected)
            self.assertEqual(geo.loc[0, '_____________ % ' + label], expected)
        self.assertEqual(area['oip_age65'], .23)

    def test_undefined_population_never_becomes_a_criticality_index(self):
        for occupants, peak, kva in [('Not Applicable', 2, 4), (-666666666, 2, 4), (2, 'nan', 4), (2, 0, 4), (2, 2, float('inf'))]:
            with self.subTest(occupants=occupants, peak=peak, kva=kva), self.assertRaises(ValueError):
                areas = {'a': {'avg_hh_occupants': occupants, 'OIP Index': 1, 'OIP Score': .5}}
                community.addBgInfoToLoads({'x': {'kva': kva}}, areas, {'x': 'a'}, peak)

    def test_customer_matching_trims_cells_and_preserves_identifier_digits(self):
        customers = pd.DataFrame({'Load Name': [' 001.A ', '1.a'], 'Business Type': [' Residential ', 'Other']})
        self.assertTrue(community.loadIsResidential(customers, '001.a'))
        self.assertFalse(community.loadIsResidential(customers, '1.A'))
        customers.loc[1, 'Load Name'] = '001.a'
        with self.assertRaisesRegex(ValueError, 'more than 1'):
            community.loadIsResidential(customers, '001.a')

    def test_blank_lifetime_fields_do_not_hide_other_tooltip_data(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'life.csv'
            path.write_text('equipment name,% through planned usable lifetime,avg hrs to restore\n001,,3\n002,85,\n')
            first, second = {'name': '001'}, {'name': '002'}
            community.addEquipLifeData({'tree': {'1': first, '2': second}}, path)
            self.assertEqual(first, {'name': '001', 'avg hrs to restore': 3})
            self.assertEqual(second, {'name': '002', '% through planned usable lifetime': 85})
