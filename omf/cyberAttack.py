'''Moved to omf.solvers.gridlabd.cyberAttack, alongside the GridLAB-D solver it supports.

This alias keeps old imports working: "import omf.cyberAttack", "from omf import cyberAttack" and
"from omf.cyberAttack import ..." all give the same module object as the new location.
'''
import sys
from omf.solvers.gridlabd import cyberAttack as _module

sys.modules[__name__] = _module
