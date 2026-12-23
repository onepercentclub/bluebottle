from mock import patch
from django.test import TestCase
from django.contrib.auth import get_user_model

from bluebottle.members.models import Member
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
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
            'remote_id': 'sso-id-for-duplicate',
            'email': 'test@example.com'
        }
    )
    def test_duplicate_email_uses_existing_member(self, authenticate_request):
        first = BlueBottleUserFactory.create(
            email='test@example.com', remote_id='existing-remote'
        )
        BlueBottleUserFactory.create(
            email='Test@example.com', remote_id='other-remote'
        )

        with self.settings(TOKEN_AUTH={}):
            user, created = self.auth.authenticate()

        self.assertFalse(created)
        self.assertEqual(user.pk, first.pk)
        self.assertEqual(Member.objects.filter(email__iexact='test@example.com').count(), 2)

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
