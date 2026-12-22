from datetime import timedelta

from django.core import mail
from django.utils.timezone import now

from bluebottle.initiatives.tests.factories import (
    InitiativeFactory,
)
from bluebottle.files.tests.factories import ImageFactory
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.utils import BluebottleTestCase, TriggerTestCase
from bluebottle.time_based.messages import TeamParticipantRemovedNotification
from bluebottle.time_based.messages.teams import (
    ManagerTeamRemovedNotification,
    UserTeamMemberScheduledNotification,
    UserTeamRemovedNotification,
    UserTeamScheduledNotification,
)
from bluebottle.time_based.states.teams import TeamMemberStateMachine
from bluebottle.time_based.tests.factories import (
    ScheduleActivityFactory,
    TeamFactory,
    TeamMemberFactory,
    TeamScheduleRegistrationFactory,
)


class TeamTriggerTestCase(BluebottleTestCase):
    def setUp(self):
        self.captain = BlueBottleUserFactory.create()
        initiative = InitiativeFactory.create()
        self.activity = ScheduleActivityFactory.create(
            team_activity='teams',
            initiative=initiative
        )
        initiative.states.submit()
        initiative.states.approve(save=True)
        self.activity.states.publish(save=True)

        self.team = TeamFactory.create(activity=self.activity, user=self.captain)

    def test_initiate(self):
        self.assertEqual(self.team.status, "accepted")

        self.assertEqual(self.team.registration.status, "accepted")
        self.assertEqual(self.team.registration.user, self.captain)

        self.assertEqual(self.team.team_members.get().status, "active")
        self.assertEqual(self.team.team_members.get().user, self.captain)
        self.assertEqual(
            self.team.team_members.get().participants.get().status, "accepted"
        )
        self.assertEqual(
            self.team.team_members.get().participants.get().user, self.captain
        )

    def _added_subjects(self):
        return [
            f'Your team was added to the activity "{self.activity.title}" 🎉',
            f'A team has been added to your activity "{self.activity.title}" 🎉',
        ]

    def test_initiate_added_by_admin(self):
        staff = BlueBottleUserFactory.create(is_staff=True)
        captain = BlueBottleUserFactory.create()
        mail.outbox = []

        team = TeamFactory.build(activity=self.activity, user=captain)
        team.execute_triggers(user=staff, send_messages=True)
        team.save()

        self.assertEqual(team.status, "accepted")
        captain_mail, manager_mail = [
            next(m for m in mail.outbox if m.subject == subject)
            for subject in self._added_subjects()
        ]
        self.assertEqual(captain_mail.to, [captain.email])
        self.assertEqual(manager_mail.to, [self.activity.owner.email])

    def test_initiate_by_captain(self):
        mail.outbox = []
        team = TeamFactory.build(activity=self.activity, user=self.captain)
        team.execute_triggers(user=self.captain, send_messages=True)
        team.save()

        subjects = [m.subject for m in mail.outbox]
        for subject in self._added_subjects():
            self.assertNotIn(subject, subjects)

    def test_initiate_review(self):
        self.activity.review = True
        self.activity.save()

        registration = TeamScheduleRegistrationFactory.create(
            activity=self.activity
        )
        team = TeamFactory.create(
            activity=registration.activity, user=registration.user, registration=registration
        )

        self.assertEqual(team.status, "new")
        self.assertEqual(team.registration.status, "new")

        self.assertEqual(team.team_members.get().status, "active")
        self.assertEqual(team.team_members.get().user, registration.user)
        self.assertEqual(
            team.team_members.get().participants.get().status, "new"
        )
        self.assertEqual(
            team.team_members.get().participants.get().user, registration.user
        )

    def test_accept(self):
        self.activity.review = True
        self.activity.save()

        self.registration = TeamScheduleRegistrationFactory.create(
            activity=self.activity
        )
        team = TeamFactory.create(
            activity=self.registration.activity,
            user=self.registration.user,
            registration=self.registration
        )
        self.registration.states.accept(save=True)
        team.refresh_from_db()

        self.assertEqual(team.status, "accepted")
        self.assertEqual(team.registration.status, "accepted")

        self.assertEqual(team.team_members.get().status, "active")
        self.assertEqual(team.team_members.get().user, self.registration.user)
        self.assertEqual(
            team.team_members.get().participants.get().status, "accepted"
        )
        self.assertEqual(
            team.team_members.get().participants.get().user, self.registration.user
        )

    def test_accept_second_team(self):
        self.test_accept()

        team = TeamFactory.create(
            activity=self.registration.activity,
            user=self.registration.user,
            registration=self.registration
        )

        self.assertEqual(team.status, "accepted")
        self.assertEqual(team.registration.status, "accepted")

        self.assertEqual(team.team_members.get().status, "active")
        self.assertEqual(team.team_members.get().user, self.registration.user)
        self.assertEqual(
            team.team_members.get().participants.get().status, "accepted"
        )
        self.assertEqual(
            team.team_members.get().participants.get().user, self.registration.user
        )

    def test_cancel_activity(self):
        self.team.activity.states.cancel(save=True)

        self.team.refresh_from_db()

        self.assertEqual(self.team.status, "cancelled")

        self.assertEqual(self.team.team_members.get().status, "cancelled")
        self.assertEqual(
            self.team.team_members.get().participants.get().status, "cancelled"
        )
        self.assertEqual(
            self.team.team_members.get().participants.get().contributions.get().status,
            "failed",
        )

    def test_withdraw(self):
        self.team.states.withdraw(save=True)
        self.assertEqual(self.team.status, "withdrawn")

        self.assertEqual(self.team.registration.status, "accepted")

        self.assertEqual(self.team.team_members.get().status, "auto_withdrawn")
        self.assertEqual(
            self.team.team_members.get().participants.get().status, "withdrawn"
        )

        self.assertEqual(
            mail.outbox[-1].subject,
            f'A team has withdrawn from your activity "{self.team.activity.title}"',
        )

    def test_reapply(self):
        self.team.states.withdraw(save=True)
        self.team.states.rejoin(save=True)
        self.assertEqual(self.team.team_members.get().status, "active")
        self.assertEqual(self.team.status, "accepted")

        self.assertEqual(self.team.registration.status, "accepted")

        self.assertEqual(self.team.team_members.get().status, "active")
        self.assertEqual(
            self.team.team_members.get().participants.get().status, "accepted"
        )

    def test_withdraw_notifies_active_members(self):
        active_member = TeamMemberFactory.create(team=self.team)
        withdrawn_member = TeamMemberFactory.create(team=self.team)
        withdrawn_member.states.withdraw(save=True)

        mail.outbox = []
        self.team.states.withdraw(save=True)

        title = self.team.activity.title
        member_subject = f'Your team has withdrawn from the activity "{title}"'

        member_mails = [m for m in mail.outbox if m.subject == member_subject]
        self.assertEqual(
            [m.to[0] for m in member_mails], [active_member.user.email]
        )
        self.assertTrue(
            self.captain.full_name in member_mails[0].body
        )

        self.assertFalse(
            any(withdrawn_member.user.email in m.to for m in mail.outbox)
        )
        self.assertFalse(
            any(
                m.subject.startswith('You have withdrawn from')
                for m in mail.outbox
            )
        )

    def test_reapply_member_withdrawn_before_team(self):
        member = TeamMemberFactory.create(team=self.team)
        member.states.withdraw(save=True)

        self.team.states.withdraw(save=True)
        member.refresh_from_db()
        self.assertEqual(member.status, "withdrawn")
        self.assertEqual(member.participants.get().status, "withdrawn")

        self.team.states.rejoin(save=True)
        member.refresh_from_db()
        self.assertEqual(member.status, "withdrawn")
        self.assertEqual(member.participants.get().status, "withdrawn")

        captain = self.team.team_members.get(user=self.captain)
        self.assertEqual(captain.status, "active")
        self.assertEqual(captain.participants.get().status, "accepted")

    def test_remove(self):
        mail.outbox = []
        self.team.states.remove(save=True)
        self.assertEqual(self.team.status, "removed")
        self.assertEqual(
            len(mail.outbox),
            2
        )
        self.assertEqual(
            mail.outbox[0].subject,
            f'Your team was removed from the activity "{self.team.activity.title}"',
        )
        self.assertEqual(
            mail.outbox[1].subject,
            f'A team has been removed from your activity "{self.team.activity.title}"',
        )

        self.assertEqual(self.team.registration.status, "accepted")

        self.assertEqual(self.team.team_members.get().status, "removed")
        self.assertEqual(
            self.team.team_members.get().participants.get().status, "removed"
        )
        self.assertEqual(
            self.team.team_members.get().participants.get().contributions.get().status,
            "failed",
        )

    def test_remove_with_team_members(self):
        team_member = TeamMemberFactory.create(team=self.team)
        mail.outbox = []

        self.team.states.remove(save=True)

        team_member.refresh_from_db()
        self.assertEqual(team_member.status, "removed")

        self.assertEqual(len(mail.outbox), 3)
        member_mails = [
            message for message in mail.outbox if message.to == [team_member.user.email]
        ]
        self.assertEqual(len(member_mails), 1)
        self.assertEqual(
            member_mails[0].subject,
            f"Your team participation in ‘{self.activity.title}’ has been cancelled",
        )

        captain_mails = [
            message for message in mail.outbox if message.to == [self.captain.email]
        ]
        self.assertEqual(len(captain_mails), 1)
        self.assertEqual(
            captain_mails[0].subject,
            f'Your team was removed from the activity "{self.activity.title}"',
        )

    def test_readd(self):
        self.team.states.remove(save=True)
        mail.outbox = []
        self.team.states.readd(save=True)

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(
            mail.outbox[0].subject,
            f'Your team was re-added to the activity "{self.team.activity.title}"',
        )
        self.assertEqual(mail.outbox[0].to, [self.team.user.email])

        self.assertEqual(self.team.status, "accepted")
        self.assertEqual(self.team.registration.status, "accepted")
        self.assertEqual(self.team.team_members.get().status, "active")

    def test_reject(self):
        registration = TeamScheduleRegistrationFactory.create()
        team = TeamFactory.create(
            activity=registration.activity, user=registration.user
        )
        registration.states.reject(save=True)

        team.refresh_from_db()

        self.assertEqual(team.status, "rejected")
        self.assertEqual(team.registration.status, "rejected")
        self.assertEqual(team.team_members.get().status, "rejected")

    def test_reaccept(self):
        registration = TeamScheduleRegistrationFactory.create()
        team = TeamFactory.create(
            activity=registration.activity, user=registration.user
        )
        registration.states.reject(save=True)
        registration.states.accept(save=True)

        team.refresh_from_db()

        self.assertEqual(team.status, "accepted")
        self.assertEqual(registration.status, "accepted")
        self.assertEqual(team.team_members.get().status, "active")


class TeamMemberTriggerTestCase(BluebottleTestCase):
    def setUp(self):
        self.captain = BlueBottleUserFactory.create()
        initiative = InitiativeFactory.create()
        activity = ScheduleActivityFactory.create(
            team_activity=True, initiative=initiative
        )
        initiative.states.submit()
        initiative.states.approve(save=True)
        activity.states.publish(save=True)

        self.team = TeamFactory.create(activity=activity, user=self.captain)
        self.team_member = TeamMemberFactory.create(team=self.team)

    def test_initiate(self):
        self.assertEqual(self.team_member.status, "active")

        self.assertEqual(self.team_member.participants.get().status, "accepted")

        self.assertEqual(
            mail.outbox[-1].subject,
            "Someone has joined your team on Test",
        )

        self.assertEqual(
            mail.outbox[-2].subject,
            f"You are now part of {self.team.user.full_name}'s team on Test",
        )

    def test_initiate_member_message_text(self):
        body = mail.outbox[-2].body

        self.assertIn(f"You have joined {self.team.user.full_name}", body)
        self.assertNotIn("Your have joined", body)

    def test_withdraw(self):
        self.team_member.states.withdraw(save=True)

        self.assertEqual(self.team_member.status, "withdrawn")
        self.assertEqual(self.team_member.participants.get().status, "withdrawn")

    def test_reapply(self):
        self.team_member.states.withdraw(save=True)
        self.team_member.states.reapply(save=True)

        self.assertEqual(self.team_member.status, "active")
        self.assertEqual(self.team_member.participants.get().status, "accepted")

    def test_remove(self):
        self.team_member.states.remove(save=True)

        self.assertEqual(self.team_member.status, "removed")
        self.assertEqual(self.team_member.participants.get().status, "removed")

    def test_readd(self):
        self.team_member.states.remove(save=True)
        self.team_member.states.readd(save=True)

        self.assertEqual(self.team_member.status, "active")
        self.assertEqual(self.team_member.participants.get().status, "accepted")


class SecondTeamMemberTriggerTestCase(BluebottleTestCase):
    def setUp(self):
        self.captain = BlueBottleUserFactory.create()
        initiative = InitiativeFactory.create()
        activity = ScheduleActivityFactory.create(
            team_activity=True, initiative=initiative
        )
        initiative.states.submit()
        initiative.states.approve(save=True)
        activity.states.publish(save=True)

        self.team = TeamFactory.create(activity=activity, user=self.captain)
        self.team_member = TeamMemberFactory.create(team=self.team)

        self.other_team = TeamFactory.create(activity=activity, user=self.captain)
        self.other_team_member = TeamMemberFactory.create(team=self.other_team)

    def test_initiate(self):
        self.assertEqual(self.team_member.status, "active")
        self.assertEqual(self.other_team_member.status, "active")

        self.assertEqual(self.team_member.participants.get().status, "accepted")
        self.assertEqual(self.other_team_member.participants.get().status, "accepted")

        self.assertEqual(
            mail.outbox[-1].subject,
            "Someone has joined your team on Test",
        )

        self.assertEqual(
            mail.outbox[-2].subject,
            f"You are now part of {self.team.user.full_name}'s team on Test",
        )

    def test_withdraw(self):
        self.other_team_member.states.withdraw(save=True)

        self.assertEqual(self.other_team_member.status, "withdrawn")
        self.assertEqual(self.other_team_member.participants.get().status, "withdrawn")

        self.assertEqual(self.team_member.status, "active")
        self.assertEqual(self.team_member.participants.get().status, "accepted")

    def test_reapply(self):
        self.other_team_member.states.withdraw(save=True)
        self.other_team_member.states.reapply(save=True)

        self.assertEqual(self.other_team_member.status, "active")
        self.assertEqual(self.other_team_member.participants.get().status, "accepted")

    def test_remove(self):
        self.other_team_member.states.remove(save=True)

        self.assertEqual(self.other_team_member.status, "removed")
        self.assertEqual(self.other_team_member.participants.get().status, "removed")

        self.assertEqual(self.team_member.status, "active")
        self.assertEqual(self.team_member.participants.get().status, "accepted")

    def test_readd(self):
        self.other_team_member.states.remove(save=True)
        self.other_team_member.states.readd(save=True)

        self.assertEqual(self.other_team_member.status, "active")
        self.assertEqual(self.other_team_member.participants.get().status, "accepted")

    def test_reject_registration(self):
        activity = ScheduleActivityFactory.create(
            team_activity=True, initiative=None, review=True, image=ImageFactory.create()
        )
        activity.states.approve(save=True)

        self.registration = TeamScheduleRegistrationFactory.create(user=self.captain)
        self.team = TeamFactory.create(activity=activity, user=self.captain, registration=self.registration)
        self.other_team = TeamFactory.create(activity=activity, user=self.captain, registration=self.registration)
        self.team_member = TeamMemberFactory.create(team=self.team)
        self.other_team_member = TeamMemberFactory.create(team=self.other_team)

        self.registration.states.reject(save=True)

        self.team.refresh_from_db()
        self.other_team.refresh_from_db()
        self.team_member.refresh_from_db()
        self.other_team_member.refresh_from_db()

        self.assertEqual(self.team.status, "rejected")
        self.assertEqual(self.other_team.status, "rejected")
        self.assertEqual(self.team_member.status, "rejected")
        self.assertEqual(self.other_team_member.status, "rejected")

    def test_re_accept_registration(self):
        self.test_reject_registration()
        self.team.registration.states.accept(save=True)

        self.team.refresh_from_db()
        self.other_team.refresh_from_db()
        self.team_member.refresh_from_db()
        self.other_team_member.refresh_from_db()

        self.assertEqual(self.team.status, "accepted")
        self.assertEqual(self.other_team.status, "accepted")
        self.assertEqual(self.team_member.status, "active")
        self.assertEqual(self.other_team_member.status, "active")


class TeamFullTriggerTestCase(BluebottleTestCase):
    def setUp(self):
        initiative = InitiativeFactory.create()
        self.activity = ScheduleActivityFactory.create(
            team_activity='teams', initiative=initiative
        )
        initiative.states.submit()
        initiative.states.approve(save=True)
        self.activity.states.publish(save=True)

        self.team = TeamFactory.create(activity=self.activity, participant_limit=2)

    def assertTeamStatus(self, status):
        self.team.refresh_from_db()
        self.assertEqual(self.team.status, status)

    def schedule(self):
        slot = self.team.slots.get()
        slot.start = now() + timedelta(days=1)
        slot.duration = timedelta(hours=2)
        slot.is_online = True
        slot.save()

    def test_join_fills_team(self):
        TeamMemberFactory.create(team=self.team)

        self.assertTeamStatus('full')

    def test_join_below_limit(self):
        self.team.participant_limit = 3
        self.team.save()
        TeamMemberFactory.create(team=self.team)

        self.assertTeamStatus('accepted')

    def test_withdraw_reopens_team(self):
        member = TeamMemberFactory.create(team=self.team)
        member.states.withdraw(save=True)

        self.assertTeamStatus('accepted')

    def test_reapply_fills_team(self):
        member = TeamMemberFactory.create(team=self.team)
        member.states.withdraw(save=True)
        member.states.reapply(save=True)

        self.assertTeamStatus('full')

    def test_remove_reopens_team(self):
        member = TeamMemberFactory.create(team=self.team)
        member.states.remove(save=True)

        self.assertTeamStatus('accepted')

    def test_readd_fills_team(self):
        member = TeamMemberFactory.create(team=self.team)
        member.states.remove(save=True)
        member.states.readd(save=True)

        self.assertTeamStatus('full')

    def test_delete_reopens_team(self):
        member = TeamMemberFactory.create(team=self.team)
        member.delete()

        self.assertTeamStatus('accepted')

    def test_higher_limit_reopens_team(self):
        TeamMemberFactory.create(team=self.team)
        self.team.participant_limit = 3
        self.team.save()

        self.assertTeamStatus('accepted')

    def test_lower_limit_fills_team(self):
        self.team.participant_limit = 3
        self.team.save()
        TeamMemberFactory.create(team=self.team)
        self.team.participant_limit = 2
        self.team.save()

        self.assertTeamStatus('full')

    def test_activity_limit_fills_and_reopens_teams(self):
        self.team.participant_limit = None
        self.team.save()
        TeamMemberFactory.create(team=self.team)

        self.activity.team_participant_limit = 2
        self.activity.save()
        self.assertTeamStatus('full')

        self.activity.team_participant_limit = 5
        self.activity.save()
        self.assertTeamStatus('accepted')

    def test_scheduled_team_fills_and_reopens(self):
        self.schedule()
        self.assertTeamStatus('scheduled')

        member = TeamMemberFactory.create(team=self.team)
        self.assertTeamStatus('full')

        member.states.withdraw(save=True)
        self.assertTeamStatus('scheduled')

    def test_full_team_is_scheduled_when_reopened(self):
        member = TeamMemberFactory.create(team=self.team)
        self.schedule()
        self.assertTeamStatus('full')

        member.states.withdraw(save=True)
        self.assertTeamStatus('scheduled')

    def test_scheduling_full_team_sends_schedule_mail(self):
        member = TeamMemberFactory.create(team=self.team)
        mail.outbox = []

        self.schedule()

        self.assertTeamStatus('full')
        subject = f'Your team has been scheduled for the activity "{self.activity.title}"'
        recipients = [message.to[0] for message in mail.outbox if message.subject == subject]
        self.assertEqual(sorted(recipients), sorted([self.team.user.email, member.user.email]))

    def test_reopening_scheduled_team_sends_no_schedule_mail(self):
        self.schedule()
        member = TeamMemberFactory.create(team=self.team)
        mail.outbox = []

        member.states.withdraw(save=True)

        self.assertTeamStatus('scheduled')
        self.assertNotIn(
            'scheduled', ' '.join(message.subject.lower() for message in mail.outbox)
        )

    def test_higher_limit_reopens_scheduled_team(self):
        self.schedule()
        TeamMemberFactory.create(team=self.team)
        self.team.refresh_from_db()
        self.team.participant_limit = 3
        self.team.save()

        self.assertTeamStatus('scheduled')

    def test_activity_limit_reopens_scheduled_team(self):
        self.team.participant_limit = None
        self.team.save()
        self.schedule()
        TeamMemberFactory.create(team=self.team)
        self.activity.team_participant_limit = 2
        self.activity.save()
        self.assertTeamStatus('full')

        self.activity.team_participant_limit = 3
        self.activity.save()
        self.assertTeamStatus('scheduled')

    def test_accepted_team_that_is_full_is_locked(self):
        activity = ScheduleActivityFactory.create(
            team_activity='teams', initiative=self.activity.initiative, review=True
        )
        activity.states.publish(save=True)
        team = TeamFactory.create(activity=activity, participant_limit=1)
        self.assertEqual(team.status, 'new')

        team.states.accept(save=True)

        team.refresh_from_db()
        self.assertEqual(team.status, 'full')

    def test_readd_full_team(self):
        TeamMemberFactory.create(team=self.team)
        self.team.refresh_from_db()
        self.team.states.remove(save=True)
        self.assertTeamStatus('removed')

        self.team.states.readd(save=True)

        self.assertTeamStatus('full')

    def test_rejoin_full_team(self):
        TeamMemberFactory.create(team=self.team)
        self.team.refresh_from_db()
        self.team.states.withdraw(save=True)
        self.assertTeamStatus('withdrawn')

        self.team.states.rejoin(save=True)

        self.assertTeamStatus('full')

    def test_restore_full_team(self):
        TeamMemberFactory.create(team=self.team)
        self.activity.states.cancel(save=True)
        self.assertTeamStatus('cancelled')

        self.activity.states.restore(save=True)

        self.assertTeamStatus('new')

        self.team.states.accept(save=True)

        self.assertTeamStatus('full')

    def test_withdraw_full_team(self):
        TeamMemberFactory.create(team=self.team)
        self.team.refresh_from_db()
        self.team.states.withdraw(save=True)

        self.assertTeamStatus('withdrawn')

    def test_cancel_full_team(self):
        TeamMemberFactory.create(team=self.team)
        self.activity.states.cancel(save=True)

        self.assertTeamStatus('cancelled')


class TeamFullNotificationTriggerTestCase(BluebottleTestCase):
    def setUp(self):
        initiative = InitiativeFactory.create()
        self.activity = ScheduleActivityFactory.create(
            team_activity='teams', initiative=initiative
        )
        initiative.states.submit()
        initiative.states.approve(save=True)
        self.activity.states.publish(save=True)

        self.team = TeamFactory.create(activity=self.activity, participant_limit=2)
        self.full_subject = f'Your team for the activity "{self.activity.title}" is full'
        self.reopened_subject = f'Your team for the activity "{self.activity.title}" is open again'
        mail.outbox = []

    def recipients(self, subject):
        return [message.to[0] for message in mail.outbox if message.subject == subject]

    def assertFullSent(self):
        self.assertEqual(self.recipients(self.full_subject), [self.team.user.email])

    def assertReopenedSent(self):
        self.assertEqual(self.recipients(self.reopened_subject), [self.team.user.email])

    def assertNoneSent(self):
        self.assertEqual(self.recipients(self.full_subject), [])
        self.assertEqual(self.recipients(self.reopened_subject), [])

    def schedule(self):
        slot = self.team.slots.get()
        slot.start = now() + timedelta(days=1)
        slot.duration = timedelta(hours=2)
        slot.is_online = True
        slot.save()

    def fill(self):
        member = TeamMemberFactory.create(team=self.team)
        self.team.refresh_from_db()
        mail.outbox = []
        return member

    def test_join_fills_team(self):
        TeamMemberFactory.create(team=self.team)

        self.assertFullSent()
        self.assertEqual(self.recipients(self.reopened_subject), [])

    def test_join_below_limit(self):
        self.team.participant_limit = 3
        self.team.save()
        mail.outbox = []

        TeamMemberFactory.create(team=self.team)

        self.assertNoneSent()

    def test_join_team_without_limit(self):
        self.team.participant_limit = None
        self.team.save()
        mail.outbox = []

        TeamMemberFactory.create(team=self.team)
        TeamMemberFactory.create(team=self.team)

        self.assertNoneSent()

    def test_add_member_to_full_team(self):
        self.fill()

        TeamMemberFactory.create(team=self.team)

        self.assertNoneSent()

    def test_lower_limit_fills_team(self):
        self.team.participant_limit = 3
        self.team.save()
        TeamMemberFactory.create(team=self.team)
        mail.outbox = []

        self.team.participant_limit = 2
        self.team.save()

        self.assertFullSent()

    def test_activity_limit_fills_team(self):
        self.team.participant_limit = None
        self.team.save()
        TeamMemberFactory.create(team=self.team)
        mail.outbox = []

        self.activity.team_participant_limit = 2
        self.activity.save()

        self.assertFullSent()

    def test_withdraw_reopens_team(self):
        member = self.fill()

        member.states.withdraw(save=True)

        self.assertReopenedSent()
        self.assertEqual(self.recipients(self.full_subject), [])

    def test_remove_reopens_team(self):
        member = self.fill()

        member.states.remove(save=True)

        self.assertReopenedSent()

    def test_delete_reopens_team(self):
        member = self.fill()

        member.delete()

        self.assertReopenedSent()

    def test_higher_limit_reopens_team(self):
        self.fill()

        self.team.participant_limit = 3
        self.team.save()

        self.assertReopenedSent()

    def test_activity_limit_reopens_team(self):
        self.team.participant_limit = None
        self.team.save()
        TeamMemberFactory.create(team=self.team)
        self.activity.team_participant_limit = 2
        self.activity.save()
        mail.outbox = []

        self.activity.team_participant_limit = 3
        self.activity.save()

        self.assertReopenedSent()

    def test_withdraw_reopens_scheduled_team(self):
        self.schedule()
        member = self.fill()

        member.states.withdraw(save=True)

        self.assertEqual(self.team.slots.get().status, 'scheduled')
        self.assertReopenedSent()

    def test_reapply_fills_team_again(self):
        member = self.fill()
        member.states.withdraw(save=True)
        mail.outbox = []

        member.states.reapply(save=True)

        self.assertFullSent()

    def test_join_fills_scheduled_team(self):
        self.schedule()
        mail.outbox = []

        TeamMemberFactory.create(team=self.team)

        self.team.refresh_from_db()
        self.assertEqual(self.team.status, 'full')
        self.assertFullSent()

    def test_accept_full_team(self):
        activity = ScheduleActivityFactory.create(
            team_activity='teams', initiative=self.activity.initiative, review=True
        )
        activity.states.publish(save=True)
        self.team = TeamFactory.create(activity=activity, participant_limit=1)
        self.full_subject = f'Your team for the activity "{activity.title}" is full'
        mail.outbox = []

        self.team.states.accept(save=True)

        self.assertFullSent()

    def test_rejoin_full_team(self):
        self.fill()
        self.team.states.withdraw(save=True)
        mail.outbox = []

        self.team.states.rejoin(save=True)

        self.assertFullSent()

    def test_readd_full_team(self):
        self.fill()
        self.team.states.remove(save=True)
        mail.outbox = []

        self.team.states.readd(save=True)

        self.assertFullSent()


class TeamNotificationTriggerTestCase(TriggerTestCase):
    def setUp(self):
        self.captain = BlueBottleUserFactory.create()
        initiative = InitiativeFactory.create()
        self.activity = ScheduleActivityFactory.create(
            team_activity='teams', initiative=initiative
        )
        initiative.states.submit()
        initiative.states.approve(save=True)
        self.activity.states.publish(save=True)

        self.team = TeamFactory.create(activity=self.activity, user=self.captain)
        self.team_member = TeamMemberFactory.create(team=self.team)
        self.captain_member = self.team.team_members.get(user=self.captain)

    def test_remove_team(self):
        self.model = self.team
        self.model.states.remove()

        with self.execute():
            self.assertNotificationEffect(
                UserTeamRemovedNotification, [self.captain]
            )
            self.assertNotificationEffect(
                ManagerTeamRemovedNotification, [self.activity.owner]
            )
            self.assertTransitionEffect(
                TeamMemberStateMachine.auto_remove, self.team_member
            )
            self.assertTransitionEffect(
                TeamMemberStateMachine.auto_remove, self.captain_member
            )

    def test_auto_remove_team_member(self):
        self.model = self.team_member
        self.model.states.auto_remove()

        with self.execute():
            self.assertNotificationEffect(
                TeamParticipantRemovedNotification, [self.team_member.user]
            )

    def test_auto_remove_captain(self):
        self.model = self.captain_member
        self.model.states.auto_remove()

        with self.execute():
            self.assertNoNotificationEffect(TeamParticipantRemovedNotification)

    def test_schedule_team(self):
        self.model = self.team
        self.model.states.schedule()

        with self.execute():
            self.assertNotificationEffect(
                UserTeamScheduledNotification, [self.captain]
            )
            self.assertNotificationEffect(
                UserTeamMemberScheduledNotification, [self.team_member.user]
            )
