import functools
from builtins import object

import secrets
import string

from adminfilters.multiselect import UnionFieldListFilter
from adminsortable.admin import NonSortableParentAdmin
from django import forms
from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.models import Group
from django.db import connection, models
from django.db.models import Count, Q
from django.forms import BaseInlineFormSet
from django.forms.widgets import Select
from django.http import HttpResponse
from django.http.response import HttpResponseForbidden, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template import loader
from django.template.response import TemplateResponse
from django.urls import NoReverseMatch, reverse
from django.urls import path
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django_admin_inline_paginator.admin import TabularInlinePaginated
from django_better_admin_arrayfield.admin.mixins import DynamicArrayMixin
from parler.admin import TranslatableAdmin
from rest_framework.authtoken.models import Token

from polymorphic.admin import (
    PolymorphicChildModelAdmin,
    PolymorphicParentModelAdmin,
)

from bluebottle.auth.permissions import can_hijack, can_login_as
from bluebottle.bb_accounts.utils import send_welcome_mail
from bluebottle.bb_follow.models import Follow
from bluebottle.bluebottle_dashboard.decorators import confirmation_form
from bluebottle.clients import properties
from bluebottle.clients.utils import tenant_url
from bluebottle.collect.models import CollectContributor
from bluebottle.deeds.models import DeedParticipant
from bluebottle.funding.models import Donor, PaymentProvider
from bluebottle.funding_pledge.models import PledgePaymentProvider
from bluebottle.geo.models import Location
from bluebottle.initiatives.models import Initiative
from bluebottle.members.forms import (
    LoginAsConfirmationForm,
    SendPasswordResetMailConfirmationForm,
    SendWelcomeMailConfirmationForm,
)
from bluebottle.members.messages import PasswordResetMessage
from bluebottle.members.models import MemberPlatformSettings, UserActivity
from bluebottle.notifications.models import Message
from bluebottle.organizations.models import OrganizationMember
from bluebottle.segments.admin import SegmentAdminFormMetaClass
from bluebottle.segments.filters import MemberSegmentAdminMixin
from bluebottle.segments.models import Segment, SegmentType
from bluebottle.time_based.models import (
    DateParticipant,
    DeadlineParticipant,
    PeriodicParticipant,
    ScheduleParticipant,
    TeamScheduleParticipant, RegisteredDateParticipant,
)
from bluebottle.translations.admin import TranslatableLabelAdminMixin
from bluebottle.utils.admin import (
    BasePlatformSettingsAdmin,
    admin_info_box,
    export_as_csv_action,
)
from bluebottle.utils.widgets import SecureAdminURLFieldWidget
from .models import (
    AuthenticationLog, AuthenticationMethod, FacebookAuthentication, GoogleAuthentication, Member,
    PasswordAuthentication,
    SAMLAuthentication, SAMLSegmentMapping, SAMLGroupMapping, UserSegment
)
from django.utils.html import format_html_join
from django_tools.middlewares.ThreadLocal import get_current_request
from hijack.contrib.admin import HijackUserAdminMixin

from ..grant_management.models import GrantApplication
from ..offices.admin import RegionManagerAdminMixin
from ..offices.models import OfficeSubRegion


class MemberForm(forms.ModelForm, metaclass=SegmentAdminFormMetaClass):
    def __init__(self, data=None, files=None, current_user=None, *args, **kwargs):
        self.current_user = current_user
        super(MemberForm, self).__init__(data, files, *args, **kwargs)

        if self.current_user.is_superuser:
            # Superusers can assign every group to a user
            group_queryset = Group.objects.all()
        else:
            # Normal staff users can only choose groups that they belong to.
            group_queryset = Group.objects.filter(
                pk__in=self.current_user.groups.all().only('pk')
            )

        self.fields['groups'] = forms.ModelMultipleChoiceField(
            queryset=group_queryset,
            required=False,
            initial=Group.objects.filter(name='Authenticated')
        )

    class Meta(object):
        model = Member
        # Mind you these fields are also set in MemberAdmin.add_fieldsets
        fields = '__all__'


class MemberCreationForm(MemberForm):
    """
    A form that creates a member.
    """
    error_messages = {
        'duplicate_email': _("A user with that email already exists."),
    }
    email = forms.EmailField(label=_("Email address"), max_length=254,
                             help_text=_("A valid, unique email address."))

    is_active = forms.BooleanField(label=_("Is active"), initial=True)

    def clean_email(self):
        # Since BlueBottleUser.email is unique, this check is redundant
        # but it sets a nicer error message than the ORM.
        email = self.cleaned_data["email"]
        try:
            Member._default_manager.get(email__iexact=email)
        except Member.DoesNotExist:
            return email
        raise forms.ValidationError(self.error_messages['duplicate_email'])

    def save(self, commit=True):
        user = super(MemberCreationForm, self).save(commit=False)
        if commit:
            user.save()
        return user


@admin.register(AuthenticationMethod)
class AuthenticationMethodAdmin(PolymorphicParentModelAdmin):
    base_model = AuthenticationMethod
    child_models = (
        PasswordAuthentication,
        FacebookAuthentication,
        GoogleAuthentication,
        SAMLAuthentication
    )
    list_display = ['authentication_method', 'enabled', 'secondary']

    def authentication_method(self, obj):

        return str(obj.get_real_instance())


class AuthenticationMethodChildAdmin(PolymorphicChildModelAdmin):
    base_model = AuthenticationMethod
    list_display = ['__str__', 'enabled']


class LimitModelFormset(BaseInlineFormSet):
    """ Base Inline formset to limit inline Model query results. """
    LIMIT = 20

    def __init__(self, *args, **kwargs):
        super(LimitModelFormset, self).__init__(*args, **kwargs)
        if self.instance.pk is None:
            # Unsaved instances (add view) cannot be used in related filters
            self.queryset = kwargs['queryset'].none()
        else:
            _kwargs = {self.fk.name: self.instance}
            self.queryset = kwargs['queryset'].filter(**_kwargs).order_by('-id')[:self.LIMIT]


class BaseAuthenticationLogInline(admin.TabularInline):
    model = AuthenticationLog
    formset = LimitModelFormset

    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class AuthenticationLogInline(BaseAuthenticationLogInline):
    """ Logins with an authentication method, shown on that method """
    fields = readonly_fields = ['user', 'admin', 'created']

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('user')


class MemberAuthenticationLogInline(BaseAuthenticationLogInline):
    """ Logins of a member, shown on that member """
    fields = readonly_fields = ['authentication_method', 'admin', 'created']

    def authentication_method(self, obj):
        # The foreign key points to the polymorphic base class, which has no name
        return str(obj.method.get_real_instance())

    authentication_method.short_description = _('Method')


class SingletonAuthenticationMethodAdminMixin:
    inlines = [AuthenticationLogInline]

    def has_add_permission(self, request, obj=None):
        if self.model.objects.exists():
            return False
        return super().has_add_permission(request)


@admin.register(PasswordAuthentication)
class PasswordAuthenticationAdmin(
    DynamicArrayMixin,
    SingletonAuthenticationMethodAdminMixin,
    TranslatableLabelAdminMixin,
    TranslatableAdmin,
    AuthenticationMethodChildAdmin
):
    model = PasswordAuthentication

    readonly_fields = (
        'request_access_code_display', 'request_access_info',
    )

    fieldsets = (
        (_('Basic'), {'fields': ['translatable_info', 'enabled', 'secondary', 'confirm_signup']}),
        (_('Request Access'), {
            'fields': [
                'account_creation_rules', 'email_domains',
                'request_access_info', 'request_access_instructions', 'request_access_email',
                'request_access_code_display',
            ]
        }),
    )

    radio_fields = {
        'account_creation_rules': admin.HORIZONTAL,
    }

    default_change_form_template = 'admin/polymorphic/change_form.html'

    def request_access_info(self, obj):
        return admin_info_box(
            _(
                'If you allow people to request access, use the fields below to explain how they can do this.'
            )
        )

    def request_access_code_display(self, obj):
        template = loader.get_template('admin/members/request_access_code_display.html')
        if not obj or not obj.pk:
            return '-'

        renew_url = reverse('admin:members_passwordauthentication_renew_code', args=(obj.pk, ))

        context = {
            'code': obj.request_access_code,
            'renew_url': renew_url,
        }

        if obj.request_access_code:
            context['signup_url'] = tenant_url(f'/auth/signup-with-code?code={obj.request_access_code}')

        return template.render(context)

    request_access_code_display.short_description = _('Access link')

    def get_urls(self):
        urls = super().get_urls()

        extra_urls = [
            path(
                'renew-access-code/<uuid:pk>/',
                self.admin_site.admin_view(self.renew_access_code),
                name='members_passwordauthentication_renew_code'
            ),
        ]
        return extra_urls + urls

    def renew_access_code(self, request, pk):
        obj = get_object_or_404(self.model, pk=pk)

        alphabet = string.ascii_letters + string.digits
        new_code = ''.join(secrets.choice(alphabet) for _ in range(12))

        obj.request_access_code = new_code
        obj.save()

        self.message_user(request, _('Access code has been renewed successfully.'))
        return HttpResponseRedirect(reverse('admin:members_passwordauthentication_change', args=(obj.pk,)))


@admin.register(FacebookAuthentication)
class FacebookAuthenticationAdmin(SingletonAuthenticationMethodAdminMixin, AuthenticationMethodChildAdmin):
    model = FacebookAuthentication
    fields = ['enabled', 'secret', 'client_id']


@admin.register(GoogleAuthentication)
class GoogleAuthenticationAdmin(SingletonAuthenticationMethodAdminMixin, AuthenticationMethodChildAdmin):
    model = GoogleAuthentication
    fields = ['enabled', 'secret', 'client_id']


class SAMLSegmentMappingInline(admin.TabularInline):
    model = SAMLSegmentMapping
    extra = 0


class SAMLGroupMappingInline(admin.TabularInline):
    model = SAMLGroupMapping
    extra = 0


@admin.register(SAMLAuthentication)
class SAMLAuthenticationAdmin(AuthenticationMethodChildAdmin):
    model = SAMLAuthentication

    inlines = [SAMLSegmentMappingInline, SAMLGroupMappingInline, AuthenticationLogInline]

    raw_id_fields = ['organization']
    readonly_fields = ('idp_certificate_expiration', 'single_signon_url', 'redirect_url', 'metadata_url', )

    fieldsets = (
        ('General', {'fields': [
            'enabled', 'secondary', 'organization', 'metadata_file', 'entity_id', 'idp_certificate_expiration',
            'single_signon_url', 'redirect_url', 'metadata_url'
        ]}),
        ('Attribute mapping', {
            'fields': [
                'remote_id_attribute', 'email_attribute', 'first_name_attribute', 'last_name_attribute',
                'work_location_attribute'
            ]
        }),
        ('Settings', {
            'fields': [
                'admin_login_enabled', 'provision', 'restricted_ips', 'strict', 'debug'
            ]
        }),
    )

    def redirect_url(self, obj):
        return format_html(
            '<a href="{url}">{url}</a>',
            url=obj.redirect_url,
        )

    def metadata_url(self, obj):
        return format_html(
            '<a href="{url}">{url}</a>',
            url=obj.metadata_url,
        )


@admin.register(MemberPlatformSettings)
class MemberPlatformSettingsAdmin(
    DynamicArrayMixin,
    BasePlatformSettingsAdmin,
    NonSortableParentAdmin,
):
    def reminder_info(self, obj):
        return admin_info_box(
            _('Quarterly emails will only be sent at the beginning of each '
              'quarter if the impact hours are set. Users will only receive '
              'the emails if they have not spent all the set hours.')
        )

    def impact_hours_info(self, obj):
        return admin_info_box(
            _('The impact hours feature will show the amount of hours '
              'users are encouraged to spend making an impact each year.')
        )

    fieldsets = (
        (
            _('Login'),
            {
                'fields': (
                    'background',
                    'closed',
                    'explicit_terms',
                    'support_groups',
                )
            }
        ),
        (
            _('Profile'),
            {
                'fields': (
                    'enable_gender', 'enable_birthdate',
                    'enable_address', 'create_segments',
                    'create_locations'
                )
            }
        ),
        (
            _('Automatic translations'),
            {
                'fields': (
                    'translate_user_content',
                )
            }
        ),
        (
            _('Privacy'),
            {
                'fields': (
                    'session_only',
                    'consent_link',
                    'disable_cookie_consent',
                    'display_member_names',
                    'hide_names_in_reporting',
                    'gtm_code',
                )
            }
        ),
        (
            _('Impact hours'),
            {
                'fields': (
                    'impact_hours_info',
                    'do_good_hours',
                    'fiscal_month_offset',
                    'reminder_info',
                    'reminder_q1',
                    'reminder_q2',
                    'reminder_q3',
                    'reminder_q4',
                ),
            }
        ),
        (
            _('Initiatives'),
            {
                'fields': (
                    'create_initiatives',
                ),
            }
        ),
        (
            _('User data'),
            {
                'description': _('User data can be anonymised and/or deleted after a set number of months from '
                                 'the time it was created to comply with company policies and local laws. User '
                                 'data includes names, contributions and wall posts. Please contact the support '
                                 'team at GoodUp for more information.'),
                'fields': (
                    'retention_anonymize',
                    'retention_delete'
                )
            }
        )
    )

    radio_fields = {
        'display_member_names': admin.HORIZONTAL,
    }

    def get_fieldsets(self, request, obj=None):
        fieldsets = super().get_fieldsets(request, obj)
        required_fields = [
            'require_birthdate',
            'require_address',
            'require_phone_number'
        ]

        if obj.closed:
            required_fields.insert(0, 'required_questions_location')

        if Location.objects.count():
            required_fields.append('require_office')
            required_fields.append('verify_office')

        if SegmentType.objects.count():
            required_fields.append('segment_types')

        if len(required_fields):
            if obj.closed:
                description = _('Members are required to fill out the fields listed '
                                'below after log in or when contributing to an activity.')
            else:
                description = _('Members are required to fill out the fields listed '
                                'below when contributing to an activity.')
            fieldsets += (
                (
                    _('Required fields'),
                    {
                        'description': description,
                        'fields': required_fields
                    }
                ),
            )

        return fieldsets

    readonly_fields = (
        'segment_types', 'reminder_info', 'impact_hours_info',
    )

    def get_readonly_fields(self, request, obj=None):
        read_only_fields = super().get_readonly_fields(request, obj)
        if not request.user.is_superuser:
            read_only_fields += ('retention_anonymize', 'retention_delete')

        if request.user.subregion_manager and not request.user.is_superuser:
            read_only_fields += ("subregion_manager",)

        return read_only_fields

    def segment_types(self, obj):
        template = loader.get_template('segments/admin/required_segment_types.html')
        context = {
            'required': SegmentType.objects.filter(required=True).all(),
            'link': reverse('admin:segments_segmenttype_changelist')
        }
        return template.render(context)

    def changeform_view(self, request, object_id=None, form_url='', extra_context=None):
        """
        Show confirmation page if retention params change
        """

        obj = MemberPlatformSettings.load()

        if object_id and request.method == 'POST' and not request.POST.get('post', False):
            model_form = self.get_form(request, obj)
            form = model_form(request.POST, request.FILES, instance=obj)

            if 'confirm' in request.POST and request.POST['confirm']:
                if form.is_valid():
                    form.save(commit=False)
                    return HttpResponseRedirect(reverse('admin:members_memberplatformsettings'))

            data = request.POST
            if (
                data['retention_anonymize'] and str(obj.retention_anonymize) != data['retention_anonymize']
            ) or (
                data['retention_delete'] and str(obj.retention_delete) != data['retention_delete']
            ):
                context = dict(
                    obj=obj,
                    title=_('Are you sure?'),
                    post=request.POST,
                    opts=self.model._meta,
                    media=self.media,
                )
                return TemplateResponse(
                    request, "admin/members/set_retention_confirmation.html", context
                )

        return super(MemberPlatformSettingsAdmin, self).changeform_view(request, object_id, form_url, extra_context)


class SegmentSelect(Select):
    template_name = 'widgets/segment-select.html'

    def __init__(self, verified):
        self.verified = verified
        super().__init__()

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context['verified'] = self.verified
        return context


class MemberChangeForm(MemberForm):
    """
    Change Member form
    """

    email = forms.EmailField(label=_("email address"), max_length=254,
                             help_text=_("A valid, unique email address."))

    class Meta(object):
        model = Member
        exclude = ()

    def __init__(self, *args, **kwargs):
        super(MemberChangeForm, self).__init__(*args, **kwargs)
        f = self.fields.get('user_permissions', None)
        if f is not None:
            f.queryset = f.queryset.select_related('content_type')

        if connection.tenant.schema_name != 'public':
            for segment_type in SegmentType.objects.all():
                user_segment = UserSegment.objects.filter(
                    member=self.instance, segment__segment_type=segment_type
                ).first()

                self.fields[segment_type.field_name] = forms.ModelChoiceField(
                    required=False,
                    label=segment_type.name,
                    queryset=segment_type.segments,
                    widget=SegmentSelect(verified=user_segment.verified if user_segment else None)
                )
                self.initial[segment_type.field_name] = user_segment.segment if user_segment else None

    def clean_password(self):
        # Regardless of what the user provides, return the initial value.
        # This is done here, rather than on the field, because the
        # field does not have access to the initial value
        return self.initial["password"]

    def clean(self):
        cleaned_data = super().clean()
        subregion = cleaned_data.get('subregion_manager')
        office = cleaned_data.get('office_manager')
        if subregion is not None and office is not None:
            if subregion.exists() and office.exists():
                raise forms.ValidationError(
                    _('You cannot select both work location groups managed and work locations managed.')
                )
        return cleaned_data

    def save(self, commit=True):
        member = super(MemberChangeForm, self).save(commit=commit)
        segments = []
        for segment_type in SegmentType.objects.all():
            segment = self.cleaned_data.get(segment_type.field_name, None)
            if segment:
                segments.append(segment)
        member.segments.set(segments)
        return member


class UserActivityInline(admin.TabularInline):
    readonly_fields = ['created', 'user', 'path']
    extra = 0
    model = UserActivity
    can_delete = False

    formset = LimitModelFormset

    def has_add_permission(self, request, obj=None):
        return False


class SortedUnionFieldListFilter(UnionFieldListFilter):

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.lookup_choices = sorted(self.lookup_choices, key=lambda a: a[1].lower())


class MemberMessagesInline(TabularInlinePaginated):
    model = Message
    per_page = 20
    ordering = ('-sent',)
    readonly_fields = [
        'sent', 'template', 'subject', 'content_type', 'related'
    ]
    fields = readonly_fields

    def related(self, obj):
        url = f"admin:{obj.content_type.app_label}_{obj.content_type.model}_change"
        if not obj.content_object:
            return format_html('{}<br><i>{}</i>', obj.content_type, _('Deleted'))
        try:
            return format_html(
                u"<a href='{}'>{}</a>",
                str(reverse(url, args=(obj.object_id,))), obj.content_object or obj.content_type or 'Related object'
            )
        except NoReverseMatch:
            return obj.content_object or 'Related object'


class MemberOrganizationInline(admin.TabularInline):
    model = OrganizationMember
    verbose_name = _('organisation')
    verbose_name_plural = _('Organisation')
    fields = ('organization', 'role')
    raw_id_fields = ('organization',)
    max_num = 1
    extra = 1


@admin.register(Member)
class MemberAdmin(HijackUserAdminMixin, RegionManagerAdminMixin, MemberSegmentAdminMixin, UserAdmin):
    raw_id_fields = ('place', 'location', 'avatar')
    date_hierarchy = 'date_joined'

    formfield_overrides = {
        models.URLField: {'widget': SecureAdminURLFieldWidget()},
    }

    def get_form(self, request, *args, **kwargs):
        Form = super(MemberAdmin, self).get_form(request, *args, **kwargs)
        return functools.partial(Form, current_user=request.user)

    def get_list_filter(self, request):
        filters = super().get_list_filter(request)
        password_authentication = PasswordAuthentication.load()
        if password_authentication and password_authentication.account_creation_rules == 'whitelist_and_request':
            filters += ('accepted',)
        return filters

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        if db_field.name == "segment_manager":
            kwargs["queryset"] = Segment.objects.filter(
                models.Q(segment_type__admin_user_filter=True)
                | models.Q(segment_type__admin_activity_filter=True)
            )
        return super().formfield_for_manytomany(db_field, request, **kwargs)

    permission_fields = [
        'is_active',
        'is_staff',
        'is_superuser',
        'groups',
        'is_co_financer',
        'can_pledge',
        'can_do_bank_transfer',
        'verified',
        'kyc',
    ]

    def get_permission_fields(self, request, obj=None):
        fields = self.permission_fields.copy()

        password_authentication = PasswordAuthentication.load()
        if password_authentication and password_authentication.account_creation_rules == 'whitelist_and_request':
            fields.insert(2, 'accepted')
        if OfficeSubRegion.objects.count():
            fields.insert(4, 'office_manager_info')
            fields.insert(5, 'subregion_manager')
        if Location.objects.count():
            fields.insert(6, 'office_manager')
        if Segment.objects.count():
            fields.insert(7, "segment_manager")
        return fields

    def get_fieldsets(self, request, obj=None):
        if not obj:
            fieldsets = (
                (
                    None,
                    {
                        'classes': ('wide',),
                        'fields': [
                            'first_name', 'last_name', 'email', 'is_active',
                            'is_staff', 'groups'
                        ]
                    }
                ),
            )
        else:
            fieldsets = [
                [
                    _("Main"),
                    {
                        'fields': [
                            'email',
                            'remote_id',
                            'first_name',
                            'last_name',
                            'phone_number',
                            'login_as_link',
                            'reset_password',
                            'resend_welcome_link',
                            'date_joined',
                            'deleted',
                            'primary_language',
                        ]
                    }
                ],
                [
                    _("Profile"),
                    {
                        'fields':
                            [
                                'avatar',
                                'about_me',
                                'campaign_notifications',
                                'subscribed',
                                'submitted_initiative_notifications',
                            ]

                    }
                ],
                [
                    _('Permissions'),
                    {'fields': self.get_permission_fields(request, obj)}
                ],
                [
                    _('Engagement'),
                    {
                        'fields': self.get_impact_fields(obj)

                    }
                ],
                [
                    _('Search'),
                    {
                        'fields':
                            [
                                'matching_options_set',
                                'search_distance', 'any_search_distance', 'exclude_online',
                                'place', 'favourite_themes', 'skills',
                            ]
                    }
                ],
            ]

            if Location.objects.count():
                fieldsets[1][1]['fields'].append('location')

            member_settings = MemberPlatformSettings.load()

            if member_settings.enable_gender:
                fieldsets[0][1]['fields'].append('gender')
            if member_settings.enable_birthdate:
                fieldsets[0][1]['fields'].append('birthdate')

            if member_settings.explicit_terms:
                fieldsets[2][1]['fields'].append('terms_accepted')

            if not PaymentProvider.objects.filter(Q(instance_of=PledgePaymentProvider)).count():
                fieldsets[2][1]['fields'].remove('can_pledge')

            if SegmentType.objects.count():
                extra = (
                    _('Segments'),
                    {
                        'fields': [
                            segment_type.field_name
                            for segment_type in SegmentType.objects.all()
                        ]
                    }
                )

                fieldsets.insert(2, extra)

        return fieldsets

    def get_readonly_fields(self, request, obj=None):
        readonly_fields = [
            "date_joined",
            "updated",
            "deleted",
            "login_as_link",
            "reset_password",
            "resend_welcome_link",
            "initiatives",
            "deadline_activities",
            "periodic_activities",
            "schedule_activities",
            "team_schedule_activities",
            "date_activities",
            "registered_date_activities",
            "funding",
            "grant_applications",
            "deeds",
            "collect",
            "kyc",
            "hours_spent",
            "hours_planned",
            "all_contributions",
            "data_retention_info",
            "office_manager_info"
        ]

        user_groups = request.user.groups.all()

        if obj and hasattr(obj, 'groups') and not request.user.is_superuser:
            for group in obj.groups.all():
                if group not in user_groups:
                    readonly_fields.append('email')

        if not request.user.is_superuser:
            if obj and obj.is_superuser:
                readonly_fields.append('email')

            readonly_fields.append('is_superuser')

        return readonly_fields

    def get_impact_fields(self, obj):
        fields = [
            "all_contributions",
            "hours_spent",
            "hours_planned",
            "initiatives",
            "date_activities",
            "periodic_activities",
            "deadline_activities",
            "schedule_activities",
            "team_schedule_activities",
            "registered_date_activities",
            "funding",
            "grant_applications",
            "deeds",
            "collect",
        ]
        member_settings = MemberPlatformSettings.load()
        if member_settings.retention_delete or member_settings.retention_anonymize:
            fields.insert(0, 'data_retention_info')

        return fields

    def data_retention_info(self, obj):
        member_settings = MemberPlatformSettings.load()
        months = member_settings.retention_anonymize or member_settings.retention_delete
        return admin_info_box(
            _('Only data from the last {months} months is shown.').format(months=months)
        )

    def office_manager_info(self, obj):
        return admin_info_box(
            _("Fill in either 'Work location groups managed' or 'Work locations managed', not both.")
        )

    def hours_spent(self, obj):
        return obj.hours_spent

    hours_spent.short_description = _("Hours spent this year")

    def hours_planned(self, obj):
        return obj.hours_planned

    hours_planned.short_description = _("Hours planned this year")

    def all_contributions(self, obj):
        url = reverse('admin:activities_contribution_changelist') + f'?contributor__user_id={obj.id}'
        return format_html('<a href={}>{}</a>', url, _("Show all contributions"))

    all_contributions.short_description = _("All contributions")

    export_fields = (
        ('email', 'email'),
        ('phone_number', 'phone number'),
        ('remote_id', 'remote id'),
        ('first_name', 'first name'),
        ('last_name', 'last name'),
        ('date_joined', 'date joined'),

        ('is_initiator', 'is initiator'),
        ('is_supporter', 'is supporter'),
        ('is_volunteer', 'is volunteer'),
        ('amount_donated', 'amount donated'),
        ('time_spent', 'time spent'),
        ('subscribed', 'subscribed to matching projects'),
        ('organization_name', 'organisation'),
    )

    def get_export_fields(self):
        fields = self.export_fields
        member_settings = MemberPlatformSettings.load()
        if member_settings.enable_gender:
            fields += (('gender', 'gender'),)
        if member_settings.enable_birthdate:
            fields += (('birthdate', 'birthdate'),)
        if member_settings.enable_address:
            fields += (('place__street', 'street'),)
            fields += (('place__street_number', 'street_number'),)
            fields += (('place__locality', 'city'),)
            fields += (('place__postal_code', 'postal_code'),)
            fields += (('place__country__name', 'country'),)
        return fields

    def get_actions(self, request):
        self.actions = (export_as_csv_action(fields=self.get_export_fields()),)

        return super(MemberAdmin, self).get_actions(request)

    form = MemberChangeForm
    add_form = MemberCreationForm

    list_filter = (
        'is_active',
        'newsletter',
        ('favourite_themes', SortedUnionFieldListFilter),
        ('skills', SortedUnionFieldListFilter),
        ('groups', UnionFieldListFilter)
    )
    list_display = ('email', 'first_name', 'last_name', 'is_staff',
                    'date_joined', 'is_active', 'login_as_frontend_link')
    ordering = ('-date_joined', 'email',)

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related(
            'organization_memberships__organization'
        )

    def organization_name(self, obj):
        return obj.organization_name

    organization_name.short_description = _('Organisation')

    inlines = (MemberAuthenticationLogInline, MemberOrganizationInline, UserActivityInline, MemberMessagesInline)

    def initiatives(self, obj):
        initiatives = []
        initiative_url = reverse('admin:initiatives_initiative_changelist')
        for field in ['owner', 'reviewer', 'promoter', 'activity_managers']:
            if Initiative.objects.filter(status__in=['draft', 'submitted', 'needs_work'], **{field: obj}).count():
                link = initiative_url + '?{}__id={}'.format(field, obj.id)
                initiatives.append(format_html(
                    '<a href="{}">{}</a> draft {}',
                    link,
                    Initiative.objects.filter(status__in=['draft', 'submitted', 'needs_work'], **{field: obj}).count(),
                    field,
                ))
            if Initiative.objects.filter(status='approved', **{field: obj}).count():
                link = initiative_url + '?{}__id={}'.format(field, obj.id)
                initiatives.append(format_html(
                    '<a href="{}">{}</a> open {}',
                    link,
                    Initiative.objects.filter(status='approved', **{field: obj}).count(),
                    field,
                ))
        if len(initiatives):
            return format_html('<ul>{}</ul>', format_html('<br/>'.join(initiatives)))
        return _('None')

    initiatives.short_description = _('Initiatives')

    def get_stats(self, obj, contributor_model):
        applicants = []
        applicant_url = reverse(
            f"admin:{contributor_model._meta.app_label}_{contributor_model._meta.model_name}_changelist"
        )
        stats = (
            contributor_model.objects.filter(user=obj)
            .values("status")
            .annotate(count=Count("status"))
        )
        for stat in stats:
            link = applicant_url + "?user_id={}&status={}".format(
                obj.id, stat["status"]
            )
            applicants.append(
                format_html(
                    '<a href="{}">{}</a> {}',
                    link,
                    stat["count"],
                    stat["status"],
                )
            )
        if len(applicants):
            return format_html("<ul>{}</ul>", format_html("<br/>".join(applicants)))
        return format_html("<i>{}</i>", _("None"))

    def date_activities(self, obj):
        return self.get_stats(obj, DateParticipant)

    date_activities.short_description = _('Activity on a date')

    def periodic_activities(self, obj):
        return self.get_stats(obj, PeriodicParticipant)

    periodic_activities.short_description = _("Recurring activity")

    def deadline_activities(self, obj):
        return self.get_stats(obj, DeadlineParticipant)

    periodic_activities.short_description = _("Flexible activity")

    def schedule_activities(self, obj):
        return self.get_stats(obj, ScheduleParticipant)

    schedule_activities.short_description = _("Schedule activity")

    def team_schedule_activities(self, obj):
        return self.get_stats(obj, TeamScheduleParticipant)

    team_schedule_activities.short_description = _("Team schedule activity")

    def registered_date_activities(self, obj):
        return self.get_stats(obj, RegisteredDateParticipant)

    registered_date_activities.short_description = _("Past date activity")

    def funding(self, obj):
        donations = []
        donation_url = reverse('admin:funding_donor_changelist')
        if Donor.objects.filter(status='succeeded', user=obj).count():
            link = donation_url + '?user_id={}'.format(obj.id)
            donations.append(format_html(
                '<a href="{}">{}</a> donations',
                link,
                Donor.objects.filter(status='succeeded', user=obj).count(),
            ))
        return format_html('<br/>'.join(donations)) or _('None')

    funding.short_description = _('Funding donations')

    def grant_applications(self, obj):
        grants_url = reverse('admin:grant_management_grantapplication_changelist')
        grant_lines = []
        grants = GrantApplication.objects.filter(owner=obj, status__in=['granted', 'processing_payout', 'succeeded'])
        if grants.count():
            link = grants_url + '?owner_id={}'.format(obj.id)
            grant_lines.append(format_html(
                '<a href="{}">{}</a> granted applications',
                link,
                grants.count(),
            ))
        return format_html('<br/>'.join(grant_lines)) or _('None')

    grant_applications.short_description = _('Grant applications')

    def deeds(self, obj):
        return self.get_stats(obj, DeedParticipant)

    deeds.short_description = _('Deed participation')

    def collect(self, obj):
        return self.get_stats(obj, CollectContributor)

    collect.short_description = _('Collect contributor')

    def following(self, obj):
        url = reverse('admin:bb_follow_follow_changelist')
        follow_count = Follow.objects.filter(user=obj).count()
        return format_html('<a href="{}?user_id={}">{} objects</a>', url, obj.id, follow_count)

    following.short_description = _('Following')

    def reset_password(self, obj):
        reset_mail_url = reverse('admin:auth_user_password_reset_mail', kwargs={'pk': obj.id})
        properties.set_tenant(connection.tenant)

        return format_html(
            "<a href='{}'>{}</a>",
            reset_mail_url, _("Send reset password mail")
        )

    def resend_welcome_link(self, obj):
        welcome_mail_url = reverse('admin:auth_user_resend_welcome_mail', kwargs={'pk': obj.id})
        return format_html(
            "<a href='{}'>{}</a>",
            welcome_mail_url, _("Resend welcome email"),
        )

    def kyc(self, obj):
        if not obj.funding_payout_account.count():
            return '-'
        kyc_url = reverse('admin:funding_payoutaccount_changelist') + '?owner__id__exact={}'.format(obj.id)
        return format_html(
            "<a href='{}'>{} {}</a>",
            kyc_url,
            obj.funding_payout_account.count(),
            _("accounts")
        )

    kyc.short_description = _("KYC accounts")

    def get_inline_instances(self, request, obj=None):
        """ Override get_inline_instances so that the add form does not show inlines """
        if not obj:
            return []
        return super(MemberAdmin, self).get_inline_instances(request, obj)

    def get_hijack_success_url(self, request, obj):
        return reverse('admin:index')

    def get_changelist_instance(self, request):
        # Skip the impersonate column HijackUserAdminMixin adds to the list view
        return super(HijackUserAdminMixin, self).get_changelist_instance(request)

    def get_urls(self):
        urls = super(MemberAdmin, self).get_urls()

        extra_urls = [
            path(
                'login-as/<int:pk>/',
                self.admin_site.admin_view(self.login_as_view),
                name='members_member_login_as'
            ),
            path(
                'impersonate/<int:pk>/',
                self.admin_site.admin_view(self.impersonate_view),
                name='members_member_impersonate'
            ),
            path(
                'password-reset/<int:pk>/',
                self.send_password_reset_mail,
                name='auth_user_password_reset_mail'
            ),
            path(
                'resend_welcome_email/<int:pk>/',
                self.resend_welcome_email,
                name='auth_user_resend_welcome_mail'
            )
        ]
        return extra_urls + urls

    @confirmation_form(
        SendPasswordResetMailConfirmationForm,
        Member,
        'admin/members/password_reset.html'
    )
    def send_password_reset_mail(self, request, user):
        if not request.user.has_perm('members.change_member'):
            return HttpResponseForbidden('Not allowed to change user')

        PasswordResetMessage(user).compose_and_send()

        message = _('User {name} will receive an email to reset password.').format(name=user.full_name)
        self.message_user(request, message)
        return HttpResponseRedirect(reverse('admin:members_member_change', args=(user.id,)))

    @confirmation_form(
        SendWelcomeMailConfirmationForm,
        Member,
        'admin/members/resend_welcome_mail.html'
    )
    def resend_welcome_email(self, request, user):
        if not request.user.has_perm('members.change_member'):
            return HttpResponseForbidden('Not allowed to change user')

        send_welcome_mail(user)

        message = _('User {name} will receive an welcome email.').format(name=user.full_name)
        self.message_user(request, message)

        return HttpResponseRedirect(reverse('admin:members_member_change', args=(user.id,)))

    def impersonate_view(self, request, pk):
        member = get_object_or_404(Member, pk=pk)
        if not can_hijack(hijacker=request.user, hijacked=member):
            if request.user.is_superuser and member.is_superuser:
                return HttpResponseForbidden(_("Can't impersonate another superuser"))
            return HttpResponseForbidden('Not allowed to impersonate user')
        context = dict(
            self.admin_site.each_context(request),
            title=_('Impersonate'),
            opts=self.model._meta,
            obj=member,
            hijack_url=reverse('hijack:acquire'),
            next_url=self.get_hijack_success_url(request, member),
        )
        response = TemplateResponse(request, 'admin/members/impersonate.html', context)
        response['cache-control'] = "no-store, no-cache, private"
        return response

    def login_as_view(self, request, pk):
        member = get_object_or_404(self.get_queryset(request), pk=pk)
        if not can_login_as(impersonator=request.user, member=member):
            return HttpResponseForbidden('Not allowed to login as user')
        return self.login_as(request, pk)

    @confirmation_form(
        LoginAsConfirmationForm,
        Member,
        'admin/members/login_as.html'
    )
    def login_as(self, request, user):
        if not user.is_active:
            return HttpResponseForbidden('Cannot login as inactive user')
        template = loader.get_template('utils/login_with.html')
        context = {
            'token': user.get_jwt_token(impersonator=request.user),
            'original_token': request.user.get_jwt_token(),
            'link': '/',
        }
        response = HttpResponse(template.render(context, request), content_type='text/html')
        response['cache-control'] = "no-store, no-cache, private"
        return response

    def login_as_link(self, obj):
        request = get_current_request()
        if not request or not obj:
            return '-'

        links = []
        if can_hijack(hijacker=request.user, hijacked=obj):
            links.append(format_html(
                '<a style="margin-right:16px" class="button" href="{}">{}</a>',
                reverse('admin:members_member_impersonate', args=(obj.pk,)),
                _('Back-office'),
            ))
        elif request.user.is_superuser and obj.is_superuser and request.user.pk != obj.pk:
            links.append(format_html(
                '<span style="margin-right:16px">{}</span>',
                _("Can't impersonate another superuser in the back-office"),
            ))
        elif obj.is_superuser and not request.user.is_superuser:
            links.append(format_html(
                '<span style="margin-right:16px">{}</span>',
                _("You can't impersonate a superuser"),
            ))
        if can_login_as(impersonator=request.user, member=obj):
            links.append(format_html(
                '<a class="button" target="_blank" href="{}">{}</a>',
                reverse('admin:members_member_login_as', args=(obj.pk,)),
                _('Front-end'),
            ))

        return format_html_join(' ', '{}', ((link, ) for link in links)) or '-'

    login_as_link.short_description = _('Login as')

    def login_as_frontend_link(self, obj):
        request = get_current_request()
        if not request or not obj:
            return '-'

        if can_login_as(impersonator=request.user, member=obj):
            return format_html(
                '<a target="_blank" href="{}">{}</a>',
                reverse('admin:members_member_login_as', args=(obj.pk,)),
                _('Front-end'),
            )
        return '-'

    login_as_frontend_link.short_description = _('Login as')

    def has_delete_permission(self, request, obj=None):
        if obj and obj.contributor_set.exclude(status__in=['deleted', 'failed']).count() == 0:
            return True
        return False


class NewGroupChangeForm(forms.ModelForm):
    pass


class GroupsAdmin(GroupAdmin):
    list_display = ["name", ]
    form = NewGroupChangeForm

    class Media(object):
        css = {
            'all': ('css/admin/permissions-table.css',)
        }

    class Meta(object):
        model = Group


admin.site.unregister(Group)
admin.site.register(Group, GroupsAdmin)


@admin.register(Token)
class TokenAdmin(admin.ModelAdmin):
    raw_id_fields = ('user',)
    readonly_fields = ('key',)
    fields = ('user', 'key')
