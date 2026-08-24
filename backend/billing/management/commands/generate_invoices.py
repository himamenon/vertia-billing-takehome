"""
python manage.py generate_invoices [--period-start 2026-07-01]

Rolls a customer's CLOSED usage windows for a billing period into a DRAFT
invoice with tiered line items, then locks those windows to INVOICED.

--period-start defaults to the start of the previous UTC calendar month, so
this is safe to run unattended on a daily schedule (see docker-compose's
`scheduler` service) — on every day that isn't "the month just rolled over,"
it finds nothing to do and exits quickly.

Idempotency: Invoice has a unique constraint on (customer, period_start). We
get_or_create the invoice; if a DRAFT invoice for this period already exists
(e.g. this job is being re-run after a partial failure), we DELETE its existing
line items and regenerate them from scratch rather than appending — so re-running
never doubles up line items. Once an invoice moves past DRAFT (issued/paid), this
job refuses to touch it again; regenerating a sent invoice would silently change
numbers a customer has already been billed against.

Locking windows to INVOICED happens in the SAME transaction as line-item
creation — a window can't end up flagged INVOICED without a corresponding line
item existing, and vice versa.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from billing.models import CustomerPricePlan, Invoice, InvoiceLineItem, UsageWindow
from billing.pricing import price_tiers


def _start_of_previous_month(now):
    first_of_this_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    last_day_prev_month = first_of_this_month - timedelta(days=1)
    return last_day_prev_month.replace(day=1)


class Command(BaseCommand):
    help = "Generate monthly invoices from CLOSED usage windows for the given period."

    def add_arguments(self, parser):
        parser.add_argument(
            "--period-start",
            required=False,
            default=None,
            help="ISO date/datetime, e.g. 2026-07-01T00:00:00Z. Defaults to the "
            "start of the previous UTC calendar month, so this command is safe "
            "to run unattended on a daily schedule.",
        )
        parser.add_argument(
            "--period-days", type=int, default=31, help="Length of the billing period in days (default 31)"
        )

    def handle(self, *args, **options):
        if options["period_start"]:
            period_start = parse_datetime(options["period_start"])
            if period_start is None:
                raise CommandError("Invalid --period-start; use ISO 8601, e.g. 2026-07-01T00:00:00Z")
        else:
            period_start = _start_of_previous_month(timezone.now())
        if timezone.is_naive(period_start):
            period_start = timezone.make_aware(period_start, timezone.utc)
        period_end = period_start + timedelta(days=options["period_days"])

        customer_ids = (
            UsageWindow.objects.filter(
                hour_start__gte=period_start, hour_start__lt=period_end, status=UsageWindow.CLOSED
            )
            .values_list("customer_id", flat=True)
            .distinct()
        )

        generated, skipped = 0, 0
        for customer_id in customer_ids:
            result = self._generate_for_customer(customer_id, period_start, period_end)
            if result:
                generated += 1
            else:
                skipped += 1
        self.stdout.write(f"Generated/regenerated {generated} invoice(s); skipped {skipped} (already issued).")

    def _generate_for_customer(self, customer_id, period_start, period_end) -> bool:
        plan_row = (
            CustomerPricePlan.objects.filter(customer_id=customer_id, effective_from__lte=period_start)
            .order_by("-effective_from")
            .select_related("price_plan")
            .first()
        )
        if plan_row is None:
            self.stderr.write(f"Customer {customer_id} has no price plan effective by {period_start}; skipping.")
            return False
        tiers = plan_row.price_plan.tiers

        with transaction.atomic():
            invoice, created = Invoice.objects.get_or_create(
                customer_id=customer_id,
                period_start=period_start,
                defaults={
                    "period_end": period_end,
                    "price_plan_snapshot": tiers,
                    "status": Invoice.DRAFT,
                },
            )
            if invoice.status != Invoice.DRAFT:
                # Already issued/paid/void — never rewrite a billed invoice.
                return False

            # Lock the windows for this customer+period before summing, so a
            # concurrent aggregator run can't recompute one mid-generation.
            windows = list(
                UsageWindow.objects.select_for_update()
                .filter(
                    customer_id=customer_id,
                    hour_start__gte=period_start,
                    hour_start__lt=period_end,
                    status=UsageWindow.CLOSED,
                )
            )
            total_units = sum(w.total_units for w in windows)

            # Regenerate line items from scratch — safe because we're still DRAFT.
            invoice.line_items.all().delete()
            tier_items = price_tiers(total_units, tiers)
            InvoiceLineItem.objects.bulk_create(
                [
                    InvoiceLineItem(
                        invoice=invoice,
                        tier_label=t.tier_label,
                        units=t.units,
                        rate_micros=t.rate_micros,
                        amount_cents=t.amount_cents,
                    )
                    for t in tier_items
                ]
            )
            invoice.total_amount_cents = sum(t.amount_cents for t in tier_items)
            invoice.price_plan_snapshot = tiers
            invoice.save(update_fields=["total_amount_cents", "price_plan_snapshot"])

            UsageWindow.objects.filter(id__in=[w.id for w in windows]).update(status=UsageWindow.INVOICED)

        return True
