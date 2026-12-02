from django.urls import path

from bluebottle.organizations.views import (
    OrganizationList, OrganizationPreviewList, OrganizationDetail,
    OrganizationContactList, OrganizationContactDetail,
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
        '/<int:pk>/logo',
        OrganizationLogo.as_view(),
        name='organization_logo'
    ),
    path(
        '/<int:pk>/image',
        OrganizationImage.as_view(),
        name='organization_image'
    ),
    path(
        '/<int:pk>',
        OrganizationDetail.as_view(),
        name='organization_detail'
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
    )
]
