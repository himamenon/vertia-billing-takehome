import json
import uuid

from django.utils import timezone

from billing.models import Credit, Invoice, UsageEvent, WebhookDelivery
from billing.tests.fixtures import BillingTestCase
from billing.webhooks import verify_signature


class EventIngestionIdempotencyTests(BillingTestCase):
    def test_duplicate_request_id_in_separate_requests_is_not_double_billed(self):
        client = self.client_for_customer_a()
        request_id = str(uuid.uuid4())
        payload = {
            "events": [
                {
                    "request_id": request_id,
                    "api_key_id": self.api_key_a.id,
                    "endpoint": "/v1/chat/completions",
                    "units": 42,
                    "occurred_at": timezone.now().isoformat(),
                }
            ]
        }

        r1 = client.post("/v1/events", payload, format="json")
        self.assertEqual(r1.status_code, 202)
        self.assertEqual(r1.data["accepted"], 1)
        self.assertEqual(r1.data["duplicate"], 0)

        # Exact same request again — simulates network-retry redelivery.
        r2 = client.post("/v1/events", payload, format="json")
        self.assertEqual(r2.status_code, 202)
        self.assertEqual(r2.data["accepted"], 0)
        self.assertEqual(r2.data["duplicate"], 1)

        self.assertEqual(UsageEvent.objects.filter(request_id=request_id).count(), 1)

    def test_duplicate_request_id_within_same_batch_is_not_double_billed(self):
        client = self.client_for_customer_a()
        request_id = str(uuid.uuid4())
        item = {
            "request_id": request_id,
            "api_key_id": self.api_key_a.id,
            "endpoint": "/v1/chat/completions",
            "units": 10,
            "occurred_at": timezone.now().isoformat(),
        }
        payload = {"events": [item, item]}  # same request_id twice in one batch

        response = client.post("/v1/events", payload, format="json")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(UsageEvent.objects.filter(request_id=request_id).count(), 1)

    def test_event_with_api_key_belonging_to_another_customer_is_rejected(self):
        """A batch item claiming an api_key_id that belongs to a DIFFERENT
        customer must be rejected, not silently attributed to the wrong tenant."""
        client = self.client_for_customer_a()
        payload = {
            "events": [
                {
                    "request_id": str(uuid.uuid4()),
                    "api_key_id": self.api_key_b.id,  # belongs to customer B
                    "endpoint": "/v1/chat/completions",
                    "units": 10,
                    "occurred_at": timezone.now().isoformat(),
                }
            ]
        }
        response = client.post("/v1/events", payload, format="json")
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.data["accepted"], 0)
        self.assertEqual(len(response.data["rejected"]), 1)
        self.assertEqual(UsageEvent.objects.count(), 0)


class WebhookIdempotencyTests(BillingTestCase):
    def _signed_post(self, client, payload_dict):
        from django.conf import settings
        import hashlib
        import hmac

        body = json.dumps(payload_dict).encode("utf-8")
        digest = hmac.new(settings.PAYMENT_WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
        return client.generic(
            "POST", "/webhooks/payments", data=body, content_type="application/json",
            HTTP_X_WEBHOOK_SIGNATURE=f"sha256={digest}",
        )

    def test_invoice_marked_paid_exactly_once_on_replayed_delivery(self):
        invoice = Invoice.objects.create(
            customer=self.customer_a,
            period_start="2026-06-01T00:00:00Z",
            period_end="2026-07-01T00:00:00Z",
            price_plan_snapshot=self.plan.tiers,
            status=Invoice.ISSUED,
        )
        from rest_framework.test import APIClient

        client = APIClient()
        payload = {"event_id": "evt_123", "event_type": "invoice.paid", "invoice_id": invoice.id}

        r1 = self._signed_post(client, payload)
        self.assertEqual(r1.status_code, 200)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.PAID)
        first_paid_at = invoice.paid_at

        # Exact same delivery again (same event_id) — must be a no-op.
        r2 = self._signed_post(client, payload)
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(r2.data["status"], "already_processed")
        invoice.refresh_from_db()
        self.assertEqual(invoice.paid_at, first_paid_at)
        self.assertEqual(WebhookDelivery.objects.filter(provider_event_id="evt_123").count(), 1)

    def test_invalid_signature_is_rejected(self):
        from rest_framework.test import APIClient

        client = APIClient()
        body = json.dumps({"event_id": "evt_x", "event_type": "invoice.paid", "invoice_id": 1}).encode()
        response = client.generic(
            "POST", "/webhooks/payments", data=body, content_type="application/json",
            HTTP_X_WEBHOOK_SIGNATURE="sha256=deadbeef",
        )
        self.assertEqual(response.status_code, 401)

    def test_verify_signature_rejects_tampered_body(self):
        secret = "shh"
        body = b'{"a": 1}'
        import hashlib
        import hmac

        good_sig = f"sha256={hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()}"
        self.assertTrue(verify_signature(body, good_sig, secret))
        self.assertFalse(verify_signature(b'{"a": 2}', good_sig, secret))  # tampered body


class CreditIssuanceIdempotencyTests(BillingTestCase):
    def test_double_click_with_same_idempotency_key_does_not_double_credit(self):
        client = self.ops_client()
        payload = {"amount_cents": 500, "reason": "Service outage credit", "idempotency_key": "click-abc-123"}

        r1 = client.post(f"/ops/customers/{self.customer_a.id}/credits", payload, format="json")
        self.assertEqual(r1.status_code, 201)

        # Same idempotency_key again — the double-click scenario from the brief.
        r2 = client.post(f"/ops/customers/{self.customer_a.id}/credits", payload, format="json")
        self.assertEqual(r2.status_code, 200)  # existing credit returned, not an error
        self.assertEqual(r1.data["id"], r2.data["id"])

        self.assertEqual(Credit.objects.filter(idempotency_key="click-abc-123").count(), 1)
        self.assertEqual(Credit.objects.filter(customer=self.customer_a).count(), 1)

    def test_different_idempotency_keys_create_separate_credits(self):
        client = self.ops_client()
        client.post(
            f"/ops/customers/{self.customer_a.id}/credits",
            {"amount_cents": 100, "reason": "a", "idempotency_key": "key-1"},
            format="json",
        )
        client.post(
            f"/ops/customers/{self.customer_a.id}/credits",
            {"amount_cents": 100, "reason": "b", "idempotency_key": "key-2"},
            format="json",
        )
        self.assertEqual(Credit.objects.filter(customer=self.customer_a).count(), 2)
