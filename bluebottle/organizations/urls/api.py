from django.urls import path, re_path

from bluebottle.organizations.views import (
    OrganizationList, OrganizationPreviewList, OrganizationDetail,
    OrganizationImage, OrganizationLogo
)

urlpatterns = [
    path(
        '/search',
        OrganizationPreviewList.as_view(),
        name='organization-preview-list'
    ),
    path('', OrganizationList.as_view(), name='organization_list'),
    path(
        '/<int:pk>',
        OrganizationDetail.as_view(),
        name='organization_detail'
    ),
    re_path(
        r'^/(?P<pk>\d+)/image/(?P<size>\d+(x\d+)?)$',
        OrganizationImage.as_view(),
        name='organization-image'
    ),
    re_path(
        r'^/(?P<pk>\d+)/logo/(?P<size>\d+(x\d+)?)$',
        OrganizationLogo.as_view(),
        name='organization-logo'
    ),
]
