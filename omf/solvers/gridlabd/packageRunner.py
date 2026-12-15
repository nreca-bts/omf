'''
Run a GridLAB-D model with the gridlabd Python package, which provides GridLAB-D 6 as a library with no gridlabd command:

	python packageRunner.py [--version] model.glm [options]

omf.solvers.gridlabd starts this script in a model's folder in place of the gridlabd command, and it behaves as that command
does for OMF: GridLAB-D writes its messages to standard error and its profile to standard output, the model's recorders write
their files to the folder, and the exit status is 0 only after a complete run. Options, such as -w, which toggles warnings, are
those of the gridlabd command.
'''
import sys

# GridLAB-D 4.0 exits with this status when a simulation stops early, for example when the power flow does not converge.
_SIMULATION_FAILED = 2

def main(arguments):
	''' Run the model that arguments name, with the gridlabd command's options, and return the exit status. GridLAB-D's library
	exits the process itself after a complete run and on a rejected command line. '''
	if '--version' in arguments:
		from importlib.metadata import version
		print(f'GridLAB-D {version("gridlabd")} (gridlabd Python package)', flush=True)
		return 0
	models = [arg for arg in arguments if arg.lower().endswith('.glm') and not arg.startswith('-')]
	if len(models) != 1:
		print('ERROR    : name one .glm model to run.', file=sys.stderr, flush=True)
		return 1
	import gridlabd
	# The default process-isolated wrapper would start a second Python process. This script is already one, and cancelling a
	# model run stops this process.
	gld = gridlabd.DirectGridLabD()
	gld.enable_message_capture(False)
	# GridLAB-D 6 reads the model from the first argument and the options after it.
	if gld.load_glm(models + [arg for arg in arguments if arg not in models]) != gridlabd.GLDErrorCode.SUCCESS:
		return 1
	# Otherwise GridLAB-D 6 writes a _checkpoint.json copy of the model to the folder after each run.
	gld.set_global('checkpoint_type', 'NONE')
	status = gld.run()
	sys.stdout.flush()
	sys.stderr.flush()
	if status != gridlabd.GLDErrorCode.SUCCESS:
		# The library's exit after a failed run reports success.
		return _SIMULATION_FAILED
	# Finalize the objects and print the profile, as the command does, then exit with GridLAB-D's status.
	gld.exit_gld('')
	return 0

if __name__ == '__main__':
	# Python puts this script's folder first on the import path. Take it off, so that only the installed gridlabd package can
	# answer the import, whatever files the model folder or this one holds.
	del sys.path[0]
	sys.exit(main(sys.argv[1:]))
