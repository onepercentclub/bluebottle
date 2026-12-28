from django.db import models
from django.utils.translation import gettext_lazy as _

from bluebottle.activity_pub.models.base import ActivityPubModel
from bluebottle.utils.models import ChoiceItem, DjangoChoices


class HandprintOrganization(ActivityPubModel):
    """
    Profile of a Social Handprint organization, as sent by Social Handprint.
    Not an actor: it has no inbox or key.
    """
    name = models.CharField(max_length=300)
    summary = models.TextField(null=True, blank=True)
    url = models.URLField(null=True, blank=True)

    class Meta:
        verbose_name = _("Social Handprint organization")
        verbose_name_plural = _("Social Handprint organizations")

    def __str__(self):
        return self.name

    def remove_unlinked_handprints(self):
        """Remove the received Handprints unless an accepted link still uses this organization."""
        if not self.organization_links.filter(status=OrganizationLinkStatusChoices.accepted).exists():
            self.handprints.all().delete()


class OrganizationLinkStatusChoices(DjangoChoices):
    pending = ChoiceItem('pending', _('Pending'))
    accepted = ChoiceItem('accepted', _('Accepted'))
    rejected = ChoiceItem('rejected', _('Rejected'))
    revoked = ChoiceItem('revoked', _('Revoked'))


class OrganizationLink(ActivityPubModel):
    """
    Request from Social Handprint to link one of its organizations to a local organization.
    """
    organization = models.ForeignKey(
        'activity_pub.Organization',
        verbose_name=_("Organization"),
        on_delete=models.CASCADE,
        related_name='organization_links',
    )
    handprint_organization = models.ForeignKey(
        HandprintOrganization,
        verbose_name=_("Social Handprint organization"),
        on_delete=models.CASCADE,
        related_name='organization_links',
    )
    requested_by = models.CharField(_("Requested by"), max_length=300, null=True, blank=True)
    status = models.CharField(
        _("Status"),
        max_length=20,
        choices=OrganizationLinkStatusChoices.choices,
        default=OrganizationLinkStatusChoices.pending,
    )
    created = models.DateTimeField(_("Created"), auto_now_add=True)
    updated = models.DateTimeField(_("Updated"), auto_now=True)

    class Meta:
        verbose_name = _("Social Handprint link")
        verbose_name_plural = _("Social Handprint links")

    def __str__(self):
        return f'{self.handprint_organization} - {self.organization}'

    @property
    def is_pending(self):
        return self.status == OrganizationLinkStatusChoices.pending

    def accept(self):
        from bluebottle.activity_pub.models.activities import Accept

        if not self.is_pending:
            raise ValueError(f'Cannot accept a {self.status} organization link')

        self.status = OrganizationLinkStatusChoices.accepted
        self.save()
        return Accept.objects.create(object=self)

    def reject(self):
        from bluebottle.activity_pub.models.activities import Reject

        if not self.is_pending:
            raise ValueError(f'Cannot reject a {self.status} organization link')

        self.status = OrganizationLinkStatusChoices.rejected
        self.save()
        self.handprint_organization.remove_unlinked_handprints()
        return Reject.objects.create(object=self)

    def revoke(self):
        self.status = OrganizationLinkStatusChoices.revoked
        self.save()
        self.handprint_organization.remove_unlinked_handprints()

    @classmethod
    def accepts_from(cls, actor, handprint_organization):
        """
        Whether actor may send data about handprint_organization: it sent a pending or accepted link for it.
        """
        if not actor or not handprint_organization:
            return False

        links = cls.objects.filter(
            handprint_organization=handprint_organization,
            status__in=(OrganizationLinkStatusChoices.pending, OrganizationLinkStatusChoices.accepted),
        )
        return any(
            link.requester and link.requester.pk == actor.pk for link in links
        )

    @property
    def requester(self):
        """The actor that sent the Create for this link (the Social Handprint platform)."""
        create = self.create_set.first()
        if create:
            return create.actor
