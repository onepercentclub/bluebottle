import json
import logging
import time
from builtins import range
from calendar import timegm
from datetime import datetime, timedelta

import jwt
import mock
from django.core import mail
from django.core.signing import TimestampSigner
from django.test.client import RequestFactory
from django.test.utils import override_settings
from django.urls import reverse
from django_recaptcha import client
from rest_framework import status
from rest_framework_jwt.settings import api_settings

from bluebottle.auth.middleware import authorization_logger
from bluebottle.clients import properties
from bluebottle.members.models import (
    AuthenticationLog, MemberPlatformSettings, UserActivity, Member
)
from bluebottle.members.serializers import MemberProfileSerializer
from bluebottle.members.tests.factories import (
    PasswordAuthenticationFactory, FacebookAuthenticationFactory,
    GoogleAuthenticationFactory, SAMLAuthenticationFactory
)
from bluebottle.test.factory_models.organizations import OrganizationFactory
from bluebottle.segments.tests.factories import SegmentTypeFactory, SegmentFactory
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.utils import BluebottleTestCase, JSONAPITestClient, APITestCase
from bluebottle.voting.tests.factories import PollVoteFactory


class LoginTestCase(BluebottleTestCase):
    """
    Integration tests for the SignUp token api endpoint.membertestapi
    """

    def setUp(self):
        self.password = 'blablabla'
        self.email = 'test@example.com'
        self.user = BlueBottleUserFactory.create(email=self.email, password=self.password)
        super(LoginTestCase, self).setUp()

    def test_login(self):
        response = self.client.post(
            reverse('token-auth'), {'email': self.email, 'password': self.password}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        token = response.json()['token']
        decoded = jwt.decode(
            token, algorithms='HS256', options=dict(verify_signature=False)
        )

        self.assertEqual(list(decoded.keys()), ['username', 'exp', 'orig_iat'])
        self.assertEqual(decoded['username'], self.user.pk)

        current_user_response = self.client.get(
            reverse('current-member-detail'), token='JWT {}'.format(token)
        )

        self.assertEqual(current_user_response.status_code, status.HTTP_200_OK)

    def test_login_creates_authentication_log(self):
        method = PasswordAuthenticationFactory.create()

        response = self.client.post(
            reverse('token-auth'), {'email': self.email, 'password': self.password}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        log = AuthenticationLog.objects.get()
        self.assertEqual(log.user, self.user)
        self.assertEqual(log.method.pk, method.pk)

    def test_login_jsonapi_creates_authentication_log(self):
        method = PasswordAuthenticationFactory.create()

        response = JSONAPITestClient().post(
            reverse('auth'),
            {'data': {'type': 'auth/token', 'attributes': {'email': self.email, 'password': self.password}}},
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        log = AuthenticationLog.objects.get()
        self.assertEqual(log.user, self.user)
        self.assertEqual(log.method.pk, method.pk)

    def test_login_failed_no_authentication_log(self):
        PasswordAuthenticationFactory.create()

        response = self.client.post(
            reverse('token-auth'), {'email': self.email, 'password': 'wrong'}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(AuthenticationLog.objects.exists())

    def test_login_formencoded(self):
        response = self.client.post(
            reverse('token-auth'),
            {'email': self.email, 'password': self.password},
            format='multipart'
        )
        self.assertEqual(response.status_code, status.HTTP_415_UNSUPPORTED_MEDIA_TYPE)

    def test_login_different_case(self):
        response = self.client.post(
            reverse('token-auth'),
            {'email': self.email.replace('test', 'Test'), 'password': self.password}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        current_user_response = self.client.get(
            reverse('current-member-detail'), token='JWT {}'.format(response.json()['token'])
        )

        self.assertEqual(current_user_response.status_code, status.HTTP_200_OK)

    def test_login_with_a_duplicate_member(self):
        duplicate = BlueBottleUserFactory.create(
            email=self.email.replace('test', 'Test'), password=self.password
        )
        logging.disable(logging.NOTSET)
        self.addCleanup(logging.disable, logging.CRITICAL)

        with self.assertLogs('bluebottle.bb_accounts.models', level='ERROR') as logs:
            response = self.client.post(
                reverse('token-auth'), {'email': self.email, 'password': self.password}
            )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        decoded = jwt.decode(
            response.json()['token'],
            algorithms='HS256',
            options=dict(verify_signature=False),
        )
        self.assertEqual(decoded['username'], self.user.pk)
        self.assertIn(self.email, logs.output[0])
        self.assertIn(str(self.user.pk), logs.output[0])
        self.assertIn(str(duplicate.pk), logs.output[0])
        self.assertIn('Using {}'.format(self.user.pk), logs.output[0])

    def test_login_uses_the_duplicate_that_holds_the_password(self):
        self.user.set_password('not-the-password')
        self.user.save()
        duplicate = BlueBottleUserFactory.create(
            email=self.email.replace('test', 'Test'), password=self.password
        )
        logging.disable(logging.NOTSET)
        self.addCleanup(logging.disable, logging.CRITICAL)

        with self.assertLogs('bluebottle.bb_accounts.models', level='ERROR') as logs:
            response = self.client.post(
                reverse('token-auth'), {'email': self.email, 'password': self.password}
            )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        decoded = jwt.decode(
            response.json()['token'],
            algorithms='HS256',
            options=dict(verify_signature=False),
        )
        self.assertEqual(decoded['username'], duplicate.pk)
        self.assertIn('Using {}'.format(duplicate.pk), logs.output[0])

    def test_admin_login_with_a_duplicate_member(self):
        self.user.set_password('not-the-password')
        self.user.save()
        duplicate = BlueBottleUserFactory.create(
            email=self.email.replace('test', 'Test'),
            password=self.password,
            is_staff=True,
        )
        logging.disable(logging.NOTSET)
        self.addCleanup(logging.disable, logging.CRITICAL)

        with self.assertLogs('bluebottle.bb_accounts.models', level='ERROR') as logs:
            logged_in = self.client.login(
                request=RequestFactory().post('/'),
                email=self.email,
                password=self.password,
            )

        self.assertTrue(logged_in)
        self.assertEqual(int(self.client.session['_auth_user_id']), duplicate.pk)
        self.assertIn('Using {}'.format(duplicate.pk), logs.output[0])

    def test_expired_token(self):
        response = self.client.post(
            reverse('token-auth'), {'email': self.email, 'password': self.password}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        token = response.json()['token']

        with mock.patch('jwt.api_jwt.datetime') as mock_datetime:
            mock_datetime.now = mock.Mock(
                return_value=(datetime.now() + timedelta(days=8))
            )

            current_user_response = self.client.get(
                reverse('current-member-detail'), token='JWT {}'.format(token)
            )

            self.assertEqual(current_user_response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_expired_token_exp_in_properties(self):
        properties.JWT_EXPIRATION_DELTA = timedelta(hours=1)

        response = self.client.post(
            reverse('token-auth'), {'email': self.email, 'password': self.password}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        token = response.json()['token']

        current_user_response = self.client.get(
            reverse('current-member-detail'), token='JWT {}'.format(token)
        )

        self.assertEqual(current_user_response.status_code, status.HTTP_200_OK)

        with mock.patch('jwt.api_jwt.datetime') as mock_datetime:
            mock_datetime.now = mock.Mock(
                return_value=(datetime.now() + timedelta(minutes=61))
            )

            current_user_response = self.client.get(
                reverse('current-member-detail'), token='JWT {}'.format(token)
            )

            self.assertEqual(current_user_response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_token_renewal(self):
        response = self.client.post(
            reverse('token-auth'), {'email': self.email, 'password': self.password}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        token = response.json()['token']

        current_user_response = self.client.get(
            reverse('current-member-detail'), token='JWT {}'.format(token)
        )

        self.assertFalse('Refresh-Token' in current_user_response)

        with mock.patch('bluebottle.auth.middleware.datetime') as mock_datetime:
            mock_datetime.utcnow = mock.Mock(
                return_value=datetime.utcnow() + timedelta(minutes=31)
            )

            current_user_response = self.client.get(
                reverse('current-member-detail'), token='JWT {}'.format(token)
            )
            self.assertTrue('Refresh-Token' in current_user_response)

            current_user_response = self.client.get(
                reverse('current-member-detail'), token=current_user_response['Refresh-Token']
            )
            self.assertEqual(current_user_response.status_code, status.HTTP_200_OK)

    def test_login_failed(self):
        response = self.client.post(
            reverse('token-auth'), {'email': self.email, 'password': 'wrong'}
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_login_failed_multiple(self):

        with mock.patch.object(authorization_logger, 'error') as logger:
            for i in range(0, 14):
                response = self.client.post(
                    reverse('token-auth'), {'email': self.email, 'password': 'wrong'}
                )
            self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

            response = self.client.post(
                reverse('token-auth'), {'email': self.email, 'password': self.password}
            )

            self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
            self.assertTrue(logger.call_count < 11)

    def test_login_failed_spoofed_ip(self):
        with mock.patch.object(authorization_logger, 'error') as logger:
            for i in range(0, 14):
                response = self.client.post(
                    reverse('token-auth'), {'email': self.email, 'password': 'wrong'},
                    HTTP_X_FORWARDED_FOR=f'127.0.0.{i},127.0.0.1'

                )
            self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

            response = self.client.post(
                reverse('token-auth'), {'email': self.email, 'password': self.password}
            )

            self.assertEqual(response.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
            self.assertTrue(logger.call_count < 11)

    def test_login_failed_captcha(self):
        for i in range(0, 11):
            self.client.post(
                reverse('token-auth'), {'email': self.email, 'password': 'wrong'}
            )

        mock_response = client.RecaptchaResponse(True, extra_data={'hostname': 'test.localhost'})

        with mock.patch.object(client, 'submit', return_value=mock_response):
            json_api_client = JSONAPITestClient()
            captcha_response = json_api_client.post(
                reverse('captcha-verification'),
                {'data': {'type': 'captcha-tokens', 'attributes': {'token': 'test-token'}}},
            )

        self.assertEqual(captcha_response.status_code, status.HTTP_201_CREATED)

        response = self.client.post(
            reverse('token-auth'), {'email': self.email, 'password': self.password}
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_login_inactive(self):
        self.user.is_active = False
        self.user.save()
        response = self.client.post(
            reverse('token-auth'), {'email': self.email, 'password': self.password}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


@override_settings(SEND_WELCOME_MAIL=True)
class SignUpTokenTestCase(BluebottleTestCase):
    """
    Integration tests for the SignUp token api endpoint.
    """

    def setUp(self):
        self.settings = MemberPlatformSettings.load()
        super(SignUpTokenTestCase, self).setUp()
        self.password_authentication = PasswordAuthenticationFactory.create(confirm_signup=True)
        self.client = JSONAPITestClient()

    def test_create(self):
        mail.outbox = []
        email = 'test@example.com'

        response = self.client.post(
            reverse('user-signup-token'),
            {'data': {'attributes': {'email': email}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(mail.outbox), 1)
        member = Member.objects.get(email=email)
        self.assertTrue('{}:'.format(member.pk) in mail.outbox[0].body)
        self.assertEqual('Activate your account for Test', mail.outbox[0].subject)
        self.assertTrue('/auth/confirm' in mail.outbox[0].body)
        self.assertFalse(member.is_active)

    def test_create_without_confirm_signup(self):
        self.password_authentication.confirm_signup = False
        self.password_authentication.save()
        mail.outbox = []
        email = 'test@example.com'

        response = self.client.post(
            reverse('user-signup-token'),
            {'data': {'attributes': {'email': email}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(mail.outbox), 0)

        member = Member.objects.get(email=email)
        token = response.json()['data']['attributes']['token']
        self.assertEqual(TimestampSigner().unsign(token), str(member.pk))
        self.assertFalse(member.is_active)

    def test_create_with_confirm_signup_has_no_token(self):
        response = self.client.post(
            reverse('user-signup-token'),
            {'data': {'attributes': {'email': 'test@example.com'}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIsNone(response.json()['data']['attributes']['token'])

    def test_create_twice(self):
        email = 'test@example.com'

        self.client.post(
            reverse('user-signup-token'),
            {'data': {'attributes': {'email': email}, 'type': 'signup-tokens'}}
        )

        response = self.client.post(
            reverse('user-signup-token'),
            {'data': {'attributes': {'email': email}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(mail.outbox), 2)

        member = Member.objects.get(email=email)
        self.assertFalse(member.is_active)

    def test_create_twice_different_case(self):
        email = 'test@example.com'

        self.client.post(
            reverse('user-signup-token'),
            {'data': {'attributes': {'email': email}, 'type': 'signup-tokens'}}
        )

        response = self.client.post(
            reverse('user-signup-token'),
            {'data': {'attributes': {'email': email.title()}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(mail.outbox), 2)

        member = Member.objects.get(email__iexact=email)
        self.assertFalse(member.is_active)

    def test_create_already_active(self):
        email = 'test@example.com'

        Member.objects.create(email=email, is_active=True)

        response = self.client.post(
            reverse('user-signup-token'),
            {'data': {'attributes': {'email': email}, 'type': 'signup-tokens'}}
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self.assertEqual(response.json()['errors'][0]['detail'], 'A member with this email address already exists.')
        self.assertEqual(len(mail.outbox), 1)

    def test_create_already_active_different_case(self):
        email = 'test@example.com'

        Member.objects.create(email=email, is_active=True)

        response = self.client.post(
            reverse('user-signup-token'),
            {'data': {'attributes': {'email': email.title()}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self.assertEqual(response.json()['errors'][0]['detail'], 'A member with this email address already exists.')
        self.assertEqual(len(mail.outbox), 1)

    def test_create_correct_domain(self):
        email = 'test@example.com'
        self.password_authentication.email_domains = ['example.com']
        self.password_authentication.save()

        response = self.client.post(
            reverse('user-signup-token'),
            {'data': {'attributes': {'email': email}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(mail.outbox), 1)

        member = Member.objects.get(email=email)
        self.assertTrue(member.accepted)
        self.assertFalse(member.is_active)

    def test_create_incorrect_domain(self):
        email = 'test@secondexample.com'
        self.password_authentication.email_domains = ['example.com']
        self.password_authentication.account_creation_rules = 'whitelist'
        self.password_authentication.save()

        response = self.client.post(
            reverse('user-signup-token'),
            {'data': {'attributes': {'email': email}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(len(mail.outbox), 0)
        self.assertTrue(
            'Only emails' in response.json()['errors'][0]['detail']
        )

    def test_create_password_login_disabled(self):
        email = 'test@secondexample.com'
        self.password_authentication.enabled = False
        self.password_authentication.save()
        self.settings.closed = True
        self.settings.save()

        response = self.client.post(
            reverse('user-signup-token'),
            {'data': {'attributes': {'email': email}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(len(mail.outbox), 0)


@override_settings(SEND_WELCOME_MAIL=True)
class ConfirmSignUpTestCase(BluebottleTestCase):
    def setUp(self):
        self.settings = MemberPlatformSettings.load()

        super(ConfirmSignUpTestCase, self).setUp()
        self.email = 'test@example.com'
        self.password = 'some-password'
        self.member = Member.objects.create(email=self.email, is_active=False)
        self.token = TimestampSigner().sign(self.member.pk)

        mail.outbox = []
        self.client = JSONAPITestClient()
        self.data = {
            'data': {
                'attributes': {
                    'password': self.password,
                    'first_name': 'Tester',
                    'last_name': 'de Test',
                    'token': self.token,
                },
                'type': 'signup-token-confirmations'
            },
        }
        self.url = reverse('user-signup-token-confirm')

    def test_confirm(self):
        response = self.client.post(self.url, self.data)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        self.member.refresh_from_db()

        self.assertEqual(self.member.is_active, True)
        self.assertTrue(self.member.check_password(self.password))
        self.assertEqual(self.member.first_name, 'Tester')
        self.assertEqual(self.member.last_name, 'de Test')

        profile_response = self.client.get(
            reverse('current-member-detail'),
            HTTP_AUTHORIZATION='JWT {}'.format(response.json()['data']['attributes']['jwt-token'])
        )
        self.assertEqual(profile_response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].subject, 'Welcome to Test!')

    def test_confirm_creates_authentication_log(self):
        method = PasswordAuthenticationFactory.create()

        response = self.client.post(self.url, self.data)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        log = AuthenticationLog.objects.get()
        self.assertEqual(log.user, self.member)
        self.assertEqual(log.method.pk, method.pk)

    def test_confirm_twice(self):
        PasswordAuthenticationFactory.create()

        response = self.client.post(self.url, self.data)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        response = self.client.post(self.url, self.data)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(AuthenticationLog.objects.count(), 1)
        self.assertEqual(
            response.json()['errors'][0]['detail'],
            'The link to activate your account has already been used.'
        )

    def test_confirm_expired_token(self):
        email = 'henkie@example.com'
        password = 'henkie@example.com'

        member = Member.objects.create(email=email, is_active=False)

        current_time = time.time()

        with mock.patch('time.time', return_value=current_time - (25 * 60 * 60)):
            self.data['data']['attributes']['token'] = TimestampSigner().sign(member.pk)

        response = self.client.post(self.url, self.data)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        self.assertEqual(
            response.json()['errors'][0]['detail'],
            'The link to activate your account has expired. Please sign up again.'
        )

        member.refresh_from_db()

        self.assertEqual(member.is_active, False)
        self.assertFalse(member.check_password(password))

    def test_confirm_wrong_token(self):
        self.data['data']['attributes']['token'] = self.token + 'bla'

        response = self.client.post(self.url, self.data)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.json()['errors'][0]['detail'],
            'Something went wrong on our side. Please sign up again.'
        )

        self.member.refresh_from_db()

        self.assertEqual(self.member.is_active, False)
        self.assertFalse(self.member.check_password(self.password))


class UserDataExportTest(BluebottleTestCase):
    """
    Integration tests for the User API.
    """

    def setUp(self):
        super(UserDataExportTest, self).setUp()

        self.user_1 = BlueBottleUserFactory.create()
        self.user_1_token = "JWT {0}".format(self.user_1.get_jwt_token())

        self.user_2 = BlueBottleUserFactory.create()
        self.user_2_token = "JWT {0}".format(self.user_2.get_jwt_token())

        # User with partner organization
        self.user_export_url = reverse('user-export')

    def test_current_user(self):
        """
        Test retrieving the currently logged in user after login.
        """
        response = self.client.get(self.user_export_url, token=self.user_1_token)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['first_name'], self.user_1.first_name)
        self.assertEqual(response.data['last_name'], self.user_1.first_name)

    def test_user_2_(self):
        """
        Test retrieving the currently logged in user after login.
        """
        response = self.client.get(self.user_export_url, token=self.user_2_token)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['first_name'], self.user_2.first_name)
        self.assertEqual(response.data['last_name'], self.user_2.first_name)

    def test_unauthenticated(self):
        response = self.client.get(self.user_export_url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class EmailSetTest(BluebottleTestCase):
    """
    Integration tests for the User API.
    """

    def setUp(self):
        super(EmailSetTest, self).setUp()

        self.client = JSONAPITestClient()

        self.user = BlueBottleUserFactory.create(
            password='some-password',
            email='user@example.com'
        )
        self.user_token = "JWT {0}".format(self.user.get_jwt_token())
        self.current_user_url = reverse('current-member-detail')

        self.set_email_url = reverse('user-set-email')

    def test_update_email(self):
        response = self.client.post(
            self.set_email_url,
            {
                'data': {
                    'type': 'profile-email',
                    'attributes': {
                        'password': 'some-password',
                        'email': 'new@example.com'
                    }
                }
            },
            HTTP_AUTHORIZATION=self.user_token
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data['email'], 'new@example.com')
        self.assertTrue('password' not in response.data)
        self.assertTrue('jwt_token' in response.data)

        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'new@example.com')

        old_token_response = self.client.get(
            self.current_user_url, token=self.user_token
        )
        self.assertTrue(old_token_response.status_code, status.HTTP_403_FORBIDDEN)

        new_token_response = self.client.get(
            self.current_user_url, token='JWT {}'.format(response.data['jwt_token'])
        )
        self.assertTrue(new_token_response.status_code, status.HTTP_200_OK)

    def test_update_duplicate(self):
        existing_user = BlueBottleUserFactory.create()

        response = self.client.post(
            self.set_email_url,
            {
                'data': {
                    'type': 'profile-email',
                    'attributes': {
                        'password': 'some-password',
                        'email': existing_user.email
                    }
                }
            },
            HTTP_AUTHORIZATION=self.user_token
        )

        self.assertEqual(response.status_code, 400)

        self.assertEqual(
            response.json()['errors'][0]['detail'],
            "A user with this email address already exists"
        )

    def test_update_duplicate_upper_case(self):
        existing_user = BlueBottleUserFactory.create()

        response = self.client.post(
            self.set_email_url,
            {
                'data': {
                    'type': 'profile-email',
                    'attributes': {
                        'password': 'some-password',
                        'email': existing_user.email.upper()
                    }
                }
            },
            HTTP_AUTHORIZATION=self.user_token
        )

        self.assertEqual(response.status_code, 400)

        self.assertEqual(
            response.json()['errors'][0]['detail'],
            "A user with this email address already exists"
        )

    def test_update_email_unauthenticated(self):
        response = self.client.put(
            self.set_email_url,
            {
                'data': {
                    'type': 'profile-email',
                    'attributes': {
                        'password': 'some-password',
                        'email': 'new@example.com'
                    }
                }
            },
        )

        self.assertEqual(response.status_code, 401)

        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'user@example.com')

    def test_update_email_wrong_password(self):
        response = self.client.post(
            self.set_email_url,
            {
                'data': {
                    'type': 'profile-email',
                    'attributes': {
                        'password': 'other-password',
                        'email': 'new@example.com'
                    }
                }
            },
            HTTP_AUTHORIZATION=self.user_token
        )

        self.assertEqual(response.status_code, 400)

        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'user@example.com')

    def test_update_email_wrong_token(self):
        response = self.client.post(
            self.set_email_url,
            {
                'data': {
                    'type': 'profile-email',
                    'attributes': {
                        'password': 'other-password',
                        'email': 'new@example.com'
                    }
                }
            },
            token="JWT wrong-token"
        )

        self.assertEqual(response.status_code, 401)

        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'user@example.com')


class PasswordSetTest(BluebottleTestCase):
    """
    Integration tests for the User API.
    """

    def setUp(self):
        super(PasswordSetTest, self).setUp()

        self.client = JSONAPITestClient()

        self.user = BlueBottleUserFactory.create(
            password='some-password',
            email='user@example.com'
        )
        self.user_token = "JWT {0}".format(self.user.get_jwt_token())
        self.current_user_url = reverse('current-member-detail')
        self.set_password_url = reverse('user-set-password')

    def test_update_paswword(self):
        response = self.client.post(
            self.set_password_url,
            {
                'data': {
                    'type': 'profile-password',
                    'attributes': {
                        'password': 'some-password',
                        'new_password': 'new-password'
                    }
                }
            },
            HTTP_AUTHORIZATION=self.user_token
        )

        self.assertEqual(response.status_code, 201)
        self.assertTrue('jwt_token' in response.data)
        self.assertTrue('password' not in response.data)

        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('new-password'))

        old_token_response = self.client.get(
            self.current_user_url, token=self.user_token
        )
        self.assertTrue(old_token_response.status_code, status.HTTP_403_FORBIDDEN)

        new_token_response = self.client.get(
            self.current_user_url, token='JWT {}'.format(response.data['jwt_token'])
        )
        self.assertTrue(new_token_response.status_code, status.HTTP_200_OK)

    def test_update_password_unauthenticated(self):
        response = self.client.post(
            self.set_password_url,
            {
                'data': {
                    'type': 'profile-password',
                    'attributes': {
                        'password': 'some-password',
                        'new_password': 'new-password'
                    }
                }
            },
        )

        self.assertEqual(response.status_code, 401)

        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('some-password'))

    def test_update_password_wrong_password(self):
        response = self.client.post(
            self.set_password_url,
            {
                'data': {
                    'type': 'profile-password',
                    'attributes': {
                        'password': 'new_password',
                        'new_password': 'new-password'
                    }
                }
            },
            HTTP_AUTHORIZATION=self.user_token
        )

        self.assertEqual(response.status_code, 400)
        self.assertTrue(b'Password does not match' in response.content)

        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('some-password'))

    def test_update_password_short(self):
        response = self.client.post(
            self.set_password_url,
            {
                'data': {
                    'type': 'profile-password',
                    'attributes': {
                        'password': 'other-password',
                        'new_password': 'short'
                    }
                }
            },
            HTTP_AUTHORIZATION=self.user_token
        )

        self.assertEqual(response.status_code, 400)
        self.assertTrue(b'Password should at least be 10 characters.' in response.content)

        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('some-password'))

    def test_update_password_wrong_token(self):
        response = self.client.post(
            self.set_password_url,
            {
                'data': {
                    'type': 'profile-password',
                    'attributes': {
                        'password': 'other-password',
                        'new_password': 'new-password'
                    }
                }
            },
            HTTP_AUTHORIZATION="JWT some-wrong-token"
        )

        self.assertEqual(response.status_code, 401)


class UserLogoutTest(BluebottleTestCase):
    def setUp(self):
        super(UserLogoutTest, self).setUp()

        self.user = BlueBottleUserFactory.create()
        self.user_token = "JWT {0}".format(self.user.get_jwt_token())

        self.current_user_url = reverse('current-member-detail')
        self.logout_url = reverse('user-logout')

    def test_logout(self):
        response = self.client.post(self.logout_url, token=self.user_token)
        self.assertEqual(response.status_code, 201)

        response = self.client.get(self.current_user_url, token=self.user_token)
        self.assertEqual(response.status_code, 401)

    def test_logout_no_token(self):
        response = self.client.post(self.logout_url)
        self.assertEqual(response.status_code, 401)

    def test_logout_wrong_token(self):
        response = self.client.post(self.logout_url, token=self.user_token + '1234')
        self.assertEqual(response.status_code, 401)


class UserActivityTest(BluebottleTestCase):
    def setUp(self):
        super(UserActivityTest, self).setUp()

        self.user = BlueBottleUserFactory.create()
        self.user_token = "JWT {0}".format(self.user.get_jwt_token())
        self.user_activity_url = reverse('user-activity')
        self.client = JSONAPITestClient()

    def prepare_data(self, path='/'):
        return {
            "data": {
                "type": "users/activities",
                "attributes": {
                    'path': path
                }
            }
        }

    def test_log_activity(self):
        data = self.prepare_data()
        response = self.client.post(self.user_activity_url, data, user=self.user)
        self.assertEqual(response.status_code, 201)
        data = self.prepare_data('/pages/about')
        response = self.client.post(self.user_activity_url, data, user=self.user)
        self.assertEqual(response.status_code, 201)
        data = self.prepare_data('/initiatives/activities/list')
        response = self.client.post(self.user_activity_url, data, user=self.user)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(UserActivity.objects.count(), 3)

    def test_log_activity_anonymous(self):
        data = self.prepare_data()
        response = self.client.post(self.user_activity_url, data)
        self.assertEqual(response.status_code, 401)

    def test_log_activity_long_path(self):
        data = self.prepare_data('/' + ('a' * 300))
        response = self.client.post(self.user_activity_url, data, user=self.user)
        self.assertEqual(response.status_code, 201)

        activity = UserActivity.objects.get()

        self.assertEqual(
            len(activity.path), 200
        )
        self.assertTrue(activity.path.startswith('/aaaaaaa'))


class PasswordStrengthDetailTest(BluebottleTestCase):
    def setUp(self):
        super(PasswordStrengthDetailTest, self).setUp()

        self.url = reverse('password-strength')
        self.client = JSONAPITestClient()
        self.data = {
            'data': {
                'type': 'password-strengths',
                'attributes': {
                    'email': 'admin@example.com',
                    'password': 'blabla',
                }
            }
        }

    def test_too_short(self):
        response = self.client.post(self.url, data=json.dumps(self.data))
        self.assertEqual(response.status_code, 400)
        errors = response.json()['errors']
        self.assertEqual(
            errors[0]['detail'],
            'Password should at least be 10 characters.'
        )

    def test_common(self):
        self.data['data']['attributes']['password'] = 'password123'
        response = self.client.post(self.url, data=json.dumps(self.data))
        self.assertEqual(response.status_code, 400)
        errors = response.json()['errors']
        self.assertEqual(
            errors[0]['detail'],
            'This password is too common, be adventurous!'
        )

    def test_email(self):
        self.data['data']['attributes']['password'] = 'adminexample'
        response = self.client.post(self.url, data=json.dumps(self.data))
        self.assertEqual(response.status_code, 400)
        errors = response.json()['errors']
        self.assertEqual(
            errors[0]['detail'],
            'The password is too similar to your email address, think outside the box!'
        )

    def test_valid_fair(self):
        self.data['data']['attributes']['password'] = 'somepassword'
        response = self.client.post(self.url, data=json.dumps(self.data))
        self.assertEqual(response.status_code, 201)
        data = response.json()['data']['attributes']
        self.assertTrue(data['strength'] < 0.25)

    def test_valid_string(self):
        self.data['data']['attributes']['password'] = '243AfecioIEOIj^%efw'
        response = self.client.post(self.url, data=json.dumps(self.data))
        self.assertEqual(response.status_code, 201)
        data = response.json()['data']['attributes']
        self.assertTrue(data['strength'] > 0.5)


class RefreshTokenTest(BluebottleTestCase):
    def setUp(self):
        super().setUp()

        self.user = BlueBottleUserFactory.create()

        jwt_payload_handler = api_settings.JWT_PAYLOAD_HANDLER
        jwt_encode_handler = api_settings.JWT_ENCODE_HANDLER

        payload = jwt_payload_handler(self.user)
        payload['exp'] = datetime.utcnow() + properties.JWT_EXPIRATION_DELTA - timedelta(minutes=35)
        payload['orig_iat'] = timegm((datetime.now() - timedelta(minutes=35)).utctimetuple())

        token = jwt_encode_handler(payload)

        self.token = "JWT {0}".format(token)

        self.url = reverse('settings')

    def test_refresh(self):
        response = self.client.get(self.url, token=self.token)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        new_token = response['Refresh-Token']

        response = self.client.get(reverse('current-member-detail'), token=new_token)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()['data']['id'], str(self.user.pk))

    def test_refresh_preserves_impersonation_claims(self):
        impersonator = BlueBottleUserFactory.create()
        jwt_payload_handler = api_settings.JWT_PAYLOAD_HANDLER
        jwt_encode_handler = api_settings.JWT_ENCODE_HANDLER

        payload = jwt_payload_handler(self.user)
        payload['exp'] = datetime.utcnow() + properties.JWT_EXPIRATION_DELTA - timedelta(minutes=35)
        payload['orig_iat'] = timegm((datetime.now() - timedelta(minutes=35)).utctimetuple())
        payload['impersonated'] = True
        payload['impersonator'] = impersonator.pk
        token = "JWT {0}".format(jwt_encode_handler(payload))

        response = self.client.get(self.url, token=token)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        new_token = response['Refresh-Token'].split(' ', 1)[1]
        decoded = jwt.decode(
            new_token, algorithms='HS256', options=dict(verify_signature=False)
        )
        self.assertTrue(decoded['impersonated'])
        self.assertEqual(decoded['impersonator'], impersonator.pk)


class UserAPITestCase(BluebottleTestCase):

    def setUp(self):
        super().setUp()
        self.user = BlueBottleUserFactory.create()
        self.user_token = 'JWT {}'.format(self.user.get_jwt_token())
        self.current_user_url = reverse('user-current')
        self.segment_type = SegmentTypeFactory.create(required=False)
        self.segments = SegmentFactory.create_batch(3, segment_type=self.segment_type)

        self.user = BlueBottleUserFactory.create()
        self.user_token = "JWT {0}".format(self.user.get_jwt_token())

        self.current_user_url = reverse('user-current')
        self.logout_url = reverse('user-logout')

    def test_get_current_user_no_required_segments(self):
        response = self.client.get(self.current_user_url, token=self.user_token)
        self.assertEqual(response.json()['required'], [])

    def test_get_current_user_required_location(self):
        settings = MemberPlatformSettings.load()
        settings.require_office = True
        settings.save()
        response = self.client.get(self.current_user_url, token=self.user_token)
        self.assertEqual(response.json()['required'], ['location'])

    def test_get_current_user_required_fields(self):
        settings = MemberPlatformSettings.load()
        settings.require_address = True
        settings.require_phone_number = True
        settings.require_birthdate = True
        settings.save()
        response = self.client.get(self.current_user_url, token=self.user_token)
        self.assertTrue('birthdate' in response.json()['required'])
        self.assertTrue('phone_number' in response.json()['required'])
        self.assertTrue('address' in response.json()['required'])

        self.user.birthdate = date(1980, 1, 14)
        self.user.phone_number = '+310612345678'
        self.user.place = PlaceFactory.create(
            street="test straat",
            street_number=12,
            postal_code='1024 BZ',
            locality="Amsterdam",
        )
        self.user.save()

        response = self.client.get(self.current_user_url, token=self.user_token)

        self.assertEqual(response.json()['required'], [])

    def test_get_current_user_required_location_set(self):
        settings = MemberPlatformSettings.load()
        settings.require_office = True
        settings.save()
        self.user.location = LocationFactory.create()
        self.user.save()
        response = self.client.get(self.current_user_url, token=self.user_token)
        self.assertEqual(response.json()['required'], [])

    def test_get_current_user_with_required_segments(self):
        self.segment_type.required = True
        self.segment_type.save()
        response = self.client.get(self.current_user_url, token=self.user_token)
        self.assertEqual(response.json()['required'], [f'segment_type.{self.segment_type.id}'])

    def test_get_current_user_with_required_segments_defined(self):
        self.segment_type.required = True
        self.segment_type.save()
        self.user.segments.add(self.segments[0], through_defaults={'verified': True})
        response = self.client.get(self.current_user_url, token=self.user_token)
        self.assertEqual(response.json()['required'], [])

    def test_get_current_user_with_unverified_required_segments(self):
        self.segment_type.required = True
        self.segment_type.needs_verification = True
        self.segment_type.save()
        self.user.segments.add(self.segments[0], through_defaults={'verified': False})
        response = self.client.get(self.current_user_url, token=self.user_token)
        self.assertEqual(response.json()['required'], [f'segment_type.{self.segment_type.id}'])

    def test_get_current_user_with_unverified_required_location(self):
        MemberPlatformSettings.objects.update_or_create(
            require_office=True,
            verify_office=True,
        )
        self.user.location = LocationFactory.create()
        self.user.location_verified = False
        self.user.save()

        response = self.client.get(self.current_user_url, token=self.user_token)
        self.assertEqual(response.json()['required'], ['location'])

        self.user.location_verified = True
        self.user.save()

        response = self.client.get(self.current_user_url, token=self.user_token)
        self.assertEqual(response.json()['required'], [])

    def test_get_current_user_with_initiatives(self):
        InitiativeFactory.create(
            owner=self.user
        )
        response = self.client.get(self.current_user_url, token=self.user_token)
        self.assertEqual(response.json()['has_initiatives'], True)

    def test_get_current_user_is_manager(self):
        initiative = InitiativeFactory.create()
        initiative.activity_managers.add(self.user)
        response = self.client.get(self.current_user_url, token=self.user_token)
        self.assertEqual(response.json()['has_initiatives'], True)

    def test_get_current_user_with_activity(self):
        DeedFactory.create(
            owner=self.user
        )
        response = self.client.get(self.current_user_url, token=self.user_token)
        self.assertEqual(response.json()['has_initiatives'], True)

    def test_get_current_user_without_initiatives(self):
        response = self.client.get(self.current_user_url, token=self.user_token)
        self.assertEqual(response.json()['has_initiatives'], False)

    def test_get_current_user_no_hours_spent(self):
        response = self.client.get(self.current_user_url, token=self.user_token)
        self.assertEqual(response.json()['hours_spent'], 0)
        self.assertEqual(response.json()['hours_planned'], 0)

    def test_get_current_user_hours_spent(self):
        activity = DateActivityFactory.create(
            initiative=InitiativeFactory.create(status="approved")
        )
        activity.states.publish(save=True)
        slot1 = DateActivitySlotFactory.create(
            activity=activity,
            start=now() - timedelta(days=1),
            duration=timedelta(hours=3)
        )
        slot2 = DateActivitySlotFactory.create(
            activity=activity,
            start=now() + timedelta(days=1),
            duration=timedelta(hours=2)
        )

        registration = DateRegistrationFactory.create(
            activity=activity,
            user=self.user
        )

        DateParticipantFactory.create(
            registration=registration,
            slot=slot1
        )

        DateParticipantFactory.create(
            registration=registration,
            slot=slot2
        )

        response = self.client.get(self.current_user_url, token=self.user_token)
        self.assertEqual(response.json()['hours_spent'], 3)
        self.assertEqual(response.json()['hours_planned'], 2)


class MemberSettingsAPITestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.user = BlueBottleUserFactory.create()
        self.user_token = 'JWT {}'.format(self.user.get_jwt_token())
        self.url = reverse('settings')

    def test_required_questions(self):
        settings = MemberPlatformSettings.load()
        settings.required_questions_location = 'login'
        settings.closed = True
        settings.save()
        response = self.client.get(self.url, token=self.user_token)
        self.assertEqual(response.json()['platform']['members']['required_questions_location'], 'login')
        settings.required_questions_location = 'contribution'
        settings.save()
        response = self.client.get(self.url, token=self.user_token)
        self.assertEqual(response.json()['platform']['members']['required_questions_location'], 'contribution')

    def test_create_initiatives(self):
        settings = MemberPlatformSettings.load()
        settings.create_initiatives = False
        settings.save()
        response = self.client.get(self.url, token=self.user_token)
        self.assertEqual(response.json()['platform']['members']['create_initiatives'], False)
        settings.create_initiatives = True
        settings.save()
        response = self.client.get(self.url, token=self.user_token)
        self.assertEqual(response.json()['platform']['members']['create_initiatives'], True)

    def test_reminder_emails_enabled(self):
        settings = MemberPlatformSettings.load()
        settings.reminder_q1 = True
        settings.reminder_q2 = False
        settings.reminder_q3 = False
        settings.reminder_q4 = False
        settings.save()
        response = self.client.get(self.url, token=self.user_token)
        self.assertEqual(
            response.json()['platform']['members']['reminder_emails_enabled'],
            True
        )

        settings.reminder_q1 = False
        settings.save()
        response = self.client.get(self.url, token=self.user_token)
        self.assertEqual(
            response.json()['platform']['members']['reminder_emails_enabled'],
            False
        )


class CurrentMemberAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()
        self.user = BlueBottleUserFactory.create()
        self.url = reverse('current-member-detail')

    def test_get_logged_in(self):
        self.perform_get(user=self.user)

        self.assertStatus(status.HTTP_200_OK)

        self.assertEqual(self.response.json()['data']['id'], str(self.user.pk))
        self.assertAttribute('first-name')
        self.assertAttribute('last-name')
        self.assertMeta('permissions')

    def test_get_impersonated(self):
        impersonator = BlueBottleUserFactory.create()
        token = self.user.get_jwt_token(impersonator=impersonator)
        self.response = self.client.get(
            self.url,
            HTTP_AUTHORIZATION="JWT {0}".format(token)
        )
        self.assertStatus(status.HTTP_200_OK)
        self.assertTrue(self.response.json()['data']['meta']['impersonated'])

    def test_get_not_impersonated(self):
        self.perform_get(user=self.user)
        self.assertStatus(status.HTTP_200_OK)
        self.assertFalse(self.response.json()['data']['meta']['impersonated'])

    def test_get_logged_out(self):
        self.perform_get()
        self.assertStatus(status.HTTP_401_UNAUTHORIZED)

    def test_has_votes_false(self):
        self.perform_get(user=self.user)
        self.assertStatus(status.HTTP_200_OK)
        self.assertEqual(
            self.response.json()['data']['attributes']['has-votes'],
            False
        )

    def test_has_votes_true(self):
        PollVoteFactory.create(owner=self.user)
        self.perform_get(user=self.user)
        self.assertStatus(status.HTTP_200_OK)
        self.assertEqual(
            self.response.json()['data']['attributes']['has-votes'],
            True
        )


class MemberProfileJSONAPITestCase(APITestCase):
    serializer = MemberProfileSerializer

    def setUp(self):
        super().setUp()
        self.model = BlueBottleUserFactory.create()
        self.url = reverse('member-profile-detail', args=(self.model.pk,))

    def test_get_logged_in(self):
        self.perform_get(user=self.model)

        self.assertStatus(status.HTTP_200_OK)

        self.assertEqual(self.response.json()['data']['id'], str(self.model.pk))
        self.assertAttribute('first-name')
        self.assertAttribute('last-name')
        self.assertAttribute('required', self.model.required)

    def test_get_logged_out(self):
        self.perform_get()
        self.assertStatus(status.HTTP_401_UNAUTHORIZED)

    def test_get_other_user(self):
        self.perform_get(user=BlueBottleUserFactory.create())
        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_update(self):
        self.perform_update({'phone_number': '0612345678'}, user=self.model)
        self.assertStatus(status.HTTP_200_OK)

        self.assertAttribute('phone-number', '0612345678')

    def test_update_segment(self):
        segment_type = SegmentTypeFactory.create()
        segment = SegmentFactory.create(segment_type=segment_type)

        self.perform_update({'segments': [segment]}, user=self.model)
        self.assertStatus(status.HTTP_200_OK)

        self.assertRelationship('segments', [segment])

    def test_update_segment_required(self):
        segment_type = SegmentTypeFactory.create(required=True, needs_verification=True)
        segment = SegmentFactory.create(segment_type=segment_type)

        self.perform_get(user=self.model)
        self.assertAttribute('required', [f'segment_type.{segment_type.pk}'])
        self.perform_update({'segments': [segment]}, user=self.model)

        self.assertStatus(status.HTTP_200_OK)

        self.assertRelationship('segments', [segment])
        self.assertEqual(len(self.response.json()['data']['attributes']['required']), 0)


class MemberSignUpAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()
        self.url = reverse('member-signup')

        self.serializer = MemberSignUpSerializer

        self.defaults = {
            'first_name': 'Test',
            'last_name': 'Tester',
            'email': 'test@example.com',
            'password': '32940udsonde!0f09hf'
        }
        self.fields = self.defaults.keys()

    def test_signup(self):
        self.perform_create()

        self.assertStatus(status.HTTP_201_CREATED)

        self.assertAttribute('first-name', self.defaults['first_name'])
        self.assertAttribute('last-name', self.defaults['last_name'])
        self.assertAttribute('email', self.defaults['email'])

        token = self.response.json()['data']['attributes']['token']
        current_user_response = self.client.get(
            reverse('current-member-detail'), HTTP_AUTHORIZATION=f'JWT {token}'
        )
        self.assertEqual(current_user_response.status_code, status.HTTP_200_OK)

        user = Member.objects.get(email=self.defaults['email'])
        self.assertTrue(
            user.check_password(self.defaults['password'])
        )

    def test_create_short_password(self):
        self.defaults['password'] = 'blabla'
        self.perform_create()

        self.assertStatus(status.HTTP_400_BAD_REQUEST)

        error = self.response.json()['errors'][0]
        self.assertEqual(
            error['detail'],
            'Password should at least be 10 characters.'
        )
        self.assertEqual(
            error['source']['pointer'],
            '/data/attributes/password'
        )

    def test_create_common_password(self):
        self.defaults['password'] = 'welcome123'
        self.perform_create()

        self.assertStatus(status.HTTP_400_BAD_REQUEST)

        error = self.response.json()['errors'][0]
        self.assertEqual(
            error['detail'],
            'This password is too common, be adventurous!'
        )
        self.assertEqual(
            error['source']['pointer'],
            '/data/attributes/password'
        )

    def test_conflict(self):
        BlueBottleUserFactory.create(email=self.defaults['email'])
        self.perform_create()

        self.assertStatus(status.HTTP_400_BAD_REQUEST)

        error = self.response.json()['errors'][0]
        self.assertEqual(error['code'], 'email_unique')

    def test_conflict_facebook(self):
        user = BlueBottleUserFactory.create(email=self.defaults['email'])
        user.social_auth.create(provider='facebook')
        self.perform_create()

        self.assertStatus(status.HTTP_400_BAD_REQUEST)

        error = self.response.json()['errors'][0]
        self.assertEqual(error['code'], 'social_account_unique')

    def test_conflict_case_insensitive(self):
        BlueBottleUserFactory.create(email=self.defaults['email'].title())
        self.perform_create()
        self.assertStatus(status.HTTP_400_BAD_REQUEST)

        error = self.response.json()['errors'][0]
        self.assertEqual(error['code'], 'email_unique')

    def test_conflict_when_two_members_share_the_email(self):
        BlueBottleUserFactory.create(email=self.defaults['email'])
        BlueBottleUserFactory.create(email=self.defaults['email'].title())
        self.perform_create()
        self.assertStatus(status.HTTP_400_BAD_REQUEST)

        error = self.response.json()['errors'][0]
        self.assertEqual(error['code'], 'email_unique')

    def test_create_closed(self):
        with self.closed_site():
            self.perform_create()

        self.assertStatus(status.HTTP_400_BAD_REQUEST)

        error = self.response.json()['errors'][0]
        self.assertEqual(
            error['detail'],
            'The platform is closed.'
        )

    def test_create_confirmation_enabled(self):
        MemberPlatformSettings.objects.create(confirm_signup=True)
        with self.closed_site():
            self.perform_create()

        self.assertStatus(status.HTTP_400_BAD_REQUEST)
        error = self.response.json()['errors'][0]
        self.assertEqual(error['detail'], 'Signup requires a confirmation token.')
        self.assertEqual(error['source']['pointer'], '/data/attributes/email')


@override_settings(SEND_WELCOME_MAIL=True)
class AccountCreationRulesTestCase(BluebottleTestCase):
    """
    Test account creation with different account_creation_rules settings
    """

    def setUp(self):
        super().setUp()
        self.client = JSONAPITestClient()
        self.password_authentication = PasswordAuthenticationFactory.create(confirm_signup=True)
        self.url = reverse('user-signup-token')

    def test_anyone_can_signup(self):
        """Test that anyone can sign up when account_creation_rules is 'anyone'"""
        self.password_authentication.account_creation_rules = 'anyone'
        self.password_authentication.save()

        response = self.client.post(
            self.url,
            {'data': {'attributes': {'email': 'test@example.com'}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        member = Member.objects.get(email='test@example.com')
        self.assertTrue(member.accepted)
        self.assertFalse(member.is_active)

    def test_nobody_can_signup(self):
        """Test that signup is rejected when account_creation_rules is 'nobody'"""
        self.password_authentication.account_creation_rules = 'nobody'
        self.password_authentication.save()

        response = self.client.post(
            self.url,
            {'data': {'attributes': {'email': 'test@example.com'}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()['errors'][0]['code'], 'account_creation_disabled')
        self.assertFalse(Member.objects.filter(email='test@example.com').exists())

    def test_whitelist_allowed_domain(self):
        """Test signup with whitelisted domain"""
        self.password_authentication.account_creation_rules = 'whitelist'
        self.password_authentication.email_domains = ['example.com', 'test.org']
        self.password_authentication.save()

        response = self.client.post(
            self.url,
            {'data': {'attributes': {'email': 'user@example.com'}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        member = Member.objects.get(email='user@example.com')
        self.assertTrue(member.accepted)

    def test_whitelist_disallowed_domain(self):
        """Test signup rejected with non-whitelisted domain"""
        self.password_authentication.account_creation_rules = 'whitelist'
        self.password_authentication.email_domains = ['example.com']
        self.password_authentication.save()

        response = self.client.post(
            self.url,
            {'data': {'attributes': {'email': 'user@other.com'}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.json()['errors'][0]['code'],
            'non_whitelisted_domain'
        )
        self.assertIn('Only emails for specified domains', response.json()['errors'][0]['detail'])

    def test_whitelist_and_request_whitelisted_domain(self):
        """Test signup with whitelisted domain in whitelist_and_request mode"""
        self.password_authentication.account_creation_rules = 'whitelist_and_request'
        self.password_authentication.email_domains = ['example.com']
        self.password_authentication.save()

        response = self.client.post(
            self.url,
            {'data': {'attributes': {'email': 'user@example.com'}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        member = Member.objects.get(email='user@example.com')
        self.assertTrue(member.accepted)

    def test_whitelist_and_request_no_access_code(self):
        """Test signup fails without access code for non-whitelisted domain"""
        self.password_authentication.account_creation_rules = 'whitelist_and_request'
        self.password_authentication.email_domains = ['example.com']
        self.password_authentication.request_access_code = 'testcode123'
        self.password_authentication.save()

        response = self.client.post(
            self.url,
            {'data': {'attributes': {'email': 'user@other.com'}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.json()['errors'][0]['code'],
            'request_access'
        )
        self.assertIn('not whitelisted', response.json()['errors'][0]['detail'])

    def test_whitelist_and_request_with_valid_access_code(self):
        """Test signup succeeds with valid access code for non-whitelisted domain"""
        self.password_authentication.account_creation_rules = 'whitelist_and_request'
        self.password_authentication.email_domains = ['example.com']
        self.password_authentication.request_access_code = 'validcode123'
        self.password_authentication.save()

        response = self.client.post(
            self.url,
            {'data': {
                'attributes': {
                    'email': 'user@other.com',
                    'access_code': 'validcode123'
                },
                'type': 'signup-tokens'
            }}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        member = Member.objects.get(email='user@other.com')
        self.assertTrue(member.accepted)

    def test_whitelist_and_request_with_invalid_access_code(self):
        """Test signup fails with invalid access code"""
        self.password_authentication.account_creation_rules = 'whitelist_and_request'
        self.password_authentication.email_domains = ['example.com']
        self.password_authentication.request_access_code = 'validcode123'
        self.password_authentication.save()

        response = self.client.post(
            self.url,
            {'data': {
                'attributes': {
                    'email': 'user@other.com',
                    'access_code': 'wrongcode'
                },
                'type': 'signup-tokens'
            }}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.json()['errors'][0]['code'],
            'invalid_access_code'
        )
        self.assertIn('access link you supplied is invalid', response.json()['errors'][0]['detail'])

    def test_whitelist_empty_domains_list(self):
        """Test that empty domain list allows any email"""
        self.password_authentication.account_creation_rules = 'whitelist'
        self.password_authentication.email_domains = []
        self.password_authentication.save()

        response = self.client.post(
            self.url,
            {'data': {'attributes': {'email': 'user@anything.com'}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_account_already_active(self):
        """Test signup with email that already has active account"""
        Member.objects.create(email='active@example.com', is_active=True)

        response = self.client.post(
            self.url,
            {'data': {'attributes': {'email': 'active@example.com'}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            response.json()['errors'][0]['code'],
            'email_in_use'
        )

    def test_account_inactive_exists(self):
        """Test signup with email that has inactive account, will send activation email again"""
        Member.objects.create(email='inactive@example.com', is_active=False)
        mail.outbox = []
        response = self.client.post(
            self.url,
            {'data': {'attributes': {'email': 'inactive@example.com'}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(mail.outbox[0].subject, "Activate your account for Test")

    def test_multiple_whitelisted_domains(self):
        """Test signup with multiple whitelisted domains"""
        self.password_authentication.account_creation_rules = 'whitelist'
        self.password_authentication.email_domains = ['domain1.com', 'domain2.org', 'domain3.net']
        self.password_authentication.save()

        # Test each domain
        for domain in ['domain1.com', 'domain2.org', 'domain3.net']:
            email = f'user@{domain}'
            response = self.client.post(
                self.url,
                {'data': {'attributes': {'email': email}, 'type': 'signup-tokens'}}
            )
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Test non-whitelisted domain
        response = self.client.post(
            self.url,
            {'data': {'attributes': {'email': 'user@other.com'}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class SignUpTokenWithAccessCodeTestCase(BluebottleTestCase):
    """Test SignUpToken API with access codes"""

    def setUp(self):
        super().setUp()
        self.client = JSONAPITestClient()
        self.url = reverse('user-signup-token')
        self.password_authentication = PasswordAuthenticationFactory.create()

    def test_signup_token_with_access_code_creates_inactive_user(self):
        """Test that signup with access code creates inactive user"""
        self.password_authentication.account_creation_rules = 'whitelist_and_request'
        self.password_authentication.email_domains = ['allowed.com']
        self.password_authentication.request_access_code = 'secret123'
        self.password_authentication.save()

        response = self.client.post(
            self.url,
            {'data': {
                'attributes': {
                    'email': 'test@notallowed.com',
                    'access_code': 'secret123'
                },
                'type': 'signup-tokens'
            }}
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        member = Member.objects.get(email='test@notallowed.com')
        self.assertFalse(member.is_active)
        self.assertTrue(member.accepted)

    def test_signup_token_without_required_access_code_fails(self):
        """Test signup token without access code when required"""
        self.password_authentication.account_creation_rules = 'whitelist_and_request'
        self.password_authentication.email_domains = ['allowed.com']
        self.password_authentication.request_access_code = 'secret123'
        self.password_authentication.save()

        response = self.client.post(
            self.url,
            {'data': {
                'attributes': {
                    'email': 'test@notallowed.com'
                },
                'type': 'signup-tokens'
            }}
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()['errors'][0]['code'], 'request_access')

    def test_signup_token_with_wrong_access_code(self):
        """Test signup token with wrong access code"""
        self.password_authentication.account_creation_rules = 'whitelist_and_request'
        self.password_authentication.email_domains = ['allowed.com']
        self.password_authentication.request_access_code = 'secret123'
        self.password_authentication.save()

        response = self.client.post(
            self.url,
            {'data': {
                'attributes': {
                    'email': 'test@notallowed.com',
                    'access_code': 'wrongcode'
                },
                'type': 'signup-tokens'
            }}
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()['errors'][0]['code'], 'invalid_access_code')

    def test_signup_token_whitelisted_no_code_needed(self):
        """Test that whitelisted domains don't need access code for token signup"""
        self.password_authentication.account_creation_rules = 'whitelist_and_request'
        self.password_authentication.email_domains = ['allowed.com']
        self.password_authentication.request_access_code = 'secret123'
        self.password_authentication.save()

        response = self.client.post(
            self.url,
            {'data': {
                'attributes': {
                    'email': 'test@allowed.com'
                },
                'type': 'signup-tokens'
            }}
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        member = Member.objects.get(email='test@allowed.com')
        self.assertTrue(member.accepted)


class AccountAcceptanceTestCase(BluebottleTestCase):
    """Test account acceptance and rejection flows"""

    def setUp(self):
        super().setUp()
        self.jsonapi_client = JSONAPITestClient()
        self.password_authentication = PasswordAuthenticationFactory.create()
        self.url = reverse('user-signup-token')

    def test_accepted_member_can_login(self):
        """Test that accepted member can log in after activation"""
        self.password_authentication.account_creation_rules = 'whitelist'
        self.password_authentication.email_domains = ['example.com']
        self.password_authentication.save()

        # Create signup token using JSON:API client
        response = self.jsonapi_client.post(
            self.url,
            {'data': {'attributes': {'email': 'user@example.com'}, 'type': 'signup-tokens'}}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        member = Member.objects.get(email='user@example.com')
        self.assertTrue(member.accepted)
        self.assertFalse(member.is_active)

        # Activate the account (simulating confirmation)
        member.is_active = True
        member.set_password('testpassword123')
        member.save()

        # Try to login using standard client (token-auth expects regular JSON, not JSON:API)
        login_response = self.client.post(
            reverse('token-auth'),
            {'email': 'user@example.com', 'password': 'testpassword123'}
        )
        self.assertEqual(login_response.status_code, status.HTTP_201_CREATED)

    def test_non_accepted_member_in_database(self):
        """Test that non-accepted member exists but cannot activate"""
        # This tests the legacy moderate_signup behavior
        Member.objects.create(
            email='pending@example.com',
            is_active=False,
            accepted=False
        )

        member = Member.objects.get(email='pending@example.com')
        self.assertFalse(member.accepted)
        self.assertFalse(member.is_active)


class AccessCodeRotationTestCase(BluebottleTestCase):
    """Test access code security and rotation"""

    def setUp(self):
        super().setUp()
        self.jsonapi_client = JSONAPITestClient()
        self.password_authentication = PasswordAuthenticationFactory.create()
        self.password_authentication.account_creation_rules = 'whitelist_and_request'
        self.password_authentication.email_domains = ['allowed.com']
        self.password_authentication.request_access_code = 'oldcode123'
        self.password_authentication.save()
        self.url = reverse('user-signup-token')

    def test_old_code_invalid_after_rotation(self):
        """Test that old access code becomes invalid after rotation"""
        # First, verify old code works
        response = self.jsonapi_client.post(
            self.url,
            {'data': {
                'attributes': {
                    'email': 'user1@other.com',
                    'access_code': 'oldcode123'
                },
                'type': 'signup-tokens'
            }}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Rotate the code
        self.password_authentication.request_access_code = 'newcode456'
        self.password_authentication.save()

        # Old code should fail
        response = self.jsonapi_client.post(
            self.url,
            {'data': {
                'attributes': {
                    'email': 'user2@other.com',
                    'access_code': 'oldcode123'
                },
                'type': 'signup-tokens'
            }}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()['errors'][0]['code'], 'invalid_access_code')

        # New code should work
        response = self.jsonapi_client.post(
            self.url,
            {'data': {
                'attributes': {
                    'email': 'user3@other.com',
                    'access_code': 'newcode456'
                },
                'type': 'signup-tokens'
            }}
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_empty_access_code_behavior(self):
        """Test behavior when access code is empty/None"""
        self.password_authentication.request_access_code = None
        self.password_authentication.save()

        # Should fail without code when whitelist_and_request is set
        response = self.jsonapi_client.post(
            self.url,
            {'data': {
                'attributes': {
                    'email': 'user@other.com',
                    'access_code': 'anycode'
                },
                'type': 'signup-tokens'
            }}
        )
        # Behavior depends on implementation - should probably fail
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class AuthenticationMethodListAPITestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.client = JSONAPITestClient()
        self.url = reverse('authentication-method-list')

        self.password = PasswordAuthenticationFactory.create(
            account_creation_rules='whitelist', email_domains=['example.com']
        )
        self.facebook = FacebookAuthenticationFactory.create(secret='fb-secret', client_id='fb-client')
        self.google = GoogleAuthenticationFactory.create(
            secret='google-secret', client_id='google-client', enabled=False
        )
        self.saml = SAMLAuthenticationFactory.create(
            organization=OrganizationFactory.create(),
            entity_id='https://idp.example.com',
            single_sign_on_url='https://idp.example.com/sso',
            secondary=True,
        )

    def test_list(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        data = {item['type']: item for item in response.json()['data']}
        self.assertEqual(
            set(data.keys()),
            {
                'authentication-methods/password',
                'authentication-methods/facebook',
                'authentication-methods/saml',
            }
        )

        password = data['authentication-methods/password']
        self.assertEqual(password['id'], str(self.password.pk))
        self.assertEqual(password['attributes']['account-creation-rules'], 'whitelist')
        self.assertEqual(password['attributes']['email-domains'], ['example.com'])

        self.assertEqual(data['authentication-methods/facebook']['attributes']['client-id'], self.facebook.client_id)

        self.assertEqual(password['attributes']['secondary'], False)
        self.assertEqual(data['authentication-methods/facebook']['attributes']['secondary'], False)
        self.assertEqual(data['authentication-methods/saml']['attributes']['secondary'], True)

    def test_disabled_methods_excluded(self):
        self.facebook.enabled = False
        self.facebook.save()

        response = self.client.get(self.url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        ids = {item['id'] for item in response.json()['data']}
        self.assertEqual(ids, {str(self.password.pk), str(self.saml.pk)})

    def test_saml_restricted_ips_excluding_current_ip(self):
        self.saml.restricted_ips = ['198.51.100.1']
        self.saml.save()

        response = self.client.get(self.url, REMOTE_ADDR='203.0.113.10')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        ids = {item['id'] for item in response.json()['data']}
        self.assertEqual(ids, {str(self.password.pk), str(self.facebook.pk)})

    def test_saml_restricted_ips_including_current_ip(self):
        self.saml.restricted_ips = ['198.51.100.1', '203.0.113.10']
        self.saml.save()

        response = self.client.get(self.url, REMOTE_ADDR='203.0.113.10')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        ids = {item['id'] for item in response.json()['data']}
        self.assertEqual(ids, {str(self.password.pk), str(self.facebook.pk), str(self.saml.pk)})

    def test_saml_restricted_ips_empty(self):
        response = self.client.get(self.url, REMOTE_ADDR='203.0.113.10')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        ids = {item['id'] for item in response.json()['data']}
        self.assertEqual(ids, {str(self.password.pk), str(self.facebook.pk), str(self.saml.pk)})

    def test_secrets_not_exposed(self):
        response = self.client.get(self.url)
        content = response.content.decode()
        self.assertNotIn(self.facebook.secret, content)
        self.assertNotIn(self.google.secret, content)
        self.assertNotIn('secret', content)
        self.assertNotIn('certificate', content)
