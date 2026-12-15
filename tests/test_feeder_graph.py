"""Compare the feeder graph with the historical NetworkX 1.11 export."""
import json
from pathlib import Path
import unittest

from matplotlib import pyplot as plt

from omf import omfDir
from omf.solvers.gridlabd import feeder


class FeederGraphTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(omfDir, 'static', 'publicFeeders', 'Olin Barre Geo.omd')
        cls.graph = feeder.treeToNxGraph(json.loads(source.read_text())['tree'])

    def test_graph_matches_reference(self):
        fixture = Path(__file__).parent / 'fixtures' / 'feeders' / 'olin-barre-geo-nx-graph.json'
        reference = json.loads(fixture.read_text())
        self.assertEqual(list(self.graph.nodes), reference['nodes'])
        self.assertEqual(list(self.graph.edges), [tuple(edge) for edge in reference['edges']])

    def test_geographic_plot_contains_all_nodes(self):
        figure, axes = plt.subplots()
        self.addCleanup(plt.close, figure)
        feeder.latLonNxGraph(self.graph, showPlot=False)
        self.assertEqual(len(axes.collections[-1].get_offsets()), self.graph.number_of_nodes())
