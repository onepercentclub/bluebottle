from copy import deepcopy
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest import mock

import requests
from django.contrib.gis.geos import Point

from bluebottle.activities.documents import get_translated_geofeature_list
from bluebottle.geo import mapbox as mapbox_utils
from bluebottle.geo.models import GeoFeature, Geolocation
from bluebottle.geo.tests.mapbox_fixtures import MAPBOX_V6_ADDRESS_FEATURE
from bluebottle.test.factory_models.geo import CountryFactory
from bluebottle.test.factory_models.utils import LanguageFactory
from bluebottle.test.utils import BluebottleTestCase

migrate_mapbox = SourceFileLoader(
    'migrate_mapbox',
    str(Path(__file__).resolve().parents[3] / 'scripts' / 'migrate_mapbox.py'),
).load_module()


class MapboxUtilsTestCase(BluebottleTestCase):

    def test_is_v6_mapbox_id(self):
        self.assertTrue(mapbox_utils.is_v6_mapbox_id('dXJuOm1ieGFkcjox'))
        self.assertTrue(mapbox_utils.is_v6_mapbox_id('dXJuOm1ieHBsYzp4Y2lv'))
        self.assertFalse(mapbox_utils.is_v6_mapbox_id('address.123'))
        self.assertFalse(mapbox_utils.is_v6_mapbox_id(''))

    def test_is_mapbox_lookup_id(self):
        self.assertTrue(mapbox_utils.is_mapbox_lookup_id('dXJuOm1ieGFkcjox'))
        self.assertTrue(mapbox_utils.is_mapbox_lookup_id('address.5012299785582626'))
        self.assertFalse(mapbox_utils.is_mapbox_lookup_id('place.123'))
        self.assertFalse(mapbox_utils.is_mapbox_lookup_id(''))

    @mock.patch('bluebottle.geo.mapbox.platform_language_param', return_value='en')
    @mock.patch('bluebottle.geo.mapbox.geocode_request')
    def test_mapbox_id_for_position(self, mock_request, mock_languages):
        mock_request.return_value = {'features': [MAPBOX_V6_ADDRESS_FEATURE]}

        self.assertEqual(
            mapbox_utils.mapbox_id_for_position(Point(6.58, 53.22)),
            MAPBOX_V6_ADDRESS_FEATURE['id'],
        )
        path, params = mock_request.call_args[0]
        self.assertEqual(path, '/reverse')
        self.assertEqual((params['longitude'], params['latitude']), (6.58, 53.22))
        self.assertEqual(params['types'], 'neighborhood,locality,place')

    @mock.patch('bluebottle.geo.mapbox.geocode_request', return_value={'features': []})
    def test_mapbox_id_for_position_no_feature(self, mock_request):
        self.assertIsNone(mapbox_utils.mapbox_id_for_position(Point(0, 0)))

    @mock.patch(
        'bluebottle.geo.mapbox.geocode_request',
        side_effect=requests.RequestException('boom')
    )
    def test_mapbox_id_for_position_request_error(self, mock_request):
        self.assertIsNone(mapbox_utils.mapbox_id_for_position(Point(0, 0)))

    def test_extract_housenumber_from_street_number(self):
        geolocation = Geolocation(street_number='30')
        self.assertEqual(migrate_mapbox.extract_housenumber(geolocation), '30')

    def test_extract_housenumber_from_formatted_address(self):
        geolocation = Geolocation(formatted_address='Hansenstraat 30, Leiden')
        self.assertEqual(migrate_mapbox.extract_housenumber(geolocation), '30')

    def test_geofeature_place_name_hierarchy(self):
        context = MAPBOX_V6_ADDRESS_FEATURE['properties']['context']

        self.assertEqual(
            mapbox_utils.geofeature_place_name(
                'address',
                'Brouwersdam Buitenzijde 20',
                context,
                full_address=MAPBOX_V6_ADDRESS_FEATURE['properties']['full_address'],
            ),
            'Brouwersdam Buitenzijde 20, 3253 MM Ouddorp, Netherlands',
        )
        self.assertEqual(
            mapbox_utils.geofeature_place_name(
                'address',
                'Brouwersdam Buitenzijde 20',
                context,
            ),
            'Brouwersdam Buitenzijde 20, 3253 MM Ouddorp, Netherlands',
        )
        self.assertEqual(
            mapbox_utils.geofeature_place_name('street', 'Brouwersdam Buitenzijde', context),
            'Brouwersdam Buitenzijde, Ouddorp, Netherlands',
        )
        self.assertEqual(
            mapbox_utils.geofeature_place_name('postcode', '3253 MM', context),
            '3253 MM, Ouddorp, Netherlands',
        )
        self.assertEqual(
            mapbox_utils.geofeature_place_name('place', 'Ouddorp', context),
            'Ouddorp, Netherlands',
        )
        self.assertEqual(
            mapbox_utils.geofeature_place_name('region', 'South Holland', context),
            'South Holland, Netherlands',
        )
        self.assertEqual(
            mapbox_utils.geofeature_place_name('country', 'Netherlands', context),
            'Netherlands',
        )

    def test_geofeature_place_name_address_uses_translated_context(self):
        context = {
            'postcode': {'name': '2571 PB'},
            'place': {
                'name': 'Den Haag',
                'translations': {
                    'en': {'name': 'The Hague'},
                    'nl': {'name': 'Den Haag'},
                },
            },
            'country': {
                'name': 'Netherlands',
                'translations': {
                    'en': {'name': 'Netherlands'},
                    'nl': {'name': 'Nederland'},
                },
            },
        }

        self.assertEqual(
            mapbox_utils.geofeature_place_name(
                'address',
                'Herman Costerstraat 80',
                context,
                language='en',
            ),
            'Herman Costerstraat 80, 2571 PB The Hague, Netherlands',
        )
        self.assertEqual(
            mapbox_utils.geofeature_place_name(
                'address',
                'Herman Costerstraat 80',
                context,
                language='nl',
            ),
            'Herman Costerstraat 80, 2571 PB Den Haag, Nederland',
        )
        # Explicit Mapbox translation wins over rebuilt context.
        self.assertEqual(
            mapbox_utils.geofeature_place_name(
                'address',
                'Herman Costerstraat 80',
                context,
                full_address='Herman Costerstraat 80, The Hague, Netherlands',
                language='en',
            ),
            'Herman Costerstraat 80, The Hague, Netherlands',
        )

    def test_parse_feature(self):
        parsed = migrate_mapbox.parse_feature(MAPBOX_V6_ADDRESS_FEATURE)
        self.assertEqual(
            parsed['mapbox_id'],
            MAPBOX_V6_ADDRESS_FEATURE['properties']['mapbox_id'],
        )
        self.assertEqual(parsed['locality'], 'Ouddorp')
        self.assertEqual(parsed['street_number'], '20')
        self.assertEqual(parsed['country_code'], 'NL')

    def test_clean_street_and_place_names(self):
        self.assertEqual(
            migrate_mapbox.clean_street_name(
                'Tweede van der Helststraat 66, 1072 PG Amsterdam',
                '66',
            ),
            'Tweede van der Helststraat',
        )
        self.assertEqual(
            migrate_mapbox.clean_street_name('Hansenstraat', '30'),
            'Hansenstraat',
        )
        self.assertIsNone(
            migrate_mapbox.clean_place_name(
                'Buurbuik De Pijp, Tweede van der Helststraat 66 Amsterdam'
            )
        )
        self.assertEqual(migrate_mapbox.clean_place_name('Amsterdam'), 'Amsterdam')
        self.assertIsNone(
            migrate_mapbox.clean_region_name(
                'Amsterdam',
                locality='Buurbuik De Pijp, Tweede van der Helststraat 66 Amsterdam',
                street='Tweede van der Helststraat 66, 1072 PG Amsterdam',
            )
        )
        self.assertEqual(
            migrate_mapbox.clean_region_name('North Holland', locality='Amsterdam'),
            'North Holland',
        )

    @mock.patch('migrate_mapbox.forward_v6')
    def test_resolve_geolocation_feature_for_address_v5_id(self, mock_forward):
        country = CountryFactory.create(alpha2_code='NL')
        geolocation = Geolocation(
            mapbox_id='address.8367876655690618',
            street='Hansenstraat',
            street_number='30',
            locality='Leiden',
            postal_code='2312',
            country=country,
        )
        mock_forward.return_value = {'features': [MAPBOX_V6_ADDRESS_FEATURE]}

        feature = migrate_mapbox.resolve_geolocation_feature(geolocation)

        self.assertEqual(feature, MAPBOX_V6_ADDRESS_FEATURE)
        mock_forward.assert_called_once()
        self.assertEqual(mock_forward.call_args.kwargs['address_number'], '30')
        self.assertEqual(mock_forward.call_args.kwargs['street'], 'Hansenstraat')
        self.assertEqual(mock_forward.call_args.kwargs['types'], ['address'])

    @mock.patch('migrate_mapbox.forward_v6')
    def test_resolve_cleans_dirty_structured_address_fields(self, mock_forward):
        country = CountryFactory.create(alpha2_code='NL')
        geolocation = Geolocation(
            mapbox_id='address.123',
            street='Tweede van der Helststraat 66, 1072 PG Amsterdam',
            street_number='66',
            locality='Buurbuik De Pijp, Tweede van der Helststraat 66 Amsterdam',
            postal_code='1072 PG',
            province='Amsterdam',
            country=country,
        )
        mock_forward.return_value = {'features': [MAPBOX_V6_ADDRESS_FEATURE]}

        migrate_mapbox.resolve_geolocation_feature(geolocation)

        kwargs = mock_forward.call_args.kwargs
        self.assertEqual(kwargs['street'], 'Tweede van der Helststraat')
        self.assertEqual(kwargs['address_number'], '66')
        self.assertEqual(kwargs['postcode'], '1072 PG')
        self.assertNotIn('place', kwargs)
        self.assertNotIn('region', kwargs)

    @mock.patch('migrate_mapbox.reverse_geocode_feature')
    @mock.patch('migrate_mapbox.forward_v6')
    def test_resolve_prefers_reverse_when_position_exists(
        self, mock_forward, mock_reverse
    ):
        mock_reverse.return_value = MAPBOX_V6_ADDRESS_FEATURE
        geolocation = Geolocation(
            mapbox_id='address.123',
            street='dirty street value with commas, 1234 AB',
            position=Point(4.89, 52.37),
        )

        feature = migrate_mapbox.resolve_geolocation_feature(geolocation)

        self.assertEqual(feature, MAPBOX_V6_ADDRESS_FEATURE)
        mock_reverse.assert_called_once()
        mock_forward.assert_not_called()

    @mock.patch('migrate_mapbox.forward_v6')
    def test_resolve_falls_back_when_structured_forward_errors(self, mock_forward):
        country = CountryFactory.create(alpha2_code='NL')
        geolocation = Geolocation(
            mapbox_id='address.123',
            street='Hansenstraat',
            street_number='30',
            locality='Leiden',
            postal_code='2312',
            formatted_address='Hansenstraat 30, Leiden',
            country=country,
        )
        mock_forward.side_effect = [
            requests.HTTPError('422'),
            {'features': [MAPBOX_V6_ADDRESS_FEATURE]},
        ]

        feature = migrate_mapbox.resolve_geolocation_feature(geolocation)

        self.assertEqual(feature, MAPBOX_V6_ADDRESS_FEATURE)
        self.assertEqual(mock_forward.call_count, 2)
        self.assertEqual(
            mock_forward.call_args_list[1].kwargs['query'],
            'Hansenstraat 30, Leiden',
        )

    def test_sync_geofeatures(self):
        country = CountryFactory.create(alpha2_code='NL')
        geolocation = Geolocation.objects.create(
            position=Point(3.851166, 51.762731),
            mapbox_id=MAPBOX_V6_ADDRESS_FEATURE['properties']['mapbox_id'],
            country=country,
        )
        self.assertEqual(geolocation.geofeatures.count(), 0)
        self.assertIsNone(geolocation.geofeature_id)

        mapbox_utils.sync_geofeatures(geolocation, MAPBOX_V6_ADDRESS_FEATURE)

        geolocation.refresh_from_db()
        self.assertGreater(geolocation.geofeatures.count(), 0)
        address_feature = GeoFeature.objects.get(
            mapbox_id=MAPBOX_V6_ADDRESS_FEATURE['properties']['mapbox_id'],
        )
        self.assertEqual(address_feature.feature_type, 'address')
        self.assertEqual(
            address_feature.place_name,
            MAPBOX_V6_ADDRESS_FEATURE['properties']['full_address'],
        )
        self.assertEqual(
            address_feature.safe_translation_getter('name', any_language=True),
            MAPBOX_V6_ADDRESS_FEATURE['properties']['name'],
        )
        self.assertEqual(
            GeoFeature.objects.get(
                mapbox_id=MAPBOX_V6_ADDRESS_FEATURE['properties']['context']['postcode']['mapbox_id'],
            ).place_name,
            '3253 MM, Ouddorp, Netherlands',
        )
        self.assertEqual(
            GeoFeature.objects.get(
                mapbox_id=MAPBOX_V6_ADDRESS_FEATURE['properties']['context']['place']['mapbox_id'],
            ).place_name,
            'Ouddorp, Netherlands',
        )
        self.assertEqual(
            GeoFeature.objects.get(
                mapbox_id=MAPBOX_V6_ADDRESS_FEATURE['properties']['context']['region']['mapbox_id'],
            ).place_name,
            'South Holland, Netherlands',
        )
        self.assertEqual(
            GeoFeature.objects.get(
                mapbox_id=MAPBOX_V6_ADDRESS_FEATURE['properties']['context']['country']['mapbox_id'],
            ).place_name,
            'Netherlands',
        )
        self.assertEqual(geolocation.geofeature.feature_type, 'address')
        self.assertEqual(
            str(geolocation),
            MAPBOX_V6_ADDRESS_FEATURE['properties']['full_address'],
        )

    def test_sync_sets_primary_when_stored_mapbox_id_differs(self):
        country = CountryFactory.create(alpha2_code='NL')
        geolocation = Geolocation(
            position=Point(3.851166, 51.762731),
            mapbox_id='dXJuOm1ieGFkcjoldid',
            country=country,
        )
        geolocation.save(skip_mapbox_sync=True)

        mapbox_utils.sync_geofeatures(geolocation, MAPBOX_V6_ADDRESS_FEATURE)

        geolocation.refresh_from_db()
        self.assertIsNotNone(geolocation.geofeature_id)
        self.assertEqual(
            geolocation.mapbox_id,
            MAPBOX_V6_ADDRESS_FEATURE['properties']['mapbox_id'],
        )
        self.assertEqual(geolocation.geofeature.feature_type, 'address')

    def test_sync_sets_primary_from_feature_id(self):
        country = CountryFactory.create(alpha2_code='NL')
        feature = deepcopy(MAPBOX_V6_ADDRESS_FEATURE)
        mapbox_id = feature['properties'].pop('mapbox_id')
        feature['id'] = mapbox_id
        geolocation = Geolocation(
            position=Point(3.851166, 51.762731),
            mapbox_id='dXJuOm1ieGFkcjoldid',
            country=country,
        )
        geolocation.save(skip_mapbox_sync=True)

        mapbox_utils.sync_geofeatures(geolocation, feature)

        geolocation.refresh_from_db()
        self.assertEqual(geolocation.geofeature.mapbox_id, mapbox_id)
        self.assertEqual(geolocation.mapbox_id, mapbox_id)

    @mock.patch.object(
        migrate_mapbox,
        'resolve_geolocation_feature',
        return_value=MAPBOX_V6_ADDRESS_FEATURE,
    )
    def test_migrate_geolocation_sets_primary_geofeature(self, mock_resolve):
        country = CountryFactory.create(alpha2_code='NL')
        geolocation = Geolocation(
            position=Point(3.851166, 51.762731),
            mapbox_id='address.5221966149504774',
            country=country,
        )
        geolocation.save(skip_mapbox_sync=True)

        status, detail = migrate_mapbox.migrate_geolocation(geolocation)

        self.assertEqual(status, 'updated')
        geolocation.refresh_from_db()
        self.assertIsNotNone(geolocation.geofeature_id)
        self.assertEqual(
            geolocation.mapbox_id,
            MAPBOX_V6_ADDRESS_FEATURE['properties']['mapbox_id'],
        )

    def test_sync_geofeatures_sets_country_from_mapbox_context(self):
        country = CountryFactory.create(alpha2_code='NL')
        geolocation = Geolocation.objects.create(
            position=Point(3.851166, 51.762731),
            mapbox_id=MAPBOX_V6_ADDRESS_FEATURE['properties']['mapbox_id'],
        )
        self.assertIsNone(geolocation.country_id)

        mapbox_utils.sync_geofeatures(geolocation, MAPBOX_V6_ADDRESS_FEATURE)

        geolocation.refresh_from_db()
        self.assertEqual(geolocation.country_id, country.id)

    def test_sync_geofeatures_does_not_overwrite_existing_country(self):
        CountryFactory.create(alpha2_code='NL')
        belgium = CountryFactory.create(alpha2_code='BE')
        geolocation = Geolocation.objects.create(
            position=Point(3.851166, 51.762731),
            mapbox_id=MAPBOX_V6_ADDRESS_FEATURE['properties']['mapbox_id'],
            country=belgium,
        )

        mapbox_utils.sync_geofeatures(geolocation, MAPBOX_V6_ADDRESS_FEATURE)

        geolocation.refresh_from_db()
        self.assertEqual(geolocation.country_id, belgium.id)

    def test_country_code_from_feature(self):
        self.assertEqual(
            mapbox_utils.country_code_from_feature(MAPBOX_V6_ADDRESS_FEATURE),
            'NL',
        )
        self.assertEqual(mapbox_utils.country_code_from_feature({}), '')

    def test_sync_geofeatures_creates_translations_for_new_features(self):
        country = CountryFactory.create(alpha2_code='NL')
        geolocation = Geolocation.objects.create(
            position=Point(3.851166, 51.762731),
            country=country,
        )
        feature = {
            'type': 'Feature',
            'properties': {
                'mapbox_id': 'dXJuOm1ieGFkcjpuZXdjb3VudHJ5',
                'feature_type': 'country',
                'name': 'Netherlands',
                'full_address': 'Netherlands',
                'context': {
                    'country': {
                        'mapbox_id': 'dXJuOm1ieGFkcjpuZXdjb3VudHJ5',
                        'name': 'Netherlands',
                        'country_code': 'NL',
                    },
                },
            },
        }

        mapbox_utils.sync_geofeatures(geolocation, feature)

        geofeature = GeoFeature.objects.get(mapbox_id='dXJuOm1ieGFkcjpuZXdjb3VudHJ5')
        self.assertEqual(geofeature.safe_translation_getter('name', any_language=True), 'Netherlands')
        self.assertEqual(geofeature.safe_translation_getter('place_name', any_language=True), 'Netherlands')

    def test_sync_geofeatures_applies_mapbox_translation_objects(self):
        LanguageFactory.create(code='en', language_name='English', native_name='English', default=True)
        LanguageFactory.create(code='nl', language_name='Dutch', native_name='Nederlands')
        country = CountryFactory.create(alpha2_code='NL')
        geolocation = Geolocation.objects.create(
            position=Point(3.851166, 51.762731),
            mapbox_id=MAPBOX_V6_ADDRESS_FEATURE['properties']['mapbox_id'],
            country=country,
        )

        feature = deepcopy(MAPBOX_V6_ADDRESS_FEATURE)
        context = feature['properties']['context']
        context['place']['translations'] = {
            'en': {'language': 'en', 'name': 'Ouddorp'},
            'nl': {'language': 'nl', 'name': 'Ouddorp'},
        }
        context['country']['translations'] = {
            'en': {'language': 'en', 'name': 'Netherlands'},
            'nl': {'language': 'nl', 'name': 'Nederland'},
        }

        mapbox_utils.sync_geofeatures(geolocation, feature, language='en')

        place_feature = GeoFeature.objects.get(
            mapbox_id=context['place']['mapbox_id'],
        )
        place_feature.set_current_language('nl')
        self.assertEqual(place_feature.name, 'Ouddorp')
        self.assertEqual(place_feature.place_name, 'Ouddorp, Nederland')

        country_feature = GeoFeature.objects.get(
            mapbox_id=context['country']['mapbox_id'],
        )
        country_feature.set_current_language('nl')
        self.assertEqual(country_feature.name, 'Nederland')

    def test_sync_keeps_name_and_place_name_language_consistent(self):
        """Avoid mixed labels like name=Den Haag with place_name=..., Netherlands."""
        LanguageFactory.create(
            code='en', language_name='English', native_name='English', default=True
        )
        LanguageFactory.create(
            code='nl', language_name='Dutch', native_name='Nederlands'
        )
        country = CountryFactory.create(alpha2_code='NL')
        geolocation = Geolocation.objects.create(
            position=Point(4.3, 52.07),
            country=country,
        )

        feature = {
            'type': 'Feature',
            'properties': {
                'mapbox_id': 'dXJuOm1ieGFkcjpoaWxkZWJyYW5k',
                'feature_type': 'address',
                'name': 'Hildebrandstraat 62',
                # Default full_address is Dutch — must not be copied into en.
                'full_address': (
                    'Hildebrandstraat 62, 2524 VK Den Haag, Nederland'
                ),
                'translations': {
                    'en': {'language': 'en', 'name': 'Hildebrandstraat 62'},
                    'nl': {'language': 'nl', 'name': 'Hildebrandstraat 62'},
                },
                'context': {
                    'postcode': {
                        'mapbox_id': 'dXJuOm1ieHBvc3Q6MjUyNHZr',
                        'name': '2524 VK',
                    },
                    'street': {
                        'mapbox_id': 'dXJuOm1ieHN0cjpoaWxkZWJyYW5k',
                        'name': 'Hildebrandstraat',
                        'translations': {
                            'en': {'name': 'Hildebrandstraat'},
                            'nl': {'name': 'Hildebrandstraat'},
                        },
                    },
                    'place': {
                        'mapbox_id': 'dXJuOm1ieHBsYzpkZW5oYWdn',
                        # Default Mapbox name is often local-language.
                        'name': 'Den Haag',
                        'translations': {
                            'en': {'name': 'The Hague'},
                            'nl': {'name': 'Den Haag'},
                        },
                    },
                    'country': {
                        'mapbox_id': 'dXJuOm1ieHBsYzpubA',
                        'name': 'Netherlands',
                        'translations': {
                            'en': {'name': 'Netherlands'},
                            'nl': {'name': 'Nederland'},
                        },
                    },
                },
            },
        }

        mapbox_utils.sync_geofeatures(geolocation, feature, language='nl')

        address = GeoFeature.objects.get(mapbox_id='dXJuOm1ieGFkcjpoaWxkZWJyYW5k')
        address.set_current_language('en')
        self.assertEqual(address.name, 'Hildebrandstraat 62')
        self.assertEqual(
            address.place_name,
            'Hildebrandstraat 62, 2524 VK The Hague, Netherlands',
        )
        address.set_current_language('nl')
        self.assertEqual(
            address.place_name,
            'Hildebrandstraat 62, 2524 VK Den Haag, Nederland',
        )

        place = GeoFeature.objects.get(mapbox_id='dXJuOm1ieHBsYzpkZW5oYWdn')
        place.set_current_language('en')
        self.assertEqual(place.name, 'The Hague')
        self.assertEqual(place.place_name, 'The Hague, Netherlands')

        place.set_current_language('nl')
        self.assertEqual(place.name, 'Den Haag')
        self.assertEqual(place.place_name, 'Den Haag, Nederland')

        street = GeoFeature.objects.get(mapbox_id='dXJuOm1ieHN0cjpoaWxkZWJyYW5k')
        street.set_current_language('en')
        self.assertEqual(street.name, 'Hildebrandstraat')
        self.assertEqual(
            street.place_name,
            'Hildebrandstraat, The Hague, Netherlands',
        )
        street.set_current_language('nl')
        self.assertEqual(
            street.place_name,
            'Hildebrandstraat, Den Haag, Nederland',
        )

    @mock.patch('bluebottle.geo.mapbox.geocode_request')
    def test_lookup_by_mapbox_id_requests_platform_languages(self, mock_request):
        LanguageFactory.create(code='en', language_name='English', native_name='English', default=True)
        LanguageFactory.create(code='nl', language_name='Dutch', native_name='Nederlands')
        mock_request.return_value = {'features': []}

        mapbox_utils.lookup_by_mapbox_id('dXJuOm1ieGFkcjox', language='en')

        params = mock_request.call_args[0][1]
        self.assertCountEqual(params['language'].split(','), ['en', 'nl'])
        self.assertEqual(params['q'], 'dXJuOm1ieGFkcjox')

    def test_get_translated_geofeature_list(self):
        LanguageFactory.create(code='en', language_name='English', native_name='English', default=True)
        LanguageFactory.create(code='nl', language_name='Dutch', native_name='Nederlands')
        country = CountryFactory.create(alpha2_code='NL')
        geofeature = GeoFeature.objects.create(
            mapbox_id='dXJuOm1ieGFkcjox',
            feature_type='place',
        )
        geofeature.set_current_language('en')
        geofeature.name = 'Ouddorp'
        geofeature.place_name = 'Ouddorp, Netherlands'
        geofeature.save()

        geofeature.set_current_language('nl')
        geofeature.name = 'Ouddorp'
        geofeature.place_name = 'Ouddorp, Nederland'
        geofeature.save()

        translations = get_translated_geofeature_list(geofeature, country=country)
        languages = {entry['language'] for entry in translations}

        self.assertIn('en', languages)
        self.assertIn('nl', languages)
        dutch = next(entry for entry in translations if entry['language'] == 'nl')
        self.assertEqual(dutch['place_name'], 'Ouddorp, Nederland')
        self.assertEqual(dutch['country_code'], 'NL')
        self.assertEqual(translations[0]['feature_type'], 'place')

    def test_get_translated_geofeature_list_skips_missing_translations(self):
        LanguageFactory.create(
            code='en', language_name='English', native_name='English', default=True
        )
        LanguageFactory.create(code='nl', language_name='Dutch', native_name='Nederlands')
        geofeature = GeoFeature.objects.create(
            mapbox_id='dXJuOm1ieGFkcjpuZWdjb2VudHJ5',
            feature_type='place',
        )
        geofeature.set_current_language('nl')
        geofeature.name = 'Berlijn'
        geofeature.place_name = 'Berlijn, Duitsland'
        geofeature.save()

        translations = get_translated_geofeature_list(geofeature)
        languages = {entry['language'] for entry in translations}

        self.assertEqual(languages, {'nl'})
        self.assertEqual(translations[0]['name'], 'Berlijn')

    @mock.patch(
        'bluebottle.geo.mapbox.lookup_by_mapbox_id',
        return_value={'features': [MAPBOX_V6_ADDRESS_FEATURE]},
    )
    def test_geolocation_save_syncs_geofeatures(self, mock_lookup):
        country = CountryFactory.create(alpha2_code='NL')
        geolocation = Geolocation(
            position=Point(3.851166, 51.762731),
            mapbox_id=MAPBOX_V6_ADDRESS_FEATURE['properties']['mapbox_id'],
            country=country,
        )
        geolocation.save()

        mock_lookup.assert_called_once()
        self.assertGreater(geolocation.geofeatures.count(), 0)
        geolocation.refresh_from_db()
        self.assertEqual(geolocation.geofeature.feature_type, 'address')

    @mock.patch('bluebottle.geo.mapbox.lookup_by_mapbox_id')
    def test_geolocation_save_syncs_v6_street_with_address_id(self, mock_lookup):
        street_id = 'address.5012299785582626'
        street_feature = deepcopy(MAPBOX_V6_ADDRESS_FEATURE)
        street_feature['id'] = street_id
        street_feature['properties']['mapbox_id'] = street_id
        street_feature['properties']['feature_type'] = 'street'
        street_feature['properties']['name'] = 'Perimeter Road'
        mock_lookup.return_value = {'features': [street_feature]}

        country = CountryFactory.create(alpha2_code='GB')
        geolocation = Geolocation(
            position=Point(-1.7213966, 52.4492986),
            mapbox_id=street_id,
            country=country,
        )
        geolocation.save()

        mock_lookup.assert_called_once()
        geolocation.refresh_from_db()
        self.assertEqual(geolocation.mapbox_id, street_id)
        self.assertEqual(geolocation.geofeature.feature_type, 'street')
        self.assertEqual(geolocation.geofeature.mapbox_id, street_id)
