"""
Estimate distribution hosting-capacity expansion options
& visualize upgrade scenarios for additional DER adoption.
"""

# Python Imports
import shutil
import datetime
import json
import math
import os
import warnings
from functools import lru_cache
import numpy as np
import pandas as pd
from pathlib import Path
import logging
import plotly.graph_objects as go

# OMF imports
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *
from omf.solvers import weather
from omf.solvers import opendss
from omf.solvers import pysam
from omf.solvers import decaf_cl

# Model metadata
modelName, template = __neoMetaModel__.metadata(__file__)
# Simulation engine whose feeder format this model needs; checked before each run and shown in the feeder map.
feederEngine = 'OpenDSS'
hidden = False

def _storageRating(tree):
	"""Sum explicit power ratings in kW for enabled storage elements."""
	rating = 0.
	for element in opendss._activeDevices(tree):
		kind = element.get('object', '').lower().split('.')[0]
		if kind == 'storage':
			# OpenDSS kW is a dispatch setting. Only kWrated gives the power rating.
			rating += abs(float(element.get('kwrated', 0)))
		elif kind == 'battery':
			rating += abs(float(element.get('kwrated', element.get('kw', 0))))
	return rating


def _hourlyLoad(path, year):
	"""Return total AMI load in watts, indexed by its UTC hour."""
	# Prevent pandas from treating the hour as an implicit index or dropping extra meter fields.
	with warnings.catch_warnings():
		warnings.simplefilter('error', pd.errors.ParserWarning)
		try:
			ami = pd.read_csv(path, skip_blank_lines=False, index_col=False)
		except pd.errors.ParserWarning as error:
			raise ValueError('AMI rows must have the same number of fields as the header.') from error
	if ami.empty or ami.shape[1] < 2:
		raise ValueError('AMI data needs an hour column and at least one column of hourly kW.')
	readings = ami.iloc[:, 1:].apply(pd.to_numeric, errors='coerce')
	if not np.isfinite(readings.to_numpy(dtype=float)).all():
		raise ValueError('AMI readings must be finite numbers in kW for every meter and hour.')

	# NSRDB supplies a year without leap day. The example numbers these hours from 1.
	raw = ami.iloc[:, 0]
	hours = pd.to_numeric(raw, errors='coerce')
	if hours.notna().all():
		calendar = pd.date_range(f'{year}-01-01', f'{year}-12-31 23:00', freq='h')
		calendar = calendar[~((calendar.month == 2) & (calendar.day == 29))]
		positions = hours if (hours == 0).any() else hours - 1
		if not (positions.between(0, len(calendar) - 1) & (positions % 1 == 0)).all():
			raise ValueError('AMI hour numbers must be integers in 1–8760 or 0–8759.')
		index = calendar[positions.to_numpy(dtype=int)]
	else:
		index = pd.DatetimeIndex(pd.to_datetime(raw, errors='coerce', utc=True)).tz_localize(None)
		if index.hasnans or not index.equals(index.floor('h')) or (index.year != year).any():
			raise ValueError('Use UTC timestamps on the hour in the selected year or integer AMI hours.')
		if ((index.month == 2) & (index.day == 29)).any():
			raise ValueError('Remove February 29 from AMI data to match the solar weather calendar.')
	if index.has_duplicates:
		raise ValueError('AMI hours must be unique.')
	return pd.Series(readings.sum(axis=1).to_numpy() * 1000, index=index, name='total_load').sort_index()


def _hourlySolar(data, hours):
	"""Average equal-duration AC power samples within each UTC hour."""
	ac = data['ac'].sort_index()
	if ac.index.has_duplicates or not np.isfinite(ac.to_numpy()).all():
		raise ValueError('Solar samples must be unique and finite.')
	grouped = ac.groupby(ac.index.floor('h'))
	counts = grouped.size()
	if counts.empty or not counts.reindex(hours).eq(counts.max()).all():
		raise ValueError('Solar weather data does not cover every AMI hour completely.')
	return grouped.mean().reindex(hours)


# DECAF's upgrade planner is simulation-free: it solves over neural-network models and sensitivities
# built offline for the Iowa 240-bus test system (icnn_hc/data/iowa240_runtime_data.npz). It takes
# no circuit, so it can only describe a circuit that is Iowa 240.
IOWA240_FEEDER = Path(__neoMetaModel__._omfDir, 'static', 'publicFeeders', 'iowa240.clean.dss.omd')
DECAF_STUDY = "DECAF's Iowa 240-bus study"


@lru_cache(maxsize=1)
def _iowa240Buses():
	"""Bus names of the Iowa 240-bus feeder that OMF ships, in lower case as OpenDSS compares them."""
	return frozenset(bus.lower() for bus in opendss._busNames(opendss.dssConvert.omdToTree(IOWA240_FEEDER)))


def _circuitBuses(tree):
	return {bus.lower() for bus in opendss._busNames(tree)}


def _iowa240Mismatch(buses):
	"""Describe how a circuit's bus set differs from Iowa 240, or return '' when it is the same set."""
	reference = _iowa240Buses()
	missing, extra = reference - buses, buses - reference
	if not missing and not extra:
		return ''
	return (f'The circuit has {len(buses)} buses. {len(missing)} of the {len(reference)} Iowa 240 buses are missing'
		f' and {len(extra)} of its buses are not in Iowa 240.')


def _decafSite(buses, siteID, targetHCMW):
	"""Check the site and target on Iowa 240 before any download, as DECAF names them."""
	from omf.solvers.decaf_cl.icnn_hc.data import load_runtime_data
	site = str(siteID or '').strip().lower()
	if site not in buses:
		raise ValueError(f'Site ID {siteID!r} is not a bus in this circuit. Enter an Iowa 240 bus such as bus3131.')
	sites = set(load_runtime_data()['sites']['id'].astype(str))
	if site not in sites:
		raise ValueError(f'{DECAF_STUDY} has no site at bus {site}. Enter a primary bus such as bus3131. '
			'Secondary, source and substation buses are not sites.')
	try:
		target = float(targetHCMW)
	except (TypeError, ValueError):
		target = math.nan
	if not math.isfinite(target) or target <= 0:
		raise ValueError('Target Hosting Capacity must be a positive number of MW.')
	return site, target


def _upgradePlanFile(site, target):
	"""Name the saved planner result after the site and target that produced it."""
	kilowatts = format(target * 1000, '.10g')
	return f'decaf-iowa240-{site}-upgrade-plan-{kilowatts}-kw.json'


def processOptimalUpgrades(results: dict) -> dict:
	'''
	Turns the decaf.optimal_upgrades result dict into tables and a figure for the HTML template.
	'''
	outData = {}
	upgrades = results.get("upgrades", []) or []
	baseline = results.get("baseline_hc_mw")
	target = results.get("target_hc_mw")
	postUpgrade = results.get("post_upgrade_hc_mw")
	released = results.get("released_hc_mw")
	totalCost = results.get("total_cost_usd")
	runtime = results.get("runtime_sec")
	upgradeRequired = results.get("upgrade_required")
	targetAchieved = results.get("target_achieved")

	outData["optUpg_success"] = bool(results.get("success", False))
	outData["optUpg_failureReason"] = results.get("failure_reason") or ""
	outData["optUpg_upgradeRequired"] = bool(upgradeRequired)
	outData["optUpg_targetAchieved"] = bool(targetAchieved)

	outData["optUpg_summaryHeadings"] = [
		"Site (Bus)",
		"Baseline HC (MW)",
		"Target HC (MW)",
		"Post Upgrade HC (MW)",
		"HC Released (MW)",
		"Upgrade Required",
		"Target Achieved",
		"Number of Upgrades",
		"Total Upgrade Cost (USD)",
		"Runtime (sec)",
	]
	outData["optUpg_summaryValues"] = [[
		results.get("site_id", "N/A"),
		"N/A" if baseline is None else f"{baseline:,.3f}",
		"N/A" if target is None else f"{target:,.3f}",
		"N/A" if postUpgrade is None else f"{postUpgrade:,.3f}",
		"N/A" if released is None else f"{released:,.3f}",
		"N/A" if upgradeRequired is None else ("Yes" if upgradeRequired else "No"),
		"N/A" if targetAchieved is None else ("Yes" if targetAchieved else "No"),
		len(upgrades),
		"N/A" if totalCost is None else f"${totalCost:,.2f}",
		"N/A" if runtime is None else f"{runtime:,.1f}",
	]]

	# Ranked upgrade table, ordered by iteration
	upgrades = sorted(upgrades, key=lambda upgrade: upgrade.get("iteration", 0))
	outData["optUpg_upgradeHeadings"] = [
		"Rank", "Asset ID", "Asset Type", "Action", "Old Setting", "New Setting",
		"Cost (USD)", "HC Before (MW)", "HC After (MW)", "HC Gain (MW)", "kW Gained per $1k"
	]
	# The table is sorted by this column when the page loads. Clicking any header re sorts it.
	# 0 = Rank, 6 = Cost, 9 = HC Gain, 10 = kW Gained per $1k.
	outData["optUpg_defaultSortColumn"] = 0
	outData["optUpg_defaultSortDirection"] = "asc"
	outData["optUpg_defaultSortNote"] = "Rank is the order in which decaf selected the upgrades. Click any column header to sort by that column."
	upgradeRows = []
	# Unformatted copy of every cell so the table sorts on real numbers instead of display strings
	upgradeSortRows = []
	constraintRows = []
	for upgrade in upgrades:
		cost = upgrade.get("incremental_cost_usd")
		gain = upgrade.get("realized_hc_gain_mw")
		hcBefore = upgrade.get("hc_before_mw")
		hcAfter = upgrade.get("hc_after_mw")
		assetType = str(upgrade.get("asset_type", "N/A"))
		oldState = upgrade.get("old_state") or {}
		newState = upgrade.get("new_state") or {}
		newSettingText = ", ".join(f"{name}: {value}" for name, value in newState.items()) or "N/A"
		# The original network has no voltage regulator, so decaf's tap change is really an
		# installation. Show it that way rather than as a change to an existing tap setting.
		if assetType == "regulator":
			actionText = "Voltage Regulator Installation"
			oldSettingText = "No Regulator"
		else:
			actionText = str(upgrade.get("action_type", "N/A")).replace("_", " ").title()
			oldSettingText = ", ".join(f"{name}: {value}" for name, value in oldState.items()) or "N/A"
		if cost and gain is not None:
			gainPerKRaw = (gain * 1000) / (cost / 1000)
			gainPerK = f"{gainPerKRaw:,.2f}"
		else:
			gainPerKRaw = ""
			gainPerK = "N/A"
		upgradeRows.append([
			upgrade.get("iteration", "N/A"),
			upgrade.get("asset_id", "N/A"),
			assetType.replace("_", " ").title(),
			actionText,
			oldSettingText,
			newSettingText,
			"N/A" if cost is None else f"${cost:,.2f}",
			"N/A" if hcBefore is None else f"{hcBefore:,.3f}",
			"N/A" if hcAfter is None else f"{hcAfter:,.3f}",
			"N/A" if gain is None else f"{gain:,.3f}",
			gainPerK,
		])
		upgradeSortRows.append([
			upgrade.get("iteration", ""),
			str(upgrade.get("asset_id", "")),
			assetType,
			actionText,
			oldSettingText,
			newSettingText,
			"" if cost is None else cost,
			"" if hcBefore is None else hcBefore,
			"" if hcAfter is None else hcAfter,
			"" if gain is None else gain,
			gainPerKRaw,
		])
		for constraint in upgrade.get("binding_constraints_before", []) or []:
			constraintRows.append([
				upgrade.get("iteration", "N/A"),
				upgrade.get("asset_id", "N/A"),
				str(constraint.get("family", "N/A")).title(),
				constraint.get("hour", "N/A"),
				constraint.get("constraint", "N/A"),
			])
	outData["optUpg_upgradeValues"] = upgradeRows
	outData["optUpg_upgradeSortValues"] = upgradeSortRows

	# Binding constraints that the upgrades were chosen to relieve
	outData["optUpg_constraintHeadings"] = [
		"Rank", "Asset ID", "Constraint Family", "Hour", "Constraint"
	]
	outData["optUpg_constraintValues"] = constraintRows

	# Hosting capacity by upgrade step, with the target as a dashed line
	stepLabels = ["Baseline"]
	stepValues = [baseline if baseline is not None else 0]
	for upgrade in upgrades:
		stepLabels.append(f"After #{upgrade.get('iteration', '')} {upgrade.get('asset_id', '')}")
		stepValues.append(upgrade.get("hc_after_mw", 0) or 0)
	# Baseline is the dark green bar. Every bar after an upgrade is the lighter green.
	hcFigure = go.Figure()
	hcFigure.add_trace(go.Bar(
		x=stepLabels,
		y=[stepValues[0]] + [None] * (len(stepValues) - 1),
		name="Baseline (MW)",
		marker=dict(color="#006400"),
		text=[f"{stepValues[0]:.3f}"] + [""] * (len(stepValues) - 1),
		textposition="outside"
	))
	if len(stepValues) > 1:
		hcFigure.add_trace(go.Bar(
			x=stepLabels,
			y=[None] + stepValues[1:],
			name="After Upgrade (MW)",
			marker=dict(color="#66BB6A"),
			text=[""] + [f"{value:.3f}" for value in stepValues[1:]],
			textposition="outside"
		))
	if target is not None:
		hcFigure.add_trace(go.Scatter(
			x=stepLabels,
			y=[target] * len(stepLabels),
			name="Target (MW)",
			mode="lines+markers" if len(stepLabels) == 1 else "lines",
			line=dict(color="red", width=2, dash="dash")
		))
	yMax = max(stepValues + ([target] if target is not None else []))
	hcFigure.update_layout(
		barmode="overlay",
		xaxis_title=None,
		yaxis_title="Hosting Capacity (MW)",
		yaxis=dict(range=[0, yMax * 1.15 if yMax > 0 else 1]),
		legend={
			"orientation": "h",
			"yanchor": "bottom",
			"y": 1.02,
			"xanchor": "right",
			"x": 1
		}
	)
	outData["optUpg_hcFigure"] = plotlyJson(hcFigure)
	return outData


def work(modelDir, inputDict: dict) -> dict:
	''' Run the model in its directory. '''
	outData = {}
	# Earlier runs can leave planner results for another site or target.
	for stale in [*Path(modelDir).glob('decaf-iowa240-*-upgrade-plan-*-kw.json'), Path(modelDir, 'bus-3131-upgrade-plan-1200-kw.json')]:
		stale.unlink(missing_ok=True)
	feeders = [x for x in os.listdir(modelDir) if x.endswith('.omd')]
	feederName = inputDict.get('feederName1', '') + '.omd'
	if feederName not in feeders:
		if len(feeders) != 1:
			raise ValueError('Select a single feeder for hosting expansion.')
		feederName = feeders[0]
	inputDict['feederName1'] = feederName[:-4]
	tree = opendss.dssConvert.omdToTree(Path(modelDir, feederName))
	# Match the circuit by its buses, not its name, and check the upgrade inputs before the downloads.
	buses = _circuitBuses(tree)
	mismatch = _iowa240Mismatch(buses)
	if not mismatch:
		site, target = _decafSite(buses, inputDict.get('siteID'), inputDict.get('targetHCMW'))
	lat = float( inputDict['latitude'] )
	long = float( inputDict['longitude'] )
	year = int( inputDict['year'] )
	load = _hourlyLoad(Path(modelDir, inputDict['AmiDataFileName']), year)
	sys_design = pysam._pysam_sysDesignSetup(inputDict, lat, long)
	attributes = ['dni,dhi,ghi,wind_speed,air_temperature']
	nrlAPIResponse = weather.nlr_get_nsrdb_data(data_set="goes_aggregated", longitude=long, latitude=lat, year=year, api_key=pysam.NLR_KEY, attributes=attributes, filename=Path(modelDir,"output_aggregated_data.csv"))
	requestSuccess = True if nrlAPIResponse.status_code == 200 else False
	if requestSuccess:
		pvwatts_model, pvwatts_data = pysam.run_pvwatts(
			modelDir=modelDir,
			sys_design=sys_design,
			dataFile="output_aggregated_data.csv"
		)
	else:
		raise Exception("hostingExpansion.py: API request 1 Failed")
	# Use absolute latitude for clear sky without overwriting the user's design.
	sys_design_max = pysam._pysam_sysDesignSetup(inputDict | {'tilt': '-'}, lat, long)
	attributes_clearsky = ['clearsky_dhi', 'clearsky_dni', 'clearsky_ghi']
	nrlAPIResponse_clearsky = weather.nlr_get_nsrdb_data(data_set="goes_aggregated", longitude=long, latitude=lat, year=year, api_key=pysam.NLR_KEY, attributes=attributes_clearsky, filename=Path(modelDir,"output_aggregated_clearsky_data.csv"))
	requestSuccess = True if nrlAPIResponse_clearsky.status_code == 200 else False
	if requestSuccess:
		maxSolar_model, maxSolar_data = pysam.run_pvwatts_historical_max(modelDir=modelDir, sys_design=sys_design_max, dataFile="output_aggregated_clearsky_data.csv")
	else:
		raise Exception("hostingExpansion.py: API request 2 Failed")
	full_df = pd.DataFrame({
			'total_load': load,
			'pysam_ac_watts': _hourlySolar(pvwatts_data, load.index),
			'storage_rating_w': _storageRating(tree) * 1000,
			'dc_nameplate_w': float(inputDict["systemCapacity"]) * 1000,
			'max_solar_ac_watts': _hourlySolar(maxSolar_data, load.index),
	}).rename_axis('hour').reset_index()
	full_df.to_csv(Path(modelDir, "output_LoadvsPySAM.csv"), index=False)
	scatterFigure = go.Figure()
	scatterFigure.add_trace(go.Scatter(
		x=full_df['hour'],
		y=full_df['storage_rating_w'],
		name='Storage Rating (W)',
		fill='tozeroy',
		fillcolor='rgba(0, 200, 0, 0.3)',
		line=dict(color='darkgreen', width=2),
		mode='lines'
	))
	scatterFigure.add_trace(go.Scatter(
		x=full_df['hour'],
		y=full_df['pysam_ac_watts'],
		name='Solar Output (W)',
		line=dict(color='darkgreen', width=2),
		mode='lines'
	))
	scatterFigure.add_trace(go.Scatter(
		x=full_df['hour'],
		y=full_df['total_load'],
		name='Total Load (W)',
		line=dict(color='blue', width=2),
		mode='lines'
	))
	scatterFigure.add_trace(go.Scatter(
		x=full_df['hour'],
		y=full_df['dc_nameplate_w'],
		name='DC Nameplate Capacity (W)',
		line=dict(color='red', width=2, dash='dash'),
		mode='lines'
	))
	# Add max solar output
	scatterFigure.add_trace(go.Scatter(
		x=full_df['hour'],
		y=full_df['max_solar_ac_watts'],
		name='Clear-Sky Solar Output (W)',
		line=dict(color='darkgreen', width=2, dash='dash'),
		mode='lines'
	))
	scatterFigure.update_layout(
	title=None,
		xaxis_title='Time (UTC)',
		yaxis_title='Power (W)',
		hovermode='x unified',
		legend={
			"orientation": "h",
			"yanchor": "bottom",
			"y": 1.02,
			"xanchor": "right",
			"x": 1
		}
	)
	outData['scatterFigure'] = plotlyJson(scatterFigure)
	opendss.dssConvert.treeToDss(tree, Path(modelDir, 'circuit.dss'))

	if mismatch:
		outData['optUpg_skipped'] = True
		outData['optUpg_skipReason'] = (f'Upgrade planning did not run. {DECAF_STUDY} covers only the Iowa 240-bus '
			f'test circuit, and this circuit is not Iowa 240. {mismatch} The load vs. solar chart above still ran; '
			'it uses this circuit only for the storage rating.')
	else:
		# DECAF returns its plan without writing a file. Save it under this run's site and target,
		# and build the page from the saved copy so the two always agree.
		planFile = Path(modelDir, _upgradePlanFile(site, target))
		with open(planFile, 'w') as fp:
			json.dump(decaf_cl.ia_toplevel.optimal_upgrades(site_id=site, target_hc_mw=target), fp)
		with open(planFile) as fp:
			outData.update(processOptimalUpgrades(json.load(fp)))
		outData['optUpg_file'] = planFile.name
		outData['optUpg_skipped'] = False
		outData['optUpg_study'] = DECAF_STUDY

	# Stdout/stderr.
	outData["stdout"] = "Success"
	outData["stderr"] = ""
	return outData


def new(modelDir):
	''' Create a new instance of this model. Returns true on success, false on failure. '''
	amiFileName = "mackelroy-hourly-loads-kw.csv"
	ScadaFileName = "three-phase-scada-template.csv"
	derPipelineFileName = "der-pipeline-template.csv"
	newInterconnFileName = "interconnection-requests-template.csv"

	defaultInputs = {
		"user": "admin",
		"modelType": modelName,
		"created": str(datetime.datetime.now()),
		"feederName1": 'iowa240.clean.dss',
		"AmiUIDisplay": amiFileName,
		"AmiDataFileName": "input_mackelroy.csv",
		"ScadaUIDisplay": ScadaFileName,
		"ScadaDataFileName": "input_ScadaData.csv",
		"derPipelineUIDisplay": derPipelineFileName,
		"derPipelineDataFileName": "input_derPipelineData.csv",
		"newInterconnUIDisplay": newInterconnFileName,
		"newInterconnDataFileName": "input_newInterconnData.csv",
		"longitude": "-94.67",
		"latitude": "39.10",
		"year": "2024",
		"azimuth": "180.0",
		"systemCapacity": 800,
		"tilt": 45,
		"losses": 15.5,
		"siteID": "bus3131",
		"targetHCMW": 1.20
	}

	creationCode = __neoMetaModel__.new(modelDir, defaultInputs, files={
		'AmiDataFileName': 'hosting-expansion/' + amiFileName,
		'ScadaDataFileName': 'hosting-expansion/' + ScadaFileName,
		'derPipelineDataFileName': 'hosting-expansion/' + derPipelineFileName,
		'newInterconnDataFileName': 'hosting-expansion/' + newInterconnFileName})
	try:
		shutil.copyfile(
			Path(__neoMetaModel__._omfDir, "static", "publicFeeders", defaultInputs["feederName1"]+'.omd'),
			Path(modelDir, defaultInputs["feederName1"]+'.omd'))
	except:
		return False
	return creationCode

@neoMetaModel_test_setup
def _tests():
	# Location
	"""
	Run this module's local smoke tests or debugging workflow.
	"""
	modelLoc = Path(__neoMetaModel__._omfDir, "data", "Model", "admin", "Automated Testing of " + modelName)
	# Blow away old test results if necessary.
	try:
		shutil.rmtree(modelLoc)
	except:
		# No previous test results.
		pass
	# Create New.
	new(modelLoc)
	# Pre-run.
	__neoMetaModel__.renderAndShow(modelLoc)
	# Run the model.
	from unittest.mock import patch
	with patch.object(weather, 'nlr_get_nsrdb_data', side_effect=weather._write_nsrdb_test_response):
		__neoMetaModel__.runForeground(modelLoc)
	hours = pd.read_csv(modelLoc / 'output_LoadvsPySAM.csv', parse_dates=['hour'])['hour']
	assert len(hours) == 8760 and hours.iloc[-1] == pd.Timestamp('2024-12-31 23:00')
	assert json.loads((modelLoc / 'allInputData.json').read_text())['tilt'] == 45
	outputs = json.loads((modelLoc / 'allOutputData.json').read_text())
	assert outputs['optUpg_study'] == DECAF_STUDY and outputs['optUpg_file'] == 'decaf-iowa240-bus3131-upgrade-plan-1200-kw.json'
	assert json.loads((modelLoc / outputs['optUpg_file']).read_text())['site_id'] == 'bus3131'
	# Show the output.
	__neoMetaModel__.renderAndShow(modelLoc)

if __name__ == '__main__':
	_tests()
