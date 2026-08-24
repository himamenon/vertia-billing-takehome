"""
Core domain models.

Design notes (see DESIGN.md for full reasoning):
- All money is stored as integer minor units (cents). Never float/Decimal-as-string in transit.
- UsageEvent.request_id is the idempotency key for ingestion.
- UsageWindow is customer x hour grain (per the brief) and is *recomputed*, not incremented,
  from UsageEvent, which is what makes the aggregator safe to run twice.
- Invoice line items are generated from CLOSED windows only. Events that land in a window
  after it's been consumed into an invoice become UsageAdjustment rows for the next cycle
  rather than mutating history in place.
- AuditLog rows are append-only: the model layer blocks UPDATE/DELETE (see save()/delete()).
"""
import uuid

from django.conf import settings
from django.db import models


class Customer(models.Model):
    id = models.BigAutoField(primary_key=True)
    name = models.CharField(max_length=255)
    email = models.EmailField()
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} ({self.id})"


class PricePlan(models.Model):
    """A named tiered price plan. Tiers are stored as an ordered JSON list so we don't
    need a join to price a line item, and plans are immutable once referenced by an
    invoice (see Invoice.price_plan_snapshot)."""

    id = models.BigAutoField(primary_key=True)
    name = models.CharField(max_length=100, unique=True)
    # Ordered list of {"upto": int|null, "rate_micros": int}. rate_micros is the
    # price per unit in micro-cents (1,000,000 micro-cents = $0.01), chosen so
    # very cheap per-unit rates ($0.0005/unit = 50,000 micro-cents) are exact
    # integers instead of a float that can't represent them precisely.
    tiers = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class CustomerPricePlan(models.Model):
    """Which plan a customer is on, with an effective date so plan changes don't
    retroactively reprice already-issued invoices."""

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="plan_history")
    price_plan = models.ForeignKey(PricePlan, on_delete=models.PROTECT)
    effective_from = models.DateTimeField()

    class Meta:
        indexes = [models.Index(fields=["customer", "-effective_from"])]


class ApiKey(models.Model):
    """API keys are stored as a salted hash only. The plaintext key is shown exactly
    once, at creation, in the API response, and never persisted or logged."""

    id = models.BigAutoField(primary_key=True)
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="api_keys")
    key_prefix = models.CharField(max_length=12, db_index=True)  # e.g. "vk_live_ab3f" — safe to display
    key_hash = models.CharField(max_length=128, unique=True)  # sha256 hex digest of full key
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["key_prefix"])]


class UsageEvent(models.Model):
    """Raw, immutable ingestion record. request_id is the idempotency boundary:
    a unique constraint (not just an index) means concurrent duplicate deliveries
    are rejected by Postgres itself, not by a race-prone read-then-write check."""

    id = models.BigAutoField(primary_key=True)
    request_id = models.CharField(max_length=128, unique=True)
    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="usage_events")
    api_key = models.ForeignKey(ApiKey, on_delete=models.PROTECT, related_name="usage_events")
    endpoint = models.CharField(max_length=255)
    units = models.PositiveIntegerField()
    occurred_at = models.DateTimeField()  # when the product says the call happened
    received_at = models.DateTimeField(auto_now_add=True)  # when we ingested it

    class Meta:
        indexes = [
            # Primary aggregation query: "give me this customer's events in [hour, hour+1)"
            models.Index(fields=["customer", "occurred_at"]),
            # /v1/usage filters by api_key + date range
            models.Index(fields=["api_key", "occurred_at"]),
        ]


class UsageWindow(models.Model):
    """One row per customer x hour. Recomputed (not incremented) by the aggregator,
    which is what makes re-running it idempotent. status tracks whether it's still
    accepting recomputation or has been locked in by invoicing."""

    OPEN, CLOSED, INVOICED = "open", "closed", "invoiced"
    STATUS_CHOICES = [(OPEN, "open"), (CLOSED, "closed"), (INVOICED, "invoiced")]

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="usage_windows")
    hour_start = models.DateTimeField()  # truncated to the hour, UTC
    total_units = models.BigIntegerField(default=0)
    event_count = models.IntegerField(default=0)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=OPEN)
    computed_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["customer", "hour_start"], name="uniq_customer_hour")
        ]
        indexes = [models.Index(fields=["customer", "hour_start"])]


class UsageAdjustment(models.Model):
    """Events that arrive after their window has been INVOICED land here instead of
    mutating a locked window. Swept into the *next* invoice's line items rather than
    corrected in place — see DESIGN.md section 3 on reconciliation."""

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="usage_adjustments")
    usage_event = models.OneToOneField(UsageEvent, on_delete=models.CASCADE)
    original_hour_start = models.DateTimeField()
    units = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    applied_to_invoice = models.ForeignKey(
        "Invoice", null=True, blank=True, on_delete=models.SET_NULL, related_name="adjustments"
    )


class Invoice(models.Model):
    DRAFT, ISSUED, PAID, VOID = "draft", "issued", "paid", "void"
    STATUS_CHOICES = [(DRAFT, "draft"), (ISSUED, "issued"), (PAID, "paid"), (VOID, "void")]

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="invoices")
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=DRAFT)
    price_plan_snapshot = models.JSONField()  # copy of tiers at issue time — invoices never reprice retroactively
    total_amount_cents = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    issued_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            # One invoice per customer per billing period — the generator job upserts against this.
            models.UniqueConstraint(fields=["customer", "period_start"], name="uniq_customer_period")
        ]
        indexes = [models.Index(fields=["customer", "-period_start"])]


class InvoiceLineItem(models.Model):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name="line_items")
    tier_label = models.CharField(max_length=100)  # e.g. "0-10,000 units (free)"
    units = models.BigIntegerField()
    rate_micros = models.BigIntegerField()  # micro-cents per unit at time of generation
    amount_cents = models.BigIntegerField()

    # Override trail — the row is never deleted; overrides replace the *effective* amount
    # but the original computed values stay visible for audit.
    original_amount_cents = models.BigIntegerField(null=True, blank=True)
    overridden_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="overridden_line_items",
    )
    override_reason = models.TextField(null=True, blank=True)
    overridden_at = models.DateTimeField(null=True, blank=True)


class Credit(models.Model):
    """A credit issuance. idempotency_key is client-supplied (from the ops UI, a
    generated-once token) so a double-click on 'Issue Credit' cannot double-credit —
    unique constraint does the enforcement, not app-level checking-then-writing."""

    customer = models.ForeignKey(Customer, on_delete=models.PROTECT, related_name="credits")
    invoice = models.ForeignKey(Invoice, null=True, blank=True, on_delete=models.SET_NULL, related_name="credits")
    amount_cents = models.BigIntegerField()
    reason = models.TextField()
    idempotency_key = models.CharField(max_length=128, unique=True)
    issued_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)


class WebhookDelivery(models.Model):
    """Dedup ledger for inbound payment-processor webhooks. provider_event_id is
    whatever the processor calls its delivery/event ID; unique constraint makes
    'same delivery received twice' a no-op at the DB level."""

    provider_event_id = models.CharField(max_length=255, unique=True)
    event_type = models.CharField(max_length=100)
    payload = models.JSONField()
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)


class AuditLog(models.Model):
    """Append-only. save() refuses to update an existing row; delete() always raises.
    Nothing in application code has a path to mutate or remove an audit entry."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="audit_entries")
    action = models.CharField(max_length=100)  # e.g. "credit.issue", "line_item.override"
    target_type = models.CharField(max_length=100)
    target_id = models.CharField(max_length=100)
    before = models.JSONField(null=True, blank=True)
    after = models.JSONField(null=True, blank=True)
    reason = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [models.Index(fields=["target_type", "target_id"])]

    def save(self, *args, **kwargs):
        if self.pk and AuditLog.objects.filter(pk=self.pk).exists():
            raise ValueError("AuditLog rows are append-only and cannot be updated.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("AuditLog rows cannot be deleted.")


class AggregationJobRun(models.Model):
    """Advisory lock row for the scheduled aggregation jobs. A job acquires this with
    SELECT ... FOR UPDATE SKIP LOCKED before running; if a second instance fires
    concurrently (e.g. overlapping cron due to a slow run), it finds the row locked
    and exits immediately instead of double-processing."""

    job_name = models.CharField(max_length=100, unique=True)
    last_run_at = models.DateTimeField(null=True, blank=True)
    last_success_at = models.DateTimeField(null=True, blank=True)
    is_running = models.BooleanField(default=False)
