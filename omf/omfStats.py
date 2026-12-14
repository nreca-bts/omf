"""
Generate operational statistics, model inventories, image summaries, and traffic
summaries for an OMF deployment.
"""

import os, csv, json, collections, zipfile, io, tempfile, re
from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path
from datetime import datetime, timezone
import matplotlib
from matplotlib import pyplot as plt
from omf.solvers import iso3166
from jinja2 import Template
import omf

# Template for map:
template = Template(
'''<!doctype html>
<html lang="en">
<head>
	<meta charset="utf-8">
	<meta name="viewport" content="width=device-width, initial-scale=1.0">
	<title>OMF Visitor Locations</title>
	<link rel="shortcut icon" href="/static/images/favicon.ico">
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
	"""Write readable model inventories, leaving unknown creation dates blank."""
	from omf.models.__neoMetaModel__ import getStatus

	root = Path(omf.omfDir) / 'data' / 'Model'
	with open(outPath, 'w', encoding='utf-8', newline='') as statsFile:
		writer = csv.writer(statsFile, delimiter='\t', lineterminator='\n')
		writer.writerow(['Owner', 'Model Name', 'Type', 'Runtime (H:M:S)', 'Status', 'Created'])
		for path in root.glob('*/*/allInputData.json'):
			project = path.parent
			owner = project.parent.name
			if owner.startswith('.') or project.name.startswith('.'):
				continue
			try:
				data = json.loads(path.read_text(encoding='utf-8'))
			except (OSError, ValueError):
				continue  # A deleted, incomplete or malformed model cannot supply metadata.
			if not isinstance(data, dict) or not data.get('modelType'):
				continue
			created = str(data.get('created') or '').split('.')[0]
			writer.writerow([owner, project.name, data['modelType'], data.get('runTime', '0:00:00'),
				getStatus(str(project)), created])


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
	"""Count retained models and each owner's earliest known creation year in one pass."""
	earliest = {}
	modelCounts = collections.Counter()
	with open(dataFilePath, encoding='utf-8', newline='') as inFile:
		for row in csv.DictReader(inFile, delimiter='\t'):
			owner = row['Owner']
			modelCounts[row['Type']] += 1
			first = earliest.setdefault(owner, None)
			try:
				year = datetime.fromisoformat(row['Created'] or '').year
			except ValueError:
				continue  # Keep this owner, but prefer any dated model they have.
			earliest[owner] = min(first, year) if first else year

	yearUsers = collections.Counter(str(year) if year else 'Unknown' for year in earliest.values())
	orgs = {name.rsplit('@', 1)[1].lower() for name in earliest if '@' in name}
	plt.style.use('ggplot')
	fig, (users, models) = plt.subplots(2, 1, figsize=(15, 8))
	years = sorted(yearUsers)
	users.bar(years, [yearUsers[year] for year in years])
	users.set_title(f'Model owners by first dated model · {len(earliest):,} owners · email domains {len(orgs):,}')
	types = sorted(modelCounts, key=lambda name: (-modelCounts[name], name))
	models.bar(types, [modelCounts[name] for name in types])
	models.set_title(f'Models by type · {sum(modelCounts.values()):,} models')
	models.tick_params(axis='x', labelrotation=90)
	fig.tight_layout()
	plt.savefig(outFilePath)
	plt.close(fig)


def _logLines(logsPath):
	"""Stream a plain log or every log in a ZIP, including nested rotated logs."""
	if Path(logsPath).suffix.lower() == '.zip':
		with zipfile.ZipFile(logsPath) as archive:
			for entry in archive.infolist():
				if entry.is_dir() or entry.filename.startswith('__MACOSX/'):
					continue
				with archive.open(entry) as member:
					yield from io.TextIOWrapper(member, encoding='utf-8', errors='replace')
	else:
		with open(logsPath, encoding='utf-8', errors='replace') as logfile:
			yield from logfile


# Gunicorn combined access log. Only the final quoted field identifies the browser.
_ACCESS = re.compile(r'^(\S+) \S+ \S+ \[(\d{2}/[a-zA-Z]{3}/\d{4}):\d{2}:\d{2}:\d{2} [+-]\d{4}\] '
	r'"(?:[^"\\]|\\.)*" \d{3} (?:\d+|-) "(?:[^"\\]|\\.)*" "((?:[^"\\]|\\.)*)"\s*$')


@lru_cache(maxsize=1024)
def _month(day):
	try:
		return datetime.strptime(day, '%d/%b/%Y').strftime('%Y-%m')
	except ValueError:
		return None


def _browser(agent):
	# Some user agents include the names of several compatible browsers.
	for name, tokens in (
		('Edge', ('Edg/', 'Edge/', 'EdgA/', 'EdgiOS/')),
		('Opera', ('OPR/', 'Opera/')),
		('Firefox', ('Firefox/', 'FxiOS/')),
		('Chrome', ('Chrome/', 'CriOS/', 'Chromium/')),
		('Safari', ('Safari/',)),
		('Internet Explorer', ('MSIE ', 'Trident/')),
	):
		if any(token in agent for token in tokens):
			return name
	return 'Other'


def _visitorLocations(reader, userCount):
	"""Look up each address once, regardless of the number of hits."""
	IPCount = collections.Counter()
	locs = set()
	for ipStr, hits in userCount.items():
		try:
			ipInfo = reader.get(ipStr) or {}
		except ValueError:
			ipInfo = {} # Not an IP address.
		location = ipInfo.get('location', {})
		if location.get('latitude') is not None and location.get('longitude') is not None:
			locs.add((location['latitude'], location['longitude']))
		country = ipInfo.get('country', {}).get('iso_code')
		if country == 'XK':
			IPCount["Kosovo"] += hits
		elif country:
			nation = iso3166.countries.get(country, None)
			IPCount[nation.name if nation else country] += hits
	return IPCount, locs


def _geoipStats(userCount):
	"""Open the operator's local database afresh for each stats regeneration."""
	path = os.getenv('OMF_GEOIP_DATABASE')
	try:
		if path:
			import maxminddb
		else:
			from geolite2 import geolite2
	except ImportError:
		return collections.Counter(), set(), 'Hits by Country: GeoIP database not installed\n(install the omf[geoip] extra)'
	if path:
		try:
			with maxminddb.open_database(path) as reader:
				metadata = reader.metadata()
				if metadata.database_type not in ('GeoLite2-City', 'GeoIP2-City'):
					raise ValueError('A City database is required.')
				date = datetime.fromtimestamp(metadata.build_epoch, timezone.utc).date()
				source = f'{metadata.database_type} ({date})'
				countries, locations = _visitorLocations(reader, userCount)
		except (OSError, ValueError, OverflowError, maxminddb.InvalidDatabaseError):
			# Keep the other charts available without silently substituting stale data.
			return collections.Counter(), set(), 'City database unavailable\nCheck OMF_GEOIP_DATABASE'
	else:
		source = 'Legacy GeoLite2 data (2018)'
		countries, locations = _visitorLocations(geolite2.reader(), userCount)
	return countries, locations, f'Hits by Country. Total Countries: {len(countries)}\n{source}'


def trafficLogStats(logsPath, outFilePath):
	"""Plot hits and monthly distinct addresses from Gunicorn logs, plus a location map."""
	monthCount = collections.Counter()
	monthlyIPs = collections.defaultdict(set)
	browserCount = collections.Counter()
	userCount = collections.Counter()
	skipped = 0
	for line in _logLines(logsPath):
		if not line.strip():
			continue
		match = _ACCESS.match(line)
		month = _month(match[2]) if match else None
		if month is None:
			skipped += 1
			continue
		monthCount[month] += 1
		browserCount[_browser(match[3])] += 1
		ipStr = match[1]
		if ipStr not in userCount:
			try:
				ip_address(ipStr)
			except ValueError:
				continue  # Still a hit, but no usable address for the visitor charts.
		monthlyIPs[month].add(ipStr)
		userCount[ipStr] += 1
	IPCount, locs, countryTitle = _geoipStats(userCount)
	# Render the HTML map of IP locations
	with open(os.path.join(os.path.dirname(outFilePath), 'ipLoc.html'), 'w') as f2:
		f2.write(template.render(locations=sorted(locs)))
	# Set up plotting:
	matplotlib.use('Agg')
	plt.style.use('ggplot')
	plt.figure(figsize=(15, 15))
	ggColors = [x['color'] for x in plt.rcParams['axes.prop_cycle']]
	months = sorted(monthCount)
	step = max(1, len(months) // 24)
	def monthlyBars(position, title, values):
		ax = plt.subplot(3, 1, position)
		ax.bar(range(len(months)), values)
		ax.set_xticks(range(0, len(months), step))
		ax.set_xticklabels([m[2:] for m in months[::step]], rotation=90)
		ax.set_title(title)

	monthlyBars(1, f'Distinct IP addresses by month · {len(userCount):,} across the log',
		[len(monthlyIPs[m]) for m in months])
	monthlyBars(2, f'Hits by month · {sum(monthCount.values()):,} hits · {skipped:,} invalid log lines skipped',
		[monthCount[m] for m in months])
	# Keep high-volume addresses in an explicit overflow bin.
	bins = collections.Counter(min(hits // 10, 5) for hits in userCount.values())
	ax = plt.subplot(3, 3, 7)
	ax.bar(['1–9', '10–19', '20–29', '30–39', '40–49', '50+'], [bins[i] for i in range(6)])
	ax.set_title('Hits per IP address')
	ax.set_ylabel('Addresses')
	# Country hit counts:
	# Just look at top 10 countries:
	log = collections.OrderedDict(IPCount.most_common(10))
	plt.subplot(3, 3, 8)
	ax = plt.gca()
	ax.set_title(countryTitle)
	people = [x[0:14] for x in log.keys()]
	y_pos = list(range(len(people)))
	performance = [x for x in log.values()]
	ax.barh(y_pos, performance, align='center')
	ax.set_yticks(y_pos)
	ax.set_yticklabels(people, fontsize=8)
	ax.invert_yaxis()  # labels read top-to-bottom
	# Browser type breakdown, leaving out Other:
	browserElements = sorted(((name, n) for name, n in browserCount.items() if name != 'Other'),
		key=lambda item: (-item[1], item[0]))
	plt.subplot(3, 3, 9)
	if browserElements: # matplotlib cannot draw an empty pie.
		plt.pie([x[1] for x in browserElements], colors=ggColors)
		plt.legend(labels=['{}: {:,}'.format(*x) for x in browserElements], loc='upper center', bbox_to_anchor=(0.5, 0), shadow=True)
	plt.title('Recognized browsers')
	# Adjust and write out the image.
	plt.subplots_adjust(left=0.1, right=0.9, hspace=0.35)
	plt.savefig(outFilePath)
	plt.close()

if __name__ == '__main__':
	genAllImages()