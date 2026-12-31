import datetime
import logging
from io import BytesIO

import pytz
import requests
from django.contrib.gis.geos import Point
from django.core.exceptions import ObjectDoesNotExist

from django.core.files import File
from django.db import connection
from django.db.models import F, Count, Value
from django.db.models.functions import Coalesce

from django.urls import reverse
from djmoney.money import Money
from rest_framework import exceptions
from rest_framework import serializers
from rest_framework.relations import RelatedField

from bluebottle.activities.models import RemoteMember
from bluebottle.activity_pub.adapters import adapter
from bluebottle.activity_pub.models import (
    EventAttendanceModeChoices, Image as ActivityPubImage, JoinModeChoices,
    ParticipationModeChoices, RepetitionModeChoices, SlotModeChoices, Create,
    ActivityPubModel, SubEvent
)
from bluebottle.activity_pub.serializers.base import FederatedObjectBaseSerializer
from bluebottle.activity_pub.serializers.fields import (
    FederatedIdField,
    TypeField,
    IdentifierField,
    mapbox_id_from_federated_identifiers,
)
from bluebottle.collect.models import CollectActivity, CollectType
from bluebottle.deeds.models import Deed
from bluebottle.files.models import Image
from bluebottle.files.serializers import ORIGINAL_SIZE
from bluebottle.funding.models import Funding
from bluebottle.geo.models import Country, Geolocation
from bluebottle.grant_management.models import GrantApplication
from bluebottle.members.models import Member
from bluebottle.organizations.models import Organization
from bluebottle.time_based.models import (
    DateActivitySlot, DeadlineActivity, DateActivity,
    PeriodicSlot, RegisteredDateActivity,
    PeriodicActivity, ScheduleActivity, ScheduleSlot,
    TeamScheduleSlot,
    Team
)
from bluebottle.utils.fields import RichTextField
from bluebottle.utils.models import get_default_language

from bluebottle.activity_pub.utils import get_platform_actor

logger = logging.getLogger(__name__)


class ImageSerializer(FederatedObjectBaseSerializer):
    type = TypeField('Image')

    url = serializers.SerializerMethodField()
    name = serializers.CharField(allow_null=True, allow_blank=True, required=False)
    type = TypeField('Image')

    def get_url(self, instance):
        organization = instance.organization_logo_set.first()
        if organization:
            path = reverse('organization-logo', args=(organization.pk, ORIGINAL_SIZE))
        else:
            path = reverse('activity-image', args=(instance.activity_set.first().pk, ORIGINAL_SIZE))
        return connection.tenant.build_absolute_url(path)

    def create(self, validated_data):
        if not validated_data:
            return None

        image = ActivityPubImage.objects.from_iri(validated_data['id'])

        response = requests.get(image.url, timeout=30)
        response.raise_for_status()

        validated_data['file'] = File(BytesIO(response.content), name=validated_data['name'] or '')
        validated_data.pop('type', None)

        return super().create(validated_data)

    def update(self, instance, validated_data):
        try:
            origin = instance.origin
        except ObjectDoesNotExist:
            origin = None

        if origin is None or origin.iri != validated_data.get('id'):
            return self.create(validated_data)

        return super().update(instance, validated_data)

    class Meta:
        model = Image
        fields = FederatedObjectBaseSerializer.Meta.fields + (
            'url', 'name'
        )


class ImageField(serializers.Field):
    def to_internal_value(self, data):
        if not data:
            return None
        try:
            image = ActivityPubImage.objects.from_iri(data)
            image_url = image.url

            response = requests.get(image_url, timeout=30)
            response.raise_for_status()

            request = self.context.get('request')
            user = getattr(request, 'user', None)

            return Image.objects.create(
                file=File(BytesIO(response.content), name=image.name or ''),
                owner=user if user and user.is_authenticated else None,
                used=True,
            )
        except requests.exceptions.HTTPError as e:
            # If image is not found (404), log and return None since logo is an optional field
            if e.response.status_code == 404:
                logger.warning(f"Image not found (404) for IRI {data}, skipping logo field")
                return None
            # Re-raise other HTTP errors
            raise

    def to_representation(self, value):
        if not value:
            return None
        return value.file


class DateField(serializers.Field):
    def to_internal_value(self, data):
        try:
            return datetime.datetime.fromisoformat(data).date()
        except ValueError as e:
            raise exceptions.ValidationError(str(e))

    def to_representation(self, value):
        if isinstance(value, datetime.date):
            value = pytz.utc.localize(
                datetime.datetime(
                    value.year, value.month, value.day
                )
            )

        return value


class CountryField(serializers.CharField):
    def to_internal_value(self, data):
        result = super().to_internal_value(data)

        if result:
            try:
                return Country.objects.get(alpha2_code=result)
            except Country.DoesNotExist:
                raise exceptions.ValidationError(f'Unknown country code: {result}')


class AddressIdField(FederatedIdField):
    def to_representation(self, value):
        if hasattr(value, 'origin') and value.origin:
            return value.origin.address.pub_url

        if hasattr(value, 'activity_pub_model') and value.activity_pub_model:
            return value.activity_pub_model.address.pub_url


class AddressSerializer(FederatedObjectBaseSerializer):
    id = AddressIdField()
    type = TypeField('Address')

    street_address = serializers.CharField(
        source='street', required=False, allow_null=True, allow_blank=True
    )
    postal_code = serializers.CharField(required=False, allow_null=True, allow_blank=True)

    locality = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    region = serializers.CharField(
        source='province', required=False, allow_null=True, allow_blank=True
    )
    country = CountryField(source='country.code', required=False, allow_null=True)

    class Meta:
        model = Geolocation
        fields = FederatedObjectBaseSerializer.Meta.fields + (
            'street_address', 'postal_code', 'locality',
            'region', 'country'
        )

    def to_internal_value(self, data):
        result = super().to_internal_value(data)
        result.pop('id', None)
        return result

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if not data.get('locality'):
            for feature in instance.geofeatures.all():
                if feature.feature_type in ('place', 'locality') and feature.name:
                    data['locality'] = feature.name
                    break
        return data


class MemberSerializer(FederatedObjectBaseSerializer):
    type = TypeField('Person')
    name = serializers.CharField(source="full_name", allow_null=True, read_only=True)
    given_name = serializers.CharField(source="first_name", allow_null=True)
    family_name = serializers.CharField(source="last_name", allow_null=True)
    email = serializers.CharField(allow_null=True)
    summary = serializers.CharField(
        source='description',
        allow_blank=True,
        allow_null=True,
        required=False
    )
    icon = ImageField(source='logo', required=False, allow_null=True)

    class Meta:
        model = Member
        fields = FederatedObjectBaseSerializer.Meta.fields + (
            'name', 'family_name', 'given_name', 'email', 'summary', 'icon'
        )

    def save(self, *args, **kwargs):
        try:
            self.instance = RemoteMember.objects.get(origin__iri=self.validated_data['id'])
        except RemoteMember.DoesNotExist:
            pass

        return super().save(*args, **kwargs)

    def create(self, validated_data):
        result = RemoteMember.objects.create(
            **dict(
                (key, value) for key, value in validated_data.items() if
                key not in ['id', 'type']
            )
        )

        origin = ActivityPubModel.objects.from_iri(validated_data['id'])
        if origin:
            origin.adopted = result
            origin.save()

        return result


class OrganizationSerializer(FederatedObjectBaseSerializer):
    type = TypeField('Organization')
    name = serializers.CharField(allow_null=True)
    preferred_username = serializers.CharField(allow_null=True, source='slug')
    summary = serializers.CharField(
        source='slogan',
        allow_blank=True,
        allow_null=True,
        required=False
    )
    content = RichTextField(
        source='story',
        allow_blank=True,
        allow_null=True,
        required=False
    )
    icon = ImageSerializer(source='logo', required=False, allow_null=True)

    class Meta:
        model = Organization
        fields = FederatedObjectBaseSerializer.Meta.fields + (
            'name', 'summary', 'content', 'icon', 'preferred_username'
        )


class RelatedCaptainField(RelatedField):
    def get_queryset(self):
        # TODO: filter queryset on correct types
        return DateActivity.objects.all()

    def to_representation(self, value):
        user = value.user if value.user else value.remote_user

        if hasattr(user, 'activity_pub_model'):
            return user.activity_pub_model.pub_url
        else:
            return adapter.sync(user).pub_url

    def to_internal_value(self, data):
        if isinstance(data, str):
            data = {'id': data}

        activity_pub_model = ActivityPubModel.objects.from_iri(data['id'])

        if activity_pub_model.is_local:
            return {'user': activity_pub_model.origin}
        else:
            return {'remote_user': activity_pub_model.adopted}


class TeamSerializer(FederatedObjectBaseSerializer):
    type = TypeField('Team')
    name = serializers.CharField(allow_null=True)
    summary = serializers.CharField(
        source='description',
        allow_blank=True,
        allow_null=True,
        required=False
    )
    captain = RelatedCaptainField(source='*')

    class Meta:
        model = Team
        fields = FederatedObjectBaseSerializer.Meta.fields + (
            'name', 'summary', 'captain'
        )


class FormattedAddressField(serializers.CharField):
    def __init__(self, *args, **kwargs):
        kwargs['source'] = '*'

        super().__init__(*args, **kwargs)

    def to_representation(self, value):
        geofeature = value.geofeature
        name = geofeature and (geofeature.place_name or geofeature.name)
        return name or value.formatted_address or value.locality or '-'

    def to_internal_value(self, value):
        return {'formatted_address': value}


class LocationSerializer(FederatedObjectBaseSerializer):
    type = TypeField('Place')
    latitude = serializers.FloatField(source='position.y', allow_null=True)
    longitude = serializers.FloatField(source='position.x', allow_null=True)
    name = FormattedAddressField()
    place_type = serializers.SerializerMethodField()
    identifier = IdentifierField(required=False, allow_null=True)

    def get_place_type(self, obj):
        if obj.geofeature and obj.geofeature.feature_type:
            if obj.geofeature.feature_type == 'place':
                return 'city'
            return obj.geofeature.feature_type
        return None

    address = AddressSerializer(source='*', allow_null=True)

    class Meta:
        model = Geolocation
        fields = FederatedObjectBaseSerializer.Meta.fields + (
            'latitude', 'longitude', 'name', 'place_type', 'identifier', 'address',
        )

    def to_internal_value(self, data):
        internal_value = super().to_internal_value(data)

        try:
            internal_value['country'] = internal_value['country']['code']
        except KeyError:
            pass

        try:
            internal_value['position'] = Point(
                float(internal_value['position']['x']),
                float(internal_value['position']['y'])
            )
        except KeyError:
            pass

        return internal_value

    def create(self, validated_data):
        identifiers = validated_data.pop('identifier', None)
        validated_data.pop('place_type', None)
        mapbox_id = mapbox_id_from_federated_identifiers(identifiers)
        if mapbox_id:
            validated_data['mapbox_id'] = mapbox_id

        return super().create(validated_data)


class BaseFederatedActivitySerializer(FederatedObjectBaseSerializer):
    name = serializers.CharField(source='title')
    summary = RichTextField(source='description', allow_blank=True, allow_null=True)
    image = ImageSerializer(required=False, allow_null=True)
    organization = OrganizationSerializer(required=False, allow_null=True)
    url = serializers.SerializerMethodField()
    video_url = serializers.URLField(required=False, allow_null=True, allow_blank=True)

    contributor_count = serializers.SerializerMethodField(required=False, allow_null=True)

    def get_contributors(self, obj):
        return obj.active_contributors

    def get_contributor_count(self, obj):
        """
        A mapping from source iri to contributor count for that source
        """
        return list(self.get_contributors(obj).annotate(
            source=Coalesce(F('remote_user__origin__source__iri'), Value(get_platform_actor().pub_url))
        ).values(
            'source'
        ).annotate(
            count=Count('source')
        ))

    def get_url(self, obj):
        return connection.tenant.build_absolute_url(
            obj.get_absolute_url()
        )

    def create(self, validated_data):
        source = Create.objects.get(object__iri=validated_data['id']).actor
        follow = source.follow_set.get()
        if follow.default_owner and not validated_data.get('owner'):
            validated_data['owner'] = follow.default_owner

        validated_data['host_organization'] = source.adopted

        return super().create(validated_data)

    class Meta(FederatedObjectBaseSerializer.Meta):
        fields = FederatedObjectBaseSerializer.Meta.fields + (
            'name', 'summary', 'image', 'organization', 'contributor_count', 'url', 'video_url'
        )


class FederatedDeedSerializer(BaseFederatedActivitySerializer):
    type = TypeField('GoodDeed')

    start_time = DateField(source='start', allow_null=True)
    end_time = DateField(source='end', allow_null=True)

    class Meta(BaseFederatedActivitySerializer.Meta):
        model = Deed
        fields = BaseFederatedActivitySerializer.Meta.fields + (
            'start_time', 'end_time', 'contributor_count'
        )


class ParlerNameRelatedField(serializers.RelatedField):
    def __init__(self, *, name_field="name", create_if_missing=True, **kwargs):
        self.name_field = name_field
        self.create_if_missing = create_if_missing
        super().__init__(**kwargs)

    def to_representation(self, value):
        lang = get_default_language()
        translated = value.safe_translation_getter(
            self.name_field,
            language_code=lang,
            any_language=True,
        )
        return translated

    def to_internal_value(self, data):
        if data is None or data == "":
            return None
        if not isinstance(data, str):
            raise serializers.ValidationError("Expected a string.")

        lang = get_default_language()
        qs = self.get_queryset()
        if qs is None:
            raise serializers.ValidationError("No queryset provided for related field.")

        try:
            obj = qs.translated(lang, **{self.name_field: data}).get()
            return obj
        except qs.model.DoesNotExist:
            if not self.create_if_missing:
                raise serializers.ValidationError(f"Unknown {qs.model.__name__}: {data}")

        obj = qs.model()
        obj.set_current_language(lang)
        setattr(obj, self.name_field, data)
        obj.save()
        return obj


class FederatedCollectSerializer(BaseFederatedActivitySerializer):
    type = TypeField('CollectCampaign')

    start_time = DateField(source='start', allow_null=True)
    end_time = DateField(source='end', allow_null=True)
    collect_type = ParlerNameRelatedField(
        queryset=CollectType.objects.all(),
        allow_null=True,
        required=False,
        create_if_missing=True,
    )
    target = serializers.FloatField(allow_null=True, required=False)
    donated = serializers.FloatField(source='realized', allow_null=True, required=False)
    location = LocationSerializer(allow_null=True, required=False)

    class Meta(BaseFederatedActivitySerializer.Meta):
        model = CollectActivity
        fields = BaseFederatedActivitySerializer.Meta.fields + (
            'start_time', 'end_time',
            'collect_type', 'target', 'donated', 'realized',
            'location',
        )


class FederatedFundingSerializer(BaseFederatedActivitySerializer):
    type = TypeField('CrowdFunding')

    location = LocationSerializer(source='impact_location', allow_null=True, required=False)

    end_time = serializers.DateTimeField(source='deadline')
    target = serializers.DecimalField(source='target.amount', decimal_places=2, max_digits=10)
    target_currency = serializers.CharField(source='target.currency')
    donated = serializers.DecimalField(source='amount_raised.amount', decimal_places=2, max_digits=10)
    donated_currency = serializers.CharField(source='amount_raised.currency')

    class Meta(BaseFederatedActivitySerializer.Meta):
        model = Funding
        fields = BaseFederatedActivitySerializer.Meta.fields + (
            'location', 'end_time',
            'target', 'target_currency',
            'donated', 'donated_currency'
        )

    def to_internal_value(self, validated_data):
        internal_value = super().to_internal_value(validated_data)
        if internal_value.get('target'):
            internal_value['target'] = Money(
                **internal_value['target']
            )
        if internal_value.get('amount_raised'):
            donated = internal_value.pop('amount_raised')
            internal_value['amount_donated'] = Money(
                **donated
            )

        return internal_value


class FederatedGrantApplicationSerializer(BaseFederatedActivitySerializer):
    type = TypeField('GrantApplication')

    location = LocationSerializer(source='impact_location', allow_null=True, required=False)

    start_time = serializers.DateTimeField(source='started', required=False, allow_null=True)
    target = serializers.DecimalField(
        source='target.amount',
        decimal_places=2,
        max_digits=10,
        required=False,
        allow_null=True,
    )
    target_currency = serializers.CharField(source='target.currency', required=False, allow_null=True)

    class Meta(BaseFederatedActivitySerializer.Meta):
        model = GrantApplication
        fields = BaseFederatedActivitySerializer.Meta.fields + (
            'location', 'start_time',
            'target', 'target_currency',
        )

    def create(self, validated_data):
        if validated_data.get('target'):
            validated_data['target'] = Money(
                **validated_data['target']
            )
        return super().create(validated_data)

    def update(self, instance, validated_data):
        if validated_data.get('target'):
            validated_data['target'] = Money(
                **validated_data['target']
            )
        return super().update(instance, validated_data)


class EventAttendanceModeField(serializers.Field):
    def __init__(self, *args, **kwargs):
        kwargs['source'] = 'is_online'
        super().__init__(*args, **kwargs)

    def to_representation(self, value):
        return (
            EventAttendanceModeChoices.online if value else EventAttendanceModeChoices.offline
        )

    def to_internal_value(self, value):
        if value == EventAttendanceModeChoices.online:
            return True
        elif value == EventAttendanceModeChoices.offline:
            return False


class JoinModeField(serializers.Field):
    def __init__(self, *args, **kwargs):
        kwargs['source'] = kwargs.get('source', 'review')
        kwargs['required'] = False
        kwargs['allow_null'] = True

        super().__init__(*args, **kwargs)

    def to_representation(self, value):
        return (
            JoinModeChoices.review if value else JoinModeChoices.open
        )

    def to_internal_value(self, value):
        if value == JoinModeChoices.review:
            return True
        else:
            return False


class ParticipationModeField(serializers.Field):
    def __init__(self, *args, **kwargs):
        kwargs['source'] = kwargs.get('source', 'team_activity')
        kwargs['required'] = False
        kwargs['allow_null'] = True
        super().__init__(*args, **kwargs)

    def to_representation(self, value):
        if value == 'teams':
            return ParticipationModeChoices.teams
        return ParticipationModeChoices.individuals

    def to_internal_value(self, value):
        if value == ParticipationModeChoices.teams:
            return 'teams'
        return 'individuals'


class RepetitionModeField(serializers.Field):
    def __init__(self, *args, **kwargs):
        kwargs['source'] = kwargs.get('source', 'period')
        kwargs['required'] = False
        kwargs['allow_null'] = True

        super().__init__(*args, **kwargs)

    mapping = {
        'days': RepetitionModeChoices.daily,
        'weeks': RepetitionModeChoices.weekly,
        'months': RepetitionModeChoices.monthly,
    }

    def to_representation(self, value):
        return self.mapping[value]

    def to_internal_value(self, value):
        mapping = {v: k for k, v in self.mapping.items()}
        return mapping[value]


class FederatedDeadlineActivitySerializer(BaseFederatedActivitySerializer):
    type = TypeField('DoGoodEvent')

    location = LocationSerializer(allow_null=True, required=False)

    start_time = DateField(source='start', allow_null=True)
    end_time = DateField(source='deadline', allow_null=True)
    application_deadline = DateField(source='registration_deadline', allow_null=True)

    event_attendance_mode = EventAttendanceModeField()
    join_mode = JoinModeField()
    duration = serializers.DurationField(allow_null=True)

    class Meta(BaseFederatedActivitySerializer.Meta):
        model = DeadlineActivity
        fields = BaseFederatedActivitySerializer.Meta.fields + (
            'capacity',
            'location', 'start_time', 'end_time', 'application_deadline',
            'event_attendance_mode', 'duration', 'join_mode'
        )


class FederatedRegisteredDateActivitySerializer(BaseFederatedActivitySerializer):
    type = TypeField('DoGoodEvent')

    location = LocationSerializer(allow_null=True, required=False)

    start_time = serializers.DateTimeField(source='start', allow_null=True)
    end_time = serializers.DateTimeField(source='end', allow_null=True, read_only=True)
    duration = serializers.DurationField(allow_null=True)

    event_attendance_mode = serializers.SerializerMethodField()
    join_mode = serializers.SerializerMethodField()

    class Meta(BaseFederatedActivitySerializer.Meta):
        model = RegisteredDateActivity
        fields = BaseFederatedActivitySerializer.Meta.fields + (
            'location', 'start_time', 'end_time',
            'duration', 'join_mode', 'event_attendance_mode'
        )

    def get_join_mode(self, obj):
        return JoinModeChoices.selected

    def get_event_attendance_mode(self, obj):
        return (
            EventAttendanceModeChoices.online if obj.location else EventAttendanceModeChoices.offline
        )


class RelatedParentField(RelatedField):
    def get_queryset(self):
        # TODO: filter queryset on correct types
        return DateActivity.objects.all()

    def to_representation(self, value):
        if hasattr(value, 'activity_pub_model'):
            return value.activity_pub_model.pub_url

    def to_internal_value(self, data):
        if isinstance(data, str):
            data = {'id': data}

        activity_pub_model = ActivityPubModel.objects.from_iri(data['id'])
        if activity_pub_model.is_local:
            return activity_pub_model.origin
        else:
            return activity_pub_model.adopted


class DateSlotsSerializer(FederatedObjectBaseSerializer):
    type = TypeField('subEvent')

    name = serializers.CharField(source='title', required=False, allow_null=True, allow_blank=True)
    start_time = serializers.DateTimeField(source='start', allow_null=True, required=False)
    end_time = serializers.DateTimeField(source='end', read_only=True)
    location = LocationSerializer(allow_null=True, required=False)

    event_attendance_mode = EventAttendanceModeField(required=False, allow_null=True)

    duration = serializers.DurationField(required=False, allow_null=True)

    capacity = serializers.IntegerField(required=False, allow_null=True)
    status = serializers.CharField(required=False, allow_null=True)
    location_hint = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    online_meeting_url = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    parent = RelatedParentField(source='activity')

    contributor_count = serializers.SerializerMethodField(required=False, allow_null=True)

    class Meta(BaseFederatedActivitySerializer.Meta):
        model = DateActivitySlot
        fields = FederatedObjectBaseSerializer.Meta.fields + (
            'name', 'location', 'start_time', 'end_time',
            'event_attendance_mode', 'duration', 'capacity',
            'status', 'location_hint', 'online_meeting_url',
            'parent', 'contributor_count',
        )

    def get_contributors(self, obj):
        return obj.participants.filter(status__in=['accepted', 'succeeded'])

    def get_contributor_count(self, obj):
        """
        A mapping from source iri to contributor count for that source
        """
        return list(self.get_contributors(obj).annotate(
            source=Coalesce(F('remote_user__origin__source__iri'), Value(get_platform_actor().pub_url))
        ).values(
            'source'
        ).annotate(
            count=Count('source')
        ))


class ScheduleSlotsSerializer(FederatedObjectBaseSerializer):
    type = TypeField('subEvent')

    start_time = serializers.DateTimeField(source='start', allow_null=True, required=False)
    end_time = serializers.DateTimeField(source='end', read_only=True)
    location = LocationSerializer(allow_null=True, required=False)

    event_attendance_mode = EventAttendanceModeField(required=False, allow_null=True)

    duration = serializers.DurationField(required=False, allow_null=True)

    status = serializers.CharField(required=False, allow_null=True)
    location_hint = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    online_meeting_url = serializers.CharField(required=False, allow_null=True, allow_blank=True)

    parent = RelatedParentField(source='activity')

    class Meta(BaseFederatedActivitySerializer.Meta):
        model = ScheduleSlot
        fields = FederatedObjectBaseSerializer.Meta.fields + (
            'location', 'start_time', 'end_time',
            'event_attendance_mode', 'duration',
            'status', 'location_hint', 'online_meeting_url',
            'parent',
        )


class TeamScheduleSlotsSerializer(ScheduleSlotsSerializer):
    type = TypeField('subEvent')

    class Meta(ScheduleSlotsSerializer.Meta):
        model = TeamScheduleSlot


class PeriodicSlotsSerializer(FederatedObjectBaseSerializer):
    type = TypeField('subEvent')

    start_time = serializers.DateTimeField(source='start', allow_null=True, required=False)
    end_time = serializers.DateTimeField(source='end', read_only=True)

    duration = serializers.DurationField(required=False, allow_null=True)

    status = serializers.CharField(required=False, allow_null=True)

    parent = RelatedParentField(source='activity')

    class Meta(BaseFederatedActivitySerializer.Meta):
        model = PeriodicSlot
        fields = FederatedObjectBaseSerializer.Meta.fields + (
            'start_time',
            'end_time',
            'duration',
            'status',
            'parent',
        )


class FederatedDateActivitySerializer(BaseFederatedActivitySerializer):
    type = TypeField('DoGoodEvent')

    sub_event = DateSlotsSerializer(many=True, source='publishable_slots')
    join_mode = JoinModeField()
    application_deadline = DateField(source='registration_deadline', allow_null=True)

    class Meta(BaseFederatedActivitySerializer.Meta):
        model = DateActivity
        fields = BaseFederatedActivitySerializer.Meta.fields + (
            'capacity', 'sub_event', 'review', 'join_mode', 'application_deadline',
        )

    def get_contributors(self, obj):
        return obj.participants.filter(status__in=['accepted', 'new', 'succeeded'])

    def create(self, validated_data):
        slots = validated_data.pop('publishable_slots', None)
        if slots is None:
            slots = validated_data.pop('slots', [])
        result = super().create(validated_data)

        field = self.fields['sub_event']
        for slot in slots:
            slot['activity'] = result

        validated_data[field.source] = field.create(slots)

        return result

    def update(self, instance, validated_data):
        slots = validated_data.pop('publishable_slots', validated_data.pop('slots', []))
        result = super().update(instance, validated_data)

        field = self.fields['sub_event']
        validated_data['publishable_slots'] = []
        for index, slot in enumerate(slots):
            slot['activity'] = result
            field.child.initial_data = self.initial_data['sub_event'][index]
            validated_data['publishable_slots'].append(
                field.child.update(
                    SubEvent.objects.from_iri(slot.pop('id')).adopted,
                    slot
                )
            )

        return result


class FederatedPeriodicActivitySerializer(BaseFederatedActivitySerializer):
    type = TypeField('DoGoodEvent')

    location = LocationSerializer(allow_null=True, required=False)
    image = ImageSerializer(required=False, allow_null=True)
    start_time = DateField(source='start', allow_null=True)
    end_time = DateField(source='deadline', allow_null=True)
    application_deadline = DateField(source='registration_deadline', allow_null=True)
    duration = serializers.DurationField(allow_null=True)
    repetition_mode = RepetitionModeField()
    event_attendance_mode = EventAttendanceModeField()
    join_mode = JoinModeField()
    slot_mode = serializers.SerializerMethodField()

    def get_slot_mode(self, obj):
        return SlotModeChoices.periodic

    def get_contributors(self, obj):
        return obj.registrations.filter(status__in=['accepted', 'new'])

    class Meta(BaseFederatedActivitySerializer.Meta):
        model = PeriodicActivity
        fields = BaseFederatedActivitySerializer.Meta.fields + (
            'location', 'start_time', 'end_time', 'application_deadline',
            'duration', 'join_mode', 'event_attendance_mode',
            'repetition_mode', 'slot_mode'
        )


class FederatedScheduleActivitySerializer(BaseFederatedActivitySerializer):
    type = TypeField('DoGoodEvent')

    location = LocationSerializer(allow_null=True, required=False)

    start_time = DateField(source='start', allow_null=True)
    end_time = DateField(source='deadline', allow_null=True)
    application_deadline = DateField(source='registration_deadline', allow_null=True)
    duration = serializers.DurationField(allow_null=True)

    event_attendance_mode = EventAttendanceModeField()
    join_mode = JoinModeField()
    participation_mode = ParticipationModeField()
    slot_mode = serializers.SerializerMethodField()

    def get_slot_mode(self, obj):
        return SlotModeChoices.scheduled

    def get_contributors(self, obj):
        if obj.team_activity == 'teams':
            return obj.registrations.filter(status__in=['new', 'accepted'])
        else:
            return obj.active_participants

    class Meta(BaseFederatedActivitySerializer.Meta):
        model = ScheduleActivity
        fields = BaseFederatedActivitySerializer.Meta.fields + (
            'location', 'start_time', 'end_time', 'application_deadline',
            'event_attendance_mode', 'duration', 'join_mode', 'participation_mode',
            'slot_mode', 'capacity'
        )
