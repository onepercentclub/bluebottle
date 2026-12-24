from rest_framework import permissions

from bluebottle.initiatives.models import InitiativePlatformSettings
from bluebottle.utils.permissions import IsOwner
from bluebottle.utils.permissions import ResourcePermission, ResourceOwnerPermission, BasePermission


class ActivityOwnerPermission(ResourceOwnerPermission):
    def has_object_action_permission(self, action, user, obj):
        is_owner = user in obj.owners
        can_approve = user_can_review_activity(user, obj)

        if action == 'POST':
            if is_owner:
                return True
            if obj.initiative:
                if obj.initiative.status == 'approved' and obj.initiative.is_open:
                    return True
            elif not obj.id:
                return True
        else:
            return is_owner or can_approve


class RelatedActivityOwnerPermission(ResourceOwnerPermission):
    def has_object_action_permission(self, action, user, obj):
        return user in obj.activity.owners


class ActivityTypePermission(ResourcePermission):
    def has_permission(self, request, view):
        settings = InitiativePlatformSettings.load()

        if request.method == 'POST':
            activity_type = view.model.__name__.lower()
            if activity_type == 'collectactivity':
                activity_type = 'collect'
            return activity_type in settings.activity_types

        return True


class ActivityStatusPermission(ResourcePermission):
    def has_object_action_permission(self, action, user, obj):
        can_review = user_can_review_activity(user, obj)
        if (
            action in ('PATCH', 'PUT') and
            obj.status in ('rejected', 'deleted', 'submitted') and
            not can_review
        ):
            return False
        else:
            return True

    def has_action_permission(self, action, user, model_cls):
        return True


class ActivitySegmentPermission(BasePermission):

    def has_object_action_permission(self, action, user, obj):
        activity_segments = obj.segments.filter(closed=True)
        if activity_segments:
            if not user.is_authenticated:
                return False
            elif user.is_staff or user in obj.owners:
                return True
            elif any(
                    segment in activity_segments for segment in user.segments.filter(closed=True)
            ):
                return True
            else:
                return False
        else:
            return True

    def has_action_permission(self, action, user, model_cls):
        return True


class ContributorPermission(ResourcePermission):

    perms_map = {
        'GET': ['%(app_label)s.api_read_%(model_name)s'],
        'OPTIONS': [],
        'HEAD': ['%(app_label)s.api_read_%(model_name)s'],
        'POST': ['%(app_label)s.api_add_own_%(model_name)s'],
        'PUT': ['%(app_label)s.api_change_own_%(model_name)s'],
        'PATCH': ['%(app_label)s.api_change_own_%(model_name)s'],
        'DELETE': ['%(app_label)s.api_delete_own_%(model_name)s'],
    }

    def has_object_action_permission(self, action, user, obj):
        perms = self.get_required_permissions(action, obj.__class__)
        if action in permissions.SAFE_METHODS:
            return user.has_perms(perms)
        else:
            return user.has_perms(perms) and user in obj.activity.owners


class ContributionPermission(ResourcePermission):

    def has_action_permission(self, action, user, model_cls):
        return True

    def has_object_action_permission(self, action, user, obj):
        return user in obj.contributor.activity.owners


class ActivityManagerPermission(ResourcePermission):

    def has_action_permission(self, action, user, model_cls):
        return True

    def has_object_action_permission(self, action, user, obj):
        return user in obj.activity.owners


class IsAdminPermission(ResourcePermission):

    def has_action_permission(self, action, user, model_cls):
        return user.is_staff or user.is_superuser

    def has_object_action_permission(self, action, user, obj):
        return user.is_staff or user.is_superuser


class DeleteActivityPermission(ResourcePermission):
    def has_object_action_permission(self, action, user, obj):
        if (
            action == 'DELETE' and
            obj.status not in ('draft', 'needs_work', )
        ):
            return False
        else:
            return True

    def has_action_permission(self, action, user, model_cls):
        return True


class IsNotAdoptedPermission(ResourcePermission):
    """
    Deny write actions on activities adopted from another platform.
    """

    def has_object_action_permission(self, action, user, obj):
        if action in permissions.SAFE_METHODS:
            return True
        return not getattr(obj, 'is_adopted', False)

    def has_action_permission(self, action, user, model_cls):
        return True


class CanExportTeamParticipantsPermission(IsOwner):
    """ Allows access only to team owner or activity manager. """
    def has_object_action_permission(self, action, user, obj):
        return (
            (user in obj.activity.owner or obj.owner == user) and
            InitiativePlatformSettings.load().enable_participant_exports
        )

    def has_action_permission(self, action, user, model_cls):
        return True


def user_matches_review_scope(user, activity):
    has_subregions = user.subregion_manager.exists()
    has_segments = user.segment_manager.exists()

    if not has_subregions and not has_segments:
        return True

    if has_subregions:
        office_location = getattr(activity, "office_location", None)
        activity_subregion = getattr(office_location, "subregion", None) if office_location else None

        if not activity_subregion:
            return False

        if user.subregion_manager.filter(id=activity_subregion.id).exists():
            return True

    if has_segments:
        activity_segments = getattr(activity, "segments", None)

        if not activity_segments:
            return False

        if activity_segments.filter(
            id__in=user.segment_manager.values_list("id", flat=True)
        ).exists():
            return True

    return False


def user_can_review_activity(user, activity):
    if not user.has_perm('activities.api_review_activity'):
        return False

    return user_matches_review_scope(user, activity)
