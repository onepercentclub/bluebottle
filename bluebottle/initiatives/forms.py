from django import forms
from django.utils.translation import gettext_lazy as _


class MigrateToOrganizationForm(forms.Form):
    title = _('Migrate to organisation')
