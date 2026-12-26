from django.core.exceptions import ImproperlyConfigured
from django.http import HttpResponse
from django.test.client import RequestFactory
from django.urls import get_resolver, URLPattern, URLResolver
from django.views import View
from rest_framework import generics
from rest_framework.views import APIView

from bluebottle.auth.middleware import (
    ApiViewPermissionsMiddleware, LockdownMiddleware, get_view_class
)
from bluebottle.utils.views import ListAPIView, ViewPermissionsMixin
from bluebottle.test.utils import BluebottleTestCase


class LockdownTestCase(BluebottleTestCase):
    def setUp(self):
        super(LockdownTestCase, self).setUp()

    def test_lockdown_page(self):
        mw = LockdownMiddleware()
        rf = RequestFactory()
        request = rf.get('/')
        request.LANGUAGE_CODE = 'en'
        request.META = {'HTTP_X_LOCKDOWN': 'sssht'}
        # Mock a session
        request.session = type("MockSession", (object, ), {"get": lambda self, prop: "bla"})()
        response = mw.process_request(request)
        self.assertEqual(response.status_code, 401)
        self.assertTrue('<style>' in response.content.decode())


class PlainApiView(generics.ListAPIView):
    pass


class MixinApiView(ListAPIView):
    pass


class PlainDjangoView(View):
    pass


class ApiViewPermissionsMiddlewareTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.middleware = ApiViewPermissionsMiddleware(lambda request: HttpResponse())
        self.request = RequestFactory().get('/')

    def process(self, view_class):
        return self.middleware.process_view(self.request, view_class.as_view(), (), {})

    def test_view_with_mixin(self):
        self.assertIsNone(self.process(MixinApiView))

    def test_view_without_mixin(self):
        with self.assertRaisesMessage(ImproperlyConfigured, 'PlainApiView'):
            self.process(PlainApiView)

    def test_non_api_view(self):
        self.assertIsNone(self.process(PlainDjangoView))

    def test_function_view(self):
        self.assertIsNone(
            self.middleware.process_view(self.request, lambda request: None, (), {})
        )

    def test_all_routed_api_views(self):
        """ Every api view in the url conf subclasses one of the allowed classes """
        def walk(patterns):
            for pattern in patterns:
                if isinstance(pattern, URLResolver):
                    yield from walk(pattern.url_patterns)
                elif isinstance(pattern, URLPattern):
                    yield pattern.callback

        for callback in walk(get_resolver().url_patterns):
            view_class = get_view_class(callback)
            if view_class and issubclass(view_class, APIView) and not issubclass(
                view_class, ViewPermissionsMixin
            ):
                with self.subTest(view=view_class.__qualname__):
                    self.assertIsNone(
                        self.middleware.process_view(self.request, callback, (), {})
                    )
