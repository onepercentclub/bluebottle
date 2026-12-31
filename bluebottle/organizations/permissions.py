from rest_framework import permissions

from bluebottle.organizations.models import Organization, OrganizationMember
from bluebottle.utils.permissions import BasePermission


class IsOrganizationMember(BasePermission):
    """The user is a member of the organization (or of the membership's organization)."""

    required_role = None

    def has_action_permission(self, action, user, model_cls):
        return True

    def has_object_action_permission(self, action, user, obj):
        organization = obj.organization if isinstance(obj, OrganizationMember) else obj
        if not isinstance(organization, Organization) or not user.is_authenticated:
            return False
        members = organization.members.filter(member=user)
        if self.required_role:
            members = members.filter(role=self.required_role)
        return members.exists()


class IsOrganizationMemberOrStaff(IsOrganizationMember):
    def has_object_action_permission(self, action, user, obj):
        if user.is_authenticated and (user.is_staff or user.is_superuser):
            return True
        return super().has_object_action_permission(action, user, obj)


class IsOrganizationManager(IsOrganizationMember):
    """The user is a manager of the organization (or of the membership's organization)."""

    required_role = OrganizationMember.Roles.manager


class IsOrganizationManagerOrStaff(IsOrganizationManager):
    def has_object_action_permission(self, action, user, obj):
        if user.is_authenticated and (user.is_staff or user.is_superuser):
            return True
        return super().has_object_action_permission(action, user, obj)

    def has_permission(self, request, view):
        return request.method in permissions.SAFE_METHODS or request.user.is_authenticated
