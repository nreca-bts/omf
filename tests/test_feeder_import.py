"""Distribution imports, including the actual SMART-DS snapshots shipped with the map."""
import io
import json
import re
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import opendssdirect as dss

from omf import omfDir, web
from omf.solvers import geo
from omf.solvers.opendss import dssConvert, feederImport


EXAMPLES = Path(omfDir, 'static', 'examples', 'feeder-import')
CIM = (EXAMPLES / 'town-shops-feeder-cim.xml').read_bytes()
GIS = (EXAMPLES / 'town-shops-feeder.geojson').read_bytes()
MASTER = '''Clear
New Circuit.network bus1=source basekv=12.47
Redirect "equipment/Lines.dss"
Redirect Loads.dss
Buscoords Buscoords.dss
Solve mode=yearly stepsize=15m number=35040
Export voltages
'''


def archive(**extra):
    files = {
        'case/Master.dss': MASTER,
        'case/equipment/lines.DSS': 'new Line.l(r:main) bus1=source bus2=town length=1 r1=0.3 x1=0.5 c1=0 c0=0',
        'case/loads.dss': '''new Loadshape.day mult=(file=../profiles/day.csv)
new load.shops bus1=town kv=12.47 phases=3
~ kw=150 kvar=30 yearly=day''',
        'case/buscoords.dss': 'source,-122.31,37.81\ntown -122.32 37.82\n',
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
        for key, value in {**files, **extra}.items():
            z.writestr(key, value)
    return out.getvalue()


def solve(omd):
    """Exercise the saved map representation and a fresh solver context on these trusted examples."""
    graph = geo.convert_omd_to_featurecollection(omd)
    restored = geo.convert_featurecollection_to_omd(graph)
    engine = dss.NewContext()
    engine.Basic.AllowChangeDir(False)
    commands = dssConvert.evilGldTreeToDssTree(restored['tree'])
    engine.Text.Commands(''.join(dssConvert.dssLines(commands)) + 'calcvoltagebases\nsolve')
    return engine


class DistributionImportTests(unittest.TestCase):
    def test_public_smart_ds_snapshots_solve_after_map_round_trip(self):
        for name, buses, loads, pv, source_kw in [
                ('SMART-DS P1U 84 Bus', 84, 49, 6, 390.43),
                ('SMART-DS P5R 10 Bus', 10, 2, 2, 5.31)]:
            with self.subTest(name=name):
                omd = json.loads(Path(omfDir, 'static/publicFeeders', name + '.omd').read_text())
                self.assertIn('data.openei.org/submissions/2981', omd['attachments']['SMART-DS.txt'])
                engine = solve(omd)
                self.assertTrue(engine.Solution.Converged())
                self.assertEqual(engine.Circuit.NumBuses(), buses)
                self.assertEqual(engine.Loads.Count(), loads)
                self.assertEqual(engine.PVsystems.Count(), pv)
                self.assertAlmostEqual(-engine.Circuit.TotalPower()[0], source_kw, delta=.1)

    def test_zip_geojson_and_cim_keep_connections_and_agree_on_source_power(self):
        powers = []
        for suffix, data in [('.zip', archive()), ('.geojson', GIS), ('.xml', CIM)]:
            with self.subTest(suffix=suffix):
                omd = feederImport.convert(suffix, data)
                self.assertEqual(omd['syntax'], 'DSS')
                geo.insert_wgs84_coordinates(omd)
                rows = list(omd['tree'].values())
                line = next(o for o in rows if o['object'] == 'line')
                self.assertEqual((line['from'], line['to']), ('supply' if suffix != '.zip' else 'source', 'town'))
                load = next(o for o in rows if o['object'] == 'load')
                self.assertEqual((load['parent'], float(load['kw']), float(load['kvar'])), ('town', 150, 30))
                self.assertNotIn('yearly', load)
                if suffix != '.zip':
                    town = next(o for o in rows if o.get('name') == 'town')
                    self.assertEqual((float(town['longitude']), float(town['latitude'])), (4.32, 50.82))
                if suffix == '.geojson':
                    self.assertEqual((load['longitude'], load['latitude']), (4.3205, 50.8205))
                self.assertFalse(any(o.get('name') in ('solve', 'export', 'redirect') for o in rows))
                engine = solve(omd)
                self.assertTrue(engine.Solution.Converged())
                self.assertEqual(engine.Circuit.NumBuses(), 2)
                powers.append(-engine.Circuit.TotalPower()[0])
                self.assertAlmostEqual(powers[-1], 150, delta=.1)
        self.assertAlmostEqual(max(powers), min(powers), places=5)

    def test_geojson_infers_unique_endpoints_and_preserves_open_state(self):
        case = json.loads(GIS)
        case['features'][2]['properties'] = {'object': 'switch', 'name': 'tie', 'open': True}
        rows = feederImport.convert('.geojson', json.dumps(case).encode())['tree']
        commands = dssConvert.evilGldTreeToDssTree(rows)
        self.assertIn({'!CMD': 'open', 'object': 'line.tie', 'term': '1'}, commands)
        self.assertEqual(commands[1]['bus2'], 'town')

    def test_bad_inputs_do_not_trigger_a_solver_or_create_a_partial_feeder(self):
        invalid = [
            ('.xml', b'<!DOCTYPE rdf:RDF [<!ENTITY test "x">]>' + CIM),
            ('.rdf', CIM.replace(b'#_end', b'#missing')),
            ('.xml', CIM.replace(b'</cim:Terminal>', b'<cim:Terminal.phases rdf:resource="#PhaseCode.A"/></cim:Terminal>')),
            ('.geojson', GIS.replace(b'"shops"', b'"bad name"')),
            ('.geojson', GIS.replace(b'"town"', b'"__proto__"')),
            ('.geojson', GIS.replace(b'0.3,', b'NaN,')),
            ('.zip', b'invalid'),
            ('.zip', archive(**{'../source.dss': 'invalid'})),
            ('.zip', archive(**{'case/LOADS.DSS': ''})),
            ('.zip', archive(**{'other/master.dss': ''})),
            ('.zip', archive(**{'case/loads.dss': 'New load.shop bus1=town kW=NaN'})),
            ('.zip', archive(**{str(n): '' for n in range(1025)})),
        ]
        for statement in ['Redirect master.dss', 'Redirect /tmp/other.dss', 'Redirect ../../other.dss',
                          'Compile local.dss', 'New generator.g usermodel=custom',
                          'New line.other bus1=source bus2=town rmatrix=(file=a.csv)']:
            invalid.append(('.zip', archive(**{'case/Master.dss': MASTER + statement})))
        with patch.object(type(dss.Text), 'Command') as run:
            for ext, payload in invalid:
                with self.subTest(ext=ext, length=len(payload)), self.assertRaises(feederImport.ImportProblem):
                    feederImport.convert(ext, payload)
            run.assert_not_called()

    def test_editor_preserves_the_current_slot_until_validation_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(web, 'path_manager', web.PathManager(tmp)), \
                patch.object(web, 'Process') as process:
            process.return_value.start.side_effect = lambda: process.call_args.kwargs['target'](*process.call_args.kwargs['args'])
            root = Path(tmp, 'data')
            (root / 'User').mkdir(parents=True)
            (root / 'User/owner.json').write_text('{"username":"owner"}')
            folder = root / 'Model/owner/study'
            folder.mkdir(parents=True)
            metadata = folder / 'allInputData.json'
            metadata.write_text('{"modelType":"voltageDrop","feederName1":"prior"}')
            prior = folder / 'prior.omd'
            prior.write_text('existing')
            client = web.app.test_client()
            with client.session_transaction() as session:
                session['_user_id'] = 'owner'
                session['_csrf_token'] = 't'

            def post(payload, name='converted', slot='1'):
                return client.post('/opendssImport/owner', data={
                    'modelName': 'study', 'feederNameOpendss': name, 'feederNum': slot,
                    'dssFile': (io.BytesIO(payload), 'snapshot.ZIP')},
                    headers={'Origin': 'http://localhost:5001', 'X-CSRFToken': 't'})

            self.assertEqual(post(archive(), name='../bad').status_code, 400)
            self.assertEqual(post(archive(), slot='2').status_code, 404)
            process.assert_not_called()
            self.assertEqual(post(b'bad').status_code, 200)
            self.assertIn('error', client.get('/checkConversion/study/owner').get_json())
            self.assertEqual(prior.read_text(), 'existing')
            self.assertEqual(post(archive()).status_code, 200)
            self.assertEqual(client.get('/checkConversion/study/owner').get_json(), {'exists': False})
            self.assertEqual(json.loads(metadata.read_text())['feederName1'], 'converted')
            self.assertEqual({p.name for p in folder.iterdir()}, {'allInputData.json', 'converted.omd'})


IEEE13 = Path(omfDir, 'solvers', 'opendss', 'ieee13.clean.dss').read_text()
UNBALANCED = json.loads((EXAMPLES / 'two-voltage-unbalanced-feeder.geojson').read_text())
# The OpenDSS CIM100 export needs a GUID for the feeder container.
FEEDER_ID = '5B816B93-7A5F-B64C-8460-47C17D6E4B0F'
# IEEE PES Distribution Test Feeders, "IEEE 13 Node Test Feeder", voltage profile table dated 6-24-2004
# (feeder13.zip at https://cmte.ieee.org/pes-testfeeders/resources/). Per-unit magnitudes for phases
# A, B and C with the regulators on the published taps 10, 8 and 11.
IEEE13_PUBLISHED = {
    '650': (1.0, 1.0, 1.0), 'rg60': (1.0625, 1.0500, 1.0687), '632': (1.0210, 1.0420, 1.0174),
    '633': (1.0180, 1.0401, 1.0148), '634': (.9940, 1.0218, .9960), '645': (None, 1.0329, 1.0155),
    '646': (None, 1.0311, 1.0134), '671': (.9900, 1.0529, .9778), '680': (.9900, 1.0529, .9778),
    '684': (.9881, None, .9758), '611': (None, None, .9738), '652': (.9825, None, None),
    '692': (.9900, 1.0529, .9777), '675': (.9835, 1.0553, .9758)}
# A 12.47 kV feeder with a 7.2 kV : 120/240 V center-tapped transformer, a 240 V and a 120 V load
# on the split-phase secondary, and a primary load connected across phases B and C.
CENTER_TAP = '''new circuit.ct basekv=12.47 bus1=src phases=3
new linecode.ohl nphases=3 r1=0.3 x1=0.6 r0=0.6 x0=1.8 c1=0 c0=0 units=km
new line.l1 bus1=src bus2=p phases=3 linecode=ohl length=1 units=km
new transformer.ct phases=1 windings=3 buses=[p.1, s.1.0, s.0.2] kvs=[7.2, 0.12, 0.12] kvas=[50, 50, 50]
~ %rs=[0.6, 1.2, 1.2] xhl=2.04 xht=2.04 xlt=1.36 conns=[wye, wye, wye]
new linecode.tpx nphases=2 rmatrix=[0.5 | 0.1 0.5] xmatrix=[0.3 | 0.2 0.3] cmatrix=[0 | 0 0] units=km
new line.svc bus1=s.1.2 bus2=m.1.2 phases=2 linecode=tpx length=0.03 units=km
new load.h240 bus1=m.1.2 phases=1 kv=0.24 kw=8 kvar=2
new load.h120 bus1=m.1 phases=1 kv=0.12 kw=2 kvar=0.5
new load.ab bus1=p.2.3 phases=1 kv=12.47 kw=20 kvar=5 conn=delta
set voltagebases=[12.47, 0.24]
'''
# A 12.47 kV gang-operated three-phase regulator holding 124 V on a 120 V base at its output.
GANG_REGULATOR = '''new circuit.reg basekv=12.47 bus1=src phases=3
new linecode.ohl nphases=3 r1=0.3 x1=0.6 r0=0.6 x0=1.8 c1=0 c0=0 units=km
new line.l1 bus1=src bus2=p phases=3 linecode=ohl length=1 units=km
new transformer.reg phases=3 windings=2 buses=[p, r] conns=[wye, wye] kvs=[12.47, 12.47] kvas=[5000, 5000] xhl=0.01 %rs=[0.005, 0.005]
new regcontrol.reg transformer=reg winding=2 vreg=124 band=2 ptratio=60
new line.l2 bus1=r bus2=e phases=3 linecode=ohl length=8 units=km
new load.e bus1=e phases=3 kv=12.47 kw=3000 kvar=1000
set voltagebases=[12.47]
'''
# A 12.47 kV : 480 V delta-wye transformer built from a catalog entry (xfmrcode), which the OpenDSS CIM100
# export writes as a TransformerTank with TransformerEndInfo, ShortCircuitTest and NoLoadTest records.
TANK = '''new circuit.tank basekv=12.47 bus1=src phases=3
new linecode.ohl nphases=3 r1=0.3 x1=0.6 r0=0.6 x0=1.8 c1=0 c0=0 units=km
new line.l1 bus1=src bus2=p phases=3 linecode=ohl length=1 units=km
new xfmrcode.dy phases=3 windings=2 conns=[delta, wye] kvs=[12.47, 0.48] kvas=[500, 500] %rs=[0.5, 0.5] xhl=5
~ %noloadloss=0.2 %imag=0.8
new transformer.t3 xfmrcode=dy buses=[p, s] leadlag=lead
new load.s bus1=s phases=3 kv=0.48 kw=300 kvar=80
set voltagebases=[12.47, 0.48]
'''


def native(text):
    engine = dss.NewContext()
    engine.Basic.AllowChangeDir(False)
    engine.Text.Commands(text + '\ncalcvoltagebases\nsolve')
    return engine


def export_cim100(engine):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp, 'feeder.xml')
        engine.Text.Command(f'export cim100 fid={FEEDER_ID} substation=sub1 subgeo=sg1 geo=g1 file={path}')
        return path.read_bytes()


def node_voltages(engine, per_unit=True):
    """{(bus, node): voltage magnitude} and {bus: base kV} for a solved circuit."""
    volts, bases = {}, {}
    for bus in engine.Circuit.AllBusNames():
        engine.Circuit.SetActiveBus(bus)
        magnitudes = (engine.Bus.puVmagAngle() if per_unit else engine.Bus.VMagAngle())[::2]
        volts.update({(bus, node): value for node, value in zip(engine.Bus.Nodes(), magnitudes)})
        bases[bus] = engine.Bus.kVBase()
    return volts, bases


def taps(engine):
    """Regulator steps. The IEEE 13 regulators use the OpenDSS default range, 0.9 to 1.1 in 32 steps of 0.00625."""
    out = []
    for name in ('reg1', 'reg2', 'reg3'):
        engine.Transformers.Name(name)
        engine.Transformers.Wdg(2)
        out.append(round((engine.Transformers.Tap() - 1) / .00625))
    return out


def winding_taps(engine):
    """{transformer: tap of winding 2} for every two-winding transformer."""
    out = {}
    for name in engine.Transformers.AllNames():
        engine.Transformers.Name(name)
        if engine.Transformers.NumWindings() == 2:
            engine.Transformers.Wdg(2)
            out[name] = round(engine.Transformers.Tap(), 6)
    return out


def cim_record(xml, kind, name):
    pattern = rf'<cim:{kind} rdf:about="[^"]*">(?:(?!</cim:{kind}>).)*?<cim:IdentifiedObject.name>{name}<.*?</cim:{kind}>'
    return re.search(pattern, xml, re.S).group(0)


def edit_record(xml, kind, name, old, new):
    """Change one field of the named CIM record in an exported file."""
    record = cim_record(xml, kind, name)
    changed = re.sub(old, new, record, count=1)
    assert changed != record, (kind, name, old)
    return xml.replace(record, changed)


def base_voltage(xml, volts):
    return re.search(rf'<cim:BaseVoltage rdf:about="urn:uuid:([^"]+)">(?:(?!</cim:BaseVoltage>).)*?'
                     rf'nominalVoltage>{volts}<', xml, re.S).group(1)


class UnbalancedImportTests(unittest.TestCase):
    """Unbalanced, multi-voltage CIM100 and GeoJSON imports, checked by solving them in OpenDSS."""

    @classmethod
    def setUpClass(cls):
        cls.ieee13 = native(IEEE13)
        cls.ieee13_cim = export_cim100(cls.ieee13).decode()

    def compare(self, imported, reference, tolerance):
        got, got_bases = node_voltages(imported)
        expected, expected_bases = node_voltages(reference)
        self.assertEqual(set(got), set(expected))
        self.assertEqual(got_bases.keys(), expected_bases.keys())
        for bus, base in expected_bases.items():
            self.assertAlmostEqual(got_bases[bus], base, places=6, msg=bus)
        worst = max(abs(got[key] - expected[key]) for key in expected)
        self.assertLess(worst, tolerance)
        return worst

    def test_ieee13_cim100_export_imports_and_matches_the_native_solution(self):
        omd = feederImport.convert('.xml', self.ieee13_cim.encode())
        rows = {(row['object'], row.get('name')): row for row in omd['tree'].values()}
        # Single- and two-phase segments keep their phases, loads stay per phase and bases are per level.
        self.assertEqual((rows['line', '684611']['from'], rows['line', '684611']['!FROCODE']), ('684', '.3'))
        # Phase conductors keep their CIM sequence order, as in the source model (bus1=632.3.2).
        self.assertEqual(rows['line', '632645']['!TOCODE'], '.3.2')
        self.assertEqual(rows['load', '652']['!CONNCODE'], '.1')
        self.assertEqual(rows['transformer', 'xfm1']['kvs'], '[4.16, 0.48]')
        self.assertEqual(sum(1 for kind, _ in rows if kind == 'regcontrol'), 3)
        voltagebases = next(row for row in omd['tree'].values() if 'voltagebases' in row)['voltagebases']
        self.assertEqual(voltagebases, '[115, 4.16, 0.48]')
        imported = solve(omd)
        self.assertTrue(imported.Solution.Converged())
        # The CIM export rounds impedances to about seven digits, which moves voltages by about 1e-4 pu.
        self.compare(imported, self.ieee13, 5e-4)
        self.assertEqual(taps(imported), taps(self.ieee13))
        self.assertAlmostEqual(-imported.Circuit.TotalPower()[0], -self.ieee13.Circuit.TotalPower()[0], delta=5)

    def test_imported_regulators_control_their_taps(self):
        # Start every regulator at its neutral step. Their controls must drive them to the native taps.
        xml = re.sub(r'<cim:TapChanger.step>\d+<', '<cim:TapChanger.step>0<', self.ieee13_cim)
        imported = solve(feederImport.convert('.xml', xml.encode()))
        self.assertTrue(imported.Solution.Converged())
        self.assertNotEqual(taps(self.ieee13), [0, 0, 0])
        self.assertEqual(taps(imported), taps(self.ieee13))
        self.compare(imported, self.ieee13, 5e-4)

    def test_ieee13_on_published_taps_matches_the_published_voltages(self):
        fixed = IEEE13 + ''.join(f'\nedit transformer.reg{i} wdg=2 tap={1 + tap * .00625}\nedit regcontrol.reg{i} enabled=no'
                                 for i, tap in zip((1, 2, 3), (10, 8, 11)))
        reference = native(fixed)
        omd = feederImport.convert('.xml', export_cim100(reference))
        self.assertFalse(any(row['object'] == 'regcontrol' for row in omd['tree'].values()))
        imported = solve(omd)
        self.assertEqual(taps(imported), [10, 8, 11])
        volts, _ = node_voltages(imported)
        worst = 0
        for bus, phases in IEEE13_PUBLISHED.items():
            for node, published in zip((1, 2, 3), phases):
                self.assertEqual((bus, node) in volts, published is not None, (bus, node))
                if published is not None:
                    worst = max(worst, abs(volts[bus, node] - published))
        # OpenDSS itself differs from the published table by about 0.0013 pu on these taps.
        self.assertLess(worst, .002)

    def test_tap_ranges_load_response_capacitor_steps_and_phase_shift(self):
        # The OpenDSS export writes tap ranges and capacitor steps but not ZIP loads or a leading phase shift,
        # so those two are added to the exported file. The reference has the same settings natively.
        reference = native(IEEE13.replace(
            'new object=capacitor.cap1 bus1=675 phases=3 kvar=600 kv=4.16',
            'new object=capacitor.cap1 bus1=675 phases=3 numsteps=3 kvar=[200 200 200] states=[1 1 0] kv=4.16') + '''
edit transformer.reg1 maxtap=1.15 mintap=0.85 numtaps=48
edit transformer.sub leadlag=lead
edit load.670a model=8 zipv=[0.3 0.3 0.4 0.2 0.3 0.5 0]''')
        xml = export_cim100(reference).decode()
        xml = edit_record(xml, 'PowerTransformerEnd', 'sub_End_2', 'phaseAngleClock>1<', 'phaseAngleClock>11<')
        xml = edit_record(xml, 'EnergyConsumer', '670a', '<cim:EnergyConsumer.p>',
                          '<cim:EnergyConsumer.LoadResponse rdf:resource="urn:uuid:zip-mix"/><cim:EnergyConsumer.p>')
        fractions = zip(('pConstantImpedance', 'pConstantCurrent', 'pConstantPower', 'qConstantImpedance', 'qConstantCurrent',
                         'qConstantPower'), (30, 30, 40, 20, 30, 50))
        xml = xml.replace('</rdf:RDF>', '<cim:LoadResponseCharacteristic rdf:about="urn:uuid:zip-mix">' + ''.join(
            f'<cim:LoadResponseCharacteristic.{field}>{value}</cim:LoadResponseCharacteristic.{field}>'
            for field, value in fractions) + '</cim:LoadResponseCharacteristic></rdf:RDF>')
        omd = feederImport.convert('.xml', xml.encode())
        rows = {(row['object'], row.get('name')): row for row in omd['tree'].values()}
        self.assertEqual((rows['load', '670a']['model'], rows['load', '670a']['zipv']), ('8', '[0.3 0.3 0.4 0.2 0.3 0.5 0]'))
        self.assertEqual((rows['capacitor', 'cap1']['numsteps'], rows['capacitor', 'cap1']['states']), ('3', '[1 1 0]'))
        self.assertEqual(rows['transformer', 'sub']['leadlag'], 'lead')
        self.assertIn('wdg=2 maxtap=1.15 mintap=0.85 numtaps=48 tap=', ''.join(dssConvert.dssLines(
            dssConvert.evilGldTreeToDssTree(omd['tree']))))
        imported = solve(omd)
        self.compare(imported, reference, 5e-4)
        self.assertEqual(taps(imported), taps(reference))
        for bus in ('650', '675', '634'):
            for engine in (imported, reference):
                engine.Circuit.SetActiveBus(bus)
            self.assertTrue(all(abs(a - b) < .05 for a, b in zip(imported.Bus.puVmagAngle()[1::2], reference.Bus.puVmagAngle()[1::2])), bus)

    def test_per_phase_capacitor_bank_and_transformer_ends_without_mesh_impedance(self):
        # The same IEEE 13 circuit described two other ways CIM allows: the 600 kvar bank as one
        # susceptance per phase, and the 480 V transformer's leakage reactance split between its ends.
        xml = self.ieee13_cim
        bank = cim_record(xml, 'LinearShuntCompensator', 'cap1')
        bank_id = re.search(r'rdf:about="([^"]+)"', bank).group(1)
        susceptance = re.search(r'bPerSection>([^<]+)<', bank).group(1)
        xml = xml.replace('</rdf:RDF>', ''.join(
            f'<cim:LinearShuntCompensatorPhase rdf:about="urn:uuid:cap1-{phase}">'
            f'<cim:IdentifiedObject.name>cap1_{phase}</cim:IdentifiedObject.name>'
            f'<cim:ShuntCompensatorPhase.phase rdf:resource="http://iec.ch/TC57/CIM100#SinglePhaseKind.{phase}"/>'
            f'<cim:LinearShuntCompensatorPhase.bPerSection>{susceptance}</cim:LinearShuntCompensatorPhase.bPerSection>'
            f'<cim:ShuntCompensatorPhase.ShuntCompensator rdf:resource="{bank_id}"/></cim:LinearShuntCompensatorPhase>'
            for phase in 'ABC') + '</rdf:RDF>')
        mesh = cim_record(xml, 'TransformerMeshImpedance', 'xfm1_Zsc_1')
        reactance = float(re.search(r'TransformerMeshImpedance.x>([^<]+)<', mesh).group(1))
        xml = xml.replace(mesh, '')
        for end, share in (('xfm1_End_1', reactance / 2), ('xfm1_End_2', reactance / 2 * (.48 / 4.16) ** 2)):
            xml = edit_record(xml, 'PowerTransformerEnd', end, '<cim:PowerTransformerEnd.r>',
                              f'<cim:PowerTransformerEnd.x>{share}</cim:PowerTransformerEnd.x><cim:PowerTransformerEnd.r>')
        omd = feederImport.convert('.xml', xml.encode())
        rows = {(row['object'], row.get('name')): row for row in omd['tree'].values()}
        self.assertEqual([(rows['capacitor', f'cap1_{p}']['!CONNCODE'], rows['capacitor', f'cap1_{p}']['kv'])
                          for p in 'abc'], [('.1', '2.40177712'), ('.2', '2.40177712'), ('.3', '2.40177712')])
        self.assertAlmostEqual(float(rows['transformer', 'xfm1']['xhl']), 2, places=4)
        imported = solve(omd)
        self.compare(imported, self.ieee13, 5e-4)
        self.assertEqual(taps(imported), taps(self.ieee13))

    def test_three_phase_regulators_keep_their_tap_range(self):
        # The OpenDSS export gives a three-phase tap changer's neutralU line to neutral while its ratedU is
        # line to line. Read as a ratio, that would scale every tap of a gang-operated regulator by 1/sqrt(3).
        reference = native(GANG_REGULATOR)
        xml = export_cim100(reference).decode()
        self.assertIn('neutralU>7199.5579<', xml)
        xml = re.sub(r'<cim:TapChanger.step>\d+<', '<cim:TapChanger.step>0<', xml)
        omd = feederImport.convert('.xml', xml.encode())
        transformer = next(row for row in omd['tree'].values() if row.get('name') == 'reg')
        self.assertNotIn('maxtap', transformer)
        imported = solve(omd)
        self.assertGreater(winding_taps(reference)['reg'], 1.02)
        self.assertEqual(winding_taps(imported), winding_taps(reference))
        self.compare(imported, reference, 5e-4)

    def test_regulator_targets_in_primary_volts(self):
        # The same 124 V target and 2 V band given on the primary as phase-to-neutral volts (times the PT
        # ratio 60) and as line-to-line volts (times 60 and sqrt 3) must give the same regulator control.
        reference = native(GANG_REGULATOR)
        xml = re.sub(r'<cim:TapChanger.step>\d+<', '<cim:TapChanger.step>0<', export_cim100(reference).decode())
        for case, scale in (('phase to neutral', 60), ('line to line', 60 * 3 ** .5)):
            with self.subTest(case=case):
                primary = edit_record(xml, 'TapChangerControl', 'reg_Ctrl', 'targetValue>124<', f'targetValue>{124 * scale}<')
                primary = edit_record(primary, 'TapChangerControl', 'reg_Ctrl', 'targetDeadband>2<',
                                      f'targetDeadband>{2 * scale}<')
                omd = feederImport.convert('.xml', primary.encode())
                control = next(row for row in omd['tree'].values() if row['object'] == 'regcontrol')
                self.assertAlmostEqual(float(control['vreg']), 124, places=6)
                self.assertAlmostEqual(float(control['band']), 2, places=6)
                imported = solve(omd)
                self.assertEqual(winding_taps(imported), winding_taps(reference))

    def test_regulators_in_kv_based_cim_files(self):
        # The kV-based CIM example with a three-phase regulator between its line and its load. Voltages are in
        # kV and power in MW and MVA; the target is 124 V on 120 V with a PT ratio of 60, given in primary
        # line-to-line kV.
        nodes = re.sub(r'(<cim:Terminal.ConductingEquipment rdf:resource="#_load"/>\s*'
                       r'<cim:Terminal.ConnectivityNode rdf:resource=")#_end"', r'\1#_reg"', CIM.decode())
        ends = ''.join(f'''<cim:Terminal rdf:ID="_t{4 + n}"><cim:Terminal.ConductingEquipment rdf:resource="#_xf"/>
<cim:Terminal.ConnectivityNode rdf:resource="#{node}"/><cim:ACDCTerminal.sequenceNumber>{n}</cim:ACDCTerminal.sequenceNumber>
</cim:Terminal><cim:PowerTransformerEnd rdf:ID="_e{n}"><cim:PowerTransformerEnd.PowerTransformer rdf:resource="#_xf"/>
<cim:TransformerEnd.Terminal rdf:resource="#_t{4 + n}"/><cim:TransformerEnd.endNumber>{n}</cim:TransformerEnd.endNumber>
<cim:TransformerEnd.BaseVoltage rdf:resource="#_base"/><cim:PowerTransformerEnd.ratedU>12.47</cim:PowerTransformerEnd.ratedU>
<cim:PowerTransformerEnd.connectionKind rdf:resource="http://iec.ch/TC57/2013/CIM-schema-cim16#WindingConnection.Y"/>
<cim:PowerTransformerEnd.ratedS>5</cim:PowerTransformerEnd.ratedS><cim:PowerTransformerEnd.r>0.01</cim:PowerTransformerEnd.r>
<cim:PowerTransformerEnd.x>0.02</cim:PowerTransformerEnd.x></cim:PowerTransformerEnd>''' for n, node in ((1, '_end'), (2, '_reg')))
        fields = {'RatioTapChanger.stepVoltageIncrement': .625, 'TapChanger.highStep': 16, 'TapChanger.lowStep': -16,
                  'TapChanger.neutralStep': 0, 'TapChanger.step': 0, 'TapChanger.ptRatio': 60}
        regulator = f'''<cim:ConnectivityNode rdf:ID="_reg"><cim:IdentifiedObject.name>regulated</cim:IdentifiedObject.name>
</cim:ConnectivityNode><cim:PowerTransformer rdf:ID="_xf"><cim:IdentifiedObject.name>reg</cim:IdentifiedObject.name>
</cim:PowerTransformer>{ends}<cim:RatioTapChanger rdf:ID="_rtc"><cim:IdentifiedObject.name>reg</cim:IdentifiedObject.name>
<cim:RatioTapChanger.TransformerEnd rdf:resource="#_e2"/><cim:TapChanger.TapChangerControl rdf:resource="#_ctl"/>
{''.join(f'<cim:{field}>{value}</cim:{field}>' for field, value in fields.items())}</cim:RatioTapChanger>
<cim:TapChangerControl rdf:ID="_ctl"><cim:RegulatingControl.Terminal rdf:resource="#_t6"/>
<cim:RegulatingControl.mode rdf:resource="http://iec.ch/TC57/2013/CIM-schema-cim16#RegulatingControlModeKind.voltage"/>
<cim:RegulatingControl.targetValue>{124 * 60 * 3 ** .5 / 1000}</cim:RegulatingControl.targetValue>
<cim:RegulatingControl.targetDeadband>{2 * 60 * 3 ** .5 / 1000}</cim:RegulatingControl.targetDeadband>
</cim:TapChangerControl></rdf:RDF>'''
        omd = feederImport.convert('.xml', nodes.replace('</rdf:RDF>', regulator).encode())
        control = next(row for row in omd['tree'].values() if row['object'] == 'regcontrol')
        self.assertEqual(control['ptratio'], '60')
        self.assertAlmostEqual(float(control['vreg']), 124, places=6)
        self.assertAlmostEqual(float(control['band']), 2, places=6)
        imported = solve(omd)
        self.assertTrue(imported.Solution.Converged())
        self.assertAlmostEqual(-imported.Circuit.TotalPower()[0], 150, delta=.5)
        # 124 V on 120 V is 1.033 pu; the 2 V band allows 1.025 to 1.042 pu at the regulated bus.
        self.assertTrue(1.02 < winding_taps(imported)['reg'] < 1.045)
        imported.Circuit.SetActiveBus('regulated')
        self.assertTrue(all(1.024 < value < 1.042 for value in imported.Bus.puVmagAngle()[::2]))

    def test_ieee123_cim100_export_imports_and_matches_the_native_solution(self):
        # The repo's IEEE 123 circuit without its generator: a gang-operated three-phase regulator, single-
        # and two-phase regulator banks, single-phase capacitors, switches and delta loads.
        text = re.sub(r'(?im)^new object=(generator|monitor|energymeter)\..*$', '',
                      Path(omfDir, 'solvers', 'opendss', 'ieee123_solarRamp.clean.dss').read_text())
        reference = native(text)
        imported = solve(feederImport.convert('.xml', export_cim100(reference)))
        self.assertTrue(imported.Solution.Converged())
        self.assertEqual(winding_taps(imported), winding_taps(reference))
        self.compare(imported, reference, 5e-4)

    def test_transformer_tanks_keep_their_phase_shift(self):
        # The export writes the catalog's clock number (Dy1) and drops the transformer's leadlag=lead, so the
        # exported tank is given the leading clock number 11 to match the reference.
        reference = native(TANK)
        xml = edit_record(export_cim100(reference).decode(), 'TransformerEndInfo', 'dy_2',
                          'phaseAngleClock>1<', 'phaseAngleClock>11<')
        omd = feederImport.convert('.xml', xml.encode())
        transformer = next(row for row in omd['tree'].values() if row.get('name') == 't3')
        self.assertEqual(transformer['leadlag'], 'lead')
        imported = solve(omd)
        self.compare(imported, reference, 5e-4)
        for engine in (imported, reference):
            engine.Circuit.SetActiveBus('s')
        self.assertTrue(all(abs(a - b) < .05 for a, b in zip(imported.Bus.puVmagAngle()[1::2], reference.Bus.puVmagAngle()[1::2])))
        shifted = xml.replace('phaseAngleClock>11<', 'phaseAngleClock>5<')
        with self.assertRaises(feederImport.ImportProblem) as raised:
            feederImport.convert('.xml', shifted.encode())
        self.assertIn('Transformer "t3" has a phase displacement OpenDSS cannot represent', str(raised.exception))

    def test_transformer_tank_core_losses_match_the_reference(self):
        # NoLoadTest gives the exciting current, which includes the in-phase core-loss current (0.8246% for
        # %imag=0.8 and %noloadloss=0.2), and the core loss in kW.
        reference = native(TANK)
        xml = export_cim100(reference).decode()
        self.assertIn('excitingCurrent>0.82462113<', xml)
        omd = feederImport.convert('.xml', xml.encode())
        transformer = next(row for row in omd['tree'].values() if row.get('name') == 't3')
        self.assertAlmostEqual(float(transformer['%imag']), .8, places=6)
        self.assertAlmostEqual(float(transformer['%noloadloss']), .2, places=6)
        imported = solve(omd)
        for engine in (imported, reference):
            engine.Circuit.SetActiveElement('transformer.t3')
        for got, expected in zip(imported.CktElement.Losses(), reference.CktElement.Losses()):
            self.assertAlmostEqual(got, expected, delta=abs(expected) * 1e-3)

    def test_ieee37_cim100_export_imports_and_matches_the_native_solution(self):
        # The repo's IEEE 37 circuit: a 4.8 kV delta feeder behind a 230 kV delta-delta substation, with an
        # open-delta pair of line-to-line regulators, delta loads, a 480 V transformer and exponential (CVR)
        # loads, OpenDSS load model 4 with its default exponents 1 and 2. The export writes one shared
        # LoadResponseCharacteristic for those loads, so other exponents are set on it and on the reference.
        text = Path(omfDir, 'solvers', 'opendss', 'ieee37.clean.dss').read_text()
        for exponents in (('1', '2'), ('0.8', '3')):
            with self.subTest(exponents=exponents):
                reference = native(text.replace('model=4', 'model=4 cvrwatts={} cvrvars={}'.format(*exponents)))
                xml = export_cim100(reference).decode()
                for field, default, value in zip(('pVoltageExponent', 'qVoltageExponent'), ('1', '2'), exponents):
                    if value != default:
                        xml = edit_record(xml, 'LoadResponseCharacteristic', 'Mix Motor/Res', f'{field}>{default}<',
                                          f'{field}>{value}<')
                omd = feederImport.convert('.xml', xml.encode())
                load = next(row for row in omd['tree'].values() if row.get('name') == 's714a')
                self.assertEqual((load['model'], load['cvrwatts'], load['cvrvars']), ('4', *exponents))
                imported = solve(omd)
                self.assertTrue(imported.Solution.Converged())
                self.assertNotEqual(set(winding_taps(reference).values()), {1})
                self.assertEqual(winding_taps(imported), winding_taps(reference))
                self.compare(imported, reference, 5e-4)

    def test_center_tapped_transformer_round_trip(self):
        reference = native(CENTER_TAP)
        omd = feederImport.convert('.xml', export_cim100(reference))
        rows = {(row['object'], row.get('name')): row for row in omd['tree'].values()}
        transformer = rows['transformer', 'ct']
        self.assertEqual((transformer['windings'], transformer['phases'], transformer['kvs']), ('3', '1', '[7.2, 0.12, 0.12]'))
        imported = solve(omd)
        self.assertTrue(imported.Solution.Converged())
        got, bases = node_voltages(imported, per_unit=False)
        expected, _ = node_voltages(reference, per_unit=False)
        self.assertEqual(set(got), set(expected))
        for key, value in expected.items():
            self.assertAlmostEqual(got[key], value, delta=value * 1e-6, msg=key)
        # Each 120 V leg of the split-phase secondary has a 120 V base.
        self.assertAlmostEqual(bases['m'], .12, places=5)
        self.assertAlmostEqual(bases['p'], 12.47 / 3 ** .5, places=5)

    def test_cim_errors_name_the_problem(self):
        xml = self.ieee13_cim
        unknown = xml.replace('SinglePhaseKind.C"', 'SinglePhaseKind.X"', 1)
        mismatch = edit_record(xml, 'EnergyConsumer', '652', r'BaseVoltage rdf:resource="urn:uuid:[^"]+"',
                               f'BaseVoltage rdf:resource="urn:uuid:{base_voltage(xml, 480)}"')
        across = edit_record(mismatch, 'ACLineSegment', '684652', r'<cim:ConductingEquipment.BaseVoltage [^>]+>', '')
        dangling = edit_record(xml, 'PowerTransformerEnd', 'xfm1_End_2', r'<cim:TransformerEnd.Terminal [^>]+>', '')
        load = cim_record(xml, 'EnergyConsumer', '652')
        unsupported = xml.replace(load, load.replace('cim:EnergyConsumer>', 'cim:PowerElectronicsConnection>').replace(
            '<cim:EnergyConsumer ', '<cim:PowerElectronicsConnection ', 1))
        for case, payload, message in [
                ('unknown phase', unknown, 'has unknown phases "X"'),
                ('voltage mismatch at a bus', mismatch, 'Voltage mismatch at bus "652": Load "652" is 0.48 kV but Line "684652" is 4.16 kV'),
                ('voltage mismatch across a line', across, 'Voltage mismatch across Line "684652": bus "684" is 4.16 kV and bus "652" is 0.48 kV'),
                ('dangling transformer', dangling, 'Transformer "xfm1" is dangling: end 2 is not connected to a bus'),
                ('unsupported class', unsupported, 'Unsupported CIM equipment "PowerElectronicsConnection"')]:
            with self.subTest(case=case):
                with self.assertRaises(feederImport.ImportProblem) as raised:
                    feederImport.convert('.xml', payload.encode())
                self.assertIn(message, str(raised.exception))

    def test_unbalanced_two_voltage_geojson_matches_a_hand_written_model(self):
        omd = feederImport.convert('.geojson', json.dumps(UNBALANCED).encode())
        imported = solve(omd)
        self.assertTrue(imported.Solution.Converged())
        # The same circuit written by hand from the schema in the editor guide. A single-phase winding
        # or load on one phase is rated at the level's kV / sqrt(3).
        ln = 12.47 / 3 ** .5
        reference = native(f'''new circuit.ref bus1=substation basekv=12.47
new line.main bus1=substation bus2=junction phases=3 length=1 units=none r1=0.35 x1=0.75 r0=0.85 x0=2.1 c1=0 c0=0
new line.farm_lateral bus1=junction.2 bus2=farm_tap.2 phases=1 length=1 units=none r1=0.9 x1=0.8 r0=0.9 x0=0.8 c1=0 c0=0
new line.orchard_lateral bus1=junction.1.3 bus2=orchard_tap.1.3 phases=2 length=1 units=none r1=0.6 x1=0.55 r0=0.6 x0=0.55 c1=0 c0=0
new line.orchard_cutout bus1=orchard_tap.1.3 bus2=orchard.1.3 phases=2 switch=yes
new transformer.plant_xfmr phases=3 windings=2 buses=[junction, plant] conns=[delta, wye] kvs=[12.47, 0.48] kvas=[750, 750] %rs=[0.5, 0.5] xhl=5.75
new transformer.barn_xfmr phases=1 windings=2 buses=[farm_tap.2, barn.2] kvs=[{ln}, {0.208 / 3 ** .5}] kvas=[25, 25] %rs=[0.7, 0.7] xhl=2
new load.store bus1=junction.1 phases=1 kv={ln} kw=80 kvar=20
new load.plant_motors bus1=plant phases=3 kv=0.48 kw=450 kvar=200
new load.barn_lights bus1=barn.2 phases=1 kv={0.208 / 3 ** .5} kw=12 kvar=4
new load.orchard_pumps bus1=orchard.1.3 phases=1 conn=delta kv=12.47 kw=60 kvar=25
set voltagebases=[12.47, 0.48, 0.208]''')
        worst = self.compare(imported, reference, 1e-9)
        self.assertLess(worst, 1e-9)
        volts, bases = node_voltages(imported)
        self.assertEqual({node for bus, node in volts if bus == 'farm_tap'}, {2})
        self.assertEqual({node for bus, node in volts if bus == 'orchard'}, {1, 3})
        self.assertAlmostEqual(bases['plant'], .48 / 3 ** .5, places=5)
        self.assertTrue(all(.95 < value < 1.01 for value in volts.values()))
        loads = 80 + 450 + 12 + 60
        self.assertGreater(-imported.Circuit.TotalPower()[0], loads)
        self.assertLess(-imported.Circuit.TotalPower()[0], loads * 1.02)

    def test_geojson_errors_name_the_problem(self):
        def change(name, **props):
            case = json.loads(json.dumps(UNBALANCED))
            feature = next(f for f in case['features'] if f['properties']['name'] == name)
            for key, value in props.items():
                if value is None:
                    feature['properties'].pop(key, None)
                else:
                    feature['properties'][key] = value
            return case

        island = json.loads(json.dumps(UNBALANCED))
        island['features'] += [
            {'type': 'Feature', 'properties': {'object': 'bus', 'name': name, 'kv': kv},
             'geometry': {'type': 'Point', 'coordinates': point}}
            for name, kv, point in (('shed', 12.47, [4.33, 50.83]), ('shed_lv', 0.48, [4.34, 50.83]))]
        island['features'].append({'type': 'Feature', 'properties': {
            'object': 'transformer', 'name': 'shed_xfmr', 'from': 'shed', 'to': 'shed_lv', 'kv_from': 12.47, 'kv_to': 0.48,
            'kva': 50, 'r_pct': 1, 'x_pct': 3}, 'geometry': {'type': 'LineString', 'coordinates': [[4.33, 50.83], [4.34, 50.83]]}})
        unmatched = change('plant_xfmr', to=None)
        unmatched['features'][11]['geometry']['coordinates'][-1] = [4.5, 50.5]
        for case, data, message in [
                ('unknown phases', change('farm_lateral', phases='ABD'),
                 'Line "farm_lateral" has unknown phases "ABD". Give phases as the letters A, B and C'),
                ('repeated phase', change('barn_lights', phases='BB'), 'Load "barn_lights" has unknown phases "BB"'),
                ('voltage mismatch across a switch', change('orchard', kv=0.48),
                 'Voltage mismatch across Switch "orchard_cutout": bus "orchard_tap" is 12.47 kV and bus "orchard" is 0.48 kV'),
                ('voltage mismatch at a bus', change('barn_xfmr', kv_to=0.24),
                 'Voltage mismatch at bus "barn": Transformer "barn_xfmr" is 0.24 kV but Bus "barn" is 0.208 kV'),
                ('transformer to a missing bus', change('plant_xfmr', to='nowhere'),
                 'Transformer "plant_xfmr" is dangling: connect each end to a defined bus'),
                ('transformer end on no bus', unmatched, 'Transformer "plant_xfmr" is dangling: match each end'),
                ('transformer without a path to the source', island,
                 'Transformer "shed_xfmr" is dangling: bus "shed" has no path to the source'),
                ('phase that does not reach the bus', change('barn_lights', phases='A'),
                 'Load "barn_lights" uses phase A at bus "barn", but phase A does not reach that bus from the source'),
                ('missing secondary voltage', change('barn_xfmr', kv_to=None), 'Transformer "barn_xfmr" needs kv_from and kv_to'),
                ('delta single-phase winding', change('barn_xfmr', conn_to='delta'), 'Delta applies to three-phase transformers'),
                ('single-phase source', change('substation', phases='A'), 'The source must supply phases A, B and C')]:
            with self.subTest(case=case):
                with self.assertRaises(feederImport.ImportProblem) as raised:
                    feederImport.convert('.geojson', json.dumps(data).encode())
                self.assertIn(message, str(raised.exception))

    def test_geojson_phase_numbers_and_balanced_files_still_import(self):
        case = json.loads(GIS)
        case['features'][2]['properties']['phases'] = 3
        rows = dssConvert.evilGldTreeToDssTree(feederImport.convert('.geojson', json.dumps(case).encode())['tree'])
        line = next(row for row in rows if row.get('object') == 'line.main')
        self.assertEqual((line['bus1'], line['bus2'], line['phases']), ('supply', 'town', '3'))
