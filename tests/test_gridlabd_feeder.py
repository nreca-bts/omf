"""Round trips and graph operations on feeder trees from GLM and JSON."""
import json
from pathlib import Path
import tempfile
import unittest

from omf.solvers.gridlabd import feeder, loadModelingAmi


class FeederTests(unittest.TestCase):
    def test_quoted_delimiters_and_comments(self):
        source = ('object\nrecorder {\n file "house  1;{A}.csv"; // comment\n'
                  ' property "https://example.test/v";\n} // end')
        expected = {0: dict(object="recorder", file='"house  1;{A}.csv"',
                            property='"https://example.test/v"')}
        tree = feeder.parse(source, False)
        self.assertEqual(tree, expected)
        self.assertEqual(feeder.parse(feeder.write(tree), False), expected)

    def test_player_declarations_from_calibrated_feeders(self):
        legacy = {"class": "player", "variable_types": ["double"], "variable_names": ["value"]}
        parsed = feeder.parse("class player { double value; };", False)
        self.assertEqual(feeder.parse(feeder.sortedWrite({"1": legacy}), False), parsed)
        self.assertEqual(feeder.parse(feeder.write(parsed), False), parsed)

        legacy.update(variable_types=["double", "double"], variable_names=["p", "q"])
        self.assertEqual(feeder.write({0: legacy}).split(), "class player { double p; double q; };".split())
        legacy["variable_names"].pop()
        with self.assertRaisesRegex(ValueError, "type and name"):
            feeder.write({0: legacy})

    def test_schedule_last_value_survives_repeated_exports(self):
        for ending in ('', ';'):
            source = 'schedule LIGHTS { * 0 * * * 0.4; * 1 * * * 0.58' + ending + ' }'
            tree = feeder.parse(source, False)
            self.assertIn('0.58', tree[0]['cron'])
            self.assertEqual(feeder.parse(feeder.write(tree), False), tree)

    def test_grouped_schedule_preserves_all_blocks_and_next_object(self):
        source = ('schedule LIGHTS { { * 0 * 4-9 1-5 0.38 } { * 0 * 4-9 6-0 0.41; } }; '
                  'object load { name site; }')
        tree = feeder.parse(source, False)
        self.assertEqual(tree[0]['cron'], '{ * 0 * 4-9 1-5 0.38 } { * 0 * 4-9 6-0 0.41 ; }')
        self.assertEqual(tree[1], dict(object='load', name='site'))
        self.assertEqual(feeder.parse(feeder.sortedWrite(tree), False), tree)
        with self.assertRaisesRegex(ValueError, 'Unclosed GLM schedule'):
            feeder.parse('schedule LIGHTS { { * 0 * * * 0.4 }', False)
        with self.assertRaisesRegex(ValueError, 'Incomplete GLM statement'):
            feeder.parse('XXX', False)

    def test_line_directives_do_not_absorb_the_next_declaration(self):
        source = ('#set profiler=1\n#set iteration_limit=100000;\n'
                  '#include "a b.glm" // definitions\nmodule tape;\n')
        tree = feeder.parse(source, False)
        self.assertEqual([entry['argument'] for entry in tree.values()],
                         ['profiler=1', 'iteration_limit=100000', '"a b.glm"', 'tape'])
        self.assertEqual(feeder.parse(feeder.sortedWrite(tree), False), tree)

    def test_insert_does_not_overwrite_a_numeric_key_on_save(self):
        tree = feeder.parse('module tape; module powerflow;', False)
        for source in (tree, json.loads(json.dumps(tree))):
            feeder.insert(source, {'omftype': 'module', 'argument': 'climate'}, 0)
            restored = json.loads(json.dumps(source))
            self.assertEqual(feeder.rekey(source), restored)
            self.assertEqual([restored[str(i)]['argument'] for i in range(3)],
                             ['climate', 'tape', 'powerflow'])
        empty = {}
        feeder.insert(empty, {'omftype': 'module', 'argument': 'powerflow'})
        self.assertEqual(empty['0']['argument'], 'powerflow')

    def test_legacy_ami_export_and_reimport_prefer_actual_player_filename(self):
        name = 'player_site_A.csv'
        tree = {'1': dict(object='load', name='site'),
                '2': dict(object='player', parent='site', property='constant_power_A', file=name)}
        old = '2020-01-01 00:00:00 GMT,15+-3j'
        attachments = {name + '.player': old, 'other.csv.player': 'unrelated'}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            omd = root / 'feeder.omd'
            omd.write_text(json.dumps({'tree': tree, 'attachments': attachments}))
            feeder.omdToGlm(omd, root)
            self.assertEqual((root / name).read_text(), '2020-01-01 00:00:00 GMT,15-3j')
            self.assertEqual((root / 'other.csv.player').read_text(), 'unrelated')
            self.assertEqual(json.loads(omd.read_text())['attachments'], attachments)
            feeder.writeAttachments(root, {**attachments, name: 'current'}, tree)
            self.assertEqual((root / name).read_text(), 'current')

            readings = root / 'meter.csv'
            readings.write_text('meterName,phase,readDateTime,wh,var\nsite,A,2020-01-01 00:00:00 GMT,42,5\n')
            loadModelingAmi.writeNewGlmAndPlayers(omd, readings, root / 'amiOutput')
            saved = json.loads(omd.read_text())
            self.assertEqual(saved['attachments'], {name: '2020-01-01 00:00:00 GMT,42+5j\n',
                                                    'other.csv.player': 'unrelated'})
            self.assertEqual([o['file'] for o in saved['tree'].values() if o.get('object') == 'player'], [name])
