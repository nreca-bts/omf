"""Check resource adequacy and capacity expansion against small enumerable fleets."""
import csv
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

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
