"""flexibility.circuit_commands, the check that keeps feederFlexibility, feederQuality and largeLoad to object
definitions with inline data: property names as OpenDSS matches them, and lines as OpenDSS's parser reads them."""
import contextlib
import json
import random
import struct
import tempfile
import unittest
from pathlib import Path

import opendssdirect as dss

import omf
from omf.solvers.opendss import dssConvert, flexibility


def tree(*rows):
    """A small feeder in the saved map format, plus rows written as OpenDSS commands (dicts) or text."""
    text = ('new object=circuit.probe basekv=12.47 bus1=sourcebus\n'
            'new object=line.l1 bus1=sourcebus bus2=b2 length=1 units=km\n'
            'new object=load.ld1 bus1=b2 kv=12.47 kw=100\n'
            'set voltagebases=[12.47]\n')
    commands = dssConvert.dssToTree(text, is_path=False)
    for row in rows:
        commands += dssConvert.dssToTree(row, is_path=False) if isinstance(row, str) else [row]
    return dssConvert.evilDssTreeToGldTree(commands)


def engine_pairs(parser, line):
    parser.CmdString(line)
    pairs = []
    for _ in range(len(line) + 2):
        name, value = parser.NextParam(), parser.StrValue()
        if not value:
            break
        pairs.append((name, value))
    return pairs


class CircuitCommandTests(unittest.TestCase):
    def assertRefused(self, *rows):
        with self.assertRaises(ValueError):
            flexibility.circuit_commands(tree(*rows))

    def test_file_properties_are_refused_by_any_abbreviation(self):
        with tempfile.TemporaryDirectory() as folder:
            numbers = Path(folder, 'numbers.csv')
            numbers.write_text('0.11\n0.22\n0.33\n')
            for kind, start in [('loadshape', 'npts=3 interval=1'), ('spectrum', 'numharm=3'), ('xycurve', 'npts=3'),
                                ('growthshape', 'npts=3'), ('tshape', 'npts=3 interval=1')]:
                for key in ('csvfile', 'csvf', 'csvfil', 'CSVF', 'c', 'cs'):
                    with self.subTest(kind=kind, key=key):
                        self.assertRefused(f'new object={kind}.x {start} {key}={numbers}')
            for key in ('sngfile', 'sngf', 'sn', 'dblfile', 'dblf', 'db', 'd', 'pqcsvfile', 'pqcsv', 'pq'):
                with self.subTest(key=key):
                    self.assertRefused(f'new object=loadshape.x npts=3 interval=1 {key}={numbers}')
            # The same check covers an object's later edit.
            self.assertRefused('new object=loadshape.x npts=3 interval=1 mult=[1 2 3]', f'edit object=loadshape.x csvf={numbers}')

    def test_array_values_read_from_a_file_are_refused(self):
        # OpenDSS reads an array from a file for (file=name), and for (d=name) or (s=name) or any other abbreviation of
        # dblfile and sngfile, in any of its quote or bracket pairs.
        for value in ['(file=n.txt)', '(File=n.txt)', '[file=n.txt]', '{file=n.txt}', '"file=n.txt"', "'file=n.txt'",
                      '( file = n.txt )', '(file=n.txt, column=2, header=yes)', '(dblfile=n.dbl)', '(dblf=n.dbl)',
                      '(d=n.dbl)', '(D=n.dbl)', '(dblfiles=n.dbl)', '(sngfile=n.sng)', '(s=n.sng)', '(sngfilex=n.sng)',
                      '((file=n.txt))']:
            with self.subTest(value=value):
                self.assertRefused({'!CMD': 'new', 'object': 'loadshape.x', 'npts': '3', 'interval': '1', 'mult': value})
        for row in [{'!CMD': 'new', 'object': 'spectrum.x', 'numharm': '3', 'harmonic': '(file=n.txt)'},
                    {'!CMD': 'new', 'object': 'xycurve.x', 'npts': '3', 'xarray': '(dblfile=n.dbl)'},
                    {'!CMD': 'new', 'object': 'tcc_curve.x', 'npts': '3', 't_array': '(file=n.txt)'},
                    {'!CMD': 'new', 'object': 'energymeter.m', 'element': 'line.l1', 'zonelist': '(file=n.txt)'},
                    {'!CMD': 'new', 'object': 'load.x', 'bus1': 'b2', 'yearly': '@lastfile'}]:
            with self.subTest(row=row):
                self.assertRefused(row)

    def test_array_file_forms_that_opendss_reads_are_refused(self):
        # OpenDSS reads an array from a file for file= in any case, and for any name that dblfile or sngfile starts with
        # or that starts with them. Every form it reads is refused.
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'n.txt').write_text('0.11\n0.22\n0.33\n')
            Path(folder, 'n.dbl').write_bytes(struct.pack('3d', 0.11, 0.22, 0.33))
            Path(folder, 'n.sng').write_bytes(struct.pack('3f', 0.11, 0.22, 0.33))
            ctx = dss.NewContext()
            ctx.Basic.AllowChangeDir(False)
            ctx.Text.Command('clear')
            ctx.Basic.DataPath(folder)
            ctx.Text.Command('new circuit.p bus1=a')
            read = set()
            names = ['file', 'FILE', 'fil', 'f', 'filex', 'dblfile', 'dbl', 'd', 'D', 'dblfiles', 'sngfile', 'sn', 's', 'S',
                     'sngfilex', 'x', 'column']
            for i, name in enumerate(names):
                ext = {'d': 'dbl', 's': 'sng'}.get(name[0].lower(), 'txt')
                with contextlib.suppress(Exception):
                    ctx.Text.Command(f'new loadshape.s{i} npts=3 interval=1 mult=({name}=n.{ext})')
                    ctx.LoadShape.Name(f's{i}')
                    if [round(v, 3) for v in ctx.LoadShape.PMult()] == [0.11, 0.22, 0.33]:
                        read.add(name)
                with self.subTest(name=name):
                    self.assertRefused({'!CMD': 'new', 'object': 'loadshape.x', 'npts': '3', 'interval': '1',
                                        'mult': f'({name}=n.{ext})'})
        self.assertEqual(read, {'file', 'FILE', 'dblfile', 'dbl', 'd', 'D', 'dblfiles', 'sngfile', 'sn', 's', 'S', 'sngfilex'})

    def test_objects_name_their_class(self):
        # Without class.name, OpenDSS applies the line to the class used last, not to the class the check reads.
        for row in [{'object': '!CMD', 'name': 'new', '!TARGET': 'line', 'bus1': 'b2', 'u': 'x.dll'},
                    {'object': '!CMD', 'name': 'edit', '!TARGET': 'line', 'u': 'x.dll'},
                    {'object': '!CMD', 'name': 'edit', 'u': 'x.dll'},
                    {'object': 'load', 'name': '', 'parent': 'b2', 'kw': '10'}]:
            with self.subTest(row=row):
                feeder = tree('new object=generator.g bus1=b2 kw=10')
                feeder[str(max(map(int, feeder)) + 1)] = row
                with self.assertRaises(ValueError):
                    flexibility.circuit_commands(feeder)

    def test_double_quotes_in_names_are_refused(self):
        # A bus or object name a later study re-emits with dssConvert._dss_name, which double-quotes a name that holds
        # a space. A double quote inside such a name would close that wrapper early, so a name holding one that passed
        # here could become further settings in the generator line flexibility.Circuit.solve builds and runs. Refuse it.
        # The first bus name is already quoted, so _dss_name leaves it as written and the line parses as one property;
        # only this check stops its embedded quote from reaching a re-emitted name. The others break the line earlier.
        for row in [{'object': 'load', 'name': 'ld2', 'parent': "'b2\" 12.47 1 none'", 'kv': '12.47', 'kw': '10'},
                    {'object': 'generator', 'name': 'g"x', 'parent': 'b2', 'kw': '10'},
                    {'object': 'load', 'name': 'ld3', 'parent': 'b2" kw=9999', 'kv': '12.47', 'kw': '1'},
                    {'object': 'line', 'name': 'l2', 'from': 'b2', 'to': 'b3" junk', 'length': '1', 'units': 'km'}]:
            with self.subTest(row=row):
                feeder = tree()
                feeder[str(max(map(int, feeder)) + 1)] = row
                with self.assertRaises(ValueError):
                    flexibility.circuit_commands(feeder)
        # A bus name that holds a space but no double quote is written as one quoted token and still works.
        feeder = tree()
        number = max(map(int, feeder))
        feeder[str(number + 1)] = {'object': 'load', 'name': 'ld2', 'parent': 'my bus', 'kv': '12.47', 'kw': '10'}
        feeder[str(number + 2)] = {'object': 'line', 'name': 'l2', 'from': 'b2', 'to': 'my bus', 'length': '1', 'units': 'km'}
        commands = flexibility.circuit_commands(feeder)
        self.assertIn('new object=load.ld2 bus1="my bus" kv=12.47 kw=10', commands.splitlines())

    def test_user_models_traces_and_saving_actions_are_refused(self):
        rows = ['new object=generator.g bus1=b2 kw=10 usermodel=x.dll', 'new object=generator.g bus1=b2 kw=10 userm=x',
                'new object=generator.g bus1=b2 kw=10 u=x', 'new object=generator.g bus1=b2 kw=10 shaftmodel=x',
                'new object=generator.g bus1=b2 kw=10 debugtrace=yes', 'new object=generator.g bus1=b2 kw=10 deb=yes',
                'new object=storage.s bus1=b2 dynadll=x', 'new object=storage.s bus1=b2 dynad=x',
                'new object=pvsystem.p bus1=b2 debugtrace=yes', 'new object=capacitor.c bus1=b2',
                'new object=capcontrol.cc element=line.l1 capacitor=c usermodel=x',
                'new object=loadshape.x npts=3 mult=[1 2 3] action=dblsave',
                'new object=loadshape.x npts=3 mult=[1 2 3] a=sngsave',
                'new object=tshape.t npts=3 temp=[1 2 3] action=dblsave',
                'new object=monitor.m element=line.l1 action=save', 'new object=energymeter.e element=line.l1 action=zonedump',
                'new object=energymeter.e element=line.l1 act=save']
        for row in rows[:9] + rows[11:]:
            with self.subTest(row=row):
                self.assertRefused(row)
        flexibility.circuit_commands(tree(rows[9]))
        self.assertRefused(rows[9], rows[10])

    def test_names_and_values_cannot_hide_other_settings(self):
        load = lambda **extra: {'!CMD': 'new', 'object': 'load.x', 'bus1': 'b2', 'kv': '12.47', **extra, 'kw': '1'}
        for row in [load(yearly='x csvf=n.csv'), load(yearly='x,csvf=n.csv'), {'!CMD': 'new', 'object': 'load.x', 'kw=1 csvf': 'n.csv'},
                    load(**{'"csvf"': 'n.csv'}), load(**{'csv f': 'n.csv'}), load(yearly='"x'), load(yearly='(x'),
                    load(yearly='x"y z"'), load(yearly='"x"csvf'), load(yearly='x!y'), load(yearly='x//y'),
                    load(yearly='x\ny'), load(yearly='x\ry'), load(yearly='x\x0cy'), load(yearly='x\0y'), load(kvar=''),
                    load(yearly='x\x85y'), load(yearly='x\u2028y'), load(yearly='x\u2029y'),
                    load(**{'': 'x'}), load(**{'!TEST': 'positional'}),
                    {'!CMD': 'new', 'object': 'loadshape.x" csvf=n.csv "', 'npts': '1'},
                    {'!CMD': 'new object=loadshape.x csvf=n.csv'},
                    {'!CMD': 'redirect', 'file': 'other.dss'}, {'!CMD': 'save', 'class': 'circuit', 'dir': 'x'},
                    {'!CMD': 'compile', 'file': 'x.dss'}, {'!CMD': 'set', 'voltagebases': '[12.47] 1'},
                    {'!CMD': 'open', 'object': 'line.l1', 'term': '(file=n.txt)'},
                    {'!CMD': 'open', 'object': 'line.l1', 'cond': '1', 'term': '2'},
                    {'!CMD': 'open', 'object': 'line.l1', 'junk': '1'}, load(nosuchproperty='1')]:
            with self.subTest(row=row):
                self.assertRefused(row)

    def test_only_line_breaks_separate_opendss_commands(self):
        # OpenDSS runs a block of commands line by line, split at \n. A semicolon is part of a value, so the check reads
        # it as OpenDSS does. The other characters Python or OpenDSS might treat as line breaks are refused anyway.
        ctx = dss.NewContext()
        ctx.Basic.AllowChangeDir(False)
        ctx.Text.Commands('clear\nnew circuit.p bus1=a')
        for i, separator in enumerate([';', '\r', '\x0b', '\x0c', '\x85', '\u2028', '\u2029']):
            with contextlib.suppress(Exception):
                ctx.Text.Commands(f'new loadshape.a{i} npts=1 mult=[1]{separator}new loadshape.b{i} npts=1 mult=[1]')
        self.assertEqual([name for name in ctx.LoadShape.AllNames() if name.startswith('b')], [])
        ctx.Text.Commands('new loadshape.c1 npts=1 mult=[1]\nnew loadshape.c2 npts=1 mult=[1]')
        self.assertIn('c2', ctx.LoadShape.AllNames())
        commands = flexibility.circuit_commands(tree({'!CMD': 'new', 'object': 'loadshape.x;new', 'npts': '1', 'mult': '[1]'}))
        self.assertIn('new object=loadshape.x;new npts=1 mult=[1]', commands.splitlines())

    def test_plain_feeders_are_unchanged(self):
        commands = flexibility.circuit_commands(tree(
            'new object=loadshape.day npts=3 interval=1 mult=[0.5 1 0.75] qmult=(0.4, 0.8, 0.6)',
            'new object=load.ld2 bus1=b2 kv=12.47 kw=50 yearly=day', {'!CMD': 'open', 'object': 'line.l1', 'term': '2', 'cond': '1'},
            'edit object=load.ld2 kvar=10', 'new object=xycurve.vv npts=2 xarray=[0.9 1.1] yarray=[1 -1]'))
        self.assertIn('new object=loadshape.day npts=3 interval=1 mult=[0.5 1 0.75] qmult=(0.4, 0.8, 0.6)', commands.splitlines())
        self.assertIn('open object=line.l1 term=2 cond=1', commands.splitlines())
        for name in ('large-load/ieee13-opendss.omd', 'hosting-capacity/nreca-secondary-feeder.omd'):
            with self.subTest(feeder=name):
                feeder = json.loads(Path(omf.omfDir, 'static', 'examples', name).read_text())['tree']
                skipped = ('setbusxy', 'clear', 'makebuslist', 'calcvoltagebases', 'solve', 'show', 'plot', 'export', 'set')
                kept = [row for row in dssConvert.evilGldTreeToDssTree(feeder) if row['!CMD'].lower() not in skipped]
                lines = flexibility.circuit_commands(feeder).splitlines()
                self.assertEqual([line for line in lines if not line.startswith('set ')], ''.join(dssConvert.dssLines(kept)).splitlines())

    def test_property_names_match_as_opendss_matches_them(self):
        # An exact name wins (xycurve x, not xarray, and generator d, not daily), then the first name, in OpenDSS's order,
        # that starts with the key (loadshape s is stddev, not sngfile or sinterval).
        self.assertEqual(flexibility._resolve('xycurve', 'x'), 'X')
        self.assertEqual(flexibility._resolve('loadshape', 'st'), 'StdDev')
        self.assertEqual(flexibility._resolve('circuit', 'basekv'), 'BasekV')
        ctx = dss.NewContext()
        ctx.Text.Commands('clear\nnew circuit.p bus1=a\nnew loadshape.s npts=3 mult=[1 2 3]\nnew generator.g bus1=a kw=1')
        for kind, name, key, value in [('loadshape', 's', 'st', '0.7'), ('loadshape', 's', 'me', '0.3'), ('loadshape', 's', 'i', '2'),
                                       ('loadshape', 's', 'q', '[1 1 1]'), ('generator', 'g', 'd', '3'), ('generator', 'g', 'kv', '4.16')]:
            with self.subTest(key=key):
                ctx.Text.Command(f'edit {kind}.{name} {key}={value}')
                ctx.Circuit.SetActiveClass(kind)
                ctx.ActiveClass.Name(name)
                self.assertEqual(ctx.Properties.Value(flexibility._resolve(kind, key)).strip('[] '), value.strip('[] '))
        # Every allowed class's names come from the engine, and none that reads or writes a file passes.
        names = flexibility._property_names()
        self.assertIn('PQCSVFile', names['loadshape'])
        self.assertIn('BasekV', names['circuit'])
        for kind, properties in names.items():
            for prop in properties:
                if flexibility._FILE_PROPERTY.search(prop):
                    with self.subTest(kind=kind, prop=prop), self.assertRaises(ValueError):
                        flexibility._resolve(kind, prop)

    def test_lines_are_split_as_opendss_splits_them(self):
        parser = dss.NewContext().Parser
        for line in ['new object=loadshape.x npts=3 csvf=/a/b.csv', 'a=(file=x) b=[1 2 3] c={1 2} d="q r" e=\'s t\' f',
                     'a = 1 , b= 2,3', 'a=5!c=6', 'a=b//c d=e', 'a="x"y z', 'a=(x(y)z) w', '"a b"=c d=e', 'a==b', 'a= ,b']:
            with self.subTest(line=line):
                self.assertEqual(flexibility._parse(line), engine_pairs(parser, line))
        # The engine's parser crashes on a parser variable (@) here, so leave it out.
        rng = random.Random(272)
        alphabet = list('ab=,  \t"\'()[]{}!/x;*|~.1') + ['//', 'kw', ' = ']
        for _ in range(5000):
            line = ''.join(rng.choice(alphabet) for _ in range(rng.randint(0, 30)))
            self.assertEqual(flexibility._parse(line), engine_pairs(parser, line), line)


if __name__ == '__main__':
    unittest.main()
