"""
Role-based authorization and permission decorators for school staff.

Defines role groupings, the @role_required decorator, and helper checks
for exeat approval and gate logging. All views must use @role_required
to enforce backend access control in addition to template-level UI hiding.
"""
from functools import wraps
from django.core.exceptions import PermissionDenied
from django.contrib import messages
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from tenancy.entitlements import feature_enabled, feature_fits_school_level
from core.models import (
    BASIC_SCHOOL_LEVELS,
    Dormitory,
    Exeat,
    SchoolConfiguration,
    SickBayVisit,
    StaffRole,
    UserProfile,
    get_user_profile,
    staff_role_label,
)


# ---------------------------------------------------------------------------
# Role Groupings — Single source of truth for access tiers
# ---------------------------------------------------------------------------
# These constants define which official StaffRole values may use each
# functional area. Active-workspace routing separately scopes multi-role users.

# Administration: System config, whole-school reports, academic term & staff management
ADMIN_ROLES = (StaffRole.HEADMASTER, StaffRole.ADMIN,)

# Domestic Department Leadership: Chief Domestic Officer (Assistant Headmaster, Domestic) + System Admin
DOMESTIC_LEADERSHIP_ROLES = (StaffRole.HEADMASTER, StaffRole.ADMIN, StaffRole.DOMESTIC_HEAD)

# Post-hoc exeat reviews. Senior Housemasters may authorize an emergency but
# never review one (D37).
EXEAT_REVIEW_ROLES = DOMESTIC_LEADERSHIP_ROLES

# School-wide Boarding & Housing Operations: Admin, Domestic Head, and Senior Housemaster
SCHOOL_WIDE_BOARDING_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
)

# Student creation, bulk import, cohort promotion & ID cards: System Admin only
STUDENT_MANAGEMENT_ROLES = (StaffRole.HEADMASTER, StaffRole.ADMIN,)

# Student registry view & update of existing student info (no creation/import/promotion)
STUDENT_REGISTRY_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.ACADEMIC_HEAD,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
)

# Student records: school-wide access for senior/domestic/academic leadership, house-scoped for house staff
STUDENT_RECORD_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.HOUSEMASTER,
    StaffRole.HOUSE_TUTOR,
    StaffRole.ACADEMIC_HEAD,
)

# Parent contact log: a Housemaster only for their own house. House Tutors and
# class teachers never read the notes (D34).
PARENT_CONTACT_ROLES = (*STUDENT_REGISTRY_ROLES, StaffRole.HOUSEMASTER)

# Staff who may refer a student to the Counsellor. Which students each may refer
# is decided in core.services.guidance (D31).
GUIDANCE_REFERRER_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.ACADEMIC_HEAD,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.HOUSEMASTER,
    StaffRole.HOUSE_TUTOR,
    StaffRole.HOD,
    StaffRole.FORM_MASTER,
    StaffRole.TEACHER,
    StaffRole.MEDICAL,
)

# Roll Call: Conducting dormitory attendance sessions. House tutors may run
# their own house's roll call but cannot approve exeats or use gate controls.
ROLL_CALL_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.HOUSEMASTER,
    StaffRole.HOUSE_TUTOR,
)

# Roll-call corrections: house staff request; Housemasters, Senior Housemasters,
# Domestic Heads, and administrators can review the queue. School-wide leaders may decide.
ROLL_CALL_CORRECTION_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.HOUSEMASTER,
)

# Reopening-day list (D47): the people who take roll call tick arrivals, the
# senior staff among them open and close it.
ARRIVAL_CHECK_ROLES = ROLL_CALL_ROLES
ARRIVAL_CHECK_MANAGER_ROLES = SCHOOL_WIDE_BOARDING_ROLES

# Gate Operations: School-wide departure/return logging at the main checkpoint
GATE_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.GATE_OFFICER,
)

# Exeat Management: Creating and viewing exeat requests
EXEAT_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.HOUSEMASTER,
    StaffRole.HOUSE_TUTOR,
    StaffRole.MEDICAL,
    StaffRole.TEACHER,
)

# Exeat Approval: senior staff plus the scoped Medical/Infirmary Lead.
# The Medical role is further restricted by can_approve_exeat_check().
EXEAT_APPROVAL_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.HOUSEMASTER,
    StaffRole.MEDICAL,
)

# Housemasters may initiate emergency requests but cannot authorize a general
# emergency override. Medical staff may authorize only medical passes.
EXEAT_OVERRIDE_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.MEDICAL,
)

# Exeat Creation: Tutors, Housemasters, Admins, Domestic Heads, Teachers, and Form Masters can apply on behalf of students.
# Only EXEAT_APPROVAL_ROLES may approve.
EXEAT_CREATE_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.HOUSEMASTER,
    StaffRole.HOUSE_TUTOR,
    StaffRole.TEACHER,
    StaffRole.FORM_MASTER,
)

# Conduct & Discipline: Recording infractions
CONDUCT_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.HOUSEMASTER,
    StaffRole.HOUSE_TUTOR,
)
CONDUCT_MANAGEMENT_ROLES = (*CONDUCT_ROLES, StaffRole.ACADEMIC_HEAD)

# Fees pages. Prices and approvals are for ADMIN_ROLES only.
FINANCE_ROLES = (StaffRole.HEADMASTER, StaffRole.ADMIN, StaffRole.BURSAR)

DISPUTE_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.HOUSEMASTER,
)

LATE_RETURN_ROLES = (
    *SCHOOL_WIDE_BOARDING_ROLES,
    StaffRole.HOUSEMASTER,
)

ROOM_ALLOCATION_ROLES = (
    *SCHOOL_WIDE_BOARDING_ROLES,
    StaffRole.HOUSEMASTER,
)

ACADEMIC_ENTITLEMENT_ROLES = frozenset(
    {
        StaffRole.ACADEMIC_HEAD,
        StaffRole.HOD,
        StaffRole.FORM_MASTER,
        StaffRole.TEACHER,
    }
)


def get_academic_school_wide_roles() -> tuple:
    """Return ACADEMIC_HEAD for school-wide student/conduct reads only when academic_features is enabled."""
    if feature_enabled("academic_features"):
        return (StaffRole.ACADEMIC_HEAD,)
    return ()


def has_entitled_role(user, *allowed_roles) -> bool:
    """
    Check whether `user` holds any of `allowed_roles` via `UserProfile.has_role`,
    suppressing academic roles when the tenant's `academic_features` entitlement is disabled.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    profile = get_user_profile(user)
    effective_allowed = (
        tuple(allowed_roles)
        if feature_enabled("academic_features")
        else tuple(r for r in allowed_roles if r not in ACADEMIC_ENTITLEMENT_ROLES)
    )
    if not effective_allowed:
        return False
    if getattr(user, "is_superuser", False):
        return True
    if not profile:
        return False
    return profile.has_role(*effective_allowed)

# Reports are restricted to System Admin (whole-school), Assistant Headmaster (Domestic)
# (chief of housing/welfare, boarding-scoped), Senior Housemaster (core housing registers,
# boarding-scoped), and assigned Housemasters (own house).
REPORT_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.HOUSEMASTER,
)

SENIOR_HOUSEMASTER_ALLOWED_REPORT_TYPES = frozenset(
    {
        "housing",
        "placement_exceptions",
        "room_register",
        "attendance",
        "attendance_league",
        "gate_conflicts",
        "exeats",
        "overdue_register",
        "movement_concerns",
        "discipline",
    }
)

HOUSEMASTER_ALLOWED_REPORT_TYPES = SENIOR_HOUSEMASTER_ALLOWED_REPORT_TYPES

DOMESTIC_HEAD_ALLOWED_REPORT_TYPES = SENIOR_HOUSEMASTER_ALLOWED_REPORT_TYPES | frozenset(
    {
        "boarding_kpi",
        "demographics",
        "approval_turnaround",
        "exeat_analytics",
        "conduct_normalized",
        "welfare_infirmary",
    }
)

# Basic operational reports stay included on Starter/Standard; only analytics,
# scheduled digests, SMS usage, and KPI packs require insights_reporting.
INSIGHTS_ONLY_REPORT_TYPES = frozenset(
    {
        "boarding_kpi",
        "demographics",
        "approval_turnaround",
        "exeat_analytics",
        "conduct_normalized",
        "welfare_infirmary",
        "intervention_effectiveness",
        "sms_usage",
    }
)


# These reports are only about houses, roll call, exeats or house and gate staff (D24).
SECONDARY_ONLY_REPORT_TYPES = frozenset(
    {
        "housing",
        "placement_exceptions",
        "room_register",
        "attendance",
        "attendance_league",
        "gate_conflicts",
        "exeats",
        "overdue_register",
        "approval_turnaround",
        "exeat_analytics",
        "movement_concerns",
        "conduct_normalized",
        "boarding_kpi",
        "demographics",
        "staff_activity",
    }
)


def default_report_type() -> str:
    """The report to open when none is named."""
    return (
        "housing" if feature_fits_school_level("boarding_management") else "discipline"
    )


def can_access_report_type(user, report_type):
    """Return whether the user's role and plan tier may access a report type."""
    if not user or not user.is_authenticated:
        return False
    if report_type in SECONDARY_ONLY_REPORT_TYPES and not feature_fits_school_level(
        "boarding_management"
    ):
        return False
    if user.is_superuser:
        allowed = True
    else:
        profile = get_user_profile(user)
        if not profile:
            return False
        if profile.has_role(*ADMIN_ROLES):
            allowed = True
        elif profile.has_role(StaffRole.DOMESTIC_HEAD):
            allowed = report_type in DOMESTIC_HEAD_ALLOWED_REPORT_TYPES
        elif profile.has_role(StaffRole.SENIOR_HOUSEMASTER):
            allowed = report_type in SENIOR_HOUSEMASTER_ALLOWED_REPORT_TYPES
        elif profile.has_role(StaffRole.HOUSEMASTER):
            allowed = report_type in HOUSEMASTER_ALLOWED_REPORT_TYPES
        else:
            allowed = False
    if not allowed:
        return False
    if report_type in INSIGHTS_ONLY_REPORT_TYPES:
        from tenancy.entitlements import feature_enabled

        return bool(feature_enabled("insights_reporting"))
    return True


def allowed_report_student_scopes(user) -> tuple:
    """Return allowed student_scope filter keys ('all', 'boarding', 'day') for `user`."""
    if not user or not user.is_authenticated:
        return ("boarding",)
    if user.is_superuser:
        return ("all", "boarding", "day")
    profile = get_user_profile(user)
    if profile and profile.has_role(*ADMIN_ROLES):
        return ("all", "boarding", "day")
    return ("boarding",)


def get_campus_scope(user):
    """Return the user's assigned Campus, or None for all-campus staff.

    Invariants (D11 / O-008):
    - Superusers and ADMIN accounts always have all-campus scope (None).
    - Staff with ``profile.campus_id is None`` retain all-campus scope (None),
      preserving single-campus deployments and existing tests.
    - Non-admin staff with ``profile.campus_id`` set are ALWAYS restricted to
      that campus, even when ``campus.is_active`` is False (fail closed).
    """
    if not user or not user.is_authenticated:
        raise PermissionDenied("An authenticated staff account is required.")
    if user.is_superuser:
        return None
    profile = get_user_profile(user)
    if profile is None or profile.has_role(*ADMIN_ROLES):
        return None
    if not profile.campus_id:
        return None
    # Load campus without filtering by is_active so deactivating a campus
    # never widens a restricted account back to school-wide access.
    from core.models import Campus

    campus = getattr(profile, "campus", None)
    if campus is None:
        campus = Campus.objects.filter(pk=profile.campus_id).first()
    if campus is None:
        raise PermissionDenied("Assigned campus could not be resolved.")
    return campus


def campus_filter_q(
    campus,
    campus_lookup="campus_id",
    *,
    fallback_campus_lookups=(),
):
    """Build a fail-closed Q filter for ``campus`` with optional legacy fallbacks.

    Matches rows where ``campus_lookup == campus.pk`` OR (``campus_lookup IS NULL``
    AND one of ``fallback_campus_lookups`` equals ``campus.pk``). Never matches
    rows belonging to another campus or completely untagged rows.
    """
    condition = Q(**{campus_lookup: campus.pk})
    if fallback_campus_lookups:
        null_primary = Q(**{f"{campus_lookup}__isnull": True})
        for fallback in fallback_campus_lookups:
            condition |= null_primary & Q(**{fallback: campus.pk})
    return condition


def filter_queryset_by_campus(
    user,
    queryset,
    campus_lookup="campus_id",
    *,
    fallback_campus_lookups=(),
):
    """Restrict ``queryset`` to the user's assigned campus, if any."""
    campus = get_campus_scope(user)
    if campus is None:
        return queryset
    return queryset.filter(
        campus_filter_q(
            campus,
            campus_lookup,
            fallback_campus_lookups=fallback_campus_lookups,
        )
    )


def filter_queryset_by_student_campus(user, queryset, student_lookup=""):
    """Restrict ``queryset`` to students on the user's assigned campus.

    ``student_lookup`` is the path to the student ("" for Student itself). A
    student without a campus of their own inherits their house's campus.
    """
    prefix = f"{student_lookup}__" if student_lookup else ""
    return filter_queryset_by_campus(
        user,
        queryset,
        f"{prefix}campus_id",
        fallback_campus_lookups=(f"{prefix}house__campus_id",),
    )


def is_medical_lead(user):
    """Whether this account may open the sick bay (D39).

    Only an active Medical Lead may. Administrators, the Headmaster and owner
    (superuser) accounts may not.
    """
    if not user.is_authenticated or not user.is_active or user.is_superuser:
        return False
    profile = get_user_profile(user)
    return bool(profile and profile.role == StaffRole.MEDICAL)


def sick_bay_cover_gap(open_visits):
    """Say what is missing when no Medical Lead can look after the sick bay (D35).

    Returns None when all is well. Otherwise ``no_lead`` says whether the school
    has no active Medical Lead at all, and ``students`` counts the students still
    checked in whom no Medical Lead can reach. A Medical Lead with a campus only
    reaches students of that campus. Owner (superuser) accounts do not count.
    ``open_visits`` is the school's open sick bay count, which the caller has.
    """
    if not feature_enabled("student_welfare"):
        return None
    lead_campuses = set(
        UserProfile.objects.filter(
            role=StaffRole.MEDICAL, user__is_active=True, user__is_superuser=False
        ).values_list("campus_id", flat=True)
    )
    if None in lead_campuses:
        return None
    if not lead_campuses:
        return {"no_lead": True, "students": open_visits}
    if not open_visits:
        return None
    reached = SickBayVisit.objects.filter(
        Q(checked_out_at__isnull=True),
        Q(student__campus_id__in=lead_campuses)
        | Q(
            student__campus_id__isnull=True,
            student__house__campus_id__in=lead_campuses,
        ),
    ).count()
    students = open_visits - reached
    return {"no_lead": False, "students": students} if students else None


def filter_whatsapp_conversations_by_campus(user, queryset):
    """Restrict parent conversations to guardians of students on the user's campus.

    A guardian with children on two campuses is visible to both. Numbers that match
    no guardian are visible only to staff without a campus.
    """
    if get_campus_scope(user) is None:
        return queryset
    from core.models import Student

    students = filter_queryset_by_student_campus(user, Student.objects.all())
    return queryset.filter(
        Q(guardian__in=students.values("guardian"))
        | Q(guardian__in=students.values("secondary_guardian"))
    )


def can_access_campus(user, campus_id, *, fallback_campus_id=None) -> bool:
    """Return True if ``user`` may access a record assigned to ``campus_id``."""
    scope = get_campus_scope(user)
    if scope is None:
        return True
    effective_campus_id = campus_id if campus_id is not None else fallback_campus_id
    return effective_campus_id is not None and str(effective_campus_id) == str(scope.pk)


def users_who_may_see(users, student):
    """Keep the staff who may be told about ``student`` (D11, D37).

    Staff assigned to a campus are told only about that campus. A student with no
    campus of their own takes the campus of their house.
    """
    house_campus_id = student.house.campus_id if student.house_id else None
    return [
        user
        for user in users
        if can_access_campus(
            user, student.campus_id, fallback_campus_id=house_campus_id
        )
    ]


def get_house_scope(user, *, school_wide_roles=()):
    """Return the user's house, or None for school-wide authorized staff."""
    if not user or not user.is_authenticated:
        raise PermissionDenied("An authenticated staff account is required.")

    profile = get_user_profile(user)
    if (
        user.is_superuser
        or (profile and profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES))
        or (
            profile
            and school_wide_roles
            and profile.has_role(*school_wide_roles)
        )
        or (
            profile
            and profile.role in (StaffRole.TEACHER, StaffRole.FORM_MASTER)
            and not getattr(user, "housemaster", None)
            and not profile.has_role(
                StaffRole.HOUSEMASTER,
                StaffRole.SENIOR_HOUSEMASTER,
                StaffRole.HOUSE_TUTOR,
            )
        )
    ):
        return None

    housemaster = getattr(user, "housemaster", None)
    if housemaster and housemaster.house_id:
        return housemaster.house

    # Fallback & auto-heal: resolve house from assigned roll-call dormitories
    if profile:
        first_dorm = profile.roll_call_dormitories.select_related("house").first()
        if first_dorm and first_dorm.house:
            if profile.has_role(
                StaffRole.HOUSEMASTER,
                StaffRole.SENIOR_HOUSEMASTER,
                StaffRole.HOUSE_TUTOR,
            ):
                from core.models import HouseMaster
                hm = HouseMaster.objects.filter(user=user).first()
                if hm:
                    if not hm.house_id:
                        hm.house = first_dorm.house
                        hm.save(update_fields=["house"])
                else:
                    # Guard against staff_id collisions
                    staff_id_val = user.username
                    if HouseMaster.objects.filter(staff_id=staff_id_val).exists():
                        staff_id_val = f"{user.username}-{user.pk}"
                    HouseMaster.objects.create(
                        user=user,
                        house=first_dorm.house,
                        full_name=f"{user.first_name} {user.last_name}".strip() or user.username,
                        staff_id=staff_id_val,
                        phone_number=profile.phone_number or "+233000000000",
                        is_senior_housemaster=profile.has_role(StaffRole.SENIOR_HOUSEMASTER),
                        assigned_dormitory=first_dorm,
                    )
            return first_dorm.house

    raise PermissionDenied(
        "This account must be assigned to a house before accessing house operations."
    )


def get_gate_house_scope(user):
    """Return no house filter for authorized school-wide gate operations."""
    if not user or not user.is_authenticated:
        raise PermissionDenied("An authenticated staff account is required.")

    profile = get_user_profile(user)
    if user.is_superuser or (profile and profile.has_role(*ADMIN_ROLES)):
        return None
    if profile and profile.role == StaffRole.GATE_OFFICER:
        return None
    raise PermissionDenied("This account is not authorized for gate operations.")


def filter_queryset_by_house(
    user,
    queryset,
    house_lookup,
    *,
    school_wide_roles=(),
    campus_lookup=None,
    fallback_campus_lookups=(),
):
    """Restrict a queryset by campus and house relation for non-privileged staff."""
    house = get_house_scope(user, school_wide_roles=school_wide_roles)
    if house is not None:
        queryset = queryset.filter(**{house_lookup: house.pk})
    campus = get_campus_scope(user)
    if campus is not None:
        resolved_lookup = campus_lookup
        resolved_fallbacks = fallback_campus_lookups
        if resolved_lookup is None:
            if house_lookup == "house_id":
                resolved_lookup = "campus_id"
                resolved_fallbacks = ("house__campus_id",)
            elif house_lookup.endswith("__house_id"):
                prefix = house_lookup[: -len("__house_id")]
                resolved_lookup = f"{prefix}__campus_id"
                resolved_fallbacks = (f"{house_lookup[: -len('_id')]}__campus_id",)
            elif house_lookup == "pk":
                resolved_lookup = "campus_id"
        if resolved_lookup is not None:
            queryset = queryset.filter(
                campus_filter_q(
                    campus,
                    resolved_lookup,
                    fallback_campus_lookups=resolved_fallbacks,
                )
            )
    return queryset


def get_roll_call_dormitories(user):
    """Return assigned roll-call dormitories, or None for school-wide staff."""
    if not user or not user.is_authenticated:
        raise PermissionDenied("An authenticated staff account is required.")

    profile = get_user_profile(user)
    if user.is_superuser or (profile and profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES)):
        return None
    if profile is None:
        return Dormitory.objects.none()
    return profile.roll_call_dormitories.all()


def filter_queryset_by_roll_call_dormitory(
    user,
    queryset,
    dormitory_lookup="dormitory_id",
    *,
    campus_lookup=None,
):
    """Restrict roll-call records to assigned dormitories and assigned campus."""
    dormitories = get_roll_call_dormitories(user)
    if dormitories is not None:
        queryset = queryset.filter(
            **{f"{dormitory_lookup}__in": dormitories.values("pk")}
        )
    campus = get_campus_scope(user)
    if campus is not None:
        resolved_lookup = campus_lookup
        if resolved_lookup is None:
            # "pk" means the queryset is Dormitory itself.
            if dormitory_lookup in ("dormitory_id", "pk"):
                resolved_lookup = "house__campus_id"
            elif dormitory_lookup.endswith("__dormitory_id"):
                prefix = dormitory_lookup[: -len("__dormitory_id")]
                resolved_lookup = f"{prefix}__house__campus_id"
        if resolved_lookup is not None:
            queryset = queryset.filter(**{resolved_lookup: campus.pk})
    return queryset


def _teacher_class_ids_for_profile(profile):
    """Return active ClassGroup IDs taught or form-mastered by this staff profile."""
    from core.models import AcademicYear, ClassGroup, FormMasterAssignment, TeacherClassification

    current_year = AcademicYear.objects.filter(is_current=True).first()
    tc_qs = TeacherClassification.objects.filter(teacher=profile)
    fm_qs = FormMasterAssignment.objects.filter(teacher=profile, is_active=True)
    if current_year is not None:
        tc_qs = tc_qs.filter(academic_year=current_year)
        fm_qs = fm_qs.filter(academic_year=current_year)

    class_ids = set(tc_qs.values_list("class_group_id", flat=True))
    class_ids.update(fm_qs.values_list("class_group_id", flat=True))
    if profile.user_id:
        class_ids.update(
            ClassGroup.objects.filter(form_master=profile).values_list("pk", flat=True)
        )
    return class_ids


def can_teacher_confirm_exeat(user, exeat) -> bool:
    """Return True if `user` may act on a teacher confirmation for this Exeat."""
    profile = get_user_profile(user)
    if profile is None:
        return False
    if (
        user.is_superuser
        or profile.is_admin
        or profile.is_domestic_head
        or profile.is_senior_housemaster
    ):
        return True
    if not (profile.is_teaching_staff or profile.has_role(StaffRole.FORM_MASTER)):
        return False
    if not exeat.student or not exeat.student.class_group_id:
        return False
    return exeat.student.class_group_id in _teacher_class_ids_for_profile(profile)


# Staff who may reach the sign-off action; can_sign_off_exeat decides each one.
EXEAT_SIGN_OFF_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.MEDICAL,
    StaffRole.TEACHER,
    StaffRole.FORM_MASTER,
)


def can_sign_off_exeat(user, exeat, confirmation_type) -> bool:
    """Return True if `user` may give or change this sign-off (D14)."""
    if user is None or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    profile = get_user_profile(user)
    if profile is None:
        return False
    if profile.is_admin or profile.is_domestic_head or profile.is_senior_housemaster:
        return True
    if confirmation_type == "teacher":
        return can_teacher_confirm_exeat(user, exeat)
    return (profile.role or "").lower() == confirmation_type


def teacher_sign_off_q(user) -> Q:
    """Match exeats whose teacher sign-off belongs to this member of staff (D14)."""
    from core.models import ExeatConfirmation

    profile = get_user_profile(user)
    if profile is None or not (
        profile.is_teaching_staff or profile.has_role(StaffRole.FORM_MASTER)
    ):
        return Q(pk__in=[])
    return Q(
        pk__in=ExeatConfirmation.objects.filter(
            confirmation_type="teacher"
        ).values("exeat_id"),
        student__class_group_id__in=_teacher_class_ids_for_profile(profile),
    )


def exeats_awaiting_teacher_sign_off(user):
    """Return pending exeats still waiting for this teacher's sign-off."""
    from core.models import ExeatConfirmation

    if not feature_enabled("exeat_gate") or not works_with_secondary_students(user):
        return Exeat.objects.none()
    return (
        filter_queryset_by_student_campus(user, Exeat.objects.all(), "student")
        .filter(
            teacher_sign_off_q(user),
            pk__in=ExeatConfirmation.objects.filter(
                confirmation_type="teacher",
                status=ExeatConfirmation.Status.PENDING,
            ).values("exeat_id"),
            status=Exeat.Status.PENDING,
        )
        .select_related("student", "student__class_group")
        .order_by("expected_departure")
    )


def exeat_requester_roles(user) -> tuple:
    """Give department and academic heads who also teach a teacher's exeat scope.

    Other teaching staff are already covered by ``get_house_scope``.
    """
    profile = get_user_profile(user)
    if (
        profile
        and profile.is_teaching_staff
        and profile.role in (StaffRole.HOD, StaffRole.ACADEMIC_HEAD)
    ):
        return (profile.role,)
    return ()


def filter_exeats_for_user(user, queryset):
    """Apply the correct exeat scope, including class-scoped teachers/form masters."""
    profile = get_user_profile(user)
    if (
        profile
        and not user.is_superuser
        and not profile.has_role(
            *SCHOOL_WIDE_BOARDING_ROLES,
            StaffRole.HOUSEMASTER,
            StaffRole.HOUSE_TUTOR,
            StaffRole.MEDICAL,
        )
    ):
        is_form_master = profile.has_role(StaffRole.FORM_MASTER)
        if profile.is_teaching_staff or is_form_master:
            assigned_class_ids = _teacher_class_ids_for_profile(profile)
            condition = Q(created_by=user)
            if assigned_class_ids:
                if profile.is_teaching_staff:
                    condition |= Q(
                        confirmations__confirmation_type="teacher",
                        student__class_group_id__in=assigned_class_ids,
                    )
                if is_form_master:
                    condition |= Q(student__class_group_id__in=assigned_class_ids)
            return filter_queryset_by_campus(
                user,
                queryset.filter(condition).distinct(),
                "student__campus_id",
                fallback_campus_lookups=("student__house__campus_id",),
            )
        if profile.role in (
            StaffRole.ACADEMIC_HEAD,
            StaffRole.HOD,
            StaffRole.COUNSELLOR,
            StaffRole.BURSAR,
        ):
            return queryset.none()
    if (
        profile
        and profile.has_role(StaffRole.MEDICAL)
        and not user.is_superuser
        and not profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES, StaffRole.HOUSEMASTER)
    ):
        return filter_queryset_by_campus(
            user,
            queryset.filter(exeat_type=Exeat.ExeatType.MEDICAL),
            "student__campus_id",
            fallback_campus_lookups=("student__house__campus_id",),
        )
    if profile and profile.role == StaffRole.GATE_OFFICER and not user.is_superuser:
        return filter_queryset_by_campus(
            user,
            queryset.filter(status=Exeat.Status.APPROVED),
            "student__campus_id",
            fallback_campus_lookups=("student__house__campus_id",),
        )
    return filter_queryset_by_house(user, queryset, "student__house_id")


def can_message_missing_parents(user) -> bool:
    """The Headmaster (or whoever stands in) and the Domestic Head (D47)."""
    from core.services.headmaster import has_final_say

    return has_final_say(user) or has_entitled_role(user, StaffRole.DOMESTIC_HEAD)


def role_required(*allowed_roles):
    """
    Require one of the allowed institutional roles.

    ActiveWorkspaceMiddleware separately enforces workspace selection for
    workspace-specific routes. Superusers bypass role checks.
    """
    def decorator(view_func):
        @wraps(view_func)
        def _wrapped_view(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect('core:login')
            if request.user.is_superuser:
                return view_func(request, *args, **kwargs)

            if has_entitled_role(request.user, *allowed_roles):
                return view_func(request, *args, **kwargs)

            messages.error(
                request,
                "Access denied: You do not have permission to access this area."
            )
            dashboard_url = reverse("core:dashboard")
            if (
                request.headers.get("HX-Request") == "true"
                and request.headers.get("HX-Boosted") != "true"
            ):
                return HttpResponse(status=204, headers={"HX-Redirect": dashboard_url})
            return redirect(dashboard_url)
        return _wrapped_view
    return decorator


def works_with_secondary_students(user) -> bool:
    """Whether SHS-only pages such as exeats are for this member of staff.

    In a combined school a teacher needs at least one SHS or SHTS class this
    year, as a subject teacher or in charge of the class.
    """
    configuration = SchoolConfiguration.for_levels()
    if not configuration.has_secondary_levels:
        return False
    if not configuration.has_basic_levels or getattr(user, "is_superuser", False):
        return True
    profile = get_user_profile(user)
    if not profile or profile.role not in (
        StaffRole.TEACHER,
        StaffRole.FORM_MASTER,
        StaffRole.HOD,
    ):
        return True
    cached = getattr(user, "_works_with_secondary", None)
    if cached is None:
        # A class with no level recorded is an older SHS class.
        cached = (
            profile.teaching_classifications.filter(academic_year__is_current=True)
            .exclude(class_group__school_level__in=BASIC_SCHOOL_LEVELS)
            .exists()
            or profile.form_master_assignments.filter(
                academic_year__is_current=True, is_active=True
            )
            .exclude(class_group__school_level__in=BASIC_SCHOOL_LEVELS)
            .exists()
        )
        user._works_with_secondary = cached
    return cached


def can_approve_exeat_check(user, exeat, profile=None) -> bool:
    """
    Checks if a user has jurisdictional authority to approve or reject a specific exeat.
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True

    profile = profile or get_user_profile(user)
    if not profile:
        return False
    if not profile.has_role(*EXEAT_APPROVAL_ROLES):
        return False
    if exeat.student_id and not can_access_campus(
        user,
        exeat.student.campus_id,
        fallback_campus_id=(
            exeat.student.house.campus_id if exeat.student.house_id else None
        ),
    ):
        return False
    if (
        not profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES, StaffRole.MEDICAL)
        and profile.has_role(StaffRole.HOUSEMASTER)
    ):
        housemaster = getattr(user, "housemaster", None)
        if (
            not housemaster
            or not housemaster.house_id
            or not exeat.student_id
            or exeat.student.house_id != housemaster.house_id
        ):
            return False
    return profile.can_approve_exeat(exeat)


def can_log_gate_check(user) -> bool:
    """
    Check whether a user may record departures/returns.

    Gate-duty enforcement is opt-in.  When enabled, a Gate Officer must have a
    current GateDutyAssignment; administrators remain able to cover the gate so
    a missing roster cannot lock the school out completely.
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True

    profile = get_user_profile(user)
    if not profile or not profile.can_log_gate_movement():
        return False
    if profile.is_admin:
        return True
    from core.services.operational import (
        active_gate_assignment,
        gate_duty_enforcement_enabled,
    )

    if not gate_duty_enforcement_enabled():
        return True
    return active_gate_assignment(user) is not None


# ---------------------------------------------------------------------------
# Academic Governance, Timetable & Teaching/Learning Permissions
# ---------------------------------------------------------------------------

TIMETABLE_MANAGEMENT_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.ACADEMIC_HEAD,
)

DEPARTMENT_ALLOCATION_ROLES = (
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.ACADEMIC_HEAD,
    StaffRole.HOD,
)

NON_TEACHING_ROLES = (
    StaffRole.UNASSIGNED,
    StaffRole.HEADMASTER,
    StaffRole.ADMIN,
    StaffRole.GATE_OFFICER,
    StaffRole.MEDICAL,
    StaffRole.COUNSELLOR,
    StaffRole.BURSAR,
)

DUAL_HAT_OFFICIAL_ROLES = (
    StaffRole.ACADEMIC_HEAD,
    StaffRole.DOMESTIC_HEAD,
    StaffRole.SENIOR_HOUSEMASTER,
    StaffRole.HOUSEMASTER,
    StaffRole.HOD,
    StaffRole.FORM_MASTER,
    StaffRole.HOUSE_TUTOR,
)

TEACHING_ELIGIBLE_ROLES = (
    StaffRole.TEACHER,
    *DUAL_HAT_OFFICIAL_ROLES,
)

TEACHING_WORKSPACE_ROLES = (
    StaffRole.TEACHER,
)


def is_subject_teacher_user(user) -> bool:
    """
    Return True strictly when `user` is an active classroom/subject teacher
    (either `role == TEACHER` or dual-hat `is_teacher=True` on an eligible official role).
    """
    if (
        not user
        or not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
    ):
        return False
    if not feature_enabled("academic_features"):
        return False
    profile = get_user_profile(user)
    return bool(profile and profile.is_teaching_staff)


def get_teaching_eligible_profiles_queryset():
    """Return active staff profiles marked as classroom/subject teachers."""
    return (
        UserProfile.objects.filter(user__is_active=True)
        .exclude(role__in=NON_TEACHING_ROLES)
        .filter(Q(role=StaffRole.TEACHER) | Q(is_teacher=True))
        .select_related("user", "department")
        .order_by("user__first_name", "user__last_name", "user__username")
    )


def get_form_master_eligible_profiles_queryset():
    """Return active staff profiles eligible for Form Master class assignment."""
    return (
        UserProfile.objects.filter(user__is_active=True)
        .exclude(role__in=NON_TEACHING_ROLES)
        .filter(
            Q(role__in=(StaffRole.FORM_MASTER, StaffRole.TEACHER))
            | Q(is_teacher=True)
        )
        .select_related("user", "department")
        .order_by("user__first_name", "user__last_name", "user__username")
    )


def get_hod_eligible_profiles_queryset():
    """Return active staff profiles eligible to head a Department (StaffRole.HOD)."""
    return (
        UserProfile.objects.filter(user__is_active=True, role=StaffRole.HOD)
        .select_related("user", "department")
        .order_by("user__first_name", "user__last_name", "user__username")
    )


def is_academic_head_or_admin(user) -> bool:
    """
    Return True if `user` is a System Administrator or Assistant Headmaster (Academics)
    authorized to oversee school-wide teaching/learning, timetable generation,
    and yearly Form Master assignments.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if user.is_superuser:
        return True
    profile = get_user_profile(user)
    return bool(profile and profile.can_oversee_teaching_learning)


def can_manage_timetable(user) -> bool:
    """Return True if `user` can configure bell schedules and trigger timetable generation."""
    if not feature_enabled("academic_features"):
        return False
    return is_academic_head_or_admin(user)


def is_hod_user(user) -> bool:
    """
    Return True if `user` is an HOD (or heads at least one Department),
    Assistant Headmaster (Academics), or System Administrator.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not feature_enabled("academic_features"):
        return False
    if is_academic_head_or_admin(user):
        return True
    if not SchoolConfiguration.for_levels().has_subject_departments:
        return False
    profile = get_user_profile(user)
    return bool(profile and profile.is_hod)


def is_form_master_user(user) -> bool:
    """Return True strictly if `user` holds the Form Master role or manages a class."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not feature_enabled("academic_features"):
        return False
    profile = get_user_profile(user)
    return bool(profile and profile.is_form_master)


def form_class_ids(user):
    """Return the ids of the classes this person is Form Master of this year."""
    from core.models import AcademicYear, ClassGroup, FormMasterAssignment

    profile = get_user_profile(user)
    if profile is None or not is_form_master_user(user):
        return set()
    assignments = FormMasterAssignment.objects.filter(is_active=True)
    if AcademicYear.objects.filter(is_current=True).exists():
        assignments = assignments.filter(academic_year__is_current=True)
    own = set(
        assignments.filter(teacher=profile).values_list("class_group_id", flat=True)
    )
    # The class record may still name last year's Form Master.
    own.update(
        ClassGroup.objects.filter(form_master=profile)
        .exclude(pk__in=assignments.values("class_group_id"))
        .values_list("pk", flat=True)
    )
    return own


def is_form_master_for_class(user, class_group, academic_year=None) -> bool:
    """Return True strictly if `user` is assigned as Form Master of `class_group` for the given year."""
    if (
        not user
        or not getattr(user, "is_authenticated", False)
        or class_group is None
    ):
        return False
    profile = get_user_profile(user)
    if not profile or profile.role in NON_TEACHING_ROLES:
        return False
    if not (profile.role == StaffRole.FORM_MASTER or profile.is_teaching_staff):
        return False
    from core.models import AcademicYear, FormMasterAssignment

    if academic_year is not None:
        if FormMasterAssignment.objects.filter(
            academic_year=academic_year,
            class_group=class_group,
            teacher=profile,
            is_active=True,
        ).exists():
            return True
        is_live_year = academic_year.is_current or not AcademicYear.objects.filter(
            is_current=True
        ).exists()
        if not is_live_year:
            return False
        if FormMasterAssignment.objects.filter(
            academic_year=academic_year,
            class_group=class_group,
            is_active=True,
        ).exists():
            return False
        return class_group.form_master_id == profile.pk

    if class_group.form_master_id == profile.pk:
        return True
    qs = FormMasterAssignment.objects.filter(
        class_group=class_group,
        teacher=profile,
        is_active=True,
    )
    if AcademicYear.objects.filter(is_current=True).exists():
        qs = qs.filter(academic_year__is_current=True)
    return qs.exists()


def can_access_class_group(user, class_group, academic_year=None) -> bool:
    """Return whether the user's campus assignment lets them open ``class_group``.

    This is only the campus check; callers still apply their own role checks.
    Classes the user directly teaches or manages stay open on any campus.
    """
    if can_access_campus(user, class_group.campus_id):
        return True
    if is_form_master_for_class(user, class_group, academic_year=academic_year):
        return True
    from core.models import TeacherClassification

    taught = TeacherClassification.objects.filter(
        teacher=get_user_profile(user), class_group=class_group
    )
    if academic_year is not None:
        taught = taught.filter(academic_year=academic_year)
    return taught.exists()


def can_lock_subject_assessment(user, subject=None) -> bool:
    """
    Return True strictly if `user` may lock or unlock an `Assessment` gradebook:
    the Headmaster, Assistant Headmasters (Academics), and HODs (scoped to subjects
    in the department(s) they head). A System Administrator may only where the school
    has no Headmaster (D36). Subject teachers cannot lock/unlock.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if not feature_enabled("academic_features"):
        return False
    profile = get_user_profile(user)
    if user.is_superuser or (
        profile and (profile.is_academic_head or profile.has_final_say)
    ):
        return True
    if not profile or not profile.is_hod:
        return False
    if subject is None:
        return True
    if not getattr(subject, "department_id", None):
        return False
    from core.models import Department

    return Department.objects.filter(pk=subject.department_id, head=profile).exists()


def can_submit_classroom_conduct(user) -> bool:
    """
    Return True strictly if `user` is an active teacher or Form Master allowed to use
    teacher student lookup and submit classroom/form conduct reports.

    Standalone non-teacher housemasters, HODs, Academic Heads, Counsellors,
    Medical, and Gate staff cannot submit teacher classroom conduct reports.
    """
    if (
        not user
        or not getattr(user, "is_authenticated", False)
        or not getattr(user, "is_active", False)
        or user.is_superuser
    ):
        return False
    if not feature_enabled("academic_features"):
        return False
    profile = get_user_profile(user)
    if not profile:
        return False
    return bool(profile.is_teaching_staff or profile.is_form_master)


def can_access_teaching_workspace(user) -> bool:
    """
    Return True strictly if `user` is marked as a classroom/subject teacher.
    Non-teacher admins, Academic Heads, HODs, Housemasters, Form Masters, and
    operational roles cannot access Subject Teacher / Teaching & Learning views.
    """
    return is_subject_teacher_user(user)


def get_available_workspaces(user):
    """
    Compute the ordered list of active institutional workspaces ("hats") a single
    authenticated staff account holds, enabling 1-click switching without logging out.
    """
    if not user or not getattr(user, "is_authenticated", False):
        return []
    profile = get_user_profile(user)
    workspaces = []
    seen = set()

    def _add(key: str, label: str, url_name: str):
        if key not in seen:
            seen.add(key)
            workspaces.append({"key": key, "label": label, "url_name": url_name})

    if user.is_superuser or (profile and profile.has_role(StaffRole.ADMIN)):
        _add("admin", "Executive Admin", "core:dashboard")
        if profile and profile.is_teaching_staff and feature_enabled("academic_features"):
            _add("teaching", "Subject Teacher", "core:teaching_hub")
        return workspaces

    if not profile:
        return workspaces

    academic_enabled = feature_enabled("academic_features")
    boarding_enabled = feature_enabled("boarding_management")
    movement_enabled = feature_enabled("movement_safety")
    welfare_enabled = feature_enabled("student_welfare")
    has_domestic_head = profile.is_domestic_head if boarding_enabled else False
    has_boarding = (
        bool(
            profile.has_role(
                StaffRole.SENIOR_HOUSEMASTER, StaffRole.HOUSEMASTER, StaffRole.HOUSE_TUTOR
            )
            or getattr(user, "housemaster", None)
        )
        if boarding_enabled
        else False
    )
    has_acad_head = profile.is_academic_head if academic_enabled else False
    has_hod = (
        profile.is_hod
        if academic_enabled
        and SchoolConfiguration.for_levels().has_subject_departments
        else False
    )
    has_form_master = profile.is_form_master if academic_enabled else False
    has_teaching = profile.is_teaching_staff if academic_enabled else False

    hat_specs = {}
    if has_domestic_head:
        hat_specs["domestic_head"] = (
            "Assistant Headmaster (Domestic)",
            "core:domestic_head_dashboard",
        )
    if has_boarding:
        hat_specs["boarding"] = ("Boarding & House", "core:dashboard")
    if has_acad_head:
        hat_specs["academic_head"] = (
            "Assistant Headmaster (Academics)",
            "core:academic_head_dashboard",
        )
    if movement_enabled and profile.role == StaffRole.GATE_OFFICER:
        hat_specs["gate"] = ("Gate Operations", "core:gate_dashboard")
    if welfare_enabled and profile.role == StaffRole.MEDICAL:
        hat_specs["medical"] = ("Infirmary / Medical", "core:sick_bay_visits")
    if welfare_enabled and profile.role == StaffRole.COUNSELLOR:
        hat_specs["counsellor"] = ("Guidance & Counselling", "core:dashboard")
    if profile.role == StaffRole.BURSAR:
        hat_specs["bursar"] = ("School Fees", "finance:fees_dashboard")
    if has_hod:
        hat_specs["hod"] = ("HOD Department", "core:hod_dashboard")
    if has_form_master:
        hat_specs["form_master"] = (
            staff_role_label(StaffRole.FORM_MASTER),
            "core:form_master_dashboard",
        )
    if has_teaching:
        hat_specs["teaching"] = ("Subject Teacher", "core:teaching_hub")

    primary_key_map = {
        StaffRole.DOMESTIC_HEAD: "domestic_head",
        StaffRole.SENIOR_HOUSEMASTER: "boarding",
        StaffRole.HOUSEMASTER: "boarding",
        StaffRole.HOUSE_TUTOR: "boarding",
        StaffRole.ACADEMIC_HEAD: "academic_head",
        StaffRole.HOD: "hod",
        StaffRole.FORM_MASTER: "form_master",
        StaffRole.TEACHER: "teaching",
        StaffRole.GATE_OFFICER: "gate",
        StaffRole.MEDICAL: "medical",
        StaffRole.COUNSELLOR: "counsellor",
        StaffRole.BURSAR: "bursar",
    }
    primary_key = primary_key_map.get(profile.role)
    if primary_key and primary_key in hat_specs:
        label, url_name = hat_specs[primary_key]
        _add(primary_key, label, url_name)

    for key in (
        "domestic_head",
        "boarding",
        "academic_head",
        "hod",
        "form_master",
        "teaching",
        "gate",
        "medical",
        "counsellor",
        "bursar",
    ):
        if key in hat_specs:
            label, url_name = hat_specs[key]
            _add(key, label, url_name)

    return workspaces


_REFERRER_WORKSPACES = (
    "admin",
    "domestic_head",
    "boarding",
    "academic_head",
    "form_master",
    "hod",
    "teaching",
    "medical",
)

# Tuples represent shared routes that accept more than one active workspace;
# the existing role checks still authorize each specific action.
_WORKSPACE_URL_ROUTE_MAP = {
    "domestic_head_dashboard": "domestic_head",
    "academic_head_dashboard": ("admin", "academic_head"),
    "timetable_dashboard": ("admin", "academic_head"),
    "timetable_curriculum": ("admin", "academic_head"),
    "timetable_settings": ("admin", "academic_head"),
    "timetable_generate": ("admin", "academic_head"),
    "timetable_generate_status": ("admin", "academic_head"),
    "timetable_notify_teachers": ("admin", "academic_head"),
    "classroom_timetable": ("admin", "academic_head", "hod", "form_master", "teaching"),
    "timetable_update_slot": ("admin", "academic_head"),
    "teacher_timetable": ("admin", "academic_head", "hod", "form_master", "teaching"),
    "print_classroom_timetable": ("admin", "academic_head", "hod", "form_master", "teaching"),
    "print_teacher_timetable": ("admin", "academic_head", "hod", "form_master", "teaching"),
    "print_all_timetables": ("admin", "academic_head"),
    "hod_dashboard": ("admin", "hod"),
    "form_master_dashboard": "form_master",
    "form_master_detail": ("admin", "academic_head", "form_master"),
    "teaching_hub": "teaching",
    "teachers_dashboard_alias": "teaching",
    "teacher_preferences": "teaching",
    "lesson_attendance": "teaching",
    # Heads open marks from their own dashboards to approve or return them.
    "subject_assessment": ("admin", "teaching", "academic_head", "hod"),
    "teacher_student_lookup": ("admin", "teaching", "form_master", "boarding"),
    "teacher_incident_list": (
        "admin",
        "domestic_head",
        "boarding",
        "teaching",
        "form_master",
        "hod",
        "academic_head",
    ),
    "teacher_incident_create": ("admin", "boarding", "teaching", "form_master", "hod"),
    "teacher_incident_detail": (
        "admin",
        "domestic_head",
        "boarding",
        "teaching",
        "form_master",
        "hod",
        "academic_head",
    ),
    "student_registry": ("admin", "domestic_head", "boarding", "academic_head"),
    "student_create": ("admin",),
    "student_promotion": ("admin",),
    "student_status_requests": ("admin", "domestic_head", "boarding", "academic_head"),
    "student_status_request_create": (
        "admin",
        "domestic_head",
        "boarding",
        "academic_head",
    ),
    "student_status_request_detail": (
        "admin",
        "domestic_head",
        "boarding",
        "academic_head",
    ),
    "student_status_request_decide": (
        "admin",
        "domestic_head",
        "boarding",
        "academic_head",
    ),
    "student_registration_options": ("admin", "domestic_head", "boarding", "academic_head"),
    "student_import": ("admin",),
    "student_import_template": ("admin",),
    "configuration_rooms_bulk_create": ("admin",),
    "student_record": ("admin", "domestic_head", "boarding", "academic_head"),
    "student_id_card": ("admin",),
    "student_rotate_public_token": ("admin",),
    "student_edit": ("admin", "domestic_head", "boarding", "academic_head"),
    "student_contacts": ("admin", "domestic_head", "boarding", "academic_head"),
    "parent_contact_create": ("admin", "domestic_head", "boarding", "academic_head"),
    "parent_follow_ups": ("admin", "domestic_head", "boarding", "academic_head"),
    "parent_follow_up_done": ("admin", "domestic_head", "boarding", "academic_head"),
    "student_photo": (
        "admin",
        "domestic_head",
        "boarding",
        "gate",
        "teaching",
        "form_master",
        "hod",
        "academic_head",
    ),
    "house_list": ("admin", "domestic_head", "boarding"),
    "house_roster": ("admin", "domestic_head", "boarding"),
    "house_student_roster": ("admin", "domestic_head", "boarding"),
    "house_student_assignment": ("admin", "domestic_head", "boarding"),
    "house_bulk_room_assignment": ("admin", "domestic_head", "boarding"),
    "house_auto_placement": ("admin", "domestic_head", "boarding"),
    "house_room_bed_allocation": ("admin", "domestic_head", "boarding"),
    "house_assign_vacant_bed": ("admin", "domestic_head", "boarding"),
    "house_bunk_chart": ("admin", "domestic_head", "boarding"),
    "exeat_list": ("admin", "domestic_head", "boarding", "medical", "teaching", "form_master"),
    "exeat_approvals": ("admin", "domestic_head", "boarding", "medical"),
    "exeat_create": ("admin", "domestic_head", "boarding", "teaching", "form_master"),
    "exeat_detail": ("admin", "domestic_head", "boarding", "medical", "teaching", "form_master"),
    "exeat_review": ("admin", "domestic_head", "boarding", "medical"),
    "exeat_bulk_approve": ("admin", "domestic_head", "boarding", "medical"),
    "exeat_action": ("admin", "domestic_head", "boarding", "medical", "teaching"),
    "exeat_withdraw": (
        "admin",
        "domestic_head",
        "boarding",
        "medical",
        "teaching",
        "form_master",
    ),
    "exeat_reissue_guardian_link": ("admin", "domestic_head", "boarding"),
    "exeat_reconcile": ("admin", "domestic_head", "boarding", "teaching"),
    "exeat_reschedule": ("admin", "domestic_head", "boarding"),
    "exeat_override": ("admin", "domestic_head", "boarding", "medical"),
    "exeat_record_guardian_decision": ("admin", "domestic_head", "boarding"),
    "exeat_confirmation": ("admin", "domestic_head", "boarding", "medical", "teaching", "form_master"),
    "exeat_review_queue": ("admin", "domestic_head", "medical"),
    "exeat_review_decision": ("admin", "domestic_head", "medical"),
    "student_search": (
        "admin",
        "domestic_head",
        "boarding",
        "medical",
        "teaching",
        "form_master",
        "gate",
        "academic_head",
    ),
    "roll_call_sessions": ("admin", "domestic_head", "boarding"),
    "roll_call_create": ("admin", "domestic_head", "boarding"),
    "roll_call_print_sheet": ("admin", "domestic_head", "boarding"),
    "roll_call_complete": ("admin", "domestic_head", "boarding"),
    "roll_call_delete": ("admin", "domestic_head", "boarding"),
    "roll_call_notification_read": ("admin", "domestic_head", "boarding"),
    "roll_call_mark_all_present": ("admin", "domestic_head", "boarding"),
    "roll_call_update_entry": ("admin", "domestic_head", "boarding"),
    "roll_call_resolve_absence_follow_up": ("admin", "domestic_head", "boarding"),
    "roll_call_corrections": ("admin", "domestic_head", "boarding"),
    "roll_call_correction_request": ("admin", "domestic_head", "boarding"),
    "roll_call_correction_review": ("admin", "domestic_head", "boarding"),
    "roll_call_correction_cancel": ("admin", "domestic_head", "boarding"),
    "roll_call_staff_assignments": ("admin", "domestic_head", "boarding"),
    "conduct_list": ("admin", "domestic_head", "boarding", "academic_head"),
    "conduct_export": ("admin", "domestic_head", "boarding", "academic_head"),
    "incident_create": ("admin", "domestic_head", "boarding", "academic_head"),
    "incident_detail": ("admin", "domestic_head", "boarding", "academic_head"),
    "dispute_cases": ("admin", "domestic_head", "boarding"),
    "dispute_create": ("admin", "domestic_head", "boarding"),
    "dispute_roll_call_entries": ("admin", "domestic_head", "boarding"),
    "dispute_exeats": ("admin", "domestic_head", "boarding"),
    "dispute_detail": ("admin", "domestic_head", "boarding"),
    "late_return_incidents": ("admin", "domestic_head", "boarding"),
    "late_return_incident_resolve": ("admin", "domestic_head", "boarding"),
    "movement_concerns": ("admin", "domestic_head", "boarding"),
    "movement_concern_review": ("admin", "domestic_head", "boarding"),
    "dormitory_capacity_exceptions": ("admin", "domestic_head"),
    "gate_dashboard": ("admin", "gate"),
    "gate_security": ("admin", "gate"),
    "gate_find_student": ("admin", "gate"),
    "gate_terminal_action": ("admin", "gate"),
    "gate_verify_pass": ("admin", "gate"),
    "gate_print_sheet": ("admin", "gate"),
    "gate_visitors": ("admin", "gate"),
    "gate_visitor_bulk_checkout": ("admin", "gate"),
    "gate_visitor_checkout": ("admin", "gate"),
    "gate_visitors_print": ("admin", "gate"),
    "gate_duty_assignments": ("admin", "gate"),
    "gate_duty_cancel": ("admin", "gate"),
    "sick_bay_visits": "medical",
    "sick_bay_visit_checkout": "medical",
    "health_records": "medical",
    "health_student": "medical",
    "health_alert_action": "medical",
    "health_upload": "medical",
    "health_template": "medical",
    "guidance_cases": ("admin", "counsellor"),
    "guidance_case_detail": "counsellor",
    "guidance_case_action": "counsellor",
    "guidance_case_open": "counsellor",
    "guidance_refer_search": (*_REFERRER_WORKSPACES, "counsellor"),
    "guidance_refer": _REFERRER_WORKSPACES,
    "guidance_referrals": _REFERRER_WORKSPACES,
    "reports": ("admin", "domestic_head", "boarding"),
    "reports_print": ("admin", "domestic_head", "boarding"),
    "report_export": ("admin", "domestic_head", "boarding"),
    "scheduled_report_emails": ("admin", "domestic_head", "boarding"),
    "boarding_kpi": ("admin", "domestic_head"),
    "boarding_kpi_export": ("admin", "domestic_head"),
    "boarding_demographics": ("admin", "domestic_head"),
    "sms_usage": ("admin",),
    "sms_delivery_detail": ("admin",),
    "group_sms": ("admin", "domestic_head"),
    "sms_opt_out": ("admin",),
    "config_audit": ("admin",),
    "activity_history": ("admin",),
    "operational_settings": ("admin",),
    "school_identity_settings": ("admin",),
    "send_staff_password_reset": ("admin",),
    "staff_invites": ("admin",),
    "staff_invite_cancel": ("admin",),
    "staff_invite_send_again": ("admin",),
    "staff_invites_upload": ("admin",),
    "staff_invites_template": ("admin",),
    "student_id_export_create": ("admin",),
    "student_id_export_download": ("admin",),
    "whatsapp_inbox": ("admin", "domestic_head"),
    "whatsapp_reply": ("admin", "domestic_head"),
    "whatsapp_resolve_conversation": ("admin", "domestic_head"),
    "configuration": ("admin",),
    "grading_scales": ("admin",),
    "configuration_entity_create": ("admin",),
    "configuration_entity_update": ("admin",),
    "configuration_entity_delete": ("admin",),
    "set_active_term": ("admin",),
    "set_active_year": ("admin",),
    "set_sms_enabled": ("admin",),
    "set_whatsapp_enabled": ("admin",),
    "set_whatsapp_two_way": ("admin",),
    "set_whatsapp_welcome": ("admin",),
    # Routes in the finance app.
    "fees_dashboard": ("admin", "bursar"),
    "fees_online": ("admin", "bursar"),
    "fees_online_check": ("admin", "bursar"),
    "fees_prices": ("admin", "bursar"),
    "fees_price_create": ("admin",),
    "fees_price_edit": ("admin",),
    "fees_price_delete": ("admin",),
    "fees_bill_run": ("admin", "bursar"),
    "fees_student_account": ("admin", "bursar"),
    "fees_payment_create": ("admin", "bursar"),
    "fees_receipt": ("admin", "bursar"),
    "fees_requests": ("admin", "bursar"),
    "fees_request_create": ("admin", "bursar"),
    "fees_request_decide": ("admin", "bursar"),
    "fees_owing": ("admin", "bursar"),
    "fees_cash_closing": ("admin", "bursar"),
    "fees_payment_modes": ("admin", "bursar"),
    # The school's own pages in the pta app. PTA officers have no workspace.
    "pta_school": ("admin",),
    "pta_school_chairman_create": ("admin",),
    "pta_school_chairman_link": ("admin",),
    "pta_school_chairman_end": ("admin",),
    "pta_school_summary": ("admin",),
}


def get_workspaces_for_route(route_name):
    """Return the workspace keys associated with a named route."""
    route_workspaces = _WORKSPACE_URL_ROUTE_MAP.get(route_name, ())
    if isinstance(route_workspaces, str):
        return (route_workspaces,)
    return route_workspaces


def resolve_active_workspace(request):
    """Resolve the user's current active workspace key from route, session, or primary hat."""
    workspaces = get_available_workspaces(getattr(request, "user", None))
    if not workspaces:
        return None
    valid_keys = {w["key"] for w in workspaces}

    url_name = getattr(getattr(request, "resolver_match", None), "url_name", "") or ""
    session = getattr(request, "session", None)
    session_key = session.get("active_workspace") if session is not None else None
    if session_key == "teacher" and "teaching" in valid_keys:
        return "teaching"
    route_keys = get_workspaces_for_route(url_name)
    if session_key in route_keys and session_key in valid_keys:
        return session_key
    if session_key not in valid_keys and workspaces[0]["key"] in route_keys:
        return workspaces[0]["key"]
    route_key = next((key for key in route_keys if key in valid_keys), None)
    if route_key:
        return route_key
    if session_key in valid_keys:
        return session_key
    return workspaces[0]["key"]


def is_active_workspace(request, workspace_key):
    """Check the selected workspace without inferring one from an unrelated route."""
    session = getattr(request, "session", None)
    session_key = session.get("active_workspace") if session is not None else None
    if session_key == "teacher":
        session_key = "teaching"
    if session_key:
        return session_key == workspace_key
    return resolve_active_workspace(request) == workspace_key


