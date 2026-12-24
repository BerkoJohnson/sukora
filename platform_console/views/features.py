from django.contrib import messages
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from platform_console.decorators import (
    is_platform_owner,
    platform_owner_write_required,
    platform_required,
)
from tenancy.models import FeatureGroupDefinition
from tenancy.services.feature_catalog import (
    CANONICAL_FEATURE_CATALOG,
    ensure_canonical_feature_groups,
)


@platform_required
def feature_catalog(request):
    definitions = FeatureGroupDefinition.objects.filter(
        key__in=[item[0] for item in CANONICAL_FEATURE_CATALOG]
    ).in_bulk(field_name="key")
    rows = []
    for (
        key,
        default_name,
        default_description,
        display_order,
    ) in CANONICAL_FEATURE_CATALOG:
        definition = definitions.get(key)
        rows.append(
            {
                "key": key,
                "name": definition.name if definition else default_name,
                "description": (
                    definition.description if definition else default_description
                ),
                "display_order": (
                    definition.display_order if definition else display_order
                ),
                "is_active": definition.is_active if definition else None,
                "exists": definition is not None,
            }
        )

    return render(
        request,
        "platform_console/features/catalog.html",
        {
            "feature_groups": rows,
            "missing_count": sum(not row["exists"] for row in rows),
            "can_sync_feature_catalog": is_platform_owner(request.user),
            "platform_page_heading": "Features",
            "show_console_shell": True,
        },
    )


@require_POST
@platform_owner_write_required
def feature_catalog_sync(request):
    created_keys = ensure_canonical_feature_groups(
        operator=request.user.get_username()
    )
    if created_keys:
        messages.success(
            request,
            f"Added {len(created_keys)} missing "
            f"feature{'' if len(created_keys) == 1 else 's'}.",
        )
    else:
        messages.success(request, "No features were missing.")
    return redirect("platform_console:feature_catalog")
