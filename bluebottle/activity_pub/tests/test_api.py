from bluebottle.cms.models import SitePlatformSettings
from bluebottle.activity_pub.tests.factories import (
    OrganizationFactory, PersonFactory, DoGoodEventFactory
)
from bluebottle.activity_pub.models import ActivityPubModel, Tombstone
from bluebottle.activity_pub.serializers import ActivityPubSerializer
from bluebottle.activity_pub.renderers import JSONLDRenderer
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
                'formerType': self.model.__class__.__name__,
                'id': url,
                'type': 'Tombstone'
            }
        )

    def test_get_moved(self):
        url = self.model.pub_url
        pk = self.model.pk
        self.model.delete()
        tombstone = ActivityPubModel.objects.get(pk=pk)
        self.assertIsInstance(tombstone, Tombstone)
        tombstone.also_known_as = 'http://example.com'
        tombstone.save()
        response = self.client.get(url)
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response.url, 'http://example.com')


class OrganizationAPITestCase(APITestMixin, BluebottleTestCase):
    factory = OrganizationFactory


class PersonAPITestCase(APITestMixin, BluebottleTestCase):
    factory = PersonFactory


class DoGoodEventAPITestCase(APITestMixin, BluebottleTestCase):
    factory = DoGoodEventFactory
