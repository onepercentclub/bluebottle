import json
from io import BytesIO

import mock
from django.urls import reverse

from bluebottle.activity_pub.adapters import adapter
from bluebottle.activity_pub.models import (
    Accept, Follow, HandprintOrganization, Organization, OrganizationLink, PublicKey,
    Recipient, Reject, Service, Following,
)
from bluebottle.activity_pub.parsers import JSONLDParser
from bluebottle.activity_pub.serializers.base import ActivityPubSerializer
from bluebottle.activity_pub.tests.utils import SignedRequestFactory
from bluebottle.activity_pub.utils import get_platform_actor
from bluebottle.activity_pub.views import InboxView, JSONLDView
from bluebottle.cms.models import SitePlatformSettings
from bluebottle.organizations.models import Organization as BluebottleOrganization
from bluebottle.test.factory_models.organizations import OrganizationFactory as BluebottleOrganizationFactory
from bluebottle.test.utils import BluebottleTestCase, BluebottleAdminTestCase

SHP = 'http://shp.localhost:8099'
CONTEXT = ['https://www.w3.org/ns/activitystreams', 'https://w3id.org/security/v1', 'https://goodup.com/json-ld']
PLATFORM = f'{SHP}/ap/platform'
HANDPRINT_ORGANIZATION = f'{SHP}/ap/organizations/9d6b2c1e-0000-4000-8000-000000000001'
LINK = f'{SHP}/ap/organization-links/0f3e0000-0000-4000-8000-000000000002'


def service_document(public_key_pem):
    return {
        '@context': CONTEXT,
        'type': 'Service',
        'id': PLATFORM,
        'name': 'Social Handprint',
        'preferredUsername': 'socialhandprint',
        'inbox': f'{PLATFORM}/inbox',
        'outbox': f'{PLATFORM}/outbox',
        'publicKey': {
            'id': f'{PLATFORM}#main-key',
            'owner': PLATFORM,
            'publicKeyPem': public_key_pem,
        },
    }


def handprint_organization_document(**kwargs):
    return dict({
        'type': 'HandprintOrganization',
        'id': HANDPRINT_ORGANIZATION,
        'name': 'Stichting Voorbeeld',
        'summary': 'Description from the SHP organization',
        'url': 'https://voorbeeld.nl',
    }, **kwargs)


def create_link_document(organization_iri):
    return {
        '@context': CONTEXT,
        'type': 'Create',
        'id': f'{SHP}/ap/activities/00000000-0000-4000-8000-000000000003',
        'actor': PLATFORM,
        'object': {
            'type': 'OrganizationLink',
            'id': LINK,
            'organization': organization_iri,
            'handprintOrganization': handprint_organization_document(),
            'requestedBy': 'socialhandprint',
        },
    }


def update_handprint_organization_document(**kwargs):
    return {
        '@context': CONTEXT,
        'type': 'Update',
        'id': f'{SHP}/ap/activities/00000000-0000-4000-8000-000000000004',
        'actor': PLATFORM,
        'object': handprint_organization_document(**kwargs),
    }


def delete_link_document():
    return {
        '@context': CONTEXT,
        'type': 'Delete',
        'id': f'{SHP}/ap/activities/00000000-0000-4000-8000-000000000005',
        'actor': PLATFORM,
        'object': LINK,
    }


def parse(document):
    return JSONLDParser().parse(BytesIO(json.dumps(document).encode('utf-8')))


class SocialHandprintMixin:
    """Sets up this tenant as a GoodUp Connect platform that follows the Social Handprint platform."""

    def setUp(self):
        super().setUp()

        site_settings = SitePlatformSettings.load()
        site_settings.share_activities = ['supplier', 'consumer']
        site_settings.save()
        self.platform_actor = get_platform_actor()

        # Generate a key pair for the remote platform, so tests can sign requests as Social Handprint
        public_key = PublicKey.objects.create()
        public_key.iri = f'{PLATFORM}#main-key'
        public_key.save()

        self.service = self.receive(service_document(public_key.public_key_pem))
        self.follow = Follow.objects.create(actor=self.platform_actor, object=self.service)

        self.organization = BluebottleOrganizationFactory.create(name='Voor je buurt organisatie')
        self.organization_actor = adapter.sync(self.organization)

    def receive(self, document, auth=None):
        """Process a document the way the inbox task does."""
        serializer = ActivityPubSerializer(
            data=parse(document),
            context={'request': mock.Mock(auth=auth)}
        )
        serializer.is_valid(raise_exception=True)
        return serializer.save()

    def receive_link(self):
        self.receive(create_link_document(self.organization_actor.pub_url), auth=self.service)
        return OrganizationLink.objects.get(iri=LINK)


class ServiceActorTestCase(SocialHandprintMixin, BluebottleTestCase):
    def test_parse_service(self):
        self.assertIsInstance(self.service, Service)
        self.assertEqual(self.service.iri, PLATFORM)
        self.assertEqual(self.service.name, 'Social Handprint')
        self.assertEqual(self.service.preferred_username, 'socialhandprint')
        self.assertEqual(self.service.inbox.iri, f'{PLATFORM}/inbox')
        self.assertEqual(self.service.outbox.iri, f'{PLATFORM}/outbox')
        self.assertEqual(self.service.public_key.iri, f'{PLATFORM}#main-key')

    def test_service_is_not_adopted(self):
        organizations = BluebottleOrganization.objects.count()
        actors = Organization.objects.count()

        self.service.name = 'Social Handprint (renamed)'
        self.service.save()

        self.assertEqual(BluebottleOrganization.objects.count(), organizations)
        self.assertEqual(Organization.objects.count(), actors)
        self.assertFalse(Organization.objects.filter(iri=PLATFORM).exists())
        self.assertFalse(BluebottleOrganization.objects.filter(name__startswith='Social Handprint').exists())

    def test_follow_service(self):
        self.assertEqual(str(Following.objects.get(pk=self.follow.pk)), 'Social Handprint')
        self.assertTrue(
            Recipient.objects.filter(activity=self.follow, actor=self.service).exists()
        )

        data = ActivityPubSerializer().to_representation(self.follow)
        self.assertEqual(data['type'], 'Follow')
        self.assertEqual(data['object'], PLATFORM)
        self.assertEqual(data['actor'], self.platform_actor.pub_url)

    def test_receive_accept_of_follow(self):
        self.receive({
            '@context': CONTEXT,
            'type': 'Accept',
            'id': f'{SHP}/ap/activities/00000000-0000-4000-8000-000000000006',
            'actor': PLATFORM,
            'object': self.follow.pub_url,
        }, auth=self.service)

        accept = Accept.objects.get(object=self.follow)
        self.assertEqual(accept.actor.pk, self.service.pk)

    def test_signed_get_of_organization_actor(self):
        request = SignedRequestFactory(PLATFORM).get(path=self.organization_actor.pub_url.replace(
            'http://test.localhost', ''
        ))

        response = JSONLDView.as_view()(request, type='organization', pk=self.organization_actor.pk)
        response.render()

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['id'], self.organization_actor.pub_url)
        self.assertEqual(response.data['name'], 'Voor je buurt organisatie')


class OrganizationLinkInboundTestCase(SocialHandprintMixin, BluebottleTestCase):
    def test_create_link_through_inbox(self):
        inbox = self.platform_actor.inbox
        path = reverse('json-ld:inbox', args=(inbox.pk, ))
        body = json.dumps(create_link_document(self.organization_actor.pub_url))

        request = SignedRequestFactory(PLATFORM).post(
            path=path, data=body, content_type='application/ld+json'
        )
        response = InboxView.as_view()(request, pk=inbox.pk)

        self.assertEqual(response.status_code, 204)

        link = OrganizationLink.objects.get(iri=LINK)
        self.assertEqual(link.status, 'pending')
        self.assertEqual(link.organization.pk, self.organization_actor.pk)
        self.assertEqual(link.requested_by, 'socialhandprint')
        self.assertEqual(link.requester.pk, self.service.pk)
        self.assertEqual(link.handprint_organization.iri, HANDPRINT_ORGANIZATION)
        self.assertEqual(link.handprint_organization.name, 'Stichting Voorbeeld')
        self.assertEqual(link.handprint_organization.summary, 'Description from the SHP organization')
        self.assertEqual(link.handprint_organization.url, 'https://voorbeeld.nl')

    def test_create_link_twice_keeps_status(self):
        link = self.receive_link()
        link.accept()

        self.receive(create_link_document(self.organization_actor.pub_url), auth=self.service)

        self.assertEqual(OrganizationLink.objects.count(), 1)
        link.refresh_from_db()
        self.assertEqual(link.status, 'accepted')

    def test_create_link_remote_organization(self):
        remote = 'http://other.localhost/api/json-ld/organization/12'
        document = create_link_document(remote)

        # The link is not stored locally, so the field falls back to fetching it from Social Handprint
        with mock.patch(
            'bluebottle.activity_pub.serializers.relations.client.fetch',
            return_value=parse(document)['object']
        ):
            serializer = ActivityPubSerializer(
                data=parse(document), context={'request': mock.Mock(auth=self.service)}
            )
            self.assertFalse(serializer.is_valid())

        self.assertFalse(OrganizationLink.objects.exists())

    def test_create_link_non_organization_actor(self):
        document = create_link_document(self.platform_actor.inbox.pub_url)

        with mock.patch(
            'bluebottle.activity_pub.serializers.relations.client.fetch',
            return_value=parse(document)['object']
        ):
            serializer = ActivityPubSerializer(
                data=parse(document), context={'request': mock.Mock(auth=self.service)}
            )
            self.assertFalse(serializer.is_valid())

        self.assertFalse(OrganizationLink.objects.exists())

    def test_update_handprint_organization(self):
        link = self.receive_link()

        self.receive(update_handprint_organization_document(
            name='Stichting Voorbeeld 2', summary='New description', url='https://voorbeeld2.nl'
        ), auth=self.service)

        handprint_organization = HandprintOrganization.objects.get(iri=HANDPRINT_ORGANIZATION)
        self.assertEqual(handprint_organization.pk, link.handprint_organization.pk)
        self.assertEqual(handprint_organization.name, 'Stichting Voorbeeld 2')
        self.assertEqual(handprint_organization.summary, 'New description')
        self.assertEqual(handprint_organization.url, 'https://voorbeeld2.nl')
        self.assertEqual(HandprintOrganization.objects.count(), 1)

    def test_delete_link(self):
        link = self.receive_link()
        link.accept()

        self.receive(delete_link_document(), auth=self.service)

        link.refresh_from_db()
        self.assertEqual(link.status, 'revoked')

    def test_delete_link_by_other_actor(self):
        link = self.receive_link()
        other = Service.objects.create(iri='http://other.localhost/ap/platform', name='Other')

        document = delete_link_document()
        document['actor'] = other.iri
        self.receive(document, auth=other)

        link.refresh_from_db()
        self.assertEqual(link.status, 'pending')


class OrganizationLinkOutboundTestCase(SocialHandprintMixin, BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.link = self.receive_link()

    def publish(self, activity):
        recipient = Recipient.objects.get(activity=activity)
        self.assertEqual(recipient.actor.pk, self.service.pk)

        with mock.patch(
            'bluebottle.activity_pub.clients.JSONLDClient.execute', return_value=(None, None)
        ) as execute:
            recipient.publish()

        (method, url) = execute.call_args[0]
        return (method, url, json.loads(execute.call_args[1]['data']))

    def test_accept(self):
        accept = self.link.accept()

        self.link.refresh_from_db()
        self.assertEqual(self.link.status, 'accepted')
        self.assertIsInstance(accept, Accept)
        self.assertEqual(accept.actor.pk, self.platform_actor.pk)

        (method, url, data) = self.publish(accept)
        self.assertEqual(method, 'post')
        self.assertEqual(url, f'{PLATFORM}/inbox')
        self.assertEqual(data, {
            '@context': CONTEXT,
            'type': 'Accept',
            'id': accept.pub_url,
            'actor': self.platform_actor.pub_url,
            'object': LINK,
        })

    def test_reject(self):
        reject = self.link.reject()

        self.link.refresh_from_db()
        self.assertEqual(self.link.status, 'rejected')
        self.assertIsInstance(reject, Reject)

        (method, url, data) = self.publish(reject)
        self.assertEqual(url, f'{PLATFORM}/inbox')
        self.assertEqual(data, {
            '@context': CONTEXT,
            'type': 'Reject',
            'id': reject.pub_url,
            'actor': self.platform_actor.pub_url,
            'object': LINK,
        })

    def test_accept_twice(self):
        self.link.accept()

        with self.assertRaises(ValueError):
            self.link.accept()

        with self.assertRaises(ValueError):
            self.link.reject()

        self.assertEqual(Accept.objects.filter(object=self.link).count(), 1)
        self.assertFalse(Reject.objects.filter(object=self.link).exists())


class OrganizationLinkAdminTestCase(SocialHandprintMixin, BluebottleAdminTestCase):
    csrf_checks = False

    def setUp(self):
        super().setUp()
        self.link = self.receive_link()
        self.app.set_user(self.superuser)

    def test_change_view(self):
        url = reverse('admin:activity_pub_organizationlink_change', args=(self.link.pk, ))
        page = self.app.get(url)

        self.assertContains(page, 'Stichting Voorbeeld')
        self.assertContains(page, 'Description from the SHP organization')
        self.assertContains(page, 'https://voorbeeld.nl')
        self.assertContains(page, reverse('admin:activity_pub_organizationlink_accept', args=(self.link.pk, )))

    def test_accept_button(self):
        url = reverse('admin:activity_pub_organizationlink_accept', args=(self.link.pk, ))
        self.app.get(url).follow()

        self.link.refresh_from_db()
        self.assertEqual(self.link.status, 'accepted')
        self.assertTrue(Recipient.objects.filter(
            activity__in=Accept.objects.filter(object=self.link), actor=self.service
        ).exists())

    def test_reject_button(self):
        url = reverse('admin:activity_pub_organizationlink_reject', args=(self.link.pk, ))
        self.app.get(url).follow()

        self.link.refresh_from_db()
        self.assertEqual(self.link.status, 'rejected')
        self.assertTrue(Reject.objects.filter(object=self.link).exists())

    def test_accept_action(self):
        page = self.app.get(reverse('admin:activity_pub_organizationlink_changelist'))
        form = page.forms['changelist-form']
        form['action'] = 'accept_organization_links'
        form['_selected_action'] = [self.link.pk]
        form.submit()

        self.link.refresh_from_db()
        self.assertEqual(self.link.status, 'accepted')

    def test_staff_cannot_accept(self):
        url = reverse('admin:activity_pub_organizationlink_accept', args=(self.link.pk, ))
        self.app.get(url, user=self.staff_member, status=403)

        self.link.refresh_from_db()
        self.assertEqual(self.link.status, 'pending')

    def test_following_admin_with_service(self):
        page = self.app.get(reverse('admin:activity_pub_following_changelist'))
        self.assertContains(page, 'Social Handprint')

        page = self.app.get(reverse('admin:activity_pub_following_change', args=(self.follow.pk, )))
        self.assertContains(page, 'Social Handprint')

    def test_organization_admin_shows_link(self):
        self.link.accept()
        page = self.app.get(reverse('admin:organizations_organization_change', args=(self.organization.pk, )))

        self.assertContains(page, 'Stichting Voorbeeld')
        self.assertContains(page, 'https://voorbeeld.nl')

    def test_organization_admin_without_link(self):
        other = BluebottleOrganizationFactory.create()
        page = self.app.get(reverse('admin:organizations_organization_change', args=(other.pk, )))

        self.assertNotContains(page, 'Stichting Voorbeeld')
