"""
The model corrects GIS errors where meters are not associated with the correct
transformer. It does this by calculating voltage and power correlations between meters.
It is based on code and results developed by Logan Blakely and Matthew Reno at Sandia
National Laboratory.
"""

import filecmp

# Import Python libraries
import shutil
from pathlib import Path
import pandas as pd
import base64

# OMF imports
import omf
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Import custom libraries
from omf.solvers import sdsmc 

# Model metadata:
tooltip = "Transformer Pairing"
modelName, template = __neoMetaModel__.metadata(__file__)
hidden = False


def _labelFiles(modelDir, inputDict, measurements):
	"""The bundled labels are valid only for the original example, in its original order."""
	demo = Path(omf.omfDir, 'static', 'examples', 'transformer-pairing')
	labels = inputPath(modelDir, inputDict, 'transformerLabelsDataFileName')
	verified = inputPath(modelDir, inputDict, 'verifiedLabelsDataFileName')
	if labels:
		return Path(labels), Path(verified) if verified else None, False
	if not all((demo / name).is_file() and filecmp.cmp(path, demo / name, shallow=False)
			for path, name in measurements):
		raise ValueError('Upload the current transformer labels for these customers in AMI column order.')
	return demo / 'transformer-assignments-with-errors.csv', Path(verified) if verified else demo / 'verified-transformer-assignments.csv', True


def work(modelDir, inputDict):
	"""Predict meter groups using the entered labels and score only against known assignments."""
	folder = Path(modelDir)
	algorithm = inputDict['algorithm']
	if algorithm not in ('reactivePower', 'customerLatLong'):
		raise ValueError('Choose Reactive Power or Customer LatLong.')

	def required(key):
		path = inputPath(folder, inputDict, key)
		if not path:
			raise ValueError(f'Upload the {key.removesuffix("DataFileName")} file for this algorithm.')
		return Path(path)

	ids = required('customerIDDataFileName')
	voltage = required('voltageDataFileName')
	power = required('realPowerDataFileName')
	measurements = [(ids, 'ami-customer-ids.csv'), (voltage, 'ami-voltage-volts.csv'), (power, 'ami-real-power-watts.csv')]
	if algorithm == 'reactivePower':
		extra = required('reactivePowerDataFileName')
		measurements.append((extra, 'ami-reactive-power-var.csv'))
	else:
		extra = required('customerLatLongDataFileName')
		measurements.append((extra, 'customer-projected-coordinates.csv'))
	labels, verified, demo = _labelFiles(folder, inputDict, measurements)
	outData = {'useTrueLabels': verified is not None, 'demoLabels': demo}
	stats = folder / 'outputs_ImprovementStats.csv'
	# Avoid stale scores or full label tables left over from a different algorithm.
	stats.unlink(missing_ok=True)
	pairing = sdsmc.MeterTransformerPairing
	if algorithm == 'reactivePower':
		(folder / 'outputsAll_M2T_NoQ.csv').unlink(missing_ok=True)
		pairing.TransformerPairing.run(voltage, power, extra, ids, labels, verified, folder, verified is not None)
	else:
		for filename in ('outputs_PredictedTransformerLabels.csv', 'regXDistMatrix.pkl', 'regXDistMatrixIndividual.pkl'):
			(folder / filename).unlink(missing_ok=True)
		pairing.TransformerPairingWithDist.run(voltage, power, ids, labels, extra, verified, folder, verified is not None)

	changes = pd.read_csv(folder / 'outputs_ChangedCustomers_M2T.csv', dtype={'customer ID': str}, keep_default_na=False)
	outData['customerTableHeadings'] = list(changes.columns)
	outData['customerTableValues'] = list(changes.sort_values('customer ID').itertuples(index=False, name=None))
	if verified is not None:
		improvement = pd.read_csv(stats, keep_default_na=False)
		outData['improvementTableHeadings'] = list(improvement.columns)
		outData['improvementTableValues'] = list(improvement.itertuples(index=False, name=None))

	with open( Path(modelDir,"CCThresholdSweep_NumFlaggedTrans_LINE.png"),"rb") as inFile:
		outData["correlationCoefficientPic"] = base64.standard_b64encode(inFile.read()).decode('ascii')
	
	outData['stdout'] = "Success"
	outData['stderr'] = ""
	return outData

def runtimeEstimate(modelDir):
	''' Estimated runtime of model in minutes. '''
	return 1.0

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''


	# Use the bundled names for display and retain the original filenames in saved studies.
	voltage_file_name = 'ami-voltage-volts.csv'
	real_power_file_name = 'ami-real-power-watts.csv'
	customer_ids_file_name = 'ami-customer-ids.csv'
	customer_latlong_file_name = 'customer-projected-coordinates.csv'
	reactive_power_file_name = 'ami-reactive-power-var.csv'


	# Default options: reactivePower, customerLatLong
	defaultAlgorithm = "reactivePower"

	defaultInputs = {
		"modelType": modelName,
		"algorithm": defaultAlgorithm,
		"userInputVoltageDisplayName": voltage_file_name,
		"voltageDataFileName": "voltageData_AMI.csv",
		"userInputRealDisplayName": real_power_file_name,
		"realPowerDataFileName": "realPowerData_AMI.csv",
		"userInputCustIDDisplayName": customer_ids_file_name,
		"customerIDDataFileName": "CustomerIDs_AMI.csv",
		"userInputCustLatLongDisplayName": customer_latlong_file_name,
		"customerLatLongDataFileName": "CustomerLatLon.csv",
		"userInputReactiveDisplayName": reactive_power_file_name,
		"reactivePowerDataFileName": "reactivePowerData_AMI.csv",
		"transformerLabelsDataFileName": "input_transformerLabels.csv",
		"verifiedLabelsDataFileName": "input_verifiedLabels.csv"
	}

	creationCode = __neoMetaModel__.new(modelDir, defaultInputs, files={
		'voltageDataFileName': 'transformer-pairing/' + voltage_file_name,
		'realPowerDataFileName': 'transformer-pairing/' + real_power_file_name,
		'customerIDDataFileName': 'transformer-pairing/' + customer_ids_file_name,
		'customerLatLongDataFileName': 'transformer-pairing/' + customer_latlong_file_name,
		'reactivePowerDataFileName': 'transformer-pairing/' + reactive_power_file_name})
	return creationCode

@neoMetaModel_test_setup
def _tests():
	# Location
	"""
	Internal helper for transformer pairing disabled tests processing.
	"""
	modelLoc = Path(__neoMetaModel__._omfDir,"data","Model","admin","Automated Testing of " + modelName)
	# Blow away old test results if necessary.
	try:
		shutil.rmtree(modelLoc)
	except:
		pass # No previous test results.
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
