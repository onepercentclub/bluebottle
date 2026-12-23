from datetime import timedelta

from dateutil.relativedelta import relativedelta
from django.core import mail
from django.utils.timezone import now

from bluebottle.activities.tasks import data_retention_contribution_task
from bluebottle.fsm.state import TransitionNotPossible
from bluebottle.initiatives.tests.factories import (
    InitiativeFactory,
    InitiativePlatformSettingsFactory,
)
from bluebottle.members.models import MemberPlatformSettings
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.utils import BluebottleTestCase
from bluebottle.time_based.models import PeriodicParticipant, PeriodicRegistration
from bluebottle.time_based.tests.factories import (
    TeamFactory,
    TeamMemberFactory,
    DeadlineActivityFactory,
    DeadlineRegistrationFactory,
    PeriodicActivityFactory,
    PeriodicRegistrationFactory,
    ScheduleActivityFactory,
    ScheduleRegistrationFactory,
    TeamScheduleRegistrationFactory, DateActivityFactory, DateRegistrationFactory, DateParticipantFactory,
    DateActivitySlotFactory,
)


class RegistrationTriggerTestCase:
    def setUp(self):
        super().setUp()
        self.settings = InitiativePlatformSettingsFactory.create(
            activity_types=[self.activity_factory._meta.model.__name__.lower()]
        )

        self.user = BlueBottleUserFactory()
        self.initiative = InitiativeFactory(owner=self.user)

        self.activity = self.activity_factory.create(
            initiative=self.initiative,
            review=False,
            capacity=4,
            registration_deadline=None,
        )
        self.initiative.states.submit()
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)

        mail.outbox = []

    def create(self):
        self.registration = self.factory.create(
            activity=self.activity,
            user=self.user,
            as_user=self.user,
        )

    def test_initial(self):
        self.create()
        self.assertEqual(self.registration.status, "accepted")

        self.assertEqual(
            mail.outbox[0].subject,
            'You have a new participant for your activity "{}" 🎉'.format(
                self.activity.title
            ),
        )
        self.assertEqual(
            mail.outbox[1].subject,
            'You have joined the activity "{}"'.format(self.activity.title),
        )

    def test_initial_review(self):
        self.activity.review = True
        self.activity.save()

        self.create()

        self.assertEqual(self.registration.status, "new")

        self.assertEqual(
            len(mail.outbox),
            2,
        )

        self.assertEqual(
            mail.outbox[-2].subject,
            f'You have a new application for your activity "{self.activity.title}" 🎉',
        )
        self.assertEqual(
            mail.outbox[-1].subject,
            f'You have applied to the activity "{self.activity.title}"',
        )

    def test_accept(self):
        self.test_initial_review()
        self.registration.states.accept(save=True)

        self.assertEqual(
            mail.outbox[-1].subject,
            'You have been accepted to the activity "{}"'.format(self.activity.title),
        )

    def test_fill(self):
        for _ in range(self.activity.capacity - 1):
            user = BlueBottleUserFactory.create()
            self.factory.create(
                activity=self.activity,
                user=user,
                as_relation='user',
            )
        self.create()
        self.assertEqual(self.registration.status, "accepted")
        self.assertEqual(self.registration.activity.status, "full")

    def test_fill_accept(self):
        self.activity.review = True
        self.activity.save()

        for registration in self.factory.create_batch(
            self.activity.capacity - 1, activity=self.activity
        ):
            registration.states.accept(save=True)

        self.create()
        self.registration.states.accept(save=True)

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "full")

    def test_reject(self):
        self.activity.review = True
        self.activity.save()

        self.create()
        self.registration.states.reject(save=True)

        self.assertEqual(
            mail.outbox[-1].subject,
            'You have been rejected from the activity "{}"'.format(
                self.activity.title
            ),
        )


class DateRegistrationTriggerTestCase(
    RegistrationTriggerTestCase, BluebottleTestCase
):
    activity_factory = DateActivityFactory
    factory = DateRegistrationFactory

    def setUp(self):
        super().setUp()
        self.slot = DateActivitySlotFactory.create(
            activity=self.activity,
            start=now() + timedelta(days=2)
        )

    def create(self):
        self.registration = self.factory.create(
            activity=self.activity,
            user=self.user,
            as_user=self.user,
        )

        self.participant = DateParticipantFactory.create(
            user=self.user,
            registration=self.registration,
            slot=self.slot,
            activity=self.activity,
            as_user=self.user,
        )
        self.contribution = self.participant.contributions.first()

    def test_initial(self):
        self.create()

        self.assertEqual(self.registration.participants.count(), 1)
        self.assertStatus(self.registration, "accepted")
        self.assertStatus(self.participant, "accepted")

        self.assertEqual(
            mail.outbox[0].subject,
            'A participant has registered for a time slot for your activity "{}"'.format(self.activity.title),
        )
        self.assertEqual(
            mail.outbox[1].subject,
            'You\'ve registered for a time slot for the activity "{}"'.format(self.activity.title),
        )

    def test_initial_review(self):
        super().test_initial_review()
        self.assertEqual(self.registration.participants.count(), 1)
        self.assertStatus(self.registration, "new")
        self.assertStatus(self.participant, "new")

    def test_initial_review_multiple_slots(self):
        self.activity.review = True
        self.activity.save()
        self.create()
        DateParticipantFactory.create(
            user=self.user,
            registration=self.registration,
            slot=DateActivitySlotFactory.create(activity=self.activity),
            activity=self.activity,
            as_user=self.user,
        )
        self.registration.states.accept(save=True)

        subjects = [message.subject for message in mail.outbox]
        self.assertNotIn(
            'You\'ve registered for a time slot for the activity "{}"'.format(self.activity.title),
            subjects
        )
        self.assertEqual(
            subjects.count('You have been accepted to the activity "{}"'.format(self.activity.title)),
            1
        )

    def test_join_slot_after_accept(self):
        self.test_accept()
        mail.outbox = []

        participant = DateParticipantFactory.create(
            user=self.user,
            registration=self.registration,
            slot=DateActivitySlotFactory.create(activity=self.activity),
            activity=self.activity,
            as_user=self.user,
        )

        self.assertStatus(participant, "accepted")
        self.assertEqual(participant.registration, self.registration)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        self.assertEqual(
            mail.outbox[0].subject,
            'You\'ve registered for a time slot for the activity "{}"'.format(self.activity.title),
        )

    def test_initial_past(self):
        self.test_initial()
        self.slot.start = now() - timedelta(days=3)
        self.slot.save()
        self.assertEqual(self.registration.participants.count(), 1)
        self.assertStatus(self.slot, "finished")
        self.assertStatus(self.registration, "accepted")
        self.assertStatus(self.participant, "succeeded")
        self.assertStatus(self.contribution, "succeeded")

    def test_initial_review_past(self):
        super().test_initial_review()
        self.slot.start = now() - timedelta(days=3)

        self.slot.save()
        self.assertEqual(self.registration.participants.count(), 1)
        self.assertStatus(self.slot, "finished")
        self.assertStatus(self.registration, "new")
        self.assertStatus(self.participant, "new")
        self.assertStatus(self.contribution, "new")

    def test_accept_review_past(self):
        self.test_initial_review_past()
        self.registration.states.accept(save=True)
        self.assertStatus(self.registration, "accepted")
        self.assertStatus(self.participant, "succeeded")
        self.assertStatus(self.contribution, "succeeded")

    def test_accept_multiple_slots(self):
        other_slot = DateActivitySlotFactory.create(
            activity=self.activity,
            start=now() + timedelta(days=5),
            title='Second slot',
        )
        self.test_initial_review()
        DateParticipantFactory.create(
            user=self.user,
            registration=self.registration,
            slot=other_slot,
            activity=self.activity,
            as_user=self.user,
        )
        mail.outbox = []

        self.registration.states.accept(save=True)

        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        self.assertIn('Good news! You have been accepted to an activity', body)
        self.assertNotIn('indicated below', body)
        self.assertNotIn('counting on your participation', body)
        self.assertIn(self.slot.title, body)
        self.assertIn(other_slot.title, body)
        self.assertNotIn('will be in contact', body)

    def test_accept_past(self):
        super().test_accept()
        self.slot.start = now() - timedelta(days=3)
        self.slot.save()
        self.assertStatus(self.registration, "accepted")
        self.assertStatus(self.participant, "succeeded")
        self.assertStatus(self.contribution, "succeeded")

    def test_withdraw(self):
        super().test_accept()
        self.registration.states.withdraw(save=True)
        self.assertStatus(self.registration, "withdrawn")
        self.assertStatus(self.participant, "withdrawn")
        self.assertStatus(self.contribution, "failed")

    def test_withdraw_after_past(self):
        super().test_accept()
        self.slot.start = now() - timedelta(days=3)
        self.slot.save()
        self.assertStatus(self.participant, "succeeded")
        self.registration.states.withdraw(save=True)
        self.assertStatus(self.registration, "withdrawn")
        # Past participation remains succeeded; hours stay counted.
        self.assertStatus(self.participant, "succeeded")
        self.assertStatus(self.contribution, "succeeded")

    def test_withdraw_past(self):
        super().test_accept()
        self.registration.states.withdraw(save=True)
        self.assertStatus(self.registration, "withdrawn")
        self.assertStatus(self.participant, "withdrawn")
        self.slot.start = now() - timedelta(days=3)
        self.slot.save()
        self.assertStatus(self.registration, "withdrawn")
        self.assertStatus(self.participant, "withdrawn")
        self.assertStatus(self.contribution, "failed")

    def test_reject(self):
        super().test_reject()
        self.assertStatus(self.registration, "rejected")
        self.assertStatus(self.participant, "rejected")
        self.assertStatus(self.participant.contributions.first(), "failed")
        self.assertStatus(self.contribution, "failed")

    def test_reject_after_succeed(self):
        super().test_accept()
        self.slot.start = now() - timedelta(days=3)
        self.slot.save()
        self.assertRaises(TransitionNotPossible, self.registration.states.reject)

    def test_fill(self):
        self.slot.capacity = 1
        self.slot.save()

        mail.outbox = []
        self.assertEqual(len(mail.outbox), 0)
        self.create()

        self.assertStatus(self.registration, "accepted")
        self.assertStatus(self.participant, "accepted")
        self.assertStatus(self.slot, "full")

    def test_fill_accept(self):
        super().test_initial_review()

        self.slot.capacity = 1
        self.slot.save()

        self.registration.states.accept(save=True)

        self.assertStatus(self.registration, "accepted")
        self.assertStatus(self.participant, "accepted")
        self.assertStatus(self.slot, "full")

    def test_reject_then_accept(self):
        super().test_reject()
        self.registration.states.accept(save=True)

        self.assertEqual(self.registration.participants.get().status, "accepted")

    def test_reject_then_accept_resets_contribution(self):
        self.test_reject_then_accept()

        self.assertStatus(self.registration, "accepted")
        self.assertStatus(self.participant, "accepted")
        self.assertStatus(self.contribution, "new")

    def test_reject_then_accept_after_slot_finished(self):
        super().test_reject()
        self.slot.start = now() - timedelta(days=3)
        self.slot.save()
        self.assertStatus(self.slot, "finished")
        self.assertStatus(self.contribution, "failed")

        self.registration.states.accept(save=True)

        self.assertStatus(self.registration, "accepted")
        self.assertStatus(self.participant, "succeeded")
        self.assertStatus(self.contribution, "succeeded")

    def test_reject_then_accept_with_preparation(self):
        self.activity.review = True
        self.activity.save()
        self.create()
        self.activity.preparation = timedelta(hours=2)
        self.activity.save()
        preparation = self.participant.contributions.get(
            timecontribution__contribution_type="preparation"
        )
        self.assertStatus(preparation, "new")

        self.registration.states.reject(save=True)
        self.assertStatus(preparation, "failed")

        self.registration.states.accept(save=True)

        self.assertStatus(self.participant, "accepted")
        self.assertStatus(preparation, "new")
        self.assertStatus(self.contribution, "new")

    def test_initial_keeps_single_new_contribution(self):
        self.create()

        self.assertStatus(self.participant, "accepted")
        self.assertEqual(self.participant.contributions.count(), 1)
        self.assertStatus(self.contribution, "new")


class DeadlineRegistrationTriggerTestCase(
    RegistrationTriggerTestCase, BluebottleTestCase
):
    activity_factory = DeadlineActivityFactory
    factory = DeadlineRegistrationFactory

    def test_initial(self):
        super().test_initial()
        self.assertEqual(len(self.registration.participants.all()), 1)

        participant = self.registration.participants.get()
        self.assertEqual(participant.status, "succeeded")

    def test_initial_review(self):
        super().test_initial_review()
        self.assertEqual(len(self.registration.participants.all()), 1)
        self.assertEqual(self.registration.participants.get().status, "new")

    def test_initial_remote(self):
        from bluebottle.activities.models import RemoteMember

        remote_user = RemoteMember.objects.create(
            email='remote@example.com',
            first_name='Remote',
            last_name='User',
        )
        self.registration = self.factory.create(
            activity=self.activity,
            user=None,
            remote_user=remote_user,
        )

        self.assertEqual(self.registration.status, "accepted")
        participant = self.registration.participants.get()
        self.assertEqual(participant.status, "succeeded")

    def test_initial_remote_review(self):
        from bluebottle.activities.models import RemoteMember

        self.activity.review = True
        self.activity.save()

        remote_user = RemoteMember.objects.create(
            email='remote@example.com',
            first_name='Remote',
            last_name='User',
        )
        self.registration = self.factory.create(
            activity=self.activity,
            user=None,
            remote_user=remote_user,
        )

        self.assertEqual(self.registration.status, "new")
        self.assertEqual(self.registration.participants.get().status, "new")

    def test_accept(self):
        super().test_accept()
        self.assertEqual(self.registration.participants.get().status, "succeeded")

    def test_reject(self):
        super().test_reject()
        self.assertEqual(self.registration.participants.get().status, "rejected")

    def test_reject_then_accept(self):
        super().test_reject()
        self.registration.states.accept(save=True)

        self.assertEqual(self.registration.participants.get().status, "succeeded")


class PeriodicRegistrationTriggerTestCase(
    RegistrationTriggerTestCase, BluebottleTestCase
):
    activity_factory = PeriodicActivityFactory
    factory = PeriodicRegistrationFactory

    def test_initial(self):
        super().test_initial()
        self.assertEqual(self.registration.status, "accepted")
        self.assertEqual(self.registration.participants.count(), 1)
        self.assertEqual(self.registration.participants.get().status, "new")

    def test_initial_review(self):
        super().test_initial_review()
        self.assertEqual(self.registration.participants.count(), 1)
        self.assertEqual(self.registration.participants.get().status, "new")

    def test_accept(self):
        super().test_accept()
        self.assertEqual(self.registration.participants.count(), 1)
        self.assertEqual(self.registration.participants.get().status, "accepted")

    def test_remove(self):
        self.test_accept()

        participant = self.registration.participants.get()
        contribution = participant.contributions.first()
        self.assertEqual(contribution.status, "new")

        mail.outbox = []

        self.registration.states.remove(save=True)

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(
            mail.outbox[0].subject,
            f'You have been removed from the activity "{self.activity.title}"'
        )

        self.assertEqual(self.registration.status, "removed")
        self.assertEqual(self.registration.participants.count(), 1)
        participant.refresh_from_db()
        contribution.refresh_from_db()
        self.assertEqual(participant.status, "removed")
        self.assertEqual(contribution.status, "failed")

    def test_unfill_remove(self):
        self.test_fill()
        self.registration.states.remove(save=True)

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "open")

    def test_restore(self):
        self.test_remove()

        mail.outbox = []
        self.registration.states.restore(save=True)

        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(
            mail.outbox[0].subject,
            f'Your contribution to the activity "{self.activity.title}" has been restarted',
        )
        self.assertEqual(
            mail.outbox[1].subject,
            f'A participant for your activity "{self.activity.title}" has restarted',
        )

        self.assertEqual(self.registration.status, "accepted")
        participant = self.registration.participants.get()
        contribution = participant.contributions.first()
        self.assertEqual(participant.status, "accepted")
        self.assertEqual(contribution.status, "new")

    def test_fill_restore(self):
        self.test_fill()
        self.registration.states.remove(save=True)
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "open")

        self.registration.states.restore(save=True)

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "full")
        self.assertEqual(self.registration.status, "accepted")
        self.assertEqual(self.registration.participants.get().status, "accepted")

    def test_stop(self):
        self.test_initial()
        mail.outbox = []
        self.registration.states.stop(save=True)
        participant = self.registration.participants.get()
        self.assertEqual(participant.status, "removed")
        self.assertEqual(participant.contributions.get().status, "failed")
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(
            mail.outbox[0].subject,
            f'Your contribution to the activity "{self.activity.title}" has been stopped',
        )
        self.assertEqual(
            mail.outbox[1].subject,
            f'A participant for your activity "{self.activity.title}" has stopped',
        )

    def test_stop_keeps_finished_participants(self):
        self.test_initial()
        first_slot = self.activity.slots.get()
        first_slot.states.start(save=True)
        first_slot.states.finish(save=True)

        finished = first_slot.participants.get()
        running = self.registration.participants.exclude(pk=finished.pk).get()
        self.assertEqual(finished.status, "succeeded")
        self.assertEqual(running.status, "new")

        self.registration.states.stop(save=True)

        finished.refresh_from_db()
        running.refresh_from_db()
        self.assertEqual(finished.status, "succeeded")
        self.assertEqual(finished.contributions.get().status, "succeeded")
        self.assertEqual(running.status, "removed")
        self.assertEqual(running.contributions.get().status, "failed")

    def test_delete(self):
        self.test_initial()
        first_slot = self.activity.slots.get()
        first_slot.states.start(save=True)
        first_slot.states.finish(save=True)
        finished = first_slot.participants.get()
        running = self.registration.participants.exclude(pk=finished.pk).get()

        self.registration.delete()

        finished = PeriodicParticipant.objects.get(pk=finished.pk)
        running = PeriodicParticipant.objects.get(pk=running.pk)
        self.assertIsNone(finished.registration)
        self.assertEqual(finished.status, "succeeded")
        self.assertEqual(finished.contributions.get().status, "succeeded")
        self.assertIsNone(running.registration)
        self.assertEqual(running.status, "removed")
        self.assertEqual(running.contributions.get().status, "failed")

    def test_data_retention_keeps_finished_contributions(self):
        self.test_initial()
        first_slot = self.activity.slots.get()
        first_slot.states.start(save=True)
        first_slot.states.finish(save=True)
        finished = first_slot.participants.get()

        member_settings = MemberPlatformSettings.load()
        member_settings.retention_anonymize = 6
        member_settings.save()
        PeriodicRegistration.objects.filter(pk=self.registration.pk).update(
            created=now() - relativedelta(months=8)
        )

        data_retention_contribution_task()

        finished = PeriodicParticipant.objects.get(pk=finished.pk)
        self.assertFalse(PeriodicRegistration.objects.filter(pk=self.registration.pk).exists())
        self.assertEqual(finished.status, "succeeded")
        self.assertEqual(finished.contributions.get().status, "succeeded")

    def test_unfill_stop(self):
        self.test_fill()
        self.registration.states.stop(save=True)

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "open")

    def test_start(self):
        self.test_initial()
        self.registration.states.stop(save=True)
        mail.outbox = []
        self.registration.states.start(save=True)
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(
            mail.outbox[0].subject,
            f'Your contribution to the activity "{self.activity.title}" has been restarted',
        )
        self.assertEqual(
            mail.outbox[1].subject,
            f'A participant for your activity "{self.activity.title}" has restarted',
        )

    def test_fill_start(self):
        self.test_fill()
        self.registration.states.stop(save=True)
        self.registration.states.start(save=True)

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "full")


class ScheduleRegistationTriggerTestCase(
    RegistrationTriggerTestCase, BluebottleTestCase
):
    activity_factory = ScheduleActivityFactory
    factory = ScheduleRegistrationFactory

    def test_initial(self):
        super().test_initial()
        self.assertEqual(len(self.registration.participants.all()), 1)

        participant = self.registration.participants.get()
        self.assertEqual(participant.status, "accepted")

    def test_initial_review(self):
        super().test_initial_review()
        self.assertEqual(len(self.registration.participants.all()), 1)
        self.assertEqual(self.registration.participants.get().status, "new")

    def test_accept(self):
        super().test_accept()
        self.assertEqual(self.registration.participants.get().status, "accepted")

    def test_reject(self):
        super().test_reject()
        self.assertEqual(self.registration.participants.get().status, "rejected")

    def test_reject_then_accept(self):
        super().test_reject()
        self.registration.states.accept(save=True)

        self.assertEqual(self.registration.participants.get().status, "accepted")


class TeamScheduleRegistrationTriggerTestCase(
    RegistrationTriggerTestCase, BluebottleTestCase
):
    activity_factory = ScheduleActivityFactory
    factory = TeamScheduleRegistrationFactory

    def setUp(self):
        super().setUp()
        self.activity.team_activity = True
        self.activity.save()

    def create(self):
        self.registration = self.factory.create(
            activity=self.activity,
            user=self.user,
            as_user=self.user,
        )
        self.team = TeamFactory.create(
            registration=self.registration,
            activity=self.activity,
            user=self.registration.user
        )

    def test_initial(self):
        self.create()
        self.assertEqual(self.registration.status, "accepted")
        self.assertEqual(self.team.status, "accepted")
        self.assertEqual(self.team.team_members.get().status, "active")
        self.assertEqual(
            self.team.team_members.get().participants.get().status,
            "accepted",
        )

        self.assertEqual(len(mail.outbox), 2)

        self.assertEqual(
            mail.outbox[0].subject,
            'You have a new team for your activity "{}" 🎉'.format(self.activity.title),
        )
        self.assertEqual(
            mail.outbox[1].subject,
            'You have registered your team to the activity "{}"'.format(
                self.activity.title
            ),
        )
        self.assertIn(
            "You registered your team to an activity on Test!",
            mail.outbox[1].body,
        )
        self.assertIn(self.activity.title, mail.outbox[1].body)

    def test_initial_review(self):
        self.activity.review = True
        self.activity.save()

        self.create()
        self.assertEqual(self.registration.status, "new")

        self.assertEqual(len(mail.outbox), 2)

        self.assertEqual(
            mail.outbox[0].subject,
            f'A new team has applied to your activity "{self.activity.title}" 🎉',
        )
        self.assertEqual(
            mail.outbox[1].subject,
            'You have registered your team on "Test"'
        )
        self.assertEqual(self.team.status, "new")
        self.assertEqual(self.team.team_members.get().status, "active")
        self.assertEqual(
            self.team.team_members.get().participants.get().status, "new"
        )

    def test_reject_and_accept_with_removed_team_member(self):
        self.test_initial_review()
        removed = TeamMemberFactory.create(team=self.team)
        other = TeamMemberFactory.create(team=self.team)
        removed.states.remove(save=True)

        self.registration.states.reject(save=True)
        self.registration.states.accept(save=True)

        captain = self.team.team_members.get(user=self.user)
        for member in [captain, other]:
            participant = member.participants.get()
            self.assertEqual(participant.status, "accepted")
            self.assertEqual(participant.contributions.get().status, "new")

    def test_reject(self):
        self.activity.review = True
        self.activity.save()

        self.create()
        self.registration.states.reject(save=True)

        self.assertEqual(
            mail.outbox[-1].subject,
            'Your team has been rejected from the activity "{}"'.format(
                self.activity.title
            ),
        )

        self.team.refresh_from_db()

        self.assertEqual(self.team.status, "rejected")
        self.assertEqual(self.team.team_members.get().status, "rejected")

        self.assertEqual(
            self.team.team_members.get().participants.get().status,
            "rejected",
        )

    def test_accept(self):
        self.test_initial_review()
        self.registration.states.accept(save=True)

        self.assertEqual(
            mail.outbox[-1].subject,
            'Your team has been accepted to the activity "{}"'.format(
                self.activity.title
            ),
        )

        self.team.refresh_from_db()
        self.assertEqual(self.team.status, "accepted")
        self.assertEqual(self.team.team_members.get().status, "active")

        self.assertEqual(
            self.team.team_members.get().participants.get().status,
            "accepted",
        )
