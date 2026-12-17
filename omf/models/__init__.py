"""
Register OMF grid-technology analysis models for the web application and command-line
tooling.
"""

from omf._aliases import packageGetattr as _packageGetattr

# Old model module names, such as omf.models.faultAnalysis, give the host model with a DeprecationWarning.
# MODELS lists current types, including the hidden ones.
__getattr__ = _packageGetattr(__name__)

from omf.models import rfCoverage
from omf.models import phaseBalance
from omf.models import networkStructure
from omf.models import weatherPull
from omf.models import phaseId
from omf.models import vbatDispatch
from omf.models import cvrDynamic
from omf.models import solarDisagg
from omf.models import hostingCapacity
from omf.models import evInterconnection
from omf.models import solarEngineering
from omf.models import solarConsumer
from omf.models import forecastLoad
from omf.models import cyberInverters
from omf.models import transmission
from omf.models import smartSwitching
from omf.models import anomalyDetector
from omf.models import solarFinancial
from omf.models import derInterconnection
from omf.models import storagePeakShave
from omf.models import commsBandwidth
from omf.models import microgridDesign
from omf.models import voltageDrop
from omf.models import modelSkeleton
from omf.models import solarCashflow
from omf.models import demandResponse
from omf.models import pvWatts
from omf.models import circuitRealTime
from omf.models import outageCost
from omf.models import disaggregation
from omf.models import restoration
from omf.models import resilientCommunity
from omf.models import transformerPairing
from omf.models import derUtilityCost
from omf.models import wildfireAnticipation
from omf.models import evRange
from omf.models import hostingExpansion
from omf.models import newResDist
from omf.models import wteFeasibility
from omf.models import workPlan
from omf.models import resourcePlanning
from omf.models import feederFlexibility
from omf.models import feederQuality
from omf.models import largeLoad
from omf.models import measurementVerification
from omf.models import outageResilience

# Replacements guide new studies. The retired models still need their own
# runners because their outage files and calculations differ from the replacement.
RETIRED = {'newResDist': 'outageResilience', 'outageCost': 'outageResilience'}
DEPRECATED = {'smartSwitching': 'outageResilience'}
MODELS = {name: module for name, module in globals().items()
	if not name.startswith('_') and getattr(module, 'modelName', None) == name}
# Keep modelType in saved inputs so a merged model can select its historical mode.
_SAVED_TYPES = {
	'faultAnalysis': voltageDrop,
	'cvrStatic': cvrDynamic,
	'solarSunda': solarFinancial,
	'storageArbitrage': storagePeakShave,
	'storageDeferral': storagePeakShave,
	'forecastTool': forecastLoad,
	'microgridControl': restoration,
	'derConsumer': derUtilityCost,
	'vbatStacked': vbatDispatch,
	'gridlabMulti': solarEngineering,
}
for _name in RETIRED:
	_SAVED_TYPES[_name] = MODELS.pop(_name)


def get_model(model_type):
	"""Return the registered module for a current or saved model type, or None."""
	if isinstance(model_type, str):
		return MODELS.get(model_type) or _SAVED_TYPES.get(model_type)


def get_constructor(model_type):
	"""Accept old creation forms for merged models, but only current runners can start new studies."""
	model = get_model(model_type)
	if model is not None and model.modelName in MODELS:
		return model.newComparison if model_type == 'gridlabMulti' else model.new
