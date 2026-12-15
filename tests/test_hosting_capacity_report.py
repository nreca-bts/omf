"""Model-free hosting capacity reports from controlled solver output."""
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from omf.models import __neoMetaModel__, hostingCapacity

VOLTAGE = [('A', 70), ('B', 35)]
THERMAL = [('A', 20), ('B', 100)]
HEADERS = ['busname', 'min_allowed_kW', 'voltage_cap_kW', 'thermal_cap_kW']


def write_csv(path, header, rows):
    with path.open('w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)


def run_case(folder, voltage, thermal, *, algorithm='sandia1', stale=False, pairing='completed', kvar=2, iowa_header='kw_hostable'):
    buses = sorted({row[0] for row in voltage + (thermal or [])})
    feeder = {'syntax': 'DSS', 'attachments': {}, 'tree': {
        str(i): {'object': 'bus', 'name': bus, 'longitude': str(-100+i/100), 'latitude': '38'}
        for i, bus in enumerate(buses, 1)
    }}
    inputs = dict(modelType='hostingCapacity', feederName1='circuit', runAmiAlgorithm='on',
                  runDownlineAlgorithm='off', runModelBasedAlgorithm='off', algorithm=algorithm,
                  AmiDataFileName='meter.csv', custTransPairingPresent=pairing,
                  completed_xfmrCustDataFileName='pairing.csv', xfLookupDataFileName='lookup.csv',
                  dgInverterSetting='constantPF', derPF=1, load_pf_est=1, overloadConstraint=1.2)
    (folder/'circuit.omd').write_text(json.dumps(feeder))
    (folder/'allInputData.json').write_text(json.dumps(inputs))
    write_csv(folder/'meter.csv', ['busname','datetime','v_reading','kw_reading','kvar_reading'],
              [(b,'2014-01-01T21:00Z',240,5,kvar) for b in buses])
    write_csv(folder/'pairing.csv',['busname','Transformer Index','X','Y'],[(b,1,i,i) for i,b in enumerate(buses)])
    write_csv(folder/'lookup.csv',['kVA','R_ohms_LV','X_ohms_LV'],[])
    thermal_path = folder/'outputMohcaThermalHC.csv'
    if stale:
        write_csv(thermal_path, ['busname','TCHC (kW)'], [('A',1),('B',2)])

    def sandia(**kwargs):
        write_csv(kwargs['out_path'], ['busname','kw_hostable'], voltage)

    def iowa(_source, destination):
        write_csv(destination, ['busname',iowa_header], voltage)

    def sandia_thermal(**kwargs):
        if thermal is None:
            # A previously saved public filename cannot stand in for this invocation's output.
            write_csv(thermal_path, ['busname','TCHC (kW)'], [('A',1),('B',2)])
        else:
            write_csv(kwargs['out_path'], ['busname','TCHC (kW)'], thermal)

    with patch.object(hostingCapacity.mohca_cl, 'sandia1', side_effect=sandia), \
         patch.object(hostingCapacity.mohca_cl, 'sandiaTCHC', side_effect=sandia_thermal) as thermal_solver, \
         patch.object(hostingCapacity.mohca_cl, 'iastate', side_effect=iowa):
        __neoMetaModel__.runForeground(str(folder))
    return thermal_solver.call_count


def read_report(folder):
    out = json.loads((folder/'allOutputData.json').read_text())
    headings = out['AMI_tableHeadings']
    rows = out['AMI_tableValues']
    text = (folder/'output_modelFreeFull.csv').read_text()
    csv_rows = list(csv.reader(io.StringIO(text)))
    attachment = json.loads((folder/'color.omd').read_text())['attachments']['coloringFiles']['output_modelFreeFull.csv']
    html = __neoMetaModel__.renderTemplate(str(folder), absolutePaths=True)
    table = html.split('id="AMIhostingCapacityTable"',1)[1].split('<table',1)[1].split('</table>',1)[0]
    table_rows = [[cell.text or '' for cell in tr] for tr in ElementTree.fromstring('<table'+table+'</table>').findall('tr')]
    return out, headings, rows, csv_rows, table_rows, attachment, text


class HostingCapacityReportTests(unittest.TestCase):
    def check_case(self, voltage, thermal, expected, *, combined=True, **options):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            calls = run_case(folder,voltage,thermal,**options)
            self.assertEqual(calls,int(combined))
            out, headings, rows, csv_rows, table, attachment, text = read_report(folder)
            self.assertEqual(out['stdout'],'Success')
            self.assertFalse(out['hideMap'])
            self.assertTrue(out['hostingCapacityMap'])
            self.assertEqual(headings,HEADERS if combined else HEADERS[:3])
            self.assertEqual(rows,expected)
            self.assertEqual(csv_rows[0],headings)
            self.assertEqual(table[0],headings)
            for actual, html, row in zip(csv_rows[1:],table[1:],expected,strict=True):
                self.assertEqual(actual[0],row[0])
                self.assertEqual(html[0],row[0])
                for cell, rendered, value in zip(actual[1:],html[1:],row[1:],strict=True):
                    if value is None:
                        self.assertEqual(cell,'')
                        self.assertEqual(rendered,'Unknown')
                    else:
                        self.assertEqual(float(cell),value)
                        self.assertEqual(float(rendered),value)
            self.assertEqual(attachment['csv'],text)
            self.assertEqual(headings[int(attachment['colorOnLoadColumnIndex'])],'min_allowed_kW')

    def test_thermal_order(self):
        for thermal in (THERMAL,THERMAL[::-1]):
            with self.subTest(thermal=thermal):
                self.check_case(VOLTAGE,thermal,[['A',20,70,20],['B',35,35,100]])

    def test_iowa_with_valid_kvar_and_pairing(self):
        for stale in (False,True):
            with self.subTest(stale=stale):
                self.check_case(VOLTAGE,THERMAL,[['A',70,70],['B',35,35]],
                                combined=False,algorithm='iastate',stale=stale)

    def test_iowa_native_header(self):
        self.check_case(VOLTAGE,THERMAL,[['A',70,70],['B',35,35]],
                        combined=False,algorithm='iastate',iowa_header='kW_hostable')

    def test_ids_and_unknown_limits(self):
        self.check_case([('001',70),('1',35),('007',''),('010',30),('024','inf'),('025',0)],
                        [('1',100),('001',20),('002',40),('007',25),('024','bad'),('025',0)],
                        [['001',20,70,20],['002',None,None,40],['007',None,None,25],
                         ['010',None,30,None],['024',None,None,None],['025',0,0,0],['1',35,35,100]])

    def test_no_fresh_thermal_result(self):
        self.check_case(VOLTAGE,None,[['A',None,70,None],['B',None,35,None]],stale=True)

    def test_text_ids_and_invalid_capacity(self):
        self.check_case([('NA',-2),('Bus',30),('bus','E01')],
                        [('bus',50),('NA',10),('Bus','-inf')],
                        [['Bus',None,30,None],['NA',None,None,10],['bus',None,None,50]])

    def test_duplicate_bus(self):
        for voltage, thermal in ((VOLTAGE+[VOLTAGE[0]],THERMAL),(VOLTAGE,THERMAL+[THERMAL[0]])):
            with self.subTest(voltage=voltage,thermal=thermal), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                run_case(folder,voltage,thermal)
                self.assertRegex((folder/'stderr.txt').read_text(),'[Dd]uplicate.*A')
                self.assertFalse((folder/'allOutputData.json').exists())

    def test_sandia_voltage_only(self):
        for opts in ({'pairing':'off'},{'kvar':''}):
            with self.subTest(opts=opts):
                self.check_case(VOLTAGE,THERMAL,[['A',70,70],['B',35,35]],
                                combined=False,stale=True,**opts)


class HostingCapacityMapTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.inputs = dict(runAmiAlgorithm='off', runModelBasedAlgorithm='off', runDownlineAlgorithm='on')
        self.feeder = json.dumps({'tree': {'1': {'object': 'bus', 'name': '001'}}, 'attachments': {}})
        (self.folder / 'output_downlineLoad.csv').write_text('bus,kw\n001,25\n')

    def test_ambiguous_selection_and_stale_map_are_not_input_circuits(self):
        (self.folder / 'color.omd').write_text(self.feeder)
        with self.assertRaisesRegex(ValueError, 'feeder'):
            hostingCapacity._feederOmd(self.folder, {'feederName1': 'missing'})
        for name in ('a', 'b'):
            (self.folder / f'{name}.omd').write_text(self.feeder)
        with self.assertRaisesRegex(ValueError, 'feeder'):
            hostingCapacity._feederOmd(self.folder, {})
        self.assertEqual(hostingCapacity._feederOmd(self.folder, {'feederName1': 'b'}).name, 'b.omd')

    def test_input_named_color_survives_map_generation(self):
        path = self.folder / 'color.omd'
        path.write_text(self.feeder)
        (self.folder / 'other.omd').write_text(self.feeder.replace('001', 'other'))
        output = {}
        hostingCapacity.hostingCapacityMap(self.folder, dict(self.inputs, feederName1='color'), output)
        self.assertEqual(path.read_text(), self.feeder)
        self.assertIn('001,25', output['hostingCapacityMap'])

    def test_only_first_active_report_has_a_default_coloring(self):
        (self.folder / 'circuit.omd').write_text(self.feeder)
        (self.folder / 'colorByModelBased.csv').write_text('bus,max_kw\n001,10\n')
        inputs = dict(self.inputs, runModelBasedAlgorithm='on')
        hostingCapacity.hostingCapacityMap(self.folder, inputs, {})
        color = self.folder / 'color.omd'
        files = json.loads(color.read_text())['attachments']['coloringFiles']
        self.assertEqual(files['colorByModelBased.csv']['colorOnLoadColumnIndex'], '1')
        self.assertNotIn('colorOnLoadColumnIndex', files['output_downlineLoad.csv'])
        hostingCapacity.hostingCapacityMap(self.folder, self.inputs, {})
        files = json.loads(color.read_text())['attachments']['coloringFiles']
        self.assertEqual(list(files), ['output_downlineLoad.csv'])
        self.assertEqual(files['output_downlineLoad.csv']['colorOnLoadColumnIndex'], '1')
