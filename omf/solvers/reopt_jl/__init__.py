"""
Install, configure, and run local Julia REopt workflows for OMF optimization models.
"""

import json, time
import errno, hashlib
import math
import os, platform, shutil, tempfile
import random
import subprocess
from contextlib import contextmanager
from os.path import join as pJoin
from pathlib import Path


thisDir = str(os.path.abspath(os.path.dirname(__file__)))
JULIA_VERSION = '1.10.10'
JULIA_SERIES = JULIA_VERSION.rsplit('.', 1)[0]
JULIA_CACHE_HOME = os.path.normpath(os.path.expanduser(os.environ.get(
	'OMF_JULIA_HOME',
	pJoin('~', '.cache', 'omf', f'julia-{JULIA_VERSION}')
)))

def _env_flag_false(name):
	"""
	Internal helper for env flag false processing.
	"""
	value = os.environ.get(name)
	return value is not None and value.lower() in ('0', 'false', 'no', 'off')

def _julia_executable_name():
	"""
	Internal helper for julia executable name processing.
	"""
	return 'julia.exe' if platform.system() == 'Windows' else 'julia'

def _julia_version_matches(julia_executable):
	"""
	Internal helper for julia version matches processing.
	"""
	try:
		version_check = subprocess.run([julia_executable, '--version'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True)
		return version_check.returncode == 0 and version_check.stdout.strip() == f'julia version {JULIA_VERSION}'
	except OSError:
		return False

def _prepend_to_path(path):
	"""
	Internal helper for prepend to path processing.
	"""
	path = os.path.abspath(os.path.expanduser(path))
	path_entries = os.environ.get('PATH', '').split(os.pathsep)
	os.environ['PATH'] = os.pathsep.join([path] + [entry for entry in path_entries if entry and entry != path])

def _julia_bin_candidates():
	"""
	Internal helper for julia bin candidates processing.
	"""
	candidates = []
	for env_name in ('OMF_JULIA_BINDIR', 'JULIA_BINDIR'):
		if os.environ.get(env_name):
			candidates.append(os.environ[env_name])
	for env_name in ('OMF_JULIA_HOME', 'JULIA_HOME'):
		if os.environ.get(env_name):
			candidates.append(pJoin(os.environ[env_name], 'bin'))
	candidates += [
		pJoin(JULIA_CACHE_HOME, 'bin'),
		pJoin(thisDir, f'julia-{JULIA_VERSION}', 'bin'),
		'/usr/local/bin'
	]
	return candidates

def _julia_on_path():
	"""
	Internal helper for julia on path processing.
	"""
	julia_executable = shutil.which('julia')
	return julia_executable is not None and _julia_version_matches(julia_executable)

def _ensure_julia_on_path():
	"""
	Internal helper for ensure julia on path processing.
	"""
	if _julia_on_path():
		return True
	executable_name = _julia_executable_name()
	for bin_dir in _julia_bin_candidates():
		julia_executable = pJoin(os.path.expanduser(bin_dir), executable_name)
		if os.path.isfile(julia_executable) and _julia_version_matches(julia_executable):
			_prepend_to_path(bin_dir)
			return True
	return False

def _run_install_commands(commands):
	"""
	Internal helper for run install commands processing.
	"""
	for command in commands:
		exit_code = os.system(command)
		if exit_code != 0:
			raise RuntimeError(f"reopt_jl install command failed with exit code {exit_code}: {command}")

def make_julia_script_file(juliaStr : str, cleanFileFormatting = True):
	''' Creates a Julia File containing the script in juliaStr, cleans up file location formatting (optional), and returns:
	
		A string containing the file location

		A string containing a command to delete that file formatted depending on the operating system. 

		Leads to far fewer permissions and formatting issues than running a julia script directly in a commandline command
	'''
	if cleanFileFormatting:
		juliaStr = juliaStr.replace('\\','/')
	# - mkstemp creates the file exclusively (O_EXCL), so two processes can never end up sharing one script file. The previous time.time() suffix was not
	#   unique because forked workers that start together (e.g. MicrogridUP running one REopt job per microgrid) produced identical timestamps, so one
	#   worker's script overwrote another's before Julia read it and both Julia processes ran the same scenario
	fileDescriptor, juliaFileLocation = tempfile.mkstemp(prefix='temp_julia_script_', suffix='.jl', dir=thisDir)
	with os.fdopen(fileDescriptor, 'w') as juliaFile:
		juliaFile.write(juliaStr)

	OSName = platform.system()
	if OSName in ['Darwin','Linux']:
		delCommand = f'rm "{juliaFileLocation}"'
	elif OSName == 'Windows':
		delCommand = f'del "{juliaFileLocation}"'
	else:
		raise Exception("Operating System is not Darwin, Linux, or Windows")
	
	return juliaFileLocation, delCommand


def _prepare_julia(system):
	"""Put the selected runtime first on PATH and return its version for the install marker."""
	if _ensure_julia_on_path():
		return JULIA_VERSION
	# Linux and macOS unpack the download into JULIA_CACHE_HOME, the folder that OMF_JULIA_HOME can name. Stop if a Julia
	# of another version is there, so that two versions never mix in one folder. A julia there that prints no version,
	# such as one from a download that stopped half way, is replaced.
	julia_executable = pJoin(JULIA_CACHE_HOME, 'bin', _julia_executable_name())
	if system in ('Darwin', 'Linux') and os.path.isfile(julia_executable):
		try:
			found = subprocess.run([julia_executable, '--version'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True).stdout.strip()
		except OSError:
			found = ''
		if found and found != f'julia version {JULIA_VERSION}':
			raise RuntimeError(f'Julia {JULIA_VERSION} was not installed into {JULIA_CACHE_HOME} because that folder holds {found}. '
				f'Set OMF_JULIA_HOME to a folder with Julia {JULIA_VERSION} or to an empty folder for the download.')
	if system == 'Darwin':
		# Homebrew's current Julia can differ from the version in the manifest.
		# Use the same per-user cache as Linux and leave system Julia untouched.
		arch = 'aarch64' if platform.machine() in ('arm64', 'aarch64') else 'x64'
		suffix = 'macaarch64' if arch == 'aarch64' else 'mac64'
		url = f'https://julialang-s3.julialang.org/bin/mac/{arch}/{JULIA_SERIES}/julia-{JULIA_VERSION}-{suffix}.tar.gz'
		with tempfile.TemporaryDirectory() as tmp:
			archive = pJoin(tmp, 'julia.tar.gz')
			os.makedirs(JULIA_CACHE_HOME, exist_ok=True)
			subprocess.run(['curl', '-fL', '-o', archive, url], check=True)
			subprocess.run(['tar', '-xzf', archive, '-C', JULIA_CACHE_HOME, '--strip-components', '1'], check=True)
		_prepend_to_path(pJoin(JULIA_CACHE_HOME, 'bin'))
	elif system == 'Linux':
		archive = f'julia-{JULIA_VERSION}-linux-x86_64.tar.gz'
		url = f'https://julialang-s3.julialang.org/bin/linux/x64/{JULIA_SERIES}/{archive}'
		_run_install_commands([
			'command -v wget >/dev/null || sudo apt-get -y install wget',
			f'mkdir -p "{JULIA_CACHE_HOME}"',
			f'wget -q -O "/tmp/{archive}" {url}',
			f'tar -xzf "/tmp/{archive}" -C "{JULIA_CACHE_HOME}" --strip-components 1'
		])
		_prepend_to_path(pJoin(JULIA_CACHE_HOME, 'bin'))
	elif system == 'Windows':
		archive = f'julia-{JULIA_VERSION}-win64.zip'
		url = f'https://julialang-s3.julialang.org/bin/winnt/x64/{JULIA_SERIES}/{archive}'
		_run_install_commands([
			f'curl -fL -o "{pJoin(thisDir, archive)}" {url}',
			f'tar -xf "{pJoin(thisDir, archive)}" -C "{thisDir}"'
		])
		_prepend_to_path(pJoin(thisDir, f'julia-{JULIA_VERSION}', 'bin'))
	else:
		raise ValueError(f'No installation script available yet for {system}')
	if not _julia_on_path():
		raise RuntimeError(f'Could not start Julia {JULIA_VERSION} after installation.')
	return JULIA_VERSION


def _sysimage_sources(root):
	"""Return the marker line that names the sources of a system image built now.
	It is a SHA-256 digest of the path under root and the bytes of each file that the build reads. These are the REoptSolver
	project, manifest and Julia files, and the precompile workload with the two test files that it runs."""
	patterns = ('REoptSolver/Project.toml', 'REoptSolver/Manifest.toml', 'REoptSolver/**/*.jl', 'precompile_reopt.jl',
		'testFiles/julia_default.json', 'testFiles/loadShape.csv')
	digest = hashlib.sha256()
	for name in sorted(path.relative_to(root).as_posix() for pattern in patterns for path in root.glob(pattern)):
		digest.update(name.encode() + b'\0' + hashlib.sha256((root / name).read_bytes()).digest())
	return 'sources ' + digest.hexdigest()

@contextmanager
def _install_lock(root):
	"""Let one process at a time install Julia and REopt for the package folder root. The others wait here for their turn.
	The lock is on the file root/install.lock, and the operating system drops it when its process ends, even after a crash,
	so a file left behind never blocks a later install. Linux and macOS use flock. Windows locks the first byte of the file
	with msvcrt.locking, whose LK_LOCK mode gives up with EDEADLOCK after ten tries a second apart, so it is called again."""
	try:
		fd = os.open(root / 'install.lock', os.O_RDWR | os.O_CREAT)
	except OSError:
		# A package folder that cannot be written, by this user or because its file system is read only, still has the file that the
		# installing user left there, and it is locked read only. Where no such file is, nothing can be installed here and there is no
		# install of another user to wait for, so there is no lock.
		try:
			fd = os.open(root / 'install.lock', os.O_RDONLY)
		except OSError:
			yield
			return
	try:
		if platform.system() == 'Windows':
			import msvcrt
			while True:
				try:
					msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
					break
				except OSError as e:
					if e.errno != errno.EDEADLOCK:
						raise
			try:
				yield
			finally:
				msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
		else:
			import fcntl
			fcntl.flock(fd, fcntl.LOCK_EX)
			yield
	finally:
		os.close(fd)

def install_reopt_jl(system: str = platform.system(), build_sysimage=True):
	"""Return True for an installed image, False for package-only mode, or None on failure."""
	root = Path(thisDir)
	marker = root / 'instantiated.txt'
	image = root / 'reopt_jl.so'
	try:
		# MicrogridUP starts one REopt process for each microgrid. Only one of them downloads Julia or builds at a time.
		# A process that waited reads the marker that the one before it wrote, and skips what that one installed.
		with _install_lock(root):
			version = _prepare_julia(system)
			installed = marker.read_text().strip() if marker.is_file() else ''
			# Older releases wrote an empty marker, and a package-only install can leave
			# an unrelated image behind. Only use an image built for this runtime.
			# The marker's second line names the sources the image was built from, so a change of them builds it again.
			sources = _sysimage_sources(root)
			if installed == f'{version} sysimage\n{sources}' and image.is_file() and image.stat().st_size:
				return build_sysimage
			if not build_sysimage and installed == f'{version} packages':
				return False
			# A build that failed for this runtime and these sources is not tried again on every run. REopt runs without the image.
			if build_sysimage and installed == f'{version} sysimage failed\n{sources}':
				print(f'The REopt system image failed to build before, so REopt runs without it. Delete {marker} to try the build again.')
				return None

			command = ['julia', '--startup-file=no', f'--project={root / "REoptSolver"}']
			if build_sysimage:
				try:
					# PackageCompiler runs its own Pkg.precompile() with --pkgimages=no.
					# Avoid a separate native compilation of the whole project beforehand.
					subprocess.run(command + ['--pkgimages=no', '-e', """
						import Pkg
						Pkg.instantiate(; allow_autoprecomp=false)
						using PackageCompiler
						PackageCompiler.create_sysimage(["REoptSolver"]; sysimage_path=ARGS[1],
							precompile_execution_file=ARGS[2], cpu_target="generic")
					""", str(image), str(root / 'precompile_reopt.jl')], check=True)
					if not image.is_file() or not image.stat().st_size:
						raise RuntimeError('PackageCompiler did not produce reopt_jl.so')
				except (subprocess.CalledProcessError, RuntimeError):
					# Record the failed build in the marker, so that later runs go straight to running without the image.
					marker.write_text(f'{version} sysimage failed\n{sources}')
					raise
				marker.write_text(f'{version} sysimage\n{sources}')
			else:
				subprocess.run(command + ['-e', 'import Pkg; Pkg.instantiate(); import REoptSolver'], check=True)
				marker.write_text(f'{version} packages')
			return build_sysimage

	except (ImportError, OSError, SystemError) as e:
		if build_sysimage:
			print(f"error while building reopt_jl.so: {e} \n attempting install again without building sysimage... ")
			return install_reopt_jl(system, build_sysimage=False)
		print(e)
	except Exception as e:
		print(e)


########################################################
#functions for converting REopt input to REopt.jl input 
#	-> used for integration testing purposes
########################################################

def init_reopt_to_julia_dict():
	''' dictionary mapping REopt variable name to REopt.jl variable name, plus necessary information on parent section & data type
		( translated variable name , section(s)(/none) , datatype(None if multiple types) )'''
	to_jl_dict = { "Site":("Site", {None}, dict),
		"latitude":("latitude",{"Site"},float),
		"longitude":("longitude",{"Site"},float),

		"ElectricTariff":("ElectricTariff", {None}, dict), 
		"wholesale_rate_us_dollars_per_kwh":("wholesale_rate", {"ElectricTariff"}, None),
		"blended_annual_rates_us_dollars_per_kwh":
		("blended_annual_energy_rate", {"ElectricTariff"}, None),
		"blended_annual_demand_charges_us_dollars_per_kw":
		("blended_annual_demand_rate", {"ElectricTariff"}, None),
		"urdb_label":("urdb_label",{"ElectricTariff"},str),

		"LoadProfile":("ElectricLoad", {None}, dict),
		"critical_loads_kw":("critical_loads_kw",{"ElectricLoad"},list),
		"critical_load_pct":("critical_load_fraction",{"ElectricLoad"}, float),
		"loads_kw":("loads_kw",{"ElectricLoad"},list), "year":("year",{"ElectricLoad"},int), 
		"loads_kw_is_net":("loads_kw_is_net",{"ElectricLoad"},bool),

		"Financial":("Financial", {None}, dict),
		"value_of_lost_load_us_dollars_per_kwh":("value_of_lost_load_per_kwh", {"Financial"}, float), 
		"om_cost_escalation_pct":("om_cost_escalation_rate_fraction", {"Financial"}, float),
		"offtaker_discount_pct":("offtaker_discount_rate_fraction",{"Financial"}, float),
		"analysis_years":("analysis_years",{"Financial"}, int),

		#PV, ElectricStorage, Wind & Generator shared variables:
		"installed_cost_us_dollars_per_kw":
		("installed_cost_per_kw", {"PV","Wind","ElectricStorage","Generator"} ,float),
		"min_kw":("min_kw", {"PV","Wind","ElectricStorage","Generator"}, float),
		"max_kw":("max_kw", {"PV","Wind","ElectricStorage","Generator"}, float), 
		"macrs_option_years":("macrs_option_years", {"PV","Wind","ElectricStorage","Generator"}, int),

		#PV, Wind, Generator shared:
		"can_export_beyond_site_load":("can_export_beyond_nem_limit", {"PV","Wind","Generator"}, bool),
		"federal_itc_pct":("federal_itc_fraction", {"PV","Wind","Generator"}, float),

		#Generator & ElectricStorage shared:
		"replace_cost_us_dollars_per_kw":("replace_cost_per_kw",{"Generator","ElectricStorage"},float),

		#PV & Generator shared:
		"can_curtail":("can_curtail", {"PV", "Generator"}, bool), 
		"existing_kw":("existing_kw", {"PV", "Generator"}, float), 
		"om_cost_us_dollars_per_kw":("om_cost_per_kw", {"PV", "Generator"}, float),

		"PV":("PV", {None}, dict),

		"Storage":("ElectricStorage", {None}, dict),
		"replace_cost_us_dollars_per_kwh":("replace_cost_per_kwh", {"ElectricStorage"}, float),
		"total_itc_percent":("total_itc_fraction", {"ElectricStorage"}, float),
		"inverter_replacement_year":("inverter_replacement_year", {"ElectricStorage"}, int),
		"battery_replacement_year":("battery_replacement_year", {"ElectricStorage"}, int), 
		"min_kwh":("min_kwh", {"ElectricStorage"}, float), 
		"max_kwh":("max_kwh", {"ElectricStorage"}, float),
		"installed_cost_us_dollars_per_kwh":("installed_cost_per_kwh", {"ElectricStorage"}, float),

		"Wind":("Wind", {None}, dict),

		"Generator":("Generator", {None}, dict),
		"generator_only_runs_during_grid_outage":("only_runs_during_grid_outage",{"Generator"}, bool),
		"fuel_avail_gal":("fuel_avail_gal", {"Generator"}, float), 
		"min_turn_down_pct":("min_turn_down_fraction", {"Generator"}, float),
		"diesel_fuel_cost_us_dollars_per_gallon":("fuel_cost_per_gallon", {"Generator"}, float),
		"emissions_factor_lb_CO2_per_gal":("emissions_factor_lb_CO2_per_gal", {"Generator"}, float),
		"om_cost_us_dollars_per_kwh":("om_cost_per_kwh", {"Generator"}, float),

		#### ElectricUtility (not used in REopt)
		"outage_start_time_step":("outage_start_time_step", {"ElectricUtility"}, int), 
		"outage_end_time_step":("outage_end_time_step", {"ElectricUtility"}, int)
	}

	#variables in reopt that aren't used in reopt.jl
	not_included_in_jl = { "outage_is_major_event", "wholesale_rate_above_site_load_us_dollars_per_kwh" }

	return (to_jl_dict, not_included_in_jl)

def check_key(key, to_jl_dict, not_included_in_jl):
	''' checks if variable name is used in REopt.jl '''
	if key in not_included_in_jl:
		return False
	elif key not in to_jl_dict:
		raise ValueError(f"Key not found in API -> Julia JSON translator: {key}")
	else:
		return True
	
# 
def check_input(key, var, to_jl_dict):
	"""Convert supported JSON values or identify the offending field."""
	if key not in to_jl_dict:
		raise ValueError(f"Key not found in API -> Julia JSON translator: {key}")
	expected = to_jl_dict[key][2]
	if expected is None:
		return var
	if expected in (float, int) and not isinstance(var, bool):
		try:
			number = expected(var)
			if expected is float and math.isfinite(number):
				return number
			if expected is int and (not isinstance(var, float) or var.is_integer()):
				return number
		except (TypeError, ValueError, OverflowError):
			pass
	elif isinstance(var, expected):
		return var
	elif expected is bool and isinstance(var, str) and var.strip().lower() in ('true', 'false'):
		return var.strip().lower() == 'true'
	raise ValueError(f"Invalid {key} in REopt input. Expected {expected.__name__}.")

def get_section(key,section,to_jl_dict):
	''' returns converted section name if used in REopt.jl '''
	section_to_jl = to_jl_dict[section][0]
	new_sections = to_jl_dict[key][1]
	if section_to_jl in new_sections:
		return section_to_jl
	elif len(new_sections) == 1 and None not in new_sections:
		return list(new_sections)[0]
	else:
		raise ValueError(f"No sections found for key: {key} in API -> Julia JSON translator")

def add_variable(section,key,value,jl_json,to_jl_dict):
	''' converts variable into REopt.jl version of variable and adds to json '''
	new_section = get_section(key,section,to_jl_dict)
	new_var_name = to_jl_dict[key][0]
	if not new_section in jl_json:
		jl_json[new_section] = dict()
	jl_json[new_section][new_var_name] = check_input(key,value,to_jl_dict)
	return jl_json

def convert_to_jl(reopt_json):
	''' converts an input json for REopt to the equivalent version for REopt.jl
			REopt json: {Scenario: { Site: {lat, lon, ElectricTariff:{}, LoadProfile:{}, etc. }}}
			REopt.jl json: { Site: { lat, lon }, ElectricTariff:{}, LoadProfile:{}, etc. } '''
	(to_jl_dict,not_included_in_jl) = init_reopt_to_julia_dict()
	new_jl_json = {}
	# Reject incomplete translations. Returning a partial scenario can discard loads or cost limits.
	if not isinstance(reopt_json, dict) or not isinstance(reopt_json.get('Scenario'), dict):
		raise ValueError("REopt input requires a Scenario object.")
	scenario = check_input('Site', reopt_json['Scenario'].get('Site'), to_jl_dict)
	for key, value in scenario.items():
		if not check_key(key, to_jl_dict, not_included_in_jl):
			continue
		if to_jl_dict[key][2] is dict:
			section = check_input(key, value, to_jl_dict)
			for sub_key, sub_value in section.items():
				if check_key(sub_key, to_jl_dict, not_included_in_jl):
					add_variable(key, sub_key, sub_value, new_jl_json, to_jl_dict)
		else:
			add_variable("Site", key, value, new_jl_json, to_jl_dict)
	return new_jl_json

##########################################################################
# run_reopt_jl 
##########################################################################

def get_randomized_api_key():
	'''returns a random API key'''
	REOPT_API_KEYS = [
		'WhEzm6QQQrks1hcsdN0Vrd56ZJmUyXJxTJFg6pn9',
		'Y8GMAFsqcPtxhjIa1qfNj5ILxN5DH5cjV3i6BeNE',
		'etg8hytwTYRf4CD0c4Vl9U7ACEQnQg6HV2Jf4E5W',
		'BNFaSCCwz5WkauwJe89Bn8FZldkcyda7bNwDK1ic',
		'L2e5lfH2VDvEm2WOh0dJmzQaehORDT8CfCotaOcf',
		'08USmh2H2cOeAuQ3sCCLgzd30giHjfkhvsicUPPf'
	]
	key_index = random.randint(0,5)
	return REOPT_API_KEYS[key_index]

#potential optional inputs (for solver): ratio_gap, threads, max_solutions, verbosity
#potential other inputs (ease of use): load csv file path ("path_to_csv") => check if "loads_kw" already exists
def run_reopt_jl(path, inputFile="", loadFile="", default=False, outages=False, microgrid_only=False, max_runtime_s=None, 
				 run_with_sysimage=True, tolerance=0.05, random_seed=None):
	''' calls 'run' function through run_reopt.jl (Julia file) '''
	if _env_flag_false('OMF_REOPT_BUILD_SYSIMAGE'):
		run_with_sysimage = False
	
	if inputFile == "" and not default:
		print("Invalid inputs: inputFile needed if default=False")
		return

	#runs reopt differently based on success of sysimage build
	built_sysimage = install_reopt_jl(build_sysimage=run_with_sysimage)

	constant_file = "Scenario_test_POST.json"
	constant_path = os.path.normpath(os.path.join(path,constant_file))

	if inputFile != constant_file:
		inputPath = os.path.normpath(os.path.join(path,inputFile))
		if default == True:
			inputPath = os.path.normpath(os.path.join(thisDir,"testFiles","julia_default.json"))
		with open(inputPath) as j:
			input_json = json.load(j)
			if default == True:
				input_json["ElectricLoad"]["path_to_csv"] = os.path.normpath(os.path.join(thisDir,"testFiles","loadShape.csv"))
			elif loadFile != "":
				input_json["ElectricLoad"]["path_to_csv"] = os.path.normpath(os.path.join(path,loadFile))
			with open(constant_path, "w") as j:
				json.dump(input_json, j)

	try:
		microgrid_only_jl = "false" if not microgrid_only else "true"
		outages_jl = "false" if not outages else "true"
		max_runtime_s_jl = "nothing" if max_runtime_s == None else max_runtime_s
		random_seed_jl = "nothing" if random_seed == None else random_seed

		api_key = get_randomized_api_key()

		if built_sysimage:
			sysimage_path = os.path.normpath(os.path.join(thisDir,"reopt_jl.so"))

			juliaStr = f'''using .REoptSolver;
				ENV["NREL_DEVELOPER_API_KEY"]="{api_key}";
				REoptSolver.run("{path}", {outages_jl}, {microgrid_only_jl}, {max_runtime_s_jl}, "{api_key}", {tolerance}, {random_seed_jl})
				'''
			juliaFileLocation, delCommand = make_julia_script_file(juliaStr)
			command = f'julia --sysimage="{sysimage_path}" "{juliaFileLocation}"'
		else:
			project_path = os.path.normpath(os.path.join(thisDir,"REoptSolver"))

			juliaStr = f'''using Pkg; Pkg.instantiate();
				import REoptSolver;
				ENV["NREL_DEVELOPER_API_KEY"]="{api_key}";
				REoptSolver.run("{path}", {outages_jl}, {microgrid_only_jl}, {max_runtime_s_jl}, "{api_key}", {tolerance}, {random_seed_jl})
				'''
			juliaFileLocation, delCommand = make_julia_script_file(juliaStr)  
			command = f'julia --project="{project_path}" "{juliaFileLocation}"'

		OSName = platform.system()
		if OSName in ['Darwin','Linux']:
			command += f' ; {delCommand}'
		elif OSName == 'Windows':
			command += f' & {delCommand}'
		else:
			raise Exception("Operating System is not Darwin, Linux, or Windows")

		# As each line becomes available, print to terminal and append to return variable.
		output = []
		process = subprocess.Popen(command, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
		for line in process.stdout:
			print(line, end="")
			output.append(line)
		return ''.join(output)
	
	except Exception as e:
		print(e)


def _test():
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	run_reopt_jl(os.path.normpath(os.path.join(thisDir,"testFiles")), default=True)

if __name__ == "__main__":
	_test()
