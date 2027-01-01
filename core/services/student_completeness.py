from core.forms import StudentRegistrationForm
from core.models import BASIC_SCHOOL_LEVELS, Student


_STUDENT_MODEL_FIELDS = {
    model_field.name: model_field for model_field in Student._meta.fields
}
_SECONDARY_ONLY_FIELDS = {"programme", "index_number"}
REQUIRED_STUDENT_INFORMATION_FIELDS = tuple(
    _STUDENT_MODEL_FIELDS[name]
    for name, form_field in StudentRegistrationForm.base_fields.items()
    # The model lets these be blank for basic-level students only, so they still
    # count as required information for everyone else.
    if (form_field.required or name in _SECONDARY_ONLY_FIELDS)
    and name in _STUDENT_MODEL_FIELDS
)


def _is_basic_level(student):
    class_group = getattr(student, "class_group", None)
    return getattr(class_group, "school_level", None) in BASIC_SCHOOL_LEVELS


def student_information_completeness_percentage(student, *, uses_programmes=True):
    """Return the percentage of required registration fields populated.

    Pass ``uses_programmes=False`` for a school with no SHS or SHTS level.
    """
    if not REQUIRED_STUDENT_INFORMATION_FIELDS:
        return 100

    completed_fields = 0
    expected_fields = 0
    for model_field in REQUIRED_STUDENT_INFORMATION_FIELDS:
        value = getattr(student, model_field.attname, None)
        if (
            model_field.name in _SECONDARY_ONLY_FIELDS
            and not value
            and (not uses_programmes or _is_basic_level(student))
        ):
            continue
        expected_fields += 1
        if isinstance(value, str):
            completed_fields += bool(value.strip())
        else:
            completed_fields += value is not None

    return round(completed_fields * 100 / expected_fields)
