"""Mobile report data and privileged audit history."""
from __future__ import annotations

import hashlib
from urllib.parse import urlencode

from django.core.cache import cache
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_date

from core.api.base import APIError, NotFound, api_endpoint, iso, paginate, success
from core.forms import (
    REPORTS_WITH_STUDENT_SCOPE,
    ReportFilterForm,
    StudentScopeFilterForm,
)
from core.models import AuditEvent, SMSDelivery
from core.permissions import (
    ADMIN_ROLES,
    INSIGHTS_ONLY_REPORT_TYPES,
    REPORT_ROLES,
    allowed_report_student_scopes,
    can_access_report_type,
    default_report_type,
    get_campus_scope,
    get_house_scope,
)
from core.services.calendar_guard import active_academic_terms, describe_terms


def _require_report_access(user, report_type):
    if report_type in INSIGHTS_ONLY_REPORT_TYPES:
        from tenancy.entitlements import feature_enabled

        if not feature_enabled("insights_reporting"):
            raise APIError(
                "feature_unavailable",
                "This school's subscription does not include this feature.",
                status=403,
            )
    if not can_access_report_type(user, report_type):
        raise APIError(
            "report_forbidden",
            "This report is not available to your staff role.",
            status=403,
        )


def _report_filters(request):
    values = request.GET.copy()
    if not values.get("report"):
        values["report"] = default_report_type()
    form = ReportFilterForm(values, user=request.api_user)
    if not form.is_valid():
        fields = {
            field: [str(error) for error in errors]
            for field, errors in form.errors.items()
        }
        raise APIError(
            "validation_error",
            "Correct the report filters and try again.",
            fields=fields,
        )
    return form.cleaned_data


@api_endpoint(["GET"], roles=REPORT_ROLES)
def reports(request):
    from core.services.reports import get_detailed_report

    _require_report_access(request.api_user, request.GET.get("report") or default_report_type())
    filters, house, report = _build_report(request, get_detailed_report)
    return _paginated_report_response(request, report)


def _paginated_report_response(request, report):
    try:
        page = int(request.GET.get("page", 1))
        page_size = int(request.GET.get("page_size", 50))
    except (TypeError, ValueError):
        raise APIError("invalid_pagination", "page and page_size must be positive integers.")
    if page < 1 or page_size < 1 or page_size > 100:
        raise APIError(
            "invalid_pagination",
            "page must be positive and page_size must be between 1 and 100.",
        )
    offset = (page - 1) * page_size
    total = _paginate_report_rows(report, offset, page_size)
    report["record_count"] = total
    report["generated_at"] = timezone.localtime().isoformat()
    pages = (total + page_size - 1) // page_size if total else 0
    return success(
        request,
        report,
        pagination={
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": pages,
            "has_next": page < pages,
            "has_previous": page > 1 and total > 0,
        },
    )


@api_endpoint(["GET"], roles=REPORT_ROLES, features=("insights_reporting",))
def boarding_kpi(request):
    from core.services.reports import get_boarding_kpi_pack

    _require_report_access(request.api_user, "boarding_kpi")
    filter_data = request.GET.copy()
    for parameter in ("page", "page_size", "print", "report"):
        filter_data.pop(parameter, None)
    form = ReportFilterForm(filter_data)
    if not form.is_valid():
        fields = {
            field: [str(error) for error in errors]
            for field, errors in form.errors.items()
        }
        raise APIError(
            "validation_error",
            "Correct the report filters and try again.",
            fields=fields,
        )
    filters = form.cleaned_data
    term = filters.get("term")
    terms = [term] if term else []
    if not any(filters.get(field) for field in ("term", "date_from", "date_to")):
        terms = active_academic_terms()
    house = get_house_scope(request.api_user)
    campus = get_campus_scope(request.api_user)
    report = get_boarding_kpi_pack(
        house_id=house.pk if house else None,
        terms=terms,
        date_from=filters.get("date_from"),
        date_to=filters.get("date_to"),
        campus_id=campus.pk if campus else None,
    )
    return _paginated_report_response(request, report)


@api_endpoint(["GET"], roles=REPORT_ROLES, features=("insights_reporting",))
def export_boarding_kpi(request):
    from core.services.report_export import export_report_response
    from core.services.reports import get_boarding_kpi_pack

    _require_report_access(request.api_user, "boarding_kpi")
    allowed_parameters = {"date_from", "date_to", "term", "format", "purpose"}
    unexpected = set(request.GET) - allowed_parameters
    if unexpected:
        raise APIError(
            "invalid_filter",
            "Unsupported boarding KPI export filter.",
            fields={
                parameter: ["This query parameter is not supported."]
                for parameter in sorted(unexpected)
            },
        )
    form = ReportFilterForm(
        {
            key: request.GET.get(key, "")
            for key in ("date_from", "date_to", "term")
            if request.GET.get(key)
        }
    )
    if not form.is_valid():
        fields = {
            field: [str(error) for error in errors]
            for field, errors in form.errors.items()
        }
        raise APIError(
            "validation_error",
            "Correct the boarding KPI filters and try again.",
            fields=fields,
        )
    filters = form.cleaned_data
    term = filters.get("term")
    terms = [term] if term else []
    if not any(filters.get(field) for field in ("term", "date_from", "date_to")):
        terms = active_academic_terms()
    house = get_house_scope(request.api_user)
    campus = get_campus_scope(request.api_user)
    report = get_boarding_kpi_pack(
        house_id=house.pk if house else None,
        terms=terms,
        date_from=filters.get("date_from"),
        date_to=filters.get("date_to"),
        campus_id=campus.pk if campus else None,
    )
    report["title"] = "Boarding Termly KPI Pack"
    try:
        return export_report_response(
            report,
            file_format=request.GET.get("format", "csv"),
            actor=request.api_user,
            filters={
                "report": "boarding_kpi",
                "scope": house.name if house else "School-wide",
                "campus": campus.name if campus else "All campuses",
                "academic_term": describe_terms(terms) or "All terms",
                "date_from": filters.get("date_from"),
                "date_to": filters.get("date_to"),
            },
            purpose=request.GET.get("purpose", ""),
        )
    except ValueError as error:
        raise APIError("invalid_export_format", str(error)) from error


@api_endpoint(["GET"], roles=REPORT_ROLES, features=("insights_reporting",))
def boarding_demographics(request):
    from core.services.reports import get_boarding_demographics

    _require_report_access(request.api_user, "demographics")
    scope_form = StudentScopeFilterForm(request.GET, user=request.api_user)
    if not scope_form.is_valid():
        raise APIError(
            "validation_error",
            "Choose all students, boarding students, or day students.",
            fields={
                field: [str(error) for error in errors]
                for field, errors in scope_form.errors.items()
            },
        )
    house = get_house_scope(request.api_user)
    campus = get_campus_scope(request.api_user)
    default_scope = (
        "all" if "all" in allowed_report_student_scopes(request.api_user) else "boarding"
    )
    report = get_boarding_demographics(
        house_id=house.pk if house else None,
        student_scope=scope_form.cleaned_data.get("student_scope") or default_scope,
        campus_id=campus.pk if campus else None,
    )
    return _paginated_report_response(request, report)


@api_endpoint(["GET"], roles=ADMIN_ROLES, features=("insights_reporting",))
def sms_usage(request):
    from core.services.reports import get_sms_usage_summary

    _require_report_access(request.api_user, "sms_usage")
    filters = _report_filters(request)
    house = get_house_scope(request.api_user)
    campus = get_campus_scope(request.api_user)
    term = filters.get("term")
    report = get_sms_usage_summary(
        house_id=house.pk if house else None,
        date_from=filters.get("date_from"),
        date_to=filters.get("date_to"),
        term_id=term.pk if term else None,
        campus_id=campus.pk if campus else None,
    )
    return _paginated_report_response(request, report)


def _paginate_report_rows(report, offset, page_size):
    tables = []
    if report.get("headers") and report.get("rows") is not None:
        tables.append(report)
    tables.extend(report.get("sections") or ())
    total = sum(len(table.get("rows") or ()) for table in tables)
    cursor = 0
    for table in tables:
        rows = list(table.get("rows") or ())
        start = max(0, offset - cursor)
        end = max(0, min(len(rows), offset + page_size - cursor))
        table["rows"] = rows[start:end]
        cursor += len(rows)
    return total


def _build_report(request, get_detailed_report):
    filters = _report_filters(request)
    house = get_house_scope(request.api_user)
    campus = get_campus_scope(request.api_user)
    campus_id = campus.pk if campus else None
    term = filters.get("term")
    report_type = filters.get("report") or default_report_type()
    default_scope = (
        "all" if "all" in allowed_report_student_scopes(request.api_user) else "boarding"
    )
    cache_key = None
    if request.GET.get("refresh") != "1":
        payload = urlencode(sorted(request.GET.items()))
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]
        schema = getattr(getattr(request, "tenant", None), "schema_name", None) or "public"
        cache_key = (
            f"mobile_report:{schema}:{request.api_user.pk}:{campus_id or 'all'}:{report_type}:{digest}"
        )
        cached = cache.get(cache_key)
        if isinstance(cached, dict):
            report = cached
            report["record_count"] = len(report.get("rows") or ())
            return filters, house, report
    report = get_detailed_report(
        report_type=report_type,
        house_id=house.pk if house else None,
        date_from=filters.get("date_from"),
        date_to=filters.get("date_to"),
        term_id=term.pk if term else None,
        student_scope=(
            filters.get("student_scope") or default_scope
            if report_type in REPORTS_WITH_STUDENT_SCOPE
            else default_scope
        ),
        campus_id=campus_id,
    )
    if cache_key:
        cache.set(cache_key, report, timeout=15)
    report["record_count"] = len(report.get("rows") or ())
    return filters, house, report


@api_endpoint(["GET"], roles=REPORT_ROLES)
def export_report(request):
    from core.services.report_export import export_report_response
    from core.services.reports import get_detailed_report

    _require_report_access(request.api_user, request.GET.get("report") or default_report_type())
    filters, house, report = _build_report(request, get_detailed_report)
    campus = get_campus_scope(request.api_user)
    term = filters.get("term")
    try:
        return export_report_response(
            report,
            file_format=request.GET.get("format", "csv"),
            actor=request.api_user,
            filters={
                "report": filters.get("report") or default_report_type(),
                "scope": house.name if house else "School-wide",
                "campus": campus.name if campus else "All campuses",
                "academic_term": str(term) if term else "All terms",
                "date_from": filters.get("date_from"),
                "date_to": filters.get("date_to"),
                "student_group": (
                    filters.get("student_scope")
                    or (
                        "all"
                        if "all" in allowed_report_student_scopes(request.api_user)
                        else "boarding"
                    )
                ),
            },
            purpose=request.GET.get("purpose", ""),
        )
    except ValueError as error:
        raise APIError("invalid_export_format", str(error))


@api_endpoint(["GET"], roles=REPORT_ROLES)
def print_report(request):
    """Return a complete printable report as JSON or an audited PDF download."""
    from core.services.report_export import export_report_response
    from core.services.reports import get_detailed_report

    report_type = request.GET.get("report") or default_report_type()
    _require_report_access(request.api_user, report_type)
    filters, house, report = _build_report(request, get_detailed_report)
    report["record_count"] = sum(
        len(table.get("rows") or ())
        for table in (
            ([report] if report.get("headers") and report.get("rows") is not None else [])
            + list(report.get("sections") or ())
        )
    )
    report["generated_at"] = timezone.localtime().isoformat()
    file_format = (request.GET.get("format") or "json").strip().lower()
    if file_format == "json":
        return success(request, report)
    if file_format != "pdf":
        raise APIError(
            "invalid_export_format",
            "Choose JSON or PDF as the printable report format.",
        )

    term = filters.get("term")
    try:
        return export_report_response(
            report,
            file_format="pdf",
            actor=request.api_user,
            filters={
                "report": filters.get("report") or default_report_type(),
                "scope": house.name if house else "School-wide",
                "academic_term": str(term) if term else "All terms",
                "date_from": filters.get("date_from"),
                "date_to": filters.get("date_to"),
                "student_group": (
                    filters.get("student_scope")
                    or (
                        "all"
                        if "all" in allowed_report_student_scopes(request.api_user)
                        else "boarding"
                    )
                ),
            },
            purpose=request.GET.get("purpose", "Printable operational report"),
        )
    except ValueError as error:
        raise APIError("invalid_export_format", str(error)) from error


@api_endpoint(
    ["GET"],
    roles=ADMIN_ROLES,
    features=("insights_reporting",),
)
def sms_delivery_detail(request, delivery_id=None, delivery_pk=None):
    """Return scoped operational details for one SMS delivery."""
    delivery_id = delivery_id or delivery_pk
    if delivery_id is None:
        raise NotFound("SMS delivery was not found.")

    deliveries = SMSDelivery.objects.select_related(
        "exeat__student__house",
        "campaign__house",
        "fallback_for",
    )
    house = get_house_scope(request.api_user)
    if house is not None:
        deliveries = deliveries.filter(
            Q(exeat__student__house_id=house.pk)
            | Q(exeat__isnull=True, campaign__house_id=house.pk)
        )
    delivery = deliveries.filter(pk=delivery_id).first()
    if delivery is None:
        raise NotFound("SMS delivery was not found in your scope.")

    student = delivery.exeat.student if delivery.exeat_id else None
    return success(
        request,
        {
            "id": str(delivery.pk),
            "event_type": delivery.event_type,
            "event_type_display": delivery.get_event_type_display(),
            "status": delivery.status,
            "status_display": delivery.get_status_display(),
            "recipient_name": delivery.recipient_name,
            "phone_number": delivery.phone_number,
            "message": delivery.message,
            "provider_reference": delivery.provider_reference,
            "segment_count": delivery.segment_count,
            "encoding": delivery.encoding,
            "message_length": delivery.message_length,
            "attempts": delivery.attempts,
            "last_error": delivery.last_error,
            "scheduled_for": iso(delivery.scheduled_for),
            "last_attempted_at": iso(delivery.last_attempted_at),
            "sent_at": iso(delivery.sent_at),
            "created_at": iso(delivery.created_at),
            "updated_at": iso(delivery.updated_at),
            "fallback_for_id": (
                str(delivery.fallback_for_id) if delivery.fallback_for_id else None
            ),
            "student": (
                {
                    "id": str(student.pk),
                    "full_name": student.full_name,
                    "admission_no": student.admission_no,
                    "house": student.house.name if student.house_id else "",
                }
                if student
                else None
            ),
            "campaign": (
                {
                    "id": str(delivery.campaign_id),
                    "house": (
                        delivery.campaign.house.name
                        if delivery.campaign.house_id
                        else ""
                    ),
                }
                if delivery.campaign_id
                else None
            ),
        },
    )


@api_endpoint(["GET"], roles=ADMIN_ROLES)
def configuration_audit(request):
    from core.services.reports import get_configuration_audit

    allowed_parameters = {"date_from", "date_to", "page", "page_size"}
    unexpected = set(request.GET) - allowed_parameters
    if unexpected:
        raise APIError(
            "invalid_filter",
            "Unsupported configuration audit filter.",
            fields={
                parameter: ["This query parameter is not supported."]
                for parameter in sorted(unexpected)
            },
        )
    form = ReportFilterForm(
        {
            key: request.GET.get(key, "")
            for key in ("date_from", "date_to")
            if request.GET.get(key)
        },
        disabled_fields=("term",),
    )
    if not form.is_valid():
        raise APIError(
            "validation_error",
            "Correct the configuration audit filters and try again.",
            fields={
                field: [str(error) for error in errors]
                for field, errors in form.errors.items()
            },
        )
    filters = form.cleaned_data
    report = get_configuration_audit(
        date_from=filters.get("date_from"),
        date_to=filters.get("date_to"),
    )
    return _paginated_report_response(request, report)


@api_endpoint(
    ["GET"],
    roles=ADMIN_ROLES,
)
def audit_events(request):
    queryset = AuditEvent.objects.select_related("actor").all()
    action = (request.GET.get("action") or "").strip()
    if action:
        valid_actions = set(AuditEvent.Action.values)
        if action not in valid_actions:
            raise APIError("invalid_filter", "Unknown audit action.")
        queryset = queryset.filter(action=action)

    for parameter, lookup in (
        ("date_from", "created_at__date__gte"),
        ("date_to", "created_at__date__lte"),
    ):
        raw = (request.GET.get(parameter) or "").strip()
        if not raw:
            continue
        value = parse_date(raw)
        if value is None:
            raise APIError(
                "invalid_filter",
                f"{parameter} must be an ISO date (YYYY-MM-DD).",
            )
        queryset = queryset.filter(**{lookup: value})

    def serialize(event):
        actor = event.actor
        return {
            "id": str(event.pk),
            "action": event.action,
            "action_display": event.get_action_display(),
            "actor": (
                actor.get_full_name() or actor.get_username()
                if actor
                else "System"
            ),
            "target_type": event.target_type,
            "target_id": event.target_id,
            "summary": event.summary,
            "created_at": event.created_at.isoformat(),
        }

    items, pagination = paginate(request, queryset, serialize)
    return success(request, items, pagination=pagination)
