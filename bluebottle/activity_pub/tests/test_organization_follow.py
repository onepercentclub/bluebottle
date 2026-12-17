import httmock

from bluebottle.activity_pub.adapters import adapter
from bluebottle.activity_pub.models import Accept, Follow, Organization as ActivityPubOrganization
from bluebottle.activity_pub.tasks import publish_to_recipient
from bluebottle.activity_pub.tests.test_integration import (
    client_mock, image_mock, webfinger_mock
)
from bluebottle.clients.models import Client
from bluebottle.clients.utils import LocalTenant
from bluebottle.test.factory_models.organizations import OrganizationFactory
from bluebottle.test.utils import BluebottleTestCase


class OrganizationFollowTestCase(BluebottleTestCase):
    """
    Organisations (not just platforms) follow organisations on another platform.

    All requests between the two tenants go through the Django test client,
    using the client and webfinger mocks from the integration tests.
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

        client_mock.start()
        webfinger_mock.start()
        self._image_mock = httmock.HTTMock(image_mock)
        self._image_mock.__enter__()

        self.other_tenant = Client.objects.get(schema_name='test2')

        # The organisation that will be followed, on this tenant
        self.organization = OrganizationFactory.create(name='Followed organisation')
        self.actor = adapter.sync(self.organization)

    def tearDown(self):
        self._image_mock.__exit__(None, None, None)
        client_mock.stop()
        webfinger_mock.stop()
        super().tearDown()

    def follow(self):
        organization_url = self.organization.get_absolute_url()

        with LocalTenant(self.other_tenant):
            self.follower = OrganizationFactory.create(name='Following organisation')
            adapter.sync(self.follower)
            self.follower.refresh_from_db()

            follow = Follow(actor=self.follower.activity_pub_model)
            follow.follow(organization_url)
            follow.save()

        return Follow.objects.get(object=self.actor)

    def test_follow(self):
        follow = self.follow()

        # The follow request arrived for the organisation, not the platform
        self.assertEqual(follow.object, self.actor)
        self.assertIsInstance(follow.actor, ActivityPubOrganization)
        self.assertEqual(follow.actor.adopted.name, 'Following organisation')
        organization_iri = self.actor.pub_url

        with LocalTenant(self.other_tenant):
            sent = Follow.objects.get(actor=self.follower.activity_pub_model)
            self.assertEqual(sent.object.iri, organization_iri)
            self.assertEqual(sent.object.adopted.name, 'Followed organisation')

    def test_accept(self):
        follow = self.follow()

        Accept.objects.create(actor=self.actor, object=follow)

        actor_iri = self.actor.pub_url

        with LocalTenant(self.other_tenant):
            sent = Follow.objects.get(actor=self.follower.activity_pub_model)
            accept = Accept.objects.get(object=sent)
            self.assertEqual(accept.actor.iri, actor_iri)
