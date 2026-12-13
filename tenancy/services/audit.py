from typing import Any

from tenancy.models import PlatformAuditLog


def record_platform_event(
    *,
    action: str,
    tenant_schema: str,
    detail: str,
    operator: str,
    metadata: dict[str, Any] | None = None,
) -> PlatformAuditLog:
    if not operator.strip():
        raise ValueError("A platform audit event requires an operator.")

    return PlatformAuditLog.objects.create(
        action=action,
        tenant_schema=tenant_schema,
        detail=detail,
        operator=operator,
        metadata=metadata or {},
    )
