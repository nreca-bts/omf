'''Moved to omf.solvers.gridlabd.feeder, alongside the GridLAB-D solver it supports.

This alias keeps old imports working: "import omf.feeder", "from omf import feeder" and
"from omf.feeder import ..." all give the same module object as the new location.
'''
import sys
from omf.solvers.gridlabd import feeder as _module

sys.modules[__name__] = _module
