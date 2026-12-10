"""
The gridlabMulti model allows you to run multiple instances of GridLAB-D and compare
their output visually. This allows the user to change a feeder (typically to simulate
installing a new technology) and then see how that change impacts feeder power flow. The
model also performs a simple cost/benefit analysis.
"""

import json, os, shutil, datetime, math, multiprocessing, traceback
from os.path import join as pJoin
from pathlib import Path
from functools import reduce
from flask import has_request_context, session

# OMF imports
from omf import weather, web
from omf.solvers.gridlabd import feeder
from omf.solvers import gridlabd
from omf.models.__neoMetaModel__ import *

# Model metadata:
modelName, template = metadata(__file__)
# Simulation engine whose feeder format this model needs; checked before each run and shown in the feeder map.
feederEngine = 'GridLAB-D'
checksFeedersIndividually = True
tooltip = "The gridlabMulti model allows you to run multiple instances of GridLAB-D and compare their output visually."

# Locational variables so we don't have to rely on OMF being in the system path.
_myDir = os.path.dirname(os.path.abspath(__file__))
_omfDir = os.path.dirname(_myDir)

def roundSig(x, sig=3):
	''' Round to a given number of sig figs. '''
	roundPosSig = lambda y,sig: round(y, sig-int(math.floor(math.log10(y)))-1)
	if x == 0: return 0
	elif x!=x: return 0 # This is handling float's NaN.
	elif x < 0: return -1*roundPosSig(-1*x, sig)
	else: return roundPosSig(x, sig)

def run(modelDir):
	"""Capture the requesting user before starting a worker without a Flask context."""
	with web.locked_open(pJoin(modelDir, 'allInputData.json')) as f:
		inputs = json.load(f)
	recipient = None
	if inputs.get('emailStatus') == 'on' and has_request_context():
		recipient = session.get('_user_id')
	Path(modelDir, 'allOutputData.json').unlink(missing_ok=True)
	backProc = multiprocessing.Process(target=runForeground, args=(modelDir,), kwargs={'recipient': recipient})
	backProc.start()
	with web.locked_open(pJoin(modelDir, "PPID.txt"), "w+") as pPidFile:
		pPidFile.write(str(backProc.pid))


def runForeground(modelDir, test_mode=False, recipient=None):
	"""Publish the comparison through the shared model runner before optional notification."""
	heavyProcessing(modelDir, test_mode=test_mode)
	if recipient and '@' in recipient:
		status = "finished" if Path(modelDir, "allOutputData.json").is_file() else "failed"
		try:
			web._send_email(recipient, "OMF model status", f"Your model {Path(modelDir).name} {status}.")
		except Exception as error:
			print("Could not send gridlabMulti status update:", error)


def work(modelDir, inputDict):
	"""Run each active feeder in isolation and report only this run's results."""
	modelPath = Path(modelDir)
	available = {p.name[:-4] for p in modelPath.glob('*.omd') if p.is_file() and not p.is_symlink()}
	if not available or available.intersection({'', '.', '..'}):
		raise ValueError("Expected named .omd feeder files in the model folder.")
	# The first study is the default cost baseline. Preserve configured order across reruns.
	feederNames = []
	keys = [key for key in inputDict if key.startswith('feederName') and key[10:].isdigit()]
	for key in sorted(keys, key=lambda item: int(item[10:])):
		name = inputDict.pop(key)
		if name in available:
			feederNames.append(name)
			available.remove(name)
	feederNames.extend(sorted(available))
	output = {'failures': {}, 'numOfFeeders': 0}
	for i, name in enumerate(feederNames, 1):
		inputDict[f'feederName{i}'] = output[f'feederName{i}'] = name
	inputDict["climateName"] = weather.zipCodeToClimateName(inputDict["zipCode"])
	for feederName in feederNames:
		folder = modelPath / feederName
		prepared = False
		try:
			# Never clear unrelated folders or include their saved results in this comparison.
			if folder.exists():
				if folder.is_symlink() or not (folder / "feeder.omd").is_file():
					raise FileExistsError(f"Cannot overwrite existing path {feederName}")
				shutil.rmtree(folder)
			folder.mkdir()
			shutil.copy(modelPath / (feederName + ".omd"), folder / "feeder.omd")
			prepared = True
			shutil.copy(Path(_omfDir, "data", "Climate", inputDict["climateName"] + ".tmy2"),
				folder / "climate.tmy2")
			startTime = datetime.datetime.now()
			with open(pJoin(modelDir, feederName, "feeder.omd")) as f:
				feederJson = json.load(f)
			if not isinstance(feederJson, dict) or not isinstance(feederJson.get('tree'), dict):
				raise ValueError('Expected an OMD file with a feeder tree.')
			engine = feederFormat(feederJson)
			if engine is not None and engine != feederEngine:
				raise ValueError(f'This feeder uses {engine}. Import it in {feederEngine} format for this comparison.')
			tree = feederJson["tree"]
			meterCount = sum(obj.get('object') == 'triplex_meter' for obj in tree.values())
			# Set up GLM with correct time and recorders:
			feeder.attachRecorders(tree, "Regulator", "object", "regulator")
			feeder.attachRecorders(tree, "Capacitor", "object", "capacitor")
			feeder.attachRecorders(tree, "Inverter", "object", "inverter")
			feeder.attachRecorders(tree, "Windmill", "object", "windturb_dg")
			feeder.attachRecorders(tree, "CollectorVoltage", None, None)
			feeder.attachRecorders(tree, "Climate", "object", "climate")
			feeder.attachRecorders(tree, "OverheadLosses", None, None)
			feeder.attachRecorders(tree, "UndergroundLosses", None, None)
			feeder.attachRecorders(tree, "TriplexLosses", None, None)
			feeder.attachRecorders(tree, "TransformerLosses", None, None)
			feeder.groupSwingKids(tree)
			feeder.adjustTime(tree=tree, simLength=float(inputDict["simLength"]),
				simLengthUnits=inputDict["simLengthUnits"], simStartDate=inputDict["simStartDate"])
			# RUN GRIDLABD IN FILESYSTEM (EXPENSIVE!)
			rawOut = gridlabd.runInFilesystem(tree, attachments=feederJson["attachments"],
				keepFiles=True, workDir=pJoin(modelDir, feederName))
			stderr = rawOut.get('stderr', '')
			if any(marker in stderr for marker in ('ERROR', 'FATAL', 'Traceback')):
				raise RuntimeError(stderr)
			cleanOut = {'stderr': stderr, 'stdout': rawOut.get('stdout', '')}
			# Collectors can start one interval later than climate and inverter recorders.
			stamps = alignRecorders(rawOut)
			cleanOut['timeStamps'] = stamps
			level = inputDict.get('simLengthUnits', 'hours')
			# Tariffs use real watts at the recorder interval, including the hourly peaks of a Days run.
			watts = vecSum(*(data['sum(power_in.real)'] for key, data in rawOut.items() if key.startswith('SwingKids_') and key.endswith('.csv')))
			cleanOut['billing'] = {'watts': watts, 'stamps': stamps, 'hours': 1/60 if level == 'minutes' else 1}
			# Climate
			for key in rawOut:
				if key.startswith('Climate_') and key.endswith('.csv'):
					cleanOut['climate'] = {}
					cleanOut['climate']['Rain Fall (in/h)'] = hdmAgg(rawOut[key].get('rainfall'), avg, level, stamps)
					cleanOut['climate']['Wind Speed (m/s)'] = hdmAgg([mph * 0.44704 for mph in rawOut[key]['wind_speed']], avg, level, stamps)
					cleanOut['climate']['Temperature (F)'] = hdmAgg(rawOut[key].get('temperature'), max, level, stamps)
					cleanOut['climate']['Snow Depth (in)'] = hdmAgg(rawOut[key].get('snowdepth'), max, level, stamps)
					cleanOut['climate']['Direct Insolation (W/ft^2)'] = hdmAgg(rawOut[key].get('solar_direct'), avg, level, stamps)
			# A feeder can have power readings without a triplex voltage collector.
			voltage = cleanOut['allMeterVoltages'] = {'triplexMeterCount': meterCount}
			if 'VoltageJiggle.csv' in rawOut:
				voltage['Min'] = hdmAgg([(i / 2) for i in rawOut['VoltageJiggle.csv']['min(voltage_12.mag)']], min, level, stamps)
				voltage['Mean'] = hdmAgg([(i / 2) for i in rawOut['VoltageJiggle.csv']['mean(voltage_12.mag)']], avg, level, stamps)
				voltage['StdDev'] = hdmAgg([(i / 2) for i in rawOut['VoltageJiggle.csv']['std(voltage_12.mag)']], avg, level, stamps)
				voltage['Max'] = hdmAgg([(i / 2) for i in rawOut['VoltageJiggle.csv']['max(voltage_12.mag)']], max, level, stamps)
				# Both the mean and the standard deviation are already on the 120 V base.
				voltage['stdDevPos'] = [x + y for x, y in zip(voltage['Mean'], voltage['StdDev'])]
				voltage['stdDevNeg'] = [x - y for x, y in zip(voltage['Mean'], voltage['StdDev'])]
			# Power Consumption
			cleanOut['Consumption'] = {}
			# Set default value to be 0, avoiding missing value when computing Loads
			if level in ('days', 'months'):
				cleanOut['Consumption']['sampleHours'] = hdmAgg(stamps, len, level, stamps)
			sampleCount = len(cleanOut['Consumption'].get('sampleHours', stamps))
			cleanOut['Consumption']['Power'] = [0] * sampleCount
			cleanOut['Consumption']['Losses'] = [0] * sampleCount
			cleanOut['Consumption']['DG'] = [0] * sampleCount
			for key in rawOut:
				if key.startswith('SwingKids_') and key.endswith('.csv'):
					oneSwingPower = hdmAgg(vecPyth(rawOut[key]['sum(power_in.real)'],rawOut[key]['sum(power_in.imag)']), avg, level, stamps)
					if 'Power' not in cleanOut['Consumption']:
						cleanOut['Consumption']['Power'] = oneSwingPower
					else:
						cleanOut['Consumption']['Power'] = vecSum(oneSwingPower,cleanOut['Consumption']['Power'])
				elif key.startswith('Inverter_') and key.endswith('.csv'):
					realA = rawOut[key]['power_A.real']
					realB = rawOut[key]['power_B.real']
					realC = rawOut[key]['power_C.real']
					imagA = rawOut[key]['power_A.imag']
					imagB = rawOut[key]['power_B.imag']
					imagC = rawOut[key]['power_C.imag']
					oneDgPower = hdmAgg(vecSum(vecPyth(realA,imagA),vecPyth(realB,imagB),vecPyth(realC,imagC)), avg, level, stamps)
					if 'DG' not in cleanOut['Consumption']:
						cleanOut['Consumption']['DG'] = oneDgPower
					else:
						cleanOut['Consumption']['DG'] = vecSum(oneDgPower,cleanOut['Consumption']['DG'])
				elif key.startswith('Windmill_') and key.endswith('.csv'):
					vrA = rawOut[key]['voltage_A.real']
					vrB = rawOut[key]['voltage_B.real']
					vrC = rawOut[key]['voltage_C.real']
					viA = rawOut[key]['voltage_A.imag']
					viB = rawOut[key]['voltage_B.imag']
					viC = rawOut[key]['voltage_C.imag']
					crB = rawOut[key]['current_B.real']
					crA = rawOut[key]['current_A.real']
					crC = rawOut[key]['current_C.real']
					ciA = rawOut[key]['current_A.imag']
					ciB = rawOut[key]['current_B.imag']
					ciC = rawOut[key]['current_C.imag']
					powerA = vecProd(vecPyth(vrA,viA),vecPyth(crA,ciA))
					powerB = vecProd(vecPyth(vrB,viB),vecPyth(crB,ciB))
					powerC = vecProd(vecPyth(vrC,viC),vecPyth(crC,ciC))
					# HACK: multiply by negative one because turbine power sign is opposite all other DG:
					oneDgPower = [-1.0 * x for x in hdmAgg(vecSum(powerA,powerB,powerC), avg, level, stamps)]
					if 'DG' not in cleanOut['Consumption']:
						cleanOut['Consumption']['DG'] = oneDgPower
					else:
						cleanOut['Consumption']['DG'] = vecSum(oneDgPower,cleanOut['Consumption']['DG'])
				elif key in ['OverheadLosses.csv', 'UndergroundLosses.csv', 'TriplexLosses.csv', 'TransformerLosses.csv']:
					realA = rawOut[key]['sum(power_losses_A.real)']
					imagA = rawOut[key]['sum(power_losses_A.imag)']
					realB = rawOut[key]['sum(power_losses_B.real)']
					imagB = rawOut[key]['sum(power_losses_B.imag)']
					realC = rawOut[key]['sum(power_losses_C.real)']
					imagC = rawOut[key]['sum(power_losses_C.imag)']
					oneLoss = hdmAgg(vecSum(vecPyth(realA,imagA),vecPyth(realB,imagB),vecPyth(realC,imagC)), avg, level, stamps)
					if 'Losses' not in cleanOut['Consumption']:
						cleanOut['Consumption']['Losses'] = oneLoss
					else:
						cleanOut['Consumption']['Losses'] = vecSum(oneLoss,cleanOut['Consumption']['Losses'])
			# Aggregate up the timestamps:
			if level=='days':
				cleanOut['timeStamps'] = aggSeries(stamps, stamps, lambda x:x[0][0:10], 'days')
			elif level=='months':
				cleanOut['timeStamps'] = aggSeries(stamps, stamps, lambda x:x[0][0:7], 'months')
			# Write the output.
			with open(pJoin(modelDir, feederName, "allOutputData.json"),"w") as outFile:
				json.dump(cleanOut, outFile, indent=4)
			# Update the runTime in the input file.
			endTime = datetime.datetime.now()
			inputDict["runTime"] = str(datetime.timedelta(seconds=int((endTime - startTime).total_seconds())))
			with open(pJoin(modelDir, feederName, "allInputData.json"),"w") as inFile:
				json.dump(inputDict, inFile, indent=4)
			output['feeder_' + feederName] = {key: cleanOut[key] for key in
				('Consumption', 'billing', 'allMeterVoltages', 'stderr', 'stdout')}
			output['numOfFeeders'] += 1
			output['timeStamps'] = cleanOut['timeStamps']
			if cleanOut.get('climate'):
				output['climate'] = cleanOut['climate']
		except Exception:
			error = traceback.format_exc()
			output['failures']['feeder_' + feederName] = {'stderr': error}
			if prepared:
				(folder / 'stderr.txt').write_text(error)
		finally:
			if prepared:
				(folder / 'PID.txt').unlink(missing_ok=True)
	if not output['numOfFeeders']:
		errors = "\n".join(f"{key[7:]}: {report['stderr']}" for key, report in output['failures'].items())
		raise RuntimeError("No feeders completed.\n" + errors)
	output.setdefault('climate', {})
	return output


def alignRecorders(raw):
	"""Align model series to the instants at which the swing collectors measured power."""
	def stampKey(data):
		return '# timestamp' if '# timestamp' in data else '# property.. timestamp'
	swing = next((data for name, data in raw.items() if name.startswith('SwingKids_') and name.endswith('.csv')), {})
	stamps = swing.get(stampKey(swing), [])
	if not stamps:
		raise ValueError('No substation power samples were recorded. Try a longer simulation.')
	for name, data in raw.items():
		if not name.endswith('.csv') or not (name.startswith(('Climate_', 'Inverter_', 'Windmill_', 'SwingKids_')) or name.endswith('Losses.csv') or name == 'VoltageJiggle.csv'):
			continue
		times = data[stampKey(data)]
		if times != stamps:
			index = {stamp: i for i, stamp in enumerate(times)}
			if any(stamp not in index for stamp in stamps):
				raise ValueError(f'{name} is missing samples recorded at the substation.')
			positions = [index[stamp] for stamp in stamps]
			raw[name] = {key: [values[i] for i in positions] for key, values in data.items()}
	return stamps

def avg(inList):
	''' Average a list. Really wish this was built-in. '''
	return sum(inList)/len(inList)

def hdmAgg(series, func, level, stamps):
	''' Simple hour/day/month aggregation for Gridlab. '''
	if level in ['days','months']:
		return aggSeries(stamps, series, func, level)
	else:
		return series

def aggSeries(timeStamps, timeSeries, func, level):
	''' Aggregate a list + timeStamps up to the required time level. '''
	# Different substring depending on what level we aggregate to:
	if level=='months': endPos = 7
	elif level=='days': endPos = 10
	combo = list(zip(timeStamps, timeSeries))
	# Group by level:
	groupedCombo = _groupBy(combo, lambda x1,x2: x1[0][0:endPos]==x2[0][0:endPos])
	# Get rid of the timestamps:
	groupedRaw = [[pair[1] for pair in group] for group in groupedCombo]
	return list(map(func, groupedRaw))

def _pyth(x,y):
	''' Compute the third side of a triangle--BUT KEEP SIGNS THE SAME FOR DG. '''
	sign = lambda z:(-1 if z<0 else 1)
	fullSign = sign(sign(x)*x*x + sign(y)*y*y)
	return fullSign*math.sqrt(x*x + y*y)

def vecPyth(vx,vy):
	''' Pythagorean theorem for pairwise elements from two vectors. '''
	rows = zip(vx,vy)
	return [_pyth(*x) for x in rows]

def vecSum(*args):
	''' Add n vectors. '''
	return list(map(sum, zip(*args)))

def _prod(inList):
	''' Product of all values in a list. '''
	return reduce(lambda x,y:x*y, inList, 1)

def vecProd(*args):
	''' Multiply n vectors. '''
	return list(map(_prod, zip(*args)))

def threePhasePowFac(ra,rb,rc,ia,ib,ic):
	''' Get power factor for a row of threephase volts and amps. Gridlab-specific. '''
	pfRow = lambda row:math.cos(math.atan((row[0]+row[1]+row[2])/(row[3]+row[4]+row[5])))
	rows = list(zip(ra,rb,rc,ia,ib,ic))
	return list(map(pfRow, rows))

def roundSeries(ser):
	''' Round everything in a vector to 4 sig figs. '''
	return list(map(lambda x: roundSig(x,4), ser))

def _groupBy(inL, func):
	''' Take a list and func, and group items in place comparing with func. Make sure the func is an equivalence relation, or your brain will hurt. '''
	if inL == []: return inL
	if len(inL) == 1: return [inL]
	newL = [[inL[0]]]
	for item in inL[1:]:
		if func(item, newL[-1][0]):
			newL[-1].append(item)
		else:
			newL.append([item])
	return newL

def preNew(modelDir, defaultInputs):
	''' Create a new instance of a model. Returns true on success, false on failure. '''
	alreadyThere = os.path.isdir(modelDir) or os.path.isfile(modelDir)
	try:
		if not alreadyThere:
			os.makedirs(modelDir)
		else:
			return False
		defaultInputs["created"] = str(datetime.datetime.now())
		with open(pJoin(modelDir, "allInputData.json"),"w") as inputFile:
			json.dump(defaultInputs, inputFile, indent = 4)
		return True
	except:
		return False

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultInputs = {
		"simStartDate": "2012-04-01",
		"simLengthUnits": "hours",
		"feederName1": "Simple Market System",
		"feederName2": "Simple Market System Indy Solar",
		"modelType": modelName,
		"zipCode": "64735",
		"simLength": "24",
		"runTime": ""}
	creationCode = preNew(modelDir, defaultInputs)
	feederKeys = [key for key in defaultInputs if key.startswith("feederName")]
	for key in feederKeys:
		try:
			shutil.copyfile(pJoin(_omfDir, "static", "publicFeeders", defaultInputs[key]+'.omd'), pJoin(modelDir, defaultInputs[key] + '.omd'))
		except:
			return False
	return creationCode

def _tests():
	# Variables
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	modelLoc = pJoin(_omfDir,"data","Model","admin","Automated Testing of " + modelName)
	# Blow away old test results if necessary.
	try:
		shutil.rmtree(modelLoc)
	except:
		pass # No previous test results.
	# Create new model.
	new(modelLoc)
	# No-input template.
	renderAndShow(modelLoc)
	# Run the model.
	runForeground(modelLoc, test_mode=True)
	# Compare the published timestamps and real-power series with the raw collector, including its delayed first record.
	with open(pJoin(modelLoc, 'allOutputData.json')) as f:
		out = json.load(f)
	assert not out['failures'], out['failures']
	for i in range(1, out['numOfFeeders'] + 1):
		name = out['feederName' + str(i)]
		bill = out['feeder_' + name]['billing']
		raw = gridlabd.anaDataTree(pJoin(modelLoc, name), lambda key: key.startswith('SwingKids_'))
		assert bill['stamps'] == out['timeStamps'] == next(iter(raw.values()))['# property.. timestamp']
		assert bill['watts'] == vecSum(*(series['sum(power_in.real)'] for series in raw.values()))
	## Cancel the model.
	# time.sleep(2)
	# cancel(modelLoc)
	# Show the output.
	renderAndShow(modelLoc)

if __name__ == '__main__':
	_tests()
