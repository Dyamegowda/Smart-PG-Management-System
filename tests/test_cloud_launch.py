import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from start_pg import cloud_settings, prepare_cloud

SAMPLE = """MYSQL_HOST=test.aivencloud.com
MYSQL_PORT=16880
MYSQL_USER=test
MYSQL_PASSWORD="a#b=c"
MYSQL_DB=smart_pg
MYSQL_SSL_CA_PEM="-----BEGIN CERTIFICATE-----
test
-----END CERTIFICATE-----"
MONGO_URI=mongodb+srv://demo:fake@test.mongodb.net/
MONGO_DB=smart_pg
PG_MANAGER_HASH='scrypt:32768:8:1$salt$hash'
SECRET_KEY=unused
PG_PRODUCTION=1
"""


class CloudLaunch(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'render.env'
        self.path.write_text(SAMPLE, encoding='utf-8-sig')

    @patch('start_pg.ssl.SSLContext')
    def test_cloud_reads_and_isolates_sessions(self, tls):
        with patch.dict(os.environ, {'MYSQL_SSL_CA':'old', 'SECRET_KEY':'old'}), patch('db.one',return_value={'total':3}), patch('db.mongo') as mongo, patch('builtins.print'):
            prepare_cloud(self.path)
            self.assertEqual(os.environ['MYSQL_PASSWORD'],'a#b=c')
            self.assertNotIn('SECRET_KEY',os.environ)
            self.assertNotIn('MYSQL_SSL_CA',os.environ)
            self.assertNotIn('PG_PRODUCTION',os.environ)
            self.assertIn(chr(10),os.environ['MYSQL_SSL_CA_PEM'])
            mongo.feedback.count_documents.assert_called_once_with({})
            mongo.complaints.count_documents.assert_called_once_with({})
            tls.return_value.load_verify_locations.assert_called_once()

    def test_fail_closed(self):
        for old, new in [('test.aivencloud.com','localhost'),('smart_pg','other'),('MYSQL_PASSWORD=', 'IGNORED='),('test.mongodb.net','localhost'),('test.aivencloud.com','test.aivencloud.com')]:
            self.path.write_text(SAMPLE.replace(old,new))
            with self.assertRaises((ValueError,OSError)):
                cloud_settings(self.path)
