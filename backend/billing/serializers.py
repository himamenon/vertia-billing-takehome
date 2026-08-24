from rest_framework import serializers

from .models import Credit, Customer, Invoice, InvoiceLineItem, UsageEvent


class EventItemSerializer(serializers.Serializer):
    """One event within a POST /v1/events batch.

    Deliberately does NOT accept customer_id from the payload — customer identity
    comes only from the authenticated API key (request.customer), never from
    client-supplied data. Accepting a client-supplied tenant ID here would let a
    malicious customer attribute usage to someone else's account.
    """

    request_id = serializers.CharField(max_length=128)
    api_key_id = serializers.IntegerField()
    endpoint = serializers.CharField(max_length=255)
    units = serializers.IntegerField(min_value=1)
    occurred_at = serializers.DateTimeField()


class EventBatchSerializer(serializers.Serializer):
    events = EventItemSerializer(many=True, allow_empty=False, max_length=500)


class UsageEventSerializer(serializers.ModelSerializer):
    api_key_prefix = serializers.CharField(source="api_key.key_prefix", read_only=True)

    class Meta:
        model = UsageEvent
        fields = ["id", "request_id", "api_key_prefix", "endpoint", "units", "occurred_at", "received_at"]


class InvoiceLineItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = InvoiceLineItem
        fields = [
            "id", "tier_label", "units", "rate_micros", "amount_cents",
            "original_amount_cents", "override_reason", "overridden_at",
        ]


class InvoiceListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Invoice
        fields = ["id", "period_start", "period_end", "status", "total_amount_cents", "issued_at", "paid_at"]


class InvoiceDetailSerializer(serializers.ModelSerializer):
    line_items = InvoiceLineItemSerializer(many=True, read_only=True)

    class Meta:
        model = Invoice
        fields = [
            "id", "period_start", "period_end", "status", "total_amount_cents",
            "issued_at", "paid_at", "line_items",
        ]


# --- Ops-facing ---

class CustomerListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Customer
        fields = ["id", "name", "email", "is_active", "created_at"]


class CustomerDetailSerializer(serializers.ModelSerializer):
    # InvoiceDetailSerializer (with nested line_items), not the lighter list
    # serializer used on /v1/invoices — ops needs to see line item IDs to know
    # what to target with PATCH .../line-items/{id}.
    invoices = InvoiceDetailSerializer(many=True, read_only=True)
    anomaly = serializers.SerializerMethodField()

    class Meta:
        model = Customer
        fields = ["id", "name", "email", "is_active", "created_at", "invoices", "anomaly"]

    def get_anomaly(self, customer):
        # Imported lazily to avoid a circular import (anomaly.py doesn't need
        # serializers, but keeping the import local here keeps this module's
        # import graph obvious at a glance).
        from .anomaly import check_usage_anomaly

        return check_usage_anomaly(customer)


class CreditIssueSerializer(serializers.Serializer):
    """Input for POST /ops/customers/{id}/credits.

    idempotency_key is REQUIRED, not generated server-side: the ops UI generates
    one token when the "Issue Credit" button is first rendered/clicked and resends
    the same token on any retry (including an accidental double-click), so the
    unique constraint on Credit.idempotency_key is what actually prevents a
    double-credit — see CreditIssueView for the request flow.
    """

    amount_cents = serializers.IntegerField(min_value=1)
    reason = serializers.CharField(max_length=2000)
    idempotency_key = serializers.CharField(max_length=128)
    invoice_id = serializers.IntegerField(required=False, allow_null=True)


class CreditSerializer(serializers.ModelSerializer):
    class Meta:
        model = Credit
        fields = ["id", "customer_id", "invoice_id", "amount_cents", "reason", "idempotency_key", "created_at"]


class LineItemOverrideSerializer(serializers.Serializer):
    """Input for PATCH /ops/invoices/{id}/line-items/{id}."""

    amount_cents = serializers.IntegerField(min_value=0)
    reason = serializers.CharField(max_length=2000)
