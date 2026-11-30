'''Moved to omf.solvers.gridlabd.milToGridlab, alongside the GridLAB-D solver it supports.

This alias keeps old imports working: "import omf.milToGridlab", "from omf import milToGridlab" and
"from omf.milToGridlab import ..." all give the same module object as the new location.
'''
import sys
from omf.solvers.gridlabd import milToGridlab as _module

sys.modules[__name__] = _module
