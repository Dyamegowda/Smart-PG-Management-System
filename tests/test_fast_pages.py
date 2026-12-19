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
