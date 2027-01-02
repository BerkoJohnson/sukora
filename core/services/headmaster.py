"""Who has the final say in a school (D36).

The Headmaster makes the school's final decisions and the System Administrator
runs the system. A Headmaster can also do everything an administrator can. A
school that has not named a Headmaster keeps the older rule, where its
administrators decide.
"""

from django.core.exceptions import PermissionDenied

from core.models import StaffRole, UserProfile, get_user_profile

HEADMASTER_ACCOUNT_MESSAGE = (
    "Only a Headmaster can give or remove the Headmaster role, or change a "
    "Headmaster's account."
)
SUPERADMIN_ACCOUNT_MESSAGE = "Superadmin accounts must be managed by a superadmin."
PTA_ACCOUNT_MESSAGE = "PTA logins are managed on the PTA page, not with staff accounts."


def school_has_headmaster() -> bool:
    """Return True while someone who can sign in holds the Headmaster role."""
    return UserProfile.objects.filter(
        role=StaffRole.HEADMASTER, user__is_active=True
    ).exists()


def final_approver_role() -> str:
    """The role that approvals wait for, and whose holders are told about them."""
    return StaffRole.HEADMASTER if school_has_headmaster() else StaffRole.ADMIN


def final_approver_name() -> str:
    """How pages name the person an approval waits for."""
    return "the Headmaster" if school_has_headmaster() else "an administrator"


def is_headmaster(user) -> bool:
    profile = get_user_profile(user)
    return bool(profile and profile.role == StaffRole.HEADMASTER)


def has_final_say(user) -> bool:
    """Return True if ``user`` may make the decisions kept for the Headmaster."""
    if not user or not user.is_authenticated:
        return False
    profile = get_user_profile(user)
    return user.is_superuser or bool(profile and profile.has_final_say)


def lacks_final_say(user) -> bool:
    """Return True for an administrator whose school has a Headmaster."""
    profile = get_user_profile(user)
    return bool(
        profile and profile.role == StaffRole.ADMIN and not has_final_say(user)
    )


def require_final_say(user, action: str) -> None:
    if not has_final_say(user):
        raise PermissionDenied(f"Only the Headmaster can {action}.")


def can_give_second_approval(user, first_person) -> bool:
    """Whether ``user`` may be the second person on something already started.

    Nobody approves their own message or override. An administrator may be the
    second person for a Headmaster, or a school with one Headmaster could never
    finish what that Headmaster started.
    """
    return has_final_say(user) or (
        lacks_final_say(user)
        and first_person is not None
        and is_headmaster(first_person)
    )


def limit_to_second_approvals(user, queryset, first_person_field: str):
    """Leave an administrator only the items a Headmaster started."""
    if not lacks_final_say(user):
        return queryset
    return queryset.filter(
        **{f"{first_person_field}__profile__role": StaffRole.HEADMASTER}
    )


def can_manage_headmasters(user) -> bool:
    """Whether ``user`` may name a Headmaster or change a Headmaster's account.

    An administrator can name the first one only. A Headmaster whose account is
    switched off still counts, so switching it off does not reopen this.
    """
    if user.is_superuser:
        return True
    profile = get_user_profile(user)
    if profile is None:
        return False
    if profile.role == StaffRole.HEADMASTER:
        return True
    return (
        profile.role == StaffRole.ADMIN
        and not UserProfile.objects.filter(role=StaffRole.HEADMASTER).exists()
    )


def is_pta_login(target) -> bool:
    """True for a login that holds, or once held, a PTA position (D45)."""
    return target.pta_terms.exists()


def can_change_account(user, target) -> bool:
    """Whether ``user`` may edit, switch off, reset or delete ``target``."""
    # Nobody, not even the owner, may turn a PTA login into a staff login or set
    # its password here. The PTA's history would not show it.
    if is_pta_login(target):
        return False
    if user.is_superuser:
        return True
    if target.is_superuser:
        return False
    # Read the saved role: a form may already have changed the one in memory.
    holds_role = UserProfile.objects.filter(
        user_id=target.pk, role=StaffRole.HEADMASTER
    ).exists()
    return not holds_role or can_manage_headmasters(user)


def require_account_change(user, *, target=None, new_role=None) -> None:
    """Refuse a change that would let an administrator take over the role."""
    if target is not None and not can_change_account(user, target):
        if is_pta_login(target):
            raise PermissionDenied(PTA_ACCOUNT_MESSAGE)
        raise PermissionDenied(
            SUPERADMIN_ACCOUNT_MESSAGE
            if target.is_superuser
            else HEADMASTER_ACCOUNT_MESSAGE
        )
    if new_role == StaffRole.HEADMASTER and not can_manage_headmasters(user):
        raise PermissionDenied(HEADMASTER_ACCOUNT_MESSAGE)
