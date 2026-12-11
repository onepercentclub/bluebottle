import re

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ObjectDoesNotExist, ValidationError
from django.db import connection
from django.http import Http404
from django.http.response import HttpResponseForbidden, HttpResponseRedirect
from django.template import loader
from django.template.loader import render_to_string
from django.template.response import TemplateResponse
from django.urls import path
from django.urls import reverse
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext
from django_admin_inline_paginator.admin import (
    PaginationFormSetBase,
    TabularInlinePaginated,
)
from parler.admin import TranslatableAdmin, TranslatableModelForm
from polymorphic.admin import (
    PolymorphicChildModelAdmin,
    PolymorphicChildModelFilter,
    PolymorphicInlineSupportMixin,
    PolymorphicParentModelAdmin,
    StackedPolymorphicInline,
)
from pytz import timezone

from bluebottle.activities.forms import ImpactReminderConfirmationForm
from bluebottle.activities.messages.activity_manager import ImpactReminderMessage
from bluebottle.activities.models import (
    Activity,
    ActivityAnswer,
    ActivityQuestion,
    Contribution,
    Contributor,
    EffortContribution,
    FileUploadAnswer,
    FileUploadQuestion,
    Organizer,
    RemoteMember,
    SegmentAnswer,
    SegmentQuestion,
    Team,
    TextAnswer,
    TextQuestion,
    ConfirmationQuestion,
    ConfirmationAnswer,
)
from bluebottle.activities.utils import bulk_add_participants
from bluebottle.activity_pub.forms import SharePublishForm
from bluebottle.activity_pub.models import Create, Follow as ActivityPubFollow, Recipient
from bluebottle.activity_pub.models import Organization
from bluebottle.activity_pub.utils import get_platform_actor
from bluebottle.bluebottle_dashboard.decorators import admin_form, confirmation_form
from bluebottle.cms.models import SitePlatformSettings
from bluebottle.collect.models import CollectActivity, CollectContributor
from bluebottle.deeds.models import Deed, DeedParticipant
from bluebottle.follow.models import Follow
from bluebottle.fsm.admin import SendMessagesOnAddInlineMixin, StateMachineAdmin, StateMachineFilter
from bluebottle.fsm.forms import StateMachineModelForm, StateMachineModelFormMetaClass
from bluebottle.funding.models import Donor, Funding, MoneyContribution
from bluebottle.geo.models import Location
from bluebottle.grant_management.models import GrantApplication, GrantDonor
from bluebottle.impact.admin import ImpactGoalInline
from bluebottle.initiatives.models import InitiativePlatformSettings
from bluebottle.members.models import MemberPlatformSettings
from bluebottle.notifications.activity_messages import get_activity_messages
from bluebottle.notifications.admin import MessageAdminInline
from bluebottle.notifications.models import Message
from bluebottle.offices.admin import RegionManagerAdminMixin
from bluebottle.segments.filters import ActivitySegmentAdminMixin
from bluebottle.segments.models import Segment, SegmentType
from bluebottle.segments.widgets import SegmentAutocompleteSelectMultiple
from bluebottle.time_based.models import (
    DateActivity,
    DateParticipant,
    DeadlineActivity,
    DeadlineParticipant,
    PeriodicActivity,
    PeriodicParticipant,
    RegisteredDateActivity,
    RegisteredDateParticipant,
    ScheduleActivity,
    ScheduleParticipant,
    TeamScheduleParticipant,
    TimeContribution,
)
from bluebottle.translations.admin import TranslatableLabelAdminMixin
from bluebottle.updates.admin import UpdateInline
from bluebottle.updates.models import Update
from bluebottle.utils.utils import get_current_host
from bluebottle.utils.widgets import get_human_readable_duration


class RemoteMemberContributorInline(admin.TabularInline):
    model = Contributor
    fk_name = 'remote_user'
    extra = 0
    can_delete = False
    fields = ['edit', 'activity', 'status_label', 'created']
    readonly_fields = fields
    show_change_link = False

    def has_add_permission(self, request, obj=None):
        return False

    def edit(self, obj):
        if not obj.pk:
            return '-'
        obj = obj.get_real_instance()
        url = reverse(
            'admin:{}_{}_change'.format(
                obj._meta.app_label,
                obj._meta.model_name,
            ),
            args=(obj.id,),
        )
        return format_html('<a href="{}">{}</a>', url, _('Edit'))

    edit.short_description = _('Edit')

    def status_label(self, obj):
        obj = obj.get_real_instance()
        if obj.states.current_state:
            return obj.states.current_state.name
        return obj.status

    status_label.short_description = _('Status')


class RemoteMemberPlatformFilter(admin.SimpleListFilter):
    title = _('Platform')
    parameter_name = 'platform'

    def lookups(self, request, model_admin):
        platform_ids = (
            model_admin.get_queryset(request)
            .exclude(origin__source_id=None)
            .values_list('origin__source_id', flat=True)
            .distinct()
        )
        return [
            (organization.pk, organization.name)
            for organization in Organization.objects.filter(
                pk__in=platform_ids
            ).order_by('name')
        ]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(origin__source_id=self.value())
        return queryset


class ActivityPartnerFilter(admin.SimpleListFilter):
    title = _('Partner')
    parameter_name = 'partner'

    def _partner_event_ids(self, partner_id):
        return Create.objects.filter(actor_id=partner_id).values_list(
            'object_id', flat=True
        )

    def lookups(self, request, model_admin):
        # Create.object is a generic ActivityPub FK; cannot join origin__create_set.
        event_ids = (
            model_admin.get_queryset(request)
            .filter(origin__isnull=False)
            .values_list('origin__pk', flat=True)
        )
        partner_ids = (
            Create.objects.filter(object_id__in=event_ids)
            .values_list('actor_id', flat=True)
            .distinct()
        )
        return [
            (organization.pk, organization.name)
            for organization in Organization.objects.filter(
                pk__in=[pk for pk in partner_ids if pk]
            ).order_by('name')
        ]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(
                origin__pk__in=self._partner_event_ids(self.value())
            )
        return queryset


@admin.register(RemoteMember)
class RemoteMemberAdmin(admin.ModelAdmin):
    list_display = ['full_name', 'email', 'platform']
    list_filter = [RemoteMemberPlatformFilter]
    search_fields = ['first_name', 'last_name', 'email']
    readonly_fields = ['full_name', 'platform', 'email', 'first_name', 'last_name']
    fields = ['first_name', 'last_name', 'email', 'platform']
    inlines = [RemoteMemberContributorInline]

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'origin',
            'origin__source',
        )

    def platform(self, obj):
        platform = obj.platform
        if not platform:
            return '-'
        url = reverse('admin:activity_pub_organization_change', args=(platform.pk,))
        return format_html('<a href="{}">{}</a>', url, platform.name)

    platform.short_description = _('Platform')


@admin.register(Contributor)
class ContributorAdmin(
    PolymorphicParentModelAdmin,
    RegionManagerAdminMixin,
    ActivitySegmentAdminMixin,
    StateMachineAdmin
):
    base_model = Contributor
    child_models = (
        Donor,
        GrantDonor,
        Organizer,
        DateParticipant,
        DeedParticipant,
        CollectContributor,
        DeadlineParticipant,
        ScheduleParticipant,
        TeamScheduleParticipant,
        PeriodicParticipant,
        RegisteredDateParticipant,
    )
    list_display = ['created', 'owner', 'type', 'activity', 'state_name']
    list_filter = (PolymorphicChildModelFilter, StateMachineFilter,)
    date_hierarchy = 'created'

    ordering = ('-created',)

    def type(self, obj):
        return obj.get_real_instance_class()._meta.verbose_name


class ContributionInlineChild(StackedPolymorphicInline.Child):
    def state_name(self, obj):
        if obj.states.current_state:
            return obj.states.current_state.name

    state_name.short_description = _('status')
    ordering = ['-created']

    def contributor_link(self, obj):
        url = reverse("admin:{}_{}_change".format(
            obj._meta.app_label,
            obj._meta.model_name),
            args=(obj.id,)
        )
        return format_html(u"<a href='{}'>{}</a>", url, obj.title or '-empty-')

    contributor_link.short_description = _('Edit')


class RemoteUserInlineMixin:
    remote_user_select_related = (
        'user',
        'remote_user',
        'remote_user__origin',
        'remote_user__origin__source',
    )

    def get_activity(self, obj):
        return getattr(obj, 'activity', None)

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            *self.remote_user_select_related
        )

    def participant(self, obj):
        if not obj.pk:
            return '-'
        if obj.user_id:
            url = reverse('admin:members_member_change', args=(obj.user_id,))
            return format_html('<a href="{}">{}</a>', url, obj.user.full_name)
        if obj.remote_user_id:
            url = reverse('admin:activities_remotemember_change', args=(obj.remote_user_id,))
            name = format_html('<a href="{}">{}</a>', url, obj.remote_user)
            try:
                platform = obj.remote_user.origin.source.name
            except AttributeError:
                platform = None
            if platform:
                return format_html(
                    '{}<br><span style="color:#999;font-size:14px;">{}</span>',
                    name,
                    platform,
                )
            return name
        activity = self.get_activity(obj)
        if activity and activity.has_deleted_data:
            return format_html('<i>{}</i>', _('Anonymous'))
        return '-'

    participant.short_description = _('User')

    def edit(self, obj):
        if not obj.pk:
            return '-'
        activity = self.get_activity(obj)
        if not obj.user_id and activity and activity.has_deleted_data:
            return format_html('<i>{}</i>', _('Anonymous'))
        url = reverse(
            'admin:{}_{}_change'.format(
                obj._meta.app_label,
                obj._meta.model_name,
            ),
            args=(obj.id,),
        )
        return format_html('<a href="{}">{}</a>', url, _('Edit'))

    edit.short_description = _('Edit')


class BaseParticipantUserInline(RemoteUserInlineMixin, TabularInlinePaginated):
    raw_id_fields = ['user']
    template = 'admin/participant_list.html'
    extra = 0
    per_page = 10
    can_delete = True
    ordering = ['-created']

    def status_label(self, obj):
        if not obj.pk:
            return '-'
        return obj.states.current_state.name

    status_label.short_description = _('Status')

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return True


class BaseContributorInline(SendMessagesOnAddInlineMixin, BaseParticipantUserInline):
    model = Contributor
    readonly_fields = ['edit', 'created', 'status_label', 'participant']
    fields = ['edit', 'created', 'participant', 'user', 'status_label']


class RemoteUserAdminMixin:
    def get_shared_activity(self, obj):
        if not obj or not getattr(obj, 'activity_id', None):
            return None
        return obj.activity

    def activity_is_shared(self, obj):
        activity = self.get_shared_activity(obj)
        if not activity:
            return False
        try:
            return bool(activity.activity_pub_model)
        except (ObjectDoesNotExist, AttributeError):
            return False

    def platform(self, obj):
        remote_user = getattr(obj, 'remote_user', None)
        if not remote_user:
            return '-'
        platform = remote_user.platform
        if not platform:
            return '-'
        url = reverse('admin:activity_pub_organization_change', args=(platform.pk,))
        return format_html('<a href="{}">{}</a>', url, platform.name)

    platform.short_description = _('Platform')

    def with_remote_user_field(self, fields, obj):
        fields = list(fields)
        has_remote = bool(obj and getattr(obj, 'remote_user_id', None))
        if has_remote or self.activity_is_shared(obj):
            if 'remote_user' not in fields:
                if 'user' in fields:
                    fields.insert(fields.index('user') + 1, 'remote_user')
                else:
                    fields.append('remote_user')
        if has_remote:
            if 'user' in fields:
                fields.remove('user')
            if 'platform' not in fields:
                if 'remote_user' in fields:
                    fields.insert(fields.index('remote_user') + 1, 'platform')
                else:
                    fields.append('platform')
        return fields

    def with_remote_user_readonly_fields(self, fields, obj):
        fields = list(fields)
        has_remote = bool(obj and getattr(obj, 'remote_user_id', None))
        if (has_remote or self.activity_is_shared(obj)) and 'remote_user' not in fields:
            fields.append('remote_user')
        if has_remote and 'platform' not in fields:
            fields.append('platform')
        return fields

    def get_fields(self, request, obj=None):
        return self.with_remote_user_field(super().get_fields(request, obj), obj)

    def get_readonly_fields(self, request, obj=None):
        return self.with_remote_user_readonly_fields(
            super().get_readonly_fields(request, obj), obj
        )


class ContributorChildAdmin(
    PolymorphicInlineSupportMixin,
    PolymorphicChildModelAdmin,
    RegionManagerAdminMixin,
    ActivitySegmentAdminMixin,
    RemoteUserAdminMixin,
    StateMachineAdmin
):
    base_model = Contributor
    search_fields = ['user__first_name', 'user__last_name', 'activity__title']
    list_filter = [StateMachineFilter, ]
    ordering = ('-created',)
    show_in_index = True

    date_hierarchy = 'contributor_date'
    raw_id_fields = ('user',)

    readonly_fields = [
        "activity",
        "contributor_date",
        "created",
        "updated",
        "remote_user"
    ]

    fields = [
        "activity",
        "user",
        "remote_user",
        "states",
        "status",
        "contributor_date",
        "created",
        "updated",
    ]

    superadmin_fields = ['force_status']

    def get_fieldsets(self, request, obj=None):
        fields = self.get_fields(request, obj)
        fieldsets = (
            (_('Details'), {'fields': fields}),
        )
        if request.user.is_superuser:
            fieldsets += (
                (_('Super admin'), {'fields': self.superadmin_fields}),
            )
        return fieldsets

    def activity_link(self, obj):
        url = reverse("admin:{}_{}_change".format(
            obj.activity._meta.app_label,
            obj.activity._meta.model_name),
            args=(obj.activity.id,)
        )
        return format_html(u"<a href='{}'>{}</a>", url, obj.activity.title or '-empty-')

    activity_link.short_description = _('Activity')

    def type(self, obj):
        return obj.polymorphic_ctype


class EffortContributionInline(admin.TabularInline):
    model = Contribution
    readonly_field = ['start', 'status']
    fields = ['start', 'status']
    can_delete = False

    def has_change_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Organizer)
class OrganizerAdmin(ContributorChildAdmin):
    model = Organizer
    list_display = ['user', 'status', 'activity_link']
    raw_id_fields = ('user', 'activity')
    inlines = [EffortContributionInline]

    readonly_fields = ContributorChildAdmin.readonly_fields + ['status', 'created', ]

    date_hierarchy = 'created'

    export_to_csv_fields = (
        ('status', 'Status'),
        ('created', 'Created'),
        ('activity', 'Activity'),
        ('user__full_name', 'Owner'),
        ('user__email', 'Email'),
    )


class InvalidObjectIdMixin:
    def _get_real_admin(self, object_id, super_if_self=True):
        try:
            return super()._get_real_admin(object_id, super_if_self=super_if_self)
        except (ValidationError, ValueError):
            raise Http404


@admin.register(Contribution)
class ContributionAdmin(
    InvalidObjectIdMixin,
    PolymorphicParentModelAdmin,
    RegionManagerAdminMixin,
    ActivitySegmentAdminMixin,
    StateMachineAdmin
):
    base_model = Contribution
    child_models = (
        MoneyContribution,
        TimeContribution,
        EffortContribution
    )
    list_display = ['start', 'contribution_type', 'contributor_link', 'state_name', 'value']
    list_filter = (
        PolymorphicChildModelFilter,
        StateMachineFilter
    )
    date_hierarchy = 'start'

    ordering = ('-start',)

    def lookup_allowed(self, lookup, value):
        if lookup == 'contributor__user_id':
            return True
        return super(ContributionAdmin, self).lookup_allowed(lookup, value)

    def contributor_link(self, obj):
        if obj and obj.contributor_id:
            url = reverse('admin:activities_contributor_change', args=(obj.contributor.id,))
            return format_html('<a href="{}">{}</a>', url, obj.contributor)

    contributor_link.short_description = _('Contributor')

    def contribution_type(self, obj):
        return obj.polymorphic_ctype

    def contributor_type(self, obj):
        return obj.contributor.get_real_instance_class()._meta.verbose_name

    def value(self, obj):
        type = obj.get_real_instance_class().__name__
        if type == 'MoneyContribution':
            return obj.moneycontribution.value
        if type == 'TimeContribution':
            return get_human_readable_duration(str(obj.timecontribution.value)).lower()
        return '-'


class ContributionChildAdmin(PolymorphicChildModelAdmin, RegionManagerAdminMixin, StateMachineAdmin):
    base_model = Contribution
    raw_id_fields = ('contributor',)
    readonly_fields = ['status', 'created', ]

    fields = [
        'contributor',
        'start',
        'status',
        'states',
        'created'
    ]

    superadmin_fields = [
        'force_status',
    ]

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        if obj is None and 'contributor' in form.base_fields:
            form.base_fields['contributor'].required = True
        return form

    def get_fieldsets(self, request, obj=None):
        fieldsets = (
            (_('Details'), {'fields': self.fields}),
        )
        if request.user.is_superuser:
            fieldsets += (
                (_('Super admin'), {'fields': self.superadmin_fields}),
            )
        return fieldsets


@admin.register(EffortContribution)
class EffortContributionAdmin(ContributionChildAdmin):
    model = EffortContribution


class ActivityFormMetaClass(StateMachineModelFormMetaClass):
    def __new__(cls, name, bases, attrs):
        if 'Meta' in attrs and connection.tenant.schema_name != 'public':
            segments_field = attrs['Meta'].model._meta.get_field('segments')
            segment_types = SegmentType.objects.prefetch_related('translations')

            for segment_type in segment_types:
                attrs[segment_type.field_name] = forms.ModelMultipleChoiceField(
                    required=False,
                    label=segment_type.name,
                    queryset=Segment.objects.filter(segment_type=segment_type),
                    widget=SegmentAutocompleteSelectMultiple(
                        segments_field,
                        segment_type.id,
                    ),
                )

        return super().__new__(cls, name, bases, attrs)


class ActivityForm(StateMachineModelForm, metaclass=ActivityFormMetaClass):
    def __init__(self, *args, **kwargs):
        super(ActivityForm, self).__init__(*args, **kwargs)
        f = self.fields.get('user_permissions', None)
        if f is not None:
            f.queryset = f.queryset.select_related('content_type')

        if connection.tenant.schema_name != 'public' and self.instance.pk:
            selected_by_type = {}
            for segment in self.instance.segments.all():
                selected_by_type.setdefault(segment.segment_type_id, []).append(segment)
            for segment_type in SegmentType.objects.all():
                if segment_type.field_name in self.fields:
                    self.initial[segment_type.field_name] = selected_by_type.get(
                        segment_type.id, []
                    )


class TeamInline(admin.TabularInline):
    model = Team
    raw_id_fields = ('owner',)
    readonly_fields = ('team_link', 'slot_link', 'created', 'status')
    fields = readonly_fields + ('owner',)

    extra = 0
    ordering = ['slot__start']

    def team_link(self, obj):
        return format_html(
            '<a href="{}">{}</a>',
            reverse('admin:activities_team_change', args=(obj.id,)),
            obj
        )

    team_link.short_description = _('Edit')

    def slot_link(self, obj):
        if getattr(obj, 'slot', None):
            if obj.slot.location:
                return format_html(
                    '<a href="{}#/tab/inline_1/">{}</a>',
                    reverse('admin:activities_team_change', args=(obj.id,)),
                    obj.slot.start.astimezone(timezone(obj.slot.location.timezone)).strftime('%c')
                )
            else:
                return format_html(
                    '<a href="{}#/tab/inline_1/">{}</a>',
                    reverse('admin:activities_team_change', args=(obj.id,)),
                    obj.slot.start.strftime('%c')
                )
        return format_html(
            '<a href="{}#/tab/inline_1/">{}</a>',
            reverse('admin:activities_team_change', args=(obj.id,)),
            _('Add time slot')
        )

    slot_link.short_description = _('Time slot')


class ActivityBulkAddForm(forms.Form):
    emails = forms.CharField(
        label=_('Emails'),
        help_text=_(
            'Separate the email addresses by commas, one per '
            'line or copy & paste a column from a spreadsheet.'
        ),
        widget=forms.Textarea
    )

    send_messages = forms.BooleanField(
        label=_('Send messages'),
        help_text=_('Email participants that they have been added to this activity.'),
        initial=True,
        required=False
    )

    title = _('Bulk add participants')

    def __init__(self, data=None, *args, **kwargs):
        if data:
            super(ActivityBulkAddForm, self).__init__(data)
        else:
            super(ActivityBulkAddForm, self).__init__()

    class Media:
        css = {
            'all': ('checkbox.css',)
        }


class BulkAddMixin(object):
    bulk_add_form = ActivityBulkAddForm
    bulk_add_template = 'admin/activities/bulk_add.html'

    def get_urls(self):
        urls = super(BulkAddMixin, self).get_urls()

        extra_urls = [
            path(
                '<int:pk>/bulk_add/',
                self.admin_site.admin_view(self.bulk_add_participants),
                name='{}_{}_bulk_add'.format(
                    self.model._meta.app_label,
                    self.model._meta.model_name
                )
            ),
        ]
        return extra_urls + urls

    def bulk_add_participants(self, request, pk, *args, **kwargs):
        activity = self.model.objects.get(pk=pk)
        route = 'admin:{}_{}_change'.format(
            self.model._meta.app_label,
            self.model._meta.model_name
        )

        activity_detail = reverse(route, args=(pk,))

        if not request.user.is_superuser:
            return HttpResponseRedirect(activity_detail + '#/tab/inline_0/')

        if request.method == "POST":
            form = self.bulk_add_form(data=request.POST)
            if form.is_valid():
                data = form.cleaned_data
                emails = re.split(r'[,;\n]', data['emails'])
                send_messages = data['send_messages']
                result = bulk_add_participants(activity, emails, send_messages)
                if result['added']:
                    messages.add_message(
                        request,
                        messages.INFO,
                        ngettext(
                            '{count} participant was added.',
                            '{count} participants were added.',
                            result['added']
                        ).format(count=result['added'])
                    )
                if result['created']:
                    messages.add_message(
                        request,
                        messages.INFO,
                        ngettext(
                            '{count} user created and added as a participant.',
                            '{count} users created and added as a participant.',
                            result['added']
                        ).format(count=result['created'])
                    )

                if result['existing']:
                    messages.add_message(
                        request,
                        messages.INFO,
                        ngettext(
                            '{count} participant already joined.',
                            '{count} participants already joined.',
                            result['existing']
                        ).format(count=result['existing'])
                    )

                if result['failed']:
                    messages.add_message(
                        request,
                        messages.WARNING,
                        ngettext(
                            '{count} participant could not be added. Please check if the email address is correct.',
                            '{count} participants could not be added. Please check if the email addresses are correct.',
                            result['failed']
                        ).format(count=result['failed'])
                    )
            return HttpResponseRedirect(activity_detail + '#/tab/inline_0/')

        settings = MemberPlatformSettings.load()

        context = {
            'opts': self.model._meta,
            'activity': activity,
            'form': self.bulk_add_form(activity=activity),
            'closed': settings.closed
        }
        return TemplateResponse(
            request, self.bulk_add_template, context
        )


class ActivityAnswerInline(StackedPolymorphicInline):
    class TextAnswerInline(StackedPolymorphicInline.Child):
        model = TextAnswer

    class ConfirmationAnswerInline(StackedPolymorphicInline.Child):
        model = ConfirmationAnswer

    class SegmentAnswerInline(StackedPolymorphicInline.Child):
        model = SegmentAnswer
        autocomplete_fields = ('segment',)
        raw_id_fields = ('question',)

    class FileUploadAnswerInline(StackedPolymorphicInline.Child):
        model = FileUploadAnswer

    model = ActivityAnswer

    child_inlines = (
        TextAnswerInline,
        ConfirmationAnswerInline,
        SegmentAnswerInline,
        FileUploadAnswerInline,
    )


class ActivityChildAdmin(
    PolymorphicInlineSupportMixin,
    PolymorphicChildModelAdmin,
    RegionManagerAdminMixin,
    ActivitySegmentAdminMixin,
    BulkAddMixin,
    StateMachineAdmin
):
    base_model = Activity
    raw_id_fields = ['owner', 'initiative', 'office_location', 'organization']
    inlines = (UpdateInline, ActivityAnswerInline, MessageAdminInline)
    form = ActivityForm

    skip_on_duplicate = [Contributor, Follow, Message, Update]

    def get_formsets_with_inlines(self, request, obj=None):
        formsets = super().get_formsets_with_inlines(request, obj)

        if "_saveasnew" in request.POST:
            formsets = [
                (inline, formset)
                for (inline, formset) in formsets
                if not any(
                    issubclass(formset.model, skipped_model)
                    for skipped_model in self.skip_on_duplicate
                )
            ]

        return formsets

    def get_readonly_fields(self, request, obj=None):
        readonly_fields = list(super().get_readonly_fields(request, obj))
        if obj:
            for field in obj.readonly_fields:
                if field == 'description':
                    readonly_fields.append('description_preview')
                else:
                    readonly_fields.append(field)

        return readonly_fields

    @admin.display(description=_('Description'))
    def description_preview(self, obj):
        if not obj or not obj.description:
            return '-'
        html = obj.description.html if hasattr(obj.description, 'html') else str(obj.description)
        return format_html(
            '<div class="readonly-description-scroll">{}</div>',
            mark_safe(html),
        )

    def lookup_allowed(self, key, value):
        if key in [
            'office_location__id__exact',
            'office_location__subregion__id__exact',
            'office_location__subregion__region__id__exact',
        ]:
            return True
        return super(ActivityChildAdmin, self).lookup_allowed(key, value)

    def save_model(self, request, obj, form, change):
        if obj.states.transitions['auto_submit'] in obj.states.possible_transitions():
            obj.states.auto_submit()

        super().save_model(request, obj, form, change)

        segments = []
        for segment_type in SegmentType.objects.all():
            segments += form.cleaned_data.get(segment_type.field_name, [])

        if segments:
            obj.segments.set(segments)
        else:
            obj.segments.set([])

    show_in_index = True
    date_hierarchy = 'created'

    ordering = ('-created',)

    readonly_fields = [
        'created',
        'updated',
        'has_deleted_data',
        'valid',
        'stats_data',
        'review_status',
        'send_impact_reminder_message_link',
        'event',
        'activity_pub',
        'host_organization',
        'display_image',
    ]

    office_fields = (
        'office_location',
    )

    detail_fields = (
        'title',
        'description',
        'image',
        'video_url',
        'organization',
        'theme',
        'categories',
    )

    status_fields = (
        'initiative',
        'owner',
        'slug',
        'highlight',
        'created',
        'updated',
        'has_deleted_data',
        'status',
        'states',
    )

    activity_pub_fields = (
        'activity_pub',
    )

    registration_fields = None

    def display_image(self, obj):
        return format_html(
            '<img src="{}" style="max-height: 200px; max-width: 500px;" />', obj.image.file.url
        )

    display_image.short_description = _("Image")

    def get_registration_fields(self, request, obj):
        fields = self.registration_fields
        if fields and 'succeed' in get_activity_messages().get(self.model, {}):
            fields = tuple(fields) + ('send_thank_you_message',)
        return fields

    def get_inline_instances(self, request, obj=None):
        inlines = super(ActivityChildAdmin, self).get_inline_instances(request, obj)
        if InitiativePlatformSettings.load().enable_impact:
            impact_goal_inline = ImpactGoalInline(self.model, self.admin_site)
            inlines.append(impact_goal_inline)

        if not obj or (
                obj.team_activity != Activity.TeamActivityChoices.teams or
                obj._initial_values['team_activity'] != Activity.TeamActivityChoices.teams
        ):
            inlines = [
                inline for inline in inlines if not isinstance(inline, TeamInline)
            ]

        return inlines

    def get_list_filter(self, request):
        filters = list(self.list_filter)
        settings = InitiativePlatformSettings.load()
        from bluebottle.geo.models import Location
        if Location.objects.count():
            filters = filters + [('office_location', admin.RelatedOnlyFieldListFilter)]
            if settings.enable_office_regions and not request.user.subregion_manager:
                filters = filters + [
                    'office_location__subregion',
                    'office_location__subregion__region'
                ]

        if settings.team_activities and self.model in (Activity, ScheduleActivity):
            filters = filters + ['team_activity']

        return filters

    def get_list_display(self, request):
        fields = list(self.list_display)
        from bluebottle.geo.models import Location
        if Location.objects.count():
            fields = fields + ['office_location']
        return fields

    def get_status_fields(self, request, obj):
        settings = InitiativePlatformSettings.load()
        fields = self.status_fields
        if obj and obj.status in ('draft', 'submitted', 'needs_work'):
            fields = ('valid',) + fields
        if settings.terms_of_service:
            fields += ('tos_accepted',)
        return fields

    def get_detail_fields(self, request, obj):
        settings = InitiativePlatformSettings.load()
        detail_fields = self.detail_fields
        if isinstance(detail_fields, list):
            detail_fields = tuple(detail_fields)
        if obj and obj.is_adopted:
            detail_fields = tuple(
                'description_preview' if field == 'description' else field
                for field in detail_fields
            )
            detail_fields = tuple(
                'display_image' if field == 'image' else field
                for field in detail_fields
            )
        if Location.objects.exists() and not settings.enable_office_restrictions:
            detail_fields += ('office_location',)
        return detail_fields

    list_display = [
        '__str__', 'initiative_link', 'state_name',
    ]

    def initiative_link(self, obj):
        if obj.initiative:
            return format_html(
                '<a href="{}">{}</a>',
                reverse('admin:initiatives_initiative_change', args=(obj.initiative.id,)),
                obj.initiative
            )

    initiative_link.short_description = _('Initiative')

    def event(self, obj):
        if obj.activity_pub_model:
            return format_html(
                '<a href="{}">{}</a>',
                reverse('admin:activity_pub_event_change', args=(obj.event.id,)),
                obj.event
            )

    def event_url(self, obj):
        if obj.event:
            return get_current_host() + reverse("json-ld:resource", args=(obj.event.id, 'event'))

    def activity_pub(self, obj):
        recipients = []
        try:
            event = obj.activity_pub_model
            if event:
                publishes = event.create_set.all().prefetch_related("recipients__actor")
                for publish in publishes:
                    for recipient in publish.recipients.all():
                        actor = recipient.actor
                        recipients.append(
                            {
                                "actor": actor,
                                "adopted": event.accept_set.filter(actor=actor).exists(),
                            }
                        )
        except (ObjectDoesNotExist, AttributeError):
            pass

        share_link = None
        partners = ActivityPubFollow.objects.filter(
            object=get_platform_actor(),
            accept__isnull=False,
        )
        if partners.count() > len(recipients):
            share_link = reverse('admin:{}_{}_share_activity'.format(
                obj._meta.app_label,
                obj._meta.model_name
            ), args=(obj.id,))

        return render_to_string(
            "admin/activity_pub/event/recipients_list.html",
            {"recipients": recipients, "share_link": share_link},
        )

    activity_pub.short_description = _('Share activity')

    @admin_form(SharePublishForm, Activity, 'admin/activities/share_publish.html')
    def share_activity(self, request, activity, form):
        if not request.user.has_perm("activity.add_activity"):
            raise PermissionDenied

        if not hasattr(activity, 'orgin'):
            from bluebottle.activity_pub.models import Event
            Event.sync(activity)

        publish = activity.activity_pub_model.create_set.first()
        new_recipients = form.cleaned_data.get('recipients') or []
        for actor in new_recipients:
            Recipient.objects.get_or_create(actor=actor, activity=publish)

        self.message_user(
            request,
            f'Successfully shared activity "{activity.title}".',
            level="success",
        )
        return HttpResponseRedirect(
            reverse("admin:activities_activity_change", args=[activity.pk])
        )

    def get_activity_pub_fields(self, request, obj=None):
        if obj:
            if hasattr(obj, 'origin') and not obj.origin.is_local:
                return (
                    'host_organization',
                )
            else:
                return (
                    'activity_pub',
                )
        return []

    def get_fieldsets(self, request, obj=None):
        settings = InitiativePlatformSettings.load()
        fieldsets = [
            (_("Management"), {"fields": self.get_status_fields(request, obj)}),
            (_("Information"), {"fields": self.get_detail_fields(request, obj)}),
        ]
        site_settings = SitePlatformSettings.load()
        if (
            site_settings.share_activities and
            request.user.has_perm("activity_pub.add_event") and (
                site_settings.is_publishing_activities or
                (obj and hasattr(obj, 'origin'))
            )
        ):
            fieldsets.append(
                (_("GoodUp Connect"), {"fields": self.get_activity_pub_fields(request, obj)})
            )

        if self.get_registration_fields(request, obj):
            fieldsets.append(
                (
                    _("Participation"),
                    {"fields": self.get_registration_fields(request, obj)},
                )
            )

        if Location.objects.count():
            if settings.enable_office_restrictions:
                if 'office_restriction' not in self.office_fields:
                    self.office_fields += (
                        'office_restriction',
                    )
                fieldsets.append((
                    _('Work location'), {'fields': self.office_fields}
                ))

        if SegmentType.objects.exists():
            fieldsets.append((
                _('Segments'), {
                    'fields': [
                        segment_type.field_name
                        for segment_type in SegmentType.objects.all()
                    ]
                }
            ))

        if request.user.is_superuser:
            fieldsets.append(
                (_('Super admin'), {'fields': (
                    'force_status',
                )})
            )

        return fieldsets

    def stats_data(self, obj):
        template = loader.get_template(
            'admin/activity_stats.html'
        )

        return template.render({'stats': obj.stats})

    stats_data.short_description = _('Statistics')

    def valid(self, obj):
        errors = list(obj.errors)
        required = list(obj.required)
        if not errors and obj.states.initiative_is_approved() and not required:
            return '-'

        for dotted_field in required:
            field = dotted_field.split('.')[0]
            if field == 'answers':
                question = ActivityQuestion.objects.get(pk=dotted_field.split('.')[1])
                errors.append(
                    f'"{question.name}" is required'
                )
            else:
                errors.append(
                    _("{} is required").format(obj._meta.get_field(field).verbose_name.title())
                )

        if not obj.states.initiative_is_approved():
            errors.append(_('The initiative is not approved'))

        template = loader.get_template(
            'admin/validation_steps.html'
        )
        return template.render({'errors': errors})

    valid.short_description = _('Validation')

    def get_urls(self):
        urls = super(ActivityChildAdmin, self).get_urls()

        extra_urls = [
            path(
                '<int:pk>/send-impact-reminder-message',
                self.admin_site.admin_view(self.send_impact_reminder_message),
                name='{}_{}_send_impact_reminder_message'.format(
                    self.model._meta.app_label,
                    self.model._meta.model_name
                ),
            ),
            path(
                '<int:pk>/share_activity',
                self.admin_site.admin_view(self.share_activity),
                name='{}_{}_share_activity'.format(
                    self.model._meta.app_label,
                    self.model._meta.model_name
                ),
            ),
        ]
        return extra_urls + urls

    @confirmation_form(
        ImpactReminderConfirmationForm,
        Activity,
        'admin/activities/send_impact_reminder_message.html'
    )
    def send_impact_reminder_message(self, request, activity):
        if not request.user.has_perm('{}.change_{}'.format(
                self.model._meta.app_label,
                self.model._meta.model_name
        )):
            return HttpResponseForbidden('Not allowed to change user')

        ImpactReminderMessage(activity).compose_and_send()

        message = _('User {name} will receive a message.').format(
            name=activity.owner.full_name)
        self.message_user(request, message)

        return HttpResponseRedirect(reverse('admin:activities_activity_change', args=(activity.id,)))

    send_impact_reminder_message.short_description = _('impact reminder')

    def send_impact_reminder_message_link(self, obj):
        url = reverse(
            'admin:{}_{}_send_impact_reminder_message'.format(
                self.model._meta.app_label,
                self.model._meta.model_name
            ),
            args=(obj.pk,)
        )
        return format_html(
            u"<a href='{}'>{}</a>",
            url, _('Send reminder message')
        )

    send_impact_reminder_message.short_description = _('Impact Reminder')

    def get_form(self, request, obj=None, **kwargs):
        kwargs.update({
            'help_texts': {
                'send_impact_reminder_message_link': _(
                    u"Request the activity manager to fill in the impact of this activity."
                )
            }
        })
        return super(ActivityChildAdmin, self).get_form(request, obj, **kwargs)


@admin.register(Activity)
class ActivityAdmin(
    InvalidObjectIdMixin,
    PolymorphicParentModelAdmin,
    RegionManagerAdminMixin,
    ActivitySegmentAdminMixin,
    StateMachineAdmin
):
    base_model = Activity
    child_models = (
        Funding,
        GrantApplication,
        DateActivity,
        Deed,
        CollectActivity,
        DeadlineActivity,
        PeriodicActivity,
        ScheduleActivity,
        RegisteredDateActivity
    )
    readonly_fields = ['link', 'review_status', 'activity_pub_url', 'origin']
    list_filter = [PolymorphicChildModelFilter, StateMachineFilter, 'highlight', ]

    def lookup_allowed(self, key, value):
        if key in [
            'goals__type__id__exact',
            'office_location__id__exact',
            'office_location__subregion__id__exact',
            'office_location__subregion__region__id__exact',
        ]:
            return True
        return super(ActivityAdmin, self).lookup_allowed(key, value)

    def get_list_filter(self, request):
        settings = InitiativePlatformSettings.load()
        filters = list(self.list_filter)
        from bluebottle.geo.models import Location
        if Location.objects.count():
            filters = filters + [('office_location', admin.RelatedOnlyFieldListFilter)]
            if settings.enable_office_regions and not request.user.subregion_manager.count():
                filters = filters + [
                    'office_location__subregion',
                    'office_location__subregion__region'
                ]

        if settings.team_activities:
            filters = filters + ['team_activity']
        if SitePlatformSettings.load().is_receiving_activities:
            filters = filters + [ActivityPartnerFilter]
        return filters

    list_display = ['__str__', 'created', 'type', 'state_name', 'highlight']

    def location_link(self, obj):
        if not obj.office_location:
            return "-"
        url = reverse('admin:geo_location_change', args=(obj.office_location.id,))
        return format_html('<a href="{}">{}</a>', url, obj.office_location)

    location_link.short_description = _('work location')

    def partner(self, obj):
        if not obj.is_adopted:
            return '-'
        actor = obj.origin.source
        if not actor:
            return '-'
        url = reverse('admin:activity_pub_organization_change', args=(actor.pk,))
        return format_html('<a href="{}">{}</a>', url, actor)

    partner.short_description = _('Partner')

    def get_list_display(self, request):
        fields = list(self.list_display)
        from bluebottle.geo.models import Location
        if Location.objects.count():
            fields = fields + ['office_location']
        if SitePlatformSettings.load().is_receiving_activities:
            fields = fields + ['partner']
        return fields

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if SitePlatformSettings.load().is_receiving_activities:
            qs = qs.select_related('origin')
        return qs

    search_fields = ('title', 'description',
                     'owner__first_name', 'owner__last_name')

    def link(self, obj):
        return format_html(u'<a href="{}" target="_blank">{}</a>', obj.get_absolute_url(), obj.title)

    link.short_description = _("Show on site")

    ordering = ('-created',)

    def type(self, obj):
        if obj.team_activity == 'teams':
            return _('Team activity')
        return obj.get_real_instance_class()._meta.verbose_name


class ActivityInlineChild(StackedPolymorphicInline.Child):
    ordering = ['-created']

    def state_name(self, obj):
        if obj.states.current_state:
            return obj.states.current_state.name

    state_name.short_description = _('status')

    def activity_link(self, obj):
        url = reverse("admin:{}_{}_change".format(
            obj._meta.app_label,
            obj._meta.model_name),
            args=(obj.id,)
        )
        return format_html(u"<a href='{}'>{}</a>", url, obj.title or '-empty-')

    activity_link.short_description = _('Edit')


class ActivityAdminInline(StackedPolymorphicInline):
    model = Activity
    readonly_fields = ['title', 'created', 'owner']
    fields = readonly_fields
    extra = 0
    can_delete = False
    ordering = ['-created']

    class CollectActivityInline(ActivityInlineChild):
        readonly_fields = ['activity_link', 'start', 'end', 'state_name']
        fields = readonly_fields
        model = CollectActivity

    class DeedInline(ActivityInlineChild):
        readonly_fields = ['activity_link', 'start', 'end', 'state_name']
        fields = readonly_fields
        model = Deed

    class FundingInline(ActivityInlineChild):
        readonly_fields = ['activity_link', 'target', 'deadline', 'state_name']
        fields = readonly_fields
        model = Funding

    class DateInline(ActivityInlineChild):
        readonly_fields = ['activity_link', 'start', 'state_name']

        fields = readonly_fields
        model = DateActivity

    class DeadlineInline(ActivityInlineChild):
        readonly_fields = ['activity_link', 'start', 'deadline', 'state_name']
        fields = readonly_fields
        model = DeadlineActivity

    class PeriodicInline(ActivityInlineChild):
        readonly_fields = ["activity_link", "start", "deadline", "state_name"]
        fields = readonly_fields
        model = PeriodicActivity

    class ScheduleInline(ActivityInlineChild):
        readonly_fields = ["activity_link", "start", "deadline", "state_name"]
        fields = readonly_fields
        model = ScheduleActivity

    class RegisteredDateInline(ActivityInlineChild):
        readonly_fields = ["activity_link", "start", "state_name"]
        fields = readonly_fields
        model = RegisteredDateActivity

    child_inlines = (
        FundingInline,
        DeadlineInline,
        PeriodicInline,
        ScheduleInline,
        DateInline,
        DeedInline,
        CollectActivityInline,
        RegisteredDateInline
    )

    pagination_key = 'page'
    template = 'admin/activities_paginated.html'

    per_page = 10

    def get_formset(self, request, obj=None, **kwargs):
        formset_class = super().get_formset(request, obj, **kwargs)

        class PaginationFormSet(PaginationFormSetBase, formset_class):
            pagination_key = self.pagination_key

        PaginationFormSet.request = request
        PaginationFormSet.per_page = self.per_page
        return PaginationFormSet


class BaseContributionInline(admin.TabularInline):
    model = Contribution
    extra = 0
    readonly_fields = ('status_label', 'start',)
    fields = readonly_fields + ('value',)

    def has_change_permission(self, request, obj=None):
        return False

    def status_label(self, obj):
        return not obj.states.current_state.name


@admin.register(ActivityQuestion)
class ActivityQuestionAdmin(TranslatableAdmin, PolymorphicParentModelAdmin):
    base_form = TranslatableModelForm
    base_model = ActivityQuestion
    child_models = (
        TextQuestion,
        ConfirmationQuestion,
        SegmentQuestion,
        FileUploadQuestion
    )
    list_display = ['name', 'question', 'visibility', 'activity_types']


class ActivityQuestionChildAdmin(TranslatableLabelAdminMixin, TranslatableAdmin, PolymorphicChildModelAdmin):
    base_model = ActivityQuestion
    fields = ['name', 'question', 'help_text', 'required', 'visibility', 'activity_types']
    list_fields = ['question', 'help_text']


@admin.register(TextQuestion)
class TextQuestionAdmin(ActivityQuestionChildAdmin):
    model = TextQuestion


@admin.register(ConfirmationQuestion)
class ConfirmationQuestionAdmin(ActivityQuestionChildAdmin):
    model = ConfirmationQuestion
    fields = ActivityQuestionChildAdmin.fields + ['text']


@admin.register(SegmentQuestion)
class SegmentQuestionAdmin(ActivityQuestionChildAdmin):
    model = SegmentQuestion
    fields = ['segment_type'] + ActivityQuestionChildAdmin.fields


@admin.register(FileUploadQuestion)
class FileUploadQuestionAdmin(ActivityQuestionChildAdmin):
    model = FileUploadQuestion
