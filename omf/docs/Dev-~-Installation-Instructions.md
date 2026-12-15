# Installation Instructions

Install OMF from GitHub in a Python environment with Git available. CI tests Python 3.11 on Ubuntu and Windows and Python 3.12 on Ubuntu, and installs the revision under test with `python -m pip install .`. Python 3.13 does not work yet: OMF requires NumPy 1.x, which has no wheels for Python 3.13.

```bash
python -m pip install 'git+https://github.com/nreca-bts/omf'
```

For the admin's visitor map and country chart, install the optional GeoIP support with `python -m pip install 'omf[geoip] @ git+https://github.com/nreca-bts/omf'`. Set `OMF_GEOIP_DATABASE` in the server environment to the absolute path of a current MaxMind GeoLite2 City or GeoIP2 City `.mmdb` file. Restart the server after changing this setting. To refresh the data, replace the local file and click **Regenerate Stats**. OMF looks up addresses locally and displays the database date on the country chart. With no path set, it uses the bundled 2018 data. If the configured database cannot be read, the other charts still work and the visitor map stays empty.

For [Weather Pull](Models-~-weatherPull.md), set `PIRATE_WEATHER_API_KEY` in the environment of the OMF server or local Python process before running Pirate Weather, DHI Estimation or DNI Estimation, and set `NSRDB_API_KEY` before running Typical Year (NSRDB TMY). Restart a running server after changing its environment. Keep the key out of model inputs and source files.

Check the installed model and OpenDSS on Linux, macOS, or Windows.

```bash
python -m omf.runAllTests --smoke
```

On Ubuntu 24.04 x86-64, use the same solver check as Linux CI. On first import, OMF attempts to install missing GridLAB-D and SPLAT commands using `sudo`. The check requires those commands and runs a bundled GridLAB-D feeder.

```bash
python -m omf.runAllTests --smoke solvers
```

### Which GridLAB-D OMF runs

OMF uses the first of these it finds, so an existing installation is never replaced without notice:

1. `OMF_GRIDLABD`, if set: the path of a `gridlabd` command, or `pip` for the `gridlabd` Python package.
2. A `gridlabd` command on `PATH`, such as the GridLAB-D 4.0 that OMF installs.
3. The `gridlabd` Python package, version 6 or later, if it is installed.
4. The bundled GridLAB-D 4.0 installer, which runs with `sudo` on first import.

The first run in each process prints the engine it uses, for example `GridLAB-D runs use /usr/bin/gridlabd`. `python -m omf.runAllTests omf.solvers.gridlabd` also prints the version.

GridLAB-D 4.0 remains the recommended engine. GridLAB-D 6.0.0 installs from PyPI with `python -m pip install gridlabd==6.0.0`, and OMF can run it with `OMF_GRIDLABD=pip`. Use it only for testing. With the package installed, `python -m unittest discover -s tests -p live_gridlabd_package.py` runs OMF's checks of real package runs. In a comparison of OMF's GridLAB-D tests run on both versions (Linux x86-64, Python 3.11), version 6.0.0 failed 8 of 21 test modules and 5 of 10 `runAllTests` modules that pass with 4.0, for these reasons:

- Version 6.0 no longer accepts some properties that OMF's feeders and models write. Triplex nodes do not accept `power_1_real`, `power_12_real` or `impedance_2`. Solar objects do not accept `generator_mode`. Links have `continuous_rating_A`, `_B` and `_C` instead of `continuous_rating`, so the rating recorders in Smart Switching, which the reliability tests also run, stop the run. Solar Engineering records the same property.
- A `collector` with several aggregates, such as OMF's loss collectors, writes only the last value. CVR Dynamic, Solar Engineering and the multi-feeder comparison then fail to read losses.
- Since GridLAB-D 5.0, a constant-current load keeps its power factor relative to fixed nominal phase angles. In 4.0 the current is a fixed phasor. On a feeder whose swing bus is not at 0 degrees, results change. On the IEEE 37 feeders, with the swing at -30 degrees, the head-end demand falls from 2,522.8 kW to 2,327.7 kW (-7.7%). On IEEE 13 it changes by -0.5% and node voltages by up to 0.26%.
- Phase Balance's unit tests get different results, up to 90 kW per case. The cause has not been found.
- The package provides no `gridlabd` command and no `--server` mode. OMF runs it through `omf/solvers/gridlabd/packageRunner.py`. The co-simulation in `omf.solvers.gridlabd.cosim` and the solver smoke check still need a `gridlabd` command.
- Every run appends debug lines to `/tmp/gld_debug.log`.
- Wheels are built for Python 3.10 and later on Linux x86-64 (glibc 2.28 or later), macOS and 64-bit Windows. OMF supports Python 3.9, and Linux on ARM has no wheel. OMF has tested the package only on Linux x86-64.

Run the full integration suite, the suite without some modules, or one or more modules with the same test runner.

```bash
python -m omf.runAllTests
python -m omf.runAllTests --exclude omf.models.microgridDesign
python -m omf.runAllTests omf.models.modelSkeleton
python -m omf.runAllTests omf.models.voltageDrop omf.models.transmission
```

CI also runs the standalone tests in `tests/`. From a clone of the repository, run them with the commands below; the second needs Node.js.

```bash
python -m unittest discover -s tests -v
(cd tests && node --test)
```

The repository also provides an [OMF Dockerfile](https://github.com/nreca-bts/omf/blob/master/omf.dockerfile). The hosted version is available at [omf.coop](https://omf.coop/).

## Production TLS certificates

Both `omf.coop` and `www.omf.coop` must resolve to the production server, with inbound TCP ports 80 and 443 open. The production installer obtains a single Let's Encrypt certificate using standalone validation, starts OMF, then switches Certbot to webroot validation for unattended renewals. The renewal deploy hook restarts OMF to load the new certificate.

For an existing running deployment, after updating to the new code:

```bash
sudo python3 -m omf prod_certs
sudo certbot renew --cert-name omf.coop --dry-run
curl -I https://omf.coop
curl -I https://www.omf.coop
```

This expands the existing `omf.coop` certificate without changing its file paths. It requires Certbot 2.3 or later (the installer uses the Certbot snap); port 80 must remain reachable during renewal. Both hosts serve the same application, with `https://omf.coop` used for generated links.

## Updating a production server

```bash
sudo python3 -m omf prod_update
```

The updater stops OMF and preserves the complete `omf/data/User`, `Model`, `Feeder`, and `Network` directories before changing the checkout or reinstalling the package. This includes account hashes, sharing metadata, saved models, uploads, results, hidden files, and symlinks. Existing public models are preserved too. Git's bundled account and model files cannot replace deployed data or recreate accounts you deleted. Climate and component reference files update normally.

The preserved directories are temporarily stored in a private `omf-user-data-*` directory inside `/omf/.git`, where Git checkout operations and package builds cannot replace them. They are restored before the service starts. Failed Git, installation, or restoration steps return an error without starting OMF. Any data that could not be restored remains at the recovery path printed by the updater. Resolve the error and restore that data before restarting OMF. The temporary directory is removed only after a successful update. Directory moves are atomic; separately mounted data directories fail safely before Git runs, while symlinked data directories are supported.

The updater rejects overlapping updates and refuses to proceed if a previous run left unrestored data. Restore that data first rather than treating Git's temporary fixture files as the live accounts and models.

### First update from an older updater

Older versions run `git reset --hard` without preserving user data. Adding a file to `.gitignore` does not protect an already tracked file. Downloading the fix during an old updater run does not change the Python code already executing.

Once the fix is on the server's upstream branch, run the corrected script directly for this first update. The following assumes `/omf` tracks `origin/master`; use the deployed upstream branch if different. Run these commands in a root shell:

```bash
set -eu
git -C /omf fetch origin
omf_update_script=$(mktemp /tmp/omf-update.XXXXXX.py)
git -C /omf show origin/master:omf/__main__.py > "$omf_update_script"
python3 "$omf_update_script" prod_update
rm "$omf_update_script"
```

Subsequent updates can use `sudo python3 -m omf prod_update` normally. The updater preserves the current password; it cannot recover a password an earlier update already overwrote.

### Update solver imports

Update scripts that imported shared tools directly from `omf`. Import the modules you use from their solver packages.

```python
from omf.solvers import anomalyDetection, anonymization, distNetViz, flisr, geo
from omf.solvers import comms, forecast, transmission, weather
from omf.solvers.gridlabd import feeder
```

The [architecture notes](Dev-~-Architecture-Notes.md#system-architecture) describe the shared modules and list the other GridLAB-D helpers.

### Release or deploy from GitHub

Choose **Actions → Release or deploy OMF → Run workflow** on `master`. To create a release tag, enter a new version such as `v1.2.3`. To update omf.coop, check **Deploy**. You can do either or both. Both operations require a successful **OMF Tests** run on the selected master commit. The action rejects other branches and existing tags. If deployment fails after tagging, retry with the tag field empty.

Both home pages show the highest matching release tag on the running commit. Untagged checkouts show “Development build” and wheel installs show the package version. After tagging without deploying, fetch the tags in the running checkout with `git -C /omf fetch --tags origin` and restart the service to refresh the displayed version.

Before the first deployment, the operator should complete these steps.

1. Verify that the production checkout at `/omf` tracks `master` from the same GitHub repository as the workflow. The original installer uses `nreca-bts/omf`. A dispatch from a different repository stops before any service changes.
2. Install the reviewed `omf/__main__.py` as a root-owned, non-writable-by-service file at `/usr/local/lib/omf-update.py`. Allow the dedicated `omf-deploy` SSH account to invoke only the pinned update command with noninteractive sudo. Restrict the repository argument to the production owner and repository. Verify that the same sudo identity can run `git -C /omf fetch --dry-run --tags origin`. If Git reports dubious ownership, check ownership and permissions with the host administrator. Only for a trusted checkout, have the administrator register the exact path with `sudo git config --global --add safe.directory /omf`. Avoid wildcards.
3. In the protected `omf-production` GitHub environment, restrict deployments to `master` and add `OMF_DEPLOY_KEY` and `OMF_KNOWN_HOSTS`. Use a dedicated SSH key and a known-hosts line for omf.coop verified independently with the host administrator.
4. Check backups and use a maintenance window. The updater checks the exact master commit and fast-forward history before stopping the service. It uses the same data preservation procedure as the command above. The workflow checks the public login page after startup. A failed health check requires inspection of the service logs.

### Keep the City database current

Use MaxMind's [GeoIP Update](https://dev.maxmind.com/geoip/updating-databases/) with a licensed account on the host. Select `GeoLite2-City` in the protected GeoIP configuration and enable the updater's scheduled refresh. Keep the database and license information outside the checkout. To use the standard Linux location, install `maxminddb` in the service's Python environment and add this line to `/etc/omf/omf.env`:

```ini
OMF_GEOIP_DATABASE=/var/lib/GeoIP/GeoLite2-City.mmdb
```

Check read access as the service user with `sudo -u omf python3 -m omf check_geoip /var/lib/GeoIP/GeoLite2-City.mmdb`. The check rejects a missing or invalid City database, a future build or a build more than 45 days old. Restart the service once after configuring the environment. Regenerate the statistics and check the date on the country chart. Later file refreshes need only a statistics regeneration.
