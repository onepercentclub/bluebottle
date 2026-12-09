import copy
import json
from datetime import datetime, timezone

from django.urls import reverse

from bluebottle.activity_pub.exceptions import ActivityNotStored
from bluebottle.activity_pub.models import (
    Handprint, HandprintOrganization, OrganizationLink, Service
)
from bluebottle.activity_pub.tests.test_organization_links import (
    CONTEXT, HANDPRINT_ORGANIZATION, LINK, PLATFORM, SHP, SocialHandprintMixin, delete_link_document, parse,
)
from bluebottle.activity_pub.tests.utils import SignedRequestFactory
from bluebottle.activity_pub.views import InboxView
from bluebottle.test.utils import BluebottleTestCase

HANDPRINT = f'{SHP}/ap/handprints/11110000-0000-4000-8000-000000000001'

SDG_IMPACT = [
    {
        'sdg': 3,
        'value': 39010,
        'indicators': [
            {
                'name': 'investering mentaal welzijn medewerkers', 'effect': 'gezonde werkomgeving',
                'amount': '2000', 'unit': 'euro', 'value': 1200,
            },
            {
                'name': 'beweging/sport gedurende de werkdag', 'effect': 'verbeterde gezondheid',
                'amount': '75', 'unit': 'uren', 'value': 800,
            },
            {
                'name': 'gezonde maaltijden', 'effect': 'verbeterde gezondheid',
                'choices': ['fruit', 'lunch'], 'checkmark': True,
            },
        ],
    },
]


def handprint_document(**kwargs):
    return dict({
        'type': 'Handprint',
        'id': HANDPRINT,
        'attributedTo': HANDPRINT_ORGANIZATION,
        'name': 'Social Handprint 2025',
        'year': 2025,
        'verifiedAt': '2026-10-02T09:00:00Z',
        'currency': 'EUR',
        'totalImpact': 184500,
        'sdgImpact': copy.deepcopy(SDG_IMPACT),
    }, **kwargs)


def create_handprint_document(actor=PLATFORM, **kwargs):
    return {
        '@context': CONTEXT,
        'type': 'Create',
        'id': f'{SHP}/ap/activities/22220000-0000-4000-8000-000000000001',
        'actor': actor,
        'object': handprint_document(**kwargs),
    }


def delete_handprint_document(actor=PLATFORM):
    return {
        '@context': CONTEXT,
        'type': 'Delete',
        'id': f'{SHP}/ap/activities/22220000-0000-4000-8000-000000000002',
        'actor': actor,
        'object': HANDPRINT,
    }


class HandprintMixin(SocialHandprintMixin):
    def receive_handprint(self, **kwargs):
        self.receive(create_handprint_document(**kwargs), auth=self.service)
        return Handprint.objects.get(iri=kwargs.get('id', HANDPRINT))


class HandprintCompactionTestCase(HandprintMixin, BluebottleTestCase):
    def test_round_trip(self):
        data = parse(create_handprint_document())['object']

        self.assertEqual(data['type'], 'Handprint')
        self.assertEqual(data['attributed_to'], HANDPRINT_ORGANIZATION)
        self.assertEqual(data['year'], 2025)
        self.assertEqual(data['total_impact'], 184500)
        self.assertEqual(data['verified_at'], '2026-10-02T09:00:00Z')
        self.assertEqual(data['sdg_impact'], SDG_IMPACT)

    def test_single_item_lists(self):
        sdg_impact = [{
            'sdg': 1, 'value': 10,
            'indicators': [{'name': 'a', 'choices': ['only'], 'value': 10}],
        }]
        data = parse(create_handprint_document(sdgImpact=sdg_impact))['object']

        self.assertEqual(data['sdg_impact'], sdg_impact)


class HandprintInboundTestCase(HandprintMixin, BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.link = self.receive_link()
        self.link.accept()

    def test_create(self):
        handprint = self.receive_handprint()

        self.assertEqual(handprint.handprint_organization, self.link.handprint_organization)
        self.assertEqual(handprint.name, 'Social Handprint 2025')
        self.assertEqual(handprint.year, 2025)
        self.assertEqual(handprint.verified_at, datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc))
        self.assertEqual(handprint.currency, 'EUR')
        self.assertEqual(handprint.total_impact, 184500)
        self.assertEqual(handprint.sdg_impact, SDG_IMPACT)

    def test_create_through_inbox(self):
        inbox = self.platform_actor.inbox
        request = SignedRequestFactory(PLATFORM).post(
            path=reverse('json-ld:inbox', args=(inbox.pk, )),
            data=json.dumps(create_handprint_document()),
            content_type='application/ld+json'
        )
        response = InboxView.as_view()(request, pk=inbox.pk)

        self.assertEqual(response.status_code, 204)
        self.assertEqual(Handprint.objects.get().iri, HANDPRINT)

    def test_create_known_id_updates(self):
        self.receive_handprint()
        handprint = self.receive_handprint(
            name='Social Handprint 2025 (herzien)', totalImpact=200000, verifiedAt='2026-11-01T10:00:00Z',
            sdgImpact=[{'sdg': 4, 'value': 200000, 'indicators': []}],
        )

        self.assertEqual(Handprint.objects.count(), 1)
        self.assertEqual(handprint.name, 'Social Handprint 2025 (herzien)')
        self.assertEqual(handprint.total_impact, 200000)
        self.assertEqual(handprint.verified_at, datetime(2026, 11, 1, 10, 0, tzinfo=timezone.utc))
        self.assertEqual(handprint.sdg_impact, [{'sdg': 4, 'value': 200000, 'indicators': []}])

    def test_delete(self):
        self.receive_handprint()

        with self.assertRaises(ActivityNotStored):
            self.receive(delete_handprint_document(), auth=self.service)

        self.assertFalse(Handprint.objects.exists())

    def test_delete_by_other_actor(self):
        self.receive_handprint()
        other = Service.objects.create(iri='http://other.localhost/ap/platform', name='Other')

        with self.assertRaises(ActivityNotStored):
            self.receive(delete_handprint_document(actor=other.iri), auth=other)

        self.assertTrue(Handprint.objects.exists())

    def test_create_for_unlinked_organization(self):
        HandprintOrganization.objects.create(iri=f'{SHP}/ap/organizations/unlinked', name='Unlinked')

        with self.assertRaises(ActivityNotStored):
            self.receive(
                create_handprint_document(attributedTo=f'{SHP}/ap/organizations/unlinked'), auth=self.service
            )

        self.assertFalse(Handprint.objects.exists())

    def test_create_for_unknown_organization(self):
        with self.assertRaises(ActivityNotStored):
            self.receive(
                create_handprint_document(attributedTo=f'{SHP}/ap/organizations/unknown'), auth=self.service
            )

        self.assertFalse(Handprint.objects.exists())

    def test_create_for_unknown_organization_through_inbox_is_ignored(self):
        inbox = self.platform_actor.inbox
        request = SignedRequestFactory(PLATFORM).post(
            path=reverse('json-ld:inbox', args=(inbox.pk, )),
            data=json.dumps(create_handprint_document(attributedTo=f'{SHP}/ap/organizations/unknown')),
            content_type='application/ld+json'
        )
        response = InboxView.as_view()(request, pk=inbox.pk)

        self.assertEqual(response.status_code, 204)
        self.assertFalse(Handprint.objects.exists())

    def test_create_by_other_actor(self):
        other = Service.objects.create(iri='http://other.localhost/ap/platform', name='Other')

        with self.assertRaises(ActivityNotStored):
            self.receive(create_handprint_document(actor=other.iri), auth=other)

        self.assertFalse(Handprint.objects.exists())

    def test_create_after_revoke(self):
        self.receive(delete_link_document(), auth=self.service)

        with self.assertRaises(ActivityNotStored):
            self.receive(create_handprint_document(), auth=self.service)

        self.assertFalse(Handprint.objects.exists())


class HandprintLinkEndTestCase(HandprintMixin, BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.link = self.receive_link()

    def test_revoke_removes_handprints(self):
        self.link.accept()
        self.receive_handprint()

        self.receive(delete_link_document(), auth=self.service)

        self.link.refresh_from_db()
        self.assertEqual(self.link.status, 'revoked')
        self.assertFalse(Handprint.objects.exists())

    def test_reject_removes_handprints(self):
        self.receive_handprint()

        self.link.reject()

        self.assertFalse(Handprint.objects.exists())

    def test_revoke_keeps_handprints_of_other_accepted_link(self):
        self.link.accept()
        self.receive_handprint()

        other = OrganizationLink.objects.create(
            iri=f'{LINK}-other',
            organization=self.platform_actor,
            handprint_organization=self.link.handprint_organization,
            status='accepted',
        )

        self.receive(delete_link_document(), auth=self.service)

        self.assertTrue(Handprint.objects.exists())

        other.revoke()
        self.assertFalse(Handprint.objects.exists())

    def test_for_organization(self):
        self.receive_handprint()
        self.assertEqual(list(Handprint.for_organization(self.organization)), [])

        self.link.accept()
        self.assertEqual(
            [handprint.iri for handprint in Handprint.for_organization(self.organization)], [HANDPRINT]
        )
