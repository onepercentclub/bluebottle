from rest_framework import permissions

from bluebottle.utils.permissions import BasePermission


class OrganizationMemberReadPermission(BasePermission):
    """
    Read-only access for partner group members to what is linked to their organisation.

    Subclasses define which organisations an object is linked to. Writing is never
    granted here, that stays with the owner, the activity managers and the reviewers.
    """

    def get_organization_ids(self, obj):
        raise NotImplementedError()

    def has_action_permission(self, action, user, model_cls):
        return (
            action in permissions.SAFE_METHODS and
            user.is_authenticated and
            user.partner_group_organization is not None
        )

    def has_object_action_permission(self, action, user, obj):
        if not self.has_action_permission(action, user, type(obj)):
            return False

        return user.partner_group_organization.pk in self.get_organization_ids(obj)
