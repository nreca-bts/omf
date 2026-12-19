# REopt for OMF

OMF starts a fresh Julia process for each solve. Linux x86-64, Windows
x64 and macOS (Apple Silicon or Intel) use Julia 1.10.10. The Julia
manifest pins REopt 0.59.2, JuMP 1.17.0 and HiGHS 1.7.5.

## Building the system image

`install_reopt_jl()` runs automatically on first use. It downloads the
runtime if needed and installs the dependencies in `REoptSolver`.
PackageCompiler precompiles the project once and builds a single generic
CPU target. The sample workload uses fixed local solar and grid series in
a temporary directory. Normal runs still use the scenario's resource data.

The installer records the runtime version and install mode in
`instantiated.txt`. Delete this marker after editing the Julia sources,
manifest or workload to force a rebuild. An older or package-only marker
cannot authorize a system image from a different Julia runtime.
`OMF_REOPT_BUILD_SYSIMAGE=0` selects the package-only path in `run_reopt_jl`.

To time a clean install and compare the same annual study in two Linux
checkouts, run these commands from the newer checkout with Python 3.11+.

```sh
python scripts/benchmark_reopt.py run /path/to/older/checkout base.json
python scripts/benchmark_reopt.py run . candidate.json
python scripts/benchmark_reopt.py compare base.json candidate.json
```

The benchmark uses temporary Julia depots and fresh solver processes.
Installation requires network access. The comparison checks sizes, lifecycle
costs, hourly dispatch, charge state and 8,760 outage starts with fixed inputs.
Use `--installed` on a run to time just the solve with an existing image.

## Usage

```
__init__.py:
-> run_reopt_jl(path, inputFile="", default=False, outages=False, microgrid_only=False, max_runtime_s=None, run_with_sysimage=True)
```

General paramters:
- path: directory containing inputFile ; output files written here as well
- inputFile: json file containing REopt API input information
    - if this file is not converted for REopt.jl -> set convert=True
- loadFile: csv load file for the given input file
    - if empty: assumes that the csv load path within inputFile is already set
    - otherwise: the path is set to path/loadFile 
- outages: if True, runs outage simulation, otherwise doesn't
- microgrid_only: if True runs without grid, otherwise runs as normal
    *only used within REopt.jl currently (not API)
- `max_runtime_s` sets the time limit per solve. The default is `None`.
- run_with_sysimage: if True, runs with reopt_jl.so (builds beforehand if necessary), otherwise runs by loading REoptSolver project

A grid-connected study needs feasible solutions for both the proposed design and the existing system. In `results.json`, check `status` for the design and `status_bau` for the baseline. An off-grid study has no baseline.

- `optimal` means the solver met its optimality tolerance.
- `timed-out` and `suboptimal` identify feasible solutions retained at a time or other supported solver limit. A lower cost may be possible.
- `error` means there is no usable result. Check `Messages` before retrying.

Each case also records its JuMP `termination_status`, `primal_status` and, when available, fractional `relative_gap`. Baseline fields have the suffix `_bau`.

Testing parameters:
- default: if True, sets inputFile to default values found in julia_default.json, uses given inputFile otherwise

Examples:
``` 
>>> run_reopt_jl(currentDir, inputFile="Scenario_test_POST.json") 
```
writes ouput file from REopt.jl to "currentDir/results.json"

``` 
>>> run_reopt_jl(currentDir, default=True) 
```
uses julia_default.json as input and writes ouput file from REopt.jl to "currentDir/results.json" 

``` 
>>> run_reopt_jl(currentDir, inputFile="Scenario_test_POST.json", outages=True) 
```
writes ouput file from REopt.jl to "currentDir/results.json" and
writes outage output fie to "currentDir/resultsResilience.json"
