"""Phase-resolved OpenDSS measurements on a GridLAB-D feeder at one instant."""
import csv
import math
from pathlib import Path
import warnings

import opendssdirect as dss

from omf.solvers.gridlabd import feeder
from omf.solvers.opendss import gldToDss


def useOpenDss(inputs):
	"""Existing studies retain their original solver until explicitly changed."""
	engine = inputs.get('powerFlowEngine', 'GridLAB-D')
	if engine not in ('GridLAB-D', 'OpenDSS'):
		raise ValueError('Select GridLAB-D or OpenDSS for the power flow.')
	return engine == 'OpenDSS'


def checkStatic(tree):
	"""A static conversion must not silently lose player updates or dynamic loads."""
	for ob in tree.values():
		kind = ob.get('object', '').partition(':')[0]
		if kind in ('player', 'house', 'ZIPload', 'waterheater', 'pqload'):
			raise ValueError(f'OpenDSS needs fixed snapshot values for {kind} objects. '
			                 'Supply static loads or choose GridLAB-D.')


def _phasors(parts):
	return [complex(real, imag) for real, imag in zip(parts[::2], parts[1::2])]


class Snapshot:
	"""Solve once in an isolated context. All powers are VA, currents A, voltages V."""

	def __init__(self, tree, path):
		checkStatic(tree)
		path = Path(path).resolve()
		self.links = {}
		self.injections = {}
		# The phase controller sets P_Out and Q_Out, even if a saved feeder
		# contains an older VA_Out measurement.
		values = {ob['name'].strip('"\'') + '.VA_Out': complex(gldToDss._num(ob, 'P_Out'), gldToDss._num(ob, 'Q_Out'))
		          for ob in tree.values() if ob.get('object') == 'inverter' and 'P_Out' in ob}
		with warnings.catch_warnings(record=True) as caught:
			warnings.simplefilter('always')
			buses = gldToDss.gldTreeToDss(tree, path, values, linkElements=self.links, injectionElements=self.injections, fixedCurrent=True)
		for warning in caught:
			if issubclass(warning.category, UserWarning):
				raise ValueError(f'Cannot solve this static feeder. {warning.message} Choose GridLAB-D.')
		engine = dss.NewContext()
		engine.Basic.AllowChangeDir(False)
		engine.Text.Commands(f'redirect "{path}"\nset maxiterations=500 tolerance=1e-9\nsolve')
		if not engine.Solution.Converged():
			raise ValueError('OpenDSS did not converge. Check the feeder and load.')
		self.engine = engine
		# The circuit total includes current-source loads. Measure only the supplying voltage sources.
		self.supply = -1000 * sum(complex(*self._element('vsource.' + name).TotalPowers()[:2])
		                          for name in engine.Vsources.AllNames())
		voltages = dict(zip(engine.Circuit.AllNodeNames(), _phasors(engine.Circuit.AllBusVolts())))
		if not all(math.isfinite(abs(v)) for v in (*voltages.values(), self.supply)):
			raise ValueError('OpenDSS returned a nonfinite solution.')
		# GridLAB-D reports the complete parent bus on a child node, even for
		# a meter whose inverter connects to only one phase.
		self.volts = {name: [voltages.get(f'{bus.lower()}.{i}', 0j) for i in (1, 2, 3)]
		              for name, bus in buses.items()}

	def _element(self, name):
		if self.engine.Circuit.SetActiveElement(name) < 0:
			raise ValueError(f'OpenDSS did not create {name}.')
		return self.engine.CktElement

	def current(self, link, terminal=0):
		"""Sum the phasors flowing into a link, including individual regulator windings."""
		current = [0j] * 3
		for name in self.links[link]:
			element = self._element(name)
			if not element.Enabled():
				continue
			n = element.NumConductors()
			end = slice(terminal * n, (terminal + 1) * n)
			for phase, amps in zip(element.NodeOrder()[end], _phasors(element.Currents())[end]):
				if 1 <= phase <= 3:
					current[phase - 1] += amps
		return current

	def losses(self, link):
		return sum((complex(*self._element(name).Losses()) for name in self.links[link]), 0j)

	def powers(self, name):
		"""Yield each component's wired phases and solved power, positive into a load."""
		for element, phases in self.injections.get(name, ()):
			# Line-to-line Isource elements have two terminals at different phase voltages.
			yield phases, 1000 * sum(_phasors(self._element(element).TotalPowers()))

	def writeVoltages(self, path):
		"""Use the same phase columns as the GridLAB-D voltage dump."""
		with open(path, 'w', newline='') as stream:
			writer = csv.writer(stream)
			writer.writerow(['# OpenDSS snapshot in volts'])
			writer.writerow(['node_name'] + [f'volt{p}_{part}' for p in 'ABC' for part in ('real', 'imag')])
			for name, phases in self.volts.items():
				writer.writerow([name] + [x for z in phases for x in (z.real, z.imag)])


def measure(path, criticalNode, link, reverse):
	"""Steinmetz controller sample. Positive current enters the critical node."""
	result = Snapshot(feeder.parse(path), Path(path).with_suffix('.dss'))
	volts = result.volts[criticalNode]
	if not all(volts):
		raise ValueError('Steinmetz control requires a live three-phase critical node.')
	# Both OpenDSS terminal currents point into the element.
	amps = result.current(link, 0 if reverse else 1)
	return dict(zip('ABC', volts)), dict(zip('ABC', (-a for a in amps)))
