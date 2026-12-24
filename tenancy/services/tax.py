from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Iterable

from django.conf import settings
from django.db import transaction
from django.utils import timezone

CENT = Decimal("0.01")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def server_allows_tax() -> bool:
    """The server's own TAXABLE setting. The console can only show it."""
    return bool(getattr(settings, "TAXABLE", False))


def tax_is_enabled() -> bool:
    """
    Tax is ONLY enabled when BOTH settings.TAXABLE is True AND the central
    TaxConfiguration record has is_taxable=True.
    Mandatory launch default is TAXABLE = False.
    """
    if not server_allows_tax():
        return False
    try:
        from tenancy.models import TaxConfiguration

        return bool(TaxConfiguration.get_current().is_taxable)
    except Exception:
        return False


def calculate_tax(subtotal: Decimal) -> Decimal:
    """Convenience tax computation on a single taxable subtotal."""
    if not tax_is_enabled() or subtotal <= 0:
        return Decimal("0.00")
    breakdown = calculate_tax_breakdown(
        [{"line_total": subtotal, "category": "base", "is_taxable": True}]
    )
    return breakdown["tax_amount"]


def save_tax_settings(
    *, is_taxable: bool, notes: str, components: Iterable, operator: str
) -> bool:
    """Save the tax switch and rates. Returns whether anything changed.

    Invoices keep the tax they were created with, so only new ones are affected.
    """
    from tenancy.models import TaxComponent, TaxConfiguration
    from tenancy.services.audit import record_platform_event

    fields = ("name", "rate_percent", "calculation_mode", "is_active")
    notes = notes.strip()
    changes: dict[str, Any] = {}
    with transaction.atomic():
        saved = {
            component.pk: component
            for component in TaxComponent.objects.select_for_update()
        }
        configuration = (
            TaxConfiguration.objects.select_for_update().order_by("-id").first()
            or TaxConfiguration(is_taxable=False)
        )
        for component in components:
            current = saved[component.pk]
            changed = {
                field: {
                    "old": str(getattr(current, field)),
                    "new": str(getattr(component, field)),
                }
                for field in fields
                if getattr(current, field) != getattr(component, field)
            }
            if changed:
                changes[current.code] = changed
                component.save(update_fields=[*fields, "updated_at"])
        if configuration.is_taxable != is_taxable:
            changes["is_taxable"] = {"old": configuration.is_taxable, "new": is_taxable}
            configuration.effective_from = timezone.now()
        if configuration.notes != notes:
            changes["notes"] = "changed"
        if not changes:
            return False
        configuration.is_taxable = is_taxable
        configuration.notes = notes
        configuration.updated_by = operator
        configuration.save()
        record_platform_event(
            action="tax_settings_update",
            tenant_schema="all",
            detail=(
                f"Switched tax {'on' if is_taxable else 'off'}."
                if "is_taxable" in changes
                else "Updated the tax settings."
            ),
            operator=operator,
            metadata={"changes": changes},
        )
    return True


def calculate_tax_breakdown(
    line_items: list[dict[str, Any]], *, preview_components: Iterable | None = None
) -> dict[str, Any]:
    """
    Calculate multi-component tax breakdown across invoice line items.

    While TAXABLE is False (initial deployment), returns 0.00 and empty components.
    When enabled, loads active TaxComponent definitions from DB (or raises no
    hardcoded surprise if none active), supporting exclusive and cascading bases.

    ``preview_components`` works out an example from rates that are not saved
    yet, whether or not tax is switched on.
    """
    if preview_components is None and not tax_is_enabled():
        return {
            "taxable": False,
            "tax_amount": Decimal("0.00"),
            "breakdown": [],
            "line_taxes": [
                {"tax_rate_snapshot": None, "tax_amount": Decimal("0.00")}
                for _ in line_items
            ],
        }

    from tenancy.models import TaxComponent

    if preview_components is None:
        components = list(
            TaxComponent.objects.filter(is_active=True).order_by(
                "display_order", "code"
            )
        )
    else:
        components = sorted(
            (component for component in preview_components if component.is_active),
            key=lambda component: (component.display_order, component.code),
        )
    if not components:
        return {
            "taxable": True,
            "tax_amount": Decimal("0.00"),
            "breakdown": [],
            "line_taxes": [
                {"tax_rate_snapshot": Decimal("0.000"), "tax_amount": Decimal("0.00")}
                for _ in line_items
            ],
        }

    breakdown = []
    total_tax = Decimal("0.00")
    prior_levies_total = Decimal("0.00")
    total_eligible_gross = sum(
        (
            Decimal(str(item["line_total"]))
            for item in line_items
            if item.get("is_discount_eligible") and item.get("is_taxable", True)
        ),
        Decimal("0.00"),
    )
    total_discount_lines = sum(
        (
            Decimal(str(item["line_total"]))
            for item in line_items
            if item.get("category") == "annual_discount" and item.get("is_taxable", True)
        ),
        Decimal("0.00"),
    )

    for comp in components:
        allowed_cats = set(comp.applies_to_categories or [])
        taxable_base = sum(
            (
                Decimal(str(item["line_total"]))
                for item in line_items
                if item.get("is_taxable", True)
                and (not allowed_cats or item.get("category") in allowed_cats)
            ),
            Decimal("0.00"),
        )
        if allowed_cats and "annual_discount" not in allowed_cats and total_eligible_gross > 0 and total_discount_lines < 0:
            discounted_cat_base = sum(
                (
                    Decimal(str(item["line_total"]))
                    for item in line_items
                    if item.get("is_discount_eligible")
                    and item.get("is_taxable", True)
                    and item.get("category") in allowed_cats
                ),
                Decimal("0.00"),
            )
            taxable_base += _q2(total_discount_lines * (discounted_cat_base / total_eligible_gross))
        if taxable_base <= 0:
            continue

        effective_base = (
            taxable_base + prior_levies_total
            if comp.calculation_mode == TaxComponent.CalculationMode.CASCADING_VAT_BASE
            else taxable_base
        )
        comp_amount = _q2(effective_base * (comp.rate_percent / Decimal("100")))
        total_tax += comp_amount
        prior_levies_total += comp_amount

        breakdown.append(
            {
                "code": comp.code,
                "name": comp.name,
                "rate_percent": str(comp.rate_percent),
                "calculation_mode": comp.calculation_mode,
                "taxable_base": str(_q2(effective_base)),
                "tax_amount": str(comp_amount),
            }
        )

    line_tax_rates = [Decimal("0.000") for _ in line_items]
    line_tax_amounts = [Decimal("0.00") for _ in line_items]
    for idx, item in enumerate(line_items):
        if not item.get("is_taxable", True):
            continue
        item_amt = Decimal(str(item["line_total"]))
        prior = Decimal("0.00")
        eff_rate = Decimal("0.000")
        item_tax = Decimal("0.00")
        for comp in components:
            allowed_cats = set(comp.applies_to_categories or [])
            if allowed_cats and item.get("category") not in allowed_cats:
                continue
            base_part = (
                item_amt + prior
                if comp.calculation_mode == TaxComponent.CalculationMode.CASCADING_VAT_BASE
                else item_amt
            )
            c_amt = _q2(base_part * (comp.rate_percent / Decimal("100")))
            prior += c_amt
            item_tax += c_amt
            eff_rate += comp.rate_percent
        line_tax_rates[idx] = eff_rate.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        line_tax_amounts[idx] = _q2(item_tax)

    return {
        "taxable": True,
        "tax_amount": _q2(total_tax),
        "breakdown": breakdown,
        "line_taxes": [
            {"tax_rate_snapshot": r, "tax_amount": a}
            for r, a in zip(line_tax_rates, line_tax_amounts)
        ],
    }
