from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import urlparse
from operator import attrgetter
from io import BytesIO

import mock
import httmock

from django.test import RequestFactory
from django.utils.timezone import get_current_timezone
from requests import Response

from bluebottle.cms.models import SitePlatformSettings

from bluebottle.activity_pub.renderers import JSONLDRenderer
from bluebottle.activity_pub.models import (
    Accept, ActivityPubModel, Follow, ImpactMeasurement, Inbox, Outbox, PublicKey, Valuation,
    Organization as ActivityPubOrganization,
)
from bluebottle.activity_pub.serializers import json_api
from bluebottle.activity_pub.serializers.base import ActivityPubSerializer
from bluebottle.activity_pub.tests.factories import (
    DoGoodEventFactory, InboxFactory, OrganizationFactory, FollowFactory, GoodDeedFactory,
    CrowdFundingFactory
)
from bluebottle.test.factory_models.accounts import BlueBottleUserFactory
from bluebottle.test.factory_models.organizations import (
    OrganizationFactory as BluebottleOrganizationFactory
)
from bluebottle.test.utils import BluebottleTestCase
from django.contrib.gis.geos import Point
from django.test.utils import override_settings

from bluebottle.activity_links.serializers import LinkedLocationSerializer
from bluebottle.activity_pub.adapters import adapter
from bluebottle.activity_pub.serializers.federated_activities import (
    FederatedFundingSerializer,
    LocationSerializer,
)
from bluebottle.activity_pub.serializers.json_ld import (
    CrowdFundingSerializer
)
from bluebottle.funding.tests.factories import FundingFactory
from bluebottle.geo.models import GeoFeature, Geolocation
from bluebottle.geo.tests.mapbox_fixtures import MAPBOX_V6_ADDRESS_FEATURE
from bluebottle.test.factory_models.geo import CountryFactory, GeolocationFactory


renderer = JSONLDRenderer()


class JSONLDSerializerTestCase:
    mocks = []

    def setUp(self):
        site_settings = SitePlatformSettings.load()
        site_settings.share_activities = ['supplier', 'consumer']
        site_settings.save()

        with open('./bluebottle/cms/tests/test_images/upload.png', 'rb') as image_file:
            self.mock_image_response = Response()
            self.mock_image_response.raw = BytesIO(image_file.read())
            self.mock_image_response.status_code = 200

    @property
    def context(self):
        request = RequestFactory().get('/')
        request.user = BlueBottleUserFactory.create()

        return {'request': request}

    def test_to_representation(self):
        self.instance = self.factory.create()
        serializer = ActivityPubSerializer(instance=self.instance, context=self.context)

        representation = serializer.data

        self.assertEqual(
            representation['type'], self.factory._meta.model.__name__
        )

        for field in self.fields:
            expected = attrgetter(field)(self.instance)
            if isinstance(expected, ActivityPubModel):
                item = representation[field]

                if isinstance(item, dict):
                    item = item['id']

                self.assertEqual(
                    item,
                    expected.pub_url
                )
            else:
                if isinstance(expected, datetime):
                    expected = expected.astimezone(get_current_timezone()).isoformat()

                self.assertEqual(
                    representation[field],
                    expected
                )

    def test_create(self):
        with httmock.HTTMock(*self.mocks):
            serializer = ActivityPubSerializer(data=self.data, context=self.context)
            serializer.is_valid()
            self.assertTrue(serializer.is_valid())

        self.instance = serializer.save()
        self.check(serializer)

    def check(self, serializer):
        for field in self.fields:
            expected = attrgetter(field)(self.instance)
            data = serializer.initial_data[field]
            if isinstance(expected, ActivityPubModel):
                expected = expected.pub_url
                if isinstance(data, dict) and 'id' in data:
                    data = data['id']

            if isinstance(expected, datetime):
                expected = expected.astimezone(get_current_timezone()).isoformat()

            self.assertEqual(data, expected)

    def test_update(self):
        self.test_create()
        self.update()

        with httmock.HTTMock(*self.mocks):
            serializer = ActivityPubSerializer(
                data=self.data, instance=self.instance, context=self.context
            )
            self.assertTrue(serializer.is_valid())

        with mock.patch('bluebottle.activity_pub.tasks.publish_to_recipient.delay_on_commit'):
            serializer.save()

        self.instance.refresh_from_db()
        self.check(serializer)


class OrganizationSerializerTestCase(JSONLDSerializerTestCase, BluebottleTestCase):
    factory = OrganizationFactory
    fields = ['name', 'content', 'summary', 'outbox', 'inbox']

    def setUp(self):
        self.data = {
            'type': 'Organization',
            'id': 'http://example.com/api/json-ld/organization/35',
            'inbox': 'http://example.com/api/json-ld/inbox/32',
            'outbox': 'http://example.com/api/json-ld/outbox/33',
            'public_key': {
                'id': 'http://example.com/api/json-ld/publickey/34',
                'public_key_pem': 'some-pem-data'
            },
            'name': 'Organization name',
            'summary': 'Organization summart',
            'content': 'Organization content',
        }
        super().setUp()

    def update(self):
        self.data['name'] = 'new name'
        self.data['public_key']['public_key_pem'] = 'new public_key'

    def test_create_existing_relations(self):
        Inbox(iri=self.data['inbox']).save()
        Outbox(iri=self.data['outbox']).save()
        PublicKey(
            iri=self.data['public_key'],
            public_key_pem=self.data['public_key']['public_key_pem']
        ).save()

        self.test_create()

    def test_create_with_request_auth(self):
        source_org = OrganizationFactory.create()
        request = RequestFactory().get('/')
        request.auth = source_org
        with httmock.HTTMock(*self.mocks):
            serializer = ActivityPubSerializer(
                data=self.data,
                context={'request': request},
            )
            self.assertTrue(serializer.is_valid(), serializer.errors)
            organization = serializer.save()
        self.assertEqual(organization.name, self.data['name'])


def mock_resource(model):
    @httmock.urlmatch(method="GET", path=urlparse(model.iri).path)
    def mocked_resource(url, request):
        data = ActivityPubSerializer(instance=model).data

        return {
            'content': renderer.render(data),
            'status_code': 200,
            'headers': {'content-type': 'application/ld+json'}
        }

    return mocked_resource


class FollowSerializerTestCase(JSONLDSerializerTestCase, BluebottleTestCase):
    factory = FollowFactory
    fields = ['actor', 'object', 'adoption_type']

    def setUp(self):
        self.actor = OrganizationFactory.create(
            iri='http://example.com/api/json-ld/actor/32',
            inbox=InboxFactory.create(
                iri='http://example.com/api/json-ld/inbox/32'
            )
        )

        self.object = OrganizationFactory.create(
            iri='http://example.com/api/json-ld/actor/33'
        )

        self.next_object = OrganizationFactory.create(
            iri='http://example.com/api/json-ld/actor/34'
        )

        self.data = {
            'type': 'Follow',
            'id': 'http://example.com/api/json-ld/follow/35',
            'actor': self.actor.iri,
            'object': self.object.iri,
            'adoption_type': 'clone',
        }
        super().setUp()

    @property
    def mocks(self):
        return [mock_resource(model) for model in [self.actor, self.object, self.next_object]]

    def update(self):
        self.data['object'] = self.next_object.iri


@override_settings(MAPBOX_API_KEY=None)
class ShareActivityGeofeatureLocationTestCase(BluebottleTestCase):
    def setUp(self):
        SitePlatformSettings.objects.create(
            share_activities=['supplier', 'consumer']
        )
        self.country = CountryFactory.create(alpha2_code='NL')

    @property
    def context(self):
        request = RequestFactory().get('/')
        request.user = BlueBottleUserFactory.create()
        return {'request': request}

    def create_geofeature(self, mapbox_id, feature_type, name, place_name=None):
        feature = GeoFeature.objects.create(
            mapbox_id=mapbox_id,
            feature_type=feature_type,
        )
        feature.set_current_language('en')
        feature.name = name
        feature.place_name = place_name or name
        feature.save()
        return feature

    def create_geolocation_from_geofeatures(self, primary=None, extra=None, mapbox_id=None):
        place = primary or self.create_geofeature(
            'dXJu-test-amsterdam-place',
            'place',
            'Amsterdam',
            'Amsterdam, Netherlands',
        )
        geolocation = Geolocation(
            country=self.country,
            position=Point(4.9, 52.37),
            formatted_address=None,
            locality=None,
            street=None,
            street_number=None,
            postal_code=None,
            mapbox_id=mapbox_id if mapbox_id is not None else place.mapbox_id,
            geofeature=place,
        )
        geolocation.save(skip_mapbox_sync=True)
        geolocation.geofeatures.add(place, *(extra or []))
        return geolocation, place

    def test_share_funding_uses_geofeature_when_address_fields_are_empty(self):
        geolocation, place = self.create_geolocation_from_geofeatures()
        funding = FundingFactory.create(impact_location=geolocation)

        federated_data = FederatedFundingSerializer(
            instance=funding,
            context=self.context,
        ).data
        location = federated_data['location']
        self.assertEqual(location['name'], place.place_name)
        self.assertEqual(location['place_type'], 'city')
        self.assertEqual(location['address']['locality'], 'Amsterdam')
        self.assertEqual(location['address']['country'], 'NL')
        self.assertEqual(
            location['identifier'],
            [{
                'type': 'PropertyValue',
                'propertyID': 'mapbox-feature-id',
                'value': place.mapbox_id,
            }]
        )

        feature_count = GeoFeature.objects.count()
        activity_pub_serializer = CrowdFundingSerializer(
            data=federated_data,
            context=self.context,
        )
        self.assertTrue(activity_pub_serializer.is_valid(raise_exception=True))

        event = adapter.sync(funding)
        self.assertEqual(event.location.name, place.place_name)
        self.assertEqual(event.location.place_type, 'city')
        self.assertEqual(event.location.latitude, geolocation.position.y)
        self.assertEqual(event.location.longitude, geolocation.position.x)
        self.assertEqual(event.location.address.locality, 'Amsterdam')
        self.assertEqual(
            event.location.identifier,
            [{
                'type': 'PropertyValue',
                'propertyID': 'mapbox-feature-id',
                'value': place.mapbox_id,
            }]
        )
        self.assertEqual(GeoFeature.objects.count(), feature_count)

    def test_share_geofeature_without_names_falls_back_to_address_fields(self):
        place = self.create_geofeature('dXJu-test-nameless', 'place', '')
        geolocation, place = self.create_geolocation_from_geofeatures(primary=place)
        geolocation.locality = 'Assendelft'
        geolocation.save(skip_mapbox_sync=True)
        funding = FundingFactory.create(impact_location=geolocation)

        event = adapter.sync(funding)
        self.assertEqual(event.location.name, 'Assendelft')

    def test_share_geofeature_without_place_name_uses_name(self):
        place = GeoFeature.objects.create(mapbox_id='dXJu-test-name-only', feature_type='place')
        place.set_current_language('en')
        place.name = 'Assendelft'
        place.place_name = ''
        place.save()
        geolocation, place = self.create_geolocation_from_geofeatures(primary=place)
        funding = FundingFactory.create(impact_location=geolocation)

        location = FederatedFundingSerializer(
            instance=funding,
            context=self.context,
        ).data['location']
        self.assertEqual(location['name'], 'Assendelft')

    def test_share_geofeature_without_names_or_address_uses_placeholder(self):
        place = self.create_geofeature('dXJu-test-nameless-2', 'place', '')
        geolocation, place = self.create_geolocation_from_geofeatures(primary=place)
        funding = FundingFactory.create(impact_location=geolocation)

        event = adapter.sync(funding)
        self.assertEqual(event.location.name, '-')

    def test_share_neighborhood_includes_parent_city(self):
        place = self.create_geofeature(
            'dXJu-test-amsterdam-place',
            'place',
            'Amsterdam',
            'Amsterdam, Netherlands',
        )
        neighborhood = self.create_geofeature(
            'dXJu-test-jordaan',
            'neighborhood',
            'Jordaan',
            'Jordaan, Amsterdam, Netherlands',
        )
        geolocation, _ = self.create_geolocation_from_geofeatures(
            primary=neighborhood,
            extra=[place],
        )
        funding = FundingFactory.create(impact_location=geolocation)

        location = FederatedFundingSerializer(
            instance=funding,
            context=self.context,
        ).data['location']
        self.assertEqual(location['place_type'], 'neighborhood')
        self.assertEqual(location['name'], neighborhood.place_name)
        self.assertEqual(location['address']['locality'], 'Amsterdam')

        event = adapter.sync(funding)
        self.assertEqual(event.location.place_type, 'neighborhood')
        self.assertEqual(event.location.address.locality, 'Amsterdam')

    def test_share_without_mapbox_id_omits_identifier(self):
        geolocation = Geolocation(
            country=self.country,
            position=Point(4.9, 52.37),
            locality='Amsterdam',
            mapbox_id=None,
        )
        geolocation.save(skip_mapbox_sync=True)
        funding = FundingFactory.create(impact_location=geolocation)

        location = FederatedFundingSerializer(
            instance=funding,
            context=self.context,
        ).data['location']
        self.assertIsNone(location['place_type'])
        self.assertEqual(location['identifier'], [])
        self.assertEqual(location['name'], 'Amsterdam')
        self.assertEqual(location['address']['locality'], 'Amsterdam')

    def test_share_column_based_location_keeps_address_fields(self):
        geolocation = GeolocationFactory.create(country=self.country)
        funding = FundingFactory.create(impact_location=geolocation)

        location = FederatedFundingSerializer(
            instance=funding,
            context=self.context,
        ).data['location']
        self.assertIsNone(location['place_type'])
        self.assertEqual(location['address']['locality'], geolocation.locality)
        self.assertEqual(
            location['identifier'],
            [{
                'type': 'PropertyValue',
                'propertyID': 'mapbox-feature-id',
                'value': geolocation.mapbox_id,
            }]
        )

    def test_linked_location_uses_name_when_locality_missing(self):
        serializer = LinkedLocationSerializer(data={
            'name': 'Amsterdam, Netherlands',
            'latitude': 52.37,
            'longitude': 4.9,
            'address': {
                'locality': None,
                'country': 'NL',
            },
        })
        self.assertTrue(serializer.is_valid(raise_exception=True))
        self.assertEqual(serializer.validated_data['locality'], 'Amsterdam, Netherlands')
        self.assertEqual(
            serializer.validated_data['formatted_address'],
            'Amsterdam, Netherlands',
        )

    def place_payload(self, mapbox_id, place_type='city', name='Amsterdam, Netherlands'):
        return {
            'id': 'https://example.com/place/1',
            'name': name,
            'place_type': place_type,
            'latitude': 52.37,
            'longitude': 4.9,
            'identifier': [{
                'type': 'PropertyValue',
                'propertyID': 'mapbox-feature-id',
                'value': mapbox_id,
            }],
            'address': {
                'id': 'https://example.com/address/1',
                'locality': 'Amsterdam',
                'country': 'NL',
            },
        }

    @override_settings(MAPBOX_API_KEY='test-token')
    @mock.patch('bluebottle.geo.mapbox.lookup_by_mapbox_id')
    def test_consume_place_syncs_mapbox_geofeatures(self, lookup):
        lookup.return_value = {'features': [MAPBOX_V6_ADDRESS_FEATURE]}
        mapbox_id = MAPBOX_V6_ADDRESS_FEATURE['properties']['mapbox_id']
        serializer = LocationSerializer(
            data=self.place_payload(mapbox_id, place_type='address', name='Ouddorp'),
            context=self.context,
        )
        self.assertTrue(serializer.is_valid(raise_exception=True))
        geolocation = serializer.save()

        lookup.assert_called()
        self.assertEqual(geolocation.mapbox_id, mapbox_id)
        self.assertEqual(geolocation.geofeature.feature_type, 'address')
        feature_types = set(geolocation.geofeatures.values_list('feature_type', flat=True))
        self.assertTrue({'address', 'place', 'country'}.issubset(feature_types))

    @override_settings(MAPBOX_API_KEY='test-token')
    @mock.patch('bluebottle.geo.mapbox.lookup_by_mapbox_id')
    def test_linked_location_syncs_mapbox_geofeatures(self, lookup):
        lookup.return_value = {'features': [MAPBOX_V6_ADDRESS_FEATURE]}
        mapbox_id = MAPBOX_V6_ADDRESS_FEATURE['properties']['mapbox_id']
        serializer = LinkedLocationSerializer(
            data=self.place_payload(mapbox_id, place_type='address', name='Ouddorp'),
        )
        self.assertTrue(serializer.is_valid(raise_exception=True))
        geolocation = Geolocation.objects.create(**serializer.validated_data)

        lookup.assert_called()
        self.assertEqual(geolocation.mapbox_id, mapbox_id)
        self.assertEqual(geolocation.geofeature.feature_type, 'address')
        self.assertEqual(geolocation.locality, 'Amsterdam')


class DoGoodEventSerializerTestCase(JSONLDSerializerTestCase, BluebottleTestCase):
    factory = DoGoodEventFactory
    fields = ['name', 'summary', 'start_time', 'end_time', 'image']

    def setUp(self):
        super().setUp()

        self.data = {
            'application_deadline': None,
            'duration': None,
            'end_time': None,
            'event_attendance_mode': None,
            'id': 'http://example.com/api/json-ld/do-good-event/1',
            'image': {
                'id': 'http://example.com/api/json-ld/image/1',
                'name': None,
                'url': 'https://dummyimage.com/352x72'
            },
            'join_mode': None,
            'location': None,
            'name': 'Character above memory.',
            'organization': {
                'content': 'Organization content',
                'icon': None,
                'id': 'http://example.com/api/json-ld/organization/1',
                'image': {
                    'id': 'http://example.com/api/json-ld/image/2',
                    'name': None,
                    'url': 'https://dummyimage.com/529x447'
                },
                'inbox': 'http://example.com/api/json-ld/inbox/1',
                'name': 'Organization name',
                'outbox': 'http://example.com/api/json-ld/outbox/1',
                'public_key': {
                    'id': 'http://example.com/api/json-ld/public-key/1',
                    'public_key_pem': 'public-key'
                },
                'summary': 'Organization summart'
            },
            'repetition_mode': None,
            'slot_mode': 'SetSlotMode',
            'start_time': None,
            'sub_event': [],
            'summary': 'summary',
            'type': 'DoGoodEvent',
            'url': 'http://example.com/activities/1'
        }

    def update(self):
        self.data['name'] = 'Some name'


class GoodDeedSerializerTest(JSONLDSerializerTestCase, BluebottleTestCase):
    factory = GoodDeedFactory
    fields = ['name', 'summary', 'start_time', 'end_time', 'image']

    def setUp(self):
        super().setUp()

        self.data = {
            'type': 'GoodDeed',
            'id': 'http://example.com/api/json-ld/good-deed/1',
            'name': 'Idea election.',
            'summary': 'Some summary',
            'image': {
                'id': 'http://example.com/api/json-ld/image/1',
                'url': 'https://placeimg.com/733/689/any',
                'name': None
            },
            'organization': {
                'id': 'http://example.com/api/json-ld/organization/1',
                'inbox': 'http://example.com/api/json-ld/inbox/1',
                'outbox': 'http://example.com/api/json-ld/outbox/1',
                'public_key': {
                    'id': 'http://example.com/api/json-ld/public-key/1',
                    'public_key_pem': 'public-key'
                },
                'name': 'ActivityPub Organization 0',
                'summary': 'Organization summarty',
                'content': 'Organization content',
                'image': {
                    'id': 'http://example.com/api/json-ld/image/2',
                    'url': 'https://picsum.photos/536/199',
                    'name': None
                },
                'icon': None},
            'url': 'http://example.com/activities/1',
            'start_time': '2026-04-24T10:45:28.569851+02:00',
            'end_time': '2026-04-25T10:45:28.569869+02:00'
        }

    def update(self):
        self.data['name'] = 'Some name'


class CrowdFundingSerializerTest(JSONLDSerializerTestCase, BluebottleTestCase):
    factory = CrowdFundingFactory

    fields = ['name', 'summary', 'start_time', 'end_time', 'image']

    def setUp(self):
        super().setUp()

        self.data = {
            'donated': '2000.00',
            'donated_currency': 'EUR',
            'end_time': '2026-04-25T11:36:12.151791+02:00',
            'id': 'http://example.com/api/json-ld/crowd-funding/1',
            'image': {
                'id': 'http://example.com/api/json-ld/image/1',
                'name': None,
                'url': 'https://placeimg.com/743/766/any'
            },
            'location': None,
            'name': 'name',
            'organization': {
                'content': 'content',
                'icon': None,
                'id': 'http://example.com/api/json-ld/organization/1',
                'image': {
                    'id': 'http://example.com/api/json-ld/image/1',
                    'name': None,
                    'url': 'https://placekitten.com/337/220'
                },
                'inbox': 'http://example.com/api/json-ld/inbox/1',
                'name': 'ActivityPub Organization 0',
                'outbox': 'http://example.com/api/json-ld/outbox/1',
                'public_key': {
                    'id': 'http://example.com/api/json-ld/public-key/1',
                    'public_key_pem': 'public-key',
                },
                'summary': 'summary'
            },
            'start_time': '2026-04-24T11:36:12.151754+02:00',
            'summary': 'Later add kid. Pull wrong effort minute.',
            'target': '5000.00',
            'target_currency': 'EUR',
            'type': 'CrowdFunding',
            'url': 'http://exampe.com/activities/1'
        }

    def update(self):
        self.data['name'] = 'Some name'


class JSONAPIImpactMeasurementSerializerTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()

        self.organization = BluebottleOrganizationFactory.create(name='Measuring organisation')

        self.measurement = ImpactMeasurement.objects.create(
            name='Q4 impact',
            published=datetime(2026, 12, 1, tzinfo=timezone.utc),
            attributed_to=adapter.sync(self.organization),
        )
        self.valuation = Valuation.objects.create(
            impact_measurement=self.measurement,
            about='http://metadata.un.org/sdg/13',
            value=Decimal('1250.50'),
            currency='EUR',
        )

    def test_data(self):
        data = json_api.ImpactMeasurementSerializer(self.measurement).data

        self.assertEqual(data['id'], self.measurement.pk)
        self.assertEqual(data['name'], 'Q4 impact')
        self.assertIsNotNone(data['published'])
        self.assertEqual(
            data['valuations'],
            [{'type': 'activity-pub/valuations', 'id': str(self.valuation.pk)}]
        )
        self.assertEqual(
            data['organization'],
            {'type': 'organizations', 'id': str(self.organization.pk)}
        )

    def test_data_attributed_to_person(self):
        self.measurement.attributed_to = adapter.sync(BlueBottleUserFactory.create())
        self.measurement.save()

        data = json_api.ImpactMeasurementSerializer(self.measurement).data

        self.assertIsNone(data['organization'])

    def test_read_only(self):
        serializer = json_api.ImpactMeasurementSerializer(data={
            'name': 'Q1 impact',
            'published': '2027-01-01T00:00:00Z',
        })

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data, {})


class JSONAPIValuationSerializerTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()

        self.measurement = ImpactMeasurement.objects.create(name='Q4 impact')
        self.valuation = Valuation.objects.create(
            impact_measurement=self.measurement,
            about='http://metadata.un.org/sdg/13',
            value=Decimal('1250.50'),
            currency='EUR',
        )

    def test_data(self):
        data = json_api.ValuationSerializer(self.valuation).data

        self.assertEqual(data['id'], self.valuation.pk)
        self.assertEqual(data['about'], 'http://metadata.un.org/sdg/13')
        self.assertEqual(data['value'], '1250.50')
        self.assertEqual(data['currency'], 'EUR')
        self.assertEqual(
            data['impact_measurement'],
            {'type': 'activity-pub/impact-measurements', 'id': str(self.measurement.pk)}
        )

    def test_read_only(self):
        serializer = json_api.ValuationSerializer(data={
            'about': 'http://metadata.un.org/sdg/1',
            'value': '10.5',
            'currency': 'USD',
        })

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data, {})


class JSONAPIFollowSerializerTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()

        self.follower_organization = BluebottleOrganizationFactory.create(name='Following organisation')
        self.follower = adapter.sync(self.follower_organization)
        self.followed = ActivityPubOrganization.objects.create(
            iri='https://example.com/organizations/1',
            name='Followed organisation',
        )

        self.follow = Follow.objects.create(
            actor=self.follower,
            object=self.followed,
            adoption_type='link',
            automatic_adoption_activity_types=['deed'],
        )

    def test_data(self):
        data = json_api.FollowSerializer(self.follow).data

        self.assertEqual(data['id'], self.follow.pk)
        self.assertEqual(
            data['actor'],
            {'type': 'organizations', 'id': str(self.follower_organization.pk)}
        )
        self.assertEqual(
            data['object'],
            {'type': 'organizations', 'id': str(self.followed.adopted.pk)}
        )
        self.assertFalse(data['accepted'])
        self.assertEqual(data['adoption_type'], 'link')
        self.assertEqual(data['publish_mode'], 'manual')
        self.assertEqual(data['automatic_adoption_activity_types'], ['deed'])

    def test_data_accepted(self):
        Accept.objects.create(
            iri='https://example.com/accepts/1', actor=self.followed, object=self.follow
        )

        data = json_api.FollowSerializer(self.follow).data

        self.assertTrue(data['accepted'])

    def test_data_without_url(self):
        self.assertNotIn('url', json_api.FollowSerializer(self.follow).data)

    def validate(self, data, actor=None, discovered=None):
        serializer = json_api.FollowSerializer(data=data, context={'actor': actor or self.follower})

        with mock.patch(
            'bluebottle.activity_pub.serializers.json_api.adapter.discover',
            return_value=discovered
        ) as discover:
            serializer.is_valid()

        return serializer, discover

    def test_validated_data(self):
        other = ActivityPubOrganization.objects.create(
            iri='https://example.com/organizations/2', name='Other organisation'
        )

        serializer, discover = self.validate(
            {'url': 'https://example.com/en/organizations/2', 'adoption_type': 'sync', 'accepted': True},
            discovered=other
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data, {'object': other})
        discover.assert_called_once_with('https://example.com/en/organizations/2', actor=self.follower)

    def test_validated_data_without_url(self):
        serializer, discover = self.validate({'adoption_type': 'sync'})

        self.assertEqual(set(serializer.errors), {'url'})
        discover.assert_not_called()

    def test_validated_data_already_followed(self):
        serializer, _ = self.validate(
            {'url': 'https://example.com/en/organizations/1'}, discovered=self.followed
        )

        self.assertEqual(set(serializer.errors), {'url'})

    def test_validated_data_remote_actor(self):
        serializer, discover = self.validate(
            {'url': 'https://example.com/en/organizations/2'}, actor=self.followed
        )

        self.assertEqual(set(serializer.errors), {'non_field_errors'})
        discover.assert_not_called()
