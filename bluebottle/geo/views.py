from rest_framework_json_api.views import AutoPrefetchMixin

from bluebottle.bb_accounts.permissions import IsAuthenticatedOrOpenPermission
from bluebottle.geo.models import Location, Country, Geolocation, Place
from bluebottle.geo.permissions import IsConnectedToProfile
from bluebottle.geo.serializers import (
    GeolocationSerializer, OfficeSerializer, OfficeListSerializer,
    InitiativeCountrySerializer, PlaceSerializer
)
from bluebottle.utils.permissions import TenantConditionalOpenClose
from bluebottle.utils.views import (
    ListAPIView, RetrieveAPIView, CreateAPIView, RetrieveUpdateAPIView, JsonApiViewMixin
)


class OfficeList(JsonApiViewMixin, ListAPIView):
    serializer_class = OfficeListSerializer
    queryset = Location.objects.all()

    pagination_class = None
    permission_classes = [
        IsAuthenticatedOrOpenPermission
    ]


class OfficeDetail(JsonApiViewMixin, RetrieveAPIView):
    serializer_class = OfficeSerializer
    queryset = Location.objects.all()
    permission_classes = [
        IsAuthenticatedOrOpenPermission
    ]


class GeolocationList(JsonApiViewMixin, AutoPrefetchMixin, CreateAPIView):
    queryset = Geolocation.objects.all()
    serializer_class = GeolocationSerializer
    permission_classes = [
        TenantConditionalOpenClose
    ]

    prefetch_for_includes = {
        'country': ['country'],
    }


class PlaceList(JsonApiViewMixin, CreateAPIView):
    queryset = Place.objects.all()

    serializer_class = PlaceSerializer
    permission_classes = [
        IsAuthenticatedOrOpenPermission
    ]

    def perform_create(self, serializer):
        mapbox_id = serializer.validated_data.get('mapbox_id')
        if mapbox_id:
            serializer.instance = Place.objects.filter(
                mapbox_id=mapbox_id
            ).order_by('pk').first()

        return super().perform_create(serializer)


class PlaceDetail(JsonApiViewMixin, RetrieveUpdateAPIView):
    queryset = Place.objects.all()
    permission_classes = [
        IsAuthenticatedOrOpenPermission,
        IsConnectedToProfile
    ]
    serializer_class = PlaceSerializer


class CountryList(JsonApiViewMixin, ListAPIView):
    queryset = Country.objects.all()
    serializer_class = InitiativeCountrySerializer
    permission_classes = [
        TenantConditionalOpenClose
    ]
    pagination_class = None
