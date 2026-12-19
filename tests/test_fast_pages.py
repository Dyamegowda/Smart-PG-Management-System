from unittest import TestCase
from unittest.mock import MagicMock, patch
from decimal import Decimal

import app as web
import db


class PageTests(TestCase):
    def setUp(self):
        self.client = web.app.test_client()
        self.client.get('/login')

    def sign_in(self, uid):
        with self.client.session_transaction() as session:
            session['_user_id'] = uid
            session['auth_version'] = web.auth_version(uid, 'synthetic')

    @patch.object(web, 'mongo')
    @patch.object(web, 'one')
    def test_resident_refresh_and_revocation(self, one, mongo):
        self.sign_in('7')
        one.side_effect = lambda *args: dict(id=7, name='Test', password_hash='synthetic', room='1', bed='B1')
        for path in ['/portal', '/portal/feedback']:
            one.reset_mock()
            response = self.client.get(path, headers={'X-SmartPG-Refresh':'1'})
            self.assertEqual(response.status_code, 200)
            self.assertIn(b'id="live-content"', response.data)
            self.assertNotIn(b'<form', response.data)
            self.assertIn(b'refresh-session', response.data)
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            one.assert_called_once()
            self.assertEqual(one.call_args.args[1], (7,))
            self.assertIn(b'<form', self.client.get(path).data)
        mongo.feedback.find.assert_called_with({'resident_id':7})
        one.side_effect = lambda *args: dict(id=7, name='Test', password_hash='changed')
        self.assertEqual(self.client.get('/portal').status_code, 302)

    @patch.object(web, 'manager_hash', return_value='synthetic')
    @patch.object(web, 'read_batch')
    def test_rent_uses_one_checkout_and_all_deposits(self, batch, manager):
        self.sign_in('manager')
        deposits = [dict(resident_id=7, amount=Decimal('100'), kind='Received'),
                    dict(resident_id=7, amount=Decimal('30'), kind='Refunded')]
        batch.return_value = [[], deposits, [dict(id=7, name='Test', active=True)], []]
        response = self.client.get('/rent?page=2')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Newer records', response.data)
        self.assertIn(b'70</span>', response.data)
        self.assertEqual(batch.call_args.args[1], (51,50))
        batch.assert_called_once()
        self.assertEqual(len(batch.call_args.args[0]), 4)

    def test_page_filters(self):
        with web.app.test_request_context('/complaints?status=Pending'):
            links = web.page_links([None]*51, 0, status='Pending')
            self.assertIn('status=Pending', links['next_url'])
            self.assertIn('page=2', links['next_url'])
            self.assertIsNone(links['previous_url'])

    def test_templates(self):
        for name in web.app.jinja_env.list_templates():
            web.app.jinja_env.get_template(name)

class ReadBatchTests(TestCase):
    def test_two_results_one_execute_and_reuse(self):
        conn, cursor = MagicMock(), MagicMock()
        cursor.nextset.side_effect = [True, None, None]
        cursor.fetchall.side_effect = [[{'a':1}], [{'b':2}], []]
        with patch.object(db, '_reads', db.read_slots(1)), patch.object(
                db, 'open_reader', return_value=(conn,cursor)) as factory:
            result = db.read_batch(['SELECT %s AS a', 'SELECT 2 AS b'], (1,))
            self.assertEqual(result, [[{'a':1}], [{'b':2}]])
            cursor.execute.assert_called_once_with('SELECT %s AS a; SELECT 2 AS b', (1,))
            self.assertEqual(db.query('SELECT 3 WHERE FALSE'), [])
            factory.assert_called_once()

    def test_lost_connection_retries_read_once(self):
        old, stale, new, fresh = [MagicMock() for _ in range(4)]
        stale.execute.side_effect = db.mysql.connector.OperationalError(errno=2013)
        fresh.nextset.return_value = None
        fresh.fetchall.return_value = [{'ok':1}]
        with patch.object(db, '_reads', db.read_slots(1)), patch.object(
                db, 'open_reader', return_value=(new,fresh)):
            db._reads.get()
            db._reads.put((old,stale))
            self.assertEqual(db.one('SELECT 1 AS ok'), {'ok':1})
            old.close.assert_called_once()
            fresh.execute.assert_called_once()

    def test_rejects_writes_and_embedded_statements(self):
        for statement in ['UPDATE rooms SET rent=10', 'SELECT 1; SELECT 2']:
            with self.assertRaises(ValueError):
                db.query(statement)

class SnapshotTests(TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for target, value in [('_marker', Path(directory.name) / 'marker'),
                              ('_snapshots', {}), ('manager_hash', lambda: 'synthetic')]:
            replacement = patch.object(web, target, value)
            replacement.start()
            self.addCleanup(replacement.stop)
        self.client = web.app.test_client()
        with self.client.session_transaction() as session:
            session['_user_id'] = 'manager'
            session['auth_version'] = web.auth_version('manager', 'synthetic')

    @patch.object(web, 'read_batch', return_value=[[], []])
    def test_manager_hit_bypass_and_cross_worker_change(self, batch):
        first = self.client.get('/leave')
        self.assertEqual(first.status_code, 200)
        cached = self.client.get('/leave')
        self.assertIn('snapshot;desc="hit"', cached.headers['Server-Timing'])
        self.assertEqual(cached.headers['Cache-Control'], 'no-store')
        batch.assert_called_once()
        self.client.get('/leave', headers={'Cache-Control':'no-cache'})
        self.client.get('/leave', headers={'X-SmartPG-Refresh':'1'})
        web._marker.write_bytes(b'another worker')
        self.client.get('/leave')
        self.assertEqual(batch.call_count, 4)
        web.invalidate_views()
        self.client.get('/leave')
        self.assertEqual(batch.call_count, 5)
        self.assertEqual(web.app.test_client().get('/leave').status_code, 302)
        with patch.object(web, 'manager_hash', return_value='replaced'):
            self.assertEqual(self.client.get('/leave').status_code, 302)

    @patch.object(web, 'read_batch', return_value=[[], []])
    def test_expired_and_filtered_pages_are_fresh(self, batch):
        self.client.get('/visitors')
        with patch.object(web, 'CACHE_SECONDS', 0):
            self.client.get('/visitors', headers={'Cache-Control':'no-cache'})
        self.client.get('/visitors')
        self.client.get('/visitors?page=2')
        self.client.get('/visitors?page=2')
        self.assertEqual(batch.call_count, 5)

    @patch.object(web, 'GridOut')
    @patch.object(web, 'mongo')
    def test_thumbnail_preserves_download(self, mongo, grid):
        import io
        from PIL import Image
        original = io.BytesIO()
        Image.new('RGB', (640,480)).save(original, 'JPEG')
        grid.return_value.read.return_value = original.getvalue()
        mongo.__getitem__.return_value.find_one.return_value = {
            'metadata': {'kind':'photo', 'mime':'image/jpeg'}, 'filename':'avatar.jpg'}
        path = '/file/' + '1'*24 + '?size=avatar'
        thumb = self.client.get(path)
        self.assertEqual(thumb.status_code, 200)
        self.assertEqual(Image.open(io.BytesIO(thumb.data)).size, (96,72))
        self.assertEqual(self.client.get(path+'&download=1').data, original.getvalue())
