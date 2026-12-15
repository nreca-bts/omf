"""
The pvWatts model runs the NLR pvWatts tool for quick estimation of solar panel output.
"""

import shutil
from os.path import join as pJoin
from pathlib import Path

# OMF imports
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers import weather
from omf.solvers import pysam

# Model metadata:
tooltip = "The pvWatts model runs the NLR PySAM pvWattsv8 tool for quick estimation of solar panel output."
modelName, template = __neoMetaModel__.metadata(__file__)

def work(modelDir, inputDict):
	"""
	Run the pv watts model analysis and return the output data used by the OMF interface.
	"""
	lat, lon = float(inputDict['latitude']), float(inputDict['longitude'])
	sys_design = pysam._pysam_sysDesignSetup(inputDict, lat, lon)
	response = weather.nlr_get_nsrdb_data(data_set="goes_tmy", longitude=lon, latitude=lat, year="tmy",
		api_key=pysam.NLR_KEY, attributes=['dni,dhi,ghi,wind_speed,air_temperature'], filename=Path(modelDir, "output_tmy_data.csv"))
	if response.status_code != 200:
		raise Exception("pvwatts.py: API request failed")

	model, results = pysam.run_pvwatts(modelDir, sys_design=sys_design, dataFile="output_tmy_data.csv", hourly_tmy=True,
		setYear=True, year=inputDict['simStartDate'][:4])
	frame = pysam.pvwatts_window(results, inputDict)
	power = frame["ac"].tolist()
	outData = {
		"latitude": model.Outputs.lat,
		"longitude": model.Outputs.lon,
		"elev": model.Outputs.elev,
		"timeStamps": frame.index.strftime('%Y-%m-%d %H:%M:%S UTC').tolist(),
		"climate": pysam.pvwatts_climate(frame),
		"Consumption": {"Power": power, "Losses": [0] * len(power), "DG": power},
	}
	# Stdout/stderr.
	outData["stdout"] = "Success"
	outData["stderr"] = ""
	return outData

def runtimeEstimate(modelDir):
	''' Estimated runtime of model in minutes. '''
	return 0.5

def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	defaultInputs = {
		"modelType": modelName,
		"longitude": "-94.67",
		"latitude": "39.10",
		"azimuth":"180.0",
		"rotlim": "45.0",
		"trackingMode": "2",
		"inverterEfficiency":"97.5",
		"systemSize": "10",
		"inverterSize": "8",
		"runTime": "",
		"tilt":"45",
		"simStartDate": "2013-04-01",
		"simLengthUnits": "hours",
		"simLength": "100",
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
	from unittest.mock import patch
	with patch.object(weather, 'nlr_get_nsrdb_data', side_effect=weather._write_nsrdb_test_response):
		__neoMetaModel__.runForeground(modelLoc)
	# Show the output.
	__neoMetaModel__.renderAndShow(modelLoc)

if __name__ == '__main__':
	_tests()
