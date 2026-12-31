from adminsortable.admin import NonSortableParentAdmin, SortableTabularInline
from django import forms
from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.contrib.admin.options import IncorrectLookupParameters
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import translation
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from parler.admin import SortedRelatedFieldListFilter, TranslatableAdmin
from polymorphic.admin import PolymorphicInlineSupportMixin

from bluebottle.activities.admin import ActivityAdminInline
from bluebottle.bluebottle_dashboard.decorators import admin_form
from bluebottle.fsm.admin import StateMachineAdmin, StateMachineFilter
from bluebottle.geo.models import Country
from bluebottle.initiatives.forms import MigrateToOrganizationForm
from bluebottle.initiatives.models import (
    ActivitySearchFilter,
    Initiative,
    InitiativePlatformSettings,
    InitiativeSearchFilter,
    Theme, ActivityCardLocationChoices,
)
from bluebottle.initiatives.utils import migrate_initiative_to_organization
from bluebottle.notifications.admin import MessageAdminInline, NotificationAdminMixin
from bluebottle.offices.admin import RegionManagerAdminMixin
from bluebottle.offices.models import OfficeRestrictionChoices
from bluebottle.segments.filters import ActivitySegmentAdminMixin
from bluebottle.translations.admin import TranslatableLabelAdminMixin
from bluebottle.utils.admin import (
    BasePlatformSettingsAdmin,
    TranslatableAdminOrderingMixin,
    export_as_csv_action, admin_info_box,
)


class InitiativeReviewerFilter(admin.SimpleListFilter):
    title = _("Reviewer")
    parameter_name = "reviewer"

    def lookups(self, request, model_admin):
        reviewers = (
            Initiative.objects.filter(reviewer__isnull=False)
            .distinct("reviewer__id", "reviewer__first_name", "reviewer__last_name")
            .values_list("reviewer__id", "reviewer__first_name", "reviewer__last_name")
            .order_by("reviewer__first_name", "reviewer__last_name", "reviewer__id")
        )
        return [("me", _("My initiatives"))] + [
            (r[0], "{} {}".format(r[1], r[2])) for r in reviewers
        ]

    def queryset(self, request, queryset):
        value = self.value()
        if not value:
            return queryset
        if value == "me":
            return queryset.filter(reviewer=request.user)
        try:
            reviewer_id = int(value)
        except (TypeError, ValueError):
            raise IncorrectLookupParameters(
                "Invalid reviewer id: {!r}".format(value)
            )
        return queryset.filter(reviewer__id=reviewer_id)


class InitiativeCountryFilter(admin.SimpleListFilter):
    title = _("Country")
    parameter_name = "country"

    def lookups(self, request, model_admin):
        language = translation.get_language()
        country_ids = (
            Initiative.objects.filter(place__isnull=False)
            .distinct("place__country")
            .values_list("place__country__id", flat=True)
        )
        countries = (
            Country.objects.filter(id__in=country_ids)
            .language(language)
            .order_by("translations__name")
        )
        country_list = sorted(
            set([(c.id, c.name) for c in countries]), key=lambda pair: pair[1]
        )
        return country_list

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(place__country_id=self.value())
        return queryset


class ActivityManagersInline(admin.TabularInline):
    model = Initiative.activity_managers.through
    show_change_link = True
    extra = 0

    def user_link(self, obj, field):
        user = obj.member

        url = reverse(
            "admin:{0}_{1}_change".format(user._meta.app_label, user._meta.model_name),
            args=[obj.id],
        )
        return format_html("<a href='{}'>{}</a>", str(url), getattr(user, field))

    def full_name(self, obj):
        return self.user_link(obj, "full_name")

    def email(self, obj):
        return self.user_link(obj, "email")

    readonly_fields = (
        "full_name",
        "email",
    )
    exclude = ("member",)


class ArchivedFilter(admin.SimpleListFilter):
    title = _('Hide archived activities')
    parameter_name = 'archived'

    def lookups(self, request, model_admin):
        return [
            (True, 'Show archived activities'),
        ]

    def queryset(self, request, queryset):
        if not self.value():
            return queryset.exclude(
                status='archived'
            )
        else:
            return queryset


@admin.register(Initiative)
class InitiativeAdmin(
    PolymorphicInlineSupportMixin,
    NotificationAdminMixin,
    RegionManagerAdminMixin,
    ActivitySegmentAdminMixin,
    StateMachineAdmin,
):
    prepopulated_fields = {"slug": ("title",)}

    raw_id_fields = (
        "owner",
        "reviewer",
        "promoter",
        "organization",
        "organization_contact",
        "place",
        "theme",
    )

    date_hierarchy = "created"
    list_display = ["__str__", "created", "owner", "state_name"]

    list_filter = [
        ArchivedFilter,
        InitiativeReviewerFilter,
        ("categories", SortedRelatedFieldListFilter),
        ("theme", SortedRelatedFieldListFilter),
        StateMachineFilter,
        InitiativeCountryFilter,
    ]

    search_fields = [
        "title",
        "pitch",
        "story",
        "owner__first_name",
        "owner__last_name",
        "owner__email",
    ]

    readonly_fields = [
        "link", "created", "updated", "published", "has_deleted_data", "valid",
        "migrate_to_organization_link", "migrated_to_organization_info",
    ]

    ordering = ("-created",)

    export_to_csv_fields = (
        ("title", "Title"),
        ("status", "Status"),
        ("created", "Created"),
        ("pitch", "Pitch"),
        ("theme", "Theme"),
        ("image", "Image"),
        ("video_url", "Video"),
        ("place", "Place"),
        ("organization", "Organization"),
        ("owner__full_name", "Owner"),
        ("owner__email", "Owner email"),
        ("promoter__full_name", "Promoter"),
        ("promoter__email", "Promoter email"),
        ("reviewer__full_name", "Reviewer"),
        ("reviewer__email", "Reviewer email"),
    )

    actions = [
        export_as_csv_action(fields=export_to_csv_fields),
        'archive',
        'migrate_to_organization',
    ]

    def archive(self, request, queryset):
        for initiative in queryset:
            initiative.states.archive(save=True)

    archive.short_description = _("Archive selected initiatives")

    migrate_template = 'admin/initiatives/migrate_to_organization.html'

    def get_urls(self):
        urls = super().get_urls()
        extra_urls = [
            path(
                '<int:pk>/migrate-to-organization/',
                self.admin_site.admin_view(self.migrate_initiative),
                name='initiatives_initiative_migrate_to_organization',
            ),
        ]
        return extra_urls + urls

    def migrate_to_organization_link(self, obj):
        if not obj or not obj.pk:
            return '-'
        return format_html(
            "<a href='{}'>{}</a>",
            reverse('admin:initiatives_initiative_migrate_to_organization', args=(obj.pk,)),
            _("Migrate to organisation"),
        )

    migrate_to_organization_link.short_description = _("Migrate to organisation")

    def migrated_to_organization_info(self, obj):
        return admin_info_box(
            _(
                "This initiative was migrated to the organisation %(name)s. "
                "Visitors of the initiative page are sent to the organisation page."
            ) % {'name': obj.organization.name if obj.organization else '-'}
        )

    migrated_to_organization_info.short_description = ""

    def migrate_to_organization(self, request, queryset):
        if not self.has_change_permission(request):
            raise PermissionDenied

        form = MigrateToOrganizationForm(
            request.POST if 'confirm' in request.POST else None
        )
        if form.is_valid():
            for initiative in queryset:
                migrate_initiative_to_organization(initiative)

            self.message_user(
                request,
                _('%(count)d initiatives migrated to an organisation.') % {
                    'count': queryset.count()
                },
                level=messages.SUCCESS,
            )
            return None

        context = dict(
            self.admin_site.each_context(request),
            title=MigrateToOrganizationForm.title,
            opts=self.model._meta,
            initiatives=queryset,
            form=form,
            action='migrate_to_organization',
            action_checkbox_name=helpers.ACTION_CHECKBOX_NAME,
        )
        return TemplateResponse(request, self.migrate_template, context)

    migrate_to_organization.short_description = _("Migrate selected initiatives to an organisation")

    @admin_form(
        MigrateToOrganizationForm, Initiative, 'admin/initiatives/migrate_to_organization.html'
    )
    def migrate_initiative(self, request, initiative, form):
        if not self.has_change_permission(request, initiative):
            raise PermissionDenied

        organization = migrate_initiative_to_organization(initiative)
        self.message_user(
            request,
            _('The initiative was migrated to the organisation %(name)s.') % {
                'name': organization.name
            },
            level=messages.SUCCESS,
        )
        return HttpResponseRedirect(
            reverse('admin:initiatives_initiative_change', args=(initiative.pk,))
        )

    def get_fieldsets(self, request, obj=None):
        detail_fields = [
            "title",
            "slug",
            "theme",
            "categories",
            "pitch",
            "story",
            "image",
            "video_url",
        ]
        detail_fields.append("place")

        if InitiativePlatformSettings.load().enable_open_initiatives:
            detail_fields.append("is_open")

        management_fields = [
            "owner",
            "reviewer",
            "activity_managers",
            "promoter",
            "valid",
            "status",
            "states",
            "created",
            "updated",
            "published",
            "has_deleted_data",
        ]
        if obj and obj.migrated_to_organization:
            management_fields.insert(0, "migrated_to_organization_info")

        fieldsets = (
            (
                _("Management"),
                {
                    "fields": tuple(management_fields)
                },
            ),
            (_("Information"), {"fields": detail_fields}),
            (
                _("Organization"),
                {
                    "fields": (
                        "has_organization",
                        "organization",
                        "organization_contact",
                        "migrated_to_organization",
                    ) + (("migrate_to_organization_link",) if obj else ())
                },
            ),
        )
        if request.user.is_superuser:
            fieldsets += ((_("Super admin"), {"fields": ("force_status",)}),)
        return fieldsets

    inlines = [
        ActivityAdminInline,
        MessageAdminInline,
    ]

    def link(self, obj):
        return format_html(
            '<a href="{}" target="_blank">{}</a>', obj.get_absolute_url, obj.title
        )

    link.short_description = _("Show on site")

    def valid(self, obj):
        if not obj or not obj.id:
            return '-'
        errors = list(obj.errors)
        required = list(obj.required)
        if not errors and not required:
            return "-"

        for field in required:
            field = field.split('.')[0]
            errors.append(_("{} is required").format(obj._meta.get_field(field).verbose_name.title()))

        return format_html(
            "<ul class='validation-error-list'>{}</ul>",
            format_html(
                "".join([format_html("<li>{}</li>", value) for value in errors])
            ),
        )

    valid.short_description = _("Steps to complete initiative")
    autocomplete_fields = ["activity_managers"]


class ActivitySearchFilterInline(SortableTabularInline):
    model = ActivitySearchFilter
    extra = 0

    readonly_fields = ("drag",)
    fields = readonly_fields + ("type", "highlight")

    def drag(self, obj):
        return format_html('<div style="font-size: 20px">⠿</div>')


class InitiativeSearchFilterInline(SortableTabularInline):
    model = InitiativeSearchFilter
    extra = 0

    readonly_fields = ("drag",)
    fields = readonly_fields + ("type", "highlight")

    def drag(self, obj):
        return format_html('<div style="font-size: 20px">⠿</div>')


class InitiativePlatformSettingsForm(forms.ModelForm):
    class Meta:
        model = InitiativePlatformSettings
        fields = '__all__'
        widgets = {
            'hour_registration': forms.RadioSelect,
        }

    available_office_restrictions = forms.MultipleChoiceField(
        choices=OfficeRestrictionChoices.choices,
        widget=forms.CheckboxSelectMultiple(),
        label=_('Available work location restrictions')
    )

    card_location_display = forms.ChoiceField(
        choices=ActivityCardLocationChoices.choices,
        widget=forms.RadioSelect,
        label=_('Activity card location'),
    )

    def clean(self):
        cleaned_data = super().clean()

        if (
            'default_office_restriction' in cleaned_data and
            'available_office_restrictions' in cleaned_data and
            cleaned_data['default_office_restriction'] not in cleaned_data['available_office_restrictions']
        ):
            raise ValidationError({
                'default_office_restriction': 'Value not available'
            })

        return cleaned_data


@admin.register(InitiativePlatformSettings)
class InitiativePlatformSettingsAdmin(
    NonSortableParentAdmin, BasePlatformSettingsAdmin
):
    inlines = [ActivitySearchFilterInline, InitiativeSearchFilterInline]
    readonly_fields = ['terms_of_service_help_text']
    form = InitiativePlatformSettingsForm

    def terms_of_service_help_text(self, obj):
        return admin_info_box(_(
            "When writing a custom Terms of Service for email, you can include "
            "placeholder such as {partner_organization}, {contact_email} from the message templates."
        ))

    fieldsets = (
        (
            _("Activity types"),
            {
                "fields": (
                    "activity_types",
                    "team_activities",
                )
            },
        ),
        (
            _("Work locations"),
            {
                "fields": (
                    "enable_office_regions",
                    "enable_office_restrictions",
                    "available_office_restrictions",
                    "default_office_restriction",
                    "allow_disable_office_filter",
                )
            },
        ),
        (
            _("Management"),
            {
                "fields": (
                    "enable_reviewing",
                    "contact_method",
                    "vet_organizations",
                    "allowed_organizations",
                    "enable_impact",
                    "enable_open_initiatives",
                    "enable_participant_exports",
                )
            },
        ),
        (
            _("Options"),
            {
                "fields": (
                    "contact_activity_manager",
                    "enable_matching_emails",
                    "include_full_activities",
                    "restrict_updates",
                    "card_location_display",
                )
            },
        ),
        (
            _("Terms of service"),
            {
                "fields": (
                    "terms_of_service",
                    "mail_terms_of_service",
                    "bcc_terms_of_service",
                    "terms_of_service_mail_text",
                    "terms_of_service_help_text",
                )
            },
        ),
        (
            _("Hour registration"),
            {
                "fields": (
                    "hour_registration",
                    "hour_registration_data",
                )
            },
        ),
    )


@admin.register(Theme)
class ThemeAdmin(TranslatableLabelAdminMixin, TranslatableAdminOrderingMixin, TranslatableAdmin):
    list_display = admin.ModelAdmin.list_display + (
        "slug",
        "disabled",
        "initiative_link",
    )
    readonly_fields = ("initiative_link",)
    fields = ("name", "slug", "description", "disabled") + readonly_fields

    def initiative_link(self, obj):
        url = "{}?theme__id__exact={}".format(
            reverse("admin:initiatives_initiative_changelist"), obj.id
        )
        return format_html(
            "<a href='{}'>{} initiatives</a>".format(url, obj.initiative_set.count())
        )

    initiative_link.short_description = _("Initiatives")
