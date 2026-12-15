"""Round trips and graph operations on feeder trees from GLM and JSON."""
import json
from pathlib import Path
import shutil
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



def _node(**extra):
    return dict(object='node', name='n1', phases='ABCN', nominal_voltage='7200', **extra)


class GlmWriterSafetyTests(unittest.TestCase):
    """A stored tree can come from any upload or editor save, so the GLM writer refuses what GridLAB-D would run as a
    command or use to reach files outside the run folder. The payloads here only call the shell's true or echo."""

    def assertRefused(self, tree, pattern):
        for writer in (feeder.sortedWrite, feeder.write, feeder.checkTree):
            with self.subTest(writer=writer.__name__, tree=tree), self.assertRaisesRegex(ValueError, pattern):
                writer(tree)

    def test_parsed_macros_and_statements_are_refused(self):
        for line in ('#system true', '#start true', '#exec true', '#python true', '#wget x', '#setenv X=1',
                     '#binpath x', '#option server', '#ifdef X', '#print x', '#input "x.csv"', '#include <x.h>',
                     '#include [x]', 'script on_init true;', 'import powerflow "x.xml";', 'link "x.txt";',
                     'global double x 1.0;', 'filter f(z) = 1;', 'module mysql;', 'module connection;'):
            tree = feeder.parse('module powerflow;\n' + line + '\nobject node { name n1; };', False)
            self.assertRefused(tree, 'Refusing .* in a GLM')
        self.assertRefused({'1': {'omftype': '#system', 'argument': 'true'}}, "omftype '#system'")
        self.assertRefused({'1': {'instance': 'instance'}}, 'not a GridLAB-D statement')
        self.assertRefused({'1': {'omfEmbeddedConfigObject': 'extern "C" int f()'}}, 'object type')
        # Only embedded objects nest, since a nested directive would start its own line.
        self.assertRefused({'1': _node(child={'omftype': '#set', 'argument': 'profiler=1'})}, 'not an embedded object')

    def test_values_that_end_a_statement_are_refused(self):
        for value in ('a;\n#system true', 'a; }; script on_init true; object node { name b', 'a\n}',
                      "'a; }; script on_init true; object node { name b'", 'a"b', '${HOME}', 'a\\', 'a\rb', '{a}'):
            self.assertRefused({'1': _node(groupid=value)}, "object 'node' named 'n1'.*groupid")
        for key in ('a;b', 'a{', '#system', 'x\ny', ' x', 'x ', 'a  b', 'a"b', "a'b", 'a$b', ''):
            self.assertRefused({'1': _node(**{key: 'x'})}, 'not a GridLAB-D property name')
        self.assertRefused({'1': _node(comment='script on_init true;')}, 'comment must be one line')
        self.assertRefused({'1': _node(comment='// note\n#system true')}, 'comment must be one line')
        self.assertRefused({'1': _node(comment='// note \\')}, 'comment must be one line')
        for kind in ('node { } script', 'node;', '"node', '!"node"'):
            self.assertRefused({'1': dict(_node(), object=kind)}, 'not a GridLAB-D object type')
        for module in ('tape; script', 'mysql', 'glxmatlab', 'connection'):
            self.assertRefused({'1': {'module': module}}, 'module that OMF loads')
            self.assertRefused({'1': {'omftype': 'module', 'argument': module}}, 'module that OMF loads')
        self.assertRefused({'1': {'module': 'tape', 'gnuplot_path': 'true'}}, 'program')
        self.assertRefused({'1': {'object': 'recorder', 'plotcommands': '"x"'}}, 'program')
        self.assertRefused({'1': {'clock': 'clock', 'timezone': 'PST+8PDT;\n#system true'}}, 'timezone')
        for cron in ('* * * * * 1 }; script on_init true; schedule s {', '* * * * * 1\n#system true', '{ * * * * * 1',
                     '* * * * * 1 // }', '* * * * * "1"'):
            self.assertRefused({'1': {'object': 'schedule', 'name': 's', 'cron': cron}}, 'schedule may hold only')
        for body in ('{ double x; intrinsic init (OBJECT *p) { return 1; }; }', '{ code x; }', 'double x;'):
            self.assertRefused({'1': {'omftype': 'class player', 'argument': body}}, 'class block')
        self.assertRefused({'1': {'class': 'player', 'variable_types': ['code'], 'variable_names': ['x']}}, 'player class')
        # Quoted delimiters are literal to GridLAB-D, as in a recloser's time-current curve.
        self.assertIn('"0.1,1;0.2,2"', feeder.sortedWrite({'1': _node(fastTCC='"0.1,1;0.2,2"')}))

    def test_a_shortened_name_keeps_its_quotes_whole(self):
        # The writer cuts a name longer than 62 characters, which must not leave half of a double-quoted part.
        self.assertRefused({'1': dict(_node(), name='n' * 55 + '"a; }; b c d e f"')}, 'name')
        with self.assertWarns(RuntimeWarning):
            self.assertIn('\tname ' + 'n' * 62 + ';', feeder.sortedWrite({'1': dict(_node(), name='n' * 70)}))

    def test_globals_and_includes(self):
        for argument in ('savefile=/tmp/x.xml', 'savefile=..', 'dumpfile=x.xml', 'include=x', 'workdir=x',
                         'browser=true', 'profiler=1;\n#system true', 'modelname=${HOME}', 'double_format=%s',
                         'double_format=%n', 'double_format=%999lg', 'complex_format=%lg%lg%lg%lg%lg'):
            for kind in ('#set', '#define'):
                self.assertRefused({'1': {'omftype': kind, 'argument': argument}}, kind)
                self.assertRefused({'1': {kind: argument}}, kind)
        for argument in ('"../x.glm"', '"/x.glm"', '"a/b.glm"', '<x.glm>', 'x.glm', '"x.glm"; #system true', '"x.h"',
                         '"x"', '"x.csv"', 'using(savefile=x) "x.glm"'):
            self.assertRefused({'1': {'omftype': '#include', 'argument': argument}}, '#include')
        self.assertRefused({'1': {'#include': '../x.glm'}}, '#include')
        # The forms that the bundled feeders and the models use.
        allowed = {'1': {'omftype': '#set', 'argument': 'profiler=1module assert'},
                   '2': {'#set': 'savefile=tmp_solved.xml'}, '3': {'#set': 'double_format=%.9lf'},
                   '4': {'omftype': '#set', 'argument': 'complex_format=%+.12lg%+.12lg%c'},
                   '5': {'omftype': '#include', 'argument': '"schedules.glm"'},
                   '6': {'omftype': 'module', 'argument': 'tape'},
                   '7': {'omftype': 'class auction', 'argument': '{\n\tdouble my_avg ; double my_std;\n}'},
                   '8': {'object': 'schedule', 'name': 'LIGHTS', 'cron': '{ * 0 * 4-9 1-5 0.38 } { * 0 * 4-9 6-0 0.41 ; }'},
                   '9': {'module': 'powerflow', 'solver_method': 'NR'},
                   '10': {'clock': 'clock', 'timezone': 'PST+8PDT', 'starttime': "'2000-01-01 00:00:00'"},
                   '11': dict(_node(), comment='// a note'),
                   '12': {'object': 'transformer', 'name': 't1', 'configuration': {
                       'omfEmbeddedConfigObject': 'configuration object transformer_configuration', 'power_rating': '50'}}}
        self.assertEqual(feeder.sortedWrite(allowed), (
            '#set profiler=1module assert;\n#set savefile=tmp_solved.xml\n\n#set double_format=%.9lf\n\n'
            '#set complex_format=%+.12lg%+.12lg%c;\n#include "schedules.glm";\nmodule tape;\n'
            'class auction {\n\tdouble my_avg ; double my_std;\n};\n'
            'schedule LIGHTS {\n{ * 0 * 4-9 1-5 0.38 } { * 0 * 4-9 6-0 0.41 ; }\n};\n\n'
            'module powerflow {\n\tsolver_method NR;\n};\n\n'
            "clock {\n\ttimezone PST+8PDT;\n\tstarttime '2000-01-01 00:00:00';\n};\n\n"
            'object node {\n\tname n1;\n\tphases ABCN;\n\tnominal_voltage 7200;\n// a note\n};\n\n'
            'object transformer {\n\tname t1;\nconfiguration object transformer_configuration {\n\tpower_rating 50;\n};\n};\n\n'))

    def test_bundled_key_and_type_forms_still_write(self):
        # OpenDSS trees and a load-modeling example hold these. None can end a statement, so they write as before.
        tree = {'1': dict(_node(), **{'Full address': '1 Main St, Town', 'panel.energy': '0', 'property': '"a//b"'}),
                '2': {'object': '!CMD', 'name': 'clear', '!CMD': 'new', '%r': "['1', '2']", '!FROCODE': 'x'},
                '3': {'object': '"vsource.source"', 'name': 'source'}, '4': {'object': 'node:76', 'name': 'n76'}}
        self.assertEqual(feeder.sortedWrite(tree), (
            'object node {\n\tname n1;\n\tphases ABCN;\n\tnominal_voltage 7200;\n\tFull address 1 Main St, Town;\n'
            '\tpanel.energy 0;\n\tproperty "a//b";\n};\n\n'
            "object !CMD {\n\tname clear;\n\t!CMD new;\n\t%r ['1', '2'];\n\t!FROCODE x;\n};\n\n"
            'object "vsource.source" {\n\tname source;\n};\n\nobject node:76 {\n\tname n76;\n};\n\n'))

    def test_file_names_stay_in_the_run_folder(self):
        for name in ('/tmp/x.csv', '../x.csv', 'sub/../../x.csv', '~/x.csv', '"/tmp/x.csv"', 'plot:/tmp/x.csv',
                     'C:/x.csv', ' /tmp/x.csv'):
            self.assertRefused({'1': {'object': 'recorder', 'name': 'r1', 'file': name}}, "named 'r1'.*file")
        self.assertRefused({'1': {'object': 'climate', 'tmyfile': '../climate.tmy2'}}, 'tmyfile')
        self.assertRefused({'1': {'object': 'voltdump', 'filename': '/tmp/v.csv'}}, 'filename')
        self.assertRefused({'1': {'module': 'powerflow', 'NR_matrix_file': '/tmp/m.txt'}}, 'NR_matrix_file')
        for name in ('x.csv', 'sub/x.csv', '"climate.tmy2"', 'trip37 xVoltDump.csv', 'Regulator_r(a:b).csv'):
            self.assertIn(name, feeder.sortedWrite({'1': {'object': 'recorder', 'file': name}}))
        # GridLAB-D reads (condition) ? name : name as a choice between the two names.
        for name in ('(1) ? x.csv : y.csv', 'x?.csv'):
            self.assertRefused({'1': {'object': 'recorder', 'name': 'r1', 'file': name}}, r"named 'r1'.*file.*holds \?")
        # Properties that name a file without saying so in their names.
        for kind, key in (('violation_recorder', 'summary'), ('evcharger', 'demand_profile'),
                          ('windturb_dg', 'power_curve_csv')):
            for name in ('/tmp/x.csv', '../x.csv'):
                self.assertRefused({'1': {'object': kind, 'name': 'o1', key: name}}, f"named 'o1'.*{key}.*outside")
            self.assertIn(f'\t{key} x.csv;', feeder.sortedWrite({'1': {'object': kind, key: 'x.csv'}}))

    def test_module_blocks_change_only_simulation_settings(self):
        # GridLAB-D hands every name and value in a module block to the module, and some settings name a library.
        for module, key in (('powerflow', 'lu_solver'), ('powerflow', 'deltamode_extra_function'), ('powerflow', 'x'),
                            ('tape', 'library'), ('climate', 'solver_method')):
            self.assertRefused({'1': {'module': module, key: 'x'}}, f"module '{module}'.*'{key}' is not a {module} setting")
        # The settings that the bundled feeders and OMF's models change, GridLAB-D's own module statements, and the
        # circuit editor's coordinates, which the writer leaves out.
        allowed = {'1': {'module': 'powerflow', 'solver_method': 'NR', 'NR_iteration_limit': '50',
                         'convergence_error_handling': '1', 'default_maximum_voltage_error': '1e-6',
                         'line_capacitance': 'true', 'line_limits': 'false', 'maximum_voltage_error': '1e-6',
                         'NR_matrix_file': 'm.txt'},
                   '2': {'module': 'reliability', 'maximum_event_length': '18000', 'report_event_log': 'false'},
                   '3': {'module': 'residential', 'implicit_enduses': 'NONE', 'major': '4', 'minor': '0'},
                   '4': {'module': 'tape', 'latitude': '1', 'longitude': '2'}}
        self.assertEqual(feeder.sortedWrite(allowed), (
            'module powerflow {\n\tsolver_method NR;\n\tNR_iteration_limit 50;\n\tconvergence_error_handling 1;\n'
            '\tdefault_maximum_voltage_error 1e-6;\n\tline_capacitance true;\n\tline_limits false;\n'
            '\tmaximum_voltage_error 1e-6;\n\tNR_matrix_file m.txt;\n};\n\n'
            'module reliability {\n\tmaximum_event_length 18000;\n\treport_event_log false;\n};\n\n'
            'module residential {\n\timplicit_enduses NONE;\n\tmajor 4;\n\tminor 0;\n};\n\n'
            'module tape {\n};\n\n'))

    def test_tape_objects_write_only_plain_files(self):
        # A tape object's mode, or the type before a collector's file name, picks a library; plot starts gnuplot.
        for kind in ('recorder', 'tape.recorder', 'recorder:3', 'player', 'shaper', 'histogram', 'multi_recorder'):
            for mode in ('plot', '"plot"', 'memory', '(1) ? plot : file', ''):
                self.assertRefused({'1': {'object': kind, 'name': 'r1', 'mode': mode}}, "named 'r1'.*mode .* is not file")
        self.assertRefused({'1': dict(_node(), recorder={'omfEmbeddedConfigObject': 'x object recorder', 'mode': 'plot'})},
                           'mode .* is not file')
        for kind in ('collector', 'multi_recorder'):
            for name in ('plot:x.csv', '"plot":x.csv', ' plot :x.csv', 'memory:x.csv', ':x.csv'):
                self.assertRefused({'1': {'object': kind, 'name': 'c1', 'file': name}}, "named 'c1'.*file.*output type")
        allowed = {'1': {'object': 'recorder', 'mode': 'file', 'file': 'a:b.csv'},
                   '2': {'object': 'player', 'mode': '"file"', 'file': 'p.player'},
                   '3': {'object': 'collector', 'file': 'file:c.csv'}, '4': {'object': 'collector', 'file': 'c.csv'},
                   '5': {'object': 'voltdump', 'mode': 'rect'}, '6': {'object': 'currdump', 'mode': 'polar'},
                   '7': {'object': '!CMD', 'mode': 'snap'}}
        self.assertEqual(feeder.sortedWrite(allowed), (
            'object recorder {\n\tmode file;\n\tfile a:b.csv;\n};\n\n'
            'object player {\n\tmode "file";\n\tfile p.player;\n};\n\n'
            'object collector {\n\tfile file:c.csv;\n};\n\nobject collector {\n\tfile c.csv;\n};\n\n'
            'object voltdump {\n\tmode rect;\n};\n\nobject currdump {\n\tmode polar;\n};\n\n'
            'object !CMD {\n\tmode snap;\n};\n\n'))

    def test_values_that_gridlabd_expands_are_refused(self):
        # GridLAB-D replaces {name} between backticks with a global or property and drops the backticks.
        for value in ('`x`', 'a`b'):
            self.assertRefused({'1': _node(groupid=value)}, "named 'n1'.*groupid .* backtick")
        self.assertRefused({'1': {'object': 'recorder', 'name': 'r1', 'file': '`x.csv`'}}, "named 'r1'.*file .* backtick")

    def test_long_lines_with_a_macro_sign_or_comment_are_refused(self):
        # GridLAB-D reads a line in pieces of at most 10239 bytes and handles each piece as a line of its own.
        for extra in ({'groupid': 'a' * 10000 + '#'}, {'groupid': '#' + 'a' * 10000}, {'groupid': 'a' * 10000 + '//b'},
                      {'k' * 10000: '#'}, {'comment': '// ' + 'a' * 10000}):
            self.assertRefused({'1': _node(**extra)}, "named 'n1'.* bytes long and holds # or //")
        self.assertRefused({'1': {'omftype': '#set', 'argument': 'dateformat=' + 'a' * 10000 + '#'}}, 'bytes long')
        # Shorter lines, and long lines without # or //, such as a large schedule's rules, read the same in pieces.
        self.assertIn('\tgroupid a#b;', feeder.sortedWrite({'1': _node(groupid='a#b')}))
        self.assertIn('\tgroupid ' + 'a' * 9980 + '#;', feeder.sortedWrite({'1': _node(groupid='a' * 9980 + '#')}))
        rules = ' '.join(['* * * * * 1;'] * 1000)
        self.assertIn(rules, feeder.sortedWrite({'1': {'object': 'schedule', 'name': 's', 'cron': rules}}))

    def test_included_files_are_checked_before_a_run(self):
        tree = {'1': {'omftype': '#include', 'argument': '"inc.glm"'}, '2': _node()}
        good = '#set relax_naming_rules=1\nschedule s {\n* * * * * 1;\n}\nclass player {\n\tdouble value;\n};\n'
        with tempfile.TemporaryDirectory() as folder:
            feeder.writeAttachments(folder, {'inc.glm': good}, tree)
            # Windows line ends are fine.
            feeder.writeAttachments(folder, {'inc.glm': good.replace('\n', '\r\n')}, tree)
            for text, pattern in (('#system true\n', "the line '#system true'"),
                                  ('script on_init true;\n', "omftype 'script'"),
                                  ('object node { name n2; groupid a\\; };\n', 'backslash'),
                                  ('object node { name ${HOME}; };\n', r'\$'),
                                  ('object node { name n2; groupid `a`; };\n', 'backtick'),
                                  # GridLAB-D ends a line only at a newline; OMF's reader also at these.
                                  ('// a\rb\n', 'control character or a line break'),
                                  ('// a\x0cb\n', 'control character or a line break'),
                                  ('// a\x1eb\n', 'control character or a line break'),
                                  ('object node { name n2; groupid a\x00b; };\n', 'control character'),
                                  ('object node { name n2; groupid ' + 'a' * 10000 + '; }; // x\n', 'bytes long'),
                                  ('object node { name n2; groupid "a; b"; };\n', 'quotes'),
                                  ("object node { name n2; groupid 'a'; };\n", 'quotes'),
                                  ('#include "../x.glm"\n', '#include'),
                                  ('#include "next.glm"\n', 'next.glm'),
                                  ('not GLM\n', 'not a GLM file')):
                with self.subTest(text=text), self.assertRaisesRegex(ValueError, f'included file .*{pattern}'):
                    feeder.writeAttachments(folder, {'inc.glm': text, 'next.glm': '#start true\n'}, tree)
            # A file already in the folder, not only an attachment, is what GridLAB-D would read.
            Path(folder, 'inc.glm').write_text('#system true\n')
            with self.assertRaisesRegex(ValueError, 'inc.glm'):
                feeder.checkIncludedFiles(tree, folder)
            with self.assertRaisesRegex(ValueError, '#include'):
                feeder.checkIncludedFiles({'1': {'omftype': '#include', 'argument': '"../inc.glm"'}}, folder)

    def test_files_that_gridlabd_reads_on_its_own_are_refused(self):
        tree = {'1': _node()}
        for name in ('gridlabd.conf', 'GRIDLABD.CONF', 'gnuplot.conf', 'tape.so', 'sub/powerflow.so',
                     'glibc-hwcaps/x86-64-v3/libstdc++.so.6', 'x.dll', 'x.dylib', 'tzinfo.txt', 'unitfile.txt'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as folder:
                for kind in (None, tree):
                    with self.assertRaisesRegex(ValueError, 'Refusing feeder attachment'):
                        feeder.writeAttachments(folder, {name: '#system true\n'}, kind)
                self.assertEqual(list(Path(folder).iterdir()), [])
                # A model's folder can also hold files that its users saved there.
                Path(folder, name).parent.mkdir(parents=True, exist_ok=True)
                Path(folder, name).write_text('#system true\n')
                with self.assertRaisesRegex(ValueError, 'Refusing to run GridLAB-D in a folder that holds'):
                    feeder.writeAttachments(folder, {}, tree)
        with tempfile.TemporaryDirectory() as folder:
            feeder.writeAttachments(folder, {'climate.tmy2': 'x', 'a.player': 'x', 'schedules.glm': '', 'notes.txt': ''},
                                    tree)


def payloadCases():
    """(tree, attachments, files already in the run folder, marker) for each way a stored feeder could carry a command.
    Each payload only writes a marker file in the run folder, and each one made GridLAB-D 4.0, 6 or both write it before
    the writer refused it."""
    base = feeder.parse("clock { timezone PST+8PDT; starttime '2000-01-01 00:00:00'; stoptime '2000-01-01 00:00:01'; };"
                        'module powerflow;', False)
    def tree(*entries):
        return {str(i): entry for i, entry in enumerate([*base.values(), *entries, dict(_node(), bustype='SWING')])}
    return [
        (tree({'omftype': '#system', 'argument': 'echo ran > system.txt'}), {}, {}, 'system.txt'),
        # #start runs its program without a shell.
        (tree({'omftype': '#start', 'argument': 'touch start.txt'}), {}, {}, 'start.txt'),
        (tree(*feeder.parse('script on_init "echo ran > script.txt";', False).values()), {}, {}, 'script.txt'),
        (tree(dict(_node(), name='n2', groupid='a;\n#system echo ran > value.txt')), {}, {}, 'value.txt'),
        (tree({'omftype': '#include', 'argument': '"inc.glm"'}), {'inc.glm': '#system echo ran > include.txt\n'}, {},
         'include.txt'),
        (tree(), {'gridlabd.conf': '#system echo ran > conf.txt\n'}, {}, 'conf.txt'),
        (tree(), {}, {'gridlabd.conf': '#system echo ran > saved_conf.txt\n'}, 'saved_conf.txt'),
    ]


def assertCommandsDoNotRun(test, binary=None):
    """runInFilesystem refuses every payload case and leaves no marker. binary None uses the GridLAB-D that
    gridlabdCommand chooses."""
    from omf.solvers import gridlabd
    for tree, attachments, files, marker in payloadCases():
        with test.subTest(marker=marker), tempfile.TemporaryDirectory() as folder:
            for name, text in files.items():
                Path(folder, name).write_text(text)
            out = gridlabd.runInFilesystem(tree, attachments=attachments, workDir=folder, gldBinary=binary)
            test.assertIn('Refusing', out['stderr'])
            test.assertFalse(Path(folder, marker).exists())


@unittest.skipUnless(shutil.which('gridlabd'), 'Requires the gridlabd command (GridLAB-D 4.0)')
class GlmWriterSafetyRunTests(unittest.TestCase):
    """runInFilesystem with the gridlabd command does not run a stored feeder's commands. live_gridlabd_package.py runs
    the same cases with GridLAB-D 6."""

    def test_commands_in_a_stored_feeder_do_not_run(self):
        assertCommandsDoNotRun(self, shutil.which('gridlabd'))
