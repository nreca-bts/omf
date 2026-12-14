import os
import sys
import time
import unittest
from unittest.mock import MagicMock, patch

from omf import __main__ as cli


class CityDatabaseTests(unittest.TestCase):
    def test_reads_configured_path_or_explicit_override(self):
        database = MagicMock()
        metadata = database.open_database.return_value.__enter__.return_value.metadata.return_value
        metadata.database_type = 'GeoLite2-City'
        metadata.build_epoch = time.time()
        with patch.dict(sys.modules, maxminddb=database), patch.dict(os.environ, OMF_GEOIP_DATABASE='city.mmdb'):
            self.assertEqual(cli.main(['check_geoip']), 0)
            database.open_database.assert_called_once_with('city.mmdb')
            self.assertEqual(cli.main(['check_geoip', 'new.mmdb']), 0)
            database.open_database.assert_called_with('new.mmdb')
            for kind, days in [('GeoLite2-ASN', 0), ('GeoLite2-City', 46), ('GeoIP2-City', -2)]:
                metadata.database_type = kind
                metadata.build_epoch = time.time() - days * 86400
                with self.assertRaises(ValueError):
                    cli.main(['check_geoip'])
