import json
import os
import re
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from urllib3.exceptions import ReadTimeoutError

from omf.solvers import weather
from omf.models import weatherPull


def call_with_stalled_server(test, reply, timeout_name, call):
    '''Run call with requests.get sent to a local server that sends reply and then stops answering, and with the weather
    module's timeout_name patched to 0.5 s. Return the RuntimeError that call raised.'''
    listener = socket.create_server(('127.0.0.1', 0))
    listener.settimeout(0.1)
    held, stop = [], threading.Event()

    def accept():
        while not stop.is_set():
            try:
                connection = listener.accept()[0]
                held.append(connection)
                if reply:
                    connection.settimeout(5)
                    connection.recv(65536)  # The request.
                    connection.sendall(reply)
            except OSError:
                pass

    acceptor = threading.Thread(target=accept, daemon=True)
    acceptor.start()

    def close():
        stop.set()
        acceptor.join(5)
        listener.close()
        for connection in held:
            connection.close()

    test.addCleanup(close)
    url = f'http://127.0.0.1:{listener.getsockname()[1]}/stalled'
    session = weather.requests.Session()
    session.trust_env = False  # Ignore any proxy settings.
    test.addCleanup(session.close)
    outcome = {}

    def run():
        try:
            call()
        except Exception as error:
            outcome['error'] = error

    def get(*args, **kwargs):
        # Keep the caller's query and timeout. Old code passed no timeout, so the request waits until the server closes.
        return session.get(url, params=kwargs.get('params'), timeout=kwargs.get('timeout'))

    # create=True lets this test show the old code, which had no timeout, waiting on the server.
    with patch.object(weather, timeout_name, 0.5, create=True), patch.object(weather.requests, 'get', side_effect=get):
        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(15)
        test.assertFalse(worker.is_alive(), 'The download was still waiting for the stalled server after 15 seconds.')
    test.assertIsInstance(outcome.get('error'), RuntimeError)
    return outcome['error']


class WeatherPullTests(unittest.TestCase):
    def download(self, source, payload, **options):
        response = SimpleNamespace(status_code=200, text=payload, content=payload.encode(),
                                   iter_lines=lambda: payload.encode().splitlines())
        inputs = dict(source=source, LatInput='42', LonInput='-71', pullCDSCoperData='off', **options)
        with tempfile.TemporaryDirectory() as folder, patch.object(weather.requests, 'get', return_value=response) as get:
            result = weatherPull.work(folder, inputs)
            rows = (Path(folder) / 'weather.csv').read_text().splitlines()
            self.assertEqual([float(row) for row in rows], result['rawData'])
            return result, get.call_args

    def test_asos_latest_numeric_reading_and_calendar_boundaries(self):
        payload = """station,valid,tmpc
ABC,2019-12-31 23:59,11
ABC,2020-01-01 00:01,-99
ABC,2020-01-01 01:35,0
ABC,2020-01-01 01:10,7
ABC,2020-01-01 01:42,M
ABC,2020-02-29 00:18,-1.5
ABC,2020-12-31 23:51,2.75
ABC,2021-01-01 00:20,123"""
        options = dict(stationASOS='ABC', weatherParameterASOS='tmpc')
        out, _ = self.download('ASOS', payload, year='2020', **options)
        self.assertEqual(len(out['rawData']), 8784)
        self.assertEqual(out['errorCount'], 8780)
        self.assertEqual(out['rawData'][:3], [-99, 0, -9999])
        self.assertEqual(out['rawData'][1416], -1.5)
        self.assertEqual(out['rawData'][-1], 2.75)
        ordinary, _ = self.download('ASOS', payload, year='2019', **options)
        self.assertEqual(len(ordinary['rawData']), 8760)
        self.assertEqual(ordinary['rawData'][-1], 11)

    def test_asos_request_has_a_timeout_and_clear_errors(self):
        response = SimpleNamespace(status_code=200, text='station,valid,tmpc\nABC,2020-01-01 00:10,5')
        with patch.object(weather.requests, 'get', return_value=response) as get:
            self.assertEqual(weather.pullAsos(2020, 'ABC', 'tmpc')[0], 5)
        self.assertEqual(get.call_args.kwargs['timeout'], weather.ASOS_TIMEOUT_SECONDS)
        waited = f'did not send ASOS data for station ABC, 2020, within {weather.ASOS_TIMEOUT_SECONDS} seconds. Try again later.'
        for error, message in [(weather.requests.ReadTimeout('Read timed out.'), waited),
                               (weather.requests.ConnectTimeout('Connect timed out.'), waited),
                               # How requests reports a stall after the answer has started.
                               (weather.requests.ConnectionError(ReadTimeoutError(None, None, 'Read timed out.')), waited),
                               (weather.requests.ConnectionError('Connection refused'),
                                'Unable to download ASOS data for station ABC, 2020, from the Iowa Environmental Mesonet '
                                '(ConnectionError). Try again later.')]:
            with self.subTest(error=type(error).__name__), patch.object(weather.requests, 'get', side_effect=error), \
                    self.assertRaises(RuntimeError) as raised:
                weather.pullAsos(2020, 'ABC', 'tmpc')
            self.assertIn(message, str(raised.exception))
            # The model's error page shows the traceback, so leave out the requests and urllib3 chain.
            self.assertTrue(raised.exception.__suppress_context__)

    def test_asos_download_from_a_stalled_server_stops(self):
        # A local server that accepts the connection and never answers stands in for a stalled Mesonet server.
        error = call_with_stalled_server(self, b'', 'ASOS_TIMEOUT_SECONDS', lambda: weather.pullAsos(2020, 'ABC', 'tmpc'))
        self.assertIn('within 0.5 seconds', str(error))

    def test_asos_download_that_stalls_mid_answer_reports_the_timeout(self):
        # The server starts its answer, then stalls. requests reports this as a ConnectionError, not a Timeout.
        reply = (b'HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 100000\r\n\r\n'
                 b'station,valid,tmpc\nABC,2020-01-01 00:10,5\n')
        error = call_with_stalled_server(self, reply, 'ASOS_TIMEOUT_SECONDS', lambda: weather.pullAsos(2020, 'ABC', 'tmpc'))
        self.assertIn('did not send ASOS data for station ABC, 2020, within 0.5 seconds', str(error))

    def test_uscrn_feeder_csv_uses_requested_year_for_partial_records(self):
        # Stop just after Feb 28 so the record count cannot identify a leap year.
        hours = 59 * 24 + 1
        hourly = [[10, 0.5, 20, 10, 30]] * hours
        wind = [[2]] * (hours * 12)
        fields = [weather.USCRNDataType(i, -1) for i in range(5)]
        for year, expected in [(2019, '3:1:0:0:0'), (2020, '2:29:0:0:0')]:
            with self.subTest(year=year), tempfile.TemporaryDirectory() as folder, \
                    patch.object(weather, '_get_USCRN_data', side_effect=[hourly, wind]):
                path = Path(folder) / 'weather.csv'
                weather._write_USCRN_csv(path, year, 'station', fields, [fields[0]])
                self.assertEqual(path.read_text().splitlines()[-1].split(',')[0], expected)

    def test_uscrn_interpolation_uses_each_instruments_valid_range(self):
        rows = [[-1, 50], [10, -1], [20, 10], [-1, 30], [40, -1]]
        fields = [weather.USCRNDataType(i, -1) for i in (0, 1)]
        result = weather._extract_data(rows, fields)
        self.assertEqual(result, [[10, 50], [10, 30], [20, 10], [30, 30], [40, 30]])
        self.assertEqual(weather._extract_data([[-1, 50], [10, -1]], fields), [[10, 50], [10, 50]])
        with self.assertRaisesRegex(ValueError, 'column 2'):
            weather._extract_data([[10, -1], [20, -1]], fields)

    def test_uscrn_preserves_utc_hour_endings_and_gaps(self):
        payload = """12345 20200229 0100 20200228 1900 2.2 -98.08 30.62 1 2 3 4 5 500 0
12345 20200229 0300 20200228 2100 2.2 -98.08 30.62 1 2 3 4 5 600 1
12345 20210101 0000 20201231 1800 2.2 -98.08 30.62 1 2 3 4 5 0 0"""
        out, _ = self.download('USCRN', payload, year='2020', stationUSCRN='TX_Austin_33_NW',
                               weatherParameterUSCRN='SOLARAD')
        self.assertEqual(len(out['rawData']), 8784)
        self.assertEqual(out['rawData'][1416:1419], [500, -9999, -99999])
        self.assertEqual(out['rawData'][-1], 0)
        self.assertEqual(out['errorCount'], 8782)

    def test_pirate_cache_reuses_other_parameters_but_never_other_units(self):
        si = [{'time': 1577836800, 'temperature': 0},
              {'time': 1577840400, 'temperature': 2, 'pressure': 1010}]
        us = [{'time': 1577836800, 'temperature': 32}]
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, PIRATE_WEATHER_API_KEY=''), \
                patch.object(weather, '_pirateHours', side_effect=[si, us]) as fetch:
            weather.pullPirateWeather(2020, 42, -71, 'temperature', api_key='test', path=folder)
            cached = weather.pullPirateWeather('2020', 42, -71, 'pressure', path=folder)
            self.assertEqual(cached[:2], [-9999, 1010])
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(weather.pullPirateWeather(2020, 42, -71, 'temperature', 'us', 'test', folder)[0], 32)
            self.assertEqual(fetch.call_count, 2)

    def test_pirate_key_is_required_before_live_requests(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, PIRATE_WEATHER_API_KEY=' '), \
                patch.object(weather.requests, 'get') as get:
            for source in ('PirateWeather', 'easySolarDhi', 'easySolarDni'):
                inputs = dict(source=source, year='2020', LatInput='42', LonInput='-71',
                              weatherParameterPirateWeather='temperature', easySolarStation='TX_Austin_33_NW')
                with self.subTest(source=source), self.assertRaisesRegex(RuntimeError, 'PIRATE_WEATHER_API_KEY'):
                    weatherPull.work(folder, inputs)
            with self.assertRaisesRegex(RuntimeError, 'PIRATE_WEATHER_API_KEY'):
                weather.pirateWeatherForecast(0, 42, -71)
            get.assert_not_called()

    def test_pirate_key_precedence_and_request_errors(self):
        response = SimpleNamespace(status_code=200, json=lambda: {'hourly': {'data': []}})
        with patch.dict(os.environ, PIRATE_WEATHER_API_KEY='from-env'), \
                patch.object(weather.requests, 'get', return_value=response) as get:
            self.assertEqual(weather.pirateWeatherForecast(0, 42, -71), [response.json()])
            self.assertIn('/forecast/from-env/', get.call_args.args[0])
            weather.pirateWeatherForecast(0, 42, -71, api_key='explicit')
            self.assertIn('/forecast/explicit/', get.call_args.args[0])
            get.side_effect = weather.requests.ConnectionError('request URL includes from-env')
            with self.assertRaisesRegex(RuntimeError, 'Pirate Weather') as error:
                weather.pullPirateWeather(2020, 42, -71, 'temperature')
            self.assertIn('/forecast/from-env/', get.call_args.args[0])
            self.assertNotIn('from-env', str(error.exception))

    def test_pirate_weather_local_days_cover_the_utc_year(self):
        def response(url):
            hours = []
            if '2020-01-01T00:00:00Z' in url:
                hours = [{'time': 1577833200, 'temperature': -8},  # Previous UTC year
                         {'time': 1577836800, 'temperature': 0}, {'time': 1577844000, 'temperature': 2}]
            elif '2020-12-31T23:00:00Z' in url:
                hours = [{'time': 1609455600, 'temperature': 3}, {'time': 1609459200, 'temperature': 99}]
            return SimpleNamespace(status_code=200, json=lambda: {'hourly': {'data': hours}})

        with patch.object(weather.requests, 'get', side_effect=response):
            values = weather.pullPirateWeather(2020, 42, -71, 'temperature', api_key='test')
        self.assertEqual(len(values), 8784)
        self.assertEqual(values[:3], [0, -9999, 2])
        self.assertEqual(values[-1], 3)

    def test_nsrdb_hourly_leap_day_and_saved_albedo_label(self):
        payload = """Source,Location ID,City,State,Country,Latitude,Longitude,Time Zone,Elevation,Version
NSRDB,123,,ST,US,42,-71,0,10,1
Year,Month,Day,Hour,Minute,Surface Albedo
2020,2,29,0,30,0.20
2020,3,1,0,30,0.30"""
        out, call = self.download('NSRDB', payload, year='2020', weatherParameterNSRDB='Surface Albedo Pressure')
        self.assertEqual(call.kwargs['params']['interval'], 60)
        self.assertEqual(call.kwargs['params']['leap_day'], 'true')
        self.assertEqual(out['rawData'][1416], 0.2)
        self.assertEqual(out['rawData'][1440], 0.3)
        self.assertEqual(out['errorCount'], 8782)

    def test_forecast_uses_named_layout_and_crosses_year_without_padding(self):
        payload = """<dwml xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><data>
            <time-layout><layout-key>other</layout-key></time-layout>
            <time-layout><layout-key>t</layout-key>
                <start-valid-time period-name="evening">2025-12-31T17:00:00-05:00</start-valid-time>
                <start-valid-time>2025-12-31T19:00:00-05:00</start-valid-time>
                <start-valid-time>2025-12-31T21:00:00-05:00</start-valid-time>
                <start-valid-time>2026-01-01T04:00:00Z</start-valid-time>
            </time-layout>
            <parameters><temperature time-layout="t">
                <value>1.5</value><value>0</value><value xsi:nil="true"/><value>-3</value>
            </temperature></parameters></data></dwml>"""
        out, _ = self.download('ndfd', payload, ndfdParam='temp')
        self.assertEqual(out['startDate'], '2025-12-31T22:00:00Z')
        self.assertEqual(out['rawData'], [1.5, 1.5, 0, 0, -9999, -9999, -3])
        self.assertEqual(out['errorCount'], 2)

    def test_explicit_forecast_end_leaves_a_gap(self):
        payload = """<dwml><data><time-layout><layout-key>t</layout-key>
            <start-valid-time>2020-02-29T02:00:00Z</start-valid-time>
            <end-valid-time>2020-02-29T04:00:00Z</end-valid-time>
            <start-valid-time>2020-02-29T06:00:00Z</start-valid-time>
            <end-valid-time>2020-02-29T07:00:00Z</end-valid-time>
            </time-layout><parameters><temperature time-layout="t">
            <value>3</value><value>2</value></temperature></parameters></data></dwml>"""
        out, _ = self.download('ndfd', payload, ndfdParam='temp')
        self.assertEqual(out['rawData'], [3, 3, -9999, -9999, 2])


class TypicalYearTests(unittest.TestCase):
    """The tmy3 source returns one column of the NSRDB GOES typical year."""

    # A typical year takes each month from a different year. NSRDB omits February 29.
    payload = """Source,Location ID,City,State,Country,Latitude,Longitude,Time Zone,Elevation,Version
NSRDB,123,,ST,US,42,-71,0,10,4.0.0
Year,Month,Day,Hour,Minute,Temperature
2009,1,1,0,0,-3.5
2017,2,28,23,0,1.25
2004,3,1,0,0,0
2012,12,31,23,0,-1"""

    def pull(self, parameter, year='2020', key='test-key', payload=None, status=200):
        payload = self.payload if payload is None else payload
        response = SimpleNamespace(status_code=status, text=payload, iter_lines=lambda: payload.encode().splitlines())
        inputs = dict(source='tmy3', year=year, LatInput='42', LonInput='-71', pullCDSCoperData='off')
        if parameter is not None:
            inputs['weatherParameterTmy3'] = parameter
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, NSRDB_API_KEY=key), \
                patch.object(weather.requests, 'get', return_value=response) as get:
            result = weatherPull.work(folder, inputs)
            rows = (Path(folder) / 'weather.csv').read_text().splitlines()
        self.assertEqual([float(row) for row in rows], result['rawData'])
        return result, get

    def test_typical_year_is_placed_on_the_selected_calendar(self):
        out, get = self.pull('Temperature')
        request = get.call_args.kwargs
        self.assertIn('/nsrdb-GOES-tmy-v4-0-0-download.csv', request['url'])
        self.assertEqual(request['params']['names'], 'tmy')
        self.assertEqual(request['params']['interval'], 60)
        self.assertEqual(request['params']['attributes'], 'air_temperature')
        self.assertTrue(request['params']['api_key'] == 'test-key')
        self.assertEqual(out['startDate'], '2020-01-01T00:00:00Z')
        self.assertEqual(len(out['rawData']), 8784)
        self.assertEqual(out['rawData'][0], -3.5)
        self.assertEqual(out['rawData'][1415], 1.25)
        self.assertEqual(out['rawData'][1416:1440], [-9999] * 24)  # No typical February 29.
        self.assertEqual(out['rawData'][1440], 0)
        self.assertEqual(out['rawData'][-1], -1)
        self.assertEqual(out['errorCount'], 8780)
        self.assertEqual(out['missingCodes'], [-9999])
        ordinary, _ = self.pull('Temperature', year='2019')
        self.assertEqual(len(ordinary['rawData']), 8760)
        self.assertEqual(ordinary['rawData'][1416], 0)

    def test_saved_tmy3_columns_use_the_matching_nsrdb_column(self):
        for saved, column, attribute in [('Dry-bulb (C)', 'Temperature', 'air_temperature'),
                                         ('Presssure (mbar)', 'Pressure', 'surface_pressure'),
                                         (None, 'GHI', 'ghi'), ('TBD', 'GHI', 'ghi')]:
            with self.subTest(saved=saved):
                payload = self.payload.replace('Temperature', column)
                out, get = self.pull(saved, payload=payload)
                self.assertEqual(get.call_args.kwargs['params']['attributes'], attribute)
                self.assertEqual(out['rawData'][0], -3.5)

    def test_tmy3_columns_without_an_nsrdb_match_stop_before_the_request(self):
        with patch.object(weather.requests, 'get') as get, patch.dict(os.environ, NSRDB_API_KEY='test-key'):
            with self.assertRaisesRegex(ValueError, 'no ETR'):
                weatherPull._typicalYear(2020, 42, -71, 'ETR (W/m^2)')
            get.assert_not_called()

    def test_key_comes_only_from_the_environment_and_stays_out_of_errors(self):
        with patch.object(weather.requests, 'get') as get, patch.dict(os.environ, NSRDB_API_KEY=' '):
            with self.assertRaisesRegex(RuntimeError, 'NSRDB_API_KEY'):
                weatherPull._typicalYear(2020, 42, -71, 'GHI')
            get.assert_not_called()
        with patch.dict(os.environ, NSRDB_API_KEY='hidden-key'):
            with patch.object(weather.requests, 'get',
                              side_effect=weather.requests.ConnectionError('url: /download.csv?api_key=hidden-key')):
                with self.assertRaisesRegex(RuntimeError, 'Unable to connect') as error:
                    weatherPull._typicalYear(2020, 42, -71, 'GHI')
            self.assertNotIn('hidden-key', str(error.exception))
        with self.assertRaises(RuntimeError) as error:
            self.pull('GHI', key='hidden-key', payload='{"errors": ["api_key hidden-key is not valid"]}', status=403)
        self.assertNotIn('hidden-key', str(error.exception))
        self.assertIn('403', str(error.exception))

    def test_typical_year_download_from_a_stalled_server_stops(self):
        # Before nlr_get_nsrdb_data had a timeout, an NSRDB server that accepted the connection and then stalled hung the run.
        with patch.dict(os.environ, NSRDB_API_KEY='hidden-key'):
            error = call_with_stalled_server(self, b'', 'NSRDB_TIMEOUT_SECONDS', lambda: weatherPull._typicalYear(2020, 42, -71, 'GHI'))
        self.assertEqual(str(error), 'Unable to connect to the NSRDB service.')
        _, get = self.pull('Temperature')
        self.assertEqual(get.call_args.kwargs['timeout'], weather.NSRDB_TIMEOUT_SECONDS)

    def test_page_selects_saved_columns_and_flags_missing_ones(self):
        from omf.models import __neoMetaModel__
        with tempfile.TemporaryDirectory() as folder:
            modelDir = Path(folder, 'test', 'saved tmy3')
            weatherPull.new(str(modelDir))
            inputs = json.loads((modelDir / 'allInputData.json').read_text())
            del inputs['weatherParameterTmy3']
            (modelDir / 'allInputData.json').write_text(json.dumps(inputs | {'source': 'tmy3'}))
            page = __neoMetaModel__.renderTemplate(str(modelDir))
            self.assertIn('<option value="tmy3" selected>Typical Year (NSRDB TMY)</option>', page)
            self.assertNotIn('id="tmyParameterWarning"', page)
            offered = re.findall(r'<option value="([^"]+)" (?:selected)?>[^<]*</option>',
                                 page.split('id="weatherParameterTmy3"')[1].split('</select>')[0])
            self.assertEqual(offered, list(weatherPull._TMY_ATTRIBUTES))
            for saved, column in weatherPull._TMY3_COLUMNS.items():
                with self.subTest(saved=saved):
                    (modelDir / 'allInputData.json').write_text(json.dumps(inputs | {
                        'source': 'tmy3', 'weatherParameterTmy3': saved}))
                    page = __neoMetaModel__.renderTemplate(str(modelDir))
                    self.assertIn(f'<option value="{column}" selected>', page)
            (modelDir / 'allInputData.json').write_text(json.dumps(inputs | {
                'source': 'tmy3', 'weatherParameterTmy3': 'ETR (W/m^2)'}))
            page = __neoMetaModel__.renderTemplate(str(modelDir))
            self.assertIn('id="tmyParameterWarning"', page)
            self.assertIn('TMY3 column "ETR (W/m^2)"', page)
