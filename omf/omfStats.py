"""
Generate operational statistics, model inventories, image summaries, and traffic
summaries for an OMF deployment.
"""

import os, csv, json, collections, zipfile, io, tempfile
from datetime import datetime
import matplotlib
from matplotlib import pyplot as plt
#from iso3166 import countries
from omf.solvers import iso3166
from jinja2 import Template
import omf
# from REPIC import REPIC

# Template for map:
template = Template(
'''<!doctype html>
<html lang="en">
<head>
	<meta charset="utf-8">
	<meta name="viewport" content="width=device-width, initial-scale=1.0">
	<title>OMF Visitor Locations</title>
	<link rel="shortcut icon" href="/static/favicon.ico">
	<link rel="stylesheet" href="https://unpkg.com/leaflet@1.5.1/dist/leaflet.css" integrity="sha512-xwE/Az9zrjBIphAcBb3F6JVqxf46+CDLwfLMHloNu6KEQCAWi6HcDUbeOfBIptF7tcCzusKFjFw2yuvEpDL9wQ==" crossorigin="">
	<script src="https://unpkg.com/leaflet@1.5.1/dist/leaflet.js" integrity="sha512-GffPMF3RvMeYyc1LWMHtK8EbPv0iNZ8/oTtHPx9/cc2ILxQ+u905qIwdpULaqDkyBKgOaB57QTMg7ztg8Jm2Og==" crossorigin=""></script>
	<script src="https://unpkg.com/esri-leaflet@2.5.0/dist/esri-leaflet.js" integrity="sha512-ucw7Grpc+iEQZa711gcjgMBnmd9qju1CICsRaryvX7HJklK0pGl/prxKvtHwpgm5ZHdvAil7YPxI1oWPOWK3UQ==" crossorigin=""></script>
	<style>html, body, #mapid {height: 100%; margin: 0;}</style>
</head>
<body>
	<div id="mapid"></div>
	<script>
		// One circle per location, drawn on a canvas, so thousands of locations stay fast.
		var mymap = L.map('mapid', {renderer: L.canvas()}).setView([3,0], 3);
		L.esri.basemapLayer('Streets').addTo(mymap);
		{{ locations|tojson }}.forEach(function(latLng) {
			L.circleMarker(latLng, {radius: 4, weight: 1}).addTo(mymap);
		});
	</script>
</body>
</html>
''')

def genModelDatabase(outPath):
	'''Translates all models on serer to .tsv file'''
	modelDir = os.path.join(omf.omfDir, 'data', 'Model')
	with open(outPath, 'w') as statsFile:
		writer = csv.writer(statsFile, delimiter='\t', lineterminator='\n')
		writer.writerow(['Owner', 'Model Name', 'Type', 'Runtime (H:M:S)', 'Status', 'Created'])
		for owner in [x for x in os.listdir(modelDir) if not x.startswith('.')]:
			ownerDir = os.path.join(modelDir, owner)
			for project in [x for x in os.listdir(ownerDir) if not x.startswith('.')]:
				try:
					projectDir = os.path.join(ownerDir, project)
					with open(projectDir + '/allInputData.json') as j:
						jData = json.load(j)
					created = jData.get('created','2014-07-15 12:00:00').split('.')[0]
					if 'runTime' in jData:
						writer.writerow([owner, project, jData['modelType'], jData['runTime'], 'NOSTATUS', created])
					else:
						writer.writerow([owner, project, jData['modelType'], '0:00:00', 'NOSTATUS', created])
				except:
					pass #busted json

def genAllImages():
	'''Regenerate the stats images and the map of visitor locations from the models and the access log.'''
	# Beside the logs, not in the public omf/static: web.py serves these files to the admin only.
	path_prefix = os.path.dirname(__file__)
	# A temporary folder, since omf/scratch is not part of an installed package.
	with tempfile.TemporaryDirectory() as tempDir:
		model_db_path = os.path.join(tempDir, 'modelDatabase.tsv')
		genModelDatabase(model_db_path)
		modelDatabaseStats(model_db_path, os.path.join(path_prefix, 'model_db_stats.png'))
	log_path = os.path.join(path_prefix, 'omf.access.log')
	if os.path.exists(log_path): # Only gunicorn writes this log.
		trafficLogStats(log_path, os.path.join(path_prefix, 'traffic_log_stats.png'))

def modelDatabaseStats(dataFilePath, outFilePath):
	# Last run:
	# REPIC(time.strftime("%c"))  #OUTPUT: Mon Nov 26 15:34:39 2018
	# Import the data.
	"""
	Perform model database stats processing for OMF helper-library workflows.
	"""
	models = []
	with open(dataFilePath, 'r') as inFile:
		reader = csv.DictReader(inFile, delimiter='\t')
		for row in reader:
			models.append(row)
	# Example of what the data structure looks like:
	# REPIC(models[1:3])  #OUTPUT: [{'Status': 'NOSTATUS', 'Created': '2018-10-08 11:01:25', 'Runtime (H:M:S)': '0:00:00', 'Model Name': '30bus', 'Owner': 'test', 'Type': 'transmission'}, {'Status': 'NOSTATUS', 'Created': '2018-10-15 12:04:40', 'Runtime (H:M:S)': '0:00:00', 'Model Name': 'inProductionfewf', 'Owner': 'test', 'Type': 'solarDisagg'}]
	# Model count:
	# REPIC(len(models))  #OUTPUT: 63
	# Note that this will undercount users because some users view but don't create models.
	users = set([x['Owner'] for x in models])
	# User count:
	# REPIC(len(users))  #OUTPUT: 3
	organizations = set([x.split('@')[-1] for x in users])
	# Organizations with one or more users:
	# REPIC(len(organizations))  #OUTPUT: 3
	# Counts per model:
	modelTypes = set([x['Type'] for x in models])
	modelCounts = {x: len([y for y in models if y['Type'] == x]) for x in modelTypes}
	# REPIC(modelCounts)  #OUTPUT: {'neoPVWatts': 1, '_weatherPull': 1, 'storageDeferral': 2, '_dsoSimStudio': 1, 'distScenGen': 1, 'loadForecast': 1, 'storageArbitrage': 1, 'weatherPull': 1, 'vbatEvaluation': 2, 'resilientDist': 1, 'vbatDispatch': 1, 'pvWattsPlotly': 2, 'solarCashflow': 2, 'gridlabMulti': 8, 'voltageDrop': 5, '_gridBallast': 1, 'storageDispatch': 2, 'solarEngineering': 2, 'solarFinancial': 2, 'cvrStatic': 2, 'solarConsumer': 1, 'demandResponse': 1, 'circuitRealTime': 1, 'solarDisagg': 6, 'cvrDynamic': 1, 'transmission': 7, 'solarSunda': 1, '_storageDispatch': 1, 'storagePeakShave': 1, 'pvWatts': 3, '_vbatDispatch': 1}
	# Calculate users over time.
	def getYear(dateString):
		try:
			return dateString[0:4]
		except:
			return 'dateless'
	earliestDates = {x: min([getYear(y['Created']) for y in models if y['Owner'] == x]) for x in users}
	yearUsers = collections.Counter(earliestDates.values())
	# HACK: some models missing dates.
	#yearUsers['2014'] += yearUsers['']; yearUsers.pop('')
	# HACK: estimate 2017 number based on July data.
	#yearUsers['2017'] = yearUsers['2017']*2
	# Sort it for nice plotting.
	yearUsers = collections.OrderedDict(sorted(yearUsers.items()))
	# REPIC(yearUsers)  #OUTPUT: OrderedDict([('2014', 1), ('2017', 1), ('2018', 1)])
	# Plot users over time
	matplotlib.use('Agg')
	plt.style.use('ggplot')
	plt.figure(figsize=(15, 8))
	plt.subplot(2, 1, 1)
	xRanges2 = list(range(len(yearUsers.values())))
	plt.bar(xRanges2, list(yearUsers.values()), align='edge')
	ax = plt.gca()
	ax.set_xlim(-0.2, len(yearUsers.values()))
	ax = plt.gca()
	nowString = datetime.now().strftime('%Y-%m-%d')
	lowerUsers = [x.lower() for x in list(users)]
	orgPairs = [x.split('@') for x in lowerUsers]
	orgs = set([x[-1] for x in orgPairs if len(x)>1])
	ax.set_title('New Users on omf.coop by Year. Total: {}, Orgs:{}\nGenerated: {}'.format(len(users), len(orgs), nowString))
	plt.xticks([x + 0.4 for x in xRanges2], list(yearUsers.keys()))
	plt.subplots_adjust(bottom=0.2)
	# Plot the model counts.
	plt.subplot(2, 1, 2)
	xRanges = list(range(len(modelCounts.values())))
	plt.bar(xRanges, list(modelCounts.values()), align='edge')
	ax = plt.gca()
	ax.set_title("Count of Models on omf.coop by Type")
	ax.set_xlim(-0.2, len(modelCounts.values()))
	plt.xticks([x + 0.4 for x in xRanges], list(modelCounts.keys()), rotation='vertical')
	plt.subplots_adjust(bottom=0.2)
	plt.savefig(outFilePath)
	plt.close()

def _logLines(logsPath):
	'''Yield the lines of an access log, plain text or zipped, one at a time.'''
	if logsPath.endswith('.zip'):
		# Support for reading zipped logs.
		with zipfile.ZipFile(logsPath, 'r') as zfile:
			fname = [x for x in zfile.namelist() if '/' not in x][0]
			with zfile.open(fname) as zcontent_file:
				yield from io.TextIOWrapper(zcontent_file, encoding='utf-8', errors='replace')
	else:
		# Support for plain text logs.
		with open(logsPath, encoding='utf-8', errors='replace') as logfile:
			yield from logfile

def trafficLogStats(logsPath, outFilePath):
	"""
	Plot traffic stats from an access log (plain text or zipped) to outFilePath, and write the map of IP locations,
	ipLoc.html, beside it.
	"""
	# Create data structures for tracking metrics
	recordCount = collections.Counter()
	monthCount = collections.Counter()
	browserCount = collections.Counter()
	IPCount = collections.Counter()
	userCount = collections.Counter()
	locs = set()
	# Process the log file to generate hit and session counts.
	for line in _logLines(logsPath):
		# Now split and define things.
		words = line.split()
		if not words:
			continue
		# Browser Type
		if "Chrome" in line:
			browserCount["Chrome"] += 1
		elif "Firefox" in line:
			browserCount["FireFox"] += 1
		elif "Safari" in line:
			browserCount["Safari"] += 1
		elif "Explorer" in line:
			browserCount["Internet Explorer"] += 1
		else:
			browserCount["Other"] += 1
		# Get the month of access from the gunicorn timestamp, like [10/Oct/2000:13:55:36. strptime is several times faster than dateutil.
		try:
			accessDt = datetime.strptime(words[3][1:12], '%d/%b/%Y').strftime('%y-%m')
		except (IndexError, ValueError):
			accessDt = '19-01'
		# Is this is a unique viewer?
		ipStr = words[0]
		if ipStr not in userCount:
			# Add another user to the count.
			recordCount[accessDt] += 1
		# No matter what, we update the monthly count.
		monthCount[accessDt] += 1
		userCount[ipStr] += 1
	try:
		from geolite2 import geolite2
	except ImportError:
		geolite2 = None # The optional geoip extra. Without it there are no country stats or IP locations.
	# Look up the country and location of each IP once, not on every hit.
	if geolite2:
		reader = geolite2.reader()
		for ipStr, hits in userCount.items():
			try:
				ipInfo = reader.get(ipStr) or {}
			except ValueError:
				ipInfo = {} # Not an IP address.
			location = ipInfo.get('location', {})
			if 'latitude' in location:
				locs.add((location['latitude'], location['longitude']))
			country = ipInfo.get('country', {}).get('iso_code')
			if country == 'XK':
				IPCount["Kosovo"] += hits
			elif country:
				nation = iso3166.countries.get(country, None)
				IPCount[nation.name if nation else country] += hits
	# Render the HTML map of IP locations
	with open(os.path.join(os.path.dirname(outFilePath), 'ipLoc.html'), 'w') as f2:
		f2.write(template.render(locations=sorted(locs)))
	# Set up plotting:
	matplotlib.use('Agg')
	plt.style.use('ggplot')
	plt.figure(figsize=(15, 15))
	ggColors = [x['color'] for x in plt.rcParams['axes.prop_cycle']]
	# Session counts by month:
	log = collections.OrderedDict(sorted(recordCount.items(), key=lambda x:x[0]))
	plt.subplot(3, 1, 1)
	ax = plt.gca()
	totalSessions = "{:,}".format(sum(log.values()))
	creationTime = datetime.now().strftime('%Y-%m-%d')
	ax.set_title('Session Count By Month. Total: ' + totalSessions + '\nGenerated: ' + creationTime)
	barRange = list(range(len(log)))
	plt.bar(barRange, list(log.values()), align='center')
	step = max(1, len(log) // 24) # Label every month, or every step-th month of a long log, so the labels do not overlap.
	plt.xticks(barRange[::step], list(log)[::step], rotation='vertical')
	plt.axis('tight')
	# Hit counts by month:
	log = collections.OrderedDict(sorted(monthCount.items(), key=lambda x:x[0]))
	plt.subplot(3, 1, 2)
	ax = plt.gca()
	ax.set_title('Hit Count By Month. Total: ' + "{:,}".format(sum(log.values())))
	barRange = list(range(len(log)))
	plt.bar(barRange, list(log.values()), align='center')
	step = max(1, len(log) // 24)
	plt.xticks(barRange[::step], list(log)[::step], rotation='vertical')
	plt.axis('tight')
	# Plot the hits per user histogram:
	userElements = userCount.items()
	plt.subplot(3, 3, 7)
	userValues = list(pair[1] for pair in userElements)
	title = 'Histogram of Hits Per User'
	plt.title(title)
	plt.hist(userValues, bins=list(range(0, 50, 5)))
	# Country hit counts:
	countryTotal = str(len(IPCount))
	# Just look at top 10 countries:
	log = collections.OrderedDict(IPCount.most_common(10))
	plt.subplot(3, 3, 8)
	ax = plt.gca()
	title = 'Hits by Country. Total Countries: ' + countryTotal if geolite2 else 'Hits by Country: GeoIP database not installed\n(install the omf[geoip] extra)'
	ax.set_title(title)
	people = [x[0:14] for x in log.keys()]
	y_pos = list(range(len(people)))
	performance = [x for x in log.values()]
	ax.barh(y_pos, performance, align='center')
	ax.set_yticks(y_pos)
	ax.set_yticklabels(people, fontsize=8)
	ax.invert_yaxis()  # labels read top-to-bottom
	# Plot of the number of hits by IP address:
	# u_label_list = list(pair[0] for pair in userElements)
	# IPCounts = filter(lambda x: x[1] >= 100, [(l, s) for l, s in zip(u_label_list, userValues)])
	# colors  = ('red', 'green', 'orange', 'cyan', 'brown', 'grey', 'blue', 'indigo', 'beige', 'yellow')
	# plt.pie(sorted(userValues, reverse=True), colors=colors)
	# plt.axis("equal")
	# plt.legend(loc=(-0.15, 0.05), labels=sorted(IPCounts, key = lambda x: x[1], reverse=True), shadow=True)
	# plt.savefig('USER HITS' + '.png')
	# plt.show()
	# plt.close()
	# def IPConvert(ip):
	# 	removePeriods = ''.join(ip.split('.'))
	# 	final = removePeriods.replace(':', '')
	# 	return int((''.join(ip.split('.')).replace(':','')))
	# Browser type breakdown, leaving out Other:
	browserElements = [x for x in browserCount.most_common() if x[0] != 'Other']
	plt.subplot(3, 3, 9)
	if browserElements: # matplotlib cannot draw an empty pie.
		plt.pie([x[1] for x in browserElements], colors=ggColors)
		plt.legend(labels=['{}: {:,}'.format(*x) for x in browserElements], loc='upper center', bbox_to_anchor=(0.5, 0), shadow=True)
	plt.title('Browser Type Breakdown')
	# Adjust and write out the image.
	plt.subplots_adjust(left=0.1, right=0.9, hspace=0.35)
	plt.savefig(outFilePath)
	plt.close()

if __name__ == '__main__':
	genAllImages()