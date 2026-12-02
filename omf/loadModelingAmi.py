'''Moved to omf.solvers.gridlabd.loadModelingAmi, alongside the GridLAB-D solver it supports.

This alias keeps old imports such as "import omf.loadModelingAmi" and "from omf.loadModelingAmi import ..." working
until it is removed. They give the same module object as the new location, with a
DeprecationWarning that asks callers to import from omf.solvers.gridlabd.loadModelingAmi.
'''
import sys
import omf
sys.modules[__name__] = omf._moved('loadModelingAmi')
