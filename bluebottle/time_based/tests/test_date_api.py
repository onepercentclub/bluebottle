import json
from datetime import date, timedelta
from contextlib import contextmanager
from io import BytesIO
from unittest import mock

import icalendar
from django.db import connection
from django.urls import reverse
from django.utils.timezone import now
from openpyxl import load_workbook
from rest_framework import status

from bluebottle.initiatives.models import InitiativePlatformSettings
from bluebottle.initiatives.tests.factories import InitiativeFactory
from bluebottle.members.models import MemberPlatformSettings
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.utils import APITestCase, BluebottleTestCase, JSONAPITestClient
from bluebottle.time_based.models import DateParticipant, DateRegistration
from bluebottle.time_based.serializers import (
    DateActivitySerializer,
    DateParticipantSerializer,
    DateParticipantTransitionSerializer,
    DateRegistrationSerializer,
    DateRegistrationTransitionSerializer,
    DateTransitionSerializer,
    DateActivitySlotSerializer,
)
from bluebottle.time_based.tests.base import (
    TimeBasedActivityAPIExportTestCase,
    TimeBasedActivityDetailAPITestCase,
    TimeBasedActivityListAPITestCase,
    TimeBasedActivityTransitionListAPITestCase,
    TimeBasedParticipantDetailAPITestCase,
    TimeBasedParticipantRelatedListAPITestCase,
    TimeBasedParticipantTransitionListAPITestCase,
    TimeBasedRegistrationDetailAPITestCase,
    TimeBasedRegistrationListAPITestCase,
    TimeBasedRegistrationRelatedAPIListTestCase,
    TimeBasedRegistrationTransitionListAPITestCase,
)
from bluebottle.time_based.tests.steps import (
    api_participant_transition,
    api_registration_transition,
    api_user_joins_slot,
)
from bluebottle.time_based.tests.factories import (
    DateActivityFactory,
    DateParticipantFactory,
    DateRegistrationFactory,
    DateActivitySlotFactory,
)


class DateActivityListAPITestCase(TimeBasedActivityListAPITestCase, APITestCase):
    url_name = 'date-list'
    serializer = DateActivitySerializer
    factory = DateActivityFactory

    fields = ['initiative', 'title', 'description', 'review', 'theme']
    relationships = ['initiative', 'owner', 'theme']
    attributes = ['title', 'description', 'review']
    included = ['initiative', 'owner', 'theme']

    defaults = {
        'title': 'Test title',
        'description': json.dumps({'html': 'Test description', 'delta': ''}),
        'review': False,
    }

    def setUp(self):
        super().setUp()

    def test_create_complete(self, user=None, data=None):
        user = self.defaults['initiative'].owner
        self.perform_create(user=user)
        self.assertStatus(status.HTTP_201_CREATED)

        for relationship in self.relationships:
            self.assertRelationship(relationship)

        for included in self.included:
            self.assertIncluded(included)

        for attribute in self.attributes:
            self.assertAttribute(attribute)

        self.assertPermission('PUT', True)
        self.assertPermission('GET', True)
        self.assertPermission('PATCH', True)

        self.assertTransition('delete')

        activity_id = self.response.json()['data']['id']
        slot_url = reverse('date-slot-list')
        response = self.client.post(
            slot_url,
            {
                'data': {
                    'type': 'activities/time-based/date-slots',
                    'attributes': {
                        'start': '2026-01-01 10:00:00',
                        'duration': '01:00',
                        'is-online': True,
                        'title': ''
                    },
                    'relationships': {
                        'activity': {
                            'data': {
                                'id': activity_id,
                                'type': 'activities/time-based/dates'
                            }
                        }
                    }
                }
            },
            HTTP_AUTHORIZATION="JWT {0}".format(user.get_jwt_token())
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        activity = [
            resource for resource in response.json()['included']
            if resource['type'] == 'activities/time-based/dates'
        ][0]

        self.assertTrue(
            'publish' in [transition['name'] for transition in activity['meta']['transitions']]
        )


class DateActivityDetailAPITestCase(TimeBasedActivityDetailAPITestCase, APITestCase):
    url_name = 'date-detail'
    serializer = DateActivitySerializer
    factory = DateActivityFactory

    fields = ['initiative', 'title', 'description', 'review']
    attributes = ['title', 'description', 'review']

    defaults = {
        'title': 'Test title',
        'description': json.dumps({'html': 'Test description', 'delta': ''}),
        'review': False,
    }

    def test_put_start_after_end(self):
        pass

    def test_get_multiple_slots(self):
        self.model.slots.get().delete()

        DateActivitySlotFactory.create_batch(3, activity=self.model, status='open', capacity=10)
        DateActivitySlotFactory.create_batch(3, activity=self.model, status='cancelled', capacity=10)

        self.perform_get(user=self.model.owner)

        self.assertEqual(self.response.json()['data']['attributes']['date-info']['capacity'], 30)

    def test_get_slot_count_single_slot(self):
        self.perform_get(user=self.model.owner)

        self.assertMeta('slot-count', 1)

    def test_get_slot_count_multiple_slots(self):
        self.model.slots.get().delete()

        DateActivitySlotFactory.create_batch(3, activity=self.model, status='open')
        DateActivitySlotFactory.create_batch(2, activity=self.model, status='cancelled')
        DateActivitySlotFactory.create_batch(2, activity=self.model, status='draft')

        self.perform_get(user=self.model.owner)

        self.assertMeta('slot-count', 3)

    def test_get_slot_count_no_slots(self):
        self.model.slots.get().delete()

        self.perform_get(user=self.model.owner)

        self.assertEqual(self.response.json()['data']['meta']['slot-count'], 0)

    def test_get_slot_count_upcoming_only(self):
        self.model.slots.get().delete()

        DateActivitySlotFactory.create_batch(
            2, activity=self.model, status='open', start=now() + timedelta(days=2)
        )
        DateActivitySlotFactory.create_batch(
            3, activity=self.model, status='finished', start=now() - timedelta(days=5)
        )

        self.perform_get(user=self.model.owner)

        self.assertMeta('slot-count', 2)

    def test_get_slot_count_all_past(self):
        self.model.slots.get().delete()

        DateActivitySlotFactory.create_batch(
            3, activity=self.model, status='finished', start=now() - timedelta(days=5)
        )

        self.perform_get(user=self.model.owner)

        self.assertMeta('slot-count', 3)

    def test_get_slot_count_ignores_date_filter(self):
        self.model.slots.get().delete()

        DateActivitySlotFactory.create_batch(
            3, activity=self.model, status='open', start=now() + timedelta(days=2)
        )

        self.perform_get(
            user=self.model.owner,
            query={'filter[start]': (now() + timedelta(days=30)).isoformat()},
        )

        self.assertEqual(self.response.json()['data']['meta']['slot-count'], 3)


class DateActivityTransitionListAPITestCase(TimeBasedActivityTransitionListAPITestCase, APITestCase):
    url_name = 'date-transition-list'
    serializer = DateTransitionSerializer
    activity_factory = DateActivityFactory
    fields = ['resource', 'transition']
    defaults = {
        'title': 'Test title',
        'description': json.dumps({'html': 'Test description', 'delta': ''}),
        'review': False,
    }


class DateRegistrationListAPITestCase(TimeBasedRegistrationListAPITestCase, APITestCase):
    url_name = 'date-registration-list'
    serializer = DateRegistrationSerializer
    factory = DateRegistrationFactory
    activity_factory = DateActivityFactory

    activity_defaults = {}


class DateRegistrationRelatedListAPITestCase(TimeBasedRegistrationRelatedAPIListTestCase, APITestCase):
    url_name = 'related-date-registrations'
    serializer = DateRegistrationSerializer
    factory = DateRegistrationFactory
    activity_factory = DateActivityFactory

    activity_defaults = {}


class DateRegistrationDetailAPITestCase(TimeBasedRegistrationDetailAPITestCase, APITestCase):
    url_name = 'date-registration-detail'
    serializer = DateRegistrationSerializer
    factory = DateRegistrationFactory
    activity_factory = DateActivityFactory

    activity_defaults = {}


class DateRegistrationTransitionListAPITestCase(TimeBasedRegistrationTransitionListAPITestCase, APITestCase):
    url_name = 'date-registration-transitions'
    serializer = DateRegistrationTransitionSerializer

    factory = DateRegistrationFactory
    activity_factory = DateActivityFactory
    activity_defaults = {}


class DateParticipantRelatedListAPITestCase(TimeBasedParticipantRelatedListAPITestCase, APITestCase):
    url_name = 'date-participants'
    serializer = DateParticipantSerializer
    factory = DateParticipantFactory

    activity_factory = DateActivityFactory

    activity_defaults = {}


class DateParticipantDetailAPITestCase(TimeBasedParticipantDetailAPITestCase, APITestCase):
    url_name = 'date-participant-detail'
    serializer = DateParticipantSerializer
    factory = DateParticipantFactory
    activity_factory = DateActivityFactory

    activity_defaults = {}


class DateParticipantTransitionListAPITestCase(TimeBasedParticipantTransitionListAPITestCase, APITestCase):
    url_name = 'date-participant-transitions'
    serializer = DateParticipantTransitionSerializer

    factory = DateParticipantFactory
    activity_factory = DateActivityFactory

    activity_defaults = {}

    transition = 'remove'
    target_status = 'removed'


class DateActivityExportTestCase(TimeBasedActivityAPIExportTestCase, APITestCase):
    factory = DateActivityFactory
    participant_factory = DateParticipantFactory
    url_name = 'date-detail'

    activity_defaults = {}

    def setUp(self):
        super().setUp()
        initiative_settings = InitiativePlatformSettings.load()
        initiative_settings.enable_participant_exports = True
        initiative_settings.save()

        self.activity = self.factory.create(
            **self.activity_defaults,
            review_title='document',
            initiative=InitiativeFactory.create(status='approved'),
            status='open',
        )
        self.first_slot = DateActivitySlotFactory.create(
            activity=self.activity, status='open', start=now() + timedelta(days=5)
        )
        self.second_slot = DateActivitySlotFactory.create(
            activity=self.activity, status='open', start=now() + timedelta(days=7)
        )
        self.third_slot = DateActivitySlotFactory.create(
            activity=self.activity, status='cancelled'
        )

        self.participants = self.participant_factory.create_batch(
            3,
            activity=self.activity,
            slot=self.first_slot,
            status='accepted'
        )
        self.participants += self.participant_factory.create_batch(
            3,
            activity=self.activity,
            slot=self.second_slot,
            status='accepted'
        )
        self.participants += self.participant_factory.create_batch(
            3,
            activity=self.activity,
            slot=self.third_slot,
            status='cancelled'
        )

        response = self.client.get(
            reverse(self.url_name, args=(self.activity.pk, )),
            HTTP_AUTHORIZATION="JWT {0}".format(self.activity.owner.get_jwt_token())
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()['data']
        self.url = data['attributes']['participants-export-url']['url']

    def test_get(self):
        self.perform_get(user=self.activity.owner)

        self.assertStatus(status.HTTP_200_OK)

        workbook = load_workbook(filename=BytesIO(self.response.content))
        self.assertEqual(len(workbook.worksheets), 1)

        sheet = workbook.get_active_sheet()
        values = tuple(sheet.values)
        self.assertEqual(
            values[0],
            (
                'Email', 'Name', 'Registration Date', 'Slot id', 'Slot start', 'Slot duration',
                'Slot status', 'Participant status', 'Registration answer'
            )
        )

        for row in values[1:4]:
            self.assertEqual(row[3], self.first_slot.title)

        for row in values[4:7]:
            self.assertEqual(row[3], self.second_slot.title)

        for row in values[7:]:
            self.assertEqual(row[3], self.third_slot.title)


class DateSlotDetailAPITestCase(APITestCase):
    url_name = 'date-slot-detail'
    serializer = DateActivitySlotSerializer
    factory = DateActivitySlotFactory

    fields = []
    attributes = [
        'start', 'duration', 'is-online'
    ]
    included = ['activity']

    defaults = {}

    def setUp(self):
        super().setUp()
        self.manager = BlueBottleUserFactory.create()
        self.admin = BlueBottleUserFactory.create(is_staff=True)
        self.user = BlueBottleUserFactory.create()
        self.participant = BlueBottleUserFactory.create()
        self.activity = DateActivityFactory.create(
            initiative=InitiativeFactory.create(status='approved'),
            status='open',
            review=False,
            owner=self.manager,
        )

        self.model = self.factory.create(activity=self.activity)
        self.url = reverse(self.url_name, args=(self.model.pk,))

    def test_get(self):
        self.perform_get(user=self.manager)
        self.assertStatus(status.HTTP_200_OK)

        for attribute in self.attributes:
            self.assertAttribute(attribute)

        for relationship in self.included:
            self.assertIncluded(relationship)

    def test_get_anonymous(self):
        self.perform_get()
        self.assertStatus(status.HTTP_200_OK)

        for attribute in self.attributes:
            self.assertAttribute(attribute)

        for relationship in self.included:
            self.assertIncluded(relationship)

    def test_update_activity_manager(self):
        start = (date.today() + timedelta(days=10)).strftime('%Y-%m-%d %H:00:00')
        self.perform_update({'start': start, 'duration': '4:0:0'}, user=self.manager)
        self.assertStatus(status.HTTP_200_OK)

    def test_update_admin(self):
        start = (date.today() + timedelta(days=10)).strftime('%Y-%m-%d %H:00:00')
        self.perform_update({'start': start, 'duration': '4:0:0'}, user=self.admin)
        self.assertStatus(status.HTTP_200_OK)

    def test_set_update_participant(self):
        start = (date.today() + timedelta(days=10)).strftime('%Y-%m-%d %H:00:00')
        self.perform_update({'start': start, 'duration': '4:0:0'}, user=self.participant)
        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_set_date_user(self):
        start = (date.today() + timedelta(days=10)).strftime('%Y-%m-%d %H:00:00')
        self.perform_update({'start': start, 'duration': '4:0:0'}, user=self.user)
        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_ical_download(self):
        start = (date.today() + timedelta(days=10)).strftime("%Y-%m-%d %H:00:00")
        self.perform_update(
            {"start": start, "duration": "4:0:0", "is_online": True}, user=self.admin
        )

        ical_response = self.client.get(
            self.response.json()["data"]["attributes"]["links"]["ical"],
        )

        calendar = icalendar.Calendar.from_ical(ical_response.content)

        for ical_event in calendar.walk("vevent"):
            self.assertAlmostEqual(
                ical_event["dtstart"].dt, self.model.start, delta=timedelta(seconds=10)
            )
            self.assertAlmostEqual(
                ical_event["dtend"].dt,
                self.model.start + self.model.duration,
                delta=timedelta(seconds=10),
            )

            self.assertEqual(str(ical_event["summary"]), self.activity.title)
            self.assertEqual(ical_event["url"], self.model.get_absolute_url())
            self.assertEqual(
                ical_event["organizer"], "MAILTO:{}".format(self.activity.owner.email)
            )

    def test_export_download_anonymous(self):
        settings = InitiativePlatformSettings.load()
        settings.enable_participant_exports = True
        settings.save()

        self.perform_get()
        self.assertIsNone(self.response.json()['data']['attributes']['participants-export-url'])

    def test_export_download_disabled(self):
        self.perform_get(user=self.model.owner)
        self.assertIsNone(self.response.json()['data']['attributes']['participants-export-url'])

    def test_export_download_owner(self):
        settings = InitiativePlatformSettings.load()
        settings.enable_participant_exports = True
        settings.save()

        self.perform_get(user=self.model.owner)

        url = reverse('slot-participant-export', args=(self.model.pk,))

        self.assertTrue(
            url in self.response.json()['data']['attributes']['participants-export-url']['url']
        )

        export_response = self.client.get(
            self.response.json()['data']['attributes']['participants-export-url']['url']
        )
        workbook = load_workbook(filename=BytesIO(export_response.content))
        self.assertEqual(len(workbook.worksheets), 1)

        sheet = workbook.get_active_sheet()

        self.assertEqual(
            tuple(sheet.values)[0],
            ('Email', 'Name', 'Registration Date', 'Status',)
        )


class DateSlotListAPITestCase(APITestCase):
    url_name = 'date-slot-list'
    serializer = DateActivitySlotSerializer
    factory = DateActivitySlotFactory

    fields = ['activity', 'duration', 'is_online']
    attributes = [
        'start', 'duration', 'is_online'
    ]
    included = ['activity']

    def setUp(self):
        super().setUp()
        self.manager = BlueBottleUserFactory.create()
        self.admin = BlueBottleUserFactory.create(is_staff=True)
        self.user = BlueBottleUserFactory.create()
        self.participant = BlueBottleUserFactory.create()
        self.activity = DateActivityFactory.create(
            initiative=InitiativeFactory.create(status='approved'),
            status='open',
            review=False,
            owner=self.manager,
        )

        self.url = reverse(self.url_name)

        self.defaults = {
            'is_online': False,
            'activity': self.activity
        }

    def test_get(self):
        self.perform_get(user=self.manager)
        self.assertStatus(status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_create(self):
        self.perform_create(user=self.activity.owner)
        self.assertStatus(status.HTTP_201_CREATED)

        for included in self.included:
            self.assertIncluded(included)

        for attribute in self.attributes:
            self.assertAttribute(attribute)

        self.assertPermission('PUT', True)
        self.assertPermission('GET', True)
        self.assertPermission('PATCH', True)

    def test_create_manager(self):
        self.perform_create(user=self.manager)
        self.assertStatus(status.HTTP_201_CREATED)

    def test_create_admin(self):
        self.perform_create(user=self.manager)
        self.assertStatus(status.HTTP_201_CREATED)

    def test_create_other_user(self):
        self.perform_create(user=BlueBottleUserFactory.create())
        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_create_anonymous(self):
        self.perform_create()
        self.assertStatus(status.HTTP_401_UNAUTHORIZED)


class DateSlotRelatedListAPITestCase(APITestCase):
    url_name = 'related-date-slots'
    serializer = DateActivitySlotSerializer
    factory = DateActivitySlotFactory

    attributes = [
        'start', 'duration', 'is_online'
    ]
    included = ['activity']

    def setUp(self):
        super().setUp()
        self.manager = BlueBottleUserFactory.create()
        self.admin = BlueBottleUserFactory.create(is_staff=True)
        self.user = BlueBottleUserFactory.create()
        self.participant = BlueBottleUserFactory.create()
        self.activity = DateActivityFactory.create(
            initiative=InitiativeFactory.create(status='approved'),
            status='open',
            review=False,
            owner=self.manager,
            slots=[]
        )

        self.factory.create_batch(3, activity=self.activity, start=now() + timedelta(days=5))
        self.factory.create_batch(2, activity=self.activity, start=now() - timedelta(days=5))
        self.url = reverse(self.url_name, args=(self.activity.pk,))

    def test_get_manager_future(self):
        self.perform_get(user=self.manager)
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(5)

        for included in self.included:
            self.assertIncluded(included)

        for attribute in self.attributes:
            self.assertAttribute(attribute)

    def test_get_future(self):
        self.perform_get(query={'start': date.today(), 'ordering': 'start'})
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(3)

        for included in self.included:
            self.assertIncluded(included)

        for attribute in self.attributes:
            self.assertAttribute(attribute)

    def test_get_passed(self):
        self.perform_get(query={'start': date.today(), 'ordering': '-start'})
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(2)

        for included in self.included:
            self.assertIncluded(included)

        for attribute in self.attributes:
            self.assertAttribute(attribute)

    def test_get_other_user(self):
        self.perform_get(user=BlueBottleUserFactory.create())
        self.assertStatus(status.HTTP_200_OK)

    def test_get_anonymous(self):
        self.perform_get()
        self.assertStatus(status.HTTP_200_OK)


class DateSlotRelatedParticipantsListAPITestCase(APITestCase):
    url_name = 'date-slot-related-participants'
    serializer = DateParticipantSerializer
    factory = DateParticipantFactory

    attributes = []
    included = ['slot', 'activity']

    def setUp(self):
        super().setUp()
        self.manager = BlueBottleUserFactory.create()
        self.admin = BlueBottleUserFactory.create(is_staff=True)
        self.user = BlueBottleUserFactory.create()
        self.participant = BlueBottleUserFactory.create()
        self.activity = DateActivityFactory.create(
            initiative=InitiativeFactory.create(status='approved'),
            status='open',
            review=False,
            owner=self.manager,
            slots=[]
        )
        self.slot = DateActivitySlotFactory.create(activity=self.activity)
        self.factory.create_batch(2, slot=self.slot, status='accepted')
        self.factory.create_batch(2, slot=self.slot, status='succeeded')
        self.factory.create_batch(2, slot=self.slot, status='withdrawn')

        self.url = reverse(self.url_name, args=(self.slot.pk,))

    def test_get_manager(self):
        self.perform_get(user=self.manager)
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(6)

        for included in self.included:
            self.assertIncluded(included)

        for attribute in self.attributes:
            self.assertAttribute(attribute)

    def test_get_admin(self):
        self.perform_get(user=self.admin)
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(6)

    def test_other_user(self):
        self.perform_get(user=BlueBottleUserFactory.create())
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(4)

        for resource in self.response.json()['data']:
            self.assertTrue(
                resource['meta']['current-status']['value'] in ['accepted', 'succeeded']
            )

    def test_failed_participant(self):
        participant = self.slot.participants.filter(status='withdrawn').first()

        self.perform_get(user=participant.user)
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(5)

        for resource in self.response.json()['data']:
            self.assertTrue(
                resource['meta']['current-status']['value'] in ['accepted', 'succeeded', 'withdrawn']
            )

    def test_anonymous(self):
        self.perform_get()
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(4)

        for resource in self.response.json()['data']:
            self.assertTrue(
                resource['meta']['current-status']['value'] in ['accepted', 'succeeded']
            )

    def test_get_user_only_firstname(self):
        MemberPlatformSettings.objects.update_or_create(display_member_names='first_name')
        self.perform_get(user=BlueBottleUserFactory.create())

        self.assertStatus(status.HTTP_200_OK)
        for member in self.included_by_type(self.response, 'members'):
            self.assertIsNone(member['attributes']['last-name'])

    def test_get_activity_owner_only_first_name(self):
        MemberPlatformSettings.objects.update_or_create(display_member_names='first_name')
        self.perform_get(user=self.activity.owner)

        self.assertStatus(status.HTTP_200_OK)
        for member in self.included_by_type(self.response, 'members'):
            self.assertTrue(member['attributes']['last-name'])

    def test_get_staff_only_firstname(self):
        MemberPlatformSettings.objects.update_or_create(display_member_names='first_name')
        self.perform_get(user=BlueBottleUserFactory.create(is_staff=True))

        self.assertStatus(status.HTTP_200_OK)
        for member in self.included_by_type(self.response, 'members'):
            self.assertTrue(member['attributes']['last-name'])


class DateActivitySpotsLeftAPITestCase(APITestCase):
    """Test cases to verify spots_left calculation in date_info"""

    def setUp(self):
        super().setUp()
        self.client = JSONAPITestClient()
        self.owner = BlueBottleUserFactory.create()
        self.initiative = InitiativeFactory.create(status='approved', owner=self.owner)

        settings = InitiativePlatformSettings.load()
        settings.activity_types.append('dateactivity')
        settings.save()

    def test_spots_left_with_upcoming_slot_with_capacity(self):
        """Test spots_left calculation with one upcoming slot with capacity set"""
        activity = DateActivityFactory.create(
            owner=self.owner,
            initiative=self.initiative,
            status='open'
        )

        # Delete default slot
        activity.slots.all().delete()

        # Create an upcoming slot with capacity
        slot = DateActivitySlotFactory.create(
            activity=activity,
            capacity=10,
            start=now() + timedelta(days=7),
            status='open'
        )

        # Add 3 accepted participants
        for _ in range(3):
            registration = DateRegistrationFactory.create(activity=activity, status='accepted')
            DateParticipantFactory.create(
                activity=activity,
                slot=slot,
                registration=registration,
                status='accepted'
            )

        url = reverse('date-detail', args=(activity.pk,))
        response = self.client.get(url, user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        date_info = response.json()['data']['attributes']['date-info']

        self.assertEqual(date_info['capacity'], 10)
        self.assertEqual(date_info['spots_left'], 7)  # 10 - 3 = 7

    def test_spots_left_with_upcoming_slot_without_capacity(self):
        """Test spots_left is None when upcoming slot has no capacity"""
        activity = DateActivityFactory.create(
            owner=self.owner,
            initiative=self.initiative,
            status='open'
        )

        # Delete default slot
        activity.slots.all().delete()

        # Create an upcoming slot without capacity
        slot = DateActivitySlotFactory.create(
            activity=activity,
            capacity=None,
            start=now() + timedelta(days=7),
            status='open'
        )

        # Add participants
        for _ in range(2):
            registration = DateRegistrationFactory.create(activity=activity, status='accepted')
            DateParticipantFactory.create(
                activity=activity,
                slot=slot,
                registration=registration,
                status='accepted'
            )

        url = reverse('date-detail', args=(activity.pk,))
        response = self.client.get(url, user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        date_info = response.json()['data']['attributes']['date-info']

        self.assertIsNone(date_info['capacity'])
        self.assertIsNone(date_info['spots_left'])

    def test_spots_left_with_past_slot_with_capacity(self):
        """Test spots_left calculation ignores past slots"""
        activity = DateActivityFactory.create(
            owner=self.owner,
            initiative=self.initiative,
            status='open'
        )

        # Delete default slot
        activity.slots.all().delete()

        # Create a past slot with capacity and participants
        past_slot = DateActivitySlotFactory.create(
            activity=activity,
            capacity=10,
            start=now() - timedelta(days=7),
            status='succeeded'
        )

        # Add 5 participants to past slot
        for _ in range(5):
            registration = DateRegistrationFactory.create(activity=activity, status='accepted')
            DateParticipantFactory.create(
                activity=activity,
                slot=past_slot,
                registration=registration,
                status='succeeded'
            )

        url = reverse('date-detail', args=(activity.pk,))
        response = self.client.get(url, user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        date_info = response.json()['data']['attributes']['date-info']

        # Past slots should not affect spots_left for upcoming slots
        # Since there are no upcoming slots, capacity and spots_left should be None
        self.assertIsNone(date_info['capacity'])
        self.assertIsNone(date_info['spots_left'])

    def test_spots_left_with_multiple_upcoming_slots_all_with_capacity(self):
        """Test spots_left calculation with multiple upcoming slots all with capacity"""
        activity = DateActivityFactory.create(
            owner=self.owner,
            initiative=self.initiative,
            status='open'
        )

        # Delete default slot
        activity.slots.all().delete()

        # Create multiple upcoming slots with capacity
        slot1 = DateActivitySlotFactory.create(
            activity=activity,
            capacity=10,
            start=now() + timedelta(days=7),
            status='open'
        )
        slot2 = DateActivitySlotFactory.create(
            activity=activity,
            capacity=15,
            start=now() + timedelta(days=14),
            status='open'
        )

        # Add participants to slot1
        for _ in range(3):
            registration = DateRegistrationFactory.create(activity=activity, status='accepted')
            DateParticipantFactory.create(
                activity=activity,
                slot=slot1,
                registration=registration,
                status='accepted'
            )

        # Add participants to slot2
        for _ in range(5):
            registration = DateRegistrationFactory.create(activity=activity, status='accepted')
            DateParticipantFactory.create(
                activity=activity,
                slot=slot2,
                registration=registration,
                status='accepted'
            )

        url = reverse('date-detail', args=(activity.pk,))
        response = self.client.get(url, user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        date_info = response.json()['data']['attributes']['date-info']

        self.assertEqual(date_info['capacity'], 25)  # 10 + 15 = 25
        self.assertEqual(date_info['spots_left'], 17)  # 25 - (3 + 5) = 17

    def test_spots_left_with_multiple_slots_mixed_capacity(self):
        """Test spots_left is None when at least one upcoming slot has no capacity"""
        activity = DateActivityFactory.create(
            owner=self.owner,
            initiative=self.initiative,
            status='open'
        )

        # Delete default slot
        activity.slots.all().delete()

        # Create slots with mixed capacity
        slot1 = DateActivitySlotFactory.create(
            activity=activity,
            capacity=10,
            start=now() + timedelta(days=7),
            status='open'
        )
        DateActivitySlotFactory.create(
            activity=activity,
            capacity=None,  # No capacity
            start=now() + timedelta(days=14),
            status='open'
        )

        # Add participants
        for _ in range(3):
            registration = DateRegistrationFactory.create(activity=activity, status='accepted')
            DateParticipantFactory.create(
                activity=activity,
                slot=slot1,
                registration=registration,
                status='accepted'
            )

        url = reverse('date-detail', args=(activity.pk,))
        response = self.client.get(url, user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        date_info = response.json()['data']['attributes']['date-info']

        # If any slot has no capacity, capacity and spots_left should be None
        self.assertIsNone(date_info['capacity'])
        self.assertIsNone(date_info['spots_left'])

    def test_spots_left_with_pending_participants(self):
        """Test that pending participants (status='new') are not counted in spots_left"""
        activity = DateActivityFactory.create(
            owner=self.owner,
            initiative=self.initiative,
            status='open'
        )

        # Delete default slot
        activity.slots.all().delete()

        # Create an upcoming slot with capacity
        slot = DateActivitySlotFactory.create(
            activity=activity,
            capacity=10,
            start=now() + timedelta(days=7),
            status='open'
        )

        # Add 2 accepted participants
        for _ in range(2):
            registration = DateRegistrationFactory.create(activity=activity, status='accepted')
            DateParticipantFactory.create(
                activity=activity,
                slot=slot,
                registration=registration,
                status='accepted'
            )

        # Add 3 pending participants (should not count)
        for _ in range(3):
            registration = DateRegistrationFactory.create(activity=activity, status='new')
            DateParticipantFactory.create(
                activity=activity,
                slot=slot,
                registration=registration,
                status='new'
            )

        url = reverse('date-detail', args=(activity.pk,))
        response = self.client.get(url, user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        date_info = response.json()['data']['attributes']['date-info']

        self.assertEqual(date_info['capacity'], 10)
        # Only accepted participants should be counted
        self.assertEqual(date_info['spots_left'], 8)  # 10 - 2 = 8

    def test_spots_left_with_rejected_and_withdrawn_participants(self):
        """Test that rejected and withdrawn participants are not counted"""
        activity = DateActivityFactory.create(
            owner=self.owner,
            initiative=self.initiative,
            status='open'
        )

        # Delete default slot
        activity.slots.all().delete()

        # Create an upcoming slot with capacity
        slot = DateActivitySlotFactory.create(
            activity=activity,
            capacity=10,
            start=now() + timedelta(days=7),
            status='open'
        )

        # Add 3 accepted participants
        for _ in range(3):
            registration = DateRegistrationFactory.create(activity=activity, status='accepted')
            DateParticipantFactory.create(
                activity=activity,
                slot=slot,
                registration=registration,
                status='accepted'
            )

        # Add rejected participants (should not count)
        for _ in range(2):
            registration = DateRegistrationFactory.create(activity=activity, status='rejected')
            DateParticipantFactory.create(
                activity=activity,
                slot=slot,
                registration=registration,
                status='rejected'
            )

        # Add withdrawn participant (should not count)
        registration = DateRegistrationFactory.create(activity=activity, status='withdrawn')
        DateParticipantFactory.create(
            activity=activity,
            slot=slot,
            registration=registration,
            status='withdrawn'
        )

        url = reverse('date-detail', args=(activity.pk,))
        response = self.client.get(url, user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        date_info = response.json()['data']['attributes']['date-info']

        self.assertEqual(date_info['capacity'], 10)
        # Only accepted participants should be counted
        self.assertEqual(date_info['spots_left'], 7)  # 10 - 3 = 7

    def test_spots_left_with_succeeded_participants(self):
        """Test that succeeded participants are counted in spots_left"""
        activity = DateActivityFactory.create(
            owner=self.owner,
            initiative=self.initiative,
            status='open'
        )

        # Delete default slot
        activity.slots.all().delete()

        # Create an upcoming slot with capacity
        slot = DateActivitySlotFactory.create(
            activity=activity,
            capacity=10,
            start=now() + timedelta(days=7),
            status='open'
        )

        # Add 2 accepted participants
        for _ in range(2):
            registration = DateRegistrationFactory.create(activity=activity, status='accepted')
            DateParticipantFactory.create(
                activity=activity,
                slot=slot,
                registration=registration,
                status='accepted'
            )

        # Add 3 succeeded participants
        for _ in range(3):
            registration = DateRegistrationFactory.create(activity=activity, status='accepted')
            DateParticipantFactory.create(
                activity=activity,
                slot=slot,
                registration=registration,
                status='succeeded'
            )

        url = reverse('date-detail', args=(activity.pk,))
        response = self.client.get(url, user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        date_info = response.json()['data']['attributes']['date-info']

        self.assertEqual(date_info['capacity'], 10)
        # Both accepted and succeeded participants should be counted
        self.assertEqual(date_info['spots_left'], 5)  # 10 - (2 + 3) = 5

    def test_spots_left_complex_scenario(self):
        """Test complex scenario with past and upcoming slots, mixed capacities and participant statuses"""
        activity = DateActivityFactory.create(
            owner=self.owner,
            initiative=self.initiative,
            status='open'
        )

        # Delete default slot
        activity.slots.all().delete()

        # Create a past slot with capacity (should be ignored)
        past_slot = DateActivitySlotFactory.create(
            activity=activity,
            capacity=20,
            start=now() - timedelta(days=7),
            status='succeeded'
        )

        # Add participants to past slot (should be ignored)
        for _ in range(10):
            registration = DateRegistrationFactory.create(activity=activity, status='accepted')
            DateParticipantFactory.create(
                activity=activity,
                slot=past_slot,
                registration=registration,
                status='succeeded'
            )

        # Create upcoming slot 1 with capacity
        upcoming_slot1 = DateActivitySlotFactory.create(
            activity=activity,
            capacity=15,
            start=now() + timedelta(days=7),
            status='open'
        )

        # Create upcoming slot 2 with capacity
        upcoming_slot2 = DateActivitySlotFactory.create(
            activity=activity,
            capacity=10,
            start=now() + timedelta(days=14),
            status='open'
        )

        # Add 5 accepted participants to upcoming_slot1
        for _ in range(5):
            registration = DateRegistrationFactory.create(activity=activity, status='accepted')
            DateParticipantFactory.create(
                activity=activity,
                slot=upcoming_slot1,
                registration=registration,
                status='accepted'
            )

        # Add 3 succeeded participants to upcoming_slot2
        for _ in range(3):
            registration = DateRegistrationFactory.create(activity=activity, status='accepted')
            DateParticipantFactory.create(
                activity=activity,
                slot=upcoming_slot2,
                registration=registration,
                status='succeeded'
            )

        # Add 2 pending participants to upcoming_slot1 (should not count)
        for _ in range(2):
            registration = DateRegistrationFactory.create(activity=activity, status='new')
            DateParticipantFactory.create(
                activity=activity,
                slot=upcoming_slot1,
                registration=registration,
                status='new'
            )

        url = reverse('date-detail', args=(activity.pk,))
        response = self.client.get(url, user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        date_info = response.json()['data']['attributes']['date-info']

        # Total capacity of upcoming slots only
        self.assertEqual(date_info['capacity'], 25)  # 15 + 10 = 25
        # Only accepted and succeeded participants in upcoming slots
        self.assertEqual(date_info['spots_left'], 17)  # 25 - (5 + 3) = 17


class DateRegistrationLockTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        settings = InitiativePlatformSettings.load()
        settings.activity_types = ['dateactivity']
        settings.save()

        self.client = JSONAPITestClient()
        self.supporter = BlueBottleUserFactory.create()
        initiative = InitiativeFactory.create(owner=BlueBottleUserFactory.create())
        initiative.states.submit()
        initiative.states.approve(save=True)

        self.activity = DateActivityFactory.create(initiative=initiative, review=True, slots=[])
        self.slot = DateActivitySlotFactory.create(activity=self.activity, start=now() + timedelta(days=5))
        self.other_slot = DateActivitySlotFactory.create(activity=self.activity, start=now() + timedelta(days=8))
        self.activity.states.publish(save=True)

    @property
    def registration(self):
        return self.activity.registrations.get(user=self.supporter)

    def holds_registration_lock(self):
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT EXISTS(
                    SELECT 1 FROM pg_locks
                    WHERE locktype = 'advisory' AND pid = pg_backend_pid() AND granted AND objsubid = 1
                    AND ((classid::bigint << 32) | objid::bigint) = hashtextextended(%s, 0)
                )
                """,
                [DateRegistration.lock_key(self.activity.pk, self.supporter.pk)]
            )
            return cursor.fetchone()[0]

    def assertLockedWhileTriggersRun(self, model, request):
        locked = []
        execute_triggers = model.execute_triggers

        def check_lock(instance, *args, **kwargs):
            locked.append(self.holds_registration_lock())
            return execute_triggers(instance, *args, **kwargs)

        self.assertFalse(self.holds_registration_lock())
        with mock.patch.object(model, 'execute_triggers', check_lock):
            request()

        self.assertTrue(locked)
        self.assertTrue(all(locked))

    def assertNoActiveParticipantsOnInactiveRegistration(self):
        if self.registration.status in ('withdrawn', 'rejected'):
            self.assertFalse(self.registration.participants.filter(status__in=['new', 'accepted']).exists())

    def join(self, slot):
        registration = self.activity.registrations.filter(user=self.supporter).first() or (
            DateRegistrationFactory.create(activity=self.activity, user=self.supporter, as_user=self.supporter)
        )
        return DateParticipantFactory.create(
            registration=registration, slot=slot, activity=self.activity, as_user=self.supporter
        )

    def manager_adds_supporter(self, slot):
        data = {'data': {
            'type': 'contributors/time-based/date-participants',
            'attributes': {'email': self.supporter.email},
            'relationships': {
                'activity': {'data': {'type': 'activities/time-based/dates', 'id': self.activity.pk}},
                'slot': {'data': {'type': 'activities/time-based/date-slots', 'id': slot.pk}},
            },
        }}
        response = self.client.post(reverse('date-participant-list'), json.dumps(data), user=self.activity.owner)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_first_sign_up_is_locked(self):
        self.assertLockedWhileTriggersRun(
            DateParticipant, lambda: api_user_joins_slot(self, self.slot, self.supporter)
        )
        self.assertEqual(self.registration.status, 'new')

    def test_sign_up_for_other_slot_is_locked(self):
        self.join(self.slot)

        self.assertLockedWhileTriggersRun(
            DateParticipant, lambda: api_user_joins_slot(self, self.other_slot, self.supporter)
        )

    def test_manager_adding_participant_is_locked(self):
        self.join(self.slot)

        self.assertLockedWhileTriggersRun(DateParticipant, lambda: self.manager_adds_supporter(self.other_slot))
        self.assertEqual(self.other_slot.participants.get(user=self.supporter).status, 'accepted')

    def test_withdraw_is_locked(self):
        self.join(self.slot)

        self.assertLockedWhileTriggersRun(
            DateParticipant, lambda: api_participant_transition(self, self.slot, self.supporter, 'withdraw')
        )
        self.assertEqual(self.registration.status, 'withdrawn')

    def test_manager_rejecting_registration_is_locked(self):
        self.join(self.slot)
        self.join(self.other_slot)

        self.assertLockedWhileTriggersRun(
            DateRegistration,
            lambda: api_registration_transition(
                self, self.activity, self.supporter, 'reject', request_user=self.activity.owner
            )
        )
        self.assertEqual(self.registration.status, 'rejected')
        self.assertEqual(
            sorted(self.registration.participants.values_list('status', flat=True)), ['rejected', 'rejected']
        )

    def test_withdraw_uses_participant_status_from_after_the_lock(self):
        api_user_joins_slot(self, self.slot, self.supporter)
        participant = self.slot.participants.get(user=self.supporter)
        locked = DateRegistration.locked

        @contextmanager
        def rejected_while_waiting(activity_id, user_id):
            with locked(activity_id, user_id):
                DateParticipant.objects.filter(pk=participant.pk).update(status='rejected')
                yield

        with mock.patch.object(DateRegistration, 'locked', rejected_while_waiting):
            api_participant_transition(self, self.slot, self.supporter, 'withdraw', status_code=400)

        participant.refresh_from_db()
        self.assertNotEqual(participant.status, 'withdrawn')

    def test_withdraw_then_join_other_slot_reopens_registration(self):
        api_user_joins_slot(self, self.slot, self.supporter)
        api_participant_transition(self, self.slot, self.supporter, 'withdraw')
        api_user_joins_slot(self, self.other_slot, self.supporter)

        self.assertEqual(self.registration.status, 'new')
        self.assertEqual(
            sorted(self.registration.participants.values_list('status', flat=True)), ['new', 'withdrawn']
        )
        self.assertNoActiveParticipantsOnInactiveRegistration()

    def test_join_other_slot_then_withdraw_keeps_registration(self):
        api_user_joins_slot(self, self.slot, self.supporter)
        api_user_joins_slot(self, self.other_slot, self.supporter)
        api_participant_transition(self, self.slot, self.supporter, 'withdraw')

        self.assertEqual(self.registration.status, 'new')
        self.assertEqual(
            sorted(self.registration.participants.values_list('status', flat=True)), ['new', 'withdrawn']
        )
        self.assertNoActiveParticipantsOnInactiveRegistration()

    def test_manager_adds_participant_after_withdraw_reopens_registration(self):
        api_user_joins_slot(self, self.slot, self.supporter)
        api_participant_transition(self, self.slot, self.supporter, 'withdraw')
        self.manager_adds_supporter(self.other_slot)

        self.assertEqual(self.registration.status, 'accepted')
        self.assertEqual(
            sorted(self.registration.participants.values_list('status', flat=True)), ['accepted', 'withdrawn']
        )
        self.assertNoActiveParticipantsOnInactiveRegistration()
