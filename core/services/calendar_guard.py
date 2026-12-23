"""Calendar governance for operational records.

Every attendance, exeat, discipline, and parent-communication record must be
anchored to the school's active academic year and term. These helpers are kept
in one place so model validation, services, and management commands all apply
the same rule and produce the same actionable error.
"""

from django.core.exceptions import ValidationError

from core.models import AcademicTerm, AcademicYear


NO_ACTIVE_YEAR_MESSAGE = (
    "Operational Lock: No Academic Year is currently active. All attendance, "
    "exeat, discipline, and parent communication records require an active "
    "academic year."
)
NO_ACTIVE_TERM_MESSAGE = (
    "Operational Lock: Academic Year '{year}' is active, but no active Academic "
    "Term was found. Please activate the current term before logging records."
)
INACTIVE_TERM_MESSAGE = (
    "Cannot log records against an inactive or closed academic term/year."
)


def get_active_academic_year():
    """Return the active academic year or raise an operational-lock error."""

    active_year = AcademicYear.objects.filter(is_current=True).first()
    if active_year is None:
        raise ValidationError(NO_ACTIVE_YEAR_MESSAGE)
    return active_year


def active_academic_terms():
    """Return every active term or semester, newest first.

    Levels may follow different calendars, so several can be active at once.
    Starting a new year leaves the old year's terms marked current, so those
    count only when the current year has none; then the newest is used alone.
    """

    terms = list(
        AcademicTerm.objects.filter(is_current=True)
        .select_related("academic_year")
        .order_by("-start_date")
    )
    return [term for term in terms if term.academic_year.is_current] or terms[:1]


def describe_terms(terms):
    """Name terms together, e.g. "2026/2027 Academic Year - Term 1 [Primary]"."""

    if not terms:
        return ""
    levels_by_term = {}
    for term in terms:
        levels = levels_by_term.setdefault(term.get_term_display(), [])
        if term.level != AcademicTerm.LevelChoice.ALL:
            levels.append(term.get_level_display())
    names = [
        f"{name} [{', '.join(levels)}]" if levels else name
        for name, levels in levels_by_term.items()
    ]
    return f"{terms[0].academic_year.name} - {', '.join(names)}"


def term_for_student(student, terms):
    """Pick the student's own term from ``terms``, or None when it is empty.

    The class year's term is preferred, then the school level's, then an ``ALL``
    term, and finally the first term.
    """

    term_by_level = {term.level: term for term in terms}
    level = getattr(student, "level", None)
    if level == AcademicTerm.LevelChoice.ALL:
        level = None
    for choice in (
        level,
        getattr(student, "school_level", None),
        AcademicTerm.LevelChoice.ALL,
    ):
        if choice and choice in term_by_level:
            return term_by_level[choice]
    return next(iter(terms), None)


def get_active_academic_term(student=None):
    """Resolve the active term, preferring the student's form-level calendar.

    A school using a Double Track calendar may have separate current terms for
    SHS 1, SHS 2, and SHS 3. This keeps an exeat or conduct record on the same
    calendar as the student it belongs to instead of arbitrarily choosing the
    first active term.
    """

    active_year = get_active_academic_year()
    term = term_for_student(
        student,
        list(
            AcademicTerm.objects.filter(
                academic_year=active_year,
                is_current=True,
            ).select_related("academic_year")
        ),
    )
    if term is None:
        raise ValidationError(
            NO_ACTIVE_TERM_MESSAGE.format(year=active_year.name)
        )
    return term


def assert_active_term(term):
    """Validate that ``term`` belongs to the currently active year."""

    if term is None:
        raise ValidationError(INACTIVE_TERM_MESSAGE)
    if not term.is_current or not term.academic_year.is_current:
        raise ValidationError({"academic_term": INACTIVE_TERM_MESSAGE})
    return term


def resolve_operational_term(instance, *, student=None, field="academic_term"):
    """Bind the active term to ``instance`` when missing, otherwise validate it.

    ``instance`` must expose an ``academic_term`` foreign key and an
    ``academic_term_id`` attribute. The resolved term is assigned back to the
    instance so the caller can persist it alongside the rest of the record.
    """

    if not getattr(instance, f"{field}_id", None):
        term = get_active_academic_term(student)
        setattr(instance, field, term)
        return term

    term = getattr(instance, field)
    try:
        return assert_active_term(term)
    except ValidationError as error:
        # Attach the error to the model field so form and API validation can
        # present it next to the calendar selector rather than as a generic
        # non-field error.
        raise ValidationError({field: error.messages[0]}) from error
