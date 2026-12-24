from decimal import Decimal, ROUND_HALF_UP
from typing import NamedTuple

from django.core.exceptions import ValidationError
from django.utils.dateparse import parse_date

from core.models import (
    BASIC_SCHOOL_LEVELS,
    SECONDARY_SCHOOL_LEVELS,
    SchoolConfiguration,
    SchoolLevel,
)
from tenancy.entitlements import CANONICAL_FEATURE_GROUPS, SECONDARY_ONLY_FEATURES
from tenancy.feature_defaults import PLAN_DEFAULTS
from tenancy.models import (
    BillingCycle,
    OnboardingSession,
    OnboardingStatus,
    PlanTier,
    TenantFeatureEntitlement,
)
from tenancy.services.features import (
    grant_feature_entitlement,
    revoke_feature_entitlement,
)
from tenancy.services.provisioning import (
    create_tenant_administrator,
    provision_tenant,
)
from tenancy.services.school_setup import (
    commit_tenant_roster,
    create_onboarding_structure,
    preview_tenant_roster,
    save_onboarding_calendar,
    set_school_levels,
)
from tenancy.services.status import set_tenant_status, validate_tenant_activation
from tenancy.services.subscriptions import (
    EXTRA_STUDENT_BLOCK_TERMLY_PRICE,
    PRIORITY_SUPPORT_TERMLY_PRICE,
    get_addon_termly_price,
    get_package_price,
    update_subscription,
)
from tenancy.services.tax import tax_is_enabled

REQUIRED_SETUP_FIELDS = ("school_name", "schema_name", "domain", "enabled_levels")


class SetupProfile(NamedTuple):
    """The levels a school in setup runs, and whether its students board."""

    levels: tuple[str, ...] = ()
    residency_mode: str = ""

    @property
    def has_basic(self) -> bool:
        return bool(BASIC_SCHOOL_LEVELS.intersection(self.levels))

    @property
    def has_secondary(self) -> bool:
        """Setups started before levels were asked for are SHS schools."""
        return not self.levels or bool(
            SECONDARY_SCHOOL_LEVELS.intersection(self.levels)
        )

    @property
    def is_combined(self) -> bool:
        return self.has_basic and self.has_secondary

    @property
    def is_day_only(self) -> bool:
        return self.residency_mode == "day" or not self.has_secondary

    @property
    def labels(self) -> list[str]:
        return [str(SchoolLevel(level).label) for level in self.levels]


def _saved_profile(tenant) -> SetupProfile | None:
    with tenant:
        configuration = SchoolConfiguration.objects.filter(pk=1).first()
    if configuration is None:
        return None
    return SetupProfile(
        tuple(configuration.enabled_levels), configuration.residency_mode
    )


def tenant_level_labels(tenant) -> list[str]:
    """Name the levels a school runs, such as Primary and Junior High School."""
    profile = _saved_profile(tenant)
    return profile.labels if profile else []


def onboarding_profile(session: OnboardingSession) -> SetupProfile:
    """Read a school's levels: from the school once it exists, else from step 1."""
    if session.tenant_id:
        profile = _saved_profile(session.tenant)
        if profile is not None:
            return profile
    data = session.step_data or {}
    return SetupProfile(
        tuple(data.get("enabled_levels") or ()), data.get("residency_mode") or ""
    )


def missing_setup_fields(session: OnboardingSession) -> list[str]:
    """List the step 1 answers that a school cannot be created without."""
    data = session.step_data or {}
    return [
        key
        for key in REQUIRED_SETUP_FIELDS
        if not data.get(key) or not str(data[key]).strip()
    ]


def save_onboarding_step(
    session: OnboardingSession,
    *,
    step: int,
    values: dict,
    complete_step: bool = True,
) -> OnboardingSession:
    if step < 1 or step > 10:
        raise ValidationError("Invalid onboarding step.")
    if session.status == OnboardingStatus.COMPLETED:
        raise ValidationError("A completed onboarding session cannot be changed.")
    if step > session.completed_step + 1:
        raise ValidationError(
            "Complete each onboarding step in order before moving ahead."
        )
    data = dict(session.step_data or {})
    data.update(values)
    session.step_data = data
    if complete_step:
        session.completed_step = max(session.completed_step, step)
        session.current_step = max(
            session.current_step,
            min(10, step + 1),
        )
    session.save(
        update_fields=[
            "step_data",
            "current_step",
            "completed_step",
            "status",
            "updated_at",
        ]
    )
    return session


def provision_onboarding_session(
    session: OnboardingSession,
    *,
    operator: str,
):
    data = session.step_data or {}
    required = ("school_name", "schema_name", "domain")
    missing = [key for key in required if not str(data.get(key, "")).strip()]
    if missing:
        raise ValidationError(
            "Missing onboarding fields: " + ", ".join(missing)
        )
    tenant = provision_tenant(
        name=data["school_name"],
        schema_name=data["schema_name"],
        domain_name=data["domain"],
        operator=operator,
        enabled_levels=data.get("enabled_levels"),
        residency_mode=data.get("residency_mode") or "",
    )
    plan_tier = data.get("plan_tier", "free")
    raw_custom_price = data.get("custom_base_price")
    custom_price = Decimal(str(raw_custom_price)) if raw_custom_price not in (None, "") else None
    update_subscription(
        tenant,
        operator=operator,
        plan_tier=plan_tier,
        apply_plan_defaults=True,
        billing_cycle=data.get("billing_cycle", "termly"),
        currency=data.get("currency", "GHS"),
        extra_student_blocks=int(data.get("extra_student_blocks") or 0),
        priority_support_enabled=bool(data.get("priority_support_enabled")),
        subscription_start=(
            parse_date(str(data["subscription_start"]))
            if data.get("subscription_start")
            else None
        ),
        subscription_end=(
            parse_date(str(data["subscription_end"]))
            if data.get("subscription_end")
            else None
        ),
        custom_base_price=custom_price,
        custom_student_capacity=data.get("custom_student_capacity"),
        custom_staff_capacity=data.get("custom_staff_capacity"),
        enterprise_contract_ref=data.get("enterprise_contract_ref"),
        feature_overrides={
            key: data.get(key)
            for key in ("max_students", "max_staff")
            if data.get(key) is not None
        },
    )
    defaults = PLAN_DEFAULTS.get(plan_tier, PLAN_DEFAULTS["free"])
    selected_addons = set(data.get("addon_features") or [])
    addons_submitted = "addon_features" in data
    if not onboarding_profile(session).has_secondary:
        # Basic schools are never asked about these, so they stay in the plan and
        # start working if the school adds SHS later.
        selected_addons |= SECONDARY_ONLY_FEATURES
    for group_key in CANONICAL_FEATURE_GROUPS:
        if group_key in selected_addons and (
            defaults.get(group_key) is not True or plan_tier == PlanTier.ENTERPRISE
        ):
            source = (
                TenantFeatureEntitlement.Source.ENTERPRISE
                if plan_tier == PlanTier.ENTERPRISE
                else TenantFeatureEntitlement.Source.PACKAGE
            )
            grant_feature_entitlement(
                tenant,
                feature_group_key=group_key,
                source=source,
                operator=operator,
                grant_reason="Selected during school onboarding wizard",
            )
        elif (
            addons_submitted
            and group_key not in selected_addons
            and defaults.get(group_key) is True
        ):
            revoke_feature_entitlement(
                tenant,
                feature_group_key=group_key,
                operator=operator,
                reason="Deselected during school onboarding wizard",
            )
    session.tenant = tenant
    session.status = OnboardingStatus.PROVISIONING
    session.current_step = 6
    session.save(
        update_fields=["tenant", "status", "current_step", "updated_at"]
    )
    if session.job_id:
        session.job.progress = 80
        session.job.log = "Tenant schema and subscription are ready."
        session.job.save(
            update_fields=["progress", "log", "updated_at"]
        )
    return tenant


def apply_onboarding_step(
    session: OnboardingSession,
    *,
    step: int,
    values: dict,
    operator: str,
) -> None:
    tenant = session.tenant
    if tenant is None:
        raise ValidationError("Provision the tenant before continuing onboarding.")

    if step == 1:
        with tenant:
            set_school_levels(
                enabled_levels=values.get("enabled_levels"),
                residency_mode=values.get("residency_mode"),
            )
    elif step == 6:
        if values.get("create_admin"):
            username = str(values.get("username") or "").strip()
            if not username:
                raise ValidationError(
                    "Enter a username or choose not to create an administrator."
                )
            create_tenant_administrator(
                schema_name=tenant.schema_name,
                username=username,
                email=values.get("email", ""),
                first_name=values.get("first_name", ""),
                last_name=values.get("last_name", ""),
            )
    elif step == 7:
        with tenant:
            save_onboarding_calendar(
                start_date=_date_value(values.get("academic_year_start")),
                end_date=_date_value(values.get("academic_year_end")),
                term=str(values.get("term", "")),
                term_start=_date_value(values.get("term_start")),
                term_end=_date_value(values.get("term_end")),
                **(
                    {
                        "secondary_term": values["secondary_term"],
                        "secondary_term_start": _date_value(
                            values.get("secondary_term_start")
                        ),
                        "secondary_term_end": _date_value(
                            values.get("secondary_term_end")
                        ),
                    }
                    if values.get("secondary_term")
                    else {}
                ),
            )
    elif step == 8:
        if not values.get("skip_structure"):
            with tenant:
                create_onboarding_structure(**values.get("structure", {}))
    elif step == 10 and values.get("activate_after_ready"):
        set_tenant_status(
            tenant,
            is_active=True,
            operator=operator,
        )
    elif step == 10:
        validate_tenant_activation(tenant)


def process_onboarding_roster(
    session: OnboardingSession,
    uploaded_file,
    *,
    commit: bool = False,
):
    if session.tenant is None:
        raise ValidationError("Provision the tenant before importing its roster.")
    with session.tenant:
        validation = preview_tenant_roster(uploaded_file)
        imported_count = 0
        errors = list(validation.errors)
        if commit and validation.is_valid:
            imported_count, errors = commit_tenant_roster(validation)
    return validation, imported_count, errors


def preview_onboarding_quote(step_data: dict) -> dict:
    """Compute a non-persisted onboarding quote with annual 5% discount and tax status."""
    data = step_data or {}
    plan_tier = data.get("plan_tier") or PlanTier.STARTER
    billing_cycle = data.get("billing_cycle") or BillingCycle.TERMLY
    currency = data.get("currency") or "GHS"
    is_annual = billing_cycle == BillingCycle.ANNUALLY
    mult = Decimal("3") if is_annual else Decimal("1")

    lines: list[dict] = []
    if plan_tier == PlanTier.ENTERPRISE:
        raw_custom = data.get("custom_base_price")
        base_unit = Decimal(str(raw_custom)) if raw_custom not in (None, "") else Decimal("0.00")
        lines.append(
            {
                "label": "Enterprise Agreement",
                "amount": (base_unit * mult).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            }
        )
    else:
        termly = get_package_price(plan_tier, BillingCycle.TERMLY)
        if is_annual and termly is not None:
            pkg_gross = (termly * Decimal("3")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        else:
            pkg_gross = get_package_price(plan_tier, billing_cycle) or Decimal("0.00")
        lines.append({"label": f"{plan_tier.title()} package ({billing_cycle})", "amount": pkg_gross})

    for group_key in data.get("addon_features") or []:
        price = get_addon_termly_price(group_key, plan_tier)
        if price and price > 0:
            lines.append(
                {
                    "label": group_key.replace("_", " ").title(),
                    "amount": (price * mult).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
                }
            )

    extra_blocks = int(data.get("extra_student_blocks") or 0)
    if extra_blocks > 0:
        lines.append(
            {
                "label": f"Extra student capacity ({extra_blocks} x 100)",
                "amount": (EXTRA_STUDENT_BLOCK_TERMLY_PRICE * Decimal(extra_blocks) * mult).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                ),
            }
        )

    if data.get("priority_support_enabled") and plan_tier in {PlanTier.STARTER, PlanTier.GROWTH, PlanTier.STANDARD}:
        lines.append(
            {
                "label": "Priority Support SLA",
                "amount": (PRIORITY_SUPPORT_TERMLY_PRICE * mult).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                ),
            }
        )

    gross_total = sum((item["amount"] for item in lines), Decimal("0.00"))
    discount_amount = (
        (gross_total * Decimal("0.05")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if is_annual and gross_total > 0
        else Decimal("0.00")
    )
    net_total = (gross_total - discount_amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {
        "currency": currency,
        "plan_tier": plan_tier,
        "billing_cycle": billing_cycle,
        "lines": lines,
        "gross_total": gross_total,
        "discount_amount": discount_amount,
        "taxable": tax_is_enabled(),
        "tax_amount": Decimal("0.00"),
        "net_total": net_total,
    }


def _date_value(value):
    if hasattr(value, "year"):
        return value
    parsed = parse_date(str(value or ""))
    if parsed is None:
        raise ValidationError("Enter a valid calendar date.")
    return parsed
