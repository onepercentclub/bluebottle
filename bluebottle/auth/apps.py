from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _
from two_factor.plugins.phonenumber.validators import validate_international_phonenumber


class AuthConfig(AppConfig):
    name = 'bluebottle.auth'
    label = 'bluebottle_auth'

    def ready(self):
        validate_international_phonenumber.message = _(
            'Please enter a valid phone number, including your country code '
            'starting with +.'
        )
