import functools

import json
import logging
from calendar import timegm

from datetime import datetime, timedelta
from django.contrib.auth.middleware import AuthenticationMiddleware
from django.contrib.sessions.middleware import SessionMiddleware
from django.core.exceptions import ImproperlyConfigured, RequestDataTooBig
from django.urls import reverse
from django.http.request import RawPostDataException
from django.shortcuts import render
from django.utils import timezone
from django.utils.deprecation import MiddlewareMixin
from django.utils.functional import SimpleLazyObject
from lockdown import settings as lockdown_settings
from lockdown.middleware import (LockdownMiddleware as BaseLockdownMiddleware,
                                 compile_url_exceptions, get_lockdown_form)

from django_otp import DEVICE_ID_SESSION_KEY
from django_otp.middleware import OTPMiddleware as BaseOTPMiddleware, is_verified

from django.conf import settings
from rest_framework import exceptions
from rest_framework.views import APIView
from rest_framework_jwt.authentication import JSONWebTokenAuthentication
from rest_framework_jwt.settings import api_settings
from rest_framework_jwt.views import RefreshJSONWebTokenView

from bluebottle.activity_pub.views import ActivityPubView
from bluebottle.clients import properties
from bluebottle.clients.views import SettingsView
from bluebottle.scim.views import SCIMViewMixin
from bluebottle.utils.views import LanguageList, ViewPermissionsMixin
from bluebottle.webfinger.views import WebFingerView
from bluebottle.utils.utils import get_client_ip

LAST_SEEN_DELTA = 10  # in minutes
HIJACK_OTP_DEVICE_SESSION_KEY = 'hijack_otp_device_id'


def isAdminRequest(request):
    parts = request.path.split('/')
    base_path = None
    if len(parts) > 2:
        base_path = parts[2]

    return request.path.startswith('/downloads') or base_path in ['jet', 'admin', 'jet-dashboard']


class UserJwtTokenMiddleware(MiddlewareMixin):
    """
    Custom middleware to set the User on the request when using
    Jwt Token authentication.
    """

    def process_request(self, request):
        """ Override only the request to add the user """
        try:
            return request.user
        except AttributeError:
            pass

        obj = JSONWebTokenAuthentication()

        try:
            user_auth_tuple = obj.authenticate(request)
        except exceptions.APIException:
            user_auth_tuple = None

        if user_auth_tuple is not None:
            request.user, _ = user_auth_tuple

            # Set last_seen on the user record if it has been > 10 mins
            # since the record was set.
            if not request.user.last_seen or (request.user.last_seen <
               timezone.now() - timedelta(minutes=LAST_SEEN_DELTA)):
                request.user.last_seen = timezone.now()
                request.user.save()
            return


def get_jwt_payload(request):
    """Payload of a valid JWT in the request, or an empty dict."""
    try:
        user_auth_tuple = JSONWebTokenAuthentication().authenticate(request)
    except exceptions.APIException:
        user_auth_tuple = None
    if user_auth_tuple is None:
        return {}
    return api_settings.JWT_DECODE_HANDLER(user_auth_tuple[1])


class SlidingJwtTokenMiddleware(MiddlewareMixin):
    """
    Custom middleware to set a sliding window for the jwt auth token expiration.

    Also exposes the token payload as ``request.jwt_payload``, decoded on first use,
    so views and serializers can read claims such as ``impersonated``.
    """

    def process_request(self, request):
        request.jwt_payload = SimpleLazyObject(lambda: get_jwt_payload(request))

    def process_response(self, request, response):
        """ Override only the request to add the new token """
        obj = JSONWebTokenAuthentication()

        try:
            user_auth_tuple = obj.authenticate(request)
        except exceptions.APIException:
            user_auth_tuple = None

        # Check if request includes valid token
        if user_auth_tuple is not None:
            user, _auth = user_auth_tuple

            # Get the payload details
            jwt_decode_handler = api_settings.JWT_DECODE_HANDLER
            payload = jwt_decode_handler(_auth)
            logging.debug('JWT payload found: {0}'.format(payload))

            # Check whether we need to renew the token. This will happen if the token
            # hasn't been renewed in JWT_TOKEN_RENEWAL_DELTA
            exp = payload.get('exp')
            created_timestamp = exp - int(
                properties.JWT_EXPIRATION_DELTA.total_seconds())
            renewal_timestamp = created_timestamp + int(
                properties.JWT_TOKEN_RENEWAL_DELTA.total_seconds())
            now_timestamp = timegm(datetime.utcnow().utctimetuple())

            # If it has been less than JWT_TOKEN_RENEWAL_DELTA time since the
            # token was created then we will pass on created a renewed token
            # and just return the response unchanged.
            if now_timestamp < renewal_timestamp:
                logging.debug(
                    'JWT_TOKEN_RENEWAL_DELTA not exceeded: returning response unchanged.')
                return response

            # Get and check orig_iat
            orig_iat = payload.get('orig_iat')

            if orig_iat:
                # verify expiration
                expiration_timestamp = orig_iat + int(
                    properties.JWT_TOKEN_RENEWAL_LIMIT.total_seconds())
                if now_timestamp > expiration_timestamp:
                    # Token has passed renew time limit - just return existing
                    # response. We need to test this process because it is
                    # probably the case that the response has already been
                    # set to an unauthorized status
                    # now_timestamp > expiration_timestamp.
                    logging.debug(
                        'JWT token has expired: returning response unchanged.')
                    return response

            else:
                # orig_iat field is required - just return existing response
                logging.debug(
                    'JWT token orig_iat field not defined: returning response unchanged.')
                return response

            jwt_payload_handler = api_settings.JWT_PAYLOAD_HANDLER
            new_payload = jwt_payload_handler(user)
            new_payload['orig_iat'] = orig_iat
            if payload.get('impersonated'):
                new_payload['impersonated'] = True
                new_payload['impersonator'] = payload.get('impersonator')

            # Attach the renewed token to the response
            jwt_encode_handler = api_settings.JWT_ENCODE_HANDLER
            response['Refresh-Token'] = "JWT {0}".format(
                jwt_encode_handler(new_payload))

            logging.debug('JWT token has been renewed.')

            return response

        else:
            # No authenticated user - just return existing response
            logging.debug(
                'No JWT authenticated user: returning response unchanged.')
            return response


class AdminOnlySessionMiddleware(SessionMiddleware):
    """
    Only do the session stuff for admin urls.
    The frontend relies on auth tokens.
    """

    def process_request(self, request):
        if isAdminRequest(request):
            super(AdminOnlySessionMiddleware, self).process_request(request)
        else:
            return

    def process_response(self, request, response):
        if isAdminRequest(request):
            return super(AdminOnlySessionMiddleware, self).process_response(
                request, response)
        else:
            return response


class AdminOnlyAuthenticationMiddleware(AuthenticationMiddleware):
    """
    Only do the session authentication stuff for admin urls.
    The frontend relies on auth tokens so we clear the user.
    """

    def process_request(self, request):
        if isAdminRequest(request) and not hasattr(request, 'user'):
            super(AdminOnlyAuthenticationMiddleware, self).process_request(request)


class AdminOnlyCsrf(MiddlewareMixin):
    """
    Disable csrf for non-Admin requests, eg API
    """

    def process_request(self, request):
        if not isAdminRequest(request):
            setattr(request, '_dont_enforce_csrf_checks', True)


class LockdownMiddleware(BaseLockdownMiddleware):
    """
    LockdownMiddleware taken from the Django Lockdown package with the addition
    of password coming from request header: X-Lockdown
    """

    def process_request(self, request):
        if 'x-lockdown' not in request.headers:
            return None

        try:
            session = request.session
        except AttributeError:
            raise ImproperlyConfigured('django-lockdown requires the Django '
                                       'sessions framework')

        # Don't lock down if the URL matches an exception pattern.
        if self.url_exceptions:
            url_exceptions = compile_url_exceptions(self.url_exceptions)
        else:
            url_exceptions = compile_url_exceptions(lockdown_settings.URL_EXCEPTIONS)
        for pattern in url_exceptions:
            if pattern.search(request.path):
                return None

        # Don't lock down if outside of the lockdown dates.
        if self.until_date is None:
            until_date = lockdown_settings.UNTIL_DATE
        else:
            until_date = self.until_date
        if self.after_date is None:
            after_date = lockdown_settings.AFTER_DATE
        else:
            after_date = self.after_date
        if until_date or after_date:
            locked_date = False
            if until_date and datetime.datetime.now() < until_date:
                locked_date = True
            if after_date and datetime.datetime.now() > after_date:
                locked_date = True
            if not locked_date:
                return None

        passwords = (request.headers['x-lockdown'],)
        form_data = request.method == 'POST' and request.POST or None
        if self.form:
            form_class = self.form
        else:
            form_class = get_lockdown_form(lockdown_settings.FORM)
        form = form_class(passwords=passwords, data=form_data, **self.form_kwargs)

        authorized = False
        token = session.get(self.session_key)
        if hasattr(form, 'authenticate'):
            if form.authenticate(token):
                authorized = True
        elif token is True:
            authorized = True

        if authorized and self.logout_key and self.logout_key in request.GET:
            if self.session_key in session:
                del session[self.session_key]
            url = request.path
            querystring = request.GET.copy()
            del querystring[self.logout_key]
            if querystring:
                url = '%s?%s' % (url, querystring.urlencode())
            return self.redirect(request)

        # Don't lock down if the user is already authorized for previewing.
        if authorized:
            return None

        if form.is_valid():
            if hasattr(form, 'generate_token'):
                token = form.generate_token()
            else:
                token = True
            session[self.session_key] = token
            return self.redirect(request)

        page_data = {'until_date': until_date, 'after_date': after_date}
        if not hasattr(form, 'show_form') or form.show_form():
            page_data['form'] = form

        response = render(request, 'lockdown/form.html', page_data)
        response.status_code = 401
        return response


authorization_logger = logging.getLogger(__name__)


class LogAuthFailureMiddleWare(MiddlewareMixin):
    def process_request(self, request):
        # TODO: Handle this more cleanly. The exception is raised when using IE11.
        #       Possibly related to the following issue:
        #           https://github.com/encode/django-rest-framework/issues/2774
        try:
            request.body  # touch the body so that we have access to it in process_response
        except (RawPostDataException, RequestDataTooBig):
            pass

    def process_response(self, request, response):
        """ Log a message for each failed login attempt. """
        if (
            reverse('admin:login') == request.path and
            request.method == 'POST' and
            response.status_code not in (302, 429)
        ):
            error = 'Authorization failed: {username} {ip}'.format(
                ip=get_client_ip(request), username=request.POST.get('username')
            )
            authorization_logger.error(error)

        if (
            reverse('token-auth') == request.path and
            request.method == 'POST' and
            response.status_code not in (201, 429)
        ):
            try:
                data = json.loads(request.body)
            except ValueError:
                data = request.POST

            error = 'Authorization failed: {username} {ip}'.format(
                ip=get_client_ip(request), username=data.get('email')
            )
            authorization_logger.error(error)

        return response


class HijackOTPSessionMiddleware(MiddlewareMixin):
    def process_request(self, request):
        session = getattr(request, 'session', None)
        if session is None:
            return
        request._hijack_otp_device_id = session.get(
            HIJACK_OTP_DEVICE_SESSION_KEY
        ) or session.get(DEVICE_ID_SESSION_KEY)

    def process_response(self, request, response):
        session = getattr(request, 'session', None)
        device_id = getattr(request, '_hijack_otp_device_id', None)
        if session is None or not device_id:
            return response

        if session.get('hijack_history'):
            session[HIJACK_OTP_DEVICE_SESSION_KEY] = device_id
        else:
            session[DEVICE_ID_SESSION_KEY] = device_id
            session.pop(HIJACK_OTP_DEVICE_SESSION_KEY, None)
        return response


class OTPMiddleware(BaseOTPMiddleware):
    def _verify_user(self, request, user):
        """
        Sets OTP-related fields on an authenticated user.
        """
        user.otp_device = None

        if getattr(settings, 'DISABLE_TWO_FACTOR', False):
            user.is_verified = lambda: True
        else:
            user.is_verified = functools.partial(is_verified, user)

        if user.is_authenticated:
            if getattr(user, 'is_hijacked', False):
                return self._verify_hijacked_user(request, user)

            persistent_id = request.session.get(DEVICE_ID_SESSION_KEY)
            device = (
                self._device_from_persistent_id(persistent_id)
                if persistent_id
                else None
            )

            if (device is not None) and (device.user_id != user.pk):
                device = None

            if (device is None) and (DEVICE_ID_SESSION_KEY in request.session):
                del request.session[DEVICE_ID_SESSION_KEY]

            user.otp_device = device

        return user

    def _verify_hijacked_user(self, request, user):
        """
        A hijacked session is verified by the OTP device of the original hijacker.
        """
        persistent_id = request.session.get(
            HIJACK_OTP_DEVICE_SESSION_KEY
        ) or request.session.get(DEVICE_ID_SESSION_KEY)
        device = (
            self._device_from_persistent_id(persistent_id)
            if persistent_id
            else None
        )

        hijack_history = request.session.get('hijack_history') or []
        if (
            device is None
            or not device.confirmed
            or not hijack_history
            or str(device.user_id) != str(hijack_history[0])
        ):
            device = None

        user.otp_device = device
        return user


def get_view_class(view_func):
    """ The class behind a view function created with ``View.as_view()``, if any. """
    return getattr(view_func, 'cls', None) or getattr(view_func, 'view_class', None)


class ApiViewPermissionsMiddleware(MiddlewareMixin):
    """
    Refuse to serve any DRF api view that does not subclass one of ``allowed``.

    ``ViewPermissionsMixin`` adds the tenant open/closed check to every api view.
    A view that misses it would leak data on closed platforms, so fail closed
    instead. The other classes are views that are intentionally handled
    differently: SCIM, ActivityPub and WebFinger have their own authentication,
    and config, languages and JWT refresh need to work on closed platforms.
    """
    allowed = (
        ViewPermissionsMixin, SCIMViewMixin, ActivityPubView, WebFingerView,
        SettingsView, LanguageList, RefreshJSONWebTokenView,
    )

    def process_view(self, request, view_func, view_args, view_kwargs):
        view_class = get_view_class(view_func)

        if (
            view_class is None or
            not issubclass(view_class, APIView) or
            issubclass(view_class, self.allowed)
        ):
            return None

        raise ImproperlyConfigured(
            'API view {}.{} must be a subclass of one of: {}'.format(
                view_class.__module__, view_class.__qualname__,
                ', '.join(cls.__name__ for cls in self.allowed)
            )
        )
