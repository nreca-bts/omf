import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from omf.models import derInterconnection as der


class InterconnectionPhaseTests(unittest.TestCase):
    def test_line_to_line_override_replaces_zip_base_only_on_that_terminal(self):
        tree = {'1': dict(object='triplex_load', base_power_1='1000', base_power_12='5000',
                          constant_power_12='10')}
        der._applyLoadFile(tree, '1,6000+200j\r\n')
        self.assertEqual(tree['1'], dict(object='triplex_load', base_power_1='1000', constant_power_12='6000+200j'))
        with self.assertRaisesRegex(ValueError, 'triplex object key'):
            der._applyLoadFile({'2': dict(object='load', phases='ABCN')}, '2,4000')

    def test_unbalanced_interconnection_and_triplex_load_uploads(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            der.new(directory)
            inputs = json.loads((path / 'allInputData.json').read_text())
            feeder = path / (inputs['feederName1'] + '.omd')
            omd = json.loads(feeder.read_text())
            tree = omd['tree']
            # Phase A is 6.25% high and B is 3.125% low. Their average with C is within limits.
            tree['171929']['tap_A'] = '10'
            tree['171930'].update(tap_pos_A='10', tap_pos_B='-5', tap_pos_C='0')
            tree['171928']['area'] = '40000 sf'
            site = tree['4020']
            site.update(object='triplex_load', constant_power_12=site.pop('power_12'))
            feeder.write_text(json.dumps(omd))
            (path / inputs['peakLoadDataFileName']).write_text('4020,6000\n')
            (path / inputs['minLoadDataFileName']).write_text('4020,1500\n')

            # Run the real OpenDSS power flows and faults. Omit only map rendering.
            loads = []
            solve = der._powerFlow

            def measure(*args, **kwargs):
                result = solve(*args, **kwargs)
                dss = der.opendss.dss
                dss.Loads.Name(site['name'] + '_12')
                loads.append(dss.Loads.kW())
                return result

            with patch.object(der, '_powerFlow', side_effect=measure), \
                    patch.object(der, '_plot_positions'), patch.object(der, '_draw_plot') as draw:
                draw.return_value.savefig.side_effect = lambda name: Path(name).touch()
                output = der.work(directory, inputs)

            with self.subTest('triplex load'):
                self.assertEqual(loads, [6, 6, 1.5, 1.5])
            with self.subTest('phase voltage'):
                voltage = {row[0]: row[2] for row in output['voltageViolations']
                           if row[5] and row[4] == 'Peak Load, DER On'}
                self.assertAlmostEqual(voltage['node2101121003 A'], 7650, delta=0.1)
                self.assertAlmostEqual(voltage['node2101121003 B'], 6975, delta=0.1)
            with self.subTest('phase flicker'):
                changes = {row[0]: row[1] for row in output['flickerViolations']
                           if row[3] and row[2] == 'Peak Load'}
                self.assertAlmostEqual(changes['node1790318206 C'], 3.29, delta=.02)

    def test_child_uses_only_its_wired_phase_at_a_shared_bus(self):
        tree = {
            '1': dict(object='node', name='source', bustype='SWING', phases='ABCN', nominal_voltage='7200',
                      voltage_A='7200+0j', voltage_B='7800-120d', voltage_C='7200+120d'),
            '2': dict(object='load', name='customer', parent='source', phases='AN',
                      nominal_voltage='7200', constant_power_A='10000'),
        }
        with tempfile.TemporaryDirectory() as path:
            output = der._powerFlow(tree, {}, path)
        self.assertAlmostEqual(output['phaseVolts']['source']['B'], 7800, delta=0.1)
        self.assertEqual(set(output['phaseVolts']['customer']), {'A'})
        self.assertAlmostEqual(output['nodeVolts']['customer'], 7200, delta=0.1)
