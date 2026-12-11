from django.db.models import Count, OuterRef, Q, Subquery, Sum
from django.db.models.functions import Coalesce

from bluebottle.activities.models import Activity
from bluebottle.activities.permissions import (
    IsAdminPermission,
    RelatedActivityOwnerPermission,
)
from bluebottle.bb_accounts.permissions import IsAuthenticatedOrOpenPermission
from bluebottle.members.models import MemberPlatformSettings
from bluebottle.time_based.models import Team
from bluebottle.time_based.models import TeamMember
from bluebottle.time_based.permissions import TeamMemberPermission, InviteCodePermission
from bluebottle.time_based.serializers import TeamSerializer, TeamMemberTransitionSerializer
from bluebottle.time_based.serializers import TeamTransitionSerializer
from bluebottle.time_based.serializers.teams import TeamMemberSerializer
from bluebottle.time_based.views.mixins import (
    CreatePermissionMixin,
    FilterRelatedUserMixin,
)
from bluebottle.transitions.views import TransitionList
from bluebottle.utils.permissions import (
    OneOf,
    ResourceOwnerPermission,
    ResourcePermission, )
from bluebottle.utils.views import (
    CreateAPIView,
    JsonApiViewMixin,
    ListAPIView,
    RetrieveUpdateAPIView,
    ExportView,
)


def with_participant_count(queryset):
    active_members = TeamMember.objects.filter(
        team=OuterRef('pk'), status='active'
    ).order_by().values('team').annotate(count=Count('pk')).values('count')
    return queryset.annotate(
        annotated_participant_count=Coalesce(Subquery(active_members), 0)
    )


class TeamList(JsonApiViewMixin, CreateAPIView, CreatePermissionMixin):

    def get_queryset(self):
        queryset = (
            super()
            .get_queryset()
            .annotate(
                total_duration=Sum(
                    "contributions__timecontribution__value",
                    filter=Q(contributions__status__in=["succeeded", "new"]),
                )
            )
        )
        my = self.request.query_params.get("filter[my]")
        if my:
            if self.request.user.is_authenticated:
                queryset = queryset.filter(user=self.request.user)
            else:
                queryset = queryset.none()
        return with_participant_count(queryset).order_by('-created', 'pk')

    permission_classes = (OneOf(ResourcePermission, ResourceOwnerPermission),)
    queryset = Team.objects.prefetch_related("activity", "owner", "registration")
    serializer_class = TeamSerializer


class RelatedTeamList(JsonApiViewMixin, ListAPIView, FilterRelatedUserMixin):
    permission_classes = (OneOf(ResourcePermission, ResourceOwnerPermission),)

    def get_queryset(self):
        queryset = super().get_queryset()

        status = self.request.query_params.get("filter[status]")
        if status:
            queryset = queryset.filter(Team.status_filter(status.split(",")))
            queryset = queryset.order_by('slots__start')

        my = self.request.query_params.get("filter[my]")
        if my:
            if self.request.user.is_authenticated:
                queryset = queryset.filter(
                    team_members__user=self.request.user
                ).exclude(
                    user=self.request.user
                )
            else:
                queryset = queryset.none()

        owned = self.request.query_params.get("filter[owned]")
        if owned:
            if self.request.user.is_authenticated:
                queryset = queryset.filter(user=self.request.user)
            else:
                queryset = queryset.none()

        sort = self.request.GET.get("sort")
        if sort == "start":
            queryset = queryset.order_by("slots__start")
        if sort == "-start":
            queryset = queryset.order_by("-slots__start")

        return with_participant_count(
            queryset.filter(activity_id=self.kwargs["activity_id"])
        )

    queryset = Team.objects.prefetch_related("activity", "registration")
    serializer_class = TeamSerializer

    def get_serializer_context(self, **kwargs):
        context = super().get_serializer_context(**kwargs)
        context["display_member_names"] = (
            MemberPlatformSettings.load().display_member_names
        )

        activity = Activity.objects.get(pk=self.kwargs["activity_id"])
        context["owners"] = list(activity.owners)

        if (
            self.request.user
            and self.request.user.is_authenticated
            and (
                self.request.user in context["owners"]
                or self.request.user.is_staff
                or self.request.user.is_superuser
            )
        ):
            context["display_member_names"] = "full_name"

        return context


class RelatedTeamMembers(JsonApiViewMixin, ListAPIView, FilterRelatedUserMixin):
    permission_classes = [IsAuthenticatedOrOpenPermission]

    def get_queryset(self):
        queryset = super().get_queryset()

        return queryset.filter(**self.kwargs)

    queryset = TeamMember.objects.all()
    serializer_class = TeamMemberSerializer


class TeamDetail(JsonApiViewMixin, RetrieveUpdateAPIView):
    permission_classes = (
        OneOf(
            ResourcePermission,
            ResourceOwnerPermission,
            RelatedActivityOwnerPermission,
            IsAdminPermission,
        ),
    )
    queryset = Team.objects.prefetch_related("activity", "user")
    serializer_class = TeamSerializer

    def get_queryset(self):
        return with_participant_count(super().get_queryset())


class TeamTransitionList(TransitionList):
    serializer_class = TeamTransitionSerializer
    queryset = Team.objects.all()


class TeamMemberExportView(ExportView):
    filename = "team-members"

    model = Team

    def get_instances(self):
        return self.get_object().team_members.all()

    def get_fields(self):
        fields = (
            ("user__email", "Email"),
            ("user__full_name", "Name"),
            ("created", "Registration Date"),
            ("status", "Status"),
        )
        return fields


class TeamMemberList(
    JsonApiViewMixin, CreateAPIView, CreatePermissionMixin
):
    permission_classes = (InviteCodePermission, )
    queryset = TeamMember.objects.prefetch_related("team", "user", "participants")
    serializer_class = TeamMemberSerializer


class TeamMemberDetail(JsonApiViewMixin, RetrieveUpdateAPIView):
    queryset = TeamMember.objects.prefetch_related("team",)
    serializer_class = TeamMemberSerializer
    permission_classes = (
        OneOf(ResourcePermission, ResourceOwnerPermission, TeamMemberPermission),
    )


class TeamMemberTransitionList(TransitionList):
    serializer_class = TeamMemberTransitionSerializer
    queryset = TeamMember.objects.all()
