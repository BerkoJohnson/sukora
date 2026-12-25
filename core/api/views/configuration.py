"""Admin-only operational configuration endpoints."""
from __future__ import annotations

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.forms.models import model_to_dict
from django.http.multipartparser import MultiPartParser, MultiPartParserError
from django.utils import timezone

from core.api.base import (
    APIError,
    Conflict,
    NotFound,
    api_endpoint,
    idempotent,
    paginate,
    parse_json,
    success,
)
from core.forms import OperationalSettingsForm, SchoolIdentityForm, StaffAccountForm
from core.models import (
    AcademicTerm,
    AcademicYear,
    Campus,
    ConfigurationAuditLog,
    Dormitory,
    OperationalSettings,
    SchoolConfiguration,
    SMSConfiguration,
    StaffRole,
    UserProfile,
)
from core.services.configuration import (
    lock_academic_term_updates,
    set_active_term,
    set_active_year,
)
from core.services.headmaster import require_account_change
from core.services.sms import normalize_phone_number


_OPERATIONAL_FIELDS = (
    "roll_call_timeout_minutes",
    "late_return_incident_after_minutes",
    "senior_housemaster_escalation_after_minutes",
    "headmaster_escalation_after_minutes",
    "absence_follow_up_deadline_hours",
    "gate_duty_enforcement_enabled",
)


def _operational_settings_payload(instance):
    return {
        "roll_call_timeout_minutes": instance.roll_call_timeout_minutes,
        "late_return_incident_after_minutes": (
            instance.late_return_incident_after_minutes
        ),
        "senior_housemaster_escalation_after_minutes": (
            instance.senior_housemaster_escalation_after_minutes
        ),
        "headmaster_escalation_after_minutes": (
            instance.headmaster_escalation_after_minutes
        ),
        "absence_follow_up_deadline_hours": (
            instance.absence_follow_up_deadline_hours
        ),
        "gate_duty_enforcement_enabled": (
            instance.gate_duty_enforcement_enabled
        ),
        "updated_at": instance.updated_at.isoformat()
        if instance.updated_at
        else None,
        "updated_by": (
            instance.updated_by.get_full_name() or instance.updated_by.get_username()
            if instance.updated_by
            else None
        ),
    }


def _operational_form_data(payload, instance):
    unknown = set(payload) - set(_OPERATIONAL_FIELDS)
    if unknown:
        raise APIError(
            "validation_error",
            "Remove unsupported operational settings.",
            fields={
                field: ["This setting cannot be changed through this endpoint."]
                for field in sorted(unknown)
            },
        )
    return {
        field: payload.get(field, getattr(instance, field))
        for field in _OPERATIONAL_FIELDS
    }


@api_endpoint(["GET", "PATCH"], roles=(StaffRole.ADMIN,))
def operational_settings(request):
    instance = OperationalSettings.get_solo()
    if request.method == "GET":
        return success(request, _operational_settings_payload(instance))

    payload = parse_json(request)
    if not payload:
        raise APIError(
            "validation_error",
            "Provide at least one operational setting to update.",
            fields={"non_field_errors": ["The request body cannot be empty."]},
        )
    form = OperationalSettingsForm(
        _operational_form_data(payload, instance),
        instance=instance,
    )
    if not form.is_valid():
        raise APIError(
            "validation_error",
            "Correct the operational settings and try again.",
            fields={
                field: [str(error) for error in errors]
                for field, errors in form.errors.items()
            },
        )
    with transaction.atomic():
        updated = form.save(commit=False)
        updated.updated_by = request.api_user
        try:
            updated.save()
        except ValidationError as error:
            fields = (
                error.message_dict
                if hasattr(error, "message_dict")
                else {"non_field_errors": error.messages}
            )
            raise APIError(
                "validation_error",
                "Correct the operational settings and try again.",
                fields=fields,
            ) from error
    return success(request, _operational_settings_payload(updated))


def _sms_configuration_payload():
    configuration = SMSConfiguration.objects.filter(pk=1).first()
    from tenancy.entitlements import feature_enabled

    return {
        "enabled": SMSConfiguration.is_enabled(),
        "configured_enabled": (
            configuration.enabled
            if configuration is not None
            else bool(getattr(settings, "SMS_ENABLED", False))
        ),
        "sms_dispatch_available": feature_enabled("sms_dispatch"),
        "background_jobs_enabled": bool(
            settings.BACKGROUND_JOBS_ENABLED
            or getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
        ),
    }


@api_endpoint(["GET", "PUT"], roles=(StaffRole.ADMIN,))
def sms_configuration(request):
    if request.method == "GET":
        return success(request, _sms_configuration_payload())

    payload = parse_json(request)
    if set(payload) != {"enabled"} or not isinstance(payload.get("enabled"), bool):
        raise APIError(
            "validation_error",
            "Provide an enabled boolean.",
            fields={"enabled": ["This field is required and must be true or false."]},
        )

    enabled = payload["enabled"]
    from tenancy.entitlements import feature_enabled

    if enabled and not feature_enabled("sms_dispatch"):
        raise APIError(
            "feature_unavailable",
            "SMS notifications are not included in this school's subscription.",
            status=403,
        )
    if (
        enabled
        and not settings.BACKGROUND_JOBS_ENABLED
        and not getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
    ):
        raise APIError(
            "background_jobs_unavailable",
            "Cannot enable SMS while background jobs are disabled.",
            status=409,
        )

    with transaction.atomic():
        configuration, _created = (
            SMSConfiguration.objects.select_for_update().get_or_create(pk=1)
        )
        previous_enabled = configuration.enabled
        configuration.enabled = enabled
        configuration.save(update_fields=["enabled", "updated_at"])
        if previous_enabled != enabled:
            state_label = "enabled" if enabled else "disabled"
            ConfigurationAuditLog.objects.create(
                actor=request.api_user,
                event=ConfigurationAuditLog.Event.SMS_STATE_CHANGED,
                description=f"SMS notifications {state_label}.",
                details={
                    "previous_enabled": previous_enabled,
                    "enabled": enabled,
                },
            )
    return success(request, _sms_configuration_payload())


@api_endpoint(["GET", "PUT", "PATCH"], roles=(StaffRole.ADMIN,))
def school_identity(request):
        instance = SchoolConfiguration.get_solo()
        if request.method == "GET":
            return success(request, _school_identity_payload(instance))

        is_multipart = bool(
            request.content_type
            and request.content_type.startswith("multipart/form-data")
        )
        if is_multipart:
            if request.method == "POST":
                multipart_data, files = request.POST, request.FILES
            else:
                try:
                    multipart_data, files = MultiPartParser(
                        request.META,
                        request,
                        request.upload_handlers,
                    ).parse()
                except MultiPartParserError as error:
                    raise APIError(
                        "invalid_multipart",
                        "Request body must be valid multipart form data.",
                    ) from error
            payload = multipart_data.dict()
            if "enabled_levels" in multipart_data:
                payload["enabled_levels"] = multipart_data.getlist("enabled_levels")
        else:
            payload = parse_json(request)
            files = request.FILES
        clear_logo = payload.pop("clear_logo", False)
        if is_multipart and isinstance(clear_logo, str):
            clear_logo_value = clear_logo.strip().lower()
            if clear_logo_value in {"true", "1", "on"}:
                clear_logo = True
            elif clear_logo_value in {"false", "0", "off", ""}:
                clear_logo = False
        if not isinstance(clear_logo, bool):
            raise APIError(
                "validation_error",
                "clear_logo must be a boolean.",
                fields={"clear_logo": ["Use true or false."]},
            )
        if clear_logo and files.get("logo"):
            raise APIError(
                "validation_error",
                "Upload a logo or clear the current logo, not both.",
                fields={"clear_logo": ["This cannot be combined with a logo upload."]},
            )

        allowed = set(SchoolIdentityForm.Meta.fields)
        unexpected = set(payload) - allowed
        if unexpected:
            raise APIError(
                "validation_error",
                "Remove unsupported school identity fields.",
                fields={
                    field: ["This field cannot be changed through this endpoint."]
                    for field in sorted(unexpected)
                },
            )

        data = model_to_dict(instance, fields=SchoolIdentityForm.Meta.fields)
        data.pop("logo", None)
        data.update(payload)
        if clear_logo:
            data["logo-clear"] = "on"
        before = {
            "name": instance.name,
            "short_name": instance.short_name,
            "address": instance.address,
            "contact_number": instance.contact_number,
            "legal_name": instance.legal_name,
            "school_code": instance.school_code,
            "ges_code": instance.ges_code,
            "enabled_levels": instance.enabled_levels,
            "ownership_category": instance.ownership_category,
            "residency_mode": instance.residency_mode,
            "timezone": instance.timezone,
            "currency": instance.currency,
            "language_code": instance.language_code,
            "locale": instance.locale,
            "exeat_allowed_start_hour": instance.exeat_allowed_start_hour,
            "exeat_allowed_end_hour": instance.exeat_allowed_end_hour,
            "gate_departure_grace_minutes": instance.gate_departure_grace_minutes,
            "show_jhs_class_position": instance.show_jhs_class_position,
            "logo": bool(instance.logo),
        }
        form = SchoolIdentityForm(data, files, instance=instance)
        if not form.is_valid():
            raise APIError(
                "validation_error",
                "Correct the school identity details and try again.",
                fields={
                    field: [str(error) for error in errors]
                    for field, errors in form.errors.items()
                },
            )

        with transaction.atomic():
            identity = form.save()
            current = {
                "name": identity.name,
                "short_name": identity.short_name,
                "address": identity.address,
                "contact_number": identity.contact_number,
                "legal_name": identity.legal_name,
                "school_code": identity.school_code,
                "ges_code": identity.ges_code,
                "enabled_levels": identity.enabled_levels,
                "ownership_category": identity.ownership_category,
                "residency_mode": identity.residency_mode,
                "timezone": identity.timezone,
                "currency": identity.currency,
                "language_code": identity.language_code,
                "locale": identity.locale,
                "exeat_allowed_start_hour": identity.exeat_allowed_start_hour,
                "exeat_allowed_end_hour": identity.exeat_allowed_end_hour,
                "gate_departure_grace_minutes": identity.gate_departure_grace_minutes,
                "show_jhs_class_position": identity.show_jhs_class_position,
                "logo": bool(identity.logo),
            }
            ConfigurationAuditLog.objects.create(
                actor=request.api_user,
                event=ConfigurationAuditLog.Event.SCHOOL_IDENTITY_CHANGED,
                description="School identity settings updated.",
                details={"previous": before, "current": current},
            )
        return success(request, _school_identity_payload(identity))


def _school_identity_payload(instance):
        return {
            "name": instance.name,
            "short_name": instance.short_name,
            "address": instance.address,
            "contact_number": instance.contact_number,
            "legal_name": instance.legal_name,
            "school_code": instance.school_code,
            "ges_code": instance.ges_code,
            "enabled_levels": instance.enabled_levels,
            "ownership_category": instance.ownership_category,
            "residency_mode": instance.residency_mode,
            "timezone": instance.timezone,
            "currency": instance.currency,
            "language_code": instance.language_code,
            "locale": instance.locale,
            "exeat_allowed_start_hour": instance.exeat_allowed_start_hour,
            "exeat_allowed_end_hour": instance.exeat_allowed_end_hour,
            "gate_departure_grace_minutes": instance.gate_departure_grace_minutes,
            "show_jhs_class_position": instance.show_jhs_class_position,
            "logo_url": instance.logo.url if instance.logo else None,
            "student_id_default_layout": instance.student_id_default_layout,
            "student_id_default_format": instance.student_id_default_format,
        }


@api_endpoint(["POST"], roles=(StaffRole.ADMIN,))
def activate_academic_year(request, year_id):
        parse_json(request)
        year = AcademicYear.objects.filter(pk=year_id).first()
        if year is None:
            raise APIError(
                "not_found",
                "The requested academic year does not exist.",
                status=404,
            )
        with transaction.atomic():
            lock_academic_term_updates()
            previous_years = list(
                AcademicYear.objects.select_for_update()
                .filter(is_current=True)
                .exclude(pk=year_id)
                .order_by("pk")
            )
            if not year.is_current:
                year = set_active_year(year_id)
                ConfigurationAuditLog.objects.create(
                    actor=request.api_user,
                    event=ConfigurationAuditLog.Event.ACTIVE_YEAR_CHANGED,
                    description=f"Active academic year set to {year.name}.",
                    details={
                        "previous_years": [
                            {
                                "id": str(previous.pk),
                                "name": previous.name,
                                "start_date": previous.start_date.isoformat(),
                                "end_date": previous.end_date.isoformat(),
                            }
                            for previous in previous_years
                        ],
                        "new_year": {
                            "id": str(year.pk),
                            "name": year.name,
                            "start_date": year.start_date.isoformat(),
                            "end_date": year.end_date.isoformat(),
                        },
                    },
                )
        return success(request, {"id": str(year.pk), "is_current": year.is_current})


@api_endpoint(["POST"], roles=(StaffRole.ADMIN,))
def activate_academic_term(request, term_id):
        parse_json(request)
        term = AcademicTerm.objects.select_related("academic_year").filter(
            pk=term_id
        ).first()
        if term is None:
            raise APIError(
                "not_found",
                "The requested academic term does not exist.",
                status=404,
            )
        with transaction.atomic():
            lock_academic_term_updates()
            previous_terms = list(
                AcademicTerm.objects.select_for_update()
                .filter(level=term.level, is_current=True)
                .exclude(pk=term_id)
                .select_related("academic_year")
                .order_by("pk")
            )
            if not term.is_current:
                term = set_active_term(term_id)
                term = AcademicTerm.objects.select_related("academic_year").get(pk=term.pk)
                ConfigurationAuditLog.objects.create(
                    actor=request.api_user,
                    event=ConfigurationAuditLog.Event.ACTIVE_TERM_CHANGED,
                    description=(
                        f"Active term set to {term.academic_year.name} - "
                        f"{term.get_term_display()} ({term.get_level_display()})."
                    ),
                    details={
                        "previous_terms": [
                            {
                                "id": str(previous.pk),
                                "academic_year": previous.academic_year.name,
                                "term": previous.get_term_display(),
                                "level": previous.get_level_display(),
                            }
                            for previous in previous_terms
                        ],
                        "new_term": {
                            "id": str(term.pk),
                            "academic_year": term.academic_year.name,
                            "term": term.get_term_display(),
                            "level": term.get_level_display(),
                        },
                    },
                )
        return success(
            request,
            {"id": str(term.pk), "is_current": term.is_current, "level": term.level},
        )


_STAFF_ACCOUNT_FIELDS = frozenset(
    {
        "username",
        "first_name",
        "last_name",
        "email",
        "phone_number",
        "whatsapp_opt_in",
        "role",
        "is_teacher",
        "house_id",
        "roll_call_dormitory_ids",
        "password",
        "is_active",
        "department",
        "campus_id",
        "headed_departments",
        "form_master_classes",
    }
)


def _staff_account_payload(user):
    profile = getattr(user, "profile", None)
    housemaster = getattr(user, "housemaster", None)
    house = getattr(housemaster, "house", None)
    role = profile.role if profile else StaffRole.UNASSIGNED
    return {
        "id": str(user.pk),
        "username": user.get_username(),
        "first_name": user.first_name,
        "last_name": user.last_name,
        "full_name": user.get_full_name() or user.get_username(),
        "email": user.email,
        "phone_number": profile.phone_number if profile else "",
        "whatsapp_opt_in": profile.whatsapp_opt_in if profile else False,
        "is_teacher": bool(profile and profile.is_teacher),
        "roll_call_dormitory_ids": (
            [
                str(dormitory_id)
                for dormitory_id in profile.roll_call_dormitories.values_list(
                    "pk", flat=True
                )
            ]
            if profile
            else []
        ),
        "house_id": str(house.pk) if house else None,
        "house_name": house.name if house else None,
        "role": role,
        "role_display": dict(StaffRole.choices).get(role, role),
        "is_active": user.is_active,
        "department": profile.department_id if profile and profile.department_id else None,
        "campus_id": str(profile.campus_id) if profile and profile.campus_id else None,
        "headed_departments": [
            str(department_id)
            for department_id in (
                profile.headed_departments.values_list("pk", flat=True)
                if profile
                else []
            )
        ],
        "form_master_classes": [
            str(class_id)
            for class_id in (
                profile.form_master_assignments.filter(is_active=True).values_list(
                    "class_group_id", flat=True
                )
                if profile
                else []
            )
        ],
        "is_superuser": user.is_superuser,
        "last_login": user.last_login.isoformat() if user.last_login else None,
    }


def _staff_account_form(payload, *, is_edit=False, editing_user=None):
    unknown = set(payload) - _STAFF_ACCOUNT_FIELDS
    if unknown:
        raise APIError(
            "validation_error",
            "Remove unsupported staff account fields.",
            fields={
                field: ["This field cannot be changed through this endpoint."]
                for field in sorted(unknown)
            },
        )
    if "is_active" in payload and not isinstance(payload["is_active"], bool):
        raise APIError(
            "validation_error",
            "is_active must be a boolean.",
            fields={"is_active": ["Provide true or false."]},
        )
    form_data = dict(payload)
    form_data["roll_call_dormitories"] = form_data.pop(
        "roll_call_dormitory_ids", []
    )
    if "campus_id" in form_data:
        form_data["campus"] = form_data.pop("campus_id") or ""
    if "house_id" in form_data:
        form_data["house"] = form_data.pop("house_id") or ""
    form = StaffAccountForm(
        form_data, is_edit=is_edit, editing_user=editing_user
    )
    form.fields["roll_call_dormitories"].queryset = Dormitory.objects.all()
    form.fields["campus"].queryset = Campus.objects.filter(is_active=True)
    if not form.is_valid():
        raise APIError(
            "validation_error",
            "Correct the staff account and try again.",
            fields={
                field: [str(error) for error in errors]
                for field, errors in form.errors.items()
            },
        )
    return form


def _write_staff_account_audit(actor, user, *, action):
    ConfigurationAuditLog.objects.create(
        actor=actor,
        event=ConfigurationAuditLog.Event.STAFF_ROLE_CHANGED,
        description=(
            f"Staff account {action}: {user.get_full_name() or user.get_username()}."
        ),
        details={
            "user_id": str(user.pk),
            "role": getattr(getattr(user, "profile", None), "role", ""),
            "roll_call_dormitory_ids": (
                [
                    str(dormitory_id)
                    for dormitory_id in user.profile.roll_call_dormitories.values_list(
                        "pk", flat=True
                    )
                ]
                if hasattr(user, "profile")
                else []
            ),
            "action": action,
            "entity": "staff",
        },
    )


@api_endpoint(["GET", "POST"], roles=(StaffRole.ADMIN,))
@idempotent
def staff_accounts(request):
    User = get_user_model()
    if request.method == "GET":
        queryset = (
            User.objects.filter(is_staff=True)
            .select_related("profile", "profile__campus", "housemaster__house")
            .order_by("username")
        )
        items, pagination = paginate(request, queryset, _staff_account_payload)
        return success(request, items, pagination=pagination)

    payload = parse_json(request)
    role = str(payload.get("role") or "").strip()
    house_id = payload.get("house_id")
    if (
        role in {StaffRole.HOUSEMASTER, StaffRole.HOUSE_TUTOR}
        and house_id
        and "roll_call_dormitory_ids" not in payload
    ):
        payload = dict(payload)
        payload["roll_call_dormitory_ids"] = [
            str(dormitory_id)
            for dormitory_id in Dormitory.objects.filter(house_id=house_id).values_list(
                "pk", flat=True
            )
        ]
    form_payload = {
        "is_active": True,
        "roll_call_dormitory_ids": [],
        **payload,
    }
    form = _staff_account_form(form_payload)
    data = form.cleaned_data
    require_account_change(request.api_user, new_role=data["role"])
    if not data["password"]:
        raise APIError(
            "validation_error",
            "A starting password is required for a new staff account.",
            fields={"password": ["This field is required."]},
        )
    try:
        from django.contrib.auth.password_validation import validate_password

        validate_password(data["password"], user=None)
    except ValidationError as error:
        raise APIError(
            "validation_error",
            "Correct the invalid password fields.",
            fields={"password": list(error.messages)},
        )

    try:
        with transaction.atomic():
            from core.services.staff_account import sync_staff_account_lifecycle

            user = User(
                username=data["username"],
                first_name=data["first_name"],
                last_name=data["last_name"],
                email=data["email"],
                is_staff=True,
                is_active=data["is_active"],
            )
            user.set_password(data["password"])
            user.save()
            profile, _created = UserProfile.objects.get_or_create(user=user)
            profile.whatsapp_opt_in = data["whatsapp_opt_in"]
            if profile.whatsapp_opt_in:
                profile.whatsapp_consent_updated_at = timezone.now()
                profile.whatsapp_consent_updated_by = request.api_user
            profile.save(
                update_fields=[
                    "whatsapp_opt_in",
                    "whatsapp_consent_updated_at",
                    "whatsapp_consent_updated_by",
                    "updated_at",
                ]
            )
            sync_staff_account_lifecycle(
                user,
                profile,
                role=data["role"],
                is_teacher=bool(data.get("is_teacher", False)),
                phone_number=data["phone_number"],
                department=data.get("department"),
                department_provided=True,
                campus=data.get("campus"),
                campus_provided=True,
                house=data.get("house"),
                house_provided=True,
                dormitories=data["roll_call_dormitories"],
                dormitories_provided=True,
                headed_departments=data.get("headed_departments"),
                form_master_classes=data.get("form_master_classes"),
                duties_submitted=True,
                actor=request.api_user,
            )
            user = (
                User.objects.select_related(
                    "profile", "profile__campus", "housemaster__house"
                )
                .get(pk=user.pk)
            )
            _write_staff_account_audit(request.api_user, user, action="created")
    except IntegrityError as error:
        if User.objects.filter(username=data["username"]).exists():
            raise Conflict(
                "A staff account with that login name already exists.",
                code="staff_account_conflict",
            ) from error
        raise

    return success(request, _staff_account_payload(user), status=201)


@api_endpoint(["PATCH", "DELETE"], roles=(StaffRole.ADMIN,))
def staff_account_detail(request, staff_id):
    User = get_user_model()
    user = (
        User.objects.filter(is_staff=True, pk=staff_id)
        .select_related("profile", "housemaster__house")
        .first()
    )
    if user is None:
        raise NotFound("That staff account was not found.")

    if request.method == "DELETE":
        if user.pk == request.api_user.pk:
            raise Conflict(
                "You cannot remove your own account here.",
                code="staff_account_protected",
            )
        if user.is_superuser:
            raise Conflict(
                "Superadmin accounts must be managed by a superadmin.",
                code="staff_account_protected",
            )
        require_account_change(request.api_user, target=user)
        user_id = str(user.pk)
        display_name = user.get_full_name() or user.get_username()
        try:
            with transaction.atomic():
                user.delete()
                ConfigurationAuditLog.objects.create(
                    actor=request.api_user,
                    event=ConfigurationAuditLog.Event.STAFF_ROLE_CHANGED,
                    description=f"Staff account removed: {display_name}.",
                    details={
                        "user_id": user_id,
                        "action": "remove",
                        "entity": "staff",
                    },
                )
        except ProtectedError as error:
            raise Conflict(
                "This staff account is still referenced by protected records.",
                code="staff_account_in_use",
            ) from error
        return success(request, {"id": user_id, "deleted": True})

    require_account_change(request.api_user, target=user)
    payload = parse_json(request)
    if not payload:
        raise APIError(
            "validation_error",
            "Provide at least one staff account field to update.",
            fields={"non_field_errors": ["The request body cannot be empty."]},
        )
    profile = getattr(user, "profile", None)
    existing_hm = getattr(user, "housemaster", None)
    raw_password = str(payload.get("password") or "")
    from core.models import AcademicYear, FormMasterAssignment

    current_year = AcademicYear.objects.filter(is_current=True).first()
    existing_headed = (
        [
            str(pk)
            for pk in profile.headed_departments.values_list("pk", flat=True)
        ]
        if profile
        else []
    )
    existing_fm_classes = []
    if profile:
        fm_qs = FormMasterAssignment.objects.filter(
            teacher=profile,
            is_active=True,
        )
        if current_year is not None:
            fm_qs = fm_qs.filter(academic_year=current_year)
        existing_fm_classes = [
            str(pk)
            for pk in fm_qs.values_list("class_group_id", flat=True)
        ]
    previous_role = profile.role if profile else StaffRole.UNASSIGNED
    form_payload = {
        "username": user.get_username(),
        "first_name": user.first_name,
        "last_name": user.last_name,
        "email": user.email,
        "phone_number": profile.phone_number if profile else "",
        "whatsapp_opt_in": profile.whatsapp_opt_in if profile else False,
        "is_teacher": bool(profile and profile.is_teacher),
        "department": (
            str(profile.department_id)
            if profile and profile.department_id
            else ""
        ),
        "campus_id": str(profile.campus_id) if profile and profile.campus_id else "",
        "headed_departments": existing_headed,
        "form_master_classes": existing_fm_classes,
        "house_id": (
            str(existing_hm.house_id)
            if existing_hm and existing_hm.house_id
            else ""
        ),
        "roll_call_dormitory_ids": (
            [
                str(dormitory_id)
                for dormitory_id in profile.roll_call_dormitories.values_list(
                    "pk", flat=True
                )
            ]
            if profile
            else []
        ),
        "role": previous_role,
        "password": "",
        "is_active": user.is_active,
        **payload,
    }
    form = _staff_account_form(
        form_payload, is_edit=True, editing_user=user
    )
    data = form.cleaned_data
    require_account_change(request.api_user, new_role=data["role"])
    if raw_password:
        try:
            from django.contrib.auth.password_validation import validate_password

            validate_password(raw_password, user=user)
        except ValidationError as error:
            raise APIError(
                "validation_error",
                "Correct the invalid password fields.",
                fields={"password": list(error.messages)},
            )
    try:
        with transaction.atomic():
            from core.services.staff_account import sync_staff_account_lifecycle

            user.username = data["username"]
            user.first_name = data["first_name"]
            user.last_name = data["last_name"]
            user.email = data["email"]
            user.is_staff = True
            user.is_active = data["is_active"]
            if raw_password:
                user.set_password(raw_password)
            user.save()
            if raw_password:
                from core.models import APIAccessToken

                APIAccessToken.objects.filter(
                    user=user,
                    revoked_at__isnull=True,
                ).update(revoked_at=timezone.now())
            profile, profile_created = UserProfile.objects.get_or_create(user=user)
            phone_changed = not profile_created and (
                normalize_phone_number(profile.phone_number)
                != normalize_phone_number(data["phone_number"])
            )
            previous_whatsapp_opt_in = profile.whatsapp_opt_in
            profile.whatsapp_opt_in = (
                False if phone_changed else data["whatsapp_opt_in"]
            )
            if phone_changed or profile.whatsapp_opt_in != previous_whatsapp_opt_in:
                profile.whatsapp_consent_updated_at = timezone.now()
                profile.whatsapp_consent_updated_by = request.api_user
            profile.save(
                update_fields=[
                    "whatsapp_opt_in",
                    "whatsapp_consent_updated_at",
                    "whatsapp_consent_updated_by",
                    "updated_at",
                ]
            )
            sync_staff_account_lifecycle(
                user,
                profile,
                role=data["role"],
                is_teacher=bool(data.get("is_teacher", False)),
                phone_number=data["phone_number"],
                department=data.get("department"),
                department_provided=("department" in payload or "department_id" in payload),
                campus=data.get("campus"),
                campus_provided="campus_id" in payload,
                house=data.get("house"),
                house_provided=("house" in payload or "house_id" in payload),
                dormitories=data["roll_call_dormitories"],
                dormitories_provided=(
                    "roll_call_dormitories" in payload
                    or "roll_call_dormitory_ids" in payload
                ),
                headed_departments=data.get("headed_departments"),
                form_master_classes=data.get("form_master_classes"),
                duties_submitted=(
                    bool(
                        {
                            "headed_departments",
                            "headed_department_ids",
                            "form_master_classes",
                            "form_master_class_ids",
                        }
                        & set(payload)
                    )
                    or profile_created
                    or data["role"] != previous_role
                ),
                actor=request.api_user,
            )
            user = (
                User.objects.select_related(
                    "profile", "profile__campus", "housemaster__house"
                )
                .get(pk=user.pk)
            )
            _write_staff_account_audit(request.api_user, user, action="updated")
    except IntegrityError as error:
        if User.objects.filter(username=data["username"]).exclude(pk=staff_id).exists():
            raise Conflict(
                "A staff account with that login name already exists.",
                code="staff_account_conflict",
            ) from error
        raise

    return success(request, _staff_account_payload(user))
