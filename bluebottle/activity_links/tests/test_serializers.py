from unittest import mock

from django.contrib.gis.geos import Point

from bluebottle.activity_links.serializers import add_mapbox_id
from bluebottle.geo.models import Geolocation
from bluebottle.test.factory_models.geo import GeolocationFactory
from bluebottle.test.utils import BluebottleTestCase


@mock.patch(
    'bluebottle.activity_links.serializers.mapbox_id_for_position',
    return_value='dXJuOm1ieHBsYzphNHlv'
)
class AddMapboxIdTestCase(BluebottleTestCase):
    def test_looks_up_id_for_position(self, lookup):
        position = Point(6.58, 53.22)

        data = add_mapbox_id({'position': position})

        self.assertEqual(data['mapbox_id'], 'dXJuOm1ieHBsYzphNHlv')
        lookup.assert_called_once_with(position)

    def test_keeps_given_id(self, lookup):
        data = add_mapbox_id({'position': Point(6.58, 53.22), 'mapbox_id': 'given'})

        self.assertEqual(data['mapbox_id'], 'given')
        lookup.assert_not_called()

    def test_no_position(self, lookup):
        self.assertNotIn('mapbox_id', add_mapbox_id({'formatted_address': 'Somewhere'}))
        lookup.assert_not_called()

    def test_no_result(self, lookup):
        lookup.return_value = None

        self.assertNotIn('mapbox_id', add_mapbox_id({'position': Point(6.58, 53.22)}))

    def test_unchanged_position_is_not_looked_up_again(self, lookup):
        current = GeolocationFactory.build(
            position=Point(6.58, 53.22), mapbox_id='dXJuOm1ieHBsYzphNHlv'
        )

        data = add_mapbox_id({'position': Point(6.58, 53.22)}, current=current)

        self.assertNotIn('mapbox_id', data)
        lookup.assert_not_called()

    def test_moved_position_is_looked_up_again(self, lookup):
        current = Geolocation(position=Point(6.58, 53.22), mapbox_id='old')

        data = add_mapbox_id({'position': Point(5.12, 52.09)}, current=current)

        self.assertEqual(data['mapbox_id'], 'dXJuOm1ieHBsYzphNHlv')

    def test_current_without_id_is_looked_up(self, lookup):
        current = Geolocation(position=Point(6.58, 53.22))

        data = add_mapbox_id({'position': Point(6.58, 53.22)}, current=current)

        self.assertEqual(data['mapbox_id'], 'dXJuOm1ieHBsYzphNHlv')
