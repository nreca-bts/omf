'''Moved to omf.solvers.gridlabd.loadModeling, alongside the GridLAB-D solver it supports.

This alias keeps old imports working: "import omf.loadModeling", "from omf import loadModeling" and
"from omf.loadModeling import ..." all give the same module object as the new location.
'''
import sys
from omf.solvers.gridlabd import loadModeling as _module

sys.modules[__name__] = _module
