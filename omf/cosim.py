'''Moved to omf.solvers.gridlabd.cosim, alongside the GridLAB-D solver it supports.

This alias keeps old imports working: "import omf.cosim", "from omf import cosim" and
"from omf.cosim import ..." all give the same module object as the new location.
'''
import sys
from omf.solvers.gridlabd import cosim as _module

sys.modules[__name__] = _module
