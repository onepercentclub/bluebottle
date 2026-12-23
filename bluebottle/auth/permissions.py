def can_hijack(*, hijacker, hijacked):
    """
    OTP-verified superusers may impersonate active staff members,
    but not other superusers.
    """
    if not hijacked.is_active:
        return False
    if not hijacker.is_superuser:
        return False
    is_verified = getattr(hijacker, 'is_verified', None)
    if not is_verified or not is_verified():
        return False
    if hijacker.pk == hijacked.pk:
        return False
    if hijacked.is_superuser:
        return False
    return hijacked.is_staff


def can_login_as(*, impersonator, member):
    """
    Superusers may log in to the front-end as any other active member,
    including other superusers. Staff members with permission to change
    members may do so for regular (non-staff) members only.
    """
    if not impersonator.is_active or not member.is_active:
        return False
    if impersonator.pk == member.pk:
        return False
    if impersonator.is_superuser:
        return True
    return (
        impersonator.is_staff and
        not member.is_superuser and
        not member.is_staff and
        impersonator.has_perm('members.change_member')
    )
