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
    @patch.object(db, 'connect')
    def test_rent_uses_one_checkout_and_all_deposits(self, connect, manager):
        self.sign_in('manager')
        cursor = connect.return_value.cursor.return_value
        deposits = [dict(resident_id=7, amount=Decimal('100'), kind='Received'),
                    dict(resident_id=7, amount=Decimal('30'), kind='Refunded')]
        cursor.fetchall.side_effect = [[], deposits, [dict(id=7, name='Test', active=True)], []]
        response = self.client.get('/rent?page=2')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Newer records', response.data)
        self.assertIn(b'70</span>', response.data)
        self.assertEqual(cursor.execute.call_args_list[0].args[1], (51,50))
        connect.assert_called_once()
        connect.return_value.close.assert_called_once()
        self.assertIsNone(db._page_cursor.get())

    def test_page_filters(self):
        with web.app.test_request_context('/complaints?status=Pending'):
            links = web.page_links([None]*51, 0, status='Pending')
            self.assertIn('status=Pending', links['next_url'])
            self.assertIn('page=2', links['next_url'])
            self.assertIsNone(links['previous_url'])

    def test_templates(self):
        for name in web.app.jinja_env.list_templates():
            web.app.jinja_env.get_template(name)
