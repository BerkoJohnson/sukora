"""Role-scoped cross-workflow search for authenticated staff."""
from __future__ import annotations

from django.db.models import Q

from core.api.base import api_endpoint, success
from core.api.serializers import (
    dormitory_payload,
    exeat_summary,
    house_payload,
    student_summary,
)
from core.api.views.conduct import _conduct_payload, _conduct_queryset
from core.models import Dormitory, Exeat, House, StaffRole, Student
from core.permissions import (
    CONDUCT_MANAGEMENT_ROLES,
    EXEAT_CREATE_ROLES,
    EXEAT_ROLES,
    SCHOOL_WIDE_BOARDING_ROLES,
    STUDENT_RECORD_ROLES,
    filter_exeats_for_user,
    filter_queryset_by_house,
    get_academic_school_wide_roles,
    has_entitled_role,
)

SEARCH_ROLES = tuple(
    dict.fromkeys(
        (
            *EXEAT_ROLES,
            *EXEAT_CREATE_ROLES,
            *CONDUCT_MANAGEMENT_ROLES,
            *STUDENT_RECORD_ROLES,
            StaffRole.GATE_OFFICER,
        )
    )
)


@api_endpoint(["GET"], roles=SEARCH_ROLES)
def global_search(request):
    query = (request.GET.get("q") or "").strip()
    empty = {
        "students": [],
        "exeats": [],
        "houses": [],
        "dormitories": [],
        "conduct_records": [],
    }
    if len(query) < 2:
        return success(
            request,
            {
                "query": query,
                "is_short": True,
                **empty,
                "counts": {key: 0 for key in empty},
                "total_results": 0,
            },
        )

    user = request.api_user
    results = {**empty, "query": query, "is_short": False}

    student_roles = (*STUDENT_RECORD_ROLES, StaffRole.HOUSE_TUTOR)
    if has_entitled_role(user, *student_roles):
        students = Student.objects.filter(
            Q(full_name__icontains=query)
            | Q(admission_no__icontains=query)
            | Q(index_number__icontains=query)
        ).select_related(
            "programme",
            "house",
            "dormitory",
            "room",
            "class_group",
            "guardian",
            "secondary_guardian",
        )
        students = filter_queryset_by_house(
            user,
            students,
            "house_id",
            school_wide_roles=get_academic_school_wide_roles(),
        )
        results["students"] = [
            student_summary(request, row) for row in students[:5]
        ]

    from tenancy.entitlements import feature_enabled

    movement_enabled = feature_enabled("movement_safety")
    boarding_enabled = feature_enabled("boarding_management")
    welfare_enabled = feature_enabled("student_welfare")

    if movement_enabled and has_entitled_role(user, *EXEAT_ROLES, *EXEAT_CREATE_ROLES):
        exeats = filter_exeats_for_user(
            user,
            Exeat.objects.select_related(
                "student",
                "student__house",
                "student__dormitory",
                "student__class_group",
                "academic_term",
                "movement",
                "reconciliation",
            ).filter(
                Q(exeat_number__icontains=query)
                | Q(destination__icontains=query)
                | Q(student__full_name__icontains=query)
                | Q(student__admission_no__icontains=query)
                | Q(student__index_number__icontains=query)
            ).order_by("-created_at"),
        )
        results["exeats"] = [exeat_summary(row) for row in exeats[:5]]

    if boarding_enabled and has_entitled_role(user, *SCHOOL_WIDE_BOARDING_ROLES):
        houses = filter_queryset_by_house(
            user,
            House.objects.filter(name__icontains=query).order_by(
                "display_order", "name"
            ),
            "pk",
        )
        results["houses"] = [house_payload(row) for row in houses[:4]]
        dormitories = filter_queryset_by_house(
            user,
            Dormitory.objects.select_related("house")
            .filter(Q(name__icontains=query) | Q(house__name__icontains=query))
            .order_by("house__display_order", "house__name", "name"),
            "house_id",
            campus_lookup="house__campus_id",
        )
        results["dormitories"] = [
            dormitory_payload(row) for row in dormitories[:4]
        ]

    if welfare_enabled and has_entitled_role(user, *CONDUCT_MANAGEMENT_ROLES):
        conduct = _conduct_queryset(user).filter(
            Q(offense__icontains=query)
            | Q(student__full_name__icontains=query)
            | Q(action_taken__icontains=query)
        ).order_by("-created_at")
        results["conduct_records"] = [
            _conduct_payload(request, row) for row in conduct[:5]
        ]

    results["counts"] = {
        key: len(value)
        for key, value in results.items()
        if key in empty
    }
    results["total_results"] = sum(results["counts"].values())
    return success(request, results)
