"""Test helpers for building valid operational data.

These helpers live outside the ``test*.py`` discovery pattern so they can be
imported by both unit tests and API tests without being collected themselves.
"""

from datetime import timedelta

from django.utils import timezone

from core.models import AcademicTerm, AcademicYear


def create_active_calendar(
    *,
    start_date=None,
    end_date=None,
    term=None,
    level=None,
):
    """Create and activate a year/term pair for operational record tests."""

    start_date = start_date or timezone.localdate()
    end_date = end_date or (start_date + timedelta(days=300))
    academic_year = AcademicYear.objects.create(
        start_date=start_date,
        end_date=end_date,
        is_current=True,
    )
    academic_term = AcademicTerm.objects.create(
        academic_year=academic_year,
        term=term or AcademicTerm.TermChoice.TERM_1,
        level=level or AcademicTerm.LevelChoice.ALL,
        start_date=start_date,
        end_date=min(end_date, start_date + timedelta(days=90)),
        is_current=True,
    )
    return academic_year, academic_term


def ensure_active_calendar(**kwargs):
    """Return the active year/term pair, creating one only when none exists.

    Saving an operational record (exeat, attendance, discipline, parent
    communication) resolves the active calendar through
    ``core.services.calendar_guard``, so every school fixture needs one. A test
    that builds its own dated calendar *before* calling a shared factory keeps
    it: this returns the existing pair instead of adding a second one, which
    would otherwise change year/term listings and deactivate the fixture the
    test still references.
    """

    active_year = AcademicYear.objects.filter(is_current=True).first()
    if active_year is not None:
        active_term = AcademicTerm.objects.filter(
            academic_year=active_year,
            is_current=True,
        ).first()
        if active_term is not None:
            return active_year, active_term
    return create_active_calendar(**kwargs)
