"""solarEngineering's OpenDSS engine: its climate, player and solar readings, and the engine input."""
from collections import Counter
import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from omf.models import solarEngineering
from omf.solvers.gridlabd import feeder
from omf.solvers.opendss import gldTimeSeries, gldToDss

FEEDERS = Path(solarEngineering.__file__).parents[1] / 'static' / 'publicFeeders'
DEFAULT_FEEDER = 'Olin Barre GH EOL Solar AVolts CapReg'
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
        del omd['attachments']['houseLoad.player']
        with self.assertRaisesRegex(ValueError, 'needs the file houseLoad.player'):
            gldTimeSeries.run(omd['tree'], omd['attachments'], None, datetime.datetime(2012, 4, 2), 3600, 2, climate)


if __name__ == '__main__':
    unittest.main()
