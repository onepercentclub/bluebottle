from mock import patch
from django.test import TestCase
from django.contrib.auth import get_user_model

from bluebottle.token_auth.auth.base import BaseTokenAuthentication


class TestBaseTokenAuthentication(TestCase):
    """
    Tests the Base Token Authentication backend.
    """

    def setUp(self):
        self.auth = BaseTokenAuthentication(None)

    @patch.object(
        BaseTokenAuthentication,
        'authenticate_request',
        return_value={
            'remote_id': 'test@example.com',
            'email': 'test@example.com'
        }
    )
    def test_user_created(self, authenticate_request):
        """
        When the user is successfully authenticated,
        a new user should be created
        """
        user, created = self.auth.authenticate()

        self.assertEqual(authenticate_request.call_count, 1)
        self.assertTrue(created)
        self.assertEqual(user.email, 'test@example.com')

    @patch.object(
        BaseTokenAuthentication,
        'authenticate_request',
        return_value={
            'remote_id': 'test@example.com',
            'email': 'test@example.com'
        }
    )
    def test_user_already_exists(self, authenticate_request):
        get_user_model()(remote_id='test@example.com', email='test@example.com').save()

        user, created = self.auth.authenticate()

        self.assertEqual(authenticate_request.call_count, 1)
        self.assertFalse(created)
        self.assertEqual(user.email, 'test@example.com')

    @patch.object(
        BaseTokenAuthentication,
        'authenticate_request',
        return_value={
            'remote_id': 'test@example.com',
            'email': 'test@example.com'
        }
    )
    def test_user_already_exists_password_unset(self, authenticate_request):
        existing = get_user_model()(remote_id='test@example.com', email='test@example.com')
        existing.set_password('some-password')
        existing.save()

        user, created = self.auth.authenticate()

        self.assertFalse(created)
        user.refresh_from_db()
        self.assertFalse(user.has_usable_password())
        self.assertFalse(user.check_password('some-password'))

    @patch.object(
        BaseTokenAuthentication,
        'authenticate_request',
        return_value={'remote_id': 'test@example.com'}
    )
    def test_user_already_exists_only_remote_id(self, authenticate_request):
        get_user_model()(remote_id='test@example.com', email='test@example.com').save()

        user, created = self.auth.authenticate()

        self.assertEqual(authenticate_request.call_count, 1)
        self.assertFalse(created)
        self.assertEqual(user.email, 'test@example.com')

    @patch.object(
        BaseTokenAuthentication,
        'authenticate_request',
        return_value={
            'remote_id': 'test@example.com',
            'email': 'test@example.com'
        }
    )
    def test_user_already_exists_without_remote_id(self, authenticate_request):
        get_user_model()(email='test@example.com').save()

        user, created = self.auth.authenticate()

        self.assertEqual(authenticate_request.call_count, 1)
        self.assertFalse(created)
        self.assertEqual(user.email, 'test@example.com')
        self.assertEqual(user.remote_id, 'test@example.com')

    @patch.object(
        BaseTokenAuthentication,
        'authenticate_request',
        return_value={
            'remote_id': 'test@example.com'
        }
    )
    def test_user_new_only_remote_id(self, authenticate_request):
        user, created = self.auth.authenticate()

        self.assertEqual(authenticate_request.call_count, 1)
        self.assertTrue(created)
        self.assertEqual(user.remote_id, 'test@example.com')

    @patch.object(
        BaseTokenAuthentication,
        'authenticate_request',
        return_value={'remote_id': 'test@example.com', 'email': 'test@example.com', 'first_name': 'updated'}
    )
    def test_user_already_exists_attributes_updated(self, authenticate_request):
        with self.settings(TOKEN_AUTH={}):
            get_user_model()(remote_id='test@example.com', email='test@example.com', first_name='test').save()

            user, created = self.auth.authenticate()

            self.assertEqual(authenticate_request.call_count, 1)
            self.assertFalse(created)
            self.assertEqual(user.email, 'test@example.com')
            self.assertEqual(user.first_name, 'updated')
