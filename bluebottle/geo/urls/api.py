from django.urls import path
from django.urls import re_path

from bluebottle.geo.views import (
    GeolocationList, OfficeList, OfficeDetail,
    PlaceList, PlaceDetail, CountryList
)

urlpatterns = [
    path(
        'offices/',
        OfficeList.as_view(),
        name='office-list'
    ),
    path(
        'offices/<int:pk>',
        OfficeDetail.as_view(),
        name='office-detail'
    ),

    path(
        'geolocations',
        GeolocationList.as_view(),
        name='geolocation-list'
    ),

    re_path(
        r'^places(/)?$',
        PlaceList.as_view(),
        name='place-list'
    ),

    path(
        'places/<int:pk>',
        PlaceDetail.as_view(),
        name='place-detail'
    ),

    path(
        'countries-list/',
        CountryList.as_view(),
        name='country-list'
    ),
]
