"""Regulator and capacitor controls: the converter's RegControl and CapControl mapping, and GridLAB-D against OpenDSS."""
from copy import deepcopy
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from omf.solvers import gridlabd, opendss
from omf.solvers.opendss import gldToDss
if __package__:
    from .engine_comparison import CONTROL_CASES, gridlabd_settled, load_controlled_ieee13, opendss_settled
else:
    from engine_comparison import CONTROL_CASES, gridlabd_settled, load_controlled_ieee13, opendss_settled

STEP = 0.10 / 16  # IEEE 13's regulator: regulation 0.10 over 16 raise taps.


def _convert(tree, **options):
    with TemporaryDirectory() as folder:
        path = Path(folder, 'circuit.dss')
        gldToDss.gldTreeToDss(tree, str(path), **options)
        return path.read_text().splitlines()


def _solve(tree, **options):
    """Solve the converted tree in OpenDSS and return {bus.node: volts}."""
    with TemporaryDirectory() as folder:
        path = Path(folder, 'circuit.dss')
        gldToDss.gldTreeToDss(tree, str(path), **options)
        cwd = os.getcwd()
        try:
            opendss.runDSS(str(path), strict=True)
            return dict(zip(opendss.dss.Circuit.AllNodeNames(), opendss.dss.Circuit.AllBusVMag()))
        finally:
            opendss.dss.Basic.DataPath(cwd)
            os.chdir(cwd)


def _line(lines, start):
    found = [line for line in lines if line.startswith(start)]
    if len(found) != 1:
        raise AssertionError(f'{len(found)} lines start with {start!r}')
    return dict(part.split('=', 1) for part in found[0].split()[2:] if '=' in part)


class ControlMappingTests(unittest.TestCase):
    def test_default_conversion_has_no_controls(self):
        lines = _convert(load_controlled_ieee13('REMOTE_NODE')['tree'])
        self.assertFalse([line for line in lines if 'regcontrol' in line or 'capcontrol' in line or 'maxcontroliter' in line])
        # The 675 bank starts open, so the default snapshot leaves it out, and the closed 611 and 652 capacitors stay in.
        self.assertEqual([line.split()[1] for line in lines if 'object=capacitor.' in line],
                         ['object=capacitor.Cap611_C', 'object=capacitor.Cap652_A'])

    def test_remote_node_regulator_and_volt_capacitors(self):
        lines = _convert(load_controlled_ieee13('REMOTE_NODE')['tree'], controls=True)
        control = _line(lines, 'new object=regcontrol.Reg1_A_control')
        self.assertEqual(control, {'transformer': 'Reg1_A', 'winding': '2', 'tapwinding': '1', 'vreg': '2300', 'band': '20',
                                   'bus': 'Load671.1', 'ptratio': '1', 'delay': '30', 'tapdelay': '30'})
        # Type B, the default: the tap is on winding 1, so output over input is 1 / tap, over GridLAB-D's tap range.
        winding = _line(lines, 'new object=transformer.Reg1_A')
        self.assertEqual((winding['taps'], winding['wdg'], winding['numtaps']), ('[1,1]', '1', '32'))
        self.assertAlmostEqual(float(winding['maxtap']), 1.1)
        self.assertAlmostEqual(float(winding['mintap']), 0.9)
        # Each open phase is written switched off, and each phase in pt_phase gets its own CapControl.
        self.assertIn('states=[0]', next(line for line in lines if line.startswith('new object=capacitor.Cap675_B')))
        cap = _line(lines, 'new object=capcontrol.Cap675_B_control')
        self.assertEqual(cap, {'element': 'capacitor.Cap675_B', 'terminal': '1', 'capacitor': 'Cap675_B', 'type': 'voltage',
                               'on': '2600', 'off': '2700', 'ptratio': '1', 'ptphase': '1', 'delay': '120', 'delayoff': '120',
                               'deadtime': '0'})
        self.assertNotIn('states=', next(line for line in lines if line.startswith('new object=capacitor.Cap611_C')))
        self.assertLess(lines.index('set maxcontroliter=100'), lines.index(next(line for line in lines if 'regcontrol' in line)))

    def test_line_drop_compensation_and_output_voltage(self):
        lines = _convert(load_controlled_ieee13('LINE_DROP_COMP')['tree'], controls=True)
        control = _line(lines, 'new object=regcontrol.Reg1_C_control')
        self.assertEqual({key: control[key] for key in ('vreg', 'band', 'ptratio', 'ctprim', 'r', 'x')},
                         {'vreg': '122', 'band': '2', 'ptratio': '20', 'ctprim': '700', 'r': '3', 'x': '9'})
        self.assertNotIn('bus', control)
        control = _line(_convert(load_controlled_ieee13('OUTPUT_VOLTAGE')['tree'], controls=True), 'new object=regcontrol.Reg1_B_control')
        self.assertEqual({key: control.get(key) for key in ('vreg', 'band', 'ptratio', 'bus', 'ctprim')},
                         {'vreg': '2450', 'band': '20', 'ptratio': '1', 'bus': None, 'ctprim': None})

    def test_regulator_delays(self):
        # GridLAB-D (regulator.cpp) waits dwell_time + time_delay before a phase's first tap change, and until both its
        # dwell and mechanical timers expire, the longer of the two, between later ones.
        tree = load_controlled_ieee13('REMOTE_NODE')['tree']
        next(obj for obj in tree.values() if obj.get('object') == 'regulator_configuration').update(dwell_time='60', time_delay='30')
        control = _line(_convert(tree, controls=True), 'new object=regcontrol.Reg1_A_control')
        self.assertEqual((control['delay'], control['tapdelay']), ('90', '60'))

    def test_line_drop_compensation_without_transducer_ratios(self):
        # GridLAB-D (regulator.cpp) leaves the compensation out when current_transducer_ratio is 0. A power_transducer_ratio
        # of 0 would divide the voltage by 0 in either engine.
        tree = load_controlled_ieee13('LINE_DROP_COMP')['tree']
        config = next(obj for obj in tree.values() if obj.get('object') == 'regulator_configuration')
        config['current_transducer_ratio'] = '0'
        control = _line(_convert(tree, controls=True), 'new object=regcontrol.Reg1_A_control')
        self.assertEqual({key: control.get(key) for key in ('vreg', 'ptratio', 'ctprim', 'r', 'x')},
                         {'vreg': '122', 'ptratio': '20', 'ctprim': None, 'r': None, 'x': None})
        config['power_transducer_ratio'] = '0'
        with self.assertRaisesRegex(ValueError, 'power_transducer_ratio'):
            _convert(tree, controls=True)

    def test_type_a_taps_on_winding_two(self):
        tree = load_controlled_ieee13('OUTPUT_VOLTAGE')['tree']
        for obj in tree.values():
            if obj.get('object') == 'regulator_configuration':
                obj.update(Type='A', lower_taps='8', tap_pos_A='4')
        lines = _convert(tree, controls=True)
        winding = _line(lines, 'new object=transformer.Reg1_A')
        self.assertEqual((winding['taps'], winding['wdg'], winding['numtaps']), (f'[1,{1 + 4 * STEP:.9g}]', '2', '24'))
        self.assertAlmostEqual(float(winding['maxtap']), 1.1)
        self.assertAlmostEqual(float(winding['mintap']), 1 - 8 * STEP)
        self.assertEqual(_line(lines, 'new object=regcontrol.Reg1_A_control')['tapwinding'], '2')

    def test_held_taps_solve_as_the_manual_conversion(self):
        # With a band too wide to act, the controlled windings must hold GridLAB-D's ratio at each tap, as MANUAL does.
        for kind in ('A', 'B'):
            tree = load_controlled_ieee13('OUTPUT_VOLTAGE')['tree']
            for obj in tree.values():
                if obj.get('object') == 'regulator_configuration':
                    obj.update(Type=kind, band_width='5000', tap_pos_A='10', tap_pos_B='-8', tap_pos_C='11')
                if obj.get('object') == 'capacitor':
                    obj['voltage_set_low'], obj['voltage_set_high'] = '1', '9999'  # Never switch.
            manual = deepcopy(tree)
            for obj in manual.values():
                if obj.get('object') == 'regulator_configuration':
                    obj['Control'] = 'MANUAL'
            held, fixed = _solve(tree, controls=True), _solve(manual, controls=True)
            self.assertSetEqual(set(held), set(fixed))
            # The 1e-4 ohm winding resistance sits on the other side of a winding 1 tap, which moves results by ~2e-6.
            for node, volts in fixed.items():
                self.assertAlmostEqual(held[node], volts, delta=1e-5 * volts + 1e-9, msg=(kind, node))

    def test_unmapped_controls_raise(self):
        cases = {'regulator_configuration': [dict(control_level='BANK'), dict(reverse_flow_control='LOCK_NEVER'),
                                             dict(connect_type='OPEN_DELTA_ABBC')],
                 'capacitor': [dict(control='VAR'), dict(remote_sense='Load671'), dict(control_level='BANK', pt_phase='AB')]}
        for kind, changes in cases.items():
            for change in changes:
                tree = load_controlled_ieee13('REMOTE_NODE')['tree']
                target = next(obj for obj in tree.values() if obj.get('object') == kind)
                target.update(change)
                with self.subTest(kind=kind, change=change), self.assertRaises(ValueError):
                    _convert(tree, controls=True)
                _convert(tree)  # The default snapshot conversion does not need a mapping.

    def test_deadband_set_points(self):
        # GridLAB-D 6 (capacitor.cpp) replaces the two set points with voltage_deadband_center -/+ voltage_deadband / 2
        # when both are positive. GridLAB-D 4.0 has neither property.
        tree = load_controlled_ieee13('REMOTE_NODE')['tree']
        next(obj for obj in tree.values() if obj.get('name') == 'Cap675').update(voltage_deadband_center='2500', voltage_deadband='40')
        cap = _line(_convert(tree, controls=True), 'new object=capcontrol.Cap675_A_control')
        self.assertEqual((cap['on'], cap['off']), ('2480', '2520'))

    def test_bank_capacitor_switches_on_its_sensed_phase(self):
        tree = load_controlled_ieee13('REMOTE_NODE')['tree']
        next(obj for obj in tree.values() if obj.get('name') == 'Cap675').update(control_level='BANK', pt_phase='B')
        lines = _convert(tree, controls=True)
        for phase in 'ABC':
            self.assertEqual(_line(lines, f'new object=capcontrol.Cap675_{phase}_control')['element'], 'capacitor.Cap675_B')


def _gridlabd_available():
    """A GridLAB-D that gridlabd.gridlabdCommand can start: OMF_GRIDLABD, a gridlabd command or the gridlabd 6 package."""
    return bool(os.environ.get('OMF_GRIDLABD', '').strip() or shutil.which('gridlabd') or gridlabd._packageVersion())


@unittest.skipUnless(_gridlabd_available(), 'Requires GridLAB-D (a gridlabd command or the gridlabd Python package)')
class ControlEngineTests(unittest.TestCase):
    """GridLAB-D runs until its controls settle; OpenDSS settles them in one snapshot solve with the converter's controls.

    Final taps may differ by one step: GridLAB-D's first move jumps ceil((band_center - V) / (band_center * step)) taps
    and then moves one tap per time_delay (regulator.cpp), while OpenDSS's static control loop moves 70% of the needed
    change, at least one tap, per iteration (RegControl.pas). Both stop at the first tap inside the band, and when two
    positions fit in the band they can stop at different ones (this happens on phase C with line drop compensation and
    GridLAB-D 6.0, whose control voltages are 122.05 V and 122.95 V at taps 10 and 11, both within 121-123 V). So taps
    must agree within one step, capacitor switches exactly, head-end kW within 1%, and each voltage within 1% plus
    one regulator step (0.625%) for each step the taps differ.
    """

    def test_settled_taps_switches_and_voltages(self):
        for case in CONTROL_CASES:
            with self.subTest(control=case):
                omd = load_controlled_ieee13(case)
                gld, dss = gridlabd_settled(omd), opendss_settled(omd)
                apart = max(abs(gld['taps'][p] - dss['taps'][p]) for p in 'ABC')
                self.assertLessEqual(apart, 1, (gld['taps'], dss['taps']))
                self.assertEqual(gld['switches'], dss['switches'])
                # Cap675 and Cap611 must have switched, so the case exercises each set point.
                self.assertEqual({p: gld['switches']['Cap675', p] for p in 'ABC'}, dict.fromkeys('ABC', 'CLOSED'))
                self.assertEqual(gld['switches']['Cap611', 'C'], 'OPEN')
                self.assertEqual(gld['switches']['Cap652', 'A'], 'CLOSED')  # Inside its band, so it holds.
                self.assertAlmostEqual(gld['kw'], dss['kw'], delta=.01 * gld['kw'])
                self.assertSetEqual(set(gld['volts']), set(dss['volts']))
                tolerance = .01 + STEP * apart
                for point, expected in gld['volts'].items():
                    self.assertAlmostEqual(expected, dss['volts'][point], delta=tolerance * expected, msg=str(point))


if __name__ == '__main__':
    unittest.main()
