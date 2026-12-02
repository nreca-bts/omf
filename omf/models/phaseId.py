"""
Meter phases can change due to transformer maintenance and load balancing. If the phase
changes aren't recorded correctly, it makes future load balancing difficult. This model
identifies the true phase of AMI meters based on clustering the meters based on voltage
correlation. While power line carrier meter reading systems can typically identify meter
phase automatically, radio frequency meter reading systems, which are now being widely
deployed, cannot.
"""
import datetime, csv, os, shutil, itertools, base64, platform
from os.path import join as pJoin
from zipfile import ZipFile
import numpy as np
import pandas as pd
from pathlib import Path
#from plotly import tools
from sklearn.metrics import confusion_matrix
from matplotlib import pyplot as plt
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers import sdsmc

# Model metadata:
modelName, template = __neoMetaModel__.metadata(__file__)
tooltip = "Identifies true meter phases by clustering AMI data."
hidden = False

def _unzip(zipdir, target):
	"""
	Internal helper for phase id unzip processing.
	"""
	with ZipFile(zipdir, 'r') as zip:
		# zip.printdir()
		shutil.rmtree(target, ignore_errors=True)
		os.mkdir(target)
		zip.extractall(path=target)
	# remove empty '_MACOSX' folder generated after extraction under MAC OS
	MAC_OSX_path = os.path.join(target, '__MACOSX')
	if os.path.exists(MAC_OSX_path):
		os.rmdir(MAC_OSX_path)

def _split(csvPath, newDir):
	''' Split the combined AMI meter data file in to individual ones. '''
	# Make directory
	shutil.rmtree(newDir, ignore_errors=True)
	os.mkdir(newDir)
	# Read data.
	data = pd.read_csv(csvPath)
	# Get filenames.
	fcols = set(data.columns.values) - set(['Timestamp'])
	fnames = list(set([x.split('.')[0] for x in fcols]))
	# Write out subsets with filenames.
	for name in fnames:
		subset = data.filter(items=['Timestamp', name + '.csv-V_A', name + '.csv-V_B', name + '.csv-V_C'])
		clean = subset.rename(index=str, columns={name + '.csv-V_A':'V_A', name + '.csv-V_B':'V_B', name + '.csv-V_C':'V_C'})
		clean.to_csv(newDir + '/' + name + '.csv', index=False)

def _file_transform_gld(METER_DIR, SUB_METER_FILE, modelDir):
	''' This function transform the original Meter and substation voltage files from GridLAB-D to
	... more neat form. More specifically, change all polar or rectangular
	... form of voltage to magnitude'''
	def get_hour(startyear, endTime):
		''' Helper to calculate hour count. '''
		hour = (endTime - datetime.datetime(startyear, 1,1)).days*24
		return hour
	#TODO: handle arbitrary start/end dates.
	import pdb
	startTime = datetime.datetime(2014, 1, 1)
	endTime = datetime.datetime(2015, 1, 1)
	startHour = get_hour(startTime.year, startTime)
	endHour = get_hour(startTime.year, endTime)
	times = np.genfromtxt(SUB_METER_FILE, delimiter=",", usecols=0, skip_header=9, dtype=str)
	# 8784-24 = 8760 since original data ends at 2015-01-01 23:00:00 EST
	times2 = list(times[0:8760])
	filelist = ['./{}/'.format(METER_DIR) + f for f in os.listdir(METER_DIR) if f.endswith('.csv')] + [SUB_METER_FILE]
	for file in filelist:
		vals_ij = np.genfromtxt(file, delimiter=",",usecols=[2,3,4], skip_header = 9, dtype=str)
		vals_ij = np.transpose(vals_ij)
		mags = []
		for column in vals_ij:
			if 'kV' in column[0] and 'kVA' not in column[0]:
				try:
					mag = []
					for volt in column[startHour:endHour]:
						if 'i' in volt or 'j' in volt:
							mag.append(abs(complex(volt.replace(' kV', '').replace('i', 'j'))))
						elif 'd' in volt:
							mag.append(float(volt.replace('-','+').split('+')[1]))
					mags.append(mag)
				except ValueError:
					pdb.set_trace()
		mags = [[np.round(float(i), 4) for i in nested] for nested in mags]
		v_dic = {'Timestamp': times2, 'V_A': mags[0], 'V_B': mags[1],'V_C': mags[2]}
		df_v = pd.DataFrame(v_dic)
		filetype = file.split('.')[-2].split('_')[-2] #split the string to get either 'meter' or 'node'
		if filetype == 'meter':
			meter_index = file.split('.')[-2].split('_')[-1]
			meterV = 'Meter_%d.csv'%int(meter_index)
			newdir = os.path.join(modelDir, 'Revised Meter Voltage Files')
			if not os.path.exists(newdir):
				os.makedirs(newdir)
			file_path = os.path.join(newdir, meterV)
		elif filetype == 'node':
			newdir = os.path.join(modelDir, 'Revised Substation Voltage Files')
			if not os.path.exists(newdir):
				os.makedirs(newdir)
			file_path = os.path.join(newdir, file)
		else:
			pass
		df_v.to_csv(file_path, header=True, index=False, sep=',', mode='w')

def plot_confusion_matrix(
		cm,
		classes,
		cmap=plt.cm.Blues
	):
	'''Self-defined function for better illustrating confusion matrix.'''
	plt.imshow(cm, interpolation='nearest', cmap=cmap, aspect='auto')
	plt.colorbar()
	tick_marks = np.arange(len(classes))
	plt.xticks(tick_marks, classes, rotation=45)
	plt.yticks(tick_marks, classes)
	fmt = 'd'
	thresh = cm.max() / 2.
	for i, j in itertools.product(range(cm.shape[0]), range(cm.shape[1])):
		plt.text(j, i, format(cm[i, j], fmt),
				horizontalalignment="center",
				color="white" if cm[i, j] > thresh else "black")
	plt.ylabel('Input Label')
	plt.xlabel('Predicted Label')
	plt.tight_layout()

def _to_percentage( val ):
    """
    Internal helper for phase id to percentage processing.
    """
    percentage = val * 100
    return "{:.4g}%".format(percentage)

def predicted_phase_labels_warning( df ):
	''' Returns a list whether a warning present and if so, which predicted meter label(s) caused the warning.

	If the first value is False, there is no warning.
	If the first value is True, second value contains information regarding which phase label and its percentage.
	'''
	retVal = [False]
	values = df['Predicted Phase Labels'].value_counts()
	for val in values.index:
		if val < 0: # One of the outputs has a meter that's -99
			values = values.drop(labels=[val])
	total_meters = len(df)
	percentages_total = ( values / total_meters ) * 100
	if (percentages_total < 5).any():
		percentages_total.to_dict()
		# These are int64, need to convert to python standard int/float
		filtered_values = { int(key): round( float(value), 2) for key, value in percentages_total.items() if value < 5}
		retVal = [True, filtered_values]
	if percentages_total.iloc[0] >= 80:
		retVal = [True, { int(percentages_total.index[0]): round( float(percentages_total.iloc[0]), 2) }]
	return retVal

def work(modelDir, inputDict):
	""" Run the model in its directory."""
	outData = {}
	# run core algorithm
	# Jenny
	phaseLabelsTrueFile = Path(omf.omfDir, 'static', 'testFiles', 'phaseID', 'PhaseLabelsTrue_AMI.csv')
	numPhasesFile = Path(omf.omfDir, 'static', 'testFiles', 'phaseID', 'NumPhases.csv')
	outputPath = Path( modelDir, 'outputs_PI_CAEns.csv')
	sdsmc.PhaseIdentification.PhaseIdentification_CAEnsemble.run(
		pJoin(modelDir, inputDict["amiMeterDataFileName"]),
		phaseLabelsTrue_csv = phaseLabelsTrueFile,
		numPhases_csv = numPhasesFile,
		saveResultsPath = outputPath,
		kFinal=int(inputDict["kFinal"]),
		windowSize=inputDict["windowSize"],
		useTrueLabelsFlag=False,
		useNumPhasesField=False
	)
	# generate "confusion matrix"
	df_final = pd.read_csv( outputPath )
	y_true = df_final['Original Phase Labels (with errors)']
	y_pred = df_final['Predicted Phase Labels']
	classes=[1,2,3]
	cnf_matrix = confusion_matrix(y_true, y_pred, labels=classes)
	np.set_printoptions(precision=2)
	plt.figure(dpi=200, figsize=(10,5))
	plt.grid(False)
	plot_confusion_matrix(cnf_matrix, classes=classes)
	plt.savefig(pJoin(modelDir,'output-conf-matrix.png'))
	# write our outData
	warning = predicted_phase_labels_warning( df=df_final )
	if warning[0] == False:
		outData['warningFlag'] = warning[0]
	else:
		outData['warningFlag'] = warning[0]
		outData['warningData'] = warning[1]
		outData['warningInfo'] = f" Meter distribution is resulting in over 80% of meters falling under a single phase and/or a phase has less than 5% of all total meters. Could potentially be due to small or insufficient input file.\nIn order to determine correct phase, you need to determine the real phase for 1 meter in each cluster and use that to determine the actual final phasing."

	df_final['Confidence Score'] = df_final['Confidence Score'].apply(_to_percentage)
	df_final = df_final.iloc[:, 1:]
	outData["phasingResults"] = ( list(df_final.itertuples(index=False, name=None)) )
	outData["phasingResultsTableHeadings"] = df_final.columns.values.tolist()
	with open(pJoin(modelDir,"output-conf-matrix.png"),"rb") as inFile:
		outData["confusionMatrixImg"] = base64.standard_b64encode(inFile.read()).decode()
	with open(pJoin(modelDir,"ModifiedSC_HIST.png"),"rb") as inFile:
		outData["confidenceHistogramImg"] = base64.standard_b64encode(inFile.read()).decode()
	# with open(pJoin(modelDir,"PercentagePlot.png"),"rb") as inFile:
	# 	outData["PercentagePlotImg"] = base64.standard_b64encode(inFile.read()).decode()
	return outData

def new(modelDir):
	""" Create a new instance of this model. Returns true on success, false on failure. """
	defaultInputs = {
		"user": "admin",
		"amiMeterDataFileName": "input_amiMeter.csv",
		"amiMeterDataName": "sandia_test_data_2k_readings.csv",
		"kFinal": "7",
		"windowSize": "default",
		"modelType": modelName
	}
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs, files={"amiMeterDataFileName": "phaseID/sandia_test_data_2k_readings.csv"})
	return creationCode

@neoMetaModel_test_setup
def _tests():
	# Location
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	modelLoc = pJoin(
		__neoMetaModel__._omfDir,
		"data",
		"Model",
		"admin",
		"Automated Testing of " + modelName,
	)
	# Blow away old test results if necessary.
	shutil.rmtree(modelLoc, ignore_errors=True)
	# Create New.
	new(modelLoc)
	# Pre-run.
	# renderAndShow(modelLoc)
	# Run the model.
	__neoMetaModel__.runForeground(modelLoc)
	# Show the output.
	__neoMetaModel__.renderAndShow(modelLoc)

if __name__ == "__main__":
	_tests()
