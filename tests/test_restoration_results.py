import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf.models import restoration
from omf.solvers import geo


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
        self.switches = [{}, {}, {}]
        self.served = [100, 0, 100]
        self.features = [{'geometry': {'type': 'Point', 'coordinates': [-103.5, 35.5]},
                          'properties': {'name': 'house'}}]

    def replay(self, microgrids=None):
        self.feeder.write_text(json.dumps({'tree': self.tree}))
        if microgrids is None:
            microgrids = dict(loadMgDict={'house': '1'}, obMgDict={'house': '1'}, busMgDict={'bus': '1'}, mgIDs={'1'})
        output = {
            'Simulation time steps': [0, 1, 2], 'Generator profiles': {}, 'Storage SOC (%)': {},
            'Voltages': {f'{name} voltage (p.u.)': [1, 1, 1] for name in ('Min', 'Mean', 'Max')},
            'Load served': {'Total load (%)': self.served}, 'Powerflow output': self.flow,
            'Device action timeline': [{'Switch configurations': config, 'Shedded loads': shed}
                                       for config, shed in zip(self.switches, self.shed)],
        }
        (self.root / 'output.json').write_text(json.dumps(output))
        with patch.object(geo, 'omdGeoJson', return_value={'features': self.features}):
            return restoration.graphMicrogrid(str(self.root), self.feeder, None, self.customers, self.priorities,
                                              **microgrids, loadLciDict={}, loadLcsDict={}, loadBcsDict={}, useLci='No')

    def test_cost_curves_interpolate_kw_exactly_and_cap_long_interruptions(self):
        # These residential templates cost 3 and 4 dollars at hour one
        # before the seasonal adjustment and inflation.
        seasonal = 2 * sum([4, 5, 7, 8, 10, 11, 12, 13, 14]) / (84 + 67)
        for kw, price in [(0, 0), (.25, 3), (.625, 3.5), (1, 4)]:
            with self.subTest(kw=kw):
                cost, _ = restoration.customerCost1(1, 'summer', kw, 'residential')
                self.assertAlmostEqual(cost, price * seasonal * 1.78)
        for hours in (25, 25.5, 26, 48):
            cost, curve = restoration.customerCost1(hours, 'winter', 500, 'manufacturing')
            self.assertEqual(cost, curve[-1])

    def test_longer_interruptions_do_not_cut_the_large_customer_cost(self):
        for kw in (2500, 3000, 4900, 5000, 7500):
            with self.subTest(kw=kw):
                _, curve = restoration.customerCost1(0, 'winter', kw, 'manufacturing')
                self.assertTrue(all(a <= b for a, b in zip(curve, curve[1:])))
                if kw >= 5000:
                    self.assertAlmostEqual(curve[3], (curve[2] + curve[4]) / 2)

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

    def test_controls_follow_devices_that_drop_out_of_hourly_powerflow(self):
        # The second step loses the generator entirely. The battery changes
        # capitalization in hour two and drops out in hour three.
        g = {'real power setpoint (kW)': [2, 3]}
        b = {'real power setpoint (kW)': [-1, -2]}
        self.flow = [{'generator': {'Home': g}, 'storage': {'b': b}},
                     {'storage': {'B': b}}, {'generator': {'home': g}}]
        self.features.extend([{'geometry': {'type': 'Point', 'coordinates': [1, 2]},
                               'properties': {'name': name}} for name in ('home', 'b')])
        result = self.replay()
        timeline = result['timelineStatsHtml']
        self.assertEqual(timeline.count('Generator Control'), 3)
        self.assertEqual(timeline.count('Battery Control'), 2)
        self.assertIn('<td>2</td><td>Generator Control</td><td>5.000 kW</td><td>0.000 kW</td>', timeline)
        self.assertIn('<td>3</td><td>Battery Control</td><td>-3.000 kW</td><td>0.000 kW</td>', timeline)
        profiles = {trace.name: list(trace.y) for trace in result['gens'].data}
        self.assertEqual(profiles['Diesel DG'], [5, 0, 5])
        self.assertEqual(profiles['Energy Storage'], [3, 3, 0])

    def test_switch_first_seen_after_hour_one_and_reappearing_keeps_its_state(self):
        self.switches = [{'sw': 'open'}, {'Later': 'open'}, {'SW': 'closed', 'later': 'open'}]
        self.tree['2'] = {'name': 'sw', 'object': 'line', 'from': 'a', 'to': 'b'}
        self.tree['3'] = dict(self.tree['2'], name='later')
        self.features.extend([{'geometry': {'type': 'Point', 'coordinates': [i, 2]},
                               'properties': {'name': name}} for i, name in enumerate(('a', 'b'))])
        result = self.replay()
        self.assertEqual(result['timelineStatsHtml'].count('Switch Opening'), 2)
        self.assertEqual(result['timelineStatsHtml'].count('Switch Closing'), 1)
        self.assertIn('<td>3</td><td>Switch Closing</td>', result['timelineStatsHtml'])

    def test_incomplete_load_served_profile_does_not_produce_a_short_chart(self):
        for values in ([], [50, 80], [50, 80, 100, 100]):
            self.served = values
            with self.subTest(values=values), self.assertRaisesRegex(ValueError, 'Total load'):
                self.replay()

    def test_invalid_location_data_cannot_publish_nonsensical_priorities(self):
        for impact in (-1, 2, float('inf'), float('nan')):
            with self.subTest(impact=impact), self.assertRaisesRegex(ValueError, 'impact'):
                restoration.combineLoadPriorityWithLCI(
                    self.root, ['house'], self.priorities, {'house': 1}, impact)
        self.feeder.write_text(json.dumps({'tree': self.tree}))
        scores = self.root / 'scores.json'
        for key in ('base crit score', 'locational crit score'):
            for value in (-1, float('inf'), float('nan')):
                scores.write_text(json.dumps({'load.house': {'locational crit index': 1,
                    'base crit score': 3, 'locational crit score': 2, key: value}}))
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, key):
                    restoration.getResComInfo(self.root, self.feeder, 'Yes', scores)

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

    def test_customer_season_and_class_do_not_change_above_ten_kw(self):
        # The residential survey has the same base costs from 8 to 100 kW.
        self.dss.write_text('new load.house kw=12\n')
        self.customers.write_text('Customer Name,Season,Business Type,Load Name\nA,Summer,Residential,House\n')
        summer = restoration.customerCost1(1, 'summer', 9, 'residential')[0]
        self.assertAlmostEqual(restoration.customerCost1(1, 'summer', 12, 'residential')[0], summer)
        self.assertAlmostEqual(self.replay()['customerOutageCost'], summer)
        self.customers.write_text('Customer Name,Season,Business Type,Load Name\nA,spring,residential,house\n')
        with self.assertRaisesRegex(ValueError, 'Season'):
            self.replay()

    def test_unserved_load_and_generation_follow_their_own_microgrids(self):
        self.tree['2'] = dict(name='house', object='generator', parent='other')
        self.flow[1] = {'generator': {'house': {'real power setpoint (kW)': [4]}}}
        settings = self.root / 'settings.json'
        settings.write_text('{"bus":{"bus":{"microgrid_id":"1"},"other":{"microgrid_id":"2"}}}')
        for order in (['1', '2'], ['2', '1']):
            self.tree = {index: self.tree[index] for index in order}
            self.feeder.write_text(json.dumps({'tree': self.tree}))
            info = restoration.getMicrogridInfo(self.root, self.feeder, settings)
            report = self.replay(info)
            plots = report['mgGensFigs']
            for mg, served, lost in [('1', 0, 7.5), ('2', 4, 0)]:
                series = {trace.name: trace.y[1] for trace in plots[mg].data}
                self.assertEqual(series, {'Diesel DG': served, 'Demand Not Served': lost})

    def test_shed_loads_match_case_insensitively_without_double_counting(self):
        self.shed = [['HOUSE', 'house'], ['HOUSE'], []]
        result = self.replay()
        self.assertEqual(result['lostKWh'], [5, 7.5, 0])
        self.assertEqual(result['timelineStatsHtml'].count('Load Shed'), 1)
        self.assertEqual(result['timelineStatsHtml'].count('Load Pickup'), 1)
        self.assertIn('<td>2.0</td>', result['customerOutageHtml'])

    def test_subhourly_profile_is_not_priced_as_hourly_energy(self):
        for interval in ('interval=0.25', 'minterval=15', 'sinterval=900'):
            self.dss.write_text(f'new loadshape.day npts=3 {interval} mult=(0.5,0.75,1)\n'
                                'new load.house kw=10 daily=day\n')
            with self.subTest(interval=interval), self.assertRaisesRegex(ValueError, 'hourly'):
                self.replay()

    def test_generation_scale_includes_simultaneous_storage_charging_across_microgrids(self):
        hour = {'storage': {name: {'real power setpoint (kW)': [40]} for name in ('x', 'y')},
                'voltage_source': {'source': {'real power setpoint (kW)': [100]}}}
        system, _ = restoration.genProfilesByMicrogrid(
            {'1', '2'}, {'x': '1', 'y': '2', 'source': '1'}, [hour, hour], [1, 2], 1,
            [0, 0], {'1': [0, 0], '2': [0, 0]}, [20, 20])
        self.assertEqual(list(system.data[0].y), [-80, -80])
        self.assertLessEqual(system.layout.yaxis.range[0], -80)
        self.assertGreaterEqual(system.layout.yaxis.range[1], 100)

    def test_priorities_for_inactive_loads_do_not_change_the_weight_of_active_loads(self):
        def weight():
            path = restoration.combineLoadPriorityWithLCI(
                self.root, ['house'], self.priorities, {'house': 1}, 1)
            return json.loads(Path(path).read_text())['house']

        baseline = weight()
        self.assertEqual(baseline, 100)
        self.priorities.write_text('{"spare": 100}')
        self.assertEqual(weight(), baseline)

    def test_priority_and_lci_must_be_finite_and_within_range(self):
        for priority, index in [('NaN', .5), (10, -1), (10, 1.1), (10, float('nan'))]:
            self.priorities.write_text(json.dumps({'house': priority}))
            with self.subTest(priority=priority, index=index), self.assertRaisesRegex(ValueError, 'priority|LCI'):
                restoration.combineLoadPriorityWithLCI(
                    self.root, ['house'], self.priorities, {'house': index}, 1)
