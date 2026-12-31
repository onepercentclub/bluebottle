from django.db import transaction

from bluebottle.clients import properties
from bluebottle.organizations.models import Organization, OrganizationMember


@transaction.atomic
def migrate_initiative_to_organization(initiative):
    """
    Replace an initiative that stood in for an organisation by a real organisation.

    An organisation with the title of the initiative is created, with the pitch as
    slogan and the story as story in the base language of the platform. The initiative
    and all of its activities are linked to it. The owner of the initiative becomes
    manager of the organisation, unless they already belong to an organisation.
    """
    organization = initiative.organization
    if not organization or organization.name != initiative.title:
        organization = Organization(name=initiative.title, owner=initiative.owner)
        organization.set_current_language(properties.LANGUAGE_CODE)
        organization.slogan = initiative.pitch[:255] or None
        organization.story = initiative.story
        organization.save()

    owner = initiative.owner
    if owner and not OrganizationMember.objects.filter(member=owner).exists():
        OrganizationMember.objects.create(
            member=owner, organization=organization, role=OrganizationMember.Roles.manager
        )

    initiative.has_organization = True
    initiative.migrated_to_organization = True
    initiative.organization = organization
    initiative.save()

    for activity in initiative.activities.all():
        activity = activity.get_real_instance()
        activity.organization = organization
        activity.save(update_fields=['organization'])

    return organization
