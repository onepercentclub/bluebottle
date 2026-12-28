from bluebottle.bluebottle_drf2.renderers import BluebottleJSONAPIRenderer
from bluebottle.bluebottle_drf2.renderers import ElasticSearchJSONAPIRenderer
from bluebottle.files.views import ImageContentView
from bluebottle.organizations.filters import OrganizationSearchFilter
from bluebottle.organizations.models import (
    Organization, OrganizationContact
)
from bluebottle.organizations.models import (
    OrganizationMember
)
from bluebottle.organizations.permissions import (
    IsOrganizationManagerOrStaff, IsOrganizationMemberOrStaff
)
from bluebottle.organizations.serializers import (
    OrganizationImageSerializer, OrganizationLogoSerializer, OrganizationMemberCreateSerializer,
    OrganizationMemberSerializer,
    OrganizationPreviewSerializer
)
from bluebottle.organizations.serializers import (
    OrganizationSerializer, OrganizationDetailSerializer, OrganizationContactSerializer
)
from bluebottle.organizations.utils import get_dashboard
from bluebottle.updates.permissions import IsStaffMember
from bluebottle.utils.permissions import (
    OneOf, IsAuthenticated, IsOwnerOrReadOnly, IsOwner, TenantConditionalOpenClose
)
from bluebottle.utils.views import CreateAPIView, RetrieveUpdateAPIView
from bluebottle.utils.views import (
    ListAPIView, JsonApiViewMixin, JsonApiElasticSearchPagination, )
from rest_framework import filters
from rest_framework import generics
from rest_framework import response
from rest_framework.exceptions import ValidationError
from rest_framework.renderers import JSONRenderer
from rest_framework_json_api.pagination import JsonApiPageNumberPagination
from rest_framework_json_api.parsers import JSONParser
from rest_framework_json_api.views import AutoPrefetchMixin
from rest_framework_jwt.authentication import JSONWebTokenAuthentication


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


class OrganizationPreviewList(JsonApiViewMixin, ListAPIView):
    serializer_class = OrganizationPreviewSerializer
    model = Organization
    pagination_class = JsonApiElasticSearchPagination
    renderer_classes = (ElasticSearchJSONAPIRenderer,)

    def list(self, request, *args, **kwargs):
        result = self.filter_queryset(None)

        page = self.paginate_queryset(result)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(result, many=True)
        return response.Response(serializer.data)

    filter_backends = (
        OrganizationSearchFilter,
    )

    permission_classes = (
        TenantConditionalOpenClose,
        OneOf(IsOwnerOrReadOnly, IsStaffMember),
    )


class OrganizationList(JsonApiViewMixin, CreateAPIView):
    model = Organization
    queryset = Organization.objects.filter(archived=False)
    serializer_class = OrganizationSerializer
    permission_classes = (IsAuthenticated,)


class OrganizationDetail(JsonApiViewMixin, RetrieveUpdateAPIView):
    model = Organization
    queryset = Organization.objects.all()
    serializer_class = OrganizationDetailSerializer
    permission_classes = (
        TenantConditionalOpenClose,
        OneOf(IsOwnerOrReadOnly, IsOrganizationMemberOrStaff),
    )


class OrganizationDashboard(generics.RetrieveAPIView):
    model = Organization
    queryset = Organization.objects.all()
    renderer_classes = (JSONRenderer,)
    authentication_classes = (JSONWebTokenAuthentication,)
    permission_classes = (IsAuthenticated, IsOrganizationMemberOrStaff)

    def retrieve(self, request, *args, **kwargs):
        return response.Response(get_dashboard(self.get_object()))


class OrganizationImage(ImageContentView):
    queryset = Organization.objects
    field = 'image'
    allowed_sizes = OrganizationImageSerializer.sizes


class OrganizationLogo(ImageContentView):
    queryset = Organization.objects
    field = 'logo'
    allowed_sizes = OrganizationLogoSerializer.sizes
    use_cropbox = False


class OrganizationMemberList(JsonApiViewMixin, generics.CreateAPIView):
    model = OrganizationMember
    queryset = OrganizationMember.objects.all()
    serializer_class = OrganizationMemberCreateSerializer
    permission_classes = (IsAuthenticated,)


class OrganizationMemberDetail(JsonApiViewMixin, generics.DestroyAPIView):
    model = OrganizationMember
    queryset = OrganizationMember.objects.all()
    serializer_class = OrganizationMemberSerializer
    permission_classes = (IsAuthenticated, IsOrganizationManagerOrStaff)

    def perform_destroy(self, instance):
        is_last_manager = (
            instance.role == OrganizationMember.Roles.manager and
            not instance.organization.members.filter(
                role=OrganizationMember.Roles.manager
            ).exclude(pk=instance.pk).exists()
        )
        if is_last_manager:
            raise ValidationError('The last manager of an organisation cannot be removed.')
        instance.delete()
