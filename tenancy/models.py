from decimal import Decimal
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone
from django_pgschemas.models import TenantModel
from django_pgschemas.routing.models import DomainModel


class Tenant(TenantModel):
    name = models.CharField(max_length=150)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def save(self, *args, **kwargs):
        if self._state.adding and not settings.TENANCY_ENABLED:
            raise ValidationError(
                "Set TENANCY_ENABLED=true before creating a school tenant."
            )
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Domain(DomainModel):
    is_verified = models.BooleanField(default=False)
    verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._initial_domain = self.__dict__.get("domain")

    class Meta(DomainModel.Meta):
        ordering = ["domain", "folder"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant"],
                condition=models.Q(is_primary=True),
                name="unique_primary_domain_per_tenant",
            ),
        ]

    def clean(self):
        super().clean()
        if self.domain:
            try:
                self.domain = normalize_domain(self.domain)
            except ValidationError as error:
                raise ValidationError({"domain": error.message}) from error
        if self.folder:
            self.folder = self.folder.strip("/").lower()
        if self.is_verified and self.verified_at is None:
            self.verified_at = timezone.now()
        elif not self.is_verified:
            self.verified_at = None

    def save(self, *args, **kwargs):
        if self._state.adding and not settings.TENANCY_ENABLED:
            raise ValidationError(
                "Set TENANCY_ENABLED=true before registering school domains."
            )
        with transaction.atomic():
            if self.is_primary and self.tenant_id:
                Tenant.objects.select_for_update().get(pk=self.tenant_id)
                # Keep demotion atomic with validation and saving the replacement.
                Domain.objects.filter(
                    tenant_id=self.tenant_id,
                    is_primary=True,
                ).exclude(pk=self.pk).update(is_primary=False)
            self.full_clean()
            super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.domain}/{self.folder}" if self.folder else self.domain


def normalize_domain(value: str) -> str:
    domain = value.strip().rstrip(".").lower()
    if not domain or any(character in domain for character in "/:@?#"):
        raise ValidationError("Enter a hostname without a scheme, port, or path.")
    try:
        domain = domain.encode("idna").decode("ascii")
    except UnicodeError as error:
        raise ValidationError("Enter a valid internationalized hostname.") from error
    if len(domain) > 253 or not re.fullmatch(
        r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*"
        r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",
        domain,
    ):
        raise ValidationError("Enter a valid DNS hostname.")
    return domain


class PlanTier(models.TextChoices):
    """
    Available subscription plan tiers for schools on the Eden Platform.

    Each tier defines default quotas and feature entitlements.
    """

    FREE = "free", "Free / Trial"
    STARTER = "starter", "Starter (Essential)"
    GROWTH = "growth", "Growth"
    STANDARD = "standard", "Standard (Recommended)"
    PREMIUM = "premium", "Premium (Advanced)"
    PILOT = "pilot", "Pilot (Atebubu SHS)"
    ENTERPRISE = "enterprise", "Enterprise"


class BillingCycle(models.TextChoices):
    """Supported subscription billing cycles."""

    TERMLY = "termly", "Termly (3 academic terms/year)"
    MONTHLY = "monthly", "Monthly"
    ANNUALLY = "annual", "Annual (all 3 academic terms)"


class TenantSubscription(models.Model):
    """
    Platform-level subscription and billing configuration for a tenant.

    Stores contract terms, plan tier, commercial limits, SMS packaging
    parameters, Render and Neon infrastructure cost-basis, and support tokens.
    Lives in the public PostgreSQL schema.

    Example:
        >>> sub = TenantSubscription.objects.get(tenant__schema_name="atebubu_shs")
        >>> sub.plan_tier
        'pilot'
        >>> sub.pilot_flat_amount
        Decimal('2500.00')
    """

    tenant = models.OneToOneField(
        Tenant,
        on_delete=models.CASCADE,
        related_name="subscription",
        help_text="School tenant to which this subscription applies.",
    )
    plan_tier = models.CharField(
        max_length=20,
        choices=PlanTier.choices,
        default=PlanTier.FREE,
        help_text="Current commercial subscription plan tier.",
    )
    billing_cycle = models.CharField(
        max_length=10,
        choices=BillingCycle.choices,
        default=BillingCycle.TERMLY,
        help_text="Billing frequency (termly, monthly, or annual).",
    )
    months_per_term = models.PositiveSmallIntegerField(
        default=3,
        help_text="Number of months per academic term for billing calculations (default 3).",
    )

    # Termly Billing rates (in GHS)
    base_fee = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Base platform fee for a negotiated or legacy subscription.",
    )
    rate_per_student_month = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Optional monthly per-student rate for Enterprise or legacy agreements.",
    )

    # Pilot agreement override (e.g. Atebubu SHS)
    is_pilot_flat_fee = models.BooleanField(
        default=False,
        help_text="If True, charges pilot_flat_amount per term regardless of student formula.",
    )
    pilot_flat_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("2500.00"),
        help_text="Flat fee per term for pilot agreement (default GH₵2,500 for Atebubu SHS).",
    )

    # Cloud Infrastructure Hosting Cost-basis & Margin model (legacy / reference only)
    include_hosting_fee = models.BooleanField(
        default=False,
        help_text="Deprecated: routine hosting and infrastructure are bundled into subscriptions.",
    )
    infra_cost_basis_monthly = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("150.00"),
        help_text=(
            "Tenant's monthly infrastructure cost basis in GHS. "
            "Platform hosting total is ~GH₵430/mo ($37 USD). For shared multi-tenant, "
            "default is GH₵150.00/mo (or GH₵430.00 for dedicated single-tenant)."
        ),
    )
    infra_margin_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("15.00"),
        help_text="Service markup percentage applied to hosting cost basis (e.g. 15.00 for 15%).",
    )

    # SMS Cost-basis & Margin model (SMSOnlineGH tiered packages)
    sms_cost_basis = models.DecimalField(
        max_digits=6,
        decimal_places=5,
        default=Decimal("0.02620"),
        help_text=(
            "Unit provider cost per SMS (B/Q from SMSOnlineGH package). "
            "Default GH₵0.02620 corresponds to the GH₵500 (19,083 credits) tier."
        ),
    )
    sms_margin_percent = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("15.00"),
        help_text="Service markup percentage applied to SMS cost basis (e.g. 15.00 for 15%).",
    )
    rate_per_sms = models.DecimalField(
        max_digits=6,
        decimal_places=4,
        default=Decimal("0.0301"),
        help_text=(
            "Effective charge per SMS message sent to school. Computed as "
            "sms_cost_basis * (1 + sms_margin_percent / 100), or overridden manually."
        ),
    )
    currency = models.CharField(
        max_length=3,
        default="GHS",
        help_text="ISO 4217 currency code (e.g. GHS, USD, NGN).",
    )

    # Feature entitlements and limit quotas — stored as JSON for dynamic evolution
    features = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Feature flags and limits. Keys: roll_call (bool), exeat_gate (bool), "
            "student_id_cards (bool), sms_dispatch (bool), roster_import (bool), "
            "advanced_reports (bool), priority_support (bool), academic_features (bool), "
            "max_students (int), max_staff (int), max_dormitories (int), max_sms_monthly (int)."
        ),
    )

    subscription_start = models.DateField(null=True, blank=True)
    subscription_end = models.DateField(null=True, blank=True)
    next_renewal_date = models.DateField(null=True, blank=True)
    grace_ends_at = models.DateField(null=True, blank=True)
    lifecycle_status = models.CharField(
        max_length=20,
        default="active",
        choices=[
            ("trial", "Trial"),
            ("pending_activation", "Pending activation"),
            ("active", "Active"),
            ("grace", "Grace period"),
            ("read_only", "Read-only"),
            ("suspended", "Suspended"),
            ("cancelled", "Cancelled"),
            ("expired", "Expired"),
        ],
    )
    extra_student_blocks = models.PositiveSmallIntegerField(
        default=0,
        help_text="Number of additional 100-student capacity blocks purchased.",
    )
    priority_support_enabled = models.BooleanField(
        default=False,
        help_text="Whether recurring Priority Support (GH₵300/term on Starter/Growth/Standard; included on Premium) is active.",
    )
    custom_annual_discount_pct = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("5.00"),
        help_text="Annual discount percentage applied to eligible recurring charges (default 5.00%).",
    )
    enterprise_contract_ref = models.CharField(max_length=100, blank=True, default="")
    custom_base_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    custom_student_capacity = models.PositiveIntegerField(null=True, blank=True)
    custom_staff_capacity = models.PositiveIntegerField(null=True, blank=True)

    # Support access token (bcrypt-hashed, with expiration)
    support_token_hash = models.CharField(
        max_length=128,
        blank=True,
        default="",
        help_text="bcrypt hash of the current temporary support access token.",
    )
    support_token_expires_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Expiration timestamp for the active support access token.",
    )
    support_token_granted_by = models.CharField(
        max_length=150,
        blank=True,
        default="",
        help_text="Operator identifier who granted support access.",
    )

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "tenant subscription"
        verbose_name_plural = "tenant subscriptions"

    def __str__(self):
        return f"{self.tenant.name} ({self.get_plan_tier_display()})"

    @property
    def is_support_token_valid(self) -> bool:
        """
        Check if an active support access token exists and has not expired.

        Returns:
            bool: True if token hash is present and expiration is in the future.
        """
        if not self.support_token_hash:
            return False
        if self.support_token_expires_at is None:
            return False
        return timezone.now() < self.support_token_expires_at

    @property
    def effective_monthly_hosting_charge(self):
        """
        Compute monthly hosting charge with service margin.

        Returns:
            Decimal: infra_cost_basis_monthly * (1 + infra_margin_percent / 100)
        """
        margin_multiplier = 1 + (self.infra_margin_percent / 100)
        return round(self.infra_cost_basis_monthly * margin_multiplier, 2)


class InvoiceStatus(models.TextChoices):
    """Lifecycle states for a tenant invoice."""

    DRAFT = "draft", "Draft"
    ISSUED = "issued", "Issued"
    PAID = "paid", "Paid"
    OVERDUE = "overdue", "Overdue"
    CANCELLED = "cancelled", "Cancelled"


class TenantInvoice(models.Model):
    """
    A generated formal billing invoice for a school tenant.

    Numbers follow the format: INV-{SCHEMA}-{YYYYMM}-{SEQ:03d}
    e.g. INV-ATEBUBU_SHS-202610-001

    Example:
        >>> invoice = TenantInvoice.objects.filter(tenant__schema_name="atebubu_shs").first()
        >>> invoice.total_amount
        Decimal('3120.20')
    """

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="invoices",
        help_text="Tenant school billed by this invoice.",
    )
    invoice_number = models.CharField(
        max_length=50,
        unique=True,
        help_text="Unique auto-generated invoice identifier (INV-SCHEMA-YYYYMM-SEQ).",
    )
    status = models.CharField(
        max_length=20,
        choices=InvoiceStatus.choices,
        default=InvoiceStatus.DRAFT,
        help_text="Current payment and lifecycle state.",
    )

    # Billing period
    billing_period_start = models.DateField(
        help_text="Start date of the invoiced term or period."
    )
    billing_period_end = models.DateField(
        help_text="End date of the invoiced term or period."
    )
    due_date = models.DateField(
        null=True,
        blank=True,
        help_text="Date when the invoice becomes overdue.",
    )

    # Amounts (in tenant subscription currency)
    subtotal = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Subtotal of all line items before tax.",
    )
    tax_amount = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Applicable tax amount (default 0.00).",
    )
    total_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Final payable amount (subtotal + tax_amount).",
    )
    currency = models.CharField(
        max_length=3,
        default="GHS",
        help_text="Currency code.",
    )

    # Historical snapshot of subscription at invoice generation time
    plan_tier_snapshot = models.CharField(
        max_length=20,
        default="free",
        help_text="Snapshot of the tenant's plan tier at invoice generation time.",
    )
    subtotal_before_discount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Gross subtotal before annual or contractual discounts.",
    )
    discount_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Total recurring discount applied to this invoice.",
    )
    taxable_snapshot = models.BooleanField(
        default=False,
        help_text="Whether tax calculation was active when this invoice was generated/issued.",
    )
    tax_breakdown_snapshot = models.JSONField(
        default=list,
        blank=True,
        help_text="Immutable list of tax component dicts recorded when issued.",
    )
    commercial_snapshot = models.JSONField(
        default=dict,
        blank=True,
        help_text="Immutable commercial contract, capacity, entitlement, and rate snapshot.",
    )

    # Payment tracking
    paid_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Timestamp when invoice was marked paid.",
    )
    payment_reference = models.CharField(
        max_length=200,
        blank=True,
        default="",
        help_text="External payment receipt or reference number (e.g. MoMo transaction ID).",
    )
    notes = models.TextField(
        blank=True,
        default="",
        help_text="Additional administrative or payment notes.",
    )

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-billing_period_start", "-created_at"]
        verbose_name = "tenant invoice"
        verbose_name_plural = "tenant invoices"

    def __str__(self):
        return f"{self.invoice_number} ({self.tenant.name}) - {self.get_status_display()}"

    _IMMUTABLE_SNAPSHOT_FIELDS = (
        "subtotal_before_discount",
        "discount_amount",
        "subtotal",
        "tax_amount",
        "total_amount",
        "currency",
        "plan_tier_snapshot",
        "taxable_snapshot",
        "tax_breakdown_snapshot",
        "commercial_snapshot",
    )

    def save(self, *args, **kwargs):
        if not self._state.adding and self.pk:
            orig = (
                TenantInvoice.objects.filter(pk=self.pk)
                .values("status", *self._IMMUTABLE_SNAPSHOT_FIELDS)
                .first()
            )
            if orig and orig["status"] in {
                InvoiceStatus.ISSUED,
                InvoiceStatus.PAID,
                InvoiceStatus.OVERDUE,
            }:
                for field in self._IMMUTABLE_SNAPSHOT_FIELDS:
                    if getattr(self, field) != orig[field]:
                        raise ValidationError(
                            f"Cannot modify '{field}' on an {orig['status']} invoice."
                        )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status in {
            InvoiceStatus.ISSUED,
            InvoiceStatus.PAID,
            InvoiceStatus.OVERDUE,
        }:
            raise ValidationError(
                f"Cannot delete an {self.status} invoice."
            )
        return super().delete(*args, **kwargs)

    @property
    def amount_paid(self):
        verified_statuses = {
            TenantPayment.Status.VERIFIED,
            TenantPayment.Status.REFUNDED,
        }
        return sum(
            (
                -payment.amount if payment.is_refund else payment.amount
                for payment in self.payments.all()
                if payment.status in verified_statuses
            ),
            Decimal("0.00"),
        )

    @property
    def balance_due(self):
        return max(Decimal("0.00"), self.total_amount - self.amount_paid)


class TenantInvoiceLineItem(models.Model):
    """
    An itemized charge line within a tenant invoice.

    Categories:
        - base: Software license or term platform fee
        - students: Per-student term charge
        - infrastructure: Render compute & Neon database hosting
        - sms: SMSOnlineGH notifications dispatch
        - addon: Physical ID printing or custom setup
    """

    invoice = models.ForeignKey(
        TenantInvoice,
        on_delete=models.CASCADE,
        related_name="line_items",
        help_text="Parent invoice.",
    )
    description = models.CharField(
        max_length=255,
        help_text="Human-readable line item description with calculation context.",
    )
    quantity = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("1.00"),
        help_text="Item quantity (e.g. student count, message count, or months).",
    )
    unit_price = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        default=Decimal("0.0000"),
        help_text="Unit price per quantity unit.",
    )
    line_total = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Total for this line item (quantity * unit_price).",
    )
    category = models.CharField(
        max_length=30,
        default="base",
        help_text="Category code (base, addon, capacity, priority_support, annual_discount, sms, whatsapp, professional_service, tax).",
    )
    is_discount_eligible = models.BooleanField(
        default=False,
        help_text="True for recurring annual-discount-eligible charges (base, add-ons, capacity, priority support).",
    )
    is_taxable = models.BooleanField(
        default=True,
        help_text="Whether this line item is subject to tax when TAXABLE=True.",
    )
    tax_rate_snapshot = models.DecimalField(
        max_digits=6,
        decimal_places=3,
        null=True,
        blank=True,
    )
    tax_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["id"]
        verbose_name = "invoice line item"
        verbose_name_plural = "invoice line items"

    def __str__(self):
        return f"{self.description}: {self.line_total}"

    def _assert_invoice_mutable(self):
        if not self.invoice_id:
            return
        parent = (
            TenantInvoice.objects.filter(pk=self.invoice_id)
            .values("status", "commercial_snapshot")
            .first()
        )
        if not parent:
            return
        locked = parent["status"] in {InvoiceStatus.PAID, InvoiceStatus.OVERDUE} or (
            parent["status"] == InvoiceStatus.ISSUED
            and (not self._state.adding or bool(parent["commercial_snapshot"]))
        )
        if locked:
            raise ValidationError(
                f"Cannot modify line items of a {parent['status']} invoice."
            )

    def save(self, *args, **kwargs):
        self._assert_invoice_mutable()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._assert_invoice_mutable()
        return super().delete(*args, **kwargs)


class SubscriptionPackageConfig(models.Model):
    """Editable commercial package catalog seeded with SUKORA agreed pricing."""

    plan_tier = models.CharField(
        max_length=20,
        choices=PlanTier.choices,
        unique=True,
    )
    name = models.CharField(max_length=60)
    base_student_capacity = models.PositiveIntegerField(null=True, blank=True)
    base_staff_capacity = models.PositiveIntegerField(null=True, blank=True)
    monthly_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    termly_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    annual_price = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True
    )
    priority_support_included = models.BooleanField(default=False)
    priority_support_termly_price = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("300.00")
    )
    extra_student_block_size = models.PositiveIntegerField(default=100)
    extra_student_block_termly_price = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("200.00")
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.name} ({self.plan_tier})"


class FeatureGroupDefinition(models.Model):
    """Canonical registry for SUKORA optional feature groups."""

    key = models.SlugField(max_length=50, unique=True)
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True, default="")
    display_order = models.PositiveSmallIntegerField(default=1)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["display_order", "key"]

    def __str__(self):
        return self.name


class FeatureGroupPrice(models.Model):
    """Per-tier pricing or inclusion status for an optional feature group."""

    feature_group = models.ForeignKey(
        FeatureGroupDefinition,
        on_delete=models.CASCADE,
        related_name="tier_prices",
    )
    plan_tier = models.CharField(max_length=20, choices=PlanTier.choices)
    is_included = models.BooleanField(default=False)
    termly_price = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True
    )
    monthly_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Unset until monthly add-on pricing is explicitly approved.",
    )

    class Meta:
        unique_together = [("feature_group", "plan_tier")]
        ordering = ["feature_group__display_order", "plan_tier"]

    def __str__(self):
        return f"{self.feature_group.key} ({self.plan_tier})"


class TenantFeatureEntitlement(models.Model):
    """Auditable school-level entitlement grant separate from local configuration."""

    class Source(models.TextChoices):
        PACKAGE = "package", "Included in package"
        PAID_ADDON = "paid_addon", "Paid optional add-on"
        ADMIN_GRANT = "admin_grant", "Platform admin grant"
        ENTERPRISE = "enterprise", "Enterprise agreement"

    tenant = models.ForeignKey(
        Tenant, on_delete=models.CASCADE, related_name="feature_entitlements"
    )
    feature_group_key = models.SlugField(max_length=50, db_index=True)
    source = models.CharField(
        max_length=20, choices=Source.choices, default=Source.PAID_ADDON
    )
    is_active = models.BooleanField(default=True, db_index=True)
    starts_at = models.DateField(null=True, blank=True)
    expires_at = models.DateField(null=True, blank=True)
    termly_price_override = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True
    )
    granted_by = models.CharField(max_length=150, default="system")
    grant_reason = models.CharField(max_length=255, blank=True, default="")
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["tenant", "feature_group_key"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "feature_group_key"],
                condition=models.Q(is_active=True, revoked_at__isnull=True),
                name="unique_active_tenant_feature_entitlement",
            )
        ]


class TenantCapacityException(models.Model):
    """Documented platform-admin override granting temporary extra student/staff places."""

    class Dimension(models.TextChoices):
        STUDENTS = "students", "Active students"
        STAFF = "staff", "Active staff login accounts"

    tenant = models.ForeignKey(
        Tenant, on_delete=models.CASCADE, related_name="capacity_exceptions"
    )
    dimension = models.CharField(max_length=20, choices=Dimension.choices)
    extra_allowance = models.PositiveIntegerField()
    starts_at = models.DateField(default=timezone.localdate)
    ends_at = models.DateField()
    reason = models.TextField()
    approved_by = models.CharField(max_length=150, default="cli")
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-starts_at", "-id"]
        indexes = [
            models.Index(fields=["tenant", "dimension", "ends_at"]),
        ]

    def is_currently_active(self, as_of=None) -> bool:
        today = as_of or timezone.localdate()
        return self.revoked_at is None and self.starts_at <= today <= self.ends_at


class CapacityWarningLog(models.Model):
    """Deduplication log ensuring 80/90/100% warnings fire once per period."""

    tenant = models.ForeignKey(
        Tenant, on_delete=models.CASCADE, related_name="capacity_warnings"
    )
    dimension = models.CharField(max_length=20)
    threshold_pct = models.PositiveSmallIntegerField()
    subscription_period_key = models.CharField(max_length=50)
    current_count = models.PositiveIntegerField()
    limit_count = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [
            ("tenant", "dimension", "threshold_pct", "subscription_period_key")
        ]
        ordering = ["-created_at"]


class SMSPlatformPricing(models.Model):
    """Configurable platform SMS provider cost basis and school selling price per segment."""

    provider_name = models.CharField(max_length=50, default="smsonlinegh")
    provider_unit_cost = models.DecimalField(
        max_digits=10, decimal_places=5, default=Decimal("0.03080")
    )
    markup_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("30.00")
    )
    selling_price_per_segment = models.DecimalField(
        max_digits=10, decimal_places=4, default=Decimal("0.0400")
    )
    charge_on_provider_billed_failure = models.BooleanField(
        default=False,
        help_text="If True, keep school debit when provider bills SUKORA despite carrier delivery failure.",
    )
    effective_from = models.DateTimeField(default=timezone.now)
    is_active = models.BooleanField(default=True, db_index=True)
    updated_by = models.CharField(max_length=150, default="system")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-effective_from", "-id"]

    @classmethod
    def get_active(cls):
        active = cls.objects.filter(is_active=True).order_by("-effective_from", "-id").first()
        if active is not None:
            return active
        return cls(
            provider_name="smsonlinegh",
            provider_unit_cost=Decimal("0.03080"),
            markup_percent=Decimal("30.00"),
            selling_price_per_segment=Decimal("0.0400"),
        )


class WhatsAppPlatformConfig(models.Model):
    """Configurable platform-level WhatsApp markup, category rates & billing cycle settings."""

    provider_name = models.CharField(max_length=50, default="meta_cloud_api")
    markup_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("30.00")
    )
    billing_currency = models.CharField(max_length=3, default="GHS")
    billing_cadence = models.CharField(
        max_length=20,
        default="monthly",
        choices=[("monthly", "Monthly"), ("termly", "Termly")],
    )
    provider_rate_currency = models.CharField(max_length=3, default="USD")
    marketing_rate = models.DecimalField(
        max_digits=12, decimal_places=6, default=Decimal("0.000000")
    )
    utility_rate = models.DecimalField(
        max_digits=12, decimal_places=6, default=Decimal("0.000000")
    )
    authentication_rate = models.DecimalField(
        max_digits=12, decimal_places=6, default=Decimal("0.000000")
    )
    service_rate = models.DecimalField(
        max_digits=12, decimal_places=6, default=Decimal("0.000000")
    )
    is_active = models.BooleanField(default=True, db_index=True)
    updated_by = models.CharField(max_length=150, default="system")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def rate_for_category(self, category: str) -> Decimal:
        mapping = {
            "marketing": self.marketing_rate,
            "utility": self.utility_rate,
            "authentication": self.authentication_rate,
            "service": self.service_rate,
        }
        return mapping.get((category or "service").lower(), Decimal("0.000000"))

    @classmethod
    def get_active(cls):
        active = cls.objects.filter(is_active=True).order_by("-id").first()
        if active is not None:
            return active
        return cls(
            provider_name="meta_cloud_api",
            markup_percent=Decimal("30.00"),
            billing_currency="GHS",
            billing_cadence="monthly",
            provider_rate_currency="USD",
        )


class ProfessionalServiceItem(models.Model):
    """Billable one-off professional services (excluded from 5% annual discount)."""

    class ServiceType(models.TextChoices):
        ADDITIONAL_MIGRATION = "additional_migration", "Additional data migration"
        REMOTE_TRAINING = "remote_training", "Additional remote staff training"
        ONSITE_TRAINING = "onsite_training", "On-site staff training"
        CUSTOM_DEVELOPMENT = "custom_development", "Custom development"

    class Status(models.TextChoices):
        QUOTED = "quoted", "Quoted"
        APPROVED = "approved", "Approved for billing"
        INVOICED = "invoiced", "Invoiced"
        CANCELLED = "cancelled", "Cancelled"

    tenant = models.ForeignKey(
        Tenant, on_delete=models.CASCADE, related_name="professional_services"
    )
    service_type = models.CharField(max_length=30, choices=ServiceType.choices)
    description = models.CharField(max_length=255)
    quantity = models.DecimalField(max_digits=8, decimal_places=2, default=Decimal("1.00"))
    unit_price = models.DecimalField(max_digits=12, decimal_places=2)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2)
    quote_reference = models.CharField(max_length=100, blank=True, default="")
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.APPROVED
    )
    invoice = models.ForeignKey(
        TenantInvoice,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="professional_services",
    )
    notes = models.TextField(blank=True, default="")
    created_by = models.CharField(max_length=150, default="cli")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def clean(self):
        super().clean()
        if self.quantity is not None and self.quantity <= 0:
            raise ValidationError({"quantity": "Quantity must be greater than zero."})
        if self.unit_price is not None and self.unit_price < 0:
            raise ValidationError({"unit_price": "Unit price cannot be negative."})
        if (
            self.service_type == self.ServiceType.ADDITIONAL_MIGRATION
            and self.unit_price is not None
            and self.unit_price < Decimal("300.00")
        ):
            raise ValidationError(
                {"unit_price": "Additional data migration starts from GH₵300.00."}
            )
        if self.quantity is not None and self.unit_price is not None:
            self.total_amount = (self.quantity * self.unit_price).quantize(Decimal("0.01"))


class TaxConfiguration(models.Model):
    """Master switch for tax calculation; mandatory initial state is is_taxable=False."""

    is_taxable = models.BooleanField(default=False)
    effective_from = models.DateTimeField(default=timezone.now)
    updated_by = models.CharField(max_length=150, default="system")
    notes = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]

    @classmethod
    def get_current(cls):
        obj = cls.objects.order_by("-id").first()
        if obj is not None:
            return obj
        return cls(is_taxable=False)


class TaxComponent(models.Model):
    """Configurable tax components (e.g., NHIL 2.5%, GETFund 2.5%, VAT 15%) pending GRA confirmation."""

    class CalculationMode(models.TextChoices):
        EXCLUSIVE_SUBTOTAL = "exclusive_on_subtotal", "Exclusive % of taxable subtotal"
        CASCADING_VAT_BASE = "cascading_vat_base", "Cascading VAT on (subtotal + prior levies)"

    code = models.CharField(max_length=30, unique=True)
    name = models.CharField(max_length=100)
    rate_percent = models.DecimalField(max_digits=6, decimal_places=3)
    calculation_mode = models.CharField(
        max_length=30,
        choices=CalculationMode.choices,
        default=CalculationMode.EXCLUSIVE_SUBTOTAL,
    )
    applies_to_categories = models.JSONField(default=list, blank=True)
    display_order = models.PositiveSmallIntegerField(default=1)
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["display_order", "code"]


class TenantPayment(models.Model):
    class Method(models.TextChoices):
        MANUAL = "manual", "Manual reference"
        MOBILE_MONEY = "mobile_money", "Mobile Money (MoMo)"
        BANK_TRANSFER = "bank_transfer", "Bank transfer"
        CASH = "cash", "Cash"
        CHEQUE = "cheque", "Cheque"
        PAYSTACK = "paystack", "Paystack"
        HUBTEL = "hubtel", "Hubtel"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending verification"
        VERIFIED = "verified", "Verified"
        REVERSED = "reversed", "Reversed"
        REFUNDED = "refunded", "Refunded"

    tenant = models.ForeignKey(
        Tenant, on_delete=models.CASCADE, related_name="payments"
    )
    invoice = models.ForeignKey(
        TenantInvoice,
        on_delete=models.PROTECT,
        related_name="payments",
        null=True,
        blank=True,
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="GHS")
    method = models.CharField(
        max_length=20, choices=Method.choices, default=Method.MANUAL
    )
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.VERIFIED
    )
    reference = models.CharField(max_length=200, db_index=True)
    is_refund = models.BooleanField(default=False)
    verified_by = models.CharField(max_length=150, blank=True, default="")
    verified_at = models.DateTimeField(null=True, blank=True)
    recorded_by = models.CharField(max_length=150, default="cli")
    notes = models.TextField(blank=True, default="")
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-recorded_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["method", "reference"],
                name="unique_tenant_payment_method_reference",
            )
        ]


class TenantSMSWallet(models.Model):
    tenant = models.OneToOneField(
        Tenant, on_delete=models.CASCADE, related_name="sms_wallet"
    )
    balance_segments = models.PositiveBigIntegerField(default=0)
    balance_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Available prepaid SMS credit balance in GHS (never negative).",
    )
    currency = models.CharField(max_length=3, default="GHS")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(balance_amount__gte=Decimal("0.00")),
                name="sms_wallet_non_negative_amount",
            )
        ]


class SMSTransaction(models.Model):
    class TransactionType(models.TextChoices):
        TOPUP = "topup", "Top up"
        RESERVE = "reserve", "Dispatch reserve"
        FINALIZE = "finalize", "Dispatch finalize"
        DEBIT = "debit", "Debit"
        REVERSAL = "reversal", "Pre-send reversal"
        REFUND = "refund", "Refund"
        ADJUSTMENT = "adjustment", "Manual adjustment"
        EXPIRY = "expiry", "Expiry"

    class Status(models.TextChoices):
        RESERVED = "reserved", "Reserved"
        POSTED = "posted", "Posted"
        REVERSED = "reversed", "Reversed"
        FAILED = "failed", "Failed"

    tenant = models.ForeignKey(
        Tenant, on_delete=models.CASCADE, related_name="sms_transactions"
    )
    tx_type = models.CharField(max_length=20, choices=TransactionType.choices)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.POSTED
    )
    segments = models.IntegerField()
    balance_after = models.PositiveBigIntegerField()
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    balance_amount_before = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00")
    )
    balance_amount_after = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00")
    )
    recipient_count = models.PositiveIntegerField(default=0)
    segments_per_recipient = models.PositiveSmallIntegerField(default=0)
    encoding = models.CharField(max_length=10, blank=True, default="")
    message_length = models.PositiveIntegerField(default=0)
    unit_price_charged = models.DecimalField(
        max_digits=10, decimal_places=4, default=Decimal("0.0000")
    )
    provider_unit_cost = models.DecimalField(
        max_digits=10, decimal_places=5, default=Decimal("0.00000")
    )
    total_provider_cost = models.DecimalField(
        max_digits=12, decimal_places=4, default=Decimal("0.0000")
    )
    idempotency_key = models.CharField(max_length=200, unique=True)
    provider_reference = models.CharField(max_length=200, blank=True, default="")
    delivery_ids = models.JSONField(default=list, blank=True)
    related_transaction = models.ForeignKey(
        "self",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="reversals",
    )
    notes = models.TextField(blank=True, default="")
    created_by = models.CharField(max_length=150, default="cli")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class FXRateRecord(models.Model):
    currency = models.CharField(max_length=3, default="USD")
    ghs_per_unit = models.DecimalField(max_digits=12, decimal_places=6)
    effective_at = models.DateTimeField(db_index=True)
    source = models.CharField(max_length=100, default="Bank of Ghana")
    recorded_by = models.CharField(max_length=150, default="cli")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-effective_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["currency", "effective_at"],
                name="unique_fx_currency_effective_at",
            )
        ]


class WhatsAppUsageCharge(models.Model):
    tenant = models.ForeignKey(
        Tenant, on_delete=models.CASCADE, related_name="whatsapp_usage"
    )
    meta_message_id = models.CharField(max_length=200, db_index=True)
    waba_id = models.CharField(max_length=100, blank=True, default="")
    phone_number_id = models.CharField(max_length=100, blank=True, default="")
    category = models.CharField(max_length=30)
    conversation_type = models.CharField(max_length=30, blank=True, default="")
    billable = models.BooleanField(default=True)
    provider_currency = models.CharField(max_length=3, default="USD")
    provider_cost_foreign = models.DecimalField(
        max_digits=12, decimal_places=6, null=True, blank=True
    )
    meta_cost_usd = models.DecimalField(max_digits=12, decimal_places=6)
    fx_rate = models.DecimalField(max_digits=12, decimal_places=6)
    markup_percent_used = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("30.00")
    )
    ghs_charge = models.DecimalField(max_digits=12, decimal_places=2)
    delivery_status = models.CharField(max_length=30, blank=True, default="")
    status = models.CharField(
        max_length=20,
        default="pending",
        choices=[
            ("pending", "Pending billing"),
            ("pending_pricing", "Pending Meta pricing"),
            ("invoiced", "Invoiced"),
            ("non_billable", "Non-billable"),
            ("failed", "Failed"),
        ],
    )
    invoice_line = models.ForeignKey(
        TenantInvoiceLineItem,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="whatsapp_charges",
    )
    raw_pricing_payload = models.JSONField(default=dict, blank=True)
    occurred_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-occurred_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "meta_message_id"],
                name="unique_whatsapp_tenant_meta_message",
            )
        ]


class PlatformAuditLog(models.Model):
    """
    Immutable audit log for all platform-level CLI operations.

    Tracks schema creation, domain verification, status toggling, backups,
    quota modifications, billing events, and support access grants.
    """

    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    action = models.CharField(
        max_length=50,
        db_index=True,
        help_text=(
            "Action identifier: tenant_provision, tenant_activate, "
            "tenant_deactivate, tenant_backup, tenant_usage, invoice_generate, "
            "invoice_mark_paid, feature_toggle, feature_set_limit, "
            "support_token_generate, support_token_revoke, subscription_update."
        ),
    )
    tenant_schema = models.CharField(
        max_length=63,
        db_index=True,
        help_text="Schema name of the affected school tenant (or 'all').",
    )
    detail = models.TextField(
        help_text="Human-readable explanation of what changed.",
    )
    operator = models.CharField(
        max_length=150,
        default="cli",
        help_text="Identifier of the operator or script that executed the action.",
    )
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Machine-readable parameters and change details.",
    )

    class Meta:
        ordering = ["-timestamp", "-id"]
        verbose_name = "platform audit log"
        verbose_name_plural = "platform audit logs"
        default_permissions = ("add", "view")

    def __str__(self):
        return f"[{self.timestamp:%Y-%m-%d %H:%M}] {self.action} on {self.tenant_schema} by {self.operator}"


class SupportTicket(models.Model):
    class Category(models.TextChoices):
        TECHNICAL = "technical", "Technical"
        BILLING = "billing", "Billing"
        ONBOARDING = "onboarding", "Onboarding"
        DATA = "data", "Data"
        ACCOUNT = "account", "Account"
        OTHER = "other", "Other"

    class Priority(models.TextChoices):
        LOW = "low", "Low"
        NORMAL = "normal", "Normal"
        HIGH = "high", "High"
        URGENT = "urgent", "Urgent"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        IN_PROGRESS = "in_progress", "In progress"
        WAITING = "waiting", "Waiting"
        RESOLVED = "resolved", "Resolved"
        CLOSED = "closed", "Closed"

    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.CASCADE,
        related_name="support_tickets",
    )
    subject = models.CharField(max_length=200)
    category = models.CharField(
        max_length=20,
        choices=Category.choices,
        default=Category.TECHNICAL,
    )
    priority = models.CharField(
        max_length=20,
        choices=Priority.choices,
        default=Priority.NORMAL,
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.OPEN,
        db_index=True,
    )
    requester_name = models.CharField(max_length=150)
    requester_email = models.EmailField(blank=True)
    requester_phone = models.CharField(max_length=30, blank=True)
    requester_username = models.CharField(max_length=150, blank=True, db_index=True)
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="assigned_support_tickets",
    )
    first_response_at = models.DateTimeField(null=True, blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.subject} ({self.get_status_display()})"


class SupportTicketMessage(models.Model):
    ticket = models.ForeignKey(
        SupportTicket,
        on_delete=models.CASCADE,
        related_name="messages",
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="support_ticket_messages",
    )
    author_username = models.CharField(max_length=150, blank=True)
    body = models.TextField()
    is_internal = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at", "id"]


class HelpArticle(models.Model):
    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True)
    category = models.CharField(max_length=50)
    summary = models.CharField(max_length=300)
    body = models.TextField()
    is_published = models.BooleanField(default=False)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="help_articles",
    )
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["category", "title"]

    def __str__(self):
        return self.title


class PlatformJobStatus(models.TextChoices):
    QUEUED = "queued", "Queued"
    RUNNING = "running", "Running"
    SUCCEEDED = "succeeded", "Succeeded"
    FAILED = "failed", "Failed"
    CANCELLED = "cancelled", "Cancelled"


class PlatformJob(models.Model):
    kind = models.CharField(max_length=64, db_index=True)
    tenant_schema = models.CharField(max_length=63, blank=True, default="")
    payload = models.JSONField(default=dict, blank=True)
    status = models.CharField(
        max_length=20,
        choices=PlatformJobStatus.choices,
        default=PlatformJobStatus.QUEUED,
        db_index=True,
    )
    progress = models.PositiveSmallIntegerField(default=0)
    log = models.TextField(blank=True, default="")
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    operator = models.CharField(max_length=150, default="cli")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.kind}:{self.status}"


class OnboardingStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    READY = "ready", "Ready"
    PROVISIONING = "provisioning", "Provisioning"
    IN_PROGRESS = "in_progress", "In progress"
    COMPLETED = "completed", "Completed"
    CANCELLED = "cancelled", "Cancelled"


class OnboardingSession(models.Model):
    lead = models.ForeignKey(
        "website.DemoRequest",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="onboarding_sessions",
    )
    tenant = models.ForeignKey(
        Tenant,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="onboarding_sessions",
    )
    step_data = models.JSONField(default=dict, blank=True)
    current_step = models.PositiveSmallIntegerField(default=1)
    completed_step = models.PositiveSmallIntegerField(default=0)
    status = models.CharField(
        max_length=20,
        choices=OnboardingStatus.choices,
        default=OnboardingStatus.DRAFT,
        db_index=True,
    )
    operator = models.CharField(max_length=150, default="cli")
    job = models.ForeignKey(
        PlatformJob,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="onboarding_sessions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-id"]

    def __str__(self):
        name = (self.step_data or {}).get("school_name") or "New school"
        return f"{name} ({self.get_status_display()})"


class PlatformAPIToken(models.Model):
    """Hashed bearer credentials for platform-console API operators."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="platform_api_tokens",
    )
    token_hash = models.CharField(max_length=64, unique=True)
    token_prefix = models.CharField(max_length=12, db_index=True)
    name = models.CharField(max_length=100, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    last_used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    @staticmethod
    def hash_token(raw_token):
        import hashlib

        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    @classmethod
    def issue(cls, user, *, name="", lifetime_days=30):
        import secrets
        from datetime import timedelta

        from django.utils import timezone

        raw_token = f"pat_{secrets.token_urlsafe(32)}"
        token = cls.objects.create(
            user=user,
            token_hash=cls.hash_token(raw_token),
            token_prefix=raw_token[:12],
            name=(name or "")[:100],
            expires_at=timezone.now() + timedelta(days=lifetime_days),
        )
        return token, raw_token

    @classmethod
    def resolve(cls, raw_token):
        if not raw_token:
            return None
        from django.utils import timezone

        return (
            cls.objects.select_related("user")
            .filter(
                token_hash=cls.hash_token(raw_token),
                revoked_at__isnull=True,
                expires_at__gt=timezone.now(),
                user__is_active=True,
            )
            .first()
        )
