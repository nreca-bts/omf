"""Measure REopt on Linux using this same script for both revisions.

    python scripts/benchmark_reopt.py run /path/to/base base.json
    python scripts/benchmark_reopt.py run . candidate.json
    python scripts/benchmark_reopt.py compare base.json candidate.json

Each run builds in a fresh directory and depot. Use --installed with a checkout
or reopt_jl directory to measure just the solve with an existing image. The
installer needs network access. The verification scenario uses fixed data.
"""

import argparse
import json
import math
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tempfile
import time
import venv


def scenario():
    # Nightly grid charging, a daily price spike and a two-hour evening outage.
    # Separate cheap and expensive hours avoid interchangeable dispatch schedules.
    solar = [0] * 6 + [0.1, 0.25, 0.45, 0.65, 0.8, 0.9, 0.9, 0.8, 0.65, 0.45, 0.25, 0.1] + [0] * 6
    rates = [0.03] + [0.2] * 18 + [0.8] + [0.2] * 4
    return {
        "Site": {"latitude": 39.7817, "longitude": -89.6501},
        "ElectricLoad": {"loads_kw": [100.0] * 8760, "year": 2017, "critical_load_fraction": 0.5},
        "ElectricTariff": {"tou_energy_rates_per_kwh": rates * 365},
        "ElectricUtility": {"emissions_factor_series_lb_CO2_per_kwh": [1.0],
                            "renewable_energy_fraction_series": [0.2],
                            "outage_start_time_step": 20, "outage_end_time_step": 21},
        "PV": {"max_kw": 40, "installed_cost_per_kw": 1000, "production_factor_series": solar * 365},
        "ElectricStorage": {"min_kw": 4, "max_kw": 10, "min_kwh": 5, "max_kwh": 10,
                            "installed_cost_per_kw": 100, "installed_cost_per_kwh": 100},
        "Generator": {"only_runs_during_grid_outage": True, "fuel_avail_gal": 100},
    }


def results(folder):
    data = json.loads((folder / "results.json").read_text())
    resilience = json.loads((folder / "resultsResilience.json").read_text())
    if data["status"] != "optimal":
        raise ValueError(f"Unexpected solve status {data['status']}")
    sizes = {"PV kW": data["PV"]["size_kw"], "generator kW": data["Generator"]["size_kw"],
             "storage kW": data["ElectricStorage"]["size_kw"], "storage kWh": data["ElectricStorage"]["size_kwh"]}
    costs = {name: data["Financial"][name] for name in ("lcc", "lcc_bau", "npv")}
    hourly = {"outage hours": resilience["resilience_by_time_step"],
              "storage SOC": data["ElectricStorage"]["soc_series_fraction"],
              "storage to load": data["ElectricStorage"]["storage_to_load_series_kw"]}
    for tech in ("PV", "Generator", "ElectricUtility"):
        hourly[tech + " to load"] = data[tech]["electric_to_load_series_kw"]
    if not all(value > 0 for value in sizes.values()):
        raise ValueError(f"Expected all technologies in the solution, got {sizes}")
    for name, values in hourly.items():
        if len(values) != 8760 or not all(map(math.isfinite, values)) or max(values) <= 0:
            raise ValueError(f"Missing or invalid {name} series")
    print(sizes, costs)
    return {**sizes, **costs, **hourly}


def timed(command):
    start = time.perf_counter()
    process = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    elapsed = time.perf_counter() - start
    if process.returncode:
        # A legacy build may log a resource URL containing its API key.
        print(re.sub(r"[a-zA-Z0-9_-]{32,}", "[redacted]", process.stdout)[-4000:])
        process.check_returncode()
    return elapsed


def run(source, folder, installed):
    solver = source if source.name == "reopt_jl" else source / "omf/solvers/reopt_jl"
    build = None
    if not installed:
        solver = shutil.copytree(solver, folder / "reopt_jl",
                                 ignore=shutil.ignore_patterns("instantiated.txt", "reopt_jl.so", "julia-*"))
        # The legacy installer also runs pip3. Keep its packages out of the caller's Python.
        venv.create(folder / "env", with_pip=True)
        os.environ.update(HOME=str(folder), JULIA_DEPOT_PATH=str(folder / "depot"),
                          OMF_JULIA_HOME=str(folder / "runtime"), PATH=f"{folder}/env/bin:{os.environ['PATH']}")
        print("Building REopt in a fresh depot", flush=True)
        build = timed(["python3", "-c", "import runpy, sys; "
                       "sys.exit(runpy.run_path(sys.argv[1])['install_reopt_jl']() is not True)",
                       str(solver / "__init__.py")])
    module = runpy.run_path(str(solver / "__init__.py"))
    image = solver / "reopt_jl.so"
    if not image.is_file() or not module["_ensure_julia_on_path"]():
        raise RuntimeError("A matching Julia runtime and REopt system image are required")
    (folder / "Scenario_test_POST.json").write_text(json.dumps(scenario()))
    solve = timed(["julia", "--startup-file=no", f"--sysimage={image}", "-e",
                   'using .REoptSolver; REoptSolver.run(ARGS[1], true, false, nothing, "offline", 0.05, 0)',
                   str(folder)])
    report = {"julia": module["JULIA_VERSION"], "build_s": build, "solve_s": solve,
              "image_bytes": image.stat().st_size}
    print(report)
    return {**report, "results": results(folder)}


def compare(base, candidate):
    before, after = base["results"], candidate["results"]
    if before.keys() != after.keys() or not before:
        raise ValueError("Result fields differ or are empty")
    count = 0
    for name, expected in before.items():
        observed = after[name]
        if not isinstance(expected, list):
            expected, observed = [expected], [observed]
        for i, (a, b) in enumerate(zip(expected, observed, strict=True)):
            if not math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-6):
                raise ValueError(f"{name}[{i}] differs: {a} vs {b}")
            count += 1
    print(f"Matched {count} values (relative tolerance 1e-9, absolute tolerance 1e-6)")
    for metric in ("build_s", "solve_s", "image_bytes"):
        a, b = base[metric], candidate[metric]
        if a and b:
            print(f"{metric} {a:.2f} -> {b:.2f} ({b/a-1:+.1%}, {a/b:.2f}x)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=("run", "compare"))
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    parser.add_argument("--installed", action="store_true")
    args = parser.parse_args()
    if args.mode == "compare":
        compare(json.loads(args.first.read_text()), json.loads(args.second.read_text()))
    else:
        with tempfile.TemporaryDirectory() as temp:
            report = run(args.first.resolve(), Path(temp), args.installed)
            args.second.write_text(json.dumps(report, allow_nan=False))
