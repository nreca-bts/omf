## Tests
Run one module’s `_tests()` function with ```python -m omf.runAllTests omf.solvers.gridlabd.feeder``` (the dotted module name). Name several modules to run each of them and get one report of the failures.

Run the integration suite with `python -m omf.runAllTests`, the Python unit tests with `python -m unittest discover -s tests` and the JavaScript tests with `node --test` from the `tests` directory. Leave a module out of the integration suite with `--exclude` and its dotted name. Every discovered module with a `_tests()` runs in the suite, except on Windows, where the suite leaves out the modules listed in `NO_WINDOWS_SUPPORT` in `omf/runAllTests.py`. A test that needs an optional package, such as TensorFlow for forecastLoad's neural networks or CVXPY for solarDisagg, runs the parts it can and prints what it skipped.

GitHub Actions runs the OMF Tests workflow (`.github/workflows/omf-tests.yml`) on every push to master and every pull request:

- **Ubuntu 24.04, Python 3.11:** the Python tests in `tests/` against the installed package, the Node tests, and the full integration suite, including microgridDesign's REopt run with a cached Julia system image.
- **Ubuntu 24.04, Python 3.12:** the same Python tests and the integration suite without microgridDesign, the only module test that runs REopt.
- **Windows, Python 3.11:** the `--smoke` check, then the module tests of opendss, gldToDss, voltageDrop, derInterconnection, hostingCapacity, transmission, pvWatts and storagePeakShave, which need no GridLAB-D, SPLAT, Julia or network access. Other models are not run on Windows.

A failure in any job fails the workflow, and the release workflow needs a passing run on the master commit. The macOS job is commented out in the workflow. Python 3.13 is not tested, because OMF requires NumPy 1.x, which has no wheels for Python 3.13. **If the build breaks, the code must be fixed or the changes rolled back within 24 hours**.

## Static files and model inputs

Flask serves the contents of `omf/static/` publicly. Keep private settings outside the repository. The service unit and bundled installers live in `omf/deployment/`.

| Directory under `omf/static/` | What belongs there |
| --- | --- |
| `examples/<subject>/` | Model defaults, sample circuits and data that users can try. Use lowercase words separated by hyphens. Name the case, measurements or distinguishing conditions, as in `feeders/ieee-13-triplex.glm`. Reuse a shared input when several models need the same data. |
| `data/` | Geographic, weather and transportation reference data used by the application. |
| `publicFeeders/` | Circuits offered in the feeder picker. The file stem is the name users see. |
| `templates/` | Starter networks, feeders and GridLAB-D schedule files. Keep names used in simulator includes. |
| `js/`, `css/`, `images/` | OMF scripts, styles and images. The map editor keeps its versioned modules in `geoJsonMap/`. |
| `vendor/` | Third-party assets, grouped by library and version. Preserve their internal file names and licenses. |

Pass paths relative to `examples/` in the `files` argument to `__neoMetaModel__.new()`. OMF copies each example into the new study under its own input name. A study can therefore keep `input_demandCurve.csv` when the example changes. See the [model tutorial](Dev-~-How-to-Create-Your-First-Model-Type.md).

Put automated Python checks in `tests/test_<subject>.py` and their private fixtures in `tests/fixtures/<subject>/`. Use `tests/fixtures/invalid-inputs/` for deliberate input errors. The feeder editor loads its browser tests only for an administrator on the editor’s `/test` route.

Run `python -m unittest tests.test_static_assets tests.test_model_catalog` to check file names, browser links, templates and study creation.

## Upgrading Plotly.js

Ten model pages load the local `static/vendor/plotly/plotly-1.50.1.min.js` bundle. Keep `plotlyJson` writing ordinary arrays so a rollback can still read new runs. For saved figures, `parsePlotlyFigure` in `static/js/omf.js` decodes Plotly.py 6+ binary x/y vectors in memory. Leave `allOutputData.json` unchanged.

| Model pages | What to compare before switching bundles |
|---|---|
| `hostingCapacity`, `hostingExpansion` | Check full figures for histogram counts, grouped bars, bus order, line overlays and hover units. |
| `smartSwitching`, `outageCost` | Check both distribution subplots, stacked outage timelines, empty results and older trace lists with a separate layout. |
| `restoration` | Test full figures and separate traces and layouts, including each microgrid's generation stack, outage incidence and histograms. |
| `anomalyDetector` | Check the bar heights and outlier markers from trace lists without a layout. |
| `derUtilityCost`, `wteFeasibility`, `microgridDesign`, `solarDisagg` | Pair each trace list with its layout. Check timestamps, stacked generation, secondary axes and optional scenario or meter plots. |

Test a pinned local candidate alongside 1.50.1 using saved and fresh outputs. In Chromium, 4.1.1 dropped plain string chart and axis titles that 1.50.1 displayed. Both versions displayed `{text: "Power (kW)"}`. Normalize legacy titles on read before switching. Run `python -m unittest tests.test_plotly_json` and `node --test tests/plotlyFigure.test.cjs`, then compare rendered values, labels and print views offline on all ten pages. Switch the script paths together and retain the old bundle for rollback.

## Coding Style Guide

1. Spaces or tabs? Tabs.
2. Single quotes or double? Single.
3. Module, function, class, etc. names? camelCase for all names. InitialCapsCase for class names.
4. Zero trailing spaces.
5. Every function, module and class needs a docstring inside triple quotes.
6. Remove the #!/bin/python because nobody's running this stuff as shell scripts.
7. Use unicode literals e.g. & # x2192; instead of →.
8. Variable name lengths? Aim for shorter. Do not use uncommon abbreviations. This is tricky and a judgment call.
Then document the conventions and clean up the code to match them.
9. Indenting dictionaries or long lists? See longDict below.
10. Nesting functions: try not to do it. This is tricky and a judgment call.

```python
longDict = {
    'item':3,
    'other': {
        'x':3
        'z':2 },
    ...
    'end':6 }
```

## System Architecture

**/omf/** - Packaging and installation files.

**/omf/omf/** - The Python package contains the web application, model registry and test runner. Shared analysis tools live in `omf.solvers`.

**/omf/web.py** - The web server code. Each function maps a url (e.g. omf.coop/listAnalayses) to python code that generates the result.

**/omf/omf/templates** - HTML templates for shared interfaces e.g. the home screen, the login screen, the circuit editor.

**/omf/omf/static/** - Flask serves OMF scripts from `js/`, styles from `css/`, images from `images/` and versioned third-party libraries from `vendor/`. The distribution and transmission editors use different jQuery versions. Declare their scripts, styles and images through `templates/viewerAssets.html` so Flask links to the same assets that `_viewer.py` embeds in standalone HTML. Check both exports with `python -m unittest tests.test_solver_packages`.

**/omf/omf/solvers/** - Solver packages and the libraries that support them. Import `weather`, `forecast`, `comms` and `transmission` from `omf.solvers`. The transmission solver converts networks, while `omf.models.transmission` runs the study. Use `omf.omfDir` to locate shared templates, static files and reference data.

Import mapping and feeder tools with `from omf.solvers import geo, distNetViz, anonymization`. Use `geo` for coordinates and GeoJSON, `distNetViz` for standalone feeder diagrams and `anonymization` to remove identifying details from circuit data. The `anomalyDetector` model uses `omf.solvers.anomalyDetection` to flag unusual readings. The `outageCost` model uses `omf.solvers.flisr` to plan switching for fault isolation and service restoration.

Import GridLAB-D helpers with `from omf.solvers.gridlabd import feeder`. The same package contains `milToGridlab`, `cymeToGridlab`, `loadModeling`, `loadModelingAmi`, `loadModelingScada`, `cosim` and `cyberAttack`. For the other solver packages, use imports such as `from omf.solvers import weather`. Test discovery runs each package once. Run `python -m omf.runAllTests omf.solvers.forecast` to test forecasting.

Old import paths still work until they are removed after the first tagged OMF release. `import omf.feeder`, `from omf import weather`, `omf.geo` and the other modules that moved into `omf.solvers` give the module at its new path, with a `DeprecationWarning` that names it. The same applies to the module names of merged model types, such as `omf.models.faultAnalysis` (now `omf.models.voltageDrop`) and `omf.models.gridlabMulti` (now `omf.models.solarEngineering`, whose `newComparison()` creates the two-feeder comparison). `omf/_aliases.py` lists every old name. The aliases are not files, so test discovery, `omf.models.MODELS` and the New Model menu do not list them. Update scripts to the new paths.

**/omf/scratch/** - Prototypes and tests for future development.

**/omf/data/** - The main OMF data store. Feeders, users, weather, saved model results, etc., etc. Each data objects is typically a .json file.

**/omf/models/** - Code for each of the models built on top of the framework. Each model is defined in a pair of files: one .html for the frontend, and one .py for the backend.
