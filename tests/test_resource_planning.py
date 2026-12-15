"""Check resource adequacy and capacity expansion against small enumerable fleets."""
import csv
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np

from omf.models import resourcePlanning as m


class ResourcePlanningTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name, 'plan')
        self.assertTrue(m.new(self.root))
        self.inputs = json.loads((self.root/'allInputData.json').read_text())
        self.profile = self.root/self.inputs['profileDataFileName']

    def single(self, mw=10, solar=0):
        self.profile.write_text(f'hours,demand_MW,renewable_pu\n8760,{mw},{solar}\n')
        self.inputs.update(years=1, units=1, unitMW=10, outage=10, existingPV=0,
                           blockOutage=0, maxPV=0, maxFirm=1, target=0, discount=0)

    def test_outage_probability_energy_dispatch_and_ties(self):
        self.single()
        out = m.work(self.root, self.inputs)
        base, chosen = out['baseline'][0], out['selected'][0]
        self.assertAlmostEqual(base['lolh'], 876)
        self.assertAlmostEqual(base['eue'], 8760)
        self.assertAlmostEqual(base['variable'], 78840 * 45)
        self.assertEqual(chosen['firmMW'], 10)
        self.assertEqual(chosen['lolh'], 0)
        self.assertAlmostEqual(chosen['variable'], 78840 * 45 + 8760 * 90)
        self.assertAlmostEqual(out['planPresent'], chosen['annual'])
        self.assertAlmostEqual(chosen['fixed'], 1150000)
        # The cheaper candidate dispatches first, even if it is new.
        self.inputs['blockFuel'] = 30
        self.assertAlmostEqual(m.work(self.root, self.inputs)['selected'][0]['variable'], 87600 * 30)

    def test_zero_shortage_limit_rejects_rare_outages(self):
        self.single(1)
        self.inputs.update(units=15, maxFirm=0)
        self.assertEqual(m.work(self.root, self.inputs)['failedYear'], 1)

    def test_infeasible_limit_and_renewable_curtailment(self):
        self.single(12, 1)
        self.inputs.update(maxFirm=0, maxPV=1)
        out = m.work(self.root, self.inputs)
        self.assertEqual(out['failedYear'], 1)
        self.assertIsNone(out['savings'])
        self.assertEqual(out['selected'], [])
        self.inputs['pvMW'] = 15
        chosen = m.work(self.root, self.inputs)['selected'][0]
        self.assertEqual(chosen['curtailmentMWh'], 3 * 8760)
        self.assertEqual(chosen['netPeakMW'], 0)
        self.assertEqual(chosen['variable'], 0)

    def test_three_year_plan_matches_all_irreversible_build_paths(self):
        self.inputs.update(years=3, maxFirm=2, maxPV=2, target=8760, growth=5)
        p, data = m._inputs(self.root, self.inputs)
        supplies = [m._supply(p, i) for i in range(3)]
        rows = [m._year(p, data, year, supplies) for year in (1, 2, 3)]
        costs = [sum(y[state]['present'] for y, state in zip(rows, path))
                 for path in product(rows[0], repeat=3)
                 if all(i <= j and r <= s for (i, r), (j, s) in zip(path, path[1:]))]
        self.assertAlmostEqual(m.plan(p, data)['planPresent'], min(costs))

    def test_complete_example_and_csv(self):
        m.meta.heavyProcessing(str(self.root), test_mode=True)
        data = json.loads((self.root/'allOutputData.json').read_text())
        self.assertEqual(len(data['selected']), 10)
        self.assertTrue(all(r['lolh'] <= 2.4 for r in data['selected']))
        with (self.root/'output_resourcePlan.csv').open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 20)
        self.assertAlmostEqual(sum(float(r['present']) for r in rows if r['case']=='selected'), data['planPresent'])
        self.assertIn('Recommended expansion', m.meta.renderTemplate(str(self.root)))

    def test_rejects_invalid_weights_and_limits(self):
        for key, value in [('outage',101),('years','1.2'),('discount','nan'),('maxPV',16),('profileDataFileName','../x.csv')]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                m.work(self.root, dict(self.inputs, **{key:value}))
        for row in ('12,70,.2', '8760,0,nan', '8760,-1,1', '8760,20,2', '0,12,.8'):
            self.profile.write_text('hours,demand_MW,renewable_pu\n' + row)
            with self.assertRaises(ValueError):
                m.work(self.root, self.inputs)


FIXTURE = Path(__file__).parent / 'fixtures' / 'resource-planning' / 'legacy-results.json'
HEADER = ','.join(m.RESOURCE_COLUMNS)
# Keys a study saved before scheduled resources wrote, and the result keys it reported.
NEW_INPUTS = ('resourcesDataFileName', 'resourcesUIDisplay')
OLD_RESULTS = ('baseline', 'selected', 'failedYear', 'basePresent', 'planPresent', 'savings')


def cells(row):
    """CSV cells with numbers read as floats."""
    def read(text):
        try:
            return float(text)
        except ValueError:
            return text
    return [read(text) for text in row]


def hourly(loads, pu=None):
    pu = [0] * len(loads) if pu is None else pu
    return 'hours,demand_MW,renewable_pu\n' + ''.join(f'1,{a},{b}\n' for a, b in zip(loads, pu))


class ResourceAdequacyTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name, 'plan')
        self.assertTrue(m.new(self.root))
        self.inputs = json.loads((self.root/'allInputData.json').read_text())
        self.profile = self.root/self.inputs['profileDataFileName']
        self.table = self.root/self.inputs['resourcesDataFileName']
        # No built-in fleet or candidates unless a test adds them.
        self.inputs.update(years=1, units=0, existingPV=0, maxFirm=0, maxPV=0, growth=0, discount=0, target=0)

    def resources(self, *rows):
        self.table.write_text('\n'.join([HEADER, *rows]) + '\n')

    def engine(self):
        return m._Engine(*m._study(self.root, self.inputs))

    def three_units(self):
        self.resources('A,thermal,10,10,10,,,,,,', 'B,thermal,20,20,20,,,,,,', 'C,thermal,20,10,30,,,,,,')

    def test_capacity_outage_table_of_three_units_matches_hand_calculation(self):
        levels, chance = m.copt([(10, 10), (20, 20), (20, 10)])
        # A and B: 30 MW .9*.8=.72, 20 MW .1*.8=.08, 10 MW .9*.2=.18, 0 MW .1*.2=.02. Adding C (.9 up, .1 down):
        # 50 .648, 40 .072, 30 .18*.9+.72*.1=.234, 20 .02*.9+.08*.1=.026, 10 .18*.1=.018, 0 .02*.1=.002.
        self.assertEqual(levels.tolist(), [0, 10, 20, 30, 40, 50])
        for got, want in zip(chance, [.002, .018, .026, .234, .072, .648]):
            self.assertAlmostEqual(got, want)

    def test_lole_eue_and_merit_order_energy_match_hand_calculation(self):
        self.profile.write_text('hours,demand_MW,renewable_pu\n4380,35,0\n4380,15,0\n')
        self.three_units()
        out = m.work(self.root, self.inputs)
        row = out['baseline'][0]
        # P(available < 35 MW) = .234+.026+.018+.002 = .28 and P(available < 15 MW) = .02.
        self.assertAlmostEqual(row['lolh'], 4380 * .28 + 4380 * .02)  # 1,314 h
        # Expected shortfall: 35 MW load 5*.234+15*.026+25*.018+35*.002 = 2.08 MW; 15 MW load 5*.018+15*.002 = .12 MW.
        self.assertAlmostEqual(row['eue'], 4380 * 2.08 + 4380 * .12)  # 9,636 MWh
        # Merit order: unserved energy falls from 219,000 MWh to 140,160 with A, 49,056 with A and B and 9,636 with all.
        energy = {line[0]: line[3] for line in out['portfolios']['baseline'][0]['resources']}
        self.assertAlmostEqual(energy['A'], 78840)
        self.assertAlmostEqual(energy['B'], 91104)
        self.assertAlmostEqual(energy['C'], 39420)
        self.assertAlmostEqual(row['variable'], 78840 * 10 + 91104 * 20 + 39420 * 30)
        self.assertEqual(out['method'], 'resources')
        self.assertIsNone(out['portfolios']['baseline'][0]['loleDays'])

    def test_lole_in_days_counts_each_daily_peak_once(self):
        days = [35] * 100 + [15] * 265
        self.profile.write_text(hourly([load if hour == 17 else 5 for load in days for hour in range(24)]))
        self.three_units()
        item = m.work(self.root, self.inputs)['portfolios']['baseline'][0]
        # P(available < 5 MW) = .002 in the other 23 hours of each day.
        self.assertAlmostEqual(item['loleDays'], 100 * .28 + 265 * .02)
        self.assertAlmostEqual(item['lolh'], 100 * (.28 + 23 * .002) + 265 * (.02 + 23 * .002))

    def test_elcc_of_a_perfectly_reliable_unit_equals_its_capacity(self):
        # Distinct hourly loads leave no flat stretch in shortage hours versus added load.
        self.profile.write_text(hourly([round(30 + 25 * (h * 7919 % 8760) / 8760, 4) for h in range(8760)]))
        self.resources('A,thermal,20,10,,,,,,,', 'B,thermal,20,10,,,,,,,', 'C,thermal,10,5,,,,,,,', 'Perfect,thermal,15,0,,,,,,,')
        self.inputs.update(blockMW=7, blockOutage=0)
        for target in (0, 2.4, 100):
            with self.subTest(target=target):
                self.inputs['target'] = target
                elcc = {e['resource']: e['elccMW'] for e in m.work(self.root, self.inputs)['elcc']}
                self.assertAlmostEqual(elcc['Perfect'], 15, delta=0.01)
                self.assertAlmostEqual(elcc['Next firm block'], 7, delta=0.01)
                # Perfect capacity of the same size is always at least as good as a unit that can fail.
                self.assertTrue(0 < elcc['A'] < 20)

    def test_elcc_restores_the_shortage_hours_at_the_criterion(self):
        self.profile.write_text(hourly([round(30 + 25 * (h * 7919 % 8760) / 8760, 4) for h in range(8760)]))
        self.resources('A,thermal,20,10,,,,,,,', 'B,thermal,20,10,,,,,,,', 'C,thermal,10,5,,,,,,,', 'Perfect,thermal,15,0,,,,,,,')
        self.inputs['target'] = 2.4
        elcc = {e['resource']: e['elccMW'] for e in m.work(self.root, self.inputs)['elcc']}
        engine = self.engine()
        without, present = engine.risk(1, 0, 0, 0), engine.risk(1, 0, 0)
        # Step 1: the load increase at which the system without A first reaches the 2.4 h target.
        low, high = -100., 100.
        while high - low > 1e-9:
            low, high = ((low + high) / 2, high) if without((low + high) / 2) < 2.4 else (low, (low + high) / 2)
        self.assertGreaterEqual(without(high), 2.4)
        # Steps 2 and 3: with A, ELCC more load reaches the target again, and slightly less does not. Both searches stop
        # within 2e-6 MW.
        self.assertGreaterEqual(present(high + elcc['A'] + 1e-5), 2.4)
        self.assertLess(present(high + elcc['A'] - 1e-3), 2.4)

    def test_elcc_matches_the_target_not_the_jump_in_a_grouped_profile(self):
        # 100 h at 100 MW and 8,660 h at 20 MW. Without A, the perfect 10 MW unit alone goes from 0 to 100 shortage hours
        # once load rises by more than -90 MW. With A (100 MW, 1% forced outage) the 100 peak hours give 1 h until the
        # 8,660 base hours, short whenever A is out, add 86.6 h once load rises by more than -10 MW. So A carries 80 MW
        # more at the 2.4 h target. Matching the 100 h after the jump instead would credit A with all 100 MW.
        self.profile.write_text('hours,demand_MW,renewable_pu\n100,100,0\n8660,20,0\n')
        self.resources('P10,thermal,10,0,,,,,,,', 'A,thermal,100,1,,,,,,,')
        self.inputs['target'] = 2.4
        elcc = {e['resource']: e['elccMW'] for e in m.work(self.root, self.inputs)['elcc']}
        self.assertAlmostEqual(elcc['A'], 80, delta=1e-4)
        # Without P10, A alone reaches the target at -20 MW (1 h, then 87.6 h); P10 moves that to -10 MW.
        self.assertAlmostEqual(elcc['P10'], 10, delta=1e-4)

    def test_elcc_reuses_only_what_a_dropped_resource_leaves_unchanged(self):
        # The system without a resource is built once and not cached. Dropping the fleet or a thermal unit reuses the
        # cached load cases, and dropping solar, storage or existing renewables reuses the cached outage table. Each
        # risk must still equal the one built from scratch without that resource.
        self.profile.write_text(hourly(([30.] * 10 + [36.] * 7 + [52.] + [30.] * 6) * 365,
                                       ([0.] * 8 + [.6] * 8 + [0.] * 8) * 365))
        self.inputs.update(units=4, unitMW=10, outage=5, existingPV=5, target=2.4)
        self.resources('T,thermal,15,5,,,,,,,', 'PV,solar,10,,,,,,,,', 'Battery,storage,5,10,,,,,2,90,')
        engine = self.engine()
        for drop in ('fleet', 'renewable', 0, 1, 2):
            with self.subTest(drop=drop):
                cases = engine._makeLoads(1, 0, drop)['cases']
                levels, chance = engine._makeTables(1, 0, drop)[1][-1]
                risk = engine.risk(1, 0, 0, drop)
                for shift in (-25, -8, 0, 6):
                    want = sum(c[0] * float(chance @ c[1](levels - shift)[0]) for c in cases)
                    self.assertAlmostEqual(risk(shift), want, delta=1e-12 * max(1, want))
        self.assertTrue(all(e['elccMW'] is not None for e in engine.elcc(1, 0, 0)))
        self.assertTrue(all(key[2] is None for key in [*engine._loads, *engine._tables]))

    def test_elcc_is_undefined_without_shortage_risk(self):
        # With a zero shortage limit ELCC is measured at the study's own load, and no unit can fail here.
        self.profile.write_text('hours,demand_MW,renewable_pu\n8760,10,0\n')
        self.inputs.update(units=2, unitMW=10, outage=0)
        self.resources('Perfect,thermal,15,0,,,,,,,')
        elcc = m.work(self.root, self.inputs)['elcc']
        self.assertEqual({e['resource'] for e in elcc}, {'Existing firm fleet', 'Perfect', 'Next firm block', 'Next renewable block'})
        self.assertTrue(all(e['elccMW'] is None and e['elccPercent'] is None for e in elcc))

    def test_storage_dispatch_stays_within_power_and_state_of_charge(self):
        rng = np.random.default_rng(7)
        net = 60 + 25 * np.sin(np.arange(8760) * 2 * np.pi / 24) + 10 * rng.standard_normal(8760)
        mw, mwh, efficiency = 12, 30, .81
        charge, discharge, stored = m._dispatch(net, mw, mwh, efficiency)
        self.assertTrue(np.all((stored >= 0) & (stored <= mwh)))
        self.assertTrue(np.all((charge >= 0) & (charge <= mw) & (discharge >= 0) & (discharge <= mw)))
        self.assertFalse(np.any((charge > 0) & (discharge > 0)))
        before = np.r_[mwh, stored[:-1]]
        np.testing.assert_allclose(stored, before + efficiency * charge - discharge, atol=1e-9)
        # Never discharge more than the energy held at the start of the hour.
        self.assertTrue(np.all(discharge <= before + 1e-12))

    def test_storage_shaves_the_daily_peak(self):
        net = np.tile([10.] * 17 + [20.] + [10.] * 6, 365)
        charge, discharge, stored = m._dispatch(net, 5, 10, 1)
        after = net + charge - discharge
        # A 5 MW, 10 MWh unit holds each day at 15 MW and takes back the 5 MWh it used evenly over the other 23 hours,
        # 5/23 MW an hour: in the 6 hours after the peak and, once the next day starts, the 17 before the next peak.
        self.assertAlmostEqual(after.max(), 15)
        np.testing.assert_allclose(discharge, np.tile([0] * 17 + [5] + [0] * 6, 365), atol=1e-9)
        np.testing.assert_allclose(after[18:], np.where(net[18:] == 20, 15, 10 + 5 / 23), atol=1e-9)
        self.assertAlmostEqual(charge.sum(), 5 * 364 + 6 * 5 / 23)
        self.assertAlmostEqual(stored[-1], 5 + 6 * 5 / 23)

    def test_storage_charges_in_the_lowest_hours_and_from_surplus_first(self):
        day = [-2.] * 2 + [4.] * 4 + [10.] * 11 + [20.] + [10.] * 6
        charge, discharge, stored = m._dispatch(np.tile(day, 365), 5, 10, .8)
        charge, discharge = charge.reshape(365, 24), discharge.reshape(365, 24)
        # From day 2 on, the 5 MWh used at the peak, 6.25 MWh with losses, comes back in the hours of surplus at 3.125
        # MW, below the 4 MW hours; the unit never charges in a 10 MW hour.
        np.testing.assert_allclose(discharge[1:, 17], 5)
        np.testing.assert_allclose(charge[1:, :2], 3.125)
        np.testing.assert_allclose(charge[1:, 2:], 0, atol=1e-9)
        self.assertTrue(np.all(stored <= 10))

    def test_storage_recharges_only_the_energy_each_day_plans_to_use(self):
        # The flat first day has no hours below its discharge level, so the unit spends all 20 MWh and cannot recharge.
        # Each later day plans 5 MWh at its peak and takes back only that, 5/23 MWh an hour after losses. Day 2 has
        # just its 17 morning hours, 85/23 MWh, for the peak. From day 3 on the unit holds 5 MWh before each peak and
        # never refills, as the guide states.
        day = [10.] * 17 + [20.] + [10.] * 6
        charge, discharge, stored = m._dispatch(np.r_[[20.] * 24, np.tile(day, 364)], 5, 20, .9)
        self.assertAlmostEqual(stored[23], 0)
        self.assertAlmostEqual(discharge[24 + 17], 85 / 23)
        np.testing.assert_allclose(discharge.reshape(365, 24)[2:, 17], 5)
        self.assertAlmostEqual(stored[48:].max(), 5)

    def test_storage_outages_weight_the_load_cases(self):
        self.profile.write_text(hourly(([37.] * 17 + [55.] + [37.] * 6) * 365))
        self.inputs.update(units=6, unitMW=10, outage=10)
        lolh = {}
        for outage in (0, 25, 100):
            self.resources(f'Battery,storage,5,{outage},,,,,4,90,')
            lolh[outage] = self.engine().evaluate(1, 0, 0)[0]['lolh']
        # Six 10 MW units, each up 90% of the time. Fewer than 4 up (below 37 MW): .01585. Fewer than 5 (below 50 MW):
        # .114265. Fewer than 6 (below 55 MW): .468559. The battery holds the 55 MW hour to 50 MW and refills by
        # raising the other 23 hours by 5/.9/23 MW, which stays below 40 MW.
        self.assertAlmostEqual(lolh[100], 365 * (23 * .01585 + .468559))
        self.assertAlmostEqual(lolh[0], 365 * (23 * .01585 + .114265))
        self.assertAlmostEqual(lolh[25], .75 * lolh[0] + .25 * lolh[100])

    def test_storage_needs_one_hour_rows(self):
        self.profile.write_text('hours,demand_MW,renewable_pu\n8760,10,0\n')
        self.resources('Battery,storage,5,,,,,,4,90,')
        with self.assertRaisesRegex(ValueError, 'Storage needs'):
            m.work(self.root, self.inputs)

    def test_online_and_retirement_years_set_capacity_each_year(self):
        self.profile.write_text('hours,demand_MW,renewable_pu\n8760,25,0\n')
        self.inputs.update(years=4, units=3, unitMW=10, outage=5)
        # In service from the start of year 2 until the start of year 4.
        self.resources('New unit,thermal,30,5,,20,2,4,,,')
        out = m.work(self.root, self.inputs)
        capacity = [{line[0]: line[2] for line in item['resources']} for item in out['portfolios']['baseline']]
        self.assertEqual([c.get('New unit') for c in capacity], [None, 30, 30, None])
        self.assertEqual([c['Existing firm fleet'] for c in capacity], [30] * 4)
        # 25 MW is short when any of the three 10 MW units is out (1 - .95^3), and with the new unit only when it is
        # out too.
        alone = 1 - .95 ** 3
        lolh = [row['lolh'] for row in out['baseline']]
        for got, want in zip(lolh, [alone, .05 * alone, .05 * alone, alone]):
            self.assertAlmostEqual(got, 8760 * want)
        self.assertEqual([row['scheduledFixed'] for row in out['baseline']], [0, 600000, 600000, 0])
        self.assertEqual([e['year'] for e in out['elcc'] if e['resource'] == 'New unit'], [2, 3])

    def test_multi_year_profile_then_growth(self):
        self.profile.write_text('year,hours,demand_MW,renewable_pu,wind_pu\n1,8760,50,0,.5\n2,8000,60,0,.4\n2,760,70,0,.2\n')
        self.inputs.update(years=4, growth=10, units=10, unitMW=10)
        self.resources('Wind,wind,10,,,,,,,,wind_pu')
        out = m.work(self.root, self.inputs)
        self.assertEqual(out['profileYears'], 2)
        peaks = [row['peakMW'] for row in out['baseline']]
        self.assertEqual(peaks[:2], [50, 70])
        self.assertAlmostEqual(peaks[2], 77)
        self.assertAlmostEqual(peaks[3], 84.7)
        energy = [{line[0]: line[3] for line in item['resources']}['Wind'] for item in out['portfolios']['baseline']]
        self.assertEqual(energy, [43800, 8000 * 4 + 760 * 2, 8000 * 4 + 760 * 2, 8000 * 4 + 760 * 2])
        self.profile.write_text('year,hours,demand_MW,renewable_pu\n1,8760,50,0\n3,8760,60,0\n')
        with self.assertRaisesRegex(ValueError, 'Number the years'):
            m.work(self.root, self.inputs)

    def test_resource_table_engine_matches_grouped_calculation(self):
        self.inputs = json.loads((self.root/'allInputData.json').read_text())
        self.inputs['growth'] = 3
        p, study = m._study(self.root, self.inputs)
        engine = m._Engine(p, study)
        supplies = [m._supply(p, i) for i in range(p['maxFirm'] + 1)]
        for year in (1, 5):
            grouped, general = m._year(p, study['profile'], year, supplies), engine.states(year)
            self.assertEqual(list(grouped), list(general))
            for key, row in grouped.items():
                for name, value in row.items():
                    self.assertAlmostEqual(general[key][name], value, delta=1e-9 * max(1, abs(value)), msg=(key, name))
        legacy, general = m.plan(p, study['profile']), m.plan(p, None, engine.states)
        self.assertEqual([(r['firmMW'], r['renewableMW']) for r in general['selected']],
                         [(r['firmMW'], r['renewableMW']) for r in legacy['selected']])
        self.assertAlmostEqual(general['planPresent'], legacy['planPresent'], delta=1e-9 * legacy['planPresent'])

    def test_saved_study_without_new_inputs_gives_the_old_result(self):
        # Each case changes the default inputs of a new study. The fixture holds what the model reported for it before
        # scheduled resources, storage and ELCC were added (master 34c3d7320).
        cases = json.loads(FIXTURE.read_text())
        saved = json.loads((self.root/'allInputData.json').read_text())
        for key in NEW_INPUTS:
            saved.pop(key)
        for name, case in cases.items():
            with self.subTest(case=name):
                inputs = dict(saved, **case['changes'])
                self.table.unlink(missing_ok=True)
                self.profile.write_bytes(Path(m.meta._omfDir, 'static/examples/resource-planning/annual-demand-renewable-profile.csv').read_bytes())
                if name == 'hourly':
                    self.profile.write_text('hours,demand_MW,renewable_pu\n' + '\n'.join(
                        f'1,{50 + h * 37 % 41},{(8 <= h % 24 <= 17) * (h * 13 % 10) / 10}' for h in range(8760)) + '\n')
                (self.root/'allInputData.json').write_text(json.dumps(inputs))
                m.meta.heavyProcessing(str(self.root), test_mode=True)
                out = json.loads((self.root/'allOutputData.json').read_text())
                self.assertEqual(out['method'], 'grouped')
                self.assertCloseTo({key: out[key] for key in OLD_RESULTS}, case['result'])
                with (self.root/'output_resourcePlan.csv').open() as stream:
                    rows = list(csv.reader(stream))
                want = list(csv.reader(case['csv'].splitlines()))
                self.assertEqual(rows[0], want[0])
                self.assertCloseTo([cells(row) for row in rows[1:]], [cells(row) for row in want[1:]])
                page = m.meta.renderTemplate(str(self.root))
                self.assertIn('Effective load carrying capability', page)
                self.assertNotIn('Scheduled resources</h3>', page)

    def assertCloseTo(self, got, want, path='result'):
        """Equal structure and values. Floats agree to 1e-12 relative, which allows only last-bit platform differences."""
        if isinstance(want, dict):
            self.assertEqual(sorted(got), sorted(want), path)
            for key in want:
                self.assertCloseTo(got[key], want[key], f'{path}.{key}')
        elif isinstance(want, list):
            self.assertEqual(len(got), len(want), path)
            for i, (a, b) in enumerate(zip(got, want)):
                self.assertCloseTo(a, b, f'{path}[{i}]')
        elif isinstance(want, float):
            self.assertAlmostEqual(got, want, delta=1e-12 * max(1, abs(want)), msg=path)
        else:
            self.assertEqual(got, want, path)

    def test_old_results_still_render(self):
        # Results saved before this change have no capacity, energy or ELCC tables.
        case = json.loads(FIXTURE.read_text())['default']
        (self.root/'allOutputData.json').write_text(json.dumps(dict(case['result'], fileNames=[])))
        page = m.meta.renderTemplate(str(self.root))
        self.assertIn('Recommended expansion', page)
        self.assertNotIn('Effective load carrying capability', page)
        self.assertNotIn('Shortage days', page)
        # The page offers the new table input with its default name.
        self.assertIn('name="resourcesDataFileName" value="input_resources.csv"', page)

    def test_rejects_invalid_scheduled_resources(self):
        self.profile.write_text(hourly([20] * 8760, [.5] * 8760))
        for row in ('A,nuclear,10,,,,,,,,', 'A,thermal,0,,,,,,,,', 'A,thermal,10,101,,,,,,,', '=A,thermal,10,,,,,,,,',
                    'A<b>,thermal,10,,,,,,,,', 'New firm blocks,thermal,10,,,,,,,,', 'A,thermal,10,,,,3,3,,,',
                    'A,thermal,10,,,,1.5,,,,', 'A,solar,10,5,,,,,,,', 'A,solar,10,,20,,,,,,', 'A,solar,10,,,,,,,,wind_pu',
                    'A,storage,10,,,,,,,90,', 'A,storage,10,,,,,,4,,', 'A,thermal,10,,,,,,4,,', 'A,thermal,10,,,,,,,,renewable_pu',
                    'A,thermal,10', 'A,thermal,10,,,,,,,,,'):
            with self.subTest(row=row), self.assertRaises(ValueError):
                self.resources(row)
                m.work(self.root, self.inputs)
        with self.subTest('duplicate'), self.assertRaisesRegex(ValueError, 'already in use'):
            self.resources('A,thermal,10,,,,,,,,', 'a,thermal,10,,,,,,,,')
            m.work(self.root, self.inputs)
        with self.subTest('storage count'), self.assertRaisesRegex(ValueError, 'at most 4 storage'):
            self.resources(*[f'B{i},storage,1,,,,,,1,90,' for i in range(5)])
            m.work(self.root, self.inputs)
        with self.subTest('header'), self.assertRaisesRegex(ValueError, 'Expected scheduled resource columns'):
            self.table.write_text('name,type,MW\nA,thermal,10\n')
            m.work(self.root, self.inputs)
        for key, value in [('resourcesDataFileName', self.inputs['profileDataFileName']), ('resourcesDataFileName', '../x.csv'),
                           ('resourcesDataFileName', 'output_resourceElcc.csv'), ('profileDataFileName', 'output_resourceDetail.csv')]:
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                m.work(self.root, dict(self.inputs, **{key: value}))

    def test_missing_or_empty_table_means_no_scheduled_resources(self):
        self.profile.write_text('hours,demand_MW,renewable_pu\n8760,10,0\n')
        self.inputs.update(units=2, unitMW=10)
        for text in (None, '', HEADER + '\n'):
            with self.subTest(text=text):
                if text is None:
                    self.table.unlink(missing_ok=True)
                else:
                    self.table.write_text(text)
                self.assertEqual(m.work(self.root, self.inputs)['method'], 'grouped')

    def test_example_files_and_report_page(self):
        examples = Path(m.meta._omfDir, 'static/examples/resource-planning')
        inputs = json.loads((self.root/'allInputData.json').read_text())
        self.profile.write_bytes((examples/'hourly-demand-solar-wind-profile.csv').read_bytes())
        self.table.write_text((examples/'scheduled-resources-example.csv').read_text() + 'Hydro & pumped (A),storage,5,,,,1,,8,80,\n')
        (self.root/'allInputData.json').write_text(json.dumps(inputs))
        m.meta.heavyProcessing(str(self.root), test_mode=True)
        out = json.loads((self.root/'allOutputData.json').read_text())
        self.assertTrue(out['hourly'])
        self.assertTrue(all(row['lolh'] <= 2.4 for row in out['selected']))
        # The steam unit retires at the start of year 4 and the peaker at the start of year 8.
        names = [{line[0] for line in item['resources']} for item in out['portfolios']['selected']]
        self.assertEqual([y for y, n in enumerate(names, 1) if 'Steam unit 3' in n], [1, 2, 3])
        self.assertEqual([y for y, n in enumerate(names, 1) if 'Peaker 1' in n], list(range(1, 8)))
        # The solar farm is online from year 1 and the wind farm from year 2, as the model's documentation says.
        self.assertEqual([y for y, n in enumerate(names, 1) if 'Solar farm' in n], list(range(1, len(names) + 1)))
        self.assertEqual([y for y, n in enumerate(names, 1) if 'Wind farm' in n], list(range(2, len(names) + 1)))
        self.assertGreater(out['selected'][7]['firmMW'], 0)
        self.assertEqual(out['selected'][6]['firmMW'], 0)
        battery = [e for e in out['elcc'] if e['resource'] == 'Battery 1']
        self.assertEqual([e['year'] for e in battery], list(range(3, 11)))
        self.assertTrue(all(0 < e['elccMW'] < 20 for e in battery))
        for name in ('output_resourceDetail.csv', 'output_resourceElcc.csv'):
            self.assertIn(name, out['fileNames'])
        with (self.root/'output_resourceElcc.csv').open() as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), len(out['elcc']))
        page = m.meta.renderTemplate(str(self.root))
        # Resource names are escaped wherever the page shows them.
        self.assertIn('<th scope="row">Hydro &amp; pumped (A)</th>', page)
        self.assertNotIn('Hydro & pumped', page)
        for heading in ('Effective load carrying capability', 'Installed capacity by resource', 'id="resourceCharts"',
                        'Scheduled resources</h3>', 'Shortage days', 'Storage charging', 'Screening limits'):
            self.assertIn(heading, page)
