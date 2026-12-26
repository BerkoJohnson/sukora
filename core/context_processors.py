"""
Context processor supplying top command bar notifications and authenticated user metadata.
"""
from types import SimpleNamespace
from typing import Dict, Any, List
from django.conf import settings
from django.core.cache import cache
from django.db import DatabaseError
from django.urls import Resolver404, resolve, reverse
from django.utils import timezone
from django.db.models import Count, Q
from schoolsystem.cache import cache_set_on_commit
from tenancy.entitlements import feature_enabled
from core.models import (
    Exeat, ExeatReconciliation, DisciplinaryRecord, SchoolConfiguration,
    SMSConfiguration, StaffNotification, StaffRole, House, Student,
    WhatsAppConfiguration, WhatsAppConversation,
    get_user_profile, get_approvable_pending_for_user, staff_role_label,
)
from core.services.whatsapp import (
    WHATSAPP_NEEDS_REPLY_CACHE_KEY,
    is_whatsapp_available_for_current_tenant,
)
from core.services.headmaster import lacks_final_say
from core.services.occupancy import ACTIVE_ENROLLMENT_STATUSES, active_boarders
from core.permissions import (
    ADMIN_ROLES,
    DOMESTIC_LEADERSHIP_ROLES,
    SCHOOL_WIDE_BOARDING_ROLES,
    FINANCE_ROLES,
    STUDENT_MANAGEMENT_ROLES,
    STUDENT_RECORD_ROLES,
    ROLL_CALL_ROLES,
    GATE_ROLES,
    EXEAT_ROLES,
    EXEAT_APPROVAL_ROLES,
    EXEAT_CREATE_ROLES,
    CONDUCT_ROLES,
    PARENT_CONTACT_ROLES,
    REPORT_ROLES,
    can_access_report_type,
    exeats_awaiting_teacher_sign_off,
    filter_queryset_by_student_campus,
    filter_whatsapp_conversations_by_campus,
    get_campus_scope,
    can_log_gate_check,
    can_manage_timetable,
    is_academic_head_or_admin,
    is_hod_user,
    is_form_master_user,
    can_submit_classroom_conduct,
    can_access_teaching_workspace,
    get_available_workspaces,
    get_workspaces_for_route,
    is_active_workspace,
    resolve_active_workspace,
    works_with_secondary_students,
)


# Exeat alerts open for the staff who run movement; the teaching workspaces only
# show a teacher's own requests and sign-offs.
_MOVEMENT_WORKSPACES = ("admin", "domestic_head", "boarding", "medical")
_SIGN_OFF_WORKSPACES = ("teaching", "form_master")


def _workspace_to_open(allowed_keys, workspaces, active_key):
    """Return the workspace to switch to first, or None if the page opens here."""
    usable = [w for w in workspaces if w["key"] in allowed_keys]
    if not usable or any(w["key"] == active_key for w in usable):
        return None
    return usable[0]


def _alert_workspace_keys(alert):
    """Return the workspaces in which an alert's page opens."""
    if alert["category"] in ("overdue", "unresolved", "pending"):
        return _MOVEMENT_WORKSPACES
    if alert["category"] == "sign_off":
        return _SIGN_OFF_WORKSPACES
    try:
        return get_workspaces_for_route(resolve(alert["url"].split("?")[0]).url_name)
    except Resolver404:
        return ()


def _opens_in_current_workspace(request, route_name) -> bool:
    """Match ActiveWorkspaceMiddleware, so a link is offered only where it opens."""
    own_keys = {space["key"] for space in get_available_workspaces(request.user)}
    usable = own_keys.intersection(get_workspaces_for_route(route_name))
    return not usable or any(is_active_workspace(request, key) for key in usable)


def _resolve_header_cache_schema(request=None) -> str:
    """Resolve the active schema name consistently for cache keys and invalidation."""
    tenant = getattr(request, "tenant", None) if request is not None else None
    schema_name = getattr(tenant, "schema_name", None)
    if not schema_name:
        try:
            from django_pgschemas.schema import get_current_schema

            current = get_current_schema()
            schema_name = getattr(current, "schema_name", None)
        except Exception:
            schema_name = None
    return schema_name or "public"


def invalidate_header_context_cache(user_id=None, schema_name=None, request=None):
    """Invalidate cached header alerts and sidebar house counts when data changes."""
    resolved_schema = schema_name or _resolve_header_cache_schema(request)
    cache.delete(f"sidebar_houses:{resolved_schema}")

    version_key = f"header_alerts_ver:{resolved_schema}"
    try:
        header_version = cache.incr(version_key)
    except ValueError:
        header_version = 1
        cache.set(version_key, header_version, timeout=None)

    resolved_user_id = getattr(user_id, "pk", user_id)
    if not resolved_user_id:
        return
    cache.delete(
        f"header_alerts:{resolved_schema}:{resolved_user_id}:v{header_version}"
    )


def _is_htmx_partial_request(request) -> bool:
    """Return True for non-boosted HTMX fragment requests that omit base.html."""
    htmx = getattr(request, "htmx", None)
    if htmx is not None:
        return bool(htmx) and not getattr(htmx, "boosted", False)
    headers = getattr(request, "headers", None)
    if headers is not None:
        return headers.get("HX-Request") == "true" and headers.get("HX-Boosted") != "true"
    return False


def get_user_initials(user) -> str:
    """
    Computes a clean 2-character monogram / initials string from a User instance.

    Examples:
        - Kwame Mensah -> 'KM'
        - admin -> 'AD'
        - John -> 'JO'
    """
    if not user or not user.is_authenticated:
        return "AD"

    first = (user.first_name or "").strip()
    last = (user.last_name or "").strip()

    if first and last:
        return f"{first[0].upper()}{last[0].upper()}"
    elif first:
        return first[:2].upper()
    elif user.username:
        clean_user = user.username.strip()
        if len(clean_user) >= 2:
            return clean_user[:2].upper()
        return clean_user.upper()
    return "AD"


def get_school_configuration_safe() -> SchoolConfiguration:
    """Return the school's singleton configuration, or an unsaved default.

    The public Eden Creative Systems website is served from the PostgreSQL
    ``public`` schema, which intentionally contains no ``core_*`` tables.
    Rendering a public page there must not raise a database error, so a
    missing table degrades to an empty (unsaved) configuration instance
    instead of a 500. The authenticated application is unaffected because its
    tables always exist in the tenant schema.
    """
    try:
        return SchoolConfiguration.get_solo()
    except DatabaseError:
        return SchoolConfiguration()


def sms_dispatch_enabled_safe() -> bool:
    """Whether guardian SMS may be composed right now.

    Same reasoning as ``get_school_configuration_safe``: the public schema has
    no ``core_*`` tables, so a nav render there degrades to "paused" instead of
    a 500.
    """
    try:
        return SMSConfiguration.is_enabled()
    except DatabaseError:
        return False


def _feature_enabled_safe(feature_key: str) -> bool:
    try:
        return feature_enabled(feature_key)
    except DatabaseError:
        return False


def sms_dispatch_entitled_safe() -> bool:
    """Whether this tenant's plan permits guardian SMS."""
    return _feature_enabled_safe("guardian_communication")


def whatsapp_available_safe() -> bool:
    """Whether WhatsApp add-on is configured for the current school tenant."""
    try:
        return is_whatsapp_available_for_current_tenant()
    except DatabaseError:
        return False


def whatsapp_enabled_safe() -> bool:
    """Whether WhatsApp notifications are enabled for the active school."""
    try:
        return WhatsAppConfiguration.is_enabled()
    except DatabaseError:
        return False


def whatsapp_needs_reply_count_safe(user) -> int:
    """Return cached count of parent WhatsApp conversations needing ``user``'s attention."""
    try:
        campus = get_campus_scope(user)
        campus_key = str(campus.pk) if campus is not None else "all"
        # One entry holds every campus's count, so a single delete clears them all.
        counts = cache.get(WHATSAPP_NEEDS_REPLY_CACHE_KEY)
        if not isinstance(counts, dict):
            counts = {}
        if campus_key in counts:
            return counts[campus_key]
        count = filter_whatsapp_conversations_by_campus(
            user,
            WhatsAppConversation.objects.filter(
                needs_staff_reply=True,
                is_resolved=False,
            ),
        ).count()
        cache_set_on_commit(
            WHATSAPP_NEEDS_REPLY_CACHE_KEY,
            {**counts, campus_key: count},
            timeout=30,
        )
        return count
    except DatabaseError:
        return 0


def _guest_context(school_configuration: SchoolConfiguration) -> Dict[str, Any]:
    """Return the context shape used for a visitor with no staff session."""
    return {
        "school_configuration": school_configuration,
        **_school_level_flags(school_configuration),
        "staff_sees_secondary": False,
        "can_search_dormitories": False,
        "support_desk_available": False,
        "notifications": [],
        "notification_count": 0,
        "overdue_count": 0,
        "pending_exeat_count": 0,
        "critical_incident_count": 0,
        "user_initials": "AD",
        "user_role_display": "Guest",
        "user_assigned_house": None,
        "has_house_scope": False,
        "user_assigned_dormitory": None,
        "user_staff_id": "",
        "user_phone": "",
        "user_jurisdiction_scope": "",
        "user_profile": None,
        "user_housemaster": None,
        "is_senior_housemaster": False,
        "is_gate_officer": False,
        "can_view_houses": False,
        "can_view_house_overview": False,
        "sidebar_houses": [],
        "placement_target_url": "",
        "can_view_conduct": False,
        "can_view_exeats": False,
        "can_view_reports": False,
        "can_send_guardian_sms": False,
        "sms_enabled": False,
        "can_view_whatsapp_inbox": False,
        "whatsapp_enabled": False,
        "whatsapp_needs_reply_count": 0,
        "can_view_config": False,
        "can_view_config_audit": False,
        "can_manage_students": False,
        "can_access_student_registry": False,
        "can_view_student_records": False,
        "can_use_parent_follow_ups": False,
        "can_manage_placement": False,
        "unassigned_room_count": 0,
        "unassigned_bed_count": 0,
        "unassigned_placement_count": 0,
        "can_lookup_teacher_students": False,
        "can_submit_teacher_incident": False,
        "can_review_teacher_incidents": False,
        "can_create_exeat": False,
        "can_approve_exeat": False,
        "can_access_gate": False,
        "can_log_gate": False,
        "can_access_roll_call": False,
        "can_view_exeat_reviews": False,
        "can_view_late_returns": False,
        "can_view_roll_call_corrections": False,
        "can_manage_roll_call_corrections": False,
        "can_view_disputes": False,
        "can_manage_gate_duty": False,
        "can_manage_capacity_exceptions": False,
        "boarding_entitled": False,
        "welfare_entitled": False,
        "can_view_sms_usage": False,
        "can_view_boarding_kpi": False,
        "can_view_demographics": False,
        "is_domestic_head": False,
        "can_manage_timetable": False,
        "is_academic_head_or_admin": False,
        "is_hod_user": False,
        "is_form_master_user": False,
        "can_access_teaching_workspace": False,
        "academic_features_enabled": False,
        "available_workspaces": [],
        "active_workspace": "",
        "active_workspace_label": "",
        "active_workspace_url": "",
    }


def _school_level_flags(configuration) -> Dict[str, Any]:
    """What the school's levels let every page show, partial pages included."""
    return {
        "school_has_secondary": configuration.has_secondary_levels,
        "school_has_departments": configuration.has_subject_departments,
        "form_master_label": configuration.form_master_label,
    }


def _page_configuration(request) -> SchoolConfiguration:
    """Read the school's settings once per request; partial pages get levels only."""
    configuration = vars(request).get("_page_configuration")
    if configuration is None:
        if _is_htmx_partial_request(request):
            try:
                configuration = SchoolConfiguration.for_levels()
            except DatabaseError:
                configuration = SchoolConfiguration()
        else:
            configuration = get_school_configuration_safe()
        request._page_configuration = configuration
    return configuration


def header_context(request) -> Dict[str, Any]:
    """
    Provides real-time operational alerts (overdue gate logs, pending approvals,
    critical incidents) and authenticated user state to templates inheriting base.html.
    """
    # Both public hosts lack school tables. The marketing site is stateless;
    # the separately routed Platform Console uses only public-schema models.
    if getattr(request, "is_public_website", False) or getattr(
        request, "is_platform_console", False
    ):
        return _guest_context(SchoolConfiguration())

    if not hasattr(request, "user") or not request.user.is_authenticated:
        return _guest_context(get_school_configuration_safe())

    configuration = _page_configuration(request)
    with SchoolConfiguration.hold_levels(configuration):
        return _staff_context(request, configuration)


def _staff_context(request, configuration) -> Dict[str, Any]:
    """Return the page context for a signed-in member of staff."""
    is_partial = _is_htmx_partial_request(request)
    school_configuration = (
        SchoolConfiguration() if is_partial else configuration
    )

    now = timezone.now()
    user = request.user
    profile = get_user_profile(user)
    role = profile.role if profile else None
    housemaster = getattr(user, 'housemaster', None)
    is_school_wide = user.is_superuser or bool(
        profile and profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES)
    )
    house_scope_id = (
        None if is_school_wide else housemaster.house_id if housemaster else None
    )
    has_house_scope = is_school_wide or house_scope_id is not None
    is_super = user.is_superuser
    boarding_entitled = _feature_enabled_safe("boarding_management")
    movement_entitled = _feature_enabled_safe(
        "movement_safety"
    ) and works_with_secondary_students(user)
    welfare_entitled = _feature_enabled_safe("student_welfare")
    can_manage_placement = boarding_entitled and (
        is_school_wide
        or (has_house_scope and bool(profile and profile.has_role(StaffRole.HOUSEMASTER)))
    )
    can_view_house_overview = boarding_entitled and is_school_wide
    can_view_houses = boarding_entitled and (
        can_view_house_overview
        or is_school_wide
        or (
            has_house_scope
            and bool(profile and profile.has_role(StaffRole.HOUSEMASTER, StaffRole.HOUSE_TUTOR))
        )
    )

    if is_partial:
        assigned_house = None
        assigned_dormitory = None
        sidebar_houses = []
        overdue_count = 0
        pending_count = 0
        critical_count = 0
        notifications = []
        unassigned_room_count = 0
        unassigned_bed_count = 0
        unassigned_placement_count = 0
        placement_target_url = ""
        total_notifications = 0
    else:
        assigned_house = housemaster.house if housemaster else None
        assigned_dormitory = housemaster.assigned_dormitory if housemaster else None
        cache_schema = _resolve_header_cache_schema(request)
        campus_scope = get_campus_scope(user)
        sidebar_houses = []
        if can_view_houses:
            sidebar_cache_key = f"sidebar_houses:{cache_schema}"
            cached_houses = cache.get(sidebar_cache_key)
            if isinstance(cached_houses, list):
                all_sidebar_houses = [SimpleNamespace(**row) for row in cached_houses]
            else:
                sidebar_houses_qs = House.objects.annotate(
                    unplaced_count=Count(
                        "students",
                        filter=Q(
                            students__residency=Student.ResidencyStatus.BOARDING,
                            students__status__in=ACTIVE_ENROLLMENT_STATUSES,
                        )
                        & (
                            Q(students__dormitory__isnull=True)
                            | Q(students__room__isnull=True)
                            | Q(students__bed_number__isnull=True)
                        ),
                        distinct=True,
                    )
                ).order_by("display_order", "name")
                rows = [
                    {
                        "pk": house_item.pk,
                        "name": house_item.name,
                        "campus_id": house_item.campus_id,
                        "unplaced_count": house_item.unplaced_count,
                    }
                    for house_item in sidebar_houses_qs
                ]
                cache_set_on_commit(sidebar_cache_key, rows, timeout=120)
                all_sidebar_houses = [SimpleNamespace(**row) for row in rows]
            if campus_scope is not None:
                all_sidebar_houses = [
                    house_item
                    for house_item in all_sidebar_houses
                    if getattr(house_item, "campus_id", None) == campus_scope.pk
                ]
            if is_school_wide:
                sidebar_houses = all_sidebar_houses
            elif house_scope_id is not None:
                sidebar_houses = [
                    house_item
                    for house_item in all_sidebar_houses
                    if house_item.pk == house_scope_id
                ]

        header_version = cache.get(f"header_alerts_ver:{cache_schema}", 0)
        alerts_cache_key = f"header_alerts:{cache_schema}:{user.pk}:v{header_version}"
        if campus_scope is not None:
            # A reassigned account must not reuse another campus's alerts.
            alerts_cache_key = f"{alerts_cache_key}:campus:{campus_scope.pk}"
        cached_alerts = cache.get(alerts_cache_key)

        if cached_alerts is not None:
            (
                overdue_count,
                unresolved_count,
                pending_count,
                critical_count,
                notifications,
                unassigned_room_count,
                unassigned_bed_count,
                unassigned_placement_count,
                placement_target_url,
                total_notifications,
            ) = cached_alerts
        else:
            # 1. Overdue and Unresolved Exeats (combined into 1 aggregate query pass)
            past_due_base = Exeat.objects.filter(
                status=Exeat.Status.APPROVED,
                expected_return__lte=now,
            )
            past_due_base = filter_queryset_by_student_campus(
                user, past_due_base, "student"
            )
            if not is_school_wide:
                past_due_base = (
                    past_due_base.filter(student__house_id=house_scope_id)
                    if house_scope_id is not None
                    else past_due_base.none()
                )

            overdue_filter = Q(
                movement__actual_departure__isnull=False,
                movement__actual_return__isnull=True,
            ) | Q(
                reconciliation__outcome=ExeatReconciliation.Outcome.STUDENT_OUT,
                reconciliation__actual_return__isnull=True,
            )
            unresolved_filter = Q(
                movement__actual_departure__isnull=True,
                movement__actual_return__isnull=True,
                reconciliation__isnull=True,
            )

            exeat_counts = past_due_base.aggregate(
                overdue_count=Count("id", filter=overdue_filter),
                unresolved_count=Count("id", filter=unresolved_filter),
            )
            overdue_count = exeat_counts["overdue_count"] or 0
            unresolved_count = exeat_counts["unresolved_count"] or 0

            overdue_exeats = (
                past_due_base.filter(overdue_filter)
                .select_related("student__house", "student")
                .order_by("expected_return")
                if overdue_count > 0
                else Exeat.objects.none()
            )
            unresolved_exeats = (
                past_due_base.filter(unresolved_filter)
                .select_related("student__house", "student")
                .order_by("expected_return")
                if unresolved_count > 0
                else Exeat.objects.none()
            )

            # 2. Pending Exeats requiring approval — SCOPED to user jurisdiction
            #    Admins and Senior Housemasters see all pending requests; regular
            #    Housemasters only see requests for students in their assigned House.
            pending_exeats = filter_queryset_by_student_campus(
                user, get_approvable_pending_for_user(user), "student"
            )
            pending_count = pending_exeats.count()
            pending_preview = list(pending_exeats[:3]) if pending_count > 0 else []

            # 3. Critical Infractions
            critical_records_base = DisciplinaryRecord.objects.filter(
                severity=DisciplinaryRecord.Severity.CRITICAL,
                corrected_at__isnull=True,
            )
            critical_records_base = filter_queryset_by_student_campus(
                user, critical_records_base, "student"
            )
            if role not in CONDUCT_ROLES and role not in SCHOOL_WIDE_BOARDING_ROLES:
                critical_records_base = critical_records_base.none()
            elif not is_school_wide:
                critical_records_base = (
                    critical_records_base.filter(student__house_id=house_scope_id)
                    if house_scope_id is not None
                    else critical_records_base.none()
                )

            critical_count = critical_records_base.count()
            critical_records = (
                critical_records_base.select_related("student", "student__house").order_by("-created_at")
                if critical_count > 0
                else DisciplinaryRecord.objects.none()
            )

            # Build structured list of notification items for dropdown presentation
            notifications: List[Dict[str, Any]] = []

            for exeat in overdue_exeats[:4]:
                student = exeat.student
                hours_overdue = 1
                if exeat.expected_return:
                    diff = now - exeat.expected_return
                    hours_overdue = max(1, int(diff.total_seconds() // 3600))

                house_name = student.house.name if student.house else "Boarding House"
                notifications.append({
                    "category": "overdue",
                    "category_label": "Overdue Gate Alert",
                    "title": f"{student.full_name} is Overdue",
                    "subtitle": f"{hours_overdue}h overdue • {house_name}",
                    "time_ago": f"{hours_overdue}h late",
                    "url": f"/exeats/{exeat.id}/",
                    "badge_color": "rose",
                    "icon": "alert-triangle",
                })

            for exeat in unresolved_exeats[:3]:
                student = exeat.student
                house_name = student.house.name if student.house else "Boarding House"
                notifications.append({
                    "category": "unresolved",
                    "category_label": "Pass Movement Follow-up",
                    "title": f"{student.full_name}: pass unresolved",
                    "subtitle": f"No movement record • {house_name}",
                    "time_ago": "Needs follow-up",
                    "url": f"/exeats/{exeat.id}/",
                    "badge_color": "amber",
                    "icon": "alert-triangle",
                })

            for exeat in pending_preview:
                student = exeat.student
                house_name = student.house.name if student.house else "Boarding House"
                notifications.append({
                    "category": "pending",
                    "category_label": "Pending Sign-off",
                    "title": f"{exeat.get_exeat_type_display()} Leave Request",
                    "subtitle": f"{student.full_name} ({student.admission_no}) • {house_name}",
                    "time_ago": "Needs approval",
                    "url": f"/exeats/{exeat.id}/",
                    "badge_color": "amber",
                    "icon": "clock",
                })

            sign_off_exeats = exeats_awaiting_teacher_sign_off(user)
            sign_off_preview = list(sign_off_exeats[:3])
            sign_off_count = (
                len(sign_off_preview)
                if len(sign_off_preview) < 3
                else sign_off_exeats.count()
            )
            for exeat in sign_off_preview:
                notifications.append({
                    "category": "sign_off",
                    "category_label": "Teacher Sign-off",
                    "title": f"{exeat.student.full_name} needs your sign-off",
                    "subtitle": f"{exeat.exeat_number} • {exeat.student.class_group.name}",
                    "time_ago": "Needs sign-off",
                    "url": reverse("core:exeat_detail", args=[exeat.pk]),
                    "badge_color": "amber",
                    "icon": "clock",
                })

            for record in critical_records[:3]:
                student = record.student
                house_name = student.house.name if student.house else "School House"
                notifications.append({
                    "category": "critical",
                    "category_label": "Disciplinary Infraction",
                    "title": f"Critical: {record.offense}",
                    "subtitle": f"{student.full_name} • {record.action_taken}",
                    "time_ago": "Urgent review",
                    "url": "/conduct/?severity=Critical",
                    "badge_color": "red",
                    "icon": "shield-alert",
                })

            unread_roll_call_notifications_qs = user.roll_call_notifications.filter(
                read_at__isnull=True
            )
            unread_roll_call_notifications = list(unread_roll_call_notifications_qs[:4])
            unread_roll_call_count = (
                len(unread_roll_call_notifications)
                if len(unread_roll_call_notifications) < 4
                else unread_roll_call_notifications_qs.count()
            )
            for notification in unread_roll_call_notifications[:3]:
                notifications.append({
                    "category": "roll_call_expired",
                    "category_label": "Roll Call Expired",
                    "title": notification.title,
                    "subtitle": notification.message,
                    "time_ago": "Needs attention",
                    "url": "/operations/roll-call/",
                    "read_url": reverse(
                        "core:roll_call_notification_read", args=[notification.pk]
                    ),
                    "badge_color": "amber",
                    "icon": "clock",
                })

            # Persisted alerts (a guardian answering a pass, a dispute, a late return)
            # are the same feed the mobile app reads, so the web bell shows them too.
            unread_staff_notifications_qs = StaffNotification.objects.filter(
                user=user, read_at__isnull=True
            ).order_by("-created_at")
            unread_staff_notifications = list(unread_staff_notifications_qs[:4])
            unread_staff_count = (
                len(unread_staff_notifications)
                if len(unread_staff_notifications) < 4
                else unread_staff_notifications_qs.count()
            )
            for notification in unread_staff_notifications[:3]:
                notifications.append({
                    "category": "staff_alert",
                    "category_label": notification.get_kind_display(),
                    "title": notification.title,
                    "subtitle": notification.message,
                    "time_ago": timezone.localtime(notification.created_at).strftime(
                        "%d %b, %H:%M"
                    ),
                    "url": notification.url or reverse("core:notifications"),
                    "read_url": reverse("core:notification_read", args=[notification.pk]),
                    "badge_color": "sky",
                    "icon": "bell",
                })

            # Placement exceptions (Boarders awaiting room or bed assignment)
            unassigned_room_count = 0
            unassigned_bed_count = 0
            unassigned_placement_count = 0

            placement_target_url = f"{reverse('core:house_student_roster')}?placement=unplaced"
            if assigned_house and not is_school_wide:
                placement_target_url = (
                    f"{reverse('core:house_roster', args=[assigned_house.pk])}?placement=unplaced"
                )
            elif sidebar_houses:
                top_unplaced_house = max(
                    sidebar_houses, key=lambda h: getattr(h, "unplaced_count", 0)
                )
                if getattr(top_unplaced_house, "unplaced_count", 0) > 0:
                    placement_target_url = (
                        f"{reverse('core:house_roster', args=[top_unplaced_house.pk])}?placement=unplaced"
                    )
                else:
                    placement_target_url = (
                        f"{reverse('core:house_roster', args=[sidebar_houses[0].pk])}?placement=unplaced"
                    )

            if can_manage_placement:
                boarders_in_scope = filter_queryset_by_student_campus(
                    user, active_boarders()
                )
                if not is_school_wide:
                    boarders_in_scope = (
                        boarders_in_scope.filter(house_id=house_scope_id)
                        if house_scope_id is not None
                        else boarders_in_scope.none()
                    )
                placement_counts = boarders_in_scope.aggregate(
                    unplaced_dorm_count=Count("id", filter=Q(dormitory__isnull=True)),
                    unassigned_room_count=Count(
                        "id", filter=Q(dormitory__isnull=False, room__isnull=True)
                    ),
                    unassigned_bed_count=Count(
                        "id", filter=Q(room__isnull=False, bed_number__isnull=True)
                    ),
                )
                unplaced_dorm_count = placement_counts["unplaced_dorm_count"] or 0
                unassigned_room_count = placement_counts["unassigned_room_count"] or 0
                unassigned_bed_count = placement_counts["unassigned_bed_count"] or 0
                unassigned_placement_count = (
                    unplaced_dorm_count + unassigned_room_count + unassigned_bed_count
                )

                if unassigned_placement_count > 0:
                    detail_parts = []
                    if unassigned_room_count:
                        detail_parts.append(f"{unassigned_room_count} need room")
                    if unassigned_bed_count:
                        detail_parts.append(f"{unassigned_bed_count} need bed")
                    if unplaced_dorm_count:
                        detail_parts.append(f"{unplaced_dorm_count} need dorm")
                    subtitle = ", ".join(detail_parts)
                    if assigned_house:
                        subtitle += f" • {assigned_house.name}"
                    elif is_school_wide and sidebar_houses:
                        house_breakdown = [
                            f"{h.name}: {h.unplaced_count}"
                            for h in sidebar_houses
                            if getattr(h, "unplaced_count", 0) > 0
                        ]
                        if house_breakdown:
                            subtitle += " • " + " · ".join(house_breakdown[:3])

                    notifications.append({
                        "category": "placement",
                        "category_label": "Boarding Placement",
                        "title": f"{unassigned_placement_count} Boarder{'s' if unassigned_placement_count != 1 else ''} Need Placement",
                        "subtitle": subtitle,
                        "time_ago": "Action needed",
                        "url": placement_target_url,
                        "badge_color": "amber",
                        "icon": "bed",
                    })

            total_notifications = (
                overdue_count
                + unresolved_count
                + pending_count
                + sign_off_count
                + critical_count
                + unread_roll_call_count
                + unread_staff_count
                + (1 if unassigned_placement_count > 0 else 0)
            )
            cached_alerts = (
                overdue_count,
                unresolved_count,
                pending_count,
                critical_count,
                notifications,
                unassigned_room_count,
                unassigned_bed_count,
                unassigned_placement_count,
                placement_target_url,
                total_notifications,
            )
            cache.set(alerts_cache_key, cached_alerts, timeout=120)

    # 4. User identity and Housemaster profile resolution
    user_initials = get_user_initials(user)
    if user.is_superuser or role == StaffRole.ADMIN:
        role_display = "System Administrator"
    elif role == StaffRole.HEADMASTER:
        role_display = "Headmaster"
    elif role == StaffRole.DOMESTIC_HEAD:
        role_display = "Assistant Headmaster (Domestic)"
    elif role == StaffRole.ACADEMIC_HEAD:
        role_display = "Assistant Headmaster (Academics)"
    elif role == StaffRole.HOD:
        role_display = "Head of Department"
    elif role == StaffRole.FORM_MASTER:
        role_display = staff_role_label(StaffRole.FORM_MASTER)
    elif role == StaffRole.SENIOR_HOUSEMASTER:
        role_display = "Senior Housemaster"
    elif role == StaffRole.GATE_OFFICER:
        role_display = "Security / Gate Officer"
    elif role == StaffRole.MEDICAL:
        role_display = "Medical / Infirmary Lead"
    elif role == StaffRole.COUNSELLOR:
        role_display = "School Counsellor"
    elif role == StaffRole.BURSAR:
        role_display = "Bursar"
    elif role == StaffRole.HOUSE_TUTOR:
        role_display = "House Tutor"
    elif role == StaffRole.TEACHER:
        role_display = "Teacher"
    elif housemaster:
        role_display = (
            f"Housemaster ({assigned_house.name})"
            if assigned_house
            else "Housemaster"
        )
    elif not profile or role == StaffRole.UNASSIGNED:
        role_display = "Unassigned staff"
    elif user.is_staff:
        role_display = "Staff Officer"
    else:
        role_display = "House Tutor"

    staff_id = housemaster.staff_id if housemaster else getattr(user, 'username', '')
    phone_number = housemaster.phone_number if housemaster else (profile.phone_number if profile else '')

    if lacks_final_say(user):
        jurisdiction_scope = "School Records & System Setup"
    elif user.is_superuser or role in ADMIN_ROLES:
        jurisdiction_scope = "Full Institutional Authority"
    elif role == StaffRole.DOMESTIC_HEAD:
        jurisdiction_scope = "Chief Domestic & Boarding Welfare Oversight"
    elif role == StaffRole.SENIOR_HOUSEMASTER:
        jurisdiction_scope = "School-Wide House & Dormitory Operations"
    elif role == StaffRole.ACADEMIC_HEAD:
        jurisdiction_scope = "School-Wide Academic Oversight"
    elif role == StaffRole.HOD:
        jurisdiction_scope = "Departmental Academic Oversight"
    elif role == StaffRole.FORM_MASTER:
        jurisdiction_scope = "Form Class Oversight & Conduct"
    elif role == StaffRole.COUNSELLOR:
        jurisdiction_scope = "Guidance & Student Counselling"
    elif role == StaffRole.BURSAR:
        jurisdiction_scope = "School Fees & Payments"
    elif role == StaffRole.TEACHER:
        jurisdiction_scope = "Teaching, Classroom Attendance & Conduct"
    elif assigned_house:
        jurisdiction_scope = f"{assigned_house.name} Oversight"
    elif role == StaffRole.GATE_OFFICER:
        jurisdiction_scope = "School-Wide Gate Operations"
    elif role == StaffRole.HOUSE_TUTOR:
        jurisdiction_scope = "House Tutorial & Incident Logging"
    else:
        jurisdiction_scope = "Standard Staff Jurisdiction"

    boarding_entitled = _feature_enabled_safe("boarding_management")
    movement_entitled = _feature_enabled_safe(
        "movement_safety"
    ) and works_with_secondary_students(user)
    welfare_entitled = _feature_enabled_safe("student_welfare")
    insights_entitled = _feature_enabled_safe("insights_reporting")

    can_view_conduct = welfare_entitled and (
        is_super
        or (has_house_scope and bool(profile and profile.has_role(*CONDUCT_ROLES)))
        or bool(
            profile
            and profile.has_role(StaffRole.ACADEMIC_HEAD)
            and is_active_workspace(request, "academic_head")
        )
    )
    can_view_exeats = movement_entitled and (
        is_super
        or (
            profile
            and profile.role == StaffRole.FORM_MASTER
            and (
                is_active_workspace(request, "form_master")
                or profile.has_role(StaffRole.FORM_MASTER)
            )
        )
        or bool(
            profile
            and profile.has_role(
                StaffRole.ADMIN,
                StaffRole.DOMESTIC_HEAD,
                StaffRole.SENIOR_HOUSEMASTER,
                StaffRole.MEDICAL,
                StaffRole.TEACHER,
            )
        )
        or (has_house_scope and bool(profile and profile.has_role(*EXEAT_ROLES)))
    )
    can_view_reports = (
        is_super or (has_house_scope and bool(profile and profile.has_role(*REPORT_ROLES)))
    )
    # Mirrors role_required on the guardian SMS page, so the sidebar never offers
    # a link that bounces the account back to its dashboard.
    can_send_guardian_sms = (
        False
        if is_partial
        else (
            (is_super or role in DOMESTIC_LEADERSHIP_ROLES)
            and sms_dispatch_entitled_safe()
        )
    )
    sms_enabled = False if is_partial else sms_dispatch_enabled_safe()
    can_view_whatsapp_inbox = (
        False
        if is_partial
        else (
            (is_super or role in DOMESTIC_LEADERSHIP_ROLES)
            and whatsapp_available_safe()
        )
    )
    whatsapp_enabled = whatsapp_enabled_safe() if can_view_whatsapp_inbox else False
    whatsapp_needs_reply_count = (
        whatsapp_needs_reply_count_safe(user) if can_view_whatsapp_inbox else 0
    )
    can_view_config = is_super or bool(profile and profile.has_role(StaffRole.ADMIN))
    can_view_config_audit = is_super or bool(profile and profile.has_role(*ADMIN_ROLES))
    can_manage_students = is_super or bool(profile and profile.has_role(*STUDENT_MANAGEMENT_ROLES))
    can_manage_fees = is_super or bool(profile and profile.has_role(*FINANCE_ROLES))
    can_access_student_registry = can_manage_students or bool(
        profile
        and (
            (
                profile.has_role(StaffRole.DOMESTIC_HEAD)
                and is_active_workspace(request, "domestic_head")
            )
            or (
                profile.has_role(StaffRole.SENIOR_HOUSEMASTER)
                and is_active_workspace(request, "boarding")
            )
            or (
                profile.has_role(StaffRole.ACADEMIC_HEAD)
                and is_active_workspace(request, "academic_head")
            )
        )
    )
    can_view_student_records = is_super or (
        has_house_scope
        and bool(profile and profile.has_role(*STUDENT_RECORD_ROLES))
        and _opens_in_current_workspace(request, "student_record")
    ) or bool(
        profile
        and profile.has_role(StaffRole.ACADEMIC_HEAD)
        and is_active_workspace(request, "academic_head")
    )
    can_use_parent_follow_ups = (
        is_super or bool(profile and profile.has_role(*PARENT_CONTACT_ROLES))
    ) and (has_house_scope or is_active_workspace(request, "academic_head")) and (
        _opens_in_current_workspace(request, "parent_follow_ups")
    )
    can_review_teacher_incidents = welfare_entitled and (
        is_super
        or bool(profile and profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES))
        or bool(
            profile
            and profile.has_role(StaffRole.ACADEMIC_HEAD)
            and is_active_workspace(request, "academic_head")
        )
        or (has_house_scope and bool(profile and profile.has_role(StaffRole.HOUSEMASTER)))
    )
    can_create_exeat = movement_entitled and (
        is_super
        or bool(
            profile
            and profile.has_role(*EXEAT_CREATE_ROLES)
            and (
                has_house_scope
                or (
                    profile.has_role(StaffRole.TEACHER)
                    and is_active_workspace(request, "teaching")
                )
                or (
                    profile.role == StaffRole.FORM_MASTER
                    and is_active_workspace(request, "form_master")
                )
            )
        )
    )
    can_approve_exeat = movement_entitled and not lacks_final_say(user) and (
        is_super
        or (
            (
                bool(profile and profile.has_role(StaffRole.MEDICAL))
                or (
                    has_house_scope
                    and bool(profile and profile.has_role(*EXEAT_APPROVAL_ROLES))
                )
            )
            and _opens_in_current_workspace(request, "exeat_approvals")
        )
    )
    can_access_gate = movement_entitled and (is_super or role in GATE_ROLES)
    can_log_gate = movement_entitled and can_log_gate_check(user)
    can_access_roll_call = boarding_entitled and (
        is_super or (has_house_scope and bool(profile and profile.has_role(*ROLL_CALL_ROLES)))
    )
    can_view_exeat_reviews = movement_entitled and (
        is_super or bool(profile and profile.has_role(*DOMESTIC_LEADERSHIP_ROLES))
    )
    can_view_late_returns = movement_entitled and (
        is_super
        or bool(profile and profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES))
        or (has_house_scope and bool(profile and profile.has_role(StaffRole.HOUSEMASTER)))
    )
    can_view_roll_call_corrections = boarding_entitled and (
        is_super
        or bool(profile and profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES))
        or (has_house_scope and bool(profile and profile.has_role(StaffRole.HOUSEMASTER)))
    )
    can_manage_roll_call_corrections = boarding_entitled and (
        is_super or bool(profile and profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES))
    )
    can_view_disputes = movement_entitled and (
        is_super
        or bool(profile and profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES))
        or (
            has_house_scope
            and bool(profile and profile.has_role(StaffRole.HOUSEMASTER))
        )
    )
    can_manage_gate_duty = movement_entitled and (
        is_super or bool(profile and profile.has_role(*ADMIN_ROLES))
    )
    can_manage_capacity_exceptions = boarding_entitled and not lacks_final_say(user) and (
        is_super or bool(profile and profile.has_role(*DOMESTIC_LEADERSHIP_ROLES))
    )
    can_view_sms_usage = insights_entitled and (
        is_super or bool(profile and profile.has_role(*ADMIN_ROLES))
    )
    can_view_boarding_kpi = insights_entitled and can_access_report_type(user, "boarding_kpi")
    can_view_demographics = insights_entitled and can_access_report_type(user, "demographics")
    academic_features_enabled = feature_enabled("academic_features")
    try:
        can_manage_timetable_flag = can_manage_timetable(user) if academic_features_enabled else False
        is_academic_head_or_admin_flag = is_academic_head_or_admin(user) if academic_features_enabled else False
        is_hod_user_flag = is_hod_user(user) if academic_features_enabled else False
        is_form_master_flag = is_form_master_user(user) if academic_features_enabled else False
        can_access_teaching_workspace_flag = can_access_teaching_workspace(user) if academic_features_enabled else False
        can_submit_conduct_flag = can_submit_classroom_conduct(user) if academic_features_enabled else False
        can_lookup_teacher_students = can_submit_conduct_flag
        can_submit_teacher_incident = welfare_entitled and can_submit_conduct_flag
        available_workspaces = [] if is_partial else get_available_workspaces(user)
        active_workspace = "" if is_partial else (resolve_active_workspace(request) or "")
    except DatabaseError:
        can_manage_timetable_flag = False
        is_academic_head_or_admin_flag = False
        is_hod_user_flag = False
        is_form_master_flag = False
        can_access_teaching_workspace_flag = False
        can_lookup_teacher_students = False
        can_submit_teacher_incident = False
        available_workspaces = []
        active_workspace = ""

    active_ws_obj = next(
        (w for w in available_workspaces if w["key"] == active_workspace),
        None,
    )
    active_workspace_label = active_ws_obj["label"] if active_ws_obj else role_display
    try:
        active_workspace_url = (
            reverse(active_ws_obj["url_name"])
            if active_ws_obj
            else reverse("core:dashboard")
        )
    except Exception:
        active_workspace_url = "/"
    if len(available_workspaces) > 1 and active_ws_obj:
        role_display = active_ws_obj["label"]
    if len(available_workspaces) > 1:
        notifications = [
            {
                **alert,
                "switch_workspace": _workspace_to_open(
                    _alert_workspace_keys(alert), available_workspaces, active_workspace
                ),
            }
            for alert in notifications
        ]

    return {
        "school_configuration": school_configuration,
        **_school_level_flags(configuration),
        "staff_sees_secondary": works_with_secondary_students(user),
        # Mirrors global_search_view, which finds houses and dormitories only for these.
        "can_search_dormitories": boarding_entitled
        and works_with_secondary_students(user)
        and (
            is_super
            or (
                bool(profile and profile.has_role(*SCHOOL_WIDE_BOARDING_ROLES))
                and active_workspace not in ("teaching", "form_master", "hod")
            )
        ),
        # The support desk only exists on the hosted, multi-school service.
        "support_desk_available": settings.TENANCY_ENABLED,
        "notifications": notifications,
        "notification_count": total_notifications,
        "movement_switch_workspace": _workspace_to_open(
            _MOVEMENT_WORKSPACES, available_workspaces, active_workspace
        ),
        # Called by the template, so only the teaching pages run the query.
        "teacher_sign_off_exeats": lambda: list(
            exeats_awaiting_teacher_sign_off(user)[:10]
        ),
        "overdue_count": overdue_count,
        "pending_exeat_count": pending_count,
        "critical_incident_count": critical_count,
        "user_initials": user_initials,
        "user_role_display": role_display,
        "user_assigned_house": assigned_house,
        "has_house_scope": has_house_scope,
        "user_assigned_dormitory": assigned_dormitory,
        "user_staff_id": staff_id,
        "user_phone": phone_number,
        "user_jurisdiction_scope": jurisdiction_scope,
        "user_profile": profile,
        "user_housemaster": housemaster,
        "is_senior_housemaster": bool(
            profile
            and (
                profile.has_role(StaffRole.SENIOR_HOUSEMASTER)
                or (housemaster and housemaster.is_senior_housemaster)
            )
        ),
        "is_domestic_head": bool(profile and profile.is_domestic_head),
        "is_gate_officer": bool(profile and profile.is_gate_officer),
        "can_view_houses": can_view_houses,
        "can_view_house_overview": can_view_house_overview,
        "sidebar_houses": sidebar_houses,
        "placement_target_url": placement_target_url,
        "can_view_conduct": can_view_conduct,
        "can_view_exeats": can_view_exeats,
        "can_view_reports": can_view_reports,
        "can_send_guardian_sms": can_send_guardian_sms,
        "sms_enabled": sms_enabled,
        "can_view_whatsapp_inbox": can_view_whatsapp_inbox,
        "whatsapp_enabled": whatsapp_enabled,
        "whatsapp_needs_reply_count": whatsapp_needs_reply_count,
        "can_view_config": can_view_config,
        "can_view_config_audit": can_view_config_audit,
        "can_manage_students": can_manage_students,
        "can_manage_fees": can_manage_fees,
        "can_access_student_registry": can_access_student_registry,
        "can_view_student_records": can_view_student_records,
        "can_use_parent_follow_ups": can_use_parent_follow_ups,
        "can_lookup_teacher_students": can_lookup_teacher_students,
        "can_submit_teacher_incident": can_submit_teacher_incident,
        "can_review_teacher_incidents": can_review_teacher_incidents,
        "can_create_exeat": can_create_exeat,
        "can_approve_exeat": can_approve_exeat,
        "can_access_gate": can_access_gate,
        "can_log_gate": can_log_gate,
        "can_access_roll_call": can_access_roll_call,
        "can_view_exeat_reviews": can_view_exeat_reviews,
        "can_view_late_returns": can_view_late_returns,
        "can_view_roll_call_corrections": can_view_roll_call_corrections,
        "can_manage_roll_call_corrections": can_manage_roll_call_corrections,
        "can_view_disputes": can_view_disputes,
        "can_manage_gate_duty": can_manage_gate_duty,
        "can_manage_capacity_exceptions": can_manage_capacity_exceptions,
        "boarding_entitled": boarding_entitled,
        "welfare_entitled": welfare_entitled,
        "can_view_sms_usage": can_view_sms_usage,
        "can_view_boarding_kpi": can_view_boarding_kpi,
        "can_view_demographics": can_view_demographics,
        "can_manage_timetable": can_manage_timetable_flag,
        "is_academic_head_or_admin": is_academic_head_or_admin_flag,
        "is_hod_user": is_hod_user_flag,
        "is_form_master_user": is_form_master_flag,
        "can_access_teaching_workspace": can_access_teaching_workspace_flag,
        "academic_features_enabled": academic_features_enabled,
        "available_workspaces": available_workspaces,
        "active_workspace": active_workspace,
        "active_workspace_label": active_workspace_label,
        "active_workspace_url": active_workspace_url,
        "can_manage_placement": can_manage_placement,
        "unassigned_room_count": unassigned_room_count,
        "unassigned_bed_count": unassigned_bed_count,
        "unassigned_placement_count": unassigned_placement_count,
    }
