from django.utils.functional import cached_property
from django.utils.safestring import mark_safe
from django.utils.translation import gettext as _

from bluebottle.fsm.effects import Effect
from bluebottle.notifications.effects import BaseNotificationEffect, NotificationEffect
from bluebottle.time_based.messages.teams import (
    UserTeamMemberScheduledNotification,
    UserTeamScheduledNotification,
)
from bluebottle.time_based.models import ScheduleActivity, TeamScheduleRegistration, TeamMember, TeamScheduleSlot


class CreateTeamRegistrationEffect(Effect):
    title = _('Create registration for this team')
    template = 'admin/create_team_registration.html'

    def without_registration(self):
        return not self.instance.registration

    def get_registration_model(self):
        if isinstance(self.instance.activity, ScheduleActivity):
            return TeamScheduleRegistration
        raise ValueError(f'No registration defined for activity model {self.instance.activity.__class__.__name__}')

    def post_save(self, **kwargs):
        registration = self.instance.activity.registrations.filter(
            user=self.instance.user
        ).first()

        if not registration:
            registration = self.get_registration_model().objects.create(
                activity=self.instance.activity,
                user=self.instance.user,
                status='accepted'
            )

        self.instance.registration = registration
        self.instance.save()

    conditions = [
        without_registration
    ]


class CreateCaptainTeamMemberEffect(Effect):
    title = _('Create team member for the team captain')
    template = 'admin/create_captain_team_member.html'

    def without_team_members(self):
        return not self.instance.pk or not self.instance.team_members.exists()

    def post_save(self, **kwargs):
        TeamMember.objects.create(
            team=self.instance,
            user=self.instance.user,
        )

    conditions = [
        without_team_members
    ]


class CreateTeamSlotEffect(Effect):
    title = _('Create slot for this team')
    template = 'admin/create_team_slot.html'

    def without_slot(self):
        return not self.instance.pk or not self.instance.slots.exists()

    def get_slot_model(self):
        if isinstance(self.instance.activity, ScheduleActivity):
            return TeamScheduleSlot
        raise ValueError(f'No slot defined for activity model {self.instance.activity.__class__.__name__}')

    def post_save(self, **kwargs):
        activity = self.instance.activity
        self.get_slot_model().objects.create(
            activity=activity,
            is_online=activity.is_online,
            location_id=activity.location_id,
            location_hint=activity.location_hint,
            duration=activity.duration,
            online_meeting_url=activity.online_meeting_url,
            team=self.instance
        )

    conditions = [
        without_slot
    ]


class CreateTeamMemberSlotParticipantsEffect(Effect):
    title = _('Create participants for this team member')
    template = 'admin/create_team_member_slot_participants.html'

    def post_save(self, **kwargs):
        team_member = self.instance
        for slot in self.instance.team.slots.filter(status__in=['new', 'running', 'scheduled', 'finished']).all():
            slot.participants.get_or_create(
                user=team_member.user,
                team_member=team_member,
                activity=slot.activity,
                registration=self.instance.team.registration,
            )


class DeleteTeamMemberSlotParticipantsEffect(Effect):
    title = _('Delete participants for this team member')
    template = 'admin/delete_team_member_slot_participants.html'

    def post_save(self, **kwargs):
        team_member = self.instance
        team_member.participants.all().delete()


class LockFullTeamEffect(Effect):
    title = _('Lock the team if it is full')
    display = False

    def post_save(self, **kwargs):
        if self.instance.status in ('accepted', 'scheduled') and self.instance.is_full:
            self.instance.states.lock(save=True)

    def __str__(self):
        return _('Lock the team if it is full')


class LockFullTeamsEffect(Effect):
    title = _('Lock full teams')
    template = 'admin/lock_full_teams.html'

    @property
    def display(self):
        return len(self.teams)

    @property
    def teams(self):
        return [team for team in self.instance.teams.filter(status__in=['accepted', 'scheduled']) if team.is_full]

    def post_save(self, **kwargs):
        for team in self.teams:
            team.states.lock(save=True)

    def __str__(self):
        return _('Lock full teams')


class UnlockTeamsEffect(Effect):
    title = _('Unlock teams')
    template = 'admin/unlock_teams.html'

    @property
    def display(self):
        return len(self.teams)

    @property
    def teams(self):
        return [team for team in self.instance.teams.filter(status='full') if not team.is_full]

    def post_save(self, **kwargs):
        for team in self.teams:
            if team.has_scheduled_slot:
                team.states.unlock_scheduled(save=True)
            else:
                team.states.unlock(save=True)

    def __str__(self):
        return _('Unlock teams')


def slot_team_is_full(effect):
    """The team is full"""
    return effect.instance.team.status == 'full'


class SendFullTeamScheduledNotificationsEffect(BaseNotificationEffect):
    title = _('Tell the members of a full team that it is scheduled')
    conditions = [slot_team_is_full]

    @cached_property
    def notifications(self):
        notifications = [
            NotificationEffect(message)(self.instance.team, **self.options)
            for message in (UserTeamScheduledNotification, UserTeamMemberScheduledNotification)
        ]
        return [notification for notification in notifications if notification.is_valid]

    @property
    def is_valid(self):
        return all(condition(self) for condition in self.conditions) and bool(self.notifications)

    @property
    def description(self):
        return self.title

    @classmethod
    def render(cls, effects):
        return mark_safe(''.join(
            notification.render([notification])
            for effect in effects
            for notification in effect.notifications
        ))

    def post_save(self, **kwargs):
        for notification in self.notifications:
            notification.post_save()

    def to_html(self):
        return str(self)

    def __repr__(self):
        return '<Effect: Tell the members of a full team that it is scheduled>'

    def __str__(self):
        return _('Tell the members of a full team that it is scheduled')
