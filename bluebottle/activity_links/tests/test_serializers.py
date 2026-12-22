import copy
from unittest import mock

from django.contrib.gis.geos import Point

from bluebottle.activity_links.serializers import LinkedCollectCampaignSerializer, save_location
from bluebottle.geo.models import Geolocation
from bluebottle.geo.tests.mapbox_fixtures import MAPBOX_V6_ADDRESS_FEATURE
from bluebottle.test.utils import BluebottleTestCase


def other_feature():
    feature = copy.deepcopy(MAPBOX_V6_ADDRESS_FEATURE)
    feature['id'] = feature['properties']['mapbox_id'] = 'dXJuOm1ieGFkcjpvdGhlcg'
    return feature


@mock.patch('bluebottle.geo.mapbox.lookup_by_mapbox_id')
@mock.patch('bluebottle.activity_links.serializers.feature_for_position')
class SaveLocationTestCase(BluebottleTestCase):
    def setUp(self):
        super().setUp()
        self.feature = MAPBOX_V6_ADDRESS_FEATURE
        self.mapbox_id = MAPBOX_V6_ADDRESS_FEATURE['properties']['mapbox_id']

    def create(self, position=Point(6.58, 53.22)):
        with mock.patch(
            'bluebottle.activity_links.serializers.feature_for_position',
            return_value=self.feature
        ):
            return save_location({'position': position})

    def test_creates_with_a_single_mapbox_request(self, lookup, lookup_by_id):
        position = Point(6.58, 53.22)
        lookup.return_value = self.feature

        location = save_location({'position': position})

        lookup.assert_called_once_with(position)
        lookup_by_id.assert_not_called()
        location.refresh_from_db()
        self.assertEqual(location.mapbox_id, self.mapbox_id)
        self.assertTrue(location.geofeatures.exists())

    def test_keeps_given_identifier(self, lookup, lookup_by_id):
        lookup_by_id.return_value = {'features': [self.feature]}

        location = save_location({'position': Point(6.58, 53.22), 'mapbox_id': self.mapbox_id})

        lookup.assert_not_called()
        lookup_by_id.assert_called_once()
        self.assertEqual(location.mapbox_id, self.mapbox_id)

    def test_no_position(self, lookup, lookup_by_id):
        location = save_location({'formatted_address': 'Somewhere'})

        lookup.assert_not_called()
        self.assertIsNone(location.mapbox_id)

    def test_no_result(self, lookup, lookup_by_id):
        lookup.return_value = None

        location = save_location({'position': Point(6.58, 53.22)})

        location.refresh_from_db()
        self.assertIsNone(location.mapbox_id)
        self.assertFalse(location.geofeatures.exists())
        lookup_by_id.assert_not_called()

    def test_unchanged_position_is_not_looked_up_again(self, lookup, lookup_by_id):
        location = self.create()
        lookup.reset_mock()
        lookup_by_id.return_value = {'features': [self.feature]}

        save_location({'position': Point(6.58, 53.22)}, instance=location)

        lookup.assert_not_called()
        location.refresh_from_db()
        self.assertEqual(location.mapbox_id, self.mapbox_id)

    def test_moved_position_is_looked_up_again(self, lookup, lookup_by_id):
        location = self.create()
        feature = other_feature()
        lookup.reset_mock()
        lookup.return_value = feature

        save_location({'position': Point(5.12, 52.09)}, instance=location)

        lookup.assert_called_once()
        lookup_by_id.assert_not_called()
        location.refresh_from_db()
        self.assertEqual(location.mapbox_id, feature['properties']['mapbox_id'])

    def test_moved_position_without_result_forgets_the_old_place(self, lookup, lookup_by_id):
        location = self.create()
        self.assertTrue(location.geofeatures.exists())
        lookup.reset_mock()
        lookup.return_value = None

        save_location({'position': Point(5.12, 52.09)}, instance=location)

        location.refresh_from_db()
        self.assertIsNone(location.mapbox_id)
        self.assertIsNone(location.geofeature)
        self.assertFalse(location.geofeatures.exists())
        lookup_by_id.assert_not_called()

    def test_moved_position_keeps_given_identifier(self, lookup, lookup_by_id):
        location = self.create()
        lookup.reset_mock()
        lookup_by_id.return_value = {'features': [self.feature]}

        save_location(
            {'position': Point(5.12, 52.09), 'mapbox_id': self.mapbox_id}, instance=location
        )

        lookup.assert_not_called()
        location.refresh_from_db()
        self.assertEqual(location.mapbox_id, self.mapbox_id)

    def test_current_without_id_is_looked_up(self, lookup, lookup_by_id):
        location = Geolocation.objects.create(position=Point(6.58, 53.22))
        lookup.return_value = self.feature

        save_location({'position': Point(6.58, 53.22)}, instance=location)

        lookup.assert_called_once()
        location.refresh_from_db()
        self.assertEqual(location.mapbox_id, self.mapbox_id)

    def test_does_not_change_the_given_data(self, lookup, lookup_by_id):
        lookup.return_value = self.feature
        data = {'position': Point(6.58, 53.22)}

        save_location(data)

        self.assertEqual(list(data), ['position'])


@mock.patch('bluebottle.geo.mapbox.lookup_by_mapbox_id')
@mock.patch('bluebottle.activity_links.serializers.feature_for_position')
class LinkedCollectCampaignSerializerLocationTestCase(BluebottleTestCase):
    def data(self, latitude, longitude):
        return {
            'name': 'Beach clean up',
            'summary': '<p>Clean the beach</p>',
            'url': 'https://example.com/activity',
            'start_time': None,
            'end_time': None,
            'location': {'latitude': latitude, 'longitude': longitude},
        }

    def test_create_and_move_with_only_a_position(self, lookup, lookup_by_id):
        lookup.return_value = MAPBOX_V6_ADDRESS_FEATURE

        serializer = LinkedCollectCampaignSerializer(data=self.data(53.22, 6.58))
        self.assertTrue(serializer.is_valid(), serializer.errors)
        activity = serializer.save(status='open')

        self.assertEqual(
            activity.location.mapbox_id, MAPBOX_V6_ADDRESS_FEATURE['properties']['mapbox_id']
        )
        self.assertTrue(activity.location.geofeatures.exists())
        lookup.assert_called_once()
        lookup_by_id.assert_not_called()

        feature = other_feature()
        lookup.reset_mock()
        lookup.return_value = feature

        serializer = LinkedCollectCampaignSerializer(
            activity, data=self.data(52.09, 5.12), partial=True
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        activity = serializer.save()

        location = Geolocation.objects.get(pk=activity.location.pk)
        self.assertEqual(location.mapbox_id, feature['properties']['mapbox_id'])
        self.assertEqual((location.position.x, location.position.y), (5.12, 52.09))
        lookup.assert_called_once()
        lookup_by_id.assert_not_called()
