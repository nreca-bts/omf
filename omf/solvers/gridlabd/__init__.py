"""
Locate, install, run, and parse GridLAB-D simulations for OMF distribution-model
analyses.
"""

import sys, os, subprocess, platform, re, datetime, shutil, traceback, math, time, tempfile, json, csv
import importlib.metadata
from os.path import join as pJoin
from pathlib import Path
from copy import deepcopy

# OMF imports.
import omf
from omf.solvers.gridlabd import feeder

_GRIDLABD_AUTO_INSTALL_ENV = "OMF_GRIDLABD_AUTO_INSTALL"
_GRIDLABD_ENV = "OMF_GRIDLABD"
_PACKAGE_RUNNER = pJoin(os.path.dirname(os.path.abspath(__file__)), "packageRunner.py")
_gridlabd_install_checked = False
_logged_commands = set()

def _gridlabd_on_path():
	"""
	Internal helper for gridlabd on path processing.
	"""
	return shutil.which("gridlabd") is not None

def _packageVersion():
	''' The version of the installed gridlabd Python package, or None. Only versions 6 and later have the library interface that
	packageRunner uses; PyPI's 1.0 pre-releases do not. This reads the package's metadata and does not import it. '''
	try:
		version = importlib.metadata.version("gridlabd")
	except importlib.metadata.PackageNotFoundError:
		return None
	major = version.split(".")[0]
	return version if major.isdigit() and int(major) >= 6 else None

def gridlabdCommand():
	''' Return (command, description): the arguments that start GridLAB-D, to which a run adds its own, and a description of that
	GridLAB-D for logs. The first of these that applies chooses it:
	1. The OMF_GRIDLABD environment variable: "pip" for the gridlabd Python package, or else a gridlabd executable's path or name.
	2. A gridlabd executable on PATH, such as the GridLAB-D 4.0 that OMF's bundled installers provide. Every existing install runs
	   this one, so installing the Python package later, on purpose or as another package's dependency, changes no results.
	3. The gridlabd Python package (GridLAB-D 6), through packageRunner, for an install with no gridlabd command.
	4. "gridlabd", which fails with an error that names it. '''
	choice = os.environ.get(_GRIDLABD_ENV, "").strip()
	if choice.lower() == "pip":
		version = _packageVersion()
		if not version:
			raise RuntimeError(f"{_GRIDLABD_ENV} is pip, but the gridlabd Python package, version 6 or later, is not installed. "
				"Install it with: python -m pip install 'gridlabd>=6'")
		return [sys.executable, _PACKAGE_RUNNER], f"GridLAB-D {version} (gridlabd Python package)"
	if choice:
		return [choice], f"{choice} (from {_GRIDLABD_ENV})"
	found = shutil.which("gridlabd")
	if found:
		return ["gridlabd"], found
	version = _packageVersion()
	if version:
		return [sys.executable, _PACKAGE_RUNNER], f"GridLAB-D {version} (gridlabd Python package)"
	return ["gridlabd"], "gridlabd (not found)"

def gridlabdVersion():
	''' The first line that the GridLAB-D gridlabdCommand chooses prints for --version, such as "GridLAB-D 4.0.0-0 (:0) 64-bit
	LINUX RELEASE", or the error. This starts GridLAB-D once. '''
	try:
		command, _ = gridlabdCommand()
		result = subprocess.run(command + ["--version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
		return result.stdout.strip().splitlines()[0] if result.stdout.strip() else f"exit status {result.returncode}"
	except Exception as error:
		return f"{type(error).__name__}: {error}"

def _run_gridlabd_installer(command):
	"""
	Internal helper for run gridlabd installer processing.
	"""
	try:
		return subprocess.call(command) == 0
	except Exception as err:
		print("Unable to run bundled GridLAB-D installer:", err)
		return False

def _linux_distro_text():
	"""
	Internal helper for linux distro text processing.
	"""
	try:
		with open("/etc/os-release") as os_release:
			return os_release.read().lower()
	except OSError:
		return ""

def _install_gridlabd_if_missing():
	'''Best-effort GridLAB-D install for platforms with bundled installers.'''
	global _gridlabd_install_checked
	if _gridlabd_install_checked:
		return
	_gridlabd_install_checked = True
	if os.environ.get(_GRIDLABD_AUTO_INSTALL_ENV, "1").lower() in ("0", "false", "no"):
		return
	# An explicit choice or the Python package needs no system install.
	if _gridlabd_on_path() or os.environ.get(_GRIDLABD_ENV, "").strip() or _packageVersion():
		return
	installers = pJoin(os.path.dirname(__file__), "..", "..", "deployment", "installers")
	system = platform.system()
	print("GridLAB-D was not found on PATH; attempting bundled GridLAB-D install.")
	if system == "Windows":
		installer = pJoin(installers, "gridlabd-4.0_RC1.exe")
		if not os.path.exists(installer):
			print("Bundled GridLAB-D installer not found:", installer)
			return
		_run_gridlabd_installer([installer, "/silent"])
	elif system == "Darwin":
		dmg = pJoin(installers, "gridlabd-4.0_RC1.dmg")
		if not os.path.exists(dmg):
			print("Bundled GridLAB-D installer not found:", dmg)
			return
		volume = "/Volumes/GridLAB-D 4.0.0"
		if _run_gridlabd_installer(["sudo", "hdiutil", "attach", dmg]):
			try:
				_run_gridlabd_installer(["sudo", "installer", "-package", pJoin(volume, "gridlabd.mpkg"), "-target", "/"])
			finally:
				_run_gridlabd_installer(["sudo", "hdiutil", "detach", volume])
	elif system == "Linux":
		rpm = pJoin(installers, "gridlabd-4.0.0-1.el6.x86_64.rpm")
		if not os.path.exists(rpm):
			print("Bundled GridLAB-D installer not found:", rpm)
			return
		if "ubuntu" in _linux_distro_text():
			_run_gridlabd_installer(["sudo", "apt-get", "-y", "update"])
			_run_gridlabd_installer(["sudo", "apt-get", "-y", "install", "alien"])
			_run_gridlabd_installer(["sudo", "alien", "-i", rpm])
			_run_gridlabd_installer(["sudo", "apt-get", "-y", "install", "-f"])
		else:
			_run_gridlabd_installer(["sudo", "rpm", "-Uvh", rpm])
	if not _gridlabd_on_path():
		print("GridLAB-D install did not add `gridlabd` to PATH.")

_install_gridlabd_if_missing()

def checkStatus(modelDir):
	'''Reads a current gridlabD simulation time from stdErr.txt,
	compares it to the total input simulation time and outputs a
	percent complete as 'floatPercentageStatus'.  
	'''
	# TODO: Work with all feeders; take average of all feeders
	# currently gridlabD does 1 feeder at a time (1 stderr available at at time.)
		# Resources decision: Can we afford to push each feeder to a separate process??
	def getFloatPercentage(workDir, endDate, simLength, simLengthUnits):	
		try:
			gridlabDTime = ''
			with open(pJoin(workDir, 'stderr.txt'),'r') as stderrFile:
				gridlabDTime = stderrFile.read().strip()
			gridlabDTest = gridlabDTime.split('\r')
			gridlabDTest = gridlabDTest[len(gridlabDTest)-1]
			gridlabDTimeFormatted = gridlabDTest.split('Processing ')[1].split('PST...')[0].lstrip().rstrip()
			gridlabDTimeFormatted = datetime.datetime.strptime(gridlabDTimeFormatted, '%Y-%m-%d %H:%M:%S')
			print("\n   gridlabDTime=", gridlabDTimeFormatted)
			difference = (endDate - gridlabDTimeFormatted)
			print("\n   difference=", difference)
			if simLengthUnits == 'hours':
				floatPercentageStatus = -1 * difference.total_seconds()/3600/simLength + 1.0
			elif simLengthUnits == 'days':
				floatPercentageStatus = -1 * difference.total_seconds()/86400/simLength + 1.0
			elif simLengthUnits == 'minutes':
				floatPercentageStatus = -1 * difference.total_seconds()/60/simLength + 1.0
		except:
			print("\n   No std error file, passing.")
			floatPercentageStatus = 0.0
			pass
		return floatPercentageStatus
	def checkstdOutExists(workDir):
		try:
			with open(pJoin(workDir, 'stdout.txt'),'r') as stdOutFile:
				stdOutExists = stdOutFile.read().strip()
			if stdOutExists != "":
				return True
			else:
				return False
		except:
			return False
	def convertSimLengthToEndDate(simStartDate, simLength, simLengthUnits):
		startDate = datetime.datetime.strptime(simStartDate, '%Y-%m-%d')
		if simLengthUnits == "hours":
			endDate = startDate + datetime.timedelta(hours=float(simLength))
		elif simLengthUnits == "":
			endDate = startDate + datetime.timedelta(minutes=float(simLength))
		elif simLengthUnits == "days":
			endDate = startDate + datetime.timedelta(days=float(simLength))
		return endDate
	with open(pJoin(modelDir, "allInputData.json")) as f:
		inputDict = json.load(f)
	(simStartDate, simLength, simLengthUnits) = \
				[inputDict[x] for x in ('simStartDate', 'simLength', 'simLengthUnits')]
	startDate = datetime.datetime.strptime(simStartDate, '%Y-%m-%d')
	endDate = convertSimLengthToEndDate(simStartDate, simLength, simLengthUnits)
	print("\n   Simulation startDate=", startDate, ", endDate=", endDate)
	time.sleep(5) # It takes about 5 seconds to start
	# Reads stdErr output every second, stdErr sometimes doesn't end on the final 
	# time, so if stdOut exists, the gridlabD simulation for the feeder is complete.
	for key in sorted(inputDict, key=inputDict.get):
		if key.startswith("feederName"):
			feederDir, feederName = inputDict[key].split("___")
			workDir = pJoin(modelDir, feederName)
			print("\n   Computing progress for first feeder:", feederName)
			floatPercentageStatus = 0.0
			while floatPercentageStatus < 1.0:
				floatPercentageOld = floatPercentageStatus
				floatPercentageStatus = getFloatPercentage(workDir, endDate, simLength, simLengthUnits)
				if (floatPercentageOld == floatPercentageStatus) and (checkstdOutExists(workDir) == True):
					print('\n   The stdOut exists, so the gridlabD simulation is complete for feeder:', feederName)
					floatPercentageStatus = 1.0
					break
				print("\n   Current percent complete: ", floatPercentageStatus)
				time.sleep(1)

def _addGldToPath():
	''' Figure out what platform we're on and choose a suitable Gridlab binary.
	Returns full path to binary as result. '''
	# Do we have a version of GridlabD available?
	if 0 == subprocess.call(["gridlabd"], shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE):
		# There's a system-level install of Gridlab, so use it:
		return "gridlabd"
	else:
		# No system-level version of Gridlab available, so add ours to the path.
		_myDir = os.path.dirname(os.path.abspath(__file__))
		enviro = os.environ
		if sys.platform == 'win32' or sys.platform == 'cygwin':
			if platform.machine().endswith('64'):
				binary = _myDir + "\\win64\\gridlabd.exe"
				enviro['GRIDLABD'] = _myDir + "\\win64"
				enviro['GLPATH'] = _myDir + "\\win64\\"
			else:
				binary = _myDir + "\\win32\\gridlabd.exe"
				enviro['GRIDLABD'] = _myDir + "\\win32"
				enviro['GLPATH'] = _myDir + "\\win32\\"
			return binary
		elif sys.platform == 'darwin':
			# Implement me, maybe.
			pass
		elif sys.platform == 'linux2':
			binary = _myDir + "/linx64/gridlabd.bin"
			enviro['GRIDLABD'] = _myDir + "/linx64"
			enviro['GLPATH'] = _myDir + "/linx64"
			# Uncomment the following line if we ever get all the linux libraries bundled. Hard!
			# enviro['LD_LIBRARY_PATH'] = enviro['LD_LIBRARY_PATH'] + ':' + solverRoot + "/linx64"
			return binary
		else:
			# Platform not supported, so just return the standard binary and pray it works:
			return "gridlabd"

def runInFilesystem(feederTree, attachments=[], keepFiles=False, workDir=None, glmName=None, gldBinary=None, mac_check=False):
	''' Execute gridlab in the local filesystem. Return a nice dictionary of results. '''
	if sys.platform == 'darwin' and not mac_check:
		return runToCompletionForMacOS(feederTree, attachments=attachments, keepFiles=keepFiles, workDir=workDir, glmName=glmName, gldBinary=gldBinary)
	temporary = tempfile.TemporaryDirectory() if not workDir and not keepFiles else None
	ownedMarker = None
	pid = ''
	try:
		# Create a running directory and fill it, unless we've specified where we're running.
		if not workDir:
			workDir = temporary.name if temporary else tempfile.mkdtemp()
			print("gridlabD runInFilesystem with no specified workDir. Working in", workDir)
		# Need to zero out lat/lon data on copy because it frequently breaks Gridlab.
		localTree = deepcopy(feederTree)
		for key in localTree.keys():
			try:
				del localTree[key]["latitude"]
				del localTree[key]["longitude"]
			except:
				pass # No lat lons.
		# Reserve the directory before writing any input or truncating the previous logs.
		marker = Path(workDir, 'PID.txt')
		try:
			marker.touch(exist_ok=False)
		except FileExistsError:
			return {'stderr': 'ERROR: GridLAB-D is already running in this folder.'}
		ownedMarker = marker
		# Write attachments and glm.
		feeder.writeAttachments(workDir, attachments, localTree)
		glmString = feeder.sortedWrite(localTree)
		if not glmName:
			glmName = "main." + datetime.datetime.now().strftime('%Y-%m-%d-%H-%M-%S') + ".glm"
		with open(pJoin(workDir, glmName),'w') as glmFile:
			glmFile.write(glmString)
		# gldBinary, the path to a gridlabd executable, overrides the GridLAB-D that gridlabdCommand chooses.
		if gldBinary is None:
			command, description = gridlabdCommand()
		else:
			command, description = [str(gldBinary)], str(gldBinary)
		if description not in _logged_commands:
			_logged_commands.add(description)
			print("GridLAB-D runs use", description)
		# RUN GRIDLABD IN FILESYSTEM (EXPENSIVE!) 
		with open(pJoin(workDir,'stdout.txt'),'w') as stdout, open(pJoin(workDir,'stderr.txt'),'w') as stderr:
			# MAYBEFIX: turn standerr WARNINGS back on once we figure out how to supress the 500MB of lines gridlabd wants to write...
			proc = subprocess.Popen(command + ['-w', glmName], cwd=workDir, stdout=stdout, stderr=stderr)
			pid = str(proc.pid)
			marker.write_text(pid)
		returnCode = proc.wait()
		# Do not report old or partial recorder data after a failed solve.
		if returnCode:
			with open(pJoin(workDir, 'stderr.txt'), 'a') as errorLog:
				errorLog.write(f'\nERROR: GridLAB-D exited with status {returnCode}.\n')
			rawOut = {}
		else:
			rawOut = anaDataTree(workDir, lambda x: True)
		with open(pJoin(workDir,'stderr.txt'),'r') as stderrFile:
			rawOut['stderr'] = stderrFile.read().strip()
		with open(pJoin(workDir,'stdout.txt'),'r') as stdoutFile:
			rawOut['stdout'] = stdoutFile.read().strip()
		return rawOut
	except:
		trace = traceback.format_exc()
		with open(pJoin(workDir, "stderr.txt"), "a+") as stderrFile:
			stderrFile.write(trace)
		return {"stderr":trace}
	finally:
		# Keep a replacement marker if this run was cancelled and another started.
		if ownedMarker is not None:
			try:
				if ownedMarker.read_text() == pid:
					ownedMarker.unlink()
			except FileNotFoundError:
				pass
		if temporary:
			temporary.cleanup()

def _strClean(x):
	''' Helper function that translates csv values to reasonable floats (or header values to strings). '''
	if x == 'OPEN':
		return 1.0
	elif x == 'CLOSED':
		return 0.0
	# Look for strings of the type '+32.0+68.32d':
	elif x == '-1.#IND':
		return 0.0
	# GridLAB-D's d suffix denotes magnitude and angle in degrees.
	polar = re.fullmatch(r'([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)[+-](?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?d', x)
	if polar:
		return abs(float(polar.group(1)))
	elif re.findall(r'^([+-]?\d+\.?\d*e?[+-]?\d*)$',x) != []:
		matches = re.findall(r'([+-]?\d+\.?\d*e?[+-]?\d*)',x)
		if len(matches)==0:
			return 0.0
		else:
			try: return float(matches[0])
			except: return 0.0 # Hack for crazy WTF occasional Gridlab output.
	else:
		return x

def runToCompletionForMacOS(feederTree, attachments=[], keepFiles=False, workDir=None, glmName=None, gldBinary=None):
	#TODO: port repeated running code from Kevin in here.
	"""
	Run the to completion for mac os workflow and return its results.
	"""
	MAX_ERROR_RUN = 12
	for i in range(MAX_ERROR_RUN):
		gridlabOut = runInFilesystem(
			feederTree, attachments=attachments, keepFiles=keepFiles, workDir=workDir, 
			glmName=glmName, gldBinary=gldBinary, mac_check=True)
		if 'error when setting parent' not in gridlabOut.get('stderr','OOPS'):
			break
	return gridlabOut

def swingPower(data, part='real'):
	"""Positive imports at the SWING end of a link, including its losses."""
	if 'sum(power_out.real)' in data:
		return [-value for value in data[f'sum(power_out.{part})']]
	return data[f'sum(power_in.{part})']


def inverterWatts(data):
	"""Split-phase four-quadrant inverters can supply power with all three phase fields zero."""
	if 'VA_Out.real' in data:
		return data['VA_Out.real']
	return list(map(sum, zip(*(data[f'power_{p}.real'] for p in 'ABC'))))


def meterVoltageStdDev(data):
	"""Return the spread on a 120 V base. GridLAB-D writes NaN for a single meter."""
	return [0.0 if low == high and math.isnan(float(dev)) else dev / 2 for low, high, dev in zip(
		data['min(voltage_12.mag)'], data['max(voltage_12.mag)'], data['std(voltage_12.mag)'])]


def csvToArray(fileName):
	''' Take a Gridlab-export csv filename, return a list of timeseries vectors.'''
	with open(fileName, newline='') as openfile:
		# GridLAB-D writes eight metadata lines before the column names.
		for _ in range(8):
			next(openfile, None)
		rows = (row for row in csv.reader(openfile) if row and any(field.strip() for field in row))
		header = next(rows, None)
		if header is None:
			return []
		# Group recorder columns are object names. Coercing "01" and "1" to
		# the same float would overwrite a series when we transpose the rows.
		return [header] + [list(map(_strClean, row)) for row in rows]

def _seriesTranspose(theArray):
	''' Transpose every matrix that's a value in a dictionary. Yikes. '''
	return {i[0]:list(i)[1:] for i in zip(*theArray)}

def anaDataTree(studyPath, fileNameTest):
	''' Take a study and put all its data into a nested object {fileName:{metricName:[...]}} '''
	data = {}
	csvFiles = os.listdir(studyPath)
	for cName in csvFiles:
		if fileNameTest(cName) and cName.endswith('.csv'):
			arr = csvToArray(pJoin(studyPath, cName))
			data[cName] = _seriesTranspose(arr)
	return data

def _tests():
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	print("GridLAB-D we're using:", gridlabdCommand()[1], "-", gridlabdVersion())
	print("Testing string cleaning.")
	strTestCases = [
		("+954.877", 954.877),
		("+2.18351e+006", 2183510.0),
		("+7244.99+1.20333e-005d", 7244.99),
		# ("+7244.99+120d", 7245.98372204), # Fails due to float rounding but should pass.
		("+3.76184", 3.76184),
		("1", 1.0),
		("-32.4", -32.4),
		("+7200+0d", 7200.0),
		("+175020+003133", 0.0)
	]
	for (string, result) in strTestCases:
		assert _strClean(string) == result, "A _strClean operation failed on: " + string
	# Get a test feeder and test climate.
	print("Testing GridlabD solver.")
	with open(pJoin(omf.omfDir,"static","publicFeeders","Simple Market System.omd"),"r") as feederFile:
		feederJson = json.load(feederFile)
	with open(pJoin(omf.omfDir,"data","Climate","AL-HUNTSVILLE.tmy2"),"r") as climateFile:
		tmyStr = climateFile.read()
	# Add climate in.
	feederJson["attachments"]["climate.tmy2"] = tmyStr
	dump_name = 'voltDump.csv'
	feeder.insert(feederJson['tree'], {'object': 'voltdump', 'filename': dump_name})
	with tempfile.TemporaryDirectory(prefix='omf-gridlabd-') as work_dir:
		testStudy = runInFilesystem(feederJson['tree'], feederJson['attachments'], workDir=work_dir)
		voltage_dump = pJoin(work_dir, dump_name)
		if not os.path.isfile(voltage_dump):
			raise RuntimeError('GridLAB-D did not produce a voltage dump.\n' + testStudy.get('stderr', ''))
		with open(voltage_dump, newline='') as voltages:
			if not any(row and row[0] == 'n650' for row in csv.reader(voltages)):
				raise RuntimeError('GridLAB-D did not report voltage at the feeder source node n650.')
	print("GridlabD standard error:", testStudy['stderr'])
	print("GridlabD standard output:", testStudy['stdout'])

if __name__ == '__main__':
	_tests()
