'''Moved to omf.solvers.gridlabd.loadModeling, alongside the GridLAB-D solver it supports.

This alias keeps old imports such as "import omf.loadModeling" and "from omf.loadModeling import ..." working
until it is removed. They give the same module object as the new location, with a
DeprecationWarning that asks callers to import from omf.solvers.gridlabd.loadModeling.
'''
import sys
import omf
sys.modules[__name__] = omf._moved('loadModeling')
