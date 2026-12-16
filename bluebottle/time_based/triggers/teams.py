from bluebottle.fsm.effects import RelatedTransitionEffect, TransitionEffect
from bluebottle.fsm.triggers import (
    register,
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
            ],
        ),
        TransitionTrigger(
            TeamMemberStateMachine.reapply,
            effects=[
                RelatedTransitionEffect(
                    'participants',
                    TeamScheduleParticipantStateMachine.restore,
                )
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
            ],
        ),
        TransitionTrigger(
            TeamMemberStateMachine.readd,
            effects=[
                RelatedTransitionEffect(
                    "participants",
                    TeamScheduleParticipantStateMachine.readd,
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
