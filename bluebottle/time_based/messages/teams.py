from django.utils.translation import pgettext_lazy as pgettext

from bluebottle.activities.ical import ActivityIcal
from bluebottle.activities.messages.base import BaseParticipantNotification
from bluebottle.notifications.messages import TransitionMessage
from bluebottle.time_based.messages import get_slot_info


class TeamNotification(TransitionMessage):
    context = {
        "title": "activity.title",
    }

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url() + f"?teamId={self.obj.pk}"

    action_title = pgettext("platform-email", "Open your team")

    class Meta:
        abstract = True


class ManagerTeamNotification(TeamNotification):
    context = {
        **TeamNotification.context,
        "name": "user.full_name",
    }

    def get_recipients(self):
        """manager"""
        return [self.obj.activity.owner]

    class Meta:
        abstract = True


class ManagerTeamRemovedNotification(ManagerTeamNotification):
    """
    A participant removed notify owner
    """

    subject = pgettext("platform-email", 'A team has been removed from your activity "{title}"')
    template = "messages/teams/manager_team_removed"


class ManagerTeamWithdrewNotification(ManagerTeamNotification):
    """
    A participant withdrew from your activity
    """

    subject = pgettext("platform-email", 'A team has withdrawn from your activity "{title}"')
    template = "messages/teams/manager_team_withdrew"


class CaptainTeamNotification(TeamNotification):
    def get_recipients(self):
        """team captain"""
        return [self.obj.user]

    class Meta:
        abstract = True


class CaptainTeamFullNotification(CaptainTeamNotification):
    """
    The team reached its participant limit
    """

    subject = pgettext("platform-email", 'Your team for the activity "{title}" is full')
    template = "messages/teams/captain_team_full"
    context = {
        **CaptainTeamNotification.context,
        "team_name": "name",
    }

    action_title = pgettext("platform-email", "View team")

    def get_context(self, recipient):
        context = super().get_context(recipient)
        slot = self.obj.slots.filter(status__in=["scheduled", "running"]).first()
        if slot:
            context["slot"] = get_slot_info(slot)
        return context


class CaptainTeamReopenedNotification(CaptainTeamNotification):
    """
    A place opened up in the team
    """

    subject = pgettext("platform-email", 'Your team for the activity "{title}" has re-opened')
    template = "messages/teams/captain_team_reopened"
    context = {
        **CaptainTeamNotification.context,
        "team_name": "name",
    }

    action_title = pgettext("platform-email", "View team")

    def get_context(self, recipient):
        context = super().get_context(recipient)
        slot = self.obj.slots.filter(status__in=["scheduled", "running"]).first()
        if slot:
            context["slot"] = get_slot_info(slot)
        return context


class UserTeamNotification(BaseParticipantNotification):
    context = {
        "title": "activity.title",
        "name": "user.full_name",
    }

    class Meta:
        abstract = True


class UserTeamRemovedNotification(UserTeamNotification):
    """
    The participant was removed from the activity
    """

    subject = pgettext("platform-email", 'Your team was removed from the activity "{title}"')
    template = "messages/teams/user_team_removed"
    link_to_overview = True


class UserTeamWithdrewNotification(UserTeamNotification):
    """
    Team withdrew from activity
    """

    subject = pgettext("platform-email", 'You withdrew your team from the activity "{title}"')
    template = "messages/teams/user_team_withdrew"


class UserTeamScheduledNotification(UserTeamNotification):
    """
    Team is scheduled for activity
    """

    subject = pgettext(
        "platform-email", 'Your team has been scheduled for the activity "{title}"'
    )
    template = "messages/teams/user_team_scheduled"

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url() + f"?teamId={self.obj.pk}"

    action_title = pgettext("platform-email", "View team")

    def get_slot(self):
        return self.obj.slots.first()

    def attachments(self, recipient=None):
        return [ActivityIcal(self.get_slot()).to_attachment()]

    def get_context(self, recipient):
        context = super().get_context(recipient)
        context["slot"] = get_slot_info(self.get_slot())
        return context


class CaptainTeamMemberNotification(TransitionMessage):
    context = {
        "title": "team.activity.title",
        "name": "user.full_name",
    }

    @property
    def action_link(self):
        return self.obj.team.activity.get_absolute_url() + f"?teamId={self.obj.team.pk}"

    action_title = pgettext("platform-email", "Open your team")

    def get_recipients(self):
        """manager"""
        return [self.obj.team.user]

    class Meta:
        abstract = True


class CaptainTeamMemberJoinedNotification(CaptainTeamMemberNotification):
    """
    A team member joined notify owner
    """

    subject = pgettext("platform-email", "Someone has joined your team on {site_name}")
    template = "messages/teams/captain_teammember_joined"


class CaptainTeamMemberRemovedNotification(CaptainTeamMemberNotification):
    """
    A team member removed notify owner
    """

    subject = pgettext(
        "platform-email",
        'A participant has been removed from your team for the activity "{title}"',
    )
    template = "messages/teams/captain_teammember_removed"


class CaptainTeamMemberWithdrewNotification(CaptainTeamMemberNotification):
    """
    A team member withdrew from your team
    """

    subject = pgettext(
        "platform-email", 'A participant has withdrawn from your team for the activity "{title}"'
    )
    template = "messages/teams/captain_teammember_withdrew"


class UserTeamMemberNotification(TransitionMessage):
    context = {
        "title": "team.activity.title",
        "name": "team.user.full_name",
    }

    @property
    def action_link(self):
        return self.obj.team.activity.get_absolute_url() + f"?teamId={self.obj.team.pk}"

    action_title = pgettext("platform-email", "View team")

    def get_recipients(self):
        """participant"""
        return [self.obj.user]

    class Meta:
        abstract = True


class UserTeamMemberJoinedNotification(UserTeamMemberNotification):
    """
    The participant joined your team
    """

    subject = pgettext("platform-email", "You are now part of {name}'s team on {site_name}")
    template = "messages/teams/user_teammember_joined"


class UserTeamMemberRemovedNotification(UserTeamMemberNotification):
    """
    The participant was removed from the activity
    """

    subject = pgettext(
        "platform-email", 'You have been removed from {name}\'s team for the activity "{title}"'
    )
    template = "messages/teams/user_teammember_removed"


class UserTeamMemberWithdrewNotification(UserTeamMemberNotification):
    """
    The participant was removed from the team
    """

    subject = pgettext(
        "platform-email", 'You have withdrawn from {name}\'s team for the activity "{title}"'
    )
    template = "messages/teams/user_teammember_withdrew"


class UserTeamMemberTeamWithdrewNotification(UserTeamMemberNotification):
    """
    The team of the participant withdrew from the activity
    """

    subject = pgettext(
        "platform-email", 'Your team has withdrawn from the activity "{title}"'
    )
    template = "messages/teams/user_teammember_team_withdrew"
    link_to_overview = True


class UserTeamMemberScheduledNotification(UserTeamScheduledNotification):
    """
    Your team has been scheduled for activity
    """

    template = "messages/teams/user_teammember_scheduled"

    def get_recipients(self):
        """team members"""
        return [
            team_member.user for team_member in
            self.obj.team_members.filter(status='active').exclude(user=self.obj.user)
            if team_member.user
        ]


class UserTeamDetailsChangedNotification(TransitionMessage):
    """
    The date/time for your team has been changed
    """

    subject = pgettext(
        "platform-email", 'The date or location for your team has been changed for the activity "{title}"'
    )

    template = "messages/teams/user_teamslot_changed"

    def get_context(self, recipient):
        context = super().get_context(recipient)
        context["slot"] = get_slot_info(self.obj.team.slots.first())
        context["name"] = recipient.first_name
        return context

    context = {
        "title": "activity.title",
    }

    def attachments(self, recipient=None):
        if self.obj.start:
            return [ActivityIcal(self.obj).to_attachment()]
        return []

    @property
    def action_link(self):
        team = self.obj.team
        activity = team.activity
        return activity.get_absolute_url() + f"?teamId={team.pk}"

    action_title = pgettext("platform-email", "View team")

    def get_recipients(self):
        """participants"""
        captain = self.obj.team.user
        participants = self.obj.accepted_participants.exclude(user=captain).all()
        return [p.user for p in participants]


class CaptainTeamDetailsChangedNotification(TransitionMessage):
    """
    The date/time for your team has been changed.
    """

    subject = pgettext(
        "platform-email", 'The date or location for your team has been changed for the activity "{title}"'
    )

    template = "messages/teams/user_teamslot_changed"

    def get_context(self, recipient):
        context = super().get_context(recipient)
        context["slot"] = get_slot_info(self.obj.team.slots.first())
        context["name"] = recipient.first_name
        return context

    context = {
        "title": "activity.title",
    }

    def attachments(self, recipient=None):
        if self.obj.start:
            return [ActivityIcal(self.obj).to_attachment()]
        return []

    @property
    def action_link(self):
        team = self.obj.team
        activity = team.activity
        return activity.get_absolute_url() + f"?teamId={team.pk}"

    action_title = pgettext("platform-email", "View team")

    def get_recipients(self):
        """team captain"""
        return [self.obj.team.user]


class CaptainTeamUnscheduledNotification(TransitionMessage):
    """
    The date for your team has been removed
    """

    subject = pgettext(
        "platform-email", 'Your team has been unscheduled for the activity "{title}"'
    )

    template = "messages/teams/user_team_unscheduled"

    context = {
        "title": "activity.title",
    }

    @property
    def action_link(self):
        team = self.obj.team
        return team.activity.get_absolute_url() + f"?teamId={team.pk}"

    action_title = pgettext("platform-email", "View team")

    def get_recipients(self):
        """team captain"""
        return [self.obj.team.user]


class UserTeamUnscheduledNotification(CaptainTeamUnscheduledNotification):
    """
    The date for your team has been removed
    """

    def get_recipients(self):
        """team members"""
        team = self.obj.team
        return [
            team_member.user for team_member in
            team.team_members.filter(status='active').exclude(user=team.user)
            if team_member.user
        ]
