"""
python manage.py generate_seed_data [--reset]

Produces a small but realistic dataset for local development and demoing the
correctness properties the brief cares about:
  - Multiple customers on a shared tiered price plan.
  - Usage events spread over several days (so aggregation/invoicing has real
    data to chew on).
  - A deliberate set of DUPLICATE request_ids (same request_id inserted twice)
    to demonstrate ingestion idempotency.
  - A deliberate set of LATE events — timestamped well in the past — to
    demonstrate the UsageAdjustment path once you've run the aggregator +
    invoice generator once and then re-run this script.
  - One customer with an artificial usage spike, to demonstrate the anomaly signal.
  - An ops staff user + DRF auth token printed to stdout so you can hit /ops/*
    immediately without a separate setup step.

This writes directly via the ORM rather than the HTTP API — the point is to
seed a database quickly; the test suite exercises the ingestion endpoint itself.
"""
import random
import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from billing.apikeys import generate_api_key
from billing.models import ApiKey, Customer, CustomerPricePlan, PricePlan, UsageEvent

STANDARD_TIERS = [
    {"upto": 10_000, "rate_micros": 0},
    {"upto": 100_000, "rate_micros": 100_000},  # $0.001/unit
    {"upto": None, "rate_micros": 50_000},  # $0.0005/unit
]

ENDPOINTS = ["/v1/chat/completions", "/v1/embeddings", "/v1/images/generate", "/v1/transcriptions"]


class Command(BaseCommand):
    help = "Generate realistic seed data: customers, API keys, price plans, and usage events."

    def add_arguments(self, parser):
        parser.add_argument("--customers", type=int, default=8)
        parser.add_argument("--days", type=int, default=4, help="How many days of usage history to generate")
        parser.add_argument(
            "--reset", action="store_true", help="Delete existing billing/invoice data before seeding"
        )

    def handle(self, *args, **options):
        if options["reset"]:
            self._reset()

        plan = self._get_or_create_plan()
        _ops_user, token = self._get_or_create_ops_user()
        customers = self._create_customers(options["customers"], plan)

        now = timezone.now()
        period_start = (now - timedelta(days=options["days"])).replace(minute=0, second=0, microsecond=0)

        total_events = 0
        for customer, api_key, _plaintext_key in customers:
            total_events += self._generate_events_for_customer(customer, api_key, period_start, options["days"], now)

        # Spike one customer heavily in the last few hours to trigger the anomaly signal.
        spike_customer, spike_key, _ = customers[0]
        self._generate_spike(spike_customer, spike_key, now)

        self._generate_duplicates(customers[0][0], customers[0][1])
        self._generate_late_events(customers[0][0], customers[0][1], now)

        self.stdout.write(self.style.SUCCESS(f"\nSeeded {len(customers)} customers, ~{total_events} usage events."))
        self.stdout.write(f"Ops user: username=ops_admin password=ops_admin_pw123 token={token}")
        self.stdout.write("Customer API keys (plaintext, shown once — save them now):")
        for customer, _api_key, plaintext_key in customers:
            self.stdout.write(f"  {customer.name}: {plaintext_key}")

    def _reset(self):
        # Deliberately does NOT touch AuditLog: it's append-only by design (see
        # AuditLog.delete(), which raises), and a dev reset script shouldn't
        # special-case around that guarantee via raw SQL just for convenience.
        # Old audit rows from a previous seed run are harmless to leave in place.
        from billing.models import Credit, Invoice, InvoiceLineItem, UsageAdjustment, UsageWindow, WebhookDelivery

        for model in [
            Credit,
            InvoiceLineItem,
            Invoice,
            UsageAdjustment,
            UsageWindow,
            WebhookDelivery,
            UsageEvent,
            ApiKey,
            CustomerPricePlan,
            Customer,
            PricePlan,
        ]:
            model.objects.all().delete()

    def _get_or_create_plan(self):
        plan, _ = PricePlan.objects.get_or_create(name="standard", defaults={"tiers": STANDARD_TIERS})
        return plan

    def _get_or_create_ops_user(self):
        User = get_user_model()
        user, created = User.objects.get_or_create(
            username="ops_admin", defaults={"is_staff": True, "is_superuser": True}
        )
        if created:
            user.set_password("ops_admin_pw123")
            user.save()

        from rest_framework.authtoken.models import Token

        token, _ = Token.objects.get_or_create(user=user)
        return user, token.key

    def _create_customers(self, n, plan):
        results = []
        with transaction.atomic():
            for i in range(n):
                customer, _ = Customer.objects.get_or_create(
                    email=f"customer{i}@example.com", defaults={"name": f"Customer {i}"}
                )
                CustomerPricePlan.objects.get_or_create(
                    customer=customer, price_plan=plan, effective_from=timezone.now() - timedelta(days=90)
                )
                plaintext, prefix, key_hash = generate_api_key()
                api_key = ApiKey.objects.create(customer=customer, key_prefix=prefix, key_hash=key_hash)
                results.append((customer, api_key, plaintext))
        return results

    def _generate_events_for_customer(self, customer, api_key, period_start, days, now) -> int:
        events = []
        hours = days * 24
        for h in range(hours):
            hour = period_start + timedelta(hours=h)
            if hour > now:
                break
            for _ in range(random.randint(3, 15)):
                occurred_at = hour + timedelta(minutes=random.randint(0, 59), seconds=random.randint(0, 59))
                events.append(
                    UsageEvent(
                        request_id=str(uuid.uuid4()),
                        customer=customer,
                        api_key=api_key,
                        endpoint=random.choice(ENDPOINTS),
                        units=random.randint(1, 200),
                        occurred_at=occurred_at,
                    )
                )
        UsageEvent.objects.bulk_create(events, ignore_conflicts=True)
        return len(events)

    def _generate_spike(self, customer, api_key, now):
        """Heavy usage in the last few hours to trip the 10x-baseline anomaly check."""
        events = [
            UsageEvent(
                request_id=str(uuid.uuid4()),
                customer=customer,
                api_key=api_key,
                endpoint=random.choice(ENDPOINTS),
                units=random.randint(50, 300),
                occurred_at=now - timedelta(minutes=random.randint(0, 180)),
            )
            for _ in range(2000)
        ]
        UsageEvent.objects.bulk_create(events, ignore_conflicts=True)

    def _generate_duplicates(self, customer, api_key):
        """Insert a few events, then insert the SAME request_ids again — this is
        exactly what re-delivery of the same request looks like, and demonstrates
        that it does not create duplicate rows."""
        shared_ids = [str(uuid.uuid4()) for _ in range(5)]
        occurred_at = timezone.now() - timedelta(hours=2)
        batch = [
            UsageEvent(
                request_id=rid, customer=customer, api_key=api_key,
                endpoint="/v1/chat/completions", units=100, occurred_at=occurred_at,
            )
            for rid in shared_ids
        ]
        UsageEvent.objects.bulk_create(batch, ignore_conflicts=True)
        UsageEvent.objects.bulk_create(batch, ignore_conflicts=True)  # re-delivery

    def _generate_late_events(self, customer, api_key, now):
        """Events timestamped well in the past — old enough to land on an
        already-INVOICED window if you run the aggregator/generator/issuer first,
        demonstrating the UsageAdjustment path on the next aggregator run."""
        very_old = now - timedelta(days=45)
        events = [
            UsageEvent(
                request_id=str(uuid.uuid4()), customer=customer, api_key=api_key,
                endpoint="/v1/embeddings", units=random.randint(10, 50),
                occurred_at=very_old + timedelta(minutes=i),
            )
            for i in range(5)
        ]
        UsageEvent.objects.bulk_create(events, ignore_conflicts=True)
