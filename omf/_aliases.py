"""
Keep the import paths of moved and merged OMF modules working, with a DeprecationWarning.

These old names are removed after the first tagged OMF release. Until then each one gives the same
module object as its current path, so attribute changes and patches made through either name apply
to both. The aliases are not files, so test discovery, the model registry and the New Model menu
never list them.
"""
import importlib
import importlib.abc
import importlib.util
import sys
import warnings

# Every module path that imported at master commit 66d40d285 (PR #550) and has no file now, with its current module.
MOVED = {
	# Moved into the GridLAB-D solver package. These names were already aliases at 66d40d285.
	'omf.feeder': 'omf.solvers.gridlabd.feeder',
	'omf.milToGridlab': 'omf.solvers.gridlabd.milToGridlab',
	'omf.cymeToGridlab': 'omf.solvers.gridlabd.cymeToGridlab',
	'omf.loadModeling': 'omf.solvers.gridlabd.loadModeling',
	'omf.loadModelingAmi': 'omf.solvers.gridlabd.loadModelingAmi',
	'omf.loadModelingScada': 'omf.solvers.gridlabd.loadModelingScada',
	'omf.cosim': 'omf.solvers.gridlabd.cosim',
	'omf.cyberAttack': 'omf.solvers.gridlabd.cyberAttack',
	# Moved into omf.solvers.
	'omf.anomalyDetection': 'omf.solvers.anomalyDetection',
	'omf.anonymization': 'omf.solvers.anonymization',
	'omf.comms': 'omf.solvers.comms',
	'omf.distNetViz': 'omf.solvers.distNetViz',
	'omf.flisr': 'omf.solvers.flisr',
	'omf.forecast': 'omf.solvers.forecast',
	'omf.geo': 'omf.solvers.geo',
	'omf.transmission': 'omf.solvers.transmission',
	'omf.weather': 'omf.solvers.weather',
	# Model types merged into a host model. Saved studies of these types open through omf.models.get_model().
	'omf.models.faultAnalysis': 'omf.models.voltageDrop',
	'omf.models.cvrStatic': 'omf.models.cvrDynamic',
	'omf.models.solarSunda': 'omf.models.solarFinancial',
	'omf.models.storageArbitrage': 'omf.models.storagePeakShave',
	'omf.models.storageDeferral': 'omf.models.storagePeakShave',
	'omf.models.forecastTool': 'omf.models.forecastLoad',
	'omf.models.microgridControl': 'omf.models.restoration',
	'omf.models.derConsumer': 'omf.models.derUtilityCost',
	'omf.models.vbatStacked': 'omf.models.vbatDispatch',
	'omf.models.gridlabMulti': 'omf.models.solarEngineering',
}

# The import system and this module add frames between the warning and the line that used the old name.
_SKIPPED_MODULES = (__name__, 'importlib', 'importlib._bootstrap', 'importlib._bootstrap_external')

# Each current module's own spec, by module name, restored after an import through an old name.
_OWN_SPECS = {}


def message(old):
	''' Explain where an old module name went. '''
	new = MOVED[old]
	if old.startswith('omf.models.'):
		text = f'{old} was merged into {new}'
	else:
		text = f'{old} moved to {new}'
	if old == 'omf.models.gridlabMulti':
		text += ', which creates the two-feeder comparison with newComparison()'
	return f'{text}. Import {new} instead; the old name will be removed after the first tagged OMF release.'


def _warn(old):
	''' Report the warning at the caller's line, as stacklevel does for a plain function. '''
	frame = sys._getframe(1)
	# The number of frames depends on how the name was used: an import statement, importlib or an attribute.
	while frame is not None and frame.f_globals.get('__name__') in _SKIPPED_MODULES:
		frame = frame.f_back
	if frame is None:
		warnings.warn(message(old), DeprecationWarning, stacklevel=2)
		return
	callerGlobals = frame.f_globals
	warnings.warn_explicit(message(old), DeprecationWarning, frame.f_code.co_filename, frame.f_lineno,
		module=callerGlobals.get('__name__', '<string>'), registry=callerGlobals.setdefault('__warningregistry__', {}))


class _AliasFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
	''' Import an old name as the current module object, without loading a second copy. '''

	def find_spec(self, fullname, path=None, target=None):
		if fullname in MOVED:
			return importlib.util.spec_from_loader(fullname, self)
		return None

	def create_module(self, spec):
		_warn(spec.name)
		module = importlib.import_module(MOVED[spec.name])
		# The import system gives the module this alias's spec next. Keep the module's own spec to restore.
		# Another thread may be importing another old name of the same module, so its spec can be that alias's.
		if not isinstance(getattr(module.__spec__, 'loader', None), _AliasFinder):
			_OWN_SPECS[module.__name__] = module.__spec__
		return module

	def exec_module(self, module):
		module.__spec__ = _OWN_SPECS[module.__name__]

	def get_code(self, fullname):
		# python -m asks for code to run. Running a module needs its current name.
		raise ImportError(f'{fullname} moved to {MOVED[fullname]}. Run python -m {MOVED[fullname]}.', name=fullname)


def packageGetattr(package):
	''' Make "from package import oldName" and "package.oldName" give the current module, with the same warning. '''
	def __getattr__(name):
		old = f'{package}.{name}'
		if old in MOVED:
			# Importing sets the attribute on the package, so later lookups find the module directly.
			return importlib.import_module(old)
		raise AttributeError(f'module {package!r} has no attribute {name!r}')
	return __getattr__


# Search after the path finders so that a module file with the same name always takes precedence.
if not any(isinstance(finder, _AliasFinder) for finder in sys.meta_path):
	sys.meta_path.append(_AliasFinder())
