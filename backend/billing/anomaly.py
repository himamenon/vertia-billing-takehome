"""
Basic anomaly signal per the brief: "usage 10x a customer's 30-day average."

Deliberately simple — this is a signal for a human to look at, not an automated
billing decision. It compares the last 24h of usage against the customer's own
trailing 30-day daily average (excluding the current partial day, so a busy
morning doesn't get compared against itself).
"""
from datetime import timedelta

from django.db.models import Sum
from django.utils import timezone

from .models import UsageEvent

ANOMALY_MULTIPLIER = 10


def check_usage_anomaly(customer) -> dict:
    now = timezone.now()
    last_24h_start = now - timedelta(hours=24)
    baseline_start = now - timedelta(days=31)
    baseline_end = now - timedelta(days=1)

    last_24h_units = (
        UsageEvent.objects.filter(customer=customer, occurred_at__gte=last_24h_start)
        .aggregate(total=Sum("units"))["total"]
        or 0
    )
    baseline_total = (
        UsageEvent.objects.filter(
            customer=customer, occurred_at__gte=baseline_start, occurred_at__lt=baseline_end
        ).aggregate(total=Sum("units"))["total"]
        or 0
    )
    baseline_daily_avg = baseline_total / 30 if baseline_total else 0

    is_anomalous = baseline_daily_avg > 0 and last_24h_units >= ANOMALY_MULTIPLIER * baseline_daily_avg

    return {
        "is_anomalous": is_anomalous,
        "last_24h_units": last_24h_units,
        "baseline_daily_avg_units": round(baseline_daily_avg, 2),
    }
