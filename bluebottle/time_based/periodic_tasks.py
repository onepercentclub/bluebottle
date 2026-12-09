from datetime import date, timedelta

from django.db.models import DateTimeField, ExpressionWrapper, F, fields
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from bluebottle.activities.periodic_tasks import UnpublishedActivitiesReminderTask

from bluebottle.fsm.effects import TransitionEffect, RelatedTransitionEffect
from bluebottle.fsm.periodic_tasks import ModelPeriodicTask
from bluebottle.notifications.effects import NotificationEffect
from bluebottle.time_based.messages import ReminderSlotNotification
from bluebottle.time_based.models import (
    DateActivity,
    DeadlineActivity,
    PeriodicActivity,
    PeriodicSlot,
    ScheduleActivity,
    ScheduleParticipant,
    TeamScheduleParticipant,
    TimeContribution,
    DateActivitySlot,
    ScheduleSlot,
    TeamScheduleSlot,
    RegisteredDateActivity
)
from bluebottle.time_based.states import (
    TimeBasedStateMachine,
    TimeContributionStateMachine,
    DateActivitySlotStateMachine,
    DeadlineParticipantStateMachine,
    ScheduleSlotStateMachine,
    DeadlineParticipantStateMachine
)
from bluebottle.time_based.states.slots import PeriodicSlotStateMachine
from bluebottle.time_based.triggers.triggers import has_participants, has_no_participants


class TimeBasedActivityRegistrationDeadlinePassedTask(ModelPeriodicTask):

    def get_queryset(self):
        return self.model.objects.filter(
            registration_deadline__lte=date.today(),
            status__in=['open', 'full']
        )

    effects = [
        TransitionEffect(TimeBasedStateMachine.close_registration, conditions=[
            has_participants
        ]),
        TransitionEffect(TimeBasedStateMachine.expire, conditions=[
            has_no_participants
        ]),
    ]

    def __str__(self):
        return str(_("Close registration when the registration date has passed."))


class DeadlineActivityStartedTask(ModelPeriodicTask):

    def get_queryset(self):
        return self.model.objects.filter(
            start__lte=date.today(),
            status__in=['open', 'full', 'registration_closed'],
            contributors__status='accepted'
        ).distinct()

    effects = [
        RelatedTransitionEffect(
            'accepted_participants',
            DeadlineParticipantStateMachine.succeed,
        ),
    ]

    def __str__(self):
        return str(_("Succeed the accepted participants when the start date has passed."))


class DateActivityFinishedTask(ModelPeriodicTask):

    def get_queryset(self):
        return self.model.objects.filter(
            status__in=['open', 'full', 'registration_closed']
        ).exclude(
            slots__status__in=['open', 'full', 'registration_closed', 'running']
        )

    effects = [
        TransitionEffect(TimeBasedStateMachine.succeed, conditions=[
            has_participants
        ]),
        TransitionEffect(TimeBasedStateMachine.expire, conditions=[
            has_no_participants
        ]),
    ]

    def __str__(self):
        return str(_("Finish an activity when all slots are completed."))


class SlotStartedTask(ModelPeriodicTask):

    def get_queryset(self):
        return self.model.objects.filter(
            start__lte=timezone.now(),
            status__in=['open', 'full', 'registration_closed']
        )

    effects = [
        TransitionEffect(DateActivitySlotStateMachine.start),
    ]

    def __str__(self):
        return str(_("Start the slot."))


class SlotFinishedTask(ModelPeriodicTask):

    def get_queryset(self):
        return self.model.objects.filter(
            start__lt=ExpressionWrapper(timezone.now() - F('duration'), output_field=DateTimeField()),
            status__in=['open', 'full', 'registration_closed', 'running']
        )

    effects = [
        TransitionEffect(DateActivitySlotStateMachine.finish),
    ]

    def __str__(self):
        return str(_("Finish a slot when end time has passed."))


class TimeContributionFinishedTask(ModelPeriodicTask):

    def get_queryset(self):
        return self.model.objects.filter(
            end__lt=timezone.now(),
            status='new',
            contributor__status__in=('accepted', 'stopped')
        ).exclude(
            contributor__in=ScheduleParticipant.objects.exclude(
                status__in=('scheduled', 'succeeded')
            )
        ).exclude(
            contributor__in=TeamScheduleParticipant.objects.exclude(
                status__in=('scheduled', 'succeeded')
            )
        )

    effects = [
        TransitionEffect(TimeContributionStateMachine.succeed),
    ]

    def __str__(self):
        return str(_("Finish an activity when end time has passed."))


class DateActivitySlotReminderTask(ModelPeriodicTask):

    def get_queryset(self):
        slots = DateActivitySlot.objects.filter(
            start__lte=timezone.now() + timedelta(hours=25),
            start__gt=timezone.now() + timedelta(hours=20),
            status__in=['open', 'full', 'registration_closed'],
            activity__status__in=['open', 'full', 'registration_closed']
        )
        return slots

    effects = [
        NotificationEffect(
            ReminderSlotNotification,
        ),
    ]

    def __str__(self):
        return str(_("Send a reminder 24 hours before the activity slot."))


class ActivityFinishedTask(ModelPeriodicTask):
    def get_queryset(self):
        return self.model.objects.filter(
            deadline__lte=date.today(), status__in=["open", "full", "registration_closed"]
        )

    effects = [
        TransitionEffect(TimeBasedStateMachine.succeed, conditions=[
            has_participants
        ]),
        TransitionEffect(TimeBasedStateMachine.expire, conditions=[
            has_no_participants
        ]),
    ]

    def __str__(self):
        return str(_("Finish an activity when deadline has passed."))


class DeadlineActivityStartedTask(ModelPeriodicTask):
    def get_queryset(self):
        return self.model.objects.filter(
            start__lte=date.today(),
            status__in=["open", "full", "registration_closed"],
            deadline__isnull=True,
            contributors__status='accepted'
        ).distinct()

    effects = [
        RelatedTransitionEffect('accepted_participants', DeadlineParticipantStateMachine.succeed)
    ]

    def __str__(self):
        return str(_("Finish an activity when deadline has passed."))


class RegisteredDateActivityFinishedTask(ModelPeriodicTask):
    def get_queryset(self):
        return self.model.objects.filter(
            start__lte=date.today(), status__in=["planned"]
        )

    effects = [
        TransitionEffect(TimeBasedStateMachine.succeed)
    ],

    def __str__(self):
        return str(_("Finish an activity when start has passed."))


class PeriodicSlotStartedTask(ModelPeriodicTask):
    def get_queryset(self):
        return PeriodicSlot.objects.filter(
            start__lte=timezone.now(),
            status="new"
        )

    effects = [
        TransitionEffect(PeriodicSlotStateMachine.start)
    ]

    def __str__(self):
        return str(_("Start a slot when the start date passed"))


class PeriodicSlotFinishedTask(ModelPeriodicTask):
    def get_queryset(self):
        return PeriodicSlot.objects.filter(
            end__lte=timezone.now(),
            status="running"
        )

    effects = [
        TransitionEffect(PeriodicSlotStateMachine.finish)
    ]

    def __str__(self):
        return str(_("Finish a slot when the end date passed"))


class ScheduleSlotStartedTask(ModelPeriodicTask):
    def get_queryset(self):
        return self.model.objects.filter(status__in=["new", "scheduled"]).filter(
            start__lte=timezone.now()
        )

    effects = [TransitionEffect(ScheduleSlotStateMachine.start)]

    def __str__(self):
        return str(_("Start a new slot when the current one is finished"))


class ScheduleSlotFinishedTask(ModelPeriodicTask):
    def get_queryset(self):
        end_time = ExpressionWrapper(
            F("start") + F("duration"), output_field=fields.DateTimeField()
        )
        return (
            self.model.objects.filter(status__in=["scheduled", "running"])
            .annotate(end_time=end_time)
            .filter(end_time__lte=timezone.now())
        )

    effects = [TransitionEffect(ScheduleSlotStateMachine.finish)]

    def __str__(self):
        return str(_("Start a new slot when the current one is finished"))


DateActivity.periodic_tasks = [
    TimeBasedActivityRegistrationDeadlinePassedTask,
    DateActivityFinishedTask,
    UnpublishedActivitiesReminderTask
]


DateActivitySlot.periodic_tasks = [
    DateActivitySlotReminderTask,
    SlotStartedTask,
    SlotFinishedTask,
]

TimeContribution.periodic_tasks = [TimeContributionFinishedTask]

DeadlineActivity.periodic_tasks = [
    DeadlineActivityStartedTask,
    ActivityFinishedTask,
    DeadlineActivityStartedTask,
    TimeBasedActivityRegistrationDeadlinePassedTask,
]
PeriodicActivity.periodic_tasks = [
    ActivityFinishedTask,
    TimeBasedActivityRegistrationDeadlinePassedTask,
]
ScheduleActivity.periodic_tasks = [
    ActivityFinishedTask,
    TimeBasedActivityRegistrationDeadlinePassedTask,
]
RegisteredDateActivity.periodic_tasks = [
    RegisteredDateActivityFinishedTask

]

PeriodicSlot.periodic_tasks = [PeriodicSlotStartedTask, PeriodicSlotFinishedTask]
ScheduleSlot.periodic_tasks = [ScheduleSlotStartedTask, ScheduleSlotFinishedTask]
TeamScheduleSlot.periodic_tasks = [ScheduleSlotStartedTask, ScheduleSlotFinishedTask]
