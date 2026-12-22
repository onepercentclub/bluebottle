from builtins import str

from django import forms
from django.core.exceptions import PermissionDenied
from django.contrib import admin, messages
from django.db import models
from django.db.models import Q
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.loader import render_to_string
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext
from parler.admin import TranslatableAdmin
from parler.forms import TranslatableModelForm

from bluebottle.activities.models import Activity
from bluebottle.activity_pub.adapters import adapter
from bluebottle.activity_pub.forms import AcceptFollowPublishModeForm
from bluebottle.activity_pub.admin import FollowingAddForm
from bluebottle.activity_links.models import LinkedActivity
from bluebottle.activity_pub.models import Accept, Event, Follow
from bluebottle.bluebottle_dashboard.admin import AdminMergeMixin, AdminMergeForm
from bluebottle.cms.models import SitePlatformSettings
from bluebottle.cms.utils.color_contrast import render_solid_preview
from bluebottle.initiatives.models import Initiative
from bluebottle.organizations.models import (
    Organization, OrganizationContact, OrganizationMember
)
from bluebottle.translations.admin import TranslatableLabelAdminMixin
from bluebottle.utils.admin import export_as_csv_action
from bluebottle.utils.widgets import SecureAdminURLFieldWidget


class OrganizationInitiativeInline(admin.TabularInline):
    model = Initiative
    readonly_fields = ('initiative_url', 'owner', 'status')
    fields = ('initiative_url', 'owner', 'status')
    extra = 0

    def initiative_url(self, obj):
        url = reverse('admin:{0}_{1}_change'.format(obj._meta.app_label,
                                                    obj._meta.model_name),
                      args=[obj.id])
        return format_html(u"<a href='{}'>{}</a>", str(url), obj.title)

    def has_delete_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request, obj=None):
        return False


class OrganizationActivityInline(admin.TabularInline):
    model = Activity
    readonly_fields = ('activity_url', 'owner', 'status')
    fields = ('activity_url', 'owner', 'status')
    extra = 0
    fk_name = 'organization'

    def activity_url(self, obj):
        url = reverse(
            'admin:{0}_{1}_change'.format(
                obj._meta.app_label,
                obj._meta.model_name
            ),
            args=[obj.id]
        )
        return format_html(u"<a href='{}'>{}</a>", str(url), obj.title)

    def has_delete_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request, obj=None):
        return False


class OrganizationLinkedActivityInline(admin.TabularInline):
    model = LinkedActivity
    verbose_name_plural = _('Linked activities')
    readonly_fields = ('activity_url', 'activity_type', 'status')
    fields = ('activity_url', 'activity_type', 'status')
    fk_name = 'host_organization'
    extra = 0

    def activity_url(self, obj):
        model = obj.get_real_instance_class()
        url = reverse(
            'admin:{0}_{1}_change'.format(model._meta.app_label, model._meta.model_name),
            args=[obj.id]
        )
        return format_html(u"<a href='{}'>{}</a>", str(url), obj.title)

    activity_url.short_description = _('Title')

    def activity_type(self, obj):
        return obj.get_real_instance_class().activity_type

    activity_type.short_description = _('Type')

    def has_delete_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request, obj=None):
        return False


class OrganizationMemberInline(admin.TabularInline):
    model = OrganizationMember
    fields = ('member', 'role', 'created')
    readonly_fields = ('created',)
    raw_id_fields = ('member',)
    extra = 0


@admin.register(OrganizationContact)
class OrganizationContactAdmin(admin.ModelAdmin):
    inlines = (OrganizationInitiativeInline,)
    fields = ('name', 'email', 'phone',)
    list_display = ('name', 'email', 'phone',)

    export_fields = [
        ('name', 'name'),
        ('email', 'email'),
        ('phone', 'Phone Number'),
    ]

    actions = (export_as_csv_action(fields=export_fields),)


class ArchivedListFilter(admin.SimpleListFilter):
    title = _('Archived')
    parameter_name = 'archived'

    def lookups(self, request, model_admin):
        return (
            ('0', _('No')),
            ('1', _('Yes')),
            ('all', _('All')),
        )

    def queryset(self, request, queryset):
        value = self.value()
        if value in (None, '0'):
            return queryset.filter(archived=False)
        if value == '1':
            return queryset.filter(archived=True)
        return queryset

    def choices(self, changelist):
        value = self.value() or '0'
        for lookup, title in self.lookup_choices:
            yield {
                'selected': value == lookup,
                'query_string': changelist.get_query_string({self.parameter_name: lookup}),
                'display': title,
            }


class OrganizationForm(TranslatableModelForm):
    website = forms.CharField(required=True)

    class Meta:
        model = Organization
        fields = '__all__'


class OrganizationMergeForm(AdminMergeForm):
    help_text = _("Choose location to merge with")
    queryset = Organization.objects.all()


@admin.register(Organization)
class OrganizationAdmin(
    AdminMergeMixin,
    TranslatableLabelAdminMixin,
    TranslatableAdmin,
):
    inlines = (
        OrganizationMemberInline,
        OrganizationInitiativeInline,
        OrganizationActivityInline,
        OrganizationLinkedActivityInline,
    )
    form = OrganizationForm
    ordering = ('name',)
    view_on_site = True
    readonly_fields = (
        'color_contrast_panel',
        'connect_local_actor', 'connect_supplier', 'connect_consumer',
        'connect_shared_activities', 'connect_adopted_activities',
        'connect_partner_activities', 'follows', 'following'
    )

    connect_fields = (
        'connect_local_actor', 'connect_supplier', 'connect_consumer',
        'connect_shared_activities', 'connect_adopted_activities',
        'connect_partner_activities',
    )

    class Media:
        css = {
            'all': ('admin/css/platform_color_contrast.css',)
        }
        js = ('admin/js/color_contrast_base.js', 'admin/js/solid_color_contrast.js')

    list_display = ('name', 'activities_count', 'archived', 'verified', 'created')
    list_filter = (
        ArchivedListFilter,
        ('initiatives__theme', admin.RelatedOnlyFieldListFilter),
        ('initiatives__location', admin.RelatedOnlyFieldListFilter),
    )
    fieldsets = (
        (None, {
            'fields': (
                'name', 'website', 'slogan', 'story', 'verified', 'archived',
                'logo', 'image', 'color', 'color_contrast_panel',
            ),
        }),
        (_('GoodUp Connect'), {
            'fields': ('follows', 'following', ),
        }),
    )

    def get_fieldsets(self, request, obj=None):
        main, connect = super().get_fieldsets(request, obj)
        if not obj:
            # Follows need a saved organisation
            return [main]
        if self.get_connect_actor(obj) or SitePlatformSettings.load().is_sharing_activities:
            title, options = connect
            connect = (title, {**options, 'fields': self.connect_fields + options['fields']})
        return [main, connect]

    search_fields = ('name',)
    export_fields = [
        ('name', 'name'),
        ('website', 'website'),
        ('created', 'created'),
    ]

    formfield_overrides = {
        models.URLField: {'widget': SecureAdminURLFieldWidget()},
    }

    merge_form = OrganizationMergeForm
    merge_list_display = (
        'name', 'website', 'activities_count', 'connect_supplier', 'connect_consumer'
    )

    def activities_count(self, obj):
        if obj and obj.id:
            return obj.activities.count() + obj.linked_activities.count()
        return '-'

    activities_count.short_description = _('Activities')

    def color_contrast_panel(self, obj):
        return render_solid_preview(
            'id_color',
            _('How this colour will look on the organisation page'),
        )

    color_contrast_panel.short_description = _('Colour preview')

    def get_connect_actor(self, obj):
        # A local organisation is published as an actor, a partner is adopted from one
        return getattr(obj, 'activity_pub_model', None) or getattr(obj, 'origin', None)

    def connection_status(self, follows):
        follow = follows.first()
        if not follow:
            return _('No')
        if Accept.objects.filter(object=follow).exists():
            return _('Yes')
        return _('Yes, waiting for acceptance')

    def connect_local_actor(self, obj):
        actor = self.get_connect_actor(obj)
        if actor and actor.is_local:
            return _('Yes')
        return _('No')

    connect_local_actor.short_description = _('Local actor')

    def connect_supplier(self, obj):
        actor = self.get_connect_actor(obj)
        if not actor or actor.is_local:
            return _('No')
        return self.connection_status(Follow.objects.filter(object=actor))

    connect_supplier.short_description = _('Connected supplier')

    def connect_consumer(self, obj):
        actor = self.get_connect_actor(obj)
        if not actor or actor.is_local:
            return _('No')
        return self.connection_status(Follow.objects.filter(actor=actor))

    connect_consumer.short_description = _('Connected consumer')

    def connect_shared_activities(self, obj):
        actor = self.get_connect_actor(obj)
        if not actor:
            return 0
        return Event.objects.filter(create__actor=actor).distinct().count()

    connect_shared_activities.short_description = _('Activities shared via GoodUp Connect')

    def connect_adopted_activities(self, obj):
        return obj.hosted_activities.count() + obj.linked_activities.count()

    connect_adopted_activities.short_description = _('Adopted activities')

    def connect_partner_activities(self, obj):
        actor = self.get_connect_actor(obj)
        if not actor:
            return 0
        return Event.objects.filter(organization=actor).count()

    connect_partner_activities.short_description = _('Partner organisation of shared activities')

    def follows(self, obj):
        ap_organization = getattr(obj, 'activity_pub_model', None) if obj.pk else None
        follows = []

        if ap_organization:
            queryset = Follow.objects.filter(
                Q(actor=ap_organization)
            ).select_related('actor')

            for follow in queryset:
                follows.append({
                    'url': reverse('admin:activity_pub_follower_change', args=(follow.pk,)),
                    'object': follow.object,
                    'accepted': Accept.objects.filter(object=follow).exists(),
                })

        follow_url = reverse('admin:organizations_organization_follow', args=(obj.pk,)) if obj.pk else None

        return mark_safe(render_to_string(
            'admin/organizations/organization/follows.html',
            {'follows': follows, 'follow_url': follow_url},
        ))

    follows.short_description = _('Following')

    def following(self, obj):
        ap_organization = getattr(obj, 'activity_pub_model', None) if obj.pk else None
        follows = []

        if ap_organization:
            queryset = Follow.objects.filter(object=ap_organization).select_related('actor')

            for follow in queryset:
                accepted = Accept.objects.filter(object=follow).exists()
                follows.append({
                    'url': reverse('admin:activity_pub_follow_change', args=(follow.pk,)),
                    'actor': follow.actor,
                    'accepted': accepted,
                    'accept_url': None if accepted else reverse(
                        'admin:organizations_organization_accept_follow', args=(obj.pk, follow.pk)
                    ),
                })

        return mark_safe(render_to_string(
            'admin/organizations/organization/following.html',
            {'follows': follows},
        ))

    following.short_description = _('Followers')

    def get_urls(self):
        return [
            path(
                '<path:pk>/follow/',
                self.admin_site.admin_view(self.follow_view),
                name='organizations_organization_follow',
            ),
            path(
                '<int:pk>/followers/<int:follow_pk>/accept/',
                self.admin_site.admin_view(self.accept_follow_view),
                name='organizations_organization_accept_follow',
            ),
        ] + super().get_urls()

    def follow_view(self, request, pk):
        if not request.user.has_perm('activity_pub.add_following'):
            raise PermissionDenied

        organization = get_object_or_404(Organization, pk=pk)
        change_url = reverse('admin:organizations_organization_change', args=(organization.pk,))

        if request.method == 'POST':
            actor = adapter.sync(organization)
            form = FollowingAddForm(request.POST, actor=actor)
            if form.is_valid():
                following = form.save(commit=False)
                following.save()

                self.message_user(
                    request,
                    _(
                        'Follow request sent to %s. '
                        'Your platforms will be connected when the request is accepted.'
                    ) % form.cleaned_data['platform_url'],
                    level='success',
                )
                return HttpResponseRedirect(
                    reverse('admin:organizations_organization_change', args=(pk,))
                )
        else:
            form = FollowingAddForm()

        context = dict(
            self.admin_site.each_context(request),
            title=_('Follow organisation'),
            opts=self.model._meta,
            obj=organization,
            form=form,
            media=self.media + form.media,
            change_url=change_url,
        )
        return TemplateResponse(
            request, 'admin/organizations/organization/follow.html', context
        )

    def accept_follow_view(self, request, pk, follow_pk):
        if not request.user.has_perm('activity_pub.change_follower'):
            raise PermissionDenied

        organization = get_object_or_404(Organization, pk=pk)
        ap_organization = getattr(organization, 'activity_pub_model', None)
        follow = get_object_or_404(Follow, pk=follow_pk, object=ap_organization)
        change_url = reverse('admin:organizations_organization_change', args=(organization.pk,))

        if Accept.objects.filter(object=follow).exists():
            self.message_user(
                request,
                _('Follow request from %s has already been accepted') % follow.actor,
                level='info',
            )
            return HttpResponseRedirect(change_url)

        if request.method == 'POST':
            form = AcceptFollowPublishModeForm(request.POST, obj=follow)
            if form.is_valid():
                follow.publish_mode = form.cleaned_data['publish_mode']
                follow.save(update_fields=['publish_mode'])

                Accept.objects.create(actor=ap_organization, object=follow)

                self.message_user(
                    request,
                    _('Accepted follow request from %s') % follow.actor,
                    level='success',
                )
                return HttpResponseRedirect(change_url)
        else:
            form = AcceptFollowPublishModeForm(obj=follow)

        context = dict(
            self.admin_site.each_context(request),
            title=form.title,
            opts=self.model._meta,
            obj=organization,
            follow=follow,
            form=form,
            change_url=change_url,
        )
        return TemplateResponse(
            request, 'admin/organizations/organization/accept_follow.html', context
        )

    def has_delete_permission(self, request, obj=None):
        settings = SitePlatformSettings.load()
        if obj and obj == settings.organization:
            return False
        return True

    def get_inline_instances(self, request, obj=None):
        """ Override get_inline_instances so that add form do not show inlines """
        if not obj:
            return []
        return super(OrganizationAdmin, self).get_inline_instances(request, obj)

    actions = (
        export_as_csv_action(fields=export_fields),
        'archive_organizations',
    )

    @admin.action(description=_('Archive selected organizations'))
    def archive_organizations(self, request, queryset):
        count = 0
        for organization in queryset.filter(archived=False):
            organization.archived = True
            organization.save(update_fields=['archived'])
            count += 1
        self.message_user(
            request,
            ngettext(
                '%(count)d organization archived.',
                '%(count)d organizations archived.',
                count
            ) % {'count': count},
            messages.SUCCESS
        )
