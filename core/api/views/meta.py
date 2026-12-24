"""Bootstrap, reference data, and the public onboarding directory."""
from __future__ import annotations

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db.models import Q

from core.api.base import APIError, api_endpoint, error, paginate, success
from core.api.auth import capabilities, feature_flags
from core.api.serializers import (
    reference_payload,
    school_payload,
    staff_payload,
    user_payload,
)
from core.permissions import campus_filter_q
from core.throttling import client_ip, is_rate_limited
from core.models import (
    AcademicTerm,
    AcademicYear,
    Campus,
    ClassGroup,
    DisputeCase,
    DisciplinaryCode,
    Dormitory,
    DormitoryRoom,
    Exeat,
    ExeatCategory,
    House,
    Programme,
    RollCallSession,
    StaffNotification,
    Student,
    staff_role_choices,
)

User = get_user_model()


def _origin(request):
    return request.build_absolute_uri("/")[:-1]


def _api_base(request):
    return request.build_absolute_uri("/api/v1/").rstrip("/")


def _enforce_public_rate_limit(request):
    limit = getattr(settings, "API_PUBLIC_RATE_LIMIT", 60)
    if limit <= 0:
        return
    window = getattr(settings, "API_PUBLIC_RATE_WINDOW", 60)
    from core.throttling import RateLimitUnavailable

    try:
        limited = is_rate_limited(
            "api-public",
            client_ip(request),
            limit,
            window,
        )
    except RateLimitUnavailable:
        raise APIError(
            "rate_limit_unavailable",
            "Public discovery service is temporarily unavailable. Try again shortly.",
            status=503,
            headers={"Retry-After": "60"},
        )
    if limited:
        raise APIError(
            "rate_limited",
            "Too many requests. Try again later.",
            status=429,
            headers={"Retry-After": str(window)},
        )


@api_endpoint(["GET"])
def meta(request):
    user = request.api_user
    flags = feature_flags()
    school_info = school_payload()
    return success(
        request,
        {
            "user": user_payload(user),
            "school": school_info,
            "configuration": school_info,
            "capabilities": capabilities(user),
            "canonical_origin": _origin(request),
            "api_base_url": _api_base(request),
            "features": flags,
            "entitlements": flags,
            "minimum_app_version": getattr(settings, "API_MIN_APP_VERSION", "") or None,
            "enums": {
                "roles": [
                    {"value": value, "label": label}
                    for value, label in staff_role_choices()
                ],
                "exeat_types": [
                    {"value": value, "label": label}
                    for value, label in Exeat.ExeatType.choices
                ],
                "exeat_statuses": [
                    {"value": value, "label": label}
                    for value, label in Exeat.Status.choices
                ],
                "student_genders": [
                    {"value": value, "label": label}
                    for value, label in Student.Gender.choices
                ],
                "student_residency": [
                    {"value": value, "label": label}
                    for value, label in Student.ResidencyStatus.choices
                ],
                "enrollment_statuses": [
                    {"value": value, "label": label}
                    for value, label in Student.EnrollmentStatus.choices
                ],
                "roll_call_statuses": [
                    {"value": value, "label": label}
                    for value, label in RollCallSession.Status.choices
                ],
                "notification_kinds": [
                    {"value": value, "label": label}
                    for value, label in StaffNotification.Kind.choices
                ],
                "dispute_statuses": [
                    {"value": value, "label": label}
                    for value, label in DisputeCase.Status.choices
                ],
            },
        },
    )


@api_endpoint(["GET"])
def meta_capabilities(request):
    return success(
        request,
        {
            "capabilities": capabilities(request.api_user),
            "features": feature_flags(),
        },
    )


@api_endpoint(["GET"])
def reference(request):
    terms = list(
        AcademicTerm.objects.select_related("academic_year").order_by(
            "-academic_year__start_date", "level", "term"
        )
    )
    years = list(AcademicYear.objects.order_by("-start_date"))
    access = capabilities(request.api_user)
    house_id = access["house_id"]
    school_wide = (
        access["is_admin"]
        or access["is_domestic_head"]
        or access["is_senior_housemaster"]
    )
    is_academic_head = access.get("is_academic_head", False)
    if school_wide:
        houses_queryset = House.objects.all()
        dormitories_queryset = Dormitory.objects.all()
        rooms_queryset = DormitoryRoom.objects.all()
        staff_queryset = User.objects.filter(is_active=True, profile__isnull=False)
        student_queryset = Student.objects.all()
    elif is_academic_head:
        houses_queryset = House.objects.all()
        dormitories_queryset = Dormitory.objects.none()
        rooms_queryset = DormitoryRoom.objects.none()
        staff_queryset = User.objects.filter(is_active=True, profile__isnull=False)
        student_queryset = Student.objects.all()
    elif house_id:
        houses_queryset = House.objects.filter(pk=house_id)
        dormitories_queryset = Dormitory.objects.filter(house_id=house_id)
        rooms_queryset = DormitoryRoom.objects.filter(dormitory__house_id=house_id)
        staff_queryset = User.objects.filter(
            is_active=True,
            profile__isnull=False,
            housemaster__house_id=house_id,
        )
        student_queryset = Student.objects.filter(house_id=house_id)
    else:
        houses_queryset = House.objects.none()
        dormitories_queryset = Dormitory.objects.none()
        rooms_queryset = DormitoryRoom.objects.none()
        staff_queryset = User.objects.none()
        student_queryset = Student.objects.none()

    campus_id = access.get("campus_id")
    classes_queryset = ClassGroup.objects.select_related("programme")
    if campus_id:
        campuses = list(Campus.objects.filter(pk=campus_id))
        houses_queryset = houses_queryset.filter(campus_id=campus_id)
        dormitories_queryset = dormitories_queryset.filter(house__campus_id=campus_id)
        rooms_queryset = rooms_queryset.filter(dormitory__house__campus_id=campus_id)
        staff_queryset = staff_queryset.filter(profile__campus_id=campus_id)
        student_queryset = student_queryset.filter(
            campus_filter_q(
                Campus(pk=campus_id),
                "campus_id",
                fallback_campus_lookups=("house__campus_id",),
            )
        )
        classes_queryset = classes_queryset.filter(campus_id=campus_id)
    else:
        campuses = list(Campus.objects.filter(is_active=True).order_by("name"))

    houses = list(houses_queryset.order_by("display_order", "name"))
    dormitories = list(
        dormitories_queryset.select_related("house").order_by(
            "house__display_order", "house__name", "gender", "name"
        )
    )
    rooms = list(
        rooms_queryset.select_related("dormitory", "dormitory__house").order_by(
            "dormitory__house__display_order", "dormitory__name", "name"
        )
    )
    programmes = list(Programme.objects.order_by("name"))
    classes = list(classes_queryset.order_by("name"))

    data = reference_payload(
        terms=terms,
        years=years,
        houses=houses,
        dormitories=dormitories,
        rooms=rooms,
        programmes=programmes,
        classes=classes,
        campuses=campuses,
    )
    data["staff"] = [
        staff_payload(user)
        for user in staff_queryset
        .exclude(profile__role="UNASSIGNED")
        .select_related("profile", "housemaster__house")
        .order_by("first_name", "last_name", "username")
    ]
    data["exeat_categories"] = (
        [
            {
                "id": str(category.pk),
                "code": category.code,
                "name": category.name,
                "description": category.description,
                "legacy_exeat_type": category.legacy_exeat_type,
                "allows_restricted_override": category.allows_restricted_override,
                "required_confirmation_roles": category.required_confirmation_roles,
                "maximum_duration_hours": category.maximum_duration_hours,
                "guardian_consent_required": category.guardian_consent_required,
            }
            for category in ExeatCategory.objects.filter(is_active=True)
        ]
        if access["exeats_view"]
        else []
    )
    data["disciplinary_codes"] = (
        [
            {
                "id": str(code.pk),
                "code": code.code,
                "name": code.name,
                "severity": code.severity,
                "default_action": code.default_action,
                "description": code.description,
            }
            for code in DisciplinaryCode.objects.filter(is_active=True)
        ]
        if access["conduct"]
        else []
    )
    data["counts"] = {
        "houses": len(houses),
        "dormitories": len(dormitories),
        "students": student_queryset.filter(
            status=Student.EnrollmentStatus.ENROLLED
        ).count(),
    }
    return success(request, data)


# ---------------------------------------------------------------------------
# Public endpoints (no token)
# ---------------------------------------------------------------------------
@api_endpoint(["GET"], auth=False)
def public_school(request):
    """Identity of the school serving this host, for the onboarding preview."""
    _enforce_public_rate_limit(request)
    return success(
        request,
        {
            "school": school_payload(),
            "canonical_origin": _origin(request),
            "api_base_url": _api_base(request),
            "features": feature_flags(),
            "api_version": getattr(settings, "API_VERSION", "v1"),
        },
    )


@api_endpoint(["GET"], auth=False)
def public_schools(request):
    """Onboarding directory: active schools that have a verified domain.

    Only public school identity and the API origin needed by the client are
    exposed. No per-tenant data is touched, and the query runs in the public
    schema.
    """
    _enforce_public_rate_limit(request)
    query = (request.GET.get("q") or "").strip()
    max_page_size = max(1, int(getattr(settings, "API_MAX_PAGE_SIZE", 100)))
    default_page_size = max(
        1,
        min(
            max_page_size,
            int(getattr(settings, "API_SCHOOL_DIRECTORY_PAGE_SIZE", 25)),
        ),
    )

    if not settings.TENANCY_ENABLED:
        from urllib.parse import urlsplit

        from core.models import SchoolConfiguration

        origin = _origin(request)
        hostname = urlsplit(origin).hostname or request.get_host()
        queryset = SchoolConfiguration.objects.all()
        if query and query.casefold() not in hostname.casefold():
            queryset = queryset.filter(
                Q(name__icontains=query) | Q(short_name__icontains=query)
            )
        items, pagination = paginate(
            request,
            queryset,
            lambda configuration: {
                "name": configuration.name,
                "short_name": configuration.short_name,
                "domain": hostname,
                "api_base_url": _api_base(request),
                "logo_url": configuration.logo.url if configuration.logo else None,
            },
            default_size=default_page_size,
            max_size=max_page_size,
        )
        return success(request, items, pagination=pagination)

    from tenancy.models import Domain

    queryset = (
        Domain.objects.select_related("tenant")
        .filter(
            is_verified=True,
            is_primary=True,
            folder="",
            tenant__is_active=True,
        )
        .order_by("tenant__name")
    )
    if query:
        queryset = queryset.filter(
            Q(tenant__name__icontains=query) | Q(domain__icontains=query)
        )
    scheme = "https" if request.is_secure() else "http"
    items, pagination = paginate(
        request,
        queryset,
        lambda domain: {
            "name": domain.tenant.name,
            "short_name": "",
            "domain": domain.domain,
            "api_base_url": f"{scheme}://{domain.domain}/api/v1",
            "logo_url": None,  # Tenant logo loaded after school selection via public/school/
        },
        default_size=default_page_size,
        max_size=max_page_size,
    )
    return success(request, items, pagination=pagination)


def not_found(request, *args, **kwargs):
    """JSON fallback for unknown ``/api/v1/`` routes."""
    return error(
        request,
        "not_found",
        "No such API endpoint exists in this version.",
        status=404,
    )
