from django.db import models
from django.utils.translation import gettext_lazy as _

from bluebottle.activity_pub.models.base import ActivityPubModel


class ImpactMeasurement(ActivityPubModel):
    name = models.CharField(_('name'), max_length=300)
    published = models.DateTimeField(_('published'), null=True, blank=True)

    attributed_to = models.ForeignKey(
        'activity_pub.Actor',
        verbose_name=_('attributed to'),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='impact_measurements',
    )

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = _('impact measurement')
        verbose_name_plural = _('impact measurements')


class Observation(ActivityPubModel):
    impact_measurement = models.ForeignKey(
        ImpactMeasurement,
        verbose_name=_('impact measurement'),
        null=True,
        on_delete=models.CASCADE,
        related_name='items',
    )

    measured_property = models.URLField(
        _('measured property'),
        help_text=_('IRI of what is measured, e.g. an SDG: http://metadata.un.org/sdg/13'),
    )
    value = models.DecimalField(_('value'), max_digits=12, decimal_places=2)
    currency = models.CharField(_('currency'), max_length=3, help_text=_('ISO 4217 currency code'))

    def __str__(self):
        return f'{self.measured_property}: {self.value} {self.currency}'

    class Meta:
        verbose_name = _('observation')
        verbose_name_plural = _('observations')
