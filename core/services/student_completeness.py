from core.forms import StudentRegistrationForm
from core.models import Student


_STUDENT_MODEL_FIELDS = {
    model_field.name: model_field for model_field in Student._meta.fields
}
REQUIRED_STUDENT_INFORMATION_FIELDS = tuple(
    _STUDENT_MODEL_FIELDS[name]
    for name, form_field in StudentRegistrationForm.base_fields.items()
    if form_field.required and name in _STUDENT_MODEL_FIELDS
)


def student_information_completeness_percentage(student):
    """Return the percentage of required registration fields populated."""
    if not REQUIRED_STUDENT_INFORMATION_FIELDS:
        return 100

    completed_fields = 0
    for model_field in REQUIRED_STUDENT_INFORMATION_FIELDS:
        value = getattr(student, model_field.attname, None)
        if isinstance(value, str):
            completed_fields += bool(value.strip())
        else:
            completed_fields += value is not None

    return round(completed_fields * 100 / len(REQUIRED_STUDENT_INFORMATION_FIELDS))
