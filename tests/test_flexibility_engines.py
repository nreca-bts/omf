"""Compare controlled feeder head demand, its change and every energized voltage offline."""
from copy import deepcopy
from pathlib import Path
import re
import shutil
import tempfile
import unittest

from omf.models import cvrDynamic
from omf.solvers.gridlabd import feeder
from omf.solvers.opendss import flexibility, gldToDss
if __package__:
    from .engine_comparison import FEEDERS, assert_match, gridlabd_snapshot, load_feeder, measurements
else:
    from engine_comparison import FEEDERS, assert_match, gridlabd_snapshot, load_feeder, measurements


def _reference(omd, site, adjustment=0, multiplier=1, kw=0, kvar=0):
    """Apply the same interventions directly to the original GridLAB-D loads."""
    test = deepcopy(omd)
    for obj in test['tree'].values():
        if obj.get('bustype') == 'SWING' and adjustment:
            for phase, v in gldToDss._swingVolts(obj).items():
                v *= 1 + adjustment / 100
                obj['voltage_' + phase] = f'{v.real:.9f}{v.imag:+.9f}j'
        for key, value in obj.items():
            if not re.fullmatch(r'constant_(power|current|impedance)_[ABC]|power_12', key):
                continue
            raw = complex(value.replace(' ', ''))
            if 'impedance' in key and raw.real == 0:
                continue  # Reactive-only shunts are not consumer demand.
            raw = raw / multiplier if 'impedance' in key else raw * multiplier
            if (obj.get('name'), key) == site:
                raw -= 1000 * complex(kw, kvar)
            obj[key] = f'{raw.real:.9f}{raw.imag:+.9f}j'
    return gridlabd_snapshot(test)


def _snapshot(circuit, buses, **options):
    result = circuit.solve(**options)
    lookup = {}
    for node, value in zip(circuit.ctx.Circuit.AllNodeNames(), circuit.ctx.Circuit.AllBusVMag()):
        bus, phase = node.rsplit('.', 1)
        if phase in ('1', '2', '3'):
            lookup.setdefault(bus, [0., 0., 0.])[int(phase) - 1] = value
    return measurements(result['gridKW'], {key: lookup.get(bus.lower(), []) for key, bus in buses.items()})


@unittest.skipUnless(shutil.which('gridlabd'), 'Requires GridLAB-D')
class FlexibilityEngineTests(unittest.TestCase):
    def test_voltage_reduction_dispatch_and_load_reductions(self):
        self.assertEqual(cvrDynamic.feederEngine, 'GridLAB-D')
        # DER at the largest load, connected phase-to-neutral, phase-to-phase, and across a split phase respectively.
        sites = {'ieee13': ('Load675', 'constant_power_A'), 'ieee37fixed': ('ob801', 'constant_power_C'),
                 'Olin Barre LatLon': ('62462091125_A', 'power_12')}
        for name in FEEDERS:
            with self.subTest(feeder=name), tempfile.TemporaryDirectory() as folder:
                omd = load_feeder(name)
                # Preserve the sub-kW change in losses on the constant-power co-op feeder.
                feeder.insert(omd['tree'], {'#set': 'double_format=%.9lf'})
                path = Path(folder, 'test.dss')
                buses = gldToDss.gldTreeToDss(omd['tree'], str(path))
                circuit = flexibility.Circuit(path.read_text())
                ref = _reference(omd, sites[name])
                base = _snapshot(circuit, buses)
                assert_match(self, ref, base)
                for intervention in [dict(adjustment=-2), dict(multiplier=.90),
                                     dict(multiplier=.95), dict(kw=5, kvar=2)]:
                    with self.subTest(**intervention):
                        target = _reference(omd, sites[name], **intervention)
                        actual = _snapshot(circuit, buses, **intervention)
                        assert_match(self, target, actual)
                        reduction = ref['kw'] - target['kw']
                        self.assertAlmostEqual(base['kw'] - actual['kw'], reduction, delta=abs(reduction) * .01)
