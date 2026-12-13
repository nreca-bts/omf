## Tests
Every .py file shall define a _tests() function. Run one module's tests with ```python -m omf.runAllTests omf.solvers.gridlabd.feeder``` (the dotted module name).

To run all the tests in the project, ```python /omf/omf/runAllTests.py```

We run all tests on Linux, and smoke tests on Windows, on every push to master and every pull request using GitHub Actions. The macOS smoke tests run only when someone starts the workflow by hand (Actions, OMF Tests, Run workflow). Only the Linux tests can fail the OMF test summary check; Windows and macOS problems show as warnings. **If the build breaks, the code must be fixed or the changes rolled back within 24 hours**.

## Upgrading Plotly.js

Ten model pages load the local `plotly-1.50.1.min.js` bundle. Keep `plotlyJson` writing ordinary arrays so a rollback can still read new runs. For saved figures, `parsePlotlyFigure` in `omf.js` decodes Plotly.py 6+ binary x/y vectors in memory. Leave `allOutputData.json` unchanged.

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

**/omf/omf/** - Shared libraries for geospatial analysis, anonymization and other tasks used by multiple models.

**/omf/web.py** - The web server code. Each function maps a url (e.g. omf.coop/listAnalayses) to python code that generates the result.

**/omf/omf/templates** - HTML templates for shared interfaces e.g. the home screen, the login screen, the circuit editor.

**/omf/omf/static** - Static files served by the web server, test files, CSS, and javascript libraries.

**/omf/omf/solvers/** - Solver packages and the libraries that support them. Import `weather`, `forecast`, `comms` and `transmission` from `omf.solvers`. The transmission solver converts networks, while `omf.models.transmission` runs the study. Use `omf.omfDir` to locate shared templates, static files and reference data.

The four former imports, including `from omf import weather` and `import omf.weather`, still point to the same modules. Test discovery runs each package once under its new name. For example, run `python -m omf.runAllTests omf.solvers.forecast` to test forecasting. GridLAB-D's feeder, load modeling and Milsoft and CYME conversion code lives in `omf.solvers.gridlabd`. Its former imports such as `omf.feeder` remain deprecated aliases.

**/omf/scratch/** - Prototypes and tests for future development.

**/omf/data/** - The main OMF data store. Feeders, users, weather, saved model results, etc., etc. Each data objects is typically a .json file.

**/omf/models/** - Code for each of the models built on top of the framework. Each model is defined in a pair of files: one .html for the frontend, and one .py for the backend.
