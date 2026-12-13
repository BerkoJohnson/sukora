from django.core.exceptions import ValidationError
from django.db import transaction

from tenancy.models import Domain, Tenant, normalize_domain
from tenancy.services.audit import record_platform_event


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
