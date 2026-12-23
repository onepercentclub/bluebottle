import requests
from django import forms
from django.contrib import admin
from django.contrib import messages
from django.contrib.admin.utils import unquote
from django.contrib.admin.widgets import ForeignKeyRawIdWidget
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.loader import render_to_string
from django.urls import path, reverse
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe
from django.utils.text import Truncator
from django.utils.translation import gettext_lazy as _
from polymorphic.admin import (
    PolymorphicChildModelAdmin,
    PolymorphicChildModelFilter,
    PolymorphicParentModelAdmin,
)

from bluebottle.activity_pub.adapters import adapter
from bluebottle.activity_pub.forms import PublishActivitiesForm, AcceptFollowPublishModeForm
from bluebottle.activity_pub.models import (
    Activity,
    ActivityPubModel,
    Actor,
    Event,
    Follow,
    Inbox,
    Outbox,
    Person,
    Place,
    PublicKey,
    Create,
    Organization,
    Following,
    Follower, GoodDeed, CrowdFunding, CollectCampaign, DoGoodEvent, GrantApplication,
    Recipient, SubEvent, PublishedActivity, ReceivedActivity, Accept, PublishModeChoices, AdoptionTypeChoices, Cancel,
    Finish, Join, Leave, Update, Start, Team, Service, HandprintOrganization, OrganizationLink, Handprint,
)
from bluebottle.activity_pub.serializers.json_ld import OrganizationSerializer
from bluebottle.activity_pub.tasks import publish_activity
from bluebottle.activity_pub.utils import get_platform_actor
from bluebottle.bluebottle_dashboard.decorators import admin_form
from bluebottle.initiatives.models import InitiativePlatformSettings
from bluebottle.members.models import Member
from bluebottle.utils.admin import admin_info_box
from bluebottle.webfinger.client import client


@admin.register(ActivityPubModel)
class ActivityPubModelAdmin(PolymorphicParentModelAdmin):
    base_model = ActivityPubModel
    list_filter = [PolymorphicChildModelFilter]
    child_models = (
        Person,
        Activity,
        Outbox,
        Inbox,
        Actor,
        Follow,
        PublicKey,
        Create,
        Accept,
        Event,
        Organization,
        GoodDeed,
        CrowdFunding,
        GrantApplication,
        CollectCampaign,
        DoGoodEvent,
        Place,
        Cancel,
        Finish,
        Join,
        Leave,
        Update,
        Start,
        Team,
        Service,
        HandprintOrganization,
        OrganizationLink,
        Handprint,
    )

    def type(self, obj):
        return obj.get_real_instance_class().__name__ if obj.get_real_instance_class() else '-'

    list_display = ("id", "type", "iri")
    readonly_fields = ('iri', 'actor', 'pub_url')


class RecipientInline(admin.TabularInline):
    model = Recipient
    verbose_name = _("Recipient")
    verbose_name_plural = _("Recipients")
    readonly_fields = ('actor', 'send', 'republish_button')
    fields = ('actor', 'send', 'republish_button')

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request, obj=None):
        return False

    def republish_button(self, obj):
        if obj.send:
            return "-"
        if not obj.id:
            return "-"
        url = reverse(
            'admin:activity_pub_activity_republish_recipient',
            args=[obj.activity_id, obj.id]
        )
        return format_html(
            '<a class="button" href="{}">{}</a>',
            url,
            _('Republish')
        )
    republish_button.short_description = _("Actions")


class ActivityPubModelChildAdmin(PolymorphicChildModelAdmin):
    base_model = ActivityPubModel
    readonly_fields = ["pub_url", ]


@admin.register(Inbox)
class InboxAdmin(ActivityPubModelChildAdmin):
    pass


@admin.register(Outbox)
class OutboxAdmin(ActivityPubModelChildAdmin):
    pass


@admin.register(Person)
class PersonAdmin(ActivityPubModelChildAdmin):
    list_display = ('id', 'inbox', 'outbox')
    readonly_fields = ('origin', 'adopted', 'inbox', 'outbox', 'public_key', 'iri', 'pub_url')

    def save_formset(self, request, form, formset, change):
        if formset.model == Follow:
            for form in formset.forms:
                if form.cleaned_data and not form.cleaned_data.get("DELETE", False):
                    url = form.cleaned_data.get("iri")
                    actor = form.instance.actor
                    if url:
                        try:
                            target_actor = adapter.sync(url, serializer=OrganizationSerializer)
                            Follow.objects.create(actor=actor, object=target_actor)
                            try:
                                self.message_user(
                                    request,
                                    f"Successfully created and published Follow relationship to {url}",
                                )
                            except Exception as e:
                                self.message_user(
                                    request,
                                    f"Follow created but publishing failed: {str(e)}",
                                    level="warning",
                                )
                        except Exception as e:
                            self.message_user(
                                request,
                                f"Error processing Follow form: {str(e)}",
                                level="error",
                            )
        else:
            super().save_formset(request, form, formset, change)


@admin.register(Organization)
class OrganizationAdmin(ActivityPubModelChildAdmin):
    list_display = ('id', 'inbox', 'outbox')
    readonly_fields = ('organization', 'inbox', 'outbox', 'public_key', 'iri', 'pub_url')

    def save_formset(self, request, form, formset, change):
        if formset.model == Follow:
            for form in formset.forms:
                if form.cleaned_data and not form.cleaned_data.get("DELETE", False):
                    url = form.cleaned_data.get("iri")
                    Follow.follow(url)
        else:
            super().save_formset(request, form, formset, change)


@admin.register(Service)
class ServiceAdmin(ActivityPubModelChildAdmin):
    list_display = ('name', 'iri')
    readonly_fields = ('name', 'summary', 'preferred_username', 'inbox', 'outbox', 'public_key', 'iri', 'pub_url')
    fields = readonly_fields

    def has_add_permission(self, request, obj=None):
        return False


def render_handprints(handprint_organization):
    handprints = handprint_organization.handprints.non_polymorphic().order_by('-year', '-verified_at')
    if not handprints:
        return '-'

    rows = format_html_join(
        '',
        '<tr><td>{}</td><td>{}</td><td>{} {}</td><td>{}</td></tr>',
        (
            (
                handprint.year, handprint.name, handprint.currency or '',
                handprint.total_impact if handprint.total_impact is not None else '-',
                handprint.verified_at or '-',
            )
            for handprint in handprints
        )
    )
    return format_html(
        '<table><thead><tr><th>{}</th><th>{}</th><th>{}</th><th>{}</th></tr></thead><tbody>{}</tbody></table>',
        _('Year'), _('Name'), _('Total impact'), _('Verified at'), rows,
    )


@admin.register(HandprintOrganization)
class HandprintOrganizationAdmin(ActivityPubModelChildAdmin):
    list_display = ('name', 'url')
    readonly_fields = ('name', 'summary', 'url', 'iri', 'handprints')
    fields = readonly_fields

    def has_add_permission(self, request, obj=None):
        return False

    def handprints(self, obj):
        return render_handprints(obj)

    handprints.short_description = _('Received Handprints')


@admin.register(Handprint)
class HandprintAdmin(ActivityPubModelChildAdmin):
    list_display = ('name', 'year', 'handprint_organization', 'total_impact', 'verified_at')
    readonly_fields = (
        'handprint_organization', 'name', 'year', 'verified_at', 'currency', 'total_impact', 'sdg_impact', 'iri',
    )
    fields = readonly_fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.action(description=_('Accept selected Social Handprint links'))
def accept_organization_links(modeladmin, request, queryset):
    modeladmin.decide(request, queryset, 'accept')


@admin.action(description=_('Reject selected Social Handprint links'))
def reject_organization_links(modeladmin, request, queryset):
    modeladmin.decide(request, queryset, 'reject')


@admin.register(OrganizationLink)
class OrganizationLinkAdmin(ActivityPubModelChildAdmin):
    list_display = ('handprint_organization', 'organization', 'status', 'requested_by', 'created')
    list_filter = ('status', )
    readonly_fields = (
        'organization', 'handprint_organization_name', 'handprint_organization_summary',
        'handprint_organization_url', 'requested_by', 'requester', 'status', 'created', 'updated',
        'decision_buttons', 'handprints', 'iri',
    )
    fields = readonly_fields
    actions = [accept_organization_links, reject_organization_links]

    def has_add_permission(self, request, obj=None):
        return False

    def handprint_organization_name(self, obj):
        return obj.handprint_organization.name

    handprint_organization_name.short_description = _('Social Handprint organization')

    def handprint_organization_summary(self, obj):
        return obj.handprint_organization.summary

    handprint_organization_summary.short_description = _('Description')

    def handprint_organization_url(self, obj):
        url = obj.handprint_organization.url
        if url:
            return format_html('<a href="{}" target="_blank" rel="noopener">{}</a>', url, url)
        return '-'

    handprint_organization_url.short_description = _('Website')

    def handprints(self, obj):
        return render_handprints(obj.handprint_organization)

    handprints.short_description = _('Received Handprints')

    def decision_buttons(self, obj):
        if not obj or not obj.pk or not obj.is_pending:
            return '-'

        return format_html(
            '<a class="button" href="{}">{}</a> <a class="button" href="{}">{}</a>',
            reverse('admin:activity_pub_organizationlink_accept', args=[obj.pk]),
            _('Accept'),
            reverse('admin:activity_pub_organizationlink_reject', args=[obj.pk]),
            _('Reject'),
        )

    decision_buttons.short_description = _('Decision')

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                '<path:object_id>/accept/',
                self.admin_site.admin_view(self.accept_link),
                name='activity_pub_organizationlink_accept',
            ),
            path(
                '<path:object_id>/reject/',
                self.admin_site.admin_view(self.reject_link),
                name='activity_pub_organizationlink_reject',
            ),
        ]
        return custom_urls + urls

    def accept_link(self, request, object_id):
        return self.decide_one(request, object_id, 'accept')

    def reject_link(self, request, object_id):
        return self.decide_one(request, object_id, 'reject')

    def decide_one(self, request, object_id, decision):
        link = get_object_or_404(OrganizationLink, pk=unquote(object_id))
        self.decide(request, [link], decision)
        return HttpResponseRedirect(
            reverse('admin:activity_pub_organizationlink_change', args=[link.pk])
        )

    def decide(self, request, links, decision):
        if not self.has_change_permission(request):
            raise PermissionDenied

        decided = 0
        for link in links:
            if link.is_pending:
                getattr(link, decision)()
                decided += 1

        if decision == 'accept':
            message = _('{count} Social Handprint link(s) accepted.')
        else:
            message = _('{count} Social Handprint link(s) rejected.')
        self.message_user(request, message.format(count=decided), level=messages.SUCCESS)

        skipped = len(links) - decided
        if skipped:
            self.message_user(
                request,
                _('{count} link(s) skipped because they are no longer pending.').format(count=skipped),
                level=messages.WARNING,
            )


@admin.register(Activity)
class ActivityAdmin(ActivityPubModelChildAdmin):
    list_display = ('id', 'inbox', 'outbox')
    inlines = [RecipientInline]

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                "<path:object_id>/recipient/<path:recipient_id>/republish/",
                self.admin_site.admin_view(self.republish_recipient),
                name="activity_pub_activity_republish_recipient",
            ),
        ]
        return custom_urls + urls

    def republish_recipient(self, request, object_id, recipient_id):
        from bluebottle.activity_pub.models import Recipient

        activity = get_object_or_404(Activity, pk=unquote(object_id))
        recipient = get_object_or_404(Recipient, pk=unquote(recipient_id), activity=activity)

        if not request.user.has_perm("activity_pub.change_activity"):
            raise PermissionDenied

        try:
            from bluebottle.activity_pub.adapters import publish_to_recipient
            tenant = connection.tenant
            publish_to_recipient.delay_on_commit(recipient, tenant)
            self.message_user(
                request,
                _('Republish task queued for recipient {actor}.').format(actor=recipient.actor),
                level="success",
            )
        except Exception as e:
            self.message_user(
                request,
                _('Error queuing republish: {error}').format(error=str(e)),
                level="error",
            )

        return HttpResponseRedirect(
            reverse("admin:activity_pub_activity_change", args=[activity.pk])
        )


@admin.register(Actor)
class ActorAdmin(ActivityPubModelChildAdmin):
    list_display = ('id', 'inbox', 'outbox')


@admin.register(Follow)
class FollowAdmin(ActivityAdmin):
    list_display = ('actor', "object")
    readonly_fields = ("actor", "object", "iri", "pub_url")
    inlines = [RecipientInline]

    def change_view(self, request, object_id, form_url='', extra_context=None):
        # Generic /follow/ is slow and wrong for Connect UIs. Send consumers /
        # suppliers to their proxy admins. Only when this is the Follow admin
        # itself — subclasses (Follower/Following) must not redirect.
        if self.model is Follow and object_id:
            platform_actor = get_platform_actor()
            follow = (
                Follow.objects.filter(pk=unquote(object_id))
                .only('id', 'actor_id', 'object_id')
                .first()
            )
            if follow and platform_actor:
                if follow.object_id == platform_actor.id:
                    return HttpResponseRedirect(
                        reverse('admin:activity_pub_follower_change', args=[follow.pk])
                    )
                if follow.actor_id == platform_actor.id:
                    return HttpResponseRedirect(
                        reverse('admin:activity_pub_following_change', args=[follow.pk])
                    )
        return super().change_view(request, object_id, form_url, extra_context)


@admin.register(PublicKey)
class PublicKeyAdmin(ActivityPubModelChildAdmin):
    list_display = ("id", 'inbox', 'outbox')


@admin.register(Create)
class CreateAdmin(ActivityPubModelChildAdmin):
    list_display = ("id", "actor", "object")
    readonly_fields = ('iri', 'actor', 'object', 'pub_url')
    inlines = [RecipientInline]


@admin.register(Accept)
class AcceptAdmin(ActivityAdmin):
    list_display = ("id", "actor", "object")
    readonly_fields = ('iri', 'actor', 'object', 'pub_url')
    inlines = [RecipientInline]


@admin.register(Cancel)
class CancelAdmin(ActivityAdmin):
    list_display = ("id", "actor", "object")
    readonly_fields = ('iri', 'actor', 'object', 'pub_url')


@admin.register(Finish)
class FinishAdmin(ActivityAdmin):
    list_display = ("id", "actor", "object")
    readonly_fields = ('iri', 'actor', 'object', 'pub_url')


@admin.register(Team)
class TeamAdmin(ActivityAdmin):
    list_display = ("id", "actor",)
    readonly_fields = ('iri', 'actor', 'pub_url')
    inlines = []


@admin.register(Update)
class UpdateAdmin(ActivityAdmin):
    list_display = ("id", "actor", "object")
    readonly_fields = ('iri', 'actor', 'object', 'pub_url')
    inlines = [RecipientInline]


@admin.register(Start)
class StartAdmin(ActivityAdmin):
    list_display = ("id", "actor", "object")
    readonly_fields = ('iri', 'actor', 'object', 'pub_url')
    inlines = [RecipientInline]


@admin.register(Join)
class JoinAdmin(ActivityAdmin):
    list_display = ("id", "actor", "object", )
    readonly_fields = (
        'iri', 'actor', 'object', 'pub_url',
    )
    inlines = [RecipientInline]


@admin.register(Leave)
class LeaveAdmin(ActivityAdmin):
    list_display = ("id", "actor", "object", )
    readonly_fields = ('iri', 'actor', 'object', 'pub_url', )
    inlines = [RecipientInline]


class AdoptedFilter(admin.SimpleListFilter):
    title = _('Adoption Status')
    parameter_name = 'adopted'

    def lookups(self, request, model_admin):
        return (
            ('yes', _('Adopted')),
            ('no', _('Not Adopted')),
        )

    def queryset(self, request, queryset):
        if self.value() == 'yes':
            return queryset.filter(adopted__isnull=False)
        elif self.value() == 'no':
            return queryset.filter(adopted__isnull=True)


class SourceFilter(admin.SimpleListFilter):
    title = _('Partner')
    parameter_name = 'partner'

    def lookups(self, request, model_admin):
        options = Following.objects.filter(
            object__organization__isnull=False
        ).values_list('object__organization__id', 'object__organization__name')
        return options

    def queryset(self, request, queryset):
        if self.value():
            queryset = queryset.filter(create__actor=self.value())
        return queryset


class EnabledActivityTypesFormMixin:
    """Only offer activity types for automatic adoption that are enabled on this platform."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        enabled_activity_types = InitiativePlatformSettings.load().activity_types
        field = self.fields['automatic_adoption_activity_types']
        field.choices = [
            (value, label) for value, label in field.choices
            if value in enabled_activity_types
        ]


class FollowingAddForm(EnabledActivityTypesFormMixin, forms.ModelForm):
    platform_url = forms.URLField(
        label=_("Partner URL"),
        help_text=_("This is the website address of the partner you want to follow."),
    )
    default_owner = forms.ModelChoiceField(
        Member.objects.all(),
        widget=ForeignKeyRawIdWidget(Following._meta.get_field("default_owner").remote_field, admin.site),
        help_text=_("This person will be the activity manager of the activities that are adopted."),
        required=False
    )
    adoption_type = forms.ChoiceField(
        label=_("Adoption type"),
        widget=forms.RadioSelect(),
        choices=AdoptionTypeChoices.choices,
        initial=AdoptionTypeChoices.clone,
        required=True,
        help_text=_('Select how a received activity should be adopted.')
    )

    class Meta:
        model = Following
        fields = ['default_owner', 'automatic_adoption_activity_types', 'adoption_type', 'platform_url']
        widgets = {
            'default_owner': admin.widgets.ForeignKeyRawIdWidget(
                Following._meta.get_field('default_owner').remote_field,
                admin.site
            ),
        }

    def __init__(self, *args, **kwargs):
        # Always create a new instance when adding
        if 'instance' not in kwargs:
            kwargs['instance'] = Following()

        super().__init__(*args, **kwargs)

    def clean(self):
        result = super().clean()
        if 'platform_url' in self.cleaned_data:
            try:
                url = client.get(self.cleaned_data['platform_url'])
                if self.Meta.model.objects.filter(
                    object__iri=url, actor=get_platform_actor()
                ).exists():
                    raise ValidationError({
                        'platform_url': _(
                            "Supplier already exists for {}"
                        ).format(self.cleaned_data['platform_url'])
                    })
            except requests.exceptions.HTTPError:
                raise ValidationError({
                    'platform_url': _(
                        "Could not determine platform information needed for subscribing. "
                        "Are you sure the url is correct?",
                    )
                })
            try:
                self.cleaned_data['object'] = adapter.discover(
                    self.cleaned_data['platform_url']
                )
            except requests.exceptions.HTTPError:
                raise ValidationError({
                    'platform_url': _(
                        "Could not determine platform information needed for subscribing. "
                        "Are you sure the url is correct?",
                    )
                })
            except Exception as error:
                raise ValidationError({
                    'platform_url': _("Error creating Follow relationship: %s") % str(error)
                })

        if (
            result.get('automatic_adoption_activity_types') and
            result['adoption_type'] in ('template', 'sync', ) and
            not result['default_owner']
        ):
            raise ValidationError({
                'default_owner': _(
                    'If automatic adoption is enabled, default owner is required. Without a default owner, '
                    'it is impossible to create the activities'
                )
            })

        return result


class FollowingAdminForm(EnabledActivityTypesFormMixin, forms.ModelForm):
    adoption_type = forms.ChoiceField(
        label=_("Adoption type"),
        widget=forms.RadioSelect(),
        choices=AdoptionTypeChoices.choices,
        initial=AdoptionTypeChoices.clone,
        required=True,
        help_text=_('Select how a received activity should be adopted.')
    )
    default_owner = forms.ModelChoiceField(
        Member.objects.all(),
        widget=ForeignKeyRawIdWidget(Following._meta.get_field("default_owner").remote_field, admin.site),
        help_text=_("This person will be the activity manager of the activities that are adopted."),
        required=False
    )

    def clean(self):
        result = super().clean()

        if (
            result.get('automatic_adoption_activity_types') and
            result['adoption_type'] in ('template', 'sync', ) and
            not result['default_owner']
        ):
            raise ValidationError({
                'default_owner': _(
                    'If automatic adoption is enabled, default owner is required. Without a default owner, '
                    'it is impossible to create the activities'
                )
            })

        return result

    class Meta:
        model = Following
        fields = ['default_owner', 'automatic_adoption_activity_types', 'adoption_type']


@admin.register(Following)
class FollowingAdmin(FollowAdmin):
    model = Following
    list_display = ("object", "accepted", "shared_activities", "adopted_activities", "show_adoption_type")
    raw_id_fields = ('default_owner',)

    readonly_fields = ('object', 'accepted', "shared_activities", "adopted_activities")

    def shared_activities(self, obj):
        return obj.shared_activities.count()

    def adopted_activities(self, obj):
        return obj.adopted_activities.count()

    def show_adoption_type(self, obj):
        return obj.short_adoption_type

    show_adoption_type.short_description = _("Adoption type")

    adopted_activities.short_description = _("Adopted activities")

    def accepted(self, obj):
        """Check if this follow request has been accepted"""
        from bluebottle.activity_pub.models import Accept
        return Accept.objects.filter(object=obj).exists()

    accepted.boolean = True
    accepted.short_description = _("Accepted")

    def get_readonly_fields(self, request, obj=None):
        readonly = ['object', 'accepted', 'iri', 'actor']
        if obj and self.accepted(obj):
            # Do not let user change the adoption type after the follow request was accepted.
            # This makes things very complicated
            readonly.append('adoption_type')

        return readonly

    def get_fieldsets(self, request, obj=None):
        if not obj:
            return (
                (None, {
                    'fields': (
                        'platform_url', 'automatic_adoption_activity_types', 'adoption_type',
                        'default_owner'
                    ),
                }),
            )
        else:
            return (
                (None, {
                    'fields': (
                        'object', 'accepted', 'automatic_adoption_activity_types',
                        'adoption_type', 'default_owner'
                    )
                }),
            )

    def has_change_permission(self, request, obj=None):
        return True

    def get_queryset(self, request):
        # non_polymorphic keeps Following proxies so Jet sibling links use
        # /following/… instead of the generic /follow/ change view.
        qs = Following.objects.non_polymorphic()
        platform_actor = get_platform_actor()
        if platform_actor:
            # Show Follow records where the platform is the actor (following others)
            return qs.filter(actor=platform_actor)
        return qs.none()  # No platform actor configured

    def get_object(self, request, object_id, from_field=None):
        obj = super().get_object(request, object_id, from_field)
        if obj is not None and type(obj) is not Following:
            obj.__class__ = Following
        return obj

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        # Jet sibling URLs use type(original); keep the Following proxy.
        original = context.get('original')
        if original is not None and type(original) is not Following:
            original.__class__ = Following
            context['original'] = original
        return super().render_change_form(
            request, context, add=add, change=change, form_url=form_url, obj=obj
        )

    def get_form(self, request, obj=None, **kwargs):
        """Use custom form for adding new Following objects"""
        if obj is None:
            return FollowingAddForm
        return FollowingAdminForm

    def save_model(self, request, obj, form, change):
        if not change:
            platform_url = form.cleaned_data['platform_url']
            try:
                obj.follow(platform_url)

                self.message_user(
                    request,
                    _(
                        "Follow request sent to %s. "
                        "Your platforms will be connected when the request is accepted."
                    ) % platform_url,
                    level="success"
                )
            except requests.exceptions.HTTPError:
                self.message_user(
                    request,
                    _(
                        "Could not determine platform information needed for subscribing. "
                        "Are you sure the url is correct?"
                    ),
                    level="error"
                )
            except Exception as error:
                self.message_user(
                    request,
                    _("Error creating Follow relationship: %s") % str(error),
                    level="error"
                )

        super().save_model(request, obj, form, change)

    def response_add(self, request, obj, post_url_continue=None):
        """Redirect to the changelist after adding"""
        if hasattr(self, '_created_follow_obj'):
            # Successfully created via adapter.follow()
            delattr(self, '_created_follow_obj')  # Clean up
            return HttpResponseRedirect(reverse('admin:activity_pub_following_changelist'))
        return super().response_add(request, obj, post_url_continue)


class FollowerAdminForm(forms.ModelForm):
    publish_mode = forms.ChoiceField(
        label=_("Publish mode"),
        widget=forms.RadioSelect(),
        choices=PublishModeChoices.choices,
        initial=PublishModeChoices.manual,
        required=True,
        help_text=_('Select how you want to share activities.')
    )

    class Meta:
        model = Follower
        fields = ('publish_mode',)


@admin.register(Follower)
class FollowerAdmin(FollowAdmin):
    list_display = ("platform", "accepted", "shared_activities", "adopted_activities", "show_adoption_type")
    actions = ['accept_follow_requests']
    readonly_fields = (
        'platform', 'accepted', "shared_activities", "adopted_activities",
        "publish_activities_button", "show_adoption_type"
    )
    fields = ("platform", "show_adoption_type",)
    form = FollowerAdminForm
    inlines = []

    def show_adoption_type(self, obj):
        return obj.short_adoption_type

    show_adoption_type.short_description = _("Adoption type")

    def shared_activities(self, obj):
        return obj.shared_activities.count()

    def adopted_activities(self, obj):
        return obj.adopted_activities.count()

    adopted_activities.short_description = _("Adopted activities")

    def platform(self, obj):
        return obj.actor

    platform.short_description = _("Partner")

    def get_queryset(self, request):
        # non_polymorphic keeps Follower proxies so Jet sibling links use
        # /follower/… instead of the generic /follow/ change view.
        qs = Follower.objects.non_polymorphic()
        platform_actor = get_platform_actor()
        if platform_actor:
            return qs.filter(object=platform_actor)
        return qs.none()

    def get_object(self, request, object_id, from_field=None):
        obj = super().get_object(request, object_id, from_field)
        if obj is not None and type(obj) is not Follower:
            obj.__class__ = Follower
        return obj

    def render_change_form(self, request, context, add=False, change=False, form_url='', obj=None):
        # Jet sibling URLs use type(original); keep the Follower proxy so links
        # stay on /follower/… instead of the slow generic /follow/ admin.
        original = context.get('original')
        if original is not None and type(original) is not Follower:
            original.__class__ = Follower
            context['original'] = original
        return super().render_change_form(
            request, context, add=add, change=change, form_url=form_url, obj=obj
        )

    def accepted(self, obj):
        """Check if this follow request has been accepted"""
        from bluebottle.activity_pub.models import Accept
        return Accept.objects.filter(object=obj).exists()

    accepted.boolean = True
    accepted.short_description = _("Accepted")

    def get_fields(self, request, obj=None):
        fields = super().get_fields(request, obj)
        if obj and self.accepted(obj):
            fields += (
                "shared_activities",
                "publish_mode",
                "accepted",
                "publish_activities_button",
            )
        return fields

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                "<path:pk>/accept/",
                self.admin_site.admin_view(self.accept_follow_request),
                name="activity_pub_follower_accept",
            ),
            path(
                "<path:pk>/publish-open-activities/",
                self.admin_site.admin_view(self.publish_open_activities),
                name="activity_pub_publish_open_activities",
            ),
            path(
                "<path:pk>/publish-succeeded-activities/",
                self.admin_site.admin_view(self.publish_succeeeded_activities),
                name="activity_pub_publish_succeeded_activities",
            ),
        ]
        return custom_urls + urls

    @admin_form(AcceptFollowPublishModeForm, Follow, 'admin/activity_pub/follow/accept_publish_mode.html')
    def accept_follow_request(self, request, follow, form):
        from bluebottle.activity_pub.models import Accept

        platform_actor = get_platform_actor()

        if not platform_actor:
            self.message_user(request, "No platform actor configured", level="error")
            return HttpResponseRedirect(
                reverse("admin:activity_pub_follower_change", args=[follow.pk])
            )

        # Persist chosen publish mode before accepting
        publish_mode = form.cleaned_data.get('publish_mode')
        if publish_mode and follow.publish_mode != publish_mode:
            follow.publish_mode = publish_mode
            follow.save(update_fields=['publish_mode'])

        # Check if already accepted
        if Accept.objects.filter(object=follow).exists():
            self.message_user(
                request,
                f"Follow request from {follow.actor} has already been accepted",
                level="info"
            )
        else:
            # Create Accept object
            Accept.objects.create(
                actor=platform_actor,
                object=follow
            )
            self.message_user(
                request,
                f"Successfully accepted follow request from {follow.actor}",
                level="success"
            )

        return HttpResponseRedirect(reverse('admin:activity_pub_follower_change', args=(follow.id,)))

    @admin_form(PublishActivitiesForm, Follow, 'admin/activity_pub/follow/publish_succeeded_activities.html')
    def publish_succeeeded_activities(self, request, follow, form):
        unpublished = follow.unpublished_succeeded_activities.all()
        for activity in unpublished:
            publish_activity.delay_on_commit(follow.actor, activity, connection.tenant)

        self.message_user(
            request,
            _(
                "Publishing {count} activities. "
                "This may take a few minutes. You can refresh this page to see the progress.",
            ).format(count=len(unpublished)),
            level="success"
        )

        return HttpResponseRedirect(reverse('admin:activity_pub_follower_change', args=(follow.id,)))

    @admin_form(PublishActivitiesForm, Follow, 'admin/activity_pub/follow/publish_open_activities.html')
    def publish_open_activities(self, request, follow, form):
        unpublished = follow.unpublished_open_activities.all()
        for activity in unpublished:
            publish_activity.delay_on_commit(follow.actor, activity, connection.tenant)

        self.message_user(
            request,
            _(
                "Publishing {count} activities. "
                "This may take a few minutes. You can refresh this page to see the progress.",
            ).format(count=len(unpublished)),
            level="success"
        )

        return HttpResponseRedirect(reverse('admin:activity_pub_follower_change', args=(follow.id,)))

    def change_view(self, request, object_id, form_url='', extra_context=None):
        """Override change view to add accept button context"""
        extra_context = extra_context or {}

        if object_id:
            from bluebottle.activity_pub.models import Accept, Follow
            follow = get_object_or_404(Follow, pk=unquote(object_id))
            extra_context['is_accepted'] = Accept.objects.filter(object=follow).exists()
            extra_context['accept_url'] = reverse('admin:activity_pub_follower_accept', args=[object_id])

        return super().change_view(request, object_id, form_url, extra_context)

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        # Allow viewing but not actual changing
        return True

    def has_delete_permission(self, request, obj=None):
        return True

    def accept_follow_requests(self, request, queryset):
        """Accept selected follow requests"""
        from bluebottle.activity_pub.models import Accept

        platform_actor = get_platform_actor()
        if not platform_actor:
            self.message_user(request, "No platform actor configured", level="error")
            return

        accepted_count = 0
        already_accepted_count = 0

        for follow in queryset:
            # Check if already accepted
            if Accept.objects.filter(object=follow).exists():
                already_accepted_count += 1
                continue

            # Create Accept object
            Accept.objects.create(
                actor=platform_actor,
                object=follow
            )
            accepted_count += 1

        if accepted_count > 0:
            self.message_user(
                request,
                f"Successfully accepted {accepted_count} follow request(s)",
                level="success"
            )

        if already_accepted_count > 0:
            self.message_user(
                request,
                f"{already_accepted_count} follow request(s) were already accepted",
                level="info"
            )

    accept_follow_requests.short_description = "Accept selected follow requests"

    def publish_activities_button(self, obj):
        publish_open_url = reverse('admin:activity_pub_publish_open_activities', args=(obj.id,))
        publish_succeeded_url = reverse('admin:activity_pub_publish_succeeded_activities', args=(obj.id,))

        return mark_safe(
            render_to_string(
                'admin/activity_pub/follower/publish_activities_button.html',
                {
                    'publish_open_url': publish_open_url,
                    'publish_succeeded_url': publish_succeeded_url,
                    'open_count': len(obj.unpublished_open_activities),
                    'succeeded_count': len(obj.unpublished_succeeded_activities),
                },
            )
        )

    publish_activities_button.short_description = _("Publish activities")


@admin.register(Place)
class PlaceAdmin(ActivityPubModelChildAdmin):
    list_display = (
        "name",
        "latitude",
        "longitude"
    )
    search_fields = ['name', ]
    readonly_fields = ("pub_url",)

    fieldsets = (
        (None, {
            'fields': ('name', 'pub_url')
        }),
        (_('Coordinates'), {
            'fields': ('latitude', 'longitude')
        }),
    )


class PlaceInline(admin.StackedInline):
    model = Place
    extra = 0
    max_num = 1
    verbose_name = _("Location")
    verbose_name_plural = _("Locations")
    fields = (
        'name',
        'street_address',
        'postal_code',
        'locality',
        'region',
        'country',
        'country_code',
        'latitude',
        'longitude'
    )


class EventAdminMixin:
    list_display = (
        "name",
        "source",
        "adopted",
        "linked"
    )
    readonly_fields = (
        "name",
        "display_description",
        "display_image",
        "video_url",
        "source",
    )
    fields = readonly_fields
    list_filter = [AdoptedFilter, SourceFilter]

    def adopted(self, obj):
        return obj.adopted

    adopted.boolean = True
    adopted.short_description = _("Adopted")

    def linked(self, obj):
        return obj.linked

    linked.boolean = True
    linked.short_description = _("Linked")

    inlines = []

    def source(self, obj):
        return obj.source
    source.short_description = _("Partner")

    def change_view(self, request, object_id, form_url="", extra_context=None):
        event = get_object_or_404(Event, pk=unquote(object_id))
        extra_context = extra_context or {}
        source = event.source
        follow = event.source.follow if event.source else None
        extra_context["source"] = source
        extra_context["follow"] = follow
        extra_context["automatic_adoption_activity_types"] = (
            follow.automatic_adoption_activity_types if follow else None
        )
        extra_context["adoption_type"] = follow.adoption_type if follow else None
        extra_context["adoption_mode"] = follow.publish_mode if follow else None
        return super().change_view(request, object_id, form_url, extra_context)

    def display_description(self, obj):
        return format_html(
            '<div style="display: table-cell; border-left:1px solid #aaa; padding: 0 12px">' + obj.summary + "</div>"
        )

    display_description.short_description = _("Description")

    def display_image(self, obj):
        return format_html(
            '<img src="{}" style="max-height: 300px; max-width: 600px;" />', obj.image.url
        )

    display_image.short_description = _("Image")

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            path(
                "<path:object_id>/clone/",
                self.admin_site.admin_view(self.clone_event),
                name="activity_pub_event_clone",
            ),
            path(
                "<path:object_id>/adopt/",
                self.admin_site.admin_view(self.adopt_event),
                name="activity_pub_event_adopt",
            ),
            path(
                "<path:object_id>/link/",
                self.admin_site.admin_view(self.link_event),
                name="activity_pub_event_link",
            ),
        ]
        return custom_urls + urls

    def clone_event(self, request, object_id):
        """Create a new activity from the event as a template (clone)."""
        if not request.user.has_perm("deeds.add_activity"):
            raise PermissionDenied

        event = get_object_or_404(Event, pk=unquote(object_id))

        if event.adopted_activity:
            self.message_user(
                request,
                "This activity has already been cloned.",
                level="warning",
            )
            return HttpResponseRedirect(
                reverse("admin:activity_pub_event_change", args=[event.pk])
            )

        try:
            activity = adapter.adopt(event, owner=request.user)

            self.message_user(
                request,
                f'Successfully created Activity "{activity.title}" from Event.',
                level="success",
            )
            return HttpResponseRedirect(
                reverse("admin:activities_activity_change", args=[activity.pk])
            )

        except Exception as e:
            self.message_user(request, f"Error creating activity: {str(e)}", level="error")
            return HttpResponseRedirect(
                reverse("admin:activity_pub_event_change", args=[event.pk])
            )

    def adopt_event(self, request, object_id):
        if not request.user.has_perm("deeds.add_activity"):
            raise PermissionDenied

        event = get_object_or_404(Event, pk=unquote(object_id))

        if event.adopted_activity:
            self.message_user(
                request,
                "This event has already been adopted.",
                level="warning",
            )
            return HttpResponseRedirect(
                reverse("admin:activity_pub_event_change", args=[event.pk])
            )

        try:
            activity = adapter.adopt(event, owner=request.user)
            self.message_user(
                request,
                f'Successfully adopted activity "{event.name}".',
                level="success",
            )
            return HttpResponseRedirect(
                reverse("admin:activities_activity_change", args=[activity.pk])
            )

        except Exception as e:
            self.message_user(request, f"Error adopting event: {str(e)}", level="error")
            return HttpResponseRedirect(
                reverse("admin:activity_pub_event_change", args=[event.pk])
            )

    def link_event(self, request, object_id):
        if not request.user.has_perm("deeds.add_activity"):
            raise PermissionDenied

        event = get_object_or_404(Event, pk=unquote(object_id))

        if event.link:
            self.message_user(
                request,
                "This activity has already been linked.",
                level="warning",
            )
            return HttpResponseRedirect(
                reverse("admin:activity_pub_event_change", args=[event.pk])
            )

        try:
            activity = adapter.link(event)

            self.message_user(
                request,
                f'Successfully created Activity "{activity.title}" from Event.',
                level="success",
            )
            return HttpResponseRedirect(
                reverse("admin:activity_links_linkedactivity_change", args=[activity.pk])
            )

        except Exception as e:
            self.message_user(request, f"Error creating linked activity: {str(e)}", level="error")

            return HttpResponseRedirect(
                reverse("admin:activity_pub_event_change", args=[event.pk])
            )


@admin.register(Event)
class EventPolymorphicAdmin(EventAdminMixin, PolymorphicParentModelAdmin):
    base_model = Event
    child_models = (
        GoodDeed,
        CrowdFunding,
        GrantApplication,
        CollectCampaign,
        DoGoodEvent,
        SubEvent
    )
    list_filter = [AdoptedFilter, SourceFilter, PolymorphicChildModelFilter]

    def type(self, obj):
        return obj.get_real_instance_class()._meta.verbose_name if obj.get_real_instance_class() else '-'

    def has_add_permission(self, request, obj=None):
        return False

    list_display = ("name", "type", "source", "adopted")

    def name_link(self, obj):
        """Generate the name as a link to the polymorphic child admin."""
        real_instance = obj.get_real_instance()
        model_name = real_instance._meta.model_name
        app_label = real_instance._meta.app_label
        change_url = reverse(f'admin:{app_label}_{model_name}_change', args=[obj.pk])
        name = Truncator(obj.name or '').chars(50)
        return format_html('<a href="{}" title="{}">{}</a>', change_url, obj.name or '', name)

    name_link.short_description = _("Activity title")
    name_link.admin_order_field = "name"  # Allow sorting by name


@admin.register(PublishedActivity)
class PublishedActivityAdmin(EventPolymorphicAdmin):
    model = PublishedActivity
    list_display = ("name_link", "type", "shared", "adopted_count")
    list_display_links = ("name_link",)

    def shared(self, obj):
        publish = Create.objects.filter(object=obj).first()
        return publish.recipients.filter(send=True).count()

    def adopted_count(self, obj):
        return Accept.objects.filter(object=obj).count()

    adopted_count.short_description = _("Adopted")

    def get_queryset(self, request):
        return Event.objects.filter(iri__isnull=True)


@admin.action(description="Adopt selected activities")
def adopt_events(modeladmin, request, events):
    for event in events:
        follow = event.source.follow
        if follow.adoption_type == 'link':
            adapter.link(event)
        if event.source.follow.adoption_type == 'link':
            event.link(owner=request.user)

        elif follow.adoption_type == 'clone':
            adapter.clone(event, request)
        elif follow.adoption_type == 'sync':
            adapter.adopt(event, owner=request.user)
    modeladmin.message_user(
        request,
        _('{amount} activities have been adopted.').format(amount=len(events)),
        messages.SUCCESS,
    )


@admin.register(ReceivedActivity)
class ReceivedActivityAdmin(EventPolymorphicAdmin):
    model = ReceivedActivity
    list_display = ("name_link", "type", "source", "is_adopted", 'adoption_type')
    list_display_links = ("name_link",)
    actions = [adopt_events]

    def source(self, obj):
        return obj.source
    source.short_description = _('Partner')

    def is_adopted(self, obj):
        return bool(obj.adopted_activity)

    is_adopted.boolean = True
    is_adopted.short_description = _('Adopted')

    def get_queryset(self, request):
        return Event.objects.filter(iri__isnull=False)


class EventChildAdmin(EventAdminMixin, ActivityPubModelChildAdmin):
    change_form_template = 'admin/activity_pub/event/change_form.html'
    base_model = Event
    fields = EventAdminMixin.fields

    readonly_fields = ('adopt_info',) + EventAdminMixin.readonly_fields

    def get_fields(self, request, obj=None):
        fields = super().get_fields(request, obj)
        if obj and obj.is_local:
            fields = fields[1:]

        return fields

    def adopt_info(self, obj):
        adoption_type = obj.source.follow.adoption_type

        if adoption_type == 'sync':
            message = _(
                'Adopting creates a draft. '
                'Fill in the fields that are specific to your platform and publish it. '
                'The other fields are managed by the organisation, and contributions are shared with them.'
            )
        elif adoption_type == 'link':
            message = _(
                'Linking shows this activity on your platform straight away. '
                'People contribute on the organisation’s platform.'
            )
        else:
            message = _(
                'Adopting creates a draft copy that you can fully edit and publish. '
                'It’s not connected to the original, so changes and contributions aren’t synced.'
            )

        return admin_info_box(message)


@admin.register(GoodDeed)
class GoodDeedAdmin(EventChildAdmin):
    base_model = Event
    model = GoodDeed
    readonly_fields = EventChildAdmin.readonly_fields + (
        'start_time',
        'end_time',
    )
    fields = readonly_fields


@admin.register(CrowdFunding)
class CrowdFundingAdmin(EventChildAdmin):
    base_model = Event
    model = CrowdFunding
    readonly_fields = EventChildAdmin.readonly_fields + (
        'end_time',
        'target',
        'donated',
        'location'
    )
    fields = readonly_fields


@admin.register(GrantApplication)
class GrantApplicationAdmin(EventChildAdmin):
    base_model = Event
    model = GrantApplication
    readonly_fields = EventChildAdmin.readonly_fields + (
        'start_time',
        'end_time',
        'target',
        'location'
    )
    fields = readonly_fields


@admin.register(CollectCampaign)
class CollectCampaignAdmin(EventChildAdmin):
    base_model = Event
    model = CollectCampaign
    readonly_fields = EventChildAdmin.readonly_fields + (
        'start_time',
        'end_time',
        'location',
        'collect_type',
        'target',
        'donated',
    )
    fields = readonly_fields


class SubEventInline(admin.TabularInline):
    model = SubEvent
    fk_name = 'parent'
    verbose_name_plural = _('Slots')

    def has_change_permission(self, request, obj=None):
        return False

    def has_add_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    readonly_fields = [
        'start_time',
        'end_time',
        'capacity',
        'display_location'
    ]

    fields = readonly_fields

    extra = 0

    def display_location(self, obj):
        if obj.location:
            return obj.location.name or obj.location.address
    display_location.short_description = _('Location')


@admin.register(DoGoodEvent)
class DoGoodEventAdmin(EventChildAdmin):
    base_model = Event
    model = DoGoodEvent

    inlines = [SubEventInline] + EventChildAdmin.inlines

    def get_inline_instances(self, request, obj=None):
        inlines = super(DoGoodEventAdmin, self).get_inline_instances(request, obj)
        if obj.sub_event.count():
            return inlines
        else:
            return []

    readonly_fields = EventChildAdmin.readonly_fields + (
        'start_time',
        'end_time',
        'duration',
        'application_deadline',
        'event_attendance_mode',
        'capacity',
    )
    fields = readonly_fields


@admin.register(SubEvent)
class SubEventAdmin(EventChildAdmin):
    base_model = Event
    model = SubEvent
    readonly_fields = ('start_time', 'end_time', 'capacity', )
    fields = readonly_fields
