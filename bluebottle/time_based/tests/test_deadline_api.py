from datetime import date, timedelta
from io import BytesIO

from django.urls import reverse
from django.utils.timezone import now
from openpyxl import load_workbook
from rest_framework import status

from bluebottle.activities.models import RemoteMember
from bluebottle.activity_pub.tests.factories import DoGoodEventFactory
from bluebottle.cms.models import SitePlatformSettings
from bluebottle.initiatives.tests.factories import InitiativeFactory
from bluebottle.segments.tests.factories import SegmentTypeFactory, SegmentFactory
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.factory_models.projects import ThemeFactory
from bluebottle.test.utils import APITestCase
from bluebottle.time_based.serializers import (
    DeadlineActivitySerializer,
    DeadlineParticipantSerializer,
    DeadlineParticipantTransitionSerializer,
    DeadlineRegistrationSerializer,
    DeadlineRegistrationTransitionSerializer,
    DeadlineTransitionSerializer,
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
from bluebottle.time_based.tests.factories import (
    DeadlineActivityFactory,
    DeadlineParticipantFactory,
    DeadlineRegistrationFactory,
)


class DeadlineActivityListAPITestCase(TimeBasedActivityListAPITestCase, APITestCase):
    url_name = 'deadline-list'
    serializer = DeadlineActivitySerializer
    factory = DeadlineActivityFactory
    fields = TimeBasedActivityListAPITestCase.fields + ['capacity', 'deadline', 'duration', 'is_online']
    attributes = TimeBasedActivityListAPITestCase.attributes + [
        'capacity', 'deadline', 'duration', 'is-online'
    ]

    def setUp(self):
        super().setUp()
        self.defaults = {
            'review': False,
            'initiative': InitiativeFactory.create(status='approved', owner=self.user),
            'theme': ThemeFactory.create(),
            'is_online': True,
            'duration': '02:00',
            'start': date.today() + timedelta(days=10),
            'deadline': date.today() + timedelta(days=20),
        }


class DeadlineActivityDetailAPITestCase(TimeBasedActivityDetailAPITestCase, APITestCase):
    url_name = 'deadline-detail'
    serializer = DeadlineActivitySerializer
    factory = DeadlineActivityFactory
    participant_factory = DeadlineParticipantFactory

    fields = TimeBasedActivityDetailAPITestCase.fields + ['capacity', 'deadline', 'duration', 'is_online']
    attributes = TimeBasedActivityDetailAPITestCase.attributes + [
        'capacity', 'deadline', 'duration', 'is-online'
    ]

    defaults = dict(
        TimeBasedActivityDetailAPITestCase.defaults,
        **{
            'start': date.today() + timedelta(days=10),
            'deadline': date.today() + timedelta(days=20),
        }
    )

    def test_registration_count(self):
        DeadlineRegistrationFactory.create_batch(1, status="new", activity=self.model)
        DeadlineRegistrationFactory.create_batch(
            2, status="rejected", activity=self.model
        )
        DeadlineRegistrationFactory.create_batch(
            3, status="accepted", activity=self.model
        )

        self.perform_get(user=self.model.owner)

        self.assertMeta("registration-status", {"accepted": 3, "new": 1, "rejected": 2})

    def test_contributor_count_uses_remote_total_for_synced_activity(self):
        site_settings = SitePlatformSettings.load()
        site_settings.share_activities = ['supplier', 'consumer']
        site_settings.save()
        contributor_count = [
            {
                'source': site_settings.organization.activity_pub_model.pub_url,
                'count': 2
            },
            {
                'source': 'http://example.com/first-actor',
                'count': 4
            },
            {
                'source': 'http://example.com/other-actoe',
                'count': 4
            }
        ]
        DoGoodEventFactory.create(adopted=self.model, contributor_count=contributor_count)
        DeadlineParticipantFactory.create(activity=self.model, status='accepted')

        self.perform_get(user=self.model.owner)
        self.assertStatus(status.HTTP_200_OK)
        # There should be 8 contributors. two from each platform
        self.assertMeta('remote-contributor-count', 8)

    def test_contributor_count_uses_remote_total_for_synced_activity_missing_self(self):
        site_settings = SitePlatformSettings.load()
        site_settings.share_activities = ['supplier', 'consumer']
        site_settings.save()
        contributor_count = [
            {
                'source': 'http://example.com/first-actor',
                'count': 4
            },
            {
                'source': 'http://example.com/other-actoe',
                'count': 4
            }
        ]
        DoGoodEventFactory.create(adopted=self.model, contributor_count=contributor_count)
        DeadlineParticipantFactory.create(activity=self.model, status='accepted')

        self.perform_get(user=self.model.owner)
        self.assertStatus(status.HTTP_200_OK)
        # There should be 9 contributors. 8 remote, and 1 local ignoring the count provided by the supplier
        self.assertMeta('remote-contributor-count', 8)

    def test_put_synced_readonly(self):
        site_settings = SitePlatformSettings.load()
        site_settings.share_activities = ['supplier', 'consumer']
        site_settings.save()

        DoGoodEventFactory.create(adopted=self.model)

        old_description = self.model.description.html
        old_duration = self.model.duration
        old_deadline = self.model.deadline

        self.perform_update(
            {
                'description': 'Test description',
                'duration': '04:00:00',
                'deadline': date.today() + timedelta(days=40),
            },
            user=self.model.owner,
        )

        self.assertStatus(status.HTTP_200_OK)

        self.model.refresh_from_db()
        self.assertEqual(self.model.description.html, old_description)
        self.assertEqual(self.model.duration, old_duration)
        self.assertEqual(self.model.deadline, old_deadline)

        self.perform_get(user=self.model.owner)
        self.assertMeta(
            'readonly-fields',
            [
                'attributes.title',
                'attributes.description',
                'relationships.image',
                'attributes.videoUrl',
                'attributes.slug',
                'attributes.nextStepLink',
                'attributes.nextStepTitle',
                'attributes.nextStepButtonLabel',
                'attributes.nextStepDescription',
                'attributes.capacity',
                'attributes.registrationDeadline',
                'attributes.review',
                'attributes.reviewTitle',
                'attributes.reviewDescription',
                'attributes.reviewLink',
                'attributes.reviewDocumentEnabled',
                'attributes.registrationFlow',
                'attributes.isOnline',
                'relationships.location',
                'attributes.locationHint',
                'attributes.start',
                'attributes.deadline',
                'attributes.onlineMeetingUrl',
                'attributes.duration',
            ],
        )


class DeadlineActivityTransitionListAPITestCase(TimeBasedActivityTransitionListAPITestCase, APITestCase):
    url_name = 'deadline-transition-list'
    serializer = DeadlineTransitionSerializer
    activity_factory = DeadlineActivityFactory
    fields = ['resource', 'transition']

    defaults = dict(
        TimeBasedActivityDetailAPITestCase.defaults,
        **{
            'start': date.today() + timedelta(days=10),
            'deadline': date.today() + timedelta(days=20),
        }
    )


class DeadlineRegistrationListAPITestCase(TimeBasedRegistrationListAPITestCase, APITestCase):
    url_name = 'deadline-registration-list'
    serializer = DeadlineRegistrationSerializer
    factory = DeadlineRegistrationFactory
    activity_factory = DeadlineActivityFactory

    activity_defaults = {
        'start': date.today() + timedelta(days=10),
        'deadline': date.today() + timedelta(days=20),
    }


class DeadlineRegistrationRelatedListAPITestCase(TimeBasedRegistrationRelatedAPIListTestCase, APITestCase):
    url_name = 'related-deadline-registrations'
    serializer = DeadlineRegistrationSerializer
    factory = DeadlineRegistrationFactory
    activity_factory = DeadlineActivityFactory

    activity_defaults = {
        'start': date.today() + timedelta(days=10),
        'deadline': date.today() + timedelta(days=20),
    }


class DeadlineRegistrationDetailAPITestCase(TimeBasedRegistrationDetailAPITestCase, APITestCase):
    url_name = 'deadline-registration-detail'
    serializer = DeadlineRegistrationSerializer
    factory = DeadlineRegistrationFactory
    activity_factory = DeadlineActivityFactory

    activity_defaults = {
        'start': date.today() + timedelta(days=10),
        'deadline': date.today() + timedelta(days=20),
    }


class DeadlineRegistrationTransitionListAPITestCase(TimeBasedRegistrationTransitionListAPITestCase, APITestCase):
    url_name = 'deadline-registration-transitions'
    serializer = DeadlineRegistrationTransitionSerializer

    factory = DeadlineRegistrationFactory
    activity_factory = DeadlineActivityFactory


class DeadlineParticipantRelatedListAPITestCase(TimeBasedParticipantRelatedListAPITestCase, APITestCase):
    url_name = 'deadline-participants'
    serializer = DeadlineParticipantSerializer
    factory = DeadlineParticipantFactory

    activity_factory = DeadlineActivityFactory

    activity_defaults = {
        'start': date.today() + timedelta(days=10),
        'deadline': date.today() + timedelta(days=20),
    }

    def test_get_remote_user(self):
        remote_user = RemoteMember.objects.create(
            first_name='Remote',
            last_name='Deadline Participant',
            email='remote@example.com',
        )
        participant = DeadlineParticipantFactory.create(
            activity=self.activity,
            user=None,
            remote_user=remote_user,
            status='succeeded',
        )

        self.perform_get(user=self.activity.owner)
        self.assertStatus(status.HTTP_200_OK)

        payload = next(
            item for item in self.response.json()['data']
            if item['id'] == str(participant.pk)
        )
        self.assertEqual(
            payload['relationships']['remote-user']['data']['id'],
            str(remote_user.pk)
        )
        self.assertIncluded('remote-user', remote_user)


class DeadlineParticipantListAPITestCase(APITestCase):
    url_name = 'deadline-participant-create'
    serializer = DeadlineParticipantSerializer
    factory = DeadlineParticipantFactory
    fields = ['activity']

    def setUp(self):
        super().setUp()
        self.activity = DeadlineActivityFactory.create(
            initiative=InitiativeFactory.create(status='approved'),
            status='open',
            review=False,
            start=date.today() + timedelta(days=10),
            deadline=date.today() + timedelta(days=20),
        )
        self.url = reverse(self.url_name)
        self.defaults = {
            'activity': self.activity,
        }

    def test_create(self):
        self.perform_create(user=self.user)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertIncluded('activity')
        self.assertIncluded('user')
        self.assertEqual(self.model.user, self.user)
        self.assertIsNotNone(self.model.registration)

    def test_create_by_email_owner(self):
        participant_user = BlueBottleUserFactory.create()
        data = self.data
        data['data']['attributes'] = {
            'email': participant_user.email,
            'send_messages': False,
        }
        self.perform_create(user=self.activity.owner, data=data)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertEqual(self.model.user, participant_user)
        self.assertIsNotNone(self.model.registration)
        self.assertEqual(self.model.registration.status, 'accepted')

    def test_create_by_email_owner_before_start_is_listed_as_active(self):
        participant_user = BlueBottleUserFactory.create()
        data = self.data
        data['data']['attributes'] = {
            'email': participant_user.email,
            'send_messages': False,
        }
        self.perform_create(user=self.activity.owner, data=data)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertEqual(self.model.status, 'accepted')

        response = self.client.get(
            reverse('deadline-detail', args=(self.activity.pk,)),
            user=self.activity.owner
        )
        links = response.json()['data']['relationships']['contributors']['links']
        self.assertEqual(links['active']['meta']['count'], 1)
        self.assertEqual(links['failed']['meta']['count'], 0)

    def test_create_anonymous(self):
        self.perform_create()
        self.assertStatus(status.HTTP_401_UNAUTHORIZED)


class DeadlineParticipantDetailAPITestCase(TimeBasedParticipantDetailAPITestCase, APITestCase):
    url_name = 'deadline-participant-detail'
    serializer = DeadlineParticipantSerializer
    factory = DeadlineParticipantFactory
    activity_factory = DeadlineActivityFactory

    activity_defaults = {
        'start': date.today() + timedelta(days=10),
        'deadline': date.today() + timedelta(days=20),
    }

    def test_get_remote_user(self):
        remote_user = RemoteMember.objects.create(
            first_name='Remote',
            last_name='Deadline Participant',
            email='remote@example.com',
        )
        self.participant.user = None
        self.participant.remote_user = remote_user
        self.participant.save(update_fields=['user', 'remote_user'])

        self.perform_get(user=self.activity.owner)
        self.assertStatus(status.HTTP_200_OK)

        self.assertEqual(
            self.response.json()['data']['relationships']['remote-user']['data']['id'],
            str(remote_user.pk)
        )
        self.assertIncluded('remote-user', remote_user)


class DeadlineParticipantTransitionListAPITestCase(TimeBasedParticipantTransitionListAPITestCase, APITestCase):
    url_name = 'deadline-participant-transitions'
    serializer = DeadlineParticipantTransitionSerializer

    factory = DeadlineParticipantFactory
    activity_factory = DeadlineActivityFactory

    activity_defaults = {
        'start': date.today() + timedelta(days=10),
        'deadline': date.today() + timedelta(days=20),
    }

    transition = 'remove'
    target_status = 'removed'


class DeadlineActivityExportTestCase(TimeBasedActivityAPIExportTestCase, APITestCase):
    factory = DeadlineActivityFactory
    participant_factory = DeadlineParticipantFactory
    url_name = 'deadline-detail'

    activity_defaults = {
        'start': date.today() + timedelta(days=10),
        'deadline': date.today() + timedelta(days=20),
    }

    def test_get_with_segments(self):
        segment_type = SegmentTypeFactory.create()
        segment1 = SegmentFactory.create(
            segment_type=segment_type,
            slug='vis',
            name='Vis'
        )
        segment2 = SegmentFactory.create(
            segment_type=segment_type,
            slug='vlees',
            name='Vlees'
        )
        self.participants[0].user.segments.add(segment1)
        reg_date = now() - timedelta(days=10)
        self.participants[1].user.segments.add(segment1)
        self.participants[1].user.segments.add(segment2)
        for p in self.participants:
            p.created = reg_date
            p.save()

        self.perform_get(user=self.activity.owner)

        self.assertStatus(status.HTTP_200_OK)

        workbook = load_workbook(filename=BytesIO(self.response.content))
        self.assertEqual(len(workbook.worksheets), 1)

        sheet = workbook.get_active_sheet()

        self.assertEqual(
            tuple(sheet.values)[0],
            ('Email', 'Name', 'Registration Date', 'Status', 'Registration answer', segment_type.name)
        )

        user = self.participants[0].user

        self.assertEqual(
            tuple(sheet.values)[1],
            (user.email, user.full_name, reg_date.strftime('%d-%m-%y %H:%M'), 'new', None, segment1.name)
        )

        user = self.participants[1].user
        self.assertEqual(
            tuple(sheet.values)[2],
            (user.email, user.full_name, reg_date.strftime('%d-%m-%y %H:%M'), 'new', None,
             f"{segment1.name}, {segment2.name}")
        )
