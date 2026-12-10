"""
Attach AMI-derived load shapes to OMF distribution models and write the GridLAB-D player
files needed to replay those measurements.
"""

import csv, json, os, tempfile
from os.path import join as pJoin
from os.path import basename
import omf
from omf.solvers.gridlabd import feeder


def amiImport(filepath):
	'''Take in a CSV, return a [{...},{...},...] database of the data.'''
	amiData = []
	with open(filepath, newline='') as inFile:
		dictReader = csv.DictReader(inFile)
		for row in dictReader:
			amiData.append(row)
	return amiData

def createPlayerFile(amiData, meterName, phase, outFileName):
	''' Put a subsection of an amiData object in to a format ready for writing to a csv.'''
	readings = []
	for row in amiData:
		if row.get('meterName') != meterName or row.get('phase') != phase:
			continue
		timestamp = row['readDateTime'].strip()
		real = row['wh'].strip()
		reactive = row['var'].strip()
		# Preserve the input precision and any explicit sign on reactive power.
		if not reactive.startswith(('+', '-')):
			reactive = '+' + reactive
		readings.append((timestamp, f'{real}{reactive}j'))
	# GridLAB-D timestamps use year-month-day order. Preserve input order for ties.
	readings.sort(key=lambda reading: reading[0])
	with open(outFileName, 'w') as outFile:
		outFile.write('\n'.join(f'{stamp},{power}' for stamp, power in readings))

def writeNewGlmAndPlayers(omdPath, amiPath, outputDir):
	''' Take a glm and an AMI data set, and create a new GLM and set of players that combine them. '''
	# Pull in the main data objects.
	with open(omdPath,'r') as jsonFile:
		omdObj = json.load(jsonFile)
	omdName = basename(omdPath)
	feederObj = omdObj['tree']
	amiData = amiImport(amiPath)
	# Make the output directory.
	if not os.path.isdir(outputDir):
		os.mkdir(outputDir)
	# Attach the player class to feeder if needed.
	omfTypes = set([feederObj[k].get('omftype','') for k in feederObj])
	if 'class player' not in omfTypes:
		newKey = feeder.getMaxKey(feederObj)
		feederObj[newKey + 1] = {'omftype':'class player','argument':'{double value;}'}
	# An upload can replace readings for an existing player. Only touch players
	# with the same parent, property and generated filename as this upload.
	existing = {}
	for key, obj in feederObj.items():
		if obj.get('object') == 'player':
			existing.setdefault((obj.get('parent'), obj.get('property'), obj.get('file')), []).append(key)
	phases = {}
	for row in amiData:
		phases.setdefault(row['meterName'], set()).add(row['phase'])
	for obj in list(feederObj.values()):
		name = obj.get('name')
		if name not in phases or obj.get('object') not in ('load', 'triplex_node'):
			continue
		for phase in sorted(phases[name]):
			if obj['object'] == 'load' and phase in ('A', 'B', 'C'):
				prop = 'constant_power_' + phase
			elif obj['object'] == 'triplex_node' and phase == 'S':
				prop = 'power_12'
			else:
				raise ValueError(f'Invalid AMI phase {phase!r} for {name}.')
			filename = f'player_{name}_{phase}.csv'
			if basename(filename) != filename:
				raise ValueError(f'Invalid AMI player filename for {name}.')
			path = pJoin(outputDir, filename)
			createPlayerFile(amiData, name, phase, path)
			with open(path) as player:
				omdObj.setdefault('attachments', {})[filename] = player.read()
			keys = existing.get((name, prop, filename), [])
			if not keys:
				feeder.insert(feederObj, {'object':'player', 'property':prop, 'file':filename, 'parent':name})
			for duplicate in keys[1:]:
				del feederObj[duplicate]
	with open(pJoin(outputDir, 'out.glm'), 'w') as outGlmFile:
		outGlmFile.write(feeder.sortedWrite(feederObj))
	oneUp = pJoin(outputDir,'..')
	with open(pJoin(oneUp,omdName),'w') as outFile:
		json.dump(omdObj, outFile, indent=4)

def _tests():
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	outFolder = os.path.join(tempfile.mkdtemp(), 'amiOutput')
	# Generate new output:
	omdPath = os.path.join(omf.omfDir, 'static', 'testFiles', 'Input - IEEE 13 Node.omd')
	amiPath = os.path.join(omf.omfDir, 'static', 'testFiles', 'Input - AMI measurements 13 node.csv')
	writeNewGlmAndPlayers(omdPath, amiPath, outFolder)

if __name__ == '__main__':
	_tests()