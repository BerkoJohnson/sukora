"""Who is a PTA officer, and which PTA pages each one may open.

A PTA account is never a staff account. It has no staff role, so the mobile app
and Django Admin refuse it, and ``pta.middleware`` keeps it off every school page.
Owner (superuser) and staff accounts are never officers, so they cannot open the
PTA's books either.
"""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.views.decorators.cache import never_cache

from core.models import StaffRole, get_user_profile

from .models import PtaOfficer
from .services.officers import get_settings

Position = PtaOfficer.Position
CHAIRMAN = Position.CHAIRMAN
TREASURER = Position.TREASURER
SECRETARY = Position.SECRETARY


def may_be_pta_account(user) -> bool:
    """Rule out staff without a query, so staff pages do not get slower."""
    if not user or not user.is_authenticated or user.is_staff or user.is_superuser:
        return False
    profile = get_user_profile(user)
    return profile is None or profile.role == StaffRole.UNASSIGNED


def is_pta_account(user) -> bool:
    """True for anyone who holds or once held a PTA position."""
    return may_be_pta_account(user) and PtaOfficer.objects.filter(user=user).exists()


def officer_for(user):
    """Return the person's current PTA term, or None."""
    if not may_be_pta_account(user):
        return None
    return PtaOfficer.objects.filter(user=user, ended_on__isnull=True).first()


def officer_required(*positions):
    """Open a page to the named positions, or to every officer when none is named."""

    def decorator(view_func):
        @login_required
        @never_cache
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            officer = officer_for(request.user)
            if officer is None or (positions and officer.position not in positions):
                raise PermissionDenied("This page belongs to the PTA.")
            request.pta_officer = officer
            request.pta_books = get_settings()
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorator
