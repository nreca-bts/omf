"""
Initialize the Open Modeling Framework package and expose the shared modeling, solver,
and utility modules used by OMF applications.
"""

__version__ = 0.2

# Helper Imports
import os as _os
import sys as _sys
import warnings as _warnings

# Our OMF location
omfDir = _os.path.dirname(__file__)

# An apt python3-matplotlib's older mpl_toolkits package overrides pip's, so matplotlib warns it can't import Axes3D. OMF draws no 3D plots.
import matplotlib as _matplotlib # Import first: catch_warnings() would discard the warning filters numpy adds as it loads.
with _warnings.catch_warnings():
	_warnings.filterwarnings('ignore', 'Unable to import Axes3D', UserWarning)
	import matplotlib.projections as _projections

# Modules that moved into omf.solvers.gridlabd. Their old names still work, with a DeprecationWarning, until they are removed.
# Keep this above the imports below: they load every registered model, and a model may still use an old name.
_MOVED_TO_GRIDLABD = ('feeder', 'milToGridlab', 'cymeToGridlab', 'loadModeling', 'loadModelingAmi', 'loadModelingScada', 'cosim', 'cyberAttack')

def _moved(name):
	''' Warn that omf.<name> moved and return the module from its new home. '''
	import importlib, warnings
	# stacklevel 3 reaches the caller's import or attribute access; Python skips its own import frames.
	warnings.warn(f'omf.{name} moved to omf.solvers.gridlabd.{name}; import it from there.', DeprecationWarning, stacklevel=3)
	return importlib.import_module(f'omf.solvers.gridlabd.{name}')

def __getattr__(name):
	# Covers "from omf import feeder" and omf.feeder; the alias files cover "import omf.feeder".
	if name in _MOVED_TO_GRIDLABD:
		return _moved(name)
	raise AttributeError(f"module 'omf' has no attribute '{name}'")

# Keep both import styles bound to the same objects, including for callers that
# import from omf.forecast while the rest of OMF is still loading.
from omf.solvers import comms, forecast, transmission, weather
_sys.modules['omf.comms'] = comms
_sys.modules['omf.forecast'] = forecast
_sys.modules['omf.transmission'] = transmission
_sys.modules['omf.weather'] = weather

# OMF module imports
from omf import anomalyDetection
from omf import distNetViz
from omf import runAllTests
from omf import omfStats
from omf import geo
from omf import anonymization

# OMF package imports
from omf import solvers
from omf import models

# for debugging import times
# print('{:f}'.format(time.process_time() - start), mod)