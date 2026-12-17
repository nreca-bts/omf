"""
Provide shared lifecycle, metadata, rendering, process, and filesystem helpers used by
OMF model modules.
"""

import json, os, tempfile, webbrowser, math, shutil, datetime, multiprocessing, traceback, hashlib, re, pathlib
from os.path import join as pJoin
from os.path import split as pSplit
from functools import wraps
from jinja2 import Environment, FileSystemLoader
from markupsafe import Markup
import pandas as pd
import omf.models
from omf import web

# Locational variables so we don't have to rely on OMF being in the system path.
_myDir = os.path.dirname(os.path.abspath(__file__))
# Model pages can import shared macros, such as the file chooser, from omf/templates. Every value a page inserts is
# HTML-escaped, so a page marks HTML that its model builds on purpose with |safe.
_modelTemplateEnvironment = Environment(loader=FileSystemLoader(pJoin(_myDir, '..', 'templates')), autoescape=True)
_omfDir = os.path.dirname(_myDir)

def metadata(fileUnderObject):
	''' Get the model name and template for a given model from its filename and associated .html file.
	The argument fileUnderObject should always be __file__.'''
	fileName = os.path.basename(fileUnderObject)
	modelName = fileName[0:fileName.rfind('.')]
	with open(pJoin(_myDir, modelName+".html"), encoding='utf-8') as f:
		template = _modelTemplateEnvironment.from_string(f.read()) #HTML Template for showing output.
	return modelName, template

# Object types that appear in only one engine's feeders. Feeders imported from OpenDSS also carry syntax 'DSS'.
_GRIDLABD_ONLY_OBJECTS = frozenset(['node', 'overhead_line', 'underground_line', 'triplex_meter', 'triplex_node', 'triplex_line', 'triplex_load', 'meter', 'house', 'climate', 'overhead_line_conductor', 'line_configuration', 'transformer_configuration', 'regulator_configuration'])
_OPENDSS_ONLY_OBJECTS = frozenset(['vsource', 'linecode', 'loadshape', 'bus', 'energymeter', 'monitor', 'linegeometry', 'wiredata', 'xfmrcode', 'pvsystem', 'storage', 'generator', 'capcontrol', 'regcontrol'])

def feederFormat(omd):
	''' Return the engine a feeder (a loaded .omd dict) was built for: 'OpenDSS', 'GridLAB-D', or None when unclear. '''
	if omd.get('syntax') == 'DSS':
		return 'OpenDSS'
	gridlabd, opendss = False, False
	for obj in omd.get('tree', {}).values():
		if not isinstance(obj, dict):
			continue
		if obj.get('object') in _GRIDLABD_ONLY_OBJECTS or 'clock' in obj or 'module' in obj:
			gridlabd = True
		if obj.get('object') in _OPENDSS_ONLY_OBJECTS or '!CMD' in obj or 'bus1' in obj:
			opendss = True
	if gridlabd != opendss:
		return 'GridLAB-D' if gridlabd else 'OpenDSS'
	return None

def selectedFeederName(modelDir, inputs, excluded=()):
	"""Use the feeder named by the editor. Older studies may have a single unnamed input."""
	feeders = [p.stem for p in pathlib.Path(modelDir).glob('*.omd') if p.name not in excluded and p.is_file()]
	name = inputs.get('feederName1')
	if name not in feeders:
		if len(feeders) != 1:
			raise ValueError('Select an input feeder for this study.')
		name = feeders[0]
		inputs['feederName1'] = name
	return name


def checkFeederEngine(modelDir, modelType, selected=None):
	''' Raise a clear error when a feeder in modelDir is in a format the model does not take.
	Models declare their engine with a module-level feederEngine, and a model that converts feeders from other engines lists the formats
	it takes in feederFormats; feeders of unclear format are allowed. '''
	model = omf.models.get_model(modelType)
	engine = getattr(model, 'feederEngine', None)
	# A comparison validates each feeder inside its own run so one failure leaves the others usable.
	if engine is None or getattr(model, 'checksFeedersIndividually', False):
		return
	formats = getattr(model, 'feederFormats', [engine])
	files = sorted(p.name for p in pathlib.Path(modelDir).glob('*.omd') if p.is_file())
	selectedFile = f'{selected}.omd'
	if selected is not None and selectedFile in files:
		files = [selectedFile]
	for fileName in files:
		try:
			with open(pJoin(modelDir, fileName)) as f:
				omd = json.load(f)
		except (OSError, ValueError):
			continue
		found = feederFormat(omd)
		if found is not None and found not in formats:
			taken = ' or '.join(formats)
			takes = f'runs {engine}' if engine in formats else f'takes {taken} feeders'
			raise Exception(f'The feeder "{fileName[:-4]}" is in {found} format, but the {modelType} model {takes}. Choose a {taken} feeder, or import this circuit in {taken} format.')

def _saveRunInputs(path, inputs):
	''' Serialize before truncating the locked file. A model can change its inputs during work(). '''
	data = json.dumps(inputs, indent=4)
	with web.locked_open(path, 'w') as f:
		f.write(data)
		f.flush()

def heavyProcessing(modelDir, test_mode=False):
	''' Wrapper to handle model running safely and uniformly. '''
	modelPath = pathlib.Path(modelDir)
	inputPath = modelPath / 'allInputData.json'
	outputPath = modelPath / 'allOutputData.json'
	errorPath = modelPath / 'stderr.txt'
	inputDict = None
	try:
		# Start a timer.
		startTime = datetime.datetime.now()
		# Get the inputs.
		with web.locked_open(inputPath) as f:
			inputDict = json.load(f)
		if not isinstance(inputDict, dict):
			raise ValueError('allInputData.json must contain a JSON object.')
		outputPath.unlink(missing_ok=True)
		errorPath.unlink(missing_ok=True)
		inputDict.pop('stderr', None)
		inputDict.pop('runTime', None)
		# Place run start time.
		inputDict['runStartTime'] = startTime.isoformat()
		model = omf.models.get_model(inputDict.get('modelType'))
		if model is None:
			raise ValueError('Unknown model type.')
		# Estimate runtime if possible.
		try:
			inputDict['runtimeEst_min'] = model.runtimeEstimate(modelDir)
		except:
			pass
		_saveRunInputs(inputPath, inputDict)
		# Stop early with a clear message if a feeder here was built for the other simulation engine.
		checkFeederEngine(modelDir, inputDict['modelType'], inputDict.get('feederName1'))
		outData = model.work(modelDir, inputDict)
		# No errors, so update the runTime in the input file.
		endTime = datetime.datetime.now()
		inputDict["runTime"] = str(datetime.timedelta(seconds=int((endTime - startTime).total_seconds())))
		# Always hash the module and template that produced the results.
		modelType = model.modelName
		# Record the model version with the results.
		with open(pJoin(_myDir, modelType+".html"), encoding='utf-8') as f:
			htmlFile = f.read()
		currentHtmlHash = hashlib.sha256(htmlFile.encode('utf-8')).hexdigest()
		with open(pJoin(_myDir, modelType+".py"), encoding='utf-8') as f:
			pythonFile = f.read()
		currentPythonHash = hashlib.sha256(pythonFile.encode('utf-8')).hexdigest()
		outData['htmlHash'] = currentHtmlHash
		outData['pythonHash'] = currentPythonHash
		outData['oldVersion'] = False
		# Raw input/output file names.
		outData['fileNames'] = [name for name in os.listdir(modelDir) if name not in ('PPID.txt', 'PID.txt')]
		outData['fileNames'].append('allOutputData.json')
		# The output file is also the finished flag. Publish it only after both files are complete.
		temp = tempfile.NamedTemporaryFile('w', dir=modelDir, delete=False)
		try:
			with temp:
				json.dump(outData, temp, indent=4)
			_saveRunInputs(inputPath, inputDict)
			os.replace(temp.name, outputPath)
		finally:
			pathlib.Path(temp.name).unlink(missing_ok=True)
	except Exception:
		if test_mode:
			raise
		thisErr = traceback.format_exc()
		print('ERROR IN MODEL', modelDir, thisErr)
		with web.locked_open(errorPath, 'w') as errorFile:
			errorFile.write(thisErr)
		if isinstance(inputDict, dict):
			# Keep the last readable inputs even if work() left an unserializable value in memory.
			with web.locked_open(inputPath) as f:
				savedInputs = json.load(f)
			savedInputs['stderr'] = thisErr
			_saveRunInputs(inputPath, savedInputs)
	finally:
		(modelPath / 'PPID.txt').unlink(missing_ok=True)

def _runBackground(modelDir, ready, target, kwargs):
	"""Let the parent close the PID file before the worker can remove it."""
	with ready:
		if not ready.poll(180):
			return
		ready.recv_bytes()
	target(modelDir, **kwargs)


def _workerContext():
	"""Start fresh on Flask's development server to avoid forking OpenDSS from a request thread."""
	if web.has_request_context() and 'werkzeug.socket' in web.request.environ:
		return multiprocessing.get_context('spawn')
	return multiprocessing.get_context()


def run(modelDir):
	''' Run the model in a separate process. web.py calls this to run the model.
	This function will return fast, but results take a while to hit the file system.'''
	return _startBackground(modelDir, heavyProcessing)


def _startBackground(modelDir, target, **kwargs):
	"""Publish the worker marker before allowing any model to start or finish."""
	ctx = _workerContext()
	# A spawned worker can start after run() returns and the parent has released
	# an Event's named semaphore. A pipe keeps the start signal queued for it.
	ready, signal = ctx.Pipe(duplex=False)
	with ready, signal:
		backProc = ctx.Process(target=_runBackground, args=(modelDir, ready, target, kwargs))
		backProc.start()
		marker = pathlib.Path(modelDir, 'PPID.txt')
		owned = False
		try:
			with web.locked_open(marker, "x") as pPidFile:
				owned = True
				pPidFile.write(str(backProc.pid))
			signal.send_bytes(b'')
		except BaseException:
			backProc.terminate()
			backProc.join()
			if owned:
				marker.unlink(missing_ok=True)
			raise
	print("SENT TO BACKGROUND", modelDir)
	return backProc

def runForeground(modelDir):
	''' Run all model work immediately in the same thread. '''
	with web.locked_open(pJoin(modelDir, "PPID.txt"),"w+") as pPidFile:
		# A negative PID marks a foreground run: the web app checks that this process is alive but never signals it.
		pPidFile.write(str(-os.getpid()))
	print("FOREGROUND RUNNING", modelDir)
	heavyProcessing(modelDir)

def _renderBlock(source, **context):
	''' Render a block of HTML that renderTemplate passes to every model page, escaping its values, and mark the result safe
	so the page inserts it as HTML. '''
	return Markup(_modelTemplateEnvironment.from_string(source).render(**context))

def renderTemplate(modelDir, absolutePaths=False, datastoreNames={}):
	''' Render the model template to an HTML string.
	By default render a blank one for new input.
	If modelDir is valid, render results post-model-run.
	If absolutePaths, the HTML can be opened without a server. '''
	try:
		with web.locked_open(pJoin(modelDir, 'allInputData.json')) as f:
			inJson = json.load(f)
		modelPath, modelName = pSplit(modelDir)
		deepPath, modelOwner = pSplit(modelPath)
		inJson["modelName"] = modelName
		inJson["user"] = modelOwner
		model = omf.models.get_model(inJson.get("modelType"))
		if model is None:
			raise ValueError('Unknown model type.')
		modelType, template = model.modelName, model.template
		allInputData = json.dumps(inJson)
		# Get hashes for model python and html files 
		with open(pJoin(_myDir, modelType+".html"), encoding='utf-8') as f:
			htmlFile = f.read()
		currentHtmlHash = hashlib.sha256(htmlFile.encode('utf-8')).hexdigest()
		with open(pJoin(_myDir, modelType+".py"), encoding='utf-8') as f:
			pythonFile = f.read()
		currentPythonHash = hashlib.sha256(pythonFile.encode('utf-8')).hexdigest()
	except IOError:
		allInputData = None
		inJson = None
	# Read the output once. During worker startup the old result can still
	# exist alongside a new set of inputs. Never put that result on the page.
	modelStatus = getStatus(modelDir)
	allOutputData = outJson = None
	runError = inJson.get('stderr', '')
	if modelStatus == 'finished':
		try:
			with web.locked_open(pJoin(modelDir, 'allOutputData.json')) as f:
				allOutputData = f.read()
			outJson = json.loads(allOutputData)
			if not isinstance(outJson, dict):
				raise ValueError('Expected a result object.')
		except (OSError, ValueError):
			# Preserve the old file for inspection and let the owner rerun the study.
			allOutputData = outJson = None
			modelStatus = 'stopped'
			runError = 'Saved results could not be read. Check the saved inputs and run the model again.'
		else:
			outJson.setdefault('htmlHash', currentHtmlHash)
			outJson.setdefault('pythonHash', currentPythonHash)
			outJson['oldVersion'] = (outJson['htmlHash'] != currentHtmlHash or outJson['pythonHash'] != currentPythonHash)
	if absolutePaths:
		# Parent of current folder.
		pathPrefix = _omfDir
	else:
		pathPrefix = ""
	# Generate standard raw output files.
	rawFilesTemplate = '''
		<p class="reportTitle">Raw Input and Output Files</p>
		<div id="rawOutput" class="content" style="margin-top:0px">
			{% for name in allOutputDataDict['fileNames'] if name not in ('PPID.txt', 'PID.txt') %}
				{% if loop.index > 1 %}&mdash; {% endif %}<a href="/downloadModelData/{{allInputDataDict['user']|urlencode}}/{{allInputDataDict['modelName']|urlencode}}/{{name|urlencode}}">{{name}}</a>
			{% endfor %}
		</div>
	'''
	rawOutputFiles = _renderBlock(rawFilesTemplate, allOutputDataDict=outJson, allInputDataDict=inJson)
	# Generate standard model buttons.
	omfModelButtonsTemplate = '''
		<div class="wideInput" style="text-align:right">
		{% if modelStatus != 'running' and (loggedInUser == modelOwner or loggedInUser == 'admin') %}
		<button id="deleteButton" type="button" onclick="deleteModel()">Delete</button>
		<button id="runButton" type="submit">Run Model</button>
		{% endif %}
		{% if modelStatus == "finished" and (loggedInUser == modelOwner or loggedInUser == 'admin') %}
		<button id="shareButton" type="button" onclick="shareModel()">Share</button>
		{% endif %}
		{% if modelStatus == "finished" %}
		<button id="duplicateButton" type="button" onclick="duplicateModel()">Duplicate</button>
		{% endif %}
		{% if modelStatus == "running" and (loggedInUser == modelOwner or loggedInUser == 'admin') %}
		<button id="cancelButton" type="button" onclick="cancelModel()">Cancel Run</button>
		{% endif %}
	</div>
	'''
	# Generate standard OMF headers.
	loggedInUser = datastoreNames.get('currentUser', 'test')
	omfHeadersTemplate = '''
		<title>Open Modeling Framework - {{allInputDataDict.modelType}} - {{allInputDataDict.modelName}}</title>
		<meta charset="utf-8">
		<link href="{{pathPrefix}}/static/css/omf.css" type="text/css" rel="stylesheet"/>
		<link rel="shortcut icon" href="{{pathPrefix}}/static/images/favicon.ico">
		{% if modelStatus == "running" %}<meta http-equiv="refresh" content="5"/>{% endif %}
		<script type="text/javascript" src="{{pathPrefix}}/static/js/omf.js"></script>
		<script type="text/javascript" src="{{pathPrefix}}/static/vendor/jquery/jquery-1.9.1.js"></script>
		<script>allInputData={% if allInputDataDict %}{{allInputDataDict | tojson}}{% else %}null{% endif %}</script>
		<script>allOutputData={% if allOutputDataDict %}{{allOutputDataDict | tojson}}{% else %}null{% endif %}</script>
		<script>currentUser={{loggedInUser | tojson}}</script>
		<script>modelStatus="{{modelStatus}}"</script>'''
	omfHeaders = _renderBlock(omfHeadersTemplate, modelStatus=modelStatus, loggedInUser=loggedInUser, allInputDataDict=inJson, allOutputDataDict=outJson, pathPrefix=pathPrefix)
	# Generate standard OMF model title.
	omfModelTitleTemplate = '''
		<div id="header">
			<div id="headInnerBlock">
				<div id="menuLeft">
					<a style="color:white" href="/">Open Modeling Framework</a>
					<p id="titleText" style="display:inline">&#187;&nbsp; {{allInputDataDict.modelType}} &#187;&nbsp; &#8220;{{allInputDataDict.modelName}}&#8221;</p>
				</div>
			</div>
		</div>
		{% if showVersionWarning %}
		<div id="triangle-parent">
			<div id="triangle-message">New Version<span class="classic-triangle">A new version of the model has been added to the OMF. To get the new outputs, please fill in any missing inputs and hit "Run Model". You can also just look at the old inputs, outputs.</span></div>
			<div id="triangle-topright"></div>
		</div>
		{% endif %}
		{% if replacement %}
		<div class="content" role="note">
			<strong>{{ allInputDataDict.modelType }} is {{ 'retired' if retired else 'deprecated' }}.</strong>
			You can still run this study with its original model.
			For new studies, use <a href="/docs/Models-~-{{ replacement }}.md">{{ replacement }}</a>.
		</div>
		{% endif %}
		'''
	omfModelTitle = _renderBlock(omfModelTitleTemplate,
		retired=modelType in omf.models.RETIRED,
		replacement=omf.models.RETIRED.get(modelType) or omf.models.DEPRECATED.get(modelType),
		allInputDataDict=inJson, showVersionWarning=bool(outJson and outJson.get("oldVersion")))
	# Generate standard status content.
	omfModelButtons = _renderBlock(omfModelButtonsTemplate, modelStatus=modelStatus, loggedInUser=loggedInUser, modelOwner=modelOwner)
	try:
		mod_start = datetime.datetime.fromisoformat(inJson.get('runStartTime'))
		elapsed_min = max(0, (datetime.datetime.now(mod_start.tzinfo) - mod_start).total_seconds() / 60)
	except (TypeError, ValueError):
		elapsed_min = 0
	try:
		estimate = float(inJson.get('runtimeEst_min', 2))
	except (TypeError, ValueError):
		estimate = 2
	remain_min = max(0, estimate - elapsed_min) if math.isfinite(estimate) else 0
	runDebugTemplate = '''
		{% if modelStatus == 'running' %}
		<div id ="runIndicator" class="content">
			Model has run for {{elapsed_min}} minutes. {% if remain_min > 0 %}{{remain_min}} minutes estimated until completion. {% endif %}Results updated every 5 seconds.
		</div>
		{% endif %}
		{% if modelStatus == 'stopped' and stderr != '' %}
		<div id ="stopIndicator" class="content">
			<pre id='errorText' style='overflow-x:scroll'>MODEL ENCOUNTERED AN ERROR AS FOLLOWS:\n\n{{stderr}}</pre>
		</div>
		{% endif %}
		'''
	omfRunDebugBlock = _renderBlock(runDebugTemplate, modelStatus=modelStatus, stderr=runError, elapsed_min=round(elapsed_min,2), remain_min=round(remain_min,2))
	# Raw input output include.
	return template.render(allInputData=allInputData, allOutputData=allOutputData, modelStatus=modelStatus, pathPrefix=pathPrefix,
		datastoreNames=datastoreNames, modelName=modelType, allInputDataDict=inJson, allOutputDataDict=outJson, rawOutputFiles=rawOutputFiles, omfModelButtons=omfModelButtons, omfRunDebugBlock=omfRunDebugBlock, omfHeaders=omfHeaders, omfModelTitle=omfModelTitle)

def renderAndShow(modelDir, datastoreNames={}):
	''' Render and open a template (blank or with output) in a local browser. '''
	with tempfile.NamedTemporaryFile('w', suffix=".html", delete=False, encoding='utf-8') as temp:
		temp.write(renderTemplate(modelDir, absolutePaths=True))
		temp.flush()
		webbrowser.open("file://" + temp.name)

def renderTemplateToFile(model_dir, datastoreNames={}):
	''' Render and open a template (blank or with output) in a local browser. '''
	html = omf.models.__neoMetaModel__.renderTemplate(model_dir, absolutePaths=False)
	ptrn = r'<(?:\w+) (.*)(?:href=|src=)(?:\'|\")(\/static[^\'\"]*)(?:\'|\")'
	lines = html.splitlines()
	for idx, line in enumerate(lines):
		mo = re.search(ptrn, line)
		if mo:
			attrs = mo.group(1)
			path = mo.group(2).lstrip('/')
			if path[-4:] == '.css':
				with (pathlib.Path(omf.omfDir) / path).resolve(True).open(encoding='utf-8') as f:
					content = f.read()
				lines[idx] = f'<style>\n{content}\n</style>'
			elif path[-3:] == '.js':
				with (pathlib.Path(omf.omfDir) / path).resolve(True).open(encoding='utf-8') as f:
					content = f.read()
				lines[idx] = f'<script>\n{content}\n</script>'
			elif path[-5:] == '.html':
				with (pathlib.Path(omf.omfDir) / path).resolve(True).open(encoding='utf-8') as f:
					content = f.read()
				lines[idx] = f'<iframe {attrs}>\n{content}\n</iframe>'
	with open(f'{model_dir}/inlineTemplate.html', 'w', encoding='utf-8') as f:
		for line in lines:
			f.write(line + '\n')

def getStatus(modelDir):
	''' Is the model stopped, running or finished? '''
	try:
		modFiles = os.listdir(modelDir)
	except:
		modFiles = []
	# A marker left by a killed worker or a server restart does not count. A solver that outlived its worker still
	# runs, and the guards refuse a new run until it exits, so the page shows it as running and offers Cancel.
	hasPID = any(name in modFiles and web._marker_active(pJoin(modelDir, name)) for name in ('PPID.txt', 'PID.txt'))
	hasOutput = "allOutputData.json" in modFiles
	if hasPID:
		return 'running'
	elif hasOutput:
		return 'finished'
	else:
		return 'stopped'

def new(modelDir, defaultInputs, files=None):
	''' Create a new instance of a model. Returns true on success, false on failure. files maps an input's
	<x>DataFileName key to its default file under omf/static/examples, which is copied into modelDir under
	the name defaultInputs gives that key; a missing file or key raises. '''
	alreadyThere = os.path.isdir(modelDir) or os.path.isfile(modelDir)
	try:
		if not alreadyThere:
			os.makedirs(modelDir)
		defaultInputs["created"] = str(datetime.datetime.now())
		with web.locked_open(pJoin(modelDir, "allInputData.json"),"w") as inputFile:
			json.dump(defaultInputs, inputFile, indent = 4)
	except:
		return False
	for key, source in (files or {}).items():
		shutil.copyfile(pJoin(_omfDir, 'static', 'examples', source), pJoin(modelDir, defaultInputs[key]))
	return not alreadyThere

def inputPath(modelDir, inputDict, key):
	''' Return the path of the input file that inputDict[key] names in modelDir, or None when there is none. '''
	path = pJoin(modelDir, inputDict.get(key) or '')
	return path if os.path.isfile(path) else None

def inputText(modelDir, inputDict, key):
	''' Return the text of the input file that inputDict[key] names in modelDir, or '' when there is none, without a
	byte order mark, with bytes that are not UTF-8 replaced and lines ending in '\n'. '''
	path = inputPath(modelDir, inputDict, key)
	if not path:
		return ''
	with open(path, encoding='utf-8-sig', errors='replace') as f:
		return f.read()

def plotlyJson(ob):
	''' Return the JSON of a plotly figure, list of traces or layout with numpy arrays written as lists, not the base64
	typed arrays that plotly.py 6 and later write. The model pages load plotly.js 2.35.3, which reads both, so older saved
	figures still render. Lists keep the saved outputs readable by the models' Python code and tests. '''
	from plotly.basedatatypes import BaseFigure
	from plotly.utils import PlotlyJSONEncoder
	if isinstance(ob, BaseFigure):
		# plotly.py writes base64 only for a whole figure, not for its traces and layout.
		ob = {'data': ob.data, 'layout': ob.layout}
	return json.dumps(ob, cls=PlotlyJSONEncoder)

def cancel(modelDir):
	''' Stop the run, its solver and an import, and remove their markers (PPID.txt, PID.txt, ZPID.txt), so a killed
	worker cannot leave the study locked. A process is signalled only when it is alive and its start time, read from
	psutil or, on Linux, /proc, is before its marker was written or at most web._MARKER_START_TOLERANCE_SECONDS (5 s,
	for file systems with coarse times) after it. A process that took the PID later than that is never signalled.
	Where the start time cannot be read (Windows or macOS without psutil, a process psutil may not inspect, or an
	unreadable /proc), that process is not signalled and its marker stays while the PID may be alive (always, on
	Windows without psutil): it must be stopped by hand, and the cancel route says so. A marker also stays while a
	signal is refused, or while the run is in the foreground of another process, which cancel never signals. A late
	cancellation keeps finished results. '''
	modelPath = pathlib.Path(modelDir)
	# A study deleted in another tab has nothing left to stop. Its folder cannot be locked.
	if not modelPath.is_dir():
		return
	stopped = False
	# Let a submission that is starting a run finish writing PPID.txt. Stop the run even if the lock stays taken.
	with web._submission_lock(modelDir, wait=web._SUBMISSION_LOCK_WAIT):
		for name in ['PPID.txt', 'PID.txt', 'ZPID.txt']:
			path = modelPath / name
			marker = web._marker_state(path)
			if marker.state == 'unverified':
				print(f'CANCEL did not signal process {marker.pid} ({name}): its start time cannot be checked.')
				continue
			if marker.state in ('live', 'foreground'):
				result = web._signal_marker(marker)
				if result == 'running':
					continue
				stopped = stopped or (name == 'PPID.txt' and result == 'signalled')
			if marker.state != 'missing':
				web._remove_marker(path, marker)
		if stopped:
			(modelPath / 'allOutputData.json').unlink(missing_ok=True)
	print("CANCELED", modelDir)

def roundSig(x, sig=3):
	''' Round to a given number of sig figs. '''
	roundPosSig = lambda y,sig: round(y, sig-int(math.floor(math.log10(y)))-1)
	if x == 0: return 0
	elif x!=x: return 0 # This is handling float's NaN.
	elif x < 0: return -1*roundPosSig(-1*x, sig)
	else: return roundPosSig(x, sig)

def safe_assert(bool_statement, error_str, keep_running):
	"""
	Perform safe assert processing for the neo meta model model.
	"""
	if keep_running:
		if not bool_statement:
			print(error_str)
	else:
		if not bool_statement:
			raise AssertionError(error_str)


def csvValidateAndLoad(path, header=0, nrows=8760, ncols=1, dtypes=[], return_type='list_by_col', ignore_nans=False, ignore_errors=False):
	"""
		Safely validates and loads a CSV input file for model's use.

		Parameters:
		path: the file, read as UTF-8 without a byte order mark and with bytes that are not UTF-8 replaced
		header: row of header, enter "None" if no header provided.
		nrows: skip confirmation if None
		ncols: skip confirmation if None
		dtypes: dtypes as columns should be parsed. If empty, no parsing. 
						Use "False" for column index where there should be no parsing.
					 	This can be used as any mapping function.
		return_type: options: 'dict', 'df', 'list_by_col', 'list_by_row'
		ignore_nans: Ignore NaN values
		ignore_errors (bool): if True, allow program to keep running when errors found and print

		Returns:
		Datatype as dictated by input parameters
	"""
	# Otherwise pandas can silently use surplus fields as an index and shift every measurement.
	import warnings
	with warnings.catch_warnings():
		warnings.simplefilter('error', pd.errors.ParserWarning)
		try:
			df = pd.read_csv(path, header=header, index_col=False, encoding='utf-8-sig', encoding_errors='replace')
		except pd.errors.ParserWarning as exc:
			raise ValueError('CSV rows have more fields than the header. Check the column names and separators.') from exc
	
	if nrows != None:
		safe_assert( df.shape[0] == nrows, (
			f'Incorrect CSV size. Required: {nrows} rows. Given: {df.shape[0]} rows.'
		), ignore_errors)

	if ncols != None:
		safe_assert( df.shape[1] == ncols, (
			f'Incorrect CSV size. Required: {ncols} columns. Given: {df.shape[1]} columns.'
		), ignore_errors)
	
	# NaNs
	if not ignore_nans:
		d = df.isna().any().to_dict()
		nan_columns = [k for k, v in d.items() if v]
		safe_assert( 
			len(nan_columns) == 0, 
			f'NaNs detected in columns {nan_columns}. Please adjust your CSV accordingly.',
			ignore_errors
		)
	
	# parse datatypes
	safe_assert(
		(len(dtypes) == 0) or (len(dtypes) == df.shape[1]),
		f"Length of dtypes parser must match the {df.shape[1]} CSV columns, you've entered {len(dtypes)}. If no parsing, provide empty array.",
		ignore_errors
	)
	for t, x in zip(dtypes, df.columns):
		if t != False:
			df[x] = df[x].map(lambda x: t(x))

	# return proper type
	OPTIONS = ['dict', 'df', 'list_by_col', 'list_by_row']
	safe_assert(
		return_type in OPTIONS, 
		f'return_type not recognized. Options are {OPTIONS}.',
		ignore_errors
	)
	if return_type == 'list_by_col':
		return [df[x].tolist() for x in df.columns]
	elif return_type == 'list_by_row':
		return df.values.tolist()
	elif return_type == 'df':
		return df
	elif return_type == 'dict':
		return [{k: v for k, v in row.items()} for _, row in df.iterrows()]


def neoMetaModel_test_setup(function):
	"""
	Prepare a model test to run through the shared OMF model lifecycle.
	"""
	@wraps(function)
	def test_setup_wrapper(*args, **kwargs):
		heavyProcessing.__defaults__ = (True,)
		return function()
	return test_setup_wrapper


def _test():
	""" No test required for this file. """
	pass
