"""Offline GridLAB-D vs OpenDSS reliability checks using real local solvers."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

from omf.models import outageCost, smartSwitching
from omf.solvers import flisr
from omf.solvers.gridlabd import feeder
from omf.solvers.opendss import reliability
if __package__:
    from .engine_comparison import assert_match, gridlabd_snapshot, load_feeder, opendss_snapshot
else:
    from engine_comparison import assert_match, gridlabd_snapshot, load_feeder, opendss_snapshot


# Candidate recloser, fault downstream of the candidate, second independent fault.
CASES = (
    ('ieee13', 'overhead_line4', 'overhead_line6', 'overhead_line11'),
    ('ieee37nodeFaultTester', 'node709-708', 'node708-733', 'node705-742'),
    ('Olin Barre LatLon', '17903', '18265', '57850'),
)


def setup_feeder(name):
    omd = load_feeder(name)
    for obj in omd['tree'].values():
        if obj.get('module') == 'powerflow':
            obj['solver_method'] = 'NR'  # Required by GridLAB-D's fault_check.
    if name == 'ieee37nodeFaultTester':
        feeder.insert(omd['tree'], {'module': 'tape'})  # For the snapshot recorder.
    return omd


def with_recloser(omd, candidate):
    modified = deepcopy(omd)
    for key, obj in modified['tree'].items():
        if obj.get('name') == candidate:
            modified['tree'][key] = {
                'object': 'recloser', 'name': candidate + '_addedRecloser',
                'from': obj['from'], 'to': obj['to'], 'phases': obj['phases']}
            return modified
    raise ValueError(candidate)


class SnapshotReplayTests(unittest.TestCase):
    def test_ieee13_independent_events_start_with_service_restored(self):
        # Both events start with all nine customers in service.
        with TemporaryDirectory() as folder:
            path = Path(folder, 'ieee13.omd')
            path.write_text(json.dumps(setup_feeder('ieee13')))
            events = Path(folder, 'history.csv')
            events.write_text('Object Name,Start,Finish\n'
                              'overhead_line6,2000-01-01 03:00:00,2000-01-01 04:00:00\n'
                              'overhead_line11,2000-01-02 03:00:00,2000-01-02 03:01:00\n')
            cases = smartSwitching._dssAnalysis(
                str(path), str(events), folder, 'False', 'overhead_line', 'overhead_line4',
                'EXPONENTIAL', '8e-9', '0', 'UNIFORM', '60', '90', '90', '2000-01-01 00:00:00', 'TLG', 60)
            self.assertEqual(cases[1]['Number customers affected'].tolist(), [9, 9])
            self.assertEqual(cases[2]['Number customers affected'].tolist(), [6, 9])
            self.assertEqual(cases[5], {'noRecl-MAIFI': 1, 'recl-MAIFI': 1})
            self.assertEqual(json.loads(path.read_text()), setup_feeder('ieee13'))

    def test_random_generator_respects_cap_and_year_and_handles_no_events(self):
        start = pd.Timestamp('2024-01-01')
        duration = smartSwitching._distribution('UNIFORM', 200, 201)
        wait = smartSwitching._distribution('UNIFORM', 20_000_000, 20_000_001)
        events = smartSwitching._randomEvents(['a', 'b'], start, wait, duration, 90)
        self.assertEqual(sorted(events['Object Name']), ['a', 'b'])
        self.assertEqual((events.Finish - events.Start).dt.total_seconds().tolist(), [90, 90])
        empty = smartSwitching._randomEvents(
            ['a'], start, smartSwitching._distribution('UNIFORM', 40_000_000, 40_000_001), duration, 90)
        self.assertTrue(empty.empty)

    def test_complete_cooperative_outage_log_and_ties(self):
        with TemporaryDirectory() as folder:
            study = Path(folder, 'co-op')
            self.assertTrue(outageCost.new(str(study)))
            inputs = json.loads((study / 'allInputData.json').read_text())
            records = pd.read_csv(study / inputs['outageDataFileName'], dtype=str, keep_default_na=False)
            switched, coverage = outageCost._afterFlisr(
                records, study / (inputs['feederName1'] + '.omd'), study / inputs['tieDataFileName'],
                checkVoltages=True)
            self.assertEqual(coverage, dict(isolated=867, unmatched=0, notIsolated=181,
                                            noMeters=25, openDssStates=28))
            self.assertEqual(len(switched), 1073)
            self.assertEqual(outageCost.stats(switched, 200, 192),
                             (109.36458, 1.32292, 82.66929, 0.99979, 51.18229))

    def test_overhead_fault_requires_a_source_path(self):
        tree = setup_feeder('ieee13')['tree']
        for obj in tree.values():
            if obj.get('name') == 'overhead_line4':
                obj.update(object='switch', status='OPEN')
        with self.assertRaisesRegex(ValueError, 'source path'):
            reliability.replay(tree, pd.DataFrame({'Object Name': ['overhead_line6']}), 'TLG')


@unittest.skipUnless(shutil.which('gridlabd'), 'Requires the local GridLAB-D executable')
class ReliabilityEngineTests(unittest.TestCase):
    def test_delta_meter_recovers_between_sequential_faults(self):
        # A meter inheriting the B-C load's delta connection in GridLAB-D
        # continued to report an outage after both conductor voltages recovered.
        source = setup_feeder('ieee13')
        original = gridlabd_snapshot(source)
        metered = deepcopy(source)
        feeder.insert(metered['tree'], dict(object='meter', groupid='METERTEST', phases='BCD',
                      nominal_voltage='2401.7771', name='Load646_meter', parent='Load646'))
        metered['tree'] = smartSwitching._meteringTree(metered['tree'])
        measured = gridlabd_snapshot(metered)
        self.assertAlmostEqual(original['kw'], measured['kw'], delta=0.001)
        for point, volts in original['volts'].items():
            self.assertAlmostEqual(measured['volts'][point], volts, delta=0.001)
        for phase in (2, 3):
            self.assertAlmostEqual(measured['volts']['Load646_meter', phase],
                                   measured['volts']['Load646', phase], delta=0.001)

        with TemporaryDirectory() as folder:
            path = Path(folder, 'feeder.omd')
            path.write_text(json.dumps(source))
            feeder.omdToGlm(path, folder)
            events = Path(folder, 'history.csv')
            events.write_text('Object Name,Start,Finish\n'
                              'overhead_line6,2000-01-01 03:00:00,2000-01-01 04:00:00\n'
                              'overhead_line11,2000-01-02 03:00:00,2000-01-02 03:01:00\n')
            args = (str(events), folder, 'False', 'overhead_line', 'overhead_line4',
                    'EXPONENTIAL', '8e-9', '0', 'UNIFORM', '60', '90', '90', '2000-01-01 00:00:00', 'TLG', 60)
            chronological = smartSwitching.recloserAnalysis(str(path.with_suffix('.glm')), *args)
            snapshots = smartSwitching._dssAnalysis(str(path), *args)
            self.assertEqual(chronological[1]['Number customers affected'].astype(int).tolist(), [9, 9])
            self.assertEqual(chronological[2]['Number customers affected'].astype(int).tolist(), [6, 9])
            self.assertEqual(chronological[4:], snapshots[4:])

    def test_independent_faults_and_candidate_voltages(self):
        for name, candidate, first, second in CASES:
            with self.subTest(feeder=name), TemporaryDirectory() as folder:
                source = setup_feeder(name)
                path = Path(folder, 'sample.omd')
                path.write_text(json.dumps(source))
                feeder.omdToGlm(path, folder)
                for omd in (source, with_recloser(source, candidate)):
                    assert_match(self, gridlabd_snapshot(omd), opendss_snapshot(omd))
                # Reset both engines between independent events. The cooperative
                # fuse also adds its one-hour replacement delay to the second fault.
                for line, end in [(first, '04:00:00'), (second, '03:01:00')]:
                    csv = Path(folder, 'fault.csv')
                    csv.write_text('Object Name,Start,Finish\n'
                                   f'{line},2000-01-01 03:00:00,2000-01-01 {end}\n')
                    args = (str(csv), folder, 'False', 'overhead_line', candidate,
                            'EXPONENTIAL', '8e-9', '0', 'UNIFORM', '60', '90', '90',
                            '2000-01-01 00:00:00', 'TLG', 60)
                    gld = smartSwitching.recloserAnalysis(str(path.with_suffix('.glm')), *args)
                    dss = smartSwitching._dssAnalysis(str(path), *args)
                    self.assertEqual(gld[0], dss[0])
                    self.assertEqual(gld[4:], dss[4:])  # SAIDI, SAIFI and MAIFI for both scenarios.
                    for grid, opened in zip(gld[1:3], dss[1:3]):
                        self.assertEqual(grid['Number customers affected'].astype(int).tolist(),
                                         opened['Number customers affected'].tolist())
                        self.assertEqual(grid['Protective Device'].tolist(), opened['Protective Device'].tolist())

    def test_post_isolation_voltages_and_restoration_credit(self):
        for name, candidate, line, _ in CASES:
            with self.subTest(feeder=name), TemporaryDirectory() as folder:
                omd = with_recloser(setup_feeder(name), candidate)
                tree = omd['tree']
                path = Path(folder, 'sample.omd')
                path.write_text(json.dumps(omd))
                ties = Path(folder, 'ties.csv')
                ties.write_text('name,phases,from,to,object\n')
                plan = flisr.switchingPlan(tree, flisr._readTies(ties), line)
                self.assertTrue(plan['isolated'])
                customers = [o['name'] for o in tree.values() if o.get('object') in ('meter', 'triplex_meter')
                             or (o.get('object') == 'load' and 'parent' not in o)]
                events = pd.DataFrame([{'Object Name': line, 'Meters Affected': ' '.join(customers),
                                        'Start': '2000-01-01 03:00:00', 'Finish': '2000-01-01 04:00:00'}])
                legacy, _ = outageCost._afterFlisr(events, path, ties)
                tested, coverage = outageCost._afterFlisr(events, path, ties, checkVoltages=True)
                self.assertEqual(coverage['openDssStates'], 1)
                self.assertEqual(outageCost.stats(tested, 60, len(customers)),
                                 outageCost.stats(legacy, 60, len(customers)))
                # GridLAB-D needs a connected circuit. Simulate only the live side
                # of the cut, retaining all configuration objects and manual taps.
                powered = plan['powered']
                omd['tree'] = {
                    k: o for k, o in plan['tree'].items()
                    if ('from' not in o or (o['from'] in powered and o['to'] in powered))
                    and ('parent' not in o or o['parent'] in powered)
                    and (o.get('object') not in ('meter', 'triplex_meter', 'node', 'load', 'triplex_node')
                         or o['name'] in powered)}
                for obj in omd['tree'].values():
                    obj.pop('sense_node', None)  # Remote bus may have been isolated.
                grid = gridlabd_snapshot(omd)
                assert_match(self, grid, opendss_snapshot(omd))
                missing = set(customers) - {node for node, phase in grid['volts']}
                self.assertTrue(0 < len(missing) < len(customers))
                self.assertSetEqual(missing, set(tested.iloc[0]['Meters Affected'].split()))

    def test_complete_ieee37_file_matches_gridlabd(self):
        with TemporaryDirectory() as folder:
            path = Path(folder, 'study')
            self.assertTrue(smartSwitching.new(str(path)))
            inputs = json.loads((path / 'allInputData.json').read_text())
            inputs.update(generateRandomFaults='False', average_load_kw='1.5')
            conventional = smartSwitching.work(str(path), inputs)
            snapshot = smartSwitching.work(str(path), dict(inputs, reliabilityEngine='OpenDSS'))
            self.assertEqual(snapshot['reliability']['events'], 472)
            self.assertEqual(snapshot['reliability'], dict(conventional['reliability'], engine='OpenDSS'))
            self.assertEqual(snapshot['costStatsHtml'], conventional['costStatsHtml'])
