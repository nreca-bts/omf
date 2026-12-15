import collections
import datetime
import json
import os
import re
import sys
import tempfile
import threading
import types
import unittest
import zipfile
from unittest.mock import MagicMock, patch

import omf
from omf import omfStats, web

COUNTRIES = ['US', 'CA', 'MX', 'BR', 'GB', 'FR', 'DE', 'IN', 'CN', 'JP', 'AU', 'ZA', 'NG', 'KE', 'XK']


class FakeGeolite2:
    '''Stands in for the optional maxminddb-geolite2 package: reader().get(ip) returns a record or None, and raises
    ValueError for something that is not an IP address. 1.x.x.x is in COUNTRIES[0], 2.x.x.x in COUNTRIES[1], and so on.'''
    def reader(self):
        return self

    def get(self, ip):
        first = int(ip.split('.')[0])
        if first > len(COUNTRIES):
            return None
        return {'country': {'iso_code': COUNTRIES[first - 1]}, 'location': {'latitude': first, 'longitude': -first}}


def log_line(ip, agent):
    return '{} - - [01/Mar/2024:10:00:00 +0000] "GET / HTTP/1.1" 200 5 "-" "{}"\n'.format(ip, agent)


def plotted_axes(stats_function, *args):
    '''Run a stats function and return the axes of the figure it saves.'''
    figures = []
    with patch.object(omfStats.plt, 'savefig', side_effect=lambda path: figures.append(omfStats.plt.gcf())):
        stats_function(*args)
    return figures[0].axes


def text_mode_tail(path, line_count):
    '''What the omfStats page showed before reading logs backward: the file read in text mode, last lines kept.'''
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        return [line.rstrip('\n') for line in collections.deque(f, maxlen=line_count)]


class TailLogTests(unittest.TestCase):
    def test_tail_matches_reading_the_whole_file(self):
        block = 64 * 1024
        cases = {
            'normal': b''.join(b'10.0.0.%d - - "GET / HTTP/1.1" 200 5\n' % (i % 250) for i in range(20000)),
            'empty': b'',
            'blank lines': b'\n\na\n\n',
            'no trailing newline': b'first\n' * 3000 + b'last',
            'very long lines': b''.join(b'x' * (100 * 1024 + i) + b'\n' for i in range(8)),
            'CRLF': b'crlf line\r\n' * 30000,
            'CR only': b'cr line\r' * 30000,
            'invalid UTF-8': b'bad \xff\xfe \xc3\x28 \xe2\x82 ok \xe2\x82\xac\n' * 20000,
            'CRLF split at a block edge': b'head\n' + b'before\r' + b'\n' + b'y' * (block - 2) + b'\n',
            'euro sign split at a block edge': b'head\n' + b'\xe2' + b'\x82\xac' + b'y' * (block - 3) + b'\n',
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'omf.access.log')
            for name, data in cases.items():
                with open(path, 'wb') as f:
                    f.write(data)
                for line_count in (1, 2, 250, 1000):
                    with self.subTest(name=name, line_count=line_count):
                        self.assertEqual(web._read_last_lines(path, line_count), text_mode_tail(path, line_count))
            with patch.object(web, '_omfDir', tmp):
                info = web._tail_log_file('omf.access.log', 250)
                self.assertEqual((info['lines'], info['size'], info['error']), (text_mode_tail(path, 250), len(data), None))
                self.assertEqual(web._tail_log_file('omf.error.log', 250)['error'], 'Log file not found.')


@patch.dict(os.environ, OMF_GEOIP_DATABASE='')
class OmfStatsTests(unittest.TestCase):
    def test_new_users_are_counted_in_every_year(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'modelDatabase.tsv')
            with open(path, 'w') as f:
                f.write('Owner\tModel Name\tType\tRuntime (H:M:S)\tStatus\tCreated\n')
                for year, users in ((2016, 1), (2018, 3), (2020, 2)):
                    for i in range(users):
                        f.write('u{0}_{1}\tfirst\tpvWatts\t0:00:01\tNOSTATUS\t{0}-05-01 10:00:00\n'.format(year, i))
                        f.write('u{0}_{1}\tlater\tvoltageDrop\t0:00:01\tNOSTATUS\t2024-05-01 10:00:00\n'.format(year, i))
            users_by_year = plotted_axes(omfStats.modelDatabaseStats, path, os.path.join(tmp, 'model_db_stats.png'))[0]
            self.assertEqual([t.get_text() for t in users_by_year.get_xticklabels()], ['2016', '2018', '2020'])
            self.assertEqual([bar.get_height() for bar in users_by_year.patches], [1, 3, 2])

    def test_traffic_stats_with_more_than_eleven_countries(self):
        # Hits from 15 countries (i + 1 hits from the i-th), one from an unknown IP, one from a host that is not an IP, a blank
        # line, a line with no timestamp, and a byte that is not UTF-8.
        lines = [log_line('{}.0.0.1'.format(i + 1), 'Mozilla/5.0 Firefox/120.0') for i in range(len(COUNTRIES)) for _ in range(i + 1)]
        lines += [log_line('99.0.0.1', 'curl/8.5.0'), '\n', log_line('-', 'Mozilla/5.0 Chrome/120.0'), 'garbage\n']
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'omf.access.log')
            with open(path, 'wb') as f:
                f.write(''.join(lines).encode().replace(b'GET /', b'GET /\xff', 1))
            with zipfile.ZipFile(path + '.zip', 'w') as z:
                z.write(path, 'omf.access.log')
            for log_path in (path, path + '.zip'):
                with self.subTest(log=os.path.basename(log_path)), patch.dict(sys.modules, geolite2=types.SimpleNamespace(geolite2=FakeGeolite2())):
                    axes = plotted_axes(omfStats.trafficLogStats, log_path, os.path.join(tmp, 'traffic_log_stats.png'))
                    hits_by_month, countries, browsers = axes[1], axes[3], axes[4]
                    self.assertEqual([t.get_text() for t in hits_by_month.get_xticklabels()], ['24-03'])
                    self.assertEqual([bar.get_height() for bar in hits_by_month.patches], [122])
                    self.assertEqual(countries.get_title(), 'Hits by Country. Total Countries: 15\nLegacy GeoLite2 data (2018)')
                    self.assertEqual([t.get_text() for t in countries.get_yticklabels()][:3], ['Kosovo', 'Kenya', 'Nigeria'])
                    self.assertEqual([bar.get_width() for bar in countries.patches], list(range(15, 5, -1)))
                    self.assertEqual([t.get_text() for t in browsers.get_legend().get_texts()], ['Firefox: 120', 'Chrome: 1'])
                    with open(os.path.join(tmp, 'ipLoc.html')) as f:
                        page = f.read()
                    self.assertIn("L.esri.basemapLayer('Streets')", page)
                    self.assertNotIn('TBD', page)
                    self.assertNotIn('mapbox', page)
                    locations = json.loads(re.search(r'(\[.*\])\.forEach', page).group(1))
                    self.assertEqual(locations, [[i, -i] for i in range(1, 16)])

    def test_local_city_database_reopens_for_each_regeneration(self):
        path = '/example/GeoLite2-City.mmdb'
        database = MagicMock()
        reader = database.__enter__.return_value
        reader.metadata.return_value = types.SimpleNamespace(database_type='GeoLite2-City', build_epoch=1704067200)
        reader.get.side_effect = [FakeGeolite2().get('2.0.0.1'), FakeGeolite2().get('3.0.0.1')]
        module = types.SimpleNamespace(open_database=MagicMock(return_value=database), InvalidDatabaseError=RuntimeError)
        with patch.dict(os.environ, OMF_GEOIP_DATABASE=path), patch.dict(sys.modules, maxminddb=module, geolite2=None):
            for index, country in ((2, 'Canada'), (3, 'Mexico')):
                counts, locations, title = omfStats._geoipStats({'192.0.2.1': 5})
                self.assertEqual(counts, {country: 5})
                self.assertEqual(locations, {(index, -index)})
                self.assertIn('GeoLite2-City (2024-01-01)', title)
        module.open_database.assert_called_with(path)
        self.assertEqual(module.open_database.call_count, 2)
        self.assertEqual(database.__exit__.call_count, 2)
        self.assertEqual(reader.get.call_count, 2)

    def test_wrong_database_is_closed_before_use(self):
        database = MagicMock()
        reader = database.__enter__.return_value
        reader.metadata.return_value.database_type = 'GeoLite2-ASN'
        module = types.SimpleNamespace(open_database=MagicMock(return_value=database), InvalidDatabaseError=RuntimeError)
        with patch.dict(os.environ, OMF_GEOIP_DATABASE='asn.mmdb'), patch.dict(sys.modules, maxminddb=module):
            counts, locations, title = omfStats._geoipStats({'192.0.2.1': 1})
        self.assertFalse(counts or locations)
        self.assertIn('Check OMF_GEOIP_DATABASE', title)
        reader.get.assert_not_called()
        database.__exit__.assert_called_once()

    def test_bad_database_keeps_traffic_counts_and_clears_old_map(self):
        legacy = types.SimpleNamespace(geolite2=FakeGeolite2())
        module = types.SimpleNamespace(open_database=MagicMock(side_effect=OSError()), InvalidDatabaseError=RuntimeError)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, OMF_GEOIP_DATABASE='missing.mmdb'), \
                patch.dict(sys.modules, maxminddb=module, geolite2=legacy):
            path = os.path.join(tmp, 'access.log')
            with open(path, 'w') as f:
                f.write(log_line('1.0.0.1', 'Firefox/120'))
            axes = plotted_axes(omfStats.trafficLogStats, path, os.path.join(tmp, 'traffic.png'))
            self.assertEqual(axes[1].patches[0].get_height(), 1)
            self.assertIn('Check OMF_GEOIP_DATABASE', axes[3].get_title())
            with open(os.path.join(tmp, 'ipLoc.html')) as f:
                self.assertIn('[].forEach', f.read())

    def test_returning_addresses_and_rotated_logs(self):
        january = log_line('192.0.2.1', 'Chrome/124 Safari/537 Edg/124').replace('Mar/', 'Jan/')
        february = log_line('192.0.2.1', 'Firefox/122').replace('Mar/', 'Feb/').replace('GET / ', 'GET /Chrome ')
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, geolite2=None):
            path = os.path.join(tmp, 'logs.zip')
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('logs/feb.log', february + 'not a request\n')
                archive.writestr('logs/jan.log', january * 51)
            visitors, hits, histogram, _, browsers = plotted_axes(
                omfStats.trafficLogStats, path, os.path.join(tmp, 'traffic.png'))
            self.assertEqual([t.get_text() for t in visitors.get_xticklabels()], ['24-01', '24-02'])
            self.assertEqual([bar.get_height() for bar in visitors.patches], [1, 1])
            self.assertEqual([bar.get_height() for bar in hits.patches], [51, 1])
            self.assertEqual(histogram.patches[-1].get_height(), 1)
            self.assertEqual([t.get_text() for t in browsers.get_legend().get_texts()], ['Edge: 51', 'Firefox: 1'])

    def test_undated_models_do_not_create_fictitious_users_in_2014(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(omf, 'omfDir', tmp):
            path = os.path.join(tmp, 'models.tsv')
            omfStats.genModelDatabase(path)
            for owner, name, created in [('amy', 'a', None), ('amy', 'b', '2023-04-01'), ('ben', 'c', '')]:
                project = os.path.join(tmp, 'data', 'Model', owner, name)
                os.makedirs(project)
                with open(os.path.join(project, 'allInputData.json'), 'w') as f:
                    json.dump({'modelType': 'pvWatts', 'created': created}, f)
            omfStats.genModelDatabase(path)
            owners, models = plotted_axes(omfStats.modelDatabaseStats, path, os.path.join(tmp, 'models.png'))
            self.assertEqual([t.get_text() for t in owners.get_xticklabels()], ['2023', 'Unknown'])
            self.assertEqual([bar.get_height() for bar in owners.patches], [1, 1])
            self.assertEqual(models.patches[0].get_height(), 3)

    def test_traffic_stats_without_geolite2(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, geolite2=None):
            path = os.path.join(tmp, 'omf.access.log')
            with open(path, 'w') as f:
                f.write(log_line('1.0.0.1', 'curl/8.5.0'))
            countries = plotted_axes(omfStats.trafficLogStats, path, os.path.join(tmp, 'traffic_log_stats.png'))[3]
            self.assertEqual(countries.get_title(), 'Hits by Country: GeoIP database not installed\n(install the omf[geoip] extra)')
            with open(os.path.join(tmp, 'ipLoc.html')) as f:
                self.assertIn('[].forEach', f.read())

    def test_long_logs_label_every_few_months(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'omf.access.log')
            months = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()
            with open(path, 'w') as f:
                for i in range(100):
                    f.write(log_line('1.0.0.1', 'curl/8.5.0').replace('Mar/2024', '{}/{}'.format(months[i % 12], 2016 + i // 12)))
            hits_by_month = plotted_axes(omfStats.trafficLogStats, path, os.path.join(tmp, 'traffic_log_stats.png'))[1]
            self.assertEqual(len(hits_by_month.patches), 100)
            labels = [t.get_text() for t in hits_by_month.get_xticklabels()]
            self.assertEqual((len(labels), labels[:3]), (25, ['16-01', '16-05', '16-09']))

    def test_gen_all_images_needs_no_scratch_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            model = os.path.join(tmp, 'data', 'Model', 'admin', 'test')
            os.makedirs(model)
            with open(os.path.join(model, 'allInputData.json'), 'w') as f:
                json.dump({'modelType': 'voltageDrop', 'created': '2020-01-01 00:00:00.1'}, f)
            with open(os.path.join(tmp, 'omf.access.log'), 'w') as f:
                f.write(log_line('1.0.0.1', 'curl/8.5.0'))
            with patch.object(omf, 'omfDir', tmp), patch.object(omfStats, '__file__', os.path.join(tmp, 'omfStats.py')):
                omfStats.genAllImages()
            self.assertEqual(sorted(os.listdir(tmp)), ['data', 'ipLoc.html', 'model_db_stats.png', 'omf.access.log', 'traffic_log_stats.png'])


@unittest.skipIf(os.name == 'nt', 'Without fcntl locks the page cannot tell that a regeneration is running.')
class OmfStatsPageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = temp.name
        os.makedirs(os.path.join(self.root, 'data', 'User'))
        for name in ('admin', 'someone'):
            with open(os.path.join(self.root, 'data', 'User', name + '.json'), 'w') as f:
                json.dump({'username': name}, f)
        for patcher in (
            patch.object(web, '_omfDir', self.root),
            patch.object(web, 'path_manager', web.PathManager(self.root)),
            patch.object(web, '_send_email', side_effect=AssertionError('no email')),
            patch.object(web, 'Process'),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        web.Process.return_value.is_alive.return_value = False
        self.client = web.app.test_client()
        self.log_in('admin')

    def log_in(self, name):
        with self.client.session_transaction() as session:
            session['_user_id'] = name
            session['_csrf_token'] = 'test-token'

    def page(self):
        return self.client.get('/omfStats').get_data(as_text=True)

    def regenerate(self, data={'_csrf_token': 'test-token'}):
        return self.client.post('/regenOmfStats', data=data, headers={'Origin': 'http://localhost:5001'})

    def test_page_shows_when_the_stats_were_generated(self):
        self.assertIn('Stats have not been generated yet.', self.page())
        for name in web.OMF_STATS_FILES:
            path = os.path.join(self.root, name)
            open(path, 'w').close()
            os.utime(path, (1700000000, 1700000000))
        page = self.page()
        for name in web.OMF_STATS_FILES:
            self.assertIn('src="/omfStats/{}?v=1700000000"'.format(name), page)
        self.assertIn('Stats generated {}.'.format(datetime.datetime.fromtimestamp(1700000000).strftime('%Y-%m-%d %H:%M:%S')), page)

    def test_regenerate_starts_a_background_process(self):
        response = self.regenerate()
        self.assertEqual((response.status_code, response.location), (302, '/omfStats'))
        web.Process.assert_called_once_with(target=web._regen_omf_stats, args=[])
        web.Process.return_value.start.assert_called_once_with()

    def test_page_shows_a_running_regeneration_and_regenerate_waits_for_it(self):
        with open(os.path.join(self.root, web.OMF_STATS_LOCK_NAME), 'a') as lock_file:
            web.fcntl.flock(lock_file, web.fcntl.LOCK_EX)
            page = self.page()
            self.assertIn('Regenerating stats since', page)
            self.assertIn('Reload the page to see when it finishes.', page)
            self.assertNotIn('http-equiv="refresh"', page)
            self.assertIn('disabled>Regenerate Stats', page)
            self.assertEqual(self.regenerate().location, '/omfStats')
            web.Process.assert_not_called()
            with patch.object(omfStats, 'genAllImages') as gen_all_images:
                web._regen_omf_stats()
            gen_all_images.assert_not_called()
        self.assertNotIn('Regenerating stats since', self.page())

    def test_regeneration_holds_the_lock_until_it_finishes(self):
        started = []
        with patch.object(omfStats, 'genAllImages', side_effect=lambda: started.append(web._omf_stats_regen_started())):
            web._regen_omf_stats()
        self.assertIsNotNone(started[0])
        self.assertIsNone(web._omf_stats_regen_started())

    def test_a_page_load_does_not_stop_a_regeneration(self):
        # A page load holds a shared lock for a moment to see whether a regeneration is running.
        with open(os.path.join(self.root, web.OMF_STATS_LOCK_NAME), 'a') as lock_file:
            web.fcntl.flock(lock_file, web.fcntl.LOCK_SH)
            threading.Timer(0.1, web.fcntl.flock, (lock_file, web.fcntl.LOCK_UN)).start()
            with patch.object(omfStats, 'genAllImages') as gen_all_images:
                web._regen_omf_stats()
        gen_all_images.assert_called_once_with()

    def test_only_admin_can_see_the_stats_files(self):
        for name in ('ipLoc.html', 'omf.access.log'):
            with open(os.path.join(self.root, name), 'w') as f:
                f.write('visitor locations')
        with self.client.get('/omfStats/ipLoc.html') as response:
            self.assertEqual((response.status_code, response.get_data(as_text=True)), (200, 'visitor locations'))
        self.assertEqual(self.client.get('/omfStats/omf.access.log').status_code, 404)
        self.assertIn('/login_page', web.app.test_client().get('/omfStats/ipLoc.html').location)
        self.log_in('someone')
        self.assertEqual(self.client.get('/omfStats/ipLoc.html').location, '/')

    def test_only_admin_can_see_or_regenerate_and_only_with_the_csrf_token(self):
        self.assertEqual(self.regenerate(data={}).status_code, 403)
        self.log_in('someone')
        self.assertEqual(self.client.get('/omfStats').location, '/')
        self.assertEqual(self.regenerate().location, '/')
        web.Process.assert_not_called()


if __name__ == '__main__':
    unittest.main()
