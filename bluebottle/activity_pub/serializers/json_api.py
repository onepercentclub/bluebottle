import requests
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers
from rest_framework_json_api.relations import ResourceRelatedField
from rest_framework_json_api.serializers import ModelSerializer

from bluebottle.activity_pub.adapters import adapter
from bluebottle.activity_pub.models import (
    Accept,
    Follow,
    ImpactMeasurement,
    Valuation,
    Organization as ActivityPubOrganization,
)
from bluebottle.organizations.models import Organization


class OrganizationField(ResourceRelatedField):
    """
    Relation from an ActivityPub actor to its Bluebottle organization. It is
    read-only, unless a queryset of organizations is given to write to.
    """
    def __init__(self, **kwargs):
        if 'queryset' not in kwargs:
            kwargs['read_only'] = True
        super().__init__(model=Organization, **kwargs)

    def use_pk_only_optimization(self):
        return False

    def get_attribute(self, instance):
        actor = super().get_attribute(instance)
        if not isinstance(actor, ActivityPubOrganization):
            return None

        return actor.origin or actor.adopted


class ValuationSerializer(ModelSerializer):
    about = serializers.URLField(read_only=True)
    value = serializers.DecimalField(max_digits=12, decimal_places=2, read_only=True)
    currency = serializers.CharField(read_only=True)

    impact_measurement = ResourceRelatedField(read_only=True)

    class Meta:
        model = Valuation
        fields = (
            'id', 'about', 'value', 'currency', 'impact_measurement',
        )

    class JSONAPIMeta:
        resource_name = 'activity-pub/valuations'


class ImpactMeasurementSerializer(ModelSerializer):
    name = serializers.CharField(read_only=True)
    published = serializers.DateTimeField(read_only=True)

    valuations = ResourceRelatedField(many=True, read_only=True)
    organization = OrganizationField(source='attributed_to')

    included_serializers = {
        'valuations': 'bluebottle.activity_pub.serializers.json_api.ValuationSerializer',
        'organization': 'bluebottle.organizations.serializers.OrganizationSerializer',
    }

    class Meta:
        model = ImpactMeasurement
        fields = ('id', 'name', 'published', 'valuations', 'organization')

    class JSONAPIMeta:
        resource_name = 'activity-pub/impact-measurements'
        included_resources = ['valuations', 'organization']


class FollowSerializer(ModelSerializer):
    """
    Follows of an organization. Creating one only takes the url of the
    organization to follow: it is discovered with webfinger, and followed by
    the organization actor in the context. Everything else is read-only.
    """
    url = serializers.URLField(write_only=True)

    actor = OrganizationField()
    object = OrganizationField()
    accepted = serializers.SerializerMethodField()

    adoption_type = serializers.CharField(read_only=True)
    publish_mode = serializers.CharField(read_only=True)
    automatic_adoption_activity_types = serializers.SerializerMethodField()

    included_serializers = {
        'actor': 'bluebottle.organizations.serializers.OrganizationSerializer',
        'object': 'bluebottle.organizations.serializers.OrganizationSerializer',
    }

    def get_accepted(self, obj):
        return Accept.objects.filter(object=obj).exists()

    def get_automatic_adoption_activity_types(self, obj):
        return list(obj.automatic_adoption_activity_types or [])

    def validate(self, data):
        actor = self.context['actor']

        if not actor.is_local:
            # Organizations adopted from another platform are not our actors
            raise serializers.ValidationError(
                _('Only organizations on this platform can follow other organizations.')
            )

        try:
            data['object'] = adapter.discover(data.pop('url'), actor=actor)
        except (requests.exceptions.RequestException, TypeError):
            raise serializers.ValidationError({
                'url': _('Could not find an organization to follow at this url.')
            })

        if Follow.objects.filter(actor=actor, object=data['object']).exists():
            raise serializers.ValidationError({
                'url': _('This organization is already followed.')
            })

        return data

    def create(self, validated_data):
        return Follow.objects.create(actor=self.context['actor'], **validated_data)

    class Meta:
        model = Follow
        fields = (
            'id', 'url', 'actor', 'object', 'accepted',
            'adoption_type', 'publish_mode', 'automatic_adoption_activity_types',
        )

    class JSONAPIMeta:
        resource_name = 'activity-pub/follows'
        included_resources = ['actor', 'object']


class AcceptSerializer(ModelSerializer):
    """
    Accept the follow of the posted organization of the organization actor in
    the context. The Accept is sent to the organization that follows.
    """
    # The organization that sent the accepted follow
    organization = OrganizationField(
        source='object.actor', queryset=Organization.objects.all()
    )

    included_serializers = {
        'organization': 'bluebottle.organizations.serializers.OrganizationSerializer',
    }

    def validate(self, data):
        actor = self.context['actor']

        if not actor.is_local:
            # Organizations adopted from another platform are not our actors
            raise serializers.ValidationError(
                _('Only organizations on this platform can accept followers.')
            )

        organization = data.pop('object')['actor']
        follow = Follow.objects.filter(
            object=actor, actor__organization__adopted=organization
        ).first()

        if follow is None:
            raise serializers.ValidationError({
                'organization': _('This organization does not follow this organization.')
            })

        if Accept.objects.filter(object=follow).exists():
            raise serializers.ValidationError({
                'organization': _('The follow of this organization is already accepted.')
            })

        data['object'] = follow
        return data

    def create(self, validated_data):
        return Accept.objects.create(actor=self.context['actor'], **validated_data)

    class Meta:
        model = Accept
        fields = ('id', 'organization')

    class JSONAPIMeta:
        resource_name = 'activity-pub/accepts'
        included_resources = ['organization']
