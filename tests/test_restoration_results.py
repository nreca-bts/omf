import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf.models import restoration


class RestorationResultsTests(unittest.TestCase):
    """Replay small hourly ONM outputs through the same reports as the model."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.feeder = self.root / 'feeder.omd'
        self.tree = {'1': dict(name='house', object='load', parent='bus', kw='10')}
        self.customers = self.root / 'customers.csv'
        self.customers.write_text('Customer Name,Season,Business Type,Load Name\nA,summer,residential,house\n')
        self.priorities = self.root / 'priorities.json'
        self.priorities.write_text('{}')
        self.dss = self.root / 'circuit_simplified.dss'
        self.dss.write_text('new object=loadshape.day npts=3 interval=1 mult=[0.5,0.75,1]\n'
                            'new object=load.house kw=10 daily=day\n')
        self.flow = [{} for _ in range(3)]
        self.shed = [[], ['house'], []]
        self.features = [{'geometry': {'type': 'Point', 'coordinates': [-103.5, 35.5]},
                          'properties': {'name': 'house'}}]

    def replay(self, microgrids=None):
        self.feeder.write_text(json.dumps({'tree': self.tree}))
        if microgrids is None:
            microgrids = dict(loadMgDict={'house': '1'}, obMgDict={'house': '1'}, busMgDict={'bus': '1'}, mgIDs={'1'})
        output = {
            'Simulation time steps': [0, 1, 2], 'Generator profiles': {}, 'Storage SOC (%)': {},
            'Voltages': {f'{name} voltage (p.u.)': [1, 1, 1] for name in ('Min', 'Mean', 'Max')},
            'Load served': {'Total load (%)': [100, 0, 100]}, 'Powerflow output': self.flow,
            'Device action timeline': [{'Switch configurations': {}, 'Shedded loads': shed}
                                       for shed in self.shed],
        }
        (self.root / 'output.json').write_text(json.dumps(output))
        with patch.object(restoration.geo, 'omdGeoJson', return_value={'features': self.features}):
            return restoration.graphMicrogrid(str(self.root), self.feeder, None, self.customers, self.priorities,
                                              **microgrids, loadLciDict={}, loadLcsDict={}, loadBcsDict={}, useLci='No')

    def test_utility_pricing_uses_hourly_unserved_energy_and_decimal_costs(self):
        result = self.replay()
        self.assertEqual(list(result['utilOutFig'].data[0].y), [0, 7.5, 0])
        prices = dict(profit_on_energy_sales='0.20', restoration_cost='12.25', hardware_cost='0.50')
        table = restoration.utilityOutageTable(result['lostKWh'], result['simulationDuration'], prices)
        self.assertIn('<td>$1.50</td><td>$36.75</td><td>$0.50</td><td>$38.75</td>', table)

    def test_shed_feeder_load_counts_without_a_customer_survey(self):
        self.customers.write_text('Customer Name,Season,Business Type,Load Name\n')
        self.dss.write_text('new object=load.house kw=10\n')
        result = self.replay()
        self.assertEqual(result['lostKWh'], [0, 10, 0])
        self.assertEqual(result['customerOutageCost'], 0)

    def test_repeated_interruptions_are_priced_separately(self):
        self.shed = [['house'], [], ['house']]
        report = self.replay()
        one_hour = restoration.customerCost1(1, 'summer', 7.5, 'residential')[0]
        self.assertAlmostEqual(report['customerOutageCost'], 2 * one_hour)
        self.assertEqual(list(report['fig'].data[0].y), [0, one_hour, 2 * one_hour])

    def test_customer_kw_uses_the_simulated_profile_without_peak_normalization(self):
        for shape in ('mult=[0.1,0.2,0.3]', 'mult=[1,2,3] useactual=yes'):
            self.dss.write_text(f'new object=loadshape.day npts=3 interval=1 {shape}\n'
                                'new object=load.house kw=10 daily=day\n')
            result = self.replay()
            self.assertEqual(result['lostKWh'], [0, 2, 0])
            self.assertIn('<td>2.00</td>', result['customerOutageHtml'])
        self.dss.write_text('new object=loadshape.day npts=2 interval=1 mult=[1,2]\n'
                            'new object=load.house kw=10 daily=day\n')
        with self.assertRaisesRegex(ValueError, 'house has 2 hourly values'):
            self.replay()

    def test_load_identifiers_match_the_lowercase_solver_without_changing_display_names(self):
        self.customers.write_text('Customer Name,Season,Business Type,Load Name\n007,summer,residential,House\n')
        self.tree['1']['name'] = 'HOUSE'
        result = self.replay()
        self.assertEqual(result['lostKWh'], [0, 7.5, 0])
        self.assertIn('<td>007</td>', result['customerOutageHtml'])
        self.assertIn('<td>House</td>', result['customerOutageHtml'])
        scores = self.root / 'scores.json'
        scores.write_text(json.dumps({'load.House': {'locational crit index': .5,
                                                     'locational crit score': 4, 'base crit score': 2}}))
        names, lci, lcs, bcs = restoration.getResComInfo(self.root, self.feeder, 'Yes', scores)
        self.assertEqual((names, lci, lcs, bcs), (['house'], {'house': .5}, {'house': 4}, {'house': 2}))
        self.priorities.write_text('{"House": 50}')
        merged = restoration.combineLoadPriorityWithLCI(self.root, names, self.priorities, lci, 0)
        self.assertEqual(json.loads(Path(merged).read_text()), {'house': 50})

    def test_distinct_daily_shapes_keep_their_full_opendss_name(self):
        for shape, expected in [('day', 4), ('day.retail', 6)]:
            with self.subTest(shape=shape):
                self.dss.write_text('new loadshape.day npts=3 interval=1 mult=(0.3,0.4,0.5)\n'
                                    'new loadshape.day.retail npts=3 interval=1 pmult=(0.4 0.6 1)\n'
                                    f'new load.house kw=10 daily="{shape}"\n')
                self.assertEqual(self.replay()['lostKWh'], [0, expected, 0])

    def test_disabled_loads_do_not_dilute_reliability_or_priority_weights(self):
        self.tree['2'] = dict(name='Spare', object='load', parent='bus', enabled='No', kw='20')
        self.feeder.write_text(json.dumps({'tree': self.tree}))
        settings = self.root / 'settings.json'
        settings.write_text('{"bus":{"bus":{"microgrid_id":"1"}}}')
        scores = self.root / 'scores.json'
        scores.write_text('{"load.spare":{"locational crit index":1,"locational crit score":5,"base crit score":8}}')
        info = restoration.getMicrogridInfo(self.root, self.feeder, settings)
        self.assertEqual(info['loadMgDict'], {'house': '1'})
        self.assertEqual(restoration.getResComInfo(self.root, self.feeder, 'Yes', scores), (['house'], {}, {}, {}))

        self.dss.write_text('new object=load.house kw=10\nnew object=load.spare kw=20 enabled=n\n')
        self.features.append({'geometry': {'type': 'Point', 'coordinates': [-103.5, 35.5]},
                              'properties': {'name': 'spare'}})
        self.shed = [[], ['house', 'spare'], []]
        result = self.replay(info)
        self.assertEqual(result['lostKWh'], [0, 10, 0])
        self.assertEqual(list(result['outageIncidenceFig'].data[0].y), [0, 0, 100, 0])

    def test_missing_customer_file_includes_loads_first_shed_after_hour_one(self):
        self.customers = None
        self.tree['1']['name'] = 'House'
        result = self.replay()
        self.assertEqual(result['lostKWh'], [0, 7.5, 0])
        self.assertIn('<td>House</td><td>1.0</td>', result['customerOutageHtml'])

    def test_control_timeline_uses_total_kw_instead_of_phase_a(self):
        self.features.extend([{'geometry': {'type': 'Point', 'coordinates': [-103.1, 35.1]},
                               'properties': {'name': name}} for name in ('g', 'b')])
        for hour, values in enumerate(([2, 3, 5], [2, 8, 10], [2, 8, 10])):
            self.flow[hour] = {'generator': {'g': {'real power setpoint (kW)': values}},
                               'storage': {'b': {'real power setpoint (kW)': [-x for x in values]}}}
        report = self.replay()['timelineStatsHtml']
        self.assertIn('<td>Generator Control</td><td>10.000 kW</td><td>20.000 kW</td>', report)
        self.assertIn('<td>Battery Control</td><td>-10.000 kW</td><td>-20.000 kW</td>', report)
        self.assertEqual(report.count('Generator Control'), 2)

    def test_same_named_generator_does_not_change_customer_status(self):
        self.flow = [{'generator': {'house': {'real power setpoint (kW)': [kw]}}} for kw in (2, 10, 10)]
        result = self.replay()
        self.assertEqual(result['lostKWh'], [0, 7.5, 0])
        self.assertEqual(list(result['outageIncidenceFig'].data[0].y), [0, 0, 100, 0])
        self.assertIn('<td>Generator Control</td>', result['timelineStatsHtml'])

    def test_restore_map_uses_geojson_point_coordinates_without_string_parsing(self):
        self.features[0]['geometry']['coordinates'] = [-103, 1e-6]
        self.features.append({'geometry': {'type': 'LineString', 'coordinates': [[-104, 1], [-105, 2]]},
                              'properties': {'name': 'house'}})
        self.replay()
        features = json.loads((self.root / 'geoDict.js').read_text())['features']
        actions = [f['geometry'] for f in features if f['properties'].get('action')]
        self.assertEqual(actions, [{'type': 'Point', 'coordinates': [-103, 1e-6]}] * 2)

    def test_generation_profile_retains_resource_types_present_for_part_of_a_run(self):
        self.flow[0]['solar'] = {'pv': {'real power setpoint (kW)': [5]}}
        self.flow[1]['solar'] = {'pv': {'real power setpoint (kW)': [2]}}
        self.flow[2]['generator'] = {'house': {'real power setpoint (kW)': [2, 3, 5]}}
        result = self.replay()
        profiles = {trace.name: list(trace.y) for trace in result['gens'].data}
        self.assertEqual(profiles['Solar DG'], [5, 2, 0])
        self.assertEqual(profiles['Diesel DG'], [0, 0, 10])
        local = {trace.name: list(trace.y) for trace in result['mgGensFigs']['1'].data}
        self.assertEqual(local['Diesel DG'], [0, 0, 10])
