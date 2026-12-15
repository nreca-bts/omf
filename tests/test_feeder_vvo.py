"""Offline checks of feederFlexibility's volt-VAR optimization study and the solver it uses."""
import csv
import io
import json
import math
from pathlib import Path
import tempfile
import unittest

import omf
from omf.models import __neoMetaModel__ as lifecycle, feederFlexibility as model
from omf.solvers.opendss import dssConvert, flexibility, vvo


PROFILE = [0.55, 0.51, 0.49, 0.48, 0.50, 0.57, 0.65, 0.73, 0.76, 0.74, 0.73, 0.71,
           0.72, 0.74, 0.78, 0.83, 0.90, 0.97, 1.00, 0.98, 0.92, 0.83, 0.72, 0.62]
NEW_INPUTS = ('study', 'vvoObjective', 'vvoDerControl', 'vvoStepMinutes', 'vvoSeriesDataFileName',
              'vvoSeriesFileName', 'vvoCapOps', 'vvoTapOps', 'vvoMaxMinutes', 'vvoVoltageAt')
# A 1650 kVA inverter at the end of a long line raises its bus above 1.05 pu at full output and light load.
DER_CIRCUIT = '''new object=circuit.test bus1=source phases=3 basekv=12.47 pu=1.02 mvasc3=2000 mvasc1=2000
new object=line.main bus1=source bus2=b phases=3 r1=6 x1=6 r0=6 x0=6 c1=0 c0=0 normamps=999
new object=load.house bus1=b phases=3 kv=12.47 kw=200 kvar=50
new object=generator.pv bus1=b phases=3 kv=12.47 kw=1500 kvar=0 kva=1650 model=1'''
# The same feeder with a PV system in place of the generator.
PV_CIRCUIT = DER_CIRCUIT.replace('generator.pv', 'pvsystem.pv').replace('kw=1500 kvar=0 kva=1650 model=1', 'pmpp=1500 kva=1650 irradiance=1')


def ieee13(vreg='122'):
    """The IEEE 13 node feeder, with its three regulators set to hold vreg volts on a 120 V base."""
    tree = dssConvert.dssToOmd(str(Path(omf.omfDir, 'solvers', 'opendss', 'ieee13.clean.dss')), '', write_out=False)
    for ob in tree.values():
        if ob.get('object') == 'regcontrol':
            ob['vreg'] = vreg
    return tree


def daily(schedule, perDay):
    """The most changes of one device's schedule in any day, counting the change into each day's first step."""
    most = 0
    for start in range(0, len(schedule), perDay):
        part = schedule[max(0, start - 1):start + perDay]
        most = max(most, sum(abs(a - b) for a, b in zip(part[1:], part)))
    return most


class SolverTests(unittest.TestCase):
    def test_planted_overvoltage_is_removed_without_more_energy(self):
        # Regulators set to 126 V hold the feeder above ANSI C84.1 Range A all day.
        study = vvo.Study(flexibility.circuit_commands(ieee13('126')), loadModel='exponential')
        result = study.run(PROFILE)
        base, best = result['baseline'], result['optimized']
        self.assertEqual(base['violationSteps'], 24)
        self.assertGreater(base['maxPU'], 1.08)
        self.assertEqual(best['violationSteps'], 0)
        self.assertGreaterEqual(best['minPU'], 0.95 - 1e-6)
        self.assertLessEqual(best['maxPU'], 1.05 + 1e-6)
        self.assertLess(best['energyKWh'], base['energyKWh'])
        self.assertEqual(result['heldSteps'], 0)
        self.assertGreater(result['solves'], 24)
        self.assertGreater(result['runtimeSeconds'], 0)
        # The totals are the schedule's.
        self.assertAlmostEqual(best['energyKWh'], sum(result['schedule']['demand']), places=6)
        self.assertAlmostEqual(best['peakKW'], max(result['schedule']['demand']), places=6)
        self.assertAlmostEqual(best['lossKWh'], sum(result['schedule']['losses']), places=6)
        self.assertEqual(best['tapOps'], sum(sum(abs(a - b) for a, b in zip(taps[1:], taps))
                                             for taps in result['schedule']['taps'].values()))

    def test_tight_limits_fall_back_on_violation_corrections(self):
        # With few operations a day, a search that falls back on the feeder's own controls, which hold 124 V, runs out of
        # operations before the overvoltage at light load. Falling back on a schedule that only corrects violations does not.
        study = vvo.Study(flexibility.circuit_commands(ieee13('124')), loadModel='impedance')
        result = study.run(PROFILE, capOpsPerDay=2, tapOpsPerDay=6)
        self.assertEqual(result['baseline']['violationSteps'], 19)
        self.assertEqual(result['fallback'], 'violation corrections')
        self.assertEqual(result['optimized']['violationSteps'], 0)
        self.assertEqual(result['optimized']['excessSteps'], 0)
        self.assertLessEqual(result['optimized']['maxDailyTapOps'], 6)
        self.assertLessEqual(result['optimized']['maxDailyCapOps'], 2)

    def test_objective_is_not_worse_than_the_feeders_own_controls(self):
        commands = flexibility.circuit_commands(ieee13())
        for objective, key in [('demand', 'energyKWh'), ('losses', 'lossKWh')]:
            for loadModel in ('native', 'exponential'):
                with self.subTest(objective=objective, loadModel=loadModel):
                    result = vvo.Study(commands, loadModel=loadModel).run(PROFILE, objective=objective)
                    self.assertEqual(result['baseline']['violationSteps'], 0)
                    self.assertEqual(result['optimized']['violationSteps'], 0)
                    self.assertLessEqual(result['optimized'][key], result['baseline'][key])
                    self.assertEqual(result['objective'], objective)

    def test_objective_is_not_lowered_by_overloading_a_line(self):
        # Two thirds of the load is constant power, so a lower voltage lowers demand but raises the line current. At the
        # regulator's 120 V the line carries 99% of its 140 A rating; the search lowers the voltage only as far as the rating
        # allows. With a higher rating it goes further.
        circuit = '''new object=circuit.t bus1=src phases=3 basekv=12.47 pu=1 mvasc3=200000 mvasc1=200000
new object=transformer.reg phases=3 windings=2 buses=[src r] conns=[wye wye] kvs=[12.47 12.47] kvas=[10000 10000] xhl=0.01 %loadloss=0.0001
new object=regcontrol.reg transformer=reg winding=2 vreg=120 band=2 ptratio=60
new object=line.feed bus1=r bus2=b phases=3 r1=0.01 x1=0.01 r0=0.01 x0=0.01 c1=0 c0=0 normamps={}
new object=load.p bus1=b phases=3 kv=12.47 kw=2000 kvar=0 model=1
new object=load.z bus1=b phases=3 kv=12.47 kw=1000 kvar=0 model=2'''
        rated, loose = (vvo.Study(circuit.format(amps)).run([1.0] * 4, stepHours=6) for amps in (140, 999))
        self.assertLess(rated['baseline']['maxLoadingPct'], 100)
        self.assertLessEqual(rated['optimized']['maxLoadingPct'], 100)
        self.assertEqual((rated['optimized']['overloadSteps'], rated['optimized']['excessSteps']), (0, 0))
        self.assertLess(rated['optimized']['energyKWh'], rated['baseline']['energyKWh'])
        self.assertLess(loose['optimized']['energyKWh'], rated['optimized']['energyKWh'])
        self.assertLess(loose['optimized']['minPU'], rated['optimized']['minPU'] - 0.01)

    def test_operation_limits_hold_in_every_day(self):
        commands = flexibility.circuit_commands(ieee13('126'))
        for capLimit, tapLimit in [(1, 3), (0, 0), (2, 8)]:
            with self.subTest(capLimit=capLimit, tapLimit=tapLimit):
                result = vvo.Study(commands, loadModel='exponential').run(
                    PROFILE * 3, capOpsPerDay=capLimit, tapOpsPerDay=tapLimit)
                schedule = result['schedule']
                for name, taps in schedule['taps'].items():
                    self.assertLessEqual(daily(taps, 24), tapLimit, name)
                for name, states in schedule['capacitors'].items():
                    self.assertLessEqual(daily(states, 24), capLimit, name)
                self.assertLessEqual(result['optimized']['maxDailyTapOps'], tapLimit)
                self.assertLessEqual(result['optimized']['maxDailyCapOps'], capLimit)
                if tapLimit == 0:
                    self.assertTrue(all(len(set(taps)) == 1 for taps in schedule['taps'].values()))
                    self.assertTrue(all(len(set(states)) == 1 for states in schedule['capacitors'].values()))
        # The feeder's own controls on the same days use more than the tightest limits allow.
        self.assertGreater(result['baseline']['maxDailyTapOps'], 3)

    def test_inverter_reactive_power_stays_within_category_b(self):
        loads, ders = [0.3, 1.0, 0.6], [1.0, 0.0, 0.5]
        limit = min(0.44 * 1650, math.sqrt(1650 ** 2 - 1500 ** 2))
        results = {mode: vvo.Study(DER_CIRCUIT).run(loads, ders, stepHours=8, derControl=mode)
                   for mode in ('none', 'fixedQ', 'voltVar')}
        self.assertEqual(results['none']['optimized']['violationSteps'], 1)
        # As modeled, the generator's measured reactive power output is zero, to the solver's precision.
        for kvar in results['none']['schedule']['derKvar']['generator.pv']:
            self.assertAlmostEqual(kvar, 0, delta=0.01)
        for mode in ('fixedQ', 'voltVar'):
            with self.subTest(mode=mode):
                result = results[mode]
                kvar = result['schedule']['derKvar']['generator.pv']
                self.assertEqual(result['baseline']['violationSteps'], 1)
                self.assertEqual(result['optimized']['violationSteps'], 0)
                self.assertLess(kvar[0], 0)  # Absorbing reactive power lowers the voltage.
                self.assertLessEqual(abs(kvar[0]), limit + 1e-6)
                self.assertLessEqual(abs(kvar[2]), math.sqrt(1650 ** 2 - 750 ** 2) + 1e-6)
                self.assertEqual(kvar[1], 0)  # No reactive power without active power.
        settings = results['fixedQ']['schedule']['derSetting']
        self.assertTrue(all(-1 <= x <= 1 for x in settings))
        voltVar = results['voltVar']['schedule']
        self.assertTrue(all(0.95 <= x <= 1.05 for x in voltVar['derSetting']))
        # The inverter sits on its Category B curve, centered on the chosen reference voltage.
        target = vvo.curveShare(voltVar['maxPU'][0], voltVar['derSetting'][0]) * 1650
        self.assertAlmostEqual(voltVar['derKvar']['generator.pv'][0], max(-limit, min(limit, target)), delta=2)

    def test_pv_systems_are_searched_like_generators(self):
        loads, ders = [0.3, 1.0, 0.6], [1.0, 0.0, 0.5]
        limit = min(0.44 * 1650, math.sqrt(1650 ** 2 - 1500 ** 2))
        for mode in ('fixedQ', 'voltVar'):
            with self.subTest(mode=mode):
                result = vvo.Study(PV_CIRCUIT).run(loads, ders, stepHours=8, derControl=mode)
                kvar = result['schedule']['derKvar']['pvsystem.pv']
                self.assertEqual(result['ders'], ['pvsystem.pv'])
                self.assertEqual((result['baseline']['violationSteps'], result['optimized']['violationSteps']), (1, 0))
                self.assertLess(kvar[0], 0)
                self.assertLessEqual(abs(kvar[0]), limit + 1e-6)
                self.assertEqual(kvar[1], 0)

    def test_inverters_as_modeled_match_the_baseline(self):
        # A generator keeps its power factor and a PV system its power factor as their output changes, in the baseline and in
        # the search alike, so with nothing to control the two runs agree. A second run on the same study starts from the
        # modeled reactive power again after a search set it.
        circuit = (DER_CIRCUIT.replace('kvar=0 kva=1650', 'kvar=300 kva=1650') + '\n'
                   + 'new object=pvsystem.roof bus1=b phases=3 kv=12.47 pmpp=300 kva=330 irradiance=1 pf=0.95')
        loads, ders = [0.5, 0.5, 0.5], [1.0, 0.5, 0.0]
        study = vvo.Study(circuit)
        searched = study.run(loads, ders, stepHours=8, derControl='fixedQ')
        result = study.run(loads, ders, stepHours=8, derControl='none')
        for key in ('demand', 'kvar'):
            for a, b, c in zip(result['baselineSchedule'][key], result['schedule'][key], searched['baselineSchedule'][key]):
                self.assertAlmostEqual(a, b, delta=0.01)
                self.assertAlmostEqual(a, c, delta=0.01)
        for name, scale in (('generator.pv', 300), ('pvsystem.roof', 300 * math.tan(math.acos(0.95)))):
            for kvars in (result['baselineSchedule']['derKvar'][name], result['schedule']['derKvar'][name]):
                for kvar, der in zip(kvars, ders):
                    self.assertAlmostEqual(kvar, scale * der, delta=0.5)

    def test_bus_nodes_are_checked_when_chosen(self):
        # At 122 V the regulators' line drop compensation lifts their output bus rg60 above 1.05 pu at peak, while every load
        # terminal stays within the limits. Checking bus nodes as well finds and removes that; the source bus is not checked.
        commands = flexibility.circuit_commands(ieee13('122'))
        loads, nodes = (vvo.Study(commands, loadModel='exponential', busNodes=busNodes) for busNodes in (False, True))
        loadsOnly, withNodes = loads.run(PROFILE), nodes.run(PROFILE)
        self.assertEqual((loadsOnly['busNodes'], withNodes['busNodes']), (False, True))
        self.assertEqual(len(loads.services), 17)
        self.assertEqual(loadsOnly['baseline']['violationSteps'], 0)
        self.assertGreater(withNodes['baseline']['violationSteps'], 0)
        self.assertGreater(withNodes['baseline']['maxPU'], 1.05)
        self.assertEqual(withNodes['optimized']['violationSteps'], 0)
        buses = {row['name']: row for row in withNodes['nodes'] if row['kind'] == 'bus'}
        self.assertNotIn('sourcebus', buses)
        self.assertNotIn('rg60', {row['name'] for row in loadsOnly['nodes']})
        self.assertGreater(buses['rg60']['baselineMaxPU'], 1.05)
        for name, row in buses.items():
            self.assertGreaterEqual(row['optimizedMinPU'], 0.95 - 1e-6, name)
            self.assertLessEqual(row['optimizedMaxPU'], 1.05 + 1e-6, name)
        # The bus node checks are line to neutral on each bus's own base: the 0.48 kV transformer secondary 634 is near 1 pu.
        self.assertTrue(0.9 < buses['634']['baselineMinPU'] < 1.1)
        self.assertEqual({load for load, _, _ in nodes.services if load is not None}, {load for load, _, _ in loads.services})

    def test_category_b_curve(self):
        for pu, share in [(0.90, 0.44), (0.92, 0.44), (0.95, 0.22), (0.98, 0), (1.0, 0), (1.02, 0),
                          (1.05, -0.22), (1.08, -0.44), (1.10, -0.44)]:
            with self.subTest(pu=pu):
                self.assertAlmostEqual(vvo.curveShare(pu), share, places=6)
        self.assertAlmostEqual(vvo.curveShare(1.0, 1.05), 0.22, places=6)

    def test_time_limit_holds_the_remaining_steps(self):
        result = vvo.Study(flexibility.circuit_commands(ieee13('126'))).run(PROFILE, maxSeconds=0)
        self.assertEqual(result['optimizedSteps'], 1)
        self.assertEqual(result['heldSteps'], 23)
        schedule = result['schedule']
        self.assertEqual(schedule['held'], [False] + [True] * 23)
        self.assertTrue(all(len(set(taps)) == 1 for taps in schedule['taps'].values()))
        # The limit also ends the search within a step: with none left, each pass solves about one setting a step.
        self.assertLess(result['solves'], 24 * 5)

    def test_invalid_runs(self):
        study = vvo.Study(flexibility.circuit_commands(ieee13()))
        for options in [dict(objective='cost'), dict(derControl='droop'), dict(stepHours=5),
                        dict(ders=[1.0]), dict(loads=[])]:
            with self.subTest(options=options), self.assertRaises(ValueError):
                study.run(**{'loads': [1.0, 1.0], **options})
        with self.assertRaisesRegex(ValueError, 'InvControl and ExpControl'):
            vvo.Study(DER_CIRCUIT + '\nnew object=invcontrol.vv mode=voltvar')
        with self.assertRaisesRegex(ValueError, 'InvControl and ExpControl'):
            vvo.Study(DER_CIRCUIT + '\nnew object=expcontrol.e pvsystemlist=[]')


class ModelTests(unittest.TestCase):
    def folder(self, tree, **inputs):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        Path(folder.name, 'feeder.omd').write_text(json.dumps({'syntax': 'DSS', 'tree': tree}))
        inputs = dict(modelType=model.modelName, feederName1='feeder', days='1', eventDays='1', **inputs)
        Path(folder.name, 'allInputData.json').write_text(json.dumps(inputs))
        return Path(folder.name), inputs

    def test_saved_study_without_new_inputs_keeps_the_scenario_comparison(self):
        inputs = {key: value for key, value in model._DEFAULTS.items() if key not in NEW_INPUTS}
        folder, inputs = self.folder(ieee13(), **{k: v for k, v in inputs.items()
                                                  if k not in ('modelType', 'days', 'eventDays', 'feederName1')})
        self.assertEqual(model._settings(inputs)['study'], 'scenarios')
        page = lifecycle.renderTemplate(str(folder))
        self.assertIn('name="vvoCapOps" value="6"', page)
        self.assertIn('<option value="scenarios" selected', page)
        self.assertIn('<option value="loads" selected', page)
        self.assertEqual(model._settings(inputs)['vvoVoltageAt'], 'loads')
        lifecycle.heavyProcessing(folder, test_mode=True)
        output = json.loads((folder / 'allOutputData.json').read_text())
        self.assertEqual(len(output['summary']), 7)
        self.assertNotIn('study', output)
        self.assertTrue((folder / 'flexibilitySummary.csv').exists())
        self.assertFalse((folder / 'vvoSummary.csv').exists())
        page = lifecycle.renderTemplate(str(folder))
        self.assertIn('Load response at the baseline peak', page)
        self.assertNotIn('Volt-VAR optimization (screening study)', page)

    def test_vvo_files_map_and_page(self):
        tree = ieee13('126')
        folder, inputs = self.folder(tree, study='vvo', loadModel='exponential')
        lifecycle.heavyProcessing(folder, test_mode=True)
        output = json.loads((folder / 'allOutputData.json').read_text())
        self.assertEqual(output['study'], 'vvo')
        self.assertEqual(output['seriesSource'], 'profile')
        self.assertEqual((output['steps'], output['stepHours']), (24, 1.0))
        self.assertEqual(output['optimized']['violationSteps'], 0)
        self.assertAlmostEqual(output['optimized']['cost'], output['optimized']['energyKWh'] * 0.08
                               + output['optimized']['peakKW'] * 15, places=6)
        with (folder / 'vvoSummary.csv').open() as f:
            summary = {row['measure']: row for row in csv.DictReader(f)}
        self.assertEqual(float(summary['Steps with a service voltage violation']['baseline']), 24)
        self.assertEqual(float(summary['Steps with a service voltage violation']['optimized']), 0)
        with (folder / 'vvoSchedule.csv').open() as f:
            schedule = list(csv.DictReader(f))
        self.assertEqual(len(schedule), 24)
        self.assertIn('optimized tap reg1', schedule[0])
        self.assertIn('optimized capacitor cap1 on', schedule[0])
        # The map overlay: one row per load and bus name of the feeder, with each value from the run.
        text = (folder / 'vvoVoltages.csv').read_text()
        rows = list(csv.reader(io.StringIO(text)))
        self.assertEqual(rows[0], ['name', 'baseline lowest pu', 'optimized lowest pu', 'baseline highest pu', 'optimized highest pu'])
        names = [row[0] for row in rows[1:]]
        self.assertEqual(len(names), len(set(names)))
        self.assertLessEqual(set(names), {str(ob.get('name')) for ob in tree.values()})
        self.assertLessEqual({'634a', '634', '671', '675c'}, set(names))
        values = {row[0]: [float(x) for x in row[1:]] for row in rows[1:]}
        for name, (baseLow, bestLow, baseHigh, bestHigh) in values.items():
            self.assertGreaterEqual(bestLow, 0.95 - 1e-5, name)
            self.assertLessEqual(bestHigh, 1.05 + 1e-5, name)
            self.assertLessEqual(baseLow, baseHigh)
        self.assertAlmostEqual(max(v[2] for v in values.values()), output['baseline']['maxPU'], places=4)
        self.assertIn('optimized lowest pu', output['vvoMap'])
        self.assertIn('vvoVoltages.csv', output['vvoMap'])
        page = lifecycle.renderTemplate(str(folder))
        self.assertIn('Volt-VAR optimization (screening study)', page)
        self.assertIn('vvoSchedule.csv', page)
        self.assertIn('heuristic', page)
        # The search keeps the voltage limits only where it can; the input note says so and points to the count of steps.
        self.assertIn('bus node) where it can, and the results count the steps still in violation.', page)
        self.assertNotIn('at every bus node), tap ranges', page)
        self.assertIn('charging the billing peak rate once, on the highest demand of the whole period', page)
        # Correcting the overvoltage raises a line's loading above the feeder's own controls' loading in some steps; the
        # first search then leaves loading beyond the allowance, and the violation-correction fallback wins.
        self.assertEqual(output['fallback'], 'violation corrections')
        self.assertIn('here it kept the one that falls back on violation corrections', page)
        self.assertIn('Highest line or transformer loading, % of normal rating', page)
        self.assertGreater(float(summary['Highest line or transformer loading (% of normal rating)']['baseline']), 100)
        self.assertIn('optimized highest loading %', schedule[0])
        # A scenario run afterwards removes the VVO files.
        inputs['study'] = 'scenarios'
        (folder / 'allInputData.json').write_text(json.dumps(inputs))
        lifecycle.heavyProcessing(folder, test_mode=True)
        self.assertFalse((folder / 'vvoVoltages.csv').exists())

    def test_bus_node_limits_from_the_page_input(self):
        folder, inputs = self.folder(ieee13('122'), study='vvo', loadModel='exponential', vvoVoltageAt='nodes')
        page = lifecycle.renderTemplate(str(folder))
        self.assertIn('<option value="nodes" selected', page)
        lifecycle.heavyProcessing(folder, test_mode=True)
        output = json.loads((folder / 'allOutputData.json').read_text())
        self.assertTrue(output['busNodes'])
        self.assertGreater(output['baseline']['violationSteps'], 0)
        self.assertEqual(output['optimized']['violationSteps'], 0)
        with (folder / 'vvoSummary.csv').open() as f:
            summary = {row['measure']: row for row in csv.DictReader(f)}
        self.assertGreater(float(summary['Highest load terminal or bus node voltage (pu)']['baseline']), 1.05)
        self.assertIn('rg60', (folder / 'vvoVoltages.csv').read_text())
        page = lifecycle.renderTemplate(str(folder))
        self.assertIn('Highest load terminal and bus node voltage, pu', page)
        self.assertIn('Voltage limits apply at load terminals and at every bus node', page)
        self.assertIn('"Load terminal and bus node voltage (pu)"', page)

    def test_gridlabd_feeder_names_map_rows_by_object(self):
        omd = json.loads(Path(omf.omfDir, 'static', 'publicFeeders', 'ieee37fixed.omd').read_text())
        folder, inputs = self.folder(omd['tree'], study='vvo', vvoTapOps='4')
        (folder / 'feeder.omd').write_text(json.dumps(omd))
        output = model.work(folder, inputs)
        rows = list(csv.reader(io.StringIO((folder / 'vvoVoltages.csv').read_text())))[1:]
        names = {str(ob.get('name')) for ob in omd['tree'].values()}
        self.assertGreater(len(rows), 10)
        self.assertLessEqual({row[0] for row in rows}, names)
        self.assertLessEqual(output['optimized']['maxDailyTapOps'], 4)

    def test_load_period_file(self):
        folder, inputs = self.folder(ieee13(), study='vvo', vvoStepMinutes='30')
        settings = model._settings(inputs)
        self.assertEqual(model._series(folder, inputs, settings), (PROFILE, [1.0] * 24, 1.0, 'profile'))
        path = folder / model._DEFAULTS['vvoSeriesDataFileName']
        lines = ['Time,Load,DER'] + [f'{i},{0.5 + i / 100},{i / 47}' for i in range(48)] + ['', ',,']
        path.write_text('\n'.join(lines))
        inputs['vvoSeriesDataFileName'] = path.name
        loads, ders, stepHours, source = model._series(folder, inputs, settings)
        self.assertEqual((len(loads), stepHours, source), (48, 0.5, 'file'))
        self.assertAlmostEqual(loads[47], 0.97)
        self.assertAlmostEqual(ders[47], 1.0)
        path.write_text('load\n1\n0.5\n')
        self.assertEqual(model._series(folder, inputs, settings)[:2], ([1.0, 0.5], [1.0, 1.0]))
        # A column of dates and times must advance by the time step; one irregular row, such as a clock change, is allowed.
        stamps = lambda times: 'Time,load\n' + ''.join(f'2024-03-10 {t},1\n' for t in times)
        for text in [stamps(['00:00', '00:30', '01:00', '01:30']), stamps(['00:00', '00:30', '02:00', '02:30', '03:00']),
                     'datetime,load\n3/10/2024 0:00,1\n3/10/2024 0:30,1\n', 'time,load\n0.5,1\n1.0,1\n']:
            path.write_text(text)
            with self.subTest(text=text):
                self.assertEqual(model._series(folder, inputs, settings)[2], 0.5)
        for text in [stamps(['00:00', '00:15', '00:30']), 'timestamp,load\n3/10/2024 0:00,1\n3/10/2024 1:00,1\n']:
            path.write_text(text)
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, 'Set the time step to match the file'):
                model._series(folder, inputs, settings)
        for text, message in [('der\n1\n', 'load column'), ('load,LOAD\n1,1\n', 'load column'),
                              ('load\nnan\n', 'Row 2'), ('load\n1\n-1\n', 'Row 3'), ('load\n6\n', 'Row 2'),
                              ('load,der\n1\n', 'der multiplier'), ('load\n' + '1\n' * (366 * 48 + 1), 'between 1 and')]:
            path.write_text(text)
            with self.subTest(text=text[:20]), self.assertRaisesRegex(ValueError, message):
                model._series(folder, inputs, settings)

    def test_invalid_vvo_inputs(self):
        for inputs in [dict(study='other'), dict(vvoObjective='cost'), dict(vvoDerControl='droop'),
                       dict(vvoStepMinutes='7'), dict(vvoStepMinutes='90'), dict(vvoCapOps='-1'),
                       dict(vvoTapOps='1.5'), dict(vvoMaxMinutes='0'), dict(vvoVoltageAt='everywhere')]:
            with self.subTest(inputs=inputs), self.assertRaises(ValueError):
                model._settings(inputs)


if __name__ == '__main__':
    unittest.main()
