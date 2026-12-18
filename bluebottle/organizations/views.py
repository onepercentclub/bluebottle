from rest_framework import filters

from bluebottle.utils.permissions import (
    IsAuthenticated, IsOwnerOrReadOnly, IsOwner, TenantConditionalOpenClose
)

from rest_framework_json_api.pagination import JsonApiPageNumberPagination
from rest_framework_json_api.parsers import JSONParser
from rest_framework_json_api.views import AutoPrefetchMixin

from rest_framework_jwt.authentication import JSONWebTokenAuthentication


from bluebottle.bluebottle_drf2.renderers import BluebottleJSONAPIRenderer
from bluebottle.utils.views import CreateAPIView, ListCreateAPIView, RetrieveUpdateAPIView

from bluebottle.organizations.serializers import (
    OrganizationSerializer, OrganizationDetailSerializer, OrganizationContactSerializer
)
from bluebottle.organizations.models import (
    Organization, OrganizationContact
)


class OrganizationPagination(JsonApiPageNumberPagination):
    page_size = 8


class OrganizationContactList(AutoPrefetchMixin, CreateAPIView):
    queryset = OrganizationContact.objects.all()
    serializer_class = OrganizationContactSerializer
    permission_classes = (IsAuthenticated, )
    filter_backends = (filters.SearchFilter,)
    search_fields = ['name']
    renderer_classes = (BluebottleJSONAPIRenderer, )
    parser_classes = (JSONParser, )
    authentication_classes = (
        JSONWebTokenAuthentication,
    )


class OrganizationContactDetail(AutoPrefetchMixin, RetrieveUpdateAPIView):
    queryset = OrganizationContact.objects.all()
    serializer_class = OrganizationContactSerializer

    renderer_classes = (BluebottleJSONAPIRenderer, )
    parser_classes = (JSONParser, )
    permission_classes = (IsAuthenticated, IsOwner)
    authentication_classes = (
        JSONWebTokenAuthentication,
    )


class OrganizationSearchFilter(filters.SearchFilter):
    search_param = "filter[search]"


class OrganizationList(AutoPrefetchMixin, ListCreateAPIView):
    model = Organization
    queryset = Organization.objects.all()
    serializer_class = OrganizationSerializer
    pagination_class = OrganizationPagination

    filter_backends = (OrganizationSearchFilter, )

    search_fields = ['name']

    permission_classes = (IsAuthenticated,)
    renderer_classes = (BluebottleJSONAPIRenderer, )
    parser_classes = (JSONParser, )

    authentication_classes = (
        JSONWebTokenAuthentication,
    )

    prefetch_for_includes = {
        'owner': ['owner'],
    }


class OrganizationDetail(AutoPrefetchMixin, RetrieveUpdateAPIView):
    model = Organization
    queryset = Organization.objects.all()
    serializer_class = OrganizationDetailSerializer
    permission_classes = (
        TenantConditionalOpenClose,
        IsOwnerOrReadOnly,
    )
    renderer_classes = (BluebottleJSONAPIRenderer, )
    parser_classes = (JSONParser, )
    authentication_classes = (
        JSONWebTokenAuthentication,
    )
