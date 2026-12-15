"""Large load screen: bisection limits checked by independent power flows, input errors and saved-study defaults."""
import contextlib
import copy
import csv
import io
import json
import math
import os
import shutil
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import networkx as nx
import numpy as np
import opendssdirect as dss
from pypower.api import ppoption, rundcopf, rundcpf
from pypower.idx_brch import BR_STATUS, F_BUS, PF, RATE_A, T_BUS
from pypower.idx_bus import BUS_I, PD
from pypower.idx_gen import PG

import omf
from omf.models import __neoMetaModel__ as lifecycle, largeLoad as model
from omf.solvers import transmission as network

IEEE13 = Path(omf.omfDir, 'solvers', 'opendss', 'ieee13.clean.dss')
CASE9 = Path(omf.omfDir, 'static', 'examples', 'transmission', 'case9.m')
EXAMPLE_SHAPE = Path(omf.omfDir, 'static', 'examples', 'large-load', 'data-center-and-feeder-hourly.csv')


def ieee13(kw=0, bus='675', pf=0.95, edits=()):
    """Solve the original IEEE 13 OpenDSS file with an added load, without the model's code. Return per-node voltages
    in pu, transformer loading in percent of nameplate and line loading in percent of normamps."""
    cwd = os.getcwd()
    try:
        dss.Text.Command('clear')
        dss.Text.Command(f'redirect "{IEEE13}"')
        dss.Text.Command('calcvoltagebases')
        for command in edits:
            dss.Text.Command(command)
        if kw:
            dss.Circuit.SetActiveBus(bus)
            nodes = [n for n in dss.Bus.Nodes() if 1 <= n <= 3]
            terminal = bus + ''.join(f'.{n}' for n in nodes)
            if len(nodes) == 3:
                spec = f'phases=3 conn=delta kv={dss.Bus.kVBase() * math.sqrt(3)}'
            else:
                spec = f'phases=1 conn=wye kv={dss.Bus.kVBase()}'
            dss.Text.Command(f'new load.independent bus1={terminal} {spec} kw={kw} pf={pf} model=1 status=fixed vminpu=0.7 vmaxpu=1.3')
        dss.Text.Command('solve')
        assert dss.Solution.Converged()
        volts = {}
        for node, pu in zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusMagPu()):
            name, phase = node.split('.')
            if not name.startswith('sourcebus') and phase in '123':
                volts[node] = pu
        transformers = {}
        for name in dss.Transformers.AllNames():
            dss.Transformers.Name(name)
            dss.Circuit.SetActiveElement(f'transformer.{name}')
            dss.Transformers.Wdg(1)
            phases = dss.CktElement.NumPhases()
            rated = dss.Transformers.kVA() / dss.Transformers.kV() / (math.sqrt(3) if phases == 3 else 1)
            current = max(dss.CktElement.CurrentsMagAng()[:2 * phases:2])
            transformers[name] = 100 * current / rated
        lines = {}
        for name in dss.Lines.AllNames():
            dss.Lines.Name(name)
            dss.Circuit.SetActiveElement(f'line.{name}')
            phases, conductors = dss.CktElement.NumPhases(), dss.CktElement.NumConductors()
            mags = dss.CktElement.CurrentsMagAng()[::2]
            current = max(mags[:phases] + mags[conductors:conductors + phases])
            lines[name] = 100 * current / dss.Lines.NormAmps()
        return volts, transformers, lines
    finally:
        os.chdir(cwd)


def study(folder, **inputs):
    """Create the example study and run it with changed inputs."""
    path = Path(folder, 'study')
    assert model.new(path)
    values = json.loads(Path(path, 'allInputData.json').read_text())
    values.update(inputs)
    return model.work(str(path), values), path


class DistributionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.out, cls.path = study(cls.folder.name, runTransmission='no')
        cls.result = cls.out['distribution']

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def test_bisection_limit_is_bracketed_by_independent_power_flows(self):
        result = self.result
        self.assertEqual(result['binding']['check'], 'Transformer')
        self.assertEqual(result['binding']['element'], 'reg3')
        limit, fail = result['limitMW'], result['failMW']
        self.assertGreater(limit, 0.1)
        self.assertLessEqual(fail - limit, result['resolutionMW'] + 1e-12)
        epsilon = result['resolutionMW']
        # The same violations exist with no added load: regulator output overvoltage and the 500 kVA transformer.
        base_volts, base_xfmr, _ = ieee13()
        self.assertGreater(max(base_volts[f'rg60.{p}'] for p in '123'), 1.05)
        self.assertGreater(base_xfmr['xfm1'], 100)
        self.assertEqual({(v['check'], v['element']) for v in result['preexisting']}, {('Overvoltage', 'rg60'), ('Transformer', 'xfm1')})
        for mw in (limit - epsilon, limit):
            volts, transformers, _ = ieee13(1000 * mw)
            with self.subTest(mw=mw):
                self.assertLessEqual(transformers['reg3'], 100)
                self.assertTrue(all(pct <= 100 for name, pct in transformers.items() if name != 'xfm1'))
                self.assertTrue(all(.95 <= pu <= 1.05 for node, pu in volts.items() if not node.startswith('rg60')))
        volts, transformers, _ = ieee13(1000 * fail)
        self.assertGreater(transformers['reg3'], 100)
        self.assertAlmostEqual(transformers['reg3'], result['binding']['value'], delta=0.01)
        # One resolution step above the limit, the independent power flow overloads the same regulator.
        _, transformers, _ = ieee13(1000 * (limit + epsilon))
        self.assertGreater(transformers['reg3'], 100)

    def test_requested_load_and_summary(self):
        self.assertFalse(self.result['requestedPasses'])
        self.assertFalse(self.out['fits'])
        row = self.out['summary'][0]
        self.assertEqual((row['screen'], row['fits']), ('Distribution', False))
        self.assertIn('reg3', row['binding'])
        self.assertEqual(self.result['connection'], 'delta')
        self.assertEqual(self.result['phases'], 3)
        self.assertTrue(self.result['unratedLines'])
        margins = [r for r in self.result['sweep'] if r['passed']]
        self.assertTrue(all(r['voltageMargin'] >= 0 and r['thermalMargin'] >= 0 for r in margins))
        # The saved results are strict JSON: no infinite or missing numbers.
        json.dumps(self.out, allow_nan=False)

    def test_page_lists_violations_at_the_requested_size(self):
        requested = [(v['check'], v['element']) for v in self.result['requestedViolations']]
        self.assertIn(('Transformer', 'reg3'), requested)
        Path(self.path, 'allOutputData.json').write_text(json.dumps(self.out))
        page = lifecycle.renderTemplate(str(self.path))
        self.assertIn('New violations at the requested 1.000 MW', page)
        self.assertIn('the first size above the limit', page)
        self.assertIn('id="distributionChart"', page)
        # The search does not test every size, so the page does not call the limit the largest load without a violation.
        self.assertIn('Limit: a size with no new violation', page)
        self.assertIn('It does not test every size, and regulator tap steps can make other sizes below the limit fail.', page)
        self.assertNotIn('Largest load without a new violation', page)
        self.assertNotIn('the largest load that adds no voltage or thermal violation', page)

    def test_bus_results_use_the_map_coloring_format(self):
        lines = Path(self.path, 'largeLoadBuses.csv').read_text().splitlines()
        self.assertEqual(lines[0], 'bus,minimum voltage at limit (pu),maximum voltage at limit (pu)')
        rows = {line.split(',')[0]: line.split(',')[1:] for line in lines[1:]}
        self.assertIn('675', rows)
        self.assertNotIn('sourcebus', rows)
        volts, _, _ = ieee13(1000 * self.result['limitMW'])
        self.assertAlmostEqual(float(rows['675'][0]), min(volts[f'675.{p}'] for p in '123'), places=4)
        self.assertIn('largeLoadBuses.csv', self.out['busMap'])
        self.assertIn('colorOnLoadColumnIndex', self.out['busMap'])

    def test_bus_results_keep_the_feeders_capitalization(self):
        # OpenDSS lowercases bus names, but the circuit editor's Color circuit matches the feeder's names exactly.
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'study')
            assert model.new(path)
            feeder = Path(path, 'ieee13.omd')
            feeder.write_text(feeder.read_text().replace('"675"', '"Bus675"'))
            values = dict(json.loads(Path(path, 'allInputData.json').read_text()), runTransmission='no', candidateBus='Bus675')
            out = model.work(str(path), values)
            lines = Path(path, 'largeLoadBuses.csv').read_text().splitlines()
        self.assertAlmostEqual(out['distribution']['limitMW'], self.result['limitMW'])
        self.assertIn('Bus675', [line.split(',')[0] for line in lines])
        self.assertNotIn('bus675', [line.split(',')[0] for line in lines])
        self.assertIn('Bus675,', out['busMap'])

    def test_requested_size_between_the_limit_and_the_first_failing_size(self):
        # The search did not test sizes between the limit and the first failing size, so the requested size's own
        # power flow decides. Here it passes (confirmed independently), so it fits and nothing contradicts the search.
        requested = self.result['limitMW'] + (self.result['failMW'] - self.result['limitMW']) / 4
        _, transformers, _ = ieee13(1000 * requested)
        self.assertLessEqual(transformers['reg3'], 100)
        with tempfile.TemporaryDirectory() as folder:
            out, _ = study(folder, runTransmission='no', requestedMW=repr(requested))
        result = out['distribution']
        self.assertEqual((result['limitMW'], result['failMW']), (self.result['limitMW'], self.result['failMW']))
        self.assertEqual((result['requestedPasses'], result['fits'], result['nonMonotonic']), (True, True, False))
        self.assertTrue(out['fits'])
        # Only a result on the wrong side of the bracket contradicts it.
        high = dict(mw=2.0)
        self.assertEqual(model._requestedFits(1.5, True, 1.0, high), (True, False))
        self.assertEqual(model._requestedFits(1.5, False, 1.0, high), (False, False))
        self.assertEqual(model._requestedFits(2.5, True, 1.0, high), (False, True))
        self.assertEqual(model._requestedFits(0.5, False, 1.0, high), (False, True))
        self.assertEqual(model._requestedFits(0.5, True, 1.0, None), (True, False))

    def test_voltage_binding_at_a_single_phase_bus(self):
        with tempfile.TemporaryDirectory() as folder:
            out, _ = study(folder, runTransmission='no', candidateBus='611', requestedMW='0.05', maxTestMW='1')
        result = out['distribution']
        self.assertEqual((result['binding']['check'], result['binding']['element']), ('Undervoltage', '611'))
        self.assertEqual((result['phases'], result['connection']), (1, 'wye'))
        self.assertTrue(result['fits'])
        epsilon = result['resolutionMW']
        for mw in (result['limitMW'] - epsilon, result['limitMW']):
            with self.subTest(mw=mw):
                self.assertGreaterEqual(ieee13(1000 * mw, bus='611')[0]['611.3'], 0.95)
        for mw in (result['failMW'], result['limitMW'] + epsilon):
            with self.subTest(mw=mw):
                self.assertLess(ieee13(1000 * mw, bus='611')[0]['611.3'], 0.95)

    def test_line_ampacity_binding(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'study')
            assert model.new(path)
            feeder = Path(path, 'ieee13.omd')
            omd = json.loads(feeder.read_text())
            for row in omd['tree'].values():
                if row.get('object') == 'linecode' and row.get('name') == 'mtx606':
                    row['normamps'] = '240'
            feeder.write_text(json.dumps(omd))
            values = json.loads(Path(path, 'allInputData.json').read_text())
            values['runTransmission'] = 'no'
            result = model.work(str(path), values)['distribution']
        self.assertEqual(result['ratedLines'], ['692675'])
        self.assertEqual((result['binding']['check'], result['binding']['element']), ('Line', '692675'))
        edit = ['edit line.692675 normamps=240']
        # The line first overloads near 0.225 MW. A reg1 tap step near 0.234 MW lowers its current below the rating
        # again for a few kW, so plain bisection reported about 0.234 MW, where 0.231 MW overloads the line.
        epsilon = result['resolutionMW']
        self.assertLess(result['limitMW'], 0.2265)
        for mw in (result['limitMW'] - epsilon, result['limitMW']):
            with self.subTest(mw=mw):
                self.assertLessEqual(ieee13(1000 * mw, edits=edit)[2]['692675'], 100)
        for mw in (result['failMW'], result['limitMW'] + epsilon):
            with self.subTest(mw=mw):
                self.assertGreater(ieee13(1000 * mw, edits=edit)[2]['692675'], 100)

    def test_every_primary_bus_and_hourly_shape(self):
        original = model._Feeder.connection
        def connection(feeder, name):
            # One bus that cannot be screened must not stop the others.
            if name == '646':
                raise ValueError('Bus "646" has no energized phase or no voltage base.')
            return original(feeder, name)
        with tempfile.TemporaryDirectory() as folder, patch.object(model._Feeder, 'connection', connection):
            out, path = study(folder, runTransmission='no', screenAllBuses='yes', loadShape='hourly')
            lines = Path(path, 'largeLoadBuses.csv').read_text().splitlines()
        result = out['distribution']
        buses = {row['bus']: row for row in result['allBuses']}
        self.assertNotIn('634', buses)  # 480 V
        self.assertNotIn('sourcebus', buses)  # 115 kV
        self.assertAlmostEqual(buses['675']['limitMW'], result['limitMW'], delta=result['resolutionMW'])
        self.assertEqual((buses['646']['limitMW'], buses['646']['binding']), (None, 'Not screened: Bus "646" has no energized phase or no voltage base.'))
        self.assertGreater(buses['645']['limitMW'], 0)
        self.assertTrue(lines[0].endswith(',load limit (MW)'))
        self.assertTrue(next(line for line in lines if line.startswith('646,')).endswith(','))
        # The example facility curtails to 75% in the feeder's highest hours. Two hours are on the frontier.
        self.assertEqual([(h['feeder'], h['facility']) for h in result['hours']][0], (1.0, 0.75))
        self.assertEqual(len(result['hours']), 2)
        self.assertEqual((result['hoursChecked'], result['frontierHours'], result['hoursDominated'], result['hoursMerged']), (2, 2, 8758, 0))
        self.assertAlmostEqual(result['limitMW'] * 0.75, self.result['limitMW'], delta=2 * self.result['resolutionMW'])

    def test_shape_that_sheds_at_the_feeder_peak_checks_at_most_50_points(self):
        # A flexible load that sheds as feeder load rises, from full load at the feeder minimum to half load at its peak, with
        # the example's feeder column. Written to six decimals, 8,633 of the 8,760 hours are on the frontier. Checking every one
        # of them took 17 to 20 minutes on this feeder and found a limit of 0.81640625 MW, in a full run before the bound.
        feeder = [float(row['feeder']) for row in csv.DictReader(EXAMPLE_SHAPE.open())]
        low, high = min(feeder), max(feeder)
        text = 'facility,feeder\n' + ''.join(f'{1 - 0.5 * (f - low) / (high - low):.6f},{f}\n' for f in feeder)
        solves, sizes = [], []
        solve, trial = model._Feeder.solve, model._distributionTrial
        def counted_solve(feeder, *args):
            solves.append(args)
            # Fail at once, not after many minutes, when the no-load pass covers more than 50 load points.
            self.assertTrue(sizes or len(solves) <= 50, 'more than 50 load points checked')
            return solve(feeder, *args)
        def counted_trial(feeder, connection, settings, hours, existing, mw):
            self.assertLessEqual(len(hours), 50)
            sizes.append(mw)
            return trial(feeder, connection, settings, hours, existing, mw)
        with tempfile.TemporaryDirectory() as folder, patch.object(model._Feeder, 'solve', counted_solve), \
                patch.object(model, '_distributionTrial', counted_trial):
            path = Path(folder, 'study')
            assert model.new(path)
            values = json.loads(Path(path, 'allInputData.json').read_text())
            Path(path, values['loadShapeDataFileName']).write_text(text)
            values.update(loadShape='hourly', runTransmission='no')
            out = model.work(str(path), values)
            result = out['distribution']
            Path(path, 'allOutputData.json').write_text(json.dumps(out))
            page = lifecycle.renderTemplate(str(path))
            # A result saved before the bound, without its counts, still renders.
            old = copy.deepcopy(out)
            for key in ('hoursChecked', 'frontierHours', 'hoursDominated', 'hoursMerged', 'mergedPoints', 'mergeExcess', 'maxHoursChecked'):
                del old['distribution'][key]
            for row in old['distribution']['hours']:
                del row['covers']
            Path(path, 'allOutputData.json').write_text(json.dumps(old))
            oldPage = lifecycle.renderTemplate(str(path))
        # Each size solves each checked point once, plus one no-load pass: at most 50 solves per size.
        self.assertEqual((result['frontierHours'], result['hoursDominated']), (8633, 127))
        self.assertLessEqual(result['hoursChecked'], 50)
        self.assertEqual(len(result['hours']), result['hoursChecked'])
        self.assertEqual(len(solves), result['hoursChecked'] * (len(sizes) + 1))
        self.assertEqual(len(sizes), len(result['sweep']) + 1)
        self.assertEqual(result['hoursMerged'] + result['hoursChecked'] - result['mergedPoints'], 8633)
        self.assertEqual(sum(row['covers'] for row in result['hours']), 8633)
        # The feeder peak hour and the facility peak hour are checked as they are.
        self.assertEqual((result['hours'][0]['feeder'], result['hours'][0]['facility'], result['hours'][0]['covers']), (1.0, 0.5, 1))
        self.assertEqual((result['hours'][-1]['facility'], result['hours'][-1]['covers']), (1.0, 1))
        self.assertGreater(result['mergeExcess'], 0)
        self.assertLess(result['mergeExcess'], 0.02)
        # Merging checks points at or above the hours they stand for, so the limit is no higher than the full frontier's,
        # and close to it.
        self.assertLessEqual(result['limitMW'], 0.81640625)
        self.assertGreater(result['limitMW'], 0.97 * 0.81640625)
        json.dumps(out, allow_nan=False)
        # At the requested 1 MW, violations found at merged points carry the number of frontier hours the point stands for.
        covers = {row['hour']: row['covers'] for row in result['hours']}
        found = next(v for v in result['requestedViolations'] if v.get('merged'))
        self.assertEqual(found['merged'], covers[found['hour']])
        self.assertIn(f"at the merged point for hour {found['hour']} and {found['merged'] - 1} other frontier hours", model._violationText(found))
        self.assertIn('The frontier has 8633 hours, more than the 50 load points', page)
        self.assertIn('labeled by the hour in its run with the highest feeder load', page)
        self.assertIn('Regulator taps and switched capacitors break this', page)
        self.assertIn('Load points checked at each size', page)
        self.assertIn('Distribution screen', oldPage)
        self.assertNotIn('The frontier has', oldPage)

    def test_frontier_of_at_most_50_hours_is_checked_as_it_is(self):
        rows = [(1 + i, 100 - i) for i in range(50)] + [(1, 1)] * 10
        shape = model._readShape('facility,feeder\n' + '\n'.join(f'{f},{m}' for f, m in rows))
        self.assertEqual(len(shape['hours']), 50)
        self.assertEqual(shape['covers'], [[hour] for hour in range(1, 51)])
        self.assertEqual((shape['frontier'], shape['excess']), (50, 0.0))
        # One more frontier hour merges the hours between the two ends, which stay as they are.
        rows = [(1 + i, 100 - i) for i in range(51)]
        shape = model._readShape('facility,feeder\n' + '\n'.join(f'{f},{m}' for f, m in rows))
        self.assertLessEqual(len(shape['hours']), 50)
        self.assertEqual((shape['hours'][0], shape['hours'][-1]), ((1.0, 1 / 51, 1), (50 / 100, 1.0, 51)))
        self.assertEqual(sum(map(len, shape['covers'])), 51)

    def test_merged_points_cover_every_hour_from_at_or_above(self):
        # Facility load falls as feeder load rises, so every hour is on the frontier.
        feeder = np.random.default_rng(1).uniform(0.3, 1, 8760)
        facility = 1 - 0.5 * (feeder - 0.3) / 0.7
        shape = model._readShape('facility,feeder\n' + ''.join(f'{f!r},{m!r}\n' for f, m in zip(facility.tolist(), feeder.tolist())))
        self.assertLessEqual(len(shape['hours']), 50)
        self.assertEqual(shape['frontier'], 8760)
        table = np.column_stack([feeder / feeder.max(), facility / facility.max()])
        points = np.array([(m, f) for m, f, _ in shape['hours']])
        # Every hour has a checked point at or above it in both loads, at most the stated excess above it.
        above = (points[None, :, 0] >= table[:, None, 0]) & (points[None, :, 1] >= table[:, None, 1])
        self.assertTrue(above.any(axis=1).all())
        excess = np.where(above, np.maximum(points[None, :, 0] - table[:, None, 0], points[None, :, 1] - table[:, None, 1]), np.inf)
        self.assertLessEqual(excess.min(axis=1).max(), shape['excess'] + 1e-12)
        self.assertLess(shape['excess'], 0.03)
        # The two peak hours are checked as they are, and each frontier hour is in exactly one point.
        peakFeeder, peakFacility = int(feeder.argmax()), int(facility.argmax())
        self.assertEqual(shape['hours'][0], (1.0, table[peakFeeder, 1], peakFeeder + 1))
        self.assertEqual(shape['hours'][-1], (table[peakFacility, 0], 1.0, peakFacility + 1))
        self.assertEqual(sorted(hour for covered in shape['covers'] for hour in covered), list(range(1, 8761)))
        # A violation at a merged point names the merged point, not only its label hour. The run's other hours are not the
        # hours that follow the label: they can fall anywhere in the year, so the text must not read as a range of hours.
        run = next(covered for covered in shape['covers'] if len(covered) > 2)
        self.assertNotEqual(sorted(run), list(range(run[0], run[0] + len(run))))
        violation = dict(check='Transformer', element='reg3', value=100.2, limit=100.0, hour=17, merged=12)
        self.assertEqual(model._violationText(violation), 'Transformer reg3: 100.20% of rating at the merged point for hour 17 and 11 other frontier hours')

    def test_hours_not_checked_can_fail_at_the_limit_found(self):
        # The limit the page and the docs state, with the docs' two examples at bus 611, where regulator reg3's taps break
        # the assumption that more load is worse. With the example file, hour 4864 is off the frontier but is undervoltage
        # at the frontier's limit of 0.140625 MW (checking every hour gives 0.1171875 MW, in about 20 minutes). With the shape that sheds at the feeder peak, the merged point for hour
        # 4769 has more feeder and facility load than that hour, but at the merged limit of 0.1953125 MW it moves reg3 up
        # one tap and passes, while hour 4769 is undervoltage.
        rows = list(csv.DictReader(EXAMPLE_SHAPE.open()))
        feeder = [float(row['feeder']) for row in rows]
        low, high = min(feeder), max(feeder)
        example = [float(row['facility']) for row in rows]
        self.assertNotIn(4864, [hour for _, _, hour in model._readShape(EXAMPLE_SHAPE.read_text())['hours']])
        shedding = [float(f'{1 - 0.5 * (f - low) / (high - low):.6f}') for f in feeder]
        shape = model._readShape('facility,feeder\n' + ''.join(f'{a:.6f},{f}\n' for a, f in zip(shedding, feeder)))
        point, covered = next((point, covered) for point, covered in zip(shape['hours'], shape['covers']) if 4769 in covered)
        hour = (feeder[4768] / high, shedding[4768] / max(shedding))
        self.assertGreater(len(covered), 1)
        self.assertTrue(point[0] >= hour[0] and point[1] >= hour[1])
        cases = dict(offFrontier=(0.140625, feeder[4863] / high, example[4863] / max(example)),
            point=(0.1953125, point[0], point[1]), hour=(0.1953125, *hour))
        cwd = os.getcwd()
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder, 'study')
                assert model.new(path)
                values = json.loads(Path(path, 'allInputData.json').read_text())
                _, _, commands, tree = model._feederPaths(str(path), values)
                circuit = model._Feeder(commands, tree, 0.95, 1.05, str(path))
                connection = circuit.connection('611')
                found = {}
                for name, (mw, multiplier, share) in cases.items():
                    measured = circuit.solve(connection, 1000 * mw * share, 0.95, multiplier)
                    # The feeder solves in its own OpenDSS engine, so read the tap there.
                    circuit.ctx.RegControls.Name('reg3')
                    found[name] = (('Undervoltage', '611') in circuit.violations(measured), circuit.ctx.RegControls.TapNumber())
        finally:
            os.chdir(cwd)
        self.assertTrue(found['offFrontier'][0])
        self.assertFalse(found['point'][0])
        self.assertTrue(found['hour'][0])
        self.assertEqual(found['point'][1], found['hour'][1] + 1)

    def test_facility_column_alone_checks_its_peak_at_the_feeder_peak(self):
        shape = model._readShape('facility\n' + '\n'.join(['0.5'] * 23 + ['2']))
        self.assertEqual(shape['hours'], [(1.0, 1.0, 24)])
        self.assertFalse(shape['hasFeeder'])

    def test_shape_frontier(self):
        rows = [(1, 10), (3, 9), (5, 8), (4, 4), (2, 8)] + [(1, 1)] * 19
        shape = model._readShape('hour,facility,feeder\n' + '\n'.join(f'{i},{f},{m}' for i, (f, m) in enumerate(rows)))
        # Hours 4 and 5 are dominated: hour 3 has at least as much feeder load and more facility load.
        self.assertEqual(shape['hours'], [(1.0, 0.2, 1), (0.9, 0.6, 2), (0.8, 1.0, 3)])

    def test_violations_already_present_are_reported_not_screened(self):
        class Feeder:
            minVoltage, maxVoltage = 0.95, 1.05
            violations = model._Feeder.violations
            def solve(self, connection, kw, pf, multiplier):
                # With no added load, bus x is at 0.94 pu at the feeder peak and 0.96 pu at half load. Bus y is at 0.97 pu.
                low = {1.0: 0.94, 0.5: 0.96}[multiplier] - kw * 1e-4
                return dict(voltages={'x': (low, low + 0.01), 'y': (0.97 - kw * 1e-4, 0.98)}, lines={}, transformers={})
        hours = [(1.0, 1.0, 1), (0.5, 1.0, 2)]
        existing = {('Undervoltage', 'x')}
        # Bus x stays out of the screen in both hours. Bus y sets the result.
        passing = model._distributionTrial(Feeder(), None, dict(powerFactor=0.95), hours, existing, 0.15)
        self.assertTrue(passing['passed'])
        self.assertAlmostEqual(passing['voltageMargin'], 0.5)
        self.assertAlmostEqual(passing['buses']['x'][0], 0.925)
        failing = model._distributionTrial(Feeder(), None, dict(powerFactor=0.95), hours, existing, 0.25)
        self.assertEqual([(v['check'], v['element']) for v in failing['violations']], [('Undervoltage', 'y')] * 2)
        self.assertAlmostEqual(failing['violations'][0]['value'], 0.945)

    def test_unsolved_trial_fails_and_stays_valid_json(self):
        class Feeder:
            minVoltage, maxVoltage = 0.95, 1.05
            violations = model._Feeder.violations
            def solve(self, connection, kw, pf, multiplier):
                return None if kw else dict(voltages={'x': (1.0, 1.0)}, lines={}, transformers={})
        result = model._distributionTrial(Feeder(), None, dict(powerFactor=0.95), [(1.0, 1.0, None)], set(), 1)
        self.assertFalse(result['passed'])
        self.assertEqual(result['violations'][0]['check'], 'Power flow')
        self.assertEqual(model._violationText(result['violations'][0]), 'OpenDSS power flow did not converge')
        json.dumps(result, allow_nan=False)

    def test_shape_errors(self):
        for text, message in [('', 'empty'), ('load\n1', 'facility column'), ('facility\n' + '1\n' * 10, '24 to 8784'),
                ('facility\n-1\n' + '1\n' * 30, 'negative'), ('facility,feeder\n' + '1,x\n' * 30, 'number'),
                ('facility\n' + '0\n' * 30, 'positive')]:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                model._readShape(text)


def case_with_load(mw, bus=7):
    """The case9 example as PYPOWER arrays with load added at one MATPOWER bus."""
    ppc = network.netToPpc(network.parse(str(CASE9)))
    ppc['bus'][ppc['bus'][:, BUS_I] == bus, PD] += mw
    return ppc


def outage_loadings(ppc, solved):
    """Branch loading after each single branch outage, at the base dispatch, from PYPOWER's DC power flow directly.
    Returns {(outage index, branch index): percent of rateA}, skipping outages that split the network."""
    options = ppoption(VERBOSE=0, OUT_ALL=0)
    loadings = {}
    for k in range(len(ppc['branch'])):
        graph = nx.MultiGraph()
        graph.add_nodes_from(int(b) for b in ppc['bus'][:, BUS_I])
        graph.add_edges_from((int(r[F_BUS]), int(r[T_BUS])) for i, r in enumerate(ppc['branch']) if i != k)
        if not nx.is_connected(graph):
            continue
        trial = copy.deepcopy(ppc)
        trial['branch'][k, BR_STATUS] = 0
        trial['gen'][:, PG] = solved['gen'][:, PG]
        result, success = rundcpf(trial, options)
        assert success
        for i, row in enumerate(result['branch']):
            if i != k:
                loadings[(k, i)] = 100 * abs(row[PF]) / row[RATE_A]
    return loadings


class TransmissionTests(unittest.TestCase):
    def test_dc_power_flow_n1_limit_is_bracketed_by_independent_power_flows(self):
        with tempfile.TemporaryDirectory() as folder:
            out, _ = study(folder, runDistribution='no')
        result = out['transmission']
        # Opening branch 6 (7-8) overloads branch 5 (6-7).
        self.assertEqual(result['binding']['outage'], '6')
        self.assertEqual(result['binding']['branches'], ['5'])
        self.assertLessEqual(result['failMW'] - result['limitMW'], result['resolutionMW'] + 1e-12)
        self.assertEqual(result['islanding'], ['1', '4', '7'])
        options = ppoption(VERBOSE=0, OUT_ALL=0)
        for mw in (result['limitMW'] - result['resolutionMW'], result['limitMW']):
            ppc = case_with_load(mw)
            solved, _ = rundcpf(ppc, options)
            with self.subTest(mw=mw):
                self.assertTrue(all(abs(r[PF]) <= r[RATE_A] for r in solved['branch']))
                self.assertLessEqual(max(outage_loadings(ppc, solved).values()), 100 + 1e-6)
        for mw in (result['failMW'], result['limitMW'] + result['resolutionMW']):
            ppc = case_with_load(mw)
            solved, _ = rundcpf(ppc, options)
            with self.subTest(mw=mw):
                self.assertGreater(outage_loadings(ppc, solved)[(5, 4)], 100)
        self.assertTrue(out['fits'])
        self.assertEqual(out['summary'][0]['screen'], 'Transmission N-1')

    def test_requested_load_above_the_limit_lists_post_contingency_overloads(self):
        with tempfile.TemporaryDirectory() as folder:
            out, path = study(folder, runDistribution='no', requestedMW='60')
            Path(path, 'allOutputData.json').write_text(json.dumps(out))
            page = lifecycle.renderTemplate(str(path))
        result = out['transmission']
        self.assertFalse(result['requestedPasses'])
        self.assertFalse(out['fits'])
        overloads = {(v['outage'], tuple(v['branches'])) for v in result['requestedViolations']}
        self.assertIn(('6', ('5',)), overloads)
        # The independent power flow agrees: at 60 MW, opening branch 6 overloads branch 5.
        ppc = case_with_load(60)
        solved, _ = rundcpf(ppc, ppoption(VERBOSE=0, OUT_ALL=0))
        self.assertGreater(outage_loadings(ppc, solved)[(5, 4)], 100)
        self.assertIn('New post-contingency overloads at the requested 60.000 MW', page)
        self.assertIn('Outage of branch 6 (7–8) overloads branch 5 (6–7)', page)
        self.assertIn('Limit: a size with no new overload', page)
        self.assertNotIn('Largest load before a new overload', page)
        self.assertNotIn('Bisection finds the largest load', page)
        json.dumps(out, allow_nan=False)

    def test_dc_optimal_flow_overloads_can_clear_as_the_load_grows(self):
        # case9 with linear costs (bus 3's generator cheapest, then bus 1's), no generator minimums and branch 3 (5-6) rated
        # 60 MW. With load at bus 5, optimal flow overloads branch 3 after the outage of branch 9 (9-4) from about 64 MW, and
        # redispatch clears it again at about 100 MW. Sizes 50 MW apart miss that window, so the limit lies above a size that
        # fails: the page cannot call the limit the largest load before an overload, and it warns.
        omt = json.loads(Path(CASE9.parent, 'case9.omt').read_text())
        for key, cost in zip(['1', '2', '3'], [20, 30, 10]):
            omt['gen'][key].update(gencost=f'2 0 0 2 {cost} 0', Pmin='0')
        omt['branch']['3']['rateA'] = '60'
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'study')
            assert model.new(path)
            Path(path, 'input_transmissionCase.m').write_text(json.dumps(omt))
            values = dict(json.loads(Path(path, 'allInputData.json').read_text()), runDistribution='no', requestedMW='80',
                transmissionBus='5', transmissionDispatch='DC-OPF-N1', transmissionMaxTestMW='600')
            out = model.work(str(path), values)
            Path(path, 'allOutputData.json').write_text(json.dumps(out))
            page = lifecycle.renderTemplate(str(path))
        result = out['transmission']
        self.assertGreater(result['limitMW'], 100)
        self.assertFalse(result['requestedPasses'])
        self.assertTrue(result['nonMonotonic'])
        self.assertIn(('9', ['3']), [(v['outage'], v['branches']) for v in result['requestedViolations']])
        self.assertIn('Redispatch makes overloads come and go as the load grows', page)
        self.assertIn('With DC optimal power flow, redispatch can make an overload appear and clear again', page)
        # PYPOWER's DC optimal power flow and outage power flows agree: 80 MW fails and the limit passes. The .omt file
        # lists generators and branches out of number order, and the arrays follow its order.
        ppc = network.netToPpc(omt)
        ppc['gencost'] = np.array([[float(x) for x in g['gencost'].split()] for g in omt['gen'].values()])
        options = ppoption(VERBOSE=0, OUT_ALL=0, OPF_ALG_DC=200)
        loadings = {}
        for mw in (0, 80, result['limitMW']):
            trial = copy.deepcopy(ppc)
            trial['bus'][trial['bus'][:, BUS_I] == 5, PD] += mw
            solved = rundcopf(trial, options)
            self.assertTrue(solved['success'])
            loadings[mw] = outage_loadings(trial, solved)
        new = {mw: {k for k, v in found.items() if v > 100 + 1e-4 and loadings[0][k] <= 100 + 1e-4} for mw, found in loadings.items()}
        keys = list(omt['branch'])
        self.assertIn((keys.index('9'), keys.index('3')), new[80])
        self.assertEqual(new[result['limitMW']], set())
        # With DC power flow, every flow changes in proportion to the added load: once a size fails, every larger one fails.
        bus = next(key for key, row in omt['bus'].items() if float(row['bus_i']) == 5)
        existing = {v['key'] for v in model._transmissionTrial(omt, bus, 'DC-N1', 0)['violations']}
        failed = [any(v['key'] not in existing for v in model._transmissionTrial(omt, bus, 'DC-N1', mw)['violations'])
            for mw in range(0, 301, 3)]
        self.assertTrue(any(failed))
        self.assertEqual(failed, sorted(failed))

    def test_an_overload_with_all_branches_in_service_binds_before_the_same_overload_after_outages(self):
        # Bus 4 is fed from the slack generator over radial branch 1 (1-4), whose flow is the same in every outage.
        with tempfile.TemporaryDirectory() as folder:
            out, _ = study(folder, runDistribution='no', transmissionBus='4')
        result = out['transmission']
        self.assertEqual((result['binding']['outage'], result['binding']['branches']), (None, ['1']))
        self.assertRegex(result['bindingText'], r'^Branch 1 \(1–4\) at 100\.0[1-9]\d*% of rateA with all branches in service$')
        options = ppoption(VERBOSE=0, OUT_ALL=0)
        below, _ = rundcpf(case_with_load(result['limitMW'], bus=4), options)
        above, _ = rundcpf(case_with_load(result['failMW'], bus=4), options)
        self.assertLessEqual(abs(below['branch'][0, PF]), below['branch'][0, RATE_A])
        self.assertGreater(abs(above['branch'][0, PF]), above['branch'][0, RATE_A])

    def test_values_just_past_a_limit_do_not_print_as_the_limit(self):
        text = model._violationText(dict(check='Overvoltage', element='675', value=1.050004, limit=1.05))
        self.assertEqual(text, 'Overvoltage at bus 675: 1.050004 pu (limit 1.05 pu)')
        self.assertEqual(model._violationText(dict(check='Undervoltage', element='611', value=0.94981, limit=0.95)),
            'Undervoltage at bus 611: 0.9498 pu (limit 0.95 pu)')
        self.assertEqual(model._violationText(dict(check='Line', element='a', value=100.004, limit=100.0, hour=7)),
            'Line a: 100.004% of rating in hour 7')

    def test_unrated_branches_are_counted_and_a_case_with_none_is_refused(self):
        # MATPOWER reads a rateA of 0 as unlimited. Branch 6 (7-8) unrated: the screen still runs and says so.
        omt = json.loads(Path(CASE9.parent, 'case9.omt').read_text())
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'study')
            assert model.new(path)
            values = dict(json.loads(Path(path, 'allInputData.json').read_text()), runDistribution='no')
            omt['branch']['6']['rateA'] = '0'
            Path(path, 'input_transmissionCase.m').write_text(json.dumps(omt))
            result = model.work(str(path), values)['transmission']
            self.assertEqual((result['unratedBranches'], result['inServiceBranches']), (1, 9))
            Path(path, 'allOutputData.json').write_text(json.dumps({'transmission': result, 'requestedMW': 1, 'summary': []}))
            self.assertIn('1 of 9 in-service branches have no rateA rating', lifecycle.renderTemplate(str(path)))
            # With no rating anywhere, nothing could overload: refuse rather than report that the load fits.
            for row in omt['branch'].values():
                row['rateA'] = '0'
            Path(path, 'input_transmissionCase.m').write_text(json.dumps(omt))
            with self.assertRaisesRegex(ValueError, 'No in-service branch in the transmission case has a rateA rating'):
                model.work(str(path), values)

    def test_dc_optimal_flow_limit_is_bracketed_by_independent_optimal_flows(self):
        with tempfile.TemporaryDirectory() as folder:
            out, _ = study(folder, runDistribution='no', transmissionBus='5', transmissionDispatch='DC-OPF-N1')
        result = out['transmission']
        parsed = network.parse(str(CASE9))
        costs = np.array([[float(x) for x in g['gencost'].split()] for g in parsed['gen'].values()])
        options = ppoption(VERBOSE=0, OUT_ALL=0, OPF_ALG_DC=200)
        def worst(mw):
            ppc = dict(case_with_load(mw, bus=5), gencost=costs)
            solved = rundcopf(ppc, options)
            self.assertTrue(solved['success'])
            return outage_loadings(ppc, solved)
        epsilon = result['resolutionMW']
        for mw in (result['limitMW'] - epsilon, result['limitMW']):
            with self.subTest(mw=mw):
                self.assertLessEqual(max(worst(mw).values()), 100 + 1e-4)
        outage, branch = int(result['binding']['outage']) - 1, int(result['binding']['branches'][0]) - 1
        for mw in (result['failMW'], result['limitMW'] + epsilon):
            with self.subTest(mw=mw):
                self.assertIn((outage, branch), {k for k, v in worst(mw).items() if v > 100 + 1e-4})


class InputTests(unittest.TestCase):
    def test_invalid_bus_names_give_clear_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'study')
            assert model.new(path)
            values = json.loads(Path(path, 'allInputData.json').read_text())
            cases = [
                (dict(candidateBus='nosuchbus', runTransmission='no'), r'Bus "nosuchbus" is not in the feeder\. Feeder buses: 611, 632'),
                (dict(candidateBus='675.1.2.3', runTransmission='no'), 'without phase numbers'),
                (dict(candidateBus='675 kw=1', runTransmission='no'), 'not a valid bus name'),
                (dict(candidateBus='  ', runTransmission='no'), 'Enter the feeder bus'),
                (dict(candidateBus='sourcebus', runTransmission='no'), 'above 34.5 kV'),
                (dict(transmissionBus='99', runDistribution='no'), r'Transmission bus 99 is not in the case\. Case buses: 1, 2, 3'),
                (dict(transmissionBus='bus7', runDistribution='no'), 'whole MATPOWER bus number'),
                (dict(transmissionBus='7.5', runDistribution='no'), 'whole MATPOWER bus number'),
            ]
            for change, message in cases:
                with self.subTest(change=change), self.assertRaisesRegex(ValueError, message):
                    model.work(str(path), dict(values, **change))

    def test_other_input_errors(self):
        for change, message in [(dict(requestedMW='0'), 'greater than zero'), (dict(powerFactor='0.2'), 'magnitude'),
                (dict(maxTestMW='0.5'), 'at least the requested'), (dict(minVoltage='1.06'), 'Minimum voltage'),
                (dict(runDistribution='no', runTransmission='no'), 'or both'), (dict(transmissionDispatch='AC'), 'DC optimal'),
                (dict(loadShape='weekly'), 'flat or hourly')]:
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, message):
                model._settings(dict(model._DEFAULTS, **change))

    def test_unreadable_transmission_case(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'study')
            assert model.new(path)
            values = json.loads(Path(path, 'allInputData.json').read_text())
            for text, message in [('mpc.bus = [1 3;];', 'could not be read'), ('{"bus": []}', 'bus, gen and branch'), ('', 'Upload a transmission case')]:
                Path(path, 'input_transmissionCase.m').write_text(text)
                with self.subTest(text=text), self.assertRaisesRegex(ValueError, message):
                    model.work(str(path), dict(values, runDistribution='no'))

    def test_saved_study_without_newer_inputs_uses_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'study')
            assert model.new(path)
            # No file names either: the defaults name the files new() wrote.
            minimal = {'modelType': 'largeLoad', 'created': '2026-01-01 00:00:00'}
            Path(path, 'allInputData.json').write_text(json.dumps(minimal))
            lifecycle.runForeground(str(path))
            self.assertFalse(Path(path, 'stderr.txt').exists())
            out = json.loads(Path(path, 'allOutputData.json').read_text())
            self.assertEqual(out['requestedMW'], 1.0)
            self.assertEqual([row['screen'] for row in out['summary']], ['Distribution', 'Transmission N-1'])
            self.assertAlmostEqual(out['transmission']['limitMW'], 50, delta=out['transmission']['resolutionMW'])
            page = lifecycle.renderTemplate(str(path))
            self.assertIn('Screening summary', page)
            self.assertIn('Transformer reg3', page)
            # The hourly shape is found under its default file name too.
            Path(path, 'allInputData.json').write_text(json.dumps(dict(minimal, loadShape='hourly', runTransmission='no')))
            lifecycle.runForeground(str(path))
            self.assertFalse(Path(path, 'stderr.txt').exists())
            self.assertEqual(len(json.loads(Path(path, 'allOutputData.json').read_text())['distribution']['hours']), 2)

    def test_page_escapes_feeder_names(self):
        with tempfile.TemporaryDirectory() as folder:
            out, path = study(folder, runTransmission='no')
            out['distribution']['feeder'] = '<script>alert(1)</script>'
            Path(path, 'allOutputData.json').write_text(json.dumps(out))
            page = lifecycle.renderTemplate(str(path))
        self.assertNotIn('<script>alert(1)</script>', page)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', page)

    def test_model_tests_run_offline(self):
        def refuse(*args, **kwargs):
            raise OSError('network access is disabled in this test')
        location = Path(lifecycle._omfDir, 'data', 'Model', 'admin', 'Automated Testing of largeLoad')
        self.addCleanup(shutil.rmtree, location, True)
        with patch.object(socket.socket, 'connect', refuse), patch('socket.create_connection', refuse), \
                patch('webbrowser.open', return_value=True):
            model._tests()
        self.assertTrue(Path(location, 'allOutputData.json').is_file())


class FeederCommandTests(unittest.TestCase):
    """Only object definitions with inline data reach OpenDSS. OpenDSS's own error text, which can quote a file it
    read, stays out of the error the study page shows."""

    def run_with(self, folder, row):
        """Run the example study, distribution screen only, with one more row in its saved feeder. Return the page's
        error text and the folder outside the study that the row names."""
        other = Path(folder, 'other')
        other.mkdir()
        Path(other, 'private.txt').write_text('PRIVATE-FIRST-LINE of another study\nsecond line\n')
        path = Path(folder, 'study')
        assert model.new(path)
        feeder = Path(path, 'ieee13.omd')
        omd = json.loads(feeder.read_text())
        omd['tree'][str(max(map(int, omd['tree'])) + 1)] = json.loads(json.dumps(row).replace('OTHER', str(other)))
        feeder.write_text(json.dumps(omd))
        values = dict(json.loads(Path(path, 'allInputData.json').read_text()), runTransmission='no')
        Path(path, 'allInputData.json').write_text(json.dumps(values))
        with contextlib.redirect_stdout(io.StringIO()):
            lifecycle.heavyProcessing(str(path))
        self.assertFalse(Path(path, 'allOutputData.json').exists())
        return json.loads(Path(path, 'allInputData.json').read_text())['stderr'], other

    def test_commands_that_read_or_write_files_are_refused(self):
        for row in [{'object': '!CMD', 'name': 'redirect', 'file': 'OTHER/private.txt'},
                    {'object': '!CMD', 'name': 'compile', 'file': 'OTHER/private.txt'},
                    {'object': '!CMD', 'name': 'save', 'class': 'circuit', 'dir': 'OTHER/saved'},
                    {'object': 'loadshape', 'name': 'x', 'npts': '1', 'interval': '1', 'csvf': 'OTHER/private.txt'},
                    {'object': 'loadshape', 'name': 'x', 'npts': '1', 'interval': '1', 'mult': '[1]', 'action': 'sngsave'}]:
            with self.subTest(row=row), tempfile.TemporaryDirectory() as folder:
                error, other = self.run_with(folder, row)
                self.assertNotIn('PRIVATE', error)
                self.assertRegex(error, 'ValueError: (This snapshot study does not support|Use inline feeder data)')
                self.assertEqual(sorted(p.name for p in other.rglob('*')), ['private.txt'])
                self.assertEqual(sorted(p.name for p in Path(folder).rglob('*.sng')), [])

    def test_opendss_errors_name_the_line_without_quoting_opendss(self):
        row = {'object': 'line', 'name': 'extra', 'from': '675', 'to': 'extrabus', 'linecode': 'omfmissingcode'}
        with tempfile.TemporaryDirectory() as folder:
            error, _ = self.run_with(folder, row)
            commands = Path(folder, 'study', 'largeLoadCircuit.dss').read_text().splitlines()
        number = next(i for i, line in enumerate(commands, 1) if 'line.extra' in line)
        self.assertIn(f'ValueError: OpenDSS rejected line {number} of largeLoadCircuit.dss, new line.extra.', error)
        # OpenDSS's message quotes the value it could not find. Neither it nor a chained exception is shown.
        self.assertNotIn('omfmissingcode', error)
        self.assertNotIn('During handling', error)


if __name__ == '__main__':
    unittest.main()
