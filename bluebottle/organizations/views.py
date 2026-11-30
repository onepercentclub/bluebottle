from rest_framework import response

from bluebottle.updates.permissions import IsStaffMember
from bluebottle.utils.permissions import (
    IsAuthenticated, IsOwnerOrReadOnly, OneOf, TenantConditionalOpenClose
)

from bluebottle.utils.views import (
    CreateAPIView, ListAPIView, JsonApiViewMixin, JsonApiElasticSearchPagination, RetrieveUpdateAPIView,
)

from bluebottle.bluebottle_drf2.renderers import ElasticSearchJSONAPIRenderer
from bluebottle.files.views import ImageContentView

from bluebottle.organizations.filters import OrganizationSearchFilter
from bluebottle.organizations.serializers import (
    OrganizationSerializer, OrganizationDetailSerializer,
    OrganizationPreviewSerializer, OrganizationImageSerializer, OrganizationLogoSerializer
)
from bluebottle.organizations.models import (
    Organization,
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
    queryset = Organization.objects.all()
    serializer_class = OrganizationSerializer
    permission_classes = (IsAuthenticated,)


class OrganizationDetail(JsonApiViewMixin, RetrieveUpdateAPIView):
    model = Organization
    queryset = Organization.objects.all()
    serializer_class = OrganizationDetailSerializer
    permission_classes = (
        TenantConditionalOpenClose,
        OneOf(IsOwnerOrReadOnly, IsStaffMember),
    )


class OrganizationImage(ImageContentView):
    queryset = Organization.objects
    field = 'image'
    allowed_sizes = OrganizationImageSerializer.sizes


class OrganizationLogo(ImageContentView):
    queryset = Organization.objects
    field = 'logo'
    allowed_sizes = OrganizationLogoSerializer.sizes
