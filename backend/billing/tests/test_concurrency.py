"""
Uses TransactionTestCase (not TestCase) because these tests need real, separate
database connections per thread to exercise actual Postgres-level locking /
unique-constraint behavior — TestCase wraps each test in a single outer
transaction shared across the test, which would hide the race we're trying to
prove is handled.

Note: on SQLite, unique constraints are still enforced but true row-level
locking (select_for_update) is a no-op. Run against Postgres (docker compose
provides it) for the real guarantee to be exercised.
"""
import threading

from django.db import connection
from django.contrib.auth import get_user_model
from django.test import TransactionTestCase
from rest_framework.test import APIClient

from billing.models import (
    AuditLog,
    Credit,
    Customer,
    CustomerPricePlan,
    Invoice,
    InvoiceLineItem,
    PricePlan,
)


class ConcurrentCreditIssuanceTests(TransactionTestCase):
    def setUp(self):
        self.plan = PricePlan.objects.create(
            name="standard",
            tiers=[{"upto": 10_000, "rate_micros": 0}, {"upto": None, "rate_micros": 100_000}],
        )
        self.customer = Customer.objects.create(name="Racer", email="racer@example.com")
        CustomerPricePlan.objects.create(
            customer=self.customer, price_plan=self.plan, effective_from="2020-01-01T00:00:00Z"
        )
        User = get_user_model()
        self.ops_user = User.objects.create_user(username="ops_racer", password="pw", is_staff=True)
        from rest_framework.authtoken.models import Token

        self.token = Token.objects.create(user=self.ops_user).key

    def test_two_concurrent_requests_same_idempotency_key_yield_one_credit(self):
        results = []
        
        def issue_credit():
            try:
                client = APIClient()
                client.credentials(HTTP_AUTHORIZATION=f"Token {self.token}")
                response = client.post(
                    f"/ops/customers/{self.customer.id}/credits",
                    {"amount_cents": 750, "reason": "concurrent double-click test", "idempotency_key": "race-key-1"},
                    format="json",
                )
                results.append(response.status_code)
            finally:
                connection.close()

        threads = [threading.Thread(target=issue_credit) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # Exactly one credit row must exist regardless of how the two requests
        # interleaved (one 201 + one 200, or both racing to insert with one
        # hitting IntegrityError — either way, one row survives).
        self.assertEqual(Credit.objects.filter(idempotency_key="race-key-1").count(), 1)
        self.assertIn(201, results)  # at least one of them actually created it


class LineItemOverrideAuditTrailTests(TransactionTestCase):
    def setUp(self):
        self.plan = PricePlan.objects.create(name="standard", tiers=[{"upto": None, "rate_micros": 100_000}])
        self.customer = Customer.objects.create(name="Override Co", email="override@example.com")
        CustomerPricePlan.objects.create(
            customer=self.customer, price_plan=self.plan, effective_from="2020-01-01T00:00:00Z"
        )
        self.invoice = Invoice.objects.create(
            customer=self.customer,
            period_start="2026-06-01T00:00:00Z",
            period_end="2026-07-01T00:00:00Z",
            price_plan_snapshot=self.plan.tiers,
            total_amount_cents=1000,
        )
        self.line_item = InvoiceLineItem.objects.create(
            invoice=self.invoice, tier_label="0+ units", units=10_000, rate_micros=100_000, amount_cents=1000
        )
        User = get_user_model()
        self.ops_user = User.objects.create_user(username="ops_override", password="pw", is_staff=True)
        from rest_framework.authtoken.models import Token

        self.token = Token.objects.create(user=self.ops_user).key

    def _client(self):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {self.token}")
        return client

    def test_override_updates_amount_and_writes_audit_entry_with_before_after(self):
        client = self._client()
        response = client.patch(
            f"/ops/invoices/{self.invoice.id}/line-items/{self.line_item.id}",
            {"amount_cents": 500, "reason": "Customer disputed usage spike"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)

        self.line_item.refresh_from_db()
        self.invoice.refresh_from_db()
        self.assertEqual(self.line_item.amount_cents, 500)
        self.assertEqual(self.line_item.original_amount_cents, 1000)  # preserved original
        self.assertEqual(self.invoice.total_amount_cents, 500)  # recomputed

        entry = AuditLog.objects.get(target_type="invoice_line_item", target_id=str(self.line_item.id))
        self.assertEqual(entry.before, {"amount_cents": 1000})
        self.assertEqual(entry.after, {"amount_cents": 500})
        self.assertEqual(entry.actor, self.ops_user)

    def test_second_override_preserves_original_amount_and_updates_before_from_first(self):
        client = self._client()
        client.patch(
            f"/ops/invoices/{self.invoice.id}/line-items/{self.line_item.id}",
            {"amount_cents": 500, "reason": "first override"},
            format="json",
        )
        client.patch(
            f"/ops/invoices/{self.invoice.id}/line-items/{self.line_item.id}",
            {"amount_cents": 300, "reason": "second override"},
            format="json",
        )

        self.line_item.refresh_from_db()
        self.assertEqual(self.line_item.amount_cents, 300)
        # original_amount_cents still points at the FIRST computed value, not
        # the intermediate override.
        self.assertEqual(self.line_item.original_amount_cents, 1000)

        entries = list(
            AuditLog.objects.filter(
                target_type="invoice_line_item", target_id=str(self.line_item.id)
            ).order_by("created_at")
        )
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].before, {"amount_cents": 1000})
        self.assertEqual(entries[0].after, {"amount_cents": 500})
        self.assertEqual(entries[1].before, {"amount_cents": 500})  # not stale
        self.assertEqual(entries[1].after, {"amount_cents": 300})

    def test_audit_log_row_cannot_be_updated_or_deleted(self):
        entry = AuditLog.objects.create(
            actor=self.ops_user,
            action="credit.issue",
            target_type="credit",
            target_id="1",
            before=None,
            after={"amount_cents": 100},
            reason="test",
        )
        entry.reason = "tampered"
        with self.assertRaises(ValueError):
            entry.save()

        with self.assertRaises(ValueError):
            entry.delete()
