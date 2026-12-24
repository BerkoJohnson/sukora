from django.core.exceptions import ValidationError
from django.db import transaction

from tenancy.models import Domain, Tenant, normalize_domain
from tenancy.services.audit import record_platform_event


def removal_blocked_reason(domain: Domain) -> str:
    """Say why this hostname must stay, or return an empty string."""
    if domain.is_primary:
        return "This is the main domain. Make another domain the main one first."
    if (
        domain.tenant.is_active
        and domain.is_verified
        and not Domain.objects.filter(tenant_id=domain.tenant_id, is_verified=True)
        .exclude(pk=domain.pk)
        .exists()
    ):
        return "This is the only working domain of an active school."
    return ""


def remove_tenant_domain(
    tenant: Tenant, domain_id: int, *, confirmation: str, operator: str
) -> str:
    """Remove a hostname and return its name."""
    with transaction.atomic():
        # The school row is the lock every primary-domain change also takes.
        tenant = Tenant.objects.select_for_update().get(pk=tenant.pk)
        try:
            domain = Domain.objects.select_for_update().get(
                pk=domain_id, tenant=tenant
            )
        except Domain.DoesNotExist as error:
            raise ValidationError(
                "The selected domain does not belong to this school."
            ) from error
        domain.tenant = tenant
        reason = removal_blocked_reason(domain)
        if reason:
            raise ValidationError(reason)
        if confirmation.strip().lower() != domain.domain.lower():
            raise ValidationError("Type the exact domain name to remove it.")
        name = domain.domain
        # Deleting the row itself lets the signals clear the cached address.
        domain.delete()
        record_platform_event(
            action="tenant_domain_remove",
            tenant_schema=tenant.schema_name,
            detail=f"Removed domain '{name}'.",
            operator=operator,
            metadata={"domain": name},
        )
    return name


def add_tenant_domain(
    tenant: Tenant,
    domain_name: str,
    *,
    primary: bool = False,
    operator: str,
) -> Domain:
    normalized_domain = normalize_domain(domain_name)
    if Domain.objects.filter(domain=normalized_domain, folder="").exists():
        raise ValidationError(f"Domain '{normalized_domain}' is already registered.")

    with transaction.atomic():
        domain = Domain.objects.create(
            tenant=tenant,
            domain=normalized_domain,
            is_primary=primary,
            is_verified=True,
        )
        record_platform_event(
            action="tenant_domain_add",
            tenant_schema=tenant.schema_name,
            detail=f"Added verified domain '{domain.domain}'.",
            operator=operator,
            metadata={"domain": domain.domain, "is_primary": domain.is_primary},
        )
    return domain


def set_primary_domain(
    tenant: Tenant, domain_id: int, *, operator: str
) -> Domain:
    try:
        domain = Domain.objects.get(pk=domain_id, tenant=tenant)
    except Domain.DoesNotExist as error:
        raise ValidationError("The selected domain does not belong to this school.") from error

    with transaction.atomic():
        domain.is_primary = True
        domain.save(update_fields=["is_primary"])
        record_platform_event(
            action="tenant_domain_primary",
            tenant_schema=tenant.schema_name,
            detail=f"Set '{domain.domain}' as the primary domain.",
            operator=operator,
            metadata={"domain": domain.domain},
        )
    return domain
