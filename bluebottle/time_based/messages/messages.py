# -*- coding: utf-8 -*-
from urllib.parse import urlencode

from django.contrib.admin.options import get_content_type_for_model
from django.template import defaultfilters
from django.utils.translation import pgettext_lazy as pgettext

from bluebottle.activities.ical import ActivityIcal
from bluebottle.clients.utils import tenant_url
from bluebottle.initiatives.models import InitiativePlatformSettings
from bluebottle.notifications.messages import TransitionMessage
from bluebottle.notifications.models import Message
from bluebottle.time_based.models import (
    DateParticipant, DateActivitySlot
)
from bluebottle.utils.utils import get_current_timezone_for_location


def get_slot_info(slot):
    tz = get_current_timezone_for_location(slot.location, slot.is_online)

    if not slot.end:
        return

    start = slot.start.astimezone(tz)
    end = slot.end.astimezone(tz)

    return {
        'title': getattr(slot, 'title', ''),
        'is_online': slot.is_online,
        'online_meeting_url': slot.online_meeting_url,
        'location': slot.location.formatted_address if slot.location else '',
        'location_hint': slot.location_hint,
        'start': start,
        'end': end,
        'start_date': defaultfilters.date(start),
        'start_time': defaultfilters.time(start),
        'end_time': defaultfilters.time(end),
        'timezone': start.strftime('%Z')
    }


class TimeBasedInfoMixin(object):

    def get_context(self, recipient):
        context = super().get_context(recipient)
        if isinstance(self.obj, (DateParticipant, )):
            participant = self.obj
        elif isinstance(self.obj, DateActivitySlot):
            participant = self.obj.activity.participants.filter(user=recipient).first()
        else:
            participant = self.obj.participants.get(user=recipient)

        if isinstance(participant, DateParticipant):
            slots = []
            for slot_participant in participant.slot_participants.filter(
                    status='registered'
            ):
                if slot_participant.slot and slot_participant.slot.start:
                    slots.append(get_slot_info(slot_participant.slot))

            context.update({'slots': slots})

        return context


class DeadlineChangedNotification(TransitionMessage):
    """
    The deadline of the activity changed
    """
    subject = pgettext('platform-email', 'The deadline for your activity "{title}" changed')
    template = 'messages/deadline_changed'
    context = {
        'title': 'title',
    }

    @property
    def action_link(self):
        return self.obj.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participants that signed up"""
        return [
            participant.user for participant in self.obj.accepted_participants
        ]

    def get_context(self, recipient):
        context = super().get_context(recipient)

        if self.obj.start:
            context['start'] = pgettext(
                'platform-email', 'on {start}'
            ).format(start=defaultfilters.date(self.obj.start))
        else:
            context['start'] = pgettext('lemai', 'immediately')

        if self.obj.deadline:
            context['end'] = pgettext(
                'platform-email', 'ends on {end}'
            ).format(end=defaultfilters.date(self.obj.deadline))
        else:
            context['end'] = pgettext('platform-email', 'runs indefinitely')

        return context


class ReminderSlotNotification(TimeBasedInfoMixin, TransitionMessage):
    """
    Reminder notification for a date activity slot
    """
    subject = pgettext('platform-email', 'The activity "{title}" will take place tomorrow!')
    template = 'messages/reminder_slot'
    send_once = True

    context = {
        'title': 'activity.title',
    }

    def already_send(self, recipient):
        return Message.objects.filter(
            template=self.get_template(),
            recipient=recipient,
            content_type=get_content_type_for_model(self.obj),
            object_id=self.obj.id
        ).exists()

    def get_context(self, recipient):
        context = super().get_context(recipient)
        slots = [self.obj]
        context['slots'] = [get_slot_info(slot) for slot in slots]
        return context

    @property
    def action_link(self):
        return self.obj.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participants that signed up"""
        return [
            participant.user for participant in self.obj.accepted_participants
        ]


class ReminderTeamSlotNotification(TransitionMessage):
    """
    Reminder notification for a team activity slot
    """
    subject = pgettext('platform-email', 'The team activity "{title}" will take place in a few days!')
    template = 'messages/reminder_team_slot'
    send_once = True

    context = {
        'title': 'activity.title',
        'team_name': 'team',
        'start': 'start',
        'duration': 'duration',
        'end': 'end',
        'timezone': 'timezone',
        'location': 'location',
    }

    def already_send(self, recipient):
        return Message.objects.filter(
            template=self.get_template(),
            recipient=recipient,
            content_type=get_content_type_for_model(self.obj),
            object_id=self.obj.id
        ).count() > 0

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participants that signed up"""
        return [
            participant.user for participant in self.obj.team.accepted_participants
        ]


class ChangedSingleDateNotification(TimeBasedInfoMixin, TransitionMessage):
    """
    Notification when slot details (date, time or location) changed for a single date activity
    """
    subject = pgettext('platform-email', 'The details of activity "{title}" have changed')
    template = 'messages/changed_single_date'
    context = {
        'title': 'activity.title',
    }

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_context(self, recipient):
        context = super().get_context(recipient)
        context['slots'] = [get_slot_info(self.obj)]
        return context

    def get_recipients(self):
        """participants that signed up"""
        return [
            participant.user for participant in self.obj.accepted_participants
        ]


class ChangedMultipleDateNotification(TimeBasedInfoMixin, TransitionMessage):
    """
    Notification when slot details (date, time or location) changed for a single date activity
    """
    subject = pgettext('platform-email', 'The details of activity "{title}" have changed')
    template = 'messages/changed_multiple_dates'
    context = {
        'title': 'activity.title',
    }

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    def get_context(self, recipient):
        context = super().get_context(recipient)

        slots = self.obj.activity.slots.filter(
            participants__user=recipient,
            participants__status='accepted',
        ).all()

        context['slots'] = [get_slot_info(slot) for slot in slots]
        return context

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participants that signed up"""
        return [
            participant.user for participant
            in self.obj.accepted_participants
        ]


class TeamSlotChangedNotification(TransitionMessage):
    """
    Notification when slot details (date, time or location) changed for a team activity
    """
    subject = pgettext('platform-email', 'The details of the team activity "{title}" have changed')
    template = 'messages/changed_team_date'
    context = {
        'title': 'activity.title',
        'team_name': 'team',
        'start': 'start',
        'duration': 'duration',
        'end': 'end',
        'is_online': 'activity.is_online',
        'location': 'location.formatted_address',
        'timezone': 'timezone',
    }

    def attachments(self, recipient=None):
        return [ActivityIcal(self.obj).to_attachments()]

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """team members"""
        return [
            participant.user for participant in self.obj.team.accepted_participants
        ]


class ActivitySucceededManuallyNotification(TransitionMessage):
    """
    The activity was set to succeeded manually
    """
    subject = pgettext('platform-email', 'The activity "{title}" has succeeded 🎉')
    template = 'messages/activity_succeeded_manually'
    context = {
        'title': 'title',
    }

    @property
    def action_link(self):
        return self.obj.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participants that signed up"""
        return [
            participant.user for participant in self.obj.accepted_participants
        ]


class ParticipantAddedNotification(TransitionMessage):
    """
    A participant was added manually (through back-office)
    """
    subject = pgettext('platform-email', 'You have been added to the activity "{title}" 🎉')
    template = 'messages/participant_added'
    context = {
        'title': 'activity.title',
    }

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participant"""
        if self.obj.user:
            return [self.obj.user]
        else:
            return []


class TeamAddedNotification(TransitionMessage):
    """
    A team was added manually (through back-office)
    """

    subject = pgettext("platform-email", 'Your team was added to the activity "{title}" 🎉')
    template = "messages/teams/user_team_added"
    context = {
        "title": "activity.title",
    }

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext("platform-email", "View activity")

    def get_recipients(self):
        """participant"""
        if self.obj.user:
            return [self.obj.user]
        else:
            return []


class TeamParticipantAddedNotification(TransitionMessage):
    """
    A participant was added to a team manually (through back-office)
    """
    subject = pgettext('platform-email', 'You have been added to a team on "{site_name}" 🎉')
    template = 'messages/team_participant_added'
    context = {
        'title': 'activity.title',
        'team_name': 'team.name',
    }

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participant"""
        if self.obj.user:
            return [self.obj.user]
        else:
            return []


class ParticipantCreatedNotification(TransitionMessage):
    """
    A participant applied  for the activity and should be reviewed
    """
    subject = pgettext('platform-email', 'You have a new participant for your activity "{title}" 🎉')
    template = 'messages/participant_created'
    context = {
        'title': 'activity.title',
        'question': 'activity.review_title',
        'answer': 'registration.answer'
    }

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View this activity')

    def get_recipients(self):
        """activity owner"""
        if not self.obj.activity.is_adopted:
            return [self.obj.activity.owner]
        else:
            return []


class NewParticipantNotification(TransitionMessage):
    """
    A participant joined the activity (no review required)
    """
    subject = pgettext('platform-email', 'A new participant has joined your activity "{title}" 🎉')
    template = 'messages/new_participant'
    context = {
        'title': 'activity.title',
        'applicant_name': 'user.full_name',
        'question': 'activity.review_title',
        'answer': 'registration.answer'
    }

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View this activity')

    def get_recipients(self):
        """activity owner"""
        if self.obj.user and not self.obj.activity.is_adopted:
            return [self.obj.activity.owner]
        else:
            return []


class ParticipantNotification(TimeBasedInfoMixin, TransitionMessage):
    """
    A participant was added manually (through back-office)
    """
    context = {
        'title': 'activity.title',
    }

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participant"""
        return [self.obj.user]

    class Meta:
        abstract = True


class ParticipantJoinedNotification(TimeBasedInfoMixin, TransitionMessage):
    """
    The participant joined
    """
    subject = pgettext('platform-email', 'You have joined the activity "{title}"')
    template = 'messages/participant_joined'
    context = {
        'title': 'activity.title',
    }

    delay = 60

    def get_context(self, recipient):
        context = super().get_context(recipient)

        slots = self.obj.activity.slots.filter(
            participants__user=recipient,
            participants__status='accepted',
        ).all()
        context['slots'] = [get_slot_info(slot) for slot in slots]

        return context

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participant"""
        return [self.obj.user]


class TeamParticipantJoinedNotification(TransitionMessage):
    """
    The participant joined
    """
    subject = pgettext('platform-email', 'You have registered your team for "{title}"')
    template = 'messages/team_participant_joined'
    context = {
        'title': 'activity.title',
    }

    delay = 60

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """team captain"""
        return [self.obj.owner]


class ParticipantChangedNotification(TimeBasedInfoMixin, TransitionMessage):
    """
    The participant withdrew or applied to a slot when already applied to other slots
    """
    subject = pgettext('platform-email', 'You have changed your application on the activity "{title}"')
    template = 'messages/participant_changed'
    context = {
        'title': 'activity.title',
    }

    delay = 55

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participant"""
        return [self.obj.user]


class ParticipantAppliedNotification(TimeBasedInfoMixin, TransitionMessage):
    """
    The participant joined
    """
    subject = pgettext('platform-email', 'You have applied to the activity "{title}"')
    template = 'messages/participant_applied'
    context = {
        'title': 'activity.title',
    }
    delay = 60

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participant"""
        return [self.obj.user]


class TeamParticipantAppliedNotification(TimeBasedInfoMixin, TransitionMessage):
    """
    The participant joined as a team joined
    """
    subject = pgettext('platform-email', 'You have registered your team for "{title}"')
    template = 'messages/team_participant_applied'
    context = {
        'title': 'activity.title',
    }
    delay = 60

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participant"""
        return [self.obj.user]


class TeamMemberJoinedNotification(TimeBasedInfoMixin, TransitionMessage):
    """
    The participant joined as a team joined
    """
    subject = pgettext('platform-email', 'You have joined {team_name} for "{title}"')
    template = 'messages/team_member_joined'
    context = {
        'title': 'activity.title',
        'team_name': 'team.name'
    }
    delay = 60

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participant"""
        return [self.obj.user]


class ParticipantAcceptedNotification(TimeBasedInfoMixin, TransitionMessage):
    """
    The participant got accepted after review
    """
    subject = pgettext('platform-email', 'You have been selected for the activity "{title}" 🎉')
    template = 'messages/participant_accepted'
    context = {
        'title': 'activity.title',
    }

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def attachments(self, recipient=None):
        return [
            ActivityIcal([
                slot_participant.slot for slot_participant in
                self.obj.slot_participants.all()
            ]).to_attachments()
        ]

    def get_recipients(self):
        """participant"""
        return [self.obj.user]


class ParticipantRejectedNotification(TransitionMessage):
    """
    The participant got rejected after review
    """
    subject = pgettext('platform-email', 'You have not been selected for the activity "{title}"')
    template = 'messages/participant_rejected'
    context = {
        'title': 'activity.title',
    }

    @property
    def action_link(self):
        return tenant_url('/initiatives/activities/list')

    action_title = pgettext('platform-email', 'View all activities')

    def get_recipients(self):
        """participant"""
        return [self.obj.user]


class ParticipantRemovedNotification(TransitionMessage):
    """
    The participant was removed from the activity
    """
    subject = pgettext('platform-email', 'You have been removed as participant for the activity "{title}"')
    template = 'messages/participant_removed'
    context = {
        'title': 'activity.title',
    }

    @property
    def action_link(self):
        return tenant_url('/initiatives/activities/list')

    action_title = pgettext('platform-email', 'View all activities')

    def get_recipients(self):
        """participant"""
        return [self.obj.user]


class TeamParticipantRemovedNotification(TransitionMessage):
    """
    The team of the participant was removed from the activity
    """
    subject = pgettext('platform-email', 'Your team participation in ‘{title}’ has been cancelled')
    template = 'messages/team_participant_removed'
    context = {
        'title': 'team.activity.title',
        'team_name': 'team.name',
    }

    @property
    def action_link(self):
        return self.obj.team.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participant"""
        return [self.obj.user]


class ParticipantFinishedNotification(TransitionMessage):
    """
    The participant was finished
    """
    subject = pgettext('platform-email', 'Your contribution to the activity "{title}" is successful 🎉')
    template = 'messages/participant_finished'
    context = {
        'title': 'activity.title',
    }

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participant"""
        return [self.obj.user]


class ParticipantWithdrewNotification(TransitionMessage):
    """
    A participant withdrew from your activity
    """
    subject = pgettext('platform-email', 'A participant has withdrawn from your activity "{title}"')
    template = 'messages/participant_withdrew'
    context = {
        'title': 'activity.title',
        'applicant_name': 'actual_user.full_name'
    }

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View this activity')

    def get_recipients(self):
        """activity owner"""
        if not self.obj.activity.is_adopted:
            return [self.obj.activity.owner]
        else:
            return []


class ManagerSlotParticipantWithdrewNotification(TransitionMessage):
    """
    A slot participant withdrew from a time slot for your activity
    """
    subject = pgettext('platform-email', 'A participant has withdrawn from a time slot for your activity "{title}"')
    template = 'messages/manager/slot_participant_withdrew'
    context = {
        'title': 'activity.title',
        'participant_name': 'actual_user.full_name',
    }

    def get_context(self, recipient):
        context = super().get_context(recipient)
        context['slot'] = get_slot_info(self.obj.slot)
        return context

    @property
    def action_link(self):
        return self.obj.slot.get_absolute_url()

    action_title = pgettext('platform-email', 'View this activity')

    def get_recipients(self):
        """activity owner"""
        if not self.obj.slot.activity.is_adopted:
            return [self.obj.slot.activity.owner]
        else:
            return []


class ManagerSlotParticipantRegisteredNotification(TransitionMessage):
    """
    A slot participant registered from a time slot for your activity
    """
    subject = pgettext('platform-email', 'A participant has registered for a time slot for your activity "{title}"')
    template = 'messages/manager/slot_participant_registered'
    context = {
        'title': 'activity.title',
        'participant_name': 'user.full_name',
        'question': 'activity.review_title',
        'answer': 'registration.answer',
    }

    def get_context(self, recipient):
        context = super().get_context(recipient)
        context['slot'] = get_slot_info(self.obj.slot)
        context['participant_name'] = self.obj.actual_user.full_name
        settings = InitiativePlatformSettings.load()
        context['hour_registration'] = (
            settings.hour_registration != 'disabled'
            and self.obj.activity.hour_registration_data
        )
        return context

    @property
    def action_link(self):
        return self.obj.slot.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View your activity')

    def get_recipients(self):
        """activity owner"""
        if not self.obj.slot.activity.is_adopted:
            return [self.obj.slot.activity.owner]
        else:
            return []


class ManagerSlotParticipantRemovedNotification(TransitionMessage):
    """
    A slot participant was removed from a time slot for your activity
    """
    subject = pgettext('platform-email', 'A participant has been removed from a time slot for your activity "{title}"')
    template = 'messages/manager/slot_participant_removed'
    context = {
        'title': 'activity.title',
        'participant_name': 'user.full_name',
    }

    def get_context(self, recipient):
        context = super().get_context(recipient)
        context['slot'] = get_slot_info(self.obj.slot)

        return context

    @property
    def action_link(self):
        return self.obj.slot.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View your activity')

    def get_recipients(self):
        """activity owner"""
        if not self.obj.slot.activity.is_adopted:
            return [self.obj.slot.activity.owner]
        else:
            return []


class ParticipantSlotParticipantRemovedNotification(TransitionMessage):
    """
    Slot participant removed from a time slot for an activity
    """
    subject = pgettext('platform-email', 'You have been removed from a time slot for the activity "{title}"')
    template = 'messages/participants/slot_participant_removed'
    context = {
        'title': 'activity.title',
        'participant_name': 'user.full_name',
    }

    def get_context(self, recipient):
        context = super().get_context(recipient)
        context['slot'] = get_slot_info(self.obj.slot)
        return context

    @property
    def action_link(self):
        return self.obj.slot.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participant"""

        return [self.obj.user]


class ParticipantSlotParticipantRegisteredNotification(TransitionMessage):
    """
    Slot participant registered for a time slot for an activity
    """
    subject = pgettext('platform-email', 'You\'ve registered for a time slot for the activity "{title}"')
    template = 'messages/participants/slot_participant_registered'
    context = {
        'title': 'activity.title',
        'participant_name': 'user.full_name',
    }

    def attachments(self, recipient=None):
        return [ActivityIcal(self.obj.slot).to_attachment()]

    def get_context(self, recipient):
        context = super().get_context(recipient)
        context['slot'] = get_slot_info(self.obj.slot)
        settings = InitiativePlatformSettings.load()
        context['hour_registration'] = (
            settings.hour_registration != 'disabled'
            and self.obj.activity.hour_registration_data
        )
        return context

    @property
    def action_link(self):
        return self.obj.slot.get_absolute_url()

    action_title = pgettext('platform-email', 'View activity')

    def get_recipients(self):
        """participant"""

        return [self.obj.user]


class ManagerParticipantAddedOwnerNotification(TransitionMessage):
    """
    A participant added notify owner
    """
    subject = pgettext('platform-email', 'A participant has been added to your activity "{title}" 🎉')
    template = 'messages/participant_added_owner'
    context = {
        'title': 'activity.title',
        'participant_name': 'user.full_name'
    }

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View this activity')

    def get_recipients(self):
        """activity owner"""
        if self.obj.user and not self.obj.activity.is_adopted:
            return [self.obj.activity.owner]
        else:
            return []


class ManagerTeamAddedOwnerNotification(TransitionMessage):
    """
    A team added notify owner
    """

    subject = pgettext("platform-email", 'A team has been added to your activity "{title}" 🎉')
    template = "messages/teams/manager_team_added"
    context = {"title": "activity.title", "participant_name": "user.full_name"}

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext("platform-email", "View this activity")

    def get_recipients(self):
        """activity owner"""
        if self.obj.user and not self.obj.activity.is_adopted:
            return [self.obj.activity.owner]
        else:
            return []


class ParticipantRemovedOwnerNotification(TransitionMessage):
    """
    A participant removed notify owner
    """
    subject = pgettext('platform-email', 'A participant has been removed from your activity "{title}"')
    template = 'messages/participant_removed_owner'
    context = {
        'title': 'activity.title',
        'participant_name': 'user.full_name'
    }

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View this activity')

    def get_recipients(self):
        """activity owner"""
        if not self.obj.activity.is_adopted:
            return [self.obj.activity.owner]
        else:
            return []


class SlotCancelledNotification(TransitionMessage):
    """
    The activity slot got cancelled
    """
    subject = pgettext('platform-email', 'A slot for your activity "{title}" has been cancelled')
    template = 'messages/slot_cancelled'

    context = {
        'title': 'activity.title',
    }

    def get_context(self, recipient):
        context = super().get_context(recipient)
        context['slots'] = [get_slot_info(self.obj)]
        return context

    def get_recipients(self):
        """participants that signed up"""
        return [
            self.obj.activity.owner
        ] + [
            participant.user for participant
            in self.obj.participants.all()
            if participant.status == 'accepted'
        ]

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    action_title = pgettext('platform-email', 'View this activity')


class SpotOpenedNotification(TransitionMessage):
    """
    A spot opened on a previously full activity or date slot.
    Interested members are notified on a first-come, first-served basis.
    """
    subject = pgettext(
        'platform-email',
        'A spot has opened up for an activity on {site_name}.'
    )
    template = 'messages/spot_opened'
    action_title = pgettext('platform-email', 'View activity')

    @property
    def action_link(self):
        url = self.obj.get_absolute_url()
        separator = '&' if '?' in url else '?'
        return '{}{}{}'.format(url, separator, urlencode({'spotOpened': 'true'}))

    def get_recipients(self):
        """interested members"""
        if isinstance(self.obj, DateActivitySlot):
            interests = self.obj.interests.all()
        else:
            interests = self.obj.interests.filter(slot__isnull=True)
        return [interest.user for interest in interests]

    def get_context(self, recipient):
        context = super().get_context(recipient)
        if isinstance(self.obj, DateActivitySlot):
            activity = self.obj.activity
            slot_info = get_slot_info(self.obj)
            if slot_info:
                slot_info = dict(slot_info)
                slot_info['online_meeting_url'] = None
                context['slots'] = [slot_info]
            else:
                context['slots'] = []
            context['is_online'] = self.obj.is_online
            location = self.obj.location if not self.obj.is_online else None
        else:
            activity = self.obj
            context['slots'] = []
            context['is_online'] = getattr(activity, 'is_online', None)
            location = getattr(activity, 'location', None)
            if context['is_online']:
                location = None
        context['title'] = activity.title
        context['review'] = activity.review
        context['location'] = location.formatted_address if location else None
        return context


class InterestRegisteredNotification(TransitionMessage):
    """
    A member joined the interested list for a full activity or date slot.
    """
    subject = pgettext(
        'platform-email',
        "You'll be notified if a spot opens up for {title}"
    )
    template = 'messages/interest_registered'
    context = {'title': 'activity.title'}
    action_title = pgettext('platform-email', 'View activity')

    @property
    def action_link(self):
        return self.obj.activity.get_absolute_url()

    def get_recipients(self):
        return [self.obj.user]

    def get_context(self, recipient):
        context = super().get_context(recipient)
        activity = self.obj.activity
        context['title'] = activity.title
        context['review'] = activity.review
        return context
