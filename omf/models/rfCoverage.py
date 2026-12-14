"""
This model provides an interactive visualization of radio frequency coverage from a
tower to assist with communications planning.
"""

import datetime, shutil, requests, tempfile, xml.etree.ElementTree as ET, base64
from zipfile import ZipFile
from pathlib import Path
import math
from os.path import join as pJoin
from PIL import Image, ImageChops
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers import splat as splat_solver

# Model metadata:
tooltip = "The rfCoverage model provides a visualization of radio frequency propagation"
modelName, template = __neoMetaModel__.metadata(__file__)
hidden = False

def _terrain(lat, lon, directory):
	"""Convert available SRTM tiles to SPLAT terrain inside the run's scratch space."""
	tiles = 0
	towerLoaded = False
	missing = 0
	# SPLAT labels the transmitter page by its southern and eastern
	# boundaries, truncating positive degrees west even at integer sites.
	# SRTM filenames use the *western* boundary one degree farther west.
	towerTile = f'N{math.floor(lat):02d}W{math.floor(lon) + 1:03d}'
	latitude, longitude = round(lat), round(lon)
	for north in range(max(latitude - 2, 10), min(latitude + 3, 61)):
		for west in range(max(longitude - 3, 43), min(longitude + 4, 181)):
			stem = f'N{north:02d}W{west:03d}'
			# The USGS archive omits the period before hgt north of 55 degrees.
			archive = stem + ('hgt.zip' if north >= 55 else '.hgt.zip')
			url = 'https://dds.cr.usgs.gov/srtm/version2_1/SRTM3/North_America/' + archive
			response = requests.get(url, timeout=30)
			if response.status_code == 404:
				missing += 1
				continue
			response.raise_for_status()
			tile = Path(directory) / (stem + '.hgt')
			with tempfile.TemporaryFile() as tmp:
				tmp.write(response.content)
				with ZipFile(tmp) as zipper, zipper.open(tile.name) as src, tile.open('wb') as dst:
					shutil.copyfileobj(src, dst)
			# srtm2sdf writes south:north:east:west.sdf in its working directory (degrees west).
			sdf = tile.parent / f'{north}:{north + 1}:{west - 1}:{west}.sdf'
			if sdf.exists():
				raise RuntimeError(f'Unexpected existing elevation file {sdf.name}.')
			if splat_solver.run_srtm2sdf(str(tile), cwd=directory) != 0:
				raise RuntimeError(f'Failed to convert elevation tile {tile.name}.')
			if not sdf.is_file() or sdf.stat().st_size == 0:
				raise RuntimeError(f'Conversion of {tile.name} did not produce a nonempty {sdf.name}.')
			tile.unlink()
			tiles += 1
			if stem == towerTile:
				towerLoaded = True
	# A neighboring tile alone can yield a successful map at sea level.
	if not towerLoaded:
		raise RuntimeError(f'No digital elevation data for tower tile {towerTile}. Check coordinates or select Sea Level.')
	return tiles, missing


def _bounds(path):
	"""Find the coverage overlay, independent of the KML namespace or other overlays."""
	root = ET.parse(path).getroot()
	for overlay in root.iterfind('.//{*}GroundOverlay'):
		bounds = overlay.find('{*}LatLonBox')
		if bounds is None:
			continue
		try:
			values = {side: float(bounds.findtext('{*}' + side)) for side in ('north', 'south', 'west', 'east')}
		except (TypeError, ValueError) as exc:
			raise ValueError('SPLAT coverage map bounds are missing or nonnumeric.') from exc
		if (not all(math.isfinite(v) for v in values.values()) or
				not -90 <= values['south'] < values['north'] <= 90 or values['west'] == values['east']):
			raise ValueError('Invalid SPLAT coverage map bounds.')
		if values['east'] < values['west']:
			values['west'] -= 360
		return values
	raise ValueError('SPLAT did not provide a ground overlay with coverage map bounds.')


def _writeSite(modelDir, inputDict):
	sourceQth = [
		"Source Name",
		str(inputDict['towerLatitude']),
		str(inputDict['towerLongitude']),
		str(inputDict['towerHeight']) + 'm'
		]

	with open(pJoin(modelDir, "siteLocation.qth"),'w') as qthFile:
		for i in sourceQth:
			qthFile.write(i)
			qthFile.write("\n")

	sourceLrp = [
		"15.000 ; Earth Dielectric Constant (Relative permittivity)",
		"0.005 ; Earth Conductivity (Siemens per meter)",
		"301.000 ; Atmospheric Bending Constant (N-units)",
		str(inputDict['frequency']),
		"5 ; Radio Climate",
		str(inputDict['polarization']),
		"0.50 ; Fraction of situations (50 % of locations)",
		"0.90 ; Fraction of time (90% of the time)"
		]

	with open(pJoin(modelDir, "siteLocation.lrp"),'w') as lrpFile:
		for i in sourceLrp:
			lrpFile.write(i)
			lrpFile.write("\n")


def work(modelDir, inputDict):
	"""Run SPLAT and render only the outputs produced by this invocation."""
	modelDir = Path(modelDir).resolve()
	analysis = inputDict['analysisType']
	if analysis == 'recievedPower':  # Existing saved models use this spelling.
		analysis = 'receivedPower'
	if analysis not in ('lineOfSight', 'pathLoss', 'fieldStrength', 'receivedPower'):
		raise ValueError('Unknown RF coverage analysis type.')
	if inputDict['elevation'] not in ('seaLevel', 'digitalElevationModel'):
		raise ValueError('Unknown RF topography.')
	lat, lon = float(inputDict['towerLatitude']), float(inputDict['towerLongitude'])
	if not 0 <= lat <= 90 or not 0 <= lon <= 180:
		raise ValueError('Enter latitude in degrees north and longitude in positive degrees west.')
	if not 20 <= float(inputDict['frequency']) <= 20000:
		raise ValueError('Frequency must be 20 to 20,000 MHz.')
	if str(inputDict['polarization']) not in ('0', '1'):
		raise ValueError('Use 0 for horizontal or 1 for vertical polarization.')
	if not 0 < float(inputDict['towerHeight']) < math.inf:
		raise ValueError('Tower height must be positive.')
	site = modelDir / 'siteLocation.qth'
	image = modelDir / 'coverageMap.ppm'
	scale = modelDir / 'coverageMap-ck.ppm'
	kml = modelDir / 'coverageMap.kml'
	scaled = analysis != 'lineOfSight'
	# SPLAT derives the .lrp filename by truncating the site argument at
	# the first dot. An absolute path through a dotted model or user name
	# silently selects its default propagation parameters.
	args = ['-t', site.name, '-o', image.name, '-kml', '-ngs', '-metric', '-L' if scaled else '-c', '10']
	if analysis in ('fieldStrength', 'receivedPower'):
		erp = float(inputDict.get('erp') or 0)
		if not 0 < erp < math.inf:
			raise ValueError('Effective radiated power must be positive for power or field strength analysis.')
		args += ['-erp', str(erp)]
		if analysis == 'receivedPower':
			args.append('-dbm')

	_writeSite(modelDir, inputDict)
	for output in (image, scale, kml, modelDir / 'coverageMap.png', modelDir / 'rfScale.png'):
		output.unlink(missing_ok=True)
	outData = {}
	with tempfile.TemporaryDirectory() as directory:
		if inputDict['elevation'] == 'digitalElevationModel':
			loaded, missing = _terrain(lat, lon, directory)
			outData.update(terrainTiles=loaded, missingTiles=missing)
		# SPLAT reads terrain in its working directory before searching -d.
		# A leftover tile in the model folder can override even Sea Level.
		scratch = Path(directory)
		for ext in ('.qth', '.lrp', '.lcf', '.scf', '.dcf', '.az', '.el'):
			path = site.with_suffix(ext)
			if path.is_file():
				shutil.copyfile(path, scratch / path.name)
		status = splat_solver.run(args + ['-d', directory], cwd=directory)
		if status != 0:
			raise RuntimeError(f'SPLAT failed with exit code {status}.')
		for output in ([image, kml, scale] if scaled else [image, kml]):
			fresh = scratch / output.name
			if not fresh.is_file() or fresh.stat().st_size == 0:
				raise RuntimeError(f'SPLAT did not produce {output.name}.')
			shutil.move(fresh, output)
		for filename in ('Source_Name-site_report.txt', 'siteLocation.lcf', 'siteLocation.scf', 'siteLocation.dcf'):
			if (scratch / filename).is_file() and (filename.endswith('.txt') or not (modelDir / filename).exists()):
				shutil.move(scratch / filename, modelDir / filename)

	outData.update(_bounds(kml))
	with Image.open(image) as source:
		im = source.convert('RGB')
		# Only pure white background pixels are transparent.
		r, g, b = im.split()
		im.putalpha(ImageChops.darker(ImageChops.darker(r, g), b).point([255] * 255 + [0]))
		im.save(modelDir / 'coverageMap.png')
	outData['coverageMap'] = base64.b64encode((modelDir / 'coverageMap.png').read_bytes()).decode()
	if scaled:
		with Image.open(scale) as legend:
			legend.save(modelDir / 'rfScale.png')
		outData['rfScale'] = base64.b64encode((modelDir / 'rfScale.png').read_bytes()).decode()
	outData.update(towerLatitude=lat, towerLongitude=lon, stdout='Success', stderr='')
	return outData


def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultInputs = {
		"modelType": modelName,
		"towerLatitude": "36.42708056",
		"towerLongitude": "103.48500000",
		"towerHeight":"50",
		"frequency":"900.000",
		"polarization":"0",
		"analysisType": "receivedPower",
		"elevation": "seaLevel",
		"erp": "30000",
		"created":str(datetime.datetime.now())
	}
	return __neoMetaModel__.new(modelDir, defaultInputs)

@neoMetaModel_test_setup
def _tests():
	# Location
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	modelLoc = pJoin(__neoMetaModel__._omfDir,"data","Model","admin","Automated Testing of " + modelName)
	# Blow away old test results if necessary.
	try:
		shutil.rmtree(modelLoc)
	except:
		# No previous test results.
		pass
	# Create New.
	new(modelLoc)
	# Pre-run.
	__neoMetaModel__.renderAndShow(modelLoc)
	# Run the model.
	__neoMetaModel__.runForeground(modelLoc)
	# Show the output.
	__neoMetaModel__.renderAndShow(modelLoc)

if __name__ == '__main__':
	_tests()
