"""Compare phase measurements and preserve circuit files in OpenDSS reports."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

from omf.solvers import opendss


class VoltageReportTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(temp.name)
        self.folder = Path(temp.name, 'sample')
        self.folder.mkdir()
        self.path = self.folder / 'input.dss'
        self.path.write_text("""clear
new circuit.test bus1=001 basekv=12.47
new line.l1 bus1=001.3 bus2=01.3 phases=1 length=1 units=mi
new load.a bus1=01.3 kw=5 kv=7.2 phases=1 pf=1
new line.l2 bus1=001.1 bus2=NA.1 phases=1 length=1 units=mi
set voltagebases=[12.47]
""")

    def test_numeric_and_na_bus_ids_survive_solver_and_csv_comparison(self):
        frame = opendss.getVoltages(self.path, keep_output=True)
        self.assertEqual(set(frame.index), {'001', '01', 'NA'})
        _, differences = opendss.voltageCompare(frame, self.folder / 'voltages.csv')
        self.assertEqual(differences.loc['RMSE'].max(), 0)

    def test_transient_export_leaves_existing_report_and_working_directory_alone(self):
        report = self.folder / 'voltages.csv'
        report.write_text('saved results')
        start = Path.cwd()
        opendss.getVoltages(Path('sample/input.dss'))
        self.assertEqual(start, Path.cwd())
        self.assertEqual(report.read_text(), 'saved results')
        bases = opendss.get_bus_kv_mappings(Path('sample/input.dss'))
        self.assertAlmostEqual(bases['01'], 12.47 / 3**.5)
        self.assertEqual(start, Path.cwd())

    def test_sparse_phase_positions_and_angle_wrap(self):
        frame = pd.DataFrame({' Node1': [3, 1], ' Magnitude1': [120, 240], ' Angle1': [179, 1],
                              ' Node2': [1, 0], ' Magnitude2': [119, 0], ' Angle2': [2, 0],
                              ' Node3': [0, 0], ' Magnitude3': [0, 0], ' Angle3': [0, 0]},
                             index=['a', 'b'])
        other = frame.copy()
        other.loc['a'] = [1, 119, 2, 3, 122, -179, 0, 0, 0]
        _, differences = opendss.voltageCompare(frame, other)
        self.assertEqual(differences.loc['RMSE', ' Magnitude1 (V)'], 0)
        # Only bus a has phase C. Padded zeros at b must not dilute its error.
        self.assertEqual(differences.loc['RMSE', ' Magnitude3 (V)'], 2)
        self.assertEqual(differences.loc['RMSE', ' Angle3 (deg)'], 2)

    def test_histograms_only_count_nodes_on_the_named_phase(self):
        with patch.object(opendss.plt, 'hist', wraps=opendss.plt.hist) as hist:
            opendss.voltagePlot(str(self.path))
        counts = {call.kwargs['label']: len(call.args[0]) for call in hist.call_args_list}
        self.assertEqual(counts, {'Phase 1': 2, 'Phase 2': 1, 'Phase 3': 2})

    def test_new_solver_context_preserves_relative_paths(self):
        start = Path.cwd()
        self.assertEqual(set(opendss.get_meter_buses('sample/input.dss')), {'01'})
        self.assertEqual(Path.cwd(), start)
        rows = opendss.dssConvert.dssToTree('new load.test bus1=b kva=10 pf=.7', is_path=False)
        graph, _ = opendss.dss_to_nx_fulldata(None, tree=rows)
        self.assertAlmostEqual(graph.nodes['test']['kw'], 7)
        self.assertEqual(Path.cwd(), start)
