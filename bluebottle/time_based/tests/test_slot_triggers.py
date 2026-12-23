from datetime import timedelta

from dateutil.relativedelta import relativedelta
from django.core import mail
from django.utils.timezone import now

from bluebottle.cms.models import SitePlatformSettings
from bluebottle.initiatives.tests.factories import (
    InitiativeFactory,
    InitiativePlatformSettingsFactory,
)
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.utils import BluebottleTestCase, TriggerTestCase
from bluebottle.time_based.models import DateParticipant
from bluebottle.time_based.messages.teams import (
    CaptainTeamDetailsChangedNotification,
    CaptainTeamUnscheduledNotification,
    UserTeamDetailsChangedNotification,
    UserTeamUnscheduledNotification,
)
from bluebottle.time_based.tests.factories import (
    TeamFactory,
    PeriodicActivityFactory,
    PeriodicRegistrationFactory,
    ScheduleActivityFactory,
    ScheduleParticipantFactory,
    ScheduleSlotFactory,
    TeamScheduleRegistrationFactory,
    TeamMemberFactory, DateActivityFactory, DateActivitySlotFactory, DateParticipantFactory,
    DateRegistrationFactory,
)


class PeriodicSlotTriggerTestCase(BluebottleTestCase):
    activity_factory = PeriodicActivityFactory

    def setUp(self):
        super().setUp()
        self.settings = InitiativePlatformSettingsFactory.create(
            activity_types=[self.activity_factory._meta.model.__name__.lower()]
        )
        self.admin_user = BlueBottleUserFactory.create(is_staff=True)
        self.user = BlueBottleUserFactory()

        self.initiative = InitiativeFactory(owner=self.user)

        self.activity = self.activity_factory.create(
            initiative=self.initiative,
            period="weeks",
            registration_deadline=None,
        )
        self.initiative.states.submit()
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)

        mail.outbox = []

    def register(self):
        user = BlueBottleUserFactory.create()
        self.registration = PeriodicRegistrationFactory.create(
            activity=self.activity,
            user=user,
            as_user=user
        )

    @property
    def first_slot(self):
        return self.activity.slots.first()

    def test_initial(self):
        self.register()
        self.assertEqual(self.first_slot.status, "new")
        self.assertEqual(self.first_slot.participants.get().status, "new")

    def test_initial_review(self):
        self.activity.review = True
        self.activity.save()

        self.register()
        self.assertEqual(self.first_slot.status, "new")
        self.assertEqual(self.first_slot.participants.count(), 0)

    def test_start(self):
        self.register()
        self.first_slot.states.start(save=True)
        self.assertEqual(self.first_slot.status, "running")
        self.assertEqual(self.first_slot.participants.get().status, "new")

    def test_finish(self):
        self.test_start()
        self.first_slot.states.finish(save=True)

        self.assertEqual(self.first_slot.status, "finished")
        self.assertEqual(self.first_slot.participants.get().status, "succeeded")

        self.assertTrue(self.activity.slots.count(), 2)

        second_slot = self.activity.slots.all()[1]
        self.assertEqual(second_slot.status, "running")

        self.assertEqual(second_slot.participants.get().status, "new")
        self.assertEqual(second_slot.participants.get().registration, self.registration)
        self.assertEqual(second_slot.participants.get().registration, self.registration)

        self.assertEqual(second_slot.start, self.first_slot.end)
        self.assertEqual(
            second_slot.end,
            self.first_slot.end + relativedelta(**{self.activity.period: 1}),
        )

    def test_finish_terminated_platform(self):
        self.test_start()
        settings = SitePlatformSettings.load()
        settings.terminated = True
        settings.save()

        self.first_slot.states.finish(save=True)

        self.assertEqual(self.first_slot.status, "finished")
        self.assertEqual(self.first_slot.participants.get().status, "succeeded")

        self.assertTrue(self.activity.slots.count(), 1)


class ScheduleSlotTriggerTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.settings = InitiativePlatformSettingsFactory.create(
            activity_types=["scheduleactivity"]
        )
        self.admin_user = BlueBottleUserFactory.create(is_staff=True)
        self.user = BlueBottleUserFactory()

        self.initiative = InitiativeFactory(owner=self.user)

        self.activity = ScheduleActivityFactory.create(
            initiative=self.initiative, registration_deadline=None, review=False
        )
        self.initiative.states.submit()
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)
        self.participant = ScheduleParticipantFactory.create(activity=self.activity)

        mail.outbox = []

    def create(self, duration=timedelta(hours=2), is_online=True, **kwargs):

        self.slot = ScheduleSlotFactory.create(
            activity=self.activity, is_online=is_online, duration=duration, **kwargs
        )
        self.participant.slot = self.slot
        self.participant.save()

    def assertStatus(self, status, obj=None):
        if not obj:
            obj = self.slot

        obj.refresh_from_db()

        self.assertEqual(obj.status, status)

    def test_initial_future(self):
        self.create(start=now() + timedelta(days=2))

        self.assertStatus("new")
        self.assertStatus("scheduled", self.participant)
        self.assertStatus("new", self.participant.contributions.get())

    def test_change_start_finish(self):
        self.create(start=now() + timedelta(days=2))
        self.slot.start = now() - timedelta(days=2)
        self.slot.save()

        self.assertStatus("finished")
        self.assertStatus("succeeded", self.participant)
        self.assertStatus("succeeded", self.participant.contributions.get())

    def test_initial_passed(self):
        self.create(start=now() - timedelta(days=2))

        self.assertStatus("finished")
        self.assertStatus("succeeded", self.participant)
        self.assertStatus("succeeded", self.participant.contributions.get())

    def test_change_start_reopen(self):
        self.create(start=now() - timedelta(days=2))
        self.slot.start = now() + timedelta(days=2)
        self.slot.save()

        self.assertStatus("scheduled")
        self.assertStatus("scheduled", self.participant)
        self.assertStatus("new", self.participant.contributions.get())


class TeamScheduleSlotTriggerTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.settings = InitiativePlatformSettingsFactory.create(
            activity_types=["scheduleactivity"]
        )
        self.admin_user = BlueBottleUserFactory.create(is_staff=True)
        self.user = BlueBottleUserFactory()

        self.initiative = InitiativeFactory(owner=self.user)

        self.activity = ScheduleActivityFactory.create(
            initiative=self.initiative,
            registration_deadline=None,
            review=False,
            team_activity="teams",
        )
        self.initiative.states.submit()
        self.initiative.states.approve(save=True)
        self.activity.states.publish(save=True)
        self.registration = TeamScheduleRegistrationFactory.create(
            activity=self.activity
        )
        self.team = TeamFactory.create(
            registration=self.registration,
            activity=self.activity,
            user=self.registration.user
        )
        self.slot = self.team.slots.first()
        self.members = TeamMemberFactory.create_batch(3, team=self.team)

        mail.outbox = []

    def assertStatus(self, status, obj=None):
        if not obj:
            obj = self.slot

        obj.refresh_from_db()

        self.assertEqual(obj.status, status)

    def test_initial_future(self):
        self.assertStatus("new")
        self.assertStatus("accepted", self.team)

    def test_change_start_finish(self):
        self.activity.send_thank_you_message = True
        self.activity.save()
        self.slot.start = now() - timedelta(days=2)
        self.slot.save()

        self.assertStatus("finished")
        self.assertStatus("succeeded", self.team)

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.team.user.email])
        self.assertTrue(mail.outbox[0].subject.startswith('Thank you for participating'))

    def test_schedule(self):
        self.slot.start = now() + timedelta(days=2)
        self.slot.save()

        self.assertStatus("scheduled")
        self.assertStatus("scheduled", self.slot.team)

        subjects = dict(
            (message.to[0], message.subject) for message in mail.outbox
        )
        self.assertEqual(len(mail.outbox), 4)
        self.assertEqual(len(subjects), 4)

        scheduled_subject = f'Your team has been scheduled for the activity "{self.activity.title}"'
        self.assertEqual(subjects[self.team.user.email], scheduled_subject)
        for member in self.members:
            self.assertEqual(subjects[member.user.email], scheduled_subject)

    def test_user_team_details_changed_after_schedule(self):
        self.slot.start = now() + timedelta(days=2)
        self.slot.save()
        mail.outbox = []

        self.slot.start = now() + timedelta(days=5)
        self.slot.save()

        self.assertStatus("scheduled")

        self.assertEqual(len(mail.outbox), 4)
        self.assertEqual(
            set(message.to[0] for message in mail.outbox),
            set(member.user.email for member in self.team.team_members.all()),
        )
        for message in mail.outbox:
            self.assertEqual(
                message.subject,
                f'The date or location for your team has been changed for the activity "{self.activity.title}"',
            )

    def test_unschedule_after_schedule(self):
        self.slot.start = now() + timedelta(days=2)
        self.slot.save()
        mail.outbox = []

        self.slot.start = None
        self.slot.save()

        self.assertStatus("new")
        self.assertStatus("accepted", self.team)

        self.assertEqual(
            set(message.to[0] for message in mail.outbox),
            set(member.user.email for member in self.team.team_members.all()),
        )
        self.assertEqual(len(mail.outbox), 4)
        for message in mail.outbox:
            self.assertEqual(
                message.subject,
                f'Your team has been unscheduled for the activity "{self.activity.title}"',
            )
            self.assertEqual(message.attachments, [])

    def test_unschedule_full_team_after_schedule(self):
        self.slot.start = now() + timedelta(days=2)
        self.slot.save()
        self.team.states.lock(save=True)
        mail.outbox = []

        self.slot.start = None
        self.slot.save()

        self.assertStatus("new")
        self.assertStatus("full", self.team)
        self.assertEqual(
            set(message.to[0] for message in mail.outbox),
            set(member.user.email for member in self.team.team_members.all()),
        )
        self.assertEqual(len(mail.outbox), 4)
        for message in mail.outbox:
            self.assertEqual(
                message.subject,
                f'Your team has been unscheduled for the activity "{self.activity.title}"',
            )

    def test_change_start_reopen(self):
        self.test_change_start_finish()

        self.slot.start = now() + timedelta(days=2)
        self.slot.save()

        self.assertStatus("scheduled")
        self.assertStatus("scheduled", self.team)


class TeamScheduleSlotNotificationTriggerTestCase(TriggerTestCase):
    def setUp(self):
        super().setUp()
        InitiativePlatformSettingsFactory.create(
            activity_types=["scheduleactivity"]
        )
        initiative = InitiativeFactory.create()
        self.activity = ScheduleActivityFactory.create(
            initiative=initiative,
            registration_deadline=None,
            review=False,
            team_activity="teams",
        )
        initiative.states.submit()
        initiative.states.approve(save=True)
        self.activity.states.publish(save=True)

        self.team = TeamFactory.create(activity=self.activity)
        TeamMemberFactory.create_batch(2, team=self.team)
        self.model = self.team.slots.get()

    def test_first_schedule(self):
        self.model.start = now() + timedelta(days=2)

        with self.execute():
            self.assertNoNotificationEffect(UserTeamDetailsChangedNotification)
            self.assertNoNotificationEffect(CaptainTeamDetailsChangedNotification)

    def test_change_after_schedule(self):
        self.model.start = now() + timedelta(days=2)
        self.model.save()

        self.model.start = now() + timedelta(days=5)

        with self.execute():
            self.assertNotificationEffect(UserTeamDetailsChangedNotification)
            self.assertNotificationEffect(CaptainTeamDetailsChangedNotification)

    def test_unschedule_after_schedule(self):
        self.model.start = now() + timedelta(days=2)
        self.model.save()

        self.model.start = None

        with self.execute():
            self.assertNotificationEffect(UserTeamUnscheduledNotification)
            self.assertNotificationEffect(CaptainTeamUnscheduledNotification)
            self.assertNoNotificationEffect(UserTeamDetailsChangedNotification)
            self.assertNoNotificationEffect(CaptainTeamDetailsChangedNotification)

    def test_untick_online_without_location_after_schedule(self):
        self.model.is_online = True
        self.model.location = None
        self.model.start = now() + timedelta(days=2)
        self.model.save()

        self.model.is_online = False

        with self.execute():
            self.assertNotificationEffect(UserTeamUnscheduledNotification)
            self.assertNotificationEffect(CaptainTeamUnscheduledNotification)
            self.assertNoNotificationEffect(UserTeamDetailsChangedNotification)
            self.assertNoNotificationEffect(CaptainTeamDetailsChangedNotification)

    def test_unschedule_finished_slot_no_unscheduled_notification(self):
        self.model.start = now() - timedelta(days=2)
        self.model.save()

        self.model.start = None

        with self.execute():
            self.assertNoNotificationEffect(UserTeamUnscheduledNotification)
            self.assertNoNotificationEffect(CaptainTeamUnscheduledNotification)

    def test_first_schedule_no_unscheduled_notification(self):
        self.model.start = now() + timedelta(days=2)

        with self.execute():
            self.assertNoNotificationEffect(UserTeamUnscheduledNotification)
            self.assertNoNotificationEffect(CaptainTeamUnscheduledNotification)


class DateActivitySlotTriggerTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.admin_user = BlueBottleUserFactory.create(is_staff=True)
        self.user = BlueBottleUserFactory()

        self.initiative = InitiativeFactory(owner=self.user)

        self.activity = DateActivityFactory.create(
            initiative=self.initiative,
            registration_deadline=None,
            review=False,
            slots=[]
        )
        self.initiative.states.submit()
        self.initiative.states.approve(save=True)
        self.slot1 = DateActivitySlotFactory.create(
            activity=self.activity,
            start=now() + timedelta(days=2),
        )
        self.slot2 = DateActivitySlotFactory.create(
            activity=self.activity,
            start=now() + timedelta(days=3),
        )
        self.activity.states.publish(save=True)
        self.participant = DateParticipantFactory.create(
            activity=self.activity,
            slot=self.slot1,
            registration=DateRegistrationFactory.create(
                activity=self.activity,
                user=self.user,
                as_user=self.user,
            ),
        )

        self.splitter = DateParticipantFactory.create(
            activity=self.activity,
            slot=self.slot1,
        )
        self.splitter.states.withdraw(save=True)

        mail.outbox = []

    def assertStatus(self, obj, status):
        obj.refresh_from_db()
        self.assertEqual(obj.status, status)

    def test_cancel_future(self):
        self.assertStatus(self.slot1, "open")
        self.assertStatus(self.activity, "open")
        self.assertStatus(self.participant, "accepted")
        self.assertStatus(self.participant.contributions.get(), "new")
        self.assertStatus(self.splitter, "withdrawn")
        self.assertStatus(self.splitter.contributions.get(), "failed")

        self.slot1.states.cancel(save=True)
        self.assertStatus(self.slot1, "cancelled")
        self.assertStatus(self.activity, "open")
        self.assertStatus(self.participant, "cancelled")
        self.assertStatus(self.participant.contributions.get(), "failed")
        self.assertStatus(self.splitter, "withdrawn")
        self.assertStatus(self.splitter.contributions.get(), "failed")

        self.slot1.states.restore(save=True)
        self.assertStatus(self.slot1, "open")
        self.assertStatus(self.activity, "open")
        self.assertStatus(self.participant, "accepted")
        self.assertStatus(self.participant.contributions.get(), "new")
        self.assertStatus(self.splitter, "withdrawn")
        self.assertStatus(self.splitter.contributions.get(), "failed")

    def test_cancel_future_with_past_success(self):
        self.slot2.start = now() - timedelta(days=2)
        self.slot2.save()
        self.assertStatus(self.slot2, "finished")
        self.assertStatus(self.activity, "open")

        self.assertStatus(self.slot1, "open")
        self.assertStatus(self.activity, "open")
        self.assertStatus(self.participant, "accepted")
        self.assertStatus(self.participant.contributions.get(), "new")

        self.slot1.states.cancel(save=True)
        self.assertStatus(self.slot1, "cancelled")
        self.assertStatus(self.activity, "succeeded")
        self.assertStatus(self.participant, "cancelled")
        self.assertStatus(self.participant.contributions.get(), "failed")

        self.slot1.states.restore(save=True)
        self.assertStatus(self.slot1, "open")
        self.assertStatus(self.activity, "open")
        self.assertStatus(self.participant, "accepted")
        self.assertStatus(self.participant.contributions.get(), "new")

    def test_cancel_all_slots(self):
        self.slot1.states.cancel(save=True)
        self.assertStatus(self.slot1, "cancelled")
        self.assertStatus(self.activity, "open")

        self.slot2.states.cancel(save=True)
        self.assertStatus(self.slot2, "cancelled")
        self.assertStatus(self.slot1, "cancelled")
        self.assertStatus(self.activity, "cancelled")

        self.slot1.states.restore(save=True)
        self.assertStatus(self.slot1, "open")
        self.assertStatus(self.activity, "open")

    def test_finish_participant_without_registration(self):
        participant = DateParticipantFactory.create(
            activity=self.activity,
            slot=self.slot1,
        )
        DateParticipant.objects.filter(pk=participant.pk).update(registration=None)
        self.slot1.start = now() - timedelta(days=2)
        self.slot1.save()

        self.assertStatus(self.slot1, "finished")
        self.assertStatus(participant, "succeeded")
        self.assertStatus(participant.contributions.get(), "succeeded")

    def test_cancel_past(self):
        self.slot1.start = now() - timedelta(days=2)
        self.slot1.save()

        self.assertStatus(self.slot1, "finished")
        self.assertStatus(self.activity, "open")
        self.assertStatus(self.participant, "succeeded")
        self.assertStatus(self.participant.contributions.get(), "succeeded")
        self.assertStatus(self.splitter, "withdrawn")
        self.assertStatus(self.splitter.contributions.get(), "failed")

        self.slot1.states.cancel(save=True)
        self.assertStatus(self.slot1, "cancelled")
        self.assertStatus(self.activity, "open")
        self.assertStatus(self.participant, "cancelled")
        self.assertStatus(self.participant.contributions.get(), "failed")
        self.assertStatus(self.splitter, "withdrawn")
        self.assertStatus(self.splitter.contributions.get(), "failed")

        self.slot1.states.restore(save=True)
        self.assertStatus(self.slot1, "finished")
        self.assertStatus(self.activity, "open")
        self.assertStatus(self.participant, "succeeded")
        self.assertStatus(self.participant.contributions.get(), "succeeded")
        self.assertStatus(self.splitter, "withdrawn")
        self.assertStatus(self.splitter.contributions.get(), "failed")
