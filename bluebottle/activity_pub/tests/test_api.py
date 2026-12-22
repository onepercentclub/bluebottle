import json
from datetime import datetime, timezone
from decimal import Decimal

from django.urls import reverse
from rest_framework import status

from bluebottle.cms.models import SitePlatformSettings
from bluebottle.activity_pub.adapters import adapter
from bluebottle.activity_pub.models import (
    Accept,
    Follow,
    ImpactMeasurement,
    Organization as ActivityPubOrganization,
    Recipient,
    Valuation,
)
from bluebottle.activity_pub.tests.factories import (
    OrganizationFactory, PersonFactory, DoGoodEventFactory
)
from bluebottle.activity_pub.tests.mock_server import MockActivityPubServer
from bluebottle.activity_pub.serializers import ActivityPubSerializer
from bluebottle.activity_pub.renderers import JSONLDRenderer
from bluebottle.members.models import MemberPlatformSettings
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.factory_models.organizations import (
    OrganizationFactory as BluebottleOrganizationFactory
)
from bluebottle.test.utils import JSONAPITestClient, BluebottleTestCase


class APITestMixin:
    renderer = JSONLDRenderer()

    def setUp(self):
        super().setUp()

        site_settings = SitePlatformSettings.load()
        site_settings.share_activities = ['supplier', 'consumer']
        site_settings.save()

        self.json_api_client = JSONAPITestClient()

        self.model = self.factory.create(iri=None)

    def test_get(self):
        response = self.client.get(self.model.pub_url)
        self.assertEqual(response.status_code, 200)

        self.assertEqual(
            response.content,
            self.renderer.render(
                ActivityPubSerializer().to_representation(self.model),
            )
        )

    def test_get_deleted(self):
        url = self.model.pub_url
        self.model.delete()

        response = self.client.get(url)
        self.assertEqual(response.status_code, 410)

        self.assertEqual(
            response.json(),
            {
                '@context': [
                    'https://www.w3.org/ns/activitystreams',
                    'https://w3id.org/security/v1',
                    'https://goodup.com/json-ld'
                ],
                'formerType': 'Person',
                'id': url,
                'type': 'Tombstone'
            }
        )

    def test_get_moved(self):
        url = self.model.pub_url
        self.model.delete(also_known_as='http://example.com')
        response = self.client.get(url)
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response.url, 'http://example.com')


class OrganizationAPITestCase(APITestMixin, BluebottleTestCase):
    factory = OrganizationFactory


class PersonAPITestCase(APITestMixin, BluebottleTestCase):
    factory = PersonFactory


class DoGoodEventAPITestCase(APITestMixin, BluebottleTestCase):
    factory = DoGoodEventFactory


class FollowingListTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.client = JSONAPITestClient()

        self.server = MockActivityPubServer()
        self.server.start()

        self.owner = BlueBottleUserFactory.create()
        self.organization = BluebottleOrganizationFactory.create(owner=self.owner)

        self.url = reverse('activity-pub:organization-following-list', args=(self.organization.pk, ))

    def tearDown(self):
        self.server.stop()
        super().tearDown()

    def post(self, user=None, url=None):
        data = {
            'data': {
                'type': 'activity-pub/follows',
                'attributes': {'url': url or self.server.organization['url']},
            }
        }
        return self.client.post(self.url, json.dumps(data), user=user)

    def test_create_owner(self):
        response = self.post(self.owner)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())

        follow = Follow.objects.get()
        self.assertEqual(follow.actor.get_real_instance(), self.organization.activity_pub_model)
        self.assertEqual(follow.object.iri, self.server.organization_iri)

        data = response.json()['data']
        self.assertEqual(data['type'], 'activity-pub/follows')
        self.assertEqual(data['id'], str(follow.pk))
        self.assertNotIn('url', data['attributes'])
        self.assertFalse(data['attributes']['accepted'])
        self.assertEqual(
            data['relationships']['actor']['data'],
            {'type': 'organizations', 'id': str(self.organization.pk)}
        )
        self.assertEqual(
            data['relationships']['object']['data'],
            {'type': 'organizations', 'id': str(follow.object.get_real_instance().adopted.pk)}
        )

    def test_create_staff(self):
        response = self.post(BlueBottleUserFactory.create(is_staff=True))

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())
        self.assertEqual(Follow.objects.count(), 1)

    def test_create_other_user(self):
        response = self.post(BlueBottleUserFactory.create())

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(Follow.objects.count(), 0)
        self.assertEqual(self.server.requests, [])

    def test_create_anonymous(self):
        response = self.post()

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(Follow.objects.count(), 0)
        self.assertEqual(self.server.requests, [])

    def test_create_unknown_organization(self):
        self.url = reverse('activity-pub:organization-following-list', args=(self.organization.pk + 1000, ))

        response = self.post(self.owner)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_create_adopted_organization(self):
        remote = adapter.discover(
            self.server.organization['url'], actor=adapter.sync(self.organization)
        )
        self.organization = remote.get_real_instance().adopted
        self.url = reverse('activity-pub:organization-following-list', args=(self.organization.pk, ))

        response = self.post(BlueBottleUserFactory.create(is_staff=True))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Follow.objects.count(), 0)

    def test_create_unknown_url(self):
        response = self.post(self.owner, url=f'{self.server.base_url}/en/organizations/unknown')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('url', json.dumps(response.json()['errors']))
        self.assertEqual(Follow.objects.count(), 0)

    def test_create_twice(self):
        self.assertEqual(self.post(self.owner).status_code, status.HTTP_201_CREATED)

        response = self.post(self.owner)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Follow.objects.count(), 1)

    def test_create_missing_url(self):
        data = {'data': {'type': 'activity-pub/follows', 'attributes': {}}}

        response = self.client.post(self.url, json.dumps(data), user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Follow.objects.count(), 0)

    def create_follows(self):
        actor = adapter.sync(self.organization)
        other = ActivityPubOrganization.objects.create(
            iri='https://example.com/organizations/1', name='Other organisation'
        )
        following = Follow.objects.create(actor=actor, object=other)
        follower = Follow.objects.create(
            iri='https://example.com/follows/1', actor=other, object=actor
        )

        # A follow between other organizations is not listed
        Follow.objects.create(
            actor=adapter.sync(BluebottleOrganizationFactory.create()), object=other
        )
        return following, follower

    def test_list_owner(self):
        following, follower = self.create_follows()

        response = self.client.get(self.url, user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        # Follows where the organization is the object are not listed
        self.assertEqual(
            [(resource['type'], resource['id']) for resource in data['data']],
            [('activity-pub/follows', str(following.pk))]
        )
        self.assertEqual(
            {(resource['type'], resource['id']) for resource in data['included']},
            {
                ('organizations', str(self.organization.pk)),
                ('organizations', str(following.object.get_real_instance().adopted.pk)),
            }
        )

    def test_list_staff(self):
        self.create_follows()

        response = self.client.get(self.url, user=BlueBottleUserFactory.create(is_staff=True))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.json()['data']), 1)

    def test_list_adopted_organization(self):
        following, follower = self.create_follows()
        adopted = following.object.get_real_instance().adopted
        self.url = reverse('activity-pub:organization-following-list', args=(adopted.pk, ))

        response = self.client.get(self.url, user=BlueBottleUserFactory.create(is_staff=True))

        # The follows sent by the remote organization it was adopted from
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [resource['id'] for resource in response.json()['data']],
            [str(follower.pk)]
        )

    def test_list_organization_without_actor(self):
        response = self.client.get(self.url, user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()['data'], [])

    def test_list_other_user(self):
        self.create_follows()

        response = self.client.get(self.url, user=BlueBottleUserFactory.create())

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_list_anonymous(self):
        self.create_follows()

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class FollowerListTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.client = JSONAPITestClient()

        self.owner = BlueBottleUserFactory.create()
        self.organization = BluebottleOrganizationFactory.create(owner=self.owner)
        actor = adapter.sync(self.organization)

        self.other = ActivityPubOrganization.objects.create(
            iri='https://example.com/organizations/1', name='Other organisation'
        )
        self.following = Follow.objects.create(actor=actor, object=self.other)
        self.follower = Follow.objects.create(
            iri='https://example.com/follows/1', actor=self.other, object=actor
        )

        # A follow of another organization is not listed
        Follow.objects.create(
            iri='https://example.com/follows/2',
            actor=self.other,
            object=adapter.sync(BluebottleOrganizationFactory.create()),
        )

        self.url = reverse('activity-pub:organization-follower-list', args=(self.organization.pk, ))

    def test_list_owner(self):
        response = self.client.get(self.url, user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        # Follows where the organization is the actor are not listed
        self.assertEqual(
            [(resource['type'], resource['id']) for resource in data['data']],
            [('activity-pub/follows', str(self.follower.pk))]
        )
        self.assertEqual(
            {(resource['type'], resource['id']) for resource in data['included']},
            {
                ('organizations', str(self.organization.pk)),
                ('organizations', str(self.other.adopted.pk)),
            }
        )

    def test_list_staff(self):
        response = self.client.get(self.url, user=BlueBottleUserFactory.create(is_staff=True))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.json()['data']), 1)

    def test_list_adopted_organization(self):
        self.url = reverse('activity-pub:organization-follower-list', args=(self.other.adopted.pk, ))

        response = self.client.get(self.url, user=BlueBottleUserFactory.create(is_staff=True))

        # The follows of the remote organization it was adopted from
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [resource['id'] for resource in response.json()['data']],
            [str(self.following.pk)]
        )

    def test_list_organization_without_followers(self):
        organization = BluebottleOrganizationFactory.create(owner=self.owner)
        self.url = reverse('activity-pub:organization-follower-list', args=(organization.pk, ))

        response = self.client.get(self.url, user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()['data'], [])

    def test_list_unknown_organization(self):
        self.url = reverse(
            'activity-pub:organization-follower-list', args=(self.organization.pk + 1000, )
        )

        response = self.client.get(self.url, user=BlueBottleUserFactory.create(is_staff=True))

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_list_other_user(self):
        response = self.client.get(self.url, user=BlueBottleUserFactory.create())

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_list_anonymous(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_create_not_allowed(self):
        data = {
            'data': {
                'type': 'activity-pub/follows',
                'attributes': {'url': 'https://example.com/en/organizations/1'},
            }
        }

        response = self.client.post(self.url, json.dumps(data), user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
        self.assertEqual(Follow.objects.count(), 3)


class AcceptFollowerTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.client = JSONAPITestClient()

        self.owner = BlueBottleUserFactory.create()
        self.organization = BluebottleOrganizationFactory.create(owner=self.owner)
        self.actor = adapter.sync(self.organization)

        self.other = ActivityPubOrganization.objects.create(
            iri='https://example.com/organizations/1', name='Other organisation'
        )
        self.follow = Follow.objects.create(
            iri='https://example.com/follows/1', actor=self.other, object=self.actor
        )

        self.url = reverse('activity-pub:organization-follower-accept', args=(self.organization.pk, ))

    def post(self, organization=None, user=None):
        organization = organization or self.other.adopted
        data = {
            'data': {
                'type': 'activity-pub/accepts',
                'relationships': {
                    'organization': {
                        'data': {'type': 'organizations', 'id': str(organization.pk)}
                    }
                },
            }
        }
        return self.client.post(self.url, json.dumps(data), user=user)

    def assert_organization_error(self, response):
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(
            [error['source']['pointer'] for error in response.json()['errors']],
            ['/data/relationships/organization']
        )

    def test_accept_owner(self):
        response = self.post(user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())

        accept = Accept.objects.get(object=self.follow)
        self.assertEqual(accept.actor, self.actor)
        self.assertTrue(accept.is_local)

        # The accept is sent to the organization that follows
        self.assertTrue(Recipient.objects.filter(activity=accept, actor=self.other).exists())

        data = response.json()
        self.assertEqual(data['data']['type'], 'activity-pub/accepts')
        self.assertEqual(data['data']['id'], str(accept.pk))
        self.assertEqual(
            data['data']['relationships'],
            {'organization': {'data': {'type': 'organizations', 'id': str(self.other.adopted.pk)}}}
        )
        self.assertEqual(
            [(resource['type'], resource['id']) for resource in data['included']],
            [('organizations', str(self.other.adopted.pk))]
        )

    def test_accept_staff(self):
        response = self.post(user=BlueBottleUserFactory.create(is_staff=True))

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.json())
        self.assertTrue(Accept.objects.filter(object=self.follow).exists())

    def test_accept_other_user(self):
        response = self.post(user=BlueBottleUserFactory.create())

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(Accept.objects.exists())

    def test_accept_anonymous(self):
        response = self.post()

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertFalse(Accept.objects.exists())

    def test_accept_twice(self):
        self.assertEqual(self.post(user=self.owner).status_code, status.HTTP_201_CREATED)

        response = self.post(user=self.owner)

        self.assert_organization_error(response)
        self.assertEqual(Accept.objects.count(), 1)

    def test_accept_organization_following_other_organization(self):
        third = ActivityPubOrganization.objects.create(
            iri='https://example.com/organizations/3', name='Third organisation'
        )
        Follow.objects.create(
            iri='https://example.com/follows/3',
            actor=third,
            object=adapter.sync(BluebottleOrganizationFactory.create()),
        )

        response = self.post(third.adopted, user=self.owner)

        self.assert_organization_error(response)
        self.assertFalse(Accept.objects.exists())

    def test_accept_adopted_organization(self):
        Follow.objects.create(actor=self.actor, object=self.other)
        self.url = reverse(
            'activity-pub:organization-follower-accept', args=(self.other.adopted.pk, )
        )

        response = self.post(self.organization, user=BlueBottleUserFactory.create(is_staff=True))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Accept.objects.exists())

    def test_accept_unknown_organization(self):
        response = self.client.post(
            self.url,
            json.dumps({
                'data': {
                    'type': 'activity-pub/accepts',
                    'relationships': {
                        'organization': {'data': {'type': 'organizations', 'id': '999999'}}
                    },
                }
            }),
            user=self.owner
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Accept.objects.exists())

    def test_accept_without_organization(self):
        response = self.client.post(
            self.url,
            json.dumps({'data': {'type': 'activity-pub/accepts'}}),
            user=self.owner
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(Accept.objects.exists())

    def test_get_not_allowed(self):
        response = self.client.get(self.url, user=self.owner)

        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)


class OrganizationImpactMeasurementListTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.client = JSONAPITestClient()

        self.organization = BluebottleOrganizationFactory.create()
        actor = adapter.sync(self.organization)

        self.older = ImpactMeasurement.objects.create(
            name='Q3 impact',
            published=datetime(2026, 9, 1, tzinfo=timezone.utc),
            attributed_to=actor,
        )
        self.newer = ImpactMeasurement.objects.create(
            name='Q4 impact',
            published=datetime(2026, 12, 1, tzinfo=timezone.utc),
            attributed_to=actor,
        )
        self.valuation = Valuation.objects.create(
            impact_measurement=self.newer,
            about='http://metadata.un.org/sdg/13',
            value=Decimal('1250.50'),
            currency='EUR',
        )

        # Measurements of other organizations are not listed
        ImpactMeasurement.objects.create(
            name='Other impact', attributed_to=adapter.sync(BluebottleOrganizationFactory.create())
        )

        self.url = reverse(
            'activity-pub:organization-impact-measurement-list', args=(self.organization.pk, )
        )

    def test_list(self):
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(
            [(resource['type'], resource['id']) for resource in data['data']],
            [
                ('activity-pub/impact-measurements', str(self.newer.pk)),
                ('activity-pub/impact-measurements', str(self.older.pk)),
            ]
        )
        self.assertEqual(data['data'][0]['attributes']['name'], 'Q4 impact')

        included = {(resource['type'], resource['id']): resource for resource in data['included']}
        valuation = included[('activity-pub/valuations', str(self.valuation.pk))]
        self.assertEqual(valuation['attributes']['value'], '1250.50')
        self.assertIn(('organizations', str(self.organization.pk)), included)

    def test_list_authenticated(self):
        response = self.client.get(self.url, user=BlueBottleUserFactory.create())

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.json()['data']), 2)

    def test_list_adopted_organization(self):
        remote = ActivityPubOrganization.objects.create(
            iri='https://example.com/organizations/1', name='Remote organisation'
        )
        measurement = ImpactMeasurement.objects.create(
            iri='https://example.com/impact-measurements/1',
            name='Remote impact',
            attributed_to=remote,
        )

        response = self.client.get(
            reverse('activity-pub:organization-impact-measurement-list', args=(remote.adopted.pk, ))
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [resource['id'] for resource in response.json()['data']],
            [str(measurement.pk)]
        )

    def test_list_organization_without_measurements(self):
        organization = BluebottleOrganizationFactory.create()

        response = self.client.get(
            reverse('activity-pub:organization-impact-measurement-list', args=(organization.pk, ))
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()['data'], [])

    def test_list_unknown_organization(self):
        response = self.client.get(
            reverse(
                'activity-pub:organization-impact-measurement-list',
                args=(self.organization.pk + 1000, )
            )
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_list_closed_platform_anonymous(self):
        MemberPlatformSettings.objects.update(closed=True)
        self.addCleanup(MemberPlatformSettings.objects.update, closed=False)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_list_closed_platform_authenticated(self):
        MemberPlatformSettings.objects.update(closed=True)
        self.addCleanup(MemberPlatformSettings.objects.update, closed=False)

        response = self.client.get(self.url, user=BlueBottleUserFactory.create())

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.json()['data']), 2)

    def test_only_get(self):
        user = BlueBottleUserFactory.create(is_staff=True)
        data = json.dumps({
            'data': {'type': 'activity-pub/impact-measurements', 'attributes': {'name': 'New'}}
        })

        for method in ('post', 'put', 'patch', 'delete'):
            response = getattr(self.client, method)(self.url, data, user=user)
            self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED, method)

        self.assertEqual(ImpactMeasurement.objects.count(), 3)
