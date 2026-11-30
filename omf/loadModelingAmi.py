'''Moved to omf.solvers.gridlabd.loadModelingAmi, alongside the GridLAB-D solver it supports.

This alias keeps old imports working: "import omf.loadModelingAmi", "from omf import loadModelingAmi" and
"from omf.loadModelingAmi import ..." all give the same module object as the new location.
'''
import sys
from omf.solvers.gridlabd import loadModelingAmi as _module

sys.modules[__name__] = _module
