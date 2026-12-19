"""Offline checks for pooling and the batched dashboard (no live data writes)."""
import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, patch

import app as web
import db


class PoolTests(unittest.TestCase):
    def test_reuses_pool_and_resets_connections(self):
        with patch.object(db, '_pool', None), patch.object(db, 'mysql_tls_options', return_value={}), \
                patch.object(db, 'MySQLConnectionPool') as constructor:
            db.connect()
            db.connect()
            self.assertEqual(constructor.call_count, 1)
            self.assertEqual(constructor.return_value.get_connection.call_count, 2)
            self.assertTrue(constructor.call_args.kwargs['pool_reset_session'])

    def test_write_rollback_releases_lock_and_connection(self):
        conn = MagicMock()
        cursor = conn.cursor.return_value
        cursor.fetchone.return_value = {'ok': 1}
        with patch.object(db, 'connect', return_value=conn):
            with self.assertRaises(ValueError):
                with db.sql(True):
                    raise ValueError('synthetic failure')
        conn.rollback.assert_called_once()
        conn.commit.assert_not_called()
        cursor.execute.assert_any_call("SELECT RELEASE_LOCK('smart_pg_write_v1')")
        cursor.close.assert_called_once()
        conn.close.assert_called_once()


class DashboardTests(unittest.TestCase):
    def setUp(self):
        web._snapshots.clear()
        self.addCleanup(web._snapshots.clear)

    def test_dashboard_uses_one_sql_checkout_and_live_mongo(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [
            {'room_count': 3, 'total_beds': 9, 'occupied': Decimal(3), 'vacant': Decimal(5)},
            {'due': Decimal('3000.00')},
        ]
        cursor.fetchall.side_effect = [
            [{'id': 1, 'onleave': 0}, {'id': 2, 'onleave': 1}, {'id': 3, 'onleave': 0}],
            [{'m': date.today().strftime('%Y-%m'), 'total': Decimal('2500.00')}],
        ]
        mongo = MagicMock()
        mongo.complaints.aggregate.return_value = iter([{'_id':'Pending','n':2}, {'_id':'Resolved','n':1}])
        mongo.feedback.aggregate.return_value = iter([{'n':1, **{s:4.0 for s in web.RATINGS}}])
        mongo.__getitem__.return_value.find.return_value = [
            {'metadata': {'resident_id':1, 'category':kind}} for kind in web.DOC_TYPES[:3]
        ]
        mongo.activity.find.return_value.sort.return_value.limit.return_value = []
        with web.app.test_request_context('/'), patch.object(web, 'current_user', MagicMock(manager=True)), \
                patch.object(web, 'read_batch') as checkout, patch.object(web, 'mongo', mongo), \
                patch.object(web, 'render_template') as render:
            checkout.return_value = [[cursor.fetchone()], cursor.fetchall(), [cursor.fetchone()], cursor.fetchall()]
            web.dashboard.__wrapped__()
            checkout.assert_called_once()
            self.assertEqual(len(checkout.call_args.args[0]), 4)
            _, kwargs = render.call_args
        stats = dict(kwargs['stats'])
        self.assertEqual(stats['Rooms'], 3)
        self.assertEqual(stats['Current residents'], 3)
        self.assertEqual(stats['Monthly collection'], '\u20b92,500.00')
        self.assertEqual(stats['Pending rent'], '\u20b93,000.00')
        self.assertEqual(stats['Pending complaints'], 2)
        self.assertEqual(stats['Residents with pending documents'], 2)
        self.assertEqual(stats['Residents on leave'], 1)
        self.assertEqual(stats['Food headcount'], 2)
        self.assertEqual(stats['Average feedback'], '4.0/5')
        self.assertEqual(kwargs['charts'][1]['values'], [3,5,1])
        self.assertEqual(kwargs['charts'][2]['values'], [2,0,1])
        mongo.complaints.aggregate.assert_called_once()
        mongo.feedback.aggregate.assert_called_once()

    def test_login_response_has_server_timing(self):
        with web.app.test_client() as client:
            response = client.get('/login')
            self.assertEqual(response.status_code, 200)
            self.assertRegex(response.headers['Server-Timing'], r'^app;dur=\d+\.\d+$')
            self.assertEqual(response.headers['Cache-Control'], 'no-store')

    def test_empty_dashboard_renders_refresh_and_async_charts(self):
        cursor = MagicMock()
        cursor.fetchone.side_effect = [
            {'room_count':0, 'total_beds':0, 'occupied':0, 'vacant':0},
            {'due':Decimal('0.00')},
        ]
        cursor.fetchall.side_effect = [[], []]
        mongo = MagicMock()
        mongo.complaints.aggregate.return_value = []
        mongo.feedback.aggregate.return_value = []
        mongo.__getitem__.return_value.find.return_value = []
        mongo.activity.find.return_value.sort.return_value.limit.return_value = []
        synthetic = 'synthetic-session-test'
        with web.app.test_client() as client, patch.object(web, 'manager_hash', return_value=synthetic), \
                patch.object(web, 'read_batch') as checkout, patch.object(web, 'mongo', mongo):
            checkout.return_value = [[cursor.fetchone()], cursor.fetchall(), [cursor.fetchone()], cursor.fetchall()]
            with client.session_transaction() as session:
                session['_user_id'] = 'manager'
                session['auth_version'] = web.auth_version('manager', synthetic)
            response = client.get('/')
            self.assertEqual(response.status_code, 200)
            page = response.get_data(as_text=True)
            self.assertIn('>Refresh</button>', page)
            self.assertIn('<script async src=', page)
            self.assertIn('\u20b90.00', page)
            self.assertEqual(response.headers['Cache-Control'], 'no-store')


if __name__ == '__main__':
    unittest.main()
