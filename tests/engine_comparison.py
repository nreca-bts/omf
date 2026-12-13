"""Paired, offline GridLAB-D/OpenDSS snapshots of the same OMF feeder."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from omf.models import voltageDrop
from omf.solvers import gridlabd, opendss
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
