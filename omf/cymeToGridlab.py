'''Moved to omf.solvers.gridlabd.cymeToGridlab, alongside the GridLAB-D solver it supports.

This alias keeps old imports working: "import omf.cymeToGridlab", "from omf import cymeToGridlab" and
"from omf.cymeToGridlab import ..." all give the same module object as the new location.
'''
import sys
from omf.solvers.gridlabd import cymeToGridlab as _module

sys.modules[__name__] = _module
