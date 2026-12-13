from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render

from core.models import StaffRole, get_user_profile
from tenancy.models import Tenant
from tenancy.services.tenant_portal import tenant_billing_snapshot


@login_required
def tenant_billing_view(request):
    profile = get_user_profile(request.user)
    is_admin = request.user.is_superuser or bool(
        profile and profile.has_role(StaffRole.ADMIN)
    )
    if not is_admin:
        raise PermissionDenied("Only a school administrator can view billing.")

    if not getattr(settings, "TENANCY_ENABLED", False):
        return render(
            request,
            "core/billing/tenant_billing.html",
            {"billing": None, "single_school_mode": True},
        )

    tenant = getattr(request, "tenant", None)
    if tenant is None:
        from django_pgschemas.schema import get_current_schema

        schema_name = getattr(get_current_schema(), "schema_name", "")
        tenant = Tenant.objects.filter(schema_name=schema_name).first()
    if tenant is None:
        raise PermissionDenied("Tenant billing is unavailable.")

    return render(
        request,
        "core/billing/tenant_billing.html",
        {
            "billing": tenant_billing_snapshot(tenant),
            "single_school_mode": False,
        },
    )
