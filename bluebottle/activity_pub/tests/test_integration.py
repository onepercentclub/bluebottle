import json
from datetime import datetime, timedelta
from io import BytesIO
from urllib.parse import urlparse

import httmock
import mock
from django.core import mail
from django.core.files import File
from django.db import connection
from django.test import Client as TestClient
from django.test.client import RequestFactory
from django.test.utils import override_settings
from django.urls import reverse
from django.utils.timezone import get_current_timezone, now
from djmoney.money import Money
from pytz import UTC
from requests import Request, Response

from bluebottle.activities.models import Contributor, Organizer
from bluebottle.activity_links.models import LinkedActivity, LinkedFunding, LinkedGrantApplication
from bluebottle.activity_pub.adapters import adapter
from bluebottle.activity_pub.effects import get_platform_actor
from bluebottle.activity_pub.models import (
    ActivityPubModel, BaseJoin, Join, PeriodicSlotJoin,
    AdoptionTypeChoices, Follow, Accept, Event, Place,
    Recipient, RepetitionModeChoices, GoodDeed, Reject
)
from bluebottle.activity_pub.models.removes import Remove
from bluebottle.activity_pub.models.joins import TeamMemberJoin
from bluebottle.activity_pub.tasks import publish_to_recipient
from bluebottle.clients.models import Client
from bluebottle.clients.utils import LocalTenant
from bluebottle.cms.models import SitePlatformSettings
from bluebottle.collect.tests.factories import CollectActivityFactory, CollectTypeFactory, CollectContributorFactory
from bluebottle.deeds.tests.factories import DeedFactory, DeedParticipantFactory
from bluebottle.files.tests.factories import ImageFactory
from bluebottle.funding.tests.factories import BudgetLineFactory, FundingFactory
from bluebottle.funding_stripe.tests.base import FundingStripeMixin
from bluebottle.funding_stripe.tests.factories import ExternalAccountFactory, StripePayoutAccountFactory
from bluebottle.geo.models import Geolocation
from bluebottle.grant_management.tests.factories import GrantApplicationFactory
from bluebottle.initiatives.models import InitiativePlatformSettings
from bluebottle.members.models import MemberPlatformSettings
from bluebottle.segments.tests.factories import SegmentFactory
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.factory_models.geo import CountryFactory, GeolocationFactory
from bluebottle.test.factory_models.organizations import OrganizationFactory
from bluebottle.test.factory_models.projects import ThemeFactory
from bluebottle.test.utils import JSONAPITestClient, BluebottleTestCase
from bluebottle.time_based.models import (
    PeriodicParticipant, RegisteredDateActivity, DateParticipant, TeamMember,
    TeamScheduleRegistration, Team
)
from bluebottle.time_based.tests.factories import (
    DateActivityFactory,
    DateActivitySlotFactory,
    DateParticipantFactory,
    DateRegistrationFactory,
    DeadlineActivityFactory,
    DeadlineParticipantFactory,
    DeadlineRegistrationFactory,
    PeriodicRegistrationFactory,
    RegisteredDateActivityFactory,
    RegisteredDateParticipantFactory,
    PeriodicActivityFactory,
    ScheduleActivityFactory,
    ScheduleParticipantFactory,
    ScheduleRegistrationFactory,
    TeamFactory,
    TeamMemberFactory,
    TeamScheduleRegistrationFactory,
)

_real_geolocation_save = Geolocation.save


def _geolocation_save_skip_mapbox(self, *args, **kwargs):
    kwargs['skip_mapbox_sync'] = True
    return _real_geolocation_save(self, *args, **kwargs)


class ActivityPubClient(TestClient):
    def _base_environ(self, **request):
        env = super()._base_environ(**request)

        env['SERVER_NAME'] = connection.tenant.domain_url
        env['HTTP_HOST'] = connection.tenant.domain_url
        env['content_type'] = 'application/ld+json'

        return env

    def post(self, *args, **kwargs):
        kwargs['content_type'] = 'application/ld+json'
        return super().post(*args, **kwargs)


def execute(method, url, data=None, auth=None):
    client = ActivityPubClient()

    headers = {'content_type': 'application/ld+json'}

    if auth:
        request = Request(
            method.upper(), url, data=data, headers={'content-type': 'application/ld+json'}
        ).prepare()

        signed = auth(request)
        headers.update(signed.headers)

    tenant = Client.objects.get(domain_url=urlparse(url).hostname)

    with LocalTenant(tenant):
        response = getattr(client, method)(url, data=data, headers=headers)

    if response.status_code in (200, 201, 204):
        return (
            BytesIO(response.content) if response.content else None, response.accepted_media_type
        )
    else:
        raise Exception(f'Failed request: {method.upper()}: {url}, {response.json()} status={response.status_code}')


def do_request(url):
    client = ActivityPubClient()
    tenant = Client.objects.get(domain_url=urlparse(url).hostname)

    with LocalTenant(tenant):
        response = client.get(url, content_type='application.jrd+json')

    if response.status_code in (200, 201):
        return response.json()
    else:
        raise Exception(url, response.json())


client_mock = mock.patch(
    "bluebottle.activity_pub.clients.JSONLDClient.execute", wraps=execute
)

webfinger_mock = mock.patch(
    "bluebottle.webfinger.client.WebFingerClient._do_request", wraps=do_request
)


def mock_image_response():
    with open('./bluebottle/cms/tests/test_images/upload.png', 'rb') as image_file:
        mock_response = Response()
        mock_response.raw = BytesIO(image_file.read())
        mock_response.status_code = 200

    return mock_response


@httmock.urlmatch(path=r'/(media|api/activities/.*/image)/.*')
def image_mock(url, request):
    return mock_image_response()


class ActivityPubTestCase:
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

        self.consumer = Client.objects.get(schema_name='test2')

        site_settings = SitePlatformSettings.load()
        with open('./bluebottle/utils/tests/test_images/upload.png', 'rb') as image:
            site_settings.logo = File(BytesIO(image.read()), name='favion.png')
            site_settings.share_activities = ['supplier', 'consumer']
            site_settings.save()

        self.country = CountryFactory.create()

        publish_to_recipient.delay_on_commit = publish_to_recipient.delay

        with LocalTenant(self.consumer):
            CountryFactory.create(
                alpha2_code=self.country.alpha2_code
            )
            CountryFactory.create()

            site_settings = SitePlatformSettings.load()
            with open('./bluebottle/utils/tests/test_images/upload.png', 'rb') as image:
                site_settings.logo = File(BytesIO(image.read()), name='favion.png')
            site_settings.share_activities = ['supplier', 'consumer']
            site_settings.save()

            initiative_settings = InitiativePlatformSettings.load()
            initiative_settings.activity_types = [
                activity_type for (activity_type, _) in InitiativePlatformSettings.ACTIVITY_TYPES
            ]
            initiative_settings.save()

        self.client = ActivityPubClient()
        self.json_api_client = JSONAPITestClient()
        self.user = BlueBottleUserFactory.create()

        client_mock.start()
        webfinger_mock.start()
        self._image_mock = httmock.HTTMock(image_mock)
        self._image_mock.__enter__()

    def tearDown(self):
        super().tearDown()
        self._image_mock.__exit__(None, None, None)
        client_mock.stop()
        webfinger_mock.stop()

    def build_absolute_url(self, path):
        return connection.tenant.build_absolute_url(path)

    def test_platform_organization(self):
        site_settings = SitePlatformSettings.load()
        self.assertEqual(site_settings.share_activities, ['supplier', 'consumer'])
        self.assertTrue(bool(site_settings.organization))
        self.assertTrue(bool(site_settings.organization.activity_pub_model))

    def test_accept(self):
        self.test_follow()

        Accept.objects.create(
            object=self.follow
        )

        with LocalTenant(self.consumer):
            accept = Accept.objects.get(object=Follow.objects.get())
            self.assertTrue(accept)
            self.assertTrue(accept.actor.adopted)

    def create(self, **kwargs):
        self.model = self.factory.create(
            owner=self.user,
            initiative=None,
            image=ImageFactory.create(),
            **kwargs
        )

    def submit(self):
        self.model.states.submit()
        self.model.states.approve(save=True)
        adapter.sync(self.model)

    def test_publish(self):
        self.test_accept()
        self.create()
        publish = self.model.activity_pub_model.create_set.get()

        with httmock.HTTMock(image_mock):
            Recipient.objects.create(actor=self.follow.actor, activity=publish)

        with LocalTenant(self.consumer):
            self.event = Event.objects.get()
            self.assertEqual(self.event.name, self.model.title)

    def test_move_organization(self):
        self.test_publish()

        new_organization = OrganizationFactory.create(name='New organization')
        adapter.sync(new_organization)

        new_organization.merge([self.model.organization])
        __import__('ipdb').set_trace()

        self.assertFalse()

    def test_automatic_publish_on_approve(self):
        self.test_accept()

        self.follow.publish_mode = 'automatic'
        self.follow.save()

        with LocalTenant(self.consumer):
            Event.objects.all().delete()

        self.create()
        activity = self.model
        activity.status = 'submitted'
        activity.save()

        publish = activity.activity_pub_model.create_set.first()
        self.assertIsNotNone(publish)
        self.assertTrue(
            Recipient.objects.filter(activity=publish, actor=self.follow.actor).exists()
        )

        with LocalTenant(self.consumer):
            event = Event.objects.get()
            self.assertEqual(event.name, activity.title)

    def test_manual_follow_not_auto_published(self):
        self.test_accept()

        with LocalTenant(self.consumer):
            Event.objects.all().delete()

        activity = DeedFactory.create(status='submitted')
        activity.states.approve(save=True)

        event = getattr(activity, 'event', None)
        self.assertIsNone(event)

        with LocalTenant(self.consumer):
            self.assertEqual(Event.objects.count(), 0)

    def test_manual_publish_after_approve(self):
        self.test_accept()

        with LocalTenant(self.consumer):
            Event.objects.all().delete()

        activity = DeedFactory.create(status='submitted')
        activity.states.approve(save=True)

        adapter.sync(activity)
        publish = activity.activity_pub_model.create_set.get()
        Recipient.objects.create(actor=self.follow.actor, activity=publish)

        with LocalTenant(self.consumer):
            event = Event.objects.get()
            self.assertEqual(event.name, activity.title)

    def test_publish_to_closed_platform(self):
        with LocalTenant(self.consumer):
            MemberPlatformSettings.objects.create(closed=True)

        self.test_accept()
        self.create()

        publish = self.model.activity_pub_model.create_set.first()

        with httmock.HTTMock(image_mock):
            Recipient.objects.create(actor=self.follow.actor, activity=publish)

        with LocalTenant(self.consumer):
            event = Event.objects.get()
            self.assertTrue(event.name, self.model.title)

    def test_publish_no_accept(self):
        self.test_follow()
        self.create()

        with LocalTenant(self.consumer):
            self.assertEqual(Event.objects.count(), 0)

    def test_publish_closed_segment(self):
        self.test_follow()
        self.create()
        segment = SegmentFactory.create(closed=True)
        self.model.segments.add(segment)

        with LocalTenant(self.consumer):
            self.assertEqual(Event.objects.count(), 0)

    def approve(self, activity):
        activity.states.approve(save=True)

    @property
    def mock_response(self):
        with open('./bluebottle/cms/tests/test_images/upload.png', 'rb') as image_file:
            mock_response = Response()
            mock_response.raw = BytesIO(image_file.read())
            mock_response.status_code = 200

        return mock_response

    def complete(self):
        self.adopted.theme = ThemeFactory.create()


class TemplateTestCase(ActivityPubTestCase):
    def test_follow(self):
        platform_url = self.build_absolute_url('/')

        with LocalTenant(self.consumer):
            with httmock.HTTMock(image_mock):

                follow = Follow(
                    adoption_type=AdoptionTypeChoices.clone
                )
                follow.follow(platform_url)
                follow.save()

        self.follow = Follow.objects.get(object=get_platform_actor())

        self.assertTrue(self.follow)
        self.assertTrue(self.follow.actor.adopted)

    def test_adopt(self):
        self.test_publish()

        with LocalTenant(self.consumer):
            self.event = Event.objects.get()

            request = RequestFactory().get('/')
            request.user = BlueBottleUserFactory.create()

            with httmock.HTTMock(image_mock):
                with mock.patch.object(
                    Geolocation, 'save', _geolocation_save_skip_mapbox
                ):
                    self.adopted = adapter.adopt(self.event, owner=request.user)
                    self.assertEqual(self.adopted.title, self.model.title)
                    self.assertEqual(self.adopted.origin, self.event)
                    self.assertEqual(self.adopted.image.origin, self.event.image)

                    self.complete()
                    self.adopted.states.submit(save=True)

                    self.approve(self.adopted)
                    accept = Accept.objects.last()
                    self.assertTrue(accept)

        accept = Accept.objects.first()
        self.assertTrue(accept)

    def test_adopt_default_owner(self):
        self.test_publish()

        with LocalTenant(self.consumer):
            follow = Follow.objects.get()
            follow.default_owner = BlueBottleUserFactory()
            follow.save()

        with LocalTenant(self.consumer):
            follow = Follow.objects.get()
            self.event = Event.objects.get()

            with httmock.HTTMock(image_mock):
                with mock.patch.object(
                    Geolocation, 'save', _geolocation_save_skip_mapbox
                ):
                    self.adopted = adapter.adopt(self.event)
                    self.assertEqual(self.adopted.owner, follow.default_owner)

    def test_update_title_when_image_has_no_origin(self):
        self.test_adopt()

        with LocalTenant(self.consumer):
            origin = self.adopted.image.origin
            origin.adopted = None
            origin.save()

        with httmock.HTTMock(image_mock):
            self.model.title = 'Some new title'
            self.model.save()

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            self.assertEqual(self.adopted.title, 'Some new title')


class SyncTestCase(ActivityPubTestCase):
    def get_participants(self, activity):
        return Contributor.objects.filter(activity=activity).not_instance_of(Organizer)

    def assert_consumer_participants_cancelled(self):
        participants = self.get_participants(self.adopted)
        self.assertTrue(participants)
        for participant in participants:
            self.assertStatus(participant, 'cancelled')

    def assert_supplier_participants_cancelled(self):
        participants = self.get_participants(self.model)
        self.assertTrue(participants)
        for participant in participants:
            self.assertStatus(participant, 'withdrawn')

    def test_follow(self):
        platform_url = self.build_absolute_url('/')
        with LocalTenant(self.consumer):
            with httmock.HTTMock(image_mock):

                follow = Follow(
                    adoption_type=AdoptionTypeChoices.sync
                )
                follow.follow(platform_url)
                follow.save()

        self.follow = Follow.objects.get(object=get_platform_actor())

        self.assertTrue(self.follow)
        self.assertTrue(self.follow.actor.adopted)

    def test_sync_organization(self):
        self.test_accept()

        with LocalTenant(self.consumer):
            site_settings = SitePlatformSettings.load()
            organization = site_settings.organization

            with httmock.HTTMock(image_mock):
                organization.name = 'New name'
                organization.save()

        actor = self.follow.actor
        actor.refresh_from_db()
        self.assertEqual(
            actor.adopted.name, 'New name'
        )

    def test_sync_organization_supplier(self):
        self.test_accept()

        site_settings = SitePlatformSettings.load()
        organization = site_settings.organization

        with httmock.HTTMock(image_mock):
            organization.name = 'New name'
            organization.save()

        with LocalTenant(self.consumer):
            actor = Accept.objects.get().actor
            actor.refresh_from_db()
            self.assertEqual(
                actor.adopted.name, 'New name'
            )

    def adopt(self):
        self.test_publish()

        with LocalTenant(self.consumer):
            self.event = Event.objects.get()

            request = RequestFactory().get('/')
            request.user = BlueBottleUserFactory.create()

            with httmock.HTTMock(image_mock):
                with mock.patch.object(
                    Geolocation, 'save', _geolocation_save_skip_mapbox
                ):
                    self.adopted = adapter.adopt(self.event, owner=request.user)
                    self.assertEqual(self.adopted.title, self.model.title)
                    self.assertEqual(self.adopted.origin, self.event)
                    self.assertEqual(self.adopted.image.origin, self.event.image)
                    if hasattr(self.model, 'location'):
                        self.assertEqual(
                            self.adopted.location.formatted_address, self.model.location.formatted_address
                        )

    def test_adopt(self):
        self.adopt()

        with LocalTenant(self.consumer):
            with httmock.HTTMock(image_mock):
                with mock.patch.object(
                    Geolocation, 'save', _geolocation_save_skip_mapbox
                ):
                    self.complete()
                    self.adopted.states.submit(save=True)

                    self.approve(self.adopted)
                    accept = Accept.objects.last()
                    self.assertTrue(accept)

        accept = Accept.objects.first()
        self.assertTrue(accept)

    def join(self):
        user = BlueBottleUserFactory.create()
        self.participant = self.participant_factory.create(
            activity=self.adopted, user=user, as_user=user
        )

    def re_accept(self, contributor):
        contributor.states.re_accept(save=True)

    def assert_activity_manager_not_notified(self):
        self.assertFalse(
            [message for message in mail.outbox if self.adopted.owner.email in message.to],
            'Activity manager of the adopted activity should not be notified'
        )

    def test_join(self):
        self.test_adopt()

        with LocalTenant(self.consumer):
            mail.outbox = []
            self.join()
            self.email = self.participant.user.email

            self.assert_activity_manager_not_notified()

            self.adopted.origin.refresh_from_db()
            self.assertEqual(
                next(
                    item for item in self.adopted.origin.contributor_count
                    if item['source'] == get_platform_actor().pub_url
                )['count'],
                1
            )

        self.synced_participant = self.participant_factory._meta.model.objects.get()

        self.assertEqual(
            self.email, self.synced_participant.remote_user.email
        )

        self.assertEqual(
            self.synced_participant.status, self.expected_participant_status
        )

    def test_update_participant(self):
        self.test_join()

        with LocalTenant(self.consumer):
            user = self.participant.user
            user.first_name = 'New first name'
            user.save()

        remote_user = self.synced_participant.remote_user
        remote_user.refresh_from_db()
        self.assertEqual(remote_user.first_name, 'New first name')

    def test_leave(self):
        self.test_join()
        mail.outbox = []

        with LocalTenant(self.consumer):
            self.participant.states.withdraw(save=True)
            self.adopted.origin.refresh_from_db()
            self.assertEqual(
                self.adopted.origin.contributor_count,
                []
            )

        self.synced_participant.refresh_from_db()
        self.assertEqual(
            self.synced_participant.status, 'withdrawn'
        )

        self.assert_activity_manager_not_notified()

    def test_rejoin(self):
        self.test_leave()
        mail.outbox = []

        with LocalTenant(self.consumer):
            self.participant.states.reapply(save=True)

            self.adopted.origin.refresh_from_db()
            self.assertEqual(
                self.adopted.origin.contributor_count,
                [{'count': 1, 'source': self.follow.actor.pub_url}]
            )

        self.synced_participant.refresh_from_db()
        self.assertEqual(
            self.synced_participant.status, self.expected_participant_status
        )

        self.assert_activity_manager_not_notified()

    def test_remove_supplier(self):
        self.test_join()
        mail.outbox = []

        self.synced_participant.states.remove(save=True)
        self.assertEqual(self.synced_participant.status, self.removed_status)

        with LocalTenant(self.consumer):
            self.participant.refresh_from_db()
            self.assertStatus(self.participant, self.removed_status)

        self.assert_activity_manager_not_notified()

    def test_reaccept_supplier(self):
        self.test_remove_supplier()

        self.re_accept(self.synced_participant)

        with LocalTenant(self.consumer):
            self.participant.refresh_from_db()
            self.assertStatus(self.participant, self.expected_participant_status)

    def test_reaccept_consumer(self):
        self.test_remove_consumer()
        with LocalTenant(self.consumer):
            self.re_accept(self.participant)
            self.assertStatus(self.participant, self.expected_participant_status)

        self.synced_participant.refresh_from_db()
        self.assertStatus(self.synced_participant, self.expected_participant_status)

    def test_remove_consumer(self):
        self.test_join()
        mail.outbox = []

        with LocalTenant(self.consumer):
            self.participant.states.remove(save=True)
            self.assertEqual(self.participant.status, self.removed_status)

        self.synced_participant.refresh_from_db()
        self.assertStatus(self.synced_participant, self.removed_status)

        self.assert_activity_manager_not_notified()

    def test_update(self):
        self.test_adopt()

        with httmock.HTTMock(image_mock):
            self.model.title = 'Some new title'
            self.model.save()

        with LocalTenant(self.consumer):
            self.event.refresh_from_db()
            self.assertEqual(self.event.name, 'Some new title')
            self.adopted.refresh_from_db()
            self.assertEqual(self.adopted.title, 'Some new title')

    def test_update_title_when_image_has_no_origin(self):
        self.test_adopt()

        with LocalTenant(self.consumer):
            origin = self.adopted.image.origin
            origin.adopted = None
            origin.save()

        with httmock.HTTMock(image_mock):
            self.model.title = 'Some new title'
            self.model.save()

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            self.assertEqual(self.adopted.title, 'Some new title')

    def test_update_image(self):
        self.test_adopt()

        with httmock.HTTMock(image_mock):
            self.model.image = ImageFactory.create()
            self.model.save()

        image_iri = self.model.image.activity_pub_model.pub_url

        with LocalTenant(self.consumer):
            self.event.refresh_from_db()
            self.assertEqual(self.event.image.iri, image_iri)
            self.adopted.refresh_from_db()
            self.assertEqual(
                self.adopted.image.origin.iri,
                image_iri
            )

    def test_succeed(self):
        self.test_adopt()

        with httmock.HTTMock(image_mock):
            self.model.states.succeed(save=True)

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            self.assertStatus(self.adopted, 'succeeded')

    def test_cancel_supplier(self):
        self.test_adopt()

        with httmock.HTTMock(image_mock):
            self.model.states.cancel(save=True)

            self.assertStatus(self.model, 'cancelled')

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            self.assertStatus(self.adopted, 'cancelled')

    def test_cancel_supplier_adopted_draft(self):
        self.adopt()

        with LocalTenant(self.consumer):
            self.assertStatus(self.adopted, 'draft')

        with httmock.HTTMock(image_mock):
            self.model.states.cancel(save=True)

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            self.assertStatus(self.adopted, 'cancelled')

    def test_cancel_supplier_adopted_needs_work(self):
        self.test_cancel_consumer()

        with LocalTenant(self.consumer):
            self.adopted.states.restore(save=True)
            self.assertStatus(self.adopted, 'needs_work')

        with httmock.HTTMock(image_mock):
            self.model.states.cancel(save=True)

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            self.assertStatus(self.adopted, 'cancelled')

    def test_cancel_consumer(self):
        self.test_adopt()

        with LocalTenant(self.consumer):
            self.adopted.states.cancel(save=True)
            self.assertStatus(self.adopted, 'cancelled')
            self.assertTrue(
                Reject.objects.filter(object=self.adopted.origin).exists()
            )
            self.assertFalse(
                Accept.objects.filter(object=self.adopted.origin).exists()
            )

        self.assertStatus(self.model, 'open')
        self.assertFalse(
            Accept.objects.filter(object=self.model.activity_pub_model).exists()
        )

    def test_cancel_consumer_with_participant(self):
        self.test_join()
        mail.outbox = []

        with LocalTenant(self.consumer):
            self.adopted.states.cancel(save=True)

            self.adopted.refresh_from_db()
            self.assertStatus(self.adopted, 'cancelled')
            self.assertTrue(
                Reject.objects.filter(object=self.adopted.origin).exists()
            )
            self.assertFalse(
                Accept.objects.filter(object=self.adopted.origin).exists()
            )

            self.assert_consumer_participants_cancelled()

        self.model.refresh_from_db()
        self.assertStatus(self.model, 'open')
        self.assertFalse(
            Accept.objects.filter(object=self.model.activity_pub_model).exists()
        )

        self.assert_supplier_participants_cancelled()

        mails = [
            message for message in mail.outbox
            if self.model.owner.email in message.to and
            'has been cancelled on' in message.subject
        ]
        self.assertEqual(len(mails), 1)
        self.assertIn(self.model.title, mails[0].subject)
        self.assertIn(self.follow.actor.name, mails[0].subject)

    def test_restore_supplier(self):
        self.test_cancel_supplier()

        with httmock.HTTMock(image_mock):
            self.model.states.restore(save=True)
            self.model.states.approve(save=True)
            self.assertStatus(self.model, 'open')

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            self.assertStatus(self.adopted, 'open')

    def test_restore_consumer(self):
        self.test_cancel_consumer()

        with LocalTenant(self.consumer):
            self.adopted.states.restore(save=True)
            self.assertStatus(self.adopted, 'needs_work')
            self.adopted.states.submit(save=True)
            self.approve(self.adopted)
            self.assertStatus(self.adopted, 'open')
            self.assertEqual(
                Accept.objects.filter(object=self.adopted.origin).count(),
                1,
            )

        self.assertEqual(
            Accept.objects.filter(object=self.model.activity_pub_model).count(),
            1,
        )


class LinkTestCase(ActivityPubTestCase):
    expected_link_status = 'open'

    @property
    def activity_type(self):
        return self.factory._meta.model._meta.model_name

    def test_follow(self):
        platform_url = self.build_absolute_url('/')

        with LocalTenant(self.consumer):
            with httmock.HTTMock(image_mock):
                follow = Follow(
                    automatic_adoption_activity_types=[self.activity_type],
                    adoption_type=AdoptionTypeChoices.link
                )
                follow.follow(platform_url)
                follow.save()

        self.follow = Follow.objects.get(object=get_platform_actor())

        self.assertTrue(self.follow)
        self.assertTrue(self.follow.actor.organization)
        self.assertTrue(self.follow.actor.organization.icon)
        self.assertEqual(self.follow.adoption_type, AdoptionTypeChoices.link)

    def test_update_follow(self):
        self.test_follow()

        with LocalTenant(self.consumer):
            follow = Follow.objects.get()
            follow.adoption_type = AdoptionTypeChoices.clone
            follow.save()

        follow = Follow.objects.get(object=get_platform_actor())
        self.assertEqual(follow.adoption_type, AdoptionTypeChoices.clone)

    def test_link(self):
        with httmock.HTTMock(image_mock):
            self.test_publish()

        with LocalTenant(self.consumer):
            link = LinkedActivity.objects.get()
            self.assertEqual(link.status, self.expected_link_status)
            self.assertEqual(link.title, self.model.title)
            self.assertTrue(link.image)
            accept = Accept.objects.get(object=link.origin)
            self.assertEqual(accept.actor, Follow.objects.get().actor)

    @property
    def source_location(self):
        location = (
            getattr(self.model, 'location', None) or
            getattr(self.model, 'impact_location', None)
        )
        if not location and hasattr(self.model, 'slots') and self.model.slots.count() == 1:
            location = self.model.slots.get().location
        return location

    def test_link_location(self):
        @httmock.urlmatch(netloc='test.localhost')
        def image_mock(url, request):
            return self.mock_response

        with httmock.HTTMock(image_mock):
            self.test_publish()

        location = self.source_location
        if not location:
            return

        with LocalTenant(self.consumer):
            event = Event.objects.get()
            link = LinkedActivity.objects.get()

            if hasattr(event, 'sub_event') and event.sub_event.exists():
                # Date activities carry their location on the slots
                event_location = event.sub_event.get().location
                link_location = link.slots.get().location
            else:
                event_location = event.location
                link_location = link.location

            # Geo points are stored as (longitude, latitude)
            self.assertIsNotNone(event_location)
            self.assertEqual(event_location.latitude, location.position.y)
            self.assertEqual(event_location.longitude, location.position.x)

            self.assertIsNotNone(link_location)
            self.assertEqual(link_location.position.y, location.position.y)
            self.assertEqual(link_location.position.x, location.position.x)

    def test_link_notifies_source_platform(self):
        self.test_link()

        accept = Accept.objects.get(object=self.model.activity_pub_model)
        self.assertEqual(accept.actor, self.follow.actor)

    def test_update(self):
        title = 'Some new title'
        self.test_link()
        self.model.title = title

        with httmock.HTTMock(image_mock):
            self.model.save()

        with LocalTenant(self.consumer):
            link = LinkedActivity.objects.get()
            self.assertEqual(link.title, title)

    def test_cancel(self):
        self.test_link()

        with httmock.HTTMock(image_mock):
            self.model.states.cancel(save=True)

        with LocalTenant(self.consumer):
            link = LinkedActivity.objects.get()
            self.assertEqual(link.status, 'cancelled')
            self.assertFalse(Accept.objects.filter(object=link.origin).exists())
            self.assertTrue(Reject.objects.filter(object=link.origin).exists())

        self.assertFalse(
            Accept.objects.filter(object=self.model.activity_pub_model).exists()
        )

    def test_finish(self):
        self.test_link()
        with httmock.HTTMock(image_mock):
            self.model.states.succeed(save=True)

        with LocalTenant(self.consumer):
            link = LinkedActivity.objects.get()
            self.assertEqual(link.status, 'succeeded')

    def test_delete(self):
        self.test_link()
        self.model.delete()

        with LocalTenant(self.consumer):
            with self.assertRaises(LinkedActivity.DoesNotExist):
                LinkedActivity.objects.get()


class TemplateDeedTestCase(TemplateTestCase, BluebottleTestCase):
    factory = DeedFactory

    def create(self, **kwargs):
        super().create(
            start=(datetime.now() + timedelta(days=10)).date(),
            end=(datetime.now() + timedelta(days=20)).date(),
            organization=None,
            **kwargs
        )
        self.submit()

    def test_publish(self):
        super().test_publish()

        self.assertEqual(self.event.start_time.date(), self.model.start)
        self.assertEqual(self.event.end_time.date(), self.model.end)

    def test_adopt(self):
        super().test_adopt()

        self.assertEqual(self.adopted.start, self.model.start)
        self.assertEqual(self.adopted.end, self.model.end)


class SyncDeedTestCase(SyncTestCase, BluebottleTestCase):
    factory = DeedFactory
    participant_factory = DeedParticipantFactory
    expected_participant_status = 'accepted'
    removed_status = 'rejected'

    def create(self, **kwargs):
        super().create(
            start=(datetime.now() + timedelta(days=10)).date(),
            end=(datetime.now() + timedelta(days=20)).date(),
            organization=OrganizationFactory.create(),
            **kwargs
        )
        if 'status' not in kwargs:
            self.submit()

    def test_clear_dates(self):
        self.test_adopt()

        self.model.start = None
        self.model.end = None
        self.model.save()

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            self.assertIsNone(self.adopted.start)
            self.assertIsNone(self.adopted.end)

    def test_clear_start_date_notifies_participant_of_new_date(self):
        self.test_join()

        mail.outbox = []
        self.model.start = None
        self.model.save()

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            self.assertIsNone(self.adopted.start)

        bodies = [message.body for message in mail.outbox if self.email in message.to]
        self.assertTrue(bodies)
        for body in bodies:
            self.assertIn('Start: Today', body)


class SyncDeadlineActivityTestCase(SyncTestCase, BluebottleTestCase):
    factory = DeadlineActivityFactory
    participant_factory = DeadlineParticipantFactory
    expected_participant_status = 'accepted'
    removed_status = 'removed'

    motivation = 'Some motivation'

    def create(self, **kwargs):
        super().create(
            location=GeolocationFactory.create(country=self.country),
            start=(datetime.now() + timedelta(days=10)).date(),
            deadline=(datetime.now() + timedelta(days=20)).date(),
            **kwargs
        )
        self.submit()

    def test_clear_dates(self):
        self.test_adopt()

        self.model.start = None
        self.model.deadline = None
        self.model.save()

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            self.assertIsNone(self.adopted.start)
            self.assertIsNone(self.adopted.deadline)

    def test_lock(self):
        self.test_adopt()
        self.model.states.lock(save=True)

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            self.assertStatus(self.adopted, 'full')

    def join(self):
        user = BlueBottleUserFactory.create()
        registration = DeadlineRegistrationFactory.create(
            activity=self.adopted,
            answer=self.motivation,
            user=user,
            as_user=user
        )
        self.participant = registration.participants.get()

    def re_accept(self, contributor):
        contributor.states.readd(save=True)

    def test_join(self):
        super().test_join()

        self.assertEqual(
            str(self.synced_participant.registration),
            f'Candidate {self.synced_participant.remote_user} for {self.model.title}'
        )
        self.assertEqual(self.synced_participant.registration.answer, self.motivation)
        self.assertEqual(self.synced_participant.registration.status, 'accepted')

    def test_join_with_review(self):
        self.test_adopt()
        self.model.review = True
        self.model.save()

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            self.join()

        self.synced_participant = self.participant_factory._meta.model.objects.get()
        self.assertEqual(self.synced_participant.status, 'new')
        self.assertEqual(self.synced_participant.registration.status, 'new')

    def test_accept_participant(self):
        self.test_join_with_review()
        self.synced_participant.registration.states.accept(save=True)

        with LocalTenant(self.consumer):
            self.participant.refresh_from_db()
            self.assertStatus(self.participant, self.expected_participant_status)

    def test_reject_participant(self):
        self.test_join_with_review()
        self.synced_participant.registration.states.reject(save=True)

        with LocalTenant(self.consumer):
            self.participant.refresh_from_db()
            self.assertStatus(self.participant, 'rejected')

    def test_add_participant(self):
        self.test_adopt()
        with LocalTenant(self.consumer):
            self.participant = DeadlineParticipantFactory.create(activity=self.adopted)

        self.synced_participant = self.participant_factory._meta.model.objects.get()
        self.assertEqual(self.synced_participant.status, self.expected_participant_status)
        self.assertEqual(self.synced_participant.registration.status, 'accepted')

    def test_cancel_supplier_with_participant(self):
        self.test_join()

        with httmock.HTTMock(image_mock):
            self.model.states.cancel(save=True)

        self.assertStatus(self.model, 'cancelled')
        self.synced_participant.refresh_from_db()
        self.assertStatus(self.synced_participant, 'cancelled')

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            self.assertStatus(self.adopted, 'cancelled')

            self.participant.refresh_from_db()
            self.assertStatus(self.participant, 'cancelled')

    def test_restore_supplier_with_participant(self):
        self.test_cancel_supplier_with_participant()

        with httmock.HTTMock(image_mock):
            self.model.states.restore(save=True)
            self.model.states.approve(save=True)

        self.assertStatus(self.model, 'open')
        self.synced_participant.refresh_from_db()
        self.assertStatus(self.synced_participant, self.expected_participant_status)

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            self.assertStatus(self.adopted, 'open')

            self.participant.refresh_from_db()
            self.assertStatus(self.participant, self.expected_participant_status)


class SyncScheduleActivityTestCase(SyncTestCase, BluebottleTestCase):
    factory = ScheduleActivityFactory
    participant_factory = ScheduleParticipantFactory
    expected_participant_status = 'accepted'
    removed_status = 'removed'

    def join(self):
        user = BlueBottleUserFactory.create()
        registration = ScheduleRegistrationFactory.create(activity=self.adopted, user=user, as_user=user)
        self.participant = registration.participants.get()

    def re_accept(self, contributor):
        contributor.states.readd(save=True)

    def create(self, **kwargs):
        super().create(
            location=GeolocationFactory.create(country=self.country),
            organization=None
        )
        self.submit()

    def test_join_with_review(self):
        self.test_adopt()
        self.model.review = True
        self.model.save()

        with LocalTenant(self.consumer):
            self.join()

        self.synced_participant = self.participant_factory._meta.model.objects.get()
        self.assertEqual(self.synced_participant.status, 'new')
        self.assertEqual(self.synced_participant.registration.status, 'new')

    def test_join(self):
        super().test_join()
        self.synced_participant = ScheduleParticipantFactory._meta.model.objects.get()

    def test_schedule(self):
        self.test_join()

        self.synced_participant.slot.start = (datetime.now(get_current_timezone()) + timedelta(days=10))
        self.synced_participant.slot.duration = timedelta(hours=10)
        self.synced_participant.slot.location = GeolocationFactory.create(country=self.country)
        self.synced_participant.slot.save()

        with LocalTenant(self.consumer):
            self.participant.refresh_from_db()
            self.assertEqual(
                self.participant.status, 'scheduled'
            )
            self.assertEqual(
                self.synced_participant.slot.start, self.participant.slot.start
            )

    def test_reschedule(self):
        self.test_schedule()

        self.synced_participant.slot.start = (datetime.now(get_current_timezone()) + timedelta(days=20))
        self.synced_participant.slot.duration = timedelta(hours=10)
        self.synced_participant.slot.location = GeolocationFactory.create(country=self.country)
        self.synced_participant.slot.save()

        with LocalTenant(self.consumer):
            self.participant.refresh_from_db()
            self.assertEqual(
                self.participant.status, 'scheduled'
            )
            self.assertEqual(
                self.synced_participant.slot.start, self.participant.slot.start
            )


class SyncPeriodicActivityTestCase(SyncTestCase, BluebottleTestCase):
    factory = PeriodicActivityFactory
    participant_factory = PeriodicRegistrationFactory
    expected_participant_status = 'accepted'
    removed_status = 'removed'

    def assert_supplier_participants_cancelled(self):
        # Periodic participants cannot withdraw; a leave stops the registration instead
        self.synced_participant.refresh_from_db()
        self.assertStatus(self.synced_participant, 'stopped')

    def create(self, **kwargs):
        super().create(
            location=GeolocationFactory.create(country=self.country),
            organization=None
        )
        self.submit()

    def test_adopt(self):
        super().test_adopt()

        self.assertIsNotNone(self.model.deadline)
        self.assertEqual(self.adopted.start, self.model.start)
        self.assertEqual(self.adopted.deadline, self.model.deadline)

    def re_accept(self, contributor):
        contributor.states.restore(save=True)

    def assert_registration_propagated(self, registration, expected_status):
        self.assertStatus(registration, expected_status)
        participant = registration.participants.get()
        contribution = participant.contributions.first()
        if expected_status == 'removed':
            self.assertStatus(participant, 'removed')
            self.assertStatus(contribution, 'failed')
        else:
            self.assertStatus(participant, expected_status)
            self.assertStatus(contribution, 'new')

    def test_remove_supplier(self):
        self.test_join()
        mail.outbox = []

        self.synced_participant.states.remove(save=True)
        self.assert_registration_propagated(self.synced_participant, self.removed_status)

        with LocalTenant(self.consumer):
            self.participant.refresh_from_db()
            self.assert_registration_propagated(self.participant, self.removed_status)

        self.assert_activity_manager_not_notified()

    def test_remove_consumer(self):
        self.test_join()
        mail.outbox = []

        with LocalTenant(self.consumer):
            self.participant.states.remove(save=True)
            self.assert_registration_propagated(self.participant, self.removed_status)

        self.synced_participant.refresh_from_db()
        self.assert_registration_propagated(self.synced_participant, self.removed_status)

        self.assert_activity_manager_not_notified()

    def test_reaccept_supplier(self):
        self.test_remove_supplier()

        self.re_accept(self.synced_participant)
        self.assert_registration_propagated(
            self.synced_participant, self.expected_participant_status
        )

        with LocalTenant(self.consumer):
            self.participant.refresh_from_db()
            self.assert_registration_propagated(
                self.participant, self.expected_participant_status
            )

    def test_reaccept_consumer(self):
        self.test_remove_consumer()

        with LocalTenant(self.consumer):
            self.re_accept(self.participant)
            self.assert_registration_propagated(
                self.participant, self.expected_participant_status
            )

        self.synced_participant.refresh_from_db()
        self.assert_registration_propagated(
            self.synced_participant, self.expected_participant_status
        )

    def test_join(self):
        super().test_join()
        slot_url = self.model.slots.first().activity_pub_model.pub_url

        self.assertEqual(
            self.synced_participant.participants.get().slot, self.model.slots.first()
        )

        with LocalTenant(self.consumer):
            self.participant.refresh_from_db()
            self.assertEqual(
                self.participant.participants.get().slot.origin.pub_url,
                slot_url
            )

    def test_join_with_review(self):
        self.test_adopt()
        self.model.review = True
        self.model.save()

        with LocalTenant(self.consumer):
            self.join()

        self.synced_participant = self.participant_factory._meta.model.objects.get()
        self.assertEqual(self.synced_participant.status, 'new')
        self.assertEqual(self.synced_participant.participants.get().status, 'new')

    def test_leave(self):
        self.test_next_slot()
        mail.outbox = []

        with LocalTenant(self.consumer):
            self.participant.states.stop(save=True)
            self.adopted.origin.refresh_from_db()
            self.assertEqual(self.adopted.origin.contributor_count, [])

        self.synced_participant.refresh_from_db()
        self.assertEqual(
            self.synced_participant.status, 'stopped'
        )

        self.assert_activity_manager_not_notified()

    def test_rejoin(self):
        self.test_leave()
        mail.outbox = []

        with LocalTenant(self.consumer):
            self.participant.states.start(save=True)

            self.adopted.origin.refresh_from_db()
            self.assertEqual(
                self.adopted.origin.contributor_count,
                [{'count': 1, 'source': self.follow.actor.pub_url}]
            )

        self.synced_participant.refresh_from_db()
        self.assertEqual(
            self.synced_participant.status, 'accepted'
        )

        self.assert_activity_manager_not_notified()

    def test_next_slot(self):
        self.test_join()

        with LocalTenant(self.consumer):
            self.assertEqual(
                PeriodicParticipant.objects.count(), 1
            )

        self.model.slots.first().states.finish(save=True)

        self.assertEqual(
            PeriodicParticipant.objects.count(), 2
        )

        with LocalTenant(self.consumer):
            self.assertEqual(
                PeriodicParticipant.objects.count(), 2
            )

    def assert_consumer_slots_match_supplier(self):
        supplier_slot_urls = [
            slot.activity_pub_model.pub_url for slot in self.model.slots.order_by('start')
        ]

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            consumer_slots = list(self.adopted.slots.order_by('start'))

            self.assertEqual(len(consumer_slots), len(supplier_slot_urls))
            for slot, supplier_slot_url in zip(consumer_slots, supplier_slot_urls):
                self.assertEqual(slot.origin.pub_url, supplier_slot_url)
                self.assertEqual(slot.participants.count(), 1)

    def test_join_adopts_slot_once(self):
        self.test_join()

        self.assert_consumer_slots_match_supplier()

    def test_next_slot_adopts_slot_once(self):
        self.test_next_slot()

        self.assert_consumer_slots_match_supplier()

    def test_join_accept_before_slot_join(self):
        deferred_slot_joins = []
        save = BaseJoin.save

        def defer_slot_join(join, *args, **kwargs):
            if isinstance(join, PeriodicSlotJoin) and not join.is_local:
                Join.save(join, *args, **kwargs)
                deferred_slot_joins.append(join)
            else:
                save(join, *args, **kwargs)

        with mock.patch.object(BaseJoin, 'save', defer_slot_join):
            self.test_adopt()

            with LocalTenant(self.consumer):
                self.join()
                self.participant.refresh_from_db()
                self.assertEqual(self.participant.status, 'accepted')

                # Only the supplier creates slots and assigns participants to them
                self.assertEqual(self.adopted.slots.count(), 0)

        self.assertEqual(len(deferred_slot_joins), 1)

        with LocalTenant(self.consumer):
            for join in deferred_slot_joins:
                if join.contributor:
                    join.reapply()
                else:
                    join.apply()

        self.assert_consumer_slots_match_supplier()

        with LocalTenant(self.consumer):
            self.assertEqual(self.participant.participants.count(), 1)

    def test_finish_slot_consumer_does_not_create_next_slot(self):
        self.test_join()

        with LocalTenant(self.consumer):
            slot = self.adopted.slots.get()
            slot.states.start(save=True)
            slot.states.finish(save=True)

            # The next slot is created by the supplier and synced, never locally
            self.assertEqual(self.adopted.slots.count(), 1)


class SyncCollectActivityTestCase(SyncTestCase, BluebottleTestCase):
    factory = CollectActivityFactory
    participant_factory = CollectContributorFactory
    expected_participant_status = 'accepted'
    removed_status = 'rejected'

    def create(self, **kwargs):
        super().create(
            location=GeolocationFactory.create(country=self.country),
            location_hint='ring rtop bell',
            start=(datetime.now() + timedelta(days=10)).date(),
            end=(datetime.now() + timedelta(days=20)).date(),
            collect_type=CollectTypeFactory.create(),
            organization=None
        )
        self.submit()


class LinkDeedTestCase(LinkTestCase, BluebottleTestCase):
    factory = DeedFactory

    def create(self, **kwargs):
        super().create(
            start=(datetime.now() + timedelta(days=10)).date(),
            end=(datetime.now() + timedelta(days=20)).date(),
            organization=None,
            **kwargs
        )
        if 'status' not in kwargs:
            self.submit()

    def test_no_automatic_link_when_activity_type_disabled_on_platform(self):
        with LocalTenant(self.consumer):
            initiative_settings = InitiativePlatformSettings.load()
            initiative_settings.activity_types = ['dateactivity']
            initiative_settings.save()

        with httmock.HTTMock(image_mock):
            self.test_publish()

        with LocalTenant(self.consumer):
            self.assertFalse(LinkedActivity.objects.exists())

    def test_link_succeeded(self):
        self.test_accept()
        self.follow.publish_mode = 'automatic'
        self.follow.save(update_fields=['publish_mode'])

        with httmock.HTTMock(image_mock):
            self.create(status='succeeded')
            adapter.sync(self.model)

        with LocalTenant(self.consumer):
            link = LinkedActivity.objects.get()
            self.assertEqual(link.status, 'succeeded')

    def test_link_cancelled(self):
        self.test_accept()
        self.follow.publish_mode = 'automatic'
        self.follow.save(update_fields=['publish_mode'])

        with httmock.HTTMock(image_mock):
            self.create(status='cancelled')
            adapter.sync(self.model)

        with LocalTenant(self.consumer):
            link = LinkedActivity.objects.get()
            self.assertEqual(link.status, 'cancelled')

    def test_link_manual_succeeded(self):
        self.test_accept()

        with LocalTenant(self.consumer):
            follow = Follow.objects.get()
            follow.automatic_adoption_activity_types = []
            follow.save()

        @httmock.urlmatch(netloc='test.localhost')
        def image_mock(url, request):
            return self.mock_response

        with httmock.HTTMock(image_mock):
            self.create(status='succeeded')

            adapter.sync(self.model)
            publish = self.model.activity_pub_model.create_set.first()
            Recipient.objects.create(actor=self.follow.actor, activity=publish)

        with LocalTenant(self.consumer):
            event = GoodDeed.objects.get()

            with httmock.HTTMock(image_mock):
                adapter.link(event)

            link = LinkedActivity.objects.get()
            self.assertEqual(link.status, 'succeeded')


@override_settings(
    MAPBOX_API_KEY=None
)
class LinkFundingTestCase(FundingStripeMixin, LinkTestCase, BluebottleTestCase):
    factory = FundingFactory

    def create(self, **kwargs):
        super().create(
            impact_location=GeolocationFactory.create(country=self.country),
            deadline=(datetime.now(get_current_timezone()) + timedelta(days=10)),
            bank_account=ExternalAccountFactory.create(
                account_id="some-external-account-id",
                status="verified",
                connect_account=StripePayoutAccountFactory.create(
                    account_id="test-account-id",
                    status="verified",
                ),
            ),
            **kwargs
        )

        BudgetLineFactory.create_batch(2, activity=self.model)
        self.submit()

    def approve(self, activity):
        BudgetLineFactory.create_batch(2, activity=activity)

        activity.bank_account = ExternalAccountFactory.create(
            account_id="some-external-account-id",
            status="verified",
            connect_account=StripePayoutAccountFactory.create(
                account_id="test-account-id",
                status="verified",
            )
        )
        activity.theme = ThemeFactory.create()
        activity.states.submit()
        activity.states.approve(save=True)

    def test_update_donated_amount(self):
        self.test_link()

        with httmock.HTTMock(image_mock):
            self.model.amount_donated = Money(12, 'EUR')
            self.model.save()

        with LocalTenant(self.consumer):
            link = LinkedFunding.objects.get()
            self.assertEqual(link.donated, Money(12, 'EUR'))

    def test_update_donated_amount_includes_matching(self):
        self.test_link()

        with mock.patch('requests.get', return_value=self.mock_response):
            self.model.amount_donated = Money(90, 'EUR')
            self.model.amount_matching = Money(30, 'EUR')
            self.model.save()

        with LocalTenant(self.consumer):
            link = LinkedFunding.objects.get()
            self.assertEqual(link.donated, Money(120, 'EUR'))

    def test_deadline_maps_to_end(self):
        self.test_link()

        with LocalTenant(self.consumer):
            link = LinkedFunding.objects.get()
            self.assertEqual(link.end, self.model.deadline)

    def test_image_maps_to_linked_funding_image(self):
        self.test_link()

        with LocalTenant(self.consumer):
            link = LinkedFunding.objects.get()
            self.assertIsNotNone(self.model.image, "Original Funding should have an image")
            self.assertIsNotNone(link.image, "LinkedFunding should have an image mapped from Funding")

    def test_impact_location_maps_to_linked_funding_location(self):
        self.test_link()

        with LocalTenant(self.consumer):
            link = LinkedFunding.objects.get()
            self.assertIsNotNone(self.model.impact_location)
            self.assertIsNotNone(link.location)
            self.assertEqual(link.location.locality, self.model.impact_location.locality)
            self.assertEqual(
                link.location.country.alpha2_code,
                self.model.impact_location.country.alpha2_code
            )


class TemplateFundingTestCase(FundingStripeMixin, TemplateTestCase, BluebottleTestCase):
    factory = FundingFactory

    def create(self, **kwargs):
        super().create(
            impact_location=GeolocationFactory.create(country=self.country),
            deadline=(datetime.now(get_current_timezone()) + timedelta(days=10)),
            bank_account=ExternalAccountFactory.create(
                account_id="some-external-account-id",
                status="verified",
                connect_account=StripePayoutAccountFactory.create(
                    account_id="test-account-id",
                    status="verified",
                ),
            ),
            **kwargs
        )

        BudgetLineFactory.create_batch(2, activity=self.model)

        self.submit()

    def complete(self):
        BudgetLineFactory.create_batch(2, activity=self.adopted)

        self.adopted.bank_account = ExternalAccountFactory.create(
            account_id="some-external-account-id",
            status="verified",
            connect_account=StripePayoutAccountFactory.create(
                account_id="test-account-id",
                status="verified",
            )
        )
        super().complete()

    def approve(self, activity):
        activity.states.approve(save=True)

    def test_publish(self):
        super().test_publish()

        with LocalTenant(self.consumer):
            self.assertEqual(self.event.target, self.model.target.amount)
            self.assertEqual(self.event.target_currency, str(self.model.target.currency))
            self.assertEqual(self.event.end_time, self.model.deadline)
            self.assertEqual(self.event.location.latitude, self.model.impact_location.position.y)
            self.assertEqual(self.event.location.longitude, self.model.impact_location.position.x)
            self.assertEqual(self.event.location.name, self.model.impact_location.formatted_address)
            self.assertEqual(
                self.event.location.address.country, self.model.impact_location.country.code
            )
            self.assertEqual(
                self.event.location.address.locality, self.model.impact_location.locality
            )

    def test_adopt(self):
        super().test_adopt()

        self.assertEqual(self.adopted.target, self.model.target)
        self.assertEqual(self.adopted.impact_location.position, self.model.impact_location.position)
        self.assertEqual(
            self.adopted.impact_location.country.alpha2_code,
            self.model.impact_location.country.alpha2_code
        )


@override_settings(
    MAPBOX_API_KEY=None
)
class LinkGrantApplicationTestCase(LinkTestCase, BluebottleTestCase):
    factory = GrantApplicationFactory

    def create(self, **kwargs):
        super().create(
            impact_location=GeolocationFactory.create(country=self.country),
            started=datetime.now(get_current_timezone()),
            **kwargs
        )
        self.submit()

    def test_finish(self):
        self.test_link()

        with httmock.HTTMock(image_mock):
            self.model.states.succeed(save=True)

        with LocalTenant(self.consumer):
            link = LinkedActivity.objects.get()
            self.assertEqual(link.status, 'succeeded')

    def test_target_maps_to_linked_grant_application(self):
        self.test_link()

        with LocalTenant(self.consumer):
            link = LinkedGrantApplication.objects.get()
            self.assertEqual(link.target, self.model.target)

    def test_start_maps_to_linked_grant_application(self):
        self.test_link()

        with LocalTenant(self.consumer):
            link = LinkedGrantApplication.objects.get()
            self.assertEqual(link.start, self.model.started)

    def test_impact_location_maps_to_linked_grant_application_location(self):
        self.test_link()

        with LocalTenant(self.consumer):
            link = LinkedGrantApplication.objects.get()
            self.assertIsNotNone(self.model.impact_location)
            self.assertIsNotNone(link.location)
            self.assertEqual(link.location.locality, self.model.impact_location.locality)
            self.assertEqual(
                link.location.country.alpha2_code,
                self.model.impact_location.country.alpha2_code
            )


class TemplateGrantApplicationTestCase(TemplateTestCase, BluebottleTestCase):
    factory = GrantApplicationFactory

    def create(self, **kwargs):
        super().create(
            impact_location=GeolocationFactory.create(country=self.country),
            started=datetime.now(get_current_timezone()),
            **kwargs
        )
        self.model.states.submit(save=True)
        self.model.states.approve(save=True)
        adapter.sync(self.model)

    def test_publish(self):
        super().test_publish()

        with LocalTenant(self.consumer):
            self.assertEqual(self.event.target, self.model.target.amount)
            self.assertEqual(self.event.target_currency, str(self.model.target.currency))
            self.assertEqual(self.event.start_time, self.model.started)
            self.assertEqual(self.event.location.latitude, self.model.impact_location.position.y)
            self.assertEqual(self.event.location.longitude, self.model.impact_location.position.x)
            self.assertEqual(self.event.location.name, self.model.impact_location.formatted_address)
            self.assertEqual(
                self.event.location.address.country, self.model.impact_location.country.code
            )
            self.assertEqual(
                self.event.location.address.locality, self.model.impact_location.locality
            )

    def test_adopt(self):
        super().test_adopt()

        self.assertEqual(self.adopted.target, self.model.target)
        self.assertEqual(self.adopted.impact_location.position, self.model.impact_location.position)
        self.assertEqual(
            self.adopted.impact_location.country.alpha2_code,
            self.model.impact_location.country.alpha2_code
        )


@override_settings(
    MAPBOX_API_KEY=None
)
class LinkDeadlineActivityTestCase(LinkTestCase, BluebottleTestCase):
    factory = DeadlineActivityFactory

    def create(self, **kwargs):
        super().create(
            location=GeolocationFactory.create(country=self.country),
            start=(datetime.now() + timedelta(days=10)).date(),
            deadline=(datetime.now() + timedelta(days=20)).date(),
            **kwargs
        )
        self.submit()


class TemplateDeadlineActivityTestCase(TemplateTestCase, BluebottleTestCase):
    factory = DeadlineActivityFactory

    def create(self, **kwargs):
        super().create(
            location=GeolocationFactory.create(country=self.country),
            start=(datetime.now() + timedelta(days=10)).date(),
            deadline=(datetime.now() + timedelta(days=20)).date(),
            **kwargs
        )
        self.submit()

    def test_publish_with_organization(self):
        self.test_accept()
        organization = OrganizationFactory.create()
        ActivityPubTestCase.create(
            self,
            location=GeolocationFactory.create(country=self.country),
            start=(datetime.now() + timedelta(days=10)).date(),
            deadline=(datetime.now() + timedelta(days=20)).date(),
            organization=organization
        )
        self.submit()

        publish = self.model.activity_pub_model.create_set.get()
        Recipient.objects.create(actor=self.follow.actor, activity=publish)

        with LocalTenant(self.consumer):
            event = Event.objects.filter(name=self.model.title).first()
            self.assertTrue(event)
            self.assertTrue(event.organization)
            self.assertEqual(event.organization.name, organization.name)

    def test_publish(self):
        super().test_publish()

        self.assertEqual(self.event.start_time.date(), self.model.start)
        self.assertEqual(self.event.end_time.date(), self.model.deadline)

    def test_adopt(self):
        super().test_adopt()

        self.assertEqual(self.adopted.start, self.model.start)
        self.assertEqual(self.adopted.deadline, self.model.deadline)
        self.assertEqual(self.adopted.duration, self.model.duration)
        if self.model.location:
            self.assertEqual(
                self.adopted.location.position,
                self.model.location.position
            )


@override_settings(
    MAPBOX_API_KEY=None
)
class LinkScheduleActivityTestCase(LinkTestCase, BluebottleTestCase):
    factory = ScheduleActivityFactory

    def create(self):
        super().create(
            location=GeolocationFactory.create(country=self.country),
            organization=None
        )
        self.submit()

    def test_link(self):
        super().test_link()


class TemplateScheduleActivityTestCase(TemplateTestCase, BluebottleTestCase):
    factory = ScheduleActivityFactory

    def create(self):
        super().create(
            location=GeolocationFactory.create(country=self.country),
            organization=None
        )
        self.submit()

    def test_publish(self):
        super().test_publish()

        with LocalTenant(self.consumer):
            self.assertEqual(self.event.start_time.date(), self.model.start)
            self.assertEqual(self.event.end_time.date(), self.model.deadline)
            self.assertEqual(self.event.duration, self.model.duration)

    def test_adopt(self):
        super().test_adopt()

        self.assertEqual(self.adopted.start, self.model.start)
        self.assertEqual(self.adopted.deadline, self.model.deadline)
        self.assertEqual(self.adopted.duration, self.model.duration)
        if self.model.location:
            self.assertEqual(
                self.adopted.location.position,
                self.model.location.position
            )


@override_settings(
    MAPBOX_API_KEY=None
)
class LinkPeriodicActivityTestCase(LinkTestCase, BluebottleTestCase):
    factory = PeriodicActivityFactory

    def create(self):
        super().create(
            location=GeolocationFactory.create(country=self.country),
            organization=None
        )
        self.submit()


class TemplatePeriodicActivityTestCase(TemplateTestCase, BluebottleTestCase):
    factory = PeriodicActivityFactory

    def create(self):
        super().create(
            location=GeolocationFactory.create(country=self.country),
            organization=None
        )
        self.submit()

    def test_publish(self):
        super().test_publish()

        with LocalTenant(self.consumer):
            self.assertEqual(self.event.start_time.date(), self.model.start)
            self.assertEqual(self.event.duration, self.model.duration)
            self.assertEqual(self.event.repetition_mode, RepetitionModeChoices.weekly)

    def test_adopt(self):
        super().test_adopt()

        self.assertEqual(self.adopted.start, self.model.start)
        self.assertEqual(self.adopted.duration, self.model.duration)
        self.assertEqual(self.adopted.period, self.model.period)

        if self.model.location:
            self.assertEqual(
                self.adopted.location.position,
                self.model.location.position
            )


@override_settings(
    MAPBOX_API_KEY=None
)
class LinkRegisteredDateActivityTestCase(LinkTestCase, BluebottleTestCase):
    factory = RegisteredDateActivityFactory
    expected_link_status = 'succeeded'

    def create(self):
        super().create(
            location=GeolocationFactory.create(country=self.country),
            start=datetime.now(tz=UTC) - timedelta(days=10),
            organization=None
        )
        RegisteredDateParticipantFactory.create(activity=self.model)
        self.submit()

    def test_finish(self):
        pass

    def test_cancel(self):
        pass


class TemplateRegisteredDateActivityTestCase(TemplateTestCase, BluebottleTestCase):
    factory = RegisteredDateActivityFactory

    def create(self):
        super().create(
            location=GeolocationFactory.create(country=self.country),
            start=datetime.now(tz=UTC) - timedelta(days=10),
            organization=None
        )
        RegisteredDateParticipantFactory.create(activity=self.model)
        self.submit()

    def test_publish(self):
        super().test_publish()

        with LocalTenant(self.consumer):
            self.assertEqual(self.event.start_time.date(), self.model.start.date())
            if self.model.end:
                self.assertEqual(self.event.end_time.date(), self.model.end.date())
            self.assertEqual(self.event.duration, self.model.duration)

    def complete(self):
        RegisteredDateParticipantFactory.create(activity=self.adopted)
        super().complete()

    def test_adopt(self):
        super().test_adopt()

        self.assertIsInstance(self.adopted, RegisteredDateActivity)
        self.assertEqual(self.adopted.start.date(), self.model.start.date())
        self.assertEqual(self.adopted.duration, self.model.duration)
        if self.model.location:
            self.assertEqual(
                self.adopted.location.position,
                self.model.location.position
            )


@override_settings(
    MAPBOX_API_KEY=None
)
class LinkedDateActivityTestCase(LinkTestCase, BluebottleTestCase):
    factory = DateActivityFactory

    def create(self, **kwargs):
        super().create(slots=[], organization=None)

        DateActivitySlotFactory.create_batch(
            3,
            activity=self.model,
            location=None,
            is_online=True,
            **kwargs
        )

        self.submit()


class TemplateDateActivityTestCase(TemplateTestCase, BluebottleTestCase):
    factory = DateActivityFactory

    def create(self, **kwargs):
        super().create(slots=[], organization=None, **kwargs)

        DateActivitySlotFactory.create_batch(
            3,
            activity=self.model,
            location=None,
            is_online=True
        )

        self.submit()

    def test_publish(self):
        super().test_publish()
        with LocalTenant(self.consumer):
            self.assertEqual(self.event.sub_event.count(), 3)

    def test_publish_skips_past_unpublished_slots(self):
        self.test_accept()
        ActivityPubTestCase.create(self, slots=[], organization=None)

        past_slot = DateActivitySlotFactory.create(
            activity=self.model,
            location=None,
            is_online=True,
            start=now() - timedelta(weeks=2),
        )
        upcoming_slot = DateActivitySlotFactory.create(
            activity=self.model,
            location=None,
            is_online=True,
            start=now() + timedelta(weeks=2),
        )

        self.submit()

        self.assertFalse(past_slot.activity_pub_models.exists())
        self.assertTrue(upcoming_slot.activity_pub_models.exists())
        self.assertEqual(self.model.activity_pub_model.sub_event.count(), 1)
        self.assertEqual(
            self.model.activity_pub_model.sub_event.get().origin_id,
            upcoming_slot.id,
        )

    def test_publish_keeps_already_published_past_slots(self):
        self.test_accept()
        ActivityPubTestCase.create(self, slots=[], organization=None)

        slot = DateActivitySlotFactory.create(
            activity=self.model,
            location=None,
            is_online=True,
            start=now() + timedelta(weeks=2),
        )
        self.submit()
        self.assertTrue(slot.activity_pub_models.exists())

        slot.start = now() - timedelta(weeks=2)
        slot.save(update_fields=['start'])

        past_unpublished = DateActivitySlotFactory.create(
            activity=self.model,
            location=None,
            is_online=True,
            start=now() - timedelta(weeks=1),
        )

        event = adapter.sync(self.model)

        self.assertTrue(slot.activity_pub_models.exists())
        self.assertFalse(past_unpublished.activity_pub_models.exists())
        self.assertEqual(event.sub_event.count(), 1)
        self.assertEqual(event.sub_event.get().origin_id, slot.id)

    def test_adopt(self):
        super().test_adopt()

        with LocalTenant(self.consumer):
            self.assertEqual(self.adopted.slots.count(), 3)

    def test_adopt_blank_slot_title(self):
        def create(**kwargs):
            ActivityPubTestCase.create(self, slots=[], organization=None, **kwargs)
            DateActivitySlotFactory.create(
                activity=self.model,
                title='',
                location=None,
                is_online=True,
            )
            self.submit()

        self.create = create
        self.test_publish = lambda: ActivityPubTestCase.test_publish(self)
        TemplateTestCase.test_adopt(self)
        with LocalTenant(self.consumer):
            self.assertEqual(self.adopted.slots.count(), 1)
            self.assertEqual(self.adopted.slots.first().title, '')

    def test_adopt_blank_slot_address_fields(self):
        def create(**kwargs):
            ActivityPubTestCase.create(self, slots=[], organization=None, **kwargs)
            location = GeolocationFactory.create(
                street='',
                province='',
                postal_code='',
                country=self.country,
            )
            DateActivitySlotFactory.create(
                activity=self.model,
                location=location,
                is_online=False,
            )
            self.submit()

        self.create = create
        self.test_publish = lambda: ActivityPubTestCase.test_publish(self)
        with mock.patch.object(
            Geolocation, 'save', _geolocation_save_skip_mapbox
        ):
            TemplateTestCase.test_adopt(self)
        with LocalTenant(self.consumer):
            self.assertEqual(self.adopted.slots.count(), 1)
            slot = self.adopted.slots.first()
            self.assertEqual(slot.location.street, '')
            self.assertEqual(slot.location.province, '')


class SyncDateActivityTestCase(SyncTestCase, BluebottleTestCase):
    factory = DateActivityFactory
    motivation = 'I would really like to join'
    participant_factory = DateParticipantFactory
    expected_participant_status = 'accepted'
    removed_status = 'removed'

    def create(self, **kwargs):
        super().create(slots=[], organization=None, **kwargs)

        DateActivitySlotFactory.create_batch(
            3,
            activity=self.model,
            location=None,
            is_online=True
        )

        self.submit()

    def join(self):
        user = BlueBottleUserFactory.create()
        registration = DateRegistrationFactory.create(
            activity=self.adopted,
            answer=self.motivation,
            user=user,
            as_user=user
        )
        self.participant = DateParticipantFactory.create(
            activity=self.adopted,
            slot=self.adopted.slots.first(),
            registration=registration,
            as_user=user
        )
        self.slot_iri = self.participant.slot.origin.iri

    def join_without_registration(self):
        self.participant = DateParticipantFactory.create(
            activity=self.adopted,
            slot=self.adopted.slots.first(),
        )

    def re_accept(self, contributor):
        contributor.states.readd(save=True)

    def test_join(self):
        super().test_join()
        self.assertEqual(self.synced_participant.registration.answer, self.motivation)
        self.assertIsInstance(self.synced_participant, DateParticipant)

        owner_subject = (
            f'A participant has registered for a time slot for your activity "{self.model.title}"'
        )
        owner_mails = [
            message for message in mail.outbox
            if message.to == [self.model.owner.email] and message.subject == owner_subject
        ]
        self.assertEqual(len(owner_mails), 1)

        supplier_slot = self.synced_participant.slot
        self.assertEqual(
            supplier_slot,
            ActivityPubModel.objects.from_iri(
                self.slot_iri
            ).origin
        )

        self.assertEqual(supplier_slot.contributor_count, 1)

        event = self.model.activity_pub_model
        sub_event = event.sub_event.order_by('start_time', 'id').first()
        self.assertIsNotNone(sub_event)
        self.assertEqual(
            sub_event.contributor_count,
            [{'count': 1, 'source': self.follow.actor.pub_url}]
        )

        with LocalTenant(self.consumer):
            consumer_slot = self.adopted.slots.order_by('start', 'id').first()
            consumer_slot.origin.refresh_from_db()
            self.assertEqual(
                consumer_slot.origin.contributor_count,
                [{'count': 1, 'source': self.follow.actor.pub_url}]
            )

    def test_join_without_registration(self):
        self.test_adopt()

        with LocalTenant(self.consumer):
            self.join_without_registration()
            self.email = self.participant.user.email
            self.adopted.origin.refresh_from_db()
            self.assertEqual(
                next(
                    item for item in self.adopted.origin.contributor_count
                    if item['source'] == get_platform_actor().pub_url
                )['count'],
                1
            )

        self.synced_participant = self.participant_factory._meta.model.objects.get()

        self.assertEqual(
            self.email, self.synced_participant.remote_user.email
        )

        self.assertEqual(
            self.synced_participant.status, self.expected_participant_status
        )

        self.assertIsInstance(self.synced_participant, DateParticipant)
        self.assertEqual(
            self.synced_participant.slot,
            self.model.slots.order_by('start', 'id').first(),
        )

        supplier_slot = self.synced_participant.slot
        self.assertEqual(supplier_slot.contributor_count, 1)

        event = self.model.activity_pub_model
        sub_event = event.sub_event.order_by('start_time', 'id').first()
        self.assertIsNotNone(sub_event)
        self.assertEqual(
            sub_event.contributor_count,
            [{'count': 1, 'source': self.follow.actor.pub_url}]
        )

        with LocalTenant(self.consumer):
            consumer_slot = self.adopted.slots.order_by('start', 'id').first()
            consumer_slot.origin.refresh_from_db()
            self.assertEqual(
                consumer_slot.origin.contributor_count,
                [{'count': 1, 'source': self.follow.actor.pub_url}]
            )

    def test_join_additional_slot(self):
        self.test_join()

        with LocalTenant(self.consumer):
            second_slot = self.adopted.slots.order_by('start', 'id')[1]
            DateParticipantFactory.create(
                activity=self.adopted,
                slot=second_slot,
                registration=self.participant.registration,
                user=self.participant.user,
            )

        participants = DateParticipant.objects.filter(
            activity=self.model,
            remote_user=self.synced_participant.remote_user,
        ).order_by('slot__start', 'slot__id')
        self.assertEqual(participants.count(), 2)
        self.assertEqual(
            list(participants.values_list('slot_id', flat=True)),
            list(self.model.slots.order_by('start', 'id').values_list('id', flat=True)[:2]),
        )
        self.assertEqual(
            participants.first().registration_id,
            participants.last().registration_id,
        )

        second_supplier_slot = self.model.slots.order_by('start', 'id')[1]
        self.assertEqual(second_supplier_slot.contributor_count, 1)

    def test_cancel_slot_supplier(self):
        self.test_adopt()

        slot = self.model.slots.order_by('start', 'id').first()

        with httmock.HTTMock(image_mock):
            slot.states.cancel(save=True)

        self.assertStatus(slot, 'cancelled')
        self.assertStatus(self.model, 'open')

        with LocalTenant(self.consumer):
            consumer_slots = self.adopted.slots.order_by('start', 'id')
            self.assertStatus(consumer_slots[0], 'cancelled')
            self.assertStatus(consumer_slots[1], 'open')
            self.assertStatus(consumer_slots[2], 'open')

            self.adopted.refresh_from_db()
            self.assertStatus(self.adopted, 'open')

    def test_update_slot_title(self):
        self.test_adopt()

        slot = self.model.slots.order_by('start', 'id').first()
        slot.title = 'Some new slot title'
        slot.save()

        with LocalTenant(self.consumer):
            adopted_slot = self.adopted.slots.order_by('start', 'id').first()
            self.assertEqual(adopted_slot.title, 'Some new slot title')

    def test_update_slot_capacity(self):
        self.test_adopt()

        slot = self.model.slots.order_by('start', 'id').first()
        slot.capacity = 42
        slot.save()

        with LocalTenant(self.consumer):
            adopted_slot = self.adopted.slots.order_by('start', 'id').first()
            self.assertEqual(adopted_slot.capacity, 42)

    def test_add_slot(self):
        self.test_adopt()

        response = self.json_api_client.post(
            reverse('date-slot-list'),
            json.dumps({
                'data': {
                    'type': 'activities/time-based/date-slots',
                    'attributes': {
                        'start': (now() + timedelta(days=5)).isoformat(),
                        'duration': '02:00',
                        'is-online': True,
                        'title': 'A new slot',
                    },
                    'relationships': {
                        'activity': {
                            'data': {
                                'type': 'activities/time-based/dates',
                                'id': self.model.pk
                            }
                        }
                    }
                }
            }),
            user=self.user,
        )
        self.assertEqual(response.status_code, 201, response.content)

        self.assertEqual(self.model.slots.count(), 4)
        with LocalTenant(self.consumer):
            self.assertEqual(self.adopted.slots.count(), 4)

    def test_add_slot_with_location(self):
        self.test_adopt()
        location = GeolocationFactory.create(country=self.country)

        with mock.patch.object(Geolocation, 'save', _geolocation_save_skip_mapbox):
            slot = DateActivitySlotFactory.create(
                activity=self.model,
                location=location,
                is_online=False,
            )

        self.assertEqual(slot.status, 'open')
        with LocalTenant(self.consumer):
            self.assertEqual(self.adopted.slots.count(), 4)

    def test_join_with_review(self):
        self.test_adopt()
        self.model.review = True
        self.model.save()

        with LocalTenant(self.consumer):
            self.join()

        self.synced_participant = self.participant_factory._meta.model.objects.get()
        self.assertEqual(self.synced_participant.status, 'new')
        self.assertEqual(self.synced_participant.registration.status, 'new')
        self.assertEqual(
            self.synced_participant.slot,
            self.model.slots.order_by('start', 'id').first(),
        )

        owner_subject = f'You have a new application for your activity "{self.model.title}" 🎉'
        owner_mails = [
            message for message in mail.outbox
            if message.to == [self.model.owner.email] and message.subject == owner_subject
        ]
        self.assertEqual(len(owner_mails), 1)
        self.assertIn(
            self.synced_participant.remote_user.full_name, owner_mails[0].body
        )

        slot_subject = (
            f'A participant has registered for a time slot for your activity "{self.model.title}"'
        )
        self.assertFalse(
            [message for message in mail.outbox if message.subject == slot_subject]
        )

    def test_rejoin_with_review(self):
        self.test_adopt()
        self.model.review = True
        self.model.save()

        with LocalTenant(self.consumer):
            self.adopted.review = True
            self.adopted.save()
            self.join()

        self.synced_participant = self.participant_factory._meta.model.objects.get()
        self.assertEqual(self.synced_participant.status, 'new')

        with LocalTenant(self.consumer):
            self.participant.states.withdraw(save=True)

        self.synced_participant.refresh_from_db()
        self.assertEqual(self.synced_participant.status, 'withdrawn')

        with LocalTenant(self.consumer):
            self.participant.states.reapply(save=True)
            self.assertStatus(self.participant, 'new')

        self.synced_participant.refresh_from_db()
        self.assertEqual(self.synced_participant.status, 'new')
        self.assertEqual(self.synced_participant.registration.status, 'new')

        self.synced_participant.registration.states.accept(save=True)
        with LocalTenant(self.consumer):
            self.participant.refresh_from_db()
            self.participant.registration.refresh_from_db()
            self.assertStatus(self.participant, 'accepted')
            self.assertStatus(self.participant.registration, 'accepted')

    def test_rejoin_after_remove_consumer(self):
        self.test_remove_consumer()

        with LocalTenant(self.consumer):
            self.assertIn(
                'reapply',
                [t.field for t in self.participant.states.possible_transitions(user=self.participant.user)]
            )
            self.participant.states.reapply(save=True)
            self.assertStatus(self.participant, 'accepted')

        self.synced_participant.refresh_from_db()
        self.assertStatus(self.synced_participant, 'accepted')

    def test_join_with_slot_location(self):
        location = GeolocationFactory.create(country=self.country)

        def create(**kwargs):
            ActivityPubTestCase.create(self, slots=[], organization=None, **kwargs)
            DateActivitySlotFactory.create_batch(
                3,
                activity=self.model,
                location=location,
                is_online=False,
            )
            self.submit()

        self.create = create
        with mock.patch.object(
            Geolocation, 'save', _geolocation_save_skip_mapbox
        ):
            self.test_join()

    def test_sync_shared_slot_location(self):
        location = GeolocationFactory.create(country=self.country)
        self.model = self.factory.create(
            owner=self.user,
            initiative=None,
            image=ImageFactory.create(),
            slots=[],
            organization=None,
        )
        DateActivitySlotFactory.create_batch(
            2,
            activity=self.model,
            location=location,
            is_online=False,
        )

        event = adapter.sync(self.model)

        self.assertEqual(Place.objects.filter(origin=location).count(), 1)
        places = {
            sub_event.location_id
            for sub_event in event.sub_event.all()
            if sub_event.location_id
        }
        self.assertEqual(len(places), 1)
        self.assertEqual(event.sub_event.count(), 2)


@override_settings(
    MAPBOX_API_KEY=None
)
class LinkedSingleSlotDateActivityTestCase(LinkTestCase, BluebottleTestCase):
    factory = DateActivityFactory

    def create(self, **kwargs):
        super().create(slots=[], **kwargs)

        DateActivitySlotFactory.create_batch(
            1,
            activity=self.model,
            location=GeolocationFactory.create(country=self.country),
        )

        self.submit()


class TemplateSingleSlotDateActivityTestCase(TemplateTestCase, BluebottleTestCase):
    factory = DateActivityFactory

    def create(self, **kwargs):
        super().create(slots=[], **kwargs)

        DateActivitySlotFactory.create_batch(
            1,
            activity=self.model,
            location=GeolocationFactory.create(country=self.country),
        )

        self.submit()

    def test_publish(self):
        super().test_publish()
        with LocalTenant(self.consumer):
            self.assertEqual(self.event.sub_event.count(), 1)

    def test_adopt(self):
        super().test_adopt()

        with LocalTenant(self.consumer):
            self.assertEqual(self.adopted.slots.count(), 1)


@override_settings(
    MAPBOX_API_KEY=None
)
class LinkCollectActivityTestCase(LinkTestCase, BluebottleTestCase):
    factory = CollectActivityFactory
    activity_type = 'collect'

    def create(self):
        super().create(
            location=GeolocationFactory.create(country=self.country),
            location_hint='ring rtop bell',
            start=(datetime.now() + timedelta(days=10)).date(),
            end=(datetime.now() + timedelta(days=20)).date(),
            collect_type=CollectTypeFactory.create(),
            organization=None
        )
        self.submit()

    def test_update_collect_type(self):
        self.test_link()

        with httmock.HTTMock(image_mock):
            new_collect_type = CollectTypeFactory.create()
            self.model.collect_type = new_collect_type
            self.model.save()

        with LocalTenant(self.consumer):
            link = LinkedActivity.objects.get()
            self.assertIsNotNone(link)


class TemplateCollectActivityTestCase(TemplateTestCase, BluebottleTestCase):
    factory = CollectActivityFactory

    def create(self):
        super().create(
            location=GeolocationFactory.create(country=self.country),
            start=(datetime.now() + timedelta(days=10)).date(),
            end=(datetime.now() + timedelta(days=20)).date(),
            collect_type=CollectTypeFactory.create(),
            organization=None
        )
        self.submit()

    def test_publish(self):
        super().test_publish()

        with LocalTenant(self.consumer):
            self.assertEqual(self.event.start_time.date(), self.model.start)
            self.assertEqual(self.event.end_time.date(), self.model.end)

    def test_adopt(self):
        super().test_adopt()

        self.assertEqual(self.adopted.start, self.model.start)
        self.assertEqual(self.adopted.end, self.model.end)
        self.assertEqual(self.adopted.collect_type.name, self.model.collect_type.name)
        if self.model.location:
            self.assertEqual(
                self.adopted.location.position,
                self.model.location.position
            )


class SyncTeamScheduleActivityTestCase(SyncTestCase, BluebottleTestCase):
    factory = ScheduleActivityFactory
    expected_participant_status = 'accepted'
    removed_status = 'removed'

    def assert_consumer_participants_cancelled(self):
        teams = self.adopted.teams.all()
        self.assertTrue(teams)
        for team in teams:
            self.assertStatus(team, 'cancelled')
            for member in team.team_members.all():
                self.assertStatus(member, 'cancelled')

    def assert_supplier_participants_cancelled(self):
        teams = self.model.teams.all()
        self.assertTrue(teams)
        for team in teams:
            self.assertStatus(team, 'withdrawn')
            for member in team.team_members.all():
                self.assertStatus(member, 'withdrawn')

        for participant in self.get_participants(self.model):
            self.assertStatus(participant, 'withdrawn')

    def create(self, **kwargs):
        super().create(
            location=GeolocationFactory.create(country=self.country),
            organization=None,
            team_activity='teams',
            **kwargs
        )
        self.submit()

    def test_adopt(self):
        super().test_adopt()
        self.assertEqual(self.adopted.team_activity, 'teams')
        self.assertEqual(self.event.participation_mode, 'TeamParticipationMode')

    def join(self):
        self.captain = BlueBottleUserFactory.create()
        self.team = TeamFactory.create(
            activity=self.adopted,
            user=self.captain,
        )
        self.participant = self.team.registration

    def re_accept(self, contributor):

        contributor.teams.get().states.readd(save=True)

    def test_reaccept_supplier(self):
        self.test_remove_supplier()

        self.re_accept(self.synced_participant)

        with LocalTenant(self.consumer):
            self.participant.refresh_from_db()
            self.assertStatus(self.participant, self.expected_participant_status)

    def test_reaccept_consumer(self):
        self.test_remove_consumer()
        with LocalTenant(self.consumer):
            self.re_accept(self.participant)
            self.assertStatus(self.team, self.expected_participant_status)

        self.synced_participant.refresh_from_db()
        self.assertStatus(self.synced_team, self.expected_participant_status)

    def test_withdraw_captain(self):
        self.test_join()

        with LocalTenant(self.consumer):
            member = self.team.team_members.get()
            member.states.withdraw(save=True)

            self.assertEqual(member.status, 'withdrawn')
            self.team.refresh_from_db()
            self.adopted.refresh_from_db()
            self.assertEqual(self.team.status, 'accepted')

        self.synced_registration = TeamScheduleRegistration.objects.get()
        self.synced_team = Team.objects.get()
        self.assertEqual(self.team.status, 'accepted')
        synced_member = self.synced_team.team_members.get()
        self.assertEqual(synced_member.status, 'withdrawn')

    def test_join_after_registration(self):
        self.test_adopt()

        with LocalTenant(self.consumer):
            mail.outbox = []
            captain = BlueBottleUserFactory.create()
            self.participant = TeamScheduleRegistrationFactory.create(
                activity=self.adopted,
                user=captain,
                as_user=captain
            )
            team = TeamFactory.create(
                activity=self.adopted,
                user=captain,
                registration=self.participant,
            )
            self.email = captain.email
            self.participant.refresh_from_db()
            team.refresh_from_db()
            self.assertEqual(self.participant.status, 'accepted')
            self.assertEqual(team.status, 'accepted')
            self.assert_activity_manager_not_notified()

            self.adopted.origin.refresh_from_db()
            self.assertEqual(
                self.adopted.origin.contributor_count,
                [{'count': 1, 'source': self.follow.actor.pub_url}]
            )

        self.synced_registration = TeamScheduleRegistration.objects.get()
        self.synced_team = Team.objects.get()

        self.assertEqual(self.email, self.synced_registration.remote_user.email)
        self.assertEqual(self.synced_registration.status, self.expected_participant_status)
        self.assertEqual(self.synced_team.remote_user.email, self.email)
        self.assertEqual(self.synced_team.team_members.count(), 1)
        self.assertIsNone(self.synced_team.user)
        self.synced_participant = self.synced_registration

    def test_join(self):
        self.test_adopt()

        with LocalTenant(self.consumer):
            mail.outbox = []
            self.join()
            self.email = self.captain.email
            self.assert_activity_manager_not_notified()

            self.adopted.origin.refresh_from_db()
            self.assertEqual(
                self.adopted.origin.contributor_count,
                [{'count': 1, 'source': self.follow.actor.pub_url}]
            )

        self.synced_registration = TeamScheduleRegistration.objects.get()
        self.synced_team = Team.objects.get()

        self.assertEqual(self.email, self.synced_registration.remote_user.email)
        self.assertEqual(self.synced_registration.status, self.expected_participant_status)
        self.assertEqual(self.synced_team.remote_user.email, self.email)
        self.assertEqual(self.synced_team.team_members.count(), 1)
        self.assertIsNone(self.synced_team.user)
        self.synced_participant = self.synced_registration

    def test_update_participant(self):
        self.test_join()

        with LocalTenant(self.consumer):
            user = self.captain
            user.first_name = 'New first name'
            user.save()

        remote_user = self.synced_registration.remote_user
        remote_user.refresh_from_db()
        self.assertEqual(remote_user.first_name, 'New first name')

    def test_leave(self):
        self.test_team_withdraw()

    def test_rejoin(self):
        self.test_team_withdraw()
        mail.outbox = []

        with LocalTenant(self.consumer):
            self.team.refresh_from_db()
            self.team.states.rejoin(save=True)
            self.participant.refresh_from_db()
            self.adopted.origin.refresh_from_db()
            self.assertEqual(
                self.adopted.origin.contributor_count,
                [{'count': 1, 'source': self.follow.actor.pub_url}]
            )
            self.assertEqual(self.team.status, 'accepted')
            self.assertEqual(self.participant.status, 'accepted')

        self.synced_team.refresh_from_db()
        self.synced_registration.refresh_from_db()
        self.assertEqual(self.synced_team.status, 'accepted')
        self.assertEqual(
            self.synced_registration.status, self.expected_participant_status
        )
        self.assertEqual(
            self.synced_team.team_members.filter(status='active').count(), 1
        )

        self.assert_activity_manager_not_notified()

    def test_rejoin_with_member(self):
        self.test_member_join()

        with LocalTenant(self.consumer):
            self.team.states.withdraw(save=True)

        self.synced_team.refresh_from_db()
        self.assertEqual(self.synced_team.status, 'withdrawn')
        self.assertEqual(self.synced_team.team_members.filter(status='active').count(), 0)

        mail.outbox = []

        with LocalTenant(self.consumer):
            self.team.refresh_from_db()
            self.team.states.rejoin(save=True)
            self.assertEqual(self.team.status, 'accepted')
            self.assertEqual(self.team.team_members.filter(status='active').count(), 2)
            # Only the join of the member itself: rejoining the team does not send member joins
            self.assertEqual(
                len([join for join in Join.objects.all() if isinstance(join, TeamMemberJoin)]), 1
            )

        self.synced_team.refresh_from_db()
        self.assertEqual(self.synced_team.status, 'accepted')
        self.assertEqual(self.synced_team.team_members.filter(status='active').count(), 2)

        self.assert_activity_manager_not_notified()

    def test_remove_supplier(self):
        self.test_member_join()
        mail.outbox = []

        self.synced_team.states.remove(save=True)
        self.assertStatus(self.synced_team, self.removed_status)
        self.assertEqual(len(Remove.objects.all()), 1)

        with LocalTenant(self.consumer):
            self.assertEqual(len(Remove.objects.all()), 1)
            self.team.refresh_from_db()
            self.assertStatus(self.team, self.removed_status)

        self.assert_activity_manager_not_notified()

    def test_readd_supplier(self):
        self.test_remove_supplier()
        mail.outbox = []

        self.synced_team.states.readd(save=True)
        self.assertStatus(self.synced_team, 'accepted')
        self.assertEqual(len(Join.objects.all()), 3)
        self.assertEqual(
            len([join for join in Join.objects.all() if isinstance(join, TeamMemberJoin)]), 1
        )
        self.assertEqual(
            self.synced_team.team_members.filter(status='active').count(), 2
        )

        with LocalTenant(self.consumer):
            self.assertEqual(len(Join.objects.filter(object=self.adopted.origin)), 2)
            self.team.refresh_from_db()
            self.assertStatus(self.team, 'accepted')
            self.assertEqual(self.team.team_members.filter(status='active').count(), 2)

        self.assert_activity_manager_not_notified()

    def test_remove_consumer(self):
        self.test_member_join()
        mail.outbox = []

        with LocalTenant(self.consumer):
            self.team.refresh_from_db()
            self.team.states.remove(save=True)
            self.assertEqual(self.team.status, self.removed_status)
            self.assertEqual(len(Remove.objects.all()), 1)

        self.synced_team.refresh_from_db()
        self.assertStatus(self.synced_team, self.removed_status)
        self.assertEqual(len(Remove.objects.all()), 1)

        self.assert_activity_manager_not_notified()

    def test_join_full(self):
        self.test_adopt()
        self.model.capacity = 1
        self.model.save()

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            self.assertEqual(self.adopted.capacity, 1)
            self.join()

        self.model.refresh_from_db()
        self.assertStatus(self.model, 'full')

        with LocalTenant(self.consumer):
            self.adopted.refresh_from_db()
            self.assertStatus(self.adopted, 'full')

    def test_join_with_review(self):
        self.test_adopt()
        self.model.review = True
        self.model.save()

        with LocalTenant(self.consumer):
            self.join()

        self.synced_registration = TeamScheduleRegistration.objects.get()
        self.synced_team = Team.objects.get()
        self.assertEqual(self.synced_registration.status, 'new')
        self.assertEqual(self.synced_team.status, 'new')

        with LocalTenant(self.consumer):
            self.team.refresh_from_db()
            self.participant.refresh_from_db()
            self.assertEqual(self.participant.status, 'new')
            self.assertEqual(self.team.status, 'new')

    def test_accept_registration(self):
        self.test_join_with_review()
        self.synced_registration.states.accept(save=True)

        with LocalTenant(self.consumer):
            self.participant.refresh_from_db()
            self.team.refresh_from_db()
            self.assertEqual(self.participant.status, 'accepted')
            self.assertEqual(self.team.status, 'accepted')

    def test_reject_registration(self):
        self.test_join_with_review()
        self.synced_registration.states.reject(save=True)

        with LocalTenant(self.consumer):
            self.participant.refresh_from_db()
            self.team.refresh_from_db()
            self.assertEqual(self.participant.status, 'rejected')
            self.assertEqual(self.team.status, 'rejected')

    def test_member_join(self):
        self.test_join()
        self.assertEqual(TeamMember.objects.count(), 1)
        with LocalTenant(self.consumer):
            member = BlueBottleUserFactory.create()
            self.team_member = TeamMemberFactory.create(
                team=self.team,
                user=member,
            )
            self.assertEqual(self.team.team_members.count(), 2)

        self.assertEqual(TeamMember.objects.count(), 2)
        self.remote_member = TeamMember.objects.exclude(
            remote_user=self.synced_team.remote_user
        ).get()
        self.assertEqual(self.remote_member.remote_user.email, member.email)

    def test_member_remove(self):
        self.test_member_join()
        with LocalTenant(self.consumer):
            self.team_member.states.remove(save=True)
            self.assertEqual(self.team.team_members.filter(status='active').count(), 1)

        self.remote_member.refresh_from_db()
        self.assertEqual(self.remote_member.status, 'removed')

    def test_member_remove_supplier(self):
        self.test_member_join()

        self.remote_member.states.remove(save=True)
        self.assertEqual(self.remote_member.status, 'removed')

        with LocalTenant(self.consumer):
            self.team_member.refresh_from_db()
            self.assertEqual(self.team_member.status, 'removed')

    def test_schedule(self):
        self.test_join()

        slot = self.synced_team.slots.get()
        slot.start = datetime.now(get_current_timezone()) + timedelta(days=10)
        slot.duration = timedelta(hours=10)
        slot.location = GeolocationFactory.create(country=self.country)
        slot.is_online = False
        slot.save()

        with LocalTenant(self.consumer):
            self.team.refresh_from_db()
            participant = self.team.team_members.get().participants.get()
            consumer_slot = self.team.slots.order_by('pk').first()
            self.assertEqual(self.team.slots.count(), 1)
            self.assertEqual(self.team.status, 'scheduled')
            self.assertEqual(consumer_slot.status, 'scheduled')
            self.assertEqual(consumer_slot.start, slot.start)
            self.assertEqual(consumer_slot.duration, slot.duration)
            self.assertIsNotNone(consumer_slot.location)
            self.assertEqual(participant.status, 'scheduled')
            self.assertEqual(participant.slot_id, consumer_slot.pk)
            self.assertEqual(participant.slot.start, slot.start)

    def test_member_withdraw(self):
        self.test_member_join()

        with LocalTenant(self.consumer):
            self.team_member.states.withdraw(save=True)

        remote_member = TeamMember.objects.exclude(
            remote_user=self.synced_team.remote_user
        ).get()
        remote_member.refresh_from_db()
        self.assertEqual(remote_member.status, 'withdrawn')

    def test_member_reapply(self):
        self.test_member_withdraw()

        with LocalTenant(self.consumer):
            self.team_member.refresh_from_db()
            self.team_member.states.reapply(save=True)
            self.assertEqual(self.team_member.status, 'active')

        remote_member = TeamMember.objects.exclude(
            remote_user=self.synced_team.remote_user
        ).get()
        remote_member.refresh_from_db()
        self.assertEqual(remote_member.status, 'active')

    def test_team_withdraw(self):
        self.test_join()
        mail.outbox = []

        with LocalTenant(self.consumer):
            self.team.states.withdraw(save=True)
            self.adopted.origin.refresh_from_db()
            self.assertEqual(self.adopted.origin.contributor_count, [])

        self.synced_team.refresh_from_db()
        self.synced_registration.refresh_from_db()
        self.assertEqual(self.synced_team.status, 'withdrawn')
        self.assertEqual(self.synced_registration.status, 'withdrawn')

        self.assert_activity_manager_not_notified()
