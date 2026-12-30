import hashlib
from builtins import object

from bluebottle.activities.utils import get_stats_for_activities
from bluebottle.files.serializers import IMAGE_SIZES, ImageField, ImageSerializer
from bluebottle.members.models import Member
from bluebottle.organizations.models import Organization, OrganizationContact, OrganizationMember
from bluebottle.organizations.permissions import IsOrganizationManagerOrStaff
from bluebottle.scim.models import SCIMPlatformSettings
from bluebottle.utils.fields import (
    RichTextField,
    ValidationErrorsField,
    RequiredErrorsField,
)
from bluebottle.utils.serializers import NoCommitMixin, ResourcePermissionField
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework_json_api.relations import ResourceRelatedField
from rest_framework_json_api.serializers import ModelSerializer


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
            "archived",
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
            'required', 'errors', 'verified', 'archived'
        )

        meta_fields = ['created', 'updated', 'errors', 'required', 'permissions']

    class JSONAPIMeta(object):
        resource_name = 'organizations'
        included_resources = ['owner', 'logo', 'image', ]


class OrganizationMemberSerializer(ModelSerializer):
    # A member that has not signed up yet, because they were added by email address
    pending = serializers.SerializerMethodField()

    included_serializers = {
        'member': 'bluebottle.initiatives.serializers.MemberSerializer',
    }

    def get_pending(self, obj):
        return not obj.member.is_active

    class Meta(object):
        model = OrganizationMember
        fields = ('id', 'member', 'role', 'created', 'pending')

    class JSONAPIMeta(object):
        resource_name = 'organization-members'
        included_resources = ['member']


class OrganizationMemberUpdateSerializer(OrganizationMemberSerializer):
    """Only the role of a member can be changed."""
    member = ResourceRelatedField(read_only=True)

    def validate_role(self, role):
        if (
            self.instance and
            role != OrganizationMember.Roles.manager and
            self.instance.is_last_manager
        ):
            raise serializers.ValidationError(
                _('The last manager of an organisation cannot be changed to a member.'),
                code='last_manager'
            )
        return role


class OrganizationMemberCreateSerializer(OrganizationMemberSerializer):
    email = serializers.CharField(write_only=True)
    member = ResourceRelatedField(read_only=True)
    organization = ResourceRelatedField(queryset=Organization.objects.all())

    def validate(self, data):
        email = data.pop('email').strip()
        organization = data['organization']

        user = self.context['request'].user
        if not IsOrganizationManagerOrStaff().has_object_action_permission(
            self.context['request'].method, user, organization
        ):
            raise PermissionDenied()

        member = Member.objects.filter(email__iexact=email).first()
        if not member:
            try:
                validate_email(email)
            except DjangoValidationError:
                raise serializers.ValidationError(_('Not a valid email address'), code='invalid')

            # Members are provisioned by the directory when SCIM is enabled.
            if SCIMPlatformSettings.load().enabled:
                raise serializers.ValidationError(
                    _('User with email address not found'), code='not_found'
                )

            # The member stays inactive, and the membership pending, until
            # that person signs up with this email address.
            member = Member.create_by_email(email)

        if organization.members.filter(member=member).exists():
            raise serializers.ValidationError(
                _('Already a member of this organisation'), code='exists'
            )
        if OrganizationMember.objects.filter(member=member).exists():
            raise serializers.ValidationError(
                _('This member already belongs to another organisation.'), code='exists'
            )

        data['member'] = member
        return data

    class Meta(OrganizationMemberSerializer.Meta):
        fields = OrganizationMemberSerializer.Meta.fields + ('email', 'organization')


class OrganizationDetailSerializer(OrganizationSerializer):
    stats = serializers.SerializerMethodField()
    members = ResourceRelatedField(many=True, read_only=True)

    included_serializers = {
        'owner': 'bluebottle.initiatives.serializers.MemberSerializer',
        'logo': 'bluebottle.organizations.serializers.OrganizationLogoSerializer',
        'image': 'bluebottle.organizations.serializers.OrganizationImageSerializer',
        'members': 'bluebottle.organizations.serializers.OrganizationMemberSerializer',
    }

    def get_stats(self, obj):
        return get_stats_for_activities(obj.activities.all())

    def get_fields(self):
        fields = super().get_fields()

        user = self.context['request'].user
        if not (
            user.is_staff or
            user.is_superuser or
            (
                self.instance and
                user.is_authenticated and
                self.instance.members.filter(member=user).exists()
            )
        ):
            del fields['members']
        return fields

    class Meta(OrganizationSerializer.Meta):
        fields = OrganizationSerializer.Meta.fields + ('stats', 'members')
        meta_fields = OrganizationSerializer.Meta.meta_fields + ['stats']

    class JSONAPIMeta(OrganizationSerializer.JSONAPIMeta):
        included_resources = ['owner', 'logo', 'image', 'members', 'members.member']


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
