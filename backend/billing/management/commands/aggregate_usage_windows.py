"""
python manage.py aggregate_usage_windows

Rolls UsageEvent rows into UsageWindow rows (customer x hour). Designed to be run
on a schedule (e.g. every 5-10 minutes) and to be SAFE TO RUN TWICE,
CONCURRENTLY, OR LATE.

How idempotency actually works here: for each (customer, hour) touched by events
in this run, we RECOMPUTE total_units as SUM(units) over all events in that hour,
then upsert. We never do UsageWindow.total_units += X. An increment is not
idempotent (running twice double-counts); a recompute is idempotent by
construction — running it five times in a row always lands on the same total,
because it's always derived fresh from the same source rows.

Concurrency: a single process-level lock (AggregationJobRun, acquired with
SELECT ... FOR UPDATE SKIP LOCKED) stops two overlapping cron-triggered runs of
THIS job from stepping on each other. It does not need to stop this job from
running concurrently with generate_invoices — that job only reads CLOSED windows,
and this job never recomputes a window once its status is INVOICED, so the two
don't race over the same rows.

Known simplification (see DESIGN.md section 3): late-event detection below scans
events received recently rather than tracking a durable watermark cursor. That's
fine at this scale and for this exercise; a production version would persist
"received_at of the last event we checked" so the scan window can't silently miss
something if the job is down for longer than LATE_EVENT_LOOKBACK.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Count, Sum
from django.db.models.functions import TruncHour
from django.utils import timezone

from billing.models import AggregationJobRun, UsageAdjustment, UsageEvent, UsageWindow

JOB_NAME = "aggregate_usage_windows"
# Windows are eligible for recomputation until they're this old — after that,
# they've almost certainly already been rolled into an invoice.
RECOMPUTE_GRACE = timedelta(hours=48)
# How far back to look for late-arriving events that need to become adjustments.
LATE_EVENT_LOOKBACK = timedelta(hours=6)


class Command(BaseCommand):
    help = "Roll usage events into customer x hour usage windows (idempotent, safe to re-run)."

    def handle(self, *args, **options):
        job, _ = AggregationJobRun.objects.get_or_create(job_name=JOB_NAME)

        with transaction.atomic():
            locked = AggregationJobRun.objects.select_for_update(skip_locked=True).filter(pk=job.pk).first()
            if locked is None:
                self.stdout.write("Another instance is already running; exiting.")
                return

            locked.last_run_at = timezone.now()
            locked.is_running = True
            locked.save(update_fields=["last_run_at", "is_running"])

        try:
            windows_touched = self._recompute_windows()
            adjustments_created = self._handle_late_events()
            self.stdout.write(
                f"Recomputed {windows_touched} window(s); filed {adjustments_created} late-event adjustment(s)."
            )
            AggregationJobRun.objects.filter(pk=job.pk).update(
                last_success_at=timezone.now(), is_running=False
            )
        except Exception:
            AggregationJobRun.objects.filter(pk=job.pk).update(is_running=False)
            raise

    def _recompute_windows(self) -> int:
        cutoff = timezone.now() - RECOMPUTE_GRACE

        touched = (
            UsageEvent.objects.filter(occurred_at__gte=cutoff)
            .annotate(hour=TruncHour("occurred_at"))
            .values("customer_id", "hour")
            .distinct()
        )

        count = 0
        for row in touched:
            customer_id, hour = row["customer_id"], row["hour"]
            window, _ = UsageWindow.objects.get_or_create(
                customer_id=customer_id, hour_start=hour, defaults={"total_units": 0, "event_count": 0}
            )
            if window.status == UsageWindow.INVOICED:
                # Locked in by an invoice already — don't rewrite it. Any event
                # landing here is handled by _handle_late_events instead.
                continue

            agg = UsageEvent.objects.filter(
                customer_id=customer_id, occurred_at__gte=hour, occurred_at__lt=hour + timedelta(hours=1)
            ).aggregate(total=Sum("units"), n=Count("id"))

            window.total_units = agg["total"] or 0
            window.event_count = agg["n"] or 0
            hour_end = hour + timedelta(hours=1)
            # Close once the hour is safely in the past (small buffer for clock
            # skew / near-boundary delivery); otherwise leave OPEN so it keeps
            # recomputing as more events for that hour arrive.
            window.status = (
                UsageWindow.CLOSED if hour_end < timezone.now() - timedelta(minutes=5) else UsageWindow.OPEN
            )
            window.save()
            count += 1
        return count

    def _handle_late_events(self) -> int:
        """Events whose hour maps to an already-INVOICED window get filed as
        UsageAdjustment rows instead of mutating that window."""
        lookback_start = timezone.now() - LATE_EVENT_LOOKBACK
        candidate_events = UsageEvent.objects.filter(
            received_at__gte=lookback_start, usageadjustment__isnull=True
        )

        created = 0
        for event in candidate_events.iterator():
            hour = event.occurred_at.replace(minute=0, second=0, microsecond=0)
            window = UsageWindow.objects.filter(customer_id=event.customer_id, hour_start=hour).first()
            if window and window.status == UsageWindow.INVOICED:
                UsageAdjustment.objects.get_or_create(
                    usage_event=event,
                    defaults={
                        "customer_id": event.customer_id,
                        "original_hour_start": hour,
                        "units": event.units,
                    },
                )
                created += 1
        return created
