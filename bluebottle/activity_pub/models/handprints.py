from datetime import timezone

from django.db import models
from django.utils.translation import gettext_lazy as _

from bluebottle.activity_pub.models.base import ActivityPubModel
from bluebottle.activity_pub.models.organization_links import (
    HandprintOrganization, OrganizationLink, OrganizationLinkStatusChoices
)

__all__ = ['Handprint']


class Handprint(ActivityPubModel):
    """
    A verified Social Handprint of a HandprintOrganization, as sent by Social Handprint.
    """
    handprint_organization = models.ForeignKey(
        HandprintOrganization,
        verbose_name=_("Social Handprint organization"),
        on_delete=models.CASCADE,
        related_name='handprints',
    )
    name = models.CharField(_("Name"), max_length=300)
    year = models.PositiveIntegerField(_("Year"))
    verified_at = models.DateTimeField(_("Verified at"), null=True, blank=True)
    currency = models.CharField(_("Currency"), max_length=10, null=True, blank=True)
    total_impact = models.BigIntegerField(_("Total impact"), null=True, blank=True)
    # The sdgImpact list as received: [{"sdg", "value", "indicators": [{"name", "effect", ...}]}]
    sdg_impact = models.JSONField(_("Impact per SDG"), default=list, blank=True)
    created = models.DateTimeField(_("Created"), auto_now_add=True)
    updated = models.DateTimeField(_("Updated"), auto_now=True)

    class Meta:
        verbose_name = _("Social Handprint")
        verbose_name_plural = _("Social Handprints")
        ordering = ('-year', '-verified_at')

    def __str__(self):
        return f'{self.name} ({self.year})'

    @classmethod
    def accepts_from(cls, actor, handprint_organization):
        return OrganizationLink.accepts_from(actor, handprint_organization)

    @classmethod
    def for_organization(cls, organization):
        """Handprints shown for a (bluebottle) organization: those of its accepted links."""
        return cls.objects.non_polymorphic().filter(
            handprint_organization__organization_links__organization__origin=organization,
            handprint_organization__organization_links__status=OrganizationLinkStatusChoices.accepted,
        ).distinct().order_by('-year', '-verified_at')

    def to_meta(self):
        """The camelCase representation in the organization API's meta.handprints."""
        verified_at = None
        if self.verified_at:
            verified_at = self.verified_at.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')

        return {
            'year': self.year,
            'name': self.name,
            'verifiedAt': verified_at,
            'currency': self.currency,
            'totalImpact': self.total_impact,
            'sdgImpact': self.sdg_impact,
        }
