from __future__ import absolute_import

import uuid

from builtins import object
from datetime import timedelta, datetime

from dateutil.relativedelta import relativedelta
from django.conf import settings
from django.contrib.auth.models import Group
from django.core.exceptions import ObjectDoesNotExist
from django.core.validators import validate_email
from django.db import models, connection
from django.db.models import Sum, CharField
from django.utils.timezone import now
from django.utils.translation import gettext_lazy as _
from django_better_admin_arrayfield.models.fields import ArrayField
from future.utils import python_2_unicode_compatible
from django.urls import reverse

from parler.models import TranslatableModel, TranslatedFields
from polymorphic.models import PolymorphicModel

from bluebottle.bb_accounts.models import BlueBottleBaseUser
from bluebottle.files.fields import ImageField
from bluebottle.geo.models import Place, Location
from bluebottle.utils.fields import CheckboxField
from bluebottle.utils.managers import TranslatablePolymorphicManager
from bluebottle.utils.models import BasePlatformSettings
from bluebottle.utils.validators import FileMimetypeValidator, validate_file_infection
from ..offices.models import OfficeSubRegion
from ..segments.models import SegmentType, Segment

from bluebottle.fsm.triggers import TriggerMixin
from onelogin.saml2 import idp_metadata_parser
from cryptography import x509

metadata_parser = idp_metadata_parser.OneLogin_Saml2_IdPMetadataParser()


def default_support_groups():
    return ['Engineering Team', 'Support']


class MemberPlatformSettings(BasePlatformSettings):
    DISPLAY_MEMBER_OPTIONS = (
        ('full_name', _('Full name')),
        ('first_name', _('First name (members)')),
        ('first_name_strict', _('First name (also activity managers)')),
    )

    REQUIRED_QUESTIONS_OPTIONS = (
        ('login', _('After log in')),
        ('contribution', _('When making a contribution')),
    )

    closed = CheckboxField(
        _('Platform access'), default=False,
        inline_label=_('Require log in before accessing the platform'),
        help_text=_('Only logged-in users can view the platform.')
    )
    create_initiatives = models.BooleanField(
        _('create initiatives'), default=True, help_text=_('Members can create initiatives')
    )
    do_good_hours = models.PositiveIntegerField(
        _('Impact hours'),
        null=True, blank=True,
        help_text=_("Leave empty if this feature won't be used.")
    )
    fiscal_month_offset = models.IntegerField(
        _('Fiscal year offset'),
        help_text=_(
            'Set how many months earlier your fiscal year starts compared to January. '
            'For example, if your fiscal year starts in September (which is 4 months before '
            'January), enter 4. This also affects how impact metrics are displayed on the homepage.'
        ),
        default=0)

    reminder_q1 = models.BooleanField(
        _('Reminder Q1'),
        default=False,
    )
    reminder_q2 = models.BooleanField(
        _('Reminder Q2'),
        default=False,
    )
    reminder_q3 = models.BooleanField(
        _('Reminder Q3'),
        default=False,
    )
    reminder_q4 = models.BooleanField(
        _('Reminder Q4'),
        default=False,
    )

    support_groups = ArrayField(
        models.CharField(),
        verbose_name=_('Support login groups'),
        default=default_support_groups,
        help_text=_('Groups that can login in using support accounts'),
    )

    session_only = models.BooleanField(
        _('session only'),
        default=False,
        help_text=_('Limit user session to browser session')
    )

    explicit_terms = models.BooleanField(
        _('Explicit terms'),
        default=False,
        help_text=_('Users have to explicitly accept terms when logging in')
    )

    required_questions_location = models.CharField(
        _('required questions location'),
        choices=REQUIRED_QUESTIONS_OPTIONS,
        max_length=12,
        default='login',
        help_text=_(
            'When should the user be asked to complete their required profile fields?'
        )
    )

    consent_link = models.CharField(
        _('consent link'),
        default='"https://goodup.com/cookie-policy"',
        help_text=_('Link more information about the platforms cookie policy'),
        max_length=255
    )

    disable_cookie_consent = models.BooleanField(
        _('disable cookie consent'),
        default=False,
        help_text=_(
            'Handle cookie consent externally (e.g. Cookiebot) - (Required when GTM is added.)'
        )
    )

    gtm_code = models.CharField(
        _('gtm code'),
        help_text=_('Adding the GTM script to your platform allows you to manage and deploy third-party tools.'),
        max_length=255,
        blank=True
    )

    background = models.ImageField(
        _('Sign up image'),
        help_text=_('This image will be displayed on the sign up and log in pages.'),
        null=True, blank=True, upload_to='site_content/',
        validators=[
            FileMimetypeValidator(
                allowed_mimetypes=settings.IMAGE_ALLOWED_MIME_TYPES,
            ),
            validate_file_infection
        ]
    )

    translate_user_content = models.BooleanField(
        _("Translate user content into each visitor's chosen language."),
        help_text=_(
            'Visitors see translated content by default and can switch back to the original. '
            'Content is translated by DeepL.'
        ),
        default=False
    )

    enable_gender = models.BooleanField(
        _('enable gender'),
        default=False,
        help_text=_('Show gender question in profile form')
    )

    enable_birthdate = models.BooleanField(
        _('enable birthday'),
        default=False,
        help_text=_('Show birthdate question in profile form')
    )

    enable_address = models.BooleanField(
        _('email address'),
        default=False,
        help_text=_('Show address question in profile form')
    )

    create_segments = models.BooleanField(
        _('create segments'),
        default=False,
        help_text=_(
            "Create new segments when a user logs in. "
            "Leave unchecked if only priorly specified ones should be used."
        ),
    )
    create_locations = models.BooleanField(
        _('create locations'),
        default=False,
        help_text=_(
            "Create new work locations when a user logs in. "
            "Leave unchecked if only priorly specified ones should be used."
        ),
    )

    require_office = models.BooleanField(
        _('Work location'),
        default=False,
        help_text=_('Require members to enter their work location.')
    )
    require_address = models.BooleanField(
        _('Address'),
        default=False,
        help_text=_('Require members to enter their address.')
    )
    require_phone_number = models.BooleanField(
        _('Phone number'),
        default=False,
        help_text=_('Require members to enter their phone number.')
    )
    require_birthdate = models.BooleanField(
        _('Birthdate'),
        default=False,
        help_text=_('Require members to enter their date of birth.')
    )

    verify_office = models.BooleanField(
        _('Verify SSO data work location'),
        default=False,
        help_text=_('Require members to verify their work location once if it is filled via SSO.')
    )

    display_member_names = models.CharField(
        _('Display member names'),
        choices=DISPLAY_MEMBER_OPTIONS,
        max_length=50,
        default='full_name',
        help_text=_(
            'How names of members will be displayed for visitors and other members.'
            'If first name is selected, then the names of initiators and activity manager '
            'will remain displayed in full and Activity managers and initiators will see '
            'the full names of their participants. And staff members will see all names in full.'
        )
    )

    hide_names_in_reporting = models.BooleanField(
        _('Anonymise reporting'),
        default=False,
        help_text=_('Anonymise member data in the reporting dashboards.')
    )

    retention_anonymize = models.PositiveIntegerField(
        _('Anonymise'),
        default=None,
        null=True,
        blank=True,
        help_text=_(
            'Set the number of months after which user data will be anonymised. '
            'Leave the field empty or with ‘0’ if you do not wish to anonymise user data.'
        )

    )

    retention_delete = models.PositiveIntegerField(
        _('Delete'),
        default=None,
        null=True,
        blank=True,
        help_text=_(
            'Set the number of months after which user data will be deleted. '
            'Leave the field empty or with ‘0’ if you do not wish to delete user data.'
        )

    )

    @property
    def fiscal_year_start(self):
        offset = self.fiscal_month_offset
        month_start = (datetime(now().year, 1, 1) + relativedelta(months=offset)).month
        fiscal_year = (now() + relativedelta(months=offset)).replace(
            month=month_start, day=1, hour=0, minute=0, second=0
        )
        if now().month < month_start:
            return fiscal_year - relativedelta(years=1)
        return fiscal_year

    @property
    def fiscal_year_end(self):
        return self.fiscal_year_start + relativedelta(years=1) - timedelta(seconds=1)

    def fiscal_year(self):
        offset = self.fiscal_month_offset
        if (now().month - offset) < 0:
            return (now() - relativedelta(months=offset)).year + 1
        return (now() - relativedelta(months=offset)).year

    class Meta(object):
        verbose_name_plural = _('member platform settings')
        verbose_name = _('member platform settings')


@python_2_unicode_compatible
class Member(TriggerMixin, BlueBottleBaseUser):
    verified = models.BooleanField(default=False, blank=True, help_text=_('Was verified for voting by recaptcha.'))
    accepted = models.BooleanField(
        _('Accepted'),
        default=True,
        help_text=_('Was approved by platform manager.')
    )
    subscribed = models.BooleanField(
        _('Matching'),
        default=False,
        help_text=_("Monthly overview of activities that match this person's profile")
    )
    receive_reminder_emails = models.BooleanField(
        _('Receive reminder emails'),
        default=True,
        help_text=_("User receives emails reminding them about their do good hours")
    )

    remote_id = models.CharField(_('remote_id'),
                                 max_length=75,
                                 blank=True,
                                 null=True)
    last_logout = models.DateTimeField(_('Last Logout'), blank=True, null=True)

    scim_external_id = models.CharField(
        _('external SCIM id'),
        max_length=75,
        blank=True,
        null=True
    )

    place = models.ForeignKey(Place, null=True, blank=True, on_delete=models.SET_NULL)

    subregion_manager = models.ManyToManyField(
        OfficeSubRegion,
        verbose_name=_("Work location groups managed"),
        help_text=_(
            "Filter this user's view to one or more location groups. Leave empty to show data from all locations."
        ),
        blank=True,
    )

    office_manager = models.ManyToManyField(
        Location,
        verbose_name=_("Work locations managed"),
        help_text=_(
            "Filter this user's view to specific work locations. Leave empty to show data from all locations."
        ),
        blank=True,
    )

    segment_manager = models.ManyToManyField(
        Segment,
        verbose_name=_("Segments managed"),
        help_text=_(
            "Select one or more segments to filter on. "
            "The user will only get updates for activities with the selected segments."
        ),
        blank=True,
    )

    matching_options_set = models.DateTimeField(
        null=True, blank=True, help_text=_('When the user updated their matching preferences.')
    )

    segments = models.ManyToManyField(
        'segments.segment',
        verbose_name=_('Segment'),
        related_name='users',
        blank=True,
        through='members.UserSegment'
    )

    avatar = ImageField(blank=True, null=True)

    terms_accepted = models.BooleanField(
        _('Terms accepted'),
        default=False,
        help_text=_('User has explicitly accepted the terms')
    )

    @classmethod
    def create_by_email(cls, email, **kwargs):
        validate_email(email)
        name, _domain = email.split('@')
        names = name.split('.')
        first_name = names.pop(0)
        last_name = ' '.join(names) or ''
        user = cls.objects.create(
            email=email,
            username=email,
            first_name=first_name,
            last_name=last_name,
            is_active=False,
        )
        return user

    def __init__(self, *args, **kwargs):
        super(Member, self).__init__(*args, **kwargs)

        try:
            self._previous_last_seen = self.last_seen
        except ObjectDoesNotExist:
            self._previous_last_seen = None

    class Analytics(object):
        type = 'member'
        tags = {}
        fields = {
            'user_id': 'id'
        }

        @staticmethod
        def extra_tags(obj, created):
            if created:
                return {'event': 'signup'}
            else:
                # The skip method below is being used to ensure analytics are only
                # triggered if the last_seen field has changed.
                return {'event': 'seen'}

        @staticmethod
        def skip(obj, created):
            # Currently only the signup (created) event is being recorded
            # and when the last_seen changes.
            return False if created or obj.last_seen != obj._previous_last_seen else True

        @staticmethod
        def timestamp(obj, created):
            # This only serves the purpose when we record the member created logs
            # We need to modify this if we ever record member deleted
            if created:
                return obj.date_joined
            else:
                return obj.updated

    @property
    def initials(self):
        initials = ''
        if self.first_name:
            initials += self.first_name[0]
        if self.last_name:
            initials += self.last_name[0]

        return initials

    @property
    def required(self):
        required = []
        for segment_type in SegmentType.objects.filter(required=True).all():
            if not self.segments.filter(
                usersegment__verified=True, segment_type=segment_type
            ).count():
                required.append(f'segment_type.{segment_type.id}')

        platform_settings = MemberPlatformSettings.load()

        if platform_settings.require_office and (
            not self.location or
            (platform_settings.verify_office and not self.location_verified)
        ):
            required.append('location')

        for attr in ['birthdate', 'phone_number']:
            if getattr(platform_settings, f'require_{attr}') and not getattr(self, attr):
                required.append(attr)

        if platform_settings.require_address and not (self.place and self.place.complete):
            required.append('address')

        return required

    def __str__(self):
        return self.full_name

    def get_hours(self, status):
        from ..time_based.models import TimeContribution
        platform_settings = MemberPlatformSettings.load()
        year_start = platform_settings.fiscal_year_start
        year_end = platform_settings.fiscal_year_end
        hours = TimeContribution.objects.filter(
            contributor__user=self,
            status=status,
            start__gte=year_start,
            start__lte=year_end
        ).aggregate(hours=Sum('value'))['hours']
        if hours:
            return hours.seconds / 3600 + hours.days * 24
        return 0.0

    @property
    def hours_spent(self):
        return self.get_hours('succeeded')

    @property
    def hours_planned(self):
        return self.get_hours('new')

    @property
    def organization(self):
        membership = next(iter(self.organization_memberships.all()), None)
        return membership.organization if membership else None

    @property
    def organization_name(self):
        organization = self.organization
        return organization.name if organization else ''


class UserSegment(models.Model):
    member = models.ForeignKey(Member, on_delete=models.CASCADE)
    segment = models.ForeignKey('segments.segment', on_delete=models.CASCADE)
    verified = models.BooleanField(default=False)


class UserActivity(models.Model):
    user = models.ForeignKey(Member, null=True, on_delete=models.CASCADE)
    created = models.DateTimeField(auto_now_add=True)
    path = models.CharField(max_length=200, null=True, blank=True)

    class Meta(object):
        verbose_name = _('User activity')
        verbose_name_plural = _('User activities')
        ordering = ['-created']


class AuthenticationMethod(PolymorphicModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    enabled = models.BooleanField(
        _('Enabled'),
        help_text=_('Only enabled methods show in the login flow and let users authenticate.'),
        default=True
    )
    secondary = models.BooleanField(
        _('Secondary'),
        help_text=_('Secondary authentication methods are shown with less emphasis in the authentication flow.'),
        default=False
    )

    class JSONAPIMeta:
        resource_name = 'authentication-methods'

    def __str__(self):
        return str(self._meta.verbose_name)


class SingletonAuthenticationMixin(models.Model):
    class Meta:
        abstract = True
        constraints = [
            models.UniqueConstraint(models.Value(True), name='unique_%(class)s'),
        ]

    @classmethod
    def load(cls):
        return cls.objects.filter(enabled=True).first()


class PasswordAuthentication(SingletonAuthenticationMixin, TranslatableModel, AuthenticationMethod):
    ACCOUNT_CREATION_RULES = (
        ('anyone', _('Anyone can create an account')),
        ('whitelist', _('Only people with a whitelisted domain can create an account')),
        (
            'whitelist_and_request',
            _('People with a whitelisted domain can create an account; all others can request access')
        ),
        ('nobody', _('Nobody can create an account')),
    )

    confirm_signup = CheckboxField(
        _('verify email on sign up'),
        default=False,
        inline_label=_('Require users to verify their email on sign-up'),
    )

    account_creation_rules = CharField(
        _('account creation rules'),
        choices=ACCOUNT_CREATION_RULES,
        default='anyone',
    )

    email_domains = ArrayField(
        models.CharField(),
        verbose_name=_('Whitelisted email domains'),
        blank=True, null=True,
        default=list,
    )

    request_access_email = models.EmailField(
        _('Request access mail to address'),
        help_text=_('Enter the email address where people should send their access request.'),
        null=True,
        blank=True
    )

    request_access_code = models.CharField(
        _('Request access code'),
        help_text=_('With this code people can sign-up without a white-listed email address.'),
        max_length=255,
        null=True,
        blank=True
    )

    translations = TranslatedFields(
        request_access_instructions=models.CharField(
            _('request access instructions'),
            help_text=_('Explain how people can request access to the platform.'),
            max_length=2000,
            null=True,
            blank=True
        ),
    )

    objects = TranslatablePolymorphicManager()

    class Meta(SingletonAuthenticationMixin.Meta):
        verbose_name = _('Email & password')

    class JSONAPIMeta:
        resource_name = 'authentication-methods/password'

    @classmethod
    def is_enabled(cls):
        return bool(cls.load())

    @classmethod
    def confirm_signup_enabled(cls):
        method = cls.load()

        if method:
            return method.confirm_signup
        else:
            return False


class FacebookAuthentication(SingletonAuthenticationMixin, AuthenticationMethod):
    secret = models.CharField(_('Secret'))
    client_id = models.CharField(_('Client id'))

    class JSONAPIMeta:
        resource_name = 'authentication-methods/facebook'

    class Meta(SingletonAuthenticationMixin.Meta):
        verbose_name = _('Facebook login')


class GoogleAuthentication(SingletonAuthenticationMixin, AuthenticationMethod):
    secret = models.CharField(_('Secret'))
    client_id = models.CharField(_('Client id'))

    class JSONAPIMeta:
        resource_name = 'authentication-methods/google'

    class Meta(SingletonAuthenticationMixin.Meta):
        verbose_name = _('Google login')


class SAMLAuthentication(AuthenticationMethod):
    entity_id = models.CharField(_('Entity ID'), blank=True, unique=True)
    organization = models.ForeignKey('organizations.Organization', on_delete=models.CASCADE)

    remote_id_attribute = models.CharField(_('Remote id attribute'), default='nameId')
    email_attribute = models.CharField(
        _('Email attribute'),
        default='http://schemas.xmlsoap.org/ws/2005/05/identity/claims/email'
    )
    first_name_attribute = models.CharField(
        _('First name attribute'),
        default='http://schemas.xmlsoap.org/ws/2005/05/identity/claims/givenname'
    )
    last_name_attribute = models.CharField(
        _('Last name attribute'),
        default='http://schemas.xmlsoap.org/ws/2005/05/identity/claims/surname'
    )
    work_location_attribute = models.CharField(_('Work location attribute'), null=True, blank=True)

    metadata_file = models.FileField(upload_to='members/saml-metadata', null=True, blank=True)

    admin_login_enabled = models.BooleanField(
        _('Admin login enabled'), default=True, help_text=_('Let users log in to the admin using SSO')
    )

    restricted_ips = ArrayField(
        models.GenericIPAddressField(),
        verbose_name=_('Restricted IP addresses'),
        help_text=_('Restrict access to this method to these IP addresses.'),
        blank=True,
        default=list,
    )
    provision = models.BooleanField(
        _('Provision users'),
        default=True,
        help_text=_('Provision user on login. Disable this if the platform implments SCIM')
    )
    debug = models.BooleanField(
        _('Debug'), default=False, help_text=_('Log more data to make it easier to debug the integration.')
    )
    strict = models.BooleanField(_('Strict'), default=False, help_text=_('Be more strict when checking login requests'))

    class Meta:
        verbose_name = _('SAML')

    def save(self, *args, **kwargs):
        if not self.entity_id and self.organization:
            self.entity_id = f'https://{connection.tenant.domain_url}/saml/{self.organization.slug}'

        super().save(*args, **kwargs)

    @property
    def idp_metadata(self):
        if not hasattr(self, '_parsed') and self.metadata_file:
            self.metadata_file.seek(0)
            self._parsed = metadata_parser.parse(self.metadata_file.read())

        return getattr(self, '_parsed', None)

    @property
    def signon_url(self):
        if self.idp_metadata:
            return self.idp_metadata['idp']['singleSignOnService']['url']

    @property
    def idp_entity_id(self):
        if self.idp_metadata:
            return self.idp_metadata['idp']['entityId']

    @property
    def metadata(self):
        metadata = {
            'sp': {
                'entityId': self.entity_id,
                'NameIDFormat': self.name_id_format,
                'assertionConsumerService': {
                    'binding': 'urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST',
                    'url': connection.tenant.build_absolute_url(
                        reverse('token-auth:saml-login')
                    )
                },
                'singleLogoutService': {
                    'binding': 'urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect',
                    'url': connection.tenant.build_absolute_url(
                        reverse('token-auth:saml-logout')
                    )

                }
            }
        }
        if self.idp_metadata:
            metadata['idp'] = self.idp_metadata['idp']

        return metadata

    @property
    def settings(self):
        metadata = self.metadata
        return dict(
            strict=self.strict,
            debug=self.debug,
            provision=self.provision,
            security={'requestedAuthnContext': False},
            **metadata
        )

    @property
    def certificate(self):
        if self.idp_metadata:
            cert_string = (
                f"-----BEGIN CERTIFICATE-----\n{self.idp_metadata['idp']['x509cert']}\n-----END CERTIFICATE-----"
            )
            return x509.load_pem_x509_certificate(cert_string.encode())

    @property
    def idp_certificate_expiration(self):
        if self.certificate:
            return self.certificate.not_valid_after_utc

    idp_certificate_expiration.fget.short_description = _('IdP certificate expiration')

    @property
    def single_signon_url(self):
        if self.idp_metadata:
            return self.idp_metadata['idp']['singleSignOnService']['url']

    single_signon_url.fget.short_description = _('Single sign-on URL')

    @property
    def redirect_url(self):
        if self.pk:
            return connection.tenant.build_absolute_url(
                reverse('token-auth:saml-redirect', args=(self.pk, ))
            )
    redirect_url.fget.short_description = _('Redirect URL')

    @property
    def metadata_url(self):
        if self.pk:
            return connection.tenant.build_absolute_url(
                reverse('token-auth:saml-metadata', args=(self.pk, ))
            )
    metadata_url.fget.short_description = _('Metadata URL')

    @property
    def name_id_format(self):
        if self.idp_metadata and 'sp' in self.idp_metadata and 'NameIDFormat' in self.idp_metadata['sp']:
            return self.idp_metadata['sp']['NameIDFormat']
        else:
            return 'urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified'

    class JSONAPIMeta:
        resource_name = 'authentication-methods/saml'

    def __str__(self):
        return str(_('{method} for {organization}'.format(
            method=str(super().__str__()), organization=self.organization.name)
        ))


class SAMLSegmentMapping(models.Model):
    authentication_method = models.ForeignKey(
        SAMLAuthentication, on_delete=models.CASCADE, related_name="segment_mappings"
    )
    source_attribute = models.CharField(_('Source attribute'))
    segment_type = models.ForeignKey('segments.segmenttype', on_delete=models.CASCADE)

    class Meta:
        verbose_name_plural = _('SAML segment mappings')
        verbose_name = _('SAML segment mapping')


class SAMLGroupMapping(models.Model):
    authentication_method = models.ForeignKey(
        SAMLAuthentication, on_delete=models.CASCADE, related_name="group_mappings"
    )

    group_names = ArrayField(
        models.CharField(),
        verbose_name=_('Group names'),
        help_text=_('Group names that should belong the authentication group'),
        blank=True,
        default=list,
    )
    group = models.ForeignKey(Group, verbose_name=_('Authentication group'), on_delete=models.CASCADE)
    staff = models.BooleanField(_('Staff'), default=False)
    superuser = models.BooleanField(_('Super user'), default=False)

    class Meta:
        verbose_name_plural = _('SAML group mappings')
        verbose_name = _('SAML group mapping')


class AuthenticationLog(models.Model):
    method = models.ForeignKey(
        AuthenticationMethod, on_delete=models.CASCADE, null=True, related_name="logs"
    )
    user = models.ForeignKey(
        Member, on_delete=models.CASCADE, related_name="logs"
    )
    admin = models.BooleanField(_('Admin'), default=False)
    created = models.DateTimeField(_('Date'), auto_now_add=True)

    class Meta:
        verbose_name_plural = _('Authentication logs')
        verbose_name = _('Authentication log')
        ordering = ['-created']
        indexes = [
            models.Index(fields=['user', '-created'], name='members_authlog_user_created'),
        ]

    @classmethod
    def log(cls, user, method, admin=False):
        return cls.objects.create(user=user, method=method, admin=admin)

    @classmethod
    def last_login(cls, user):
        """
        Return the time of the most recent login of `user`, or None if they never logged in
        """
        return cls.objects.filter(user=user).order_by('-created').values_list('created', flat=True).first()


from . import signals  # noqa
