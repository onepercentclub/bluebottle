from decimal import Decimal

from bluebottle.activity_pub.adapters import adapter
from bluebottle.activity_pub.models import Accept, Create, Follow, ImpactMeasurement
from bluebottle.activity_pub.tasks import publish_to_recipient
from bluebottle.activity_pub.tests.mock_server import MockActivityPubServer
from bluebottle.test.factory_models.organizations import OrganizationFactory
from bluebottle.test.utils import BluebottleTestCase


class OrganizationFollowMockServerTestCase(BluebottleTestCase):
    """
    A local organisation follows the organisation on a mock (non-Bluebottle)
    ActivityPub server.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.delay_on_commit = publish_to_recipient.delay_on_commit
        publish_to_recipient.delay_on_commit = publish_to_recipient.delay

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        publish_to_recipient.delay_on_commit = cls.delay_on_commit

    def setUp(self):
        super().setUp()

        self.server = MockActivityPubServer()
        self.server.start()

        self.follower = OrganizationFactory.create(name='Following organisation', owner=None)
        adapter.sync(self.follower)
        self.follower.refresh_from_db()

    def tearDown(self):
        self.server.stop()
        super().tearDown()

    def follow(self):
        follow = Follow(actor=self.follower.activity_pub_model)
        follow.follow(self.server.organization['url'])
        follow.save()
        return follow

    def test_follow(self):
        follow = self.follow()

        follow.refresh_from_db()
        self.assertEqual(follow.actor.get_real_instance(), self.follower.activity_pub_model)
        self.assertEqual(follow.object.iri, self.server.organization_iri)
        self.assertEqual(follow.object.get_real_instance().adopted.name, self.server.organization['name'])

    def test_accept(self):
        follow = self.follow()

        # The mock server received the follow, and accepts it
        [received] = self.server.inbox
        self.assertEqual(received['id'], follow.pub_url)
        accept = self.server.accept(received)

        saved = Accept.objects.get(object=follow)
        self.assertEqual(saved.iri, accept['id'])
        self.assertFalse(saved.is_local)
        self.assertEqual(saved.actor.iri, self.server.organization_iri)
        self.assertEqual(saved.actor.get_real_instance(), follow.object.get_real_instance())

    def test_impact_measurement(self):
        follow = self.follow()
        [received] = self.server.inbox
        self.server.accept(received)

        impact_measurement = self.server.impact_measurement(
            name='Q4 2026 impact',
            published='2026-12-18T10:00:00+00:00',
            observations=[
                ('http://metadata.un.org/sdg/15', 1200.0, 'EUR'),
                ('http://metadata.un.org/sdg/13', 350.5, 'EUR'),
                ('http://metadata.un.org/sdg/6', 2500.0, 'EUR'),
            ]
        )
        create = self.server.create(received, impact_measurement)

        saved = Create.objects.get(iri=create['id'])
        self.assertEqual(saved.actor.get_real_instance(), follow.object.get_real_instance())

        measurement = saved.object.get_real_instance()
        self.assertIsInstance(measurement, ImpactMeasurement)
        self.assertEqual(measurement.iri, impact_measurement['id'])
        self.assertEqual(measurement.name, 'Q4 2026 impact')
        self.assertEqual(measurement.published.isoformat(), '2026-12-18T10:00:00+00:00')
        self.assertEqual(measurement.attributed_to.iri, self.server.organization_iri)

        self.assertEqual(
            [
                (observation.iri, observation.measured_property, observation.value, observation.currency)
                for observation in measurement.items.order_by('pk')
            ],
            [
                (item['id'], item['measuredProperty'], Decimal(str(item['value'])), item['currency'])
                for item in impact_measurement['items']
            ]
        )
