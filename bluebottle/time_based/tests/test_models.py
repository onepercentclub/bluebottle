from datetime import timedelta

from django.utils.timezone import now

from bluebottle.activity_pub.tests.factories import DoGoodEventFactory
from bluebottle.cms.models import SitePlatformSettings
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.utils import BluebottleTestCase

from bluebottle.activities.tests.factories import RemoteMemberFactory
from bluebottle.time_based.tests.factories import (
    DateActivityFactory, DateActivitySlotFactory, DeadlineActivityFactory, PeriodicActivityFactory,
    RegisteredDateActivityFactory, ScheduleActivityFactory, DeadlineRegistrationFactory
)


class RegistrationModelTestCase(BluebottleTestCase):
    factory = DeadlineRegistrationFactory

    def setUp(self):
        self.user = BlueBottleUserFactory.create(first_name='Test', last_name='van Testem')
        self.remote_user = RemoteMemberFactory.create(first_name='Test', last_name='van Buiten')
        self.activity = DeadlineActivityFactory.create(title='An activity')

    def test_str_user(self):
        registration = self.factory.create(user=self.user, remote_user=None, activity=self.activity)
        self.assertEqual(str(registration), 'Candidate Test van Testem for An activity')

    def test_str_remote_user(self):
        registration = self.factory.create(remote_user=self.remote_user, user=None, activity=self.activity)
        self.assertEqual(str(registration), 'Candidate Test van Buiten for An activity')

    def test_str_anonymous(self):
        registration = self.factory.create(remote_user=None, user=None, activity=self.activity)
        self.assertEqual(str(registration), 'Anonymous candidate')


class PeriodicActivityModelTestCase(BluebottleTestCase):
    def test_registration_deadline_validation_empty(self):
        activity = PeriodicActivityFactory.create(
            start=None,
            deadline=None,
            registration_deadline=None
        )

        self.assertEqual(list(activity.errors), [])

    def test_registration_deadline_validation_no_start_or_deadline(self):
        activity = PeriodicActivityFactory.create(
            start=None,
            deadline=None,
            registration_deadline=now() + timedelta(days=10)
        )

        self.assertEqual(list(activity.errors), [])

    def test_registration_deadline_validation_after_deadline(self):
        activity = PeriodicActivityFactory.create(
            start=None,
            deadline=now() + timedelta(days=5),
            registration_deadline=now() + timedelta(days=10)
        )

        self.assertEqual(len(list(activity.errors)), 1)
        self.assertEqual(list(activity.errors)[0].field, 'registration_deadline')

    def test_registration_deadline_validation_before_both(self):
        activity = PeriodicActivityFactory.create(
            start=now() + timedelta(days=10),
            deadline=now() + timedelta(days=10),
            registration_deadline=now() + timedelta(days=5)
        )

        self.assertEqual(list(activity.errors), [])

    def test_readonly_fields(self):
        site_settings = SitePlatformSettings.load()
        site_settings.share_activities = ['supplier', 'consumer']
        site_settings.save()

        activity = PeriodicActivityFactory.create()

        DoGoodEventFactory.create(adopted=activity)

        self.assertEqual(
            activity.readonly_fields,
            [
                'title', 'description', 'image', 'video_url', 'slug', 'next_step_link', 'next_step_title',
                'next_step_button_label', 'next_step_description', 'capacity', 'registration_deadline',
                'review', 'review_title', 'review_description', 'review_link',
                'preparation', 'review_document_enabled', 'registration_flow', 'is_online',
                'location', 'location_hint', 'start', 'deadline', 'online_meeting_url', 'period', 'duration'
            ]
        )


class DateActivityModelTestCase(BluebottleTestCase):

    def setUp(self):
        self.activity = DateActivityFactory.create(
            slots=[]
        )
        self.slotA = DateActivitySlotFactory.create(
            activity=self.activity,
            start=now() + timedelta(days=10)
        )
        self.slotB = DateActivitySlotFactory.create(
            activity=self.activity,
            start=now() + timedelta(days=3)
        )
        self.slotC = DateActivitySlotFactory.create(
            activity=self.activity,
            start=now() + timedelta(days=4)
        )
        self.slotD = DateActivitySlotFactory.create(
            activity=self.activity,
            start=None
        )

    def test_slot_sequence(self):
        self.assertEqual(self.slotA.sequence, 3)
        self.assertEqual(self.slotB.sequence, 1)
        self.assertEqual(self.slotC.sequence, 2)
        self.assertEqual(self.slotD.sequence, 4)

        self.assertEqual(str(self.slotA), 'Slot 3')
        self.assertEqual(str(self.slotB), 'Slot 1')
        self.assertEqual(str(self.slotC), 'Slot 2')
        self.assertEqual(str(self.slotD), 'Slot 4')

    def test_slot_sequence_change_dates(self):
        self.slotD.start = now() + timedelta(days=8)
        self.slotD.save()
        self.assertEqual(self.slotA.sequence, 4)
        self.assertEqual(self.slotB.sequence, 1)
        self.assertEqual(self.slotC.sequence, 2)
        self.assertEqual(self.slotD.sequence, 3)

    def test_readonly_fields(self):
        site_settings = SitePlatformSettings.load()
        site_settings.share_activities = ['supplier', 'consumer']
        site_settings.save()

        DoGoodEventFactory.create(adopted=self.activity)

        self.assertEqual(
            self.activity.readonly_fields,
            [
                'title', 'description', 'image', 'video_url', 'slug', 'next_step_link', 'next_step_title',
                'next_step_button_label', 'next_step_description', 'capacity', 'registration_deadline', 'review',
                'review_title', 'review_description', 'review_link',
                'preparation', 'review_document_enabled', 'registration_flow', 'start', 'duration',
            ]
        )


class DeadlineActivityTestCase(BluebottleTestCase):
    def setUp(self):
        self.activity = DeadlineActivityFactory.create()

    def test_readonly_fields(self):
        site_settings = SitePlatformSettings.load()
        site_settings.share_activities = ['supplier', 'consumer']
        site_settings.save()

        DoGoodEventFactory.create(adopted=self.activity)

        self.assertEqual(
            self.activity.readonly_fields,
            [
                'title', 'description', 'image', 'video_url', 'slug', 'next_step_link', 'next_step_title',
                'next_step_button_label', 'next_step_description', 'capacity', 'registration_deadline', 'review',
                'review_title', 'review_description', 'review_link', 'preparation',
                'review_document_enabled', 'registration_flow', 'is_online', 'location',
                'location_hint', 'start', 'deadline', 'online_meeting_url', 'duration',
            ]
        )

    def test_readonly_fields_local(self):
        self.assertEqual(self.activity.readonly_fields, [])

    def test_readonly_fields_supplier(self):
        site_settings = SitePlatformSettings.load()
        site_settings.share_activities = ['supplier', 'consumer']
        site_settings.save()

        DoGoodEventFactory.create(origin=self.activity)

        self.assertEqual(
            self.activity.readonly_fields,
            [
                'next_step_link', 'next_step_title', 'next_step_button_label', 'next_step_description',
                'review_title', 'review_description', 'review_link', 'registration_flow',
                'review_document_enabled',
            ]
        )


class ScheduleActivityTestCase(BluebottleTestCase):
    def setUp(self):
        self.activity = ScheduleActivityFactory.create()

    def test_readonly_fields(self):
        site_settings = SitePlatformSettings.load()
        site_settings.share_activities = ['supplier', 'consumer']
        site_settings.save()

        DoGoodEventFactory.create(adopted=self.activity)

        self.assertEqual(
            self.activity.readonly_fields,
            [
                'title', 'description', 'image', 'video_url', 'slug', 'next_step_link', 'next_step_title',
                'next_step_button_label', 'next_step_description', 'capacity', 'registration_deadline', 'review',
                'review_title', 'review_description', 'review_link', 'preparation',
                'review_document_enabled', 'registration_flow', 'is_online', 'location',
                'location_hint', 'start', 'deadline', 'online_meeting_url', 'start', 'duration', 'is_online',
                'location', 'location_hint',
            ]
        )


class RegisteredDataActivityTestCase(BluebottleTestCase):
    def setUp(self):
        self.activity = RegisteredDateActivityFactory.create()

    def test_readonly_fields(self):
        site_settings = SitePlatformSettings.load()
        site_settings.share_activities = ['supplier', 'consumer']
        site_settings.save()

        DoGoodEventFactory.create(adopted=self.activity)

        self.assertEqual(
            self.activity.readonly_fields,
            [
                'title', 'description', 'image', 'video_url', 'slug', 'next_step_link', 'next_step_title',
                'next_step_button_label', 'next_step_description', 'capacity', 'registration_deadline', 'review',
                'review_title', 'review_description', 'review_link', 'preparation',
                'review_document_enabled', 'registration_flow', 'start', 'duration', 'is_online',
                'location', 'location_hint', 'online_meeting_url'
            ]
        )
