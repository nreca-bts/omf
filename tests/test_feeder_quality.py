"""Electrical equivalent, device interpolation, device tracing, multi-bus coordination, IEEE 519 checks and an
actual IEEE 37 study."""
import csv
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import numpy as np
import opendssdirect as dss

from omf.models import feederQuality as model
from omf.solvers.opendss.flexibility import circuit_commands

NEW_INPUTS = ('studyBuses', 'pccBuses', 'pccDemandA', 'spectraDataFileName', 'spectraUIDisplay')
# feederQuality.work() at commit 34c3d7320, before the multi-bus screen, on the study that commit's new() made. The file was
# written by running that commit's new() and work() from a checkout of it and keeping each voltage row's phase, volts,
# components and thd, each fault row's fault and amps, and maxDuty.
SAVED_RESULTS = Path(__file__).parent / 'fixtures' / 'feeder-quality' / 'saved-study-results.json'
# The inputs that commit's new() saved, apart from the creation time.
SAVED_INPUTS = dict(dutyKA='5', margin='20', thdLimit='5', h3='3', h5='5', h7='4', h11='1', h13='0.5', modelType='feederQuality',
    feederName1='ieee37.dss', bus='735', curveDataFileName='input_curves.csv', curveUIDisplay='input_curves.csv')


def small_feeder():
    """A 12.47 kV feeder: a recloser on the main line, then two fused laterals, one with a further bus.
    A third fuse is disabled. Curves are multiples of each device's pickup."""
    obs = [
        dict(object='circuit', name='small', basekv='12.47', pu='1.0', mvasc3='200', mvasc1='150'),
        dict(object='linecode', name='lc', nphases='3', r1='0.3', x1='0.6', r0='0.6', x0='1.8', units='mi'),
        dict(object='tcc_curve', name='fastc', npts='2', c_array='(1 100)', t_array='(0.1 0.01)'),
        dict(object='tcc_curve', name='slowc', npts='2', c_array='(1 100)', t_array='(1 0.1)'),
        dict(object='tcc_curve', name='fusec', npts='2', c_array='(1 100)', t_array='(0.5 0.02)'),
        dict(object='line', name='main', phases='3', linecode='lc', length='1', units='mi', **{'from': 'sourcebus', 'to': 'b1'}),
        dict(object='line', name='lat1', phases='3', linecode='lc', length='0.5', units='mi', **{'from': 'b1', 'to': 'b2'}),
        dict(object='line', name='lat2', phases='3', linecode='lc', length='0.5', units='mi', **{'from': 'b1', 'to': 'b3'}),
        dict(object='line', name='tail', phases='3', linecode='lc', length='0.5', units='mi', **{'from': 'b3', 'to': 'b4'}),
        dict(object='load', name='ld2', parent='b2', phases='3', kv='12.47', kw='300', pf='0.95'),
        dict(object='load', name='ld4', parent='b4', phases='3', kv='12.47', kw='200', pf='0.95'),
        dict(object='recloser', name='r1', monitoredobj='line.main', monitoredterm='1', phasefast='fastc',
            phasedelayed='slowc', phasetrip='100', numfast='1', shots='4'),
        dict(object='fuse', name='f1', monitoredobj='line.lat1', monitoredterm='1', fusecurve='fusec', ratedcurrent='50'),
        dict(object='fuse', name='f2', monitoredobj='line.lat2', monitoredterm='1', fusecurve='fusec', ratedcurrent='50'),
        dict(object='fuse', name='f3', monitoredobj='line.tail', monitoredterm='1', fusecurve='fusec', ratedcurrent='25', enabled='no'),
        {'object': '!CMD', 'name': 'set', 'voltagebases': '(12.47)'},
    ]
    buses = [dict(object='bus', name=n, longitude=str(-90 + i * .01), latitude='40')
        for i, n in enumerate(['sourcebus', 'B1', 'b2', 'b3', 'b4'])]
    return {str(i + 1): ob for i, ob in enumerate(buses + obs)}


def curve(c, t):
    return dict(name='test', source='test', points=(np.array(c, float), np.array(t, float)))


def device(kind, name, curves, **settings):
    return dict(kind=kind, name=name, curves=curves, settings=settings, problem=None)


def loglog(x, c, t):
    """Hand log-log interpolation between two curve points."""
    return t[0] * (x / c[0]) ** (math.log(t[1] / t[0]) / math.log(c[1] / c[0]))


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
        # The example adds a relay, a recloser and two fuses to IEEE 37. Bus 735 sits below all but one fuse.
        devices = {d['name']: d for d in out['devices']}
        self.assertEqual(set(devices), {'relay.feeder_head', 'recloser.r710', 'fuse.f735', 'fuse.f736'})
        self.assertEqual(devices['fuse.f735']['upstream'], 'recloser.r710')
        self.assertEqual(devices['recloser.r710']['upstream'], 'relay.feeder_head')
        self.assertTrue(all(d['problem'] is None for d in devices.values()))
        # Every device sits below the substation transformer, at the 4.8 kV base.
        self.assertEqual({round(d['kv'], 6) for d in devices.values()}, {4.8})
        buses = {r['bus']: r for r in out['busResults']}
        self.assertEqual(buses['735']['path'], ['relay.feeder_head', 'recloser.r710', 'fuse.f735'])
        self.assertEqual(buses['735']['coordination'], 'Miscoordinated')
        # The example feeder curves are the uploaded CSV, so fuse saving at 735 repeats the single-bus table.
        self.assertAlmostEqual(buses['735']['gap'], out['faults'][-1]['fastGap'], delta=.01)
        self.assertEqual(buses['736']['coordination'], 'Coordinated')
        self.assertEqual(buses['742']['coordination'], 'Single device')
        self.assertEqual(buses['799']['coordination'], 'No devices')
        # IEEE 37 is an ungrounded delta system, so phase-to-ground faults draw almost nothing.
        self.assertEqual(buses['735']['missed'], ['1–ground', '2–ground', '3–ground'])
        self.assertEqual(len(out['busResults']), 39)
        self.assertIn('Fault current and coordination by bus', html)
        self.assertIn('IEEE 519-2022 Table 2', html)
        # The 4.8 kV PCC at 735 has ISC/IL of about 89.
        self.assertIn('Table 2, ISC/IL 50 to 100', html)
        self.assertIn("allOutputData['protectionMap']", html)
        self.assertIn('output_busScreen.csv', out['protectionMap'])
        with (self.folder/'output_busScreen.csv').open() as f:
            screen = list(csv.reader(f))
        self.assertEqual(screen[0], ['bus', 'Max fault current (A)', 'Coordination', 'Voltage THD (%)'])
        self.assertEqual(len(screen), 40)
        self.assertIn(['735', '1814.9', 'Miscoordinated', str(round(buses['735']['thd'], 3))], screen)
        # The example fuses carry only the CSV's melt column, so their backup margin is slow trip minus melt, not
        # minus the CSV's clearing time as in the detail table. The guide quotes both numbers.
        with (self.folder/'output_coordination.csv').open() as f:
            (backup,) = [r for r in csv.DictReader(f) if r['bus'] == '735' and r['check'] == 'Fuse backup']
        self.assertAlmostEqual(float(backup['gap_ms']), 223.9, delta=.1)
        self.assertAlmostEqual(out['faults'][-1]['slowGap'], 184.5, delta=.1)

    def test_zero_injection_and_device_overload(self):
        args = dict(self.params, dutyKA='.25', **{f'h{k}': '0' for k in model.ORDERS})
        out = model.work(self.folder, args)
        self.assertGreater(out['maxDuty'], 100)
        self.assertLess(max(r['thd'] for r in out['voltages']), .001)

    def test_bad_bus_curve_and_ratings(self):
        for key, value in [('bus','not_a_bus'),('dutyKA',0),('curveDataFileName','../input_curves.csv'),
                           ('h7','nan'),('h3','-2'),('margin','inf'),('studyBuses','735, nowhere'),('pccBuses','nowhere'),
                           ('pccDemandA','-3'),('pccDemandA','10, 20'),('pccDemandA','ten'),
                           ('spectraDataFileName','../spectra.csv'),('spectraDataFileName','output_busScreen.csv')]:
            with self.subTest(key), self.assertRaises(ValueError):
                model.work(self.folder, dict(self.params, **{key:value}))
        path = self.folder/self.params['curveDataFileName']
        for vals in ['10,1,2,3,4\n10,1,2,3,4', '10,0,1,2,3\n20,1,2,3,4', '10,1,3,2,4\n20,1,2,3,4']:
            path.write_text(','.join(model.CURVE)+'\n'+vals)
            with self.assertRaises(ValueError):
                model.work(self.folder, self.params)

    def run_small(self, **inputs):
        (self.folder/'ieee37.dss.omd').unlink(missing_ok=True)
        (self.folder/'small.omd').write_text(json.dumps({'syntax': 'DSS', 'tree': small_feeder()}))
        return model.work(self.folder, dict(self.params, feederName1='small', bus='b2', **inputs))

    def test_tracing_finds_two_fuses_below_a_recloser(self):
        tree = small_feeder()
        ctx = dss.NewContext()
        ctx.Basic.AllowChangeDir(False)
        ctx.Basic.DataPath(str(self.folder))
        ctx.Text.Commands(circuit_commands(tree))
        ctx.Text.Command('makebuslist')  # As the study does: devices are traced before the first solution.
        devices = model._devices(ctx, {'fastc', 'slowc', 'fusec'})
        paths, warnings = model._topology(ctx, devices)
        found = {d['name']: d for d in devices}
        self.assertEqual(set(found), {'recloser.r1', 'fuse.f1', 'fuse.f2', 'fuse.f3'})
        self.assertEqual((found['recloser.r1']['bus'], found['recloser.r1']['upstream'], found['recloser.r1']['downstream']), ('sourcebus', None, 4))
        self.assertEqual((found['fuse.f1']['bus'], found['fuse.f1']['upstream'], found['fuse.f1']['downstream']), ('b1', 'recloser.r1', 1))
        self.assertEqual((found['fuse.f2']['bus'], found['fuse.f2']['upstream'], found['fuse.f2']['downstream']), ('b1', 'recloser.r1', 2))
        self.assertEqual(found['fuse.f3']['problem'], 'Disabled in the feeder.')
        names = {bus: [devices[i]['name'] for i in path] for bus, path in paths.items()}
        self.assertEqual(names, {'sourcebus': [], 'b1': ['recloser.r1'], 'b2': ['recloser.r1', 'fuse.f1'],
            'b3': ['recloser.r1', 'fuse.f2'], 'b4': ['recloser.r1', 'fuse.f2']})
        self.assertEqual(warnings, [])
        # An open element breaks the path and its device is reported, not traced.
        ctx.Text.Command('open line.lat1')
        devices = model._devices(ctx, {'fastc', 'slowc', 'fusec'})
        paths, warnings = model._topology(ctx, devices)
        self.assertNotIn('b2', paths)
        self.assertIn('missing, open or not a series element', devices[1]['problem'])
        self.assertIn('1 bus(es) have no closed path', warnings[0])

    def test_small_feeder_study_reports_margins_per_bus(self):
        out = self.run_small(pccBuses='b2, b4')
        buses = {r['bus']: r for r in out['busResults']}
        self.assertEqual(buses['B1']['path'], ['recloser.r1'])
        self.assertEqual(buses['b4']['path'], ['recloser.r1', 'fuse.f2'])
        pairs = [p for p in out['pairs'] if p['bus'] == 'b2' and p['check'] == 'Fuse saving']
        self.assertEqual(len(pairs), 1)
        # Fuse saving is tightest at the largest current. Recompute it by hand from the reported current.
        amps = pairs[0]['amps']
        self.assertEqual(pairs[0]['fault'], 'Three-phase to ground (max)')
        melt = loglog(amps / 50, (1, 100), (.5, .02))
        fast = loglog(amps / 100, (1, 100), (.1, .01))
        self.assertAlmostEqual(pairs[0]['gap'], 1000 * (melt - fast), places=6)
        self.assertEqual(buses['b2']['coordination'], 'Miscoordinated')
        self.assertEqual(buses['b2']['missed'], [])
        with (self.folder/'output_coordination.csv').open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual({r['bus'] for r in rows}, {'b2', 'b3', 'b4'})
        with (self.folder/'output_busScreen.csv').open() as f:
            self.assertEqual([r[0] for r in csv.reader(f)][1:], ['sourcebus', 'B1', 'b2', 'b3', 'b4'])
        self.assertEqual([r['bus'] for r in out['pcc']], ['b2', 'b4'])
        selected = self.run_small(studyBuses='b4')
        self.assertEqual([r['bus'] for r in selected['busResults'] if r['selected']], ['b4'])
        self.assertEqual({p['bus'] for p in selected['pairs']}, {'b4'})

    def test_relays_that_do_not_clear_overcurrent_leave_the_pairs(self):
        # A voltage relay sits between a C37.112 relay and the recloser. It is listed with its reason but the pair
        # across it is still checked. A distance relay is not modeled either, so a pair through it is incomplete.
        tree = small_feeder()
        tree['90'] = dict(object='relay', name='head', monitoredobj='line.main', monitoredterm='1', type='current',
            phasecurve='very_inv', phasetrip='400', tdphase='0.5')
        tree['91'] = dict(object='relay', name='volts', monitoredobj='line.main', monitoredterm='1', type='voltage')
        tree['92'] = dict(object='relay', name='zone', monitoredobj='line.lat2', monitoredterm='1', type='distance')
        (self.folder/'ieee37.dss.omd').unlink()
        (self.folder/'small.omd').write_text(json.dumps({'syntax': 'DSS', 'tree': tree}))
        out = model.work(self.folder, dict(self.params, feederName1='small', bus='b2'))
        devices = {d['name']: d for d in out['devices']}
        self.assertIn('Voltage relays are not modeled', devices['relay.volts']['problem'])
        self.assertIn('Distance relays are not modeled', devices['relay.zone']['problem'])
        buses = {r['bus']: r for r in out['busResults']}
        self.assertEqual(buses['B1']['path'], ['relay.head', 'relay.volts', 'recloser.r1'])
        self.assertEqual(buses['B1']['coordination'], 'Coordinated')
        self.assertEqual(buses['B1']['pair'], 'relay.head over recloser.r1 (selectivity)')
        # Hand check at the three-phase current: TD 0.5 very inverse over the slow curve 1 s at 1x to 0.1 s at 100x.
        with (self.folder/'output_coordination.csv').open() as f:
            (row,) = [r for r in csv.DictReader(f) if r['bus'] == 'B1']
        amps = float(row['amps'])
        relay = .5 * (19.61 / ((amps / 400) ** 2 - 1) + .491)
        self.assertAlmostEqual(float(row['gap_ms']), 1000 * (relay - loglog(amps / 100, (1, 100), (1, .1))), delta=.1)
        self.assertEqual(buses['b3']['coordination'], 'Incomplete')
        self.assertEqual(buses['b2']['coordination'], 'Miscoordinated')

    def test_coordination_margins_match_hand_computation(self):
        fast, slow, fuseCurve = curve((1, 10), (.1, .01)), curve((1, 10), (1, .1)), curve((1, 10), (.5, .02))
        recloser = device('recloser', 'r', dict(phasefast=fast, phasedelayed=slow, groundfast=None, grounddelayed=None),
            phasetrip=100, groundtrip=1, phaseinst=0, groundinst=0, tdphfast=1, tdphdelayed=1, tdgrfast=1, tdgrdelayed=1,
            numfast=1, shots=4, delay=.02)
        fuse = device('fuse', 'f', dict(fusecurve=fuseCurve), ratedcurrent=100, delay=.01)
        amps = 100 * math.sqrt(10)  # Halfway along each curve in log current.
        saving, backup = model._pairChecks(recloser, fuse, (amps, False), (amps, False), 20)
        # Fuse melt sqrt(.5 * .02) = .1 s. Recloser fast sqrt(.1 * .01) + .02 s. Slow sqrt(1 * .1) + .02 s. Fuse clear .1 + .01 s.
        self.assertAlmostEqual(saving['gap'], 1000 * (.1 - (math.sqrt(.001) + .02)))
        self.assertAlmostEqual(backup['gap'], 1000 * (math.sqrt(.1) + .02 - .11))
        self.assertEqual((saving['status'], backup['status']), ('Meets margin', 'Meets margin'))
        self.assertEqual(model._pairChecks(recloser, fuse, (amps, False), (amps, False), 50)[0]['status'], 'Review')
        # An instantaneous trip makes the first operation 0.01 s plus the recloser delay.
        quick = dict(recloser, settings=dict(recloser['settings'], phaseinst=300))
        self.assertAlmostEqual(model._pairChecks(quick, fuse, (amps, False), (amps, False), 20)[0]['gap'], 1000 * (.1 - .03))
        # An IEEE C37.112 very inverse relay over the fuse: TD * (19.61 / (M^2 - 1) + 0.491) plus breaker time.
        relay = device('relay', 'k', dict(phasecurve=dict(name='very_inv', source='IEEE', equation=model.C37112['very_inv'][1:]),
            groundcurve=None), phasetrip=200, groundtrip=1, tdphase=.5, tdground=1, phaseinst=0, groundinst=0, delay=0, breakertime=.05)
        (check,) = model._pairChecks(relay, fuse, (600, False), (600, False), 300)
        relayTime = .5 * (19.61 / (3 ** 2 - 1) + .491) + .05
        fuseClear = loglog(6, (1, 10), (.5, .02)) + .01
        self.assertAlmostEqual(check['gap'], 1000 * (relayTime - fuseClear))
        self.assertEqual((check['check'], check['status']), ('Selectivity', 'Meets margin'))
        # Fuse over fuse: upstream minimum melt against downstream total clearing.
        upstream = device('fuse', 'u', dict(fusecurve=curve((1, 10), (10, .1))), ratedcurrent=100, delay=0)
        (check,) = model._pairChecks(upstream, fuse, (amps, False), (amps, False), 20)
        self.assertAlmostEqual(check['gap'], 1000 * (1 - .11))
        # Beyond the last point, below pickup, and neither device operating.
        self.assertEqual(model._pairChecks(recloser, fuse, (1001, False), (1001, False), 20)[0]['status'], 'Outside curve')
        below = model._pairChecks(recloser, fuse, (80, False), (80, False), 20)
        self.assertEqual([c['status'] for c in below], ['Not applicable', 'Not applicable'])
        downstream = device('fuse', 'big', dict(fusecurve=fuseCurve), ratedcurrent=500, delay=0)
        (check,) = model._pairChecks(relay, downstream, (300, False), (300, False), 20)
        self.assertEqual(check['status'], 'Review')
        self.assertIn('big does not operate', check['note'])
        # Ground elements only see phase-to-ground faults.
        grounded = dict(recloser, curves=dict(recloser['curves'], groundfast=curve((1, 100), (.05, .005))),
            settings=dict(recloser['settings'], groundtrip=10))
        self.assertGreater(model._times(grounded, amps, False)['first'], model._times(grounded, amps, True)['first'])
        self.assertAlmostEqual(model._times(grounded, amps, True)['first'], loglog(amps / 10, (1, 100), (.05, .005)) + .02)

    def test_c37112_constants_match_opendss_default_curves(self):
        # OpenDSS ships its mod_inv, very_inv and ext_inv curves as samples of the C37.112 equations at TD = 1.
        ctx = dss.NewContext()
        ctx.Basic.AllowChangeDir(False)
        ctx.Basic.DataPath(str(self.folder))
        ctx.Text.Command('new circuit.c37')
        for name, (_, a, b, p) in model.C37112.items():
            values = []
            for prop in ('c_array', 't_array'):
                ctx.Text.Command(f'? tcc_curve.{name}.{prop}')
                values.append([float(v) for v in ctx.Text.Result().strip('[] ').split()])
            for multiple, seconds in zip(*values):
                with self.subTest(name=name, multiple=multiple):
                    expected = model._curveTime(dict(equation=(a, b, p)), multiple)
                    self.assertAlmostEqual(expected, seconds, delta=1e-3 * seconds)
        self.assertEqual(model._curveTime(dict(equation=model.C37112['very_inv'][1:]), 1), math.inf)

    def test_ieee519_limits_by_ratio_band_and_voltage(self):
        for ratio, tdd, low in [(5, 5.0, 4.0), (19.99, 5.0, 4.0), (20, 8.0, 7.0), (49.9, 8.0, 7.0), (50, 12.0, 10.0),
                                (99.9, 12.0, 10.0), (100, 15.0, 12.0), (999, 15.0, 12.0), (1000, 20.0, 15.0), (5000, 20.0, 15.0)]:
            with self.subTest(ratio=ratio):
                limits = model._currentLimits(ratio, 12.47)
                self.assertEqual(limits['tdd'], tdd)
                self.assertEqual([limits['orders'][n] for n in (3, 5, 7)], [low] * 3)
        self.assertEqual(model._currentLimits(150, 4.8)['orders'][11], 5.5)
        self.assertEqual(model._currentLimits(150, 4.8)['orders'][13], 5.5)
        self.assertIsNone(model._currentLimits(150, .11))
        # Table 2 runs from 120 V through 69 kV, Table 3 through 161 kV and Table 4 above, each with its own rows.
        for kv, table in [(.12, 'Table 2'), (69, 'Table 2'), (69.1, 'Table 3'), (115, 'Table 3'), (161, 'Table 3'), (230, 'Table 4')]:
            with self.subTest(kv=kv):
                self.assertEqual(model._currentLimits(150, kv)['table'], table)
        for ratio, kv, tdd, low, high in [(19.99, 115, 2.5, 2.0, 1.0), (20, 138, 4.0, 3.5, 1.75), (99.9, 138, 6.0, 5.0, 2.25),
                                          (100, 138, 7.5, 6.0, 2.75), (1000, 138, 10.0, 7.5, 3.5), (24.9, 230, 1.5, 1.0, 0.5),
                                          (25, 230, 2.5, 2.0, 1.0), (49.9, 230, 2.5, 2.0, 1.0), (50, 345, 3.75, 3.0, 1.5)]:
            with self.subTest(ratio=ratio, kv=kv):
                limits = model._currentLimits(ratio, kv)
                self.assertEqual((limits['tdd'], limits['orders'][7], limits['orders'][11]), (tdd, low, high))
        # A voltage base computed as kVBase * sqrt(3) can carry rounding noise; it stays in its class.
        self.assertEqual(model._currentLimits(150, 69.00000000000001)['table'], 'Table 2')
        self.assertEqual(model._voltageLimits(69.00000000000001), (3.0, 5.0))
        for kv, limits in [(.48, (5.0, 8.0)), (1, (5.0, 8.0)), (4.8, (3.0, 5.0)), (69, (3.0, 5.0)), (115, (1.5, 2.5)), (230, (1.0, 1.5))]:
            self.assertEqual(model._voltageLimits(kv), limits)

    def test_thd_and_tdd_two_harmonic_case(self):
        # Third and fifth harmonics of 3 and 4 percent: the root sum square is 5 percent.
        self.assertAlmostEqual(model._percent([3, 4], 100), 5)
        self.assertAlmostEqual(model._percent([1.5, 2], 50), 5)
        names = ['a.1', 'a.2']
        base = np.array([100, 100 * np.exp(-2j * np.pi / 3)])
        harmonics = [np.array([3, 3]), np.array([4, -4])]
        thd, individual = model._busDistortion(names, base, harmonics)['a']
        # Phase to phase: |3 - 3| = 0 and |4 + 4| = 8 over |V1 - V2| = 100 * sqrt(3).
        self.assertAlmostEqual(thd, max(5, 8 * 100 / (100 * math.sqrt(3))))
        self.assertAlmostEqual(individual, 8 * 100 / (100 * math.sqrt(3)))
        # In OpenDSS: a spectrum of 3% and 4% at one load gives a 5% TDD with IL from its own fundamental current,
        # and 2.5% when the maximum demand is entered as twice that current.
        (self.folder/'spectra.csv').write_text('target,h3,h5,h7,h11,h13\nload.ld2,3,4,0,0,0\n')
        zero = {f'h{n}': '0' for n in model.ORDERS}
        out = self.run_small(spectraDataFileName='spectra.csv', **zero)
        (pcc,) = out['pcc']
        self.assertAlmostEqual(pcc['tdd'], 5, places=3)
        self.assertEqual(pcc['demandSource'], 'Load data')
        self.assertEqual([round(v, 3) for v in pcc['components']], [3, 4, 0, 0, 0])
        self.assertEqual(out['spectraLoads'], 1)
        buses = {r['bus']: r for r in out['busResults']}
        self.assertLess(buses['b4']['thd'], buses['b2']['thd'])
        twice = model.work(self.folder, dict(self.params, feederName1='small', bus='b2', spectraDataFileName='spectra.csv',
            pccDemandA=str(2 * pcc['demand']), **zero))
        self.assertAlmostEqual(twice['pcc'][0]['tdd'], 2.5, places=3)
        self.assertEqual(twice['pcc'][0]['demandSource'], 'Input')
        # A bus target applies to every load there; a load target wins over its bus.
        (self.folder/'spectra.csv').write_text('target,h3,h5,h7,h11,h13\nbus.b2,10,0,0,0,0\nload.ld2,0,6,8,0,0\n')
        out = model.work(self.folder, dict(self.params, feederName1='small', bus='b2', spectraDataFileName='spectra.csv', **zero))
        self.assertAlmostEqual(out['pcc'][0]['tdd'], 10, places=3)

    def test_bad_spectra(self):
        (self.folder/'ieee37.dss.omd').unlink()
        (self.folder/'small.omd').write_text(json.dumps({'syntax': 'DSS', 'tree': small_feeder()}))
        args = dict(self.params, feederName1='small', bus='b2', spectraDataFileName='spectra.csv')
        for text in ['target,h3\nload.ld2,3\n', 'target,h3,h5,h7,h11,h13\nld2,3,4,0,0,0\n',
                     'target,h3,h5,h7,h11,h13\nload.ld2,3,4,0,0,101\n', 'target,h3,h5,h7,h11,h13\nload.ld2,3,4,0,0,x\n',
                     'target,h3,h5,h7,h11,h13\nload.ld2,3,4,0,0,0\nload.LD2,1,1,1,1,1\n',
                     'target,h3,h5,h7,h11,h13\nload.nowhere,3,4,0,0,0\n', 'target,h3,h5,h7,h11,h13\nbus.b1,3,4,0,0,0\n']:
            with self.subTest(text=text), self.assertRaises(ValueError):
                (self.folder/'spectra.csv').write_text(text)
                model.work(self.folder, args)
        # A spectra file cleared in the file chooser leaves every load on the order fields.
        (self.folder/'spectra.csv').unlink()
        self.assertEqual(model.work(self.folder, args)['spectraLoads'], 0)

    def test_saved_study_without_new_inputs_still_runs_and_renders(self):
        old = {k: v for k, v in self.params.items() if k not in NEW_INPUTS}
        # A study saved before this version has IEEE 37 without devices.
        (self.folder/'ieee37.dss.omd').write_bytes(Path(model.meta._omfDir, 'static', 'publicFeeders', 'ieee37.dss.omd').read_bytes())
        (self.folder/'allInputData.json').write_text(json.dumps(old))
        out = model.work(self.folder, old)
        self.assertEqual(out['devices'], [])
        self.assertIn('nothing to coordinate', out['warnings'][0])
        self.assertEqual([r['bus'] for r in out['pcc']], ['735'])
        self.assertEqual(out['spectraLoads'], 0)
        self.assertTrue(all(r['coordination'] == 'No devices' for r in out['busResults']))
        self.assertAlmostEqual(out['faults'][-1]['amps'], 1814.88, delta=1)
        # Results saved by the previous version have none of the new outputs.
        legacy = {k: out[k] for k in ('bus', 'frequency', 'voltages', 'orders', 'faults', 'maxDuty', 'curves')}
        (self.folder/'allOutputData.json').write_text(json.dumps(legacy))
        html = model.meta.renderTemplate(str(self.folder))
        self.assertIn('Interrupting duty and fuse saving', html)
        self.assertNotIn('Fault current and coordination by bus', html)
        self.assertIn('name="input_spectra.csv"', html)

    def test_saved_study_repeats_its_results(self):
        # A study saved before the multi-bus screen gets the harmonic voltages, faults and duty it got then. When the
        # solving circuit also ran calcvoltagebases, most of these moved, by about 3e-7 to 4.3e-4 of their values; 1e-9
        # leaves room only for rounding.
        (self.folder/'ieee37.dss.omd').write_bytes(Path(model.meta._omfDir, 'static', 'publicFeeders', 'ieee37.dss.omd').read_bytes())
        (self.folder/'allInputData.json').write_text(json.dumps(SAVED_INPUTS))
        out = model.work(self.folder, SAVED_INPUTS)
        saved = json.loads(SAVED_RESULTS.read_text(encoding='utf-8'))
        def same(got, expected, label):
            self.assertLessEqual(abs(got - expected), 1e-9 * abs(expected), f'{label}: {got!r} is not {expected!r}')
        self.assertEqual([v['phase'] for v in out['voltages']], [v['phase'] for v in saved['voltages']])
        for got, expected in zip(out['voltages'], saved['voltages']):
            for key in ('volts', 'thd'):
                same(got[key], expected[key], f'{expected["phase"]} {key}')
            for order, part, part0 in zip(model.ORDERS, got['components'], expected['components']):
                same(part, part0, f'{expected["phase"]} order {order}')
        self.assertEqual([f['fault'] for f in out['faults']], [f['fault'] for f in saved['faults']])
        for got, expected in zip(out['faults'], saved['faults']):
            same(got['amps'], expected['amps'], expected['fault'])
        same(out['maxDuty'], saved['maxDuty'], 'maxDuty')
        # The bus screen reads the same fault solution, and the bus voltage bases still give the IEEE 519 classes.
        buses = {r['bus']: r for r in out['busResults']}
        self.assertEqual(buses['735']['faults']['max'], out['faults'][-1]['amps'])
        self.assertAlmostEqual(buses['735']['kv'], 4.8)
        self.assertEqual((buses['735']['individualLimit'], buses['735']['thdLimit']), (3.0, 5.0))
        self.assertAlmostEqual(buses['sourcebus']['kv'], 230)
        self.assertNotIn('No voltage base', {r['thdStatus'] for r in out['busResults']})
        (pcc,) = out['pcc']
        self.assertAlmostEqual(pcc['kv'], 4.8)
        self.assertEqual((pcc['table'], pcc['band'], pcc['status']), ('Table 2', '50 to 100', 'Within limit'))
        # The same with the new inputs: two PCCs, each with its voltage base and IEEE 519 table.
        out = model.work(self.folder, dict(SAVED_INPUTS, studyBuses='735', pccBuses='735, 742'))
        self.assertEqual([(r['bus'], round(r['kv'], 6), r['table']) for r in out['pcc']], [('735', 4.8, 'Table 2'), ('742', 4.8, 'Table 2')])
        self.assertEqual(out['pcc'][1]['band'], '100 to 1000')

    def test_voltage_base_copy_is_cleared(self):
        # Dropping an OpenDSS context does not free its circuit, so the copy that gives the voltage bases would otherwise
        # keep a second circuit in memory for the rest of the process after every run.
        contexts, create = [], model.dss.NewContext
        def record():
            contexts.append(create())
            return contexts[-1]
        tree = json.loads((self.folder/'ieee37.dss.omd').read_text())['tree']
        with patch.object(model.dss, 'NewContext', record):
            kv = model._voltageBases(circuit_commands(tree), self.folder)
        self.assertAlmostEqual(kv['735'], 4.8)
        self.assertAlmostEqual(kv['sourcebus'], 230)
        (ctx,) = contexts
        self.assertEqual(ctx.Basic.NumCircuits(), 0)
