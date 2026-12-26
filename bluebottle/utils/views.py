import json
import mimetypes
import os
import re
from io import BytesIO
from operator import attrgetter

from django.db.models.manager import Manager
import magic
import xlsxwriter

from django.contrib.admin.models import ADDITION, CHANGE, LogEntry
from django.contrib.admin.options import get_content_type_for_model
from django.core.paginator import Paginator
from django.core.signing import TimestampSigner, BadSignature
from django.db.models import Case, When, IntegerField
from django.http import Http404, HttpResponse, HttpResponseNotAllowed
from django.utils import translation
from django.utils.functional import cached_property
from django.views.generic import TemplateView
from django.views.generic.detail import DetailView
from django.views import View
from elasticsearch_dsl.utils import AttrList
from rest_framework import generics
from rest_framework.exceptions import APIException, ParseError
from rest_framework.pagination import PageNumberPagination
from rest_framework_json_api.exceptions import exception_handler
from rest_framework_json_api.pagination import JsonApiPageNumberPagination
from rest_framework_json_api.parsers import JSONParser
from rest_framework_json_api.views import AutoPrefetchMixin
from rest_framework_jwt.authentication import JSONWebTokenAuthentication

from bluebottle.activities.ical import ActivityIcal
from bluebottle.bluebottle_drf2.renderers import BluebottleJSONAPIRenderer
from bluebottle.clients import properties
from bluebottle.utils.admin import prep_field
from bluebottle.utils.fields import RichTextField
from bluebottle.utils.permissions import ResourcePermission, TenantConditionalOpenClose
from .models import Language
from .serializers import LanguageSerializer
from .utils import get_current_language

mime = magic.Magic(mime=True)


class LanguageList(generics.ListAPIView):
    serializer_class = LanguageSerializer
    queryset = Language.objects.all()

    def get_queryset(self):
        return Language.objects.order_by('language_name').all()


class ModelTranslationViewMixin():
    def get(self, request, *args, **kwargs):
        language = request.query_params.get('language', properties.LANGUAGE_CODE)
        translation.activate(language)
        return super(ModelTranslationViewMixin, self).get(request, *args, **kwargs)


class ViewPermissionsMixin():
    """ View mixin with permission checks added from the DRF APIView """
    @property
    def model(self):
        model_cls = None
        try:
            if hasattr(self, 'queryset'):
                model_cls = self.queryset.model
            elif hasattr(self, 'get_queryset'):
                model_cls = self.get_queryset().model
        except AttributeError:
            pass

        return model_cls

    open_on_closed_platform = False

    def get_permissions(self):
        permissions = super().get_permissions()
        if self.open_on_closed_platform or any(
            isinstance(permission, TenantConditionalOpenClose) for permission in permissions
        ):
            return permissions

        return [TenantConditionalOpenClose()] + permissions


class LoginWithView(TemplateView):

    template_name = 'utils/login_with.html'

    def get(self, request, *args, **kwargs):
        context = self.get_context_data(**kwargs)
        return self.render_to_response(context)


class GenericAPIView(ViewPermissionsMixin, generics.GenericAPIView):
    permission_classes = (ResourcePermission,)


class ListAPIView(ViewPermissionsMixin, generics.ListAPIView):
    permission_classes = (ResourcePermission,)


class UpdateAPIView(ViewPermissionsMixin, generics.UpdateAPIView):
    permission_classes = (ResourcePermission,)


class RetrieveAPIView(ViewPermissionsMixin, generics.RetrieveAPIView):
    permission_classes = (ResourcePermission,)


class RelatedPermissionMixin():
    related_permission_classes = {}

    def check_object_permissions(self, request, obj):
        self.check_related_object_permissions(request, obj)
        super(RelatedPermissionMixin, self).check_object_permissions(
            request, obj
        )

    def check_related_object_permissions(self, request, obj):
        """
        Check if the request should be permitted for a given related object.
        Raises an appropriate exception if the request is not permitted.
        """
        for related, permissions in list(self.related_permission_classes.items()):
            related_obj = attrgetter(related)(obj)
            for permission in permissions:
                if not permission().has_object_permission(request, None, related_obj):
                    self.permission_denied(
                        request, message=getattr(permission, 'message', None)
                    )


class LogUpdateMixin:
    def get_changed_fields(self, serializer):
        changed_fields = []

        for key, value in serializer.validated_data.items():
            if hasattr(serializer.instance, key):
                current_value = getattr(serializer.instance, key)
                if key in serializer.fields and isinstance(serializer.fields[key], RichTextField):
                    current_value = json.dumps({'html': current_value.html, 'delta': ''})

                if isinstance(current_value, Manager):
                    current_value = list(current_value.all())

                if current_value != value:
                    changed_fields.append(key)

        return changed_fields

    def perform_create(self, serializer, **kwargs):
        super().perform_create(serializer, **kwargs)
        if self.request.user.is_authenticated:
            LogEntry.objects.log_action(
                self.request.user.pk,
                get_content_type_for_model(serializer.Meta.model).pk,
                serializer.instance.pk,
                str(serializer.instance),
                ADDITION,
                json.dumps(
                    [{'added': {}}]
                )

            )

    def perform_update(self, serializer):
        changed_fields = self.get_changed_fields(serializer)
        if self.request.user.is_authenticated:
            LogEntry.objects.log_action(
                self.request.user.pk,
                get_content_type_for_model(serializer.Meta.model).pk,
                serializer.instance.pk,
                str(serializer.instance),
                CHANGE,
                json.dumps(
                    [{'changed': {'fields': changed_fields}}]
                )
            )

        super().perform_update(serializer)


class ListCreateAPIView(
    RelatedPermissionMixin, ViewPermissionsMixin, LogUpdateMixin,
    generics.ListCreateAPIView
):
    permission_classes = (ResourcePermission,)

    def perform_create(self, serializer, **kwargs):
        if hasattr(serializer.Meta, 'model'):
            data = dict(
                (key, value) for key, value in serializer.validated_data.items()
                if getattr(serializer.Meta.model, key, None)
            )
            self.check_object_permissions(
                self.request,
                serializer.Meta.model(**data)
            )

        super().perform_create(serializer)


class CreateAPIView(
    RelatedPermissionMixin, ViewPermissionsMixin, generics.CreateAPIView
):
    permission_classes = (ResourcePermission,)

    def perform_create(self, serializer):
        if hasattr(serializer.Meta, 'model'):
            data = dict(
                (key, value) for key, value in serializer.validated_data.items()
                if getattr(serializer.Meta.model, key, None)
            )
            self.check_object_permissions(
                self.request,
                serializer.Meta.model(**data)
            )

        super().perform_create(serializer)


class RetrieveUpdateAPIView(
    RelatedPermissionMixin, ViewPermissionsMixin, LogUpdateMixin,
    generics.RetrieveUpdateAPIView
):
    base_permission_classes = (ResourcePermission,)


class RetrieveUpdateDestroyAPIView(
    RelatedPermissionMixin, ViewPermissionsMixin, LogUpdateMixin,
    generics.RetrieveUpdateDestroyAPIView
):
    base_permission_classes = (ResourcePermission,)


class PrivateFileView(DetailView):
    """ Serve private files using X-sendfile header. """
    field = None  # Field on the model that is the actual file
    relation = None  # If the file is in a related object (e.g. Document)
    signer = TimestampSigner()
    max_age = 6 * 60 * 60  # 6 hours
    query_pk_and_slug = True

    def get_object(self):
        try:
            url = self.signer.unsign(self.request.GET['signature'], max_age=self.max_age)
        except (KeyError, BadSignature):
            raise Http404()

        if not url == self.request.path:
            raise Http404()

        return super(PrivateFileView, self).get_object()

    def get(self, request, *args, **kwargs):
        if self.relation:
            field = getattr(getattr(self.get_object(), self.relation), self.field)
        else:
            field = getattr(self.get_object(), self.field)

        filename = os.path.basename(field.name)
        content_type = mimetypes.guess_type(filename)[0]
        response = HttpResponse()
        response['X-Accel-Redirect'] = field.url
        response['Content-Type'] = content_type
        response['Content-Disposition'] = 'attachment; filename="{}"'.format(
            field.name
        )
        try:
            content_type = mime.from_file(field.path)
        except IOError:
            content_type = mimetypes.guess_type(filename)[0] or 'application/octet-stream'

        from django.conf import settings

        if settings.DEBUG:
            # Direct file serving in debug mode
            try:
                with field.open('rb') as f:
                    file_content = f.read()
            except IOError:
                raise Http404("File not found")

            response = HttpResponse(file_content, content_type=content_type)
        else:
            # Use X-Accel-Redirect in production
            response = HttpResponse()
            response['X-Accel-Redirect'] = field.url
            response['Content-Type'] = content_type

        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response


class OwnerListViewMixin(object):
    def get_queryset(self):
        qs = super(OwnerListViewMixin, self).get_queryset()

        model = super(OwnerListViewMixin, self).model
        permission = '{}.api_read_{}'.format(
            model._meta.app_label, model._meta.model_name
        )

        if not self.request.user.has_perm(permission):
            user = self.request.user if self.request.user.is_authenticated else None
            qs = qs.filter(**{self.owner_filter_field: user})

        return qs


class TranslatedApiViewMixin(object):
    def get_queryset(self):
        qs = super(TranslatedApiViewMixin, self).get_queryset().active_translations(
            get_current_language()
        ).distinct('id').order_by('id')
        ordering = qs.model._meta.ordering
        if ordering:
            qs = qs.order_by(*ordering)
        return qs


class ESDBPaginator(Paginator):
    @cached_property
    def count(self):
        """
        Returns the total number of objects, across all pages.
        """
        if isinstance(self.object_list, tuple):
            _, object_list = self.object_list
        else:
            object_list = self.object_list

        try:
            return object_list.count()
        except (AttributeError, TypeError):
            # AttributeError if object_list has no count() method.
            # TypeError if object_list.count() requires arguments
            # (i.e. is of type list).
            return len(object_list)

    def page(self, number):
        number = self.validate_number(number)
        bottom = (number - 1) * self.per_page
        top = bottom + self.per_page

        if top + self.orphans >= self.count:
            top = self.count

        if isinstance(self.object_list, tuple):
            queryset, search = self.object_list
            page = self._get_page(search[bottom:top], number, self)

            try:
                pks = [result.meta.id for result in search[bottom:top].execute()]
                queryset = queryset.filter(pk__in=pks)
            except ValueError:
                pks = search.to_queryset().values_list('id', flat=True)
                queryset = search.to_queryset()

            preserved_order = Case(
                *[When(pk=pk, then=pos) for pos, pk in enumerate(pks)],
                output_field=IntegerField()
            )
            page.object_list = queryset.annotate(search_order=preserved_order).order_by('search_order')
        else:
            page = self._get_page(self.object_list[bottom:top], number, self)

        return page


class ESPaginator(Paginator):
    @cached_property
    def count(self):
        """
        Returns the total number of objects, across all pages.
        """
        return self.result.hits.total.value

    def page(self, number):
        number = int(number)
        bottom = (number - 1) * self.per_page
        top = bottom + self.per_page

        try:
            self.result = self.object_list[1][bottom:top].execute()
        except Exception as e:
            # When index mappings drift (e.g. segments should be nested but isn't),
            # ES raises a 400 RequestError which would otherwise bubble up as 500.
            # Provide a clear hint to rebuild indices.
            msg = str(e)
            if 'nested object under path [segments] is not of nested type' in msg:
                raise APIException(
                    'Search index mapping is out of date (segments is not nested). '
                    'Rebuild the Elasticsearch indices for this tenant.'
                )
            raise

        page = self._get_page(self.result, number, self)
        # Some ES queries don't include aggregations/facets (e.g. plain sorted lists).
        page.facets = getattr(self.result, 'facets', {})

        return page


class JsonApiPagination(JsonApiPageNumberPagination):
    page_size = 8
    max_page_size = None
    django_paginator_class = ESDBPaginator


class JsonApiElasticSearchPagination(JsonApiPageNumberPagination):
    page_size = 8
    max_page_size = None
    django_paginator_class = ESPaginator

    def paginate_queryset(self, queryset, request, view=None):
        result = super().paginate_queryset(queryset, request, view)

        return result

    def get_paginated_response(self, data):
        result = super().get_paginated_response(data)

        facets = {}
        page_facets = getattr(self.page, 'facets', {})
        if hasattr(page_facets, 'to_dict'):
            raw_facets = page_facets.to_dict()
        elif isinstance(page_facets, dict):
            raw_facets = page_facets
        else:
            raw_facets = {}

        for filter, facet in raw_facets.items():
            facets[filter] = []

            for key, count, active in facet:
                if isinstance(key, (AttrList, list, tuple)):
                    facets[filter].append({
                        'name': key[0],
                        'id': key[1],
                        'count': count,
                        'active': active
                    })
                else:
                    facets[filter].append({
                        'id': key,
                        'count': count,
                        'active': active
                    })

        result.data['meta']['facets'] = facets

        return result


class JsonApiViewMixin(AutoPrefetchMixin):

    pagination_class = JsonApiPagination
    parser_classes = (JSONParser,)
    renderer_classes = (BluebottleJSONAPIRenderer,)

    authentication_classes = (JSONWebTokenAuthentication,)

    def initial(self, request, *args, **kwargs):
        """
        Disable including related resources on demand.
        """
        if 'include' in request.query_params:
            raise ParseError('The include parameter is not supported')
        super().initial(request, *args, **kwargs)

    def get_exception_handler(self):
        return exception_handler


class NoPagination(PageNumberPagination):
    page_size = 10000


class IcalView(PrivateFileView):
    max_age = 30 * 60  # half an hour

    def get(self, *args, **kwargs):
        instance = self.get_object()
        activity_ical = ActivityIcal(instance)

        response = HttpResponse(activity_ical.to_file(), content_type='text/calendar')
        response['Content-Disposition'] = 'attachment; filename="%s.ics"' % (
            instance.slug
        )

        return response


class ExportView(PrivateFileView):
    filename = 'exports'

    def get_fields(self):
        return self.fields

    def get_filename(self):
        return f'{self.filename} for {self.get_object()}.xlsx'

    def get_row(self, instance):
        return [prep_field(self.request, instance, field[0]) for field in self.get_fields()]

    def get_data(self):
        return [self.get_row(instance) for instance in self.get_instances()]

    def get_instances(self):
        raise NotImplementedError()

    def write_data(self, workbook):
        title = re.sub(r"[\[\]\\:*?/]", '', str(self.get_object())[:30])
        worksheet = workbook.add_worksheet(title)
        worksheet.set_column(0, 10, 30)
        worksheet.write_row(0, 0, [field[1] for field in self.get_fields()])

        for (index, row) in enumerate(self.get_data()):
            worksheet.write_row(index + 1, 0, row)

    def get(self, request, *args, **kwargs):
        output = BytesIO()

        workbook = xlsxwriter.Workbook(output, {'remove_timezone': True})
        self.write_data(workbook)
        workbook.close()

        output.seek(0)

        response = HttpResponse(output.read())

        response['Content-Disposition'] = f'attachment; filename="{self.get_filename()}"'
        response['Content-Type'] = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

        return response


class NoopView(View):
    def dispatch(self, *args, **kwargs):
        return HttpResponseNotAllowed([])
