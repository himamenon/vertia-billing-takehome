import django_filters

from .models import UsageEvent


class UsageEventFilter(django_filters.FilterSet):
    # Explicit start/end rather than exposing occurred_at__gte/lte directly as query
    # param names — keeps the public API contract stable even if the internal field
    # name ever changes.
    start = django_filters.IsoDateTimeFilter(field_name="occurred_at", lookup_expr="gte")
    end = django_filters.IsoDateTimeFilter(field_name="occurred_at", lookup_expr="lte")
    api_key = django_filters.NumberFilter(field_name="api_key_id")

    class Meta:
        model = UsageEvent
        fields = ["start", "end", "api_key"]
