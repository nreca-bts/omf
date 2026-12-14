"""
The Disaggregation model breaks down provided power consumption data from a given meter
into the constituent appliances. This model relies on training data to make accurate
predictions and returns both an overall appliance level disaggregation and a
disaggregation over time.
"""
import base64, csv, io, itertools, json, math, os, pathlib, sys, tempfile, time
from os.path import join as pJoin
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import cancel, getStatus, inputText, renderTemplate, run, runForeground

import matplotlib.pyplot as plt
import pandas as pd
import numpy as np

try:
	from omf.solvers.nilmtk.nilm_metadata.nilm_metadata import save_yaml_to_datastore
	from omf.solvers.nilmtk.nilmtk.nilmtk import DataSet
	from omf.solvers.nilmtk.nilmtk.nilmtk.legacy.disaggregate import fhmm_exact
	from omf.solvers.nilmtk.nilmtk.nilmtk.legacy.disaggregate import CombinatorialOptimisation
	from omf.solvers.nilmtk.nilmtk.nilmtk.datastore import Key
	from omf.solvers.nilmtk.nilmtk.nilmtk.measurement import LEVEL_NAMES
	from omf.solvers.nilmtk.nilmtk.nilmtk.utils import get_datastore
except Exception:
	DataSet = None  # Only legacy REDD studies require NILMTK.

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = "Estimate individual appliance energy use from whole-building meter readings."
hidden = False

def _read_csv(data, training):
	"""Read a single-building power series. Absent submeter readings mean off."""
	rows = csv.reader(io.StringIO(data))
	header = next(rows, [])
	if len(header) != 1 or not header[0].strip().isdecimal() or int(header[0]) <= 0:
		raise ValueError('The first CSV line must give the positive sample period in seconds.')
	period = int(header[0])
	records = []
	for row in rows:
		if not row:
			continue
		if len(row) != (3 if training else 2):
			raise ValueError(f'Wrong number of fields on CSV line {rows.line_num}.')
		label = row[2].strip() if training else 'meter'
		try:
			watts = float(row[1])
		except ValueError:
			watts = np.nan
		if not label or not np.isfinite(watts) or watts < 0:
			raise ValueError(f'Check the appliance name and nonnegative watts on CSV line {rows.line_num}.')
		records.append((row[0], label, watts))
	if not records:
		raise ValueError('The CSV must contain meter readings.')
	frame = pd.DataFrame(records, columns=['timestamp', 'label', 'watts'])
	frame['timestamp'] = pd.to_datetime(frame.timestamp, format='%Y-%m-%d %H:%M:%S', utc=True, errors='coerce')
	if frame.timestamp.isna().any() or frame.duplicated(['timestamp', 'label']).any():
		raise ValueError('Each meter or appliance needs a valid, unique timestamp per reading.')
	if frame.label.nunique() > 17:
		raise ValueError('Use 16 or fewer appliances in the training CSV.')
	frame = frame.pivot(index='timestamp', columns='label', values='watts').sort_index()
	if 'meter' not in frame or frame.meter.isna().any():
		raise ValueError('Include a meter reading at each training timestamp.')
	if training and len(frame.columns) < 2:
		raise ValueError('Include at least one appliance in the training CSV.')
	if not (frame.index.to_series().diff().dropna().dt.total_seconds() == period).all():
		raise ValueError('Meter timestamps must be spaced at the declared sample period.')
	return period, frame.fillna(0)


def _resample(frame, period, target):
	"""Average complete windows starting at the first reading, preserving energy."""
	factor, remainder = divmod(target, period)
	if remainder or len(frame) % factor:
		raise ValueError('Use whole multiples of the shorter sample period with complete intervals.')
	if factor == 1:
		return frame
	result = frame.groupby(np.arange(len(frame)) // factor).mean()
	result.index = frame.index[::factor]
	return result


def _states(watts):
	"""Use an off state and up to two positive appliance power levels."""
	from sklearn.cluster import KMeans
	positive = watts[watts > 0]
	levels = np.unique(positive)
	if levels.size > 2:
		model = KMeans(n_clusters=2, random_state=0, n_init=10).fit(positive[:, None])
		levels = np.sort(model.cluster_centers_.ravel())
	return np.r_[0., levels]


def _infer(train, meter, algorithm):
	"""Return appliance power estimates in watts for each site-meter sample."""
	levels = [_states(column) for column in train.to_numpy().T]
	count = math.prod(map(len, levels))
	if count > 100000:
		raise ValueError('Too many appliance state combinations. Use fewer appliances.')
	states = np.array(list(itertools.product(*levels)))
	total = states.sum(axis=1)
	if algorithm == 'combOpt':
		# Sort once, keeping a consistent split for combinations with identical totals.
		sums, ids = np.unique(total, return_index=True)
		right = np.searchsorted(sums, meter).clip(max=len(sums)-1)
		left = (right - 1).clip(min=0)
		match = np.where(meter - sums[left] <= sums[right] - meter, left, right)
		return states[ids[match]]

	# Independent appliance transitions form the factorial HMM. Decode the
	# joint states with Viterbi, bounding both the matrix and the total work.
	if count > 256 or len(meter) * count**2 > 100000000:
		raise ValueError('Use fewer appliances or readings, or choose Combinatorial Optimization.')
	initial = np.ones(1)
	transition = np.ones((1, 1))
	variance = 1.0  # Allow at least one watt of measurement noise.
	for watts, options in zip(train.to_numpy().T, levels):
		labels = np.abs(watts[:, None] - options).argmin(axis=1)
		variance += np.mean((watts - options[labels])**2)
		# Add one observation per state/transition so unseen paths remain possible.
		freq = np.bincount(labels, minlength=len(options)) + 1
		counts = np.ones((len(options), len(options)))
		np.add.at(counts, (labels[:-1], labels[1:]), 1)
		initial = np.kron(initial, freq / freq.sum())
		transition = np.kron(transition, counts / counts.sum(axis=1, keepdims=True))
	log_transition = np.log(transition)
	scores = np.log(initial) - (total - meter[0])**2 / (2 * variance)
	previous = np.empty((len(meter), count), dtype=np.uint8)
	for step in range(1, len(meter)):
		paths = scores[:, None] + log_transition
		previous[step] = paths.argmax(axis=0)
		scores = paths.max(axis=0) - (total - meter[step])**2 / (2 * variance)
	path = np.empty(len(meter), dtype=int)
	path[-1] = scores.argmax()
	for step in range(len(meter)-1, 0, -1):
		path[step-1] = previous[step, path[step]]
	return states[path]


def _csv_study(modelDir, inputs):
	train_period, train = _read_csv(inputText(modelDir, inputs, 'trainingDataFileName'), True)
	test_period, test = _read_csv(inputText(modelDir, inputs, 'testingDataFileName'), False)
	period = max(train_period, test_period)
	train = _resample(train.drop(columns='meter'), train_period, period)
	meter = _resample(test, test_period, period).meter
	predicted = pd.DataFrame(_infer(train, meter.to_numpy(), inputs['disaggAlgo']),
		index=meter.index, columns=train.columns)
	estimated = predicted.sum(axis=1)
	residual = meter - estimated
	# Prefix user-provided labels so spreadsheet programs read them as text.
	export = predicted.add_prefix('Appliance W - ')
	export.insert(0, 'Measured W', meter)
	export['Estimated W'] = estimated
	export['Residual W'] = residual
	export.to_csv(pJoin(modelDir, 'disaggregation.csv'), index_label='Time UTC')
	kwh = period / 3600000
	energy = (predicted.sum() * kwh).sort_values(ascending=False)
	total = float(energy.sum())
	output = {
		'samplePeriod': period,
		'measuredKwh': float(meter.sum() * kwh),
		'estimatedKwh': total,
		'meanAbsoluteErrorW': float(residual.abs().mean()),
		'applianceEnergy': [{'name': name, 'kwh': float(value), 'percent': 100 * value / total if total else 0}
			for name, value in energy.items()],
	}

	def save(fig, key):
		path = pathlib.Path(modelDir, key + '.png')
		fig.savefig(path, bbox_inches='tight', dpi=120)
		output[key] = base64.standard_b64encode(path.read_bytes()).decode('ascii')

	series = {
		'trainPlot': train[train.sum().nlargest(5).index],
		'testPlot': pd.DataFrame({'Measured': meter, 'Estimated': estimated}),
		'disaggPlot': predicted,
	}
	from matplotlib.dates import AutoDateLocator, ConciseDateFormatter
	from matplotlib.figure import Figure
	palette = plt.get_cmap('tab20').colors
	colors = dict(zip(energy.index, palette[::2] + palette[1::2]))
	for key, frame in series.items():
		fig = Figure(figsize=(9, 3))
		ax = fig.subplots()
		# Readings cover the following interval, including the final sample.
		times = frame.index.insert(len(frame), frame.index[-1] + pd.Timedelta(seconds=period))
		for index, (name, readings) in enumerate(frame.items()):
			ax.step(times, np.r_[readings, readings.iloc[-1]], where='post', label=name,
				color=colors[name] if key != 'testPlot' else None,
				linestyle='--' if key == 'testPlot' and index else '-')
		locator = AutoDateLocator()
		ax.xaxis.set_major_locator(locator)
		ax.xaxis.set_major_formatter(ConciseDateFormatter(locator))
		ax.set_ylabel('Power (W)')
		ax.set_xlabel('Time (UTC)')
		ax.legend(loc='lower left', bbox_to_anchor=(0, 1), ncol=3)
		save(fig, key)
	fig = Figure(figsize=(9, 4))
	ax = fig.subplots()
	if total:
		wedges, _ = ax.pie(energy, startangle=90, colors=list(colors.values()))
		labels = [f"{row['name']} ({row['percent']:.1f}%)" for row in output['applianceEnergy']]
		ax.legend(wedges, labels, loc='center left', bbox_to_anchor=(1, 0.5))
	else:
		ax.text(0.5, 0.5, 'No estimated appliance consumption', ha='center')
		ax.set_axis_off()
	save(fig, 'disaggPie')
	return output


def work(modelDir, inputDict):
	''' Run the model in its directory. '''
	if inputDict.get('disaggAlgo') not in ('combOpt', 'fhmm'):
		raise ValueError('Select a supported disaggregation algorithm.')
	if any(inputDict.get(key) not in ('CSV', 'REDD') for key in ('trainSet', 'testSet')):
		raise ValueError('Select CSV or REDD for training and testing.')
	if inputDict['trainSet'] == inputDict['testSet'] == 'CSV':
		return _csv_study(modelDir, inputDict)
	# Existing REDD and mixed-format studies still use their NILMTK backend.
	if DataSet is None:
		raise RuntimeError('REDD needs NILMTK. Choose CSV for both datasets to run without it. See omf/solvers/nilmtk/nilmtkUbuntuInstall.txt.')

	# initialize variables
	outData = {}
	trainBuilding = 1 if inputDict['trainSet'] == 'CSV' else int(inputDict['trainBuilding'])
	testBuilding = 1 if inputDict['testSet'] == 'CSV' else int(inputDict['testBuilding'])
	algorithm = str(inputDict['disaggAlgo'])

	# convert train data csv into nilmtk format or load nilmtk data
	if (inputDict['trainSet'] == 'CSV'): 
		trainPath = convertTrainData(modelDir, inputText(modelDir, inputDict, 'trainingDataFileName'), pJoin(modelDir,'trainData.h5'))
	else:
		trainPath = getPath(inputDict['trainSet'])

	# convert test data csv into nilmtk format or load nilmtk data
	if (inputDict['testSet'] == 'CSV'): 
		testPath = convertTestData(modelDir, inputText(modelDir, inputDict, 'testingDataFileName'), pJoin(modelDir,'testData.h5'))
	else:
		testPath = getPath(inputDict['testSet'])


	# load data
	train = DataSet(trainPath)
	test = DataSet(testPath)

	train_elec = train.buildings[trainBuilding].elec
	test_elec = test.buildings[testBuilding].elec

	# select the larger sampling period between the train and the test set
	samplePeriod = next(iter(train.metadata['meter_devices'].values()))['sample_period']
	testSamples = next(iter(test.metadata['meter_devices'].values()))['sample_period']
	if samplePeriod < testSamples:
		samplePeriod = testSamples

	# train the appropriate algorithm
	clf = ''
	if algorithm == 'fhmm':
		clf = fhmm_exact.FHMM()
	elif algorithm == 'combOpt':
		clf = CombinatorialOptimisation()

	start = time.time()
	clf.train(train_elec, sample_period=samplePeriod)
	end = time.time()
	print('Training runtime =', end-start, 'seconds.')

	# make predicitons
	pred = {}
	testChunks = test_elec.mains().load(sample_period=samplePeriod)
	for i, chunk in enumerate(testChunks):
	    chunk_drop_na = chunk.dropna()
	    pred[i] = clf.disaggregate_chunk(chunk_drop_na)
	print('---------------------------------')
	print('Testing done')
	print('---------------------------------')
	
	# If everything can fit in memory
	pred_overall = pd.concat(pred)
	pred_overall.index = pred_overall.index.droplevel()

	# use appliance names as the labels
	appliance_labels = []
	for m in pred_overall.columns.values:
	    name = m.appliances[0].metadata['original_name']
	    name = name.replace('_',' ')
	    name = name.capitalize()
	    appliance_labels.append(name)
	pred_overall.columns = appliance_labels

	# compute the total predicted usage as well as the appliance level breakdown
	totalDisagg = pred_overall.sum(1)
	totalByApp = pred_overall.sum()
	totalByApp.sort_values(inplace=True, ascending=False)
	percent = 100.*totalByApp/totalByApp.sum()

	print(train_elec)

	# plot training data using appliance names as labels
	top_k_train_elec = train_elec.submeters().select_top_k(k=5)
	appliance_labels = []
	for m in top_k_train_elec.meters:
	    name = m.appliances[0].metadata['original_name']
	    name = name.replace('_',' ')
	    name = name.capitalize()
	    appliance_labels.append(name)
	print('-----------------------------------------')
	print(appliance_labels)
	print('-------------------------------------------')
	
	top_k_train_elec.plot()
	ax = plt.gca()
	plt.legend(labels=appliance_labels, bbox_to_anchor=(0,1.02,1,0.2), loc="lower left", 
		mode="expand", borderaxespad=0, ncol=3)
	plt.savefig(modelDir + '/trainPlot.png', dpi=600)
	plt.clf()

	# plot the test data as well as the sum of the disag 
	totalDisagg.plot()
	test_elec.dataframe_of_meters().plot()
	ax = plt.gca();
	lgd = plt.legend(bbox_to_anchor=(0,1.02,1,0.2), loc="lower left", 
		mode="expand", borderaxespad=0, ncol=3)
	lgd.get_texts()[0].set_text('total disaggregation output')
	plt.savefig(modelDir + '/testPlot.png', dpi=600)
	plt.clf()

	# plot disagg time series
	pred_overall.plot()
	ax = plt.gca();
	lgd = plt.legend(bbox_to_anchor=(0,1.02,1,0.2), loc="lower left", 
		mode="expand", borderaxespad=0, ncol=3)
	plt.savefig(modelDir + '/disaggPlot.png', 
		bbox_extra_artists=(lgd,), bbox_inches='tight', dpi=600)
	plt.clf()

	# plot % use by appliance
	patches, texts = plt.pie(totalByApp, startangle=180,  counterclock=False)
	labels = ['{0} - {1:1.2f} %'.format(i,j) for i,j in zip(totalByApp.index, percent)]
	lgd = plt.legend(patches, labels, loc='center left', bbox_to_anchor=(-0.1, 1))
	plt.savefig(modelDir + '/disaggPie.png', 
		bbox_extra_artists=(lgd,), bbox_inches='tight', dpi=600)
	plt.clf()

	# open image outputs and add them to the dictionary used by the html page
	with open(pJoin(modelDir,"trainPlot.png"),"rb") as inFile:
		outData["trainPlot"] = base64.standard_b64encode(inFile.read()).decode('ascii')
	with open(pJoin(modelDir,"testPlot.png"),"rb") as inFile:
		outData["testPlot"] = base64.standard_b64encode(inFile.read()).decode('ascii')
	with open(pJoin(modelDir,"disaggPlot.png"),"rb") as inFile:
		outData["disaggPlot"] = base64.standard_b64encode(inFile.read()).decode('ascii')
	with open(pJoin(modelDir,"disaggPie.png"),"rb") as inFile:
		outData["disaggPie"] = base64.standard_b64encode(inFile.read()).decode('ascii')
	return outData

def getPath(dataSet):
	'''logic for returning the data file associated with the specified dataset'''
	path = ''
	if (dataSet == 'REDD'):
		path = pJoin(__neoMetaModel__._omfDir, 'solvers', 'nilmtk', 'nilmtk', 'data', 'redd.h5')
	return path

def convertTestData(modelDir, data, outputFilename):

	"""
	Convert test data data between solver or OMF representations.
	"""
	watts = []
	timeStamps = []
	samplePeriod = ''

	# parse provided csv files
	data = data.splitlines()
	firstRow = True
	for row in data:
		if str(row) != '':
			dataPoint = row.split(',')
			if firstRow:
				samplePeriod = dataPoint[0]
				firstRow = False
			else:
				timeStamps.append(dataPoint[0])
				watts.append(dataPoint[1])

	# format dataframe data structure and save in nilmtk format
	store = get_datastore(outputFilename, 'HDF', mode='w')
	df = pd.DataFrame({('power', 'apparent'): watts}, dtype=float)
	df.columns.set_names(LEVEL_NAMES, inplace=True)
	df.index = pd.to_datetime(timeStamps, format='%Y-%m-%d %H:%M:%S', exact=False, utc=True)
	df = df.tz_convert('America/New_York')
	df = df.sort_index()
	key = Key(building=1, meter=1)
	store.put(str(key), df)

	## create the metadata files in accordance with nilmtk guidelines

	# building metatdata
	if not os.path.exists(pJoin(modelDir,'test')):
	    os.makedirs(pJoin(modelDir,'test'))
	f = open(pJoin(modelDir,'test','building1.yaml'), 'w')
	f.write('instance: 1\n')
	f.write('elec_meters:\n')
	f.write( '  ' + '1: &generic\n')
	f.write( '    ' + 'site_meter: true\n')
	f.write( '    ' + 'device_model: generic\n')
	f.write('\nappliances: []')
	f.close()

	# dataset metadata
	f = open(pJoin(modelDir,'test','dataset.yaml'), 'w')
	f.write('name: testData\n')
	f.close()

	# meter device metadata
	f = open(pJoin(modelDir,'test','meter_devices.yaml'), 'w')
	f.write('generic:\n')
	f.write('  ' + 'model: generic\n')
	f.write('  ' + 'sample_period: ' + samplePeriod + '\n')
	f.write('  ' + 'max_sample_period: ' + samplePeriod + '\n')
	f.write('  ' + 'measurements:\n')
	f.write('  ' + '- physical_quantity: power\n')
	f.write('    ' + 'type: apparent\n')
	f.write('    ' + 'upper_limit: 1000000000\n')
	f.write('    ' + 'lower_limit: -100000000\n')
	f.close()

	# save data and metadata
	save_yaml_to_datastore(pJoin(modelDir,'test'), store)
	store.close()
	
	return outputFilename

def convertTrainData(modelDir, data, outputFilename):

	"""
	Convert train data data between solver or OMF representations.
	"""
	watts = []
	timeStamps = []
	appliances = []
	samplePeriod = ''

	# parse provided csv files
	data = data.splitlines()
	firstRow = True
	for row in data:
		if str(row) != '':
			dataPoint = row.split(',')
			if firstRow:
				samplePeriod = dataPoint[0]
				firstRow = False
			else:
				timeStamps.append(dataPoint[0])
				watts.append(dataPoint[1])
				appliances.append(dataPoint[2])


	watts = np.array(watts)
	appliances = np.array(appliances)
	timeStamps = np.array(timeStamps)

	store = get_datastore(outputFilename, 'HDF', mode='w')

	# breakdown the data by appliance and set every time point where
	# the appliance wasnt used to 0
	
	uniqueAppliances = list(np.unique(appliances))
	meterIndex = uniqueAppliances.index('meter')

	for index, app in enumerate(uniqueAppliances):
		
		# get the time points where a given appliance is on and 
		# also where it is off
		appIndices = np.where(appliances == app)[0]
		nonAppIndices = np.where(appliances != app)[0]
		
		# keep only the data for when the appliance is on
		wattsFiltered = np.delete(np.copy(watts),nonAppIndices)
		timeFiltered = np.delete(np.copy(timeStamps),nonAppIndices)

		# create zeroed data when the appliance is off
		timeFiller = np.setdiff1d(np.copy(timeStamps),timeFiltered)
		wattsFiller = np.zeros(timeFiller.shape)

		# combine the on and off data
		timeAll = np.append(timeFiller,timeFiltered)
		wattsAll = np.append(wattsFiller,wattsFiltered)

		# format dataframe data structure and save in nilmtk format
		df = pd.DataFrame({('power', 'apparent'): wattsAll}, dtype=float)
		df.index = pd.to_datetime(timeAll, format='%Y-%m-%d %H:%M:%S', exact=False, utc=True)
		df.columns.set_names(LEVEL_NAMES, inplace=True)
		df = df.tz_convert('America/New_York')
		df = df.sort_index()

		if index == meterIndex:
			key = Key(building=1, meter=1)
		elif index < meterIndex:
			key = Key(building=1, meter=index+2)
		else:
			key = Key(building=1, meter=index+1)			
		
		store.put(str(key), df)

	## create the metadata files in accordance with nilmtk guidelines
	if meterIndex != -1:
		del(uniqueAppliances[meterIndex])

	# building metatdata
	if not os.path.exists(pJoin(modelDir,'train')):
	    os.makedirs(pJoin(modelDir,'train'))
	f = open(pJoin(modelDir,'train', 'building1.yaml'), 'w')
	f.write('instance: 1\n')
	f.write('elec_meters:\n')
	f.write('  ' + '1: &mainMeter\n')
	f.write('    ' + 'site_meter: true\n')
	f.write('    ' + 'device_model: generic\n')
	for index, app in enumerate(uniqueAppliances):
		if index == 0:
			f.write('  ' + '2: &generic\n')
			f.write('    ' + 'submeter_of: 0\n')
			f.write('    ' + 'device_model: generic\n')
		else:
			f.write('  ' + str(index +2) + ': *generic\n')	
	f.write('\nappliances:')
	for index, app in enumerate(uniqueAppliances):
		f.write('\n- ' + 'original_name: ' + app + '\n')
		f.write('  ' + 'type: unknown\n')
		f.write('  ' + 'instance: ' + str(index + 1) + '\n')
		f.write('  ' + 'meters: ['  + str(index + 2) + ']\n')
	f.close()

	# dataset metadata
	f = open(pJoin(modelDir,'train', 'dataset.yaml'), 'w')
	f.write('name: trainData\n')
	f.close()

	# meterdevices metadata
	f = open(pJoin(modelDir,'train', 'meter_devices.yaml'), 'w')
	f.write('generic:\n')
	f.write('  ' + 'model: generic\n')
	f.write('  ' + 'sample_period: ' + samplePeriod + '\n')
	f.write('  ' + 'max_sample_period: ' + samplePeriod + '\n')
	f.write('  ' + 'measurements:\n')
	f.write('  ' + '- physical_quantity: power\n')
	f.write('    ' + 'type: apparent\n')
	f.write('    ' + 'upper_limit: 1000000000\n')
	f.write('    ' + 'lower_limit: -100000000\n')
	f.close()

	# save data and metadata
	save_yaml_to_datastore(pJoin(modelDir,'train'), store)
	store.close()
	
	return outputFilename

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultInputs = {
		'modelType': modelName,
		'created': '', 
		'runTime': '', 
		'disaggAlgo': 'combOpt', 
		'testFileName': 'hourly-aggregate-demand.csv',
		'trainFileName': 'hourly-appliance-training.csv',
		'trainingDataFileName': 'input_training.csv',
		'testingDataFileName': 'input_testing.csv',
		'testSet': 'CSV',
		'trainSet': 'CSV',
		'testBuilding': '1', 
		'trainBuilding': '1'
	}
	
	return __neoMetaModel__.new(modelDir, defaultInputs, files={
		'trainingDataFileName': 'disaggregation/hourly-appliance-training.csv',
		'testingDataFileName': 'disaggregation/hourly-aggregate-demand.csv',
	})

def _tests():
	"""Run the sample study and check legacy REDD conversion independently of NILMTK."""
	from unittest.mock import Mock, patch
	with tempfile.TemporaryDirectory() as folder:
		modelDir = pJoin(folder, modelName)
		assert new(modelDir)
		__neoMetaModel__.heavyProcessing(modelDir, test_mode=True)
		results = json.loads(pathlib.Path(modelDir, 'allOutputData.json').read_text())
		np.testing.assert_allclose(results['estimatedKwh'], 5.09)
		with patch(__name__ + '.DataSet', None), np.testing.assert_raises_regex(RuntimeError, 'nilmtkUbuntuInstall.txt'):
			work(folder, {'disaggAlgo': 'combOpt', 'trainSet': 'REDD', 'testSet': 'REDD'})
		store = Mock()
		with patch.multiple(sys.modules[__name__], create=True, get_datastore=Mock(return_value=store),
				Key=lambda building, meter: meter, LEVEL_NAMES=['physical_quantity', 'type'], save_yaml_to_datastore=Mock()):
			data = ('60\n2024-01-01 00:01:00,20,meter\n2024-01-01 00:00:00,50,meter\n'
				'2024-01-01 00:00:00,30,lamp\n')
			convertTrainData(folder, data, pJoin(folder, 'train.h5'))
			meters = {key: frame for (key, frame), _ in store.put.call_args_list}
			assert meters['1'].iloc[:, 0].tolist() == [50, 20]
			assert meters['2'].iloc[:, 0].tolist() == [30, 0], 'Unused appliances draw zero.'
			assert meters['1'].index.equals(meters['2'].index)
			assert meters['1'].index[0].hour == 19
			convertTestData(folder, '60\n2024-01-01 00:00:00,50\n', pJoin(folder, 'test.h5'))
			assert store.put.call_args.args[1].index[0] == meters['1'].index[0]
			assert store.close.call_count == 2

if __name__ == '__main__':
	_tests()
