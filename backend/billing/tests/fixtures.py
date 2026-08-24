from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from billing.apikeys import generate_api_key
from billing.models import ApiKey, Customer, CustomerPricePlan, PricePlan

STANDARD_TIERS = [
    {"upto": 10_000, "rate_micros": 0},
    {"upto": 100_000, "rate_micros": 100_000},
    {"upto": None, "rate_micros": 50_000},
]


class BillingTestCase(TestCase):
    """Base class with common fixtures: two customers, each with an API key,
    plus an ops staff user with a token. Every test that needs "a customer" or
    "an ops user" should extend this rather than re-building fixtures inline."""

    def setUp(self):
        self.plan = PricePlan.objects.create(name="standard", tiers=STANDARD_TIERS)

        self.customer_a = Customer.objects.create(name="Customer A", email="a@example.com")
        self.customer_b = Customer.objects.create(name="Customer B", email="b@example.com")
        for c in (self.customer_a, self.customer_b):
            CustomerPricePlan.objects.create(
                customer=c, price_plan=self.plan, effective_from="2020-01-01T00:00:00Z"
            )

        self.key_a_plain, prefix_a, hash_a = generate_api_key()
        self.api_key_a = ApiKey.objects.create(customer=self.customer_a, key_prefix=prefix_a, key_hash=hash_a)

        self.key_b_plain, prefix_b, hash_b = generate_api_key()
        self.api_key_b = ApiKey.objects.create(customer=self.customer_b, key_prefix=prefix_b, key_hash=hash_b)

        User = get_user_model()
        self.ops_user = User.objects.create_user(username="ops1", password="pw", is_staff=True)
        from rest_framework.authtoken.models import Token

        self.ops_token = Token.objects.create(user=self.ops_user).key

    def client_for_customer_a(self):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.key_a_plain}")
        return client

    def client_for_customer_b(self):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.key_b_plain}")
        return client

    def ops_client(self):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Token {self.ops_token}")
        return client
