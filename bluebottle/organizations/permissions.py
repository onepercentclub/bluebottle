from rest_framework import permissions


def partner_can_read(action, user, *organization_ids):
    """
    Partner group members may read what is linked to their organisation.

    Reading only: changing it stays with the owner, the activity managers and the reviewers.
    """
    if action not in permissions.SAFE_METHODS or not user.is_authenticated:
        return False

    organization = user.partner_group_organization
    return organization is not None and organization.pk in organization_ids
