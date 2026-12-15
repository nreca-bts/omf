"""
Calibrate feeder load models against SCADA measurements and voltage observations for
GridLAB-D simulations.
"""
import csv, datetime as dt, json, math, tempfile, os, random, platform, re
from os.path import join as pJoin
import numpy as np
import matplotlib
from matplotlib import pyplot as plt
import omf
from omf.solvers.gridlabd import feeder
from omf.solvers import gridlabd
from omf.solvers.SteinmetzController import parse_complex

def omfCalibrate(workDir, feederPath, scadaPath, simStartDate, simLength, simLengthUnits, solver="FBS", calibrateError=(0.05,5), trim=5):
	'''calibrates a feeder and saves the calibrated tree at a location.
	Note: feeders with cap banks should be calibrated with cap banks OPEN.
	We have seen cap banks throw off calibration.'''
	with open(feederPath, "r") as jsonIn:
		feederJson = json.load(jsonIn)
		tree = feederJson.get("tree", {})
	simLength = simLength + trim
	# Process scada data.
	scadaSubPower = _processScadaData(pJoin(workDir,"gridlabD"),scadaPath, simStartDate, simLengthUnits)
	# Load specified solver.
	for key in tree:
		if tree[key].get("module","").lower() == "powerflow":
			tree[key] = {"module":"powerflow","solver_method":solver}	
	# A feeder can already carry a previous calibration. Replace only
	# the generated player and its substation recorder on reimport.
	measurements = "measured_real_power,measured_reactive_power,measured_power"
	for key, obj in list(tree.items()):
		if obj.get('object') == 'player' and obj.get('name') == 'scadaLoads' and obj.get('property') == 'value':
			del tree[key]
		elif (obj.get('object') == 'recorder' and obj.get('property') == measurements
				and obj.get('file') in ('caliSub.csv', 'caliSubCheck.csv')):
			del tree[key]
	playerOb = {"object":"player", "property":"value", "name":"scadaLoads", "file":"subScada.player", "loop":"0"}
	maxKey = feeder.getMaxKey(tree)
	playerKey = maxKey + 2
	if not any(obj.get('omftype') == 'class player' for obj in tree.values()):
		tree[maxKey+1] = {'omftype':'class player','argument':'{double value;}'}
	tree[playerKey] = playerOb
	def player_power(value):
		# A negative real component represents local generation. Preserve its direction in the ZIP multiplier.
		text = str(value).strip()
		if text.lower().startswith('scadaloads.value*'):
			text = text.split('*', 1)[1]
		try:
			power = parse_complex(text)
			magnitude = math.copysign(abs(power), power.real)
		except ValueError:
			# Other valid GLM expressions remain expressions.
			magnitude = text
		return f'scadaLoads.value*{magnitude}'

	for key, ob in tree.items():
		if ob.get("object") in ("triplex_node", "triplex_load"):
			phases = ("1", "2", "12")
			sources = ("constant_power_", "power_", "base_power_")
		elif ob.get("object") == "load":
			phases = ("A", "B", "C")
			sources = ("constant_power_", "base_power_")
		else:
			continue
		# Only build a ZIP model for phases with an actual load. Keep
		# junctions and loads without power measurements intact.
		converted = ob.copy()
		for phase in phases:
			value = next((ob[p + phase] for p in sources if ob.get(p + phase) not in (None, "")), None)
			if value in (None, ""):
				continue
			# Replace only the converted leg. Other phases may carry
			# constant current or impedance loads that must survive.
			for prefix in (*sources, "constant_current_", "constant_impedance_", "current_fraction_", "current_pf_"):
				converted.pop(prefix + phase, None)
			converted["base_power_" + phase] = player_power(value)
			converted["impedance_pf_" + phase] = "0.98"
			converted["power_pf_" + phase] = "0.90"
			converted["impedance_fraction_" + phase] = "0.7"
			converted["power_fraction_" + phase] = "0.3"
			if ob["object"] == "triplex_node":
				converted["object"] = "triplex_load"
		tree[key] = converted
	# Convert swing bus to a meter.
	for key in tree:
		if tree[key].get('bustype','').lower() == 'swing' and tree[key].get('object','') != 'meter':
			swingName = tree[key].get('name')
			regIndex = key
			tree[key]['object'] = 'meter'	
	# Search for the substation meter and attach a recorder there.
	for key in tree:
		if tree[key].get('bustype','').lower() == 'swing':
			swingName = tree[key].get('name')
	recOb = {"object": "recorder",
		"parent": swingName,
		"property": measurements,
		"file": "caliSub.csv",
		"interval": "3600"}
	outputRecorderKey = maxKey + 3
	tree[outputRecorderKey] = recOb
	feeder.adjustTime(tree, simLength, simLengthUnits, simStartDate['Date'].strftime("%Y-%m-%d %H:%M:%S"))
	# The calibration runs in a fresh directory. Supply feeder schedules,
	# weather and other player files without restoring old calibration data.
	attachments = feederJson.get('attachments') or {}
	support = {}
	for name, content in attachments.items():
		normalized = os.path.normpath(name)
		if normalized in ('caliSub.csv', 'caliSubCheck.csv') or re.fullmatch(r'subScada(?:Calibrated\d*)?\.player', normalized):
			continue
		support[name] = content
	# Run Gridlabd, calculate scaling constant.
	def runPowerflowIter(tree,scadaSubPower):
		'''Runs powerflow once, then iterates.'''
		# Run initial powerflow to get power.
		print("Starting calibration.")
		print("Goal of calibration: Error: %s, Iterations: <%s, trim: %s"%(calibrateError[0], calibrateError[1], trim))
		output = gridlabd.runInFilesystem(tree, attachments=support, keepFiles=True, workDir=pJoin(workDir,"gridlabD"))
		outRealPow = output["caliSub.csv"]["measured_real_power"][trim:simLength]
		def measuredKw(watts):
			# Compare real power across the same post-warmup samples on every pass.
			if len(watts) != len(scadaSubPower) or not np.isfinite(watts).all():
				raise ValueError("Substation real power must cover the full SCADA calibration period.")
			return sum(watts) / 1000
		lastFile = "subScada.player"
		nextFile = "subScadaCalibrated.player"
		targetKw = sum(scadaSubPower)
		measured = measuredKw(outRealPow)
		error = (measured - targetKw) / targetKw
		iteration = 1
		SCAL_CONST = 1.0
		outRealPowIter = outRealPow
		print("First error:", error)
		while abs(error)>calibrateError[0] and iteration<calibrateError[1]:
			# Run calibration and iterate up to 5 times.
			if measured == 0:
				raise ValueError("Cannot scale a feeder with zero total real power.")
			SCAL_CONST = targetKw / measured
			print("Calibrating & running again... Error: %s, Iteration: %s, SCAL_CONST: %s"%(str(round(abs(error*100),6)), str(iteration), round(SCAL_CONST,6)))
			newPlayData = []
			with open(pJoin(pJoin(workDir,"gridlabD"), lastFile), "r") as playerFile:
				for line in playerFile:
					(key,val) = line.split(',')
					newPlayData.append(str(key) + ',' + str(float(val)*SCAL_CONST) + "\n")
			with open(pJoin(pJoin(workDir,"gridlabD"), nextFile), "w") as playerFile:
				for row in newPlayData:
					playerFile.write(row)
			tree[playerKey]["file"] = nextFile
			tree[outputRecorderKey]["file"] = "caliSubCheck.csv"
			nextOutput = gridlabd.runInFilesystem(tree, attachments=support, keepFiles=True, workDir=pJoin(workDir,"gridlabD"))
			outRealPowIter = nextOutput["caliSubCheck.csv"]["measured_real_power"][trim:simLength]
			lastFile = nextFile
			nextFile = "subScadaCalibrated"+str(iteration)+".player"
			measured = measuredKw(outRealPowIter)
			error = (measured - targetKw) / targetKw
			iteration+=1
		if abs(error) > calibrateError[0]:
			raise ValueError(f"SCADA calibration did not converge after {iteration} runs. Substation energy error was {abs(error):.1%} (target {calibrateError[0]:.1%}).")
		print("Calibration done: Error: %s, Iteration: %s, SCAL_CONST: %s"%(str(round(abs(error*100),2)), str(iteration), round(SCAL_CONST,2)))
		return outRealPow, outRealPowIter, lastFile, iteration
	target = scadaSubPower[trim:simLength]
	if len(target) != simLength - trim or not target or sum(target) == 0:
		raise ValueError('SCADA readings must cover the calibration period with nonzero total power.')
	outRealPow, outRealPowIter, lastFile, iteration = runPowerflowIter(tree, target)
	caliPowVectors = [target, [float(element)/1000 for element in outRealPow], [float(element)/1000 for element in outRealPowIter]]
	labels = ["scadaSubPower","initialGuess","finalGuess"]
	colors = ['red','lightblue','blue']
	chartData = {"Title":"Substation Calibration Check (Iterated "+str(iteration)+"X)", "fileName":"caliCheckPlot", "colors":colors,"labels":labels, "timeZone":simStartDate.get('timeZone', 'feeder local time')}
	# Trimming vectors to make them all the same length as the smallest vector
	minCaliPowVecLen = min(len(caliPowVectors[0]), len(caliPowVectors[1]), len(caliPowVectors[2]))
	caliPowVectors[0] = caliPowVectors[0][:minCaliPowVecLen]
	caliPowVectors[1] = caliPowVectors[1][:minCaliPowVecLen]
	caliPowVectors[2] = caliPowVectors[2][:minCaliPowVecLen]
	print("Len:", len(caliPowVectors[0]), len(caliPowVectors[1]), len(caliPowVectors[2]))
	plotLine(workDir, caliPowVectors, chartData, simStartDate['Date'] + dt.timedelta(**{simLengthUnits: trim}), simLengthUnits)
	# Write the final output.
	with open(pJoin(pJoin(workDir,"gridlabD"),lastFile)) as f:
		playerString = f.read()
	with open(pJoin(workDir,"calibratedFeeder.omd"),"w") as outJson:
		feederJson["attachments"] = {**attachments, lastFile: playerString}
		feederJson["tree"] = tree
		json.dump(feederJson, outJson, indent=4)
	return

def readScadaSamples(scadaFile):
	"""Read the timestamp and power columns shared by SCADA uploads and calibration."""
	delimiter = '\t' if '\t' in scadaFile.readline() else ','
	scadaFile.seek(0)
	reader = csv.DictReader(scadaFile, delimiter=delimiter)
	if reader.fieldnames:
		reader.fieldnames = [name.lstrip('\ufeff').strip() for name in reader.fieldnames]
	samples = [(dt.datetime.strptime(row['timestamp'], '%m/%d/%Y %H:%M:%S'), float(row['power']))
		for row in reader]
	if not samples or not all(np.isfinite(power) for _, power in samples):
		raise ValueError('SCADA calibration requires finite power measurements.')
	return sorted(samples, key=lambda sample: sample[0])


def _processScadaData(workDir, scadaPath, simStartDate, simLengthUnits):
	"""Use the same chronological readings for the player and the calibration target."""
	with open(scadaPath, newline='') as scadaFile:
		samples = readScadaSamples(scadaFile)
	selected = [(stamp, power) for stamp, power in samples if stamp >= simStartDate['Date']]
	if not selected:
		raise ValueError('No SCADA readings at or after the simulation start.')
	maxPower = max(power for _, power in samples)
	if maxPower == 0:
		raise ValueError('Cannot normalize a SCADA profile with a zero peak.')
	zone = ' ' + simStartDate['timeZone'] if simStartDate.get('timeZone') else ''
	with open(pJoin(workDir, 'subScada.player'), 'w') as playFile:
		for stamp, power in selected:
			playFile.write(f"{stamp:%Y-%m-%d %H:%M:%S}{zone},{power / maxPower}\n")
	return [power for _, power in selected]


def attachVolts(workDir, feederPath, voltVectorA, voltVectorB, voltVectorC, simStartDate, simLength, simLengthUnits):
	'''read voltage vectors of 3 different phases, run gridlabd, and attach output to the feeder.'''
	try:
		# GridLAB-D records hourly for day-based runs. Keep the entire
		# supplied history for later reuse, including leap-day readings.
		step = 'hours' if simLengthUnits == 'days' else simLengthUnits
		interval = dt.timedelta(**{step: 1})
		required = dt.timedelta(**{simLengthUnits: simLength}) / interval
		count = len(voltVectorA)
		if count < required or len(voltVectorB) != count or len(voltVectorC) != count:
			raise ValueError("Each voltage phase must cover the same simulation interval.")
		firstDateTime = simStartDate['Date']
		timeStamp = [firstDateTime + i * interval for i in range(count)]
		players = {}
		zone = ' ' + simStartDate['timeZone'] if simStartDate.get('timeZone') else ''
		for phase, vector in zip('ABC', (voltVectorA, voltVectorB, voltVectorC)):
			lines = []
			for timestamp, value in zip(timeStamp, vector):
				# Historical callers supply signed real components. A balanced B or C phasor
				# has real part -V/2 and imaginary part ±sqrt(3)*V/2.
				real = float(value)
				imag = 0 if phase == 'A' else real * (math.sqrt(3) if phase == 'B' else -math.sqrt(3))
				voltage = f'{real:.2f}{imag:+.7g}j'
				lines.append(f"{timestamp:%Y-%m-%d %H:%M:%S}{zone},{voltage}\n")
			players[f"phase{phase}Voltage.player"] = ''.join(lines)
		with open(feederPath, "r") as jsonIn:
			feederJson = json.load(jsonIn)
			tree = feederJson.get("tree", {})
		# Find swingNode name.
		for key in tree:
			if tree[key].get('bustype','').lower() == 'swing':
				swingName = tree[key].get('name')
		# A new voltage upload supersedes the previous three files, both
		# when GridLAB-D writes the attachments and when saving the OMD.
		feederJson['attachments'] = {**(feederJson.get('attachments') or {}), **players}
		if not any(obj.get('omftype') == 'class player' for obj in tree.values()):
			feeder.insert(tree, {'omftype':'class player','argument':'{double value;}'})
		for phase in 'ABC':
			filename = f"phase{phase}Voltage.player"
			prop = f"voltage_{phase}"
			for key, obj in list(tree.items()):
				if obj.get('object') == 'player' and obj.get('file') == filename and obj.get('property') == prop:
					del tree[key]
			feeder.insert(tree, {'object':'player', 'property':prop, 'file':filename, 'loop':'0', 'parent':swingName})
		feeder.adjustTime(tree, simLength, simLengthUnits, firstDateTime.strftime("%Y-%m-%d %H:%M:%S"))
		result = gridlabd.runInFilesystem(tree, attachments=feederJson['attachments'], keepFiles=True, workDir=pJoin(workDir,"gridlabD"))
		if any(marker in result.get('stderr', '') for marker in ('ERROR', 'FATAL', 'Traceback')):
			return "", False
		with open(pJoin(workDir,"calibratedFeeder.omd"),"w") as outJson:
			feederJson["tree"] = tree
			json.dump(feederJson, outJson, indent=4)
		return pJoin(workDir,"calibratedFeeder.omd"), True
	except:
		print("Failed to run gridlabD with voltage players.")
		return "", False

def plotLine(workDir, powerVec, chartData, startTime, simLengthUnits):
	''' Plots vector data with given plotname to filename.png.
		Chartdata accepts: title, timezone, y label, legend labels&colors.'''
	plt.style.use('fivethirtyeight')
	plt.figure("Power")
	plt.title(chartData['Title'], fontsize=12)
	plt.xlabel("Time "+"("+chartData.get('timeZone','')+")")
	plt.ylabel(chartData.get('yAxis','Real Power (kW)'))
	if isinstance(chartData['labels'], list): timeLength = len(powerVec[0])
	else: timeLength = len(powerVec)
	if simLengthUnits == 'hours': x = np.array([(startTime+dt.timedelta(hours=i)) for i in range(timeLength)])
	elif simLengthUnits == 'minutes': x = np.array([(startTime+dt.timedelta(minutes=i)) for i in range(timeLength)])
	elif simLengthUnits == 'days': x = np.array([(startTime+dt.timedelta(days=i)) for i in range(timeLength)])
	if isinstance(chartData['labels'], list):
		for i in range(len(powerVec)):
			colors = chartData.get("colors","['red','black','green']")
			pws = plt.plot(x, powerVec[i], colors[i], label=str(chartData["labels"][i]))
		plt.legend(loc=1,prop={'size':6})
	else:
		if chartData.get('labels','') != "":
			pws = plt.plot(x, powerVec, label=str(chartData["labels"]))
			plt.legend(loc=1,prop={'size':6})
		else: pws = plt.plot(x, powerVec)
	# Add boundaries.
	if chartData.get('boundaries','') != "":
		for i in range(len(chartData['boundaries'])):
			boundary = np.array([float(chartData['boundaries'][i]) for times in range(timeLength)])
			pws = plt.plot(x, boundary,'r--')
	# Set axis text sizes.
	plt.tick_params(axis='both', which='major', labelsize=8)
	plt.tick_params(axis='x', which='minor', labelsize=5)
	plt.gcf().autofmt_xdate()
	plt.tight_layout()
	plt.margins(x=0.1,y=0.2)
	# Save and close plot.
	plt.savefig(pJoin(workDir,chartData['fileName']+".png"))
	plt.close()

def _tests():
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	print("Beginning to test calibrate.py")
	workDir = tempfile.mkdtemp()
	try: os.mkdir(pJoin(workDir,"gridlabD"))
	except: pass	
	print("Currently working in: ", workDir)
	scadaPath = pJoin(omf.omfDir, "static", "examples", "scada", "frank-meter-2011-tab-delimited.csv")
	feederPath = pJoin(omf.omfDir, "static", "publicFeeders","ABEC Frank pre calib.omd")
	simDate = dt.datetime.strptime("4/13/2011 09:00:00", "%m/%d/%Y %H:%M:%S") # Spring peak.
	simStartDate = {"Date":simDate,"timeZone":"PST"}
	simLength = 24
	simLengthUnits = 'hours'
	error, trim = (0.05, 5), 1
	print("Simulation Date:", simStartDate['Date'], "for", str(simLength), "hours.")
	voltVectorA = [random.uniform(7380,7620) for x in range(0,8760)]
	voltVectorC = [-random.uniform(3699,3780) for x in range(0, 8760)]
	voltVectorB = [-random.uniform(3699,3795) for x in range(0, 8760)]
	print("Running gridlabD with voltage players.")
	voltFeederPath, outcome = attachVolts(workDir, feederPath, voltVectorA, voltVectorB, voltVectorC, simStartDate, simLength, simLengthUnits)
	print(os.system("gridlabd --version"))
	#try:
	#	assert None == omfCalibrate(workDir, voltFeederPath, scadaPath, simStartDate, simLength, simLengthUnits, "FBS", error, trim), "feeder calibration failed"
	#	print("\n  Success! Ran calibrate with voltage players!")
	#except:
	#	print("Failed to run calibrate with voltage players. Running only calibrate now.")
	#	assert None == omfCalibrate(workDir, feederPath, scadaPath, simStartDate, simLength, simLengthUnits, "FBS", error, trim), "feeder calibration failed"
	#	print("\n  Success! Ran calibrate!")

if __name__ == '__main__':
	_tests()
