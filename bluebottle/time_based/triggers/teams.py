from bluebottle.fsm.effects import RelatedTransitionEffect, TransitionEffect
from bluebottle.fsm.triggers import (
    register,
    ModelChangedTrigger,
    TransitionTrigger,
    TriggerManager,
    ModelDeletedTrigger
)
from bluebottle.notifications.effects import NotificationEffect
from bluebottle.time_based.effects.teams import (
    CreateTeamRegistrationEffect,
    CreateCaptainTeamMemberEffect,
    CreateTeamSlotEffect,
    CreateTeamMemberSlotParticipantsEffect,
    DeleteTeamMemberSlotParticipantsEffect,
)
from bluebottle.time_based.messages import (
    TeamAddedNotification,
    ManagerTeamAddedOwnerNotification,
)
from bluebottle.time_based.messages.registrations import TeamJoinedNotification
from bluebottle.time_based.messages.teams import (
    CaptainTeamFullNotification,
    CaptainTeamReopenedNotification,
    CaptainTeamMemberJoinedNotification,
    ManagerTeamRemovedNotification,
    UserTeamMemberJoinedNotification,
    UserTeamRemovedNotification,
    UserTeamReAddedNotification,
    UserTeamWithdrewNotification,
    ManagerTeamWithdrewNotification,
    UserTeamScheduledNotification,
    UserTeamMemberScheduledNotification,
    CaptainTeamMemberWithdrewNotification,
    UserTeamMemberWithdrewNotification,
    UserTeamMemberTeamWithdrewNotification,
    CaptainTeamMemberRemovedNotification,
    UserTeamMemberRemovedNotification,
)
from bluebottle.time_based.messages.messages import TeamParticipantRemovedNotification
from bluebottle.time_based.messages.thank_you import TeamThankYouNotification
from bluebottle.time_based.models import Team, TeamMember
from bluebottle.time_based.states.participants import (
    TeamScheduleParticipantStateMachine,
)
from bluebottle.time_based.states.slots import TeamScheduleSlotStateMachine
from bluebottle.time_based.states.teams import TeamStateMachine, TeamMemberStateMachine


def added_by_admin(effect):
    """ The team was added by a staff member on behalf of the captain """
    user = effect.options.get('user')
    return bool(
        user and
        (not hasattr(effect.instance, 'user') or effect.instance.user != user) and
        (user.is_staff or user.is_superuser)
    )


def team_is_full(effect):
    """The team is full"""
    return bool(effect.instance.pk) and effect.instance.is_full


def team_is_not_full(effect):
    """The team is not full"""
    return bool(effect.instance.pk) and not effect.instance.is_full


def has_scheduled_slot(effect):
    """The team has a scheduled slot"""
    return effect.instance.has_scheduled_slot


def has_no_scheduled_slot(effect):
    """The team has no scheduled slot"""
    return not effect.instance.has_scheduled_slot


def team_has_scheduled_slot(effect):
    """The team has a scheduled slot"""
    return effect.instance.team.has_scheduled_slot


def team_has_no_scheduled_slot(effect):
    """The team has no scheduled slot"""
    return not effect.instance.team.has_scheduled_slot


def other_active_team_members(team_member):
    return team_member.team.team_members.filter(status='active').exclude(pk=team_member.pk).count()


def team_will_be_full(effect):
    """The team will be full"""
    limit = effect.instance.team.effective_participant_limit
    return limit is not None and other_active_team_members(effect.instance) + 1 >= limit


def team_will_not_be_full(effect):
    """The team will not be full"""
    limit = effect.instance.team.effective_participant_limit
    return limit is None or other_active_team_members(effect.instance) < limit


@register(Team)
class TeamTriggers(TriggerManager):
    def should_auto_accept(effect):
        """ Check if the team should be auto accepted """
        return (
            not effect.instance.activity.review or
            (
                hasattr(effect.instance, 'registration') and
                effect.instance.registration and
                effect.instance.registration.status == 'accepted'
            ) or
            added_by_admin(effect)
        )

    def no_review_needed(effect):
        """No review needed"""
        return not effect.instance.activity.review

    def is_captain(effect):
        """Is captain"""
        user = effect.options.get('user')
        return user and effect.instance.user_id == user.id

    def captain_has_other_team(effect):
        """Captain already started another team"""
        return Team.objects.filter(
            activity=effect.instance.activity,
            user=effect.instance.user
        ).exclude(pk=effect.instance.pk).exists()

    triggers = [
        TransitionTrigger(
            TeamStateMachine.succeed,
            effects=[
                NotificationEffect(TeamThankYouNotification),
            ],
        ),
        TransitionTrigger(
            TeamStateMachine.initiate,
            effects=[
                CreateTeamSlotEffect,
                CreateCaptainTeamMemberEffect,
                CreateTeamRegistrationEffect,
                TransitionEffect(
                    TeamStateMachine.accept, conditions=[should_auto_accept]
                ),
                NotificationEffect(
                    TeamAddedNotification, conditions=[added_by_admin]
                ),
                NotificationEffect(
                    ManagerTeamAddedOwnerNotification, conditions=[added_by_admin]
                ),
                NotificationEffect(
                    TeamJoinedNotification,
                    conditions=[no_review_needed, is_captain, captain_has_other_team]
                ),
            ],
        ),
        TransitionTrigger(
            TeamStateMachine.reject,
            effects=[
                RelatedTransitionEffect(
                    "team_members",
                    TeamMemberStateMachine.reject,
                ),
            ],
        ),
        TransitionTrigger(
            TeamStateMachine.accept,
            effects=[
                RelatedTransitionEffect(
                    "team_members",
                    TeamMemberStateMachine.accept,
                ),
                TransitionEffect(TeamStateMachine.lock, conditions=[team_is_full]),
            ],
        ),
        TransitionTrigger(
            TeamStateMachine.schedule,
            effects=[
                NotificationEffect(UserTeamScheduledNotification),
                NotificationEffect(UserTeamMemberScheduledNotification),
            ],
        ),
        TransitionTrigger(
            TeamStateMachine.schedule_full,
            effects=[
                NotificationEffect(UserTeamScheduledNotification),
                NotificationEffect(UserTeamMemberScheduledNotification),
            ],
        ),
        ModelChangedTrigger(
            'participant_limit',
            effects=[
                TransitionEffect(TeamStateMachine.lock, conditions=[team_is_full]),
                TransitionEffect(
                    TeamStateMachine.unlock, conditions=[team_is_not_full, has_no_scheduled_slot]
                ),
                TransitionEffect(
                    TeamStateMachine.unlock_scheduled, conditions=[team_is_not_full, has_scheduled_slot]
                ),
            ],
        ),
        TransitionTrigger(
            TeamStateMachine.lock,
            effects=[
                NotificationEffect(CaptainTeamFullNotification),
            ],
        ),
        TransitionTrigger(
            TeamStateMachine.unlock,
            effects=[
                NotificationEffect(CaptainTeamReopenedNotification),
            ],
        ),
        TransitionTrigger(
            TeamStateMachine.unlock_scheduled,
            effects=[
                NotificationEffect(CaptainTeamReopenedNotification),
            ],
        ),
        TransitionTrigger(
            TeamStateMachine.remove,
            effects=[
                RelatedTransitionEffect(
                    "slots",
                    TeamScheduleSlotStateMachine.auto_cancel,
                ),
                RelatedTransitionEffect(
                    "team_members",
                    TeamMemberStateMachine.auto_remove,
                ),
                NotificationEffect(UserTeamRemovedNotification),
                NotificationEffect(ManagerTeamRemovedNotification),
            ],
        ),
        TransitionTrigger(
            TeamStateMachine.readd,
            effects=[
                RelatedTransitionEffect(
                    "team_members",
                    TeamMemberStateMachine.readd,
                ),
                RelatedTransitionEffect(
                    "slots",
                    TeamScheduleSlotStateMachine.restore,
                ),
                NotificationEffect(UserTeamReAddedNotification),
                TransitionEffect(
                    TeamStateMachine.lock, conditions=[team_is_full], post_save=True, display=False
                ),
            ],
        ),
        TransitionTrigger(
            TeamStateMachine.cancel,
            effects=[
                RelatedTransitionEffect(
                    "slots",
                    TeamScheduleSlotStateMachine.cancel,
                ),
                RelatedTransitionEffect(
                    "team_members",
                    TeamMemberStateMachine.cancel,
                ),
            ],
        ),
        TransitionTrigger(
            TeamStateMachine.restore,
            effects=[
                RelatedTransitionEffect(
                    'slots',
                    TeamScheduleSlotStateMachine.restore,
                ),
                RelatedTransitionEffect(
                    'team_members',
                    TeamMemberStateMachine.restore,
                )
            ]
        ),
        TransitionTrigger(
            TeamStateMachine.withdraw,
            effects=[
                RelatedTransitionEffect(
                    'slots',
                    TeamScheduleSlotStateMachine.cancel,
                ),
                RelatedTransitionEffect(
                    "team_members",
                    TeamMemberStateMachine.auto_withdraw,
                ),
                NotificationEffect(UserTeamWithdrewNotification),
                NotificationEffect(ManagerTeamWithdrewNotification),
            ],
        ),
        TransitionTrigger(
            TeamStateMachine.rejoin,
            effects=[
                RelatedTransitionEffect(
                    'slots',
                    TeamScheduleSlotStateMachine.restore,
                ),
                RelatedTransitionEffect(
                    'team_members',
                    TeamMemberStateMachine.auto_reapply,
                ),
                # The team members re-apply in this same save, so the team can only be full
                # after it. post_save checks team_is_full then, instead of before the save.
                TransitionEffect(
                    TeamStateMachine.lock, conditions=[team_is_full], post_save=True, display=False
                ),
            ]
        ),
    ]


@register(TeamMember)
class TeamMemberTriggers(TriggerManager):
    def is_not_captain(self):
        return (
            self.instance.team.user != self.instance.user
        )

    triggers = [
        TransitionTrigger(
            TeamMemberStateMachine.initiate,
            effects=[
                CreateTeamMemberSlotParticipantsEffect,
                RelatedTransitionEffect(
                    "team", TeamStateMachine.lock, conditions=[team_will_be_full]
                ),
                NotificationEffect(
                    UserTeamMemberJoinedNotification,
                    conditions=[is_not_captain],
                ),
                NotificationEffect(
                    CaptainTeamMemberJoinedNotification,
                    conditions=[is_not_captain],
                ),
            ]
        ),
        TransitionTrigger(
            TeamMemberStateMachine.withdraw,
            effects=[
                RelatedTransitionEffect(
                    'participants',
                    TeamScheduleParticipantStateMachine.withdraw,
                ),
                NotificationEffect(
                    CaptainTeamMemberWithdrewNotification
                ),
                NotificationEffect(
                    UserTeamMemberWithdrewNotification
                ),
                RelatedTransitionEffect(
                    "team",
                    TeamStateMachine.unlock,
                    conditions=[team_will_not_be_full, team_has_no_scheduled_slot],
                ),
                RelatedTransitionEffect(
                    "team",
                    TeamStateMachine.unlock_scheduled,
                    conditions=[team_will_not_be_full, team_has_scheduled_slot],
                ),
            ],
        ),
        TransitionTrigger(
            TeamMemberStateMachine.reapply,
            effects=[
                RelatedTransitionEffect(
                    'participants',
                    TeamScheduleParticipantStateMachine.restore,
                ),
                RelatedTransitionEffect(
                    "team", TeamStateMachine.lock, conditions=[team_will_be_full]
                ),
            ]
        ),
        TransitionTrigger(
            TeamMemberStateMachine.cancel,
            effects=[
                RelatedTransitionEffect(
                    'participants',
                    TeamScheduleParticipantStateMachine.cancel,
                )
            ]
        ),
        TransitionTrigger(
            TeamMemberStateMachine.restore,
            effects=[
                RelatedTransitionEffect(
                    'participants',
                    TeamScheduleParticipantStateMachine.restore,
                )
            ]
        ),
        ModelDeletedTrigger(
            effects=[
                DeleteTeamMemberSlotParticipantsEffect,
                RelatedTransitionEffect(
                    "team",
                    TeamStateMachine.unlock,
                    conditions=[team_will_not_be_full, team_has_no_scheduled_slot],
                ),
                RelatedTransitionEffect(
                    "team",
                    TeamStateMachine.unlock_scheduled,
                    conditions=[team_will_not_be_full, team_has_scheduled_slot],
                ),
            ]
        ),
        TransitionTrigger(
            TeamMemberStateMachine.withdraw,
            effects=[
                RelatedTransitionEffect(
                    "participants",
                    TeamScheduleParticipantStateMachine.withdraw,
                ),
            ],
        ),
        TransitionTrigger(
            TeamMemberStateMachine.reapply,
            effects=[
                RelatedTransitionEffect(
                    "participants",
                    TeamScheduleParticipantStateMachine.reapply,
                ),
            ],
        ),
        TransitionTrigger(
            TeamMemberStateMachine.auto_withdraw,
            effects=[
                RelatedTransitionEffect(
                    "participants",
                    TeamScheduleParticipantStateMachine.withdraw,
                ),
                NotificationEffect(
                    UserTeamMemberTeamWithdrewNotification,
                    conditions=[is_not_captain],
                ),
            ],
        ),
        TransitionTrigger(
            TeamMemberStateMachine.auto_reapply,
            effects=[
                RelatedTransitionEffect(
                    "participants",
                    TeamScheduleParticipantStateMachine.reapply,
                ),
            ],
        ),
        TransitionTrigger(
            TeamMemberStateMachine.auto_remove,
            effects=[
                RelatedTransitionEffect(
                    "participants",
                    TeamScheduleParticipantStateMachine.auto_remove,
                ),
                NotificationEffect(
                    TeamParticipantRemovedNotification,
                    conditions=[is_not_captain],
                ),
            ],
        ),
        TransitionTrigger(
            TeamMemberStateMachine.remove,
            effects=[
                RelatedTransitionEffect(
                    "participants",
                    TeamScheduleParticipantStateMachine.auto_remove,
                ),
                NotificationEffect(
                    CaptainTeamMemberRemovedNotification
                ),
                NotificationEffect(
                    UserTeamMemberRemovedNotification
                ),
                RelatedTransitionEffect(
                    "team",
                    TeamStateMachine.unlock,
                    conditions=[team_will_not_be_full, team_has_no_scheduled_slot],
                ),
                RelatedTransitionEffect(
                    "team",
                    TeamStateMachine.unlock_scheduled,
                    conditions=[team_will_not_be_full, team_has_scheduled_slot],
                ),
            ],
        ),
        TransitionTrigger(
            TeamMemberStateMachine.readd,
            effects=[
                RelatedTransitionEffect(
                    "participants",
                    TeamScheduleParticipantStateMachine.readd,
                ),
                RelatedTransitionEffect(
                    "team", TeamStateMachine.lock, conditions=[team_will_be_full]
                ),
            ],
        ),
        TransitionTrigger(
            TeamMemberStateMachine.reject,
            effects=[
                RelatedTransitionEffect(
                    "participants",
                    TeamScheduleParticipantStateMachine.reject,
                ),
            ],
        ),
        TransitionTrigger(
            TeamMemberStateMachine.accept,
            effects=[
                RelatedTransitionEffect(
                    "participants",
                    TeamScheduleParticipantStateMachine.accept,
                ),
            ],
        ),
    ]
