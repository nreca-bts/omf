"""
Attach AMI-derived load shapes to OMF distribution models and write the GridLAB-D player
files needed to replay those measurements.
"""

import csv, datetime as dt, json, os, tempfile
from os.path import join as pJoin
from os.path import basename
import omf
from omf.solvers.gridlabd import feeder


def amiImport(filepath):
	'''Take in a CSV, return a [{...},{...},...] database of the data.'''
	amiData = []
	with open(filepath, encoding='utf-8-sig', newline='') as inFile:
		dictReader = csv.DictReader(inFile)
		for row in dictReader:
			amiData.append(row)
	return amiData

# GridLAB-D recorder timestamps use these North American abbreviations across daylight changes.
_ZONE_HOURS = {'EDT': -4, 'EST': -5, 'CDT': -5, 'CST': -6, 'MDT': -6, 'MST': -7, 'PDT': -7, 'PST': -8,
	'ADT': -3, 'AST': -4, 'AKDT': -8, 'AKST': -9, 'HST': -10}

def _readingTime(timestamp):
	"""Convert the printed clock to elapsed time for interval length and chronological ordering."""
	stamp = dt.datetime.fromisoformat(timestamp[:19])
	zone = timestamp[19:].strip()
	if zone.startswith(('+', '-')):
		return dt.datetime.fromisoformat(timestamp[:19] + zone).astimezone(dt.timezone.utc).replace(tzinfo=None)
	return stamp - dt.timedelta(hours=_ZONE_HOURS.get(zone, 0))

def createPlayerFile(amiData, meterName, phase, outFileName):
	"""Convert interval energy to average power over each measured interval."""
	byTime = {}
	for row in amiData:
		if row['meterName'] == meterName and row['phase'] == phase:
			stamp = row['readDateTime'].strip()
			instant = _readingTime(stamp)
			zone = stamp[19:].strip()
			if zone in _ZONE_HOURS or zone in ('UTC', 'Z') or zone.startswith(('+', '-')):
				# GMT is recognized independently of the time zone in the feeder clock.
				stamp = f'{instant:%Y-%m-%d %H:%M:%S} GMT'
			# Repeated timestamps represent successive revisions for the same interval.
			byTime[instant] = (stamp, float(row['wh']), float(row['var']))
	readings = sorted(byTime.items())
	with open(outFileName, 'w') as player:
		hours = 1.0  # Retain the hourly convention for an isolated observation.
		for i, (start, (stamp, wh, varh)) in enumerate(readings):
			if i + 1 < len(readings):
				hours = (readings[i + 1][0] - start).total_seconds() / 3600
			player.write(f'{stamp},{wh / hours:.15g}{varh / hours:+.15g}j\n')

def writeNewGlmAndPlayers(omdPath, amiPath, outputDir):
	''' Take a glm and an AMI data set, and create a new GLM and set of players that combine them. '''
	# Pull in the main data objects.
	with open(omdPath,'r') as jsonFile:
		omdObj = json.load(jsonFile)
	omdName = basename(omdPath)
	feederObj = omdObj['tree']
	omdObj['attachments'] = feeder.resolveAmiAttachments(feederObj, omdObj.get('attachments'))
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
	profiles = {}
	for row in amiData:
		profiles.setdefault(row['meterName'], {}).setdefault(row['phase'], []).append(row)
	for obj in list(feederObj.values()):
		name = obj.get('name')
		kind = obj.get('object', '').split(':', 1)[0]
		if name not in profiles or kind not in ('load', 'triplex_node', 'triplex_load'):
			continue
		for phase, readings in sorted(profiles[name].items()):
			if kind == 'load' and phase in ('A', 'B', 'C'):
				prop = 'constant_power_' + phase
				explicit = {'A': 'AB', 'B': 'BC', 'C': 'CA'}[phase] if 'D' in obj.get('phases', '') else phase + 'N'
				legs = (phase, explicit)
			elif kind.startswith('triplex_') and phase == 'S':
				prop = 'constant_power_12' if kind == 'triplex_load' else 'power_12'
				legs = ('1', '2', '12')
			else:
				raise ValueError(f'Invalid AMI phase {phase!r} for {name}.')
			# The measurement includes all existing power, current and impedance load
			# on this phase. A split-phase service meter covers both 120 V legs.
			for leg in legs:
				obj.pop('base_power_' + leg, None)
				for prefix in ('constant_power_', 'constant_current_', 'constant_impedance_', 'power_', 'current_', 'impedance_'):
					for suffix in ('', '_real', '_reac'):
						obj.pop(prefix + leg + suffix, None)
			filename = f'player_{name}_{phase}.csv'
			if basename(filename) != filename:
				raise ValueError(f'Invalid AMI player filename for {name}.')
			path = pJoin(outputDir, filename)
			createPlayerFile(readings, name, phase, path)
			with open(path) as player:
				omdObj['attachments'][filename] = player.read()
			keys = existing.get((name, prop, filename), [])
			if kind == 'triplex_load':
				# SCADA can convert a previously metered triplex_node to a triplex_load.
				keys += existing.get((name, 'power_12', filename), [])
				if keys:
					feederObj[keys[0]]['property'] = prop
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
	examples = pJoin(omf.omfDir, 'static', 'examples')
	omdPath = pJoin(examples, 'feeders', 'ieee-13-ami-secondary.omd')
	amiPath = pJoin(examples, 'ami', 'ieee-13-meter-readings-2001.csv')
	writeNewGlmAndPlayers(omdPath, amiPath, outFolder)
	# Each meter and phase in the readings drives its load through one player, written out and attached to the new feeder.
	readings = {}
	for row in amiImport(amiPath):
		readings.setdefault(f"player_{row['meterName']}_{row['phase']}.csv", set()).add(row['readDateTime'])
	tree = feeder.parse(pJoin(outFolder, 'out.glm'))
	players = sorted(ob['file'] for ob in tree.values() if ob.get('object') == 'player')
	assert players == sorted(readings), f'Expected one player per meter and phase, got {players}.'
	with open(pJoin(outFolder, '..', basename(omdPath))) as f:
		attachments = json.load(f)['attachments']
	for name, times in readings.items():
		with open(pJoin(outFolder, name)) as f:
			rows = f.read().splitlines()
		assert len(rows) == len(times), f'{name} needs one row per reading time.'
		assert attachments[name] == '\n'.join(rows) + '\n', f'The feeder must carry {name}.'

if __name__ == '__main__':
	_tests()
