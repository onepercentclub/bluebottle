from django.urls import path

from bluebottle.activity_pub.views import (
    AcceptFollower, FollowerList, FollowingList, OrganizationImpactMeasurementList
)

urlpatterns = [
    path(
        'organizations/<int:organization_id>/following',
        FollowingList.as_view(),
        name='organization-following-list'
    ),
    path(
        'organizations/<int:organization_id>/followers',
        FollowerList.as_view(),
        name='organization-follower-list'
    ),
    path(
        'organizations/<int:organization_id>/followers/accept',
        AcceptFollower.as_view(),
        name='organization-follower-accept'
    ),
    path(
        'organizations/<int:organization_id>/impact-measurements',
        OrganizationImpactMeasurementList.as_view(),
        name='organization-impact-measurement-list'
    ),
]
