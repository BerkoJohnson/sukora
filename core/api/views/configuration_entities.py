"""Admin-only CRUD for the configuration records managed by the web hub."""
from __future__ import annotations

from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.forms.models import model_to_dict

from core.api.base import (
    APIError,
    NotFound,
    api_endpoint,
    idempotent,
    paginate,
    parse_json,
    success,
)
from core.forms import (
    AcademicPeriodForm,
    AcademicTermForm,
    AcademicYearForm,
    CampusForm,
    ClassGroupForm,
    DisciplinaryCodeForm,
    DormitoryForm,
    DormitoryRoomForm,
    ExeatCategoryForm,
    HouseForm,
    ProgrammeForm,
)
from core.models import (
    AcademicPeriod,
    AcademicTerm,
    AcademicYear,
    Campus,
    ClassGroup,
    ConfigurationAuditLog,
    DisciplinaryCode,
    Dormitory,
    DormitoryRoom,
    ExeatCategory,
    House,
    Programme,
    SchoolConfiguration,
    StaffRole,
    Student,
)


_ENTITY_FORMS = {
    "year": (AcademicYear, AcademicYearForm),
    "term": (AcademicTerm, AcademicTermForm),
    "period": (AcademicPeriod, AcademicPeriodForm),
    "programme": (Programme, ProgrammeForm),
    "house": (House, HouseForm),
    "campus": (Campus, CampusForm),
    "dormitory": (Dormitory, DormitoryForm),
    "room": (DormitoryRoom, DormitoryRoomForm),
    "classgroup": (ClassGroup, ClassGroupForm),
    "exeat_category": (ExeatCategory, ExeatCategoryForm),
    "disciplinary_code": (DisciplinaryCode, DisciplinaryCodeForm),
}

_RESPONSE_FIELDS = {
    "year": ("name", "start_date", "end_date", "is_current"),
    "term": (
        "academic_year_id",
        "term",
        "level",
        "start_date",
        "end_date",
        "is_current",
    ),
    "period": (
        "academic_year_id",
        "academic_term_id",
        "name",
        "period_type",
        "start_date",
        "end_date",
        "applies_to_level",
        "is_active",
        "is_current",
    ),
    "programme": ("name", "code"),
    "house": ("name", "display_order", "motto"),
    "campus": (
        "name",
        "code",
        "address",
        "contact",
        "residency_mode",
        "is_main",
        "is_active",
    ),
    "dormitory": ("house_id", "name", "gender", "capacity"),
    "room": ("dormitory_id", "name", "capacity"),
    "classgroup": ("name", "programme_id"),
    "exeat_category": (
        "code",
        "name",
        "description",
        "allows_restricted_override",
        "maximum_duration_hours",
        "guardian_consent_required",
        "is_active",
    ),
    "disciplinary_code": (
        "code",
        "name",
        "severity",
        "default_action",
        "description",
        "is_active",
    ),
}


_ENTITY_FEATURES = {
    "house": "boarding_management",
    "dormitory": "boarding_management",
    "room": "boarding_management",
    "exeat_category": "movement_safety",
    "disciplinary_code": "student_welfare",
    "period": "academic_features",
}


def _entity_config(entity):
    try:
        config = _ENTITY_FORMS[entity]
    except KeyError as error:
        raise NotFound("The requested configuration entity does not exist.") from error
    if entity == "programme" and not SchoolConfiguration.get_solo().has_secondary_levels:
        raise APIError(
            "feature_unavailable",
            "Only schools with an SHS or SHTS level use programmes.",
            status=403,
        )
    required_feature = _ENTITY_FEATURES.get(entity)
    if required_feature:
        from tenancy.entitlements import (
            feature_enabled,
            feature_fits_school_level,
            feature_unavailable_message,
        )

        if not feature_fits_school_level(required_feature):
            raise APIError(
                "feature_unavailable",
                feature_unavailable_message(required_feature),
                status=403,
            )
        if not feature_enabled(required_feature):
            raise APIError(
                "feature_unavailable",
                "This school's subscription does not include this feature.",
                status=403,
            )
    return config


def _serialize(entity, instance):
    values = {}
    for field in _RESPONSE_FIELDS[entity]:
        value = getattr(instance, field)
        if hasattr(value, "isoformat"):
            value = value.isoformat()
        elif value is not None and field.endswith("_id"):
            value = str(value)
        values[field] = value
    values.update({"id": str(instance.pk), "label": str(instance)})
    if entity == "term":
        values["term_display"] = instance.get_term_display()
        values["level_display"] = instance.get_level_display()
        values["academic_year"] = instance.academic_year.name
    elif entity == "dormitory":
        values["gender_display"] = instance.get_gender_display()
    elif entity == "period":
        values["period_type_display"] = instance.get_period_type_display()
        values["applies_to_level_display"] = instance.get_applies_to_level_display()
    elif entity == "exeat_category":
        values["allows_restricted_override"] = bool(
            instance.allows_restricted_override
        )
    elif entity == "disciplinary_code":
        values["severity_display"] = instance.get_severity_display()
    elif entity == "classgroup":
        values.update(
            {
                "school_level": instance.school_level,
                "grade_number": instance.grade_number,
                "stream": instance.stream,
                "campus_id": str(instance.campus_id) if instance.campus_id else None,
            }
        )
    return values


def _classgroup_aliases(payload):
    payload = dict(payload)
    if "form_level" in payload and "grade_number" not in payload:
        payload["grade_number"] = payload.pop("form_level")
        payload.setdefault("school_level", "SHS")
    if "division" in payload and "stream" not in payload:
        payload["stream"] = payload.pop("division")
    return payload


def _form_errors(form):
    return {
        field: [str(error) for error in errors]
        for field, errors in form.errors.items()
    }


def _form_data(payload, form_class, instance):
    probe_form = (
        form_class(instance=instance) if instance is not None else form_class()
    )
    allowed = set(probe_form.fields.keys())
    unexpected = set(payload) - allowed
    if unexpected:
        raise APIError(
            "validation_error",
            "Remove fields that are not editable for this configuration entity.",
            fields={
                field: ["This field cannot be changed here."]
                for field in sorted(unexpected)
            },
        )
    initial = {}
    if instance is not None:
        initial.update(model_to_dict(instance, fields=form_class.Meta.fields))
        for field_name, field in probe_form.fields.items():
            if field_name not in initial:
                if field_name in probe_form.initial:
                    initial[field_name] = probe_form.initial[field_name]
                elif field.initial is not None:
                    initial[field_name] = field.initial
    initial.update(payload)
    return initial


def _audit_entity(request, entity, instance, *, created):
    ConfigurationAuditLog.objects.create(
        actor=request.api_user,
        event=(
            ConfigurationAuditLog.Event.ACADEMIC_TERM_CHANGED
            if entity == "term"
            else ConfigurationAuditLog.Event.CONFIGURATION_ENTITY_CHANGED
        ),
        description=(
            f"{entity.replace('classgroup', 'class group').title()} saved: {instance}."
        ),
        details={
            "entity": entity,
            "entity_id": str(instance.pk),
            "action": "create" if created else "update",
        },
    )


@api_endpoint(["GET", "POST"], roles=(StaffRole.ADMIN,))
@idempotent
def configuration_entities(request, entity):
    model, form_class = _entity_config(entity)
    if request.method == "GET":
        queryset = model.objects.all()
        if entity == "term":
            queryset = queryset.select_related("academic_year")
        elif entity == "period":
            queryset = queryset.select_related("academic_year", "academic_term")
        elif entity == "dormitory":
            queryset = queryset.select_related("house")
        elif entity == "room":
            queryset = queryset.select_related("dormitory", "dormitory__house")
        elif entity == "classgroup":
            queryset = queryset.select_related("programme")
        items, pagination = paginate(
            request,
            queryset,
            lambda instance: _serialize(entity, instance),
        )
        return success(request, items, pagination=pagination)

    payload = parse_json(request)
    if entity == "classgroup":
        payload = _classgroup_aliases(payload)
    data = _form_data(payload, form_class, None)
    form = form_class(data)
    if not form.is_valid():
        raise APIError(
            "validation_error",
            "Correct the configuration details and try again.",
            fields=_form_errors(form),
        )
    with transaction.atomic():
        instance = form.save()
        _audit_entity(request, entity, instance, created=True)
    return success(request, _serialize(entity, instance), status=201)


@api_endpoint(["PATCH"], roles=(StaffRole.ADMIN,))
def update_configuration_entity(request, entity, entity_id):
    model, form_class = _entity_config(entity)
    instance = model.objects.filter(pk=entity_id).first()
    if instance is None:
        raise NotFound()
    payload = parse_json(request)
    if not payload:
        raise APIError(
            "validation_error",
            "Provide at least one configuration field to update.",
            fields={"non_field_errors": ["The request body cannot be empty."]},
        )
    if entity == "classgroup":
        payload = _classgroup_aliases(payload)
    form = form_class(_form_data(payload, form_class, instance), instance=instance)
    if not form.is_valid():
        raise APIError(
            "validation_error",
            "Correct the configuration details and try again.",
            fields=_form_errors(form),
        )
    with transaction.atomic():
        instance = form.save()
        _audit_entity(request, entity, instance, created=False)
    return success(request, _serialize(entity, instance))


def _delete_blockers(entity, instance):
    blockers = []
    if entity == "campus":
        for relation, label in (
            (instance.class_groups, "class group(s)"),
            (instance.houses, "house(s)"),
            (instance.students, "student(s)"),
            (instance.admission_applications, "admission application(s)"),
            (instance.staff_profiles, "staff profile(s)"),
            (instance.sms_campaigns, "guardian SMS campaign(s)"),
            (instance.fee_payments, "fee payment(s)"),
            (instance.fee_refunds, "fee refund(s)"),
            (instance.cash_closings, "daily cash closing(s)"),
        ):
            count = relation.count()
            if count:
                blockers.append(f"{count} {label}")
    elif entity == "house":
        dormitory_count = instance.dormitories.count()
        student_count = instance.students.count()
        if dormitory_count:
            blockers.append(f"{dormitory_count} dormitory block(s)")
        if student_count:
            blockers.append(f"{student_count} assigned student(s)")
    elif entity == "dormitory":
        room_count = instance.rooms.count()
        student_count = instance.boarders.count()
        if room_count:
            blockers.append(f"{room_count} room(s)")
        if student_count:
            blockers.append(f"{student_count} assigned student(s)")
    elif entity == "room":
        student_count = instance.students.count()
        if student_count:
            blockers.append(f"{student_count} assigned student(s)")
    elif entity == "programme":
        class_count = instance.classes.count()
        student_count = instance.students.count()
        if class_count:
            blockers.append(f"{class_count} class group(s)")
        if student_count:
            blockers.append(f"{student_count} assigned student(s)")
    elif entity == "classgroup":
        student_count = instance.students.count()
        if student_count:
            blockers.append(f"{student_count} assigned student(s)")
    elif entity == "year":
        term_count = instance.terms.count()
        period_count = instance.academic_periods.count()
        if term_count:
            blockers.append(f"{term_count} term(s)")
        if period_count:
            blockers.append(f"{period_count} calendar period(s)")
        if instance.is_current:
            blockers.append("the active academic year")
    elif entity == "term":
        for relation, label in (
            (instance.academic_periods, "calendar period(s)"),
            (instance.fee_prices, "fee price(s)"),
            (instance.fee_bills, "fee bill(s)"),
        ):
            count = relation.count()
            if count:
                blockers.append(f"{count} {label}")
        if instance.is_current:
            blockers.append("the active term")
    elif entity == "exeat_category":
        exeat_count = instance.exeats.count()
        if exeat_count:
            blockers.append(f"{exeat_count} exeat record(s)")
    return blockers


def _still_in_use(blockers):
    return APIError(
        "configuration_entity_in_use",
        "This configuration record is still in use.",
        status=409,
        fields={"blockers": blockers},
    )


@api_endpoint(["DELETE"], roles=(StaffRole.ADMIN,))
def delete_configuration_entity(request, entity, entity_id):
    model, _form_class = _entity_config(entity)
    instance = model.objects.filter(pk=entity_id).first()
    if instance is None:
        raise NotFound()
    blockers = _delete_blockers(entity, instance)
    if blockers:
        raise _still_in_use(blockers)
    label = str(instance)
    entity_id = str(instance.pk)
    try:
        with transaction.atomic():
            instance.delete()
            ConfigurationAuditLog.objects.create(
                actor=request.api_user,
                event=ConfigurationAuditLog.Event.CONFIGURATION_ENTITY_CHANGED,
                description=(
                    f"{entity.replace('classgroup', 'class group').title()} removed: {label}."
                ),
                details={"entity": entity, "entity_id": entity_id, "action": "remove"},
            )
    except ProtectedError as error:
        raise _still_in_use(["other school records"]) from error
    return success(request, {"id": entity_id, "deleted": True})
