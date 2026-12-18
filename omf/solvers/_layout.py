"""Schematic coordinates shared by the distribution and transmission viewers."""

import math
import statistics
from collections import Counter, defaultdict, deque

import networkx as nx


def schematic_layout(graph):
	"""Lay out an unweighted, undirected circuit, retaining isolated nodes."""
	topology = nx.Graph(graph.edges())
	topology.add_nodes_from(graph)
	return {node: (1000 * x, 1000 * y) for node, (x, y) in nx.kamada_kawai_layout(topology).items()}


# Meters in one unit of length, by the names OpenDSS gives its units.
_METERS = {'mi': 1609.344, 'kft': 304.8, 'km': 1000.0, 'm': 1.0, 'ft': 0.3048, 'in': 0.0254, 'cm': 0.01, 'mm': 0.001}


def length_in_meters(value, units):
	'''
	Turn a line's length into meters.
	:param value: the length, a number or text
	:param units: the unit's name as OpenDSS writes it (mi, kft, km, m, ft, in, cm, mm). Any other value means the unit is not known.
	:type units: str
	:return: the length in meters, or None when the length is not a number above zero or its unit is not known
	:rtype: float
	'''
	try:
		number = float(value)
	except (TypeError, ValueError):
		return None
	factor = _METERS.get(str(units).strip().lower())
	if factor is None or not math.isfinite(number) or number <= 0:
		return None
	return number * factor


def branch_lengths(graph, default_units, length='length', units='units', out='meters'):
	'''
	Give every branch of a circuit graph a length in meters, for tree_layout().
	- A line with a length in a known unit keeps it.
	- A line with a length in no known unit gets the typical length of the lines that have one. When no line has a known unit, the lengths
	  are used in proportion to each other, with the typical one set to 50 m.
	- A branch without a length, such as a transformer, a switch or the link of a child to its parent, gets a short length.
	:param graph: the circuit. An edge may carry a length and the name of its unit, under the attribute names given by length and units.
	:type graph: networkx.Graph
	:param default_units: the unit of a length that names none. 'ft' for a GridLAB-D circuit, 'none' for an OpenDSS circuit.
	:type default_units: str
	:param length: the name of the edge attribute that holds a line's length
	:type length: str
	:param units: the name of the edge attribute that holds the unit of that length
	:type units: str
	:param out: the name of the edge attribute that receives the length in meters
	:type out: str
	:return: the short length in meters, and whether any line had a length in a known unit
	:rtype: tuple
	'''
	edges = [d for _, _, d in graph.edges(data=True)]
	real, relative = {}, {}
	for i, d in enumerate(edges):
		meters = length_in_meters(d.get(length), d.get(units) or default_units)
		if meters:
			real[i] = meters
		else:
			try:
				number = float(d.get(length))
			except (TypeError, ValueError):
				continue
			if math.isfinite(number) and number > 0:
				relative[i] = number
	typical = statistics.median(real.values()) if real else 50.0
	per_unit = typical / statistics.median(relative.values()) if relative and not real else None
	short = min(max(typical * 0.2, 2.0), 20.0)
	for i, d in enumerate(edges):
		if i in real:
			d[out] = max(real[i], short / 2)
		elif i in relative:
			d[out] = max(relative[i] * per_unit, short / 2) if per_unit else typical
		else:
			d[out] = short
	return short, bool(real)


def tree_layout(graph, fixed=None, root=None, length='length', default_length=1.0):
	'''
	Place the nodes of a circuit by walking it as a tree. This is fast on large feeders, about 0.01 s for 6,000 buses.
	- Each node without a position is put at its branch's length from the node it hangs from. The branches of a node share a wedge of
	  directions by the number of nodes behind each, so a large branch gets more room than a small one.
	- A position that is given never moves. Nodes without one hang off the nearest node that has one, on the side away from its placed
	  neighbours.
	- A branch that closes a loop is not walked. It is simply drawn between its two placed ends.
	- A part that no branch joins to the rest is laid out on its own, and these parts are set in rows below what is placed.
	:param graph: the circuit. An edge's length is read from the edge attribute named by length.
	:type graph: networkx.Graph
	:param fixed: the positions that exist, as node to (x, y), in the unit of the lengths. None means no node has one.
	:type fixed: dict
	:param root: the node where the walk starts when no position is given. None means the first node of the graph.
	:param length: the name of the edge attribute that holds a branch's length
	:type length: str
	:param default_length: the length of a branch whose attribute is missing, is not a number or is not above zero
	:type default_length: float
	:return: a position for every node, as node to (x, y)
	:rtype: dict
	'''
	nodes = list(graph.nodes)
	if not nodes:
		return {}
	if not default_length or default_length <= 0:
		default_length = 1.0
	def span(a, b):
		try:
			value = float(graph.edges[a, b].get(length))
		except (TypeError, ValueError):
			return default_length
		return value if math.isfinite(value) and value > 0 else default_length
	# - Two nodes never share a point, unless both positions were given. A new node whose point is taken turns by the golden angle and steps
	#   a little further out until it is free.
	gap = default_length / 20
	def walk(pos, starts, wedge, seen):
		# - Breadth first from the starts, so each unplaced node hangs from the placed node that reaches it in the fewest branches. Each
		#   placed node carries a heading and the width of the wedge that its branches share.
		taken = {(round(x / gap), round(y / gap)) for x, y in pos.values()}
		parent, order, queue = {}, [], deque(starts)
		while queue:
			n = queue.popleft()
			for m in graph[n]:
				if m not in seen:
					seen.add(m)
					parent[m] = n
					order.append(m)
					queue.append(m)
		behind = Counter()
		for n in reversed(order):
			behind[n] += 1
			behind[parent[n]] += behind[n]
		branches = defaultdict(list)
		for n in order:
			branches[parent[n]].append(n)
		for n in starts + order:
			if n not in branches:
				continue
			heading, width = wedge[n]
			total = sum(behind[m] for m in branches[n])
			at = heading - width / 2
			for m in branches[n]:
				share = width * behind[m] / total
				angle, distance = at + share / 2, span(n, m)
				for attempt in range(200):
					x, y = pos[n][0] + math.cos(angle) * distance, pos[n][1] + math.sin(angle) * distance
					cell = (round(x / gap), round(y / gap))
					if cell not in taken:
						break
					angle += 2.399963229728653
					distance += gap * 2
				taken.add(cell)
				pos[m] = (x, y)
				wedge[m] = (at + share / 2, min(share, math.pi))
				at += share
	# - The part of the circuit that holds the given positions, or the root when none is given
	pos = {n: (float(p[0]), float(p[1])) for n, p in (fixed or {}).items() if n in graph}
	wedge = {}
	if pos:
		starts = [n for n in pos if any(m not in pos for m in graph[n])]
		for n in starts:
			placed = [pos[m] for m in graph[n] if m in pos]
			if placed:
				cx, cy = statistics.fmean(p[0] for p in placed), statistics.fmean(p[1] for p in placed)
				wedge[n] = (math.atan2(pos[n][1] - cy, pos[n][0] - cx) if (cx, cy) != pos[n] else 0.0, math.pi)
			else:
				wedge[n] = (0.0, 2 * math.pi)
	else:
		first = root if root in graph else nodes[0]
		pos[first] = (0.0, 0.0)
		wedge[first] = (0.0, 2 * math.pi)
		starts = [first]
	seen = set(pos)
	walk(pos, starts, wedge, seen)
	if len(pos) == len(nodes):
		return pos
	# - Every other part is laid out on its own around its first node
	parts = []
	for n in nodes:
		if n not in seen:
			seen.add(n)
			part = {n: (0.0, 0.0)}
			walk(part, [n], {n: (0.0, 2 * math.pi)}, seen)
			xs, ys = [p[0] for p in part.values()], [p[1] for p in part.values()]
			parts.append((part, min(xs), max(xs), min(ys), max(ys)))
	# - The parts go in rows below what is placed, left to right, and a row is as wide as the placed part or as a square that holds them all
	margin = default_length * 4
	left, right = min(p[0] for p in pos.values()), max(p[0] for p in pos.values())
	bottom = min(p[1] for p in pos.values())
	width = max(right - left, math.sqrt(sum((x1 - x0 + margin) * (y1 - y0 + margin) for _, x0, x1, y0, y1 in parts)))
	x, y, row = left, bottom - margin, 0.0
	for part, x0, x1, y0, y1 in parts:
		if x > left and x + (x1 - x0) > left + width:
			x, y, row = left, y - row - margin, 0.0
		for n, p in part.items():
			pos[n] = (p[0] - x0 + x, p[1] - y1 + y)
		x += x1 - x0 + margin
		row = max(row, y1 - y0)
	return pos
