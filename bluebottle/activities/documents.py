from builtins import str
from collections import Counter

from django.core.exceptions import FieldDoesNotExist
from django.db.models import Count, Q
from django_elasticsearch_dsl import Document, fields
from elasticsearch_dsl.field import DateRange

from bluebottle.activities.models import Activity, Contributor, Organizer
from bluebottle.clients.utils import tenant_url
from bluebottle.funding.models import Donor
from bluebottle.geo.models import Geolocation, Location
from bluebottle.grant_management.models import GrantDonor
from bluebottle.initiatives.documents import (
    deduplicate,
    get_translated_country_list,
    get_translated_list,
    get_translated_segments,
)
from bluebottle.initiatives.models import Initiative, Theme
from bluebottle.segments.models import Segment
from bluebottle.time_based.models import Interest, Registration, Team
from bluebottle.utils.documents import MultiTenantIndex, TextField
from bluebottle.utils.search import Search


class DateRangeField(fields.DEDField, DateRange):
    pass


# The name of your index
activity = MultiTenantIndex('activity')
# See Elasticsearch Indices API reference for available settings
activity.settings(
    number_of_shards=1,
    number_of_replicas=0,
    # Geofeature translations × locations can exceed the ES default (10000).
    **{'index.mapping.nested_objects.limit': 50000}
)


def get_translated_geofeature_list(geofeature, country=None, is_primary=False):
    from bluebottle.utils.models import Language

    data = []
    current_language = geofeature._current_language
    country_language = country._current_language if country else None

    for lang in Language.objects.all():
        if not geofeature.has_translation(lang.full_code):
            continue

        geofeature.set_current_language(lang.full_code)
        name = geofeature.name
        place_name = geofeature.place_name
        if not name and not place_name:
            continue

        entry = {
            'id': geofeature.pk,
            'name': name or '',
            'place_name': place_name or '',
            'language': lang.full_code,
            'feature_type': geofeature.feature_type or '',
            'is_primary': is_primary,
        }
        if country:
            entry['country_code'] = country.alpha2_code
            if country.has_translation(lang.full_code):
                country.set_current_language(lang.full_code)
                entry['country'] = country.name
        data.append(entry)

    geofeature._current_language = current_language
    if country and country_language is not None:
        country._current_language = country_language
    return data


def locality_from_geolocation(geolocation):
    if not geolocation:
        return None

    primary = geolocation.geofeature
    if primary and primary.feature_type in ('place', 'locality'):
        return primary.name

    for geofeature in geolocation.geofeatures.all():
        if geofeature.feature_type in ('place', 'locality'):
            return geofeature.name
    return None


def geofeatures_for_geolocation(geolocation):
    if not geolocation:
        return []

    geofeatures = []
    primary_id = geolocation.geofeature_id
    country = geolocation.country
    for geofeature in geolocation.geofeatures.all():
        geofeatures.extend(get_translated_geofeature_list(
            geofeature,
            country=country,
            is_primary=geofeature.pk == primary_id,
        ))
    return geofeatures


GEOLOCATION_LOOKUPS = ('location', 'impact_location', 'slots__location', 'initiative__place')


def _has_lookup(model, lookup):
    for name in lookup.split('__'):
        try:
            model = model._meta.get_field(name).related_model
        except FieldDoesNotExist:
            return False
    return True


def activities_for_geolocation(model, geolocation):
    lookups = [lookup for lookup in GEOLOCATION_LOOKUPS if _has_lookup(model, lookup)]
    if not lookups:
        return model.objects.none()

    query = Q()
    for lookup in lookups:
        query |= Q(**{lookup: geolocation})
    return model.objects.filter(query).distinct()


def geolocation_for_activity(instance):
    """Primary geolocation used when indexing an activity."""
    location = getattr(instance, 'location', None)
    if location:
        return location
    if getattr(instance, 'impact_location', None):
        return instance.impact_location
    initiative = getattr(instance, 'initiative', None)
    if initiative and initiative.place_id:
        return initiative.place
    return None


CONTRIBUTOR_STATUSES = ('accepted', 'scheduled', 'succeeded')
CONTRIBUTOR_STATS_KEYS = CONTRIBUTOR_STATUSES + ('interested',)
# Registration count keys and the status they count; a new registration is pending review.
REGISTRATION_STATUSES = {
    'pending': 'new',
    'accepted': 'accepted',
}


def status_counts(queryset):
    return Counter(dict(queryset.order_by().values_list('status').annotate(count=Count('pk'))))


def contributor_status_counts(instance):
    # Organizers (activity owners) and granted amounts are contributors, but not participants.
    counts = status_counts(instance.contributors.not_instance_of(Organizer, GrantDonor))
    counts['succeeded'] += instance.deleted_successful_contributors or 0
    return counts


class ActivityDocument(Document):
    title_keyword = fields.KeywordField(attr='title')
    title = TextField(fielddata=True)
    slug = fields.KeywordField()
    description = TextField(attr='description.html')
    highlight = fields.BooleanField()
    is_upcoming = fields.BooleanField()
    status = fields.KeywordField()
    created = fields.DateField()
    platform = fields.KeywordField()

    type = fields.KeywordField()
    resource_name = fields.KeywordField()
    manager = fields.KeywordField()
    link = fields.KeywordField()
    is_local = fields.BooleanField()
    archived = fields.BooleanField()

    def get_queryset(self):
        return super(ActivityDocument, self).get_queryset().select_related(
            'initiative',
            'owner',
            'image',
            'initiative__owner',
            'organization',
            'host_organization',
            'office_location',
            'office_location__country',
            'office_location__subregion',
            'office_location__subregion__region',
        ).prefetch_related(
            'segments',
            'segments__segment_type',
            'initiative__categories',
            'initiative__activity_managers',
            'contributors',
        )

    def get_indexing_queryset(self):
        return self.get_queryset()

    def prepare_link(self, instance):
        return None

    def prepare_is_local(self, instance):
        return True

    def prepare_platform(self, instance):
        if hasattr(instance, 'origin'):
            return instance.origin.source.name

        else:
            return 'local'

    def prepare_archived(self, instance):
        return False

    current_status = fields.NestedField(properties={
        'name': fields.KeywordField(),
        'label': fields.KeywordField(),
        'description': fields.KeywordField(),
    })

    image = fields.NestedField(properties={
        'id': fields.KeywordField(),
        'type': fields.KeywordField(),
        'name': fields.KeywordField(),
    })

    owner = fields.NestedField(properties={
        'id': fields.KeywordField(),
        'full_name': TextField()
    })

    initiative = fields.NestedField(properties={
        'id': fields.KeywordField(),
        'title': TextField(),
        'pitch': TextField(),
        'story': TextField(attr='story.html'),
        'owner': fields.KeywordField(attr='owner.id'),
        'activity_managers': fields.NestedField(
            properties={
                'id': fields.KeywordField(),
            }
        )
    })

    theme = fields.NestedField(
        attr='theme',
        properties={
            'id': fields.KeywordField(),
            'name': fields.KeywordField(),
            'language': fields.KeywordField(),
        }
    )

    categories = fields.NestedField(
        attr='categories',
        properties={
            'id': fields.KeywordField(),
            'title': fields.KeywordField(),
            'language': fields.KeywordField()
        }
    )
    position = fields.GeoPointField()

    country = fields.NestedField(
        properties={
            'id': fields.KeywordField(),
            'name': fields.KeywordField(),
            'code': fields.KeywordField(),
            'language': fields.KeywordField(),
        }
    )

    expertise = fields.NestedField(
        properties={
            'id': fields.KeywordField(),
            'name': fields.KeywordField(),
            'language': fields.KeywordField(),
        }
    )

    segments = fields.NestedField(
        properties={
            'id': fields.KeywordField(),
            'type': fields.KeywordField(attr='segment_type.slug'),
            'name': fields.KeywordField(),
            'closed': fields.BooleanField(),
            'language': fields.KeywordField(),
        }
    )

    is_online = fields.BooleanField()
    team_activity = fields.KeywordField()

    location = fields.NestedField(
        attr='location',
        properties={
            'id': fields.LongField(),
            'name': TextField(),
            'city': TextField(),
            'locality': TextField(),
            'type': fields.KeywordField(),
            'location_hint': fields.KeywordField(),
            'country': TextField(attr='country.name'),
            'country_code': TextField(attr='country.alpha2_code'),
            'formatted_address': TextField(),
            'geofeatures': fields.NestedField(properties={
                'id': fields.LongField(),
                'name': TextField(),
                'place_name': TextField(),
                'language': fields.KeywordField(),
                'feature_type': fields.KeywordField(),
                'is_primary': fields.BooleanField(),
                'country': TextField(),
                'country_code': TextField(),
            }),
        }
    )

    geofeature = fields.NestedField(
        properties={
            'id': fields.LongField(),
            'name': TextField(),
            'place_name': TextField(),
            'language': fields.KeywordField(),
            'feature_type': fields.KeywordField(),
            'is_primary': fields.BooleanField(),
            'country': TextField(),
            'country_code': TextField(),
        }
    )

    organization = fields.NestedField(
        properties={
            'id': fields.KeywordField(),
            'name': fields.KeywordField(),
        }
    )

    host_organization = fields.NestedField(
        attr='host_organization',
        properties={
            'id': fields.LongField(),
            'name': fields.TextField(),
            'logo': fields.TextField(),
        }
    )

    office = fields.NestedField(
        attr='office_location',
        properties={
            'id': fields.KeywordField(),
            'name': fields.KeywordField(),
        }
    )

    office_subregion = fields.NestedField(
        attr='office_location.subregion',
        properties={
            'id': fields.KeywordField(),
            'name': fields.KeywordField(),
        }
    )

    office_region = fields.NestedField(
        attr='office_location.subregion.region',
        properties={
            'id': fields.KeywordField(),
            'name': fields.KeywordField(),
        }
    )

    office_restriction = fields.NestedField(
        attr='office_restriction',
        properties={
            'restriction': TextField(),
            'office': fields.LongField(),
            'office_subregion': fields.LongField(),
            'office_region': fields.LongField(),
        }
    )

    contributors = fields.KeywordField()
    contributor_count = fields.IntegerField()
    contributor_stats = fields.ObjectField(
        properties={key: fields.IntegerField() for key in CONTRIBUTOR_STATS_KEYS}
    )
    registration_stats = fields.ObjectField(
        properties={key: fields.IntegerField() for key in REGISTRATION_STATUSES}
    )
    capacity = fields.IntegerField()
    donation_count = fields.IntegerField()
    activity_type = fields.KeywordField()

    start = fields.DateField()
    end = fields.DateField()

    dates = fields.NestedField(
        properties={
            'start': fields.DateField(),
            'end': fields.DateField(),
        }
    )

    duration = DateRangeField()
    activity_date = fields.DateField()

    def get_instances_from_related(self, related_instance):
        model = self.Django.model

        if isinstance(related_instance, Initiative):
            return model.objects.filter(initiative=related_instance)
        if isinstance(related_instance, Theme):
            return model.objects.filter(initiative__theme=related_instance)
        if isinstance(related_instance, Segment):
            return model.objects.filter(segments=related_instance)
        if isinstance(related_instance, Location):
            return model.objects.filter(office_location=related_instance)
        if isinstance(related_instance, Geolocation):
            return activities_for_geolocation(model, related_instance)
        if isinstance(related_instance, Theme.translations.field.model):
            return model.objects.filter(initiative__theme=related_instance.master)
        if isinstance(related_instance, (Contributor, Registration, Interest, Team)):
            return model.objects.filter(pk=related_instance.activity_id)

    class Django:
        related_models = (
            Initiative, Theme, Theme.translations.field.model, Segment, Location, Geolocation
        )
        model = Activity

    date_field = None

    @classmethod
    def search(cls, using=None, index=None):
        # Use search class that supports polymorphic models
        return Search(
            using=using or cls._doc_type.using,
            index=index or cls._doc_type.index,
            doc_type=[cls],
            model=cls._doc_type.model
        )

    def prepare_current_status(self, instance):
        if instance.states.current_state:
            return {
                'value': instance.states.current_state.value,
                'name': str(instance.states.current_state.name),
                'description': str(instance.states.current_state.description),
            }

    def prepare_image(self, instance):
        if instance.image:
            return {
                'id': instance.pk,
                'file': instance.image.file.name,
                'type': 'activity'
            }
        elif instance.initiative and instance.initiative.image:
            return {
                'id': instance.initiative.pk,
                'file': instance.initiative.image.file.name,
                'type': 'initiative'
            }

    def prepare_manager(self, instance):
        managers = [
            instance.owner.pk,
        ]
        if instance.initiative:
            managers.append(
                instance.initiative.owner.pk
            )

            for manager in instance.initiative.activity_managers.all():
                managers.append(manager.pk)
            if instance.initiative.promoter:
                managers.append(instance.initiative.promoter.pk)

        return managers

    def prepare_contributors(self, instance):
        return [
            contributor.user.pk for contributor
            in instance.contributors.filter(status__in=('succeeded', 'accepted'))
            if contributor.user
        ]

    def prepare_contributor_count(self, instance):
        counts = contributor_status_counts(instance)
        return counts['accepted'] + counts['succeeded']

    def prepare_contributor_stats(self, instance):
        counts = contributor_status_counts(instance)
        stats = {status: counts[status] for status in CONTRIBUTOR_STATUSES}
        stats['interested'] = self.interested_count(instance)
        return stats

    def interested_count(self, instance):
        # People who applied or joined since registering interest are no longer waiting for a spot.
        joined = instance.contributors.filter(
            status__in=('new',) + CONTRIBUTOR_STATUSES, user__isnull=False
        ).values('user_id')
        interests = instance.interests.exclude(user_id__in=joined)
        if isinstance(self._related_instance_to_ignore, Interest):
            interests = interests.exclude(pk=self._related_instance_to_ignore.pk)
        return interests.values('user_id').distinct().count()

    def prepare_registration_stats(self, instance):
        counts = status_counts(instance.registrations.all())
        return {key: counts[status] for key, status in REGISTRATION_STATUSES.items()}

    def prepare_donation_count(self, instance):
        return instance.contributors.instance_of(Donor).filter(status='succeeded').count()

    def prepare_type(self, instance):
        return str(instance.__class__.__name__.lower())

    def prepare_resource_name(self, instance):
        return str(instance.__class__.JSONAPIMeta.resource_name)

    def prepare_activity_type(self, instance):
        mapping = {
            "dateactivity": "time",
            "deadlineactivity": "time",
            "periodicactivity": "time",
            "scheduleactivity": "time",
            "registereddateactivity": "time",
            "funding": "funding",
            "collectactivity": "collect",
            "deed": "deed",
            "grantapplication": "grantapplication",
        }
        return mapping[str(instance.__class__.__name__.lower())]

    def prepare_country(self, instance):
        countries = []
        if instance.office_location and instance.office_location.country:
            countries += get_translated_country_list(instance.office_location.country)
        if hasattr(instance, 'place') and instance.place and instance.place.country:
            countries += get_translated_country_list(instance.place.country)
        if instance.initiative and instance.initiative.place and instance.initiative.place.country:
            countries += get_translated_country_list(instance.initiative.place.country)
        if hasattr(instance, 'location') and instance.location and instance.location.country:
            countries += get_translated_country_list(instance.location.country)
        if hasattr(instance, 'impact_location') and instance.impact_location and instance.impact_location.country:
            countries += get_translated_country_list(instance.impact_location.country)
        return deduplicate(countries)

    def prepare_location(self, instance):
        locations = []
        if hasattr(instance, 'location') and instance.location:
            geolocation = instance.location
            primary = geolocation.geofeature
            locations.append({
                'id': geolocation.id,
                'name': primary.place_name if primary else geolocation.formatted_address,
                'location_hint': getattr(instance, 'location_hint', None),
                'locality': locality_from_geolocation(geolocation),
                'country_code': geolocation.country.alpha2_code if geolocation.country else None,
                'country': geolocation.country.name if geolocation.country else None,
                'type': 'location'
            })
        if hasattr(instance, 'office_location') and instance.office_location:
            locations.append({
                'id': instance.office_location.pk,
                'name': instance.office_location.name,
                'locality': instance.office_location.city,
                'country_code': (
                    instance.office_location.country.alpha2_code if
                    instance.office_location.country else None
                ),
                'country': (
                    instance.office_location.country.name if
                    instance.office_location.country else None
                ),
                'type': 'office'
            })

        return locations

    def prepare_office_restriction(self, instance):
        office = instance.office_location
        return {
            'restriction': instance.office_restriction,
            'office': office.id if office else None,
            'subregion': office.subregion.id if office and office.subregion_id else None,
            'region': office.subregion.region.id if office and office.subregion and office.subregion.region else None
        }

    def prepare_expertise(self, instance):
        if hasattr(instance, 'expertise') and instance.expertise:
            return get_translated_list(instance.expertise)

    def prepare_theme(self, instance):
        if instance.theme:
            return get_translated_list(instance.theme)

    def prepare_geofeature(self, instance):
        location = geolocation_for_activity(instance)
        if not location or not location.geofeatures.exists():
            return []
        return geofeatures_for_geolocation(location)

    def prepare_categories(self, instance):
        categories = []
        for category in instance.categories.all():
            categories += get_translated_list(category, 'title')

        return categories

    def prepare_segments(self, instance):

        segments = []
        for segment in instance.segments.all():
            segments += get_translated_segments(segment)
        return segments

    def prepare_is_online(self, instance):
        if hasattr(instance, 'is_online'):
            return instance.is_online

    def prepare_is_upcoming(self, instance):
        return instance.status in ['open', 'full', 'registration_closed']

    def prepare_position(self, instance):
        return []

    def prepare_end(self, instance):
        return None

    def prepare_start(self, instance):
        return None

    def prepare_created(self, instance):
        return instance.created

    def prepare_organization(self, instance):
        org = getattr(instance, 'organization', None)
        if not org:
            return None

        return {
            'id': org.pk,
            'name': org.name,
        }

    def prepare_host_organization(self, instance):
        if not instance.host_organization:
            return None

        org = instance.host_organization
        logo = org.logo.file if org.logo else None
        logo_url = None
        if (
            logo
            and logo.name
            and logo.storage.exists(logo.name)
        ):
            try:
                logo_url = tenant_url(logo.url)
            except (ValueError, AttributeError, FileNotFoundError):
                logo_url = None

        return {
            'id': org.pk,
            'name': org.name,
            'logo': logo_url,
        }
