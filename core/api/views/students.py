"""Student registry, lookup, photos, and ID-card metadata."""
from __future__ import annotations

import mimetypes
import hashlib
import logging
import uuid

from django.conf import settings
from django.core import signing
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Q
from django.http import FileResponse, HttpResponse
from django.urls import reverse
from django.utils import timezone

from core.api.base import (
    APIError,
    Conflict,
    NotFound,
    api_endpoint,
    apply_ordering,
    idempotent,
    paginate,
    parse_json,
    success,
)
from core.api.serializers import (
    class_group_payload,
    dormitory_payload,
    exeat_summary,
    house_payload,
    programme_payload,
    public_qr_url,
    room_payload,
    student_detail,
    student_summary,
)
from core.forms import (
    StudentPromotionForm,
    StudentRegistrationForm,
    StudentRosterUploadForm,
    available_dormitory_rooms,
)
from core.models import (
    AuditEvent,
    ClassGroup,
    DORMITORY_GENDER_BY_STUDENT_GENDER,
    Dormitory,
    DormitoryRoom,
    Exeat,
    Guardian,
    House,
    Programme,
    SchoolConfiguration,
    STUDENT_ID_LAYOUT_CHOICES,
    StaffRole,
    Student,
    StudentIDExport,
)
from core.permissions import (
    ROOM_ALLOCATION_ROLES,
    STUDENT_MANAGEMENT_ROLES,
    STUDENT_RECORD_ROLES,
    STUDENT_REGISTRY_ROLES,
    filter_queryset_by_campus,
    filter_queryset_by_house,
    filter_queryset_by_student_campus,
    get_academic_school_wide_roles,
    get_campus_scope,
)
from core.services.student_import import (
    commit_student_roster,
    validate_student_roster,
)
from core.services.student_progression import (
    promote_student_cohort,
    student_cohort_digest,
)

logger = logging.getLogger(__name__)

STUDENT_FILTER_ORDERING = {
    "full_name",
    "admission_no",
    "created_at",
    "updated_at",
    "class_group__name",
    "house__name",
}


def _student_queryset():
    return Student.objects.select_related(
        "programme",
        "house",
        "dormitory",
        "room",
        "class_group",
        "guardian",
        "secondary_guardian",
    ).annotate(
        _has_active_exeat=Exists(
            Exeat.objects.filter(student=OuterRef("pk"), is_active=True)
        )
    )


def _scoped_student_base(user, queryset=None):
    base_qs = Student.objects.all() if queryset is None else queryset
    return filter_queryset_by_house(
        user,
        base_qs,
        "house_id",
        school_wide_roles=get_academic_school_wide_roles(),
    )


def _scoped_students(user):
    return _scoped_student_base(user, queryset=_student_queryset())


def _apply_filters(request, queryset):
    query = (request.GET.get("q") or "").strip()
    if query:
        queryset = queryset.filter(
            Q(full_name__icontains=query)
            | Q(admission_no__icontains=query)
            | Q(index_number__icontains=query)
        )
    for param, field in (
        ("campus_id", "campus_id"),
        ("house_id", "house_id"),
        ("dormitory_id", "dormitory_id"),
        ("class_group_id", "class_group_id"),
        ("programme_id", "programme_id"),
        ("status", "status"),
        ("residency", "residency"),
        ("gender", "gender"),
    ):
        value = (request.GET.get(param) or "").strip()
        if not value:
            continue
        if param.endswith("_id"):
            try:
                uuid.UUID(value)
            except ValueError:
                raise APIError(
                    "invalid_filter",
                    f"{param} must be a UUID.",
                )
        queryset = queryset.filter(**{field: value})

    has_active = (request.GET.get("has_active_exeat") or "").strip().lower()
    if has_active in {"1", "true", "yes"}:
        queryset = queryset.filter(_has_active_exeat=True)
    elif has_active in {"0", "false", "no"}:
        queryset = queryset.filter(_has_active_exeat=False)
    return queryset


@api_endpoint(["GET"], roles=STUDENT_RECORD_ROLES)
def students(request):
    queryset = _apply_filters(request, _scoped_students(request.api_user))
    queryset = apply_ordering(
        request,
        queryset,
        STUDENT_FILTER_ORDERING,
        default="full_name",
    )
    items, pagination = paginate(
        request, queryset, lambda student: student_summary(request, student)
    )
    return success(request, items, pagination=pagination)


def _student_registration_form(request, instance=None):
    if request.content_type == "application/json":
        payload = parse_json(request)
        files = request.FILES
    elif request.content_type.startswith("multipart/form-data"):
        payload = request.POST
        files = request.FILES
    else:
        raise APIError(
            "unsupported_media_type",
            "Use application/json or multipart/form-data.",
            status=415,
        )

    upload_limit = getattr(settings, "API_MAX_UPLOAD_BYTES", 10 * 1024 * 1024)
    oversized = {
        field: ["The uploaded file exceeds the API size limit."]
        for field, uploaded_file in files.items()
        if uploaded_file.size > upload_limit
    }
    if oversized:
        raise APIError(
            "upload_too_large",
            "One or more uploaded files exceed the API size limit.",
            status=413,
            fields=oversized,
        )

    if instance is not None:
        initial_form = StudentRegistrationForm(instance=instance)
        merged_payload = initial_form.initial.copy()
        merged_payload.update(payload)
        payload = merged_payload

    form = StudentRegistrationForm(
        data=payload,
        files=files,
        instance=instance,
        actor=request.api_user,
    )
    if not form.is_valid():
        raise APIError(
            "validation_error",
            "Correct the student fields and try again.",
            fields={
                field: [str(error) for error in errors]
                for field, errors in form.errors.items()
            },
        )
    return form


def _student_audit_snapshot(student):
    return {
        "admission_no": student.admission_no,
        "index_number": student.index_number,
        "full_name": student.full_name,
        "gender": student.gender,
        "date_of_birth": student.date_of_birth.isoformat()
        if student.date_of_birth
        else None,
        "programme_id": str(student.programme_id) if student.programme_id else None,
        "class_group_id": (
            str(student.class_group_id) if student.class_group_id else None
        ),
        "residency": student.residency,
        "house_id": str(student.house_id) if student.house_id else None,
        "dormitory_id": str(student.dormitory_id) if student.dormitory_id else None,
        "room_id": str(student.room_id) if student.room_id else None,
        "status": student.status,
        "guardian_id": str(student.guardian_id) if student.guardian_id else None,
        "secondary_guardian_id": (
            str(student.secondary_guardian_id)
            if student.secondary_guardian_id
            else None
        ),
    }


def _save_student_form(request, form, *, existing_student=None, before=None):
    before = (
        before
        if before is not None
        else (
            _student_audit_snapshot(existing_student)
            if existing_student is not None
            else None
        )
    )

    try:
        with transaction.atomic():
            student = form.save()
            AuditEvent.record(
                actor=request.api_user,
                action=AuditEvent.Action.ADMIN_EDIT,
                target_type="Student",
                target_id=student.pk,
                summary=(
                    f"Updated student {student.full_name}."
                    if existing_student is not None
                    else f"Registered student {student.full_name}."
                ),
                before=before,
                after=_student_audit_snapshot(student),
                metadata={
                    "source": (
                        "mobile_student_edit"
                        if existing_student is not None
                        else "mobile_student_registration"
                    )
                },
            )
    except IntegrityError as error:
        raise Conflict(
            "A student identifier was just used by another record. "
            "Refresh the registry and check admission and index numbers.",
            code="student_identifier_conflict",
        ) from error
    except ValidationError as error:
        raise APIError(
            "validation_error",
            "The student record could not be saved.",
            fields=getattr(
                error,
                "message_dict",
                {"non_field_errors": [str(message) for message in error.messages]},
            ),
        ) from error

    return student


@api_endpoint(["POST"], roles=STUDENT_MANAGEMENT_ROLES)
@idempotent
def register_student(request):
    """Create a student through the same validated form used by the school UI."""
    form = _student_registration_form(request)
    student = _save_student_form(request, form)
    student = _student_queryset().filter(pk=student.pk).first()
    return success(request, student_detail(request, student), status=201)


@api_endpoint(["POST"], roles=STUDENT_REGISTRY_ROLES)
@idempotent
def update_student(request, student_id):
    student = _student_queryset().filter(pk=student_id).first()
    if student is None:
        raise NotFound("That student was not found.")

    before = _student_audit_snapshot(student)
    form = _student_registration_form(request, instance=student)
    student = _save_student_form(
        request,
        form,
        existing_student=student,
        before=before,
    )
    student = _student_queryset().filter(pk=student.pk).first()
    return success(request, student_detail(request, student))


def _promotion_form(request):
    payload = parse_json(request)
    form = StudentPromotionForm(data=payload)
    if not form.is_valid():
        raise APIError(
            "validation_error",
            "Correct the student progression fields and try again.",
            fields={
                field: [str(error) for error in errors]
                for field, errors in form.errors.items()
            },
        )
    return form, payload


@api_endpoint(["POST"], roles=STUDENT_MANAGEMENT_ROLES)
def preview_student_progression(request):
    form, _payload = _promotion_form(request)
    year = form.cleaned_data["academic_year"]
    source_class = form.cleaned_data["source_class"]
    target_class = form.cleaned_data["target_class"]
    cohort = list(
        _student_queryset()
        .filter(
            class_group=source_class,
            status=Student.EnrollmentStatus.ENROLLED,
        )
        .order_by("full_name", "admission_no")
    )
    cohort_digest = student_cohort_digest(cohort)
    preview_token = signing.dumps(
        {
            "academic_year": str(year.pk),
            "source_class": str(source_class.pk),
            "target_class": str(target_class.pk),
            "cohort_digest": cohort_digest,
            "user": str(request.api_user.pk),
        },
        salt="core.student_promotion_preview",
    )
    return success(
        request,
        {
            "academic_year": {"id": str(year.pk), "name": year.name},
            "source_class": {
                "id": str(source_class.pk),
                "name": source_class.name,
            },
            "target_class": {
                "id": str(target_class.pk),
                "name": target_class.name,
            },
            "student_count": len(cohort),
            "students": [
                {
                    "id": str(student.pk),
                    "admission_no": student.admission_no,
                    "index_number": student.index_number,
                    "full_name": student.full_name,
                }
                for student in cohort
            ],
            "preview_token": preview_token,
            "preview_expires_in_seconds": 20 * 60,
        },
    )


@api_endpoint(["POST"], roles=STUDENT_MANAGEMENT_ROLES)
@idempotent
def confirm_student_progression(request):
    form, payload = _promotion_form(request)
    year = form.cleaned_data["academic_year"]
    source_class = form.cleaned_data["source_class"]
    target_class = form.cleaned_data["target_class"]
    preview_token = payload.get("preview_token")
    if not isinstance(preview_token, str):
        raise APIError(
            "promotion_preview_invalid",
            "Preview the student cohort before confirming progression.",
            status=409,
        )
    preview_token = preview_token.strip()
    try:
        preview = signing.loads(
            preview_token,
            salt="core.student_promotion_preview",
            max_age=20 * 60,
        )
    except signing.SignatureExpired as error:
        raise APIError(
            "promotion_preview_expired",
            "The progression preview expired. Preview the cohort again before confirming.",
            status=409,
        ) from error
    except signing.BadSignature as error:
        raise APIError(
            "promotion_preview_invalid",
            "Preview the student cohort before confirming progression.",
            status=409,
        ) from error

    expected_cohort_digest = (
        preview.get("cohort_digest") if isinstance(preview, dict) else None
    )
    if (
        not isinstance(preview, dict)
        or preview.get("academic_year") != str(year.pk)
        or preview.get("source_class") != str(source_class.pk)
        or preview.get("target_class") != str(target_class.pk)
        or preview.get("user") != str(request.api_user.pk)
        or not isinstance(expected_cohort_digest, str)
    ):
        raise APIError(
            "promotion_preview_invalid",
            "The progression preview does not match this user and cohort.",
            status=409,
        )

    try:
        with transaction.atomic():
            promoted_count = promote_student_cohort(
                academic_year=year,
                source_class=source_class,
                target_class=target_class,
                actor=request.api_user,
                expected_cohort_digest=expected_cohort_digest,
            )
            AuditEvent.record(
                actor=request.api_user,
                action=AuditEvent.Action.ADMIN_EDIT,
                target_type="StudentCohort",
                target_id=source_class.pk,
                summary=(
                    f"Progressed {promoted_count} student(s) from "
                    f"{source_class.name} to {target_class.name}."
                ),
                after={
                    "academic_year_id": str(year.pk),
                    "source_class_id": str(source_class.pk),
                    "target_class_id": str(target_class.pk),
                    "promoted_count": promoted_count,
                    "cohort_digest": expected_cohort_digest,
                },
                metadata={"source": "mobile_student_progression"},
            )
    except ValueError as error:
        raise Conflict(str(error), code="student_progression_conflict") from error

    return success(request, {"promoted_count": promoted_count})


def _roster_file_digest(uploaded_file):
    uploaded_file.seek(0)
    digest = hashlib.sha256()
    for chunk in uploaded_file.chunks():
        digest.update(chunk)
    uploaded_file.seek(0)
    return digest.hexdigest()


def _roster_preview_payload(validation):
    errors = validation.errors
    return {
        "valid": validation.is_valid,
        "row_count": validation.row_count,
        "headers": validation.headers,
        "sample_rows": validation.sample_rows,
        "errors": errors[:200],
        "error_count": len(errors),
        "omitted_error_count": max(len(errors) - 200, 0),
    }


def _roster_upload_form(request):
    if not request.content_type.startswith("multipart/form-data"):
        raise APIError(
            "unsupported_media_type",
            "Roster files must be uploaded as multipart/form-data.",
            status=415,
        )
    form = StudentRosterUploadForm(request.POST, request.FILES)
    if not form.is_valid():
        raise APIError(
            "validation_error",
            "Upload a valid CSV or XLSX roster file.",
            fields={
                field: [str(error) for error in errors]
                for field, errors in form.errors.items()
            },
        )
    uploaded_file = form.cleaned_data["roster_file"]
    api_limit = getattr(settings, "API_MAX_UPLOAD_BYTES", 10 * 1024 * 1024)
    if uploaded_file.size > api_limit:
        raise APIError(
            "upload_too_large",
            "The roster file exceeds the API size limit.",
            status=413,
            fields={"roster_file": ["The uploaded file exceeds the API size limit."]},
        )
    return uploaded_file


@api_endpoint(
    ["POST"],
    roles=STUDENT_MANAGEMENT_ROLES,
    features=("roster_import",),
)
def preview_student_import(request):
    uploaded_file = _roster_upload_form(request)
    validation = validate_student_roster(uploaded_file)
    result = _roster_preview_payload(validation)
    if validation.is_valid:
        result["preview_token"] = signing.dumps(
            {
                "user": str(request.api_user.pk),
                "file_name": uploaded_file.name,
                "file_size": uploaded_file.size,
                "file_sha256": _roster_file_digest(uploaded_file),
            },
            salt="core.api_student_roster_preview",
        )
        result["preview_expires_in_seconds"] = 20 * 60
    return success(request, result)


@api_endpoint(
    ["POST"],
    roles=STUDENT_MANAGEMENT_ROLES,
    features=("roster_import",),
)
@idempotent
def commit_student_import(request):
    uploaded_file = _roster_upload_form(request)
    preview_token = (request.POST.get("preview_token") or "").strip()
    try:
        preview = signing.loads(
            preview_token,
            salt="core.api_student_roster_preview",
            max_age=20 * 60,
        )
    except signing.SignatureExpired as error:
        raise APIError(
            "import_preview_expired",
            "The roster preview expired. Preview the file again before importing.",
            status=409,
        ) from error
    except signing.BadSignature as error:
        raise APIError(
            "import_preview_invalid",
            "Preview the roster file before importing it.",
            status=409,
        ) from error

    if (
        not isinstance(preview, dict)
        or preview.get("user") != str(request.api_user.pk)
        or preview.get("file_name") != uploaded_file.name
        or preview.get("file_size") != uploaded_file.size
        or preview.get("file_sha256") != _roster_file_digest(uploaded_file)
    ):
        raise APIError(
            "import_preview_invalid",
            "The preview does not match this user and roster file.",
            status=409,
        )

    validation = validate_student_roster(uploaded_file)
    if not validation.is_valid:
        raise APIError(
            "import_preview_stale",
            "The roster is no longer valid. Review the current validation errors.",
            status=409,
            fields={"roster_file": validation.errors[:200]},
        )

    with transaction.atomic():
        imported_count, errors = commit_student_roster(validation)
        if errors:
            raise APIError(
                "roster_import_conflict",
                "The roster was not imported. Resolve the listed issues and preview it again.",
                status=409,
                fields={"roster_file": errors[:200]},
            )
        AuditEvent.record(
            actor=request.api_user,
            action=AuditEvent.Action.ADMIN_EDIT,
            target_type="StudentRosterImport",
            target_id=request.api_token.pk,
            summary=f"Imported {imported_count} student record(s) from a roster.",
            after={"imported_count": imported_count},
            metadata={"source": "mobile_roster_import"},
        )
    return success(request, {"imported_count": imported_count}, status=201)


@api_endpoint(["GET"], roles=STUDENT_RECORD_ROLES)
def student_detail_view(request, student_id):
    student = (
        _scoped_student_base(request.api_user)
        .select_related(
                "programme",
                "house",
                "dormitory",
                "room",
                "class_group",
                "guardian",
                "secondary_guardian",
        )
        .annotate(
                _has_active_exeat=Exists(
                    Exeat.objects.filter(student=OuterRef("pk"), is_active=True)
                )
        )
        .filter(pk=student_id)
        .first()
    )
    if student is None:
        raise NotFound("That student was not found.")

    recent = list(
        Exeat.objects.select_related("student", "student__house", "movement")
        .filter(student=student)
        .order_by("-created_at")[:5]
    )
    data = student_detail(request, student)
    data["recent_exeats"] = [exeat_summary(exeat) for exeat in recent]
    return success(request, data)


@api_endpoint(["POST"], roles=ROOM_ALLOCATION_ROLES, features=("boarding_management",))
@idempotent
def update_allocation(request, student_id):
    """Move a boarding student to a room without changing their house."""
    from core.services.calendar_guard import get_active_academic_term

    try:
        get_active_academic_term()
    except ValidationError as error:
        raise APIError(
            "academic_calendar_required",
            "Set up an active academic year and term before updating student records. "
            f"{error.messages[0]}",
            status=409,
        ) from error

    payload = parse_json(request)
    if "dormitory_id" not in payload or "room_id" not in payload:
        raise APIError(
            "validation_error",
            "Both dormitory_id and room_id are required.",
            fields={
                key: ["This field is required."]
                for key in ("dormitory_id", "room_id")
                if key not in payload
            },
        )
    try:
        dormitory_id = uuid.UUID(str(payload["dormitory_id"]))
        room_id = uuid.UUID(str(payload["room_id"]))
    except (TypeError, ValueError, AttributeError):
        raise APIError(
            "validation_error",
            "dormitory_id and room_id must be valid UUIDs.",
            fields={
                "dormitory_id": ["Use a valid UUID."],
                "room_id": ["Use a valid UUID."],
            },
        )

    with transaction.atomic():
        student = (
            _scoped_students(request.api_user)
            .select_for_update(of=("self",))
            .filter(pk=student_id)
            .first()
        )
        if student is None:
            raise NotFound("That student was not found.")
        if student.residency != Student.ResidencyStatus.BOARDING:
            raise APIError(
                "invalid_allocation",
                "Only boarding students can be assigned to a dormitory room.",
                status=409,
            )
        dormitory = Dormitory.objects.filter(pk=dormitory_id).first()
        room = (
            DormitoryRoom.objects.select_related("dormitory")
            .filter(pk=room_id)
            .first()
        )
        if dormitory is None or room is None:
            raise NotFound("The selected dormitory or room was not found.")
        if room.dormitory_id != dormitory.pk:
            raise APIError(
                "invalid_allocation",
                "The selected room does not belong to the selected dormitory.",
                fields={"room_id": ["Choose a room in the selected dormitory."]},
            )

        before = {
            "dormitory_id": str(student.dormitory_id) if student.dormitory_id else None,
            "room_id": str(student.room_id) if student.room_id else None,
            "bed_number": student.bed_number,
        }
        room_changed = student.room_id != room.pk
        if "bed_number" in payload:
            raw_bed = payload["bed_number"]
            if raw_bed in (None, ""):
                target_bed = None
            else:
                try:
                    target_bed = int(raw_bed)
                except (TypeError, ValueError):
                    raise APIError(
                        "validation_error",
                        "bed_number must be a positive integer or null.",
                        fields={"bed_number": ["Enter a valid bed number."]},
                    )
        elif room_changed:
            occupied_beds = set(
                Student.objects.exclude(status__in=Student.INACTIVE_STATUSES)
                .filter(room=room, residency=Student.ResidencyStatus.BOARDING)
                .exclude(pk=student.pk)
                .exclude(bed_number__isnull=True)
                .values_list("bed_number", flat=True)
            )
            free_beds = [
                slot
                for slot in range(1, room.capacity + 1)
                if slot not in occupied_beds
            ]
            target_bed = free_beds[0] if free_beds else None
        else:
            target_bed = student.bed_number

        student.dormitory = dormitory
        student.room = room
        student.bed_number = target_bed
        try:
            student.save(
                update_fields=("dormitory", "room", "bed_number", "updated_at")
            )
        except ValidationError as error:
            raise APIError(
                "invalid_allocation",
                "The selected room cannot be assigned to this student.",
                fields=getattr(
                    error,
                    "message_dict",
                    {"placement": error.messages},
                ),
            )
        AuditEvent.record(
            actor=request.api_user,
            action=AuditEvent.Action.ADMIN_EDIT,
            summary=f"Changed dormitory room for {student.full_name}.",
            target_type="Student",
            target_id=student.pk,
            before=before,
            after={
                "dormitory_id": str(dormitory.pk),
                "room_id": str(room.pk),
                "bed_number": student.bed_number,
            },
            metadata={"source": "mobile_student_allocation"},
        )
        updated = _student_queryset().filter(pk=student.pk).first()
    return success(request, student_detail(request, updated))


@api_endpoint(["GET"], roles=STUDENT_RECORD_ROLES)
def student_search(request):
    query = (request.GET.get("q") or "").strip()
    if len(query) < 2:
        return success(request, [])
    queryset = _scoped_students(request.api_user).filter(
        Q(full_name__icontains=query)
        | Q(admission_no__icontains=query)
        | Q(index_number__icontains=query)
    )[:20]
    return success(
        request,
        [student_summary(request, student) for student in queryset],
    )


@api_endpoint(["GET"], roles=STUDENT_RECORD_ROLES)
def student_lookup(request):
    """Resolve one student from a scanned UUID or a typed identifier."""
    raw = (request.GET.get("q") or "").strip()
    if not raw:
        raise APIError(
            "validation_error",
            "Provide a student QR token, admission number, or index number.",
            fields={"q": ["This field is required."]},
        )
    student = _resolve_student(raw, request.api_user)
    if student is None:
        raise NotFound("No student matches that code.")
    if _uuid_from_code(raw) is not None:
        from core.models import AuditEvent

        AuditEvent.record(
            actor=request.api_user,
            action=AuditEvent.Action.STUDENT_SCAN,
            target_type="Student",
            target_id=student.pk,
            summary=f"Scanned {student.full_name} ({student.admission_no})",
            metadata={"source": "api_student_lookup", "match_type": "student_qr"},
        )
    return success(request, student_detail(request, student))


def _resolve_student(raw, user):
    queryset = _scoped_student_base(user).filter(
        pk__in=_student_queryset().values("pk")
    )
    candidate = _uuid_from_code(raw)
    if candidate is not None:
        from tenancy.entitlements import feature_enabled

        if not feature_enabled("student_identity"):
            raise APIError(
                "feature_unavailable",
                "This school's subscription does not include Student Identity & QR Cards.",
                status=403,
            )
        student = queryset.filter(public_token=candidate).first()
        if student is not None:
            if student.public_token_expired:
                raise APIError(
                    "qr_expired",
                    "This student's ID QR code has expired. Ask the school office to reissue it.",
                    status=410,
                )
            return student
    return (
        queryset.filter(Q(admission_no__iexact=raw) | Q(index_number__iexact=raw))
        .order_by("full_name")
        .first()
    )


def _uuid_from_code(raw):
    """Extract the first UUID from a scanned value or URL."""
    import re

    match = re.search(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
        raw or "",
    )
    if not match:
        return None
    try:
        return uuid.UUID(match.group(0))
    except ValueError:
        return None


@api_endpoint(["GET"], roles=STUDENT_RECORD_ROLES)
def student_photo(request, student_id):
    student = (
        _scoped_student_base(request.api_user)
        .filter(pk=student_id)
        .first()
    )
    if student is None:
        raise NotFound("That student was not found.")
    if not student.photo:
        raise NotFound("No photo is available for this student.")
    response = FileResponse(
        student.photo.open("rb"),
        content_type=mimetypes.guess_type(student.photo.name)[0]
        or "application/octet-stream",
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Cache-Control"] = "private, max-age=300"
    return response


@api_endpoint(
    ["GET"],
    roles=STUDENT_MANAGEMENT_ROLES,
    features=("roster_import",),
)
def student_import_template(request):
    response = HttpResponse(
        "Admission No.,Index Number,Full Name,Gender,Date of Birth,Programme,"
        "Class,Residency,House,Dormitory,Room,Status,Guardian Name,Guardian Contact,"
        "Guardian Alt Contact,Second Parent Name,Second Parent Contact\r\n",
        content_type="text/csv; charset=utf-8",
    )
    response["Content-Disposition"] = (
        'attachment; filename="student-import-template.csv"'
    )
    return response


@api_endpoint(["GET"], roles=STUDENT_MANAGEMENT_ROLES, features=("student_id_cards",))
def student_id_card(request, student_id):
    student = _scoped_student_base(request.api_user).select_related(
        "programme", "house", "dormitory", "class_group"
    ).filter(pk=student_id).first()
    if student is None:
        raise NotFound("That student was not found.")
    return success(
        request,
        {
            "student": student_summary(request, student),
            "public_token": str(student.public_token),
            "public_token_expires_at": (
                student.public_token_expires_at.isoformat()
                if student.public_token_expires_at
                else None
            ),
            "public_qr_url": public_qr_url(request, student),
            "layouts": [value for value, _label in STUDENT_ID_LAYOUT_CHOICES],
        },
    )


def _student_id_export_payload(request, export):
    download_available = (
        export.status == StudentIDExport.Status.COMPLETED
        and timezone.now() < export.expires_at
    )
    return {
        "id": str(export.pk),
        "layout": export.layout,
        "image_format": export.image_format,
        "status": export.status,
        "total_students": export.total_students,
        "processed_students": export.processed_students,
        "failure_message": (
            "The export could not be generated."
            if export.status == StudentIDExport.Status.FAILED
            else None
        ),
        "created_at": export.created_at.isoformat(),
        "finished_at": export.finished_at.isoformat() if export.finished_at else None,
        "expires_at": export.expires_at.isoformat(),
        "download_available": download_available,
        "status_url": request.build_absolute_uri(
            reverse(
                "core_api:student_id_export_status",
                kwargs={"export_id": export.pk},
            )
        ),
        "download_url": request.build_absolute_uri(
            reverse(
                "core_api:student_id_export_download",
                kwargs={"export_id": export.pk},
            )
        ),
    }


@api_endpoint(["POST"], roles=(StaffRole.ADMIN,), features=("student_id_cards",))
@idempotent
def create_student_id_export(request):
    payload = parse_json(request)
    unexpected = set(payload) - {"layout", "image_format"}
    if unexpected:
        raise APIError(
            "validation_error",
            "Only layout and image_format may be submitted.",
            fields={
                field: ["This field is not accepted."]
                for field in sorted(unexpected)
            },
        )

    configuration = SchoolConfiguration.get_solo()
    layout = payload.get("layout", configuration.student_id_default_layout)
    image_format = payload.get("image_format", configuration.student_id_default_format)
    supported_layouts = {value for value, _label in STUDENT_ID_LAYOUT_CHOICES}
    if not isinstance(layout, str) or layout.strip().lower() not in supported_layouts:
        raise APIError(
            "validation_error",
            "Choose a supported student ID card layout.",
            fields={
                "layout": [
                    "Choose classic, crest, modern, heritage, or ocean."
                ]
            },
        )
    if not isinstance(image_format, str) or image_format.strip().upper() not in (
        StudentIDExport.ImageFormat.PNG,
        StudentIDExport.ImageFormat.JPEG,
    ):
        raise APIError(
            "validation_error",
            "Choose PNG or JPEG format for the export.",
            fields={"image_format": ["Choose PNG or JPEG."]},
        )

    export = StudentIDExport.objects.create(
        requested_by=request.api_user,
        layout=layout.strip().lower(),
        image_format=image_format.strip().upper(),
        status=StudentIDExport.Status.QUEUED,
        expires_at=timezone.now() + timezone.timedelta(days=7),
    )
    from core.tasks import generate_student_id_export

    public_origin = request.build_absolute_uri("/").rstrip("/")
    try:
        if (
            not getattr(settings, "BACKGROUND_JOBS_ENABLED", False)
            and not getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
        ):
            export.status = StudentIDExport.Status.FAILED
            export.error_message = "The export queue is unavailable."
            export.finished_at = timezone.now()
            export.save(
                update_fields=[
                    "status",
                    "error_message",
                    "finished_at",
                    "updated_at",
                ]
            )
            raise APIError(
                "export_queue_unavailable",
                "The export queue is unavailable. Please try again later.",
                status=503,
            )
        if settings.TENANCY_ENABLED:
            generate_student_id_export.delay(
                str(export.pk),
                public_origin,
                tenant_schema=request.tenant.schema_name,
            )
        else:
            generate_student_id_export.delay(str(export.pk), public_origin)
    except Exception as error:
        logger.exception("Could not queue student ID export %s", export.pk)
        export.status = StudentIDExport.Status.FAILED
        export.error_message = "The export could not be queued."
        export.finished_at = timezone.now()
        export.save(
            update_fields=[
                "status",
                "error_message",
                "finished_at",
                "updated_at",
            ]
        )
        raise APIError(
            "export_queue_unavailable",
            "The export could not be queued. Please try again later.",
            status=503,
        ) from error

    return success(
        request,
        _student_id_export_payload(request, export),
        status=202,
    )


@api_endpoint(["GET"], roles=(StaffRole.ADMIN,), features=("student_id_cards",))
def student_id_export_status(request, export_id):
    export = StudentIDExport.objects.filter(
        pk=export_id,
        requested_by=request.api_user,
    ).first()
    if export is None:
        raise NotFound("That student ID export was not found.")
    return success(request, _student_id_export_payload(request, export))


@api_endpoint(["GET"], roles=(StaffRole.ADMIN,), features=("student_id_cards",))
def download_student_id_export(request, export_id):
    export = StudentIDExport.objects.filter(
        pk=export_id,
        requested_by=request.api_user,
    ).first()
    if export is None:
        raise NotFound("That student ID export was not found.")
    if timezone.now() >= export.expires_at:
        raise APIError(
            "export_expired",
            "This student ID export has expired.",
            status=410,
        )
    if export.status != StudentIDExport.Status.COMPLETED:
        raise APIError(
            "export_not_ready",
            "This student ID export is not ready for download.",
            status=409,
        )

    from core.services.student_id_images import (
        student_id_export_name,
        student_id_export_storage,
    )

    storage = student_id_export_storage()
    archive_name = student_id_export_name(export.archive_name)
    if not storage.exists(archive_name):
        raise APIError(
            "export_archive_unavailable",
            "The export archive is temporarily unavailable.",
            status=503,
        )

    response = FileResponse(
        storage.open(archive_name, "rb"),
        content_type="application/zip",
        as_attachment=True,
        filename=export.archive_name,
    )
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Cache-Control"] = "private, no-store"
    return response


@api_endpoint(["POST"], roles=STUDENT_MANAGEMENT_ROLES, features=("student_id_cards",))
def rotate_public_token(request, student_id):
    student = _scoped_student_base(request.api_user).filter(pk=student_id).first()
    if student is None:
        raise NotFound("That student was not found.")
    ttl_days = getattr(settings, "STUDENT_ID_PUBLIC_TOKEN_TTL_DAYS", 180)
    student.public_token = uuid.uuid4()
    student.public_token_expires_at = (
        timezone.now() + timezone.timedelta(days=ttl_days) if ttl_days > 0 else None
    )
    student.save(update_fields=["public_token", "public_token_expires_at", "updated_at"])
    return success(
        request,
        {
            "public_token": str(student.public_token),
            "public_token_expires_at": (
                student.public_token_expires_at.isoformat()
                if student.public_token_expires_at
                else None
            ),
            "public_qr_url": public_qr_url(request, student),
        },
    )


@api_endpoint(["GET"], roles=STUDENT_REGISTRY_ROLES)
def student_options(request):
    guardians = Guardian.objects.order_by("full_name")
    if get_campus_scope(request.api_user) is not None:
        students = filter_queryset_by_student_campus(
            request.api_user, Student.objects.all()
        )
        guardians = guardians.filter(
            Q(pk__in=students.values("guardian"))
            | Q(pk__in=students.values("secondary_guardian"))
        )
    return success(
        request,
        {
            "programmes": [
                programme_payload(row) for row in Programme.objects.order_by("name")
            ],
            "houses": [
                house_payload(row)
                for row in filter_queryset_by_campus(
                    request.api_user, House.objects.order_by("name"), "campus_id"
                )
            ],
            "dormitories": [
                dormitory_payload(row)
                for row in filter_queryset_by_campus(
                    request.api_user,
                    Dormitory.objects.select_related("house").order_by("name"),
                    "house__campus_id",
                )
            ],
            "rooms": [
                room_payload(row)
                for row in filter_queryset_by_campus(
                    request.api_user,
                    DormitoryRoom.objects.select_related("dormitory").order_by(
                        "dormitory__name", "name"
                    ),
                    "dormitory__house__campus_id",
                )
            ],
            "class_groups": [
                class_group_payload(row)
                for row in filter_queryset_by_campus(
                    request.api_user,
                    ClassGroup.objects.select_related("programme").order_by("name"),
                    "campus_id",
                )
            ],
            "guardians": [
                {
                    "id": str(row.pk),
                    "full_name": row.full_name,
                    "phone_number": row.phone_number,
                }
                for row in guardians
            ],
            "residency_statuses": [
                {"value": value, "label": label}
                for value, label in Student.ResidencyStatus.choices
            ],
            "enrollment_statuses": [
                {"value": value, "label": label}
                for value, label in Student.EnrollmentStatus.choices
            ],
            "genders": [
                {"value": value, "label": label}
                for value, label in Student.Gender.choices
            ],
        },
    )


@api_endpoint(["GET"], roles=ROOM_ALLOCATION_ROLES, features=("boarding_management",))
def allocation_options(request):
    """Return only dormitory rooms needed by the mobile allocation workflow."""
    rooms = filter_queryset_by_house(
        request.api_user,
        DormitoryRoom.objects.select_related("dormitory").order_by(
            "dormitory__name", "name"
        ),
        "dormitory__house_id",
        campus_lookup="dormitory__house__campus_id",
    )
    return success(request, {"rooms": [room_payload(room) for room in rooms]})


@api_endpoint(["GET"], roles=STUDENT_REGISTRY_ROLES)
def student_registration_options(request):
    option_type = (request.GET.get("type") or "").strip()

    def required_uuid(parameter):
        raw_value = request.GET.get(parameter)
        try:
            return uuid.UUID(raw_value or "")
        except (TypeError, ValueError, AttributeError) as error:
            raise APIError(
                "validation_error",
                f"A valid {parameter.replace('_id', '')} is required.",
                fields={parameter: ["Enter a valid UUID."]},
            ) from error

    def gender_filter():
        gender = request.GET.get("gender")
        if not gender:
            return None
        dormitory_gender = DORMITORY_GENDER_BY_STUDENT_GENDER.get(gender)
        if dormitory_gender is None:
            raise APIError(
                "validation_error",
                "A valid gender is required.",
                fields={"gender": ["Choose a valid gender."]},
            )
        return dormitory_gender

    if option_type == "class_groups":
        programme_id = required_uuid("programme_id")
        programme = Programme.objects.filter(pk=programme_id).first()
        if programme is None:
            raise NotFound("That programme was not found.")
        options = filter_queryset_by_campus(
            request.api_user,
            ClassGroup.objects.filter(
                Q(programme=programme) | Q(programme__isnull=True)
            ).order_by("name"),
            "campus_id",
        )
    elif option_type == "dormitories":
        house_id = required_uuid("house_id")
        house = filter_queryset_by_campus(
            request.api_user,
            House.objects.filter(pk=house_id),
            "campus_id",
        ).first()
        if house is None:
            raise NotFound("That house was not found.")
        options = Dormitory.objects.filter(house=house).order_by("name")
        dormitory_gender = gender_filter()
        if dormitory_gender:
            options = options.filter(gender=dormitory_gender)
    elif option_type == "rooms":
        house_id = required_uuid("house_id")
        dormitory_id = required_uuid("dormitory_id")
        dormitory_filters = {"pk": dormitory_id, "house_id": house_id}
        dormitory_gender = gender_filter()
        if dormitory_gender:
            dormitory_filters["gender"] = dormitory_gender
        if not filter_queryset_by_campus(
            request.api_user,
            Dormitory.objects.filter(**dormitory_filters),
            "house__campus_id",
        ).exists():
            raise NotFound("That dormitory was not found for the selected house.")
        include_room_id = request.GET.get("include_room_id")
        if include_room_id:
            try:
                include_room_id = uuid.UUID(include_room_id)
            except (TypeError, ValueError, AttributeError) as error:
                raise APIError(
                    "validation_error",
                    "A valid room is required.",
                    fields={"include_room_id": ["Enter a valid UUID."]},
                ) from error
            if not DormitoryRoom.objects.filter(
                pk=include_room_id,
                dormitory_id=dormitory_id,
            ).exists():
                include_room_id = None
        options = available_dormitory_rooms(
            dormitory_id,
            include_room_id=include_room_id,
        )
    else:
        raise APIError(
            "invalid_filter",
            "type must be class_groups, dormitories, or rooms.",
            fields={"type": ["Choose a supported registration option type."]},
        )

    return success(
        request,
        {"results": [{"id": str(option.pk), "name": option.name} for option in options]},
    )
