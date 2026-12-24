from datetime import timedelta
import secrets

import bcrypt
from django.utils import timezone

from tenancy.models import PlanTier, PlatformAuditLog, Tenant, TenantSubscription
from tenancy.services.audit import record_platform_event


def _get_subscription(tenant: Tenant) -> TenantSubscription:
    subscription = getattr(tenant, "subscription", None)
    if subscription is None:
        subscription, _ = TenantSubscription.objects.get_or_create(
            tenant=tenant,
            defaults={"plan_tier": PlanTier.FREE},
        )
    return subscription


def generate_support_token(
    tenant: Tenant,
    *,
    ttl_hours: int,
    reason: str,
    operator: str,
) -> dict:
    if ttl_hours < 1 or ttl_hours > 168:
        raise ValueError("TTL must be between 1 and 168 hours (7 days maximum).")

    plaintext_token = secrets.token_urlsafe(32)
    expires_at = timezone.now() + timedelta(hours=ttl_hours)
    subscription = _get_subscription(tenant)
    subscription.support_token_hash = bcrypt.hashpw(
        plaintext_token.encode("utf-8"),
        bcrypt.gensalt(rounds=12),
    ).decode("ascii")
    subscription.support_token_expires_at = expires_at
    subscription.support_token_granted_by = operator
    subscription.save(
        update_fields=[
            "support_token_hash",
            "support_token_expires_at",
            "support_token_granted_by",
            "updated_at",
        ]
    )
    record_platform_event(
        action="support_token_generate",
        tenant_schema=tenant.schema_name,
        detail=f"Support token generated (TTL: {ttl_hours}h). Reason: '{reason}'.",
        operator=operator,
        metadata={
            "ttl_hours": ttl_hours,
            "expires_at": expires_at.isoformat(),
            "reason": reason,
        },
    )
    return {
        "tenant": tenant.schema_name,
        "status": "generated",
        "token": plaintext_token,
        "ttl_hours": ttl_hours,
        "expires_at": expires_at,
        "granted_by": operator,
        "reason": reason,
    }


def verify_support_token(
    tenant: Tenant,
    token_candidate: str,
    *,
    operator: str,
) -> dict:
    subscription = _get_subscription(tenant)
    if not subscription.support_token_hash or not subscription.support_token_expires_at:
        _record_failed_verification(tenant, operator, "No active support token exists.")
        raise ValueError("No active support token exists.")

    now = timezone.now()
    if now >= subscription.support_token_expires_at:
        _record_failed_verification(
            tenant,
            operator,
            f"Token expired at {subscription.support_token_expires_at:%Y-%m-%d %H:%M:%S UTC}.",
        )
        raise ValueError("Support token has expired.")

    is_valid = bcrypt.checkpw(
        token_candidate.strip().encode("utf-8"),
        subscription.support_token_hash.encode("ascii"),
    )
    if not is_valid:
        _record_failed_verification(
            tenant,
            operator,
            "Candidate token did not match.",
        )
        raise ValueError("Candidate token did not match.")

    record_platform_event(
        action="support_token_verify",
        tenant_schema=tenant.schema_name,
        detail="Support token verified successfully.",
        operator=operator,
    )
    remaining = subscription.support_token_expires_at - now
    return {
        "tenant": tenant.schema_name,
        "verified": True,
        "expires_at": subscription.support_token_expires_at,
        "remaining_seconds": int(remaining.total_seconds()),
        "granted_by": subscription.support_token_granted_by,
    }


def revoke_support_token(
    tenant: Tenant,
    *,
    reason: str,
    operator: str,
) -> None:
    subscription = _get_subscription(tenant)
    if not subscription.support_token_hash:
        raise ValueError(f"No active support token exists for tenant '{tenant.schema_name}'.")

    subscription.support_token_hash = ""
    subscription.support_token_expires_at = None
    subscription.support_token_granted_by = ""
    subscription.save(
        update_fields=[
            "support_token_hash",
            "support_token_expires_at",
            "support_token_granted_by",
            "updated_at",
        ]
    )
    record_platform_event(
        action="support_token_revoke",
        tenant_schema=tenant.schema_name,
        detail=f"Support token revoked. Reason: '{reason}'.",
        operator=operator,
        metadata={"reason": reason},
    )


def support_token_status(tenant: Tenant) -> dict:
    # Reading the status must not create a subscription for the school.
    subscription = getattr(tenant, "subscription", None)
    recent_logs = list(
        PlatformAuditLog.objects.filter(
            tenant_schema=tenant.schema_name,
            action__startswith="support_token_",
        ).order_by("-timestamp")[:5]
    )
    return {
        "tenant": tenant.schema_name,
        "is_token_active": bool(subscription and subscription.is_support_token_valid),
        "expires_at": subscription.support_token_expires_at if subscription else None,
        "granted_by": subscription.support_token_granted_by if subscription else "",
        "audit_logs": recent_logs,
    }


def _record_failed_verification(
    tenant: Tenant,
    operator: str,
    reason: str,
) -> None:
    record_platform_event(
        action="support_token_verify_failed",
        tenant_schema=tenant.schema_name,
        detail=f"Verification failed: {reason}",
        operator=operator,
    )
