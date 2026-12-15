"""solarEngineering's OpenDSS engine: its climate, player and solar readings, and a comparison with GridLAB-D over the same day."""
from collections import Counter
import datetime
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from omf.models import solarEngineering
from omf.solvers import gridlabd
from omf.solvers.gridlabd import feeder
from omf.solvers.opendss import gldTimeSeries, gldToDss

FEEDERS = Path(solarEngineering.__file__).parents[1] / 'static' / 'publicFeeders'
DEFAULT_FEEDER = 'Olin Barre GH EOL Solar AVolts CapReg'
SECOND_FEEDER = 'Orville Tree Pond Calibrated'
# A per-unit day for the loads that stand in for the default example's houses: a made-up residential shape with morning and evening
# peaks, not measured data. Both engines get the same file, so it only has to move the load.
HOUSE_SHAPE = [0.45, 0.40, 0.38, 0.37, 0.38, 0.45, 0.60, 0.72, 0.68, 0.60, 0.55, 0.53,
    0.52, 0.52, 0.55, 0.60, 0.70, 0.85, 0.95, 1.00, 0.95, 0.85, 0.70, 0.55, 0.45]
PEAK_VA_PER_HOUSE = 5000


def default_variant(controls):
    """The default example with each triplex meter's houses (and their ZIP loads and water heaters) replaced by one triplex load on
    houseLoad.player, and without the wind turbine: the objects the OpenDSS engine cannot follow. Without controls, the regulator and
    capacitor are MANUAL and the volt_var_control is gone, so both engines hold them where the feeder saves them."""
    omd = json.loads((FEEDERS / (DEFAULT_FEEDER + '.omd')).read_text())
    tree = omd['tree']
    houses = Counter(ob['parent'] for ob in tree.values() if ob.get('object') == 'house')
    phases = {ob.get('name'): ob.get('phases') for ob in tree.values()}
    for key, ob in list(tree.items()):
        kind = ob.get('object')
        if kind in ('house', 'ZIPload', 'waterheater', 'windturb_dg') or (kind == 'volt_var_control' and not controls):
            del tree[key]
        elif kind == 'regulator_configuration' and not controls:
            ob['Control'] = 'MANUAL'
        elif kind == 'capacitor' and not controls:
            ob['control'] = 'MANUAL'
    for meter, count in sorted(houses.items()):
        feeder.insert(tree, {'object': 'triplex_load', 'name': meter + '_houses', 'parent': meter, 'phases': phases[meter],
            'nominal_voltage': '120', 'base_power_12': f'houseLoad.value*{count * PEAK_VA_PER_HOUSE}', 'power_fraction_12': '0.5',
            'current_fraction_12': '0.2', 'impedance_fraction_12': '0.3', 'power_pf_12': '0.95', 'current_pf_12': '0.95',
            'impedance_pf_12': '0.95'})
    feeder.insert(tree, {'object': 'player', 'name': 'houseLoad', 'file': 'houseLoad.player', 'loop': '0'})
    start = datetime.datetime(2012, 4, 2)
    omd['attachments']['houseLoad.player'] = ''.join(f'{start + datetime.timedelta(hours=h):%Y-%m-%d %H:%M:%S},{value}\n'
        for h, value in enumerate(HOUSE_SHAPE))
    return omd


def run_engines(omd, start, length, folder, units='hours'):
    """Run one solarEngineering detail study per engine on omd for length hours or minutes. Returns ({engine: allOutputData}, GridLAB-D's real PV watts).
    The page's GridLAB-D DG series is the inverters' VA_Out, apparent power for a PWM inverter, so the real power comes from the
    inverter recorders' power_A/B/C."""
    outputs = {}
    for engine in ('GridLAB-D', 'OpenDSS'):
        study = Path(folder, engine)
        assert solarEngineering.new(str(study))
        for old in study.glob('*.omd'):
            old.unlink()
        (study / 'feeder.omd').write_text(json.dumps(omd))
        inputs = json.loads((study / 'allInputData.json').read_text())
        inputs.update(feederName1='feeder', simStartDate=start, simLength=str(length), simLengthUnits=units, powerFlowEngine=engine)
        outputs[engine] = solarEngineering.work(str(study), inputs)
    inverters = gridlabd.anaDataTree(str(Path(folder, 'GridLAB-D')), lambda name: name.startswith('Inverter_')).values()
    real = [sum(values) for values in zip(*([sum(phases) for phases in zip(data['power_A.real'], data['power_B.real'],
        data['power_C.real'])] for data in inverters))]
    return outputs, real


def record_pv_meter(omd):
    """Add a GridLAB-D recorder of the power the PV inverter's parent meter takes into the network. OpenDSS leaves recorders out."""
    meter = next(ob['parent'] for ob in omd['tree'].values() if ob.get('object') == 'inverter')
    feeder.insert(omd['tree'], {'object': 'recorder', 'parent': meter, 'property': 'measured_real_power', 'file': 'pvMeter.csv',
        'interval': '60'})
    return omd


def pv_meter_gap(folder, stamps, realDg):
    """At each GridLAB-D time step, the inverters' recorded real power minus the real power their meter put into the network
    (measured_real_power is negative for export). OpenDSS puts the inverters' power into the network as it is."""
    meter = gridlabd.anaDataTree(str(Path(folder, 'GridLAB-D')), lambda name: name == 'pvMeter.csv')['pvMeter.csv']
    injected = dict(zip(meter['# timestamp'], meter['measured_real_power']))
    return [real + injected[stamp] for stamp, real in zip(stamps, realDg)]


def differences(outputs, realDg):
    """{quantity: (largest absolute GridLAB-D minus OpenDSS difference, its share of the GridLAB-D series' largest magnitude)}."""
    gld, dss = outputs['GridLAB-D'], outputs['OpenDSS']
    pairs = {'Head-end real power (W)': (gld['Consumption']['Power'], dss['Consumption']['Power']),
        'Losses (W)': (gld['Consumption']['Losses'], dss['Consumption']['Losses']),
        'PV real power (W)': (realDg, dss['Consumption']['DG']),
        'PV series on the page (W)': (gld['Consumption']['DG'], dss['Consumption']['DG']),
        'Substation power factor': (gld['powerFactors'], dss['powerFactors'])}
    for stat in ('Min', 'Mean', 'Max', 'StdDev'):
        pairs[f'{stat} meter voltage (V)'] = (gld['allMeterVoltages'][stat], dss['allMeterVoltages'][stat])
    if gld.get('downlineNodeVolts'):
        pairs['Measured node voltage (V)'] = (gld['downlineNodeVolts'], dss['downlineNodeVolts'])
    found = {}
    for name, (a, b) in pairs.items():
        assert len(a) == len(b), name
        worst = max(abs(x - y) for x, y in zip(a, b))
        found[name] = (worst, worst / (max(abs(x) for x in a) or 1))
    return found


class ClimateAndPlayerTests(unittest.TestCase):
    """The OpenDSS engine's readings, checked against what GridLAB-D 4.0 recorded for the same climate file and times."""

    @classmethod
    def setUpClass(cls):
        tmy = Path(solarEngineering.__file__).parents[1] / 'data' / 'Climate' / 'MT-BILLINGS.tmy2'
        cls.records = gldTimeSeries.readTmy2(tmy.read_text())

    def test_clock_daylight_time(self):
        clock = gldTimeSeries.Clock('PST+8PDT')
        self.assertEqual(clock.toLocal(datetime.datetime(2012, 4, 2, 7)), (datetime.datetime(2012, 4, 2, 0), 'PDT'))
        self.assertEqual(clock.toLocal(datetime.datetime(2012, 1, 2, 8)), (datetime.datetime(2012, 1, 2, 0), 'PST'))
        # 2012's daylight time starts 11 March at 2:00 PST and ends 4 November at 2:00 PDT.
        self.assertEqual(clock.toLocal(datetime.datetime(2012, 3, 11, 9, 59))[1], 'PST')
        self.assertEqual(clock.toLocal(datetime.datetime(2012, 3, 11, 10))[1], 'PDT')
        self.assertEqual(clock.toLocal(datetime.datetime(2012, 11, 4, 8, 59))[1], 'PDT')
        self.assertEqual(clock.toLocal(datetime.datetime(2012, 11, 4, 9))[1], 'PST')
        # Before 2007: the first Sunday in April.
        self.assertEqual(clock.toLocal(datetime.datetime(2005, 4, 3, 10))[1], 'PDT')
        self.assertEqual(clock.toUtc(datetime.datetime(2012, 4, 2)), datetime.datetime(2012, 4, 2, 7))
        self.assertEqual(gldTimeSeries.Clock('GMT0').toLocal(datetime.datetime(2012, 7, 1)), (datetime.datetime(2012, 7, 1), 'GMT'))
        with self.assertRaises(ValueError):
            gldTimeSeries.Clock('Pacific/Honolulu')

    def test_tmy2_readings_match_gridlabd(self):
        # GridLAB-D 4.0 climate recorder values for MT-BILLINGS.tmy2, clock PST+8PDT.
        hourly = gldTimeSeries.weatherAt(self.records, datetime.datetime(2012, 4, 2, 9), 'NONE')
        self.assertAlmostEqual(hourly['direct'], 51.8399, places=3)
        quadratic = gldTimeSeries.weatherAt(self.records, datetime.datetime(2012, 4, 2, 8, 10), 'QUADRATIC')
        self.assertAlmostEqual(quadratic['direct'], 24.7045, places=3)
        self.assertAlmostEqual(quadratic['temperature'], 40.5695, delta=0.003)
        # Before sunrise the quadratic dips below zero; GridLAB-D recorded 0 direct and 74.289 W/m2 global at 06:28.
        dawn = gldTimeSeries.weatherAt(self.records, datetime.datetime(2012, 4, 2, 6, 28), 'QUADRATIC')
        self.assertEqual(dawn['direct'], 0)
        self.assertAlmostEqual(dawn['global'] * 10.7639, 74.289, places=2)
        linear = gldTimeSeries.weatherAt(self.records, datetime.datetime(2012, 4, 2, 8, 30), 'LINEAR')
        before, after = (gldTimeSeries.weatherAt(self.records, datetime.datetime(2012, 4, 2, h), 'NONE') for h in (8, 9))
        self.assertAlmostEqual(linear['global'], (before['global'] + after['global']) / 2)
        # 29 February reads 1 March's records, whatever the year.
        self.assertEqual(gldTimeSeries.weatherAt(self.records, datetime.datetime(2012, 2, 29, 12)),
            gldTimeSeries.weatherAt(self.records, datetime.datetime(2013, 3, 1, 12)))
        with self.assertRaises(ValueError):
            gldTimeSeries.weatherAt(self.records, datetime.datetime(2012, 4, 2), 'CUBIC')
        with self.assertRaises(ValueError):
            gldTimeSeries.readTmy2('header\nnot a record\n')

    def test_solar_follows_the_climate(self):
        tree = json.loads((FEEDERS / (DEFAULT_FEEDER + '.omd')).read_text())['tree']
        solar = next(ob for ob in tree.values() if ob.get('object') == 'solar')
        inverter = next(ob for ob in tree.values() if ob.get('object') == 'inverter')
        weather = dict(gldTimeSeries.weatherAt(self.records, datetime.datetime(2012, 4, 2, 9)), reflectivity=0.3)
        # GridLAB-D 4.0 recorded this solar object's VA_Out as 6.45921e6 W then, and the PWM inverter's output as 0.9 of that.
        power = gldToDss.solarPower(solar, inverter, weather)
        self.assertAlmostEqual(abs(power) / 0.9, 6.45921e6, delta=50)
        self.assertAlmostEqual(power.real / abs(power), float(inverter['power_factor']), places=6)
        # Without a reading, the static case is unchanged.
        self.assertEqual(gldToDss.solarPower(solar, inverter), gldToDss.solarPower(dict(solar), dict(inverter), None))

    def test_player_times(self):
        clock = gldTimeSeries.Clock('PST+8PDT')
        times, values = gldTimeSeries.readPlayer('2012-04-02 00:00:00,1.5\n+30m,2\n2012-04-02 04:00:00 EST,3+1j\n# note\n', clock)
        self.assertEqual(times, [datetime.datetime(2012, 4, 2, 7), datetime.datetime(2012, 4, 2, 7, 30), datetime.datetime(2012, 4, 2, 9)])
        self.assertEqual(values, [1.5, 2, 3+1j])
        self.assertEqual(gldTimeSeries._playerAt((times, values), datetime.datetime(2012, 4, 2, 7, 59)), 2)
        self.assertIsNone(gldTimeSeries._playerAt((times, values), datetime.datetime(2012, 4, 2, 6)))
        with self.assertRaisesRegex(ValueError, 'back in time'):
            gldTimeSeries.readPlayer('2012-04-02 01:00:00,1\n2012-04-02 00:00:00,2\n', clock)
        with self.assertRaisesRegex(ValueError, 'no timestamp'):
            gldTimeSeries.readPlayer('yesterday,1\n', clock)


class EngineInputTests(unittest.TestCase):
    def test_saved_studies_without_the_input_use_gridlabd(self):
        self.assertEqual(solarEngineering.feederEngine, 'GridLAB-D')
        with tempfile.TemporaryDirectory() as parent:
            folder = str(Path(parent, 'study'))
            self.assertTrue(solarEngineering.new(folder))
            inputs = json.loads(Path(folder, 'allInputData.json').read_text())
            self.assertEqual(inputs['powerFlowEngine'], 'GridLAB-D')
            del inputs['powerFlowEngine']
            with mock.patch.object(solarEngineering, '_detailOpenDss') as openDss, \
                mock.patch.object(solarEngineering.gridlabd, 'runInFilesystem', side_effect=RuntimeError('ran GridLAB-D')):
                with self.assertRaisesRegex(RuntimeError, 'ran GridLAB-D'):
                    solarEngineering.work(folder, inputs)
            openDss.assert_not_called()

    @unittest.skipUnless(shutil.which('gridlabd'), 'Requires GridLAB-D')
    def test_saved_study_without_the_input_opens_and_runs(self):
        """A study saved before the engine input opens with GridLAB-D selected, runs in GridLAB-D and shows the GridLAB-D page."""
        from omf.models import __neoMetaModel__
        with tempfile.TemporaryDirectory() as parent:
            folder = Path(parent, 'study')
            self.assertTrue(solarEngineering.new(str(folder)))
            inputs = json.loads((folder / 'allInputData.json').read_text())
            del inputs['powerFlowEngine']
            inputs['simLength'] = '3'
            (folder / 'allInputData.json').write_text(json.dumps(inputs))
            blank = __neoMetaModel__.renderTemplate(str(folder))
            __neoMetaModel__.heavyProcessing(str(folder), test_mode=True)
            self.assertEqual(__neoMetaModel__.getStatus(str(folder)), 'finished')
            out = json.loads((folder / 'allOutputData.json').read_text())
            page = __neoMetaModel__.renderTemplate(str(folder))
        self.assertNotIn('powerFlowEngine', out)
        self.assertNotIn('OpenDSS', out['stdout'])
        self.assertEqual(len(out['Consumption']['Power']), 3)
        for html in (blank, page):
            self.assertIn('<option value="GridLAB-D" selected>', html)
            self.assertNotIn('<option value="OpenDSS" selected>', html)
        self.assertIn('Gridlab-D Warnings', page)
        self.assertNotIn('OpenDSS Engine', page)
        self.assertNotIn('OpenDSS holds these', page)

    def test_bad_engine_and_comparison_mode_are_refused(self):
        with tempfile.TemporaryDirectory() as parent:
            folder = str(Path(parent, 'study'))
            self.assertTrue(solarEngineering.new(folder))
            inputs = json.loads(Path(folder, 'allInputData.json').read_text())
            with self.assertRaisesRegex(ValueError, 'GridLAB-D or OpenDSS'):
                solarEngineering.work(folder, dict(inputs, powerFlowEngine='PSSE'))
            with self.assertRaisesRegex(ValueError, 'Choose GridLAB-D to compare'):
                solarEngineering.work(folder, dict(inputs, mode='comparison', powerFlowEngine='OpenDSS'))

    def test_opendss_study_runs_and_renders(self):
        """An OpenDSS study gives the page the GridLAB-D study's keys and says what it does not model."""
        from omf.models import __neoMetaModel__
        with tempfile.TemporaryDirectory() as parent:
            folder = Path(parent, 'study')
            self.assertTrue(solarEngineering.new(str(folder)))
            for old in folder.glob('*.omd'):
                old.unlink()
            (folder / 'feeder.omd').write_text(json.dumps(default_variant(controls=False)))
            inputs = json.loads((folder / 'allInputData.json').read_text())
            inputs.update(feederName1='feeder', simLength='6', powerFlowEngine='OpenDSS')
            (folder / 'allInputData.json').write_text(json.dumps(inputs))
            __neoMetaModel__.heavyProcessing(str(folder), test_mode=True)
            self.assertEqual(__neoMetaModel__.getStatus(str(folder)), 'finished')
            out = json.loads((folder / 'allOutputData.json').read_text())
            for key in ('Consumption', 'allMeterVoltages', 'climate', 'Regulator_testReg', 'Capacitor_CAP134', 'swingVoltage', 'powerFactors',
                'timeStamps', 'swingTimestamps', 'genTime', 'mapTimestamp', 'stdout', 'stderr'):
                self.assertIn(key, out)
            self.assertEqual(len(out['Consumption']['Power']), 6)
            self.assertEqual(out['timeStamps'][0], '2012-04-02 00:00:00 PDT')
            self.assertTrue((folder / f"voltageChart_{out['mapTimestamp']}.mp4").exists())
            out['openDssNotes'].append('<b>note</b>')
            (folder / 'allOutputData.json').write_text(json.dumps(out))
            page = __neoMetaModel__.renderTemplate(str(folder))
        for text in ('OpenDSS Engine', 'OpenDSS holds these taps where the feeder saves them.', 'OpenDSS Notes', '&lt;b&gt;note&lt;/b&gt;',
            '<option value="OpenDSS" selected>'):
            self.assertIn(text, page)
        self.assertNotIn('Gridlab-D Warnings', page)
        self.assertNotIn('<b>note</b>', page)

    def test_objects_without_an_opendss_equivalent_are_refused(self):
        with tempfile.TemporaryDirectory() as parent:
            folder = str(Path(parent, 'study'))
            self.assertTrue(solarEngineering.new(folder))
            inputs = json.loads(Path(folder, 'allInputData.json').read_text())
            with self.assertRaisesRegex(ValueError, "cannot follow these GridLAB-D objects over time: .*'house': 333"):
                solarEngineering.work(folder, dict(inputs, powerFlowEngine='OpenDSS'))
        omd = default_variant(controls=False)
        climate = (Path(solarEngineering.__file__).parents[1] / 'data' / 'Climate' / 'MT-BILLINGS.tmy2').read_text()
        player = next(ob for ob in omd['tree'].values() if ob.get('name') == 'houseLoad')
        player['loop'] = '2'
        with self.assertRaisesRegex(ValueError, 'does not repeat player houseLoad'):
            gldTimeSeries.run(omd['tree'], omd['attachments'], None, datetime.datetime(2012, 4, 2), 3600, 2, climate)
        player['loop'] = '0'
        load = next(ob for ob in omd['tree'].values() if ob.get('object') == 'triplex_load')
        load['base_power_12'] = 'LIGHTS*1000'
        with self.assertRaisesRegex(ValueError, 'cannot evaluate these schedules'):
            gldTimeSeries.run(omd['tree'], omd['attachments'], None, datetime.datetime(2012, 4, 2), 3600, 2, climate)
        load['base_power_12'] = 'houseLoad.value*1000'
        with self.assertRaisesRegex(ValueError, r"players \['houseLoad.value'\] have no value at 2012-04-01 23:00:00 PDT\. Start the study"):
            gldTimeSeries.run(omd['tree'], omd['attachments'], None, datetime.datetime(2012, 4, 1, 23), 3600, 2, climate)
        solar = next(ob for ob in omd['tree'].values() if ob.get('object') == 'solar')
        solar['orientation'] = 'FIXED_AXIS'
        with self.assertRaisesRegex(ValueError, 'cannot follow solar solar172822'):
            gldTimeSeries.run(omd['tree'], omd['attachments'], None, datetime.datetime(2012, 4, 2), 3600, 2, climate)
        solar['orientation'] = 'DEFAULT'
        del omd['attachments']['houseLoad.player']
        with self.assertRaisesRegex(ValueError, 'needs the file houseLoad.player'):
            gldTimeSeries.run(omd['tree'], omd['attachments'], None, datetime.datetime(2012, 4, 2), 3600, 2, climate)


@unittest.skipUnless(shutil.which('gridlabd'), 'Requires GridLAB-D')
class EngineComparisonTests(unittest.TestCase):
    """Run both engines over the same period and compare the largest differences, as a share of the GridLAB-D series' largest
    magnitude. By default check() requires: head-end real power 1%; losses 2%; PV real power 0.5%; triplex meter minimum, mean and
    maximum voltage 0.5%; and the measured node voltage 0.5% when GridLAB-D records one, which only a feeder with a volt_var_control
    does (none of the runs that call check() has one). The substation power factor gets 0.05 and the spread (StdDev) of meter voltages
    0.25 V, absolute: the power factor swings as the net power crosses zero, and the spread is a small number. Climate readings agree
    within 0.01 in their units. The hourly example widens some of these limits, and the saved-controls test does not call check() and
    compares only the PV and the mean meter voltage, because GridLAB-D moves the taps that OpenDSS holds; see those tests. GridLAB-D
    solves the feeder and OpenDSS its conversion with the same loads, PV and swing voltages, so what is left is the converter, the time
    steps (below) and each solver's convergence."""
    TOLERANCES = {'Head-end real power (W)': 0.01, 'Losses (W)': 0.02, 'PV real power (W)': 0.005, 'Min meter voltage (V)': 0.005,
        'Mean meter voltage (V)': 0.005, 'Max meter voltage (V)': 0.005, 'Measured node voltage (V)': 0.005}

    def check(self, outputs, realDg, tolerances=None, powerFactor=0.05, spread=0.25):
        gld, dss = outputs['GridLAB-D'], outputs['OpenDSS']
        self.assertEqual(gld['timeStamps'], dss['timeStamps'])
        self.assertLessEqual(set(gld), set(dss))
        self.assertEqual(dss['powerFlowEngine'], 'OpenDSS')
        found = differences(outputs, realDg)
        for name, limit in dict(self.TOLERANCES, **(tolerances or {})).items():
            if name in found:
                self.assertLessEqual(found[name][1], limit, f'{name}: {found[name]}')
        self.assertLessEqual(found['Substation power factor'][0], powerFactor)
        self.assertLessEqual(found['StdDev meter voltage (V)'][0], spread)
        for key, values in gld['climate'].items():
            self.assertEqual(len(values), len(dss['climate'][key]), key)
            for a, b in zip(values, dss['climate'][key]):
                self.assertAlmostEqual(a, b, delta=0.01, msg=key)
        return found

    def check_pv_meter_gap(self, outputs, gaps):
        """Require the head-end difference at every step to be GridLAB-D's PV meter gap, within 30% of the gap plus 0.2% of the
        head-end peak: the gap also changes the losses and the voltage-dependent loads, which the 30% allows for."""
        gld, dss = (outputs[engine]['Consumption']['Power'] for engine in ('GridLAB-D', 'OpenDSS'))
        peak = max(abs(x) for x in gld)
        for stamp, a, b, gap in zip(outputs['GridLAB-D']['timeStamps'], gld, dss, gaps):
            self.assertLessEqual(abs(a - b - gap), 0.3 * abs(gap) + 0.002 * peak, f'{stamp}: {a - b} W apart, PV meter gap {gap} W')

    def test_default_example_minute_steps(self):
        """The largest differences are at the hours, when the players step, and they follow GridLAB-D's PV meter gap (see
        test_default_example_hourly_steps)."""
        with tempfile.TemporaryDirectory() as folder:
            # Midnight to noon covers the morning PV ramp to net export.
            outputs, realDg = run_engines(record_pv_meter(default_variant(controls=False)), '2012-04-02', 720, folder, 'minutes')
            gaps = pv_meter_gap(folder, outputs['GridLAB-D']['timeStamps'], realDg)
        found = self.check(outputs, realDg)
        self.check_pv_meter_gap(outputs, gaps)
        self.assertLess(min(outputs['OpenDSS']['Consumption']['Power']), -5e6)
        # The page's GridLAB-D PV series is apparent power: real power over the inverter's 0.9899 power factor.
        self.assertAlmostEqual(found['PV series on the page (W)'][1], 1 - 0.9899, delta=0.002)
        for key in ('Regulator_testReg', 'Capacitor_CAP134'):
            self.assertEqual(outputs['GridLAB-D'][key], outputs['OpenDSS'][key])

    def test_default_example_hourly_steps(self):
        """At hourly steps, while the PV ramps, GridLAB-D's PV meter puts up to 5.5% more or less power into the network than
        its inverter records; the large gaps go the same way as the PV meter's voltage change since the previous step. Why is not
        established; at 09:00 the gap was 319 kW here and 6.6 kW in the 1-minute run. OpenDSS puts in the inverter's power, so the head-end power
        parts by up to about 5% of its peak. The test records the PV meter and requires the head-end difference to follow that gap.
        The PV itself, and the head-end power before sunrise, still agree."""
        with tempfile.TemporaryDirectory() as folder:
            outputs, realDg = run_engines(record_pv_meter(default_variant(controls=False)), '2012-04-02', 24, folder)
            gaps = pv_meter_gap(folder, outputs['GridLAB-D']['timeStamps'], realDg)
        # At 07:00 the net power is near zero, where the power factor moves most for the same difference in power.
        self.check(outputs, realDg, {'Head-end real power (W)': 0.06, 'Losses (W)': 0.1, 'Max meter voltage (V)': 0.01}, powerFactor=0.2,
            spread=0.5)
        self.check_pv_meter_gap(outputs, gaps)
        gld, dss = (outputs[engine]['Consumption']['Power'] for engine in ('GridLAB-D', 'OpenDSS'))
        for hour in range(5):
            self.assertAlmostEqual(gld[hour], dss[hour], delta=0.001 * abs(gld[hour]))

    def test_second_feeder(self):
        omd = json.loads((FEEDERS / (SECOND_FEEDER + '.omd')).read_text())
        with tempfile.TemporaryDirectory() as folder:
            # The feeder's SCADA player holds still on some 2014 days; 15 July moves.
            outputs, realDg = run_engines(omd, '2014-07-15', 24, folder)
        self.check(outputs, realDg)

    def test_default_example_with_controls(self):
        """With the saved volt_var_control, regulator and capacitor controls, GridLAB-D moves the taps and OpenDSS holds them, so the
        voltages part by the tap steps. The PV, which does not depend on the voltage, still agrees."""
        with tempfile.TemporaryDirectory() as folder:
            outputs, realDg = run_engines(default_variant(controls=True), '2012-04-02', 24, folder)
        gld, dss = outputs['GridLAB-D'], outputs['OpenDSS']
        found = differences(outputs, realDg)
        self.assertLessEqual(found['PV real power (W)'][1], 0.005)
        taps = dss['Regulator_testReg']
        self.assertEqual({len(set(taps[phase])) for phase in ('RegTapA', 'RegTapB', 'RegTapC')}, {1})
        self.assertIn('The feeder\'s volt_var_control is not modeled in OpenDSS.', dss['openDssNotes'])
        self.assertNotEqual(gld['Regulator_testReg'], taps)
        # Each tap step is 10%/12, about 0.83% of the voltage; GridLAB-D moves up to four steps from where OpenDSS holds them.
        self.assertLessEqual(found['Mean meter voltage (V)'][1], 0.05)


if __name__ == '__main__':
    unittest.main()
