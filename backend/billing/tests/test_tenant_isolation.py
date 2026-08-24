import uuid

from django.utils import timezone

from billing.apikeys import hash_api_key, verify_api_key
from billing.models import Invoice, UsageEvent
from billing.tests.fixtures import BillingTestCase


class TenantIsolationTests(BillingTestCase):
    def setUp(self):
        super().setUp()
        self.invoice_a = Invoice.objects.create(
            customer=self.customer_a,
            period_start="2026-06-01T00:00:00Z",
            period_end="2026-07-01T00:00:00Z",
            price_plan_snapshot=self.plan.tiers,
            total_amount_cents=1000,
        )
        self.event_a = UsageEvent.objects.create(
            request_id=str(uuid.uuid4()),
            customer=self.customer_a,
            api_key=self.api_key_a,
            endpoint="/v1/chat/completions",
            units=10,
            occurred_at=timezone.now(),
        )

    def test_customer_cannot_read_another_customers_invoice_by_guessing_id(self):
        client_b = self.client_for_customer_b()
        response = client_b.get(f"/v1/invoices/{self.invoice_a.id}/")
        # 404, not 403 — see billing/exceptions.py for why a uniform 404 matters:
        # a 403 would confirm the ID exists, which is itself an information leak.
        self.assertEqual(response.status_code, 404)

    def test_customer_can_read_their_own_invoice(self):
        client_a = self.client_for_customer_a()
        response = client_a.get(f"/v1/invoices/{self.invoice_a.id}/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["id"], self.invoice_a.id)

    def test_invoice_list_only_shows_own_invoices(self):
        client_b = self.client_for_customer_b()
        response = client_b.get("/v1/invoices/")
        self.assertEqual(response.status_code, 200)
        ids = [item["id"] for item in response.data["results"]]
        self.assertNotIn(self.invoice_a.id, ids)

    def test_usage_list_only_shows_own_events(self):
        client_b = self.client_for_customer_b()
        response = client_b.get("/v1/usage/")
        self.assertEqual(response.status_code, 200)
        ids = [item["id"] for item in response.data["results"]]
        self.assertNotIn(self.event_a.id, ids)

    def test_request_with_no_api_key_is_rejected(self):
        from rest_framework.test import APIClient

        client = APIClient()  # no credentials at all
        response = client.get("/v1/invoices/")
        self.assertEqual(response.status_code, 401)

    def test_request_with_garbage_api_key_is_rejected(self):
        from rest_framework.test import APIClient

        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Bearer not-a-real-key")
        response = client.get("/v1/invoices/")
        self.assertEqual(response.status_code, 401)

    def test_ops_credential_cannot_be_used_as_a_customer_api_key(self):
        """Ops staff auth (Token) and customer auth (API key/Bearer) are
        structurally different — an ops token presented as a Bearer key must
        not authenticate a /v1 endpoint."""
        from rest_framework.test import APIClient

        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.ops_token}")
        response = client.get("/v1/invoices/")
        self.assertEqual(response.status_code, 401)

    def test_non_staff_user_token_cannot_access_ops_endpoints(self):
        from django.contrib.auth import get_user_model
        from rest_framework.authtoken.models import Token
        from rest_framework.test import APIClient

        regular_user = get_user_model().objects.create_user(username="not_staff", password="pw", is_staff=False)
        token = Token.objects.create(user=regular_user)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        response = client.get("/ops/customers/")
        self.assertEqual(response.status_code, 403)


class ApiKeySecurityTests(BillingTestCase):
    def test_plaintext_api_key_is_not_stored(self):
        self.assertNotEqual(self.api_key_a.key_hash, self.key_a_plain)
        self.assertNotIn(self.key_a_plain, self.api_key_a.key_hash)

    def test_verify_api_key_accepts_correct_key_and_rejects_wrong_one(self):
        self.assertTrue(verify_api_key(self.key_a_plain, self.api_key_a.key_hash))
        self.assertFalse(verify_api_key("wrong-key", self.api_key_a.key_hash))

    def test_hash_is_deterministic_for_lookup(self):
        self.assertEqual(hash_api_key(self.key_a_plain), self.api_key_a.key_hash)

    def test_revoked_key_cannot_authenticate(self):
        self.api_key_a.is_active = False
        self.api_key_a.revoked_at = timezone.now()
        self.api_key_a.save()

        client = self.client_for_customer_a()
        response = client.get("/v1/invoices/")
        self.assertEqual(response.status_code, 401)
