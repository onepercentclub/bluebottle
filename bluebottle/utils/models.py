from builtins import object
from datetime import timedelta
from operator import attrgetter

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import models, ProgrammingError, OperationalError
from django.db.models.manager import Manager
from django.utils.timezone import now
from django.utils.translation import get_language
from django.utils.translation import gettext_lazy as _
from djchoices.choices import DjangoChoices, ChoiceItem
from future.utils import python_2_unicode_compatible
from parler.models import TranslatableModel
from solo.models import SingletonModel

from bluebottle.utils.cache import memoize
from bluebottle.utils.managers import (
    SortableTranslatableManager,
    PublishedManager
)

TIMEOUT = 5 * 60


@memoize(timeout=TIMEOUT)
def get_languages():
    """
    Return the configured languages for the current tenant.

    During tenant creation the Language table might not be populated yet, which
    previously resulted in an empty PARLER configuration and crashes when
    migrations touched translatable models.  Fall back to settings.LANGUAGES so
    we always expose at least one language definition.
    """
    try:
        languages = list(Language.objects.all())
        if languages:
            return languages
    except (ProgrammingError, OperationalError):
        # Database table might not be ready yet (e.g. during migrate_schemas)
        languages = []

    if not languages:
        fallback = []
        for code, title in getattr(settings, 'LANGUAGES', []):
            base, _, sub = code.partition('-')
            fallback.append(
                Language(
                    code=base,
                    sub_code=sub,
                    language_name=title,
                    native_name=title,
                )
            )

        if not fallback:
            fallback = [
                Language(code='en', sub_code='', language_name='English', native_name='English')
            ]

        return fallback

    return languages


@memoize(timeout=TIMEOUT)
def get_default_language():
    try:
        return Language.objects.filter(default=True).first().full_code
    except (AttributeError, ProgrammingError):
        return 'en'


def get_language_choices():
    try:
        cache_key = 'LANGUAGE_CHOICES'
        result = cache.get(cache_key)

        if not result:
            result = [(lang.full_code, lang.language_name) for lang in Language.objects.all()]
            cache.set(cache_key, result)
    except (ProgrammingError, OperationalError, AttributeError):
        result = [('en', 'English')]

    return result


def get_current_language():
    language_code = get_language()

    if not language_code:
        return Language.objects.filter(default=True).first()
    try:
        try:
            code, sub_code = language_code.split('-')
            return Language.objects.get(code=code, sub_code=sub_code)
        except ValueError:
            return Language.objects.filter(code=language_code).first() \
                or Language.objects.filter(default=True).first()
    except Language.DoesNotExist:
        return Language.objects.filter(default=True).first()


@python_2_unicode_compatible
class Language(models.Model):
    """
    A language - ISO 639-1
    """
    code = models.CharField(max_length=2, blank=False)
    sub_code = models.CharField(max_length=2, blank=True)
    language_name = models.CharField(max_length=100, blank=False)
    native_name = models.CharField(max_length=100, blank=False)
    default = models.BooleanField(default=False)

    class Meta(object):
        ordering = ['language_name']

    def save(self, *args, **kwargs):
        if self.code and self.code not in (code for (code, _) in settings.LANGUAGES):
            raise ValidationError(f'Unknown language code: {self.code}')
        super().save(*args, **kwargs)

    @property
    def full_code(self):
        if self.sub_code:
            return f'{self.code}-{self.sub_code}'
        else:
            return self.code

    def __str__(self):
        return self.language_name


@python_2_unicode_compatible
class Address(models.Model):
    """
    A postal address.
    """
    line1 = models.CharField(max_length=100, blank=True)
    line2 = models.CharField(max_length=100, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    country = models.ForeignKey('geo.Country', blank=True, null=True, on_delete=models.CASCADE)
    postal_code = models.CharField(max_length=20, blank=True)

    class Meta(object):
        abstract = True

    def __str__(self):
        return self.line1[:80]


class MailLog(models.Model):
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()
    content_object = GenericForeignKey('content_type', 'object_id')
    type = models.CharField(max_length=200)

    created = models.DateTimeField(auto_now_add=True)


@python_2_unicode_compatible
class BasePlatformSettings(SingletonModel):
    update = models.DateTimeField(auto_now=True)

    class Meta(object):
        abstract = True

    def save(self, *args, **kwargs):
        self.__class__.objects.exclude(id=self.id).delete()
        super(BasePlatformSettings, self).save(*args, **kwargs)

    @classmethod
    def load(cls):
        try:
            return cls.objects.first()
        except cls.DoesNotExist:
            return cls()

    def __str__(self):
        return str(_('Settings'))


class SortableTranslatableModel(TranslatableModel):
    class Meta(object):
        abstract = True

    objects = SortableTranslatableManager()


class PublishedStatus(DjangoChoices):
    published = ChoiceItem('published', label=_("Published"))
    draft = ChoiceItem('draft', label=_("Draft"))


class PublishableModel(models.Model):
    # Publication
    status = models.CharField(_('status'), max_length=20,
                              choices=PublishedStatus.choices,
                              default=PublishedStatus.draft, db_index=True)
    publication_date = models.DateTimeField(
        _('publication date'),
        null=True, db_index=True,
        default=now,
        help_text=_("To go live, status must be 'Published'."))

    publication_end_date = models.DateTimeField(_('publication end date'),
                                                null=True, blank=True,
                                                db_index=True)
    # Metadata
    author = models.ForeignKey(
        'members.Member',
        verbose_name=_('author'),
        blank=True, null=True,
        on_delete=models.CASCADE
    )
    creation_date = models.DateTimeField(_('creation date'), auto_now_add=True)
    modification_date = models.DateTimeField(_('last modification'), auto_now=True)

    objects = PublishedManager()

    class Meta(object):
        abstract = True


class ValidatorError(Exception):
    def __init__(self, field, code, message):
        self.field = field
        self.code = code
        self.message = message
        super(ValidatorError, self).__init__(message)


class Validator(object):
    def __init__(self, instance):
        self.instance = instance

    def __call__(self):
        if not self.is_valid():
            raise ValidatorError(
                self.field, self.field, self.message
            )


class ValidatedModelMixin(object):
    validators = []
    required_fields = []

    @property
    def errors(self):
        for validator in self.validators:
            try:
                validator(self)()
            except ValidatorError as e:
                yield e

    @property
    def required(self):
        for field in self.required_fields:
            try:
                value = attrgetter(field)(self)

                if isinstance(value, Manager) and not len(value.all()):
                    yield field

                if value in (None, '', timedelta(0)):
                    yield field
            except ObjectDoesNotExist:
                yield field

    @property
    def is_complete(self):
        return len([req for req in self.required]) == 0 and len([er for er in self.errors]) == 0


class AnonymizationMixin(object):

    @property
    def anonymized(self):
        return False


class MergeableModel:
    merge_fields = tuple()

    def merge(self, sources):
        for relation in [
            relation for relation in self._meta.related_objects
            if relation.get_accessor_name() != 'translations'
        ]:
            if relation.many_to_many:
                field_name = relation.field.m2m_reverse_field_name()
                relation.through._base_manager.filter(
                    **{f'{field_name}__in': sources}
                ).update(**{field_name: self})
            else:
                field_name = relation.field.name
                relation.related_model._base_manager.filter(
                    **{f'{field_name}__in': sources}
                ).update(**{field_name: self})

        for field in self.merge_fields:
            if not getattr(self, field):
                for source in sources:
                    if getattr(source, field):
                        setattr(self, field, getattr(source, field))
                        break

        for source in sources:
            source.delete()

        self.save()
