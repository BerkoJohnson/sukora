"""One place to read which year a class is in, and what comes after it.

``ClassGroup.school_level`` and ``grade_number`` are authoritative. Older SHS
classes may leave them blank and carry the year as the first digit of the name
(``2AS1``), so that digit is read only when no level is set.
"""

from typing import Iterable, NamedTuple, Optional

from django.db.models import Q

from core.models import (
    SCHOOL_LEVEL_GRADE_BOUNDS,
    SCHOOL_LEVEL_ORDER,
    SECONDARY_SCHOOL_LEVELS,
    AcademicTerm,
    ClassGroup,
    SchoolConfiguration,
    SchoolLevel,
    format_level_cohort_code,
)

# Where a level's last grade continues when the school also runs that level.
# JHS 3 is absent: SHS placement follows the BECE and needs a programme choice.
_CONTINUES_INTO = {
    SchoolLevel.KG.value: SchoolLevel.PRIMARY.value,
    SchoolLevel.PRIMARY.value: SchoolLevel.JHS.value,
}


class Cohort(NamedTuple):
    """One year of one school level, such as Primary 4 or SHTS 2."""

    school_level: str
    grade: int

    @property
    def code(self) -> str:
        return format_level_cohort_code(self.school_level, self.grade)

    @property
    def label(self) -> str:
        return str(AcademicTerm.LevelChoice(self.code).label)


def class_cohort(class_group: Optional[ClassGroup]) -> Optional[Cohort]:
    """Return the class's cohort, or None when its year cannot be determined."""

    if class_group is None:
        return None
    level = class_group.school_level or SchoolLevel.SHS.value
    grade = class_group.grade_number if class_group.school_level else None
    if grade is None and level == SchoolLevel.SHS:
        name = (class_group.name or "").strip()
        grade = int(name[0]) if name[:1] in {"1", "2", "3"} else None
    bounds = SCHOOL_LEVEL_GRADE_BOUNDS.get(level)
    if grade is None or bounds is None or not bounds[0] <= grade <= bounds[1]:
        return None
    return Cohort(str(level), grade)


def level_is_certain(class_group: ClassGroup) -> bool:
    """False for an unlabelled class in a school with no secondary level.

    There, "3 Gold" is not an old SHS 3 class, and treating it as one would
    mark its pupils as finished with school. Check this before moving students;
    it reads the school settings, so keep it out of per-student loops.
    """

    return bool(class_group.school_level) or bool(
        SECONDARY_SCHOOL_LEVELS.intersection(
            SchoolConfiguration.get_solo().enabled_levels
        )
    )


def school_cohorts(levels: Iterable[str]) -> list[Cohort]:
    """Every cohort of ``levels``, youngest first."""

    chosen = set(levels)
    return [
        Cohort(level, grade)
        for level in SCHOOL_LEVEL_ORDER
        if level in chosen
        for grade in range(
            SCHOOL_LEVEL_GRADE_BOUNDS[level][0],
            SCHOOL_LEVEL_GRADE_BOUNDS[level][1] + 1,
        )
    ]


def next_cohort(cohort: Cohort) -> Optional[Cohort]:
    """Return the following year, or None when the school career ends here."""

    if cohort.grade < SCHOOL_LEVEL_GRADE_BOUNDS[cohort.school_level][1]:
        return Cohort(cohort.school_level, cohort.grade + 1)
    following = _CONTINUES_INTO.get(cohort.school_level)
    if following and following in SchoolConfiguration.get_solo().enabled_levels:
        return Cohort(following, SCHOOL_LEVEL_GRADE_BOUNDS[following][0])
    return None


def promoted_class_name(
    name: str, source: Cohort, target: Cohort
) -> Optional[str]:
    """Return ``name`` moved from ``source`` to ``target``, keeping its suffix.

    ``1AS1`` becomes ``2AS1``, ``P4A`` becomes ``P5A`` and ``P6A`` becomes
    ``JHS1A``. None means the name does not start with the class's own year.
    """

    name = (name or "").strip()
    prefixes = [(source.code, target.code), (source.label, target.label)]
    if source.school_level == target.school_level:
        prefixes.append((str(source.grade), str(target.grade)))
    for old, new in prefixes:
        if name.upper().startswith(old.upper()):
            return f"{new}{name[len(old):]}"
    return None


def cohort_q(cohort: Cohort, class_path: str = "class_group") -> Q:
    """Match rows whose class is in ``cohort``, mirroring :func:`class_cohort`."""

    matches = Q(
        **{
            f"{class_path}__school_level": cohort.school_level,
            f"{class_path}__grade_number": cohort.grade,
        }
    )
    if cohort.school_level == SchoolLevel.SHS:
        matches |= (
            Q(**{f"{class_path}__school_level": ""})
            | Q(
                **{
                    f"{class_path}__school_level": SchoolLevel.SHS,
                    f"{class_path}__grade_number__isnull": True,
                }
            )
        ) & Q(**{f"{class_path}__name__startswith": str(cohort.grade)})
    return matches


def secondary_year_q(year: int, class_path: str = "class_group") -> Q:
    """Match SHS and SHTS classes in ``year``, which share dormitory form mixes."""

    matches = Q()
    for level in sorted(SECONDARY_SCHOOL_LEVELS):
        matches |= cohort_q(Cohort(str(level), year), class_path)
    return matches
