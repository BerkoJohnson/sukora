from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import transaction
from django_pgschemas.utils import check_schema_name_not_reserved

from tenancy.models import Domain, Tenant, normalize_domain
from tenancy.services.audit import record_platform_event


def provision_tenant(
    *,
    name: str,
    schema_name: str,
    domain_name: str,
    operator: str = "cli",
    enabled_levels: list[str] | None = None,
    residency_mode: str = "",
) -> Tenant:
    """Create an inactive school. Without levels it starts as an SHS school."""
    school_name = name.strip()
    schema_name = schema_name.strip().lower()
    if not school_name:
        raise ValidationError("School name cannot be empty.")
    try:
        normalized_domain = normalize_domain(domain_name)
        check_schema_name_not_reserved(schema_name)
    except ValidationError as error:
        raise

    tenant = Tenant.objects.filter(schema_name=schema_name).first()
    if tenant is not None:
        if tenant.is_active:
            raise ValidationError(
                f"Tenant schema '{schema_name}' is already active."
            )
        if tenant.name != school_name:
            raise ValidationError(
                f"Tenant schema '{schema_name}' already belongs to "
                f"'{tenant.name}'. Use that exact school name when retrying."
            )
        if Domain.objects.filter(domain=normalized_domain, folder="").exclude(
            tenant=tenant
        ).exists():
            raise ValidationError(
                f"Domain '{normalized_domain}' is already registered."
            )
        domain = Domain.objects.filter(
            tenant=tenant,
            domain=normalized_domain,
            folder="",
        ).first()
        if domain is None:
            raise ValidationError(
                f"Tenant schema '{schema_name}' already exists but is not "
                f"attached to '{normalized_domain}'. Resolve the existing domain "
                "before retrying provisioning."
            )
        if not domain.is_verified:
            domain.is_verified = True
            domain.save(update_fields=["is_verified"])
    else:
        if Domain.objects.filter(domain=normalized_domain, folder="").exists():
            raise ValidationError(
                f"Domain '{normalized_domain}' is already registered."
            )
        with transaction.atomic():
            tenant = Tenant.objects.create(
                name=school_name,
                schema_name=schema_name,
                is_active=False,
            )
            Domain.objects.create(
                tenant=tenant,
                domain=normalized_domain,
                is_verified=True,
            )

    try:
        with tenant:
            call_command("migrate", verbosity=0)
            from core.models import SchoolConfiguration

            SchoolConfiguration.objects.get_or_create(
                id=1,
                defaults={
                    "name": school_name,
                    "short_name": school_name[:50].strip(),
                },
            )
    except Exception as error:
        raise ValidationError(
            f"Schema '{schema_name}' was created but migrations failed: {error}"
        ) from error

    if enabled_levels:
        from tenancy.services.school_setup import set_school_levels

        with tenant:
            set_school_levels(
                enabled_levels=enabled_levels, residency_mode=residency_mode
            )

    record_platform_event(
        action="tenant_provision",
        tenant_schema=schema_name,
        detail=f"Provisioned tenant '{school_name}' at {normalized_domain}.",
        operator=operator,
        metadata={
            "school_name": school_name,
            "domain": normalized_domain,
            "tenant_status": "inactive",
            "enabled_levels": list(enabled_levels or ()),
        },
    )
    return tenant


def create_tenant_administrator(
    *,
    schema_name: str,
    username: str,
    email: str = "",
    first_name: str = "",
    last_name: str = "",
) -> None:
    call_command(
        "create_school_user",
        schema=schema_name,
        username=username,
        email=email,
        first_name=first_name,
        last_name=last_name,
        role="admin",
        unusable_password=True,
        verbosity=0,
    )
