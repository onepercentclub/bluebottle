from django.core.exceptions import ValidationError
from django import forms

from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.contrib.admin.options import IS_POPUP_VAR
from django.contrib.admin.utils import (
    display_for_field, display_for_value, label_for_field, lookup_field
)
from django.db import transaction
from django.urls import path
from django.http import HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import reverse
from django.utils.translation import gettext_lazy as _


class AdminMergeForm(forms.Form):
    to = forms.ModelChoiceField(label=_("Merge with"), queryset=None)
    title = _("Merge")

    def __init__(self, obj, *args, **kwargs):
        super(AdminMergeForm, self).__init__(*args, **kwargs)
        self.fields['to'].help_text = self.help_text

        self.fields["to"].queryset = self.queryset.exclude(pk=obj.pk)


class AdminMergeMixin:
    merge_list_display = ('__str__',)

    def get_merge_list_display(self, request):
        return self.merge_list_display

    def get_merge_list_headers(self, request):
        return [
            label_for_field(field_name, self.model, model_admin=self)
            for field_name in self.get_merge_list_display(request)
        ]

    def get_merge_list_values(self, request, obj):
        values = []
        for field_name in self.get_merge_list_display(request):
            field, attr, value = lookup_field(field_name, obj, self)
            if field is None:
                boolean = getattr(attr, 'boolean', False)
                values.append(display_for_value(value, self.get_empty_value_display(), boolean))
            else:
                values.append(display_for_field(value, field, self.get_empty_value_display()))
        return values

    def get_merge_default_target(self, request, models):
        """The item that is selected by default on the merge page."""
        return None

    def get_merge_error(self, request, models, target=None):
        """Return a message when the selected items can not be merged (into the target)."""
        return None

    def get_actions(self, request):
        result = super().get_actions(request)

        if self.actions is None or IS_POPUP_VAR in request.GET:
            return result

        for func, name, description in self._filter_actions_by_permissions(
            request, [self.get_action('merge_list')]
        ):
            result[name] = (func, name, description)

        return result

    def get_urls(self):
        urls = super().get_urls()

        extra_urls = [
            path(
                "<int:pk>/merge/",
                self.admin_site.admin_view(self.merge),
                name=f"{self.model._meta.app_label}_{self.model._meta.model_name}_merge",
            ),
            path(
                "<int:pk>/merge-list/",
                self.admin_site.admin_view(self.merge_list),
                name=f"{self.model._meta.app_label}_{self.model._meta.model_name}_merge_list",
            ),
        ]
        return extra_urls + urls

    def merge(self, request, pk, *args, **kwargs):
        change_url = reverse(
            f"admin:{self.model._meta.app_label}_{self.model._meta.model_name}_change",
            args=(pk, ),
        )
        if not (self.has_change_permission(request) and self.has_delete_permission(request)):
            messages.error(request, _('You are not allowed to merge these models.'))

            return HttpResponseRedirect(change_url)

        obj = self.model.objects.get(pk=pk)
        if request.method == "POST":
            form = self.merge_form(data=request.POST, obj=obj)
            if form.is_valid():
                data = form.cleaned_data
                try:
                    obj.merge([data['to']])
                except ValidationError as error:
                    messages.error(request, ' '.join(error.messages))
                else:
                    messages.success(
                        request,
                        _('Succesfully merged {plural_name}').format(plural_name=self.model._meta.verbose_name_plural)
                    )
                    return HttpResponseRedirect(change_url)

        context = {
            "opts": self.model._meta,
            "obj": obj,
            "form": self.merge_form(obj=obj),
        }
        return TemplateResponse(request, "admin/merge.html", context)

    @admin.action(permissions=['change', 'delete'], description=_('Merge selected %(verbose_name_plural)s'))
    def merge_list(self, request, queryset):
        changelist = reverse(f'admin:{self.model._meta.app_label}_{self.model._meta.model_name}_changelist')

        models = list(queryset.order_by('pk'))
        if len(models) < 2:
            messages.warning(
                request,
                _('Select at least 2 {plural_name} to merge.').format(plural_name=self.model._meta.verbose_name_plural)
            )
            return HttpResponseRedirect(changelist)

        error = self.get_merge_error(request, models)
        if not error and request.POST.get('post') == 'yes':
            target = next(
                (model for model in models
                 if str(model.pk) == request.POST.get('target')),
                None
            )
            if target is None:
                messages.error(request, _('Select the item to merge into.'))
                return HttpResponseRedirect(changelist)

            error = self.get_merge_error(request, models, target)
            if not error:
                sources = [model for model in models if model != target]
                with transaction.atomic():
                    names = ', '.join('{} (id {})'.format(source.name, source.pk) for source in sources)
                    self.log_deletions(
                        request, queryset.exclude(pk=target.pk)
                    )
                    self.log_change(request, target, _('Merged {names}').format(names=names))
                    target.merge(sources)

                messages.success(
                    request,
                    _('{count} {plural_name} were merged into {name}.').format(
                        count=len(sources), name=target.name, plural_name=self.model._meta.verbose_name_plural
                    )
                )

                return HttpResponseRedirect(changelist)

        if error:
            messages.error(request, error)

        default_target = self.get_merge_default_target(request, models)
        context = dict(
            self.admin_site.each_context(request),
            title=_('Merge {plural_name}'.format(plural_name=self.model._meta.verbose_name_plural)),
            opts=self.model._meta,
            headers=self.get_merge_list_headers(request),
            rows=[
                {'obj': obj, 'values': self.get_merge_list_values(request, obj)}
                for obj in models
            ],
            default_target=default_target.pk if default_target else None,
            action_checkbox_name=helpers.ACTION_CHECKBOX_NAME,
            action=request.POST.get('action'),
            select_across=request.POST.get('select_across', 0),
        )
        return TemplateResponse(request, 'admin/merge_list.html', context)
