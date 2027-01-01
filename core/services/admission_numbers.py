"""The admission number given to the next new student (D44).

The school sets the format in Configuration. The next number follows the highest
one already used with the same beginning, so numbers brought in from a list or
typed by hand are never given out twice.
"""

from core.models import AcademicYear, SchoolConfiguration, Student

SEPARATOR = "-"


def current_admission_year():
    """The year the current academic year began, or None before one is set."""
    start = (
        AcademicYear.objects.filter(is_current=True)
        .values_list("start_date", flat=True)
        .first()
    )
    return start.year if start else None


def next_admission_number(configuration=None):
    """Return the next number, or "" when the school types its own."""
    school = configuration or SchoolConfiguration.get_solo()
    if not school.admission_number_auto:
        return ""
    year = current_admission_year()
    if school.admission_number_use_year and year is None:
        return ""

    parts = [school.admission_number_prefix]
    if school.admission_number_use_year:
        parts.append(str(year))
    beginning = "".join(f"{part}{SEPARATOR}" for part in parts if part)

    used = Student.all_objects.filter(
        admission_no__istartswith=beginning
    ).values_list("admission_no", flat=True)
    endings = (number[len(beginning):] for number in used)
    highest = max(
        (int(ending) for ending in endings if ending.isascii() and ending.isdigit()),
        default=0,
    )
    # With the year in the number, counting starts again at 1 each year, so the
    # starting number only counts in the year it was chosen.
    start = (
        school.admission_number_start
        if not school.admission_number_use_year
        or school.admission_number_start_year == year
        else 1
    )
    number = max(highest + 1, start)
    return f"{beginning}{number:0{school.admission_number_digits}d}"


def is_admission_number_taken(number):
    return Student.all_objects.filter(admission_no__iexact=number).exists()


def claim_admission_number(number):
    """Return ``number``, or the next free one if someone has just used it.

    Call this inside the transaction that saves the student. The lock makes two
    people saving at once take turns.
    """
    school = SchoolConfiguration.objects.select_for_update().filter(pk=1).first()
    if not is_admission_number_taken(number):
        return number
    return next_admission_number(school) or number
