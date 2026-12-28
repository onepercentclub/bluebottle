from urllib.parse import urlparse

from django.urls import resolve, Resolver404
from rest_framework import serializers
from rest_framework.relations import RelatedField

from bluebottle.activity_pub.clients import client
from bluebottle.activity_pub.models import (
    Accept,
    CrowdFunding,
    CollectCampaign,
    Address,
    Place,
    Follow,
    Inbox,
    Outbox,
    Person,
    PublicKey,
    Create,
    Reject,
    Update,
    Delete,
    Start,
    Cancel,
    Finish,
    Lock,
    Join,
    Leave,
    Remove,
    Team,
    Organization,
    GoodDeed,
    Image,
    DoGoodEvent,
    SubEvent,
    GrantApplication,
    Service,
    HandprintOrganization,
    OrganizationLink,
    Handprint,
    Actor,
)
from bluebottle.activity_pub.exceptions import ActivityNotStored
from bluebottle.activity_pub.serializers.base import BaseActivityPubSerializer
from bluebottle.activity_pub.serializers.relations import RelatedResourceField
from bluebottle.activity_pub.utils import is_local
from bluebottle.activity_pub.serializers.fields import TypeField, IdentifierField


class InboxSerializer(BaseActivityPubSerializer):
    type = TypeField('inbox')

    class Meta(BaseActivityPubSerializer.Meta):
        model = Inbox


class OutboxSerializer(BaseActivityPubSerializer):
    type = TypeField('outbox')

    class Meta(BaseActivityPubSerializer.Meta):
        model = Outbox


class PublicKeySerializer(BaseActivityPubSerializer):
    type = TypeField('publicKey')
    public_key_pem = serializers.CharField(allow_blank=True)

    class Meta(BaseActivityPubSerializer.Meta):
        model = PublicKey
        fields = BaseActivityPubSerializer.Meta.fields + ('public_key_pem',)


class PersonSerializer(BaseActivityPubSerializer):
    type = TypeField('Person')
    inbox = RelatedResourceField(type='inbox', required=False, allow_null=True)
    outbox = RelatedResourceField(type='outbox', required=False, allow_null=True)
    public_key = RelatedResourceField(type='publicKey', include=True, required=False, allow_null=True)
    name = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    given_name = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    family_name = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    email = serializers.CharField(required=False, allow_null=True, allow_blank=True)

    class Meta(BaseActivityPubSerializer.Meta):
        fields = BaseActivityPubSerializer.Meta.fields + (
            'inbox', 'outbox', 'public_key', 'name', 'given_name', 'family_name', 'email'
        )
        model = Person

    def create(self, validated_data):
        if 'request' in self.context:
            validated_data['source'] = self.context['request'].auth

        return super().create(validated_data)


class ImageSerializer(BaseActivityPubSerializer):
    type = TypeField('Image')
    url = serializers.URLField()
    name = serializers.CharField(required=False, allow_null=True, allow_blank=True)

    class Meta(BaseActivityPubSerializer.Meta):
        model = Image
        fields = BaseActivityPubSerializer.Meta.fields + ('url', 'name', )


class OrganizationSerializer(BaseActivityPubSerializer):
    type = TypeField('Organization')
    inbox = RelatedResourceField(type='inbox', required=False, allow_null=True)
    outbox = RelatedResourceField(type='outbox', required=False, allow_null=True)
    public_key = RelatedResourceField(type='publicKey', include=True, required=False, allow_null=True)
    name = serializers.CharField()
    summary = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    content = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    icon = RelatedResourceField(type='Image', required=False, allow_null=True)
    image = RelatedResourceField(type='Image', required=False, allow_null=True, include=True)
    preferred_username = serializers.CharField(required=False, allow_null=True)

    class Meta(BaseActivityPubSerializer.Meta):
        fields = BaseActivityPubSerializer.Meta.fields + (
            'inbox', 'outbox', 'public_key', 'name', 'summary', 'content',
            'image', 'icon', 'preferred_username'
        )
        model = Organization


class ServiceSerializer(BaseActivityPubSerializer):
    type = TypeField('Service')
    inbox = RelatedResourceField(type='inbox', required=False, allow_null=True)
    outbox = RelatedResourceField(type='outbox', required=False, allow_null=True)
    public_key = RelatedResourceField(type='publicKey', include=True, required=False, allow_null=True)
    name = serializers.CharField()
    summary = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    preferred_username = serializers.CharField(required=False, allow_null=True)

    class Meta(BaseActivityPubSerializer.Meta):
        fields = BaseActivityPubSerializer.Meta.fields + (
            'inbox', 'outbox', 'public_key', 'name', 'summary', 'preferred_username'
        )
        model = Service


class HandprintOrganizationSerializer(BaseActivityPubSerializer):
    type = TypeField('HandprintOrganization')
    name = serializers.CharField()
    summary = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    url = serializers.URLField(required=False, allow_blank=True, allow_null=True)

    class Meta(BaseActivityPubSerializer.Meta):
        fields = BaseActivityPubSerializer.Meta.fields + ('name', 'summary', 'url')
        model = HandprintOrganization


class LocalOrganizationField(RelatedField):
    """
    The actor IRI of an organization on this platform. Remote or unknown organizations are invalid.
    """
    default_error_messages = {
        'invalid': 'Expected the actor IRI of an organization on this platform, got {iri}.',
    }

    def get_queryset(self):
        # Import here: the star import of federated_activities at the bottom of this module
        # shadows the module level Organization with the bluebottle organization model.
        from bluebottle.activity_pub.models import Organization as OrganizationActor

        return OrganizationActor.objects.filter(iri__isnull=True)

    def to_representation(self, value):
        return value.pub_url

    def to_internal_value(self, data):
        iri = data.get('id') if isinstance(data, dict) else data

        if isinstance(iri, str) and is_local(iri):
            try:
                match = resolve(urlparse(iri).path)
            except Resolver404:
                match = None

            if (
                match and
                match.url_name == 'resource' and
                match.kwargs.get('type') == 'organization'
            ):
                organization = self.get_queryset().filter(pk=match.kwargs['pk']).first()
                if organization:
                    return organization

        self.fail('invalid', iri=iri)


class OrganizationLinkSerializer(BaseActivityPubSerializer):
    type = TypeField('OrganizationLink')
    organization = LocalOrganizationField()
    handprint_organization = RelatedResourceField(type='HandprintOrganization', include=True)
    requested_by = serializers.CharField(required=False, allow_blank=True, allow_null=True)

    class Meta(BaseActivityPubSerializer.Meta):
        fields = BaseActivityPubSerializer.Meta.fields + (
            'organization', 'handprint_organization', 'requested_by'
        )
        model = OrganizationLink


class HandprintOrganizationIriField(RelatedField):
    """
    The IRI of a HandprintOrganization this platform already knows (from a link), or None.
    """
    def get_queryset(self):
        return HandprintOrganization.objects.all()

    def to_representation(self, value):
        return value.pub_url

    def to_internal_value(self, data):
        iri = data.get('id') if isinstance(data, dict) else data
        return self.get_queryset().filter(iri=iri).first()


class HandprintSerializer(BaseActivityPubSerializer):
    type = TypeField('Handprint')
    attributed_to = HandprintOrganizationIriField(source='handprint_organization', allow_null=True)
    name = serializers.CharField()
    year = serializers.IntegerField()
    verified_at = serializers.DateTimeField(required=False, allow_null=True)
    currency = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    total_impact = serializers.IntegerField(required=False, allow_null=True)
    sdg_impact = serializers.JSONField(required=False)

    class Meta(BaseActivityPubSerializer.Meta):
        fields = BaseActivityPubSerializer.Meta.fields + (
            'attributed_to', 'name', 'year', 'verified_at', 'currency', 'total_impact', 'sdg_impact'
        )
        model = Handprint

    def validate_sdg_impact(self, value):
        # JSON-LD compaction of a one item @list still yields a list, but be lenient with single objects
        if value is None:
            return []
        if isinstance(value, dict):
            return [value]
        return value


def get_handprint_object(validated_data):
    """The validated Handprint and the sending actor of an incoming activity, or (None, None)."""
    obj = validated_data.get('object')
    if isinstance(obj, dict) and obj.get('type') == 'Handprint':
        actor_data = validated_data.get('actor') or {}
        actor = Actor.objects.filter(iri=actor_data.get('iri')).first() if actor_data.get('iri') else None
        return (obj, actor)
    return (None, None)


class TeamSerializer(BaseActivityPubSerializer):
    type = TypeField('Team')
    name = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    summary = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    captain = RelatedResourceField(
        type='Person', allow_null=True, required=False, include=True
    )

    class Meta(BaseActivityPubSerializer.Meta):
        model = Team
        fields = BaseActivityPubSerializer.Meta.fields + (
            'name', 'summary', 'captain',
        )


class AddressSerializer(BaseActivityPubSerializer):
    type = TypeField('Address')

    summary = serializers.CharField(required=False, allow_null=True, allow_blank=True)

    street_address = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    postal_code = serializers.CharField(required=False, allow_null=True, allow_blank=True)

    locality = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    region = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    country = serializers.CharField(required=False, allow_null=True, allow_blank=True)

    class Meta(BaseActivityPubSerializer.Meta):
        model = Address
        fields = BaseActivityPubSerializer.Meta.fields + (
            'street_address', 'postal_code', 'locality', 'region', 'country', 'summary'
        )


class PlaceSerializer(BaseActivityPubSerializer):
    type = TypeField('Place')

    latitude = serializers.FloatField()
    longitude = serializers.FloatField()
    name = serializers.CharField()
    place_type = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    identifier = IdentifierField(required=False, allow_null=True)

    address = RelatedResourceField(type='Address', allow_null=True, include=True, required=False)

    class Meta(BaseActivityPubSerializer.Meta):
        model = Place
        fields = BaseActivityPubSerializer.Meta.fields + (
            'latitude', 'longitude', 'name', 'address', 'place_type', 'address', 'identifier'
        )


class ContributurCountSerializer(serializers.Serializer):
    count = serializers.IntegerField()
    source = serializers.CharField()


class ContributorCountField(serializers.ListField):
    def to_internal_value(self, value):
        if not isinstance(value, (tuple, list)):
            value = [value]

        return super().to_internal_value(value)


class BaseEventSerializer(BaseActivityPubSerializer):
    name = serializers.CharField()
    summary = serializers.CharField(allow_null=True, allow_blank=True, required=False)
    image = RelatedResourceField(type='Image', include=True, allow_null=True, required=False)
    organization = RelatedResourceField(type='Organization', include=True, allow_null=True, required=False)
    url = serializers.URLField(required=False, allow_null=True)
    video_url = serializers.URLField(required=False, allow_null=True, allow_blank=True)

    contributor_count = ContributorCountField(
        required=False, allow_null=True,
        child=ContributurCountSerializer()
    )

    class Meta(BaseActivityPubSerializer.Meta):
        fields = BaseActivityPubSerializer.Meta.fields + (
            'name', 'summary', 'image', 'organization', 'url', 'video_url', 'contributor_count'
        )


class GoodDeedSerializer(BaseEventSerializer):
    type = TypeField('GoodDeed')

    start_time = serializers.DateTimeField(required=False, allow_null=True, default=None)
    end_time = serializers.DateTimeField(required=False, allow_null=True, default=None)

    class Meta(BaseEventSerializer.Meta):
        model = GoodDeed
        fields = BaseEventSerializer.Meta.fields + (
            'start_time', 'end_time',
        )


class CrowdFundingSerializer(BaseEventSerializer):
    type = TypeField('CrowdFunding')

    end_time = serializers.DateTimeField(required=False, allow_null=True)
    start_time = serializers.DateTimeField(required=False, allow_null=True)

    target = serializers.DecimalField(decimal_places=2, max_digits=10)
    target_currency = serializers.CharField()
    donated = serializers.DecimalField(decimal_places=2, max_digits=10)
    donated_currency = serializers.CharField()

    location = RelatedResourceField(type='Place', allow_null=True, include=True, required=False)

    class Meta(BaseEventSerializer.Meta):
        model = CrowdFunding
        fields = BaseEventSerializer.Meta.fields + (
            'end_time', 'start_time',
            'target', 'target_currency',
            'donated', 'donated_currency',
            'location'
        )


class GrantApplicationSerializer(BaseEventSerializer):
    type = TypeField('GrantApplication')

    start_time = serializers.DateTimeField(required=False, allow_null=True)
    end_time = serializers.DateTimeField(required=False, allow_null=True)
    target = serializers.DecimalField(decimal_places=2, max_digits=10, required=False, allow_null=True)
    target_currency = serializers.CharField(required=False, allow_null=True)
    location = RelatedResourceField(type='Place', allow_null=True, include=True, required=False)

    class Meta(BaseEventSerializer.Meta):
        model = GrantApplication
        fields = BaseEventSerializer.Meta.fields + (
            'end_time', 'start_time',
            'target', 'target_currency',
            'location'
        )


class CollectCampaignSerializer(BaseEventSerializer):
    type = TypeField('CollectCampaign')

    start_time = serializers.DateTimeField(required=False, allow_null=True, default=None)
    end_time = serializers.DateTimeField(required=False, allow_null=True, default=None)
    location = RelatedResourceField(type='Place', allow_null=True, include=True, required=False)
    collect_type = serializers.CharField(required=False, allow_null=True)
    target = serializers.FloatField(required=False, allow_null=True)
    donated = serializers.FloatField(required=False, allow_null=True)

    class Meta(BaseEventSerializer.Meta):
        model = CollectCampaign
        fields = BaseEventSerializer.Meta.fields + (
            'start_time', 'end_time', 'location', 'collect_type', 'target', 'donated'
        )


class RelatedParentField(RelatedField):
    def get_queryset(self):
        # TODO: filter queryset on correct types
        return DoGoodEvent.objects.all()

    def to_representation(self, value):
        return value.pub_url

    def to_internal_value(self, data):
        if isinstance(data, str):
            data = {'id': data}

        event = DoGoodEvent.objects.from_iri(data['id'])
        if event:
            return event


class RelatedTeamField(RelatedField):
    def get_queryset(self):
        return Team.objects.all()

    def to_representation(self, value):
        return value.pub_url

    def to_internal_value(self, data):
        if data is None:
            return None
        if isinstance(data, str):
            data = {'id': data}
        return Team.objects.from_iri(data['id'])


class SubEventSerializer(BaseActivityPubSerializer):
    type = TypeField('subEvent')

    name = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    start_time = serializers.DateTimeField(required=False, allow_null=True)
    end_time = serializers.DateTimeField(required=False, allow_null=True)

    location = RelatedResourceField(type='Place', allow_null=True, include=True, required=False)
    event_attendance_mode = serializers.ChoiceField(
        choices=['OnlineEventAttendanceMode', 'OfflineEventAttendanceMode'],
        required=False,
        allow_null=True,
    )
    duration = serializers.DurationField(required=False, allow_null=True)
    contributor_count = ContributorCountField(
        required=False, allow_null=True,
        child=ContributurCountSerializer()
    )
    capacity = serializers.IntegerField(required=False, allow_null=True)

    parent = RelatedParentField(allow_null=True)
    team = RelatedResourceField(type='Team', allow_null=True, include=True, required=False)

    class Meta(BaseEventSerializer.Meta):
        model = SubEvent
        fields = BaseActivityPubSerializer.Meta.fields + (
            'location', 'start_time', 'end_time', 'duration', 'event_attendance_mode',
            'contributor_count', 'capacity', 'name', 'parent', 'team',
        )


class DoGoodEventSerializer(BaseEventSerializer):
    type = TypeField('DoGoodEvent')

    start_time = serializers.DateTimeField(required=False, allow_null=True, default=None)
    end_time = serializers.DateTimeField(required=False, allow_null=True, default=None)
    application_deadline = serializers.DateTimeField(required=False, allow_null=True)

    location = RelatedResourceField(type='Place', allow_null=True, include=True, required=False)
    event_attendance_mode = serializers.ChoiceField(
        choices=['OnlineEventAttendanceMode', 'OfflineEventAttendanceMode'],
        required=False,
        allow_null=True
    )
    join_mode = serializers.ChoiceField(
        choices=['OpenJoinMode', 'ReviewJoinMode', 'SelectedJoinMode', 'ScheduleJoinMode'],
        required=False,
        allow_null=True
    )
    repetition_mode = serializers.ChoiceField(
        choices=['DailyRepetitionMode', 'WeeklyRepetitionMode', 'MonthlyRepetitionMode', 'OnceRepetitionMode'],
        required=False,
        allow_null=True
    )
    slot_mode = serializers.ChoiceField(
        choices=['PeriodicSlotMode', 'ScheduledSlotMode', 'SetSlotMode'],
        required=False,
        allow_null=True
    )
    participation_mode = serializers.ChoiceField(
        choices=[
            'IndividualParticipationMode',
            'TeamParticipationMode',
            'AnyParticipationMode',
        ],
        required=False,
        allow_null=True,
    )

    duration = serializers.DurationField(required=False, allow_null=True)
    capacity = serializers.IntegerField(required=False, allow_null=True)

    sub_event = RelatedResourceField(type='subEvent', many=True, allow_null=True, required=False, include=True)

    class Meta(BaseEventSerializer.Meta):
        model = DoGoodEvent
        fields = BaseEventSerializer.Meta.fields + (
            'location', 'start_time', 'end_time', 'duration',
            'event_attendance_mode', 'join_mode', 'participation_mode',
            'repetition_mode', 'slot_mode',
            'application_deadline',
            'capacity',
            'sub_event',
        )

    def create(self, validated_data):
        sub_events = validated_data.pop('sub_event', [])
        result = super().create(validated_data)
        field = self.fields['sub_event']

        if sub_events:
            for sub_event in sub_events:
                sub_event['parent'] = result
            sub_events = field.save(sub_events)

        return result


class BaseActivitySerializer(BaseActivityPubSerializer):
    actor = RelatedResourceField(type=('Organization', 'Person', 'Service', ))

    class Meta(BaseActivityPubSerializer.Meta):
        fields = BaseActivityPubSerializer.Meta.fields + ('actor', 'object')


class FollowSerializer(BaseActivitySerializer):
    type = TypeField('Follow')
    object = RelatedResourceField(type=('Organization', 'Person', 'Service', ))
    adoption_type = serializers.ChoiceField(
        choices=['link', 'clone', 'sync'],
        required=False,
        allow_null=True
    )

    class Meta(BaseActivitySerializer.Meta):
        model = Follow
        fields = BaseActivitySerializer.Meta.fields + ('adoption_type', )


class AcceptSerializer(BaseActivitySerializer):
    type = TypeField('Accept')

    object = RelatedResourceField(
        type=(
            'Follow', 'Event', 'GoodDeed', 'CrowdFunding', 'GrantApplication',
            'CollectCampaign', 'DoGoodEvent', 'Join', 'subEvent', 'OrganizationLink'
        )
    )

    class Meta(BaseActivitySerializer.Meta):
        model = Accept


class RejectSerializer(BaseActivitySerializer):
    type = TypeField('Reject')

    object = RelatedResourceField(
        type=(
            'Join', 'Event', 'GoodDeed', 'CrowdFunding', 'GrantApplication',
            'CollectCampaign', 'DoGoodEvent', 'subEvent', 'OrganizationLink'
        )
    )

    class Meta(BaseActivitySerializer.Meta):
        model = Reject


class CreateSerializer(BaseActivitySerializer):
    type = TypeField('Create')
    object = RelatedResourceField(
        type=(
            'Event', 'GoodDeed', 'CrowdFunding', 'GrantApplication',
            'CollectCampaign', 'DoGoodEvent', 'OrganizationLink', 'Handprint'
        )
    )

    class Meta(BaseActivitySerializer.Meta):
        model = Create

    def create(self, validated_data):
        (handprint, actor) = get_handprint_object(validated_data)
        if handprint and not Handprint.accepts_from(actor, handprint.get('handprint_organization')):
            raise ActivityNotStored(
                f'Handprint {handprint.get("iri")} is not of an organization linked by {actor}'
            )

        return super().create(validated_data)


class UpdateSerializer(BaseActivitySerializer):
    type = TypeField('Update')
    object = RelatedResourceField(
        type=(
            'Follow', 'Event', 'GoodDeed', 'CrowdFunding', 'GrantApplication',
            'CollectCampaign', 'DoGoodEvent', 'HandprintOrganization'
        )
    )

    class Meta(BaseActivitySerializer.Meta):
        model = Update

    def to_internal_value(self, data):
        if isinstance(data['object'], str) and not is_local(data['object']):
            data['object'] = client.fetch(data['object'])

        return super().to_internal_value(data)


class DeleteSerializer(BaseActivitySerializer):
    type = TypeField('Delete')
    object = RelatedResourceField(
        type=(
            'Event', 'GoodDeed', 'CrowdFunding', 'GrantApplication',
            'CollectCampaign', 'DoGoodEvent', 'OrganizationLink', 'Handprint'
        )
    )

    class Meta(BaseActivitySerializer.Meta):
        model = Delete

    def create(self, validated_data):
        (handprint, actor) = get_handprint_object(validated_data)
        if handprint:
            instance = Handprint.objects.filter(iri=handprint.get('iri')).first()
            if instance and Handprint.accepts_from(actor, instance.handprint_organization):
                instance.delete()
                raise ActivityNotStored(f'Handprint {instance.iri} deleted')

            raise ActivityNotStored(f'Delete of handprint {handprint.get("iri")} by {actor} ignored')

        return super().create(validated_data)


class CancelSerializer(BaseActivitySerializer):
    type = TypeField('Cancel')
    object = RelatedResourceField(
        type=(
            'Event', 'GoodDeed', 'CrowdFunding', 'GrantApplication',
            'CollectCampaign', 'DoGoodEvent', 'SubEvent'
        )
    )

    class Meta(BaseActivitySerializer.Meta):
        model = Cancel


class StartSerializer(BaseActivitySerializer):
    type = TypeField('Start')
    object = RelatedResourceField(
        type=(
            'Event', 'GoodDeed', 'CrowdFunding', 'GrantApplication',
            'CollectCampaign', 'DoGoodEvent'
        )
    )

    class Meta(BaseActivitySerializer.Meta):
        model = Start


class FinishSerializer(BaseActivitySerializer):
    type = TypeField('Finish')
    object = RelatedResourceField(
        type=(
            'Event', 'GoodDeed', 'CrowdFunding', 'GrantApplication',
            'CollectCampaign', 'DoGoodEvent'
        )
    )

    class Meta(BaseActivitySerializer.Meta):
        model = Finish


class LockSerializer(BaseActivitySerializer):
    type = TypeField('Lock')
    object = RelatedResourceField(
        type=(
            'Event', 'GoodDeed', 'CrowdFunding', 'GrantApplication',
            'CollectCampaign', 'DoGoodEvent'
        )
    )

    class Meta(BaseActivitySerializer.Meta):
        model = Lock


class JoinSerializer(BaseActivitySerializer):
    type = TypeField('Join')
    object = RelatedResourceField(
        type=(
            'Event', 'GoodDeed', 'CrowdFunding', 'GrantApplication',
            'CollectCampaign', 'DoGoodEvent', 'SubEvent'
        )
    )
    motivation = serializers.CharField(required=False, allow_null=True)

    class Meta(BaseActivitySerializer.Meta):
        model = Join
        fields = BaseActivitySerializer.Meta.fields + ('motivation', )

    def create(self, validated_data):
        if 'request' in self.context:
            validated_data['platform'] = self.context['request'].auth

        return super().create(validated_data)


class TransitionSerializer(BaseActivitySerializer):
    object = RelatedResourceField(
        type=(
            'Event', 'GoodDeed', 'CrowdFunding', 'GrantApplication',
            'CollectCampaign', 'DoGoodEvent', 'SubEvent', 'Team'
        )
    )


class LeaveSerializer(TransitionSerializer):
    type = TypeField('Leave')

    class Meta(BaseActivitySerializer.Meta):
        model = Leave


class RemoveSerializer(TransitionSerializer):
    type = TypeField('Remove')

    class Meta(BaseActivitySerializer.Meta):
        model = Remove


from bluebottle.activity_pub.serializers.federated_activities import *  # noqa
