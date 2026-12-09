from datetime import date

from bluebottle.activities.messages.activity_manager import (
    ActivityExpiredNotification, ActivitySucceededNotification,
    ActivityRejectedNotification, ActivityCancelledNotification,
    ActivityRestoredNotification
)
from bluebottle.activities.messages.participant import (
    InactiveParticipantAddedNotification,
    ParticipantWithdrewConfirmationNotification,
)
from bluebottle.activities.states import (
    OrganizerStateMachine, EffortContributionStateMachine, ActivityStateMachine,
    ContributorStateMachine
)
from bluebottle.activities.triggers import (
    ActivityTriggers, ContributorTriggers, has_organizer
)
from bluebottle.activity_pub.effects import (
    PublishAdoptionEffect, CancelEffect, StartEffect, SyncRelatedEvent, UpdateEventEffect, FinishEffect,
    SendJoinEffect, SendSupplierJoinEffect, SendLeaveEffect, SendRemoveEffect, UnpublishAdoptionEffect
)
from bluebottle.deeds.effects import CreateEffortContribution, RescheduleEffortsEffect, SetEndDateEffect
from bluebottle.deeds.messages import (
    DeedDateChangedNotification,
    DeedThankYouNotification,
    ParticipantJoinedNotification
)
from bluebottle.deeds.models import Deed, DeedParticipant
from bluebottle.deeds.states import (
    DeedStateMachine, DeedParticipantStateMachine
)
from bluebottle.follow.effects import (
    FollowActivityEffect, UnFollowActivityEffect
)
from bluebottle.fsm.effects import RelatedTransitionEffect, TransitionEffect
from bluebottle.fsm.triggers import (
    register, TransitionTrigger, ModelChangedTrigger
)
from bluebottle.impact.effects import UpdateImpactGoalsForActivityEffect
from bluebottle.notifications.effects import NotificationEffect
from bluebottle.time_based.messages import (
    ParticipantRemovedNotification,
    ParticipantWithdrewNotification,
    NewParticipantNotification, ManagerParticipantAddedOwnerNotification,
    ParticipantRemovedOwnerNotification, ParticipantAddedNotification
)
from bluebottle.time_based.triggers.triggers import is_not_owner, is_not_user, is_user


def is_started(effect):
    """
    has started
    """
    return (
        effect.instance.start and
        effect.instance.start < date.today()
    )


def is_not_started(effect):
    """
    hasn't started yet
    """
    return not is_started(effect)


def is_finished(effect):
    """
    has finished
    """
    return (
        effect.instance.end and
        effect.instance.end < date.today()
    )


def is_not_finished(effect):
    """
    hasn't finished yet
    """
    return not is_finished(effect)


def has_participants(effect):
    """ has participants"""
    return len(effect.instance.participants) > 0


def has_no_participants(effect):
    """ has no participants"""
    return not has_participants(effect)


def has_no_start_date(effect):
    """ has no start date"""
    return not effect.instance.start


def has_start_date(effect):
    """ has start date"""
    return effect.instance.start


def has_no_end_date(effect):
    """ has no end date"""
    return not effect.instance.end


@register(Deed)
class DeedTriggers(ActivityTriggers):
    triggers = ActivityTriggers.triggers + [
        ModelChangedTrigger(
            ['start', 'end', 'description', 'title', 'image'],
            effects=[UpdateEventEffect]
        ),
        ModelChangedTrigger(
            'end',
            effects=[
                TransitionEffect(DeedStateMachine.reopen, conditions=[is_not_finished]),
                TransitionEffect(DeedStateMachine.succeed, conditions=[is_finished, has_participants]),
                TransitionEffect(DeedStateMachine.expire, conditions=[is_finished, has_no_participants]),
                RescheduleEffortsEffect,
                NotificationEffect(
                    DeedDateChangedNotification,
                    conditions=[
                        is_not_finished
                    ]
                )
            ]
        ),

        ModelChangedTrigger(
            'start',
            effects=[
                RelatedTransitionEffect(
                    'participants',
                    DeedParticipantStateMachine.re_accept,
                    conditions=[has_start_date, is_not_started]
                ),
                RelatedTransitionEffect(
                    'participants',
                    DeedParticipantStateMachine.succeed,
                    conditions=[is_started]
                ),
                RescheduleEffortsEffect,
                NotificationEffect(
                    DeedDateChangedNotification,
                    conditions=[
                        is_not_started
                    ]
                )
            ]
        ),

        ModelChangedTrigger(
            'target',
            effects=[UpdateImpactGoalsForActivityEffect]
        ),

        TransitionTrigger(
            DeedStateMachine.auto_approve,
            effects=[
                TransitionEffect(DeedStateMachine.reopen, conditions=[is_not_finished]),
                TransitionEffect(DeedStateMachine.succeed, conditions=[is_finished, has_participants]),
                TransitionEffect(DeedStateMachine.expire, conditions=[is_finished, has_no_participants]),
                StartEffect
            ]
        ),
        TransitionTrigger(
            ActivityStateMachine.approve,
            effects=[
                PublishAdoptionEffect,
                RelatedTransitionEffect('failed_participants', DeedParticipantStateMachine.accept),
                StartEffect
            ]
        ),
        TransitionTrigger(
            DeedStateMachine.start,
            effects=[
                RelatedTransitionEffect('failed_participants', DeedParticipantStateMachine.accept),
                StartEffect
            ]
        ),

        TransitionTrigger(
            DeedStateMachine.publish,
            effects=[
                TransitionEffect(DeedStateMachine.reopen, conditions=[is_not_finished]),
                TransitionEffect(DeedStateMachine.succeed, conditions=[is_finished, has_participants]),
                TransitionEffect(DeedStateMachine.expire, conditions=[is_finished, has_no_participants]),
                RelatedTransitionEffect(
                    'organizer',
                    OrganizerStateMachine.succeed,
                    conditions=[has_organizer]
                ),
                PublishAdoptionEffect,
                StartEffect

            ]
        ),

        TransitionTrigger(
            DeedStateMachine.reopen,
            effects=[
                RelatedTransitionEffect(
                    'participants',
                    DeedParticipantStateMachine.re_accept,
                    conditions=[is_not_finished]
                ),
                StartEffect
            ],
        ),

        TransitionTrigger(
            DeedStateMachine.succeed,
            effects=[
                RelatedTransitionEffect(
                    'participants',
                    DeedParticipantStateMachine.succeed,
                    conditions=[is_not_started]
                ),
                NotificationEffect(ActivitySucceededNotification),
                NotificationEffect(DeedThankYouNotification),
                SetEndDateEffect,
                FinishEffect
            ]
        ),

        TransitionTrigger(
            DeedStateMachine.succeed_manually,
            effects=[
                NotificationEffect(DeedThankYouNotification),
            ]
        ),

        TransitionTrigger(
            DeedStateMachine.expire,
            effects=[
                RelatedTransitionEffect('organizer', OrganizerStateMachine.fail),
                NotificationEffect(ActivityExpiredNotification),
                CancelEffect
            ]
        ),

        TransitionTrigger(
            DeedStateMachine.reject,
            effects=[
                RelatedTransitionEffect('organizer', OrganizerStateMachine.fail),
                NotificationEffect(ActivityRejectedNotification),
                CancelEffect
            ]
        ),

        TransitionTrigger(
            DeedStateMachine.cancel,
            effects=[
                RelatedTransitionEffect('organizer', OrganizerStateMachine.fail),
                RelatedTransitionEffect('participants', DeedParticipantStateMachine.cancel),
                NotificationEffect(ActivityCancelledNotification),
                UnpublishAdoptionEffect,
                CancelEffect
            ],
        ),

        TransitionTrigger(
            DeedStateMachine.restore,
            effects=[
                RelatedTransitionEffect('organizer', OrganizerStateMachine.reset),
                RelatedTransitionEffect('failed_participants', ContributorStateMachine.reset),
                RelatedTransitionEffect('cancelled_participants', DeedParticipantStateMachine.restore),
                NotificationEffect(ActivityRestoredNotification),
            ]
        ),

    ]


def activity_is_finished(effect):
    """activity is finished"""
    return (
        effect.instance.activity.end and
        effect.instance.activity.end < date.today()
    )


def activity_expired(effect):
    """activity was unsuccessful"""
    return (
        effect.instance.activity.status == 'expired'
    )


def activity_not_expired(effect):
    """activity did not expire"""
    return not activity_expired(effect)


def activity_did_start(effect):
    """activity start date in the past"""

    return (
        not effect.instance.activity.start or
        effect.instance.activity.start < date.today()
    )


def activity_will_be_empty(effect):
    """activity will be empty"""
    return len(effect.instance.activity.participants) == 1


def activity_has_no_end(effect):
    """activity has no start"""
    return not effect.instance.activity.end


def contributor_is_active(effect):
    """Contributor status is new"""
    return effect.instance.status == DeedParticipantStateMachine.new.value


def participant_is_active(effect):
    from bluebottle.members.models import MemberPlatformSettings
    settings = MemberPlatformSettings.load()
    return (not settings.closed) and effect.instance.user and effect.instance.user.is_active


def participant_is_inactive(effect):
    return not participant_is_active(effect)


def deed_is_synced(effect):
    """Deed is a synced copy (has origin pointing to source GoodDeed)."""
    return getattr(effect.instance.activity, 'origin', None) is not None


@register(DeedParticipant)
class DeedParticipantTriggers(ContributorTriggers):
    triggers = ContributorTriggers.triggers + [
        TransitionTrigger(
            DeedParticipantStateMachine.initiate,
            effects=[
                TransitionEffect(
                    DeedParticipantStateMachine.succeed,
                    conditions=[activity_did_start]
                ),
                CreateEffortContribution,
                NotificationEffect(
                    NewParticipantNotification,
                    conditions=[is_user]
                ),
                NotificationEffect(
                    ParticipantAddedNotification,
                    conditions=[is_not_user, participant_is_active]
                ),
                NotificationEffect(
                    InactiveParticipantAddedNotification,
                    conditions=[is_not_user, participant_is_inactive]
                ),
                NotificationEffect(
                    ManagerParticipantAddedOwnerNotification,
                    conditions=[is_not_user, is_not_owner]
                ),
                NotificationEffect(
                    ParticipantJoinedNotification,
                    conditions=[is_user]
                ),
                FollowActivityEffect,
                SendJoinEffect,
                SyncRelatedEvent
            ]
        ),
        TransitionTrigger(
            DeedParticipantStateMachine.remove,
            effects=[
                RelatedTransitionEffect(
                    'activity',
                    DeedStateMachine.expire,
                    conditions=[activity_is_finished, activity_will_be_empty]
                ),
                RelatedTransitionEffect('contributions', EffortContributionStateMachine.fail),
                NotificationEffect(
                    ParticipantRemovedOwnerNotification,
                    conditions=[is_not_owner]
                ),
                NotificationEffect(
                    ParticipantRemovedNotification,
                    conditions=[is_not_owner]
                ),
                UnFollowActivityEffect,
                # Notify source platform of leave for synced deeds
                SendRemoveEffect,
                SyncRelatedEvent
            ]
        ),

        TransitionTrigger(
            DeedParticipantStateMachine.succeed,
            effects=[
                RelatedTransitionEffect(
                    'activity',
                    DeedStateMachine.succeed,
                    conditions=[activity_is_finished]
                ),
                RelatedTransitionEffect(
                    'contributions',
                    EffortContributionStateMachine.succeed,
                    conditions=[contributor_is_active]
                ),
            ]
        ),

        TransitionTrigger(
            DeedParticipantStateMachine.accept,
            effects=[
                TransitionEffect(
                    DeedParticipantStateMachine.succeed,
                    conditions=[activity_did_start]
                ),
                RelatedTransitionEffect(
                    'activity',
                    DeedStateMachine.succeed,
                    conditions=[activity_is_finished, activity_expired]
                ),
                SendSupplierJoinEffect,
                SendJoinEffect,
                SyncRelatedEvent
            ]
        ),
        TransitionTrigger(
            DeedParticipantStateMachine.re_accept,
            effects=[
                RelatedTransitionEffect('contributions', EffortContributionStateMachine.reset),
                FollowActivityEffect,
                TransitionEffect(
                    DeedParticipantStateMachine.succeed,
                    conditions=[activity_did_start]
                ),
                RelatedTransitionEffect(
                    'activity',
                    DeedStateMachine.succeed,
                    conditions=[activity_is_finished, activity_expired]
                ),
                SendSupplierJoinEffect,
                SendJoinEffect,
                SyncRelatedEvent
            ]
        ),
        TransitionTrigger(
            DeedParticipantStateMachine.withdraw,
            effects=[
                RelatedTransitionEffect('contributions', EffortContributionStateMachine.fail),
                NotificationEffect(ParticipantWithdrewNotification),
                NotificationEffect(ParticipantWithdrewConfirmationNotification),
                UnFollowActivityEffect,
                # Notify source platform of leave for synced deeds
                SendLeaveEffect,
                SyncRelatedEvent
            ]
        ),

        TransitionTrigger(
            DeedParticipantStateMachine.cancel,
            effects=[
                RelatedTransitionEffect('contributions', EffortContributionStateMachine.fail),
                UnFollowActivityEffect,
                SendLeaveEffect,
            ]
        ),

        TransitionTrigger(
            DeedParticipantStateMachine.restore,
            effects=[
                RelatedTransitionEffect('contributions', EffortContributionStateMachine.reset),
                TransitionEffect(
                    DeedParticipantStateMachine.succeed,
                    conditions=[activity_did_start]
                ),
                FollowActivityEffect,
            ]
        ),

        TransitionTrigger(
            DeedParticipantStateMachine.reapply,
            effects=[
                RelatedTransitionEffect('contributions', EffortContributionStateMachine.reset),
                TransitionEffect(
                    DeedParticipantStateMachine.succeed,
                    conditions=[activity_did_start, ]
                ),
                FollowActivityEffect,
                SendJoinEffect,
                SyncRelatedEvent
            ]
        ),

        TransitionTrigger(
            DeedParticipantStateMachine.succeed,
            effects=[
                RelatedTransitionEffect('contributions', EffortContributionStateMachine.succeed),
            ]
        ),
    ]
