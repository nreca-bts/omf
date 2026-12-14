"""Schematic coordinates shared by the distribution and transmission viewers."""

import networkx as nx


def schematic_layout(graph):
	"""Lay out an unweighted, undirected circuit, retaining isolated nodes."""
	topology = nx.Graph(graph.edges())
	topology.add_nodes_from(graph)
	return {node: (1000 * x, 1000 * y) for node, (x, y) in nx.kamada_kawai_layout(topology).items()}
