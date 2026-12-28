from bluebottle.activities.messages.participant import InactiveParticipantAddedNotification
from bluebottle.activity_pub.effects import (
    SendJoinEffect, SendSupplierJoinEffect, SendAcceptEffect, SendLeaveEffect,
    SendRejectEffect, SyncRelatedEvent, SendRemoveEffect
)
from bluebottle.follow.effects import FollowActivityEffect, UnFollowActivityEffect
from bluebottle.fsm.effects import TransitionEffect, RelatedTransitionEffect
from bluebottle.fsm.triggers import ModelDeletedTrigger, TransitionTrigger, TriggerManager, register
from bluebottle.notifications.effects import NotificationEffect
from bluebottle.time_based.effects import LockFilledSlotsEffect
from bluebottle.time_based.effects.interests import DeleteInterestEffect
from bluebottle.time_based.effects.registrations import (
    CreateInitialPeriodicParticipantEffect,
    CreateParticipantEffect,
    AdjustInitialPeriodicParticipantEffect, CreateSlotParticipantEffect,
    RemovePeriodicParticipantsEffect,
)
from bluebottle.time_based.messages import (
    ParticipantAddedNotification,
    ManagerParticipantAddedOwnerNotification,
    TeamAddedNotification,
    ManagerTeamAddedOwnerNotification,
)
from bluebottle.time_based.messages.registrations import (
    ManagerRegistrationCreatedNotification,
    ManagerRegistrationCreatedReviewNotification,
    ManagerTeamRegistrationCreatedNotification,
    ManagerTeamRegistrationCreatedReviewNotification,
    TeamAppliedNotification,
    TeamJoinedNotification,
    UserRegistrationAcceptedNotification,
    UserTeamRegistrationAcceptedNotification,
    UserRegistrationRejectedNotification,
    UserRegistrationRemovedNotification,
    UserTeamRegistrationRejectedNotification,
    UserRegistrationRestartedNotification,
    UserRegistrationStoppedNotification,
    ManagerRegistrationStoppedNotification,
    ManagerRegistrationRestartedNotification, DeadlineUserAppliedNotification, DeadlineUserJoinedNotification,
    PeriodicUserAppliedNotification, PeriodicUserJoinedNotification, ScheduleUserAppliedNotification,
    ScheduleUserJoinedNotification, DateUserAppliedNotification, )
from bluebottle.time_based.models import (
    DeadlineRegistration,
    PeriodicRegistration,
    ScheduleRegistration,
    TeamScheduleRegistration,
    DateRegistration,
)
from bluebottle.time_based.states import (
    DeadlineParticipantStateMachine,
    RegistrationStateMachine,
    TeamStateMachine,
    ScheduleActivityStateMachine, )
from bluebottle.time_based.states.participants import (
    PeriodicParticipantStateMachine,
    RegistrationParticipantStateMachine,
    ScheduleParticipantStateMachine,
    TeamScheduleParticipantStateMachine,
)
from bluebottle.time_based.states.registrations import (
    PeriodicRegistrationStateMachine,
    ScheduleRegistrationStateMachine,
)
from bluebottle.time_based.states.states import PeriodicActivityStateMachine
from bluebottle.time_based.triggers.triggers import spots_taken_after_release


def review_needed(effect):
    """Review needed"""
    return effect.instance.activity.review


def no_review_needed(effect):
    """No review needed"""
    return not effect.instance.activity.review


def is_user(effect):
    """Is user"""
    user = effect.options.get("user")
    return user and effect.instance.user_id == user.id


def is_remote(effect):
    """Is remote participant"""
    return bool(effect.instance.remote_user_id)


def is_local_activity(effect):
    """Is local activity"""
    return not effect.instance.activity.is_adopted


def is_user_or_remote(effect):
    """Registration was submitted by the participant (local or remote)"""
    return (
        is_user(effect) and not effect.instance.activity.is_adopted
    ) or is_remote(effect)


def is_admin(effect):
    """Is not user"""
    user = effect.options.get("user")
    return (
        user and effect.instance.user_id and effect.instance.user != user and (user.is_staff or user.is_superuser)
    )


def is_manager(effect):
    """Is an activity manager or staff member, not the user"""
    user = effect.options.get("user")
    return bool(user) and effect.instance.user != user and (
        user.is_staff or user.is_superuser or user in effect.instance.activity.owners
    )


def participant_is_active(effect):
    from bluebottle.members.models import MemberPlatformSettings
    settings = MemberPlatformSettings.load()
    return settings.closed or effect.instance.user.is_active


def participant_is_inactive(effect):
    return not participant_is_active(effect)


class RegistrationTriggers(TriggerManager):

    triggers = [
        TransitionTrigger(
            RegistrationStateMachine.initiate,
            effects=[
                DeleteInterestEffect,
                TransitionEffect(
                    RegistrationStateMachine.auto_accept,
                    conditions=[
                        no_review_needed,
                        is_user_or_remote
                    ]
                ),
                TransitionEffect(
                    RegistrationStateMachine.add,
                    conditions=[
                        is_admin,
                        is_local_activity
                    ]
                ),
                SyncRelatedEvent
            ]
        ),
        TransitionTrigger(
            RegistrationStateMachine.auto_accept,
            effects=[
                FollowActivityEffect,
                SendAcceptEffect,
            ]
        ),
        TransitionTrigger(
            RegistrationStateMachine.accept,
            effects=[
                RelatedTransitionEffect(
                    'unreviewed_participants',
                    RegistrationParticipantStateMachine.accept,
                ),
                FollowActivityEffect,
                SendAcceptEffect,
            ],
        ),
        TransitionTrigger(
            RegistrationStateMachine.auto_accept,
            effects=[
                RelatedTransitionEffect(
                    "participants",
                    RegistrationParticipantStateMachine.accept,
                ),
            ]
        ),
        TransitionTrigger(
            RegistrationStateMachine.auto_accept,
            effects=[
                RelatedTransitionEffect(
                    'participants',
                    RegistrationParticipantStateMachine.accept,
                ),
            ]
        ),
        TransitionTrigger(
            RegistrationStateMachine.restore,
            effects=[
                TransitionEffect(
                    RegistrationStateMachine.accept,
                    conditions=[no_review_needed]
                ),
            ]
        ),
        TransitionTrigger(
            RegistrationStateMachine.reject,
            effects=[
                RelatedTransitionEffect(
                    'participants',
                    RegistrationParticipantStateMachine.reject,
                ),
                UnFollowActivityEffect,
                SendRejectEffect
            ]
        ),

        TransitionTrigger(
            RegistrationStateMachine.withdraw,
            effects=[
                RelatedTransitionEffect(
                    'participants',
                    RegistrationParticipantStateMachine.withdraw,
                ),
                UnFollowActivityEffect,
            ]
        ),
    ]


def _is_registration_withdraw_trigger(trigger):
    return (
        isinstance(trigger, TransitionTrigger)
        and trigger.transition == RegistrationStateMachine.withdraw
    )


@register(DeadlineRegistration)
class DeadlineRegistrationTriggers(RegistrationTriggers):
    triggers = RegistrationTriggers.triggers + [
        TransitionTrigger(
            RegistrationStateMachine.initiate,
            effects=[
                CreateParticipantEffect,
                NotificationEffect(
                    ManagerRegistrationCreatedReviewNotification,
                    conditions=[review_needed, is_user],
                ),
                NotificationEffect(
                    DeadlineUserAppliedNotification, conditions=[review_needed, is_user]
                ),
                NotificationEffect(
                    ManagerRegistrationCreatedNotification,
                    conditions=[no_review_needed, is_user],
                ),
                NotificationEffect(
                    DeadlineUserJoinedNotification, conditions=[no_review_needed, is_user]
                ),
                SendJoinEffect
            ]
        ),
        TransitionTrigger(
            RegistrationStateMachine.add,
            effects=[
                NotificationEffect(
                    ParticipantAddedNotification,
                    conditions=[participant_is_active]
                ),
                NotificationEffect(
                    InactiveParticipantAddedNotification,
                    conditions=[participant_is_inactive]
                ),
                NotificationEffect(
                    ManagerParticipantAddedOwnerNotification,
                ),
                SendJoinEffect,
            ],
        ),
        TransitionTrigger(
            RegistrationStateMachine.accept,
            effects=[
                RelatedTransitionEffect(
                    "participants",
                    DeadlineParticipantStateMachine.accept,
                ),
                NotificationEffect(
                    UserRegistrationAcceptedNotification,
                ),
            ],
        ),
        TransitionTrigger(
            RegistrationStateMachine.auto_accept,
            effects=[
                RelatedTransitionEffect(
                    "participants",
                    DeadlineParticipantStateMachine.accept,
                ),
            ],
        ),
        TransitionTrigger(
            RegistrationStateMachine.reject,
            effects=[
                NotificationEffect(
                    UserRegistrationRejectedNotification,
                ),
            ],
        ),
    ]


@register(PeriodicRegistration)
class PeriodicRegistrationTriggers(RegistrationTriggers):
    def activity_no_spots_left(effect):
        """Activity has spots available after this effect"""
        if not effect.instance.activity.capacity:
            return False
        accepted = effect.instance.activity.registrations.filter(
            status="accepted"
        ).count()
        return effect.instance.activity.capacity <= accepted + 1

    def activity_spots_left(effect):
        """Activity has spots available after this effect"""
        if not effect.instance.activity.capacity:
            return True
        accepted = effect.instance.activity.registrations.filter(
            status="accepted"
        )
        return effect.instance.activity.capacity > spots_taken_after_release(
            accepted, effect.instance
        )

    triggers = RegistrationTriggers.triggers + [
        TransitionTrigger(
            RegistrationStateMachine.initiate,
            effects=[
                CreateInitialPeriodicParticipantEffect,
                NotificationEffect(
                    ManagerRegistrationCreatedReviewNotification,
                    conditions=[review_needed, is_user],
                ),
                NotificationEffect(
                    PeriodicUserAppliedNotification, conditions=[review_needed, is_user]
                ),
                NotificationEffect(
                    ManagerRegistrationCreatedNotification,
                    conditions=[no_review_needed, is_user],
                ),
                NotificationEffect(
                    PeriodicUserJoinedNotification, conditions=[no_review_needed, is_user]
                ),
                SendJoinEffect
            ],
        ),
        TransitionTrigger(
            RegistrationStateMachine.add,
            effects=[
                NotificationEffect(
                    ParticipantAddedNotification,
                    conditions=[participant_is_active]
                ),
                NotificationEffect(
                    InactiveParticipantAddedNotification,
                    conditions=[participant_is_inactive]
                ),
                NotificationEffect(
                    ManagerParticipantAddedOwnerNotification,
                ),
            ],
        ),
        TransitionTrigger(
            PeriodicRegistrationStateMachine.auto_accept,
            effects=[
                RelatedTransitionEffect(
                    "activity",
                    PeriodicActivityStateMachine.lock,
                    conditions=[activity_no_spots_left],
                ),
                AdjustInitialPeriodicParticipantEffect,
            ],
        ),
        TransitionTrigger(
            PeriodicRegistrationStateMachine.add,
            effects=[
                RelatedTransitionEffect(
                    "activity",
                    PeriodicActivityStateMachine.lock,
                    conditions=[activity_no_spots_left],
                ),
                AdjustInitialPeriodicParticipantEffect,
            ],
        ),
        TransitionTrigger(
            PeriodicRegistrationStateMachine.accept,
            effects=[
                RelatedTransitionEffect(
                    "activity",
                    PeriodicActivityStateMachine.lock,
                    conditions=[activity_no_spots_left],
                ),
                AdjustInitialPeriodicParticipantEffect,
                RelatedTransitionEffect(
                    "participants",
                    PeriodicParticipantStateMachine.accept,
                ),
                NotificationEffect(
                    UserRegistrationAcceptedNotification,
                ),
            ],
        ),
        TransitionTrigger(
            PeriodicRegistrationStateMachine.reject,
            effects=[
                RelatedTransitionEffect(
                    "activity",
                    PeriodicActivityStateMachine.unlock,
                    conditions=[activity_spots_left],
                ),
                NotificationEffect(
                    UserRegistrationRejectedNotification,
                ),
            ],
        ),
        TransitionTrigger(
            PeriodicRegistrationStateMachine.start,
            effects=[
                NotificationEffect(UserRegistrationRestartedNotification),
                NotificationEffect(ManagerRegistrationRestartedNotification),
                RelatedTransitionEffect(
                    "activity",
                    PeriodicActivityStateMachine.lock,
                    conditions=[activity_no_spots_left],
                ),
                SendJoinEffect,
                SyncRelatedEvent
            ],
        ),
        TransitionTrigger(
            PeriodicRegistrationStateMachine.stop,
            effects=[
                NotificationEffect(UserRegistrationStoppedNotification),
                NotificationEffect(ManagerRegistrationStoppedNotification),
                RelatedTransitionEffect(
                    "activity",
                    PeriodicActivityStateMachine.unlock,
                    conditions=[activity_spots_left],
                ),
                SendLeaveEffect,
                SyncRelatedEvent,
                RelatedTransitionEffect(
                    "unfinished_participants",
                    PeriodicParticipantStateMachine.auto_remove,
                ),
            ],
        ),

        TransitionTrigger(
            PeriodicRegistrationStateMachine.remove,
            effects=[
                UnFollowActivityEffect,
                NotificationEffect(UserRegistrationRemovedNotification),
                RelatedTransitionEffect(
                    "activity",
                    PeriodicActivityStateMachine.unlock,
                    conditions=[activity_spots_left],
                ),
                RelatedTransitionEffect(
                    "participants",
                    PeriodicParticipantStateMachine.auto_remove,
                ),
                SendRemoveEffect
            ],
        ),
        TransitionTrigger(
            PeriodicRegistrationStateMachine.restore,
            effects=[
                NotificationEffect(UserRegistrationRestartedNotification),
                NotificationEffect(ManagerRegistrationRestartedNotification),
                RelatedTransitionEffect(
                    "participants",
                    PeriodicParticipantStateMachine.restore,
                ),
                RelatedTransitionEffect(
                    "activity",
                    PeriodicActivityStateMachine.lock,
                    conditions=[activity_no_spots_left],
                ),
                SendJoinEffect,
                SendSupplierJoinEffect,
                SyncRelatedEvent
            ],
        ),

        ModelDeletedTrigger(
            effects=[
                RemovePeriodicParticipantsEffect,
            ]
        ),
    ]


@register(ScheduleRegistration)
class ScheduleRegistrationTriggers(RegistrationTriggers):
    def activity_no_spots_left(effect):
        """Activity has no spots left after this effect"""
        if not effect.instance.activity.capacity:
            return False

        accepted = effect.instance.activity.registrations.filter(
            status="accepted"
        ).count()

        return effect.instance.activity.capacity <= accepted + 1

    def activity_spots_left(effect):
        """Activity has spots available after this effect"""
        if not effect.instance.activity.capacity:
            return True

        accepted = effect.instance.activity.registrations.filter(
            status="accepted"
        )
        return effect.instance.activity.capacity > spots_taken_after_release(
            accepted, effect.instance
        )

    triggers = RegistrationTriggers.triggers + [
        TransitionTrigger(
            RegistrationStateMachine.initiate,
            effects=[
                CreateParticipantEffect,
                NotificationEffect(
                    ManagerRegistrationCreatedReviewNotification,
                    conditions=[review_needed, is_user],
                ),
                NotificationEffect(
                    ScheduleUserAppliedNotification, conditions=[review_needed, is_user]
                ),
                NotificationEffect(
                    ManagerRegistrationCreatedNotification,
                    conditions=[no_review_needed, is_user],
                ),
                NotificationEffect(
                    ScheduleUserJoinedNotification, conditions=[no_review_needed, is_user]
                ),
                SendJoinEffect
            ],
        ),
        TransitionTrigger(
            RegistrationStateMachine.add,
            effects=[
                NotificationEffect(
                    ParticipantAddedNotification,
                    conditions=[participant_is_active]
                ),
                NotificationEffect(
                    InactiveParticipantAddedNotification,
                    conditions=[participant_is_inactive]
                ),
                NotificationEffect(
                    ManagerParticipantAddedOwnerNotification,
                ),
                RelatedTransitionEffect(
                    "activity",
                    ScheduleActivityStateMachine.lock,
                    conditions=[activity_no_spots_left],
                ),
            ],
        ),
        TransitionTrigger(
            RegistrationStateMachine.accept,
            effects=[
                RelatedTransitionEffect(
                    "participants",
                    ScheduleParticipantStateMachine.accept,
                ),
                RelatedTransitionEffect(
                    "activity",
                    ScheduleActivityStateMachine.lock,
                    conditions=[activity_no_spots_left],
                ),
                NotificationEffect(
                    UserRegistrationAcceptedNotification,
                ),
            ],
        ),
        TransitionTrigger(
            ScheduleRegistrationStateMachine.auto_accept,
            effects=[
                RelatedTransitionEffect(
                    "participants",
                    ScheduleParticipantStateMachine.accept,
                ),
                RelatedTransitionEffect(
                    "activity",
                    ScheduleActivityStateMachine.lock,
                    conditions=[activity_no_spots_left],
                ),
            ],
        ),
        TransitionTrigger(
            RegistrationStateMachine.reject,
            effects=[
                RelatedTransitionEffect(
                    "participants",
                    ScheduleParticipantStateMachine.reject,
                ),
                RelatedTransitionEffect(
                    "activity",
                    ScheduleActivityStateMachine.unlock,
                    conditions=[activity_spots_left],
                ),
                NotificationEffect(
                    UserRegistrationRejectedNotification,
                ),
            ],
        ),
    ]


@register(TeamScheduleRegistration)
class TeamScheduleRegistrationTriggers(RegistrationTriggers):
    def activity_no_spots_left(effect):
        """Activity has spots available after this effect"""
        if not effect.instance.activity.capacity:
            return False

        accepted = effect.instance.activity.registrations.filter(
            status="accepted"
        ).count()

        return effect.instance.activity.capacity <= accepted + 1

    def activity_spots_left(effect):
        """Activity has spots available after this effect"""
        if not effect.instance.activity.capacity:
            return True

        accepted = effect.instance.activity.registrations.filter(
            status="accepted"
        )
        return effect.instance.activity.capacity > spots_taken_after_release(
            accepted, effect.instance
        )

    triggers = RegistrationTriggers.triggers + [
        TransitionTrigger(
            RegistrationStateMachine.initiate,
            effects=[
                NotificationEffect(
                    ManagerTeamRegistrationCreatedReviewNotification,
                    conditions=[review_needed, is_user],
                ),
                NotificationEffect(
                    ManagerTeamRegistrationCreatedNotification,
                    conditions=[no_review_needed, is_user],
                ),
                NotificationEffect(
                    TeamAppliedNotification, conditions=[review_needed, is_user]
                ),
                NotificationEffect(
                    TeamJoinedNotification, conditions=[no_review_needed, is_user]
                ),
            ],
        ),
        TransitionTrigger(
            RegistrationStateMachine.add,
            effects=[
                NotificationEffect(
                    TeamAddedNotification,
                ),
                NotificationEffect(
                    ManagerTeamAddedOwnerNotification,
                ),
            ],
        ),
        TransitionTrigger(
            RegistrationStateMachine.accept,
            effects=[
                RelatedTransitionEffect(
                    "teams",
                    TeamStateMachine.accept,
                ),
                RelatedTransitionEffect(
                    "participants",
                    TeamScheduleParticipantStateMachine.accept,
                ),
                RelatedTransitionEffect(
                    "activity",
                    ScheduleActivityStateMachine.lock,
                    conditions=[activity_no_spots_left],
                ),
                NotificationEffect(
                    UserTeamRegistrationAcceptedNotification,
                ),
            ],
        ),
        TransitionTrigger(
            ScheduleRegistrationStateMachine.auto_accept,
            effects=[
                RelatedTransitionEffect(
                    "teams",
                    TeamStateMachine.accept,
                ),
                RelatedTransitionEffect(
                    "activity",
                    ScheduleActivityStateMachine.lock,
                    conditions=[activity_no_spots_left],
                ),
            ],
        ),
        TransitionTrigger(
            ScheduleRegistrationStateMachine.add,
            effects=[
                RelatedTransitionEffect(
                    "teams",
                    TeamStateMachine.accept,
                ),
                RelatedTransitionEffect(
                    "activity",
                    ScheduleActivityStateMachine.lock,
                    conditions=[activity_no_spots_left],
                ),
            ],
        ),
        TransitionTrigger(
            RegistrationStateMachine.reject,
            effects=[
                RelatedTransitionEffect(
                    "teams",
                    TeamStateMachine.reject,
                ),
                RelatedTransitionEffect(
                    "participants",
                    TeamScheduleParticipantStateMachine.reject,
                ),
                RelatedTransitionEffect(
                    "activity",
                    ScheduleActivityStateMachine.unlock,
                    conditions=[activity_spots_left],
                ),
                NotificationEffect(
                    UserTeamRegistrationRejectedNotification,
                ),
            ],
        ),
    ]


@register(DateRegistration)
class DateRegistrationTriggers(RegistrationTriggers):
    triggers = [
        trigger
        for trigger in RegistrationTriggers.triggers
        if not _is_registration_withdraw_trigger(trigger)
    ] + [
        TransitionTrigger(
            RegistrationStateMachine.withdraw,
            effects=[
                RelatedTransitionEffect(
                    'withdrawable_participants',
                    RegistrationParticipantStateMachine.withdraw,
                ),
                UnFollowActivityEffect,
            ]
        ),
        TransitionTrigger(
            RegistrationStateMachine.initiate,
            effects=[
                TransitionEffect(
                    RegistrationStateMachine.add,
                    conditions=[is_manager, is_local_activity]
                ),
                NotificationEffect(
                    ManagerRegistrationCreatedReviewNotification,
                    conditions=[review_needed, is_user_or_remote],
                ),
                NotificationEffect(
                    DateUserAppliedNotification,
                    conditions=[
                        review_needed,
                        is_user
                    ]
                ),
                SendJoinEffect
            ]
        ),
        TransitionTrigger(
            RegistrationStateMachine.add,
            effects=[
                CreateSlotParticipantEffect,
                NotificationEffect(
                    ParticipantAddedNotification,
                ),
                NotificationEffect(
                    ManagerParticipantAddedOwnerNotification,
                ),
            ],
        ),
        TransitionTrigger(
            RegistrationStateMachine.accept,
            effects=[
                NotificationEffect(
                    UserRegistrationAcceptedNotification,
                ),
            ],
        ),
        TransitionTrigger(
            RegistrationStateMachine.auto_accept,
            effects=[
                LockFilledSlotsEffect,
            ],
        ),
        TransitionTrigger(
            RegistrationStateMachine.reject,
            effects=[
                NotificationEffect(
                    UserRegistrationRejectedNotification,
                ),
            ],
        ),
    ]
