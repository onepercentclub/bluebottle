from django.db import transaction

from bluebottle.organizations.models import Organization


@transaction.atomic
def migrate_initiative_to_organization(initiative):
    """
    Replace an initiative that stood in for an organisation by a real organisation.

    An organisation with the title of the initiative is created, and the initiative
    and all of its activities are linked to it.
    """
    organization = initiative.organization
    if not organization or organization.name != initiative.title:
        organization = Organization.objects.create(
            name=initiative.title,
            owner=initiative.owner,
        )

    initiative.has_organization = True
    initiative.organization = organization
    initiative.save()

    for activity in initiative.activities.all():
        activity = activity.get_real_instance()
        activity.organization = organization
        activity.save(update_fields=['organization'])

    return organization
