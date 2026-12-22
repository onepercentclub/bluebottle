from django.db import connection

from rest_framework import serializers
from rest_framework.reverse import reverse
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
    Tombstone,
    Reject,
    Update,
    Move,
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
    ImpactMeasurement,
    Valuation,
)
from bluebottle.activity_pub.serializers.base import BaseActivityPubSerializer
from bluebottle.activity_pub.serializers.relations import RelatedResourceField
from bluebottle.activity_pub.serializers.fields import ActivityPubIdField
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


class ValuationSerializer(BaseActivityPubSerializer):
    type = TypeField('Valuation')
    about = serializers.URLField()
    value = serializers.DecimalField(max_digits=12, decimal_places=2)
    currency = serializers.CharField(max_length=3)

    class Meta(BaseActivityPubSerializer.Meta):
        model = Valuation
        fields = BaseActivityPubSerializer.Meta.fields + (
            'about', 'value', 'currency',
        )


class ImpactMeasurementSerializer(BaseActivityPubSerializer):
    type = TypeField('ImpactMeasurement')
    name = serializers.CharField()
    published = serializers.DateTimeField(required=False, allow_null=True)
    attributed_to = RelatedResourceField(
        type=('Organization', 'Person', ), required=False, allow_null=True
    )
    items = RelatedResourceField(
        type='Valuation', source='valuations', many=True, include=True, required=False
    )

    class Meta(BaseActivityPubSerializer.Meta):
        model = ImpactMeasurement
        fields = BaseActivityPubSerializer.Meta.fields + (
            'name', 'published', 'attributed_to', 'items',
        )


class BaseActivitySerializer(BaseActivityPubSerializer):
    actor = RelatedResourceField(type=('Organization', 'Person', ))

    class Meta(BaseActivityPubSerializer.Meta):
        fields = BaseActivityPubSerializer.Meta.fields + ('actor', 'object')


class FollowSerializer(BaseActivitySerializer):
    type = TypeField('Follow')
    object = RelatedResourceField(type=('Organization', 'Person', ))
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
            'CollectCampaign', 'DoGoodEvent', 'Join', 'subEvent'
        )
    )

    class Meta(BaseActivitySerializer.Meta):
        model = Accept


class RejectSerializer(BaseActivitySerializer):
    type = TypeField('Reject')

    object = RelatedResourceField(
        type=(
            'Join', 'Event', 'GoodDeed', 'CrowdFunding', 'GrantApplication',
            'CollectCampaign', 'DoGoodEvent', 'subEvent'
        )
    )

    class Meta(BaseActivitySerializer.Meta):
        model = Reject


class CreateSerializer(BaseActivitySerializer):
    type = TypeField('Create')
    object = RelatedResourceField(
        type=(
            'Event', 'GoodDeed', 'CrowdFunding', 'GrantApplication',
            'CollectCampaign', 'DoGoodEvent', 'ImpactMeasurement'
        )
    )

    class Meta(BaseActivitySerializer.Meta):
        model = Create


class UpdateSerializer(BaseActivitySerializer):
    type = TypeField('Update')
    object = RelatedResourceField(
        type=(
            'Follow', 'Event', 'GoodDeed', 'CrowdFunding', 'GrantApplication',
            'CollectCampaign', 'DoGoodEvent'
        )
    )

    class Meta(BaseActivitySerializer.Meta):
        model = Update

    def to_internal_value(self, data):
        if isinstance(data['object'], str) and not is_local(data['object']):
            data['object'] = client.fetch(data['object'])

        return super().to_internal_value(data)


class MoveSerializer(BaseActivitySerializer):
    type = TypeField('Move')
    object = RelatedResourceField(type=('Organization', 'Person', ))
    target = RelatedResourceField(type=('Organization', 'Person', ))

    class Meta(BaseActivitySerializer.Meta):
        model = Move
        fields = BaseActivitySerializer.Meta.fields + ('target', )


class DeleteSerializer(BaseActivitySerializer):
    type = TypeField('Delete')
    object = RelatedResourceField(
        type=(
            'Event', 'GoodDeed', 'CrowdFunding', 'GrantApplication',
            'CollectCampaign', 'DoGoodEvent'
        )
    )

    class Meta(BaseActivitySerializer.Meta):
        model = Delete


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


class TombStoneIdField(ActivityPubIdField):
    def __init__(self, *args, **kwargs):
        serializers.CharField.__init__(self, source='*', read_only=True)

    def to_representation(self, instance):
        return connection.tenant.build_absolute_url(
            reverse('json-ld:resource', args=(instance.former_type.lower(), instance.pk, ))
        )


class TombstoneSerializer(BaseActivityPubSerializer):
    id = TombStoneIdField()
    type = TypeField('Tombstone')

    class Meta(BaseActivityPubSerializer.Meta):
        model = Tombstone
        fields = BaseActivityPubSerializer.Meta.fields + ('former_type', )


class JoinSerializer(BaseActivityPubSerializer):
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
