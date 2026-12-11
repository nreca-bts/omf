"""Round trips and graph operations on feeder trees from GLM and JSON."""
import json
import unittest

from omf.solvers.gridlabd import feeder


class FeederTests(unittest.TestCase):
    def test_quoted_delimiters_and_comments(self):
        source = ('object\nrecorder {\n file "house  1;{A}.csv"; // comment\n'
                  ' property "https://example.test/v";\n} // end')
        expected = {0: dict(object="recorder", file='"house  1;{A}.csv"',
                            property='"https://example.test/v"')}
        tree = feeder.parse(source, False)
        self.assertEqual(tree, expected)
        self.assertEqual(feeder.parse(feeder.write(tree), False), expected)

    def test_schedule_last_value_survives_repeated_exports(self):
        for ending in ('', ';'):
            source = 'schedule LIGHTS { * 0 * * * 0.4; * 1 * * * 0.58' + ending + ' }'
            tree = feeder.parse(source, False)
            self.assertIn('0.58', tree[0]['cron'])
            self.assertEqual(feeder.parse(feeder.write(tree), False), tree)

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
