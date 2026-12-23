from datetime import datetime, time

import dateutil
from django.core.validators import MinValueValidator
from django.db.models import Count, Sum
from django.db.models.functions import Trunc
from django.utils.timezone import now, get_current_timezone
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework_json_api.relations import (
    ResourceRelatedField,
    HyperlinkedRelatedField,
    SerializerMethodResourceRelatedField,
)
from rest_framework_json_api.serializers import ModelSerializer

from bluebottle.activities.models import Activity, Organizer
from bluebottle.activities.utils import (
    BaseActivitySerializer
)
from bluebottle.bluebottle_drf2.serializers import PrivateFileSerializer
from bluebottle.fsm.serializers import TransitionSerializer
from bluebottle.geo.serializers import activity_geolocation_display
from bluebottle.time_based.models import (
    DeadlineActivity,
    DeadlineParticipant,
    PeriodicActivity,
    ScheduleActivity,
    DateParticipant,
    DateActivity,
    RegisteredDateActivity,
    Interest,
    TeamMember,
)
from bluebottle.time_based.states.teams import TeamStateMachine
from bluebottle.time_based.permissions import (
    CanExportParticipantsPermission,
    is_activity_manager,
)
from bluebottle.time_based.serializers.interest_link_field import (
    InterestLinkField,
    remove_interests_field_for_non_managers,
)
from bluebottle.time_based.serializers.interest_validators import (
    PARTICIPATING_DATE_PARTICIPANT_STATUSES,
    PARTICIPATING_DATE_REGISTRATION_STATUSES,
    PARTICIPATING_DEADLINE_PARTICIPANT_STATUSES,
    PARTICIPATING_PERIODIC_REGISTRATION_STATUSES,
    PARTICIPATING_REGISTERED_DATE_PARTICIPANT_STATUSES,
    PARTICIPATING_SCHEDULE_PARTICIPANT_STATUSES,
)
from bluebottle.utils.fields import RichTextField
from bluebottle.utils.serializers import ResourcePermissionField


class TimeBasedBaseSerializer(BaseActivitySerializer):
    review = serializers.BooleanField()
    registration_status = serializers.SerializerMethodField()
    my_interest = SerializerMethodResourceRelatedField(
        model=Interest,
        read_only=True,
        source='get_my_interest'
    )

    def get_registration_status(self, instance):
        return dict(
            (item["status"], item["count"])
            for item in instance.registrations.values("status").annotate(
                count=Count("pk")
            )
        )

    def get_my_interest(self, instance):
        user = self.context['request'].user
        if not user.is_authenticated:
            return None
        if hasattr(instance, '_my_interests'):
            return instance._my_interests[0] if instance._my_interests else None
        return instance.interests.filter(user=user, slot__isnull=True).first()

    def __init__(self, instance=None, *args, **kwargs):
        super().__init__(instance, *args, **kwargs)

        self.fields['permissions'] = ResourcePermissionField(self.detail_view_name, view_args=('pk',))

        self.fields['participants_export_url'] = PrivateFileSerializer(
            self.export_view_name,
            url_args=('pk',),
            filename='participant.csv',
            permission=CanExportParticipantsPermission,
            read_only=True
        )

        remove_interests_field_for_non_managers(self, instance)

    class Meta(BaseActivitySerializer.Meta):
        fields = BaseActivitySerializer.Meta.fields + (
            'capacity',
            'registration_deadline',
            'expertise',
            'review',
            'registration_flow',
            'review_link',
            'review_title',
            'review_description',
            'review_document_enabled',
            'contributors',
            'registration_flow',
            'permissions',
            'registrations',
            'hour_registration_data'
        )
        meta_fields = BaseActivitySerializer.Meta.meta_fields + ("registration_status",)

    class JSONAPIMeta(BaseActivitySerializer.JSONAPIMeta):
        included_resources = BaseActivitySerializer.JSONAPIMeta.included_resources + [
            'expertise',
        ]

    included_serializers = dict(
        BaseActivitySerializer.included_serializers.serializers,
        **{
            'expertise': 'bluebottle.time_based.serializers.SkillSerializer',
        }
    )


class StartDateValidator():
    requires_context = True

    def __call__(self, value, serializer):
        parent = serializer.parent
        try:
            end = dateutil.parser.parse(parent.initial_data['deadline']).date()
        except (KeyError, TypeError):
            try:
                end = parent.instance.deadline
            except AttributeError:
                return

        if value and end and value > end:
            raise ValidationError('The activity should start before the deadline')


class PeriodActivitySerializer(ModelSerializer):
    activity_type = serializers.SerializerMethodField()

    def get_activity_type(self, instance):
        return instance.JSONAPIMeta.resource_name

    class Meta:
        model = Activity
        fields = (
            'activity_type',
            'slug'
        )
        resource_name = 'activities/time-based/periods'


class RelatedLinkFieldByStatus(HyperlinkedRelatedField):
    model = DeadlineParticipant

    def __init__(self, include_my=True, participating_statuses=None, *args, **kwargs):
        self.statuses = kwargs.pop("statuses") or {}
        self.related_link_team_view_name = kwargs.pop(
            "related_link_team_view_name",
            None
        )
        self.include_my = include_my
        self.participating_statuses = participating_statuses or []
        super().__init__(*args, **kwargs)

    def filter_my(self, queryset):
        return queryset.filter(
            user=self.context['request'].user
        )

    def count_by_status(self, queryset):
        status_filter = getattr(queryset.model, 'status_filter', None)
        if status_filter:
            return {
                name: queryset.filter(status_filter(statuses)).count()
                for name, statuses in self.statuses.items()
            }

        all_statuses = list(
            dict.fromkeys(s for group in self.statuses.values() for s in group)
        )
        count_by_status = {
            row['status']: row['_c']
            for row in queryset.filter(status__in=all_statuses)
            .values('status')
            .annotate(_c=Count('pk', distinct=True))
        } if all_statuses else {}

        return {
            name: sum(count_by_status.get(s, 0) for s in statuses)
            for name, statuses in self.statuses.items()
        }

    def get_links(self, obj=None, lookup_field="pk"):
        return_data = super().get_links(obj, lookup_field)
        queryset = getattr(
            obj, self.source or self.field_name or self.parent.field_name
        )

        if self.related_link_team_view_name and getattr(obj, 'team_activity', None) == 'teams':
            url = self.reverse(
                self.related_link_team_view_name, args=(getattr(obj, lookup_field),)
            )
        else:
            url = self.reverse(
                self.related_link_view_name, args=(getattr(obj, lookup_field),)
            )

        for name, count in self.count_by_status(queryset).items():
            return_data[name] = {
                "href": f'{url}?filter[status]={",".join(self.statuses[name])}',
                "meta": {"count": count},
            }

        if self.include_my:
            if self.context['request'].user.is_authenticated:
                return_data['my'] = {
                    'href': url + '?filter[my]=true',
                    'meta': {
                        'count': self.filter_my(queryset).count()
                    }
                }
            else:
                return_data['my'] = {
                    'href': url + '?filter[my]=true',
                    'meta': {
                        'count': 0
                    }

                }

        if self.participating_statuses:
            statuses_param = ','.join(self.participating_statuses)
            participating_href = (
                f'{url}?filter[my]=true&filter[status]={statuses_param}'
            )
            if self.context['request'].user.is_authenticated:
                participating_count = self.filter_my(queryset).filter(
                    status__in=self.participating_statuses
                ).count()
            else:
                participating_count = 0

            return_data['participating'] = {
                'href': participating_href,
                'meta': {
                    'count': participating_count
                }
            }

        return_data['related'] = url

        return return_data


class DeadlineActivitySerializer(TimeBasedBaseSerializer):
    detail_view_name = 'deadline-detail'
    export_view_name = 'deadline-participant-export'

    start = serializers.DateField(validators=[StartDateValidator()], allow_null=True)
    deadline = serializers.DateField(allow_null=True)
    is_online = serializers.BooleanField()

    contributors = RelatedLinkFieldByStatus(
        read_only=True,
        source="participants",
        related_link_view_name="deadline-participants",
        related_link_url_kwarg="activity_id",
        statuses={
            "active": ["accepted", "succeeded"],
            "failed": ["rejected", "withdrawn", "removed"],
        },
        participating_statuses=PARTICIPATING_DEADLINE_PARTICIPANT_STATUSES,
    )
    registrations = RelatedLinkFieldByStatus(
        read_only=True,
        related_link_view_name="related-deadline-registrations",
        related_link_url_kwarg="activity_id",
        statuses={"new": ["new"], "accepted": ["accepted"], "rejected": ["rejected"]},
    )
    interests = InterestLinkField(
        read_only=True,
        related_link_view_name='deadline-interests',
        related_link_url_kwarg='activity_id',
    )

    class Meta(TimeBasedBaseSerializer.Meta):
        model = DeadlineActivity
        fields = TimeBasedBaseSerializer.Meta.fields + (
            'start',
            'deadline',
            'duration',
            'is_online',
            'location',
            'location_hint',
            'my_interest',
            'interests',
        )

    class JSONAPIMeta(TimeBasedBaseSerializer.JSONAPIMeta):
        resource_name = 'activities/time-based/deadlines'
        included_resources = TimeBasedBaseSerializer.JSONAPIMeta.included_resources + [
            'location',
            'my_interest',
        ]

    included_serializers = dict(
        TimeBasedBaseSerializer.included_serializers.serializers,
        **{
            'location': 'bluebottle.geo.serializers.GeolocationSerializer',
            'my_interest': 'bluebottle.time_based.serializers.interests.InterestSerializer',
        }
    )


class RegisteredDateActivitySerializer(TimeBasedBaseSerializer):
    detail_view_name = 'registered-date-detail'
    export_view_name = 'registered-date-participant-export'
    description = RichTextField(allow_blank=True)

    start = serializers.DateTimeField(allow_null=True)

    contributors = RelatedLinkFieldByStatus(
        read_only=True,
        source="participants",
        related_link_view_name="registered-date-participants",
        related_link_url_kwarg="activity_id",
        statuses={
            "active": ["succeeded", "accepted", "new"],
            "failed": ["rejected", "withdrawn", "removed"],
        },
        participating_statuses=PARTICIPATING_REGISTERED_DATE_PARTICIPANT_STATUSES,
    )

    class Meta(TimeBasedBaseSerializer.Meta):
        model = RegisteredDateActivity
        fields = TimeBasedBaseSerializer.Meta.fields + (
            'start',
            'end',
            'duration',
        )

    class JSONAPIMeta(TimeBasedBaseSerializer.JSONAPIMeta):
        resource_name = 'activities/time-based/registered-dates'

    included_serializers = dict(
        TimeBasedBaseSerializer.included_serializers.serializers,
    )


class RelatedTeamsLinkField(RelatedLinkFieldByStatus):
    def get_links(self, obj=None, lookup_field="pk"):
        links = super().get_links(obj, lookup_field)

        url = self.reverse(
            self.related_link_view_name, args=(getattr(obj, lookup_field),)
        )

        if self.context['request'].user.is_authenticated:
            queryset = getattr(
                obj, self.source or self.field_name or self.parent.field_name
            )
            links['owned'] = {
                "href": f'{url}?filter[owned]=true',
                "meta": {
                    "count": queryset.filter(
                        user=self.context['request'].user
                    ).count()
                },
            }

            links['my'] = {
                "href": f'{url}?filter[my]=true',
                "meta": {
                    "count": queryset.filter(
                        team_members__user=self.context['request'].user
                    ).count()
                },
            }
        else:
            links['owned'] = {
                "href": f'{url}?filter[owned]=true',
                "meta": {
                    "count": 0
                },
            }

            links['my'] = {
                "href": f'{url}?filter[my]=true',
                "meta": {
                    "count": 0
                },
            }

        return links


class ScheduleActivitySerializer(TimeBasedBaseSerializer):
    detail_view_name = 'schedule-detail'

    start = serializers.DateField(validators=[StartDateValidator()], allow_null=True)
    deadline = serializers.DateField(allow_null=True)
    is_online = serializers.BooleanField()

    contributors = RelatedLinkFieldByStatus(
        read_only=True,
        source="participants",
        related_link_view_name="schedule-participants",
        related_link_team_view_name="team-schedule-participants",
        related_link_url_kwarg="activity_id",
        statuses={
            "unscheduled": ["accepted"],
            "active": ["scheduled", "succeeded"],
            "scheduled": ["scheduled"],
            "succeeded": ["succeeded"],
            "failed": ["rejected", "withdrawn", "removed", "cancelled"],
        },
        participating_statuses=PARTICIPATING_SCHEDULE_PARTICIPANT_STATUSES,
    )

    teams = RelatedTeamsLinkField(
        read_only=True,
        include_my=True,
        related_link_view_name="related-teams",
        related_link_url_kwarg="activity_id",
        statuses={
            "unscheduled": ["accepted"],
            "active": ["scheduled", "succeeded"],
            "scheduled": ["scheduled"],
            "succeeded": ["succeeded"],
            "failed": ["rejected", "withdrawn", "removed", "cancelled"],
        },
    )

    registrations = RelatedLinkFieldByStatus(
        read_only=True,
        related_link_view_name="related-schedule-registrations",
        related_link_team_view_name="related-team-schedule-registrations",
        related_link_url_kwarg="activity_id",
        statuses={"new": ["new"], "accepted": ["accepted"], "rejected": ["rejected"]},
    )
    interests = InterestLinkField(
        read_only=True,
        related_link_view_name='schedule-interests',
        related_link_url_kwarg='activity_id',
    )

    largest_team_size = serializers.SerializerMethodField()

    def _is_detail_of(self, obj):
        view = self.context.get('view')
        return (
            getattr(view, 'serializer_class', None) is type(self)
            and str(getattr(view, 'kwargs', {}).get('pk')) == str(obj.pk)
        )

    def get_largest_team_size(self, obj):
        if (
            obj.team_activity != 'teams'
            or not self._is_detail_of(obj)
            or not is_activity_manager(self.context['request'].user, obj)
        ):
            return None
        lockable_statuses = [
            TeamStateMachine.accepted.value,
            TeamStateMachine.scheduled.value,
            TeamStateMachine.full.value,
        ]
        largest = TeamMember.objects.filter(
            status='active',
            team__activity=obj,
            team__participant_limit__isnull=True,
            team__status__in=lockable_statuses,
        ).values('team').annotate(size=Count('pk')).order_by('-size').values_list('size', flat=True).first()
        return largest or 0

    teams_with_own_participant_limit = serializers.SerializerMethodField()

    def get_teams_with_own_participant_limit(self, obj):
        return obj.teams.filter(
            participant_limit__isnull=False
        ).exclude(
            status__in=['rejected', 'withdrawn', 'cancelled', 'removed']
        ).count()

    def validate_team_participant_limit(self, value):
        if value is not None:
            MinValueValidator(0)(value)
        return value

    @property
    def export_view_name(self):
        if self.instance and self.instance.team_activity == "teams":
            return "team-schedule-participant-export"
        else:
            return "schedule-participant-export"

    class Meta(TimeBasedBaseSerializer.Meta):
        model = ScheduleActivity
        fields = TimeBasedBaseSerializer.Meta.fields + (
            "start",
            "deadline",
            "duration",
            "is_online",
            "location",
            "location_hint",
            "team_activity",
            "team_participant_limit",
            "largest_team_size",
            "teams_with_own_participant_limit",
            "teams",
            "my_interest",
            "interests",
        )

    class JSONAPIMeta(TimeBasedBaseSerializer.JSONAPIMeta):
        resource_name = 'activities/time-based/schedules'
        included_resources = TimeBasedBaseSerializer.JSONAPIMeta.included_resources + [
            'location',
            'my_interest',
        ]

    included_serializers = dict(
        TimeBasedBaseSerializer.included_serializers.serializers,
        **{
            'location': 'bluebottle.geo.serializers.GeolocationSerializer',
            'my_interest': 'bluebottle.time_based.serializers.interests.InterestSerializer',
        }
    )


class PeriodicActivitySerializer(TimeBasedBaseSerializer):
    detail_view_name = 'periodic-detail'
    export_view_name = 'periodic-participant-export'

    start = serializers.DateField(validators=[StartDateValidator()], allow_null=True)
    deadline = serializers.DateField(allow_null=True)
    is_online = serializers.BooleanField()

    contributors = RelatedLinkFieldByStatus(
        read_only=True,
        source="participants",
        related_link_view_name="periodic-participants",
        related_link_url_kwarg="activity_id",
        statuses={
            "active": ["new", "succeeded"],
            "failed": ["rejected", "withdrawn", "removed"],
        },
    )
    registrations = RelatedLinkFieldByStatus(
        read_only=True,
        related_link_view_name="related-periodic-registrations",
        related_link_url_kwarg="activity_id",
        statuses={
            "new": ["new"],
            "accepted": ["accepted"],
            "rejected": ["rejected", "stopped", "removed"],
        },
        participating_statuses=PARTICIPATING_PERIODIC_REGISTRATION_STATUSES,
    )
    interests = InterestLinkField(
        read_only=True,
        related_link_view_name='periodic-interests',
        related_link_url_kwarg='activity_id',
    )

    def get_contributor_count(self, instance):
        return (
            instance.deleted_successful_contributors
            + instance.contributors.not_instance_of(Organizer)
            .filter(status__in=["accepted", "participating"])
            .count()
        )

    class Meta(TimeBasedBaseSerializer.Meta):
        model = PeriodicActivity
        fields = TimeBasedBaseSerializer.Meta.fields + (
            'start',
            'deadline',
            'duration',
            'period',
            'is_online',
            'location',
            'location_hint',
            'my_interest',
            'interests',
        )

    class JSONAPIMeta(TimeBasedBaseSerializer.JSONAPIMeta):
        resource_name = 'activities/time-based/periodics'
        included_resources = TimeBasedBaseSerializer.JSONAPIMeta.included_resources + [
            'location',
            'my_interest',
        ]

    included_serializers = dict(
        TimeBasedBaseSerializer.included_serializers.serializers,
        **{
            'location': 'bluebottle.geo.serializers.GeolocationSerializer',
            'my_interest': 'bluebottle.time_based.serializers.interests.InterestSerializer',
        }
    )


class DateActivitySerializer(TimeBasedBaseSerializer):
    detail_view_name = 'date-detail'
    export_view_name = 'date-participant-export'

    date_info = serializers.SerializerMethodField()
    location_info = serializers.SerializerMethodField()
    slot_count = serializers.SerializerMethodField()

    contributors = RelatedLinkFieldByStatus(
        read_only=True,
        source="participants",
        related_link_view_name="date-participants",
        related_link_url_kwarg="activity_id",
        statuses={
            "active": ["new", "succeeded"],
            "failed": ["rejected", "withdrawn", "removed"],
        },
        participating_statuses=PARTICIPATING_DATE_PARTICIPANT_STATUSES,
    )

    registrations = RelatedLinkFieldByStatus(
        read_only=True,
        related_link_view_name="related-date-registrations",
        related_link_url_kwarg="activity_id",
        statuses={
            "new": ["new"],
            "accepted": ["accepted"],
            "rejected": ["rejected", "removed", "withdrawn"]
        },
        participating_statuses=PARTICIPATING_DATE_REGISTRATION_STATUSES,
    )

    slots = RelatedLinkFieldByStatus(
        read_only=True,
        related_link_view_name="related-date-slots",
        related_link_url_kwarg="activity_id",
        include_my=False,
        statuses={
            "upcoming": ["open", "full", "registration_closed", "running"],
            "passed": ["failed", "succeeded", "expired", "cancelled", "finished"],
            "total": [
                "open", "full", "registration_closed", "running",
                "failed", "succeeded", "expired", "cancelled", "finished"
            ],
        },
    )
    interests = InterestLinkField(
        read_only=True,
        related_link_view_name='date-interests',
        related_link_url_kwarg='activity_id',
        activity_level_only=False,
    )

    def get_contributor_count(self, instance):
        return (
            instance.deleted_successful_contributors
            + instance.contributors.not_instance_of(Organizer)
            .filter(status__in=["accepted", "participating"])
            .count()
        )

    def get_slot_count(self, obj):
        slots = obj.slots.exclude(status__in=['draft', 'cancelled'])
        # Date filters are ignored on purpose, unlike date_info.total.
        # Past activities fall back to all slots, like the preview serializer.
        return slots.filter(start__gte=now()).count() or slots.count()

    def get_filtered_slots(self, obj, only_upcoming=False):

        start = self.context['request'].GET.get('filter[start]')
        end = self.context['request'].GET.get('filter[end]')
        tz = get_current_timezone()

        slots = obj.slots.exclude(status__in=['draft', 'cancelled']).all()
        try:
            if start:
                slots = slots.filter(start__gte=dateutil.parser.parse(start).astimezone(tz))
            elif only_upcoming:
                slots = slots.filter(start__gte=now())

            if end:
                slots = slots.filter(
                    start__lte=datetime.combine(dateutil.parser.parse(end), time.max).astimezone(tz)
                )
        except ValueError:
            pass

        return slots

    def get_date_info(self, obj):
        total = self.get_filtered_slots(obj).count()
        slots = self.get_filtered_slots(obj, only_upcoming=True)
        last_slot = obj.slots.exclude(status__in=['draft', 'cancelled']).order_by('start').last()
        end = last_slot.end if last_slot else None
        duration = None

        if total > 1:
            starts = set(
                slots.annotate(date=Trunc('start', kind='day')).values_list('date')
            )
            capacity = slots.aggregate(capacity=Sum('capacity'))['capacity']
            count = len(slots)
            end = end.date()
            first = min(starts)[0].date() if starts else None
        elif total == 1:
            slot = self.get_filtered_slots(obj).first()
            first = slot.start
            capacity = slot.capacity
            duration = slot.duration
            count = 1
        else:
            first = None
            duration = None
            count = 0
            capacity = None

        slot_pks = list(slots.values_list('pk', flat=True))
        if slot_pks:
            upcoming_participants = DateParticipant.objects.filter(
                slot_id__in=slot_pks,
                status__in=['accepted', 'succeeded'],
            ).count()
        else:
            upcoming_participants = 0

        spots_left = None

        if capacity:
            spots_left = capacity - upcoming_participants

        if slots.count() == 0 or slots.filter(capacity__isnull=True).exists():
            spots_left = None
            capacity = None

        return {
            'total': total,
            'has_multiple': total > 1,
            'is_full': all(slot.status == 'full' for slot in slots),
            'count': count,
            'first': first,
            'end': end,
            'duration': duration,
            'capacity': capacity,
            'spots_left': spots_left,
        }

    def get_location_info(self, obj):
        slots = self.get_filtered_slots(obj, only_upcoming=True)
        if not slots:
            slots = self.get_filtered_slots(obj, only_upcoming=False)

        slots = slots.select_related(
            'location',
            'location__country',
            'location__geofeature',
        ).prefetch_related(
            'location__geofeatures',
            'location__geofeatures__translations',
        )

        is_online = len(slots) > 0 and len(slots.filter(is_online=True)) == len(slots)
        hints = {slot.location_hint or None for slot in slots}
        location_hint = hints.pop() if len(hints) == 1 else None

        if not len(slots):
            return {
                'has_multiple': False,
                'is_online': is_online,
                'online_meeting_url': None,
                'location': None,
                'location_hint': None,
            }

        unique_locations = []
        seen_location_ids = set()
        for slot in slots:
            if not slot.location_id or slot.location_id in seen_location_ids:
                continue
            seen_location_ids.add(slot.location_id)
            unique_locations.append(slot.location)

        if not unique_locations:
            slot = slots.first()
            meeting_url = None
            user = self.context['request'].user
            if (
                is_online and
                user.is_authenticated and
                obj.contributors.filter(
                    user=user, status='accepted'
                ).instance_of(DateParticipant).count()
            ):
                meeting_url = slot.online_meeting_url or None

            return {
                'has_multiple': False,
                'is_online': is_online,
                'online_meeting_url': meeting_url,
                'location': None,
                'location_hint': location_hint,
            }

        has_multiple = len(unique_locations) > 1 and not is_online
        slot = slots.first()

        if has_multiple:
            return {
                'has_multiple': True,
                'is_online': False,
                'online_meeting_url': None,
                'location': activity_geolocation_display(unique_locations),
                'location_hint': None,
            }

        if is_online or not slot.location:
            location = None
        else:
            location = activity_geolocation_display([slot.location])

        user = self.context['request'].user
        if (
                user.is_authenticated and
                obj.contributors.filter(user=user, status='accepted').instance_of(DateParticipant).count()
        ):
            meeting_url = slot.online_meeting_url or None
        else:
            meeting_url = None

        return {
            'has_multiple': False,
            'is_online': is_online,
            'online_meeting_url': meeting_url,
            'location': location,
            'location_hint': location_hint,
        }

    class Meta(TimeBasedBaseSerializer.Meta):
        model = DateActivity
        fields = TimeBasedBaseSerializer.Meta.fields + (
            'slots',
            'date_info',
            'location_info',
            'preparation',
            'interests',
        )
        meta_fields = TimeBasedBaseSerializer.Meta.meta_fields + ('slot_count',)

    class JSONAPIMeta(TimeBasedBaseSerializer.JSONAPIMeta):
        resource_name = 'activities/time-based/dates'


class DeadlineTransitionSerializer(TransitionSerializer):
    resource = ResourceRelatedField(queryset=DeadlineActivity.objects.all())
    included_serializers = {
        'resource': 'bluebottle.time_based.serializers.DeadlineActivitySerializer',
    }

    class JSONAPIMeta(object):
        resource_name = 'activities/time-based/deadline-transitions'
        included_resources = ['resource', ]


class RegisteredDateTransitionSerializer(TransitionSerializer):
    resource = ResourceRelatedField(queryset=RegisteredDateActivity.objects.all())
    included_serializers = {
        'resource': 'bluebottle.time_based.serializers.RegisteredDateActivitySerializer',
    }

    class JSONAPIMeta(object):
        resource_name = 'activities/time-based/registered-date-transitions'
        included_resources = ['resource', ]


class ScheduleTransitionSerializer(TransitionSerializer):
    resource = ResourceRelatedField(queryset=ScheduleActivity.objects.all())
    included_serializers = {
        'resource': 'bluebottle.time_based.serializers.ScheduleActivitySerializer',
    }

    class JSONAPIMeta(object):
        resource_name = 'activities/time-based/schedule-transitions'
        included_resources = ['resource', ]


class PeriodicTransitionSerializer(TransitionSerializer):
    resource = ResourceRelatedField(queryset=PeriodicActivity.objects.all())
    included_serializers = {
        'resource': 'bluebottle.time_based.serializers.PeriodicActivitySerializer',
    }

    class JSONAPIMeta(object):
        resource_name = 'activities/time-based/periodic-transitions'
        included_resources = ['resource', ]


class DateTransitionSerializer(TransitionSerializer):
    resource = ResourceRelatedField(queryset=DateActivity.objects.all())
    included_serializers = {
        'resource': 'bluebottle.time_based.serializers.DateActivitySerializer',
    }

    class JSONAPIMeta(object):
        resource_name = 'activities/time-based/date-transitions'
        included_resources = ['resource', ]
