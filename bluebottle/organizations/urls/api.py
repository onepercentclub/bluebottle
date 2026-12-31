from django.urls import path, re_path

from bluebottle.organizations.views import (
    OrganizationList, OrganizationPreviewList, OrganizationDetail,
    OrganizationContactList, OrganizationContactDetail, OrganizationDashboard,
    OrganizationImage, OrganizationLogo, OrganizationMemberList, OrganizationMemberDetail
)

urlpatterns = [
    path(
        '/search',
        OrganizationPreviewList.as_view(),
        name='organization-preview-list'
    ),
    path('', OrganizationList.as_view(), name='organization_list'),
    path(
        '/members',
        OrganizationMemberList.as_view(),
        name='organization_member_list'
    ),
    path(
        '/members/<int:pk>',
        OrganizationMemberDetail.as_view(),
        name='organization_member_detail'
    ),
    path(
        '/contacts',
        OrganizationContactList.as_view(),
        name='organization_contact_list'
    ),
    path(
        '/contacts/<int:pk>',
        OrganizationContactDetail.as_view(),
        name='organization_contact_detail'
    ),
    path(
        '/<int:pk>',
        OrganizationDetail.as_view(),
        name='organization_detail'
    ),
    path(
        '/<int:pk>/dashboard',
        OrganizationDashboard.as_view(),
        name='organization_dashboard'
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
