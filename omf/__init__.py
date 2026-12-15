"""
Initialize the Open Modeling Framework package and expose the shared modeling, solver,
and utility modules used by OMF applications.
"""

__version__ = 0.2

# Helper Imports
import os as _os
import warnings as _warnings

# Our OMF location
omfDir = _os.path.dirname(__file__)

# An apt python3-matplotlib's older mpl_toolkits package overrides pip's, so matplotlib warns it can't import Axes3D. OMF draws no 3D plots.
import matplotlib as _matplotlib # Import first: catch_warnings() would discard the warning filters numpy adds as it loads.
with _warnings.catch_warnings():
	_warnings.filterwarnings('ignore', 'Unable to import Axes3D', UserWarning)
	import matplotlib.projections as _projections

# Old module names, such as omf.feeder, give the current module with a DeprecationWarning. See omf/_aliases.py.
from omf import _aliases
__getattr__ = _aliases.packageGetattr(__name__)

# OMF module imports
from omf import runAllTests
from omf import omfStats

# OMF package imports
from omf import solvers
from omf import models

# for debugging import times
# print('{:f}'.format(time.process_time() - start), mod)