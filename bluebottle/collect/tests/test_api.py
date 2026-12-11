import io
from datetime import timedelta, date

from django.urls import reverse
from openpyxl import load_workbook
from rest_framework import status

from bluebottle.activities.tests.factories import RemoteMemberFactory
from bluebottle.collect.models import CollectType
from bluebottle.collect.serializers import (
    CollectActivitySerializer,
    CollectActivityTransitionSerializer, CollectContributorSerializer,
    CollectContributorTransitionSerializer, CollectTypeSerializer
)
from bluebottle.collect.tests.factories import CollectActivityFactory, CollectContributorFactory, CollectTypeFactory
from bluebottle.files.tests.factories import ImageFactory
from bluebottle.initiatives.models import InitiativePlatformSettings
from bluebottle.initiatives.tests.factories import InitiativeFactory
from bluebottle.members.models import MemberPlatformSettings
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.factory_models.geo import GeolocationFactory
from bluebottle.test.factory_models.projects import ThemeFactory
from bluebottle.test.utils import APITestCase


class CollectActivityListViewAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()

        self.url = reverse('collect-activity-list')
        self.serializer = CollectActivitySerializer
        self.factory = CollectActivityFactory
        self.collect_type = CollectTypeFactory.create()

        self.defaults = {
            'initiative': InitiativeFactory.create(status='approved', owner=self.user),
            'theme': ThemeFactory.create(),
            'start': date.today() + timedelta(days=10),
            'end': date.today() + timedelta(days=20),
            'location': GeolocationFactory.create(),
            'collect_type': self.collect_type
        }

        self.fields = [
            'initiative', 'start', 'end', 'title', 'description', 'collect_type',
            'location', 'theme'
        ]

        settings = InitiativePlatformSettings.load()
        settings.activity_types.append('collect')
        settings.save()

    def test_get_not_allowed(self):
        self.perform_get()
        self.assertStatus(status.HTTP_405_METHOD_NOT_ALLOWED)

    def test_create_complete(self):
        self.perform_create(user=self.user)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertIncluded('initiative')
        self.assertIncluded('owner')

        self.assertAttribute('start')
        self.assertAttribute('end')

        self.assertPermission('PUT', True)
        self.assertPermission('GET', True)
        self.assertPermission('PATCH', True)
        self.assertTransition('publish')
        self.assertTransition('delete')

    def test_create_incomplete(self):
        self.defaults['description'] = ''
        self.perform_create(user=self.user)

        self.assertStatus(status.HTTP_201_CREATED)
        self.assertRequired('description')

    def test_create_error(self):
        self.defaults['start'] = self.defaults['end'] + timedelta(days=2)
        self.perform_create(user=self.user)

        self.assertStatus(status.HTTP_201_CREATED)
        self.assertHasError('end', 'The end date should be after the start date')

    def test_create_other_user(self):
        self.perform_create(user=BlueBottleUserFactory.create())
        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_create_other_user_is_open(self):
        self.defaults['initiative'].is_open = True
        self.defaults['initiative'].save()

        self.perform_create(user=BlueBottleUserFactory.create())
        self.assertStatus(status.HTTP_201_CREATED)

    def test_create_other_user_is_open_not_approved(self):
        self.defaults['initiative'].is_open = True
        self.defaults['initiative'].states.cancel(save=True)

        self.perform_create(user=BlueBottleUserFactory.create())
        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_create_anonymous(self):
        self.perform_create()

        self.assertStatus(status.HTTP_401_UNAUTHORIZED)

    def test_create_disabled_activity_type(self):
        settings = InitiativePlatformSettings.load()
        settings.activity_types.remove('collect')
        settings.save()

        self.perform_create(user=self.user)

        self.assertStatus(status.HTTP_403_FORBIDDEN)


class CollectActivityDetailViewAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()

        self.serializer = CollectActivitySerializer
        self.factory = CollectActivityFactory
        self.collect_type = CollectTypeFactory.create()

        self.defaults = {
            'initiative': InitiativeFactory.create(status='approved'),
            'start': date.today() + timedelta(days=10),
            'end': date.today() + timedelta(days=20),
            'location': GeolocationFactory.create(),
            'collect_type': self.collect_type,
            'owner': BlueBottleUserFactory.create(
                avatar=ImageFactory.create()
            )
        }
        self.model = self.factory.create(**self.defaults)

        self.active_contributors = CollectContributorFactory.create_batch(
            4, activity=self.model
        )
        self.withdrawn_contributors = CollectContributorFactory.create_batch(
            4, activity=self.model, status='withdrawn'
        )

        self.url = reverse('collect-activity-detail', args=(self.model.pk, ))

        self.fields = ['initiative', 'start', 'end', 'title', 'description', 'collect_type']

    def test_get(self):
        self.perform_get(user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)

        self.assertIncluded('initiative')
        self.assertIncluded('owner')
        self.assertIncluded('owner.avatar')

        self.assertAttribute('start')
        self.assertAttribute('end')

        self.assertPermission('PUT', True)
        self.assertPermission('GET', True)
        self.assertPermission('PATCH', True)

        self.assertTransition('publish')
        self.assertTransition('delete')
        contributors = self.loadLinkedRelated('contributors')
        self.assertObjectList(
            contributors,
            (self.active_contributors + self.withdrawn_contributors).reverse()
        )

    def test_get_calendar_links(self):
        self.perform_get(user=self.model.owner)

        links = self.response.json()['data']['attributes']['links']

        self.assertTrue(
            links['ical'].startswith(
                reverse('collect-ical', args=(self.model.pk, ))
            )
        )
        self.url = links['ical']
        self.perform_get(user=self.model.owner)
        self.assertStatus(200)

    def test_get_with_result(self):
        self.model.realized = 100
        self.model.save()

        self.perform_get(user=self.user)

        self.assertStatus(status.HTTP_200_OK)
        self.assertAttribute('realized', 100)
        self.assertEqual(
            self.response.json()['data']['relationships']['contributors']['links']['active']['meta']['count'],
            4
        )

    def test_get_with_contributor(self):
        contributor = CollectContributorFactory.create(activity=self.model, user=self.user)
        self.perform_get(user=self.user)

        self.assertStatus(status.HTTP_200_OK)

        self.assertIncluded('initiative')
        self.assertIncluded('owner')
        self.assertIncluded('my-contributor', contributor)

        self.assertPermission('PUT', False)
        self.assertPermission('GET', True)
        self.assertPermission('PATCH', False)
        contributors = self.loadLinkedRelated('contributors')
        self.assertObjectList(
            contributors,
            (self.active_contributors + [contributor]).reverse()
        )
        links = self.response.data['links']

        self.assertTrue(f'/api/collect/ical/{self.model.id}' in links['ical'])
        start = self.model.start.strftime('%Y%m%d')
        end = self.model.end + timedelta(days=1)
        end = end.strftime('%Y%m%d')
        self.assertTrue(f'dates={start}%2F{end}' in links['google'])

    def test_get_anonymous(self):
        self.perform_get()

        self.assertStatus(status.HTTP_200_OK)

        self.assertIncluded('initiative')
        self.assertIncluded('owner')

        self.assertPermission('PUT', False)
        self.assertPermission('GET', True)
        self.assertPermission('PATCH', False)
        contributors = self.loadLinkedRelated('contributors')
        self.assertObjectList(
            contributors,
            self.active_contributors.reverse()
        )

    def test_get_closed_site(self):
        with self.closed_site():
            self.perform_get()

        self.assertStatus(status.HTTP_401_UNAUTHORIZED)

    def test_put(self):
        new_description = 'Test description'
        self.perform_update({'description': new_description}, user=self.model.owner)

        self.assertStatus(status.HTTP_200_OK)

        self.assertAttribute('description', new_description)

    def test_put_initiative_owner(self):
        new_description = 'Test description'
        self.perform_update({'description': new_description}, user=self.model.initiative.owner)

        self.assertStatus(status.HTTP_200_OK)

        self.assertAttribute('description', new_description)

    def test_put_initiative_activity_manager(self):
        new_description = 'Test description'
        self.perform_update(
            {'description': new_description},
            user=self.model.initiative.activity_managers.first()
        )

        self.assertStatus(status.HTTP_200_OK)

        self.assertAttribute('description', new_description)

    def test_other_user(self):
        new_description = 'Test description'
        self.perform_update({'description': new_description}, user=self.user)

        self.assertStatus(status.HTTP_403_FORBIDDEN)

    def test_no_user(self):
        new_description = 'Test description'
        self.perform_update({'description': new_description})

        self.assertStatus(status.HTTP_401_UNAUTHORIZED)

    def test_get_remote_contributor_count(self):
        for _ in range(2):
            CollectContributorFactory.create(
                activity=self.model, status='accepted', user=None,
                remote_user=RemoteMemberFactory.create()
            )
        for contributor_status in ('new', 'failed'):
            CollectContributorFactory.create(
                activity=self.model, status=contributor_status, user=None,
                remote_user=RemoteMemberFactory.create()
            )

        self.perform_get(user=self.model.owner)
        self.assertStatus(status.HTTP_200_OK)
        self.assertMeta('remote-contributor-count', 2)

    def test_get_remote_contributor_count_no_remote_users(self):
        self.perform_get(user=self.model.owner)
        self.assertStatus(status.HTTP_200_OK)
        self.assertMeta('remote-contributor-count', 0)


class CollectActivityTransitionListViewAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()

        self.url = reverse('collect-activity-transition-list')
        self.serializer = CollectActivityTransitionSerializer

        self.activity = CollectActivityFactory.create(
            initiative=InitiativeFactory.create(status='approved'),
            start=date.today() + timedelta(days=10),
            end=date.today() + timedelta(days=20),
        )

        self.defaults = {
            'resource': self.activity,
            'transition': 'publish',
        }

        self.fields = ['resource', 'transition', ]

    def test_submit(self):
        self.perform_create(user=self.activity.owner)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertIncluded('resource', self.activity)

        self.activity.refresh_from_db()
        self.assertEqual(self.defaults['resource'].status, 'open')

    def test_submit_other_user(self):
        self.perform_create(user=self.user)
        self.assertStatus(status.HTTP_400_BAD_REQUEST)

        self.activity.refresh_from_db()
        self.assertEqual(self.defaults['resource'].status, 'draft')

    def test_submit_no_user(self):
        self.perform_create()
        self.assertStatus(status.HTTP_400_BAD_REQUEST)

        self.activity.refresh_from_db()
        self.assertEqual(self.defaults['resource'].status, 'draft')


class RelatedCollectActivityContributorViewAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()

        self.serializer = CollectContributorSerializer
        self.factory = CollectContributorFactory

        self.activity = CollectActivityFactory.create(
            initiative=InitiativeFactory.create(status='approved'),
            status='open',
            start=date.today() + timedelta(days=10),
            end=date.today() + timedelta(days=20),
        )

        CollectContributorFactory.create_batch(5, activity=self.activity)
        CollectContributorFactory.create_batch(5, activity=self.activity, status='withdrawn')

        self.url = reverse('related-collect-contributors', args=(self.activity.pk, ))

    def test_get(self):
        self.perform_get(user=self.activity.owner)
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(10)

        self.assertTrue(
            all(
                contributor['attributes']['status'] in ('accepted', 'withdrawn')
                for contributor in self.response.json()['data']
            )
        )

        for member in self.get_included('user'):
            self.assertIsNotNone(member['attributes']['last-name'])

    def test_get_hide_first_name(self):
        MemberPlatformSettings.objects.update_or_create(display_member_names='first_name')

        self.perform_get(user=self.activity.owner)
        self.assertStatus(status.HTTP_200_OK)

        for member in self.get_included('user'):
            self.assertIsNotNone(member['attributes']['last-name'])

    def test_get_user(self):
        self.perform_get(user=self.user)
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(5)

        self.assertTrue(
            all(
                contributor['attributes']['status'] == 'accepted'
                for contributor in self.response.json()['data']
            )
        )

    def test_get_user_hide_first_name(self):
        MemberPlatformSettings.objects.update_or_create(display_member_names='first_name')

        self.perform_get(user=self.user)
        self.assertStatus(status.HTTP_200_OK)

        for member in self.get_included('user'):
            self.assertIsNone(member['attributes']['last-name'])

    def test_get_user_succeeded(self):
        self.activity.start = date.today() - timedelta(days=10)
        self.activity.end = date.today() - timedelta(days=5)
        self.activity.save()

        self.perform_get(user=self.user)
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(5)

        self.assertTrue(
            all(
                contributor['attributes']['status'] == 'succeeded'
                for contributor in self.response.json()['data']
            )
        )

    def test_get_anonymous(self):
        self.perform_get()
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(5)

        self.assertTrue(
            all(
                contributor['attributes']['status'] == 'accepted'
                for contributor in self.response.json()['data']
            )
        )

    def test_get_anonymous_hide_first_name(self):
        MemberPlatformSettings.objects.update_or_create(display_member_names='first_name')

        self.perform_get()
        self.assertStatus(status.HTTP_200_OK)

        for member in self.get_included('user'):
            self.assertIsNone(member['attributes']['last-name'])

    def test_get_closed_site(self):
        with self.closed_site():
            self.perform_get()
            self.assertStatus(status.HTTP_401_UNAUTHORIZED)

    def create_remote_contributors(self):
        return [
            CollectContributorFactory.create(
                activity=self.activity,
                status='accepted',
                user=None,
                remote_user=RemoteMemberFactory.create()
            )
            for _ in range(2)
        ]

    def assertRemoteContributors(self, remote_contributors, included):
        ids = [item['id'] for item in self.response.json()['data']]
        for contributor in remote_contributors:
            self.assertEqual(str(contributor.pk) in ids, included)

    def test_get_user_remote_user(self):
        remote_contributors = self.create_remote_contributors()
        self.perform_get(user=self.user, query={'page[size]': 20})
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(5)
        self.assertRemoteContributors(remote_contributors, False)

    def test_get_anonymous_remote_user(self):
        remote_contributors = self.create_remote_contributors()
        self.perform_get(query={'page[size]': 20})
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(5)
        self.assertRemoteContributors(remote_contributors, False)

    def test_get_owner_remote_user(self):
        remote_contributors = self.create_remote_contributors()
        self.perform_get(user=self.activity.owner, query={'page[size]': 20})
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(12)
        self.assertRemoteContributors(remote_contributors, True)

    def test_get_activity_manager_remote_user(self):
        remote_contributors = self.create_remote_contributors()
        manager = BlueBottleUserFactory.create()
        self.activity.initiative.activity_manager = manager
        self.activity.initiative.save()

        self.perform_get(user=manager, query={'page[size]': 20})
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(12)
        self.assertRemoteContributors(remote_contributors, True)

    def test_get_staff_remote_user(self):
        remote_contributors = self.create_remote_contributors()
        self.perform_get(user=BlueBottleUserFactory.create(is_staff=True), query={'page[size]': 20})
        self.assertStatus(status.HTTP_200_OK)

        self.assertTotal(12)
        self.assertRemoteContributors(remote_contributors, True)


class CollectActivityContributorListViewAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()

        self.url = reverse('collect-contributor-list')
        self.serializer = CollectContributorSerializer
        self.factory = CollectContributorFactory

        self.activity = CollectActivityFactory.create(
            initiative=InitiativeFactory.create(status='approved'),
            status='open',
            start=date.today() + timedelta(days=10),
            end=date.today() + timedelta(days=20),
        )

        self.defaults = {
            'activity': self.activity
        }

        self.fields = ['activity']

    def test_create(self):
        self.perform_create(user=self.user)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertIncluded('activity')
        self.assertIncluded('user')

        self.assertPermission('PUT', True)
        self.assertPermission('GET', True)
        self.assertPermission('PATCH', True)

        self.assertTransition('withdraw')

    def test_create_anonymous(self):
        self.perform_create()
        self.assertStatus(status.HTTP_401_UNAUTHORIZED)

    def test_list_closed_anonymous(self):
        self.factory.create(**self.defaults)
        MemberPlatformSettings.objects.update(closed=True)

        self.perform_get()
        self.assertStatus(status.HTTP_401_UNAUTHORIZED)

    def test_list_closed_user(self):
        self.factory.create(**self.defaults)
        MemberPlatformSettings.objects.update(closed=True)

        self.perform_get(user=self.user)
        self.assertStatus(status.HTTP_200_OK)


class CollectActivityContributorTranistionListViewAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()

        self.url = reverse('collect-contributor-transition-list')
        self.serializer = CollectContributorTransitionSerializer

        self.contributor = CollectContributorFactory.create(
            activity=CollectActivityFactory.create(
                initiative=InitiativeFactory.create(status='approved'),
                start=date.today() - timedelta(days=10),
                end=date.today() + timedelta(days=20),
            )
        )

        self.defaults = {
            'resource': self.contributor,
            'transition': 'withdraw',
        }

        self.fields = ['resource', 'transition', ]

    def test_create(self):
        self.perform_create(user=self.contributor.user)
        self.assertStatus(status.HTTP_201_CREATED)
        self.assertIncluded('resource', self.contributor)

        self.contributor.refresh_from_db()
        self.assertEqual(self.contributor.status, 'withdrawn')

    def test_create_other_user(self):
        self.perform_create(user=self.user)
        self.assertStatus(status.HTTP_400_BAD_REQUEST)

        self.contributor.refresh_from_db()
        self.assertEqual(self.contributor.status, 'succeeded')

    def test_create_no_user(self):
        self.perform_create()
        self.assertStatus(status.HTTP_400_BAD_REQUEST)

        self.contributor.refresh_from_db()
        self.assertEqual(self.contributor.status, 'succeeded')


class ContributorExportViewAPITestCase(APITestCase):
    def setUp(self):
        super().setUp()

        initiative_settings = InitiativePlatformSettings.load()
        initiative_settings.enable_participant_exports = True
        initiative_settings.save()

        self.activity = CollectActivityFactory.create(
            start=date.today() - timedelta(days=10),
            end=date.today() + timedelta(days=20),
        )

        self.contributors = CollectContributorFactory.create_batch(
            5, activity=self.activity
        )
        self.url = reverse('collect-activity-detail', args=(self.activity.pk, ))

    @property
    def export_url(self):
        if self.response and self.response.json()['data']['attributes']['contributors-export-url']:
            return self.response.json()['data']['attributes']['contributors-export-url']['url']

    def test_get_owner(self):
        self.perform_get(user=self.activity.owner)
        self.assertStatus(status.HTTP_200_OK)
        self.assertTrue(self.export_url)
        response = self.client.get(self.export_url)
        sheet = load_workbook(filename=io.BytesIO(response.content)).get_active_sheet()
        rows = list(sheet.values)
        self.assertEqual(
            rows[0], ('Email', 'Name', 'Registration Date', 'Status')
        )

    def test_get_owner_incorrect_hash(self):
        self.perform_get(user=self.activity.owner)
        self.assertStatus(status.HTTP_200_OK)
        response = self.client.get(self.export_url + 'test')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_get_contributor(self):
        self.perform_get(user=self.contributors[0].user)
        self.assertIsNone(self.export_url)

    def test_get_other_user(self):
        self.perform_get(user=self.user)
        self.assertIsNone(self.export_url)

    def test_get_no_user(self):
        self.perform_get()
        self.assertIsNone(self.export_url)


class CollectTypeListViewAPITestCase(APITestCase):
    serializer = CollectTypeSerializer
    factory = CollectTypeFactory
    fields = ['name', 'unit', 'unit_plural']

    defaults = {}

    def setUp(self):
        super().setUp()
        CollectType.objects.all().delete()
        self.enabled = self.factory.create_batch(4)
        self.disabled = self.factory.create_batch(4, disabled=True)
        self.url = reverse('collect-type-list')

    def test_get(self):
        self.perform_get()
        self.assertStatus(status.HTTP_200_OK)
        self.assertTotal(4)
        self.assertAttribute('name')
        self.assertAttribute('unit')
        self.assertAttribute('unit-plural')

    def test_get_closed(self):
        with self.closed_site():
            self.perform_get()
            self.assertStatus(status.HTTP_401_UNAUTHORIZED)

    def test_get_closed_user(self):
        with self.closed_site():
            self.perform_get(user=self.user)
            self.assertStatus(status.HTTP_200_OK)

    def test_post(self):
        self.perform_create()
        self.assertStatus(status.HTTP_405_METHOD_NOT_ALLOWED)
