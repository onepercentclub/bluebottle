import hashlib
from builtins import object

from django.urls import reverse
from rest_framework import serializers
from rest_framework_json_api.serializers import ModelSerializer

from bluebottle.activities.utils import get_stats_for_activities
from bluebottle.files.serializers import IMAGE_SIZES, ImageField, ImageSerializer
from bluebottle.organizations.models import Organization, OrganizationContact
from bluebottle.utils.fields import (
    RichTextField,
    ValidationErrorsField,
    RequiredErrorsField,
)
from bluebottle.utils.serializers import NoCommitMixin, ResourcePermissionField


class OrganizationImageSerializer(ImageSerializer):
    sizes = {
        'preview': '465x262',
        'small': '320x180',
        'large': '600x337',
        'cover': '1280x720',
    }
    content_view_name = 'organization-image'
    relationship = 'organization_image_set'


class OrganizationLogoSerializer(ImageSerializer):
    sizes = {
        'email': '200x200',
        'small': '320x180',
        'square': '600x600',
        'large': '600x337',
    }
    content_view_name = 'organization-logo'
    relationship = 'organization_logo_set'


class OrganizationPreviewSerializer(ModelSerializer):
    image = serializers.SerializerMethodField()
    logo = serializers.SerializerMethodField()
    activity_count = serializers.SerializerMethodField()
    slogan = serializers.ReadOnlyField()
    story = serializers.ReadOnlyField()

    name = serializers.ReadOnlyField()
    website = serializers.ReadOnlyField()

    created = serializers.ReadOnlyField()

    def get_activity_count(self, obj):
        return {
            'succeeded': obj.succeeded_activities_count,
            'open': obj.open_activities_count
        }

    class Meta:
        model = Organization
        fields = (
            "id",
            "slug",
            "name",
            "image",
            "logo",
            "slogan",
            "story",
            "website",
            "verified",
            "activity_count",
        )
        meta_fields = (
            "created",
        )

    def _get_image_url(self, obj, field_name, view_name):
        # Elasticsearch stores the organization id and the file name of the
        # image, which is enough to build the url to the content endpoint.
        value = getattr(obj, field_name, None)
        if value and getattr(value, 'file', None):
            hash = hashlib.md5(value.file.encode('utf-8')).hexdigest()
            url = reverse(view_name, args=(value.id, IMAGE_SIZES['large']))
            return f'{url}?_={hash}'

    def get_image(self, obj):
        return self._get_image_url(obj, 'image', 'organization-image')

    def get_logo(self, obj):
        return self._get_image_url(obj, 'logo', 'organization-logo')

    class JSONAPIMeta:
        resource_name = "organizations/preview"


class OrganizationSerializer(NoCommitMixin, ModelSerializer):
    description = serializers.CharField(
        source='slogan', required=False, allow_blank=True, allow_null=True
    )
    slogan = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    story = RichTextField(required=False, allow_blank=True, allow_null=True)
    slug = serializers.SlugField(allow_null=True, required=False)
    name = serializers.CharField(required=True)
    website = serializers.CharField(allow_blank=True, required=False)
    logo = ImageField(required=False, allow_null=True)
    image = ImageField(required=False, allow_null=True)
    color = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    background_color = serializers.CharField(read_only=True)
    text_color = serializers.CharField(read_only=True)

    permissions = ResourcePermissionField('organization_detail', view_args=('pk',))

    errors = ValidationErrorsField()
    required = RequiredErrorsField()

    included_serializers = {
        'owner': 'bluebottle.initiatives.serializers.MemberSerializer',
        'logo': 'bluebottle.organizations.serializers.OrganizationLogoSerializer',
        'image': 'bluebottle.organizations.serializers.OrganizationImageSerializer',
    }

    def create(self, validated_data):
        validated_data['owner'] = self.context['request'].user
        return super().create(validated_data)

    class Meta(object):
        model = Organization
        fields = (
            'id', 'name', 'slug', 'description', 'slogan', 'story',
            'website', 'owner', 'logo', 'image',
            'color', 'background_color', 'text_color',
            'required', 'errors', 'verified',
        )

        meta_fields = ['created', 'updated', 'errors', 'required', 'permissions']

    class JSONAPIMeta(object):
        resource_name = 'organizations'
        included_resources = ['owner', 'logo', 'image', ]


class OrganizationDetailSerializer(OrganizationSerializer):
    stats = serializers.SerializerMethodField()

    def get_stats(self, obj):
        return get_stats_for_activities(obj.activities.all())

    class Meta(OrganizationSerializer.Meta):
        fields = OrganizationSerializer.Meta.fields + ('stats',)
        meta_fields = OrganizationSerializer.Meta.meta_fields + ['stats']


class OrganizationContactSerializer(NoCommitMixin, ModelSerializer):
    name = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    email = serializers.CharField(required=False, allow_blank=True, allow_null=True)
    phone = serializers.CharField(required=False, allow_blank=True, allow_null=True)

    errors = ValidationErrorsField()
    required = RequiredErrorsField()

    included_serializers = {
        'owner': 'bluebottle.initiatives.serializers.MemberSerializer',
        'logo': 'bluebottle.organizations.serializers.OrganizationLogoSerializer',
        'image': 'bluebottle.organizations.serializers.OrganizationImageSerializer',
    }

    def create(self, validated_data):
        validated_data['owner'] = self.context['request'].user
        return super().create(validated_data)

    class Meta(object):
        model = OrganizationContact
        fields = (
            'id', 'name', 'email', 'phone',
            'required', 'errors',
        )

        meta_fields = ['created', 'updated', 'errors', 'required']

    class JSONAPIMeta(object):
        resource_name = 'organization-contacts'
        included_resources = ['owner', ]
