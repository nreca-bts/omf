"""Run restoration studies with PowerModelsONM 4 and the open-source HiGHS solver."""

import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

_SOURCE = Path(__file__).resolve().parent


def _project():
	"""Keep Julia's mutable manifest outside the installed Python package."""
	return Path(os.environ.get('OMF_ONM_PROJECT', '~/.cache/omf/onm-4.0')).expanduser().resolve()


def _julia():
	name = 'julia.exe' if os.name == 'nt' else 'julia'
	for variable in ('OMF_JULIA_BINDIR', 'JULIA_BINDIR', 'OMF_JULIA_HOME', 'JULIA_HOME'):
		if os.environ.get(variable):
			folder = Path(os.environ[variable]).expanduser()
			candidate = folder / ('bin' if variable.endswith('HOME') else '') / name
			if candidate.is_file():
				return str(candidate)
	# Also recognize the Julia runtime installed by OMF's REopt setup.
	cache = Path.home() / '.cache/omf'
	return (shutil.which(name) or shutil.which(name, path=str(cache / 'julia-1.10.10/bin'))
		or shutil.which(name, path=str(cache / 'julia-1.9.4/bin')))


def _run(*args):
	executable = _julia()
	if not executable:
		raise RuntimeError('Install Julia 1.9 or newer and put julia on PATH or set OMF_JULIA_BINDIR.')
	subprocess.run([executable, '--startup-file=no', f'--project={_project()}', *args], check=True)


def check_instantiated():
	"""Ignore stale ONM 3 markers or a failed first package installation."""
	project = _project()
	return ((project / 'Manifest.toml').is_file() and (project / 'Project.toml').is_file()
		and (project / 'Project.toml').read_bytes() == (_SOURCE / 'Project.toml').read_bytes()
		and (project / 'instantiated.txt').is_file()
		and (project / 'instantiated.txt').read_text() == _julia())


def install_onm(target=None):
	"""Instantiate OMF's Julia project on any platform with Julia installed."""
	project = _project()
	project.mkdir(parents=True, exist_ok=True)
	marker = project / 'instantiated.txt'
	marker.unlink(missing_ok=True)
	shutil.copyfile(_SOURCE / 'Project.toml', project / 'Project.toml')
	_run('-e', 'import Pkg; Pkg.instantiate(); import PowerModelsONM, PowerModelsDistribution, HiGHS, JSON')
	marker.write_text(_julia())


def run_julia_script(juliaStr: str, cleanFileFormatting=True):
	"""Run trusted Julia code in the same environment as the ONM adapter."""
	with tempfile.TemporaryDirectory() as folder:
		script = Path(folder, 'script.jl')
		script.write_text(juliaStr.replace('\\', '/') if cleanFileFormatting else juliaStr, encoding='utf-8')
		_run(str(script))


def _request(action, output, **params):
	with tempfile.TemporaryDirectory() as folder:
		path = Path(folder, 'request.json')
		params.update(action=action, output=os.fspath(output))
		path.write_text(json.dumps(params, allow_nan=False), encoding='utf-8')
		_run(str(_SOURCE / 'runner.jl'), str(path))
	if not Path(output).is_file():
		raise RuntimeError(f'PowerModelsONM did not write {output}.')


def build_settings_file(circuitPath='circuit.dss', settingsPath='settings.json', loadPrioritiesFile='',
		microgridTaggingFile='', max_switch_actions=1, vm_lb_pu=0.9, vm_ub_pu=1.1,
		sbase_default=1000.0, line_limit_mult='Inf', vad_deg=5.0):
	"""Build ONM 4 settings, preserving user load priorities and microgrid IDs."""
	custom = {'settings': {'sbase_default': float(sbase_default)}}
	if loadPrioritiesFile:
		priorities = json.loads(Path(loadPrioritiesFile).read_text(encoding='utf-8-sig'))
		custom['load'] = {name: {'priority': float(value)} for name, value in priorities.items()}
	if microgridTaggingFile:
		tags = json.loads(Path(microgridTaggingFile).read_text(encoding='utf-8-sig'))
		custom['bus'] = {name: {'microgrid_id': str(value)} for name, value in tags.items()}
	limit = float(line_limit_mult)
	_request('settings', settingsPath, network=os.fspath(circuitPath), custom=custom,
		max_switch_actions=int(max_switch_actions), vm_lb_pu=float(vm_lb_pu), vm_ub_pu=float(vm_ub_pu),
		line_limit_mult=None if limit == math.inf else limit, vad_deg=float(vad_deg))


def build_events_file(circuitPath='circuit.dss', eventsPath='events.json', custom_events='',
		default_switch_state='PMD.OPEN', default_switch_dispatchable='PMD.NO', default_switch_status='PMD.ENABLED'):
	"""Build switch events from the circuit and an optional JSON event array."""
	events = json.loads(Path(custom_events).read_text(encoding='utf-8-sig')) if custom_events else []
	state = default_switch_state.removeprefix('PMD.')
	if state not in ('OPEN', 'CLOSED'):
		raise ValueError('Switch state must be PMD.OPEN or PMD.CLOSED.')
	dispatchable = {'PMD.YES': True, 'PMD.NO': False}[default_switch_dispatchable]
	status = {'PMD.ENABLED': 1, 'PMD.DISABLED': 0}[default_switch_status]
	_request('events', eventsPath, network=os.fspath(circuitPath), custom=events, state=state,
		dispatchable=dispatchable, status=status)


def _flag(value):
	"""Accept both booleans and the legacy Julia literal strings."""
	if isinstance(value, bool):
		return value
	if isinstance(value, str) and value.lower() in ('true', 'false'):
		return value.lower() == 'true'
	raise ValueError('Expected true or false.')


def run_onm(circuitPath='circuit.dss', settingsPath='settings.json', outputPath='onm_out.json',
		eventsPath='events.json', faultsPath='', gurobi='false', verbose='true', fixSmallNumbers='true',
		applySwitchScores='true', skipList='["faults","stability"]', prettyPrint='true',
		optSwitchFormulation='lindistflow', optSwitchSolver='mip_solver', optSwitchAlgorithm='global',
		optSwitchProblem='block', optDispFormulation='lindistflow', optDispSolver='mip_solver', mip_solver_gap=0.05):
	"""Run switching and dispatch with ONM 4's nested settings and HiGHS."""
	if _flag(gurobi):
		raise ValueError('OMF uses HiGHS. Set gurobi=false.')
	gap = float(mip_solver_gap)
	if not 0 <= gap <= 1:
		raise ValueError('The relative MIP gap must be between zero and one.')
	skip = json.loads(skipList) if isinstance(skipList, str) else skipList
	algorithm = {'global': 'full-lookahead', 'iterative': 'rolling-horizon'}.get(optSwitchAlgorithm, optSwitchAlgorithm)
	args = {'network': os.fspath(circuitPath), 'settings': os.fspath(settingsPath), 'output': os.fspath(outputPath),
		'events': os.fspath(eventsPath), 'faults': os.fspath(faultsPath)}
	overrides = {
		'solvers': {'useGurobi': False, 'useKNITRO': False, 'HiGHS': {'mip_rel_gap': gap}},
		'options': {
			'problem': {'skip': skip, 'operations-formulation': optSwitchFormulation,
				'operations-solver': optSwitchSolver, 'operations-algorithm': algorithm,
				'operations-problem-type': optSwitchProblem, 'dispatch-formulation': optDispFormulation,
				'dispatch-solver': optDispSolver},
			'data': {'fix-small-numbers': _flag(fixSmallNumbers)},
			'objective': {'enable-switch-state-open-cost': _flag(applySwitchScores)},
			'outputs': {'pretty-print': _flag(prettyPrint), 'log-level': 'info' if _flag(verbose) else 'warn'},
		},
	}
	_request('solve', outputPath, args=args, overrides=overrides)


# Compatibility with existing restoration callers.
_run_julia_script_toBeTested = run_julia_script
_build_settings_file_toBeTested = build_settings_file
_run_onm_toBeTested = run_onm
