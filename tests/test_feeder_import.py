"""Distribution imports, including the actual SMART-DS snapshots shipped with the map."""
import io
import json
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
