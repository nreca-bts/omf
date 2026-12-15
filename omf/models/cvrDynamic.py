"""
The cvrDynamic model calculates the expected costs and benefits for implementing
conservation voltage reduction on a given feeder circuit. By default it simulates the
feeder hour by hour with and without an integrated volt-VAR controller. Its quick estimate,
which replaces the cvrStatic model, solves single power flows at ten load levels with the
substation regulator at a baseline and a lowered tap, and interpolates them to each
month's average and peak load.
"""

import json, os, shutil, math, base64, html, calendar
from datetime import datetime as dt
from os.path import join as pJoin
from matplotlib import pyplot as plt
# OMF feeder
from omf.solvers.gridlabd import feeder
from omf.solvers import gridlabd
from omf.solvers.opendss.gldToDss import _num
from omf.models import __neoMetaModel__
from omf.models.__neoMetaModel__ import *

# Model metadata:
tooltip = 'The cvrDynamic model calculates the expected costs and benefits for implementing conservation voltage reduction on a given feeder circuit, hour by hour or as a quick estimate from monthly loads.'
modelName, template = __neoMetaModel__.metadata(__file__)
# Simulation engine whose feeder format this model needs; checked before each run and shown in the feeder map.
feederEngine = 'GridLAB-D'
MONTH_NAMES = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August',
	'September', 'October', 'November', 'December']
SEASONS = {'January':'Winter','February':'Winter','March':'Spring','April':'Spring',
	'May':'Spring','June':'Summer','July':'Summer','August':'Summer',
	'September':'Fall','October':'Fall','November':'Fall','December':'Winter'}

def _monthlySavings(timestamps, base, controlled, losses, controlledLosses, rates):
	"""Price the hourly readings in the calendar month in which they occurred."""
	if not timestamps or any(len(series) != len(timestamps) for series in (base, controlled, losses, controlledLosses)):
		raise ValueError('Expected one baseline and controlled power and loss reading per hourly timestamp.')
	months = {}
	for i, stamp in enumerate(timestamps):
		date = dt.strptime(stamp[:10], '%Y-%m-%d')
		months.setdefault((date.year, date.month), []).append(i)
	multiYear = len({year for year, month in months}) > 1
	wholesale = float(rates['wholesaleEnergyCostPerKwh'])
	margin = wholesale - float(rates['retailEnergyCostPerKwh'])
	peak, loss, energy = {}, {}, {}
	for (year, number), hours in months.items():
		month = MONTH_NAMES[number - 1]
		key = f'{month} {year}' if multiYear else month
		demandRate = float(rates['peakDemandCost' + SEASONS[month] + 'PerKw'])
		peak[key] = (max(base[i] for i in hours) - max(controlled[i] for i in hours)) / 1000 * demandRate
		lossKwh = sum(losses[i] - controlledLosses[i] for i in hours) / 1000
		reductionKwh = sum(base[i] - controlled[i] for i in hours) / 1000
		loss[key] = lossKwh * wholesale
		energy[key] = (reductionKwh - lossKwh) * margin
	return peak, loss, energy


def _solve(tree, attachments, modelDir, prefix='Z', keepFiles=True):
	"""Surface solver errors directly if GridLAB-D could not write the expected samples."""
	output = gridlabd.runInFilesystem(tree, attachments=attachments, keepFiles=keepFiles, workDir=modelDir)
	if not output.get(prefix + 'regulator.csv', {}).get('power_in.real'):
		raise RuntimeError('GridLAB-D returned no regulator power samples.\n' + output.get('stderr', ''))
	if not output.get(prefix + 'voltageJiggle.csv', {}).get('min(voltage_12.mag)'):
		raise RuntimeError('CVR requires triplex meter voltage samples.\n' + output.get('stderr', ''))
	return output


def work(modelDir,inputDict):
	'''This reads a glm file, changes the method of powerflow and reruns. The quickEstimate mode runs _quickEstimate instead.'''
	feederName = __neoMetaModel__.selectedFeederName(modelDir, inputDict)
	feederPath = pJoin(modelDir,feederName+'.omd')
	# Reads a pre-calibrated feeder.
	with open(feederPath, 'r') as jsonIn:
		feederJson = json.load(jsonIn)
		localTree = feederJson.get('tree', {})
		attachments = feederJson.get('attachments', {})
	# Imported GLMs may identify equipment by class:id. Resolve object references
	# before choosing controls and loss collectors in either simulation mode.
	feeder.removeNumberRefs({key: obj for key, obj in localTree.items() if 'object' in obj})
	# Saved cvrStatic models, an alias of this model, have no mode and run the quick estimate.
	if inputDict.get('mode', 'quickEstimate' if inputDict['modelType'] == 'cvrStatic' else 'hourly') == 'quickEstimate':
		return _quickEstimate(modelDir, inputDict, localTree, attachments)
	outData = {}
	for key in localTree:
		if 'solver_method' in localTree[key].keys():
			localTree[key]['solver_method'] = 'FBS'
	# The substation regulator and its configuration may precede the SWING bus.
	swing = next((obj for obj in localTree.values() if obj.get('bustype', '').lower() == 'swing'), None)
	if not swing or not swing.get('name'):
		raise ValueError('Hourly CVR requires a named SWING bus.')
	reg = next((obj for obj in localTree.values() if obj.get('object') == 'regulator' and obj.get('from') == swing['name']), None)
	if not reg:
		raise ValueError('Hourly CVR requires a regulator fed by the SWING bus.')
	#find the regulator and capacitor names and combine to form a string for volt-var control object
	regKeys = []
	accum_reg = ''
	for key in localTree:
		if localTree[key].get('object','') == 'regulator':
			accum_reg += localTree[key].get('name','ERROR') + ','
			regKeys.append(key)
	regstr = accum_reg[:-1]
	capKeys = []
	accum_cap = ''
	for key in localTree:
		if localTree[key].get('object','') == 'capacitor':
			accum_cap += localTree[key].get('name','ERROR') + ','
			capKeys.append(key)
			if localTree[key].get('control','').lower() == 'manual':
				localTree[key]['control'] = 'VOLT'
	capstr = accum_cap[:-1]
	# Attach recorders relevant to CVR, and one of switch states for each capacitor.
	capRecorders = [{'object': 'recorder', 'file': 'ZcapSwitch' + str(key) + '.csv', 'limit': '0', 'parent': localTree[key]['name'],
		'property': 'switchA,switchB,switchC'} for key in capKeys]
	substationBase = _substationBase(localTree, swing, reg)
	lossFiles = _attachRecorders(localTree, swing, reg, capRecorders)
	#run a reference load flow
	HOURS = float(inputDict['simLengthHours'])
	simStartDate = inputDict['simStart']
	feeder.adjustTime(localTree,HOURS,'hours',simStartDate)
	output = _solve(localTree, attachments, modelDir, keepFiles=False)
	p = output['Zregulator.csv']['power_in.real']
	q = output['Zregulator.csv']['power_in.imag']
	time_delay_reg = next((obj.get('time_delay', '30.0') for obj in localTree.values()
		if obj.get('object') == 'regulator_configuration' and obj.get('name') == reg['configuration']), '30.0')
	time_delay_cap = '300.0'
	#change the recorder names
	for key in localTree:
		if localTree[key].get('object','') == 'collector' or localTree[key].get('object','') == 'recorder':
			if localTree[key].get('file','').startswith('Z'):
				localTree[key]['file'] = localTree[key].get('file','').replace('Z','NewZ')
	#create volt-var control object
	max_key = max([int(key) for key in localTree.keys()])
	localTree[max_key+1] = {'object' : 'volt_var_control',
		'name' : 'IVVC1',
		'control_method' : 'ACTIVE',
		'capacitor_delay' : str(time_delay_cap),
		'regulator_delay' : str(time_delay_reg),
		'desired_pf' : '0.99',
		'd_max' : '0.6',
		'd_min' : '0.1',
		'substation_link' : str(reg['name']),
		'regulator_list' : regstr,
		'capacitor_list': capstr,
		'voltage_measurements': str(inputDict.get('voltageNodes', 'IVVC1')),
	}
	#running powerflow analysis via gridalab after attaching a regulator
	feeder.adjustTime(localTree,HOURS,'hours',simStartDate)
	output1 = _solve(localTree, attachments, modelDir, prefix='NewZ')
	pnew = output1['NewZregulator.csv']['power_in.real']
	qnew = output1['NewZregulator.csv']['power_in.imag']
	#total real and imaginary losses as a function of time
	def vecSum(u,v):
		''' Add vectors u and v element-wise. Return has len <= len(u) and <=len(v). '''
		return list(map(sum, zip(u,v)))
	def zeroVec(length):
		''' Give a zero vector of input length. '''
		return [0 for x in range(length)]
	(realLoss, imagLoss, realLossnew, imagLossnew) = (zeroVec(len(p)) for x in range(4))
	for device in lossFiles:
		for letter in ['A','B','C']:
			realLoss = vecSum(realLoss, output[device]['sum(power_losses_' + letter + '.real)'])
			imagLoss = vecSum(imagLoss, output[device]['sum(power_losses_' + letter + '.imag)'])
			realLossnew = vecSum(realLossnew, output1['New'+device]['sum(power_losses_' + letter + '.real)'])
			imagLossnew = vecSum(imagLossnew, output1['New'+device]['sum(power_losses_' + letter + '.imag)'])
	#voltage calculations and tap calculations
	def divby2(u):
		'''divides by 2'''
		return u/2
	lowVoltage = []
	meanVoltage = []
	highVoltage = []
	lowVoltagenew = []
	meanVoltagenew = []
	highVoltagenew = []
	tap = {'A':[],'B':[],'C':[]}
	tapnew = {'A':[],'B':[],'C':[]}
	volt = {'A':[],'B':[],'C':[]}
	voltnew = {'A':[],'B':[],'C':[]}
	switch = {'A':[],'B':[],'C':[]}
	switchnew = {'A':[],'B':[],'C':[]}
	for letter in ['A','B','C']:
		tap[letter] = output['Zregulator.csv']['tap_' + letter]
		tapnew[letter] = output1['NewZregulator.csv']['tap_' + letter]
		if capKeys != []:
			switch[letter] = output['ZcapSwitch' + str(int(capKeys[0])) + '.csv']['switch'+ letter]
			switchnew[letter] = output1['NewZcapSwitch' + str(int(capKeys[0])) + '.csv']['switch'+ letter]
		volt[letter] = [returnMag(v, substationBase) for v in output['ZsubstationBottom.csv']['voltage_'+letter]]
		voltnew[letter] = [returnMag(v, substationBase) for v in output1['NewZsubstationBottom.csv']['voltage_'+letter]]
	lowVoltage = list(map(divby2,output['ZvoltageJiggle.csv']['min(voltage_12.mag)']))
	lowVoltagenew = list(map(divby2,output1['NewZvoltageJiggle.csv']['min(voltage_12.mag)']))
	meanVoltage = list(map(divby2,output['ZvoltageJiggle.csv']['mean(voltage_12.mag)']))
	meanVoltagenew = list(map(divby2,output1['NewZvoltageJiggle.csv']['mean(voltage_12.mag)']))
	highVoltage = list(map(divby2,output['ZvoltageJiggle.csv']['max(voltage_12.mag)']))
	highVoltagenew = list(map(divby2,output1['NewZvoltageJiggle.csv']['max(voltage_12.mag)']))
	#energy calculations
	whEnergy = []
	whLosses = []
	whLoads = []
	whEnergy.append(sum(p)/10**6)
	whLosses.append(sum(realLoss)/10**6)
	whLoads.append((sum(p)-sum(realLoss))/10**6)
	whEnergy.append(sum(pnew)/10**6)
	whLosses.append(sum(realLossnew)/10**6)
	whLoads.append((sum(pnew)-sum(realLossnew))/10**6)
	indices = ['No IVVC', 'With IVVC']
	# energySalesRed = (whLoads[1]-whLoads[0])*(inputDict['wholesaleEnergyCostPerKwh'])*1000
	# lossSav = (whLosses[0]-whLosses[1])*inputDict['wholesaleEnergyCostPerKwh']*1000
	#plots
	ticks = []
	plt.clf()
	plt.title('total energy')
	plt.ylabel('total load and losses (MWh)')
	for element in range(2):
		ticks.append(element)
		bar_loss = plt.bar(element, whLosses[element], 0.15, color= 'red')
		bar_load = plt.bar(element+0.15, whLoads[element], 0.15, color= 'orange')
	plt.legend([bar_load[0],bar_loss[0]],['total load', 'total losses'],bbox_to_anchor=(0., 0.915, 1., .102), loc=3,
			   ncol=2, mode='expand', borderaxespad=0.1)
	plt.xticks([t+0.15 for t in ticks],indices)
	plt.savefig(pJoin(modelDir,'totalEnergy.png'))
	#real and imaginary power
	plt.figure('real power')
	plt.title('Real Power at substation')
	plt.ylabel('substation real power (MW)')
	pMW = [element/10**6 for element in p]
	pMWn = [element/10**6 for element in pnew]
	pw = plt.plot(pMW)
	npw = plt.plot(pMWn)
	plt.legend([pw[0], npw[0]], ['NO IVVC','WITH IVVC'],bbox_to_anchor=(0., 0.915, 1., .102), loc=3,
		ncol=2, mode='expand', borderaxespad=0.1)
	plt.savefig(pJoin(modelDir,'realPower.png'))
	plt.figure('Reactive power')
	plt.title('Reactive Power at substation')
	plt.ylabel('substation reactive power (MVAR)')
	qMVAR = [element/10**6 for element in q]
	qMVARn = [element/10**6 for element in qnew]
	iw = plt.plot(qMVAR)
	niw = plt.plot(qMVARn)
	plt.legend([iw[0], niw[0]], ['NO IVVC','WITH IVVC'],bbox_to_anchor=(0., 0.915, 1., .102), loc=3,
		ncol=2, mode='expand', borderaxespad=0.1)
	plt.savefig(pJoin(modelDir,'imaginaryPower.png'))
	#voltage plots
	plt.figure('voltages as a function of time')
	f,ax = plt.subplots(2,sharex=True)
	f.suptitle('Min and Max voltages on the feeder')
	lv = ax[0].plot(lowVoltage,color = 'cadetblue')
	mv = ax[0].plot(meanVoltage,color = 'blue')
	hv = ax[0].plot(highVoltage, color = 'cadetblue')
	ax[0].legend([lv[0], mv[0], hv[0]], ['low voltage','mean voltage','high voltage'],bbox_to_anchor=(0., 0.915, 1., .1), loc=3,
		ncol=3, mode='expand', borderaxespad=0.1)
	ax[0].set_ylabel('NO IVVC')
	nlv = ax[1].plot(lowVoltagenew,color = 'cadetblue')
	nmv = ax[1].plot(meanVoltagenew,color = 'blue')
	nhv = ax[1].plot(highVoltagenew, color = 'cadetblue')
	ax[1].set_ylabel('WITH IVVC')
	plt.savefig(pJoin(modelDir,'Voltages.png'))
	#tap positions
	plt.figure('TAP positions NO IVVC')
	f,ax = plt.subplots(6,sharex=True)
	f.set_size_inches(10,12.0)
	#f.suptitle("Regulator Tap positions")
	ax[0].plot(tap['A'])
	ax[0].set_title('Regulator Tap positions NO IVVC')
	ax[0].set_ylabel('TAP A')
	ax[1].plot(tap['B'])
	ax[1].set_ylabel('TAP B')
	ax[2].plot(tap['C'])
	ax[2].set_ylabel('TAP C')
	ax[3].plot(tapnew['A'])
	ax[3].set_title('WITH IVVC')
	ax[3].set_ylabel('TAP A')
	ax[4].plot(tapnew['B'])
	ax[4].set_ylabel('TAP B')
	ax[5].plot(tapnew['C'])
	ax[5].set_ylabel('TAP C')
	for subplot in range(6):
		ax[subplot].set_ylim(-20,20)
	f.tight_layout()
	plt.savefig(pJoin(modelDir,'RegulatorTAPpositions.png'))
	#substation voltages
	plt.figure('substation voltage as a function of time')
	f,ax = plt.subplots(6,sharex=True)
	f.set_size_inches(10,12.0)
	#f.suptitle("voltages at substation NO IVVC")
	ax[0].plot(volt['A'])
	ax[0].set_title('Substation voltages NO IVVC')
	ax[0].set_ylabel('voltage A')
	ax[1].plot(volt['B'])
	ax[1].set_ylabel('voltage B')
	ax[2].plot(volt['C'])
	ax[2].set_ylabel('voltage C')
	ax[3].plot(voltnew['A'])
	ax[3].set_title('WITH IVVC')
	ax[3].set_ylabel('voltage A')
	ax[4].plot(voltnew['B'])
	ax[4].set_ylabel('voltage B')
	ax[5].plot(voltnew['C'])
	ax[5].set_ylabel('voltage C')
	f.tight_layout()
	plt.savefig(pJoin(modelDir,'substationVoltages.png'))
	#cap switches
	plt.figure('capacitor switch state as a function of time')
	f,ax = plt.subplots(6,sharex=True)
	f.set_size_inches(10,12.0)
	#f.suptitle("Capacitor switch state NO IVVC")
	ax[0].plot(switch['A'])
	ax[0].set_title('Capacitor switch state NO IVVC')
	ax[0].set_ylabel('switch A')
	ax[1].plot(switch['B'])
	ax[1].set_ylabel('switch B')
	ax[2].plot(switch['C'])
	ax[2].set_ylabel('switch C')
	ax[3].plot(switchnew['A'])
	ax[3].set_title('WITH IVVC')
	ax[3].set_ylabel('switch A')
	ax[4].plot(switchnew['B'])
	ax[4].set_ylabel('switch B')
	ax[5].plot(switchnew['C'])
	ax[5].set_ylabel('switch C')
	for subplot in range(6):
		ax[subplot].set_ylim(-2,2)
	f.tight_layout()
	plt.savefig(pJoin(modelDir,'capacitorSwitch.png'))
	#plt.show()
	#monetization
	timestamps = [stamp[:19] for stamp in output['Zregulator.csv']['# timestamp']]
	if timestamps != [stamp[:19] for stamp in output1['NewZregulator.csv']['# timestamp']]:
		raise ValueError('Baseline and controlled regulator timestamps must match.')
	peakSaveDollars, lossRedDollars, energyLostDollars = _monthlySavings(
		timestamps, p, pnew, realLoss, realLossnew, inputDict)
	simMonthList = list(peakSaveDollars)
	#money charts
	fig = plt.figure('cost benefit barchart',figsize=(10,8))
	ticks = list(range(len(simMonthList)))
	ticks1 = [element+0.15 for element in ticks]
	ticks2 = [element+0.30 for element in ticks]
	eld = [energyLostDollars[month] for month in simMonthList]
	lrd = [lossRedDollars[month] for month in simMonthList]
	psd = [peakSaveDollars[month] for month in simMonthList]
	bar_eld = plt.bar(ticks,eld,0.15,color='red')
	bar_psd = plt.bar(ticks1,psd,0.15,color='blue')
	bar_lrd = plt.bar(ticks2,lrd,0.15,color='green')
	plt.legend([bar_eld[0], bar_psd[0], bar_lrd[0]], ['energyLostDollars','peakReductionDollars','lossReductionDollars'],bbox_to_anchor=(0., 1.015, 1., .102), loc=3,
		ncol=2, mode='expand', borderaxespad=0.1)
	monShort = [month[:3] + (' ' + month.split()[1] if ' ' in month else '') for month in simMonthList]
	plt.xticks([t+0.15 for t in ticks],monShort)
	plt.ylabel('Utility Savings ($)')
	plt.savefig(pJoin(modelDir,'spendChart.png'))
	#cumulative savings graphs
	fig = plt.figure('cost benefit barchart',figsize=(10,5))
	outData['annualSave'] = _lifetimeSavings(modelDir, inputDict, sum(eld) + sum(lrd) + sum(psd))
	#data for highcharts
	outData['timeStamps'] = timestamps
	outData['noCVRPower'] = p
	outData['withCVRPower'] = pnew
	outData['noCVRLoad'] = whLoads[0]
	outData['withCVRLoad'] = whLoads[1]
	outData['noCVRLosses'] = whLosses[0]
	outData['withCVRLosses'] = whLosses[1]
	outData['noCVRTaps'] = tap
	outData['withCVRTaps'] = tapnew
	outData['noCVRSubVolts'] = volt
	outData['withCVRSubVolts'] = voltnew
	outData['noCVRCapSwitch'] = switch
	outData['withCVRCapSwitch'] = switchnew
	outData['noCVRHighVolt'] = highVoltage
	outData['withCVRHighVolt'] = highVoltagenew
	outData['noCVRLowVolt'] = lowVoltage
	outData['withCVRLowVolt'] = lowVoltagenew
	outData['noCVRMeanVolt'] = meanVoltage
	outData['withCVRMeanVolt'] = meanVoltagenew
	#monetization
	outData['simMonthList'] = monShort
	outData['energyLostDollars'] = energyLostDollars
	outData['lossRedDollars'] = lossRedDollars
	outData['peakSaveDollars'] = peakSaveDollars
	warnings = _scadaWarnings(localTree, attachments, timestamps, inputDict.get('voltageNodes', ''))
	if warnings:
		outData['warnings'] = '<strong>WARNING:</strong> ' + ' '.join(warnings)
	return outData


def _scadaWarnings(tree, attachments, timestamps, voltageNode):
	"""Check the active calibration player against the hours actually recorded."""
	player = next((obj for obj in tree.values() if obj.get('object') == 'player'
		and obj.get('name', '').strip('"\'') == 'scadaLoads'), None)
	if not player:
		return []
	profile = attachments.get(player.get('file', '').strip('"\''), '')
	warnings = []
	if isinstance(profile, str) and not any(obj.get('object') == 'house' for obj in tree.values()):
		# GridLAB-D timestamps include the feeder zone. OMF calibration files
		# use the same local clock, with or without the zone abbreviation.
		dates = [line.strip()[:19] for line in profile.splitlines() if ',' in line and line.lstrip()[:1].isdigit()]
		if dates and (timestamps[0] < dates[0] or timestamps[-1] > dates[-1]):
			warnings.append('The simulation includes hours outside the feeder’s SCADA data.')
	if not any(obj.get('name') == voltageNode for obj in tree.values()):
		warnings.append(f'The voltage node <i>{html.escape(str(voltageNode))}</i> does not exist in the feeder.')
	return warnings


def _quickLoads(tree, inputs):
	"""Return each triplex ZIP load and the VA needed per watt of feeder demand."""
	fractions = [float(inputs[key + '_percent']) for key in 'zip']
	if not all(0 <= v <= 1 for v in fractions) or not math.isclose(sum(fractions), 1, abs_tol=1e-6):
		raise ValueError('Z, I and P must be fractions from 0 to 1 that sum to 1.')
	pf = float(inputs['power_factor'])
	if not 0 < abs(pf) <= 1:
		raise ValueError('Use a nonzero power factor between -1 and 1.')
	parts = ('impedance', 'current', 'power')
	loads = []
	totalWatts = 0
	for key, node in tree.items():
		if node.get('object') == 'triplex_node':
			# A real component can override a complex value, or vice versa.
			fields = [k for k in node if k in ('power_12', 'power_12_real') and node[k] not in (None, '')]
			if not fields:
				continue
			watts = _num(node, fields[-1], 'W')
			node = tree[key] = {k: node[k] for k in ('name', 'phases', 'parent', 'latitude', 'longitude') if k in node}
			node.update(object='triplex_load', nominal_voltage='120')
			for part, share in zip(parts, fractions):
				node[part + '_fraction_12'] = str(share)
				node[part + '_pf_12'] = str(pf)
			# GridLAB-D takes base_power_12 in VA. The monthly inputs are watts.
			va = watts / abs(pf)
		elif node.get('object') == 'triplex_load':
			if node.get('base_power_12') in (None, ''):
				raise ValueError('Quick Estimate requires base_power_12 on existing triplex loads.')
			va = _num(node, 'base_power_12', 'VA')
			watts = va * sum(float(node.get(part + '_fraction_12', 0)) *
				abs(float(node.get(part + '_pf_12', 1))) for part in parts)
		else:
			continue
		loads.append((node, va))
		totalWatts += watts
	if not 0 < totalWatts < math.inf:
		raise ValueError('Quick Estimate requires positive, scalable triplex demand.')
	return [(obj, va / totalWatts) for obj, va in loads]


def _quickEstimate(modelDir, inputDict, tree, attachments):
	''' Estimate monthly CVR savings from monthly average and peak loads (W). Solve the feeder at ten load levels with the
	substation regulator at the baseline tap and at a lowered tap, interpolate the reductions to each month's loads, and value them. '''
	outData = {}
	rates = {k:float(inputDict[k]) for k in ['wholesaleEnergyCostPerKwh', 'retailEnergyCostPerKwh', 'peakDemandCostSpringPerKw',
		'peakDemandCostSummerPerKw', 'peakDemandCostFallPerKw', 'peakDemandCostWinterPerKw']}
	monthData = [{'monthId':i, 'monthName':name, 'histAverage':float(inputDict.get(name[0:3].lower() + 'Avg', 0)),
		'histPeak':float(inputDict.get(name[0:3].lower() + 'Peak', 0)), 'season':SEASONS[name]} for i, name in enumerate(MONTH_NAMES)]
	if not all(0 < row['histAverage'] <= row['histPeak'] < math.inf for row in monthData):
		raise ValueError('Each monthly average must be positive and no larger than the peak.')
	baselineTap = float(inputDict['baselineTap'])
	if not baselineTap.is_integer() or not -10 <= baselineTap <= 10:
		raise ValueError('Baseline Tap must be a whole number between -10 and 10.')
	baselineTap = int(baselineTap)
	loads = _quickLoads(tree, inputDict)
	# Graph the monthly loads in kW.
	fig = plt.figure(figsize=(10,6))
	outData['histPeak'] = [row['histPeak']/(10**3) for row in monthData]
	outData['histAverage'] = [row['histAverage']/(10**3) for row in monthData]
	outData['monthName'] = [name[0:3] for name in MONTH_NAMES]
	ticks = list(range(12))
	bar_peak = plt.bar(ticks,outData['histPeak'],color='gray')
	bar_avg = plt.bar(ticks,outData['histAverage'],color='dimgray')
	plt.legend([bar_peak[0],bar_avg[0]],['histPeak','histAverage'],bbox_to_anchor=(0., 1.015, 1., .102), loc=3,
		ncol=2, mode='expand', borderaxespad=0.1)
	plt.xticks([t+0.5 for t in ticks],MONTH_NAMES)
	plt.ylabel('Mean and peak historical power consumptions (kW)')
	fig.autofmt_xdate()
	plt.savefig(pJoin(modelDir,'scadaChart.png'))
	# Graph the feeder.
	plt.figure(figsize=(10,10))
	feeder.latLonNxGraph(feeder.treeToNxGraph(tree), neatoLayout=False)
	plt.savefig(pJoin(modelDir,'feederChart.png'))
	with open(pJoin(modelDir,'feederChart.png'),'rb') as inFile:
		outData['feederChart'] = base64.standard_b64encode(inFile.read()).decode('ascii')
	# Ten evenly spaced load levels, from the smallest monthly load rounded down to the largest rounded up, to one significant figure.
	def roundOne(x, direction):
		unit = 10.0**math.floor(math.log10(x))
		return direction(x/unit)*unit
	allLoads = [row['histPeak'] for row in monthData] + [row['histAverage'] for row in monthData]
	minLev, maxLev = roundOne(min(allLoads), math.floor), roundOne(max(allLoads), math.ceil)
	tenLoadLevels = [minLev] if minLev == maxLev else [minLev + (maxLev - minLev)*i/9 for i in range(10)]
	# The substation regulator (fed from the SWING bus) runs in manual control.
	for key in tree:
		if tree[key].get('clock','') == 'clock':
			tree[key] = {'timezone':'PST+8PDT', 'clock':'clock'}
	swing = [obj for obj in tree.values() if obj.get('bustype','').lower() == 'swing'][-1]
	reg = [obj for obj in tree.values() if obj.get('object','') == 'regulator' and obj.get('from','') == swing.get('name')][-1]
	regConfIndex = [key for key in tree if tree[key].get('name') == reg['configuration']][-1]
	# A downstream regulator may share this configuration. Move only the substation taps.
	if any(obj is not reg and obj.get('configuration') == reg['configuration'] for obj in tree.values()):
		regConfIndex = feeder.getMaxKey(tree) + 1
		names = {obj.get('name', '').strip('"') for obj in tree.values()}
		reg['configuration'] = 'omf_cvr_configuration'
		while reg['configuration'] in names:
			reg['configuration'] += '_'
	# Explicit taps on the regulator take precedence over the configuration in GridLAB-D.
	for phase in 'ABC':
		reg.pop('tap_' + phase, None)
	# Regulation 0.10 with 10 taps each way makes each tap 1% of nominal voltage.
	tree[regConfIndex] = {'name':reg['configuration'], 'object':'regulator_configuration', 'connect_type':'1', 'raise_taps':'10',
		'lower_taps':'10', 'CT_phase':'ABC', 'PT_phase':'ABC', 'regulation':'0.10', 'Control':'MANUAL', 'control_level':'INDIVIDUAL',
		'Type':'A', 'tap_pos_A':str(baselineTap), 'tap_pos_B':str(baselineTap), 'tap_pos_C':str(baselineTap)}
	substationBase = _substationBase(tree, swing, reg)
	lossFiles = _attachRecorders(tree, swing, reg)
	# At zero duration the regulator can report the initial FBS iterate, and
	# NR collectors start one interval late. Sample all devices at second 1.
	feeder.adjustTime(tree, 2, 'seconds', '2013-01-01')
	# Solve each load level at the baseline tap, then at the CVR tap.
	powerflows = []
	for doingCvr in [False, True]:
		for desiredLoad in tenLoadLevels:
			for obj, vaPerWatt in loads:
				obj['base_power_12'] = str(desiredLoad * vaPerWatt)
			if doingCvr:
				# Lower the tap one step per whole percent that the baseline's lowest meter voltage is above 114 V, less one step. Never raise it.
				lowVoltage = [row for row in powerflows if row['loadLevel'] == desiredLoad][-1]['lowVoltage']
				lower = int(math.floor((lowVoltage/114.0-1)*100)) - 1
				for phase in 'ABC':
					tree[regConfIndex]['tap_pos_' + phase] = str(max(-10, baselineTap - max(lower, 0)))
			output = _solve(tree, attachments, modelDir)
			p = output['Zregulator.csv']['power_in.real'][-1]
			q = output['Zregulator.csv']['power_in.imag'][-1]
			lossTotal = 0.0
			for device in lossFiles:
				for letter in ['A','B','C']:
					lossTotal += output[device]['sum(power_losses_' + letter + '.real)'][-1]
			subVolts = output['ZsubstationBottom.csv']
			powerflows.append({'doingCvr':doingCvr, 'loadLevel':desiredLoad, 'realPower':p, 'powerFactor':p/math.sqrt(p**2+q**2), 'losses':lossTotal,
				'subVoltage':sum(returnMag(subVolts['voltage_' + phase][-1], substationBase) for phase in 'ABC')/3,
				'lowVoltage':output['ZvoltageJiggle.csv']['min(voltage_12.mag)'][-1]/2,
				'highVoltage':output['ZvoltageJiggle.csv']['max(voltage_12.mag)'][-1]/2})
	# Interpolate the reductions (baseline minus CVR) between two load levels around each month's peak or average load.
	flows = {(row['doingCvr'], row['loadLevel']): row for row in powerflows}
	def reduction(load, prop):
		"""Use exact solutions at sampled loads and interpolate between immediate neighbors."""
		upper = next((i for i, level in enumerate(tenLoadLevels) if level >= load), len(tenLoadLevels) - 1)
		hi = tenLoadLevels[upper]
		yHi = flows[False, hi][prop] - flows[True, hi][prop]
		if upper == 0 or load == hi:
			return yHi
		lo = tenLoadLevels[upper - 1]
		yLo = flows[False, lo][prop] - flows[True, lo][prop]
		return yLo + (yHi - yLo) * (load - lo) / (hi - lo)
	for row in monthData:
		row['peakReduction'] = reduction(row['histPeak'], 'realPower')
		lossReduction = reduction(row['histAverage'], 'losses')
		# Substation demand includes losses. Only delivered energy earns the retail margin.
		row['energyReduction'] = reduction(row['histAverage'], 'realPower') - lossReduction
		row['lossReduction'] = lossReduction
		hours = 24 * calendar.monthrange(2013, row['monthId'] + 1)[1]
		row['energyReductionDollars'] = row['energyReduction']/1000 * hours * (rates['wholesaleEnergyCostPerKwh'] - rates['retailEnergyCostPerKwh'])
		row['peakReductionDollars'] = row['peakReduction']/1000 * rates['peakDemandCost' + row['season'] + 'PerKw']
		row['lossReductionDollars'] = row['lossReduction']/1000 * hours * rates['wholesaleEnergyCostPerKwh']
	# Tables of the power flows and of the monthly results, the latter from the season column on.
	toMatrix = lambda rows: [list(rows[0].keys())] + [list(row.values()) for row in rows]
	outData['monthDataMat'] = toMatrix(monthData)
	outData['monthDataPart'] = [row[4:] for row in outData['monthDataMat']]
	for fileName, matrix in [('powerflowTable.png', toMatrix(powerflows)), ('moneyTable.png', outData['monthDataPart'])]:
		plt.figure(figsize=(10,5))
		plt.axis('off')
		plt.tight_layout()
		plt.table(cellText=matrix[1:], loc='center', rowLabels=list(range(len(matrix)-1)), colLabels=matrix[0])
		plt.savefig(pJoin(modelDir,fileName))
	# Graph the money data.
	fig = plt.figure(figsize=(10,8))
	d1, d2, d3 = ([row[key] for row in monthData] for key in ['energyReductionDollars', 'lossReductionDollars', 'peakReductionDollars'])
	bar_erd = plt.bar(ticks,d1,color='red')
	bar_lrd = plt.bar(ticks,d2,color='green')
	bar_prd = plt.bar(ticks,d3,color='blue',yerr=[abs(x) for x in d2])
	plt.legend([bar_prd[0], bar_lrd[0], bar_erd[0]], ['peakReductionDollars','lossReductionDollars','energyReductionDollars'],bbox_to_anchor=(0., 1.015, 1., .102), loc=3,
		ncol=2, mode='expand', borderaxespad=0.1)
	plt.xticks([t+0.5 for t in ticks],MONTH_NAMES)
	plt.ylabel('Utility Savings ($)')
	plt.tight_layout()
	fig.autofmt_xdate()
	plt.savefig(pJoin(modelDir,'spendChart.png'))
	outData['energyReductionDollars'], outData['lossReductionDollars'], outData['peakReductionDollars'] = d1, d2, d3
	plt.figure(figsize=(10,5))
	outData['annualSave'] = _lifetimeSavings(modelDir, inputDict, sum(d1) + sum(d2) + sum(d3))
	return outData

def _attachRecorders(tree, swing, reg, extra=[]):
	''' Add recorders to tree, in files starting with Z, of line and transformer losses, the substation regulator reg's taps and input power,
	triplex meter voltages, and the voltages at the swing bus and below reg; then the extra recorders. '''
	losses = 'sum(power_losses_A.real),sum(power_losses_A.imag),sum(power_losses_B.real),sum(power_losses_B.imag),sum(power_losses_C.real),sum(power_losses_C.imag)'
	classes = {obj.get('object') for obj in tree.values()}
	lossGroups = [('Transformer', 'transformer'), ('Underground', 'underground_line'),
		('Overhead', 'overhead_line'), ('Triplex', 'triplex_line')]
	lossRecorders = [{'object': 'collector', 'file': 'Zlosses' + name + '.csv', 'group': 'class=' + group, 'limit': '0', 'property': losses}
		for name, group in lossGroups if group in classes]
	recorders = lossRecorders + [
		{'object': 'recorder', 'file': 'Zregulator.csv', 'limit': '0', 'parent': reg['name'], 'property': 'tap_A,tap_B,tap_C,power_in.real,power_in.imag'},
		{'object': 'collector', 'file': 'ZvoltageJiggle.csv', 'group': 'class=triplex_meter', 'limit': '0',
			'property': 'min(voltage_12.mag),mean(voltage_12.mag),max(voltage_12.mag),std(voltage_12.mag)'},
		{'object': 'recorder', 'file': 'ZsubstationTop.csv', 'limit': '0', 'parent': swing['name'], 'property': 'voltage_A,voltage_B,voltage_C'},
		{'object': 'recorder', 'file': 'ZsubstationBottom.csv', 'limit': '0', 'parent': reg['to'], 'property': 'voltage_A,voltage_B,voltage_C'}] + extra
	biggest = 1 + max([int(k) for k in tree.keys()])
	for index, rec in enumerate(recorders):
		tree[biggest + index] = rec
	return [rec['file'] for rec in lossRecorders]

def _lifetimeSavings(modelDir, inputDict, annualSavings):
	''' Return the cumulative savings in years 0 to 30 after installation, and plot them on the current figure in savingsChart.png. '''
	omCost, capitalCost = float(inputDict['omCost']), float(inputDict['capitalCost'])
	annualSave = [(annualSavings - omCost) * x - capitalCost for x in range(31)]
	plt.xlabel('Year After Installation')
	plt.xlim(0,30)
	plt.ylabel('Cumulative Savings ($)')
	plt.plot([0 for x in range(31)],c='gray')
	if annualSavings > omCost:
		plt.axvline(x=capitalCost/(annualSavings - omCost), ymin=0, ymax=1, c='gray', linestyle='--')
	plt.plot(annualSave, c='green')
	plt.savefig(pJoin(modelDir,'savingsChart.png'))
	return annualSave

def new(modelDir, **inputs):
	''' Create a new instance of this model. Returns true on success, false on failure. Keyword arguments replace default inputs. '''
	defaultInputs = {
		'modelType': modelName,
		'user': 'admin',
		'feederName1': 'ABEC Frank pre calib',
		'runTime': '',
		'mode': 'hourly',
		'capitalCost': 30000,
		'omCost': 1000,
		'wholesaleEnergyCostPerKwh': 0.06,
		'retailEnergyCostPerKwh': 0.10,
		'peakDemandCostSpringPerKw': 5.0,
		'peakDemandCostSummerPerKw': 10.0,
		'peakDemandCostFallPerKw': 6.0,
		'peakDemandCostWinterPerKw': 8.0,
		'simStart': '2011-01-01',
		'simLengthHours': 100,
		# Quick estimate inputs. The monthly average and peak loads (W) are those of the Coloma substation, which serves ABEC Columbia.
		'baselineTap': 3.0,
		'z_percent': 0.5,
		'i_percent': 0.0,
		'p_percent': 0.5,
		'power_factor': 0.9,
		'janAvg': 914000.0, 'janPeak': 1290000.0,
		'febAvg': 897000.0, 'febPeak': 1110000.0,
		'marAvg': 731000.0, 'marPeak': 1030000.0,
		'aprAvg': 864000.0, 'aprPeak': 2170000.0,
		'mayAvg': 1620000.0, 'mayPeak': 4580000.0,
		'junAvg': 2210000.0, 'junPeak': 5550000.0,
		'julAvg': 3570000.0, 'julPeak': 6260000.0,
		'augAvg': 3380000.0, 'augPeak': 5610000.0,
		'sepAvg': 1370000.0, 'sepPeak': 3740000.0,
		'octAvg': 1030000.0, 'octPeak': 1940000.0,
		'novAvg': 1020000.0, 'novPeak': 1340000.0,
		'decAvg': 1030000.0, 'decPeak': 1280000.0,
		**inputs}
	creationCode = __neoMetaModel__.new(modelDir, defaultInputs)
	try:
		shutil.copyfile(pJoin(__neoMetaModel__._omfDir, 'static', 'publicFeeders', defaultInputs['feederName1']+'.omd'), pJoin(modelDir, defaultInputs['feederName1']+'.omd'))
	except:
		return False
	return creationCode

def _substationBase(tree, swing, reg):
	"""Phase-to-neutral voltage at the recorder, in volts."""
	outputNode = next((obj for obj in tree.values() if obj.get('name') == reg['to']), {})
	if outputNode.get('nominal_voltage'):
		return _num(outputNode, 'nominal_voltage', 'V')
	return _num(swing, 'nominal_voltage', 'V', 7200)


def returnMag(value, nominalVoltage=7200):
	"""Express the magnitude of a GridLAB-D voltage on a 120 V base."""
	return 120.0 * abs(complex(str(value).replace('i', 'j'))) / nominalVoltage

@neoMetaModel_test_setup
def _tests():
	''' Run the default hourly simulation, then the quick estimate the retired cvrStatic model ran by default, on ABEC Columbia. '''
	for suffix, inputs in [('', {}), (' Quick Estimate', {'mode': 'quickEstimate', 'feederName1': 'ABEC Columbia'})]:
		modelLoc = pJoin(__neoMetaModel__._omfDir,'data','Model','admin','Automated Testing of ' + modelName + suffix)
		# Blow away old test results if necessary.
		shutil.rmtree(modelLoc, ignore_errors=True)
		new(modelLoc, **inputs)
		# Show the inputs, run, and show the outputs.
		__neoMetaModel__.renderAndShow(modelLoc)
		__neoMetaModel__.runForeground(modelLoc)
		__neoMetaModel__.renderAndShow(modelLoc)
		with open(pJoin(modelLoc, 'allOutputData.json')) as f:
			outData = json.load(f)
		assert ('monthDataMat' if inputs else 'timeStamps') in outData, 'Each mode has its own results.'

if __name__ == '__main__':
	_tests()
