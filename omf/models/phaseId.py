"""
Meter phases can change due to transformer maintenance and load balancing. If the phase
changes aren't recorded correctly, it makes future load balancing difficult. This model
identifies the true phase of AMI meters based on clustering the meters based on voltage
correlation. While power line carrier meter reading systems can typically identify meter
phase automatically, radio frequency meter reading systems, which are now being widely
deployed, cannot.
"""
import shutil, itertools, base64
from os.path import join as pJoin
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

def predicted_phase_labels_warning(df):
	"""Report every underrepresented or dominant phase among classified meters."""
	predicted = df['Predicted Phase Labels']
	counts = predicted[predicted.isin([1, 2, 3])].value_counts().reindex([1, 2, 3], fill_value=0)
	if not counts.sum():
		return [False]
	percentages = 100 * counts / counts.sum()
	flagged = {phase: round(float(percent), 2) for phase, percent in percentages.items()
		if percent < 5 or percent >= 80}
	return [True, flagged] if flagged else [False]


def _phaseReport(df):
	"""Keep unavailable predictions distinct from proposed phase changes."""
	warning = predicted_phase_labels_warning(df)
	classified = df['Predicted Phase Labels'].isin([1, 2, 3])
	report = {
		'warningFlag': warning[0],
		'classifiedCount': int(classified.sum()),
		'unclassifiedCount': int((~classified).sum()),
		'changedCount': int((classified & df['Original Phase Labels (with errors)'].ne(df['Predicted Phase Labels'])).sum()),
	}
	if warning[0]:
		report['warningData'] = warning[1]
		report['warningInfo'] = ('A phase accounts for less than 5% or at least 80% of classified meters. '
			'Check coverage and confirm the phase of a meter in each cluster before updating records.')

	table = df.copy()
	table['Confidence Score'] = table['Confidence Score'].map(_to_percentage)
	table.loc[~classified, 'Confidence Score'] = 'N/A'
	for column in ['Predicted Phase Labels', 'Final Cluster Label']:
		table[column] = table[column].astype(object)
		table.loc[~classified, column] = 'N/A'
	report['phasingResultsTableHeadings'] = list(table.columns)
	report['phasingResults'] = list(table.itertuples(index=False, name=None))
	return report


def work(modelDir, inputDict):
	""" Run the model in its directory."""
	# Run the Sandia clustering algorithm.
	phaseLabelsTrueFile = Path(omf.omfDir, 'static', 'examples', 'phase-identification', 'verified-meter-phases.csv')
	numPhasesFile = Path(omf.omfDir, 'static', 'examples', 'phase-identification', 'meter-phase-counts.csv')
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
	df_final = pd.read_csv(outputPath, index_col=0, dtype={'customer ID': str}, keep_default_na=False)
	outData = _phaseReport(df_final)
	y_true = df_final['Original Phase Labels (with errors)']
	y_pred = df_final['Predicted Phase Labels']
	classes=[1,2,3]
	cnf_matrix = confusion_matrix(y_true, y_pred, labels=classes)
	plt.figure(dpi=200, figsize=(10,5))
	plt.grid(False)
	plot_confusion_matrix(cnf_matrix, classes=classes)
	plt.savefig(pJoin(modelDir,'output-conf-matrix.png'))
	plt.close()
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
		"amiMeterDataName": "sandia-ami-voltages-and-recorded-phases.csv",
		"kFinal": "7",
		"windowSize": "default",
		"modelType": modelName
	}
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs, files={"amiMeterDataFileName": "phase-identification/sandia-ami-voltages-and-recorded-phases.csv"})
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
