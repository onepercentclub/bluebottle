from datetime import timedelta, date

from django.core import mail
from django.utils.timezone import now

from bluebottle.initiatives.tests.factories import (
    InitiativeFactory,
    InitiativePlatformSettingsFactory,
)
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.utils import BluebottleTestCase
from bluebottle.time_based.models import ScheduleParticipant, ScheduleRegistration, TimeContribution
from bluebottle.time_based.tests.factories import (
    DateActivityFactory,
    DateActivitySlotFactory,
    DateParticipantFactory,
    DateRegistrationFactory,
    DeadlineActivityFactory,
    DeadlineParticipantFactory,
    DeadlineRegistrationFactory,
    PeriodicActivityFactory,
    PeriodicRegistrationFactory,
    ScheduleRegistrationFactory,
    ScheduleActivityFactory,
    TeamFactory,
    TeamMemberFactory,
    InterestFactory,
)


class ParticipantTriggerTestCase:
    expected_status = "succeeded"
    expected_contribution_status = "succeeded"
    expected_preparation_status = "succeeded"
    contribution_type = 'period'

    def setUp(self):
        super().setUp()
        self.settings = InitiativePlatformSettingsFactory.create(
            activity_types=[self.activity_factory._meta.model.__name__.lower()]
        )
        self.admin_user = BlueBottleUserFactory.create(is_staff=True)
        self.user = BlueBottleUserFactory()

        self.initiative = InitiativeFactory(owner=self.user)

        self.create_activity()
        self.initiative.states.submit()
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)

        mail.outbox = []

    def create_activity(self):
        self.activity = self.activity_factory.create(
            initiative=self.initiative,
            review=False,
            capacity=4,
            registration_deadline=None,
            preparation=timedelta(hours=1),
        )

    def get_duration(self):
        return self.activity.duration

    def test_initial(self):
        self.register()

        self.assertEqual(self.participant.status, self.expected_status)
        self.assertTrue(
            self.activity.followers.filter(user=self.participant.user).exists()
        )

        contribution = self.participant.contributions.get(
            timecontribution__contribution_type=self.contribution_type
        )
        self.assertEqual(contribution.status, self.expected_contribution_status)
        self.assertEqual(contribution.value, self.get_duration())

        preparation_contribution = self.participant.preparation_contributions.get()

        self.assertEqual(preparation_contribution.value, self.activity.preparation)
        self.assertEqual(
            preparation_contribution.status, self.expected_preparation_status
        )

    @property
    def expected_withdraw_subject(self):
        return 'You have withdrawn from the activity "{}"'.format(self.activity.title)

    @property
    def expected_withdraw_manager_subject(self):
        return 'A participant has withdrawn from your activity "{}"'.format(self.activity.title)

    def test_withdraw(self):
        self.test_initial()
        mail.outbox = []
        self.participant.states.withdraw(save=True)
        self.assertEqual(self.participant.status, "withdrawn")
        self.assertEqual(len(mail.outbox), 2)

        self.assertEqual(
            mail.outbox[0].subject,
            self.expected_withdraw_subject
        )
        self.assertEqual(
            mail.outbox[1].subject,
            self.expected_withdraw_manager_subject
        )

        self.assertFalse(
            self.activity.followers.filter(user=self.participant.user).exists()
        )
        contribution = self.participant.contributions.get(
            timecontribution__contribution_type=self.contribution_type
        )
        self.assertEqual(contribution.status, "failed")

        preparation_contribution = self.participant.preparation_contributions.first()
        self.assertEqual(preparation_contribution.status, "failed")

    def test_fill(self):
        self.activity.capacity = 1
        self.activity.save()

        self.test_initial()

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "full")

    def test_fill_change_capacity(self):
        self.test_initial()

        self.activity.capacity = 1
        self.activity.save()

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "full")

    def test_withdraw_unfill(self):
        self.activity.capacity = 1

        self.test_withdraw()

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "open")

    def test_remove_unfill(self):
        self.activity.capacity = 1
        self.activity.save()

        self.test_remove()

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "open")

    def test_reapply(self):
        self.test_withdraw()
        self.participant.states.reapply(save=True)
        self.assertEqual(self.participant.status, self.expected_status)

        self.assertTrue(
            self.activity.followers.filter(user=self.participant.user).exists()
        )

        contribution = self.participant.contributions.get(
            timecontribution__contribution_type=self.contribution_type
        )
        self.assertEqual(contribution.status, self.expected_contribution_status)

        preparation_contribution = self.participant.preparation_contributions.first()
        self.assertEqual(
            preparation_contribution.status, self.expected_contribution_status
        )

    @property
    def expected_removed_subject(self):
        return 'You have been removed as participant for the activity "{}"'.format(
            self.activity.title
        )

    @property
    def expected_removed_manager_subject(self):
        return 'A participant has been removed from your activity "{}"'.format(
            self.activity.title
        )

    def test_remove(self):
        self.test_initial()

        mail.outbox = []
        self.participant.states.remove(save=True)
        self.assertEqual(self.participant.status, "removed")
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(
            mail.outbox[0].subject,
            self.expected_removed_subject
        )
        self.assertEqual(
            mail.outbox[1].subject,
            self.expected_removed_manager_subject
        )

        self.assertFalse(
            self.activity.followers.filter(user=self.participant.user).exists()
        )
        contribution = self.participant.contributions.get(
            timecontribution__contribution_type=self.contribution_type
        )
        self.assertEqual(contribution.status, "failed")

        preparation_contribution = self.participant.preparation_contributions.first()
        self.assertEqual(preparation_contribution.status, "failed")

    def test_readd(self):
        self.test_remove()
        mail.outbox = []
        self.participant.states.readd(save=True)
        self.assertEqual(self.participant.status, self.expected_status)

        self.assertTrue(
            self.activity.followers.filter(user=self.participant.user).exists()
        )

        contribution = self.participant.contributions.get(
            timecontribution__contribution_type=self.contribution_type
        )
        self.assertEqual(contribution.status, self.expected_contribution_status)

        preparation_contribution = self.participant.preparation_contributions.first()
        self.assertEqual(
            preparation_contribution.status, self.expected_contribution_status
        )

    def test_reject(self):
        self.test_initial()
        self.participant.states.reject(save=True)
        self.assertEqual(self.participant.status, "rejected")

        self.assertFalse(
            self.activity.followers.filter(user=self.participant.user).exists()
        )
        contribution = self.participant.contributions.get(
            timecontribution__contribution_type=self.contribution_type
        )
        self.assertEqual(contribution.status, "failed")

        preparation_contribution = self.participant.preparation_contributions.first()
        self.assertEqual(preparation_contribution.status, "failed")

    def test_accept(self):
        self.test_reject()

        self.participant.states.accept(save=True)
        self.assertEqual(self.participant.status, self.expected_status)

        self.assertTrue(
            self.activity.followers.filter(user=self.participant.user).exists()
        )

        contribution = self.participant.contributions.get(
            timecontribution__contribution_type=self.contribution_type
        )
        self.assertEqual(contribution.status, self.expected_contribution_status)

        preparation_contribution = self.participant.preparation_contributions.first()
        self.assertEqual(
            preparation_contribution.status, self.expected_contribution_status
        )


class DeadlineParticipantTriggerCase(ParticipantTriggerTestCase, BluebottleTestCase):
    activity_factory = DeadlineActivityFactory

    def create_activity(self):
        self.activity = self.activity_factory.create(
            initiative=self.initiative,
            start=None,
            deadline=None,
            review=False,
            capacity=4,
            registration_deadline=None,
            preparation=timedelta(hours=1),
        )

    def create(self, user=None, as_user=None):
        if not user:
            user = BlueBottleUserFactory.create()

        if not as_user:
            as_user = user

        self.participant = DeadlineParticipantFactory.create(
            activity=self.activity, user=user, as_user=as_user
        )

    def register(self):
        user = BlueBottleUserFactory.create()
        registration = DeadlineRegistrationFactory.create(
            activity=self.activity,
            user=user,
            as_user=user
        )
        self.participant = registration.participants.get()

    future = date.today() + timedelta(days=7)
    passed = date.today() - timedelta(days=7)

    def assert_initial(self, status, start=None, deadline=None):
        self.activity.start = start
        self.activity.deadline = deadline
        self.activity.save()

        self.register()
        self.assertEqual(self.participant.status, status)

    def assert_reapply(self, status):
        self.participant.states.withdraw(save=True)
        self.assertEqual(self.participant.status, 'withdrawn')
        self.participant.states.reapply(save=True)
        self.assertEqual(self.participant.status, status)

    def assert_readd(self, status):
        self.participant.states.remove(save=True)
        self.assertEqual(self.participant.status, 'removed')
        self.participant.states.readd(save=True)
        self.assertEqual(self.participant.status, status)

    def test_initial_deadline_in_future(self):
        self.assert_initial('succeeded', start=None, deadline=self.future)

    def test_reapply_deadline_in_future(self):
        self.assert_initial('succeeded', start=None, deadline=self.future)
        self.assert_reapply('succeeded')

    def test_readd_deadline_in_future(self):
        self.assert_initial('succeeded', start=None, deadline=self.future)
        self.assert_readd('succeeded')

    def test_initial_deadline_in_past(self):
        self.assert_initial('succeeded', start=None, deadline=self.passed)

    def test_readd_deadline_in_past(self):
        self.assert_initial('succeeded', start=None, deadline=self.passed)
        self.assert_readd('succeeded')

    def test_initial_start_in_future(self):
        self.assert_initial('accepted', start=self.future, deadline=None)

    def test_reapply_start_in_future(self):
        self.assert_initial('accepted', start=self.future, deadline=None)
        self.assert_reapply('accepted')

    def test_readd_start_in_future(self):
        self.assert_initial('accepted', start=self.future, deadline=None)
        self.assert_readd('accepted')

    def test_initial_start_in_past(self):
        self.assert_initial('succeeded', start=self.passed, deadline=None)

    def test_reapply_start_in_past(self):
        self.assert_initial('succeeded', start=self.passed, deadline=None)
        self.assert_reapply('succeeded')

    def test_readd_start_in_past(self):
        self.assert_initial('succeeded', start=self.passed, deadline=None)
        self.assert_readd('succeeded')

    def test_initial_start_in_past_deadline_in_future(self):
        self.assert_initial('succeeded', start=self.passed, deadline=self.future)

    def test_reapply_start_in_past_deadline_in_future(self):
        self.assert_initial('succeeded', start=self.passed, deadline=self.future)
        self.assert_reapply('succeeded')

    def test_readd_start_in_past_deadline_in_future(self):
        self.assert_initial('succeeded', start=self.passed, deadline=self.future)
        self.assert_readd('succeeded')

    def test_initial_added_through_admin(self):
        mail.outbox = []
        self.create(as_user=self.admin_user)
        self.assertEqual(self.participant.status, self.expected_status)

        self.assertEqual(self.participant.registration.status, "accepted")

        self.assertEqual(len(mail.outbox), 1)

        self.assertEqual(
            mail.outbox[0].subject,
            'You have been added to the activity "{}" 🎉'.format(self.activity.title),
        )

    def test_register_before_start(self):
        self.activity.start = date.today() + timedelta(days=3)
        self.activity.save()

        self.register()

        self.assertEqual(self.participant.status, "accepted")
        contribution = self.participant.contributions.get(
            timecontribution__contribution_type="period"
        )
        self.assertEqual(contribution.status, "new")

    def test_register_on_start(self):
        self.activity.start = date.today()
        self.activity.save()

        self.register()

        self.assertEqual(self.participant.status, "succeeded")
        contribution = self.participant.contributions.get(
            timecontribution__contribution_type="period"
        )
        self.assertEqual(contribution.status, "succeeded")

    def test_added_through_admin_before_start(self):
        self.activity.start = date.today() + timedelta(days=3)
        self.activity.save()

        self.create(as_user=self.admin_user)

        self.assertEqual(self.participant.status, "accepted")
        contribution = self.participant.contributions.get(
            timecontribution__contribution_type="period"
        )
        self.assertEqual(contribution.status, "new")

    def test_accept_before_start(self):
        self.activity.start = date.today() + timedelta(days=3)
        self.activity.review = True
        self.activity.save()

        self.register()
        self.assertEqual(self.participant.status, "new")

        self.participant.registration.states.accept(save=True)
        self.participant.refresh_from_db()

        self.assertEqual(self.participant.status, "accepted")
        contribution = self.participant.contributions.get(
            timecontribution__contribution_type="period"
        )
        self.assertEqual(contribution.status, "new")

    def test_initial_removed_through_admin(self):
        self.create(as_user=self.admin_user)
        mail.outbox = []

        self.participant.states.remove()
        self.participant.execute_triggers(user=self.admin_user, send_messages=True)
        self.participant.save()

        self.assertEqual(self.participant.status, "removed")
        self.assertEqual(self.participant.contributions.first().status, "failed")

        self.assertEqual(len(mail.outbox), 2)

        self.assertEqual(
            mail.outbox[-2].subject,
            'You have been removed as participant for the activity "{}"'.format(
                self.activity.title
            ),
        )
        self.assertEqual(
            mail.outbox[-1].subject,
            'A participant has been removed from your activity "{}"'.format(
                self.activity.title
            ),
        )

    def test_withdraw_unfill_notifies_interested(self):
        interested = BlueBottleUserFactory.create()
        InterestFactory.create(activity=self.activity, user=interested)

        self.activity.capacity = 1
        self.activity.save()
        self.register()
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "full")

        mail.outbox = []
        self.participant.states.withdraw(save=True)
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "open")

        subjects = [message.subject for message in mail.outbox]
        self.assertIn(
            'A spot has opened up for an activity on Test.',
            subjects,
        )
        self.assertTrue(
            any(interested.email in message.to for message in mail.outbox)
        )

    def test_remove_unfill_notifies_interested(self):
        interested = BlueBottleUserFactory.create()
        InterestFactory.create(activity=self.activity, user=interested)

        self.activity.capacity = 1
        self.activity.save()
        self.register()
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "full")

        mail.outbox = []
        self.participant.states.remove(save=True)
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "open")

        subjects = [message.subject for message in mail.outbox]
        self.assertIn(
            'A spot has opened up for an activity on Test.',
            subjects,
        )
        self.assertTrue(
            any(interested.email in message.to for message in mail.outbox)
        )

    def test_reject_pending_applicant_does_not_notify_interested(self):
        interested = BlueBottleUserFactory.create()
        InterestFactory.create(activity=self.activity, user=interested)

        self.activity.review = True
        self.activity.capacity = 1
        self.activity.save()

        self.register()
        self.participant.registration.states.accept(save=True)

        self.register()
        pending = self.participant
        self.assertEqual(pending.status, "new")

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "full")

        mail.outbox = []
        pending.states.reject(save=True)

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "full")

        subjects = [message.subject for message in mail.outbox]
        self.assertNotIn(
            'A spot has opened up for an activity on Test.',
            subjects,
        )

    def test_initial_succeed_activity(self):
        self.activity.deadline = date.today() - timedelta(days=4)
        self.activity.save()

        self.create(as_user=self.admin_user)

        self.assertEqual(self.participant.status, "succeeded")
        self.assertEqual(self.participant.contributions.first().status, "succeeded")
        self.assertEqual(self.participant.activity.status, "succeeded")

    def test_expire(self):
        self.test_initial_succeed_activity()

        self.participant.states.withdraw(save=True)
        self.assertEqual(self.participant.status, "withdrawn")
        self.assertEqual(self.participant.contributions.first().status, "failed")
        self.assertEqual(self.participant.activity.status, "expired")


class PeriodicParticipantTriggerCase(ParticipantTriggerTestCase, BluebottleTestCase):
    activity_factory = PeriodicActivityFactory

    def register(self):
        user = BlueBottleUserFactory.create()
        self.registration = PeriodicRegistrationFactory.create(
            activity=self.activity,
            user=user,
            as_user=user
        )
        self.registration.refresh_from_db()
        self.participant = self.registration.participants.first()
        slot = self.participant.slot
        slot.states.start(save=True)
        slot.states.finish(save=True)
        self.participant.refresh_from_db()

    def test_single_preparation_contribution(self):
        self.register()
        preparation = TimeContribution.objects.get(
            contributor__activity=self.activity, contribution_type="preparation"
        )

        self.assertEqual(preparation.contributor, self.participant)

    def test_remove_unfill(self):
        # Skip this test for periodic activity
        pass

    def test_withdraw(self):
        pass

    def test_withdraw_unfill(self):
        pass

    def test_reapply(self):
        pass

    def test_fill_unfill(self):
        self.activity.capacity = 1
        self.activity.save()
        self.register()
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "full")
        self.registration.states.stop(save=True)
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "open")


class ScheduleParticipantTriggerCase(ParticipantTriggerTestCase, BluebottleTestCase):
    activity_factory = ScheduleActivityFactory
    expected_status = "accepted"
    expected_contribution_status = "new"

    def register(self):
        user = BlueBottleUserFactory.create()
        self.registration = ScheduleRegistrationFactory.create(
            activity=self.activity,
            user=user,
            as_user=user
        )
        self.participant = self.registration.participants.first()
        self.participant.save()

    def schedule(self, when):
        slot = self.participant.slot
        slot.start = when
        slot.save()
        self.participant.refresh_from_db()

    def test_initial(self):
        super().test_initial()
        self.registration.refresh_from_db()
        self.assertEqual(self.registration.status, "accepted")

    def test_fill(self):
        self.activity.capacity = 1
        self.activity.save()

        self.test_initial()

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "full")

    def test_remove_unfill(self):
        self.activity.capacity = 1
        self.activity.save()

        self.test_remove()

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "open")

    def _create_accepted_registrations(self, count):
        for _ in range(count):
            user = BlueBottleUserFactory.create()
            ScheduleRegistrationFactory.create(
                activity=self.activity,
                user=user,
                as_user=user,
            )

    def _add_participants_via_back_office_inline(self, count):
        """
        Simulate StateMachineAdmin.save_formset: run triggers for all inline
        forms before saving any of them.
        """
        participants = []
        for _ in range(count):
            user = BlueBottleUserFactory.create()
            participant = ScheduleParticipant(activity=self.activity, user=user)
            participant.execute_triggers(user=self.admin_user)
            participants.append(participant)

        for participant in participants:
            participant.save()

        return participants

    def _add_participants_via_back_office_sequential(self, count):
        """
        Simulate adding participants one at a time with save after each trigger run.
        """
        participants = []
        for _ in range(count):
            user = BlueBottleUserFactory.create()
            participant = ScheduleParticipant(activity=self.activity, user=user)
            participant.execute_triggers(user=self.admin_user)
            participant.save()
            participants.append(participant)

        return participants

    def test_back_office_batch_add_locks_activity_at_capacity(self):
        """
        Adding multiple participants via the back-office inline should lock the
        activity once all participants are saved and registrations exist.
        """
        self._create_accepted_registrations(2)
        participants = []

        for _ in range(2):
            user = BlueBottleUserFactory.create()
            participant = ScheduleParticipant(activity=self.activity, user=user)
            participant.execute_triggers(user=self.admin_user)
            participants.append(participant)

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.accepted_participants.count(), 2)
        self.assertEqual(self.activity.status, "open")

        for participant in participants:
            participant.save()

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.accepted_participants.count(), 4)
        self.assertEqual(self.activity.status, "full")

    def test_back_office_sequential_add_locks_activity_at_capacity(self):
        """
        Adding participants one at a time evaluates lock with an accurate count
        on the final add, because each participant is saved before the next trigger run.
        """
        self._create_accepted_registrations(2)

        self._add_participants_via_back_office_sequential(2)

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.accepted_participants.count(), 4)
        self.assertEqual(self.activity.status, "full")

    def test_capacity_change_then_back_office_inline_add_locks_activity(self):
        """
        Reproduce the reported steps: start at capacity 2, increase to 4,
        then add two participants via the back-office inline.
        """
        self.activity.capacity = 2
        self.activity.save()
        self._create_accepted_registrations(2)

        self.activity.capacity = 4
        self.activity.save()

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.accepted_participants.count(), 2)
        self.assertEqual(self.activity.status, "open")

        self._add_participants_via_back_office_inline(2)

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.accepted_participants.count(), 4)
        self.assertEqual(self.activity.status, "full")

    def test_back_office_inline_add_evaluates_lock_before_registrations_exist(self):
        """
        During trigger evaluation the activity stays open because schedule
        registrations are only created in post_save after the participant is saved.
        """
        self._create_accepted_registrations(2)

        user = BlueBottleUserFactory.create()
        participant = ScheduleParticipant(activity=self.activity, user=user)

        participant.execute_triggers(user=self.admin_user)

        self.assertEqual(self.activity.accepted_participants.count(), 2)
        self.assertFalse(
            ScheduleRegistration.objects.filter(
                activity=self.activity,
                user=user,
            ).exists()
        )
        self.assertEqual(self.activity.status, "open")

        participant.save()

        self.activity.refresh_from_db()
        self.assertTrue(
            ScheduleRegistration.objects.filter(
                activity=self.activity,
                user=user,
            ).exists()
        )
        self.assertEqual(self.activity.accepted_participants.count(), 3)
        self.assertEqual(self.activity.status, "open")

    def test_schedule(self):
        self.register()
        self.schedule(now() + timedelta(days=1))
        contribution = self.participant.contributions.get(
            timecontribution__contribution_type=self.contribution_type
        )
        self.assertEqual(contribution.status, "new")
        preparation = self.participant.preparation_contributions.first()
        self.assertEqual(preparation.status, "succeeded")

        self.assertEqual(self.participant.status, "scheduled")

    def test_schedule_passed(self):
        self.register()
        self.schedule(now() - timedelta(days=4))

        self.participant.refresh_from_db()
        self.assertEqual(self.participant.status, "succeeded")

        contribution = self.participant.contributions.get(
            timecontribution__contribution_type=self.contribution_type
        )
        self.assertEqual(contribution.status, "succeeded")
        preparation = self.participant.preparation_contributions.first()
        self.assertEqual(preparation.status, "succeeded")

    def test_initial_succeed_activity(self):
        self.activity.deadline = date.today() - timedelta(days=4)
        self.activity.save()

        self.assertEqual(self.activity.status, "expired")

        self.register()
        self.schedule(now() - timedelta(days=2))

        self.assertEqual(self.participant.status, "succeeded")
        self.assertEqual(self.participant.contributions.first().status, "succeeded")
        self.assertEqual(self.participant.activity.status, "succeeded")

    def test_expire(self):
        self.test_initial_succeed_activity()

        self.participant.states.remove(save=True)

        self.assertEqual(self.participant.status, "removed")
        self.assertEqual(self.participant.contributions.first().status, "failed")
        self.assertEqual(self.participant.activity.status, "expired")


class TeamScheduleParticipantTriggerTestCase(BluebottleTestCase):
    def setUp(self):
        self.captain = BlueBottleUserFactory.create()
        initiative = InitiativeFactory.create()
        self.activity = ScheduleActivityFactory.create(
            team_activity=True, initiative=initiative
        )
        initiative.states.submit()
        initiative.states.approve(save=True)
        self.activity.states.publish(save=True)

    def create(self):
        self.team = TeamFactory.create(activity=self.activity, user=self.captain)
        self.team_member = TeamMemberFactory.create(team=self.team)
        self.participant = self.team_member.participants.get()

    def schedule(self, when):
        slot = self.team.slots.get()

        slot.start = when
        slot.duration = timedelta(hours=2)
        slot.is_online = True

        slot.save()

        self.participant.refresh_from_db()

    def test_initiate(self):
        self.create()
        self.assertEqual(self.participant.status, "accepted")

        self.assertEqual(self.participant.contributions.get().status, "new")

    def test_schedule(self):
        self.create()
        self.schedule(now() + timedelta(days=1))

        self.assertStatus(self.participant, "scheduled")
        self.assertStatus(self.participant.contributions.get(), "new")

    def test_reject_team_member(self):
        self.create()
        self.schedule(now() + timedelta(days=1))

        self.team_member.states.reject(save=True)

        self.assertStatus(self.participant, "rejected")
        self.assertStatus(self.participant.contributions.get(), "failed")

    def test_accept_rejected_team_member(self):
        self.test_reject_team_member()

        self.team_member.states.accept(save=True)

        self.assertStatus(self.participant, "scheduled")
        self.assertStatus(self.participant.contributions.get(), "new")

    def test_accept_rejected_team_member_unscheduled_slot(self):
        self.create()

        self.team_member.states.reject(save=True)
        self.assertStatus(self.participant, "rejected")

        self.team_member.states.accept(save=True)
        self.assertStatus(self.participant, "accepted")
        self.assertStatus(self.participant.contributions.get(), "new")

    def test_accept_rejected_team_member_finished_slot(self):
        self.create()
        self.schedule(now())
        self.schedule(now() - timedelta(days=2))
        self.assertStatus(self.participant, "succeeded")

        self.team_member.states.reject(save=True)
        self.assertStatus(self.participant, "rejected")
        self.assertStatus(self.participant.contributions.get(), "failed")

        self.team_member.states.accept(save=True)
        self.assertStatus(self.participant, "succeeded")
        self.assertStatus(self.participant.contributions.get(), "succeeded")

    def test_succeed(self):
        self.create()
        self.schedule(now())
        self.schedule(now() - timedelta(days=2))

        self.participant.refresh_from_db()
        self.assertEqual(self.participant.status, "succeeded")

        self.assertEqual(self.participant.contributions.get().status, "succeeded")

    def test_initial_succeed_activity(self):
        self.activity.deadline = date.today() - timedelta(days=4)
        self.activity.save()

        self.assertEqual(self.activity.status, "expired")

        self.create()
        self.schedule(now() - timedelta(days=2))

        self.assertEqual(self.participant.status, "succeeded")
        self.assertEqual(self.participant.contributions.first().status, "succeeded")
        self.assertEqual(self.participant.activity.status, "succeeded")

    def test_expire(self):
        self.test_initial_succeed_activity()

        self.team_member.states.remove(save=True)
        self.participant.states.remove(save=True)
        self.assertEqual(self.participant.status, "removed")
        self.assertEqual(self.participant.contributions.first().status, "failed")
        self.assertEqual(self.participant.activity.status, "expired")


class DateParticipantTriggerCase(ParticipantTriggerTestCase, BluebottleTestCase):
    activity_factory = DateActivityFactory
    expected_status = 'accepted'
    contribution_type = 'date'
    expected_contribution_status = 'new'

    def create(self, user=None, as_user=None):
        if not user:
            user = BlueBottleUserFactory.create()

        if not as_user:
            as_user = user

        slot = DateActivitySlotFactory.create(
            activity=self.activity
        )

        self.participant = DateParticipantFactory.create(
            activity=self.activity, user=user, slot=slot, as_user=as_user
        )

    def register(self):
        user = BlueBottleUserFactory.create()
        registration = DateRegistrationFactory.create(
            activity=self.activity,
            user=user,
            as_user=user
        )
        self.participant = DateParticipantFactory.create(
            activity=self.activity, user=user, slot=self.activity.slots.get(), registration=registration
        )

    def test_reapply_after_remove(self):
        self.test_remove()
        self.participant.states.reapply(save=True)
        self.assertEqual(self.participant.status, self.expected_status)

        self.assertTrue(
            self.activity.followers.filter(user=self.participant.user).exists()
        )
        contribution = self.participant.contributions.get(
            timecontribution__contribution_type=self.contribution_type
        )
        self.assertEqual(contribution.status, self.expected_contribution_status)

    def get_duration(self):
        return self.activity.slots.get().duration

    @property
    def expected_removed_subject(self):
        return 'You have been removed from a time slot for the activity "{}"'.format(
            self.activity.title
        )

    @property
    def expected_removed_manager_subject(self):
        return 'A participant has been removed from a time slot for your activity "{}"'.format(
            self.activity.title
        )

    @property
    def expected_withdraw_manager_subject(self):
        return 'A participant has withdrawn from a time slot for your activity "{}"'.format(self.activity.title)

    def test_fill(self):
        slot = self.activity.slots.get()
        slot.capacity = 1
        slot.save()

        self.test_initial()

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "full")

    def join_slot(self, slot):
        user = BlueBottleUserFactory.create()
        registration = DateRegistrationFactory.create(
            activity=self.activity, user=user, as_user=user
        )
        return DateParticipantFactory.create(
            activity=self.activity,
            user=user,
            slot=slot,
            registration=registration,
            as_user=user
        )

    def test_slot_starts_after_join(self):
        slot = self.activity.slots.get()
        participant = self.join_slot(slot)

        slot.start = now() - timedelta(hours=1)
        slot.duration = timedelta(hours=3)
        slot.save()
        self.assertStatus(slot, "running")

        self.assertStatus(participant, "accepted")
        self.assertStatus(participant.contributions.get(timecontribution__contribution_type="date"), "new")
        self.assertStatus(self.activity, "full")

    def test_join_running_slot(self):
        slot = self.activity.slots.get()
        slot.start = now() - timedelta(hours=1)
        slot.duration = timedelta(hours=3)
        slot.save()
        self.assertStatus(slot, "running")

        participant = self.join_slot(slot)

        self.assertStatus(participant, "accepted")
        self.assertStatus(participant.contributions.get(timecontribution__contribution_type="date"), "new")
        self.assertStatus(self.activity, "full")

    def test_join_finished_slot(self):
        slot = self.activity.slots.get()
        slot.start = now() - timedelta(days=2)
        slot.save()
        self.assertStatus(slot, "finished")

        participant = self.join_slot(slot)

        self.assertStatus(participant, "succeeded")
        self.assertStatus(participant.contributions.get(timecontribution__contribution_type="date"), "succeeded")

    def test_join_upcoming_slot_next_to_finished_slot(self):
        past_slot = self.activity.slots.get()
        past_slot.start = now() - timedelta(days=2)
        past_slot.save()
        upcoming_slot = DateActivitySlotFactory.create(
            activity=self.activity,
            start=now() + timedelta(days=2)
        )

        participant = self.join_slot(upcoming_slot)

        self.assertStatus(participant, "accepted")
        self.assertStatus(participant.contributions.get(timecontribution__contribution_type="date"), "new")
        self.assertStatus(self.activity, "open")
