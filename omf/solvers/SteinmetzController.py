"""
Implement Steinmetz-inspired inverter-control routines for GridLAB-D feeder studies.
"""

# imports
import os, math, cmath, csv, shutil, subprocess, tempfile
from pathlib import Path
from collections import defaultdict, deque
from omf.solvers import gridlabd
from omf.solvers.gridlabd import feeder
from omf.solvers.opendss import gldToDss
from shutil import copyfile
import numpy

def moveAndCreateDir(sourcePath, dstDir):
	"""
	Perform move and create dir processing for the wrapped solver workflow.
	"""
	if os.path.isdir(dstDir) == False:
		os.makedirs(dstDir)
	else:
		shutil.rmtree(dstDir)
		os.makedirs(dstDir)

	shutil.copy(sourcePath, dstDir)

class PV_information:
	"""
	Store photovoltaic system metadata used by Steinmetz controller workflows.
	"""
	Parent = ""
	Phase = ""
	Rating = 0 
	P_Out = 0
	Q_Max = 0.0
	Name = " "
	Q_Out = 0.0

	def __init__(self,parent,phase,rating,P_out,Q_max,name,Q_out):
		"""
		Internal helper for steinmetz controller init processing.
		"""
		self.Parent = parent
		self.Phase = phase
		self.Rating = rating
		self.P_Out = P_out
		self.Q_Max = Q_max
		self.Name = name
		self.Q_Out = Q_out

def complexToString(complexNumber):
	"""
	Perform complex to string processing for the wrapped solver workflow.
	"""
	if complexNumber.imag>0:
		return str(complexNumber.real) + '+' + str(complexNumber.imag) + 'j'
	elif complexNumber.imag ==0:
		return str(complexNumber.real) + '+0j' 
	else:
		return str(complexNumber.real) + str(complexNumber.imag) + 'j'

class StreamInfo:
	"""
	Store stream metadata used when exchanging Steinmetz controller time-series data.
	"""
	Entities = []
	Connectivity = []
	RootDic = {}
	LeafDic = {}
	LineDic = {}
	GeneralLineDic = {}
	NodePhaseDic = {}

	def __init__(self):
		"""
		Internal helper for steinmetz controller init processing.
		"""
		pass

# establish stream vector (leaf/node dictionary)
def CreateStreamInfo(glmFileName, sourceNode):
	"""Orient feeder links and node-parent connections outward from the swing bus."""
	info = StreamInfo()
	info.NodePhaseDic = {}
	info.LineDic = {}
	info.GeneralLineDic = {}
	info.Connectivity = []
	neighbors = defaultdict(list)
	for obj in feeder.parse(glmFileName).values():
		kind = obj.get('object', '').partition(':')[0]
		name = obj.get('name', obj.get('object'))
		if 'from' in obj and 'to' in obj:
			# A normally open tie must not create a shortcut around the critical node.
			link = dict(obj, object=kind)
			phases = gldToDss._phases(link)
			if link.get('status', '').upper() == 'OPEN' or (phases and all(gldToDss._isOpen(link, p) for p in phases)):
				continue
			first, second = obj['from'], obj['to']
			links = info.LineDic if kind.endswith('_line') else info.GeneralLineDic
			links[name] = (first, second)
		elif kind in ('node', 'load', 'meter', 'triplex_meter', 'triplex_node', 'substation'):
			info.NodePhaseDic[name] = obj.get('phases', '').strip('\'"')
			if 'parent' not in obj:
				continue
			first, second = obj['parent'], name
		else:
			continue
		neighbors[first].append(second)
		neighbors[second].append(first)
		info.Connectivity.append([first, second])

	info.Entities = list(neighbors)
	info.RootDic = {sourceNode: 'SOURCE'}
	info.LeafDic = defaultdict(list)
	queue = deque([sourceNode])
	while queue:
		parent = queue.popleft()
		for child in neighbors[parent]:
			if child not in info.RootDic:
				info.RootDic[child] = parent
				info.LeafDic[parent].append(child)
				queue.append(child)
	return info


# find general upstream node
def GetUpstreamNodes(targetNode, nPhaseQualifierList, streamInfo):
# find upstream nodes of the target node
# go to source, collect leaves along the path
# TODO: validate nodePhaseList
	"""
	Perform get upstream nodes processing for the wrapped solver workflow.
	"""
	leafNode = targetNode
	upstreamNodes = []
	while streamInfo.RootDic[leafNode] != 'SOURCE':
		# find root
		root = streamInfo.RootDic[leafNode]
		# add to array if it meet phase criteria
		#if root in streamInfo.NodePhaseDic and streamInfo.RootDic[root] != 'SOURCE':
		if nPhaseQualifierList != []:
			if root in streamInfo.NodePhaseDic.keys() and streamInfo.NodePhaseDic[root] in nPhaseQualifierList and streamInfo.RootDic[root] != 'SOURCE':
				upstreamNodes.append(root)
		else:
			if root in streamInfo.NodePhaseDic.keys() and streamInfo.RootDic[root] != 'SOURCE':
				upstreamNodes.append(root)
		# find leaves of the found root
		prevLeaves = list(streamInfo.LeafDic[root])
		prevLeaves.remove(leafNode)
		while len(prevLeaves) > 0:
			#print len(prevLeaves)
			# prev leaf -> curr root
			currRoots = prevLeaves
			prevLeaves = []
			for rRoot in currRoots:
				# for each curr root, find its leaves
				if rRoot in streamInfo.LeafDic:
					# if leaf exist
					for rRootLeaf in streamInfo.LeafDic[rRoot]:
						# append leaf to prevLeaves
						prevLeaves.append(rRootLeaf)
						if nPhaseQualifierList != []:
							if rRootLeaf in streamInfo.NodePhaseDic.keys() and streamInfo.NodePhaseDic[rRootLeaf] in nPhaseQualifierList:
							# add qualified node to output
								upstreamNodes.append(rRootLeaf)
						else:
							if rRootLeaf in streamInfo.NodePhaseDic.keys():
								# if it is a general node
								upstreamNodes.append(rRootLeaf)
		leafNode = root
	return upstreamNodes

def GetDownStreamNodes(targetNode, nPhaseQualifierList, streamInfo):
# find downstream nodes
	"""
	Perform get down stream nodes processing for the wrapped solver workflow.
	"""
	downstreamNodes = []
	prevLeaves = []
	prevLeaves.append(targetNode)
	while len(prevLeaves) > 0:
		#print len(prevLeaves)
		# prev leaf -> curr root
		currRoots = prevLeaves
		prevLeaves = []
		for rRoot in currRoots:
			# for each curr root, find its leaves
			if rRoot in streamInfo.LeafDic:
				# if leaf exist
				for rRootLeaf in streamInfo.LeafDic[rRoot]:
					# append leaf to prevLeaves
					prevLeaves.append(rRootLeaf)
					if nPhaseQualifierList != []:
						if rRootLeaf in streamInfo.NodePhaseDic.keys() and streamInfo.NodePhaseDic[rRootLeaf] in nPhaseQualifierList:
						# add qualified general node to output
							downstreamNodes.append(rRootLeaf)
					else:
						if rRootLeaf in streamInfo.NodePhaseDic.keys():
							downstreamNodes.append(rRootLeaf)

	# add targetNode itself
	downstreamNodes.append(targetNode)
	return downstreamNodes

def FindLine(node1, node2, streamInfo):
	"""
	Perform find line processing for the wrapped solver workflow.
	"""
	for links in (streamInfo.LineDic, streamInfo.GeneralLineDic):
		for key, ends in links.items():
			if set(ends) == {node1, node2}:
				return key
	return None

# find cloest qualified upstream node 
def GetCloestUpstreamNode(inputItem, nPhaseQualifierList, streamInfo):
	"""
	Perform get cloest upstream node processing for the wrapped solver workflow.
	"""
	if inputItem in streamInfo.Entities:
		# general node item
		targetNode = inputItem
	elif inputItem in streamInfo.GeneralLineDic:
		# xfmr..
		connNodes = tuple(streamInfo.GeneralLineDic[inputItem])
		if streamInfo.RootDic[connNodes[0]] == connNodes[1]:
			# if connNodes[1] is the root node of connNodes[0]
			targetNode = connNodes[1]
		else:
			targetNode = connNodes[0]
	else:
		raise ValueError(f'Unknown PV connection point {inputItem}.')
	leafNode = targetNode
	while leafNode in streamInfo.RootDic:
		if streamInfo.NodePhaseDic.get(leafNode) in nPhaseQualifierList:
			return leafNode
		leafNode = streamInfo.RootDic[leafNode]
	raise ValueError(f'No upstream three-phase connection for {inputItem}.')


def GetDeltaPVdata(sourceFileName, streamInfo):
	"""Move each single-phase generator to its nearest upstream three-phase bus."""
	units, indexes = GetWyePVdata(sourceFileName)
	for unit in units:
		phase = ''.join(p for p in 'ABC' if p in unit.Phase)
		if len(phase) != 1:
			raise ValueError(f'Delta conversion requires a single primary phase for inverter {unit.Name} '
			                 f'(phases {unit.Phase}). Select Wye or provide separate single-phase PV units.')
		unit.Phase = {'A': 'ABD', 'B': 'BCD', 'C': 'ACD'}[phase]
		unit.Parent = GetCloestUpstreamNode(unit.Parent, ['ABCN','ABC','ACB','BAC','BCA','CAB','CBA'], streamInfo)
	return units, indexes


def CreateDeltaPVfile(sourceFileName, PV):
	"""Replace Wye inverters and panels with equivalent negative Delta loads."""
	outputFilename = os.path.splitext(sourceFileName)[0] + 'DeltaPV.glm'
	tree = {key: obj for key, obj in feeder.parse(sourceFileName).items()
		if obj.get('object', '').partition(':')[0] not in ('inverter', 'solar')}
	nextKey = feeder.getMaxKey(tree) + 1 if tree else 0
	for key, unit in enumerate(PV, nextKey):
		phase, pair = {'ABD': ('A', 'AB'), 'BCD': ('B', 'BC'), 'ACD': ('C', 'CA')}[unit.Phase]
		tree[key] = dict(object='load', phases=unit.Phase, name=unit.Name, parent=unit.Parent,
			groupid='deltaPV' + pair, **{'constant_power_' + phase: complexToString(complex(-unit.P_Out))})
	feeder.dump(tree, outputFilename)
	return outputFilename


def SteinmetzDeltaQ_VUF(voltage,current,Q_pre):
	"""
	Perform steinmetz delta q vuf processing for the wrapped solver workflow.
	"""
	Q = {}
	voltage_A = voltage['A']
	voltage_B = voltage['B']
	voltage_C = voltage['C']

	current_A = current['A']
	current_B = current['B']
	current_C = current['C']

	voltage_AB = voltage_A - voltage_B
	voltage_BC = voltage_B - voltage_C
	voltage_AC = voltage_C - voltage_A

	current_AB = 2.0/3*current_A+1.0/3*current_C
	current_BC = 1.0/3*current_A+2.0/3*current_B
	current_AC = 1.0/3*current_B+2.0/3*current_C

	power_AB = voltage_AB * current_AB.conjugate() - complex(0,Q_pre['AB'])
	power_BC = voltage_BC * current_BC.conjugate() - complex(0,Q_pre['BC'])
	power_AC = voltage_AC * current_AC.conjugate() - complex(0,Q_pre['AC'])

	Q['AB'] = 1.0/3*(-2*power_AB.imag + power_BC.imag + power_AC.imag + math.sqrt(3)*power_BC.real - math.sqrt(3)*power_AC.real)
	Q['BC'] = 1.0/3*(power_AB.imag -2*power_BC.imag + power_AC.imag + math.sqrt(3)*power_AC.real - math.sqrt(3)*power_AB.real)
	Q['AC'] = 1.0/3*(power_AB.imag + power_BC.imag -2* power_AC.imag + math.sqrt(3)*power_AB.real - math.sqrt(3)*power_BC.real)


	return Q

# Steinmetz circuit design (Wye) to decrease VUF
def SteinmetzWyeQ_VUF(voltage,current,Q_pre):
	"""
	Perform steinmetz wye q vuf processing for the wrapped solver workflow.
	"""
	Q = {}
	a = complex(-0.5, math.sqrt(3)/2)
	voltage_A = voltage['A']
	voltage_B = voltage['B']
	voltage_C = voltage['C']

	current_A = current['A']
	current_B = current['B']
	current_C = current['C']

	power_A = voltage_A * current_A.conjugate() - complex(0,Q_pre['A'])
	power_B = voltage_B * current_B.conjugate() - complex(0,Q_pre['B'])
	power_C = voltage_C * current_C.conjugate() - complex(0,Q_pre['C'])
	# compute steinmetz reactive power
	X_A = numpy.array([[(complex(0,1)/voltage_A.conjugate()).real,(complex(0,1)/voltage_B.conjugate()*a**2).real,(complex(0,1)/voltage_C.conjugate()*a).real],[(complex(0,1)/  voltage_A.conjugate()).imag,(complex(0,1)/voltage_B.conjugate()*a**2).imag,(complex(0,1)/voltage_C.conjugate()*a).imag],[1.0, 1.0, 1.0]])
	X_B = numpy.array([((power_A/voltage_A).conjugate()+a**2*(power_B/voltage_B).conjugate()+a*(power_C/voltage_C).conjugate()).real,((power_A/voltage_A).conjugate()+a**2*(power_B/voltage_B).conjugate()+a*(power_C/voltage_C).conjugate()).imag,0.0])
	X = numpy.linalg.solve(X_A,X_B)
	Q['A'] = X[0]
	Q['B'] = X[1]
	Q['C'] = X[2]
	
	return Q


# Steinmetz circuit design to decrease V0
def SteinmetzWyeQ_V0(voltage,current,Q_pre):
	"""
	Perform steinmetz wye q v0 processing for the wrapped solver workflow.
	"""
	Q = {}
	a = complex(-0.5, math.sqrt(3)/2)
	voltage_A = voltage['A']
	voltage_B = voltage['B']
	voltage_C = voltage['C']
	current_A = current['A']
	current_B = current['B']
	current_C = current['C']
	power_A = voltage_A * current_A.conjugate() - complex(0,Q_pre['A'])
	power_B = voltage_B * current_B.conjugate() - complex(0,Q_pre['B'])
	power_C = voltage_C * current_C.conjugate() - complex(0,Q_pre['C'])

	# compute steinmetz reactive power
	X_A = numpy.array([[(complex(0,1)/voltage_A.conjugate()).real,(complex(0,1)/voltage_B.conjugate()).real,(complex(0,1)/voltage_C.conjugate()).real],[(complex(0,1)/ voltage_A.conjugate()).imag,(complex(0,1)/voltage_B.conjugate()).imag,(complex(0,1)/voltage_C.conjugate()).imag],[1.0, 1.0, 1.0]])

	X_B = numpy.array([((power_A/voltage_A).conjugate()+(power_B/voltage_B).conjugate()+(power_C/voltage_C).conjugate()).real,((power_A/voltage_A).conjugate()+(power_B/voltage_B).conjugate()+(power_C/voltage_C).conjugate()).imag,0.0])

	X = numpy.linalg.solve(X_A,X_B)
	Q['A'] = X[0]
	Q['B'] = X[1]
	Q['C'] = X[2]

	return Q


def parse_complex(value):
	"""Read a GridLAB-D rectangular phasor or magnitude and angle in degrees or radians."""
	text = str(value).strip()
	if text.endswith(('d', 'r')):
		polar = complex(text[:-1] + 'j')
		angle = math.radians(polar.imag) if text.endswith('d') else polar.imag
		return cmath.rect(polar.real, angle)
	return complex(text.replace('i', 'j'))


def _lastPhasors(filename):
	"""Read the final three-phase sample from a controller recorder."""
	with open(filename, newline='') as stream:
		last = None
		for row in csv.reader(stream):
			if row and not row[0].startswith('#'):
				last = row
	if last is None or len(last) < 4:
		raise ValueError(f'No three-phase sample in {filename}.')
	return {phase: parse_complex(value) for phase, value in zip('ABC', last[1:])}


def ReadVoltage(voltageFileName):
	return _lastPhasors(voltageFileName)


def ReadCurrent(currentFileName):
	return _lastPhasors(currentFileName)


def AddRecorder(sourceFileName, criticalNode, line_name, reverse=False):
	"""Record voltage and current at the critical node's end of the link."""
	terminal = 'in' if reverse else 'out'
	currents = ','.join(f'current_{terminal}_{phase}' for phase in 'ABC')
	with open(sourceFileName,'a+') as fp:
		fp.writelines(['object recorder {\n','    parent '+ criticalNode+ ';\n','    interval 10;\n','    limit 1440;\n', '    file  "Node_voltage.csv";\n','    property "voltage_A,voltage_B,voltage_C";\n};\n\n'])
		fp.writelines(['object recorder {\n','    parent '+ line_name+ ';\n','    interval 10;\n','    limit 1440;\n', '    file  "Node_current.csv";\n','    property "' + currents + '";\n};\n\n'])


def AddPVWyeRecorder(sourceFileName,suffix):
	"""
	Perform add pvwye recorder processing for the wrapped solver workflow.
	"""
	with open(sourceFileName,'a+') as fp:
		fp.writelines(['object group_recorder {\n','    group class=inverter;\n','    interval 10;\n','    limit 1440;\n', '    file  "all_inverters_VA_Out_AC'+suffix+'.csv";\n','    property VA_Out;\n};\n\n'])
		


def AddPVDeltaRecorder(sourceFileName,suffix):
	"""
	Perform add pvdelta recorder processing for the wrapped solver workflow.
	"""
	with open(sourceFileName,'a+') as fp:
		fp.writelines(['object group_recorder {\n','    group class=load AND groupid=deltaPVAB;\n','    interval 10;\n','    limit 1440;\n', '    file  "all_inverters_VA_Out_AC_A'+suffix+'.csv";\n','    property power_A;\n};\n\n'])
		fp.writelines(['object group_recorder {\n','    group class=load AND groupid=deltaPVBC;\n','    interval 10;\n','    limit 1440;\n', '    file  "all_inverters_VA_Out_AC_B'+suffix+'.csv";\n','    property power_B;\n};\n\n'])
		fp.writelines(['object group_recorder {\n','    group class=load AND groupid=deltaPVCA;\n','    interval 10;\n','    limit 1440;\n', '    file  "all_inverters_VA_Out_AC_C'+suffix+'.csv";\n','    property power_C;\n};\n\n'])
		

def addOutputCSV(sourceFileName,suffix):
	"""
	Perform add output csv processing for the wrapped solver workflow.
	"""
	with open(sourceFileName,'a+') as fp:
		fp.writelines(['object group_recorder {\n','    group class=load AND groupid=threePhase;\n','    interval 10;\n','    limit 1440;\n', '    file  "threephaseMotor_Voltage_A'+suffix+'.csv";\n','    property voltage_A;\n};\n\n'])
		fp.writelines(['object group_recorder {\n','    group class=load AND groupid=threePhase;\n','    interval 10;\n','    limit 1440;\n', '    file  "threephaseMotor_Voltage_B'+suffix+'.csv";\n','    property voltage_B;\n};\n\n'])
		fp.writelines(['object group_recorder {\n','    group class=load AND groupid=threePhase;\n','    interval 10;\n','    limit 1440;\n', '    file  "threephaseMotor_Voltage_C'+suffix+'.csv";\n','    property voltage_C;\n};\n\n'])

		fp.writelines(['object group_recorder {\n','    group class=load AND groupid=threePhase;\n','    interval 10;\n','    limit 1440;\n', '    file  "threephase_VA_A'+suffix+'.csv";\n','    property power_A;\n};\n\n'])
		fp.writelines(['object group_recorder {\n','    group class=load AND groupid=threePhase;\n','    interval 10;\n','    limit 1440;\n', '    file  "threephase_VA_B'+suffix+'.csv";\n','    property power_B;\n};\n\n'])
		fp.writelines(['object group_recorder {\n','    group class=load AND groupid=threePhase;\n','    interval 10;\n','    limit 1440;\n', '    file  "threephase_VA_C'+suffix+'.csv";\n','    property power_C;\n};\n\n'])
		
		fp.writelines(['object collector {\n','    group class=transformer;\n','    interval 10;\n','    limit 1440;\n', '    file  "Zlosses_transformer'+suffix+'.csv";\n','    property sum(power_losses_A.real),sum(power_losses_B.real),sum(power_losses_C.real);\n};\n\n'])
		fp.writelines(['object collector {\n','    group class=underground_line;\n','    interval 10;\n','    limit 1440;\n', '    file  "Zlosses_underground_line'+suffix+'.csv";\n','    property sum(power_losses_A.real),sum(power_losses_B.real),sum(power_losses_C.real);\n};\n\n'])
		fp.writelines(['object collector {\n','    group class=overhead_line;\n','    interval 10;\n','    limit 1440;\n', '    file  "Zlosses_overhead_line'+suffix+'.csv";\n','    property sum(power_losses_A.real),sum(power_losses_B.real),sum(power_losses_C.real);\n};\n\n'])
		fp.writelines(['object collector {\n','    group class=triplex_line;\n','    interval 10;\n','    limit 1440;\n', '    file  "Zlosses_triplex_line'+suffix+'.csv";\n','    property sum(power_losses_A.real),sum(power_losses_B.real),sum(power_losses_C.real);\n};\n\n'])
		fp.writelines(['object collector {\n','    group class=load;\n','    interval 10;\n','    limit 1440;\n', '    file  "load'+suffix+'.csv";\n','    property sum(power_A.real),sum(power_B.real),sum(power_C.real),sum(power_A.imag),sum(power_B.imag),sum(power_C.imag);\n};\n\n'])
		fp.writelines(['object collector {\n','    group class=triplex_node;\n','    interval 10;\n','    limit 1440;\n', '    file  "triplexload'+suffix+'.csv";\n','    property sum(power_12.real),sum(power_12.imag);\n};\n\n'])

def FindSlack(sourceFileName):
	"""Identify the swing bus on a node, meter, or substation."""
	for obj in feeder.parse(sourceFileName).values():
		if obj.get('bustype') == 'SWING':
			return obj.get('name', obj['object'])
	raise ValueError('The phase-balance feeder has no SWING bus.')


def GetWyePVdata(sourceFileName):
	"""Read the fixed-P inverter ratings and compute their available reactive power."""
	units = []
	for obj in feeder.parse(sourceFileName).values():
		if obj.get('object', '').partition(':')[0] == 'inverter':
			# An offline inverter supplies neither Delta generation nor Wye reactive capacity.
			if obj.get('generator_status', '').upper() == 'OFFLINE':
				continue
			power = float(obj['P_Out'])
			rating = float(obj['rated_power'])
			units.append(PV_information(obj['parent'], obj['phases'], rating, power,
				math.sqrt(rating**2 - power**2), obj['name'], 0.0))
	return units, {unit.Name: i for i, unit in enumerate(units)}

def ChangeGlmFileWye(inputFileName, outputFileName, PV, PV_index):
	tree = feeder.parse(inputFileName)
	for obj in tree.values():
		if obj.get('object', '').partition(':')[0] == 'inverter' and obj.get('name') in PV_index:
			obj['Q_Out'] = str(PV[PV_index[obj['name']]].Q_Out)
	feeder.dump(tree, outputFileName)


def ChangeGlmFileDelta(inputFileName, outputFileName, PV, PV_index):
	tree = feeder.parse(inputFileName)
	for obj in tree.values():
		if obj.get('object', '').partition(':')[0] == 'load' and obj.get('groupid', '').startswith('deltaPV'):
			unit = PV[PV_index[obj['name']]]
			phase = {'ABD': 'A', 'BCD': 'B', 'ACD': 'C'}[unit.Phase]
			obj['constant_power_' + phase] = complexToString(complex(-unit.P_Out, -unit.Q_Out))
	feeder.dump(tree, outputFileName)


def addIdtoThreephaseload(inputFileName, outputFileName):
	tree = feeder.parse(inputFileName)
	for obj in tree.values():
		if 'clock' in obj:
			obj.update(starttime="'2000-01-01 0:00:00'", stoptime="'2000-01-01 0:01:00'")
			obj.pop('timestamp', None)
		elif obj.get('object', '').partition(':')[0] == 'load' and all(p in obj.get('phases', '') for p in 'ABC'):
			obj['groupid'] = 'threePhase'
	feeder.dump(tree, outputFileName)


def _dispatchReactivePower(inverters, downstreamNodes, requested):
	"""Allocate each phase request among eligible inverters and return the delivered correction."""
	downstream = set(downstreamNodes)
	totals = dict.fromkeys(requested, 0.0)
	units = []
	for unit in inverters:
		phases = [phase for phase in requested if phase in unit.Phase]
		if unit.Parent not in downstream or unit.Rating <= 0 or not phases:
			continue
		# Each inverter has one Q_Out setpoint across its connected phases.
		rating = unit.Rating / len(phases)
		units.append((unit, phases, rating))
		for phase in phases:
			totals[phase] += rating
	applied = dict.fromkeys(requested, 0.0)
	for unit, phases, rating in units:
		share = sum(requested[phase] * rating / totals[phase] for phase in phases)
		unit.Q_Out = -max(-unit.Q_Max, min(share, unit.Q_Max))
		# GridLAB-D records generation. The controller uses load sign.
		for phase in phases:
			applied[phase] -= unit.Q_Out / len(phases)
	return applied


def _measure(model, directory, reverse=False):
	"""Solve this iteration and read only its voltage and current samples."""
	volts = directory / 'Node_voltage.csv'
	amps = directory / 'Node_current.csv'
	for _ in range(6):
		volts.unlink(missing_ok=True)
		amps.unlink(missing_ok=True)
		run = subprocess.run(gridlabd.gridlabdCommand()[0] + ['-w', model.name], cwd=directory,
		                     capture_output=True, text=True)
		if run.returncode == 0 and volts.is_file() and amps.is_file():
			current = ReadCurrent(amps)
			if reverse:
				# current_in flows from the critical node toward the source.
				current = {phase: -value for phase, value in current.items()}
			return ReadVoltage(volts), current
	raise RuntimeError(f'GridLAB-D failed to record voltage and current for {model.name} '
	                   f'(exit {run.returncode}). {run.stderr.strip()}')


def SteinmetzController(sourceFileName, connectionPV, criticalNode, iterNum, objective, destDir, recordStartingPower=True, measure=None):
	"""Write the starting and controlled feeders and keep each solve in its model directory."""
	if connectionPV not in ('Wye', 'Delta') or objective not in ('VUF', 'I0') or (connectionPV, objective) == ('Delta', 'I0'):
		raise ValueError(f'Unsupported PV connection and objective: {connectionPV}, {objective}.')
	if iterNum < 0:
		raise ValueError('Iterations must be nonnegative.')
	directory = Path(destDir).resolve()
	stem = directory / Path(sourceFileName).stem
	source = FindSlack(sourceFileName)
	streams = CreateStreamInfo(sourceFileName, source)
	if criticalNode not in streams.RootDic:
		raise ValueError(f'Critical node {criticalNode} is disconnected from the swing bus {source}.')
	line = FindLine(criticalNode, streams.RootDic[criticalNode], streams)
	if line is None:
		raise ValueError(f'No upstream measurement link at critical node {criticalNode}.')
	downstream = GetDownStreamNodes(criticalNode, [], streams)
	model = Path(f'{stem}_Step_0.glm')
	addIdtoThreephaseload(sourceFileName, model)
	ends = streams.LineDic.get(line) or streams.GeneralLineDic[line]
	reverse = ends[0] == criticalNode
	if measure is None:
		AddRecorder(model, criticalNode, line, reverse)

	def sample(path):
		# Both engines return ABC voltage and incoming current at the critical end.
		if measure is not None:
			return measure(path, criticalNode, line, reverse)
		return _measure(path, directory, reverse)

	if connectionPV == 'Wye':
		units, indexes = GetWyePVdata(model)
		start = f'{stem}_Wye_Start.glm'
		copyfile(model, start)
		if recordStartingPower:
			AddPVWyeRecorder(start, '_base')
		update = ChangeGlmFileWye
		correction = SteinmetzWyeQ_VUF if objective == 'VUF' else SteinmetzWyeQ_V0
		delivered = dict.fromkeys('ABC', 0.0)
	else:
		new = f'{stem}_New.glm'
		copyfile(model, new)
		units, indexes = GetDeltaPVdata(new, streams)
		delta = Path(CreateDeltaPVfile(new, units))
		stem = delta.with_suffix('')
		start = f'{stem}_Start.glm'
		copyfile(delta, start)
		if recordStartingPower:
			AddPVDeltaRecorder(start, '_base')
		model = Path(f'{stem}_Step_0.glm')
		copyfile(delta, model)
		update = ChangeGlmFileDelta
		correction = SteinmetzDeltaQ_VUF
		delivered = dict.fromkeys(('AB', 'BC', 'AC'), 0.0)

	rotation = complex(-0.5, math.sqrt(3)/2)
	def imbalance(voltage, current):
		if objective == 'I0':
			return abs(sum(current.values()) / 3)
		a, b, c = (voltage[p] for p in 'ABC')
		return 100 * abs(a + rotation**2*b + rotation*c) / abs(a + rotation*b + rotation**2*c)

	if iterNum:
		voltage, current = sample(model)
		previous = imbalance(voltage, current)
		for iteration in range(1, iterNum + 1):
			request = correction(voltage, current, delivered)
			delivered = _dispatchReactivePower(units, downstream, request)
			nextModel = Path(f'{stem}_Step_{iteration}.glm')
			update(model, nextModel, units, indexes)
			model = nextModel
			voltage, current = sample(model)
			value = imbalance(voltage, current)
			if abs(value - previous) <= 1e-5:
				break
			previous = value
	copyfile(model, f'{stem}_Final.glm')


def testing():
	#example 1
	"""
	Perform testing processing for the wrapped solver workflow.
	"""
	sourceFileName = os.path.abspath(os.path.join(os.path.dirname(__file__), '../static/examples/feeders/r1-12-47-1-wye-solar.glm'))
	criticalNode = 'R1-12-47-1_node_17'

	#example 2
	#sourceFileName = os.path.join(path_prefix, 'R1-12.47-2-AddSolar-Wye.glm')
	#criticalNode= 'R1-12-47-2_node_21'

	#sourceFileName = 'turkey_solar.glm'
	#criticalNode= 'nodeOH9975-S1862OH29955x2'

	#sourceFileName = 'bavarian_solar.glm'
	#criticalNode= 'node2246822703'
	#curDir = os.getcwd()
	#destDir = curDir+'/MPUPV output file'
	destDir = tempfile.mkdtemp()
	print('Testing MPUPV in:', destDir)
	SteinmetzController(sourceFileName,'Delta',criticalNode,5,'VUF',destDir)

if __name__ == '__main__':
	testing()
