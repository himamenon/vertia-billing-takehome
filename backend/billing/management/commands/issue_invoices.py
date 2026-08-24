"""
python manage.py issue_invoices --period-start 2026-07-01

Deliberately a separate step from generate_invoices: generation produces DRAFT
invoices that ops can review and override line items on (per the brief's
PATCH .../line-items/{id} endpoint) BEFORE the customer ever sees them. Issuing
is the point of no return for "the customer has now seen this invoice."

Idempotent by construction: only touches invoices currently in DRAFT status, so
running this twice against the same period is a no-op the second time.
"""
from django.core.management.base import BaseCommand
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from billing.management.commands.generate_invoices import _start_of_previous_month
from billing.models import Invoice


class Command(BaseCommand):
    help = "Move DRAFT invoices for a billing period to ISSUED."

    def add_arguments(self, parser):
        parser.add_argument("--period-start", required=False, default=None)

    def handle(self, *args, **options):
        if options["period_start"]:
            period_start = parse_datetime(options["period_start"])
        else:
            period_start = _start_of_previous_month(timezone.now())
        if timezone.is_naive(period_start):
            period_start = timezone.make_aware(period_start, timezone.utc)

        updated = Invoice.objects.filter(period_start=period_start, status=Invoice.DRAFT).update(
            status=Invoice.ISSUED, issued_at=timezone.now()
        )
        self.stdout.write(f"Issued {updated} invoice(s) for period starting {period_start.isoformat()}.")
