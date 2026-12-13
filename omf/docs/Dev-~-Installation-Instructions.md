# Installation Instructions

Install OMF from GitHub in a Python environment with Git available. CI uses Python 3.11 and installs the revision under test with `python -m pip install .`.

```bash
python -m pip install 'git+https://github.com/nreca-bts/omf'
```

For the admin's visitor map and country chart, install the optional GeoIP support with `python -m pip install 'omf[geoip] @ git+https://github.com/nreca-bts/omf'`. Set `OMF_GEOIP_DATABASE` in the server environment to the absolute path of a current MaxMind GeoLite2 City or GeoIP2 City `.mmdb` file. Restart the server after changing this setting. To refresh the data, replace the local file and click **Regenerate Stats**. OMF looks up addresses locally and displays the database date on the country chart. With no path set, it uses the bundled 2018 data. If the configured database cannot be read, the other charts still work and the visitor map stays empty.

For [Weather Pull](Models-~-weatherPull.md), set `PIRATE_WEATHER_API_KEY` in the environment of the OMF server or local Python process before running Pirate Weather, DHI Estimation or DNI Estimation. Restart a running server after changing its environment. Keep the key out of model inputs and source files.

Check the installed model and OpenDSS on Linux, macOS, or Windows.

```bash
python -m omf.runAllTests --smoke
```

On Ubuntu 24.04 x86-64, use the same solver check as Linux CI. On first import, OMF attempts to install missing GridLAB-D and SPLAT commands using `sudo`. The check requires those commands and runs a bundled GridLAB-D feeder.

```bash
python -m omf.runAllTests --smoke solvers
```

Run the full integration suite or a single module with the same test runner.

```bash
python -m omf.runAllTests
python -m omf.runAllTests omf.models.modelSkeleton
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
