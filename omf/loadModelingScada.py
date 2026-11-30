'''Moved to omf.solvers.gridlabd.loadModelingScada, alongside the GridLAB-D solver it supports.

This alias keeps old imports working: "import omf.loadModelingScada", "from omf import loadModelingScada" and
"from omf.loadModelingScada import ..." all give the same module object as the new location.
'''
import sys
from omf.solvers.gridlabd import loadModelingScada as _module

sys.modules[__name__] = _module
