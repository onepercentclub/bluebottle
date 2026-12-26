from datetime import date, datetime, timedelta
from dateutil.relativedelta import relativedelta
from unittest.mock import Mock
from django.core import mail
from django.template import defaultfilters
from django.utils.timezone import get_current_timezone, now, make_aware

from bluebottle.activities.messages.participant import InactiveParticipantAddedNotification
from bluebottle.activities.models import Organizer
from bluebottle.initiatives.tests.factories import (
    InitiativeFactory,
    InitiativePlatformSettingsFactory,
)
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.utils import BluebottleTestCase, TriggerTestCase
from bluebottle.time_based.effects.effects import (
    CreateNextSlotEffect,
    CreatePeriodicParticipantsEffect,
)
from bluebottle.time_based.messages import (
    ParticipantAddedNotification, ManagerParticipantAddedOwnerNotification,
)
from bluebottle.time_based.messages.participants import UserScheduledNotification
from bluebottle.time_based.messages.registrations import ManagerRegistrationCreatedNotification, \
    ManagerRegistrationCreatedReviewNotification, \
    UserRegistrationAcceptedNotification, UserRegistrationRejectedNotification, UserRegistrationStoppedNotification, \
    UserRegistrationRestartedNotification, PeriodicUserAppliedNotification, PeriodicUserJoinedNotification, \
    ScheduleUserJoinedNotification
from bluebottle.time_based.models import DateActivitySlot, DateRegistration, Interest
from bluebottle.time_based.states.participants import PeriodicParticipantStateMachine
from bluebottle.time_based.tests.factories import (
    DateActivityFactory,
    DateRegistrationFactory,
    DateActivitySlotFactory,
    DateParticipantFactory,
    DeadlineActivityFactory,
    DeadlineParticipantFactory,
    PeriodicActivityFactory,
    PeriodicRegistrationFactory,
    PeriodicSlotFactory,
    ScheduleRegistrationFactory,
    ScheduleActivityFactory,
    ScheduleSlotFactory, RegisteredDateActivityFactory, RegisteredDateParticipantFactory,
    InterestFactory,
)
from bluebottle.time_based.triggers.triggers import (
    activity_will_not_be_full,
    spots_taken_after_release,
)
from tenant_extras.utils import TenantLanguage


class TimeBasedActivityTriggerTestCase():
    def setUp(self):
        super().setUp()
        self.settings = InitiativePlatformSettingsFactory.create(
            activity_types=[self.factory._meta.model.__name__.lower()]
        )

        self.user = BlueBottleUserFactory()
        self.initiative = InitiativeFactory(owner=self.user)

        self.activity = self.factory.create(initiative=self.initiative, review=False)

    def test_initial(self):
        organizer = self.activity.contributors.instance_of(Organizer).get()
        self.assertEqual(organizer.status, 'new')

    def test_delete(self):
        self.activity.states.delete(save=True)
        organizer = self.activity.contributors.instance_of(Organizer).get()
        self.assertEqual(organizer.status, 'failed')

    def test_reject(self):
        self.initiative.states.submit(save=True)
        mail.outbox = []

        self.activity.states.reject(save=True)
        organizer = self.activity.contributors.instance_of(Organizer).get()
        self.assertEqual(organizer.status, 'failed')
        self.assertEqual(
            mail.outbox[0].subject,
            'Your activity "{}" has been rejected'.format(self.activity.title)
        )

    def test_submit_initiative(self):
        self.initiative.states.submit(save=True)
        self.activity.refresh_from_db()

        self.assertEqual(self.activity.status, 'draft')

    def test_publish_initiative_already_approved(self):
        self.initiative.states.submit(save=True)
        self.initiative.states.approve(save=True)

        activity = self.factory.create(initiative=self.initiative)
        activity.states.publish(save=True)

        self.assertEqual(activity.status, 'open')

    def test_submit_initiative_not_approved(self):
        self.initiative.states.submit(save=True)

        activity = self.factory.create(initiative=self.initiative)
        if self.activity.states.submit:
            activity.states.submit(save=True)
            self.assertEqual(activity.status, 'submitted')

    def test_cancel(self):
        self.activity.states.cancel(save=True)
        self.assertEqual(self.activity.status, 'cancelled')

        organizer = self.activity.contributors.instance_of(Organizer).get()
        self.assertEqual(organizer.status, 'failed')

        self.assertEqual(
            mail.outbox[-1].subject,
            'Your activity "{}" has been cancelled'.format(self.activity.title)
        )

    def test_change_registration_deadline(self):
        self.initiative.states.submit(save=True)
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)

        self.activity.refresh_from_db()

        self.activity.registration_deadline = date.today() - timedelta(days=1)
        self.activity.save()

        self.assertEqual(self.activity.status, "registration_closed")

        self.activity = self.factory._meta.model.objects.get(pk=self.activity.pk)
        self.activity.registration_deadline = date.today() + timedelta(days=1)
        self.activity.save()

        self.assertEqual(self.activity.status, "open")

    def test_change_preparation_time(self):
        self.initiative.states.submit(save=True)
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)

        self.activity.refresh_from_db()

        self.participant_factory.create_batch(
            3, activity=self.activity, status="accepted"
        )

        self.activity.preparation = timedelta(hours=2)
        self.activity.save()

        for participant in self.activity.participants.all():
            preparation_contributions = participant.contributions.filter(
                timecontribution__contribution_type="preparation"
            )

            self.assertEqual(len(preparation_contributions), 1)
            self.assertEqual(preparation_contributions.get().value, timedelta(hours=2))

        self.activity.preparation = None
        self.activity.save()

        for participant in self.activity.participants.all():
            preparation_contributions = participant.contributions.filter(
                timecontribution__contribution_type="preparation"
            )

            self.assertEqual(len(preparation_contributions), 0)


class DateActivityTriggerTestCase(TimeBasedActivityTriggerTestCase, BluebottleTestCase):
    factory = DateActivityFactory
    participant_factory = DateParticipantFactory

    def test_unset_registration_deadline(self):
        self.initiative.states.submit(save=True)
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)

        self.activity.refresh_from_db()

        self.activity.registration_deadline = date.today() - timedelta(days=1)
        self.activity.save()

        self.assertEqual(self.activity.status, "registration_closed")

        self.activity = self.factory._meta.model.objects.get(pk=self.activity.pk)
        self.activity.refresh_from_db()
        self.activity.registration_deadline = None
        self.activity.save()

        self.assertEqual(self.activity.status, "open")

    def test_cancel_cancels_upcoming_slots(self):
        self.initiative.states.submit(save=True)
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)
        self.activity.refresh_from_db()

        upcoming_slot = self.activity.slots.get()
        past_slot = DateActivitySlotFactory.create(
            activity=self.activity,
            start=now() - timedelta(days=2)
        )
        registration = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        participant = DateParticipantFactory.create(registration=registration, slot=upcoming_slot)

        self.activity.states.cancel(save=True)

        upcoming_slot.refresh_from_db()
        past_slot.refresh_from_db()
        participant.refresh_from_db()
        self.assertEqual(upcoming_slot.status, 'cancelled')
        self.assertEqual(past_slot.status, 'finished')
        self.assertEqual(participant.status, 'cancelled')
        self.assertEqual(participant.contributions.get().status, 'failed')

    def test_cancel_cancels_pending_participants_on_upcoming_slots(self):
        self.activity.review = True
        self.activity.save()
        self.initiative.states.submit(save=True)
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)
        self.activity.refresh_from_db()

        slot = self.activity.slots.get()
        user = BlueBottleUserFactory.create()
        registration = DateRegistrationFactory.create(
            activity=self.activity, user=user, as_user=user
        )
        participant = DateParticipantFactory.create(registration=registration, slot=slot)
        self.assertEqual(participant.status, 'new')

        self.activity.states.cancel(save=True)

        participant.refresh_from_db()
        self.assertEqual(participant.status, 'cancelled')
        self.assertEqual(participant.contributions.get().status, 'failed')

    def test_cancel_cancels_accepted_and_pending_participants_on_one_slot(self):
        self.activity.review = True
        self.activity.save()
        self.initiative.states.submit(save=True)
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)
        self.activity.refresh_from_db()

        slot = self.activity.slots.get()
        accepted_user = BlueBottleUserFactory.create()
        accepted_registration = DateRegistrationFactory.create(
            activity=self.activity, user=accepted_user, as_user=accepted_user
        )
        accepted = DateParticipantFactory.create(registration=accepted_registration, slot=slot)
        accepted_registration.states.accept(save=True)
        accepted.refresh_from_db()
        user = BlueBottleUserFactory.create()
        pending_registration = DateRegistrationFactory.create(
            activity=self.activity, user=user, as_user=user
        )
        pending = DateParticipantFactory.create(registration=pending_registration, slot=slot)
        self.assertEqual(accepted.status, 'accepted')
        self.assertEqual(pending.status, 'new')

        self.activity.states.cancel(save=True)

        for participant in [accepted, pending]:
            participant.refresh_from_db()
            self.assertEqual(participant.status, 'cancelled')
            self.assertEqual(participant.contributions.get().status, 'failed')

    def test_cancel_cancels_pending_participants_on_running_slot(self):
        self.activity.review = True
        self.activity.save()
        self.initiative.states.submit(save=True)
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)
        self.activity.refresh_from_db()

        slot = self.activity.slots.get()
        user = BlueBottleUserFactory.create()
        registration = DateRegistrationFactory.create(
            activity=self.activity, user=user, as_user=user
        )
        participant = DateParticipantFactory.create(registration=registration, slot=slot)
        slot.start = now() - timedelta(minutes=30)
        slot.save()
        slot.refresh_from_db()
        self.assertEqual(slot.status, 'running')

        self.activity.states.cancel(save=True)

        slot.refresh_from_db()
        participant.refresh_from_db()
        self.assertEqual(slot.status, 'running')
        self.assertEqual(participant.status, 'cancelled')
        self.assertEqual(participant.contributions.get().status, 'failed')

    def test_registration_deadline_closes_slots(self):
        self.initiative.states.submit(save=True)
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)
        self.activity.refresh_from_db()

        slot = self.activity.slots.first()
        self.assertEqual(slot.status, "open")

        self.activity.registration_deadline = date.today() - timedelta(days=1)
        self.activity.save()
        self.activity.refresh_from_db()
        slot.refresh_from_db()

        self.assertEqual(self.activity.status, "registration_closed")
        self.assertEqual(slot.status, "registration_closed")

        self.activity.registration_deadline = date.today() + timedelta(days=1)
        self.activity.save()
        self.activity.refresh_from_db()
        slot.refresh_from_db()

        self.assertEqual(self.activity.status, "open")
        self.assertEqual(slot.status, "open")

    def test_registration_deadline_reopen_notifies_interested(self):
        self.initiative.states.submit(save=True)
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)
        self.activity.refresh_from_db()

        slot = self.activity.slots.first()
        interested = BlueBottleUserFactory.create()
        InterestFactory.create(
            activity=self.activity,
            slot=slot,
            user=interested,
        )

        self.activity.registration_deadline = date.today() - timedelta(days=1)
        self.activity.save()
        self.activity.refresh_from_db()
        slot.refresh_from_db()

        self.assertEqual(self.activity.status, "registration_closed")
        self.assertEqual(slot.status, "registration_closed")

        mail.outbox = []
        self.activity.registration_deadline = date.today() + timedelta(days=1)
        self.activity.save()
        self.activity.refresh_from_db()
        slot.refresh_from_db()

        self.assertEqual(self.activity.status, "open")
        self.assertEqual(slot.status, "open")

        subjects = [message.subject for message in mail.outbox]
        self.assertIn(
            'A spot has opened up for an activity on Test.',
            subjects,
        )
        self.assertTrue(
            any(interested.email in message.to for message in mail.outbox)
        )

    def test_registration_closed_reopens_to_full_when_slot_at_capacity(self):
        self.initiative.states.submit(save=True)
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)
        self.activity.refresh_from_db()

        slot = self.activity.slots.first()
        slot.capacity = 1
        slot.save()

        registration = DateRegistrationFactory.create(
            activity=self.activity, status='accepted'
        )
        DateParticipantFactory.create(registration=registration, slot=slot)

        self.activity.refresh_from_db()
        slot.refresh_from_db()
        self.assertEqual(self.activity.status, "full")
        self.assertEqual(slot.status, "full")

        self.activity.registration_deadline = date.today() - timedelta(days=1)
        self.activity.save()
        self.activity.refresh_from_db()
        slot.refresh_from_db()

        self.assertEqual(self.activity.status, "registration_closed")
        self.assertEqual(slot.status, "registration_closed")

        self.activity = self.factory._meta.model.objects.get(pk=self.activity.pk)
        self.activity.registration_deadline = date.today() + timedelta(days=1)
        self.activity.save()
        self.activity.refresh_from_db()
        slot.refresh_from_db()

        self.assertEqual(self.activity.status, "full")
        self.assertEqual(slot.status, "full")

    def test_withdraw_while_registration_closed_does_not_reopen(self):
        self.initiative.states.submit(save=True)
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)
        self.activity.refresh_from_db()

        slot = self.activity.slots.first()
        registration = DateRegistrationFactory.create(
            activity=self.activity, status='accepted'
        )
        participant = DateParticipantFactory.create(
            registration=registration, slot=slot
        )

        self.activity.registration_deadline = date.today() - timedelta(days=1)
        self.activity.save()
        self.activity.refresh_from_db()
        slot.refresh_from_db()

        self.assertEqual(self.activity.status, "registration_closed")
        self.assertEqual(slot.status, "registration_closed")

        participant.states.withdraw(save=True)
        self.activity.refresh_from_db()
        slot.refresh_from_db()

        self.assertEqual(self.activity.status, "registration_closed")
        self.assertEqual(slot.status, "registration_closed")

    def test_remove_while_registration_closed_does_not_reopen(self):
        self.initiative.states.submit(save=True)
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)
        self.activity.refresh_from_db()

        slot = self.activity.slots.first()
        registration = DateRegistrationFactory.create(
            activity=self.activity, status='accepted'
        )
        participant = DateParticipantFactory.create(
            registration=registration, slot=slot
        )

        self.activity.registration_deadline = date.today() - timedelta(days=1)
        self.activity.save()
        self.activity.refresh_from_db()
        slot.refresh_from_db()

        self.assertEqual(self.activity.status, "registration_closed")
        self.assertEqual(slot.status, "registration_closed")

        participant.states.remove(save=True)
        self.activity.refresh_from_db()
        slot.refresh_from_db()

        self.assertEqual(self.activity.status, "registration_closed")
        self.assertEqual(slot.status, "registration_closed")

    def test_add_to_expired_activity(self):
        self.initiative.states.submit(save=True)
        activity = self.factory.create(
            initiative=self.initiative,
            status='expired',
            slots=[]
        )
        slot = DateActivitySlotFactory.create(
            activity=activity,
            start=now() - timedelta(days=1),
            duration=timedelta(hours=1),
            is_online=True,
            status='finished'
        )
        participant = self.participant_factory.create(
            slot=slot,
            activity=activity,
        )
        self.assertStatus(participant, 'succeeded')
        self.assertStatus(slot, 'finished')
        self.assertStatus(activity, 'succeeded')


class DateActivitySlotTriggerTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.user = BlueBottleUserFactory()
        self.initiative = InitiativeFactory(owner=self.user)

        self.activity = DateActivityFactory.create(
            initiative=self.initiative,
            slots=[],
            review=False)
        self.slot = DateActivitySlotFactory.create(activity=self.activity)

        self.initiative.states.submit(save=True)
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)
        self.activity.refresh_from_db()

    def assertStatus(self, obj, status):
        obj.refresh_from_db()
        self.assertEqual(obj.status, status)

    def test_incomplete(self):
        self.slot.start = None
        self.slot.save()
        self.assertEqual(self.slot.status, 'draft')

    def test_complete(self):
        self.test_incomplete()
        self.slot.start = now() + timedelta(days=2)
        self.slot.save()

        self.assertStatus(self.slot, 'open')

    def test_start(self):
        self.assertStatus(self.slot, "open")
        self.slot.start = now() - timedelta(hours=1)
        self.slot.save()
        self.assertStatus(self.slot, "running")

    def test_finish_one_slot_no_participants(self):
        self.slot.start = now() - timedelta(days=1)
        self.slot.save()
        self.assertStatus(self.slot, "finished")
        self.assertStatus(self.activity, "expired")

    def test_reschedule_one_slot_no_participants(self):
        self.test_finish_one_slot_no_participants()
        self.slot.start = now() + timedelta(days=1)
        self.slot.save()
        self.assertStatus(self.slot, "open")
        self.assertStatus(self.activity, "open")

    def test_fill_slot(self):
        self.slot.capacity = 2
        self.slot.save()

        first = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        second = DateRegistrationFactory.create(activity=self.activity, status='accepted')

        self.participant = DateParticipantFactory.create(registration=first, slot=self.slot)
        DateParticipantFactory.create(registration=second, slot=self.slot)

        self.assertStatus(self.slot, "full")

    def test_fill_slot_review(self):
        self.activity.review = True
        self.activity.save()

        self.slot.capacity = 2
        self.slot.save()

        first = DateRegistrationFactory.create(activity=self.activity)
        second = DateRegistrationFactory.create(activity=self.activity)

        self.participant = DateParticipantFactory.create(registration=first, slot=self.slot)

        self.assertStatus(self.slot, "open")

        DateParticipantFactory.create(registration=second, slot=self.slot)
        first.states.accept(save=True)
        second.states.accept(save=True)

        self.assertStatus(self.slot, "full")

    def test_reopen_slot_review(self):
        self.test_fill_slot_review()

        self.participant.registration.states.reject(save=True)
        self.assertStatus(self.slot, "open")

    def test_fill_slot_reaccept(self):
        self.test_reopen_slot_review()

        self.participant.registration.states.accept(save=True)
        self.assertStatus(self.slot, "full")

    def test_reopen_slot(self):
        self.test_fill_slot()
        self.participant.states.withdraw(save=True)

        self.assertStatus(self.slot, "open")

    def test_fill_reapply(self):
        self.test_reopen_slot()
        self.participant.states.reapply(save=True)

        self.assertStatus(self.slot, "full")

    def test_reject_and_accept_participant(self):
        registration = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        participant = DateParticipantFactory.create(registration=registration, slot=self.slot)
        contribution = participant.contributions.exclude(
            timecontribution__contribution_type='preparation'
        ).get()

        participant.states.reject(save=True)
        self.assertStatus(contribution, 'failed')

        participant.states.accept(save=True)
        self.assertStatus(participant, 'accepted')
        self.assertStatus(contribution, 'new')

    def test_reject_and_accept_participant_running_slot(self):
        registration = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        participant = DateParticipantFactory.create(registration=registration, slot=self.slot)
        contribution = participant.contributions.get()

        participant.states.reject(save=True)
        self.slot.start = now() - timedelta(minutes=30)
        self.slot.save()
        self.assertStatus(self.slot, 'running')

        participant.states.accept(save=True)
        self.assertStatus(participant, 'accepted')
        self.assertStatus(contribution, 'new')

    def test_reject_and_accept_participant_slot_without_start(self):
        registration = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        participant = DateParticipantFactory.create(registration=registration, slot=self.slot)
        contribution = participant.contributions.get()

        participant.states.reject(save=True)
        self.slot.start = None
        self.slot.save()

        participant.states.accept(save=True)
        self.assertStatus(participant, 'accepted')
        self.assertStatus(contribution, 'new')

    def test_withdraw_and_accept_participant(self):
        registration = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        participant = DateParticipantFactory.create(registration=registration, slot=self.slot)
        contribution = participant.contributions.get()

        participant.states.withdraw(save=True)
        self.assertStatus(contribution, 'failed')

        participant.states.accept(save=True)
        self.assertStatus(participant, 'accepted')
        self.assertStatus(contribution, 'new')

    def test_reject_and_accept_participant_finished_slot(self):
        registration = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        participant = DateParticipantFactory.create(registration=registration, slot=self.slot)
        contribution = participant.contributions.exclude(
            timecontribution__contribution_type='preparation'
        ).get()

        participant.states.reject(save=True)
        self.slot.start = now() - timedelta(days=1)
        self.slot.save()
        self.assertStatus(contribution, 'failed')

        participant.states.accept(save=True)
        self.assertStatus(participant, 'succeeded')
        self.assertStatus(contribution, 'succeeded')

    def add_participant(self, user, as_user, slot=None):
        return DateParticipantFactory.create(
            activity=self.activity,
            user=user,
            slot=slot or self.slot,
            registration=self.activity.registrations.filter(user=user).first(),
            as_user=as_user,
        )

    def test_add_participant_to_finished_slot(self):
        self.slot.start = now() - timedelta(days=1)
        self.slot.save()
        self.assertStatus(self.slot, 'finished')
        DateActivitySlotFactory.create(
            activity=self.activity, start=now() + timedelta(days=3), capacity=1
        )
        self.activity.registration_deadline = date.today() - timedelta(days=1)
        self.activity.save()
        self.assertStatus(self.activity, 'registration_closed')
        admin = BlueBottleUserFactory.create(is_staff=True)
        registration = DateRegistrationFactory.create(activity=self.activity, status='accepted')

        participant = self.add_participant(registration.user, admin)

        self.assertStatus(participant, 'succeeded')
        self.assertStatus(participant.contributions.get(), 'succeeded')

    def test_add_participant_to_ended_slot_not_yet_finished(self):
        DateActivitySlot.objects.filter(pk=self.slot.pk).update(
            start=now() - timedelta(days=1)
        )
        self.slot.refresh_from_db()
        self.assertStatus(self.slot, 'open')
        admin = BlueBottleUserFactory.create(is_staff=True)
        registration = DateRegistrationFactory.create(activity=self.activity, status='accepted')

        participant = self.add_participant(registration.user, admin)

        self.assertStatus(participant.contributions.get(), 'succeeded')

    def test_add_participant_accepts_withdrawn_registration(self):
        self.activity.review = True
        self.activity.save()
        admin = BlueBottleUserFactory.create(is_staff=True)
        registration = DateRegistrationFactory.create(activity=self.activity, status='withdrawn')

        participant = self.add_participant(registration.user, admin)

        self.assertStatus(registration, 'accepted')
        self.assertStatus(participant, 'accepted')
        self.assertStatus(participant.contributions.get(), 'new')

    def test_add_participant_accepts_rejected_registration(self):
        self.activity.review = True
        self.activity.save()
        admin = BlueBottleUserFactory.create(is_staff=True)
        registration = DateRegistrationFactory.create(activity=self.activity, status='rejected')

        participant = self.add_participant(registration.user, admin)

        self.assertStatus(registration, 'accepted')
        self.assertStatus(participant, 'accepted')

    def test_add_participant_accepts_pending_registration(self):
        self.activity.review = True
        self.activity.save()
        admin = BlueBottleUserFactory.create(is_staff=True)
        registration = DateRegistrationFactory.create(activity=self.activity, status='new')

        participant = self.add_participant(registration.user, admin)

        self.assertStatus(registration, 'accepted')
        self.assertStatus(participant, 'accepted')

    def test_add_participant_leaves_other_slots(self):
        self.activity.review = True
        self.activity.save()
        user = BlueBottleUserFactory.create()
        registration = DateRegistrationFactory.create(activity=self.activity, user=user, as_user=user)
        rejected = self.add_participant(user, user)
        registration.states.reject(save=True)
        self.assertStatus(rejected, 'rejected')
        mail.outbox = []

        other_slot = DateActivitySlotFactory.create(activity=self.activity)
        admin = BlueBottleUserFactory.create(is_staff=True)
        participant = self.add_participant(user, admin, slot=other_slot)

        self.assertStatus(registration, 'accepted')
        self.assertStatus(participant, 'accepted')
        self.assertStatus(rejected, 'rejected')
        subjects = [message.subject for message in mail.outbox if user.email in message.to]
        self.assertFalse([subject for subject in subjects if 'You have been selected' in subject])
        self.assertTrue([subject for subject in subjects if 'You have been added' in subject])

    def test_manager_add_participant_accepts_new_registration(self):
        self.activity.review = True
        self.activity.save()
        user = BlueBottleUserFactory.create()

        participant = self.add_participant(user, self.user)

        participant.refresh_from_db()
        self.assertStatus(participant.registration, 'accepted')
        self.assertStatus(participant, 'accepted')

    def test_other_user_add_participant_keeps_registration(self):
        self.activity.review = True
        self.activity.save()
        registration = DateRegistrationFactory.create(activity=self.activity, status='withdrawn')

        self.add_participant(registration.user, BlueBottleUserFactory.create())

        self.assertStatus(registration, 'withdrawn')

    def test_join_slot_accepts_withdrawn_registration(self):
        user = BlueBottleUserFactory.create()
        registration = DateRegistrationFactory.create(
            activity=self.activity, user=user, status='withdrawn'
        )

        participant = self.add_participant(user, user)

        self.assertStatus(registration, 'accepted')
        self.assertStatus(participant, 'accepted')

    def test_join_slot_keeps_rejected_registration(self):
        self.activity.review = True
        self.activity.save()
        user = BlueBottleUserFactory.create()
        registration = DateRegistrationFactory.create(
            activity=self.activity, user=user, status='rejected'
        )

        self.add_participant(user, user)

        self.assertStatus(registration, 'rejected')

    def test_join_slot_review_restores_withdrawn_registration(self):
        self.activity.review = True
        self.activity.save()
        user = BlueBottleUserFactory.create()
        registration = DateRegistrationFactory.create(
            activity=self.activity, user=user, status='withdrawn'
        )

        participant = self.add_participant(user, user)

        self.assertStatus(registration, 'new')
        self.assertStatus(participant, 'new')

    def test_fill_slot_change_capacity(self):

        first = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        second = DateRegistrationFactory.create(activity=self.activity, status='accepted')

        DateParticipantFactory.create(registration=first, slot=self.slot)
        DateParticipantFactory.create(registration=second, slot=self.slot)

        self.slot.capacity = 2
        self.slot.save()

        self.assertStatus(self.slot, "full")

    def test_fill_free(self):
        self.slot2 = DateActivitySlotFactory.create(activity=self.activity, capacity=3)

        self.slot.capacity = 2
        self.slot.save()

        first = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        second = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        third = DateRegistrationFactory.create(activity=self.activity, status='accepted')

        DateParticipantFactory.create(registration=first, slot=self.slot)
        DateParticipantFactory.create(registration=second, slot=self.slot)

        DateParticipantFactory.create(registration=first, slot=self.slot2)
        DateParticipantFactory.create(registration=second, slot=self.slot2)
        DateParticipantFactory.create(registration=third, slot=self.slot2)

        self.assertStatus(self.slot, "full")
        self.assertStatus(self.slot2, "full")
        self.assertStatus(self.activity, "full")

    def test_registration_closed_reopens_to_full_when_all_slots_full(self):
        self.test_fill_free()

        self.activity.registration_deadline = date.today() - timedelta(days=1)
        self.activity.save()
        self.assertStatus(self.activity, "registration_closed")
        self.assertStatus(self.slot, "registration_closed")
        self.assertStatus(self.slot2, "registration_closed")

        self.activity = self.activity.__class__.objects.get(pk=self.activity.pk)
        self.activity.registration_deadline = date.today() + timedelta(days=1)
        self.activity.save()

        self.assertStatus(self.activity, "full")
        self.assertStatus(self.slot, "full")
        self.assertStatus(self.slot2, "full")

    def test_registration_closed_reopens_partially_full_slots(self):
        self.slot.capacity = 1
        self.slot.save()
        self.slot2 = DateActivitySlotFactory.create(activity=self.activity, capacity=2)

        registration = DateRegistrationFactory.create(
            activity=self.activity, status='accepted'
        )
        DateParticipantFactory.create(registration=registration, slot=self.slot)

        self.assertStatus(self.slot, "full")
        self.assertStatus(self.slot2, "open")
        self.assertStatus(self.activity, "open")

        self.activity.registration_deadline = date.today() - timedelta(days=1)
        self.activity.save()
        self.assertStatus(self.activity, "registration_closed")
        self.assertStatus(self.slot, "registration_closed")
        self.assertStatus(self.slot2, "registration_closed")

        self.activity = self.activity.__class__.objects.get(pk=self.activity.pk)
        self.activity.registration_deadline = date.today() + timedelta(days=1)
        self.activity.save()

        self.assertStatus(self.activity, "open")
        self.assertStatus(self.slot, "full")
        self.assertStatus(self.slot2, "open")

    def test_unlock_on_delete(self):

        self.slot.capacity = 2
        self.slot.save()

        first = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        second = DateRegistrationFactory.create(activity=self.activity, status='accepted')

        self.slot2 = DateActivitySlotFactory.create(activity=self.activity, capacity=3)
        participant2 = DateParticipantFactory.create(registration=first, slot=self.slot2)
        participant = DateParticipantFactory.create(registration=first, slot=self.slot)
        DateParticipantFactory.create(registration=second, slot=self.slot)
        self.assertStatus(self.slot, "full")
        participant.delete()
        self.assertStatus(self.slot, "open")
        self.assertTrue(DateRegistration.objects.filter(pk=first.pk).exists())
        participant2.delete()
        self.assertFalse(DateRegistration.objects.filter(pk=first.pk).exists())

    def test_unlock_notifies_interested(self):
        self.slot.capacity = 1
        self.slot.save()

        interested = BlueBottleUserFactory.create()
        InterestFactory.create(
            activity=self.activity,
            slot=self.slot,
            user=interested,
        )

        registration = DateRegistrationFactory.create(
            activity=self.activity, status='accepted'
        )
        participant = DateParticipantFactory.create(
            registration=registration, slot=self.slot
        )
        self.assertStatus(self.slot, "full")

        mail.outbox = []
        participant.states.withdraw(save=True)
        self.slot.refresh_from_db()
        self.assertStatus(self.slot, "open")

        subjects = [message.subject for message in mail.outbox]
        self.assertIn(
            'A spot has opened up for an activity on Test.',
            subjects,
        )
        self.assertTrue(
            any(interested.email in message.to for message in mail.outbox)
        )

    def test_increase_capacity_notifies_interested(self):
        self.slot.capacity = 1
        self.slot.save()

        interested = BlueBottleUserFactory.create()
        InterestFactory.create(
            activity=self.activity,
            slot=self.slot,
            user=interested,
        )

        registration = DateRegistrationFactory.create(
            activity=self.activity, status='accepted'
        )
        DateParticipantFactory.create(registration=registration, slot=self.slot)
        self.assertStatus(self.slot, "full")

        mail.outbox = []
        self.slot.capacity = 2
        self.slot.save()
        self.assertStatus(self.slot, "open")

        subjects = [message.subject for message in mail.outbox]
        self.assertIn(
            'A spot has opened up for an activity on Test.',
            subjects,
        )

    def test_increase_capacity_while_open_does_not_notify(self):
        self.slot.capacity = 1
        self.slot.save()

        interested = BlueBottleUserFactory.create()
        InterestFactory.create(
            activity=self.activity,
            slot=self.slot,
            user=interested,
        )

        registration = DateRegistrationFactory.create(
            activity=self.activity, status='accepted'
        )
        DateParticipantFactory.create(registration=registration, slot=self.slot)
        self.assertStatus(self.slot, "full")

        self.slot.capacity = 2
        self.slot.save()
        self.assertStatus(self.slot, "open")

        mail.outbox = []
        self.slot.capacity = 3
        self.slot.save()
        self.assertStatus(self.slot, "open")

        subjects = [message.subject for message in mail.outbox]
        self.assertNotIn(
            'A spot has opened up for an activity on Test.',
            subjects,
        )

    def test_unlock_after_deadline_does_not_notify(self):
        self.slot.capacity = 1
        self.slot.save()

        interested = BlueBottleUserFactory.create()
        InterestFactory.create(
            activity=self.activity,
            slot=self.slot,
            user=interested,
        )

        registration = DateRegistrationFactory.create(
            activity=self.activity, status='accepted'
        )
        participant = DateParticipantFactory.create(
            registration=registration, slot=self.slot
        )
        self.assertStatus(self.slot, "full")

        self.activity.registration_deadline = date.today() - timedelta(days=1)
        self.activity.save()
        self.assertStatus(self.activity, "registration_closed")
        self.assertStatus(self.slot, "registration_closed")

        mail.outbox = []
        participant.states.withdraw(save=True)
        self.assertStatus(self.slot, "registration_closed")
        self.assertStatus(self.activity, "registration_closed")

        subjects = [message.subject for message in mail.outbox]
        self.assertNotIn(
            'A spot has opened up for an activity on Test.',
            subjects,
        )

    def test_remove_notifies_interested(self):
        self.slot.capacity = 1
        self.slot.save()

        interested = BlueBottleUserFactory.create()
        InterestFactory.create(
            activity=self.activity,
            slot=self.slot,
            user=interested,
        )

        registration = DateRegistrationFactory.create(
            activity=self.activity, status='accepted'
        )
        participant = DateParticipantFactory.create(
            registration=registration, slot=self.slot
        )
        self.assertStatus(self.slot, "full")

        mail.outbox = []
        participant.states.remove(save=True)
        self.slot.refresh_from_db()
        self.assertStatus(self.slot, "open")

        subjects = [message.subject for message in mail.outbox]
        self.assertIn(
            'A spot has opened up for an activity on Test.',
            subjects,
        )
        self.assertTrue(
            any(interested.email in message.to for message in mail.outbox)
        )

    def test_reject_pending_participant_does_not_notify_interested(self):
        self.slot.capacity = 1
        self.slot.save()

        interested = BlueBottleUserFactory.create()
        InterestFactory.create(
            activity=self.activity,
            slot=self.slot,
            user=interested,
        )

        registration = DateRegistrationFactory.create(
            activity=self.activity, status='accepted'
        )
        DateParticipantFactory.create(registration=registration, slot=self.slot)
        self.assertStatus(self.slot, "full")

        self.activity.review = True
        self.activity.save()

        pending_registration = DateRegistrationFactory.create(activity=self.activity)
        pending = DateParticipantFactory.create(
            registration=pending_registration, slot=self.slot
        )
        self.assertStatus(pending, "new")

        mail.outbox = []
        pending.states.reject(save=True)

        self.assertStatus(self.slot, "full")

        subjects = [message.subject for message in mail.outbox]
        self.assertNotIn(
            'A spot has opened up for an activity on Test.',
            subjects,
        )

    def test_other_slot_interest_not_notified(self):
        self.slot.capacity = 1
        self.slot.save()

        other_slot = DateActivitySlotFactory.create(
            activity=self.activity, capacity=1
        )
        other_interested = BlueBottleUserFactory.create()
        InterestFactory.create(
            activity=self.activity,
            slot=other_slot,
            user=other_interested,
        )

        registration = DateRegistrationFactory.create(
            activity=self.activity, status='accepted'
        )
        participant = DateParticipantFactory.create(
            registration=registration, slot=self.slot
        )
        self.assertStatus(self.slot, "full")

        mail.outbox = []
        participant.states.withdraw(save=True)
        self.slot.refresh_from_db()
        self.assertStatus(self.slot, "open")

        self.assertFalse(
            any(other_interested.email in message.to for message in mail.outbox)
        )

    def test_unlock_notifies_interested_with_multiple_slots(self):
        self.slot.capacity = 1
        self.slot.save()

        DateActivitySlotFactory.create(activity=self.activity, capacity=3)

        interested = BlueBottleUserFactory.create()
        InterestFactory.create(
            activity=self.activity,
            slot=self.slot,
            user=interested,
        )

        registration = DateRegistrationFactory.create(
            activity=self.activity, status='accepted'
        )
        participant = DateParticipantFactory.create(
            registration=registration, slot=self.slot
        )
        self.assertStatus(self.slot, "full")
        self.assertStatus(self.activity, "open")

        mail.outbox = []
        participant.states.withdraw(save=True)
        self.slot.refresh_from_db()
        self.assertStatus(self.slot, "open")

        spot_messages = [
            message for message in mail.outbox
            if 'A spot has opened up for an activity on Test.' in message.subject
            and interested.email in message.to
        ]
        self.assertEqual(len(spot_messages), 1)
        html = ''
        if spot_messages[0].alternatives:
            html = spot_messages[0].alternatives[0][0]
        self.assertIn(
            'slotId={}'.format(self.slot.pk),
            spot_messages[0].body + html,
        )

    def test_fill_cancel_slot(self):
        self.slot2 = DateActivitySlotFactory.create(activity=self.activity, capacity=3)

        self.slot.capacity = 2
        self.slot.save()

        first = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        second = DateRegistrationFactory.create(activity=self.activity, status='accepted')

        DateParticipantFactory.create(registration=first, slot=self.slot)
        DateParticipantFactory.create(registration=second, slot=self.slot)

        self.slot2.states.cancel(save=True)

        self.assertStatus(self.slot, "full")
        self.assertStatus(self.activity, "full")

    def test_full_create_new_slot(self):
        self.test_fill_free()
        DateActivitySlotFactory.create(activity=self.activity, capacity=3)

        self.assertStatus(self.activity, "open")

    def test_finish_one_slot_with_participants(self):
        registration = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        DateParticipantFactory.create(
            registration=registration, activity=self.activity, slot=self.slot
        )
        self.slot.start = now() - timedelta(days=1)
        self.slot.save()
        self.assertStatus(self.slot, "finished")
        self.assertStatus(self.activity, "succeeded")

    def test_reschedule_one_slot_with_participants(self):
        self.test_finish_one_slot_with_participants()
        self.slot.start = now() + timedelta(days=1)
        self.slot.save()
        self.assertStatus(self.slot, 'open')
        self.assertStatus(self.activity, 'open')

    def test_finish_multiple_slots(self):
        self.slot2 = DateActivitySlotFactory.create(activity=self.activity)

        registration = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        DateParticipantFactory.create(
            registration=registration, activity=self.activity, slot=self.slot2
        )
        self.slot.start = now() - timedelta(days=1)
        self.slot.save()
        self.assertStatus(self.slot, "finished")
        self.assertStatus(self.activity, "open")
        self.slot2.start = now() - timedelta(days=1)
        self.slot2.save()
        self.assertStatus(self.slot2, "finished")
        self.assertStatus(self.activity, "succeeded")

    def test_reschedule_open(self):
        self.test_finish_one_slot_with_participants()
        self.slot.start = now() + timedelta(days=1)
        self.slot.save()
        self.assertStatus(self.slot, "open")

    def test_reschedule_running(self):
        self.test_finish_one_slot_with_participants()
        self.slot.start = now() - timedelta(hours=1)
        self.slot.save()
        self.assertStatus(self.slot, "running")

    def test_changed_single_date(self):
        eng = BlueBottleUserFactory.create(primary_language="en")
        registration = DateRegistrationFactory.create(activity=self.activity, user=eng, status='accepted')
        DateParticipantFactory.create(
            registration=registration, slot=self.activity.slots.get()
        )

        mail.outbox = []
        self.slot.start = now() + timedelta(days=10)
        self.slot.save()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(
            mail.outbox[0].subject,
            'The details of activity "{}" have changed'.format(self.activity.title),
        )
        with TenantLanguage("en"):
            expected_date = defaultfilters.date(self.slot.start)
            expected_time = "{} to {} ({})".format(
                defaultfilters.time(self.slot.start.astimezone(get_current_timezone())),
                defaultfilters.time(self.slot.end.astimezone(get_current_timezone())),
                self.slot.start.astimezone(get_current_timezone()).strftime("%Z"),
            )

        self.assertTrue(expected_date in mail.outbox[0].body)
        self.assertTrue(expected_time in mail.outbox[0].body)

    def test_changed_multiple_dates(self):
        eng = BlueBottleUserFactory.create(primary_language="en")
        registration = DateRegistrationFactory.create(activity=self.activity, user=eng, status='accepted')
        DateParticipantFactory.create(registration=registration, slot=self.slot)

        slot2 = DateActivitySlotFactory.create(activity=self.activity)

        registration2 = DateRegistrationFactory.create(
            activity=self.activity, user=eng, status='accepted'
        )
        DateParticipantFactory.create(registration=registration2, slot=slot2)

        mail.outbox = []
        self.slot.start = now() + timedelta(days=10)

        self.slot.execute_triggers(user=self.user, send_messages=True)
        self.slot.save()

        self.assertEqual(len(mail.outbox), 1)

        self.assertEqual(
            mail.outbox[0].subject,
            'The details of activity "{}" have changed'.format(self.activity.title),
        )

        self.assertEqual(mail.outbox[0].to[0], registration.user.email)

        with TenantLanguage("en"):
            expected_date = defaultfilters.date(self.slot.start)
            expected_time = "{} to {} ({})".format(
                defaultfilters.time(self.slot.start.astimezone(get_current_timezone())),
                defaultfilters.time(self.slot.end.astimezone(get_current_timezone())),
                self.slot.start.astimezone(get_current_timezone()).strftime("%Z"),
            )

        self.assertTrue(expected_date in mail.outbox[0].body)
        self.assertTrue(expected_time in mail.outbox[0].body)

    def test_reschedule_contributions(self):
        DateParticipantFactory.create_batch(5, activity=self.activity)

        for duration in self.slot.durations:
            self.assertEqual(duration.start, self.slot.start)
            self.assertEqual(duration.end, self.slot.start + self.slot.duration)
            self.assertEqual(duration.value, self.slot.duration)

        self.slot.start = self.slot.start + timedelta(days=1)
        self.slot.save()

        for duration in self.slot.durations:
            self.assertEqual(duration.start, self.slot.start)
            self.assertEqual(duration.end, self.slot.start + self.slot.duration)
            self.assertEqual(duration.value, self.slot.duration)

        self.slot.duration = self.slot.duration + timedelta(hours=1)
        self.slot.save()

        for duration in self.slot.durations:
            self.assertEqual(duration.start, self.slot.start)
            self.assertEqual(duration.end, self.slot.start + self.slot.duration)
            self.assertEqual(duration.value, self.slot.duration)

    def test_cancel(self):
        registration = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        participant = DateParticipantFactory.create(registration=registration, slot=self.slot)
        mail.outbox = []
        self.slot.title = "Session 1"
        self.slot.states.cancel(save=True)
        self.assertStatus(self.slot, "cancelled")
        self.assertStatus(participant, "cancelled")
        self.assertStatus(participant.contributions.first(), "failed")
        self.assertEqual(len(mail.outbox), 3)

        self.assertEqual(
            mail.outbox[1].subject,
            'A slot for your activity "{}" has been cancelled'.format(
                self.activity.title
            ),
        )

        self.assertTrue("Session 1" in mail.outbox[1].body)
        self.slot.refresh_from_db()
        self.assertEqual(self.slot.title, "Session 1")

    def test_cancel_multiple_slots(self):
        self.slot2 = DateActivitySlotFactory.create(activity=self.activity)
        self.slot.states.cancel(save=True)
        self.assertStatus(self.slot, "cancelled")
        self.assertStatus(self.activity, "open")

        self.slot2.states.cancel(save=True)
        self.assertStatus(self.slot2, "cancelled")
        self.assertStatus(self.activity, "cancelled")

    def test_cancel_last_slot(self):
        self.slot2 = DateActivitySlotFactory.create(activity=self.activity)
        self.slot2.states.cancel(save=True)
        self.assertStatus(self.slot2, "cancelled")
        self.assertStatus(self.activity, "open")

    def test_cancel_multiple_slots_succeed(self):
        self.slot2 = DateActivitySlotFactory.create(activity=self.activity)
        registration = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        DateParticipantFactory.create(
            registration=registration,
            activity=self.activity,
            slot=self.slot
        )
        self.slot.start = now() - timedelta(days=1)
        self.slot.save()

        self.assertStatus(self.slot, "finished")
        self.assertStatus(self.activity, "open")

        self.slot2.states.cancel(save=True)
        self.assertStatus(self.slot2, "cancelled")
        self.assertStatus(self.slot, "finished")
        self.assertStatus(self.activity, "succeeded")

    def test_cancel_with_cancelled_activity(self):
        registration = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        DateParticipantFactory.create(registration=registration, slot=self.activity.slots.get())

        self.activity.states.cancel(save=True)
        mail.outbox = []
        self.slot.title = "Session 3"
        self.slot.states.cancel(save=True)
        self.assertEqual(self.slot.status, "cancelled")
        self.assertEqual(len(mail.outbox), 1)

        self.assertEqual(
            mail.outbox[0].subject,
            'A slot for your activity "{}" has been cancelled'.format(
                self.activity.title
            ),
        )

        self.assertTrue("Session 3" in mail.outbox[0].body)

    def test_lock_on_start(self):
        self.slot2 = DateActivitySlotFactory.create(activity=self.activity, capacity=3)

        self.slot.capacity = 2
        self.slot.save()

        first = DateRegistrationFactory.create(activity=self.activity, status="accepted")
        second = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        third = DateRegistrationFactory.create(activity=self.activity, status='accepted')

        DateParticipantFactory.create(registration=first, slot=self.slot)

        DateParticipantFactory.create(registration=first, slot=self.slot2)
        DateParticipantFactory.create(registration=second, slot=self.slot2)
        DateParticipantFactory.create(registration=third, slot=self.slot2)

        self.slot.states.start(save=True)
        self.assertStatus(self.slot, "running")
        self.assertStatus(self.slot2, "full")
        self.assertStatus(self.activity, "full")
        self.slot.start = now() - timedelta(days=1)
        self.slot.save()
        self.assertStatus(self.slot, "finished")
        self.assertStatus(self.slot2, "full")
        self.assertStatus(self.activity, "full")

    def test_start_single_slot(self):
        self.slot.capacity = 2
        self.slot.save()

        registration = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        DateParticipantFactory.create(registration=registration, slot=self.slot)

        self.slot.states.start(save=True)
        self.assertStatus(self.slot, "running")
        self.assertStatus(self.activity, "full")
        self.slot.start = now() - timedelta(days=1)
        self.slot.save()
        self.assertStatus(self.slot, "finished")
        self.assertStatus(self.activity, "succeeded")

    def test_cancel_and_restore(self):
        self.slot2 = DateActivitySlotFactory.create(activity=self.activity, capacity=3)

        self.slot.capacity = 2
        self.slot.save()

        first = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        second = DateRegistrationFactory.create(activity=self.activity, status='accepted')
        third = DateRegistrationFactory.create(activity=self.activity, status='accepted')

        DateParticipantFactory.create(registration=first, slot=self.slot)

        DateParticipantFactory.create(registration=first, slot=self.slot2)
        DateParticipantFactory.create(registration=second, slot=self.slot2)
        DateParticipantFactory.create(registration=third, slot=self.slot2)

        self.assertStatus(self.slot2, "full")
        self.assertStatus(self.slot, "open")
        self.assertStatus(self.activity, "open")

        self.slot.states.cancel(save=True)
        self.assertStatus(self.slot2, "full")
        self.assertStatus(self.slot, "cancelled")
        self.assertStatus(self.activity, "full")

        self.slot.states.restore(save=True)
        self.assertStatus(self.slot2, "full")
        self.assertStatus(self.slot, "open")
        self.assertStatus(self.activity, "open")


class ParticipantTriggerTestCase(object):

    def setUp(self):
        super().setUp()
        self.settings = InitiativePlatformSettingsFactory.create(
            activity_types=[self.factory._meta.model.__name__.lower()]
        )

        self.user = BlueBottleUserFactory()
        self.admin_user = BlueBottleUserFactory.create(is_staff=True)
        self.initiative = InitiativeFactory.create(owner=self.user)

        self.activity = self.factory.create(
            preparation=timedelta(hours=1), initiative=self.initiative, review=False
        )
        self.review_activity = self.factory.create(
            preparation=timedelta(hours=4), initiative=self.initiative, review=True
        )

        self.initiative.states.submit(save=True)
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)
        self.review_activity.states.publish(save=True)

        self.activity.refresh_from_db()
        self.review_activity.refresh_from_db()

    def test_initial_added_through_admin(self):
        mail.outbox = []

        registration = DateRegistrationFactory.create(
            activity=self.activity,
            user=BlueBottleUserFactory.create(),
            as_user=self.admin_user,
            status='accepted'
        )
        participant = DateParticipantFactory.create(registration=registration, slot=self.activity.slots.get())
        self.assertEqual(participant.status, "accepted")

        self.assertEqual(len(mail.outbox), 1)

        self.assertEqual(
            mail.outbox[0].subject,
            'You have been added to the activity "{}" 🎉'.format(
                self.review_activity.title
            ),
        )
        self.assertTrue(
            self.review_activity.followers.filter(user=participant.user).exists()
        )
        prep = participant.preparation_contributions.first()
        self.assertEqual(prep.value, self.review_activity.preparation)
        self.assertEqual(prep.status, "succeeded")

    def test_initial_removed_through_admin(self):
        mail.outbox = []

        registration = DateRegistrationFactory.create(
            activity=self.review_activity,
            user=BlueBottleUserFactory.create(),
            as_user=self.admin_user,
            status='accepted'
        )
        participant = DateParticipantFactory.create(
            slot=self.activity.slots.get(), registration=registration
        )
        mail.outbox = []
        participant.states.remove()
        participant.execute_triggers(user=self.admin_user, send_messages=True)
        participant.save()

        self.assertEqual(participant.status, "removed")

        self.assertEqual(len(mail.outbox), 2)

        self.assertEqual(
            mail.outbox[0].subject,
            'You have been removed as participant for the activity "{}"'.format(
                self.review_activity.title
            ),
        )
        self.assertEqual(
            mail.outbox[1].subject,
            'A participant has been removed from your activity "{}"'.format(
                self.review_activity.title
            ),
        )

    def test_accept(self):
        user = BlueBottleUserFactory.create()
        registration = self.participant_factory.create(
            activity=self.review_activity, user=user, as_user=user
        )
        participant = DateParticipantFactory.create(
            slot=self.activity.slots.get(), registration=registration
        )

        mail.outbox = []
        registration.states.accept(save=True)

        self.assertEqual(registration.status, "accepted")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(
            mail.outbox[0].subject,
            'You have been selected for the activity "{}" 🎉'.format(
                self.review_activity.title
            ),
        )
        prep = participant.preparation_contributions.first()
        self.assertEqual(prep.value, self.review_activity.preparation)
        self.assertEqual(prep.status, "succeeded")

    def test_no_review_fill(self):
        registrations = DateRegistrationFactory.create_batch(
            self.activity.capacity, activity=self.activity
        )
        for registration in registrations:
            DateParticipantFactory.create(
                slot=self.activity.slots.get(), registration=registration
            )

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, "full")

    def test_no_review_fill_cancel(self):
        registrations = DateRegistrationFactory.create_batch(
            self.activity.capacity, activity=self.activity
        )
        for registration in registrations:
            DateParticipantFactory.create(
                slot=self.activity.slots.get(), registration=registration
            )

        self.activity.refresh_from_db()

        self.assertEqual(self.activity.status, "full")
        self.activity.states.cancel(save=True)

        self.assertEqual(self.activity.status, "cancelled")

    def test_review_fill(self):
        registrations = DateRegistrationFactory.create_batch(
            self.review_activity.capacity,
            activity=self.review_activity,
            user=BlueBottleUserFactory.create(),
            as_relation="user",
        )
        for registration in registrations:
            DateParticipantFactory.create(
                slot=self.review_activity.slots.get(), registration=registration
            )

        self.review_activity.refresh_from_db()

        self.assertEqual(self.activity.status, "open")

        for registration in registrations:
            registration.states.accept(save=True)

        self.review_activity.refresh_from_db()

        self.assertEqual(self.review_activity.status, "full")

    def test_remove(self):
        self.registrations = DateRegistrationFactory.create_batch(
            self.activity.capacity, activity=self.activity
        )
        for registration in self.registrations:
            DateParticipantFactory.create(
                slot=self.activity.slots.get(), registration=registration
            )

        self.activity.refresh_from_db()

        self.assertEqual(self.activity.status, "full")
        mail.outbox = []
        participant = self.registrations[0].participants.first()
        participant.states.remove(save=True)

        self.assertEqual(
            participant.contributions.exclude(
                timecontribution__contribution_type="preparation"
            )
            .get()
            .status,
            "failed",
        )
        prep = participant.preparation_contributions.first()
        self.assertEqual(prep.value, self.activity.preparation)
        self.assertEqual(prep.status, "failed")

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, 'open')

        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(
            mail.outbox[0].subject,
            'You have been removed as participant for the activity "{}"'.format(
                self.activity.title
            ),
        )
        self.assertEqual(
            mail.outbox[1].subject,
            'A participant has been removed from your activity "{}"'.format(
                self.activity.title
            ),
        )
        self.assertFalse(
            self.activity.followers.filter(user=self.participants[0].user).exists()
        )

    def test_reject(self):
        users = BlueBottleUserFactory.create_batch(self.activity.capacity)
        self.registrations = []

        for user in users:
            registration = DateRegistrationFactory.build(
                user=user,
                activity=self.review_activity,
            )
            registration.execute_triggers(user=user)
            registration.save()

            DateParticipantFactory.create(
                slot=self.activity.slots.get(), registration=registration
            )

            self.registrations.append(registration)

        mail.outbox = []
        registration = self.registrations[0]
        registration.states.reject(save=True)

        participant = registration.participants.first()

        self.assertEqual(
            participant.contributions.exclude(
                timecontribution__contribution_type="preparation"
            )
            .get()
            .status,
            "failed",
        )

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(
            mail.outbox[0].subject,
            'You have not been selected for the activity "{}"'.format(
                self.review_activity.title
            ),
        )
        self.assertFalse(
            self.review_activity.followers.filter(user=participant.user).exists()
        )


class PeriodicActivitySlotTriggerTestCase(TriggerTestCase):
    factory = PeriodicSlotFactory

    def setUp(self):
        super().setUp()
        self.settings = InitiativePlatformSettingsFactory.create(
            activity_types=[self.factory._meta.model.__name__.lower()]
        )

        self.initiative = InitiativeFactory.create(
            status='approved'
        )
        self.activity = PeriodicActivityFactory.create(
            start=date.today() + timedelta(days=10),
            deadline=date.today() + timedelta(days=20),
            initiative=self.initiative,
            status="open",
            review=False
        )
        start = make_aware(
            datetime.combine(self.activity.start, datetime.min.time()),
            get_current_timezone()
        )

        self.defaults = {
            'activity': self.activity,
            'start': start,
            'end': start + relativedelta(**{self.activity.period: 1}),
        }

        PeriodicRegistrationFactory.create_batch(
            3, activity=self.activity, status='accepted'
        )
        PeriodicRegistrationFactory.create_batch(3, activity=self.activity, status='rejected')

    def test_initiate(self):
        self.model = self.factory.build(**self.defaults)

        with self.execute():
            self.assertEffect(CreatePeriodicParticipantsEffect)

            self.model.save()

        self.assertEqual(self.model.participants.count(), 3)

        for participant in self.model.participants.all():
            self.assertEqual(participant.status, 'new')

    def test_finish(self):
        self.create()
        self.model.states.start(save=True)
        self.model.states.finish()

        with self.execute():
            self.assertEffect(CreateNextSlotEffect)
            self.assertTransitionEffect(
                PeriodicParticipantStateMachine.succeed, self.model.participants.first()
            )

            self.model.save()

        for participant in self.model.participants.all():
            self.assertEqual(participant.status, 'succeeded')

        self.assertEqual(self.activity.slots.count(), 2)
        next_slot = self.activity.slots.get(status='running')

        self.assertEqual(next_slot.start, self.model.end)
        self.assertEqual(
            next_slot.end,
            self.model.end + relativedelta(**{self.activity.period: 1}),
        )


class RegistrationTriggerTestBase:
    factory = None
    activity_factory = None
    user_joined_notification = None

    def setUp(self):
        self.user = BlueBottleUserFactory.create()
        self.staff = BlueBottleUserFactory.create(is_staff=True)
        self.manager = BlueBottleUserFactory.create()
        self.activity = self.activity_factory.create(
            owner=self.manager,
            status="open",
            review=False
        )

    def test_join(self):
        user = BlueBottleUserFactory.create()
        self.model = self.factory.build(
            activity=self.activity,
            user=user,
        )
        with self.execute(user=user):
            self.assertNotificationEffect(
                self.user_joined_notification
            )
            self.assertNotificationEffect(
                ManagerRegistrationCreatedNotification
            )

    def test_apply(self):
        self.activity.review = True
        self.activity.save()
        self.model = PeriodicRegistrationFactory.build(
            activity=self.activity,
            user=self.user,
        )
        with self.execute(user=self.user):
            self.assertNotificationEffect(
                PeriodicUserAppliedNotification
            )
            self.assertNotificationEffect(
                ManagerRegistrationCreatedReviewNotification
            )

    def test_added_by_staff(self):
        self.model = PeriodicRegistrationFactory.build(
            activity=self.activity,
            user=self.user,
        )
        with self.execute(user=self.staff):
            self.assertNotificationEffect(
                ParticipantAddedNotification
            )
            self.assertNotificationEffect(
                ManagerParticipantAddedOwnerNotification
            )

    def test_added_by_staff_is_active(self):
        self.user.is_active = False
        self.user.save()

        self.model = PeriodicRegistrationFactory.build(
            activity=self.activity,
            user=self.user,
        )
        with self.execute(user=self.staff):
            self.assertNoNotificationEffect(
                ParticipantAddedNotification
            )
            self.assertNotificationEffect(
                InactiveParticipantAddedNotification
            )
            self.assertNotificationEffect(
                ManagerParticipantAddedOwnerNotification
            )

    def test_accept(self):
        self.test_apply()
        self.model.states.accept()
        with self.execute(user=self.manager):
            self.assertNotificationEffect(
                UserRegistrationAcceptedNotification
            )

    def test_reject(self):
        self.test_apply()
        self.model.states.reject()
        with self.execute(user=self.manager):
            self.assertNotificationEffect(
                UserRegistrationRejectedNotification
            )


class PeriodicRegistrationTriggersTestCase(RegistrationTriggerTestBase, TriggerTestCase):

    factory = PeriodicRegistrationFactory
    activity_factory = PeriodicActivityFactory
    user_joined_notification = PeriodicUserJoinedNotification

    def test_user_stops(self):
        self.test_join()
        self.model.states.stop()
        with self.execute(user=self.user):
            self.assertNotificationEffect(
                UserRegistrationStoppedNotification
            )

    def test_user_restarts(self):
        self.test_user_stops()
        self.model.states.start()
        with self.execute(user=self.user):
            self.assertNotificationEffect(
                UserRegistrationRestartedNotification
            )

    def test_manager_stops(self):
        self.test_join()
        self.model.states.stop()
        with self.execute(user=self.manager):
            self.assertNotificationEffect(
                UserRegistrationStoppedNotification
            )

    def test_manager_restarts(self):
        self.test_manager_stops()
        self.model.states.start()
        with self.execute(user=self.manager):
            self.assertNotificationEffect(
                UserRegistrationRestartedNotification
            )


class ScheduleRegistrationTriggersTestCase(RegistrationTriggerTestBase, TriggerTestCase):

    factory = ScheduleRegistrationFactory
    activity_factory = ScheduleActivityFactory
    user_joined_notification = ScheduleUserJoinedNotification

    def setUp(self):
        super().setUp()
        self.activity.capacity = 4
        self.activity.save()

    def test_manager_schedules_slot(self):
        self.test_join()
        slot = ScheduleSlotFactory.create(
            activity=self.activity,
        )
        registration = self.model
        registration.save()
        self.model = registration.participants.first()
        self.model.slot = slot
        with self.execute(user=self.manager):
            self.assertNotificationEffect(
                UserScheduledNotification
            )

    def test_fill_join(self):
        ScheduleRegistrationFactory.create_batch(
            self.activity.capacity - 1,
            activity=self.activity,
            user=BlueBottleUserFactory.create(),
            as_relation='user',
        )
        ScheduleRegistrationFactory.create(
            activity=self.activity,
            user=BlueBottleUserFactory.create(),
            as_relation='user',
        )
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, 'full')

    def test_fill_accept(self):
        self.activity.review = True
        self.activity.save()

        for registration in ScheduleRegistrationFactory.create_batch(
            self.activity.capacity - 1,
            activity=self.activity,
        ):
            registration.states.accept(save=True)

        registration = ScheduleRegistrationFactory.create(
            activity=self.activity,
            user=BlueBottleUserFactory.create(),
        )
        registration.states.accept(save=True)

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, 'full')

    def test_remove_unfill(self):
        ScheduleRegistrationFactory.create_batch(
            self.activity.capacity,
            activity=self.activity,
            user=BlueBottleUserFactory.create(),
            as_relation='user',
        )
        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, 'full')

        registration = self.activity.registrations.first()
        registration.participants.first().states.remove(save=True)

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, 'open')

    def test_added_by_staff_at_capacity(self):
        ScheduleRegistrationFactory.create_batch(
            self.activity.capacity - 1,
            activity=self.activity,
            user=BlueBottleUserFactory.create(),
            as_relation='user',
        )
        user = BlueBottleUserFactory.create()
        registration = ScheduleRegistrationFactory.build(
            activity=self.activity,
            user=user,
        )
        registration.execute_triggers(user=self.staff)
        registration.save()

        self.activity.refresh_from_db()
        self.assertEqual(self.activity.status, 'full')


class RegisteredDateActivityTriggerTestCase(TriggerTestCase):
    factory = RegisteredDateActivityFactory
    participant_factory = RegisteredDateParticipantFactory

    def setUp(self):
        super().setUp()
        self.settings = InitiativePlatformSettingsFactory.create(
            activity_types=[self.factory._meta.model.__name__.lower()]
        )
        self.manager = BlueBottleUserFactory.create()
        self.reviewer = BlueBottleUserFactory.create(
            is_staff=True,
            submitted_initiative_notifications=True
        )
        self.settings.enable_reviewing = True
        self.settings.save()
        self.model = self.factory.create(initiative=None, owner=self.manager)
        self.participant = self.participant_factory.create(activity=self.model)

    def test_initial(self):
        organizer = self.model.contributors.instance_of(Organizer).get()
        self.assertEqual(organizer.status, 'new')

    def test_delete(self):
        self.model.states.delete(save=True)
        organizer = self.model.contributors.instance_of(Organizer).get()
        self.assertEqual(organizer.status, 'failed')

    def test_reject(self):
        self.model.states.submit(save=True)
        self.model.states.reject(save=True)
        organizer = self.model.contributors.instance_of(Organizer).get()
        self.assertEqual(organizer.status, 'failed')
        self.assertEqual(
            mail.outbox[0].subject,
            'You submitted an activity on Test'
        )
        self.assertEqual(
            mail.outbox[1].subject,
            'A new activity is ready to be reviewed on Test'
        )
        self.assertEqual(
            mail.outbox[2].subject,
            'Your activity "{}" has been rejected'.format(self.model.title)
        )

    def test_approve(self):
        self.model.states.submit(save=True)
        self.model.states.approve(save=True)
        self.assertStatus(self.participant, 'succeeded')
        organizer = self.model.contributors.instance_of(Organizer).get()
        self.assertStatus(organizer, 'succeeded')
        self.assertStatus(self.model, 'succeeded')
        self.assertStatus(self.participant, 'succeeded')
        self.assertEqual(
            mail.outbox[0].subject,
            'You submitted an activity on Test'
        )
        self.assertEqual(
            mail.outbox[1].subject,
            'A new activity is ready to be reviewed on Test'
        )
        self.assertEqual(
            mail.outbox[2].subject,
            'Your activity on Test has been approved!'
        )
        self.assertEqual(
            mail.outbox[3].subject,
            'You have been added to the activity "{}"'.format(self.model.title)
        )

    def test_remove_participant(self):
        self.model.states.submit(save=True)
        self.model.states.approve(save=True)
        self.assertStatus(self.participant, 'succeeded')
        self.assertStatus(self.model, 'succeeded')
        self.participant.states.remove(save=True)
        self.assertStatus(self.participant, 'removed')
        self.assertStatus(self.model, 'expired')
        self.participant.states.readd(save=True)
        self.assertStatus(self.model, 'succeeded')
        self.assertStatus(self.participant, 'succeeded')

    def test_needs_work(self):
        self.model.states.submit(save=True)
        self.model.states.request_changes(save=True)
        self.assertEqual(
            mail.outbox[0].subject,
            'You submitted an activity on Test'
        )
        self.assertEqual(
            mail.outbox[1].subject,
            'A new activity is ready to be reviewed on Test'
        )
        self.assertEqual(
            mail.outbox[2].subject,
            'The activity you submitted on Test needs work'
        )

    def test_register(self):
        self.settings.enable_reviewing = False
        self.settings.save()
        activity = self.factory.create(
            initiative=None,
            start=now() - timedelta(days=10)
        )
        self.participant_factory.create(activity=activity)
        activity.states.register(save=True)
        self.assertEqual(activity.status, 'succeeded')
        organizer = activity.contributors.instance_of(Organizer).get()
        self.assertStatus(organizer, 'succeeded')
        self.assertEqual(
            mail.outbox[0].subject,
            'A new activity has been registered on Test'
        )
        self.assertEqual(
            mail.outbox[1].subject,
            'Your activity on Test has been registered!'
        )
        self.assertEqual(
            mail.outbox[2].subject,
            'You have been added to the activity "{}"'.format(activity.title)
        )

    def test_submit(self):
        self.model.states.submit(save=True)
        self.assertStatus(self.model, 'submitted')
        self.assertEqual(
            mail.outbox[0].subject,
            'You submitted an activity on Test'
        )
        self.assertEqual(
            mail.outbox[1].subject,
            'A new activity is ready to be reviewed on Test'
        )

    def test_cancel(self):
        self.model.states.submit(save=True)
        self.model.states.approve(save=True)
        self.model.states.cancel(save=True)
        self.assertStatus(self.model, 'cancelled')
        organizer = self.model.contributors.instance_of(Organizer).get()
        self.assertStatus(organizer, 'failed')

    def test_approve_initiative_keeps_submitted_past_activity_submitted(self):
        initiative = InitiativeFactory.create(status='submitted')
        activity = self.factory.create(
            initiative=initiative, owner=self.manager, start=now() - timedelta(days=10)
        )
        self.participant_factory.create(activity=activity)
        activity.states.submit(save=True)

        initiative.states.approve(save=True)

        activity.refresh_from_db()
        self.assertStatus(activity, 'submitted')

    def test_register_after_initiative_approved_past_activity_succeeds(self):
        initiative = InitiativeFactory.create(status='submitted')
        activity = self.factory.create(
            initiative=initiative, owner=self.manager, start=now() - timedelta(days=10)
        )
        participant = self.participant_factory.create(activity=activity)
        activity.states.submit(save=True)
        initiative.states.approve(save=True)
        activity.refresh_from_db()
        self.assertStatus(activity, 'submitted')

        activity.states.register(save=True)

        participant.refresh_from_db()
        self.assertStatus(activity, 'succeeded')
        self.assertStatus(participant, 'succeeded')
        organizer = activity.contributors.instance_of(Organizer).get()
        self.assertStatus(organizer, 'succeeded')

    def test_approve_initiative_keeps_submitted_future_activity_submitted(self):
        initiative = InitiativeFactory.create(status='submitted')
        activity = self.factory.create(
            initiative=initiative, owner=self.manager, start=now() + timedelta(days=10)
        )
        participant = self.participant_factory.create(activity=activity)
        activity.states.submit(save=True)

        initiative.states.approve(save=True)

        activity.refresh_from_db()
        participant.refresh_from_db()
        self.assertStatus(activity, 'submitted')
        self.assertStatus(participant, 'new')

    def test_submit_not_possible_with_approved_initiative(self):
        initiative = InitiativeFactory.create(status='approved')
        activity = self.factory.create(
            initiative=initiative, owner=self.manager, start=now() - timedelta(days=10)
        )
        self.participant_factory.create(activity=activity)

        transitions = activity.states.possible_transitions()
        self.assertNotIn(activity.states.transitions['submit'], transitions)
        self.assertIn(activity.states.transitions['register'], transitions)

    def test_approve_initiative_keeps_draft_past_activity_draft(self):
        initiative = InitiativeFactory.create(status='submitted')
        activity = self.factory.create(
            initiative=initiative, owner=self.manager, start=now() - timedelta(days=10)
        )
        self.participant_factory.create(activity=activity)

        initiative.states.approve(save=True)

        activity.refresh_from_db()
        self.assertStatus(activity, 'draft')

    def test_register_with_approved_initiative_past_activity_succeeds(self):
        initiative = InitiativeFactory.create(status='approved')
        activity = self.factory.create(
            initiative=initiative, owner=self.manager, start=now() - timedelta(days=10)
        )
        participant = self.participant_factory.create(activity=activity)

        activity.states.register(save=True)

        participant.refresh_from_db()
        self.assertStatus(activity, 'succeeded')
        self.assertStatus(participant, 'succeeded')
        organizer = activity.contributors.instance_of(Organizer).get()
        self.assertStatus(organizer, 'succeeded')


class SpotsTakenAfterReleaseTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.activity = DeadlineActivityFactory.create(
            initiative=InitiativeFactory.create(status='approved'),
            status='full',
            capacity=1,
            review=True,
        )
        self.accepted = DeadlineParticipantFactory.create(
            activity=self.activity,
            status='accepted',
        )
        self.pending = DeadlineParticipantFactory.create(
            activity=self.activity,
            status='new',
        )

    def test_pending_participant_does_not_release_spot(self):
        taken = self.activity.accepted_participants
        self.assertEqual(
            spots_taken_after_release(taken, self.pending),
            1,
        )

    def test_accepted_participant_releases_spot(self):
        taken = self.activity.accepted_participants
        self.assertEqual(
            spots_taken_after_release(taken, self.accepted),
            0,
        )

    def test_activity_will_not_be_full_pending_reject(self):
        effect = Mock(instance=self.pending)
        self.assertFalse(activity_will_not_be_full(effect))

    def test_activity_will_not_be_full_accepted_withdraw(self):
        effect = Mock(instance=self.accepted)
        self.assertTrue(activity_will_not_be_full(effect))


class InterestTriggerTestCase(BluebottleTestCase):

    def test_create_sends_confirmation_email(self):
        mail.outbox = []
        user = BlueBottleUserFactory.create()
        activity = DeadlineActivityFactory.create(
            title='Save the world!',
            status='full',
            capacity=1,
        )

        Interest.objects.create(user=user, activity=activity)

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [user.email])
        self.assertEqual(
            mail.outbox[0].subject,
            "You'll be notified if a spot opens up for Save the world!",
        )

    def test_create_slot_interest_sends_confirmation_email(self):
        mail.outbox = []
        user = BlueBottleUserFactory.create()
        activity = DateActivityFactory.create(
            title='Save the world!',
            slots=[],
        )
        slot = DateActivitySlotFactory.create(
            activity=activity,
            status='full',
            capacity=1,
        )

        Interest.objects.create(user=user, activity=activity, slot=slot)

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [user.email])
        self.assertEqual(
            mail.outbox[0].subject,
            "You'll be notified if a spot opens up for Save the world!",
        )
