"""Paired, offline GridLAB-D/OpenDSS snapshots of the same OMF feeder."""
from copy import deepcopy
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from omf.models import voltageDrop
from omf.solvers import gridlabd, opendss
from omf.solvers.opendss import gldToDss
from omf.solvers.gridlabd import feeder

STATIC = Path(__file__).resolve().parents[1] / 'omf' / 'static'
FEEDERS = ('ieee13', 'ieee37fixed', 'Olin Barre LatLon')


def load_feeder(name):
    """Use the loaded IEEE 13 test case (the public ieee13.omd has no demand)."""
    if name == 'ieee13':
        tree = feeder.parse(str(STATIC / 'examples/feeders/ieee-13-loaded.glm'))
        omd = {'tree': {str(k): v for k, v in tree.items()}, 'attachments': {}}
    else:
        omd = json.loads((STATIC / 'publicFeeders' / (name + '.omd')).read_text())
    for key, obj in list(omd['tree'].items()):
        kind = obj.get('object')
        if kind in ('recorder', 'voltdump', 'currdump') or obj.get('argument', '').startswith('minimum_timestep='):
            del omd['tree'][key]
        elif kind == 'regulator_configuration':
            obj['Control'] = 'MANUAL'
            if name == 'ieee13':
                # Manual A/B/C taps given in the IEEE-13 GLM.
                obj.update(tap_pos_A='10', tap_pos_B='8', tap_pos_C='11')
        elif kind == 'capacitor':
            obj['control'] = 'MANUAL'
        elif 'clock' in obj:
            obj.update(starttime="'2000-01-01 00:00:00'", stoptime="'2000-01-01 00:00:20'")
    return omd


def measurements(kw, voltages):
    """Flatten energized phase magnitudes, retaining each split-phase leg."""
    return {'kw': kw, 'volts': {(node, i): value for node, phases in voltages.items()
                               for i, value in enumerate(phases, 1) if value != 0}}


def gridlabd_snapshot(omd):
    """Metered head-end kW and phase voltages from this solve only."""
    tree = deepcopy(omd['tree'])
    source, = (obj for obj in tree.values() if obj.get('bustype') == 'SWING')
    source['object'] = 'meter'
    feeder.insert(tree, dict(object='recorder', parent=source['name'], interval='10',
                             property='measured_real_power', file='supply.csv'))
    feeder.insert(tree, dict(object='voltdump', filename='volts.csv'))
    with TemporaryDirectory() as directory:
        out = gridlabd.runInFilesystem(tree, attachments=omd.get('attachments', {}), workDir=directory)
        if 'supply.csv' not in out or 'ERROR' in out['stderr'] or 'FATAL' in out['stderr']:
            raise RuntimeError(out['stderr'])
        return measurements(out['supply.csv']['measured_real_power'][0] / 1000,
                            voltageDrop._readDump(Path(directory, 'volts.csv')))


def opendss_snapshot(omd):
    """Use the OMF feeder converter and retrieve the same quantities in OpenDSS."""
    with TemporaryDirectory() as directory:
        data, notes = voltageDrop.solveOpenDss(omd, directory)
        if notes:
            raise RuntimeError(str(notes))
        return measurements(-opendss.dss.Circuit.TotalPower()[0], data[0])


def assert_match(testcase, gld, dss):
    """Require the same energized node phases and at most 1% relative error."""
    testcase.assertAlmostEqual(gld['kw'], dss['kw'], delta=.01 * abs(gld['kw']))
    testcase.assertTrue(gld['volts'])
    testcase.assertSetEqual(set(gld['volts']), set(dss['volts']))
    for point, expected in gld['volts'].items():
        testcase.assertAlmostEqual(expected, dss['volts'][point], delta=.01 * expected, msg=str(point))


# A settled run with controls: GridLAB-D steps through time until its regulator and capacitor controls stop moving,
# and OpenDSS's snapshot control loop does the same in one solve. Taps may settle one step apart (see
# test_control_engines.ControlEngineTests).
SETTLED = "'2000-01-01 00:25:00'"
CONTROL_CASES = ('OUTPUT_VOLTAGE', 'REMOTE_NODE', 'LINE_DROP_COMP')


def load_controlled_ieee13(control):
    """The loaded IEEE 13 case with its regulator in automatic control and VOLT-controlled capacitors.

    REMOTE_NODE is the GLM's own setting: hold Load671 within 2300 +/- 10 V. OUTPUT_VOLTAGE holds the regulator's own
    output within 2450 +/- 10 V, a test set point. LINE_DROP_COMP uses the IEEE 13 node test feeder's regulator
    settings (IEEE PES Distribution Test Feeders, IEEE 13 Node Test Feeder data, as OpenDSS's IEEE13Nodeckt.dss in
    Distrib/IEEETestCases/13Bus writes them: vreg 122 V, band 2 V, ptratio 20, ctprim 700 A, R 3 V, X 9 V on each
    phase). The shunt capacitors the GLM writes as constant impedance (Load675: 200 kvar per phase; Load611: 100 kvar
    on C, the same file's 600 kvar three-phase and 100 kvar capacitors) become
    capacitor objects in VOLT control. The 675 bank starts open with set points above anything the regulator allows,
    so it must close; the 611 capacitor starts closed with set points below that, so it must open. A third, Cap652
    (a test addition of 1 kvar on Load652's phase A, small enough to leave every tap where it settles without it), starts
    closed with set points well either side of its voltage, so it must hold: between its set points neither engine
    switches a capacitor, and swapping ON and OFF in the mapping would make OpenDSS switch it back and forth. The set
    points are test values chosen to make each switching decision unambiguous, not utility settings.
    """
    tree = feeder.parse(str(STATIC / 'examples/feeders/ieee-13-loaded.glm'))
    omd = {'tree': {str(k): v for k, v in tree.items()}, 'attachments': {}}
    for key, obj in list(omd['tree'].items()):
        kind = obj.get('object')
        if kind in ('recorder', 'voltdump', 'currdump'):
            del omd['tree'][key]
        elif kind == 'regulator_configuration':
            obj.update(Control=control, dwell_time='0')
            if control == 'OUTPUT_VOLTAGE':
                obj.update(band_center='2450', band_width='20')  # A test set point: Node630 within 2440-2460 V.
            elif control == 'LINE_DROP_COMP':
                obj.update(band_center='122', band_width='2', power_transducer_ratio='20', current_transducer_ratio='700',
                           **{f'compensator_{part}_setting_{p}': value for p in 'ABC' for part, value in (('r', '3'), ('x', '9'))})
        elif obj.get('name') in ('Load675', 'Load611'):
            for p in 'ABC':
                obj.pop('constant_impedance_' + p, None)
        elif 'clock' in obj:
            obj.update(starttime="'2000-01-01 00:00:00'", stoptime="'2000-01-01 00:30:00'")
    common = dict(object='capacitor', control='VOLT', control_level='INDIVIDUAL', nominal_voltage='2401.7771',
                  cap_nominal_voltage='2401.7771', dwell_time='0', time_delay='120')
    feeder.insert(omd['tree'], dict(common, name='Cap675', parent='Load675', phases='ABC', phases_connected='ABC', pt_phase='ABC',
                                    capacitor_A='200 kVAr', capacitor_B='200 kVAr', capacitor_C='200 kVAr', switchA='OPEN',
                                    switchB='OPEN', switchC='OPEN', voltage_set_low='2600', voltage_set_high='2700'))
    feeder.insert(omd['tree'], dict(common, name='Cap611', parent='Load611', phases='CN', phases_connected='CN', pt_phase='C',
                                    capacitor_C='100 kVAr', switchC='CLOSED', voltage_set_low='1900', voltage_set_high='2000'))
    # Load652 settles between 2250 V and 2380 V in all three cases on GridLAB-D 4.0 and 6.0.
    feeder.insert(omd['tree'], dict(common, name='Cap652', parent='Load652', phases='AN', phases_connected='AN', pt_phase='A',
                                    capacitor_A='1 kVAr', switchA='CLOSED', voltage_set_low='2050', voltage_set_high='2550'))
    return omd


def gridlabd_settled(omd):
    """Head-end kW, voltages, Reg1 taps and capacitor switch states once GridLAB-D's controls have settled."""
    tree = deepcopy(omd['tree'])
    source, = (obj for obj in tree.values() if obj.get('bustype') == 'SWING')
    source['object'] = 'meter'
    feeder.insert(tree, dict(object='recorder', parent=source['name'], interval='60', property='measured_real_power', file='supply.csv'))
    feeder.insert(tree, dict(object='recorder', parent='Reg1', interval='60', property='tap_A,tap_B,tap_C', file='taps.csv'))
    caps = [obj['name'] for obj in tree.values() if obj.get('object') == 'capacitor']
    for name in caps:
        feeder.insert(tree, dict(object='recorder', parent=name, interval='60', property='switchA,switchB,switchC', file=name + '.csv'))
    feeder.insert(tree, dict(object='voltdump', filename='volts.csv', runtime=SETTLED))
    with TemporaryDirectory() as directory:
        out = gridlabd.runInFilesystem(tree, attachments=omd.get('attachments', {}), workDir=directory)
        if 'supply.csv' not in out or 'ERROR' in out['stderr'] or 'FATAL' in out['stderr']:
            raise RuntimeError(out['stderr'])
        result = measurements(out['supply.csv']['measured_real_power'][-1] / 1000, voltageDrop._readDump(Path(directory, 'volts.csv')))
        # The voltdump is at SETTLED, 25 minutes in; nothing may move in the last ten one-minute samples.
        for name, columns in [('taps.csv', ['tap_' + p for p in 'ABC'])] + [(cap + '.csv', ['switch' + p for p in 'ABC']) for cap in caps]:
            if len({tuple(out[name][column][i] for column in columns) for i in range(-10, 0)}) != 1:
                raise RuntimeError(f'GridLAB-D controls were still moving at the end of the run ({name}).')
        result['taps'] = {p: round(out['taps.csv']['tap_' + p][-1]) for p in 'ABC'}
        # runInFilesystem reads a recorded OPEN as 1.0 and CLOSED as 0.0 (gridlabd._strClean).
        result['switches'] = {(name, p): {1.0: 'OPEN', 0.0: 'CLOSED'}[out[name + '.csv']['switch' + p][-1]] for name in caps for p in 'ABC'}
        return result


def opendss_settled(omd):
    """The same quantities after one OpenDSS snapshot solve of the converter's circuit with RegControls and CapControls."""
    with TemporaryDirectory() as directory:
        path, elements = Path(directory, 'circuit.dss'), {}
        busOf = gldToDss.gldTreeToDss(omd['tree'], str(path), linkElements=elements, controls=True)
        cwd = os.getcwd()
        try:
            opendss.runDSS(str(path), strict=True)  # Any element or property OpenDSS rejects is an error.
        finally:
            opendss.dss.Basic.DataPath(cwd)  # runDSS points OpenDSS at the temporary folder.
            os.chdir(cwd)
        dss = opendss.dss
        if not dss.Solution.Converged():
            raise RuntimeError('OpenDSS did not converge with controls.')
        busVolts = {}
        for node, volt in zip(dss.Circuit.AllNodeNames(), dss.Circuit.AllBusVMag()):
            bus, phase = node.rsplit('.', 1)
            if phase in ('1', '2', '3'):
                busVolts.setdefault(bus, [0.0, 0.0, 0.0])[int(phase) - 1] = volt
        result = measurements(-dss.Circuit.TotalPower()[0], {name: busVolts.get(bus.lower(), [0.0] * 3) for name, bus in busOf.items()})
        config, = (obj for obj in omd['tree'].values() if obj.get('object') == 'regulator_configuration')
        step, typeA = float(config['regulation']) / float(config['raise_taps']), config.get('Type', 'B').upper() == 'A'
        result['taps'] = {}
        for element in elements['Reg1']:
            dss.Transformers.Name(element.split('.', 1)[1])
            dss.Transformers.Wdg(2 if typeA else 1)
            tap = dss.Transformers.Tap()
            result['taps'][element[-1]] = round((tap - 1) / step if typeA else (1 - tap) / step)
        result['switches'] = {}
        for obj in omd['tree'].values():
            if obj.get('object') == 'capacitor':
                for p in 'ABC':
                    name = f"{obj['name']}_{p}".lower()
                    if name in dss.Capacitors.AllNames():
                        dss.Capacitors.Name(name)
                        result['switches'][obj['name'], p] = 'CLOSED' if dss.Capacitors.States()[0] else 'OPEN'
                    else:
                        result['switches'][obj['name'], p] = 'OPEN'
        result['control_iterations'] = dss.Solution.ControlIterations()
        return result
