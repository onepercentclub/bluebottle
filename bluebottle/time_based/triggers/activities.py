from datetime import date

from django.utils.timezone import now

from bluebottle.activities.messages.activity_manager import (
    ActivityCancelledNotification,
    ActivityExpiredNotification,
    ActivityRejectedNotification,
    ActivityRestoredNotification,
    ActivitySucceededNotification,
)
from bluebottle.activities.messages.reviewer import (
    ActivitySubmittedReviewerNotification
)
from bluebottle.activities.states import OrganizerStateMachine
from bluebottle.activities.triggers import ActivityTriggers, has_organizer
from bluebottle.activity_pub.effects import (
    LockEffect, PublishAdoptionEffect, CreateEffect, CancelEffect, FinishEffect, UpdateEventEffect,
    UnpublishAdoptionEffect
)
from bluebottle.fsm.effects import RelatedTransitionEffect, TransitionEffect
from bluebottle.fsm.triggers import ModelChangedTrigger, TransitionTrigger, register
from bluebottle.notifications.effects import NotificationEffect
from bluebottle.time_based.effects import (
    ActiveTimeContributionsTransitionEffect,
    CreateFirstSlotEffect
)
from bluebottle.time_based.effects import RelatedPreparationTimeContributionEffect
from bluebottle.time_based.effects.contributions import (
    RescheduleActivityDurationsEffect, RescheduleRelatedTimeContributionsEffect,
)
from bluebottle.time_based.effects.slots import CancelUpcomingSlotsEffect, ReopenRegistrationClosedSlotsEffect
from bluebottle.time_based.messages.activity_manager import (
    PastActivityRegisteredNotification,
    PastActivityApprovedNotification,
    PastActivitySubmittedNotification
)
from bluebottle.time_based.messages.messages import SpotOpenedNotification
from bluebottle.time_based.messages.thank_you import (
    PeriodicActivityThankYouNotification,
    RegistrationActivityThankYouNotification,
)
from bluebottle.time_based.messages.reviewer import ActivityRegisteredReviewerNotification
from bluebottle.time_based.models import (
    DateActivity,
    DateActivitySlot,
    DeadlineActivity,
    PeriodicActivity, ScheduleActivity, RegisteredDateActivity,
)
from bluebottle.time_based.states import (
    DateStateMachine,
    ParticipantStateMachine,
    TimeBasedStateMachine,
    TimeContributionStateMachine,
    RegisteredDateActivityStateMachine, RegisteredDateParticipantStateMachine, SlotStateMachine,
    DateActivitySlotStateMachine
)
from bluebottle.time_based.states.participants import (
    RegistrationParticipantStateMachine,
)
from bluebottle.time_based.states.slots import (
    ScheduleSlotStateMachine,
)
from bluebottle.time_based.states.states import (
    RegistrationActivityStateMachine,
    PeriodicActivityStateMachine,
)
from bluebottle.time_based.states.teams import TeamStateMachine


def is_full(effect):
    """
    the activity is full
    """
    if not effect.instance.pk:
        return False

    if getattr(effect.instance, 'team_activity', None) == 'teams':
        accepted_teams = effect.instance.teams.filter(status__in=['open', 'running', 'finished']).count()
        return (
            effect.instance.capacity and
            effect.instance.capacity <= accepted_teams
        )

    if isinstance(effect.instance, DateActivity) and effect.instance.slots.count() > 1:
        return False

    return (
        effect.instance.capacity and
        effect.instance.capacity <= len(effect.instance.accepted_participants)
    )


def is_not_full(effect):
    """
    the activity is not full
    """
    if not effect.instance.pk:
        return True

    if getattr(effect.instance, 'team_activity', None) == 'teams':
        accepted_teams = effect.instance.teams.filter(status__in=['open', 'running', 'finished']).count()
        return (
            not effect.instance.capacity or
            effect.instance.capacity > accepted_teams
        )

    return (
        not effect.instance.capacity or
        effect.instance.capacity > len(effect.instance.accepted_participants)
    )


def has_participants(effect):
    """ has participants"""
    return len(effect.instance.active_participants) > 0


def has_no_participants(effect):
    """
    has no participants
    """
    return len(effect.instance.active_participants) == 0


def is_finished(effect):
    """
    is finished
    """
    if isinstance(effect.instance, DateActivitySlot):
        slot = effect.instance
    else:
        slot = effect.instance.slots.order_by('start').last()
    return (
        slot and
        slot.start and
        slot.duration and
        slot.start + slot.duration < now()
    )


def registration_deadline_is_passed(effect):
    """
    registration deadline has passed

    The deadline day itself is closed, matching
    TimeBasedActivityRegistrationDeadlinePassedTask.
    """
    return (
        effect.instance.registration_deadline and
        effect.instance.registration_deadline <= date.today()
    )


def registration_deadline_is_not_passed(effect):
    """
    registration deadline hasn't passed
    """
    return not registration_deadline_is_passed(effect)


def deadline_is_passed(effect):
    """
    deadline has passed
    """
    return (
        effect.instance.deadline and
        effect.instance.deadline < date.today()
    )


def deadline_is_not_passed(effect):
    """
    deadline hasn't passed
    """
    return not deadline_is_passed(effect)


def start_is_not_passed(effect):
    """
    start date hasn't passed
    """
    return (
        effect.instance.start is None or
        effect.instance.start > now()
    )


def start_has_passed(effect):
    """
    start date has passed
    """
    return (
        effect.instance.start is None or
        effect.instance.start <= now()
    )


def no_review_needed(effect):
    """
    no review needed
    """
    return not effect.instance.review


def is_open(effect):
    """
    is open
    """
    return effect.instance.status == 'open'


def is_locked(effect):
    """
    is locked (capacity full)
    """
    return effect.instance.status == 'full'


def is_registration_closed(effect):
    """
    registration is closed
    """
    return effect.instance.status == 'registration_closed'


def can_close_registration(effect):
    """
    activity is open or full and can close registration
    """
    return effect.instance.status in ('open', 'full')


def can_reopen_when_deadline_extended(effect):
    """
    may reopen after the activity deadline is extended or removed

    Registration closed activities only reopen when the registration deadline
    is also no longer passed. Other statuses (e.g. succeeded) may reopen, after
    which registration can be closed again if needed.
    """
    if is_registration_closed(effect):
        return registration_deadline_is_not_passed(effect)
    return True


class TimeBasedTriggers(ActivityTriggers):
    triggers = ActivityTriggers.triggers + [
        ModelChangedTrigger(
            'registration_deadline',
            effects=[
                TransitionEffect(
                    TimeBasedStateMachine.close_registration,
                    conditions=[
                        registration_deadline_is_passed,
                        can_close_registration
                    ]
                ),
                TransitionEffect(
                    TimeBasedStateMachine.reopen,
                    conditions=[
                        registration_deadline_is_not_passed,
                        is_registration_closed
                    ]
                ),
                TransitionEffect(
                    TimeBasedStateMachine.lock,
                    conditions=[
                        is_full,
                        registration_deadline_is_not_passed,
                        is_open,
                    ]
                ),
            ]
        ),
        ModelChangedTrigger(
            'capacity',
            effects=[
                TransitionEffect(
                    TimeBasedStateMachine.unlock,
                    conditions=[
                        is_not_full,
                        registration_deadline_is_not_passed
                    ]
                ),
                TransitionEffect(
                    TimeBasedStateMachine.lock,
                    conditions=[
                        is_full,
                        registration_deadline_is_not_passed
                    ]
                ),
            ]
        ),
        ModelChangedTrigger(
            "preparation", effects=[RelatedPreparationTimeContributionEffect]
        ),
        TransitionTrigger(
            TimeBasedStateMachine.close_registration,
            effects=[
                RelatedTransitionEffect(
                    'slots',
                    DateActivitySlotStateMachine.close_registration,
                ),
            ]
        ),
        TransitionTrigger(
            TimeBasedStateMachine.reopen,
            effects=[
                ReopenRegistrationClosedSlotsEffect,
                NotificationEffect(
                    SpotOpenedNotification,
                    conditions=[
                        registration_deadline_is_not_passed,
                        is_not_full,
                    ],
                ),
            ]
        ),
        TransitionTrigger(
            TimeBasedStateMachine.unlock,
            effects=[
                NotificationEffect(
                    SpotOpenedNotification,
                    conditions=[registration_deadline_is_not_passed],
                ),
            ]
        ),
        TransitionTrigger(
            TimeBasedStateMachine.publish,
            effects=[
                CreateEffect,
                RelatedTransitionEffect('organizer', OrganizerStateMachine.succeed),
            ]
        ),

        TransitionTrigger(
            TimeBasedStateMachine.succeed,
            effects=[
                NotificationEffect(ActivitySucceededNotification),
                ActiveTimeContributionsTransitionEffect(TimeContributionStateMachine.succeed),
                FinishEffect
            ]
        ),

        TransitionTrigger(
            TimeBasedStateMachine.reject,
            effects=[
                NotificationEffect(ActivityRejectedNotification),
                ActiveTimeContributionsTransitionEffect(TimeContributionStateMachine.fail)
            ]
        ),
        TransitionTrigger(
            TimeBasedStateMachine.cancel,
            effects=[
                NotificationEffect(ActivityCancelledNotification),
                ActiveTimeContributionsTransitionEffect(TimeContributionStateMachine.fail),
                RelatedTransitionEffect('organizer', OrganizerStateMachine.fail),
                UnpublishAdoptionEffect,
                CancelEffect
            ]
        ),
        TransitionTrigger(
            TimeBasedStateMachine.auto_cancel,
            effects=[
                RelatedTransitionEffect('organizer', OrganizerStateMachine.fail),
                RelatedTransitionEffect('slots', SlotStateMachine.auto_cancel),
                RelatedTransitionEffect('slots', DateActivitySlotStateMachine.auto_cancel),
                UnpublishAdoptionEffect,
                CancelEffect
            ]
        ),

        TransitionTrigger(
            TimeBasedStateMachine.restore,
            effects=[
                ActiveTimeContributionsTransitionEffect(TimeContributionStateMachine.reset),
                NotificationEffect(ActivityRestoredNotification)
            ]
        ),

        TransitionTrigger(
            TimeBasedStateMachine.expire,
            effects=[
                NotificationEffect(ActivityExpiredNotification),
                CancelEffect
            ]
        ),

        TransitionTrigger(
            TimeBasedStateMachine.lock,
            effects=[
                LockEffect
            ]
        ),

        ModelChangedTrigger(
            'review',
            effects=[
                RelatedTransitionEffect(
                    'pending_participants',
                    ParticipantStateMachine.accept,
                    conditions=[no_review_needed]
                ),
            ]
        ),
    ]


@register(DateActivity)
class DateActivityTriggers(TimeBasedTriggers):
    triggers = TimeBasedTriggers.triggers + [
        ModelChangedTrigger(
            ['title', 'description', 'image'],
            effects=[
                UpdateEventEffect,
            ]
        ),

        TransitionTrigger(
            DateStateMachine.reopen_manually,
            effects=[
                ActiveTimeContributionsTransitionEffect(TimeContributionStateMachine.reset)
            ]
        ),

        TransitionTrigger(
            TimeBasedStateMachine.cancel,
            effects=[
                RelatedTransitionEffect(
                    'accepted_participants',
                    ParticipantStateMachine.cancel
                ),
                RelatedTransitionEffect(
                    'pending_participants',
                    ParticipantStateMachine.cancel
                ),
                CancelUpcomingSlotsEffect,

                ActiveTimeContributionsTransitionEffect(TimeContributionStateMachine.fail),
                UnpublishAdoptionEffect,
                CancelEffect
            ],
        ),

        TransitionTrigger(
            DateStateMachine.auto_approve,
            effects=[
                TransitionEffect(
                    DateStateMachine.succeed,
                    conditions=[
                        is_finished, has_participants
                    ]
                ),
                TransitionEffect(
                    DateStateMachine.expire,
                    conditions=[
                        is_finished, has_no_participants
                    ]
                ),
            ]
        ),

        TransitionTrigger(
            DateStateMachine.auto_publish,
            effects=[
                RelatedTransitionEffect(
                    'organizer',
                    OrganizerStateMachine.succeed,
                    conditions=[has_organizer]
                ),
            ]
        ),

        TransitionTrigger(
            RegistrationActivityStateMachine.approve,
            effects=[
                PublishAdoptionEffect,
                CreateEffect
            ]
        ),

        TransitionTrigger(
            DateStateMachine.publish,
            effects=[
                PublishAdoptionEffect,
                CreateEffect,
                RelatedTransitionEffect(
                    'organizer',
                    OrganizerStateMachine.succeed,
                    conditions=[has_organizer]
                ),

                TransitionEffect(
                    DateStateMachine.succeed,
                    conditions=[
                        is_finished, has_participants
                    ]
                ),
                TransitionEffect(
                    DateStateMachine.expire,
                    conditions=[
                        is_finished, has_no_participants
                    ]
                ),
            ]
        ),
    ]


class RegistrationActivityTriggers(TimeBasedTriggers):
    triggers = TimeBasedTriggers.triggers + [

        TransitionTrigger(
            RegistrationActivityStateMachine.reschedule,
            effects=[
                TransitionEffect(
                    TimeBasedStateMachine.lock,
                    conditions=[
                        is_full,
                    ]
                ),
                TransitionEffect(
                    TimeBasedStateMachine.close_registration,
                    conditions=[
                        registration_deadline_is_passed,
                    ]
                )
            ]
        ),

        TransitionTrigger(
            RegistrationActivityStateMachine.succeed,
            effects=[
                ActiveTimeContributionsTransitionEffect(TimeContributionStateMachine.succeed),
            ]
        ),

        TransitionTrigger(
            TimeBasedStateMachine.cancel,
            effects=[
                RelatedTransitionEffect(
                    'accepted_participants',
                    ParticipantStateMachine.cancel
                ),
            ],
        ),
        TransitionTrigger(
            TimeBasedStateMachine.reject,
            effects=[
                RelatedTransitionEffect(
                    "accepted_participants", RegistrationParticipantStateMachine.cancel
                ),
            ],
        ),
        TransitionTrigger(
            TimeBasedStateMachine.restore,
            effects=[
                RelatedTransitionEffect(
                    "participants", RegistrationParticipantStateMachine.restore
                ),
            ]
        ),
        TransitionTrigger(
            TimeBasedStateMachine.auto_approve,
            effects=[
                RelatedTransitionEffect(
                    "participants", RegistrationParticipantStateMachine.restore
                ),
            ]
        ),

        ModelChangedTrigger(
            'start',
            effects=[
                RescheduleActivityDurationsEffect,
                TransitionEffect(
                    RegistrationActivityStateMachine.reopen,
                    conditions=[
                        is_not_full, registration_deadline_is_not_passed
                    ]
                ),
                TransitionEffect(
                    RegistrationActivityStateMachine.lock,
                    conditions=[
                        is_full,
                        registration_deadline_is_not_passed,
                    ]
                ),
                TransitionEffect(
                    RegistrationActivityStateMachine.close_registration,
                    conditions=[
                        registration_deadline_is_passed,
                    ]
                ),
            ]
        ),
        ModelChangedTrigger(
            'deadline',
            effects=[
                RescheduleActivityDurationsEffect,
                TransitionEffect(
                    RegistrationActivityStateMachine.succeed,
                    conditions=[
                        deadline_is_passed,
                        has_participants
                    ]
                ),
                TransitionEffect(
                    RegistrationActivityStateMachine.expire,
                    conditions=[
                        deadline_is_passed,
                        has_no_participants
                    ]
                ),
                TransitionEffect(
                    RegistrationActivityStateMachine.reopen,
                    conditions=[
                        deadline_is_not_passed,
                        can_reopen_when_deadline_extended,
                    ]
                ),
                TransitionEffect(
                    RegistrationActivityStateMachine.lock,
                    conditions=[
                        deadline_is_not_passed,
                        is_full,
                        registration_deadline_is_not_passed,
                    ]
                ),
                TransitionEffect(
                    RegistrationActivityStateMachine.close_registration,
                    conditions=[
                        deadline_is_not_passed,
                        registration_deadline_is_passed,
                    ]
                ),
            ]
        )
    ]


@register(DeadlineActivity)
class DeadlineActivityTriggers(RegistrationActivityTriggers):
    triggers = RegistrationActivityTriggers.triggers + [
        ModelChangedTrigger(
            "capacity",
            effects=[
                TransitionEffect(
                    TimeBasedStateMachine.unlock,
                    conditions=[is_not_full, registration_deadline_is_not_passed],
                ),
                TransitionEffect(
                    TimeBasedStateMachine.lock,
                    conditions=[is_full, registration_deadline_is_not_passed],
                ),
            ],
        ),

        ModelChangedTrigger(
            ['title', 'description', 'start', 'deadline', 'location', 'duration', 'image', 'review'],
            effects=[
                UpdateEventEffect,
            ]
        ),

        TransitionTrigger(
            RegistrationActivityStateMachine.succeed,
            effects=[
                RelatedTransitionEffect(
                    'accepted_participants',
                    RegistrationParticipantStateMachine.succeed
                ),
            ]
        ),

        TransitionTrigger(
            RegistrationActivityStateMachine.succeed_manually,
            effects=[
                RelatedTransitionEffect(
                    'accepted_participants',
                    RegistrationParticipantStateMachine.succeed
                ),
            ]
        ),

        TransitionTrigger(
            RegistrationActivityStateMachine.approve,
            effects=[
                PublishAdoptionEffect,
                CreateEffect
            ]
        ),
        TransitionTrigger(
            RegistrationActivityStateMachine.publish,
            effects=[
                PublishAdoptionEffect,
                CreateEffect
            ]
        ),
        TransitionTrigger(
            RegistrationActivityStateMachine.succeed,
            effects=[
                NotificationEffect(RegistrationActivityThankYouNotification),
            ]
        ),
        TransitionTrigger(
            RegistrationActivityStateMachine.succeed_manually,
            effects=[
                NotificationEffect(RegistrationActivityThankYouNotification),
            ]
        ),
    ]


@register(ScheduleActivity)
class ScheduleActivityTriggers(RegistrationActivityTriggers):
    triggers = RegistrationActivityTriggers.triggers + [
        ModelChangedTrigger(
            "capacity",
            effects=[
                TransitionEffect(
                    TimeBasedStateMachine.unlock,
                    conditions=[is_not_full, registration_deadline_is_not_passed],
                ),
                TransitionEffect(
                    TimeBasedStateMachine.lock,
                    conditions=[is_full, registration_deadline_is_not_passed],
                ),
            ],
        ),
        TransitionTrigger(
            TimeBasedStateMachine.cancel,
            effects=[
                RelatedTransitionEffect(
                    'slots',
                    ScheduleSlotStateMachine.cancel
                ),
            ],
        ),

        ModelChangedTrigger(
            ['title', 'description', 'start', 'location', 'duration', 'image', 'is_online', 'review', 'capacity'],
            effects=[
                UpdateEventEffect,
            ]
        ),

        TransitionTrigger(
            TimeBasedStateMachine.cancel,
            effects=[
                RelatedTransitionEffect("teams", TeamStateMachine.cancel),
            ],
        ),
        TransitionTrigger(
            TimeBasedStateMachine.restore,
            effects=[
                RelatedTransitionEffect("teams", TeamStateMachine.restore),
            ],
        ),

        TransitionTrigger(
            RegistrationActivityStateMachine.succeed,
            effects=[
                RelatedTransitionEffect("unscheduled_slots", ScheduleSlotStateMachine.finish),
            ],
        ),

        TransitionTrigger(
            RegistrationActivityStateMachine.succeed_manually,
            effects=[
                RelatedTransitionEffect("unscheduled_slots", ScheduleSlotStateMachine.finish),
            ],
        ),

    ]


@register(PeriodicActivity)
class PeriodicActivityTriggers(RegistrationActivityTriggers):
    triggers = RegistrationActivityTriggers.triggers + [
        TransitionTrigger(
            PeriodicActivityStateMachine.publish,
            effects=[
                CreateFirstSlotEffect,
            ]
        ),
        TransitionTrigger(
            PeriodicActivityStateMachine.auto_publish,
            effects=[
                CreateFirstSlotEffect,
            ]
        ),
        TransitionTrigger(
            PeriodicActivityStateMachine.approve,
            effects=[
                CreateFirstSlotEffect,
            ]
        ),
        TransitionTrigger(
            TimeBasedStateMachine.cancel,
            effects=[
                # Participants in the current period are still 'new', so also cancel those
                RelatedTransitionEffect(
                    'participants',
                    ParticipantStateMachine.cancel
                ),
            ],
        ),
        ModelChangedTrigger(
            ['title', 'description', 'start', 'deadline', 'location', 'duration', 'period', 'image'],
            effects=[
                UpdateEventEffect,
            ]
        ),
        TransitionTrigger(
            PeriodicActivityStateMachine.succeed,
            effects=[
                NotificationEffect(PeriodicActivityThankYouNotification),
            ]
        ),
        TransitionTrigger(
            PeriodicActivityStateMachine.succeed_manually,
            effects=[
                NotificationEffect(PeriodicActivityThankYouNotification),
            ]
        ),
    ]


@register(RegisteredDateActivity)
class RegisteredDateActivityTriggers(TimeBasedTriggers):
    triggers = ActivityTriggers.triggers + [
        TransitionTrigger(
            RegisteredDateActivityStateMachine.register,
            effects=[
                NotificationEffect(
                    ActivityRegisteredReviewerNotification
                ),
                NotificationEffect(
                    PastActivityRegisteredNotification
                ),
                TransitionEffect(
                    RegisteredDateActivityStateMachine.succeed,
                ),
                RelatedTransitionEffect(
                    'organizer',
                    OrganizerStateMachine.succeed,
                ),
            ]
        ),
        TransitionTrigger(
            RegisteredDateActivityStateMachine.submit,
            effects=[
                NotificationEffect(
                    PastActivitySubmittedNotification,
                ),
                NotificationEffect(
                    ActivitySubmittedReviewerNotification,
                )
            ]
        ),
        TransitionTrigger(
            RegisteredDateActivityStateMachine.auto_publish,
            effects=[
                PublishAdoptionEffect,
                CreateEffect,
                TransitionEffect(
                    RegisteredDateActivityStateMachine.succeed,
                    conditions=[
                        start_has_passed
                    ]
                ),
                TransitionEffect(
                    RegisteredDateActivityStateMachine.register,
                    conditions=[
                        start_is_not_passed
                    ]
                ),
            ]
        ),
        TransitionTrigger(
            RegisteredDateActivityStateMachine.approve,
            effects=[
                CreateEffect,
                PublishAdoptionEffect,
                NotificationEffect(
                    PastActivityApprovedNotification
                ),
                RelatedTransitionEffect(
                    'organizer',
                    OrganizerStateMachine.succeed,
                ),
                TransitionEffect(
                    RegisteredDateActivityStateMachine.succeed,
                    conditions=[
                        start_has_passed
                    ]
                ),
                TransitionEffect(
                    RegisteredDateActivityStateMachine.register,
                    conditions=[
                        start_is_not_passed
                    ]
                ),
                RelatedTransitionEffect(
                    'participants',
                    RegisteredDateParticipantStateMachine.accept,
                    conditions=[
                        start_is_not_passed
                    ]
                ),
            ]
        ),
        TransitionTrigger(
            TimeBasedStateMachine.reject,
            effects=[
                NotificationEffect(ActivityRejectedNotification),
                RelatedTransitionEffect(
                    'participants',
                    RegisteredDateParticipantStateMachine.fail
                ),
                RelatedTransitionEffect(
                    'organizer',
                    OrganizerStateMachine.fail,
                ),
            ]
        ),
        TransitionTrigger(
            RegisteredDateActivityStateMachine.succeed,
            effects=[
                RelatedTransitionEffect(
                    'organizer',
                    OrganizerStateMachine.succeed,
                ),
                RelatedTransitionEffect(
                    'participants',
                    RegisteredDateParticipantStateMachine.succeed
                )
            ]
        ),
        TransitionTrigger(
            RegisteredDateActivityStateMachine.reopen,
            effects=[
                RelatedTransitionEffect(
                    'participants',
                    RegisteredDateParticipantStateMachine.accept
                )
            ]
        ),
        TransitionTrigger(
            RegisteredDateActivityStateMachine.cancel,
            effects=[
                NotificationEffect(ActivityCancelledNotification),
                RelatedTransitionEffect(
                    'organizer',
                    OrganizerStateMachine.fail,
                ),
                RelatedTransitionEffect(
                    'participants',
                    RegisteredDateParticipantStateMachine.cancel
                ),
                UnpublishAdoptionEffect,
            ]
        ),
        TransitionTrigger(
            RegisteredDateActivityStateMachine.restore,
            effects=[
                NotificationEffect(ActivityRestoredNotification),
                RelatedTransitionEffect(
                    'participants',
                    RegisteredDateParticipantStateMachine.restore
                )
            ]
        ),
        ModelChangedTrigger(
            'duration',
            effects=[
                UpdateEventEffect,
                RescheduleRelatedTimeContributionsEffect,
            ]
        ),
        ModelChangedTrigger(
            ['title', 'description', 'start', 'location', 'duration', 'image', 'review'],
            effects=[
                UpdateEventEffect,
            ]
        )
    ]
