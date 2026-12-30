from __future__ import absolute_import

from builtins import object
from builtins import str

from bluebottle.cms.utils.color_contrast import choose_on_color
from bluebottle.cms.utils.color_contrast import ensure_readable_fill
from bluebottle.fsm.triggers import TriggerMixin
from bluebottle.files.fields import ImageField
from bluebottle.utils.models import ValidatedModelMixin, MergeableModel
from bluebottle.utils.utils import get_current_host, get_current_language
from colorfield.fields import ColorField
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.template.defaultfilters import slugify
from django.utils.translation import gettext_lazy as _
from django_quill.fields import QuillField
from future.utils import python_2_unicode_compatible
from parler.models import TranslatableModel, TranslatedFields


@python_2_unicode_compatible
class Organization(MergeableModel, TriggerMixin, ValidatedModelMixin, TranslatableModel, models.Model):
    """
    Organizations can run Projects. An organization has one or more members.
    """
    name = models.CharField(_('name'), max_length=255)
    slug = models.SlugField(_('slug'), max_length=100)
    translations = TranslatedFields(
        slogan=models.CharField(
            _('Slogan'), max_length=255, null=True, blank=True,
            help_text=_(
                'A short sentence to explain your organisation. This sentence is directly visible on the page.'
            )),
        story=QuillField(
            _('Story'), blank=True, null=True,
            help_text=_(
                'A more detailed story about your organisation. This story can be accessed via a link on the page.'
            )
        )
    )

    created = models.DateTimeField(_('Created'), auto_now_add=True)
    updated = models.DateTimeField(_('Updated'), auto_now=True)

    verified = models.BooleanField(_('Verified'), default=False)
    archived = models.BooleanField(
        _('Archived'),
        default=False,
        help_text=_('Archived organisations are hidden from the default organisation list in the back office.')
    )

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_('owner'), null=True, on_delete=models.CASCADE
    )

    origin_old = models.ForeignKey(
        'activity_pub.Organization', null=True, related_name="organizations", on_delete=models.SET_NULL
    )

    website = models.URLField(_('website'), blank=True, null=True)
    logo = ImageField(
        verbose_name=_('Logo'),
        blank=True,
        null=True,
        help_text=_('Organization logo'),
        related_name='organization_logo_set',
    )
    image = ImageField(
        verbose_name=_('Main image'),
        blank=True,
        null=True,
        help_text=_('Organization image'),
        related_name='organization_image_set',
    )
    color = ColorField(
        _('Colour'),
        null=True,
        blank=True,
        help_text=_('Background colour for the organisation page header.'),
    )

    required_fields = ['name']

    merge_fields = ('website', 'logo', 'image', 'color', 'verified')

    def __str__(self):
        if self.verified:
            return f'{self.name} (verified)'
        else:
            return self.name

    def save(self, *args, **kwargs):
        self.slug = slugify(self.name)

        super(Organization, self).save(*args, **kwargs)

    def get_absolute_url(self):
        domain = get_current_host()
        language = get_current_language()
        return u"{}/{}/organizations/{}/{}/activities/list".format(
            domain, language,
            self.pk,
            self.slug
        )

    @property
    def background_color(self):
        from bluebottle.cms.models import SitePlatformSettings

        if not self.color:
            return None

        platform = SitePlatformSettings.load()
        if platform.accessible_colours:
            return ensure_readable_fill(self.color) or self.color
        return self.color

    @property
    def text_color(self):
        return choose_on_color(self.background_color)

    @property
    def activity_pub_url(self):
        if hasattr(self, 'origin'):
            return self.origin.pub_url

    @property
    def connect_actor(self):
        """
        The GoodUp Connect actor of this organisation: the local actor of the platform's
        own organisation, or the remote actor this organisation was adopted from.
        """
        return getattr(self, 'activity_pub_model', None) or getattr(self, 'origin', None)

    @classmethod
    def get_merge_error(cls, organizations, target=None):
        """
        Organisations that are connected to GoodUp Connect can not be merged into each other
        and can not be merged into another organisation, because that would remove their actor.
        """
        connected = [organization for organization in organizations if organization.connect_actor]
        if len(connected) > 1:
            return _('Organisations that are connected to GoodUp Connect can not be merged.')
        if target and connected and connected[0].pk != target.pk:
            return _('The organisation that is connected to GoodUp Connect has to be kept.')

    def merge(self, sources):
        error = self.get_merge_error([self, *sources], target=self)
        if error:
            raise ValidationError(error)

        if hasattr(self, 'activity_pub_model'):
            ap_organizations = [
                source.activity_pub_model for source in sources if hasattr(source, 'activity_pub_model')
            ]
            self.activity_pub_model.merge(ap_organizations)

        super().merge(sources)

    class Meta(object):
        ordering = ['name']
        verbose_name = _("organisation")
        verbose_name_plural = _("organisations")

    class JSONAPIMeta:
        resource_name = 'organizations'


class OrganizationMember(models.Model):
    class Roles(models.TextChoices):
        member = 'member', _('Member')
        manager = 'manager', _('Manager')

    member = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name=_('member'),
        related_name='organization_memberships',
        on_delete=models.CASCADE
    )
    organization = models.ForeignKey(
        Organization,
        verbose_name=_('organisation'),
        related_name='members',
        on_delete=models.CASCADE
    )
    role = models.CharField(
        _('role'), max_length=20, choices=Roles.choices, default=Roles.member
    )
    created = models.DateTimeField(_('created'), auto_now_add=True)

    class Meta(object):
        ordering = ['created', 'id']
        unique_together = (('member', 'organization'),)
        verbose_name = _('organisation member')
        verbose_name_plural = _('organisation members')

    class JSONAPIMeta:
        resource_name = 'organization-members'

    def clean(self):
        if self.member_id is None:
            return

        other = OrganizationMember.objects.filter(member_id=self.member_id)
        if self.pk:
            other = other.exclude(pk=self.pk)
        if other.exists():
            raise ValidationError(
                _('This member already belongs to another organisation.')
            )

    def __str__(self):
        return f'{self.member} - {self.organization}'


class OrganizationContact(ValidatedModelMixin, models.Model):
    """
    Basic details for an organization contact
    """
    name = models.TextField(_('name'), null=True, blank=True, max_length=100)
    email = models.EmailField(_('email'), null=True, blank=True, max_length=254)
    phone = models.TextField(_('phone'), null=True, blank=True, max_length=40)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name=_('owner'), null=True, on_delete=models.CASCADE
    )

    created = models.DateTimeField(_('created'), auto_now_add=True)
    updated = models.DateTimeField(_('updated'), auto_now=True)

    required_fields = []

    class Meta(object):
        verbose_name = _('Partner Organization Contact')
        verbose_name_plural = _('Partner Organization Contacts')

    def __str__(self):
        return str(self.name)


from . import signals  # noqa
