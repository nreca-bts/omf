"""
Anonymize OMF distribution and transmission data by changing names, coordinates, load
assignments, and equipment details while preserving useful model structure.
"""

import json, math, random, datetime, os
from os.path import join as pJoin

from omf.solvers.gridlabd import feeder, loadModelingAmi

# DISTRIBUTION FEEDER FUNCTIONS
def _updateEquipmentReferences(obj, newNameKey):
	"""Follow renamed conductors, sensing nodes and calibrated load players."""
	if obj.get('object') in ('line_configuration', 'triplex_line_configuration'):
		for prop in ('conductor_A', 'conductor_B', 'conductor_C', 'conductor_1', 'conductor_2', 'conductor_N'):
			if prop in obj:
				obj[prop] = newNameKey[obj[prop]]
	for prop in ('sense_node', 'remote_sense', 'remote_sense_B'):
		if obj.get(prop) in newNameKey:
			obj[prop] = newNameKey[obj[prop]]
	for prop in ('base_power_A', 'base_power_B', 'base_power_C', 'base_power_12'):
		if isinstance(obj.get(prop), str):
			player, separator, scale = obj[prop].partition('.value*')
			if separator and player in newNameKey:
				obj[prop] = newNameKey[player] + separator + scale

def _renameAmiPlayers(inFeeder, mapping):
	"""Keep generated AMI player files in sync with anonymized meter names."""
	attachments = feeder.resolveAmiAttachments(inFeeder['tree'], inFeeder.get('attachments'))
	if not attachments:
		return
	renames = {}
	for obj in inFeeder['tree'].values():
		parent = obj.get('parent')
		if obj.get('object') != 'player' or parent not in mapping:
			continue
		for phase in 'ABCS':
			old = f'player_{parent}_{phase}.csv'
			if obj.get('file') in (old, old + '.player'):
				for suffix in ('', '.player'):
					if old + suffix in attachments:
						renames[old + suffix] = f'player_{mapping[parent]}_{phase}.csv{suffix}'
	if not renames:
		return
	# Renamed numeric IDs can exchange filenames. Rebuild the mapping in
	# one pass so no meter inherits the other meter's readings.
	updated = {renames.get(name, name): data for name, data in attachments.items()}
	if len(updated) != len(attachments):
		raise ValueError('An anonymized AMI filename would overwrite another attachment.')
	inFeeder['attachments'] = updated
	for obj in inFeeder['tree'].values():
		if obj.get('object') == 'player' and obj.get('file') in renames:
			obj['file'] = renames[obj['file']]


def distPseudomizeNames(inFeeder):
	''' Replace all names in the inFeeder distribution system with pseudonames composed from the object type and a random ID. Return a key with name and ID pairs. '''
	#Works, tested,
	newNameKey = {}
	randomID = random.randint(0,100)
	# Create nameKey dictionary
	for key in inFeeder['tree']:
		if 'name' in inFeeder['tree'][key]:
			oldName = inFeeder['tree'][key]['name']
			newName = inFeeder['tree'][key]['object'] + str(randomID)
			newNameKey.update({oldName:newName})
			inFeeder['tree'][key]['name'] = newName
			randomID += 1
	_renameAmiPlayers(inFeeder, newNameKey)
	# Replace names in tree
	for key in inFeeder['tree']:
		if 'parent' in inFeeder['tree'][key]:
			oldParent = inFeeder['tree'][key]['parent']  
			inFeeder['tree'][key]['parent'] = newNameKey[oldParent]
		if ('from' in inFeeder['tree'][key]) and ('to' in inFeeder['tree'][key]):
			oldFrom = inFeeder['tree'][key]['from']
			oldTo = inFeeder['tree'][key]['to']
			inFeeder['tree'][key]['from'] = newNameKey[oldFrom]
			inFeeder['tree'][key]['to'] = newNameKey[oldTo]
		_updateEquipmentReferences(inFeeder['tree'][key], newNameKey)
		#Replace Spacing
		if 'spacing' in inFeeder['tree'][key]:
			oldspace = inFeeder['tree'][key]['spacing']
			inFeeder['tree'][key]['spacing'] = newNameKey[oldspace]
	#Replace configs general form
		if 'configuration' in inFeeder['tree'][key]:
			oldConfig = inFeeder['tree'][key]['configuration']
			inFeeder['tree'][key]['configuration'] = newNameKey[oldConfig]
	# Replace names in links
	for i in range(len(inFeeder.get('links', []))):
		for key in inFeeder['links'][i]:
			if (key == 'source') or (key == 'target'):
				oldLink = inFeeder['links'][i][key]['name']
				inFeeder['links'][i][key]['name'] = newNameKey[oldLink]
	# Replace names in 'nodes'
	for i in range(len(inFeeder.get('nodes', []))):
		for key in inFeeder['nodes'][i]:
			if key == 'name':
				oldNode = inFeeder['nodes'][i][key]
				inFeeder['nodes'][i][key] = newNameKey[oldNode]
	return newNameKey

def distRandomizeNames(inFeeder):
	''' Replace all names in the inFeeder distribution system with a random ID number. '''
	#Works, tested, even when addnoise used
	newNameKey = {}
	allKeys = list(range(len(inFeeder['tree'].keys())))
	random.shuffle(allKeys)
	# Create nameKey dictionary
	for count, key in enumerate(inFeeder['tree']):
		if 'name' in inFeeder['tree'][key]:
			oldName = inFeeder['tree'][key]['name']
			newName = str(allKeys[count])
			newNameKey.update({oldName:newName})
			inFeeder['tree'][key]['name'] = newName
	_renameAmiPlayers(inFeeder, newNameKey)
	# Replace names in tree
	for key in inFeeder['tree']:
		if 'parent' in inFeeder['tree'][key]:
			oldParent = inFeeder['tree'][key]['parent']
			inFeeder['tree'][key]['parent'] = newNameKey[oldParent]
		if ('from' in inFeeder['tree'][key]) and ('to' in inFeeder['tree'][key]):
			oldFrom = inFeeder['tree'][key]['from']
			oldTo = inFeeder['tree'][key]['to']
			inFeeder['tree'][key]['from'] = newNameKey[oldFrom]
			inFeeder['tree'][key]['to'] = newNameKey[oldTo]
		_updateEquipmentReferences(inFeeder['tree'][key], newNameKey)
		#Replace Spacing
		if 'spacing' in inFeeder['tree'][key]:
			oldspace = inFeeder['tree'][key]['spacing']
			inFeeder['tree'][key]['spacing'] = newNameKey[oldspace]
	#Replace configs general form
		if 'configuration' in inFeeder['tree'][key]:
			oldConfig = inFeeder['tree'][key]['configuration']
			inFeeder['tree'][key]['configuration'] = newNameKey[oldConfig]
	# Replace names in links
	for i in range(len(inFeeder.get('links', []))):
		for key in inFeeder['links'][i]:
			if (key == 'source') or (key == 'target'):
				oldLink = inFeeder['links'][i][key]['name']
				inFeeder['links'][i][key]['name'] = newNameKey[oldLink]
	# Replace names in 'nodes'
	for i in range(len(inFeeder.get('nodes', []))):
		for key in inFeeder['nodes'][i]:
			if key == 'name':
				oldNode = inFeeder['nodes'][i][key]
				inFeeder['nodes'][i][key] = newNameKey[oldNode]	
	
def distRandomizeLocations(inFeeder):
	''' Replace all objects' longitude and latitude positions in the inFeeder distribution system with random values. '''
	inFeeder['nodes'] = []
	inFeeder['links'] = []
	inFeeder['hiddenNodes'] = []
	inFeeder['hiddenLinks'] = []
	for key in inFeeder['tree']:
		if ('longitude' in inFeeder['tree'][key]) or ('latitude' in inFeeder['tree'][key]):
			inFeeder['tree'][key]['longitude'] = random.randint(0,1000)
			inFeeder['tree'][key]['latitude'] = random.randint(0,1000)

def distTranslateLocations(inFeeder, translationRight, translationUp, rotation):
	''' Move the position of all objects in the inFeeder distribution system by a horizontal translation and counter-clockwise rotation. '''
	''' Also rotate feeder around the average point of a feeder '''
	#Handle empty values
	if translationRight == '':
		translationRight = 0
	if translationUp == '':
		translationUp = 0
	if rotation == '':
		rotation = 0
	translationRight = float(translationRight)
	translationUp = float(translationUp)
	#convert from degreeas to radians
	rotation = math.radians(float(rotation))
	biggestLat = biggestLon = -math.inf
	smallestLat = smallestLon = math.inf
	inFeeder['nodes'] = []
	inFeeder['links'] = []
	inFeeder['hiddenNodes'] = []
	inFeeder['hiddenLinks'] = []
	
	for key in inFeeder['tree']:
		if ('longitude' in inFeeder['tree'][key]) and ('latitude' in inFeeder['tree'][key]):
			longitude = float(inFeeder['tree'][key]['longitude'])
			latitude = float(inFeeder['tree'][key]['latitude'])
			#Translate Feeder
			inFeeder['tree'][key]['longitude']=longitude+translationRight
			inFeeder['tree'][key]['latitude']=latitude+translationUp
			biggestLat = max(biggestLat, latitude + translationUp)
			smallestLat = min(smallestLat, latitude + translationUp)
			biggestLon = max(biggestLon, longitude + translationRight)
			smallestLon = min(smallestLon, longitude + translationRight)
	if not rotation or smallestLat == math.inf:
		return
	midLon = (biggestLon + smallestLon) / 2
	midLat = (biggestLat + smallestLat) / 2
	#Rotate
	for key in inFeeder['tree']:
		if ('longitude' in inFeeder['tree'][key]) and ('latitude' in inFeeder['tree'][key]):
			#Rotate about composite origin (midpoint)
			#qx = ox + math.cos(angle) * (px - ox) - math.sin(angle) * (py - oy)
    		#qy = oy + math.sin(angle) * (px - ox) + math.cos(angle) * (py - oy)
			x = float(inFeeder['tree'][key]['longitude'])
			y = float(inFeeder['tree'][key]['latitude'])
			inFeeder['tree'][key]['longitude'] = (midLon) + (math.cos(rotation)*(x-midLon)) - ((y-midLat)*math.sin(rotation))
			inFeeder['tree'][key]['latitude'] = (midLat) + (math.sin(rotation)*(x-midLon)) + ((y-midLat)* math.cos(rotation))

			

def distAddNoise(inFeeder, noisePerc):
	''' Add random noise to properties with numeric values for all objects in the inFeeder distribution system based on a noisePerc magnitude. '''
	#Works with certain parameters mentioned in brackets below. Others need to check so they don't break machine
	noisePerc = float(noisePerc)
	if noisePerc == 0:
		return
	for key in inFeeder['tree']:
		for prop in inFeeder['tree'][key]:
			# Scramble valid properties
			if prop in ['latitude', 'longitude','climate', 'ambient_temperature']:
				# print(prop)
				val = inFeeder['tree'][key][prop]
				try:
					parseVal = float(val)
					randNoise = random.uniform(-noisePerc, noisePerc)/100
					randVal = parseVal + randNoise*parseVal
					inFeeder['tree'][key][prop] = str(randVal)
				except ValueError:
					try:
						compVal = complex(val)
						realVal = float(compVal.real)
						imagVal = float(compVal.imag)
						randNoise = random.uniform(-noisePerc, noisePerc)/100
						randReal = realVal + randNoise*realVal
						randImag = imagVal + randNoise*imagVal
						randVal = complex(randReal, randImag)
						inFeeder['tree'][key][prop] = str(randVal)
					except ValueError:
						continue
					continue

def distShuffleLoads(inFeeder, shufPerc):
	"""Permute only the selected attachments within each object type and phase group."""
	fraction = float(shufPerc) / 100
	groups = {}
	for obj in inFeeder['tree'].values():
		kind = obj.get('object')
		if kind not in ('house', 'ZIPload', 'triplex_line'):
			continue
		field = 'from' if kind == 'triplex_line' else 'parent'
		if field in obj and random.random() < fraction:
			groups.setdefault((kind, obj.get('phases'), field), []).append(obj)
	for (_, _, field), items in groups.items():
		if len(items) < 2:
			continue
		random.shuffle(items)
		parents = [obj[field] for obj in items]
		for obj, parent in zip(items, parents[1:] + parents[:1]):
			obj[field] = parent

def distModifyTriplexLengths(inFeeder):
	''' Modifies triplex line length and diameter properties while preserving original impedance in the inFeeder distribution system. '''
	print("distModifyTriplexLengths activated!")
	tLookup = {}
	for key in inFeeder['tree']:
		tDict = {}
		if inFeeder['tree'][key].get('object') == 'triplex_line':
			tDict = {
				inFeeder['tree'][key].get('name'): {
					'length': inFeeder['tree'][key].get('length'),
					'configuration': inFeeder['tree'][key].get('configuration')
				}
			}
			tLookup.update(tDict)
	for key in inFeeder['tree']:
		if inFeeder['tree'][key].get('object') == 'triplex_line_configuration':
			for tLine in tLookup:
				if tLookup[tLine].get('configuration') == inFeeder['tree'][key].get('name'):
					tLookup[tLine].update(diameter=inFeeder['tree'][key].get('diameter'))
					tLookup[tLine].update(conductor_1=inFeeder['tree'][key].get('conductor_1'))
					tLookup[tLine].update(conductor_2=inFeeder['tree'][key].get('conductor_2'))
					tLookup[tLine].update(conductor_N=inFeeder['tree'][key].get('conductor_N'))
	for key in inFeeder['tree']:
		if inFeeder['tree'][key].get('object') == 'triplex_line_conductor':
			for tLine in tLookup:
				if (tLookup[tLine].get('conductor_1') == inFeeder['tree'][key].get('name')) or (tLookup[tLine].get('conductor_2') == inFeeder['tree'][key].get('name')) or (tLookup[tLine].get('conductor_N') == inFeeder['tree'][key].get('name')):
					tLookup[tLine].update(resistance=inFeeder['tree'][key].get('resistance'))
	for tLine in tLookup:
		resistivity = ( float(tLookup[tLine].get('resistance'))*math.pi*(float(tLookup[tLine].get('diameter'))/2.0)**2 ) / float(tLookup[tLine].get('length'))
		tLookup[tLine]['length'] = random.uniform( float(tLookup[tLine].get('length'))-float(tLookup[tLine].get('length')), float(tLookup[tLine].get('length'))+float(tLookup[tLine].get('length')) )
		tLookup[tLine]['diameter'] = random.uniform( (float(tLookup[tLine].get('diameter'))-float(tLookup[tLine].get('diameter')))*1000, (float(tLookup[tLine].get('diameter'))+float(tLookup[tLine].get('diameter')))*1000 ) / 1000.0
		tLookup[tLine]['resistance'] = (resistivity*float(tLookup[tLine].get('length'))) / (math.pi*(float(tLookup[tLine].get('diameter'))/2.0)**2)
		for key in inFeeder['tree']:
			if inFeeder['tree'][key].get('name') == tLine:
				inFeeder['tree'][key]['length'] = tLookup[tLine].get('length')
			if inFeeder['tree'][key].get('name') == tLookup[tLine].get('configuration'):
				inFeeder['tree'][key]['diameter'] = tLookup[tLine].get('diameter')
			if (inFeeder['tree'][key].get('name') == tLookup[tLine].get('conductor_1')) or (inFeeder['tree'][key].get('name') == tLookup[tLine].get('conductor_2')) or (inFeeder['tree'][key].get('name') == tLookup[tLine].get('conductor_N')):
				inFeeder['tree'][key]['resistance'] = tLookup[tLine].get('resistance')

def distModifyConductorLengths(inFeeder):
	''' Modifies conductor length and diameter properties while preserving original impedance in the inFeeder distribution system. '''
	#Works totally fine
	uLookup = {}
	oLookup = {}
	for key in inFeeder['tree']:
		uDict = {}
		oDict = {}
		if inFeeder['tree'][key].get('object') == 'underground_line':
			uDict = {
				inFeeder['tree'][key].get('name'): {
					'length': inFeeder['tree'][key].get('length'),
					'configuration': inFeeder['tree'][key].get('configuration')
				}	
			}
			uLookup.update(uDict)
		elif inFeeder['tree'][key].get('object') == 'overhead_line':
			oDict = {
				inFeeder['tree'][key].get('name'): {
					'length': inFeeder['tree'][key].get('length'), 
					'configuration': inFeeder['tree'][key].get('configuration')
				}	
			}
			oLookup.update(oDict)
	for key in inFeeder['tree']:
		if inFeeder['tree'][key].get('object') == 'line_configuration':
			for uLine in uLookup:
				if uLookup[uLine].get('configuration') == inFeeder['tree'][key].get('name'):
					uLookup[uLine].update(conductor_N=inFeeder['tree'][key].get('conductor_N'))
					uLookup[uLine].update(conductor_A=inFeeder['tree'][key].get('conductor_A'))
					uLookup[uLine].update(conductor_B=inFeeder['tree'][key].get('conductor_B'))
					uLookup[uLine].update(conductor_C=inFeeder['tree'][key].get('conductor_C'))
			for oLine in oLookup:
				if oLookup[oLine].get('configuration') == inFeeder['tree'][key].get('name'):
					oLookup[oLine].update(conductor_N=inFeeder['tree'][key].get('conductor_N'))
					oLookup[oLine].update(conductor_A=inFeeder['tree'][key].get('conductor_A'))
					oLookup[oLine].update(conductor_B=inFeeder['tree'][key].get('conductor_B'))
					oLookup[oLine].update(conductor_C=inFeeder['tree'][key].get('conductor_C'))
	for key in inFeeder['tree']:
		if inFeeder['tree'][key].get('object') == 'underground_line_conductor':
			for uLine in uLookup:
				if (uLookup[uLine].get('conductor_N') == inFeeder['tree'][key].get('name')) or (uLookup[uLine].get('conductor_A') == inFeeder['tree'][key].get('name')) or (uLookup[uLine].get('conductor_B') == inFeeder['tree'][key].get('name')) or (uLookup[uLine].get('conductor_C') == inFeeder['tree'][key].get('name')):
					uLookup[uLine].update(conductor_resistance=inFeeder['tree'][key].get('conductor_resistance'))
					uLookup[uLine].update(conductor_diameter=inFeeder['tree'][key].get('conductor_diameter'))

		elif inFeeder['tree'][key].get('object') == 'overhead_line_conductor':
			for oLine in oLookup:
				if (oLookup[oLine].get('conductor_N') == inFeeder['tree'][key].get('name')) or (oLookup[oLine].get('conductor_A') == inFeeder['tree'][key].get('name')) or (oLookup[oLine].get('conductor_B') == inFeeder['tree'][key].get('name')) or (oLookup[oLine].get('conductor_C') == inFeeder['tree'][key].get('name')):
					oLookup[oLine].update(resistance=inFeeder['tree'][key].get('resistance'))
					oLookup[oLine].update(geometric_mean_radius=inFeeder['tree'][key].get('geometric_mean_radius'))
	
	for uLine in uLookup:
		resistivity = ( float(uLookup[uLine].get('conductor_resistance'))*math.pi*(float(uLookup[uLine].get('conductor_diameter'))/2.0)**2 ) / float(uLookup[uLine].get('length'))
		uLookup[uLine]['length'] = random.uniform( float(uLookup[uLine].get('length'))-float(uLookup[uLine].get('length')), float(uLookup[uLine].get('length'))+float(uLookup[uLine].get('length')) )
		uLookup[uLine]['conductor_diameter'] = random.uniform( (float(uLookup[uLine].get('conductor_diameter'))-float(uLookup[uLine].get('conductor_diameter')))*1000, (float(uLookup[uLine].get('conductor_diameter'))+float(uLookup[uLine].get('conductor_diameter')))*1000 ) / 1000.0
		uLookup[uLine]['conductor_resistance'] = (resistivity*float(uLookup[uLine].get('length'))) / (math.pi*(float(uLookup[uLine].get('conductor_diameter'))/2.0)**2)
		for key in inFeeder['tree']:
			if inFeeder['tree'][key].get('name') == uLine:
				inFeeder['tree'][key]['length'] = uLookup[uLine].get('length')
			if (inFeeder['tree'][key].get('name') == uLookup[uLine].get('conductor_N')) or (inFeeder['tree'][key].get('name') == uLookup[uLine].get('conductor_A')) or (inFeeder['tree'][key].get('name') == uLookup[uLine].get('conductor_B')) or (inFeeder['tree'][key].get('name') == uLookup[uLine].get('conductor_C')):
				inFeeder['tree'][key]['conductor_resistance'] = uLookup[uLine].get('conductor_resistance')
				inFeeder['tree'][key]['conductor_diameter'] = uLookup[uLine].get('conductor_diameter')
	for oLine in oLookup:
		resistivity = ( float(oLookup[oLine].get('resistance'))*math.pi*float(oLookup[oLine].get('geometric_mean_radius'))**2 ) / float(oLookup[oLine].get('length'))
		oLookup[oLine]['length'] = random.uniform( float(oLookup[oLine].get('length'))-float(oLookup[oLine].get('length')), float(oLookup[oLine].get('length'))+float(oLookup[oLine].get('length')) )
		oLookup[oLine]['geometric_mean_radius'] = random.uniform( (float(oLookup[oLine].get('geometric_mean_radius'))-float(oLookup[oLine].get('geometric_mean_radius')))*1000, (float(oLookup[oLine].get('geometric_mean_radius'))+float(oLookup[oLine].get('geometric_mean_radius')))*1000 ) / 1000.0
		oLookup[oLine]['resistance'] = (resistivity*float(oLookup[oLine].get('length'))) / (math.pi*float(oLookup[oLine].get('geometric_mean_radius'))**2)
		for key in inFeeder['tree']:
			if inFeeder['tree'][key].get('name') == oLine:
				inFeeder['tree'][key]['length'] = oLookup[oLine].get('length')
			if (inFeeder['tree'][key].get('name') == oLookup[oLine].get('conductor_N')) or (inFeeder['tree'][key].get('name') == oLookup[oLine].get('conductor_A')) or (inFeeder['tree'][key].get('name') == oLookup[oLine].get('conductor_B')) or (inFeeder['tree'][key].get('name') == oLookup[oLine].get('conductor_C')):
				inFeeder['tree'][key]['resistance'] = oLookup[oLine].get('resistance')
				inFeeder['tree'][key]['geometric_mean_radius'] = oLookup[oLine].get('geometric_mean_radius')

def distSmoothLoads(inFeeder):
	"""Average evenly spaced AMI and substation load readings within each local hour."""
	attachments = feeder.resolveAmiAttachments(inFeeder.get('tree', {}), inFeeder.get('attachments'))
	updates = {}
	for name, text in attachments.items():
		ami = feeder.AMI_PLAYER_FILE.fullmatch(name)
		scada = name.startswith('subScada') and name.endswith('.player')
		if not (ami or scada):
			continue
		hours = {}
		for row in text.splitlines():
			if not row.strip():
				continue
			stamp, raw = row.split(',', 1)
			time = datetime.datetime.strptime(stamp[:19], '%Y-%m-%d %H:%M:%S')
			# Keep the player's time zone, including distinct hours at the DST transition.
			hour = time.strftime('%Y-%m-%d %H:00:00') + stamp[19:]
			value = complex(raw.strip()) if ami else float(raw)
			if not math.isfinite(value.real) or not math.isfinite(value.imag):
				raise ValueError(f'Invalid reading in {name} at {stamp}.')
			hours.setdefault(hour, []).append(value)
		if not hours:
			raise ValueError(f'No readings in {name}.')
		rows = []
		for hour in sorted(hours, key=loadModelingAmi._readingTime):
			readings = hours[hour]
			mean = sum(readings) / len(readings)
			power = f'{mean.real:.15g}{mean.imag:+.15g}j' if ami else str(mean)
			rows.append(f'{hour},{power}')
		updates[name] = '\n'.join(rows)
	if not updates:
		raise ValueError('No AMI or substation load players to smooth.')
	attachments.update(updates)
	inFeeder['attachments'] = attachments

# TRANSMISSION NETWORK FUNCTIONS 
def tranPseudomizeNames(inNetwork):
	"""Rename buses and their references without overwriting buses that still need renaming."""
	buses = inNetwork['bus']
	start = random.randint(1, 100)
	mapping = {}
	by_id = {}
	for index, bus in enumerate(buses.values(), start):
		old = bus['bus_i']
		if str(old) in by_id:
			raise ValueError(f'Duplicate transmission bus ID {old}.')
		mapping[old] = by_id[str(old)] = str(index)

	# Validate all references before changing the network. JSON keys and bus IDs
	# can differ in type, even when they refer to the same bus.
	updates = []
	for group, fields in [('gen', ('bus',)), ('branch', ('fbus', 'tbus'))]:
		for item in inNetwork[group].values():
			for field in fields:
				if field in item:
					old = str(item[field])
					if old not in by_id:
						raise ValueError(f'Unknown transmission bus {old} in {group}.{field}.')
					updates.append((item, field, by_id[old]))

	renamed = {mapping[bus['bus_i']]: bus for bus in buses.values()}
	for key, bus in renamed.items():
		bus['bus_i'] = key
	buses.clear()
	buses.update(renamed)
	for item, field, value in updates:
		item[field] = value
	return mapping


def tranRandomizeNames(inNetwork):
	"""Rename transmission buses in place, without returning the ID mapping."""
	tranPseudomizeNames(inNetwork)


def tranRandomizeLocations(inNetwork):
	#FIXED, tested
	''' Replace all objects' longitude and latitude positions in the inNetwork transmission system with random values. '''
	'''make sure dont need to replace lat and longs of gens and branches'''
	# inNetwork['bus'] = []
	# inNetwork['gen'] = []
	# inNetwork['branch'] = []
	for i in inNetwork['bus']:
		if 'longitude' in inNetwork['bus'][i]:
			inNetwork['bus'][i]['longitude'] = random.randint(0,1000)
		if 'latitude' in inNetwork['bus'][i]:
			inNetwork['bus'][i]['latitude'] = random.randint(0,1000)

def tranTranslateLocations(inNetwork, translationRight, translationUp, rotation):
	#Fixed, tested
	''' Move the position of all objects in the inNetwork transmission system by a horizontal translation and counter-clockwise rotation. '''
	# inNetwork['bus'] = []
	# inNetwork['gen'] = []
	# inNetwork['branch'] = []
	if translationRight == '':
		translationRight = 0
	if translationUp == '':
		translationUp = 0
	if rotation == '':
		rotation = 0
	translationRight = float(translationRight)
	translationUp = float(translationUp)
	#convert from degreeas to radians
	rotation = math.radians(float(rotation))
	biggestLat = biggestLon = -math.inf
	smallestLat = smallestLon = math.inf

	#Translate First
	for i in inNetwork['bus']:
		if ('longitude' in inNetwork['bus'][i]) and ('latitude' in inNetwork['bus'][i]):
			longitude = float(inNetwork['bus'][i]['longitude'])
			latitude = float(inNetwork['bus'][i]['latitude'])
			#Translate Feeder
			inNetwork['bus'][i]['longitude']=longitude+translationRight
			inNetwork['bus'][i]['latitude']=latitude+translationUp
			biggestLat = max(biggestLat, latitude + translationUp)
			smallestLat = min(smallestLat, latitude + translationUp)
			biggestLon = max(biggestLon, longitude + translationRight)
			smallestLon = min(smallestLon, longitude + translationRight)
	if not rotation or smallestLat == math.inf:
		return
	midLon = (biggestLon + smallestLon) / 2
	midLat = (biggestLat + smallestLat) / 2
	#Rotate
	for i in inNetwork['bus']:
		if ('longitude' in inNetwork['bus'][i]) and ('latitude' in inNetwork['bus'][i]):
			#Rotate about composite origin (midpoint)
			#qx = ox + math.cos(angle) * (px - ox) - math.sin(angle) * (py - oy)
    		#qy = oy + math.sin(angle) * (px - ox) + math.cos(angle) * (py - oy)
			x = float(inNetwork['bus'][i]['longitude'])
			y = float(inNetwork['bus'][i]['latitude'])
			inNetwork['bus'][i]['longitude'] = (midLon) + (math.cos(rotation)*(x-midLon)) - ((y-midLat)*math.sin(rotation))
			inNetwork['bus'][i]['latitude'] = (midLat) + (math.sin(rotation)*(x-midLon)) + ((y-midLat)* math.cos(rotation))

def tranAddNoise(inNetwork, noisePerc):
	''' Add random noise to properties with numeric values for all objects in the inNetwork transmission system based on a noisePerc magnitude. '''
	#Fixed, but breaks transmission when it scrambles numbers enough to break MatPower
	noisePerc = float(noisePerc)
	for array in inNetwork:
		if (array == 'bus') or (array == 'gen') or (array == 'branch'):
			arrayId = 0
			for i in inNetwork[array]:
				for key in inNetwork[array][i].keys():
					if ('bus' not in key) and ('status' not in key) and ('type' not in key) and key not in ('area', 'zone'):
						# print key, inNetwork[array][i][key]
						val = inNetwork[array][i][key]
						try:
							parseVal = float(val)
							randNoise = random.uniform(-noisePerc, noisePerc)/100
							randVal = parseVal + parseVal * randNoise 
							inNetwork[array][i][key] = str(randVal)
						except ValueError:
							print('error')
							continue
			arrayId += 1

def tranShuffleLoadsAndGens(inNetwork, shufPerc):
	"""Permute selected demand pairs and generator assignments in place."""
	fraction = float(shufPerc) / 100
	for table, fields in [('bus', ('Pd', 'Qd')), ('gen', ('bus',))]:
		selected = [row for row in inNetwork[table].values()
			if all(k in row for k in fields) and random.random() < fraction]
		values = [tuple(row[k] for k in fields) for row in selected]
		random.shuffle(values)
		for row, assignment in zip(selected, values):
			row.update(zip(fields, assignment))

def _tests():
	'''TODO: Possible issues with distSmoothLoads()?'''
	import tempfile
	temp_dir = tempfile.mkdtemp()
	print('Working in {}'.format(temp_dir))
	operations = [
		('Simple Market System AnonTest.omd', 'simpleMarket_distPseudomizeNames.omd', distPseudomizeNames), # Works
		('Simple Market System AnonTest.omd', 'simpleMarket_distRandomizeNames.omd', distRandomizeNames), # Works
		('Simple Market System AnonTest.omd', 'simpleMarket_distRandomizeLocations.omd', distRandomizeLocations), # Works
		('Simple Market System AnonTest.omd', 'simpleMarket_distTranslateLocations.omd', lambda inFeeder: distTranslateLocations(inFeeder, translationRight=20, translationUp=20, rotation=20)), # Works
		('Simple Market System AnonTest.omd', 'simpleMarket_distAddNoise.omd', lambda inFeeder: distAddNoise(inFeeder, noisePerc=50)), # This only affects longitude and latitude because they are the only non-string numeric properties
		('Simple Market System AnonTest.omd', 'simpleMarket_distShuffleLoads.omd', lambda inFeeder: distShuffleLoads(inFeeder, shufPerc=100)), # It changes the "parent" property, so I guess it's working
		('Simple Market System AnonTest.omd', 'simpleMarket_distModifyTriplexLengths.omd', distModifyTriplexLengths), # Changes lengths of triplex_lines
		('Olin Barre GH.omd', 'olinBarreGH_distModifyConductorLengths.omd', distModifyConductorLengths), # Changes resistance and geometric_mean_radius of line_conductor objects
		#('Simple Market System AnonTest.omd', 'simpleMarket_distSmoothLoads.omd', distSmoothLoads), # Not working. Requires a calibrated feeder (see omf.calibrate)
		('templates/default-network.json', '118_tranPseudomizeNames.omt', tranPseudomizeNames), # Works
		('examples/transmission/case9-anonymization.omt', '118_tranRandomizeNames.omt', tranRandomizeNames), # Works
		('templates/default-network.json', '118_tranRandomizeLocations.omt', tranRandomizeLocations), # Works
		('examples/transmission/case9-anonymization.omt', 'case9_transTranslate.omt', lambda inNetwork: tranTranslateLocations(inNetwork, translationRight=100, translationUp=100, rotation=45)), # Works
		('templates/default-network.json', 'case9_transAddNoise.omt', lambda inNetwork: tranAddNoise(inNetwork, noisePerc=100)), # Works. Changes almost every property
		('templates/default-network.json', '118_tranShuffleLoadsAndGens.omt', lambda inNetwork: tranShuffleLoadsAndGens(inNetwork, shufPerc=100)) # Only changes the 'Pd' property of some objects
	]
	omfDir = os.path.abspath(os.path.dirname(__file__))
	for o in operations:
		input_filename = o[0]
		if input_filename.split('.')[-1] == 'omd':
			input_filepath = os.path.join(omfDir, 'static', 'publicFeeders', input_filename)
		else:
			input_filepath = os.path.join(omfDir, 'static', input_filename)
		with open(input_filepath) as f:
			feeder_or_network = json.load(f)
		o[2](feeder_or_network)
		#output = o[2](inFeeder)
		#print(output)
		output_filepath = os.path.join(temp_dir, o[1])
		with open(output_filepath, 'w') as f:
			json.dump(feeder_or_network, f, indent=4)


if __name__ == '__main__':
	_tests()