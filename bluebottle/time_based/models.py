import datetime
import uuid
from urllib.parse import urlencode

import pytz
from bluebottle.activities.models import Activity, Contributor, Contribution
from bluebottle.files.fields import PrivateDocumentField
from bluebottle.fsm.triggers import TriggerMixin
from bluebottle.funding.validators import TosAcceptedValidator
from bluebottle.geo.models import Geolocation
from bluebottle.time_based.validators import (
    PeriodActivityRegistrationDeadlineValidator,
    CompletedSlotsValidator,
    HasSlotValidator,
    PeriodActivityStartDeadlineValidator,
    RegistrationLinkValidator,
)
from bluebottle.utils.models import ValidatedModelMixin
from bluebottle.utils.utils import get_current_host, get_current_language
from bluebottle.utils.widgets import get_human_readable_duration
from django.contrib.contenttypes.fields import GenericRelation
from django.core.exceptions import ObjectDoesNotExist
from django.core.validators import MaxValueValidator
from django.db import connection
from django.db.models import Q
from django.db.models import Sum
from django.urls import reverse
from django.utils import timezone
from djchoices.choices import DjangoChoices, ChoiceItem
from parler.models import TranslatableModel, TranslatedFields
from polymorphic.models import PolymorphicModel
from timezonefinder import TimezoneFinder

tf = TimezoneFinder()

from django.db import models
from django.utils.translation import gettext_lazy as _


class TimeBasedActivity(Activity):
    ONLINE_CHOICES = (
        (None, 'Not set yet'),
        (True, 'Yes, anywhere/online'),
        (False, 'No, enter a location')
    )
    capacity = models.PositiveIntegerField(
        _('attendee limit'),
        help_text=_('Number of participants or teams that can join'),
        null=True, blank=True)

    registration_deadline = models.DateField(
        _('registration deadline'),
        null=True,
        blank=True
    )

    expertise = models.ForeignKey(
        'time_based.Skill',
        verbose_name=_('skill'),
        blank=True,
        null=True,
        on_delete=models.SET_NULL
    )

    review_document_enabled = models.BooleanField(
        _('Upload documents'),
        help_text=_('Allow participants to upload documents that support their application.'),
        null=True, default=False
    )

    REGISTRATION_FLOW_CHOICES = (
        ('none', _('No')),
        ('question', _('Ask a single question on the platform.')),
        ('link', _('Direct the participants to a questionnaire on an external website like Microsoft forms.')),
    )

    registration_flow = models.CharField(
        _('Ask a question'),
        help_text=_('Do you want to ask any questions to your participants when they join your activity?'),
        choices=REGISTRATION_FLOW_CHOICES,
        default='none',
        max_length=100
    )

    review = models.BooleanField(
        _('Review participants'),
        help_text=_('Activity manager accepts or rejects participants or teams.'),
        null=True, default=None)

    review_title = models.CharField(
        _('Question label'),
        help_text=_('This is the question that participants will answer.'),
        max_length=255,
        null=True, blank=True
    )

    review_description = models.TextField(
        _('Question description'),
        help_text=_('Give some more context to help the participant answer the question.'),
        null=True, blank=True
    )
    review_link = models.URLField(
        _('External website link'),
        help_text=_('Direct participants to a questionnaire created from an external website like Microsoft forms.'),
        max_length=2048,
        null=True, blank=True
    )

    preparation = models.DurationField(
        _('Preparation time'),
        null=True, blank=True,
    )

    hour_registration_data = models.CharField(
        _('Hour registration'),
        help_text=_('A link or code for participants to register their hours.'),
        blank=True, null=True,
        max_length=300,
    )
    activity_type = _('Time-based activity')

    @property
    def readonly_fields(self):
        readonly_fields = super().readonly_fields

        if hasattr(self, 'origin') and self.origin:
            readonly_fields = readonly_fields + [
                'capacity', 'registration_deadline', 'review', 'review_title', 'review_description',
                'review_link', 'preparation', 'review_document_enabled', 'registration_flow'
            ]

        if hasattr(self, 'activity_pub_model') and self.activity_pub_model:
            readonly_fields = readonly_fields + [
                'review_title', 'review_description', 'review_link', 'registration_flow', 'review_document_enabled',
            ]

        return readonly_fields

    @property
    def local_timezone(self):
        if self.location and self.location.position:
            tz_name = tf.timezone_at(
                lng=self.location.position.x,
                lat=self.location.position.y
            )
            return pytz.timezone(tz_name)

    @property
    def utc_offset(self):
        tz = self.local_timezone or timezone.get_current_timezone()
        if self.start and tz:
            return self.start.astimezone(tz).utcoffset().total_seconds() / 60

    @property
    def required_fields(self):
        return super().required_fields + [
            "title",
            "description.html",
            "review",
        ]

    @property
    def participants(self):
        if self.pk:
            return self.contributors.instance_of(
                DateParticipant,
                DeadlineParticipant,
                PeriodicParticipant,
                ScheduleParticipant,
                TeamScheduleParticipant,
                RegisteredDateParticipant
            )
        else:
            return Contributor.objects.none()

    @property
    def pending_participants(self):
        return self.participants.filter(status="new")

    @property
    def cancelled_participants(self):
        return self.participants.filter(status="cancelled")

    @property
    def active_participants(self):
        return self.participants.filter(
            status__in=["accepted", "new"]
        )

    @property
    def accepted_participants(self):
        return self.participants.filter(
            status__in=["accepted", "succeeded", "scheduled"]
        )

    @property
    def succeeded_contributor_count(self):
        return self.accepted_participants.count() + self.deleted_successful_contributors

    @property
    def durations(self):
        return TimeContribution.objects.filter(
            contributor__activity=self
        )

    @property
    def active_durations(self):
        return self.durations.filter(
            contributor__status__in=("new", "accepted", "scheduled")
        )

    @property
    def values(self):
        return TimeContribution.objects.filter(
            contributor__activity=self,
            status='succeeded'
        )


class SlotSelectionChoices(DjangoChoices):
    all = ChoiceItem('all', label=_("All"))
    free = ChoiceItem('free', label=_("Free"))


class DateActivity(TimeBasedActivity):
    """
    An activity that takes place on one or more specific dates.
    """

    include_in_documentation = True

    old_online_meeting_url = models.TextField(
        _('online meeting link'),
        blank=True, default='',
        db_column='online_meeting_url'
    )
    duration_period = 'overall'

    validators = [
        CompletedSlotsValidator,
        HasSlotValidator,
        TosAcceptedValidator
    ]

    @property
    def readonly_fields(self):
        readonly_fields = super().readonly_fields

        if hasattr(self, 'origin') and self.origin:
            readonly_fields = readonly_fields + ['start', 'duration', ]

        return readonly_fields

    @property
    def start(self):
        if self.slots.first():
            return self.slots.first().start.date()

    @property
    def active_slots(self):
        return self.slots.filter(
            status__in=['open', 'full', 'registration_closed', 'running', 'finished']
        ).order_by('start', 'id')

    @property
    def publishable_slots(self):
        return self.slots.filter(
            self.slots.model.activity_pub_publishable_q()
        ).distinct().order_by('start', 'id')

    @property
    def upcoming_slots(self):
        if not self.pk:
            return DateActivitySlot.objects.none()
        return self.slots.filter(
            models.Q(start__gt=timezone.now()) | models.Q(start__isnull=True)
        )

    @property
    def active_durations(self):
        # Avoid the effects of activity setting duration status directly, participants should do that
        return []

    @property
    def active_participants(self):
        if self.pk:
            return self.registrations.filter(status__in=["new", "accepted", "succeeded"])
        else:
            return DateParticipant.objects.none()

    class Meta:
        verbose_name = _("Activity on a date")
        verbose_name_plural = _("Activities on a date")
        permissions = (
            ('api_read_dateactivity', 'Can view on a date activities through the API'),
            ('api_add_dateactivity', 'Can add on a date activities through the API'),
            ('api_change_dateactivity', 'Can change on a date activities through the API'),
            ('api_delete_dateactivity', 'Can delete on a date activities through the API'),

            ('api_read_own_dateactivity', 'Can view own on a date activities through the API'),
            ('api_add_own_dateactivity', 'Can add own on a date activities through the API'),
            ('api_change_own_dateactivity', 'Can change own on a date activities through the API'),
            ('api_delete_own_dateactivity', 'Can delete own on a date activities through the API'),
        )

    class JSONAPIMeta:
        resource_name = 'activities/time-based/dates'

    def get_absolute_url(self):
        domain = get_current_host()
        language = get_current_language()
        return u"{}/{}/activities/details/date/{}/{}".format(
            domain, language,
            self.pk,
            self.slug
        )

    @property
    def activity_date(self):
        first_slot = self.slots.order_by('start').first()
        if first_slot:
            return first_slot.start

    @property
    def uid(self):
        return '{}-{}-{}'.format(connection.tenant.client_name, 'dateactivity', self.pk)

    @property
    def end(self):
        return self.start + self.duration


class ActivitySlot(TriggerMixin, ValidatedModelMixin, models.Model):
    created = models.DateTimeField(default=timezone.now)
    updated = models.DateTimeField(auto_now=True)
    status = models.CharField(max_length=40)
    title = models.CharField(
        _('title'),
        max_length=255,
        null=True, blank=True)

    capacity = models.PositiveIntegerField(_('attendee limit'), null=True, blank=True)

    is_online = models.BooleanField(
        _('is online'),
        choices=DateActivity.ONLINE_CHOICES,
        null=True, default=None
    )

    online_meeting_url = models.TextField(
        _('online meeting link'),
        blank=True, default=''
    )

    location = models.ForeignKey(
        Geolocation,
        verbose_name=_('location'),
        null=True, blank=True,
        on_delete=models.SET_NULL
    )

    location_hint = models.TextField(_('location hint'), null=True, blank=True)

    @property
    def is_adopted(self):
        return hasattr(self, 'origin') and self.origin

    @property
    def host_organization(self):
        return self.activity.host_organization if self.activity else None

    @property
    def event(self):
        from bluebottle.activity_pub.models import SubEvent
        try:
            return self.subevent
        except SubEvent.DoesNotExist:
            pass

    @property
    def activity_pub_url(self):
        sub = self.event
        if sub is None and self.origin_id:
            sub = self.origin
        if sub is None:
            return None
        if sub.iri:
            return sub.iri
        return connection.tenant.build_absolute_url(
            reverse('json-ld:sub-event', args=(sub.pk,))
        )

    @property
    def uid(self):
        return '{}-{}-{}'.format(connection.tenant.client_name, 'dateactivityslot', self.pk)

    @property
    def owner(self):
        return self.activity.owner

    @property
    def details(self):
        details = f"{self.activity.description.html}, {self.get_absolute_url()}"
        if self.is_online and self.online_meeting_url:
            details += _("\nJoin: {url}").format(url=self.online_meeting_url)

        return details

    def get_absolute_url(self):
        return self.activity.get_absolute_url()

    @property
    def initiative(self):
        return self.activity.initiative

    @property
    def local_timezone(self):
        if self.location and self.location.position:
            tz_name = tf.timezone_at(
                lng=self.location.position.x,
                lat=self.location.position.y
            )
            return pytz.timezone(tz_name)

    @property
    def utc_offset(self):
        tz = self.local_timezone or timezone.get_current_timezone()
        if self.start and tz:
            return self.start.astimezone(tz).utcoffset().total_seconds() / 60

    @property
    def google_calendar_link(self):
        def format_date(date):
            if date:
                return date.astimezone(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')

        details = self.activity.details
        if self.is_online and self.online_meeting_url:
            details += _('\nJoin: {url}').format(url=self.online_meeting_url)

        url = u'https://calendar.google.com/calendar/render'
        params = {
            'action': u'TEMPLATE',
            'text': self.activity.title,
            'dates': u'{}/{}'.format(
                format_date(self.start), format_date(self.start + self.duration)
            ),
            'details': details,
            'uid': self.uid,
        }

        if self.location:
            params['location'] = self.location.formatted_address
            if self.location_hint:
                params['location'] = f'{params["location"]} ({self.location_hint})'

        return u'{}?{}'.format(url, urlencode(params))

    @property
    def accepted_participants(self):
        if self.pk:
            return self.participants.filter(
                status__in=['accepted', 'succeeded']
            )
        else:
            return []

    @property
    def active_and_new_participants(self):
        if self.pk:
            return self.participants.filter(
                status__in=['new', 'accepted', 'succeeded']
            ).exclude(registration__status='new')
        else:
            return []

    @property
    def durations(self):
        return TimeContribution.objects.filter(
            contributor__dateparticipant__slot=self
        )

    @property
    def active_durations(self):
        return self.durations.filter(
            contributor__status__in=("new", "accepted", 'succeeded'),
        )

    @property
    def organizer(self):
        return self.activity.owner

    class Meta:
        abstract = True
        ordering = ['start', 'id']


class DateActivitySlot(ActivitySlot):
    """
    A time slot for a date activity.
    """
    include_in_documentation = True

    activity = models.ForeignKey(DateActivity, related_name='slots', on_delete=models.CASCADE)

    start = models.DateTimeField(_('start date and time'), null=True, blank=True)
    duration = models.DurationField(_('duration'), null=True, blank=True)

    origins = GenericRelation(
        'activity_pub.SubEvent',
        object_id_field="adopted_id",
        content_type_field="adopted_content_type",
    )

    @property
    def origin(self):
        try:
            return self.origins.get()
        except ObjectDoesNotExist:
            raise AttributeError('origin')

    activity_pub_models = GenericRelation(
        'activity_pub.SubEvent',
        object_id_field="origin_id",
        content_type_field="origin_content_type",
    )

    @property
    def activity_pub_model(self):
        try:
            return self.activity_pub_models.get()
        except ObjectDoesNotExist:
            raise AttributeError('activity_pub_model')

    @classmethod
    def activity_pub_publishable_q(cls, at=None):
        at = at or timezone.now()
        return Q(activity_pub_models__isnull=False) | Q(start__gte=at)

    @property
    def is_activity_pub_publishable(self):
        if self.activity_pub_models.exists():
            return True
        return bool(self.start and self.start >= timezone.now())

    @property
    def owners(self):
        return self.activity.owners

    @property
    def readonly_fields(self):
        if self.activity_id and self.activity.is_adopted:
            return [
                'title', 'start', 'duration', 'capacity', 'is_online',
                'online_meeting_url', 'location', 'location_hint',
            ]
        return []

    @property
    def required_fields(self):
        fields = super().required_fields + [
            'start',
            'duration',
            'is_online',
        ]

        if not self.is_online:
            fields.append('location')
        return fields

    @property
    def end(self):
        if self.start and self.duration:
            return self.start + self.duration

    @property
    def sequence(self):
        if self.pk:
            ids = list(self.activity.slots.values_list('id', flat=True))
            if len(ids) and self.id and self.id in ids:
                return ids.index(self.id) + 1
        return '-'

    @property
    def contributor_count(self):
        return self.participants.filter(status__in=['accepted', 'succeeded']).count()

    @property
    def local_timezone(self):
        if self.location and self.location.position:
            tz_name = tf.timezone_at(
                lng=self.location.position.x,
                lat=self.location.position.y
            )
            return pytz.timezone(tz_name)

    @property
    def utc_offset(self):
        tz = self.local_timezone or timezone.get_current_timezone()
        if self.start and tz:
            return self.start.astimezone(tz).utcoffset().total_seconds() / 60

    def __str__(self):
        return "{} {}".format(_("Slot"), self.sequence)

    def get_absolute_url(self):
        domain = get_current_host()
        language = get_current_language()
        return u"{}/{}/activities/details/date/{}/{}?slotId={}".format(
            domain, language,
            self.activity.pk,
            self.activity.slug,
            self.pk

        )

    class Meta:
        verbose_name = _('slot')
        verbose_name_plural = _('slots')
        permissions = (
            ('api_read_dateactivityslot', 'Can view on date activity slots through the API'),
            ('api_add_dateactivityslot', 'Can add on a date activity slots through the API'),
            ('api_change_dateactivityslot', 'Can change on a date activity slots through the API'),
            ('api_delete_dateactivityslot', 'Can delete on a date activity slots through the API'),

            ('api_read_own_dateactivityslot', 'Can view own on a date activity slots through the API'),
            ('api_add_own_dateactivityslot', 'Can add own on a date activity slots through the API'),
            ('api_change_own_dateactivityslot', 'Can change own on a date activity slots through the API'),
            ('api_delete_own_dateactivityslot', 'Can delete own on a date activity slots through the API'),
        )
        ordering = ['start', 'id']

    class JSONAPIMeta:
        resource_name = 'activities/time-based/date-slots'


class DurationPeriodChoices(DjangoChoices):
    overall = ChoiceItem('overall', label=_("in total"))
    days = ChoiceItem('days', label=_("per day"))
    weeks = ChoiceItem('weeks', label=_("per week"))
    months = ChoiceItem('months', label=_("per month"))


ONLINE_CHOICES = (
    (None, 'Not set yet'),
    (True, 'Yes, participants can join from anywhere or online'),
    (False, 'No, enter a location')
)


class RegistrationActivity(TimeBasedActivity):
    is_online = models.BooleanField(_('is online'), choices=ONLINE_CHOICES, null=True, default=None)

    location = models.ForeignKey(
        Geolocation, verbose_name=_('location'),
        help_text=_('You can enter a specific address, city or wider region.'),
        null=True, blank=True, on_delete=models.SET_NULL
    )
    location_hint = models.TextField(_('location hint'), null=True, blank=True)

    start = models.DateField(
        _('Start date'),
        help_text=_('When does the period start during which participants can take part in your activity?'),
        null=True,
        blank=True
    )

    deadline = models.DateField(
        _('End date'),
        help_text=_('When does the period end?'),
        null=True,
        blank=True
    )

    @property
    def readonly_fields(self):
        readonly_fields = super().readonly_fields

        if hasattr(self, 'origin') and self.origin:
            readonly_fields = readonly_fields + [
                'is_online', 'location', 'location_hint', 'start', 'deadline', 'online_meeting_url'
            ]

        return readonly_fields

    @property
    def duration_human_readable(self):
        if self.duration:
            return get_human_readable_duration(str(self.duration)).lower()
        return None

    online_meeting_url = models.TextField(
        _('Online Meeting URL'),
        blank=True,
        default=''
    )

    @property
    def activity_date(self):
        return self.deadline or self.start

    def get_absolute_url(self):
        domain = get_current_host()
        language = get_current_language()
        return self.url_pattern.format(
            domain, language,
            self.pk,
            self.slug
        )

    @property
    def required_fields(self):
        fields = super().required_fields
        if not self.is_online:
            fields.append("location")
        return fields + ["is_online"]

    @property
    def active_participants(self):
        return self.participants.filter(
            status__in=["new", "accepted", "succeeded", "participating", "scheduled"]
        )

    @property
    def accepted_participants(self):
        return self.participants.filter(status__in=["succeeded", "accepted"])

    validators = [
        PeriodActivityRegistrationDeadlineValidator,
        PeriodActivityStartDeadlineValidator,
        RegistrationLinkValidator,
        TosAcceptedValidator
    ]

    class Meta:
        abstract = True


class DeadlineActivity(RegistrationActivity):
    """
    A flexible activity. The participant decides when to contribute or execute the task before a deadline (if set).
    """
    include_in_documentation = True
    url_pattern = "{}/{}/activities/details/deadline/{}/{}"

    duration = models.DurationField(
        _("Activity duration"),
        help_text=_("How much time will a participant contribute?"),
        null=True,
        blank=True,
    )

    @property
    def readonly_fields(self):
        readonly_fields = super().readonly_fields

        if self.is_adopted:
            readonly_fields = readonly_fields + [
                'duration',
            ]

        return readonly_fields

    @property
    def required_fields(self):
        return super().required_fields + ["duration"]

    class Meta:
        verbose_name = _("Flexible activity")
        verbose_name_plural = _("Flexible activities")

        permissions = (
            (
                "api_read_deadlineactivity",
                "Can view on a flexible activities through the API",
            ),
            (
                "api_add_deadlineactivity",
                "Can add on a flexible activities through the API",
            ),
            (
                "api_change_deadlineactivity",
                "Can change on a flexible activities through the API",
            ),
            (
                "api_delete_deadlineactivity",
                "Can delete on a flexible activities through the API",
            ),
            (
                "api_read_own_deadlineactivity",
                "Can view own on a flexible activities through the API",
            ),
            (
                "api_add_own_deadlineactivity",
                "Can add own on a flexible activities through the API",
            ),
            (
                "api_change_own_deadlineactivity",
                "Can change own on a flexible activities through the API",
            ),
            (
                "api_delete_own_deadlineactivity",
                "Can delete own on a flexible activities through the API",
            ),
        )

    class JSONAPIMeta:
        resource_name = "activities/time-based/deadlines"


class ScheduleActivity(RegistrationActivity):
    """
    An activity where the activity manager schedules the participants after they sign up.
    """
    include_in_documentation = True

    url_pattern = "{}/{}/activities/details/schedule/{}/{}"

    start = models.DateField(
        _('Start date'),
        help_text=_('Start of the period during which participants/teams can take part in your activity.'),
        null=True,
        blank=True
    )

    deadline = models.DateField(
        _('End date'),
        help_text=_('End of the period during which participants/teams can take part in your activity.'),
        null=True,
        blank=True
    )

    duration = models.DurationField(
        _("Activity duration"),
        help_text=_(
            "How much time a participant is expected to contribute. "
            "This will be an estimate since the exact hours will be based "
            "on the start/end time set for each participant or team."
        ),
        null=True,
        blank=True,
    )

    location = models.ForeignKey(
        Geolocation, verbose_name=_('location'),
        help_text=_(
            'If the activity takes place in multiple locations then add the region. '
            'You will be able to add specific locations to individual participants when they are scheduled.'
        ),
        null=True, blank=True, on_delete=models.SET_NULL
    )

    @property
    def readonly_fields(self):
        readonly_fields = super().readonly_fields

        if hasattr(self, 'origin') and self.origin:
            readonly_fields = readonly_fields + [
                'start', 'duration', 'is_online', 'location', 'location_hint',
            ]

        return readonly_fields

    @property
    def accepted_participants(self):
        if self.pk:
            return self.registrations.filter(status__in=["accepted", "succeeded", "scheduled"])
        else:
            return ScheduleRegistration.objects.none()

    @property
    def active_participants(self):
        if self.pk:
            return self.registrations.filter(status__in=["new", "accepted", "succeeded", "scheduled"])
        else:
            return ScheduleRegistration.objects.none()

    @property
    def unscheduled_slots(self):
        if self.pk:
            if self.team_activity == 'teams':
                return self.team_slots.filter(status='new')
            return self.slots.filter(status='new')
        else:
            return []

    class Meta:
        verbose_name = _("Schedule activity")
        verbose_name_plural = _("Schedule activities")

        permissions = (
            ('api_read_scheduleactivity', 'Can view on a schedule activities through the API'),
            ('api_add_scheduleactivity', 'Can add on a schedule activities through the API'),
            ('api_change_scheduleactivity', 'Can change on a schedule activities through the API'),
            ('api_delete_scheduleactivity', 'Can delete on a schedule activities through the API'),

            ('api_read_own_scheduleactivity', 'Can view own on a schedule activities through the API'),
            ('api_add_own_scheduleactivity', 'Can add own on a schedule activities through the API'),
            ('api_change_own_scheduleactivity', 'Can change own on a schedule activities through the API'),
            ('api_delete_own_scheduleactivity', 'Can delete own on a schedule activities through the API'),
        )

    class JSONAPIMeta:
        resource_name = 'activities/time-based/schedules'

    @property
    def required_fields(self):
        return super().required_fields + ["duration"]


class PeriodChoices(DjangoChoices):
    days = ChoiceItem('days', label=_("per day"))
    weeks = ChoiceItem('weeks', label=_("per week"))
    months = ChoiceItem('months', label=_("per month"))


class PeriodicActivity(RegistrationActivity):
    """
    An activity that takes place every day, week or month.
    """
    include_in_documentation = True

    period = models.CharField(
        _('Period'),
        help_text=_('When should the activity be repeated?'),
        max_length=100,
        blank=True,
        null=True,
        choices=PeriodChoices,
    )
    duration = models.DurationField(
        _("Activity duration"),
        help_text=_("How much time will a participant contribute?"),
        null=True,
        blank=True,
    )
    url_pattern = "{}/{}/activities/details/periodic/{}/{}"

    @property
    def readonly_fields(self):
        readonly_fields = super().readonly_fields

        if hasattr(self, 'origin') and self.origin:
            readonly_fields = readonly_fields + [
                'period', 'duration',
            ]

        return readonly_fields

    @property
    def required_fields(self):
        return super().required_fields + ["duration", "period"]

    class Meta:
        verbose_name = _("Recurring activity")
        verbose_name_plural = _("Recurring activities")

        permissions = (
            (
                "api_read_periodicactivity",
                "Can view on a periodic activities through the API",
            ),
            (
                "api_add_periodicactivity",
                "Can add on a periodic activities through the API",
            ),
            (
                "api_change_periodicactivity",
                "Can change on a periodic activities through the API",
            ),
            (
                "api_delete_periodicactivity",
                "Can delete on a periodic activities through the API",
            ),
            (
                "api_read_own_periodicactivity",
                "Can view own on a periodic activities through the API",
            ),
            (
                "api_add_own_periodicactivity",
                "Can add own on a periodic activities through the API",
            ),
            (
                "api_change_own_periodicactivity",
                "Can change own on a periodic activities through the API",
            ),
            (
                "api_delete_own_periodicactivity",
                "Can delete own on a periodic activities through the API",
            ),
        )

    class JSONAPIMeta:
        resource_name = 'activities/time-based/periodics'


class RegisteredDateActivity(TimeBasedActivity):
    """
    An activity that was registered after it took place.
    """
    include_in_documentation = True

    url_pattern = "{}/{}/activities/details/registered-date/{}/{}"

    duration = models.DurationField(
        _("Activity duration"),
        help_text=_("How much time did/will a participant contribute?"),
        null=True,
        blank=True,
    )

    start = models.DateTimeField(
        _('Start date'),
        help_text=_('Start of the activity.'),
        null=True,
        blank=True,
        validators=[MaxValueValidator(timezone.now, message=_('Make sure the value is in the past'))]
    )

    location = models.ForeignKey(
        Geolocation, verbose_name=_('location'),
        help_text=_(
            'If the activity took place in multiple locations then add the region.'
        ),
        null=True, blank=True, on_delete=models.SET_NULL
    )

    @property
    def readonly_fields(self):
        readonly_fields = super().readonly_fields

        if hasattr(self, 'origin') and self.origin:
            readonly_fields = readonly_fields + [
                'start', 'duration', 'is_online', 'location', 'location_hint', 'online_meeting_url'
            ]

        return readonly_fields

    @property
    def end(self):
        if self.start and self.duration:
            return self.start + self.duration

    @property
    def participants(self):
        if self.pk:
            return self.contributors.instance_of(
                RegisteredDateParticipant
            )
        else:
            return Contributor.objects.none()

    @property
    def active_participants(self):
        return self.participants.filter(status="succeeded")

    required_fields = ["title", "start", "duration"]

    @property
    def activity_date(self):
        return self.start

    def get_absolute_url(self):
        domain = get_current_host()
        language = get_current_language()
        return u"{}/{}/activities/details/registered-date/{}/{}".format(
            domain, language,
            self.pk,
            self.slug
        )

    class Meta:
        verbose_name = _("Past date activity")
        verbose_name_plural = _("Past date activities")

        permissions = (
            (
                "api_read_registereddateactivity",
                "Can view on a past date activities through the API",
            ),
            (
                "api_add_registereddateactivity",
                "Can add on a past date activities through the API",
            ),
            (
                "api_change_registereddateactivity",
                "Can change on a past date activities through the API",
            ),
            (
                "api_delete_registereddateactivity",
                "Can delete on a past date activities through the API",
            ),
            (
                "api_read_own_registereddateactivity",
                "Can view own on a past date activities through the API",
            ),
            (
                "api_add_own_registereddateactivity",
                "Can add own on a past date activities through the API",
            ),
            (
                "api_change_own_registereddateactivity",
                "Can change own on a past date activities through the API",
            ),
            (
                "api_delete_own_registereddateactivity",
                "Can delete own on a past date activities through the API",
            ),
        )

    class JSONAPIMeta:
        resource_name = "activities/time-based/registered-dates"


class Participant(Contributor):
    registration = models.ForeignKey(
        'time_based.Registration',
        on_delete=models.SET_NULL,
        blank=True,
        null=True
    )

    @property
    def finished_contributions(self):
        if self.pk:
            return self.contributions.filter(
                timecontribution__end__lte=timezone.now()
            ).exclude(
                timecontribution__contribution_type=ContributionTypeChoices.preparation
            )
        else:
            return []

    @property
    def preparation_contributions(self):
        if self.pk:
            return self.contributions.filter(
                timecontribution__contribution_type=ContributionTypeChoices.preparation
            )
        else:
            return []

    @property
    def current_contribution(self):
        if self.pk:
            return self.contributions.get(status='new')
        else:
            return []

    @property
    def upcoming_contributions(self):
        if self.pk:
            return self.contributions.filter(start__gt=timezone.now())
        else:
            return []

    @property
    def started_contributions(self):
        if self.pk:
            return self.contributions.filter(start__lt=timezone.now())
        else:
            return []

    class Meta:
        abstract = True
        ordering = ('-created',)


class DateParticipant(Participant):
    """
    A participant in a date activity slot.
    """
    include_in_documentation = True

    registration = models.ForeignKey(
        'time_based.DateRegistration',
        related_name='participants',
        on_delete=models.CASCADE,
        blank=True,
        null=True
    )

    slot = models.ForeignKey(
        "time_based.DateActivitySlot",
        related_name="participants",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )

    motivation = models.TextField(blank=True, null=True)
    document = PrivateDocumentField(
        blank=True, null=True, view_name="date-participant-document"
    )

    @property
    def slot_contributions(self):
        if self.pk:
            return self.contributions.filter(
                timecontribution__contribution_type=ContributionTypeChoices.date
            )
        else:
            return []

    @property
    def answer(self):
        return self.registration.answer

    class Meta(Participant.Meta):
        verbose_name = _("Participant to date activity slot")
        verbose_name_plural = _("Participants to date activity slot")
        permissions = (
            ("api_read_dateparticipant", "Can view participant through the API"),
            ("api_add_dateparticipant", "Can add participant through the API"),
            ("api_change_dateparticipant", "Can change participant through the API"),
            ("api_delete_dateparticipant", "Can delete participant through the API"),
            (
                "api_read_own_dateparticipant",
                "Can view own participant through the API",
            ),
            ("api_add_own_dateparticipant", "Can add own participant through the API"),
            (
                "api_change_own_dateparticipant",
                "Can change own participant through the API",
            ),
            (
                "api_delete_own_dateparticipant",
                "Can delete own participant through the API",
            ),
        )

    class JSONAPIMeta:
        resource_name = 'contributors/time-based/date-participants'


class PeriodParticipant(Participant):
    """
    A participant in a recurring activity.
    """
    include_in_documentation = True

    motivation = models.TextField(blank=True, null=True)
    document = PrivateDocumentField(blank=True, null=True, view_name='period-participant-document')

    current_period = models.DateField(null=True, blank=True)

    class Meta():
        verbose_name = _("Participant during a period")
        verbose_name_plural = _("Participants during a period")
        permissions = (
            ('api_read_periodparticipant', 'Can view period participant through the API'),
            ('api_add_periodparticipant', 'Can add period participant through the API'),
            ('api_change_periodparticipant', 'Can change period participant through the API'),
            ('api_delete_periodparticipant', 'Can delete period participant through the API'),

            ('api_read_own_periodparticipant', 'Can view own period participant through the API'),
            ('api_add_own_periodparticipant', 'Can add own participant through the API'),
            ('api_change_own_periodparticipant', 'Can change own period participant through the API'),
            ('api_delete_own_periodparticipant', 'Can delete own period participant through the API'),
        )

    class JSONAPIMeta:
        resource_name = 'contributors/time-based/period-participants'


class ContributionTypeChoices(DjangoChoices):
    date = ChoiceItem('date', label=_("activity on a date"))
    period = ChoiceItem('period', label=_("activity over a period"))
    preparation = ChoiceItem('preparation', label=_("preparation"))


class TimeContribution(Contribution):
    """
    A time contribution. For reporting purposes
    """
    include_in_documentation = True

    value = models.DurationField(_('value'))

    contribution_type = models.CharField(
        _('Contribution type'),
        max_length=20,
        blank=True,
        null=True,
        choices=ContributionTypeChoices.choices,
    )

    slot_participant = models.ForeignKey(
        'time_based.OldSlotParticipant',
        null=True, blank=True,
        related_name='contributions',
        on_delete=models.SET_NULL
    )

    class JSONAPIMeta:
        resource_name = 'contributions/time-contributions'

    class Meta:
        verbose_name = _("Time contribution")
        verbose_name_plural = _("Contributions")

    def __str__(self):
        if self.contributor:
            return _("Contribution {name} {date}").format(
                name=self.contributor.user,
                date=self.start.date() if self.start else ''
            )
        return _("Contribution {date}").format(
            date=self.start.date() if self.start else ''
        )


class Skill(TranslatableModel):
    expertise = models.BooleanField(_('expertise based'),
                                    help_text=_('Is this skill expertise based, or could anyone do it?'),
                                    default=True)
    disabled = models.BooleanField(_('disabled'), default=False)

    translations = TranslatedFields(
        name=models.CharField(_('name'), max_length=100, ),
        description=models.TextField(_('description'), blank=True)
    )

    def __str__(self):
        return self.safe_translation_getter('name', any_language=True) or str(self.pk)

    class Meta():
        ordering = ['pk']
        permissions = (
            ('api_read_skill', 'Can view skills through the API'),
        )
        verbose_name = _(u'Skill')
        verbose_name_plural = _(u'Skills')

    class JSONAPIMeta(object):
        resource_name = 'skills'


class Registration(TriggerMixin, PolymorphicModel):
    answer = models.TextField(blank=True, null=True)
    document = PrivateDocumentField(
        blank=True,
        null=True,
        view_name='registration-document'
    )

    activity = models.ForeignKey(
        Activity, related_name="registrations", on_delete=models.CASCADE
    )

    user = models.ForeignKey(
        'members.Member',
        related_name='registrations',
        on_delete=models.SET_NULL,
        null=True
    )
    remote_user = models.ForeignKey(
        "activities.RemoteMember",
        verbose_name=_("Remote member"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="registrations",
        help_text=_("When set, this registration is a synced participant without a local user."),
    )

    status = models.CharField(max_length=40)
    created = models.DateTimeField(default=timezone.now)

    @property
    def owner(self):
        return self.user

    @property
    def anonymized(self):
        return self.activity.anonymized

    @property
    def actual_user(self):
        if self.user_id:
            return self.user
        else:
            return self.remote_user

    def __str__(self):
        if self.activity_id and self.actual_user:
            return _('Candidate {name} for {activity}').format(
                name=self.actual_user, activity=self.activity
            )
        elif self.actual_user:
            return _('Candidate {name}').format(name=self.actual_user)
        else:
            return str(_('Anonymous candidate'))

    class Meta:
        ordering = ('-created',)
        verbose_name = _("Candidate")
        verbose_name_plural = _("Candidates")


class DateRegistration(Registration):
    """
    A candidate for a date activity. A candidate can sign up for multiple slots, through a participant model.
    """
    include_in_documentation = True

    class JSONAPIMeta(object):
        resource_name = 'contributors/time-based/date-registrations'

    @property
    def participants(self):
        return self.dateparticipant_set.all()

    @property
    def unreviewed_participants(self):
        if self.id:
            return self.participants.exclude(status='withdrawn')
        return Registration.objects.none()

    @property
    def withdrawable_participants(self):
        """Participants that should be withdrawn when the registration is withdrawn.

        Succeeded participants keep their hours and status; they already took part.
        """
        if self.id:
            return self.participants.exclude(status='succeeded')
        return Registration.objects.none()

    class Meta(Registration.Meta):
        verbose_name = _("Candidate for date activities")
        verbose_name_plural = _("Candidates for date activities")

        permissions = (
            ("api_read_dateregistration", "Can view registration through the API"),
            ("api_add_dateregistration", "Can add registration through the API"),
            (
                "api_change_dateregistration",
                "Can change candidates through the API",
            ),
            (
                "api_delete_dateregistration",
                "Can delete candidates through the API",
            ),
            (
                "api_read_own_dateregistration",
                "Can view own candidates through the API",
            ),
            (
                "api_add_own_dateregistration",
                "Can add own candidates through the API",
            ),
            (
                "api_change_own_dateregistration",
                "Can change own candidates through the API",
            ),
            (
                "api_delete_own_dateregistration",
                "Can delete own candidates through the API",
            ),
        )


class DeadlineRegistration(Registration):
    """
    A candidate for a flexible activity.
    """
    include_in_documentation = True

    class JSONAPIMeta(object):
        resource_name = 'contributors/time-based/deadline-registrations'

    @property
    def participants(self):
        if self.pk:
            return self.deadlineparticipant_set.all()
        else:
            return []

    class Meta:
        verbose_name = _("Candidate for flexible activities")
        verbose_name_plural = _("Candidates for flexible activities")

        permissions = (
            ("api_read_deadlineregistration", "Can view registration through the API"),
            ("api_add_deadlineregistration", "Can add registration through the API"),
            (
                "api_change_deadlineregistration",
                "Can change candidates through the API",
            ),
            (
                "api_delete_deadlineregistration",
                "Can delete candidates through the API",
            ),
            (
                "api_read_own_deadlineregistration",
                "Can view own candidates through the API",
            ),
            (
                "api_add_own_deadlineregistration",
                "Can add own candidates through the API",
            ),
            (
                "api_change_own_deadlineregistration",
                "Can change own candidates through the API",
            ),
            (
                "api_delete_own_deadlineregistration",
                "Can delete own candidates through the API",
            ),
        )


class ScheduleRegistration(Registration):
    """
    A candidate for a schedule activity.
    """
    include_in_documentation = True

    class JSONAPIMeta(object):
        resource_name = 'contributors/time-based/schedule-registrations'

    @property
    def participants(self):
        return self.scheduleparticipant_set.all()

    class Meta:
        verbose_name = _("Candidate for schedule activities")
        verbose_name_plural = _("Candidates for schedule activities")

        permissions = (
            ("api_read_scheduleregistration", "Can view candidates through the API"),
            ("api_add_scheduleregistration", "Can add candidates through the API"),
            (
                "api_change_scheduleregistration",
                "Can change candidates through the API",
            ),
            (
                "api_delete_scheduleregistration",
                "Can delete candidates through the API",
            ),
            (
                "api_read_own_scheduleregistration",
                "Can view own candidates through the API",
            ),
            (
                "api_add_own_scheduleregistration",
                "Can add own candidates through the API",
            ),
            (
                "api_change_own_scheduleregistration",
                "Can change own candidates through the API",
            ),
            (
                "api_delete_own_scheduleregistration",
                "Can delete own candidates through the API",
            ),
        )


class PeriodicRegistration(Registration):
    """
    A candidate for a recurring activity.
    """
    include_in_documentation = True

    class JSONAPIMeta(object):
        resource_name = 'contributors/time-based/periodic-registrations'

    @property
    def participants(self):
        if self.pk:
            return self.periodicparticipant_set.all()
        else:
            return []

    @property
    def unfinished_participants(self):
        if self.pk:
            return self.periodicparticipant_set.exclude(slot__status='finished')
        else:
            return []

    class Meta:
        verbose_name = _("Candidate for recurring activities")
        verbose_name_plural = _("Candidates for recurring activities")

        permissions = (
            (
                "api_read_periodicregistration",
                "Can view periodic candidates through the API",
            ),
            (
                "api_add_periodicregistration",
                "Can add periodic candidates through the API",
            ),
            (
                "api_change_periodicregistration",
                "Can change periodic candidates through the API",
            ),
            (
                "api_delete_periodicregistration",
                "Can delete periodic candidates through the API",
            ),
            (
                "api_read_own_periodicregistration",
                "Can view own periodic candidates through the API",
            ),
            (
                "api_add_own_periodicregistration",
                "Can add own periodic candidates through the API",
            ),
            (
                "api_change_own_periodicregistration",
                "Can change own periodic candidates through the API",
            ),
            (
                "api_delete_own_periodicregistration",
                "Can delete own periodic candidates through the API",
            ),
        )

    @property
    def first_slot(self):
        return self.participants.order_by("slot__start").first().slot

    @property
    def last_slot(self):
        return self.participants.order_by("slot__start").last().slot

    @property
    def total_hours(self):
        total = TimeContribution.objects.filter(
            contributor_id__in=self.participants.filter(
                status__in=["running", "new", "succeeded"]
            ).values_list("contributor_ptr_id", flat=True)
        ).aggregate(Sum("value"))
        return total["value__sum"]

    @property
    def total_slots(self):
        return self.participants.filter(
            status__in=["running", "new", "succeeded"]
        ).count()


class DeadlineParticipant(Participant):
    """
    A candidate for a flexible activity.
    """
    include_in_documentation = True

    class Meta(Participant.Meta):
        verbose_name = _("Participant to flexible activities")
        verbose_name_plural = _("Participants to flexible activities")

        permissions = (
            ("api_read_deadlineparticipant", "Can view participant through the API"),
            ("api_add_deadlineparticipant", "Can add participant through the API"),
            (
                "api_change_deadlineparticipant",
                "Can change participant through the API",
            ),
            (
                "api_delete_deadlineparticipant",
                "Can delete participant through the API",
            ),
            (
                "api_read_own_deadlineparticipant",
                "Can view own participant through the API",
            ),
            (
                "api_add_own_deadlineparticipant",
                "Can add own participant through the API",
            ),
            (
                "api_change_own_deadlineparticipant",
                "Can change own participant through the API",
            ),
            (
                "api_delete_own_deadlineparticipant",
                "Can delete own participant through the API",
            ),
        )

    class JSONAPIMeta(object):
        resource_name = 'contributors/time-based/deadline-participants'


class RegisteredDateParticipant(Contributor):
    """
    A participant in a past activity which was registered after it took place.
    """
    include_in_documentation = True

    class Meta:
        verbose_name = _("Participant to past date activity")
        verbose_name_plural = _("Participants to past date activity")

        permissions = (
            ("api_read_registereddateparticipant", "Can view participant through the API"),
            ("api_add_registereddateparticipant", "Can add participant through the API"),
            (
                "api_change_registereddateparticipant",
                "Can change participant through the API",
            ),
            (
                "api_delete_registereddateparticipant",
                "Can delete participant through the API",
            ),
            (
                "api_read_own_registereddateparticipant",
                "Can view own participant through the API",
            ),
            (
                "api_add_own_registereddateparticipant",
                "Can add own participant through the API",
            ),
            (
                "api_change_own_registereddateparticipant",
                "Can change own participant through the API",
            ),
            (
                "api_delete_own_registereddateparticipant",
                "Can delete own participant through the API",
            ),
        )

    class JSONAPIMeta(object):
        resource_name = 'contributors/time-based/registered-date-participants'


class TeamScheduleRegistration(Registration):
    """
    A regsitration of a team to a schedule activity.
    """
    include_in_documentation = True

    class JSONAPIMeta(object):
        resource_name = 'contributors/time-based/team-schedule-registrations'

    def __str__(self):
        if self.activity_id:
            return _('Regsitration Team {name} for {activity}').format(name=self.user, activity=self.activity)
        return _('Regsitration Team {name}').format(name=self.user)

    class Meta:
        verbose_name = _("Team for schedule activities")
        verbose_name_plural = _("Teams for schedule activities")

        permissions = (
            ("api_read_teamscheduleregistration", "Can view candidates through the API"),
            ("api_add_teamscheduleregistration", "Can add candidates through the API"),
            (
                "api_change_teamscheduleregistration",
                "Can change candidates through the API",
            ),
            (
                "api_delete_teamscheduleregistration",
                "Can delete candidates through the API",
            ),
            (
                "api_read_own_teamscheduleregistration",
                "Can view own candidates through the API",
            ),
            (
                "api_add_own_teamscheduleregistration",
                "Can add own candidates through the API",
            ),
            (
                "api_change_own_teamscheduleregistration",
                "Can change own candidates through the API",
            ),
            (
                "api_delete_own_teamscheduleregistration",
                "Can delete own candidates through the API",
            ),
        )


class Team(TriggerMixin, models.Model):
    """
    A team of participants.
    """
    include_in_documentation = True

    invite_code = models.UUIDField(default=uuid.uuid4)

    registration = models.ForeignKey(
        Registration,
        related_name='teams',
        on_delete=models.CASCADE,
        blank=True,
        null=True
    )

    activity = models.ForeignKey(
        Activity,
        related_name='teams',
        on_delete=models.CASCADE,
        blank=True,
        null=True
    )

    user = models.ForeignKey(
        'members.Member',
        verbose_name=_('Team captain'),
        related_name='team_captains',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )
    remote_user = models.ForeignKey(
        "activities.RemoteMember",
        verbose_name=_("Remote captain"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="captained_teams",
        help_text=_("When set, this team was synced from another platform without a local captain user."),
    )

    name = models.CharField(
        max_length=100,
        null=True,
        blank=True
    )

    description = models.TextField(
        null=True,
        blank=True
    )

    status = models.CharField(max_length=40)
    created = models.DateTimeField(default=timezone.now)

    @property
    def owner(self):
        return self.user

    @property
    def actual_user(self):
        return self.user or self.remote_user

    class Meta:
        verbose_name = _("Team")
        verbose_name_plural = _("Teams")
        ordering = ('-created', 'pk')
        permissions = (
            ("api_read_team", "Can view a team through the API"),
            ("api_add_team", "Can add a team through the API"),
            ("api_change_team", "Can change a team through the API"),
            ("api_delete_team", "Can delete a team through the API"),
            ("api_read_own_team", "Can view own team through the API"),
            ("api_add_own_team", "Can add own team through the API"),
            ("api_change_own_team", "Can change own team through the API"),
            ("api_delete_own_team", "Can delete own team through the API"),
        )

    class JSONAPIMeta(object):
        resource_name = 'teams/teams'

    def __str__(self):
        return str(self.name)

    def delete(self, using=None, keep_parents=False):
        if self.registration.teams.count() == 1:
            self.registration.delete()

        return super().delete(using, keep_parents)

    def save(self, *args, **kwargs):
        if not self.name:
            captain_name = None
            if self.user:
                captain_name = self.user.full_name
            elif self.remote_user:
                captain_name = self.remote_user.full_name or self.remote_user.email
            if captain_name:
                self.name = _("Team {name}").format(name=captain_name)

        super().save(*args, **kwargs)


class TeamMember(TriggerMixin, models.Model):
    """
    A team member
    """
    include_in_documentation = True

    invite_code = models.UUIDField(blank=True, null=True)

    team = models.ForeignKey(
        'time_based.Team',
        related_name='team_members',
        on_delete=models.CASCADE,
    )

    user = models.ForeignKey(
        'members.Member',
        related_name='team_members',
        on_delete=models.SET_NULL,
        null=True,
    )
    remote_user = models.ForeignKey(
        "activities.RemoteMember",
        verbose_name=_("Remote member"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="team_members",
        help_text=_("When set, this team member was synced from another platform without a local user."),
    )

    status = models.CharField(max_length=40)
    created = models.DateTimeField(default=timezone.now)

    @property
    def owner(self):
        return self.user

    @property
    def is_captain(self):
        if self.user_id and self.team.user_id:
            return self.user_id == self.team.user_id
        if self.remote_user_id and self.team.remote_user_id:
            return self.remote_user_id == self.team.remote_user_id
        return False

    class Meta:
        verbose_name = _("Team member")
        verbose_name_plural = _("Team members")
        permissions = (
            ("api_read_teammember", "Can view on a team member through the API"),
            ("api_add_teammember", "Can add on a team member through the API"),
            ("api_change_teammember", "Can change on a team member through the API"),
            ("api_delete_teammember", "Can delete on a team member through the API"),
            (
                "api_read_own_teammember",
                "Can view own on a team member through the API",
            ),
            ("api_add_own_teammember", "Can add own on a team member through the API"),
            (
                "api_change_own_teammember",
                "Can change own on a team member through the API",
            ),
            (
                "api_delete_own_teammember",
                "Can delete own on a team member through the API",
            ),
        )

    class JSONAPIMeta(object):
        resource_name = 'teams/team-members'

    def __str__(self):
        if self.user:
            return _('Team member {name}').format(name=self.user.full_name)
        else:
            return ''


class ScheduleParticipant(Participant):
    """
    A participant in an activity that is scheduled after sign-up
    """
    include_in_documentation = True

    registration = models.ForeignKey(
        'time_based.ScheduleRegistration',
        related_name='participants',
        on_delete=models.SET_NULL,
        blank=True,
        null=True
    )

    slot = models.ForeignKey(
        "time_based.ScheduleSlot",
        related_name="participants",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )

    class Meta:
        verbose_name = _("Participant to schedule activities")
        verbose_name_plural = _("Participants to schedule activities")

        permissions = (
            ("api_read_scheduleparticipant", "Can view participant through the API"),
            ("api_add_scheduleparticipant", "Can add participant through the API"),
            (
                "api_change_scheduleparticipant",
                "Can change participant through the API",
            ),
            (
                "api_delete_scheduleparticipant",
                "Can delete participant through the API",
            ),
            (
                "api_read_own_scheduleparticipant",
                "Can view own participant through the API",
            ),
            (
                "api_add_own_scheduleparticipant",
                "Can add own participant through the API",
            ),
            (
                "api_change_own_scheduleparticipant",
                "Can change own participant through the API",
            ),
            (
                "api_delete_own_scheduleparticipant",
                "Can delete own participant through the API",
            ),
        )

    class JSONAPIMeta(object):
        resource_name = 'contributors/time-based/schedule-participants'


class TeamScheduleParticipant(Participant):
    """
    A team participation in an activity that is scheduled after sign-up
    """
    include_in_documentation = True

    registration = models.ForeignKey(
        'time_based.TeamScheduleRegistration',
        related_name='participants',
        on_delete=models.SET_NULL,
        blank=True,
        null=True
    )

    team_member = models.ForeignKey(
        'time_based.TeamMember',
        related_name='participants',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )

    slot = models.ForeignKey(
        "time_based.TeamScheduleSlot",
        related_name="participants",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )

    class Meta:
        verbose_name = _("Team member participation")
        verbose_name_plural = _("Team member participations")

        permissions = (
            (
                "api_read_teamscheduleparticipant",
                "Can view team member participant through the API"
            ),
            (
                "api_add_teamscheduleparticipant",
                "Can add team member participant through the API"
            ),
            (
                "api_change_teamscheduleparticipant",
                "Can change team member participant through the API",
            ),
            (
                "api_delete_teamscheduleparticipant",
                "Can delete team member participant through the API",
            ),
            (
                "api_read_own_teamscheduleparticipant",
                "Can view own team member participant through the API",
            ),
            (
                "api_add_own_teamscheduleparticipant",
                "Can add own team member participant through the API",
            ),
            (
                "api_change_own_teamscheduleparticipant",
                "Can change own team member participant through the API",
            ),
            (
                "api_delete_own_scheduleparticipant",
                "Can delete own participant through the API",
            ),
        )

    class JSONAPIMeta(object):
        resource_name = 'contributors/time-based/team-schedule-participants'


class OldSlotParticipant(TriggerMixin, models.Model):
    slot = models.ForeignKey(
        DateActivitySlot, related_name='slot_participants', on_delete=models.CASCADE
    )
    participant = models.ForeignKey(
        DateParticipant, related_name='slot_participants', on_delete=models.CASCADE,
        blank=True, null=True
    )
    registration = models.ForeignKey(
        DateRegistration, related_name='slot_participants', on_delete=models.CASCADE,
        blank=True, null=True
    )

    created = models.DateTimeField(default=timezone.now)
    updated = models.DateTimeField(auto_now=True)

    status = models.CharField(max_length=40)
    auto_approve = True

    def __str__(self):
        return '{name} / {slot}'.format(name=self.participant.user, slot=self.slot)

    @property
    def user(self):
        return self.participant.user

    @property
    def activity(self):
        return self.slot.activity

    @property
    def calculated_status(self):
        if self.participant.status != 'accepted':
            return str(self.participant.states.current_state.name)
        return str(self.states.current_state.name)

    class Meta():
        verbose_name = _("Slot participant")
        verbose_name_plural = _("Slot participants")
        permissions = (
            ('api_read_slotparticipant', 'Can view slot participant through the API'),
            ('api_add_slotparticipant', 'Can add slot participant through the API'),
            ('api_change_slotparticipant', 'Can change slot participant through the API'),
            ('api_delete_slotparticipant', 'Can delete slot participant through the API'),

            ('api_read_own_slotparticipant', 'Can view own slot participant through the API'),
            ('api_add_own_slotparticipant', 'Can add own slot participant through the API'),
            ('api_change_own_slotparticipant', 'Can change own slot participant through the API'),
            ('api_delete_own_slotparticipant', 'Can delete own slot participant through the API'),
        )
        unique_together = ['slot', 'participant']
        ordering = ['slot__start']

    class JSONAPIMeta:
        resource_name = 'contributors/time-based/slot-participants'


class Slot(models.Model):
    status = models.CharField(max_length=40)
    start = models.DateTimeField(_('start date and time'), null=True, blank=True)

    created = models.DateTimeField(default=timezone.now)
    updated = models.DateTimeField(auto_now=True)

    origins = GenericRelation(
        'activity_pub.SubEvent',
        object_id_field="adopted_id",
        content_type_field="adopted_content_type",
    )

    @property
    def origin(self):
        origin = self.origins.first()
        if origin is None:
            raise AttributeError('origin')
        return origin

    @property
    def is_adopted(self):
        return hasattr(self, 'origin') and self.origin

    activity_pub_models = GenericRelation(
        'activity_pub.SubEvent',
        object_id_field="origin_id",
        content_type_field="origin_content_type",
    )

    class Meta:
        abstract = True

    @property
    def activity_pub_model(self):
        try:
            return self.activity_pub_models.get()
        except ObjectDoesNotExist:
            raise AttributeError('activity_pub_model')

    @property
    def uid(self):
        return "{}-{}-{}".format(connection.tenant.client_name, "dateactivity", self.pk)

    @property
    def google_calendar_link(self):
        def format_date(date):
            if date:
                return date.astimezone(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")

        details = self.details
        if self.is_online and self.online_meeting_url:
            details += _("\nJoin: {url}").format(url=self.online_meeting_url)

        url = "https://calendar.google.com/calendar/render"
        params = {
            "action": "TEMPLATE",
            "text": self.activity.title,
            "dates": "{}/{}".format(
                format_date(self.start), format_date(self.start + self.duration)
            ),
            "details": details,
            "uid": self.uid,
        }

        if self.location:
            params["location"] = self.location.formatted_address
            if self.location_hint:
                params["location"] = f'{params["location"]} ({self.location_hint})'

        return "{}?{}".format(url, urlencode(params))

    @property
    def organizer(self):
        return self.owner

    @property
    def owner(self):
        return self.activity.owner

    @property
    def details(self):
        details = f"{self.activity.description.html}, {self.get_absolute_url()}"
        if self.is_online and self.online_meeting_url:
            details += _("\nJoin: {url}").format(url=self.online_meeting_url)

        return details

    def get_absolute_url(self):
        return self.activity.get_absolute_url()


class PeriodicSlot(TriggerMixin, Slot):
    """
    A slot in a recurring activity.
    """
    include_in_documentation = True

    activity = models.ForeignKey(
        PeriodicActivity, on_delete=models.CASCADE, related_name="slots"
    )

    duration = models.DurationField(_("duration"), null=True, blank=True)
    end = models.DateTimeField(_('end date and time'), null=True, blank=True)

    @property
    def initiative(self):
        return self.activity.initiative

    is_online = False
    location = None

    class JSONAPIMeta:
        resource_name = "activities/time-based/periodic-slots"

    @property
    def accepted_participants(self):
        return self.participants.filter(
            status__in=["accepted", "participating", "succeeded", "new"],
            registration__status='accepted'
        )


class BaseScheduleSlot(TriggerMixin, Slot):
    start = models.DateTimeField(_('start date and time'), null=True, blank=True)

    duration = models.DurationField(_("duration"), null=True, blank=True)

    is_online = models.BooleanField(
        _("is online"), choices=DateActivity.ONLINE_CHOICES, null=True, default=None
    )

    online_meeting_url = models.TextField(
        _("online meeting link"), blank=True, default="", null=True
    )

    location = models.ForeignKey(
        Geolocation,
        verbose_name=_("location"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
    )

    location_hint = models.TextField(_("location hint"), null=True, blank=True)

    @property
    def owner(self):
        return self.activity.owner

    @property
    def end(self):
        if self.duration and self.start:
            return self.start + self.duration

    def __str__(self):
        start = self.start.strftime("%Y-%m-%d %H:%M") if self.start else self.id
        return str(_(f'Slot {start}'))

    class Meta:
        abstract = True


class ScheduleSlot(BaseScheduleSlot):
    """
    A slot that was scheduled after sign-up.
    """
    include_in_documentation = True

    activity = models.ForeignKey(
        ScheduleActivity, on_delete=models.CASCADE, related_name="slots"
    )

    @property
    def accepted_participants(self):
        return self.participants.filter(
            status__in=["accepted", "participating", "succeeded", "new"],
        )

    class JSONAPIMeta:
        resource_name = "activities/time-based/schedule-slots"


class TeamScheduleSlot(BaseScheduleSlot):
    """
    A slot for a team that was scheduled after sign-up.
    """
    include_in_documentation = True

    activity = models.ForeignKey(
        ScheduleActivity, on_delete=models.CASCADE, related_name="team_slots"
    )

    team = models.ForeignKey(
        'time_based.Team',
        related_name='slots',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
    )

    duration = models.DurationField(
        _("Team duration"),
        help_text=_('How much time the team is expected to contribute.'),
        null=True, blank=True
    )

    class JSONAPIMeta:
        resource_name = "activities/time-based/team-schedule-slots"

    @property
    def accepted_participants(self):
        return self.participants.filter(
            status__in=["accepted", "participating", "succeeded", "scheduled"],
        )

    @property
    def owner(self):
        return self.team.owner


class PeriodicParticipant(Participant):
    """
    A participant in a slot of a periodic activity, e.g. the participant joined this week.
    """
    include_in_documentation = True

    slot = models.ForeignKey(
        PeriodicSlot,
        on_delete=models.CASCADE,
        related_name="participants",
        null=True,
    )

    class Meta:
        verbose_name = _("Participant to recurring activities")
        verbose_name_plural = _("Participants to recurring activities")

        permissions = (
            (
                "api_read_periodicparticipant",
                "Can view recurring participant through the API",
            ),
            (
                "api_add_periodicparticipant",
                "Can add recurring participant through the API",
            ),
            (
                "api_change_periodicparticipant",
                "Can change recurring participant through the API",
            ),
            (
                "api_delete_periodicparticipant",
                "Can delete recurring participant through the API",
            ),
            (
                "api_read_own_periodicparticipant",
                "Can view own recurring participant through the API",
            ),
            (
                "api_add_own_periodicparticipant",
                "Can add own recurring participant through the API",
            ),
            (
                "api_change_own_periodicparticipant",
                "Can change own recurring participant through the API",
            ),
            (
                "api_delete_own_periodicparticipant",
                "Can delete own recurring participant through the API",
            ),
        )

    class JSONAPIMeta(object):
        resource_name = "contributors/time-based/periodic-participants"


class Interest(TriggerMixin, models.Model):
    """
    A member registering interest in a full activity or date slot,
    to be notified when a spot opens up.
    """
    user = models.ForeignKey(
        'members.Member',
        related_name='interests',
        on_delete=models.CASCADE,
    )
    activity = models.ForeignKey(
        Activity,
        related_name='interests',
        on_delete=models.CASCADE,
    )
    slot = models.ForeignKey(
        'time_based.DateActivitySlot',
        related_name='interests',
        null=True,
        blank=True,
        on_delete=models.CASCADE,
    )
    created = models.DateTimeField(
        _('Date joined interest list'),
        default=timezone.now
    )

    class Meta:
        verbose_name = _('Interest')
        verbose_name_plural = _('Interests')
        permissions = (
            ('api_read_interest', 'Can view interest through the API'),
            ('api_add_interest', 'Can add interest through the API'),
            ('api_change_interest', 'Can change interest through the API'),
            ('api_delete_interest', 'Can delete interest through the API'),
            ('api_read_own_interest', 'Can view own interest through the API'),
            ('api_add_own_interest', 'Can add own interest through the API'),
            ('api_change_own_interest', 'Can change own interest through the API'),
            ('api_delete_own_interest', 'Can delete own interest through the API'),
        )
        constraints = [
            models.UniqueConstraint(
                fields=['user', 'slot'],
                condition=models.Q(slot__isnull=False),
                name='unique_interest_user_slot',
            ),
            models.UniqueConstraint(
                fields=['user', 'activity'],
                condition=models.Q(slot__isnull=True),
                name='unique_interest_user_activity',
            ),
        ]

    class JSONAPIMeta(object):
        resource_name = 'contributors/time-based/interests'

    @property
    def owner(self):
        return self.user

    def __str__(self):
        if self.slot_id:
            return _('Interest from {user} in {slot}').format(
                user=self.user, slot=self.slot
            )
        return _('Interest from {user} in {activity}').format(
            user=self.user, activity=self.activity
        )


from bluebottle.time_based.periodic_tasks import *  # noqa
from bluebottle.time_based.signals import *  # noqa
